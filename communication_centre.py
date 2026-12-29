"""Stage 20H: scoped in-app notifications and supervised academic questions."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import and_, or_
from sqlalchemy.orm import aliased, joinedload
from academic_planning import EAT, local_stamp
from parent_scope import linked_children

EVERYONE = ("admin", "teacher", "learner", "parent")
STAFF = ("admin", "teacher")
CATEGORIES = {"announcement": "Announcements", "lesson": "Lessons", "assessment": "Assessments",
              "result": "Results", "message": "Parent messages", "question": "Academic questions", "support": "Learning support"}
LIMIT = 40


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def notification_key(kind, source, *revision):
    # A changed lesson, response or revised mark is a new notification.
    version = sha256(repr(revision).encode("utf-8")).hexdigest()[:24]
    return f"{kind}:{source}:{version}"


def install_communication_centre(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    Enrollment, ParentLink, Announcement, Schedule, Assessment, Submission, Exam, Conversation, Message, Audit = (
        m[k] for k in ("Enrollment", "ParentLink", "Announcement", "ScheduleEntry", "Assessment", "Submission",
                       "TimedExam", "ParentConversation", "ParentMessage", "Audit"))

    class NotificationRead(db.Model):
        __tablename__ = "communication_notification_read"
        user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        key = db.Column(db.String(120), primary_key=True)
        read_at = db.Column(db.DateTime, nullable=False, default=utc_now)

    class AcademicQuestion(db.Model):
        __tablename__ = "communication_academic_question"
        id = db.Column(db.Integer, primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id", ondelete="CASCADE"), nullable=False, index=True)
        subject = db.Column(db.String(120), nullable=False)
        question = db.Column(db.Text, nullable=False)
        created = db.Column(db.DateTime, nullable=False, default=utc_now)
        reply = db.Column(db.Text)
        replied_at = db.Column(db.DateTime)
        replied_by = db.Column(db.Integer, db.ForeignKey("user.id"))
        learner = db.relationship(User, foreign_keys=[learner_id])
        room = db.relationship(Classroom)

    m.update(NotificationRead=NotificationRead, AcademicQuestion=AcademicQuestion)

    def enrolled_rooms(ids):
        return db.select(Enrollment.room_id).where(Enrollment.learner_id.in_(ids))

    def owned_rooms():
        q = Classroom.query
        if current_user.role == "teacher":
            q = q.filter(Classroom.created_by_id == current_user.id)
        return q

    def question_query():
        # Even old questions stop being visible to learners/teachers on enrolment revocation.
        # Administrators retain supervised oversight of historical questions.
        q = AcademicQuestion.query.options(joinedload(AcademicQuestion.learner), joinedload(AcademicQuestion.room))
        if current_user.role == "admin":
            return q
        q = (q.join(Enrollment, and_(Enrollment.learner_id == AcademicQuestion.learner_id,
                                    Enrollment.room_id == AcademicQuestion.room_id))
             .join(User, User.id == AcademicQuestion.learner_id)
             .filter(User.active.is_(True), User.approved.is_(True), User.role == "learner"))
        if current_user.role == "teacher":
            return q.join(Classroom, Classroom.id == AcademicQuestion.room_id).filter(Classroom.created_by_id == current_user.id)
        return q.filter(AcademicQuestion.learner_id == current_user.id)

    def active_context(row):
        return bool(row.learner and row.learner.active and row.learner.approved and row.learner.role == "learner"
                    and db.session.get(Enrollment, (row.room_id, row.learner_id)))

    def collect():
        now = utc_now()
        local = datetime.now(EAT)
        today = local.date()
        cutoff = now - timedelta(days=30)
        role = current_user.role
        uid = current_user.id
        children = linked_children(User, ParentLink) if role == "parent" else []
        ids = [u.id for u in children] if role == "parent" else [uid] if role == "learner" else []
        names = {u.id: u.full_name for u in children}
        rooms = enrolled_rooms(ids) if role in ("learner", "parent") else owned_rooms().with_entities(Classroom.id).statement
        items = []

        def add(kind, source, title, detail, when, url, *revision, urgent=False):
            items.append(dict(kind=kind, key=notification_key(kind, source, *revision),
                              title=title, detail=detail, when=when, url=url, urgent=urgent))

        # Match the established announcement access policy, not the timetable grade scope.
        q = Announcement.query.options(joinedload(Announcement.room)).filter(
            Announcement.archived.is_(False), Announcement.created >= cutoff)
        if role != "admin":
            q = q.filter(or_(Announcement.room_id.is_(None), Announcement.room_id.in_(rooms)))
            if role == "teacher":
                q = q.filter(or_(Announcement.room_id.is_not(None), Announcement.audience.in_(("all", "teacher"))))
            else:
                q = q.filter(Announcement.audience.in_(("all", role)))
        for row in q.order_by(Announcement.created.desc(), Announcement.id.desc()).limit(LIMIT):
            add("announcement", row.id, row.title,
                (row.room.name if row.room else "School-wide") + " · " + local_stamp(row.created) + " EAT",
                row.created, url_for("announcements"))

        # Match timetable's grade-routing eligibility, including cancelled or rescheduled periods.
        schedule_rooms = app.extensions["ageb_class_routing"]["allowed_schedule_rooms"]().with_entities(Classroom.id).statement
        for row in (Schedule.query.options(joinedload(Schedule.room))
                    .filter(Schedule.room_id.in_(schedule_rooms), Schedule.day.between(today, today + timedelta(days=7)),
                            or_(Schedule.day > today, Schedule.end_time > local.time().replace(tzinfo=None)))
                    .order_by(Schedule.day, Schedule.start_time, Schedule.id).limit(LIMIT)):
            stamp = datetime.combine(row.day, row.start_time, EAT).astimezone(timezone.utc).replace(tzinfo=None)
            detail = f"{row.room.name} · {row.day:%d %b %Y}, {row.start_time:%H:%M}–{row.end_time:%H:%M} EAT"
            add("lesson", row.id, ("Cancelled: " if row.cancelled else "Lesson: ") + row.title,
                detail, stamp, url_for("timetable", week=row.day.isoformat(), room=row.room_id),
                row.day, row.start_time, row.end_time, row.title, row.cancelled,
                urgent=row.cancelled or row.day == today)

        if role in ("learner", "parent"):
            # Per learner (including siblings in one room), only actual enrolled classes.
            q = (db.session.query(Assessment, Classroom.name, Enrollment.learner_id, Exam)
                 .join(Classroom, Classroom.id == Assessment.room_id)
                 .join(Enrollment, Enrollment.room_id == Assessment.room_id)
                 .outerjoin(Exam, Exam.assessment_id == Assessment.id)
                 .outerjoin(Submission, and_(Submission.assessment_id == Assessment.id,
                                            Submission.learner_id == Enrollment.learner_id))
                 .filter(Enrollment.learner_id.in_(ids), Submission.id.is_(None),
                         Assessment.due.between(today, today + timedelta(days=14)),
                         or_(Assessment.kind != "Timed exam", and_(Exam.closes_at > now, Exam.released_at.is_(None)))))
            for task, room_name, learner_id, exam in q.order_by(Assessment.due, Assessment.id, Enrollment.learner_id).limit(LIMIT):
                target = url_for("parent_overview", child=learner_id) if role == "parent" else url_for("assessment", aid=task.id)
                prefix = names[learner_id] + " · " if role == "parent" else ""
                when = exam.closes_at if exam else datetime.combine(task.due, datetime.min.time(), EAT).astimezone(timezone.utc).replace(tzinfo=None)
                due = (f"Opens {local_stamp(exam.opens_at)}, closes {local_stamp(exam.closes_at)} EAT"
                       if exam else f"Due {task.due:%d %b %Y} EAT")
                add("assessment", f"{task.id}-{learner_id}", task.title, prefix + room_name + " · " + due,
                    when, target, task.due, task.title, exam.opens_at if exam else None, exam.closes_at if exam else None,
                    urgent=task.due == today)
            # Results are visible only after the existing school marking/release policy.
            q = (db.session.query(Submission, Assessment.title, Assessment.kind, Classroom.name)
                 .join(Assessment, Assessment.id == Submission.assessment_id)
                 .join(Classroom, Classroom.id == Assessment.room_id)
                 .join(Enrollment, and_(Enrollment.room_id == Assessment.room_id,
                                        Enrollment.learner_id == Submission.learner_id))
                 .outerjoin(Exam, Exam.assessment_id == Assessment.id)
                 .filter(Submission.learner_id.in_(ids), Submission.mark.is_not(None),
                         or_(Submission.submitted >= cutoff, Exam.released_at >= cutoff),
                         or_(Assessment.kind != "Timed exam", Exam.released_at.is_not(None))))
            for sub, title, kind, room_name in q.order_by(Submission.submitted.desc(), Submission.id.desc()).limit(LIMIT):
                prefix = names[sub.learner_id] + " · " if role == "parent" else ""
                target = url_for("parent_overview", child=sub.learner_id) if role == "parent" else url_for("assessment", aid=sub.assessment_id)
                add("result", sub.id, "Result available: " + title,
                    prefix + room_name + " · Open your authorized record for details.",
                    sub.submitted, target, sub.mark, sub.feedback)

        if role in ("admin", "teacher", "parent"):
            # Replicate the existing conversation access checks before LIMIT.
            parent = aliased(User)
            learner = aliased(User)
            q = (db.session.query(Message, Conversation, Classroom.name, learner.full_name)
                 .join(Conversation, Conversation.id == Message.conversation_id)
                 .join(Classroom, Classroom.id == Conversation.room_id)
                 .join(parent, parent.id == Conversation.parent_id)
                 .join(learner, learner.id == Conversation.learner_id)
                 .filter(Message.author_id != uid, Message.created >= cutoff))
            if role != "admin":
                q = (q.join(ParentLink, and_(ParentLink.parent_id == Conversation.parent_id,
                                             ParentLink.learner_id == Conversation.learner_id))
                     .join(Enrollment, and_(Enrollment.room_id == Conversation.room_id,
                                            Enrollment.learner_id == Conversation.learner_id))
                     .filter(parent.role == "parent", parent.active.is_(True), parent.approved.is_(True),
                             learner.role == "learner", learner.active.is_(True), learner.approved.is_(True)))
                q = q.filter(Conversation.parent_id == uid) if role == "parent" else q.filter(Classroom.created_by_id == uid)
            for msg, thread, name, learner_name in q.order_by(Message.created.desc(), Message.id.desc()).limit(LIMIT):
                add("message", msg.id, "New parent conversation message",
                    learner_name + " · " + name + " · " + local_stamp(msg.created) + " EAT",
                    msg.created, url_for("parent_thread", tid=thread.id))

        if role != "parent":
            q = question_query()
            if role in STAFF:
                q = q.filter(AcademicQuestion.reply.is_(None))
            else:
                q = q.filter(AcademicQuestion.replied_at >= cutoff)
            for row in q.order_by(AcademicQuestion.created.desc(), AcademicQuestion.id.desc()).limit(LIMIT):
                title = "Academic question: " if role in STAFF else "Teacher response: "
                add("question", row.id, title + row.subject, row.room.name,
                    row.replied_at or row.created, url_for("academic_question", qid=row.id), row.replied_at)

        if role in STAFF:
            items.extend(app.extensions.get("ageb_delivery_notifications", lambda: [])())
        items.extend(app.extensions.get("ageb_support_notifications", lambda: [])())
        # Upcoming deadlines appear in chronological order; recent notices newest first.
        items.sort(key=lambda item: (not item["urgent"],
                                     item["kind"] in ("lesson", "assessment"),
                                     item["when"] if item["kind"] in ("lesson", "assessment")
                                     else datetime.max - (item["when"] - datetime.min), item["key"]))
        seen = {row.key for row in NotificationRead.query.filter(NotificationRead.user_id == uid,
                NotificationRead.key.in_([item["key"] for item in items]))}
        for item in items:
            item["read"] = item["key"] in seen
        return items

    @app.get("/notifications")
    @roles_required(*EVERYONE)
    def notifications():
        category = request.args.get("category", "all")
        state = request.args.get("state", "all")
        if category not in ("all", *CATEGORIES) or state not in ("all", "unread"):
            abort(400, description="Choose a valid notification filter.")
        items = collect()
        counts = {k: sum(item["kind"] == k and not item["read"] for item in items) for k in CATEGORIES}
        visible = [item for item in items if (category == "all" or item["kind"] == category)
                   and (state == "all" or not item["read"])]
        return render_template("notifications.html", items=visible, counts=counts, categories=CATEGORIES,
                               category=category, state=state, unread=sum(counts.values()))

    @app.post("/notifications/read")
    @roles_required(*EVERYONE)
    def read_notifications():
        action = request.form.get("action")
        keys = {item["key"] for item in collect()}
        if action == "one":
            key = request.form.get("key", "")
            if key not in keys:
                abort(404)
            keys = {key}
        elif action != "all":
            abort(400)
        # Conflict-safe for repeat clicks and concurrent requests on both Neon and local SQLite.
        dialect = db.engine.dialect.name
        if dialect == "postgresql":
            from sqlalchemy.dialects.postgresql import insert
        else:
            from sqlalchemy.dialects.sqlite import insert
        if keys:
            db.session.execute(insert(NotificationRead).values([
                dict(user_id=current_user.id, key=k, read_at=utc_now()) for k in sorted(keys)
            ]).on_conflict_do_nothing(index_elements=["user_id", "key"]))
            db.session.commit()
        flash("Notification marked as read." if action == "one" else "Current notifications marked as read.", "success")
        return redirect(url_for("notifications"))

    @app.route("/academic-questions", methods=["GET", "POST"])
    @roles_required("admin", "teacher", "learner")
    def academic_questions():
        rooms = []
        if current_user.role == "learner":
            rooms = Classroom.query.filter(Classroom.id.in_(enrolled_rooms([current_user.id]))).order_by(Classroom.name).all()
        if request.method == "POST":
            if current_user.role != "learner":
                abort(403)
            rid = request.form.get("room_id", type=int)
            if rid not in {room.id for room in rooms}:
                abort(403)
            subject = request.form.get("subject", "").strip()
            body = request.form.get("question", "").strip()
            if not 1 <= len(subject) <= 120 or not 1 <= len(body) <= 2000:
                abort(400, description="Enter a subject and academic question within the limits.")
            User.query.filter_by(id=current_user.id).with_for_update().first_or_404()
            if AcademicQuestion.query.filter(AcademicQuestion.learner_id == current_user.id,
                                             AcademicQuestion.created >= utc_now() - timedelta(days=1)).count() >= 10:
                abort(400, description="Please wait before sending more than ten academic questions in a day.")
            row = AcademicQuestion(learner_id=current_user.id, room_id=rid, subject=subject, question=body)
            db.session.add(row)
            db.session.commit()
            flash("Question sent to your classroom teacher and school administration.", "success")
            return redirect(url_for("academic_question", qid=row.id))
        state = request.args.get("state", "open" if current_user.role in STAFF else "all")
        if state not in ("all", "open", "answered"):
            abort(400)
        q = question_query()
        if state == "open":
            q = q.filter(AcademicQuestion.reply.is_(None))
        elif state == "answered":
            q = q.filter(AcademicQuestion.reply.is_not(None))
        rows = q.order_by(AcademicQuestion.created.desc(), AcademicQuestion.id.desc()).limit(100).all()
        return render_template("academic_questions.html", rows=rows, rooms=rooms, state=state)

    @app.route("/academic-questions/<int:qid>", methods=["GET", "POST"])
    @roles_required("admin", "teacher", "learner")
    def academic_question(qid):
        row = question_query().filter(AcademicQuestion.id == qid).first_or_404()
        if request.method == "POST":
            if current_user.role not in STAFF:
                abort(403)
            row = AcademicQuestion.query.filter_by(id=qid).populate_existing().with_for_update().first_or_404()
            if current_user.role == "teacher" and row.room.created_by_id != current_user.id:
                abort(403)
            if not active_context(row) or row.reply is not None:
                abort(400, description="This question is closed or the learner no longer has classroom access.")
            reply = request.form.get("reply", "").strip()
            if not 1 <= len(reply) <= 3000:
                abort(400, description="Enter an academic response within 3,000 characters.")
            row.reply, row.replied_at, row.replied_by = reply, utc_now(), current_user.id
            db.session.add(Audit(actor_id=current_user.id, action=f"Answered academic question {qid}"))
            db.session.commit()
            flash("Response sent to the learner.", "success")
            return redirect(url_for("academic_question", qid=qid))
        return render_template("academic_question.html", row=row, may_reply=current_user.role in STAFF and
                               row.reply is None and active_context(row))
