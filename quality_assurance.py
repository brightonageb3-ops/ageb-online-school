"""Stage 21D: scoped, staff-reviewed quality assurance (not statutory inspection)."""
import json
from datetime import datetime, timedelta
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT, local_today, parse_day, utc_boundary
from class_routing import CLASS_NAMES, LEVEL_COURSE
from school_partnerships import now

CRITERIA = (
    ("preparation", "Lesson planning and preparation"),
    ("delivery", "Teaching and learner engagement"),
    ("curriculum", "Curriculum coverage and progression"),
    ("assessment", "Assessment and constructive feedback"),
    ("inclusion", "Learner support and accessibility"),
)
RATINGS = {0:"Not assessed",1:"Needs attention",2:"Developing",3:"Meets agreed expectations"}
QUESTIONS = (
    ("clarity","Were lesson explanations clear?"),
    ("practice","Did you get useful opportunities to practise?"),
    ("support","Could you ask for help when needed?"),
)
ANSWERS = {1:"Not yet",2:"Sometimes",3:"Usually",0:"Prefer not to answer"}
STAFF = ("admin","teacher","partner")
ROLES = STAFF + ("learner",)
MIN_FEEDBACK = 5


def install_quality_assurance(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    School, Member, Enrollment, LC, Schedule, SA, Booking, Assignment, PA, CP, CT, Audit = (
        m[k] for k in ("PartnerSchool","PartnerMember","Enrollment","LearnerClass","ScheduleEntry",
                       "ScheduledLessonAttendance","SpecialistRequest","SpecialistAssignment","PartnerLessonAttendance",
                       "CurriculumPlan","CurriculumTopic","Audit"))
    routing = app.extensions["ageb_class_routing"]

    class QualityReview(db.Model):
        __tablename__ = "quality_review"
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), index=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), index=True)
        grade = db.Column(db.String(12), nullable=False)
        title = db.Column(db.String(150), nullable=False)
        starts = db.Column(db.Date, nullable=False)
        ends = db.Column(db.Date, nullable=False)
        feedback_until = db.Column(db.Date)
        feedback_closed = db.Column(db.DateTime)
        status = db.Column(db.String(12), nullable=False, default="draft", index=True)
        ratings = db.Column(db.Text, nullable=False, default="{}")
        strengths = db.Column(db.String(1500), nullable=False, default="")
        evidence_notes = db.Column(db.String(2000), nullable=False, default="")
        recommendation = db.Column(db.String(1500), nullable=False, default="")
        admin_note = db.Column(db.String(500), nullable=False, default="")
        snapshot = db.Column(db.Text, nullable=False, default="{}")
        created = db.Column(db.DateTime, nullable=False, default=now)
        published = db.Column(db.DateTime)
        room = db.relationship(Classroom)
        school = db.relationship(School)
        __table_args__ = (
            db.CheckConstraint("(room_id IS NOT NULL AND school_id IS NULL) OR (room_id IS NULL AND school_id IS NOT NULL)",name="quality_one_scope"),
            db.UniqueConstraint("room_id","grade","starts","ends"),
            db.UniqueConstraint("school_id","grade","starts","ends"),
        )

    class QualityAction(db.Model):
        __tablename__ = "quality_action"
        id = db.Column(db.Integer, primary_key=True)
        review_id = db.Column(db.Integer, db.ForeignKey("quality_review.id",ondelete="CASCADE"), nullable=False,index=True)
        title = db.Column(db.String(150),nullable=False)
        steps = db.Column(db.String(1000),nullable=False)
        responsible = db.Column(db.String(100),nullable=False)
        due = db.Column(db.Date,nullable=False)
        status = db.Column(db.String(12),nullable=False,default="open")
        progress = db.Column(db.String(1000),nullable=False,default="")
        verification = db.Column(db.String(500),nullable=False,default="")
        updated = db.Column(db.DateTime,nullable=False,default=now)

    class QualityFeedback(db.Model):
        __tablename__ = "quality_feedback"
        review_id = db.Column(db.Integer,db.ForeignKey("quality_review.id",ondelete="CASCADE"),primary_key=True)
        learner_id = db.Column(db.Integer,db.ForeignKey("user.id",ondelete="CASCADE"),primary_key=True,index=True)
        clarity = db.Column(db.Integer,nullable=False)
        practice = db.Column(db.Integer,nullable=False)
        support = db.Column(db.Integer,nullable=False)
        __table_args__ = tuple(db.CheckConstraint(f"{k} BETWEEN 0 AND 3",name=f"quality_feedback_{k}_range") for k,_ in QUESTIONS)

    m.update(QualityReview=QualityReview,QualityAction=QualityAction,QualityFeedback=QualityFeedback)
    R,A,F = QualityReview, QualityAction, QualityFeedback

    def clean(key,limit,required=True):
        v=request.form.get(key,"").strip()
        if len(v)>limit or (required and not v):abort(400,description=f"Enter a valid {key.replace('_',' ')}.")
        return v

    def number(key,low=1,high=2147483647,source=None):
        source=request.form if source is None else source
        v=source.get(key,type=int)
        if v is None or not low<=v<=high:abort(400,description=f"Choose a valid {key.replace('_',' ')}.")
        return v

    def confirm():
        if request.form.get("confirm")!="yes":abort(400,description="Confirm the proposed action.")

    def pm():
        return app.extensions["ageb_specialist_ops"]["membership"]() if current_user.role=="partner" else None

    def scope_active(r):
        if r.room:
            return (routing["room_grade"](r.room_id) or "")==r.grade and (r.room.level not in LEVEL_COURSE or r.grade in CLASS_NAMES)
        return bool(r.school and r.school.status=="approved")

    def may_manage(r,member):
        if current_user.role=="admin": return True
        if r.room:return current_user.role=="teacher" and r.room.created_by_id==current_user.id
        return bool(member and member.role=="coordinator" and member.school_id==r.school_id)

    def may_read(r,member):
        if current_user.role=="admin":return True
        if not scope_active(r):return False
        if may_manage(r,member):return True
        return bool(r.school_id and member and member.role=="teacher" and member.school_id==r.school_id and
                    member.grade==r.grade and r.status=="approved")

    def eligible_learners(r):
        q=User.query.filter(User.active.is_(True),User.approved.is_(True))
        if r.room:
            q=q.join(Enrollment,Enrollment.learner_id==User.id).filter(User.role=="learner",Enrollment.room_id==r.room_id)
            if r.room.level in LEVEL_COURSE:q=q.join(LC,LC.user_id==User.id).filter(LC.confirmed==r.grade)
            return q
        return q.join(Member,Member.user_id==User.id).filter(User.role=="partner",Member.role=="learner",
                     Member.active.is_(True),Member.school_id==r.school_id,Member.grade==r.grade)

    def feedback_open(r):
        return bool(scope_active(r) and r.feedback_until and not r.feedback_closed and r.feedback_until>=local_today() and r.status in ("draft","submitted"))

    def eligible_feedback(r,member):
        if not feedback_open(r):return False
        if current_user.role=="learner" and not r.room_id:return False
        if current_user.role=="partner" and not (member and member.role=="learner" and r.school_id==member.school_id and r.grade==member.grade):return False
        return eligible_learners(r).filter(User.id==current_user.id).first() is not None

    def get_review(rid, member, write=False):
        r=db.get_or_404(R,rid)
        if not may_read(r,member):abort(404)
        if write:
            if not may_manage(r,member):abort(403)
            if r.school_id:
                School.query.filter_by(id=r.school_id).populate_existing().with_for_update().first_or_404()
                if current_user.role=="partner":member=pm()
            r=R.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
            if not may_manage(r,member) or not scope_active(r):abort(403)
        return r

    def choices(member):
        rooms=[]
        if current_user.role in ("admin","teacher"):
            q=Classroom.query if current_user.role=="admin" else Classroom.query.filter_by(created_by_id=current_user.id)
            rooms=[r for r in q.order_by(Classroom.name) if r.level not in LEVEL_COURSE or routing["room_grade"](r.id) in CLASS_NAMES]
        schools=School.query.filter_by(status="approved").order_by(School.name).all() if current_user.role=="admin" else [member.school] if member and member.role=="coordinator" else []
        return rooms,schools

    def staff_query(member):
        if current_user.role=="admin":return R.query
        if current_user.role=="teacher":return R.query.filter(R.room_id.in_(db.session.query(Classroom.id).filter_by(created_by_id=current_user.id)))
        q=R.query.filter_by(school_id=member.school_id)
        if member.role=="teacher":q=q.filter_by(grade=member.grade,status="approved")
        return q

    def feedback_summary(r):
        # Never show live individual choices, timestamps, voter names, or raw responses.
        total=F.query.filter_by(review_id=r.id).count()
        if total<MIN_FEEDBACK:return {"available":False}
        result={}
        for key,label in QUESTIONS:
            column=getattr(F,key)
            n,positive=db.session.query(db.func.count(column),db.func.sum(db.case((column==3,1),else_=0))).filter(
                F.review_id==r.id,column>0).one()
            # Suppress each question independently when fewer than five answered it.
            result[key]={"responded":n,"usually":round(100*positive/n)} if n>=MIN_FEEDBACK else None
        return {"available":True,"questions":result}

    def evidence(r):
        today=local_today()
        local=datetime.now(EAT)
        end=min(r.ends,today)
        if r.room:
            scheduled=Schedule.query.filter(Schedule.room_id==r.room_id,Schedule.day.between(r.starts,end),
                         db.or_(Schedule.day<today,Schedule.end_time<=local.time().replace(tzinfo=None)))
            cancelled=scheduled.filter_by(cancelled=True).count()
            ids=scheduled.filter_by(cancelled=False).with_entities(Schedule.id)
            periods=ids.count()
            recorded=db.session.query(db.func.count(db.distinct(SA.schedule_id))).filter(SA.schedule_id.in_(ids.statement),
                        SA.status.in_(("Present","Late","Absent","Excused")),SA.recorded_at<=now()).scalar()
            delivery=None
        else:
            bookings=Booking.query.filter(Booking.school_id==r.school_id,Booking.grade==r.grade,
                      Booking.starts>=utc_boundary(r.starts),Booking.ends<utc_boundary(end+timedelta(days=1)),Booking.ends<=now())
            cancelled=bookings.filter_by(status="cancelled").count()
            ids=bookings.filter(Booking.status=="assigned").with_entities(Booking.id)
            periods=ids.count()
            delivered=db.session.query(Assignment.request_id).filter(Assignment.request_id.in_(ids.statement),
                       Assignment.status=="delivered")
            delivery=delivered.count()
            recorded=db.session.query(db.func.count(db.distinct(PA.request_id))).filter(PA.request_id.in_(delivered.statement),
                       PA.status.in_(("Present","Late","Absent","Excused")),PA.recorded_at<=now()).scalar()
        plans=CP.query.filter(CP.status=="approved",CP.grade==r.grade,CP.starts<=end,CP.ends>=r.starts)
        if r.room:plans=plans.filter_by(room_id=r.room_id,subject_key=" ".join(r.room.subject.split()).casefold())
        else:plans=plans.filter_by(school_id=r.school_id)
        plan_count=plans.count()
        topics=CT.query.filter(CT.plan_id.in_(plans.with_entities(CP.id).statement))
        count=topics.count()
        covered=topics.filter(CT.covered_at.is_not(None),CT.covered_at<utc_boundary(end+timedelta(days=1)),CT.covered_at<=now()).count()
        prompts=[]
        if periods and recorded<periods:prompts.append("Review periods with no recorded attendance. Missing records are not proof that teaching failed.")
        if delivery is not None and delivery<periods:prompts.append("Review ended specialist bookings without confirmed delivery.")
        if cancelled:prompts.append("Review cancellations and any replacement arrangements.")
        if not plan_count:prompts.append("Check whether applicable approved curriculum schemes are available.")
        elif covered<count:prompts.append("Review remaining curriculum topics against the actual term plan; this is not an overdue-topic calculation.")
        return dict(periods=periods,cancelled=cancelled,recorded=recorded,delivery=delivery,plans=plan_count,
                    topics=count,covered=covered,prompts=prompts,as_of=now().isoformat()+"Z")

    def data(r):
        if r.status=="approved":
            return json.loads(r.snapshot or "{}")
        result=evidence(r)
        # A closed questionnaire is only aggregated once when approved; prevent differencing while collecting.
        result["feedback"]=None
        return result

    def audit(message):
        db.session.add(Audit(actor_id=current_user.id,action=message))

    def done(r,message):
        db.session.commit();flash(message,"success")
        return redirect(url_for("partner_quality_review",rid=r.id))

    @app.get("/quality-assurance")
    @roles_required(*ROLES)
    def partner_quality():
        member=pm()
        learner=current_user.role=="learner" or bool(member and member.role=="learner")
        if learner:
            q=R.query.filter(R.feedback_until>=local_today(),R.status.in_(("draft","submitted")))
            if current_user.role=="learner":
                q=q.filter(R.room_id.in_(db.session.query(Enrollment.room_id).filter_by(learner_id=current_user.id)))
            else:q=q.filter_by(school_id=member.school_id,grade=member.grade)
            rows=[r for r in q.order_by(R.feedback_until,R.id).all() if eligible_feedback(r,member)]
            votes={r.review_id for r in F.query.filter(F.review_id.in_([r.id for r in rows]),F.learner_id==current_user.id).all()}
            return render_template("quality_feedback_list.html",rows=rows,votes=votes)
        rooms,schools=choices(member)
        q=staff_query(member)
        room=request.args.get("room","");school=request.args.get("school","")
        if room and school:abort(400)
        if room:q=q.filter_by(room_id=number("room",source=request.args))
        if school:q=q.filter_by(school_id=number("school",source=request.args))
        status=request.args.get("status","")
        if status:
            if status not in ("draft","submitted","approved"):abort(400)
            q=q.filter_by(status=status)
        page=number("page",source=request.args) if request.args.get("page") else 1
        raw=q.order_by(R.created.desc(),R.id.desc()).offset((page-1)*30).limit(31).all()
        rows=[r for r in raw[:30] if may_read(r,member)]
        return render_template("quality_index.html",rows=rows,more=len(raw)>30,page=page,
                    rooms=rooms,schools=schools,grades=CLASS_NAMES,show_create=bool(rooms or schools),
                    today=local_today(),selected_room=room,selected_school=school,status=status)

    @app.post("/quality-assurance/create")
    @roles_required(*STAFF)
    def partner_quality_create():
        member=pm();confirm()
        rid=request.form.get("room","");sid=request.form.get("school","")
        if bool(rid)==bool(sid):abort(400,description="Choose exactly one classroom or partner school.")
        room=school=None
        if rid:
            room=db.get_or_404(Classroom,number("room"))
            grade=routing["room_grade"](room.id) or ""
        else:
            school=School.query.filter_by(id=number("school"),status="approved").populate_existing().with_for_update().first_or_404()
            if current_user.role=="partner":member=pm()
            grade=request.form.get("grade","")
            if grade not in CLASS_NAMES:abort(400,description="Choose an exact partner class.")
        r=R(room=room,school=school,grade=grade)
        # Assign FK values before validation (relationships also used by scope checks).
        r.room_id=room.id if room else None;r.school_id=school.id if school else None
        if not may_manage(r,member) or not scope_active(r):abort(403)
        today=local_today()
        r.title=clean("title",150)
        r.starts=parse_day(request.form.get("starts"),"review start")
        r.ends=parse_day(request.form.get("ends"),"review end")
        if not today-timedelta(days=365)<=r.starts<=r.ends<=today or (r.ends-r.starts).days>120:
            abort(400,description="Choose a past or current review window of at most 121 days within the last year.")
        if request.form.get("feedback_until"):
            r.feedback_until=parse_day(request.form.get("feedback_until"),"feedback closing date")
            if not today<=r.feedback_until<=today+timedelta(days=60):abort(400,description="Feedback must close within 60 days.")
        db.session.add(r)
        try:
            db.session.flush();audit(f"Created quality review {r.id}")
            return done(r,"Quality review draft created.")
        except IntegrityError:
            db.session.rollback();abort(400,description="A review already exists for this scope and date window.")

    @app.get("/quality-assurance/<int:rid>")
    @roles_required(*STAFF)
    def partner_quality_review(rid):
        member=pm();r=get_review(rid,member)
        actions=A.query.filter_by(review_id=r.id).order_by(A.due,A.id).all()
        return render_template("quality_review.html",r=r,criteria=CRITERIA,ratings=RATINGS,current=json.loads(r.ratings),
             questions=QUESTIONS,results=data(r),actions=actions,today=local_today(),feedback_open=feedback_open(r),
             manageable=may_manage(r,member) and scope_active(r),admin=current_user.role=="admin")

    @app.post("/quality-assurance/<int:rid>/review")
    @roles_required(*STAFF)
    def partner_quality_update(rid):
        member=pm();r=get_review(rid,member,True);confirm()
        action=request.form.get("action")
        if r.status=="draft" and action in ("save","submit"):
            values={k:number(k,0,3) for k,_ in CRITERIA}
            r.ratings=json.dumps(values)
            r.strengths=clean("strengths",1500,False)
            r.evidence_notes=clean("evidence_notes",2000,action=="submit")
            r.recommendation=clean("recommendation",1500,action=="submit")
            if action=="submit":
                if not any(values.values()):abort(400,description="Assess at least one criterion before submitting.")
                r.status="submitted";r.admin_note=""
        elif action=="close_feedback" and feedback_open(r):
            r.feedback_closed=now()
        elif action=="revise" and r.status=="approved" and current_user.role=="admin":
            r.admin_note=clean("admin_note",500);r.status="draft";r.published=None
            # Never reopen the questionnaire; retain the first released aggregate.
        elif action=="return" and r.status=="submitted" and current_user.role=="admin":
            r.admin_note=clean("admin_note",500);r.status="draft"
        elif action=="approve" and r.status=="submitted" and current_user.role=="admin":
            if feedback_open(r):abort(400,description="Wait until the questionnaire has closed before publication.")
            snapshot=evidence(r)
            previous=json.loads(r.snapshot or "{}")
            snapshot["feedback"]=previous["feedback"] if "feedback" in previous else feedback_summary(r) if r.feedback_until else None
            if r.feedback_until and not r.feedback_closed:r.feedback_closed=now()
            r.snapshot=json.dumps(snapshot);r.status="approved";r.published=now()
        else:abort(400,description="This review action is not permitted in its current state.")
        audit(f"Quality review {rid}: {action}")
        return done(r,"Quality review updated.")

    @app.post("/quality-assurance/<int:rid>/actions")
    @roles_required(*STAFF)
    def partner_quality_action_create(rid):
        member=pm();r=get_review(rid,member,True);confirm()
        if r.status not in ("draft","approved"):abort(400)
        if A.query.filter_by(review_id=rid).count()>=40:abort(400,description="A review supports up to 40 improvement actions.")
        due=parse_day(request.form.get("due"),"action deadline")
        if not local_today()<=due<=local_today()+timedelta(days=365):abort(400,description="Choose a deadline within one year.")
        a=A(review_id=rid,title=clean("title",150),steps=clean("steps",1000),responsible=clean("responsible",100),due=due)
        db.session.add(a);audit(f"Added quality improvement action to review {rid}")
        return done(r,"Improvement action saved.")

    @app.post("/quality-assurance/<int:rid>/actions/<int:aid>")
    @roles_required(*STAFF)
    def partner_quality_action_update(rid,aid):
        member=pm();r=get_review(rid,member,True);confirm()
        a=A.query.filter_by(review_id=rid,id=aid).populate_existing().with_for_update().first_or_404()
        action=request.form.get("action")
        if r.status=="draft" and action=="remove" and a.status=="open":
            db.session.delete(a)
        elif r.status=="approved":
            if action=="progress" and a.status in ("open","in_progress"):
                a.progress=clean("progress",1000);a.status="in_progress"
            elif action=="complete" and a.status in ("open","in_progress"):
                a.progress=clean("progress",1000);a.status="completed"
            elif action=="verify" and a.status=="completed" and current_user.role=="admin":
                a.verification=clean("verification",500);a.status="verified"
            elif action=="reopen" and a.status in ("completed","verified") and current_user.role=="admin":
                a.verification=clean("verification",500);a.status="in_progress"
            else:abort(400)
            a.updated=now()
        else:abort(400)
        audit(f"Quality improvement action {aid}: {action}")
        return done(r,"Improvement action updated.")

    @app.route("/quality-assurance/<int:rid>/feedback",methods=["GET","POST"])
    @roles_required("learner","partner")
    def partner_quality_feedback(rid):
        member=pm();r=db.get_or_404(R,rid)
        if request.method=="POST":
            # Same lock ordering as partner membership changes, then learner then review.
            if r.school_id:School.query.filter_by(id=r.school_id).populate_existing().with_for_update().first_or_404()
            User.query.filter_by(id=current_user.id).populate_existing().with_for_update().first_or_404()
            if current_user.role=="partner":member=pm()
            r=R.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
        if not eligible_feedback(r,member):abort(404)
        prior=db.session.get(F,(rid,current_user.id))
        if request.method=="POST":
            confirm()
            if prior:abort(400,description="Feedback has already been submitted.")
            answers={k:number(k,0,3) for k,_ in QUESTIONS}
            if not any(answers.values()):abort(400,description="Answer at least one question or skip this optional survey.")
            db.session.add(F(review_id=rid,learner_id=current_user.id,**answers))
            try:db.session.commit()
            except IntegrityError:db.session.rollback();abort(400,description="Feedback has already been submitted.")
            flash("Thank you. Your feedback was recorded confidentially.","success")
            return redirect(url_for("partner_quality"))
        return render_template("quality_feedback.html",r=r,prior=bool(prior),questions=QUESTIONS,answers=ANSWERS)
