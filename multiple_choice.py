"""Automatically marked, classroom-scoped multiple choice assessments."""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import local_today, parse_day


def install_multiple_choice(app, db, User, Classroom, roles_required):
    models=app.extensions["ageb_models"]
    Assessment, Submission, Enrollment, Audit=(models[k] for k in ("Assessment","Submission","Enrollment","Audit"))
    class QuizQuestion(db.Model):
        __tablename__="quiz_question"
        id=db.Column(db.Integer,primary_key=True)
        assessment_id=db.Column(db.Integer,db.ForeignKey("assessment.id"),nullable=False,index=True)
        position=db.Column(db.Integer,nullable=False)
        prompt=db.Column(db.String(1000),nullable=False)
        option_a=db.Column(db.String(400),nullable=False)
        option_b=db.Column(db.String(400),nullable=False)
        option_c=db.Column(db.String(400),nullable=False)
        option_d=db.Column(db.String(400),nullable=False)
        correct=db.Column(db.String(1),nullable=False)
        __table_args__=(db.UniqueConstraint("assessment_id","position"),)
        @property
        def options(self):
            return list(zip("ABCD",(self.option_a,self.option_b,self.option_c,self.option_d)))
    models["QuizQuestion"]=QuizQuestion
    def staff(room):
        return current_user.role=="admin" or (current_user.role=="teacher" and room.created_by_id==current_user.id)
    @app.route("/classrooms/<int:rid>/quiz/create",methods=["GET","POST"])
    @roles_required("admin","teacher")
    def create_quiz(rid):
        room=db.get_or_404(Classroom,rid)
        if not staff(room): abort(403)
        today=local_today()
        if request.method=="POST":
            title=request.form.get("title","").strip()
            instructions=request.form.get("instructions","").strip()
            due=parse_day(request.form.get("due"),"deadline")
            if not 1<=len(title)<=150 or len(instructions)>2000 or due<today:
                abort(400,description="Enter a title, instructions of at most 2,000 characters and a valid future deadline.")
            names=("prompt","option_a","option_b","option_c","option_d","correct")
            cols=[request.form.getlist(n) for n in names]
            count=len(cols[0])
            if not 1<=count<=30 or any(len(c)!=count for c in cols):
                abort(400,description="Enter between 1 and 30 complete questions.")
            rows=[]
            for raw in zip(*cols):
                p,*opts,key=(s.strip() for s in raw)
                if not 1<=len(p)<=1000 or any(not 1<=len(v)<=400 for v in opts) or len({v.casefold() for v in opts})!=4 or key not in ("A","B","C","D"):
                    abort(400,description="Every question needs four distinct choices and one correct answer.")
                rows.append((p,opts,key))
            task=Assessment(room_id=rid,kind="Multiple choice",title=title,questions=instructions,total=count,due=due)
            db.session.add(task);db.session.flush()
            for i,(p,opts,key) in enumerate(rows,1):
                db.session.add(QuizQuestion(assessment_id=task.id,position=i,prompt=p,option_a=opts[0],option_b=opts[1],option_c=opts[2],option_d=opts[3],correct=key))
            db.session.add(Audit(actor_id=current_user.id,action=f"Published multiple choice exam {task.id}"))
            db.session.commit()
            flash("Multiple-choice exam published.","success")
            return redirect(url_for("quiz",aid=task.id))
        return render_template("quiz_create.html",room=room,today=today)
    @app.route("/quiz/<int:aid>",methods=["GET","POST"])
    @roles_required("admin","teacher","learner")
    def quiz(aid):
        task=db.get_or_404(Assessment,aid)
        if task.kind!="Multiple choice": abort(404)
        room=db.get_or_404(Classroom,task.room_id)
        manage=staff(room)
        if not manage and not (current_user.role=="learner" and db.session.get(Enrollment,(room.id,current_user.id))): abort(403)
        questions=QuizQuestion.query.filter_by(assessment_id=aid).order_by(QuizQuestion.position).all()
        if not questions or len(questions)!=task.total: abort(404)
        mine=Submission.query.filter_by(assessment_id=aid,learner_id=current_user.id).first()
        if request.method=="POST":
            if current_user.role!="learner": abort(403)
            if mine or local_today()>task.due: abort(400,description="Already submitted or deadline passed.")
            answers=[]
            for q in questions:
                selections=request.form.getlist(f"answer_{q.id}")
                if len(selections)!=1 or selections[0] not in ("A","B","C","D"):
                    abort(400,description="Choose exactly one answer for each question.")
                answers.append(selections[0])
            score=sum(a==q.correct for a,q in zip(answers,questions))
            db.session.add(Submission(assessment_id=aid,learner_id=current_user.id,
                answer="\n".join(f"{q.position}. {a}" for a,q in zip(answers,questions)),mark=score,feedback="Automatically marked."))
            try: db.session.commit()
            except IntegrityError:
                db.session.rollback();abort(400,description="This exam has already been submitted.")
            flash("Exam submitted and marked automatically.","success")
            return redirect(url_for("quiz",aid=aid))
        submissions=Submission.query.filter_by(assessment_id=aid).all() if manage else []
        # Do not even pass the answer keys to the learner-side template.
        display=[dict(id=q.id,position=q.position,prompt=q.prompt,options=q.options,correct=q.correct if manage else None) for q in questions]
        return render_template("quiz.html",task=task,room=room,questions=display,mine=mine,manage=manage,submissions=submissions,today=local_today())
