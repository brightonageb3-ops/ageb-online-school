"""Private timed examinations. Additive tables; existing Submission remains the report ledger."""
import json
import math
from datetime import datetime, timedelta, timezone
from random import SystemRandom

from flask import abort, flash, g, jsonify, redirect, render_template, request, url_for
from flask_login import current_user
from flask_wtf.csrf import validate_csrf, same_origin
from wtforms.validators import ValidationError
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT

KIND = "Timed exam"
MAX_QUESTIONS = 30
MAX_BANK = 200


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def local_datetime(raw):
    try:
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo or dt.second or dt.microsecond or not 2000 <= dt.year <= 2099:
            raise ValueError()
        return dt.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)
    except (TypeError, ValueError):
        abort(400, description="Choose a valid date and time in Uganda time (EAT).")


def bounded_int(raw, low, high, label):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        abort(400, description=f"Choose a valid {label}.")
    n = int(raw)
    if not low <= n <= high:
        abort(400, description=f"Choose a valid {label}.")
    return n


def install_timed_exams(app, db, User, Classroom, roles_required, csrf):
    m = app.extensions["ageb_models"]
    Assessment, Submission, Enrollment, Audit, QuizQuestion = (
        m[k] for k in ("Assessment", "Submission", "Enrollment", "Audit", "QuizQuestion"))

    class BankQuestion(db.Model):
        __tablename__ = "timed_exam_bank_question"
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=False, index=True)
        prompt = db.Column(db.String(1000), nullable=False)
        option_a = db.Column(db.String(400), nullable=False)
        option_b = db.Column(db.String(400), nullable=False)
        option_c = db.Column(db.String(400), nullable=False)
        option_d = db.Column(db.String(400), nullable=False)
        correct = db.Column(db.String(1), nullable=False)
        archived = db.Column(db.Boolean, nullable=False, default=False)
        @property
        def options(self):
            return list(zip("ABCD", (self.option_a,self.option_b,self.option_c,self.option_d)))

    class TimedExam(db.Model):
        __tablename__ = "timed_exam"
        assessment_id = db.Column(db.Integer, db.ForeignKey("assessment.id"), primary_key=True)
        opens_at = db.Column(db.DateTime, nullable=False)
        closes_at = db.Column(db.DateTime, nullable=False)
        duration_minutes = db.Column(db.Integer, nullable=False)
        released_at = db.Column(db.DateTime)
        assessment = db.relationship(Assessment)

    class TimedAttempt(db.Model):
        __tablename__ = "timed_exam_attempt"
        assessment_id = db.Column(db.Integer, db.ForeignKey("timed_exam.assessment_id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True, index=True)
        started_at = db.Column(db.DateTime, nullable=False)
        deadline_at = db.Column(db.DateTime, nullable=False, index=True)
        question_order = db.Column(db.Text, nullable=False)
        answers = db.Column(db.Text, nullable=False, default="{}")
        revision = db.Column(db.Integer, nullable=False, default=0)
        finished_at = db.Column(db.DateTime, index=True)
        finish_reason = db.Column(db.String(12))
        score = db.Column(db.Integer)
        learner = db.relationship(User)

    m.update(BankQuestion=BankQuestion, TimedExam=TimedExam, TimedAttempt=TimedAttempt)

    def staff(room):
        return current_user.role == "admin" or (current_user.role == "teacher" and room.created_by_id == current_user.id)

    def owned_room(rid, lock=False):
        q = Classroom.query.filter_by(id=rid)
        if lock:
            q = q.populate_existing().with_for_update()
        room = q.first_or_404()
        if not staff(room):
            abort(403)
        return room

    def exam_context(aid, manage=False, lock=False):
        task = db.get_or_404(Assessment, aid)
        if task.kind != KIND:
            abort(404)
        room = db.get_or_404(Classroom, task.room_id)
        is_staff = staff(room)
        if manage and not is_staff:
            abort(403)
        if not is_staff and not (current_user.role == "learner" and db.session.get(Enrollment, (room.id, current_user.id))):
            abort(403)
        q = TimedExam.query.filter_by(assessment_id=aid)
        if lock:
            q = q.populate_existing().with_for_update()
        return task, room, q.first_or_404(), is_staff

    def snap_questions(aid):
        return QuizQuestion.query.filter_by(assessment_id=aid).order_by(QuizQuestion.position).all()

    def audit(msg):
        db.session.add(Audit(actor_id=current_user.id,action=msg))

    def question_fields():
        prompt = request.form.get("prompt", "").strip()
        opts = [request.form.get(f"option_{c}", "").strip() for c in "abcd"]
        key = request.form.get("correct", "")
        if not 1<=len(prompt)<=1000 or any(not 1<=len(x)<=400 for x in opts) or len({x.casefold() for x in opts})!=4 or key not in ("A","B","C","D"):
            abort(400, description="Enter a question, four distinct choices and one correct answer.")
        return dict(prompt=prompt, option_a=opts[0], option_b=opts[1], option_c=opts[2], option_d=opts[3], correct=key)

    @app.route("/classrooms/<int:rid>/question-bank", methods=["GET","POST"])
    @roles_required("admin","teacher")
    def question_bank(rid):
        room = owned_room(rid, lock=request.method=="POST")
        if request.method == "POST":
            if BankQuestion.query.filter_by(room_id=rid,archived=False).count()>=MAX_BANK:
                abort(400, description="Archive older questions before adding more (200 active maximum).")
            db.session.add(BankQuestion(room_id=rid, **question_fields()))
            audit(f"Added question to classroom {rid} bank");db.session.commit()
            flash("Question saved to the private bank.","success")
            return redirect(url_for("question_bank",rid=rid))
        rows = BankQuestion.query.filter_by(room_id=rid, archived=False).order_by(BankQuestion.id.desc()).all()
        return render_template("timed_bank.html", room=room, rows=rows)

    @app.post("/classrooms/<int:rid>/question-bank/<int:qid>/archive")
    @roles_required("admin","teacher")
    def archive_bank_question(rid,qid):
        owned_room(rid,lock=True)
        row=BankQuestion.query.filter_by(id=qid,room_id=rid,archived=False).first_or_404()
        row.archived=True
        audit(f"Archived question {qid} from classroom {rid} bank");db.session.commit()
        flash("Question archived. Published exam copies are unchanged.","success")
        return redirect(url_for("question_bank",rid=rid))

    @app.route("/classrooms/<int:rid>/timed-exams/create",methods=["GET","POST"])
    @roles_required("admin","teacher")
    def create_timed_exam(rid):
        room=owned_room(rid,lock=request.method=="POST")
        bank=BankQuestion.query.filter_by(room_id=rid,archived=False).order_by(BankQuestion.id).all()
        if request.method=="POST":
            title=request.form.get("title","").strip()
            instructions=request.form.get("instructions","").strip()
            start=local_datetime(request.form.get("opens_at"))
            end=local_datetime(request.form.get("closes_at"))
            minutes=bounded_int(request.form.get("duration",""),1,180,"duration (1–180 minutes)")
            now=utc_now()
            if not 1<=len(title)<=150 or len(instructions)>2000 or end<=now or end<=start or end-start>timedelta(days=90) or end-max(now,start)<timedelta(minutes=minutes):
                abort(400,description="Enter a valid title and exam window (at most 90 days), leaving the full duration available when published.")
            if request.form.get("confirm")!="yes":
                abort(400,description="Confirm the exam schedule and question selection.")
            raw=request.form.getlist("questions")
            ids=[bounded_int(x,1,2147483647,"question") for x in raw]
            by_id={q.id:q for q in bank}
            if not 1<=len(ids)<=MAX_QUESTIONS or len(set(ids))!=len(ids) or any(i not in by_id for i in ids):
                abort(400,description="Select 1–30 distinct active questions from this classroom's bank.")
            task=Assessment(room_id=rid,kind=KIND,title=title,questions=instructions,
                            total=len(ids),due=end.replace(tzinfo=timezone.utc).astimezone(EAT).date())
            db.session.add(task);db.session.flush()
            for pos,qid in enumerate(ids,1):
                q=by_id[qid]
                db.session.add(QuizQuestion(assessment_id=task.id,position=pos,prompt=q.prompt,
                   option_a=q.option_a,option_b=q.option_b,option_c=q.option_c,option_d=q.option_d,correct=q.correct))
            db.session.add(TimedExam(assessment_id=task.id,opens_at=start,closes_at=end,duration_minutes=minutes))
            audit(f"Published timed exam {task.id} in classroom {rid}");db.session.commit()
            flash("Timed examination published. Its questions and schedule are now fixed.","success")
            return redirect(url_for("timed_exam",aid=task.id))
        return render_template("timed_create.html",room=room,bank=bank)

    def attempt_query(aid,uid,lock=False):
        q=TimedAttempt.query.filter_by(assessment_id=aid,learner_id=uid)
        return q.populate_existing().with_for_update() if lock else q

    def finish(attempt, task, questions, now, reason):
        """Caller holds attempt row lock; writes report submission and score atomically."""
        if attempt.finished_at is not None:
            return
        saved=json.loads(attempt.answers)
        order=json.loads(attempt.question_order)
        by_id={q.id:q for q in questions}
        if len(by_id)!=task.total or set(order)!=set(by_id) or len(order)!=len(by_id):
            raise RuntimeError("Invalid timed exam snapshot")
        score=sum(saved.get(str(qid))==by_id[qid].correct for qid in order)
        attempt.score=score
        attempt.finished_at=now if reason=="Submitted" else attempt.deadline_at
        attempt.finish_reason=reason
        # Never publish the score to any existing report before the staff release.
        db.session.add(Submission(assessment_id=task.id,learner_id=attempt.learner_id,
                        answer="\n".join(f"{i}. {saved.get(str(qid),'Unanswered')}" for i,qid in enumerate(order,1)),
                        mark=None,feedback="Timed exam submitted; awaiting result release.",
                        submitted=attempt.finished_at))

    def finish_expired(limit=25):
        now=utc_now()
        rows=(TimedAttempt.query.filter(TimedAttempt.finished_at.is_(None),TimedAttempt.deadline_at<=now)
              .order_by(TimedAttempt.deadline_at,TimedAttempt.assessment_id,TimedAttempt.learner_id)
              .limit(limit).with_for_update(skip_locked=True).all())
        cached={}
        for a in rows:
            if a.assessment_id not in cached:
                cached[a.assessment_id]=(db.session.get(Assessment,a.assessment_id),snap_questions(a.assessment_id))
            task,questions=cached[a.assessment_id]
            finish(a,task,questions,now,"Expired")
        db.session.commit()
        return len(rows)

    app.extensions["ageb_finalize_expired_exams"]=finish_expired

    @app.get("/timed-exams/<int:aid>")
    @roles_required("admin","teacher","learner")
    def timed_exam(aid):
        task,room,exam,manage=exam_context(aid)
        now=utc_now()
        if manage:
            # Rendering is read-only. Expired attempts are identified even when the
            # scheduled job is unavailable; explicit staff finalization is available.
            rows=(TimedAttempt.query.filter_by(assessment_id=aid)
                  .join(User,TimedAttempt.learner_id==User.id).order_by(User.full_name,User.id).all())
            finished=[r for r in rows if r.finished_at is not None]
            average=round(100*sum(r.score for r in finished)/(len(finished)*task.total),1) if finished else None
            expired=sum(r.finished_at is None and r.deadline_at<=now for r in rows)
            saved_rows=[json.loads(r.answers) for r in finished]
            breakdown=[]
            for q in snap_questions(aid):
                selections=[a.get(str(q.id)) for a in saved_rows]
                correct=sum(v==q.correct for v in selections)
                breakdown.append(dict(prompt=q.prompt, options=q.options, key=q.correct,
                                      answered=sum(v is not None for v in selections),correct=correct,
                                      rate=round(100*correct/len(finished),1) if finished else None))
            roster=Enrollment.query.join(User,Enrollment.learner_id==User.id).filter(
                Enrollment.room_id==room.id,User.role=="learner",User.active.is_(True),User.approved.is_(True)).count()
            return render_template("timed_manage.html",task=task,room=room,exam=exam,rows=rows,
                         now=now,finished=len(finished),average=average,expired=expired,roster=roster,breakdown=breakdown)
        attempt=attempt_query(aid,current_user.id).first()
        if attempt and attempt.finished_at is None and attempt.deadline_at<=now:
            # Never mutate on GET; show a CSRF-protected finalization action (JS
            # submits it automatically), also covered by the scheduler/staff release.
            return render_template("timed_exam.html",task=task,room=room,exam=exam,attempt=attempt,
                                   state="expired",remaining=0,items=[])
        if not attempt:
            state="closed" if exam.released_at or now>=exam.closes_at else ("waiting" if now<exam.opens_at else "ready")
            return render_template("timed_exam.html",task=task,room=room,exam=exam,attempt=None,state=state,items=[])
        if attempt.finished_at is not None:
            result=dict(finished_at=attempt.finished_at,finish_reason=attempt.finish_reason,
                        score=attempt.score if exam.released_at else None)
            return render_template("timed_exam.html",task=task,room=room,exam=exam,attempt=result,
                                   state="finished",items=[])
        order=json.loads(attempt.question_order);saved=json.loads(attempt.answers)
        questions={q.id:q for q in snap_questions(aid)}
        items=[dict(id=qid,prompt=questions[qid].prompt,options=questions[qid].options,answer=saved.get(str(qid)))
               for qid in order]
        return render_template("timed_exam.html",task=task,room=room,exam=exam,attempt=attempt,state="active",
                               remaining=max(0,math.ceil((attempt.deadline_at-now).total_seconds())),items=items)

    @app.post("/timed-exams/<int:aid>/start")
    @roles_required("learner")
    def start_timed_exam(aid):
        task,room,exam,_=exam_context(aid,lock=True)
        now=utc_now()
        existing=attempt_query(aid,current_user.id).first()
        if existing:
            return redirect(url_for("timed_exam",aid=aid))
        if exam.released_at or not exam.opens_at<=now<exam.closes_at:
            abort(400,description="This exam is not open for new attempts.")
        if request.form.get("confirm")!="yes":
            abort(400,description="Confirm that you are ready to start your timed attempt.")
        questions=snap_questions(aid)
        if len(questions)!=task.total:
            abort(400,description="The exam is unavailable. Contact the school.")
        order=[q.id for q in questions];SystemRandom().shuffle(order)
        db.session.add(TimedAttempt(assessment_id=aid,learner_id=current_user.id,started_at=now,
                       deadline_at=min(exam.closes_at,now+timedelta(minutes=exam.duration_minutes)),
                       question_order=json.dumps(order),answers="{}",revision=0))
        try:db.session.commit()
        except IntegrityError:
            db.session.rollback()
            if not attempt_query(aid,current_user.id).first():raise
        return redirect(url_for("timed_exam",aid=aid))

    @app.post("/timed-exams/<int:aid>/attempt")
    @csrf.exempt
    @roles_required("learner")
    def timed_attempt(aid):
        # Long exams may outlast the standard one-hour token. Only this route
        # accepts a four-hour signed session token, preserving the framework's
        # same-origin HTTPS referrer check. All other forms keep their normal TTL.
        try:
            validate_csrf(request.form.get("csrf_token"), time_limit=4*60*60)
        except ValidationError:
            abort(400,description="Invalid or expired security token. Reload the examination.")
        if request.is_secure and app.config["WTF_CSRF_SSL_STRICT"]:
            if not request.referrer or not same_origin(request.referrer, f"https://{request.host}/"):
                abort(400,description="The examination request must originate from the school website.")
        g.csrf_valid=True
        task,room,exam,_=exam_context(aid)
        attempt=attempt_query(aid,current_user.id,lock=True).first_or_404()
        now=utc_now()
        js=request.headers.get("X-AGEB-Autosave")=="1"
        def result(finished=False, status=200, error=None):
            if js:
                return jsonify(finished=finished,revision=attempt.revision,error=error),status
            if error:
                flash(error,"warning")
            return redirect(url_for("timed_exam",aid=aid))
        if attempt.finished_at is not None:
            return result(True)
        if now>=attempt.deadline_at:
            # Late requests must never introduce previously unsaved answers.
            finish(attempt,task,snap_questions(aid),now,"Expired");db.session.commit()
            return result(True)
        action=request.form.get("action")
        if action=="expire":
            return result(False,409,"The server timer is still running. Reload to check the time.")
        if action not in ("save","submit"):
            abort(400,description="Choose save or submit.")
        version=bounded_int(request.form.get("revision",""),0,2147483647,"answer version")
        if version!=attempt.revision:
            return result(False,409,"Another tab saved a newer version. Reload before continuing.")
        order=json.loads(attempt.question_order)
        saved={}
        # Validate the complete snapshot, including blanks. Unknown question IDs are rejected.
        allowed_fields={f"answer_{qid}" for qid in order}
        if any(k.startswith("answer_") and k not in allowed_fields for k in request.form):
            abort(400,description="Invalid examination question.")
        for qid in order:
            vals=request.form.getlist(f"answer_{qid}")
            if len(vals)>1 or (vals and vals[0] not in ("A","B","C","D","")):
                abort(400,description="Choose a single valid answer per question.")
            if vals and vals[0]:
                saved[str(qid)]=vals[0]
        attempt.answers=json.dumps(saved);attempt.revision+=1
        if action=="submit":
            finish(attempt,task,snap_questions(aid),now,"Submitted")
        db.session.commit()
        return result(action=="submit")

    @app.post("/timed-exams/<int:aid>/finalize")
    @roles_required("admin","teacher")
    def finalize_timed_exam(aid):
        task,room,exam,_=exam_context(aid,manage=True,lock=True)
        now=utc_now();questions=snap_questions(aid)
        rows=(TimedAttempt.query.filter_by(assessment_id=aid).filter(TimedAttempt.finished_at.is_(None),
                  TimedAttempt.deadline_at<=now).order_by(TimedAttempt.learner_id).with_for_update().all())
        for a in rows:finish(a,task,questions,now,"Expired")
        audit(f"Finalized {len(rows)} expired attempts for timed exam {aid}");db.session.commit()
        flash(f"Finalized {len(rows)} expired attempts.","success")
        return redirect(url_for("timed_exam",aid=aid))

    @app.post("/timed-exams/<int:aid>/release")
    @roles_required("admin","teacher")
    def release_timed_exam(aid):
        task,room,exam,_=exam_context(aid,manage=True,lock=True)
        now=utc_now()
        if exam.released_at:
            return redirect(url_for("timed_exam",aid=aid))
        if now<exam.closes_at or request.form.get("confirm")!="yes":
            abort(400,description="Wait until the examination closes and confirm release.")
        questions=snap_questions(aid)
        rows=(TimedAttempt.query.filter_by(assessment_id=aid).order_by(TimedAttempt.learner_id)
              .populate_existing().with_for_update().all())
        for a in rows:
            if a.finished_at is None:finish(a,task,questions,now,"Expired")
        db.session.flush()
        for a in rows:
            sub=Submission.query.filter_by(assessment_id=aid,learner_id=a.learner_id).one()
            sub.mark=a.score;sub.feedback="Automatically marked; result released by the school."
        exam.released_at=now
        audit(f"Released {len(rows)} timed exam results for exam {aid}")
        db.session.commit()
        flash("Results released to learners and their linked parents.","success")
        return redirect(url_for("timed_exam",aid=aid))
