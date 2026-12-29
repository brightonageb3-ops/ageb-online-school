"""Stage 21C: advisory academic support and human-reviewed interventions."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT, local_today, parse_day, utc_boundary
from class_routing import CLASS_NAMES, LEVEL_COURSE
from communication_centre import notification_key
from parent_scope import linked_children, selected_child
from school_partnerships import now

ROLES = ("admin", "teacher", "learner", "parent", "partner")
STAFF = ("admin", "teacher", "partner")


def summarize(rows, attendance, source, partner=False):
    """Heuristics for discussion, not a pass/fail or eligibility decision."""
    today = local_today()
    split = today - timedelta(days=29)
    recent = [r for r in rows if r["day"] >= split]
    prior = [r for r in rows if r["day"] < split]

    def score(values):
        maximum = sum(r["total"] for r in values)
        return round(100 * sum(r["mark"] for r in values) / maximum, 1) if maximum else None

    a, b = score(recent), score(prior)
    delta = round(a-b, 1) if len(recent) >= 2 and len(prior) >= 2 else None
    signals = []
    if len(recent) >= 2 and a < 50:
        signals.append("Review recent learning results")
    if delta is not None and delta <= -10:
        signals.append("Review a decline between the two periods")
    absent = attendance.get("Absent", 0)
    if absent >= 2:
        signals.append("Check in about recorded absences")
    strength = "Recent results suggest a strength; review the work with the learner." if len(recent)>=2 and a>=80 else None
    return dict(recent=a, prior=b, recent_n=len(recent), prior_n=len(prior), change=delta,
                signals=signals, strength=strength, attendance=attendance, source=source,
                absent=absent, recorded=sum(attendance.values()), partner=partner,
                candidates=[r for r in recent if 100*r["mark"]/r["total"] < 60][:8],
                strong=[r for r in recent if 100*r["mark"]/r["total"] >= 80][:8],
                start=split, end=today, prior_start=split-timedelta(days=30),
                prior_end=split-timedelta(days=1))


def install_learner_support(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    (Enrollment, ParentLink, Assessment, Submission, Exam, Attendance, Schedule, SA, School,
     Member, PartnerLesson, Grant, Progress, Booking, Assignment, PA, LearnerClass,
     Audit, CP, CT) = (m[k] for k in ("Enrollment", "ParentLink", "Assessment", "Submission",
     "TimedExam", "Attendance", "ScheduleEntry", "ScheduledLessonAttendance", "PartnerSchool",
     "PartnerMember", "PartnerLesson", "PartnerGrant", "PartnerProgress", "SpecialistRequest",
     "SpecialistAssignment", "PartnerLessonAttendance", "LearnerClass", "Audit",
     "CurriculumPlan", "CurriculumTopic"))
    routing = app.extensions["ageb_class_routing"]

    class SupportPlan(db.Model):
        __tablename__ = "learner_support_plan"
        id = db.Column(db.Integer, primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), index=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), index=True)
        grade = db.Column(db.String(12), nullable=False)
        focus = db.Column(db.String(150), nullable=False)
        goal = db.Column(db.String(1000), nullable=False)
        revision = db.Column(db.String(2000), nullable=False)
        steps = db.Column(db.String(2000), nullable=False)
        family_message = db.Column(db.String(1000), nullable=False)
        private_note = db.Column(db.String(1000), nullable=False, default="")
        topic_id = db.Column(db.Integer, db.ForeignKey("curriculum_topic.id", ondelete="SET NULL"))
        review_due = db.Column(db.Date, nullable=False)
        session_at = db.Column(db.DateTime)
        session_details = db.Column(db.String(500), nullable=False, default="")
        state = db.Column(db.String(12), nullable=False, default="draft", index=True)
        created = db.Column(db.DateTime, nullable=False, default=now)
        updated = db.Column(db.DateTime, nullable=False, default=now)
        published = db.Column(db.DateTime)
        learner = db.relationship(User)
        room = db.relationship(Classroom)
        school = db.relationship(School)
        __table_args__ = (
            db.CheckConstraint("(room_id IS NOT NULL AND school_id IS NULL) OR (room_id IS NULL AND school_id IS NOT NULL)", name="support_one_scope"),
            db.UniqueConstraint("learner_id", "room_id", "grade"),
            db.UniqueConstraint("learner_id", "school_id", "grade"),
        )

    class SupportReview(db.Model):
        __tablename__ = "learner_support_review"
        id = db.Column(db.Integer, primary_key=True)
        plan_id = db.Column(db.Integer, db.ForeignKey("learner_support_plan.id", ondelete="CASCADE"), nullable=False, index=True)
        created = db.Column(db.DateTime, nullable=False, default=now)
        observation = db.Column(db.String(1200), nullable=False)
        shared = db.Column(db.String(1000), nullable=False, default="")
        recent_percent = db.Column(db.Float)
        marked = db.Column(db.Integer, nullable=False)
        absent = db.Column(db.Integer, nullable=False)
        attendance_records = db.Column(db.Integer, nullable=False)
        attendance_source = db.Column(db.String(40), nullable=False)
        plan = db.relationship(SupportPlan)

    app.jinja_env.filters["support_datetime"] = lambda dt: dt.replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%Y-%m-%dT%H:%M")
    m.update(SupportPlan=SupportPlan, SupportReview=SupportReview)
    P, V = SupportPlan, SupportReview

    def text_field(name, limit, required=True):
        text = request.form.get(name, "").strip()
        if len(text) > limit or (required and not text):
            abort(400, description=f"Enter a valid {name.replace('_', ' ')}.")
        return text

    def id_field(name, source):
        raw = source.get(name, "")
        if raw == "": return None
        if not raw.isascii() or not raw.isdecimal() or len(raw)>10 or not 1<=int(raw)<=2147483647:
            abort(400, description=f"Choose a valid {name}.")
        return int(raw)

    def membership():
        return app.extensions["ageb_specialist_ops"]["membership"]() if current_user.role == "partner" else None

    def manage_scope(room, school, grade, pm):
        if current_user.role == "admin": return True
        if room: return current_user.role == "teacher" and room.created_by_id == current_user.id
        return bool(school and pm and pm.school_id == school.id and
                    (pm.role == "coordinator" or (pm.role == "teacher" and pm.grade == grade)))

    def scope(source, pm, lock=False):
        rid, sid = id_field("room", source), id_field("school", source)
        if bool(rid) == bool(sid):
            abort(400, description="Choose one classroom or partner school.")
        if rid:
            room = db.get_or_404(Classroom, rid)
            grade = routing["room_grade"](rid) or ""
            if room.level in LEVEL_COURSE and grade not in CLASS_NAMES:
                abort(400, description="Assign the classroom's exact class before planning learner support.")
            if not manage_scope(room, None, grade, pm): abort(403)
            return room, None, grade
        q = School.query.filter_by(id=sid, status="approved")
        if lock: q = q.populate_existing().with_for_update()
        school = q.first_or_404()
        grade = source.get("grade","")
        if grade not in CLASS_NAMES: abort(400, description="Select the exact partner class.")
        if pm and lock: pm = membership()
        if not manage_scope(None, school, grade, pm): abort(403)
        return None, school, grade

    def roster(room, school, grade):
        q = User.query.filter(User.active.is_(True), User.approved.is_(True))
        if room:
            q = q.join(Enrollment, Enrollment.learner_id==User.id).filter(Enrollment.room_id==room.id, User.role=="learner")
            if room.level in LEVEL_COURSE:
                q = q.join(LearnerClass, LearnerClass.user_id==User.id).filter(LearnerClass.confirmed==grade)
            return q
        return q.join(Member, Member.user_id==User.id).filter(User.role=="partner", Member.role=="learner",
            Member.active.is_(True), Member.school_id==school.id, Member.grade==grade)

    def current_context(p):
        if p.room:
            grade = routing["room_grade"](p.room_id) or ""
            if grade != p.grade or (p.room.level in LEVEL_COURSE and grade not in CLASS_NAMES): return False
        elif not p.school or p.school.status != "approved":
            return False
        return roster(p.room,p.school,p.grade).filter(User.id==p.learner_id).first() is not None

    def staff_access(p, pm):
        return manage_scope(p.room,p.school,p.grade,pm)

    def can_read(p, pm, child_ids=None):
        if current_user.role == "admin": return True
        if not current_context(p): return False
        if staff_access(p,pm): return True
        if p.state not in ("active","closed") or not p.published: return False
        if p.room:
            if current_user.role == "learner": return p.learner_id==current_user.id
            if current_user.role == "parent":
                return p.learner_id in child_ids if child_ids is not None else bool(db.session.get(ParentLink,(current_user.id,p.learner_id)))
        return bool(pm and pm.role=="learner" and pm.user_id==p.learner_id and pm.school_id==p.school_id and pm.grade==p.grade)

    def get_plan(pid, write=False):
        pm=membership()
        p=db.get_or_404(P,pid)
        if not can_read(p,pm): abort(404)
        if write:
            if not staff_access(p,pm): abort(403)
            if p.school_id:
                School.query.filter_by(id=p.school_id).populate_existing().with_for_update().first_or_404()
                if current_user.role=="partner": pm=membership()
            User.query.filter_by(id=p.learner_id).populate_existing().with_for_update().first_or_404()
            p=P.query.filter_by(id=pid).populate_existing().with_for_update().first_or_404()
            if not staff_access(p,pm) or not current_context(p):
                abort(400, description="The learner is no longer in this active class or school.")
        return p,pm

    def evidence(room, school, grade, ids):
        # Two equal 30-day windows; only released, valid recorded marks/practice results.
        start=local_today()-timedelta(days=59)
        recent_start=local_today()-timedelta(days=29)
        today=local_today()
        rows=defaultdict(list)
        attended=defaultdict(Counter)
        daily=defaultdict(Counter)
        if room:
            q=(db.session.query(Submission.learner_id, Assessment.title, Assessment.due, Submission.mark, Assessment.total)
               .join(Assessment, Assessment.id==Submission.assessment_id)
               .outerjoin(Exam, Exam.assessment_id==Assessment.id)
               .filter(Submission.learner_id.in_(ids), Assessment.room_id==room.id,
                       Assessment.due.between(start,today), Submission.submitted<=now(), Assessment.total>0,
                       Submission.mark.is_not(None), Submission.mark>=0, Submission.mark<=Assessment.total,
                       db.or_(Assessment.kind!="Timed exam", Exam.released_at.is_not(None)))
               .order_by(Assessment.due.desc(),Assessment.id.desc()))
            for uid,title,day,mark,total in q:
                rows[uid].append(dict(title=title,subject=room.subject,day=day,mark=mark,total=total))
            local=datetime.now(EAT)
            for uid,status,n in (db.session.query(SA.learner_id,SA.status,db.func.count())
                   .join(Schedule,Schedule.id==SA.schedule_id)
                   .filter(SA.learner_id.in_(ids),Schedule.room_id==room.id,Schedule.cancelled.is_(False),
                           Schedule.day.between(recent_start,today),db.or_(Schedule.day<today,Schedule.end_time<=local.time().replace(tzinfo=None)),
                           SA.status.in_(("Present","Late","Absent","Excused")))
                   .group_by(SA.learner_id,SA.status)):
                attended[uid][status]=n
            for uid,status,n in (db.session.query(Attendance.learner_id,Attendance.status,db.func.count())
                   .filter(Attendance.learner_id.in_(ids),Attendance.room_id==room.id,Attendance.day.between(recent_start,today),
                           Attendance.status.in_(("Present","Late","Absent","Excused")))
                   .group_by(Attendance.learner_id,Attendance.status)):
                daily[uid][status]=n
            return {uid:summarize(rows[uid],attended[uid] if attended[uid] else daily[uid],
                       "Confirmed lesson periods" if attended[uid] else "Recorded daily attendance") for uid in ids}
        q=(db.session.query(Progress.user_id,PartnerLesson.title,PartnerLesson.subject,Progress.completed_at,
                            Progress.quiz_score,Progress.quiz_total)
           .join(PartnerLesson,PartnerLesson.id==Progress.lesson_id)
           .join(Grant,Grant.lesson_id==PartnerLesson.id)
           .outerjoin(Assignment,Assignment.lesson_id==PartnerLesson.id)
           .filter(Progress.user_id.in_(ids),Grant.school_id==school.id,PartnerLesson.archived.is_(False),
                   PartnerLesson.grade.in_(("all",grade)),db.or_(Assignment.request_id.is_(None),Assignment.status!="cancelled"),
                   Progress.completed_at>=utc_boundary(start),Progress.completed_at<=now(),
                   Progress.quiz_total>0,Progress.quiz_score.is_not(None),Progress.quiz_score>=0,
                   Progress.quiz_score<=Progress.quiz_total)
           .order_by(Progress.completed_at.desc(),PartnerLesson.id.desc()))
        for uid,title,subject,stamp,mark,total in q:
            rows[uid].append(dict(title=title,subject=subject,day=stamp.replace(tzinfo=timezone.utc).astimezone(EAT).date(),mark=mark,total=total))
        for uid,status,n in (db.session.query(PA.learner_id,PA.status,db.func.count())
                  .join(Booking,Booking.id==PA.request_id).join(Assignment,Assignment.request_id==Booking.id)
                  .filter(PA.learner_id.in_(ids),Booking.school_id==school.id,Booking.grade==grade,
                          Booking.status=="assigned",Assignment.status=="delivered",
                          Booking.ends>=utc_boundary(recent_start),Booking.ends<=now(),
                          PA.status.in_(("Present","Late","Absent","Excused")))
                  .group_by(PA.learner_id,PA.status)):
            attended[uid][status]=n
        return {uid:summarize(rows[uid],attended[uid],"Coordinator-confirmed periods",True) for uid in ids}

    def topics(room,school,grade):
        q=CP.query.filter_by(status="approved",grade=grade)
        if room:
            q=q.filter_by(room_id=room.id,subject_key=" ".join(room.subject.split()).casefold())
        else:
            q=q.filter_by(school_id=school.id)
        return (CT.query.join(CP,CP.id==CT.plan_id).filter(CP.id.in_(q.with_entities(CP.id).statement))
                .order_by(CP.year.desc(),CP.term.desc(),CP.subject,CT.week,CT.id).limit(250).all())

    def scope_plans(room,school,grade):
        return P.query.filter_by(room_id=room.id if room else None,school_id=school.id if school else None,grade=grade)

    def staff_query(pm):
        if current_user.role=="admin": return P.query
        if current_user.role=="teacher":
            owned=db.session.query(Classroom.id).filter_by(created_by_id=current_user.id)
            return P.query.filter(P.room_id.in_(owned))
        q=P.query.filter_by(school_id=pm.school_id)
        if pm.role=="teacher": q=q.filter_by(grade=pm.grade)
        return q

    def manage_mode(pm):
        return current_user.role in ("admin","teacher") or bool(pm and pm.role in ("coordinator","teacher"))

    def page_num():
        return id_field("page",request.args) or 1

    def review_fields(p):
        p.focus=text_field("focus",150);p.goal=text_field("goal",1000)
        p.revision=text_field("revision",2000);p.steps=text_field("steps",2000)
        p.family_message=text_field("family_message",1000)
        p.private_note=text_field("private_note",1000,False)
        p.review_due=parse_day(request.form.get("review_due"),"review date")
        if not local_today() <= p.review_due <= local_today()+timedelta(days=365):
            abort(400, description="Select a review date within the next year.")
        raw=request.form.get("session_at","")
        if raw:
            try:
                dt=datetime.fromisoformat(raw)
                if dt.tzinfo or dt.second or dt.microsecond or not local_today()-timedelta(days=365)<=dt.date()<=local_today()+timedelta(days=365):
                    raise ValueError()
            except ValueError: abort(400,description="Select a valid East Africa Time support session within one year.")
            p.session_at=dt.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)
            p.session_details=text_field("session_details",500)
        else:
            p.session_at=None;p.session_details=""
        tid=id_field("topic_id",request.form)
        if tid is not None and tid not in {t.id for t in topics(p.room,p.school,p.grade)}:
            abort(400,description="Choose a topic from the approved matching curriculum.")
        p.topic_id=tid

    def audit(action):
        db.session.add(Audit(actor_id=current_user.id,action=action))

    def done(p,message):
        db.session.commit();flash(message,"success")
        return redirect(url_for("partner_support_plan",pid=p.id))

    @app.get("/learner-support")
    @roles_required(*ROLES)
    def partner_support():
        pm=membership();today=local_today()
        staff=manage_mode(pm)
        room=school=None; grade=None;rows=[];size=pages=0;page=page_num()
        children,child=selected_child(User,ParentLink)
        child_ids=[child.id] if child else [u.id for u in children]
        rooms=[];schools=[];plans=[]
        if staff:
            if current_user.role in ("admin","teacher"):
                q=Classroom.query if current_user.role=="admin" else Classroom.query.filter_by(created_by_id=current_user.id)
                rooms=[r for r in q.order_by(Classroom.name).all() if r.level not in LEVEL_COURSE or routing["room_grade"](r.id) in CLASS_NAMES]
            schools=School.query.filter_by(status="approved").order_by(School.name).all() if current_user.role=="admin" else [pm.school] if pm else []
            if request.args.get("room") or request.args.get("school"):
                room,school,grade=scope(request.args,pm)
                q=roster(room,school,grade)
                size=q.count();pages=max(1,(size+29)//30)
                if page>pages:abort(404)
                learners=q.order_by(User.full_name,User.id).offset((page-1)*30).limit(30).all()
                ids=[u.id for u in learners]
                found={p.learner_id:p for p in scope_plans(room,school,grade).filter(P.learner_id.in_(ids)).all()}
                data=evidence(room,school,grade,ids)
                rows=[dict(learner=u,summary=data[u.id],plan=found.get(u.id)) for u in learners]
            q=staff_query(pm).order_by(db.case((P.state=="active",0),(P.state=="draft",1),else_=2),P.review_due,P.id)
            plans=[p for p in q.limit(200).all() if can_read(p,pm)]
        else:
            if current_user.role=="parent":q=P.query.filter(P.room_id.is_not(None),P.learner_id.in_(child_ids))
            elif current_user.role=="learner":q=P.query.filter_by(learner_id=current_user.id).filter(P.room_id.is_not(None))
            else:q=P.query.filter_by(learner_id=current_user.id,school_id=pm.school_id,grade=pm.grade)
            plans=[p for p in q.filter(P.state.in_(("active","closed"))).order_by(P.updated.desc()).all() if can_read(p,pm,child_ids=child_ids)]
        return render_template("support_index.html", staff=staff,rooms=rooms,schools=schools,room=room,school=school,
            grade=grade,grades=CLASS_NAMES,pm=pm,plans=plans,rows=rows,children=children,child=child,today=today,
            page=page,pages=pages,size=size)

    @app.route("/learner-support/new/<int:uid>",methods=["GET","POST"])
    @roles_required(*STAFF)
    def partner_support_new(uid):
        pm=membership()
        room,school,grade=scope(request.args,pm,request.method=="POST")
        if request.method=="POST":
            User.query.filter_by(id=uid).populate_existing().with_for_update().first_or_404()
        user=roster(room,school,grade).filter(User.id==uid).first_or_404()
        p=scope_plans(room,school,grade).filter_by(learner_id=uid).first()
        if p: return redirect(url_for("partner_support_plan",pid=p.id))
        if request.method=="POST":
            p=P(learner_id=uid,room=room,school=school,grade=grade)
            review_fields(p);db.session.add(p)
            try:
                db.session.flush();audit(f"Created learner support draft {p.id}")
                return done(p,"Private draft saved. Share it only after reviewing the proposed support.")
            except IntegrityError:
                db.session.rollback()
                abort(400,description="A support plan already exists. Reload to open it.")
        return render_template("support_plan.html", p=None, learner=user,room=room,school=school,grade=grade,
                    staff=True,active=True,summary=evidence(room,school,grade,[uid])[uid],topics=topics(room,school,grade),
                    reviews=[],today=local_today(),new=True,selected_topic=None)

    @app.get("/learner-support/<int:pid>")
    @roles_required(*ROLES)
    def partner_support_plan(pid):
        p,pm=get_plan(pid)
        staff=staff_access(p,pm)
        active=current_context(p)
        reviews=V.query.filter_by(plan_id=pid).order_by(V.created.desc(),V.id.desc())
        if not staff:reviews=reviews.filter(V.shared!="")
        opts=topics(p.room,p.school,p.grade) if active else []
        selected=next((t for t in opts if t.id==p.topic_id),None)
        return render_template("support_plan.html",p=p,learner=p.learner,room=p.room,school=p.school,grade=p.grade,
            staff=staff,active=active,summary=evidence(p.room,p.school,p.grade,[p.learner_id])[p.learner_id] if staff and active else None,
            topics=opts if staff else [],selected_topic=selected,reviews=reviews.limit(100).all(),today=local_today(),new=False)

    @app.post("/learner-support/<int:pid>/update")
    @roles_required(*STAFF)
    def partner_support_update(pid):
        p,_=get_plan(pid,True)
        action=request.form.get("action")
        if request.form.get("confirm")!="yes":abort(400,description="Confirm the support-plan action.")
        if action=="save" and p.state in ("draft","active"):
            review_fields(p)
            if p.state=="active":p.published=now()
        elif action=="publish" and p.state=="draft":
            review_fields(p);p.state="active";p.published=now()
        elif action=="close" and p.state=="active":
            p.state="closed";p.published=now()
        elif action=="withdraw" and p.state in ("active","closed"):
            p.state="withdrawn";p.published=None
        elif action=="reopen" and p.state in ("closed","withdrawn"):
            p.state="draft";p.published=None
        else:abort(400,description="This action is not available for the current plan status.")
        p.updated=now();audit(f"Learner support plan {pid}: {action}")
        return done(p,"Support plan updated.")

    @app.post("/learner-support/<int:pid>/review")
    @roles_required(*STAFF)
    def partner_support_review(pid):
        p,_=get_plan(pid,True)
        if p.state!="active" or request.form.get("confirm")!="yes":abort(400)
        shared=text_field("shared",1000,False)
        if shared and request.form.get("share")!="yes":
            abort(400,description="Explicitly confirm before sharing a review with the learner and linked parents.")
        due=parse_day(request.form.get("review_due"),"next review date")
        if not local_today()<=due<=local_today()+timedelta(days=365):abort(400)
        e=evidence(p.room,p.school,p.grade,[p.learner_id])[p.learner_id]
        db.session.add(V(plan_id=pid,observation=text_field("observation",1200),shared=shared,recent_percent=e["recent"],
                        marked=e["recent_n"],absent=e["absent"],attendance_records=e["recorded"],attendance_source=e["source"]))
        p.review_due=due;p.updated=now()
        if shared:p.published=now()
        audit(f"Recorded learner support review {pid}")
        return done(p,"Review recorded." + (" Shared update is available in the learner portal." if shared else ""))

    def notifications():
        role=current_user.role
        if role not in ("learner","parent"):return []
        ids=[current_user.id] if role=="learner" else [u.id for u in linked_children(User,ParentLink)]
        q=P.query.filter(P.room_id.is_not(None),P.learner_id.in_(ids),P.state.in_(("active","closed")),
                         P.published>=now()-timedelta(days=30)).order_by(P.published.desc())
        items=[]
        for p in q.limit(40):
            if not can_read(p,None,child_ids=ids):continue
            items.append(dict(kind="support",key=notification_key("support",p.id,p.published),
                  title="Learning support plan updated",detail=(p.learner.full_name+" · " if role=="parent" else "")+p.room.name+" · View the teacher's shared plan.",
                  when=p.published,url=url_for("partner_support_plan",pid=p.id),urgent=False))
        return items
    app.extensions["ageb_support_notifications"]=notifications
