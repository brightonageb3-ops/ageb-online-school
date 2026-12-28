"""Read-only progress dashboards. No new student records or schema changes."""
from collections import Counter, defaultdict
from datetime import timedelta
from sqlalchemy import case, func, and_, or_
from flask import abort, render_template, request
from flask_login import current_user
from academic_planning import local_today, parse_day, utc_boundary
from report_grades import grade_for

ROLES = ("admin", "teacher", "learner", "parent")

def percent(earned, possible):
    return round(100 * earned / possible, 1) if possible else None

def attendance_rate(counts):
    """Excused and pending entries are not confirmed present or absent."""
    return percent(counts.get("Present", 0), counts.get("Present", 0) + counts.get("Absent", 0))

def install_academic_progress(app, db, User, Classroom, roles_required):
    models = app.extensions["ageb_models"]
    Enrollment, ParentLink, Assessment, Submission, Attendance, LiveLesson, LiveAttendance = (
        models[k] for k in ("Enrollment", "ParentLink", "Assessment", "Submission", "Attendance",
                            "LiveLessonRecord", "LiveAttendance"))
    # Keep invalid legacy marks out of statistics rather than treating them as zero.
    valid = and_(Submission.mark.is_not(None), Assessment.total > 0,
                 Submission.mark >= 0, Submission.mark <= Assessment.total)

    def summary_columns():
        return (
            func.coalesce(func.sum(case((valid, Submission.mark), else_=0)), 0).label("earned"),
            func.coalesce(func.sum(case((valid, Assessment.total), else_=0)), 0).label("possible"),
            func.coalesce(func.sum(case((valid, 1), else_=0)), 0).label("marked"),
            func.coalesce(func.sum(case((Submission.mark.is_(None), 1), else_=0)), 0).label("pending"),
            func.coalesce(func.sum(case((and_(Submission.mark.is_not(None), ~valid), 1), else_=0)), 0).label("invalid"),
        )

    def stats(row=None, bands=None):
        s = {k: int(getattr(row, k, 0) or 0) for k in ("earned", "possible", "marked", "pending", "invalid")}
        s["percent"] = percent(s["earned"], s["possible"])
        s["grade"] = grade_for(s["percent"], bands)
        return s

    def period():
        today = local_today()
        start = parse_day(request.args.get("start", (today-timedelta(days=89)).isoformat()), "start date")
        end = parse_day(request.args.get("end", today.isoformat()), "end date")
        if end < start or (end-start).days > 366:
            abort(400, description="Select a period no longer than one year.")
        return start, end, today

    def authorized_learner(uid):
        learner = db.get_or_404(User, uid)
        if learner.role != "learner" or not learner.active or not learner.approved:
            abort(404)
        role = current_user.role
        if role == "learner" and current_user.id != uid:
            abort(403)
        if role == "parent" and not db.session.get(ParentLink, (current_user.id, uid)):
            abort(403)
        if role == "teacher":
            rooms = Classroom.query.join(Enrollment, Enrollment.room_id == Classroom.id).filter(
                Classroom.created_by_id == current_user.id, Enrollment.learner_id == uid)
            if rooms.first() is None:
                abort(403)
        else:
            # Historic results remain visible to the learner, linked parent and admin.
            rooms = Classroom.query.filter(or_(
                db.select(Enrollment.room_id).where(Enrollment.learner_id == uid,
                    Enrollment.room_id == Classroom.id).exists(),
                db.select(Submission.assessment_id).join(Assessment, Submission.assessment_id == Assessment.id)
                    .where(Submission.learner_id == uid, Assessment.room_id == Classroom.id).exists(),
                db.select(Attendance.room_id).where(Attendance.learner_id == uid,
                    Attendance.room_id == Classroom.id).exists(),
                db.select(LiveAttendance.lesson_id).join(LiveLesson, LiveAttendance.lesson_id == LiveLesson.id)
                    .where(LiveAttendance.learner_id == uid, LiveLesson.room_id == Classroom.id).exists()))
        return learner, rooms

    def selected_room(rooms):
        raw = request.args.get("room", "")
        if not raw:
            return None
        if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or not 1 <= int(raw) <= 2147483647:
            abort(400, description="Choose a valid classroom.")
        chosen = rooms.filter(Classroom.id == int(raw)).first()
        if chosen is None:
            abort(403)
        return chosen.id

    def marks_query(start, end):
        return db.session.query(*summary_columns()).select_from(Submission).join(
            Assessment, Submission.assessment_id == Assessment.id).filter(Assessment.due.between(start, end))

    def counts(query):
        return dict(Counter({status: int(n) for status, n in query.all()}))

    def attendance(uid, ids, start, end):
        daily = counts(db.session.query(Attendance.status, func.count()).filter(
            Attendance.learner_id == uid, Attendance.room_id.in_(ids), Attendance.day.between(start, end)
            ).group_by(Attendance.status))
        live = counts(db.session.query(LiveAttendance.status, func.count()).join(
            LiveLesson, LiveAttendance.lesson_id == LiveLesson.id).filter(
            LiveAttendance.learner_id == uid, LiveLesson.room_id.in_(ids),
            LiveLesson.opened_at >= utc_boundary(start), LiveLesson.opened_at < utc_boundary(end+timedelta(days=1))
            ).group_by(LiveAttendance.status))
        return daily, live

    def parent_snapshot(uid, start, end):
        # Same access and valid-mark calculations as the full progress report.
        if current_user.role != "parent":
            abort(403)
        _, rooms = authorized_learner(uid)
        ids = rooms.with_entities(Classroom.id).statement
        result = stats(marks_query(start, end).filter(
            Submission.learner_id == uid, Assessment.room_id.in_(ids)).one())
        daily, live = attendance(uid, ids, start, end)
        return dict(marks=result, daily=daily, live=live,
                    daily_rate=attendance_rate(daily), live_rate=attendance_rate(live))

    app.extensions["ageb_parent_progress_snapshot"] = parent_snapshot

    @app.get("/reports/<int:uid>/progress")
    @roles_required(*ROLES)
    def academic_progress(uid):
        learner, rooms = authorized_learner(uid)
        rid = selected_room(rooms)
        room_options = rooms.order_by(Classroom.subject, Classroom.name, Classroom.id).all()
        ids = [rid] if rid is not None else [room.id for room in room_options]
        start, end, today = period()
        bands = app.extensions["ageb_report_grades"]()
        previous_end = start-timedelta(days=1)
        previous_start = previous_end-(end-start)
        current = marks_query(start, end).filter(Submission.learner_id == uid, Assessment.room_id.in_(ids))
        previous = marks_query(previous_start, previous_end).filter(Submission.learner_id == uid, Assessment.room_id.in_(ids))
        overall, before = stats(current.one(), bands), stats(previous.one(), bands)
        change = round(overall["percent"]-before["percent"], 1) if overall["percent"] is not None and before["percent"] is not None else None
        subject_rows = current.add_columns(Classroom.id, Classroom.name, Classroom.subject).join(
            Classroom, Assessment.room_id == Classroom.id).group_by(
            Classroom.id, Classroom.name, Classroom.subject).order_by(Classroom.subject, Classroom.name).all()
        subjects = [dict(stats(r, bands), id=r.id, name=r.name, subject=r.subject) for r in subject_rows]
        # Bound trend aggregation to dates (at most 367), not raw submission bodies.
        date_rows = current.add_columns(Assessment.due).group_by(Assessment.due).order_by(Assessment.due).all()
        buckets = defaultdict(lambda: [0, 0, 0])
        for row in date_rows:
            if row.marked:
                key = row.due.replace(day=1)
                buckets[key][0] += row.earned
                buckets[key][1] += row.possible
                buckets[key][2] += row.marked
        trend = [dict(month=month.strftime("%b %Y"), percent=percent(v[0],v[1]), marked=v[2])
                 for month,v in sorted(buckets.items())]

        # No enrollment timestamps exist. Report currently enrolled classroom tasks with
        # no saved submission, but never assert that they were assigned to this learner.
        outstanding = db.session.query(Assessment.id, Assessment.title, Assessment.kind, Assessment.due,
                Classroom.name.label("room_name")).select_from(Assessment).join(
                Classroom, Assessment.room_id == Classroom.id).join(
                Enrollment, and_(Enrollment.room_id == Classroom.id, Enrollment.learner_id == uid)
                ).outerjoin(Submission, and_(Submission.assessment_id == Assessment.id, Submission.learner_id == uid)
                ).filter(Assessment.room_id.in_(ids), Assessment.due.between(start, end), Submission.id.is_(None))
        missing_count = outstanding.count()
        missing = outstanding.order_by(Assessment.due, Assessment.id).limit(30).all()
        recent = db.session.query(Assessment.title, Assessment.kind, Assessment.total, Assessment.due,
                Classroom.name.label("room_name"), Submission.mark, valid.label("valid")
                ).select_from(Submission).join(Assessment, Submission.assessment_id == Assessment.id).join(
                Classroom, Assessment.room_id == Classroom.id).filter(
                Submission.learner_id == uid, Assessment.room_id.in_(ids), Assessment.due.between(start,end)
                ).order_by(Assessment.due.desc(),Assessment.id.desc()).limit(50).all()
        daily, live = attendance(uid, ids, start, end)
        return render_template("academic_progress.html", learner=learner, rooms=room_options, selected=rid,
            start=start,end=end,today=today,prior_start=previous_start,prior_end=previous_end,
            overall=overall,before=before,change=change,subjects=subjects,trend=trend,
            daily=daily,live=live,daily_rate=attendance_rate(daily),live_rate=attendance_rate(live),
            missing=missing,missing_count=missing_count,recent=recent,
            limited=current_user.role=="teacher",bands=bands)

    @app.get("/classrooms/<int:rid>/progress")
    @roles_required("admin","teacher")
    def classroom_progress(rid):
        room = db.get_or_404(Classroom, rid)
        if current_user.role != "admin" and room.created_by_id != current_user.id:
            abort(403)
        start,end,today = period()
        raw = request.args.get("page","1")
        if not raw.isascii() or not raw.isdecimal() or len(raw)>6 or int(raw)<1:
            abort(400,description="Invalid page.")
        page=int(raw)
        roster = User.query.join(Enrollment, Enrollment.learner_id == User.id).filter(
            Enrollment.room_id == rid, User.role == "learner", User.active.is_(True), User.approved.is_(True))
        size = roster.count()
        pages = max(1,(size+49)//50)
        if page > pages:
            abort(404)
        students = roster.order_by(User.full_name,User.id).offset((page-1)*50).limit(50).all()
        ids = [u.id for u in students]
        roster_ids = db.select(User.id).join(Enrollment, Enrollment.learner_id == User.id).where(
            Enrollment.room_id == rid, User.role == "learner", User.active.is_(True), User.approved.is_(True))
        q = marks_query(start,end).filter(Assessment.room_id == rid, Submission.learner_id.in_(roster_ids))
        all_stats = stats(q.one())
        by_id = {r.learner_id:stats(r) for r in q.filter(Submission.learner_id.in_(ids)).add_columns(
            Submission.learner_id).group_by(Submission.learner_id).all()}
        daily = defaultdict(Counter)
        for uid,status,n in db.session.query(Attendance.learner_id,Attendance.status,func.count()).filter(
            Attendance.room_id == rid, Attendance.learner_id.in_(ids), Attendance.day.between(start,end)
            ).group_by(Attendance.learner_id,Attendance.status):
            daily[uid][status]=n
        live = defaultdict(Counter)
        for uid,status,n in db.session.query(LiveAttendance.learner_id,LiveAttendance.status,func.count()).join(
            LiveLesson,LiveAttendance.lesson_id == LiveLesson.id).filter(
            LiveLesson.room_id == rid,LiveAttendance.learner_id.in_(ids),
            LiveLesson.opened_at>=utc_boundary(start),LiveLesson.opened_at<utc_boundary(end+timedelta(days=1))
            ).group_by(LiveAttendance.learner_id,LiveAttendance.status):
            live[uid][status]=n
        rows=[dict(user=u,marks=by_id.get(u.id,stats()),daily=daily[u.id],live=live[u.id],
                   daily_rate=attendance_rate(daily[u.id]),live_rate=attendance_rate(live[u.id])) for u in students]
        return render_template("classroom_progress.html",room=room,start=start,end=end,overall=all_stats,
            rows=rows,size=size,page=page,pages=pages)
