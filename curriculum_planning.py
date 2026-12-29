"""Stage 21B: staff-approved curricula, weekly schemes and evidence-linked coverage."""
from datetime import datetime, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT, local_today, parse_day
from class_routing import CLASS_NAMES
from parent_scope import selected_child
from school_partnerships import now


def install_curriculum_planning(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    School, Member, Booking, Assignment, Schedule, Audit, ParentLink = (
        m[k] for k in ("PartnerSchool", "PartnerMember", "SpecialistRequest",
                       "SpecialistAssignment", "ScheduleEntry", "Audit", "ParentLink"))
    routing = app.extensions["ageb_class_routing"]
    roles = ("admin", "teacher", "learner", "parent", "partner")

    class CurriculumPlan(db.Model):
        __tablename__ = "curriculum_plan"
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), index=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), index=True)
        grade = db.Column(db.String(12), nullable=False)
        subject = db.Column(db.String(100), nullable=False)
        subject_key = db.Column(db.String(400), nullable=False)
        year = db.Column(db.Integer, nullable=False)
        term = db.Column(db.Integer, nullable=False)
        starts = db.Column(db.Date, nullable=False)
        ends = db.Column(db.Date, nullable=False)
        source = db.Column(db.String(250), nullable=False)
        status = db.Column(db.String(12), nullable=False, default="draft")
        review_notes = db.Column(db.String(500), nullable=False, default="")
        room = db.relationship(Classroom)
        school = db.relationship(School)
        __table_args__ = (
            db.CheckConstraint("(room_id IS NOT NULL AND school_id IS NULL) OR (room_id IS NULL AND school_id IS NOT NULL)", name="curriculum_one_scope"),
            db.UniqueConstraint("room_id", "year", "term"),
            db.UniqueConstraint("school_id", "grade", "subject_key", "year", "term"),
        )

    class CurriculumTopic(db.Model):
        __tablename__ = "curriculum_topic"
        id = db.Column(db.Integer, primary_key=True)
        plan_id = db.Column(db.Integer, db.ForeignKey("curriculum_plan.id"), nullable=False, index=True)
        week = db.Column(db.Integer, nullable=False)
        title = db.Column(db.String(150), nullable=False)
        subtopic = db.Column(db.String(150), nullable=False, default="")
        objectives = db.Column(db.Text, nullable=False)
        activities = db.Column(db.Text, nullable=False)
        materials = db.Column(db.Text, nullable=False, default="")
        assessment = db.Column(db.Text, nullable=False)
        plan = db.relationship(CurriculumPlan)
        schedule_id = db.Column(db.Integer, db.ForeignKey("schedule_entry.id"), index=True)
        booking_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), index=True)
        covered_at = db.Column(db.DateTime)
        __table_args__ = (db.CheckConstraint("schedule_id IS NULL OR booking_id IS NULL", name="curriculum_one_period"),)

    m.update(CurriculumPlan=CurriculumPlan, CurriculumTopic=CurriculumTopic)
    P, T = CurriculumPlan, CurriculumTopic

    def clean(name, length, required=True):
        value = request.form.get(name, "").strip()
        if len(value) > length or (required and not value):
            abort(400, description=f"Enter a valid {name.replace('_', ' ')}.")
        return value

    def number(name, low=1, high=2147483647):
        value = request.form.get(name, type=int)
        if value is None or not low <= value <= high:
            abort(400, description=f"Choose a valid {name.replace('_', ' ')}.")
        return value

    def key(subject):
        return " ".join(subject.split()).casefold()

    def member():
        return app.extensions["ageb_specialist_ops"]["membership"]()

    def matches_room(p):
        return bool(p.room and routing["room_grade"](p.room_id) == p.grade and key(p.room.subject) == p.subject_key)

    def manage(p, pm=None):
        if current_user.role == "admin":
            return True
        if current_user.role == "teacher":
            return bool(p.room and p.room.created_by_id == current_user.id)
        return bool(pm and pm.role == "coordinator" and p.school_id == pm.school_id)

    def matching_assignment(p, pm=None):
        if not p.school_id or p.school.status != "approved":
            return False
        q = (Assignment.query.join(Booking, Booking.id == Assignment.request_id)
             .filter(Booking.school_id == p.school_id, Booking.grade == p.grade,
                     Booking.status == "assigned", Assignment.teacher_id == current_user.id,
                     Assignment.status.in_(("scheduled", "delivered"))))
        for a in q.all():
            if key(a.booking.subject) != p.subject_key:
                continue
            day = a.booking.starts.replace(tzinfo=timezone.utc).astimezone(EAT).date()
            if p.starts <= day <= p.ends and app.extensions["ageb_specialist_lesson_allowed"](a.lesson_id):
                return True
        return False

    def context():
        children, child = selected_child(User, ParentLink)
        pm = member() if current_user.role == "partner" else None
        room_ids = set()
        if current_user.role in ("parent", "learner"):
            ids = [current_user.id] if current_user.role == "learner" else ([child.id] if child else [u.id for u in children])
            room_ids = {r.id for r in routing["rooms_for_learner_ids"](ids).all()}
        return pm, room_ids, children, child

    def visible(p, pm, room_ids):
        if manage(p, pm):
            return True
        if p.status != "approved":
            return False
        if p.room_id:
            return p.room_id in room_ids and matches_room(p)
        if not p.school or p.school.status != "approved":
            return False
        if pm and pm.school_id == p.school_id and pm.grade == p.grade and pm.role in ("learner", "teacher"):
            return True
        return (current_user.role == "teacher" or (pm and pm.role == "teacher")) and matching_assignment(p, pm)

    def get_plan(pid, mode="read"):
        pm, rooms, _, _ = context()
        q = P.query.filter_by(id=pid)
        if mode != "read":
            q = q.populate_existing().with_for_update()
        p = q.first_or_404()
        if not visible(p, pm, rooms):
            abort(404)
        if mode != "read":
            if not manage(p, pm):
                abort(403)
            if p.school_id:
                School.query.filter_by(id=p.school_id).populate_existing().with_for_update().first_or_404()
                if current_user.role == "partner":
                    member()
                if p.school.status != "approved":
                    abort(400, description="This partner school is not approved.")
            elif not matches_room(p):
                abort(400, description="The classroom class or subject has changed. Review its curriculum with an administrator.")
        return p, pm

    def audit(message):
        db.session.add(Audit(actor_id=current_user.id, action=message))

    def finish(p, message):
        db.session.commit()
        flash(message, "success")
        return redirect(url_for("partner_curriculum_plan", pid=p.id))

    def count(p):
        total = T.query.filter_by(plan_id=p.id).count()
        covered = T.query.filter(T.plan_id == p.id, T.covered_at.is_not(None)).count()
        return covered, total, round(100 * covered / total) if total else 0

    def eligible_periods(p):
        if p.room_id:
            return Schedule.query.filter_by(room_id=p.room_id, cancelled=False).filter(
                Schedule.day >= p.starts, Schedule.day <= p.ends).order_by(Schedule.day, Schedule.start_time).all()
        q = (Booking.query.join(Assignment, Assignment.request_id == Booking.id)
             .filter(Booking.school_id == p.school_id, Booking.grade == p.grade, Booking.status == "assigned",
                     Assignment.status.in_(("scheduled", "delivered"))).order_by(Booking.starts))
        return [b for b in q.all() if key(b.subject) == p.subject_key and
                p.starts <= b.starts.replace(tzinfo=timezone.utc).astimezone(EAT).date() <= p.ends]

    def term_fields():
        year, term = number("year", 2000, 2099), number("term", 1, 3)
        starts, ends = parse_day(request.form.get("starts"), "term start"), parse_day(request.form.get("ends"), "term end")
        if starts.year != year or ends.year != year or ends < starts or (ends - starts).days >= 140:
            abort(400, description="Choose a term of up to 20 weeks within the selected year.")
        return year, term, starts, ends, clean("source", 250)

    @app.get("/curriculum")
    @roles_required(*roles)
    def partner_curriculum():
        pm, room_ids, children, child = context()
        q = P.query
        if current_user.role == "learner" or current_user.role == "parent":
            q = q.filter(P.room_id.in_(room_ids), P.status == "approved")
        elif current_user.role == "teacher":
            owned = db.session.query(Classroom.id).filter_by(created_by_id=current_user.id)
            assigned = db.session.query(Booking.school_id).join(Assignment).filter(Assignment.teacher_id == current_user.id)
            q = q.filter(db.or_(P.room_id.in_(owned), P.school_id.in_(assigned)))
        elif pm:
            if pm.role == "teacher":
                assigned = db.session.query(Booking.school_id).join(Assignment).filter(Assignment.teacher_id == current_user.id)
                q = q.filter(db.or_(P.school_id == pm.school_id, P.school_id.in_(assigned)))
            else:
                q = q.filter_by(school_id=pm.school_id)
        year = request.args.get("year", type=int)
        term = request.args.get("term", type=int)
        room_filter = request.args.get("room", type=int)
        if year is not None: q = q.filter_by(year=year)
        if term is not None: q = q.filter_by(term=term)
        if room_filter is not None: q = q.filter_by(room_id=room_filter)
        plans = [(p, count(p)) for p in q.order_by(P.year.desc(), P.term.desc(), P.grade, P.subject, P.id).all()
                 if visible(p, pm, room_ids)]
        rooms = []
        if current_user.role in ("admin", "teacher"):
            rooms = [r for r in routing["allowed_schedule_rooms"]().order_by(Classroom.name).all() if routing["room_grade"](r.id) in CLASS_NAMES]
        schools = (School.query.filter_by(status="approved").order_by(School.name).all() if current_user.role == "admin"
                   else [pm.school] if pm and pm.role == "coordinator" else [])
        return render_template("curriculum_index.html", plans=plans, rooms=rooms, schools=schools,
                               children=children, child=child, year=year, term=term, today=local_today(), grades=CLASS_NAMES)

    @app.post("/curriculum/create")
    @roles_required("admin", "teacher", "partner")
    def partner_curriculum_create():
        room_id = request.form.get("room_id", type=int)
        school_id = request.form.get("school_id", type=int)
        if bool(room_id) == bool(school_id):
            abort(400, description="Choose exactly one classroom or partner school.")
        if room_id:
            room = db.get_or_404(Classroom, room_id)
            if current_user.role != "admin" and not (current_user.role == "teacher" and room.created_by_id == current_user.id):
                abort(403)
            grade, subject = routing["room_grade"](room.id), room.subject
        else:
            if current_user.role != "admin":
                pm = member()
                if pm.role != "coordinator" or pm.school_id != school_id:
                    abort(403)
            school = School.query.filter_by(id=school_id, status="approved").with_for_update().first_or_404()
            grade, subject = clean("grade", 12), clean("subject", 100)
        if grade not in CLASS_NAMES:
            abort(400, description="Assign an exact school class first.")
        year, term, starts, ends, source = term_fields()
        p = P(room_id=room_id, school_id=school_id, grade=grade, subject=subject, subject_key=key(subject),
              year=year, term=term, starts=starts, ends=ends, source=source)
        db.session.add(p)
        try:
            db.session.flush()
            audit(f"Created curriculum draft {p.id}")
            return finish(p, "Curriculum draft created. Add weekly topics and submit for approval.")
        except IntegrityError:
            db.session.rollback()
            abort(400, description="A scheme already exists for this classroom or school/class/subject and term.")

    @app.post("/curriculum/<int:pid>/details")
    @roles_required("admin", "teacher", "partner")
    def partner_curriculum_details(pid):
        p, _ = get_plan(pid, "write")
        if p.status != "draft":
            abort(400, description="Only draft schemes can be edited.")
        year, term, starts, ends, source = term_fields()
        if T.query.filter(T.plan_id == pid, T.week > (ends-starts).days//7+1).first():
            abort(400, description="Adjust the weekly topics before shortening this term.")
        p.year, p.term, p.starts, p.ends, p.source = year, term, starts, ends, source
        audit(f"Updated curriculum term details {pid}")
        try:
            return finish(p, "Term details saved.")
        except IntegrityError:
            db.session.rollback()
            abort(400, description="A scheme already exists for this classroom or school/class/subject and term.")

    @app.get("/curriculum/<int:pid>")
    @roles_required(*roles)
    def partner_curriculum_plan(pid):
        p, pm = get_plan(pid)
        topics = T.query.filter_by(plan_id=pid).order_by(T.week, T.id).all()
        editable = manage(p, pm)
        periods = eligible_periods(p) if editable and p.status == "approved" else []
        previews = {}
        for t in topics:
            if t.schedule_id:
                row = db.session.get(Schedule, t.schedule_id)
                if row: previews[t.id] = f"{row.day} · {row.start_time.strftime('%H:%M')} EAT · {row.title}" + (" (cancelled)" if row.cancelled else "")
            elif t.booking_id:
                b = db.session.get(Booking, t.booking_id)
                if b: previews[t.id] = f"{b.starts.replace(tzinfo=timezone.utc).astimezone(EAT):%Y-%m-%d %H:%M} EAT · {b.topic}" + (" (cancelled)" if b.status == "cancelled" else "")
        return render_template("curriculum_plan.html", p=p, topics=topics, totals=count(p), manage=editable,
                               periods=periods, previews=previews, staff=editable or current_user.role=="teacher" or bool(pm and pm.role=="teacher"), weeks=(p.ends-p.starts).days//7+1)

    @app.post("/curriculum/<int:pid>/topics")
    @roles_required("admin", "teacher", "partner")
    def partner_curriculum_topic(pid):
        p, _ = get_plan(pid, "write")
        if p.status != "draft":
            abort(400, description="Only drafts can be edited.")
        tid = request.form.get("topic_id", type=int)
        if tid:
            t = T.query.filter_by(id=tid, plan_id=pid).first_or_404()
        else:
            if T.query.filter_by(plan_id=pid).count() >= 150:
                abort(400, description="A scheme can have up to 150 topics.")
            t = T(plan_id=pid)
            db.session.add(t)
        if request.form.get("action") == "delete":
            if not tid or request.form.get("confirm") != "yes":
                abort(400)
            if "SupportPlan" in m:
                m["SupportPlan"].query.filter_by(topic_id=t.id).update({"topic_id":None},synchronize_session=False)
            db.session.delete(t)
            audit(f"Removed draft curriculum topic {tid} from {pid}")
            return finish(p, "Draft topic removed.")
        t.week = number("week", 1, (p.ends-p.starts).days//7+1)
        t.title, t.subtopic = clean("title", 150), clean("subtopic", 150, False)
        t.objectives, t.activities = clean("objectives", 2000), clean("activities", 3000)
        t.materials, t.assessment = clean("materials", 1200, False), clean("assessment", 1500)
        audit(f"Updated curriculum draft {pid}")
        return finish(p, "Weekly topic saved.")

    @app.post("/curriculum/<int:pid>/review")
    @roles_required("admin", "teacher", "partner")
    def partner_curriculum_review(pid):
        p, _ = get_plan(pid, "write")
        action = request.form.get("action")
        if request.form.get("confirm") != "yes": abort(400)
        if action == "submit" and p.status == "draft" and T.query.filter_by(plan_id=pid).first():
            p.status, p.review_notes = "submitted", ""
        elif action in ("approve", "return") and current_user.role == "admin" and p.status == "submitted":
            p.status = "approved" if action == "approve" else "draft"
            p.review_notes = clean("review_notes", 500, action == "return")
        elif action == "revise" and current_user.role == "admin" and p.status == "approved":
            if T.query.filter(T.plan_id == pid, T.covered_at.is_not(None)).first():
                abort(400, description="A published scheme with recorded coverage cannot be returned directly. Review the coverage records first.")
            p.status, p.review_notes = "draft", clean("review_notes", 500)
            # Revisions require fresh matching lesson links after publication.
            T.query.filter_by(plan_id=pid).update({T.schedule_id: None, T.booking_id: None}, synchronize_session=False)
        else:
            abort(400, description="Submit a nonempty scheme; approval and return are administrator decisions.")
        audit(f"Curriculum {pid}: {action}")
        return finish(p, f"Curriculum {p.status}.")

    @app.post("/curriculum/<int:pid>/topics/<int:tid>/coverage")
    @roles_required("admin", "teacher", "partner")
    def partner_curriculum_coverage(pid, tid):
        p, _ = get_plan(pid, "write")
        if p.status != "approved" or request.form.get("confirm") != "yes":
            abort(400)
        t = T.query.filter_by(id=tid, plan_id=pid).populate_existing().with_for_update().first_or_404()
        action = request.form.get("action")
        if action == "reopen":
            if not t.covered_at: abort(400)
            t.covered_at = None
        elif action == "unlink":
            if t.covered_at: abort(400)
            t.schedule_id = t.booking_id = None
        elif action in ("link", "cover"):
            if t.covered_at: abort(400, description="Reopen the topic before changing recorded coverage.")
            rid = number("period_id")
            if rid not in {x.id for x in eligible_periods(p)}:
                abort(400, description="Choose a lesson from the exact classroom or matching specialist assignment in this term.")
            if p.room_id:
                row = Schedule.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
                if row.room_id != p.room_id or row.cancelled or not p.starts <= row.day <= p.ends: abort(400)
                ended = datetime.combine(row.day, row.end_time, tzinfo=EAT) <= datetime.now(EAT)
                t.schedule_id, t.booking_id = rid, None
            else:
                a = Assignment.query.filter_by(request_id=rid).populate_existing().with_for_update().first_or_404()
                b = a.booking
                db.session.refresh(b)
                day = b.starts.replace(tzinfo=timezone.utc).astimezone(EAT).date()
                if b.school_id != p.school_id or b.grade != p.grade or key(b.subject) != p.subject_key or b.status != "assigned" or a.status not in ("scheduled", "delivered") or a.lesson.archived or not p.starts <= day <= p.ends:
                    abort(400)
                ended = a.status == "delivered" and b.ends <= now()
                t.booking_id, t.schedule_id = rid, None
            if action == "cover":
                if not ended: abort(400, description="Coverage can be confirmed only after a completed, non-cancelled period (partner assignments must be marked delivered).")
                t.covered_at = now()
        else:
            abort(400)
        audit(f"Curriculum topic {tid}: {action}")
        return finish(p, "Curriculum coverage updated.")

    @app.context_processor
    def curriculum_context():
        def period_topics(schedule_id=None, lesson_id=None):
            if not current_user.is_authenticated or not current_user.approved:
                return []
            pm, room_ids, _, _ = context()
            if schedule_id is not None:
                q = T.query.filter_by(schedule_id=schedule_id)
            elif lesson_id is not None:
                assignment = Assignment.query.filter_by(lesson_id=lesson_id).first()
                if not assignment: return []
                q = T.query.filter_by(booking_id=assignment.request_id)
            else:
                return []
            return [t for t in q.join(P).filter(P.status == "approved").order_by(T.week, T.id).all()
                    if visible(t.plan, pm, room_ids)]
        return dict(curriculum_period_topics=period_topics)

    app.extensions["ageb_curriculum_covered_period"] = lambda sid: T.query.filter(T.schedule_id == sid, T.covered_at.is_not(None)).first() is not None
