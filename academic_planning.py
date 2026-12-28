"""Weekly lesson schedules and period-based report cards, using additive tables."""
from datetime import date, datetime, time, timedelta, timezone
from collections import defaultdict, Counter

from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from class_routing import LEVEL_COURSE
from parent_scope import selected_child

EAT = timezone(timedelta(hours=3))


def local_today():
    return datetime.now(EAT).date()


def local_stamp(naive_utc):
    if naive_utc is None:
        return "—"
    return naive_utc.replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%d %b %Y, %H:%M")


def utc_boundary(day):
    return datetime.combine(day, time.min, tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)


def parse_day(value, label):
    try:
        day = date.fromisoformat(value)
        if not 2000 <= day.year <= 2099:
            raise ValueError()
        return day
    except (TypeError, ValueError):
        abort(400, description=f"Select a valid {label}.")


def install_academic_planning(app, db, User, Classroom, roles_required):
    models = app.extensions["ageb_models"]
    Enrollment, ParentLink, Audit = (models[k] for k in ("Enrollment", "ParentLink", "Audit"))
    Assessment, Submission, Attendance = (models[k] for k in ("Assessment", "Submission", "Attendance"))
    LiveLesson, LiveAttendance = (models[k] for k in ("LiveLessonRecord", "LiveAttendance"))

    class ScheduleEntry(db.Model):
        __tablename__ = "schedule_entry"
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=False, index=True)
        title = db.Column(db.String(150), nullable=False)
        day = db.Column(db.Date, nullable=False, index=True)
        start_time = db.Column(db.Time, nullable=False)
        end_time = db.Column(db.Time, nullable=False)
        cancelled = db.Column(db.Boolean, nullable=False, default=False)
        room = db.relationship(Classroom)

    models["ScheduleEntry"] = ScheduleEntry
    app.jinja_env.filters["eat_stamp"] = local_stamp

    def log(message):
        db.session.add(Audit(actor_id=current_user.id, action=message))

    def staff_owns(room):
        return current_user.role == "admin" or (
            current_user.role == "teacher" and room.created_by_id == current_user.id)

    def allowed_rooms():
        return app.extensions["ageb_class_routing"]["allowed_schedule_rooms"]().distinct().order_by(Classroom.name).all()

    def owned_room(rid):
        room = db.get_or_404(Classroom, rid)
        if not staff_owns(room): abort(403)
        return room

    def schedule_input():
        title = request.form.get("title", "").strip()
        if not 1 <= len(title) <= 150:
            abort(400, description="Enter a lesson title.")
        day = parse_day(request.form.get("day"), "lesson date")
        try:
            start = time.fromisoformat(request.form.get("start_time", ""))
            end = time.fromisoformat(request.form.get("end_time", ""))
            if start.tzinfo or end.tzinfo or start.second or end.second or start.microsecond or end.microsecond or start >= end:
                raise ValueError()
        except ValueError:
            abort(400, description="Use a start and later end time on the same day.")
        if day < local_today():
            abort(400, description="Choose today or a future date.")
        return title, day, start, end

    def check_conflict(room, day, start, end, exclude=None):
        # Serialize concurrent scheduling for classes with the same assigned teacher.
        User.query.filter_by(id=room.created_by_id).with_for_update().first_or_404()
        q = (ScheduleEntry.query.join(Classroom).filter(
            Classroom.created_by_id == room.created_by_id, ScheduleEntry.day == day,
            ScheduleEntry.cancelled.is_(False), ScheduleEntry.start_time < end, ScheduleEntry.end_time > start))
        if exclude is not None:
            q = q.filter(ScheduleEntry.id != exclude)
        conflict = app.extensions.get("ageb_specialist_teacher_conflict")
        if conflict and conflict(room.created_by_id, *[datetime.combine(day, t, tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None) for t in (start, end)]):
            abort(400, description="That time overlaps a specialist school lesson for this teacher.")
        if q.first():
            abort(400, description=f"That time overlaps an existing lesson for this classroom manager on {day.isoformat()}.")

    def upcoming():
        ids = [r.id for r in allowed_rooms()]
        now = datetime.now(EAT)
        current_time = now.time().replace(tzinfo=None)
        return (ScheduleEntry.query.filter(ScheduleEntry.room_id.in_(ids),ScheduleEntry.cancelled.is_(False))
                .filter(db.or_(ScheduleEntry.day>now.date(),
                    db.and_(ScheduleEntry.day==now.date(),ScheduleEntry.end_time>current_time)))
                .order_by(ScheduleEntry.day,ScheduleEntry.start_time,ScheduleEntry.id).limit(3).all())

    app.extensions["ageb_upcoming_lessons"] = upcoming

    @app.get("/timetable")
    @roles_required("admin", "teacher", "learner", "parent")
    def timetable():
        children, child = selected_child(User, ParentLink)
        rooms = (app.extensions["ageb_class_routing"]["rooms_for_learner_ids"]([child.id])
                 .order_by(Classroom.name).all() if child else allowed_rooms())
        today = local_today()
        selected = parse_day(request.args["week"], "week") if "week" in request.args else today
        monday = selected - timedelta(days=selected.weekday())
        dates = [monday + timedelta(days=n) for n in range(7)]
        ids = [r.id for r in rooms]
        rid = request.args.get("room", type=int)
        if rid is not None:
            if rid not in ids: abort(403)
            ids = [rid]
        rows = (ScheduleEntry.query.filter(ScheduleEntry.room_id.in_(ids), ScheduleEntry.day >= dates[0],
                ScheduleEntry.day <= dates[-1]).order_by(ScheduleEntry.day, ScheduleEntry.start_time, ScheduleEntry.id).all())
        groups = defaultdict(list)
        for row in rows:
            groups[row.day].append(row)
        return render_template("timetable.html", rooms=rooms, dates=dates, groups=groups, today=today,
                               selected_room=rid, previous=monday-timedelta(days=7), following=monday+timedelta(days=7),
                               manage=current_user.role in ("teacher","admin"), children=children, child=child)

    @app.post("/timetable/create")
    @roles_required("admin", "teacher")
    def schedule_create():
        rid = request.form.get("room_id", type=int)
        if rid is None: abort(400, description="Choose a classroom.")
        room = owned_room(rid)
        if room.level in LEVEL_COURSE and not app.extensions["ageb_class_routing"]["room_grade"](rid):
            abort(400,description="Open this classroom and save its exact timetable class (P1–P7 or S1–S6) before publishing a new lesson.")
        title, day, start, end = schedule_input()
        repeat = request.form.get("weeks", type=int)
        if repeat not in range(1,13):
            abort(400, description="Choose between one and twelve weekly lessons.")
        dates = [day + timedelta(weeks=n) for n in range(repeat)]
        for d in dates:
            check_conflict(room,d,start,end)
        for d in dates:
            db.session.add(ScheduleEntry(room_id=rid,title=title,day=d,start_time=start,end_time=end))
        log(f"Scheduled {repeat} lesson(s) in classroom {rid}")
        db.session.commit()
        flash(f"Published {repeat} scheduled lesson(s).", "success")
        return redirect(url_for("timetable",week=day.isoformat(),room=rid))

    @app.route("/timetable/<int:sid>/edit", methods=["GET","POST"])
    @roles_required("admin","teacher")
    def schedule_edit(sid):
        row = db.get_or_404(ScheduleEntry,sid)
        room = owned_room(row.room_id)
        if row.cancelled or row.day < local_today():
            abort(400, description="Cancelled and past lessons cannot be edited.")
        if request.method == "POST":
            title,day,start,end = schedule_input()
            check_conflict(room,day,start,end,exclude=sid)
            row = ScheduleEntry.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()
            if row.cancelled or row.day < local_today() or (app.extensions.get("ageb_schedule_attendance_exists", lambda sid: False)(sid) or app.extensions.get("ageb_curriculum_covered_period", lambda sid: False)(sid)):
                abort(400, description="A period with recorded attendance or curriculum coverage, a cancelled period or a past period cannot be edited.")
            row.title,row.day,row.start_time,row.end_time=title,day,start,end
            log(f"Edited scheduled lesson {sid}")
            db.session.commit()
            flash("Scheduled lesson updated.", "success")
            return redirect(url_for("timetable",week=day.isoformat(),room=room.id))
        return render_template("schedule_edit.html",entry=row,today=local_today())

    @app.post("/timetable/<int:sid>/cancel")
    @roles_required("admin","teacher")
    def schedule_cancel(sid):
        row=db.get_or_404(ScheduleEntry,sid)
        room = owned_room(row.room_id)
        User.query.filter_by(id=room.created_by_id).with_for_update().first_or_404()
        row = ScheduleEntry.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()
        if (app.extensions.get("ageb_schedule_attendance_exists", lambda sid: False)(sid) or app.extensions.get("ageb_curriculum_covered_period", lambda sid: False)(sid)):
            abort(400, description="A period with recorded attendance or curriculum coverage cannot be cancelled.")
        if row.day < local_today(): abort(400, description="Past lessons cannot be cancelled.")
        if not row.cancelled:
            row.cancelled=True
            log(f"Cancelled scheduled lesson {sid}")
            db.session.commit()
            flash("Lesson cancelled. Learners can see the cancellation.", "success")
        return redirect(url_for("timetable",week=row.day.isoformat(),room=row.room_id))

    @app.get("/reports/<int:uid>/card")
    @roles_required("admin","teacher","learner","parent")
    def report_card(uid):
        learner = db.get_or_404(User,uid)
        if learner.role!="learner" or not learner.active or not learner.approved: abort(404)
        role=current_user.role
        room_ids=None
        if role=="learner" and uid!=current_user.id: abort(403)
        if role=="parent" and not db.session.get(ParentLink,(current_user.id,uid)): abort(403)
        if role=="teacher":
            # Teachers may see only the current classrooms they manage in which
            # this learner is enrolled, not marks or attendance from other teachers.
            room_ids=[r.id for r in Classroom.query.join(Enrollment).filter(
                Classroom.created_by_id==current_user.id,Enrollment.learner_id==uid).all()]
            if not room_ids: abort(403)
        today=local_today()
        start=parse_day(request.args.get("start",today.replace(day=1).isoformat()),"start date")
        end=parse_day(request.args.get("end",today.isoformat()),"end date")
        if end<start or (end-start).days>366:
            abort(400,description="Select a report period no longer than one year.")
        query=(db.session.query(Submission,Assessment,Classroom)
               .join(Assessment,Submission.assessment_id==Assessment.id)
               .join(Classroom,Assessment.room_id==Classroom.id)
               .filter(Submission.learner_id==uid,Assessment.due>=start,Assessment.due<=end))
        daily=Attendance.query.filter(Attendance.learner_id==uid,Attendance.day>=start,Attendance.day<=end)
        live=(db.session.query(LiveAttendance,LiveLesson)
              .join(LiveLesson,LiveAttendance.lesson_id==LiveLesson.id)
              .filter(LiveAttendance.learner_id==uid,LiveLesson.opened_at>=utc_boundary(start),
                      LiveLesson.opened_at<utc_boundary(end+timedelta(days=1))))
        if room_ids is not None:
            query=query.filter(Classroom.id.in_(room_ids))
            daily=daily.filter(Attendance.room_id.in_(room_ids))
            live=live.filter(LiveLesson.room_id.in_(room_ids))
        subjects={}
        total_score=total_possible=marked=pending=0
        for sub,task,room in query.order_by(Classroom.subject,Classroom.name,Assessment.due,Assessment.id):
            info=subjects.setdefault(room.id,dict(name=room.name,subject=room.subject,score=0,maximum=0,marked=0,pending=0))
            if sub.mark is None:
                info["pending"]+=1;pending+=1
            else:
                info["score"]+=sub.mark;info["maximum"]+=task.total;info["marked"]+=1
                total_score+=sub.mark;total_possible+=task.total;marked+=1
        for info in subjects.values():
            info["percent"]=round(info["score"]*100/info["maximum"],1) if info["maximum"] else None
        daily_counts=Counter(r.status for r in daily.all())
        live_counts=Counter(row.status for row,lesson in live.all())
        score=round(total_score*100/total_possible,1) if total_possible else None
        from report_grades import grade_for
        bands=app.extensions["ageb_report_grades"]()
        for item in subjects.values():
            item["grade"]=grade_for(item["percent"],bands)
        return render_template("report_card.html",learner=learner,start=start,end=end,generated=today,
                               grade_bands=bands,overall_grade=grade_for(score,bands),
                               subjects=list(subjects.values()),score=score,marked=marked,pending=pending,
                               daily=daily_counts,live=live_counts,limited=role=="teacher")
