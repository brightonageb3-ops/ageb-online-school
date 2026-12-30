"""Stage 20J: verified specialists, timetable matching and scoped school requests."""
from datetime import datetime, timedelta, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from academic_planning import EAT
from class_routing import CLASS_NAMES
from live_classrooms import meet_link
from school_partnerships import now

SUBJECTS = ("Mathematics", "English", "Kiswahili", "Science", "Social Studies",
            "Religious Education", "Biology", "Chemistry", "Physics", "Geography",
            "History", "ICT", "Computer Studies", "Entrepreneurship", "Economics",
            "Literature", "Agriculture", "Arabic", "French", "Local Language",
            "Fine Art", "Physical Education")


def install_teacher_coordination(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    School, Member, Lesson, Grant, Progress, Schedule, Audit = (
        m[k] for k in ("PartnerSchool", "PartnerMember", "PartnerLesson", "PartnerGrant",
                       "PartnerProgress", "ScheduleEntry", "Audit"))

    class SpecialistProfile(db.Model):
        __tablename__ = "specialist_profile"
        id = db.Column(db.Integer, primary_key=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        subject = db.Column(db.String(100), nullable=False)
        grade = db.Column(db.String(12), nullable=False)
        qualifications = db.Column(db.String(500), nullable=False)
        status = db.Column(db.String(12), nullable=False, default="pending")
        teacher = db.relationship(User)
        __table_args__ = (db.UniqueConstraint("teacher_id", "subject", "grade"),)

    class SpecialistAvailability(db.Model):
        __tablename__ = "specialist_availability"
        id = db.Column(db.Integer, primary_key=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        starts = db.Column(db.DateTime, nullable=False)
        ends = db.Column(db.DateTime, nullable=False)
        cancelled = db.Column(db.Boolean, nullable=False, default=False)

    class SpecialistRequest(db.Model):
        __tablename__ = "specialist_request"
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), nullable=False, index=True)
        requested_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        subject = db.Column(db.String(100), nullable=False)
        grade = db.Column(db.String(12), nullable=False)
        topic = db.Column(db.String(150), nullable=False)
        starts = db.Column(db.DateTime, nullable=False)
        ends = db.Column(db.DateTime, nullable=False)
        status = db.Column(db.String(12), nullable=False, default="pending")
        created = db.Column(db.DateTime, nullable=False, default=now)
        school = db.relationship(School)

    class SpecialistAssignment(db.Model):
        __tablename__ = "specialist_assignment"
        request_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), primary_key=True)
        profile_id = db.Column(db.Integer, db.ForeignKey("specialist_profile.id"), nullable=False)
        teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        lesson_id = db.Column(db.Integer, db.ForeignKey("partner_lesson.id"), nullable=False, unique=True)
        status = db.Column(db.String(12), nullable=False, default="scheduled")
        teacher = db.relationship(User)
        lesson = db.relationship(Lesson)
        booking = db.relationship(SpecialistRequest, backref=db.backref("assignment", uselist=False))

    class SpecialistFeedback(db.Model):
        __tablename__ = "specialist_feedback"
        request_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), primary_key=True)
        author_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        rating = db.Column(db.Integer, nullable=False)
        comment = db.Column(db.String(500), nullable=False)

    m.update(SpecialistProfile=SpecialistProfile, SpecialistAvailability=SpecialistAvailability,
             SpecialistRequest=SpecialistRequest, SpecialistAssignment=SpecialistAssignment,
             SpecialistFeedback=SpecialistFeedback)
    P, V, R, A, F = SpecialistProfile, SpecialistAvailability, SpecialistRequest, SpecialistAssignment, SpecialistFeedback

    def audit(action):
        db.session.add(Audit(actor_id=current_user.id, action=action))

    def finish(message):
        db.session.commit()
        flash(message, "success")
        return redirect(url_for("partner_coordination"))

    def lock_user(uid):
        return User.query.filter_by(id=uid).populate_existing().with_for_update().first_or_404()

    def lock_school(sid):
        return School.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()

    def partner_member(uid):
        return db.session.get(Member, uid, populate_existing=True)

    def membership():
        member = partner_member(current_user.id)
        if not member or not member.active or member.school.status != "approved":
            abort(403)
        return member

    def mode():
        if current_user.role == "admin":
            return "admin"
        if current_user.role == "teacher":
            return "teacher"
        member = membership()
        if member.role not in ("teacher", "coordinator"):
            abort(403)
        return member.role

    def can_teach(user, grade=None):
        if not user or not user.active or not user.approved:
            return False
        if user.role == "teacher":
            return True
        if user.role == "partner":
            member = partner_member(user.id)
            return bool(member and member.active and member.role == "teacher"
                        and member.school.status == "approved" and (grade is None or member.grade == grade))
        return False

    def teacher_lock():
        # Partner state changes lock the school first, then the member account.
        if current_user.role == "partner":
            lock_school(membership().school_id)
        user = lock_user(current_user.id)
        if not can_teach(user):
            abort(403)
        return user

    def field(name, length):
        value = request.form.get(name, "").strip()
        if not value or len(value) > length:
            abort(400, description=f"Enter a valid {name}.")
        return value

    def subject_grade():
        subject, grade = request.form.get("subject"), request.form.get("grade")
        if subject not in SUBJECTS or grade not in CLASS_NAMES:
            abort(400, description="Choose a subject and exact class.")
        return subject, grade

    def period(max_hours):
        try:
            values = [datetime.fromisoformat(request.form.get(key, "")) for key in ("starts", "ends")]
            if any(v.tzinfo or v.second or v.microsecond for v in values):
                raise ValueError()
            starts, ends = [v.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None) for v in values]
            if not now() < starts < ends <= now() + timedelta(days=60) or ends-starts > timedelta(hours=max_hours):
                raise ValueError()
            return starts, ends
        except (ValueError, OverflowError):
            abort(400, description=f"Use future Uganda times within 60 days, at most {max_hours} hours.")

    def booking_conflict(uid, starts, ends, exclude=None):
        query = A.query.join(R).filter(A.teacher_id == uid, A.status == "scheduled", R.starts < ends, R.ends > starts)
        if exclude is not None:
            query = query.filter(A.request_id != exclude)
        return query.first() is not None

    def timetable_conflict(uid, starts, ends):
        lo, hi = [v.replace(tzinfo=timezone.utc).astimezone(EAT) for v in (starts, ends)]
        rows = Schedule.query.join(Classroom).filter(Classroom.created_by_id == uid,
                 Schedule.cancelled.is_(False), Schedule.day >= lo.date(), Schedule.day <= hi.date()).all()
        for row in rows:
            s, e = (datetime.combine(row.day, v, tzinfo=EAT) for v in (row.start_time, row.end_time))
            if s < hi and e > lo:
                return True
        return False

    def eligible(profile, booking, starts=None, ends=None, exclude=None):
        starts, ends = starts or booking.starts, ends or booking.ends
        return (profile.status == "verified" and profile.subject == booking.subject and profile.grade == booking.grade
                and can_teach(profile.teacher, booking.grade)
                and V.query.filter(V.teacher_id == profile.teacher_id, V.cancelled.is_(False),
                                   V.starts <= starts, V.ends >= ends).first() is not None
                and not booking_conflict(profile.teacher_id, starts, ends, exclude)
                and not timetable_conflict(profile.teacher_id, starts, ends))

    def candidates(booking):
        if booking.status != "pending" or booking.starts <= now() or booking.school.status != "approved":
            return []
        profiles = P.query.filter_by(status="verified", subject=booking.subject, grade=booking.grade).order_by(P.id).all()
        return [p for p in profiles if eligible(p, booking)]

    def assignment_allowed(lid):
        assignment = A.query.filter_by(lesson_id=lid).first()
        if assignment is None:
            return True
        if assignment.status == "cancelled":
            return False
        # Previously delivered material remains available; unfinished lessons fail closed
        # if the assigned teacher or their credential is no longer approved.
        if assignment.status == "delivered":
            return True
        if app.extensions.get("ageb_delivery_blocked", lambda rid: False)(assignment.request_id):
            return False
        profile = db.session.get(P, assignment.profile_id)
        return bool(profile and profile.status == "verified" and
                    can_teach(assignment.teacher, assignment.booking.grade))

    app.extensions["ageb_specialist_ops"] = dict(eligible=eligible, can_teach=can_teach,
        lock_school=lock_school, lock_user=lock_user, membership=membership)
    app.extensions["ageb_specialist_lesson_allowed"] = assignment_allowed

    def delivery_event(booking, teacher_id, kind):
        hook = app.extensions.get("ageb_delivery_event")
        if hook:
            hook(booking, teacher_id, kind)
    app.extensions["ageb_specialist_teacher_conflict"] = booking_conflict
    app.extensions["ageb_specialist_is_coordinated"] = lambda lid: A.query.filter_by(lesson_id=lid).first() is not None
    app.jinja_env.globals["specialist_nav_allowed"] = lambda: current_user.is_authenticated and (
        current_user.role in ("admin", "teacher") or (current_user.role == "partner" and
        (mem := partner_member(current_user.id)) is not None and mem.active and
        mem.school.status == "approved" and mem.role in ("teacher", "coordinator")))

    def counts(booking):
        assignment = booking.assignment
        if assignment is None:
            return None
        # Aggregate only active approved learners of this school and exact class.
        rows = Progress.query.join(Member, Member.user_id == Progress.user_id).join(User, User.id == Member.user_id).filter(
            Progress.lesson_id == assignment.lesson_id, Member.school_id == booking.school_id,
            Member.role == "learner", Member.grade == booking.grade, Member.active.is_(True),
            User.active.is_(True), User.approved.is_(True), User.role == "partner").all()
        return {"opened": sum(r.join_opened_at is not None for r in rows),
                "completed": sum(r.completed_at is not None for r in rows)}

    @app.get("/partners/coordination")
    @roles_required("admin", "teacher", "partner")
    def partner_coordination():
        role = mode()
        profiles, slots, bookings = [], [], []
        if role == "admin":
            profiles = P.query.order_by(P.id.desc()).limit(200).all()
            bookings = R.query.order_by(R.created.desc()).limit(100).all()
        elif role == "teacher":
            profiles = P.query.filter_by(teacher_id=current_user.id).order_by(P.id.desc()).all()
            slots = V.query.filter(V.teacher_id == current_user.id, V.ends > now(), V.cancelled.is_(False)).order_by(V.starts).all()
            bookings = R.query.join(A).filter(A.teacher_id == current_user.id).order_by(R.starts.desc()).limit(100).all()
        else:
            bookings = R.query.filter_by(school_id=membership().school_id).order_by(R.created.desc()).limit(100).all()
        grades = CLASS_NAMES
        if role == "teacher" and current_user.role == "partner":
            grade = membership().grade
            grades = {grade: CLASS_NAMES[grade]} if grade in CLASS_NAMES else {}
        return render_template("teacher_coordination.html", role=role, profiles=profiles, slots=slots, bookings=bookings,
                               subjects=SUBJECTS, grades=grades, all_grades=CLASS_NAMES, now=now(),
                               matches={r.id: candidates(r) for r in bookings} if role == "admin" else {},
                               reports={r.id: counts(r) for r in bookings},
                               feedback={r.id: db.session.get(F, r.id) for r in bookings},
                               host_allowed={r.id: assignment_allowed(r.assignment.lesson_id) for r in bookings if r.assignment})

    @app.post("/partners/coordination/profile")
    @roles_required("teacher", "partner")
    def partner_specialist_profile():
        teacher = teacher_lock()
        subject, grade = subject_grade()
        if not can_teach(teacher, grade):
            abort(403)
        qualifications = field("qualifications", 500)
        profile = P.query.filter_by(teacher_id=teacher.id, subject=subject, grade=grade).first()
        if profile is None:
            if P.query.filter_by(teacher_id=teacher.id).count() >= 30:
                abort(400, description="A specialist may have up to 30 subject/class profiles.")
            profile = P(teacher_id=teacher.id, subject=subject, grade=grade)
            db.session.add(profile)
        profile.qualifications, profile.status = qualifications, "pending"
        audit(f"Specialist profile submitted by teacher {teacher.id}")
        return finish("Profile submitted for administrator verification.")

    @app.post("/partners/coordination/profile/<int:pid>/review")
    @roles_required("admin")
    def partner_specialist_review(pid):
        profile = db.get_or_404(P, pid)
        member = partner_member(profile.teacher_id)
        if member:
            lock_school(member.school_id)
        teacher = lock_user(profile.teacher_id)
        profile = P.query.filter_by(id=pid).populate_existing().with_for_update().first_or_404()
        status = request.form.get("status")
        if status not in ("verified", "rejected", "suspended") or request.form.get("confirm") != "yes":
            abort(400)
        if status == "verified" and not can_teach(teacher, profile.grade):
            abort(400, description="The teacher and exact class must be active and approved.")
        profile.status = status
        audit(f"Specialist profile {pid} marked {status}")
        return finish("Specialist verification updated.")

    @app.post("/partners/coordination/availability")
    @roles_required("teacher", "partner")
    def partner_specialist_availability():
        teacher = teacher_lock()
        starts, ends = period(8)
        rows = V.query.filter(V.teacher_id == teacher.id, V.cancelled.is_(False), V.ends > now())
        if rows.count() >= 60 or rows.filter(V.starts < ends, V.ends > starts).first():
            abort(400, description="Use a non-overlapping slot; at most 60 future slots.")
        db.session.add(V(teacher_id=teacher.id, starts=starts, ends=ends))
        audit(f"Specialist availability added by teacher {teacher.id}")
        return finish("Availability saved.")

    @app.post("/partners/coordination/availability/<int:vid>/cancel")
    @roles_required("teacher", "partner")
    def partner_specialist_slot_cancel(vid):
        teacher = teacher_lock()
        slot = V.query.filter_by(id=vid, teacher_id=teacher.id).first_or_404()
        if booking_conflict(teacher.id, slot.starts, slot.ends):
            abort(400, description="Ask the administrator to cancel the overlapping assignment first.")
        slot.cancelled = True
        audit(f"Specialist availability {vid} cancelled")
        return finish("Availability cancelled.")

    @app.post("/partners/coordination/request")
    @roles_required("partner")
    def partner_specialist_request():
        member = membership()
        if member.role != "coordinator":
            abort(403)
        school = lock_school(member.school_id)
        lock_user(current_user.id)
        if membership().role != "coordinator" or school.status != "approved":
            abort(403)
        subject, grade = subject_grade()
        starts, ends = period(3)
        if R.query.filter(R.school_id == school.id, R.status == "pending", R.ends > now()).count() >= 30:
            abort(400, description="A school may have up to 30 pending future requests.")
        db.session.add(R(school_id=school.id, requested_by=current_user.id, subject=subject,
                         grade=grade, topic=field("topic", 150), starts=starts, ends=ends))
        audit(f"Specialist request submitted by school {school.id}")
        return finish("Request sent to AGEB for teacher matching.")

    def manage_request(rid):
        booking = db.get_or_404(R, rid)
        if current_user.role != "admin":
            member = membership()
            if member.role != "coordinator" or member.school_id != booking.school_id:
                abort(404)
        lock_school(booking.school_id)
        if current_user.role != "admin" and membership().role != "coordinator":
            abort(403)
        return R.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()

    @app.post("/partners/coordination/request/<int:rid>/assign")
    @roles_required("admin")
    def partner_specialist_assign(rid):
        booking = manage_request(rid)
        if booking.status != "pending" or booking.starts <= now() or booking.school.status != "approved":
            abort(400)
        profile = db.get_or_404(P, request.form.get("profile_id", type=int))
        # A cross-school booking need not lock the host school's row: eligibility is
        # checked on every lesson access as well, including after later suspension.
        teacher = lock_user(profile.teacher_id)
        profile = P.query.filter_by(id=profile.id).populate_existing().with_for_update().first_or_404()
        if request.form.get("confirm") != "yes" or not eligible(profile, booking):
            abort(400, description="This verified teacher is no longer available for the exact class, subject and period.")
        if R.query.join(A).filter(R.school_id == booking.school_id, R.grade == booking.grade,
                                 A.status == "scheduled", R.starts < booking.ends, R.ends > booking.starts).first():
            abort(400, description="This school already has a specialist lesson for that class at this time.")
        lesson = Lesson(title=booking.topic, subject=booking.subject, grade=booking.grade,
                        host=teacher.full_name, starts=booking.starts, ends=booking.ends,
                        notes="Specialist lesson arranged by AGEB ONLINE SCHOOLS. Follow your teacher’s instructions.",
                        created_by=current_user.id)
        db.session.add(lesson)
        db.session.flush()
        db.session.add(Grant(lesson_id=lesson.id, school_id=booking.school_id))
        db.session.add(A(request_id=rid, profile_id=profile.id, teacher_id=teacher.id, lesson_id=lesson.id))
        booking.status = "assigned"
        delivery_event(booking, teacher.id, "assigned")
        audit(f"Specialist request {rid} assigned to teacher {teacher.id}")
        return finish("Teacher assigned. The lesson is published to the requesting school and exact class.")

    @app.post("/partners/coordination/request/<int:rid>/cancel")
    @roles_required("admin", "partner")
    def partner_specialist_cancel(rid):
        booking = manage_request(rid)
        if request.form.get("confirm") != "yes":
            abort(400)
        if booking.status == "pending":
            booking.status = "declined" if current_user.role == "admin" else "cancelled"
        elif booking.status == "assigned" and current_user.role == "admin":
            assignment = booking.assignment
            lock_user(assignment.teacher_id)
            assignment = A.query.filter_by(request_id=rid).populate_existing().with_for_update().first_or_404()
            if assignment.status != "scheduled":
                abort(400)
            assignment.status, assignment.lesson.archived, booking.status = "cancelled", True, "cancelled"
            assignment.lesson.meeting_url = None
            delivery_event(booking, assignment.teacher_id, "cancelled")
        else:
            abort(400)
        audit(f"Specialist request {rid} {booking.status}")
        return finish("Request updated.")

    def host_assignment(rid):
        assignment = db.get_or_404(A, rid)
        if current_user.role != "admin":
            if mode() != "teacher" or assignment.teacher_id != current_user.id:
                abort(404)
            teacher_lock()
        else:
            lock_user(assignment.teacher_id)
        assignment = A.query.filter_by(request_id=rid).populate_existing().with_for_update().first_or_404()
        if current_user.role != "admin" and assignment.teacher_id != current_user.id:
            abort(404)
        if assignment.status != "scheduled" or not assignment_allowed(assignment.lesson_id) or assignment.booking.school.status != "approved":
            abort(400, description="This assignment is not active.")
        return assignment

    @app.post("/partners/coordination/request/<int:rid>/meeting")
    @roles_required("admin", "teacher", "partner")
    def partner_specialist_meeting(rid):
        assignment = host_assignment(rid)
        if assignment.booking.ends <= now() or request.form.get("confirm") != "yes":
            abort(400)
        assignment.lesson.meeting_url = meet_link(request.form.get("meeting_url", ""))
        if "notes" in request.form:
            assignment.lesson.notes = field("notes", 10000)
        delivery_event(assignment.booking, assignment.teacher_id, "ready")
        audit(f"Specialist meeting prepared for request {rid}")
        return finish("Meeting link saved. Learners can join during the published period.")

    @app.post("/partners/coordination/request/<int:rid>/delivered")
    @roles_required("admin", "teacher", "partner")
    def partner_specialist_delivered(rid):
        assignment = host_assignment(rid)
        if assignment.booking.ends > now() or request.form.get("confirm") != "yes":
            abort(400)
        assignment.status = "delivered"
        delivery_event(assignment.booking, assignment.teacher_id, "delivered")
        audit(f"Specialist request {rid} marked delivered")
        return finish("Lesson marked delivered. This is not proof of attendance.")

    @app.post("/partners/coordination/request/<int:rid>/feedback")
    @roles_required("partner")
    def partner_specialist_feedback(rid):
        booking = manage_request(rid)
        if not booking.assignment or booking.assignment.status != "delivered" or db.session.get(F, rid):
            abort(400)
        rating = request.form.get("rating", type=int)
        if rating not in range(1, 6):
            abort(400)
        db.session.add(F(request_id=rid, author_id=current_user.id, rating=rating, comment=field("comment", 500)))
        audit(f"School feedback submitted for specialist request {rid}")
        return finish("Feedback saved for AGEB and the assigned teacher.")
