"""Parent centre: one authorized child at a time, using existing school records."""
from datetime import datetime, timedelta
from flask import render_template
from flask_login import current_user
from sqlalchemy import and_, or_
from academic_planning import EAT, local_today
from class_routing import CLASS_NAMES, NON_SCHOOL
from parent_scope import selected_child
from tuition_progress import summarize


def install_parent_portal(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    Enrollment, ParentLink, Fee, Schedule, Assessment, Submission, Announcement, Conversation = (
        m[k] for k in ("Enrollment", "ParentLink", "Fee", "ScheduleEntry", "Assessment",
                       "Submission", "Announcement", "ParentConversation"))

    @app.get("/parent-overview")
    @roles_required("parent")
    def parent_overview():
        children, child = selected_child(User, ParentLink, default=True)
        if child is None:
            return render_template("stage18_parent.html", children=children, child=None)

        today = local_today()
        start = today - timedelta(days=89)
        routing = app.extensions["ageb_class_routing"]
        profile = routing["profile"](child.id)
        grade = (CLASS_NAMES.get(profile.confirmed, "Non-school programme" if profile.confirmed == NON_SCHOOL
                                  else "Not confirmed") if profile else "Not confirmed")
        enrolled = db.select(Enrollment.room_id).where(Enrollment.learner_id == child.id)
        timetable_ids = routing["rooms_for_learner_ids"]([child.id]).with_entities(Classroom.id).statement
        current_time = datetime.now(EAT).time().replace(tzinfo=None)
        upcoming = (Schedule.query.filter(Schedule.room_id.in_(timetable_ids),
                     Schedule.cancelled.is_(False),
                     or_(Schedule.day > today, and_(Schedule.day == today, Schedule.end_time > current_time)))
                    .order_by(Schedule.day, Schedule.start_time, Schedule.id).limit(5).all())
        # Cancelled future periods are shown separately so they cannot be mistaken for lessons to attend.
        cancelled = (Schedule.query.filter(Schedule.room_id.in_(timetable_ids),
                     Schedule.cancelled.is_(True), Schedule.day.between(today, today + timedelta(days=7)))
                     .order_by(Schedule.day, Schedule.start_time, Schedule.id).limit(5).all())

        progress = app.extensions["ageb_parent_progress_snapshot"](child.id, start, today)
        bills = Fee.query.filter_by(learner_id=child.id).order_by(Fee.id.desc()).all()
        tuition = summarize([child], bills)[0]
        # An overpayment on one bill is not assumed to cover another billing period.
        tuition["balance"] = sum(max(0, b.amount-b.paid) for b in bills)
        fees = [dict(term=b.term, amount=b.amount, paid=b.paid, balance=max(0,b.amount-b.paid)) for b in bills[:5]]

        # Only metadata for tasks in privately enrolled rooms; no exam content/answers.
        deadlines = (db.session.query(Assessment.title, Assessment.kind, Assessment.due,
                     Classroom.name.label("room_name"), Submission.id.label("submission_id"), Submission.mark)
                     .select_from(Assessment).join(Classroom, Assessment.room_id == Classroom.id)
                     .outerjoin(Submission, and_(Submission.assessment_id == Assessment.id,
                                               Submission.learner_id == child.id))
                     .filter(Assessment.room_id.in_(enrolled), Assessment.due.between(today, today + timedelta(days=14)))
                     .order_by(Assessment.due, Assessment.id).limit(8).all())

        notices = (Announcement.query.filter(Announcement.archived.is_(False),
                   Announcement.audience.in_(("all", "parent")),
                   or_(Announcement.room_id.is_(None), Announcement.room_id.in_(enrolled)))
                   .order_by(Announcement.created.desc(), Announcement.id.desc()).limit(5).all())
        conversations = (Conversation.query.filter_by(parent_id=current_user.id, learner_id=child.id)
                         .filter(Conversation.room_id.in_(enrolled))
                         .join(Classroom, Conversation.room_id == Classroom.id)
                         .order_by(Conversation.updated.desc(), Conversation.id.desc()).limit(4).all())
        return render_template("stage18_parent.html", children=children, child=child, grade=grade,
                               start=start, today=today, progress=progress, tuition=tuition,
                               recent_bills=fees, upcoming=upcoming, cancelled=cancelled,
                               deadlines=deadlines, notices=notices, conversations=conversations)
