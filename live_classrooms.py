"""Teacher-controlled live class access using a teacher-hosted Google Meet.
The school never handles media or claims to control the external meeting.
"""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user


def utc_now():
    # Store naive UTC values consistently across SQLite and PostgreSQL.
    return datetime.now(timezone.utc).replace(tzinfo=None)


def meet_link(value):
    """Accept only a direct Google Meet code URL, not arbitrary redirects."""
    value = value.strip()
    try:
        if len(value) > 500 or any(c.isspace() or ord(c) < 32 for c in value):
            raise ValueError()
        u = urlsplit(value)
        if (u.scheme != "https" or u.netloc.lower() != "meet.google.com"
                or not re.fullmatch(r"/[a-z]{3}-[a-z]{4}-[a-z]{3}/?", u.path)):
            raise ValueError()
        # Strip optional query parameters and fragments; keep the canonical code.
        return "https://meet.google.com" + u.path.rstrip("/")
    except (ValueError, AttributeError):
        abort(400, description="Paste a Google Meet meeting link, such as https://meet.google.com/abc-defg-hij.")


def install_live_classrooms(app, db, User, Classroom, roles_required):
    models = app.extensions["ageb_models"]
    Enrollment, Audit = models["Enrollment"], models["Audit"]

    class LiveClass(db.Model):
        __tablename__ = "live_class"
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), primary_key=True)
        host_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        topic = db.Column(db.String(150), nullable=False)
        meeting_url = db.Column(db.String(100), nullable=False)
        expires = db.Column(db.DateTime, nullable=False)
        host = db.relationship(User)

    class LiveLessonRecord(db.Model):
        __tablename__ = "live_lesson_record"
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=False, index=True)
        host_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        topic = db.Column(db.String(150), nullable=False)
        opened_at = db.Column(db.DateTime, nullable=False)
        expires = db.Column(db.DateTime, nullable=False)
        closed_at = db.Column(db.DateTime)
        room = db.relationship(Classroom)
        host = db.relationship(User)

    class LiveAttendance(db.Model):
        __tablename__ = "live_attendance"
        lesson_id = db.Column(db.Integer, db.ForeignKey("live_lesson_record.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        checked_in_at = db.Column(db.DateTime)
        status = db.Column(db.String(15), nullable=False, default="Pending")
        learner = db.relationship(User)

    models.update(LiveClass=LiveClass, LiveLessonRecord=LiveLessonRecord, LiveAttendance=LiveAttendance)

    def can_manage(room):
        return current_user.role == "admin" or (
            current_user.role == "teacher" and room.created_by_id == current_user.id)

    def access(room):
        if can_manage(room):
            return
        if current_user.role == "learner" and db.session.get(Enrollment, (room.id, current_user.id)):
            return
        abort(403)

    def room_for(rid, locked=False):
        q = Classroom.query.filter_by(id=rid)
        if locked:
            q = q.populate_existing().with_for_update()
        return q.first_or_404()

    def active_rooms(room_ids):
        if not room_ids:
            return {}
        # Recheck the account of the staff member who opened the classroom.
        rows = (LiveClass.query.join(User, LiveClass.host_id == User.id)
                .join(Classroom, LiveClass.room_id == Classroom.id)
                .filter(LiveClass.room_id.in_(room_ids), LiveClass.expires > utc_now(),
                        User.active.is_(True), User.approved.is_(True))
                .filter(db.or_(User.role == "admin",
                    db.and_(User.role == "teacher", Classroom.created_by_id == User.id))).all())
        return {row.room_id: row for row in rows}

    def active(rid):
        return active_rooms([rid]).get(rid)

    def close_history(rid):
        # Retain history; expiration closes the joining window, never the Meet call.
        now = utc_now()
        lessons = LiveLessonRecord.query.filter_by(room_id=rid,closed_at=None).all()
        for lesson in lessons:
            lesson.closed_at = min(now,lesson.expires)
        app.extensions["ageb_live_companion_purge"]([lesson.id for lesson in lessons])

    def close(rid):
        close_history(rid)
        LiveClass.query.filter_by(room_id=rid).delete(synchronize_session=False)

    def history_for(session):
        return LiveLessonRecord.query.filter_by(room_id=session.room_id,expires=session.expires,
                                                 closed_at=None).order_by(LiveLessonRecord.id.desc()).first()


    def audit(message):
        db.session.add(Audit(actor_id=current_user.id, action=message))

    app.extensions["ageb_live_active"] = active
    app.extensions["ageb_live_rooms"] = active_rooms
    app.extensions["ageb_live_close"] = close

    @app.post("/classrooms/<int:rid>/live/start")
    @roles_required("admin", "teacher")
    def live_start(rid):
        room = room_for(rid, locked=True)
        if not can_manage(room):
            abort(403)
        if active(rid):
            abort(400, description="Close the existing live class before starting another.")
        topic = request.form.get("topic", "").strip()
        if not 1 <= len(topic) <= 150:
            abort(400, description="Enter the lesson topic (1–150 characters).")
        link = meet_link(request.form.get("meeting_url", ""))
        duration = request.form.get("duration", "")
        if duration not in {"30", "60", "90", "120"}:
            abort(400, description="Choose a valid joining window.")
        if request.form.get("host_ready") != "yes":
            abort(400, description="Confirm that you will host the meeting and check learner admission.")
        # Classroom row lock serializes competing starts on PostgreSQL.
        close_history(rid)
        opened = utc_now()
        expiry = opened + timedelta(minutes=int(duration))
        record = LiveLessonRecord(room_id=rid,host_id=current_user.id,topic=topic,opened_at=opened,expires=expiry)
        db.session.add(record)
        db.session.flush()
        roster = (Enrollment.query.join(User,Enrollment.learner_id==User.id)
                  .filter(Enrollment.room_id==rid,User.role=="learner",User.approved.is_(True),User.active.is_(True)).all())
        for entry in roster:
            db.session.add(LiveAttendance(lesson_id=record.id,learner_id=entry.learner_id,status="Pending"))
        existing = db.session.get(LiveClass, rid)
        if existing:
            existing.host_id = current_user.id
            existing.topic = topic
            existing.meeting_url = link
            existing.expires = expiry
        else:
            db.session.add(LiveClass(room_id=rid, host_id=current_user.id, topic=topic,
                                     meeting_url=link, expires=expiry))
        audit(f"Opened live classroom {rid}")
        db.session.commit()
        flash("Joining is now open. Open Google Meet to conduct the lesson.", "success")
        return redirect(url_for("classroom", rid=rid))

    @app.post("/classrooms/<int:rid>/live/end")
    @roles_required("admin", "teacher")
    def live_end(rid):
        room = room_for(rid, locked=True)
        if not can_manage(room):
            abort(403)
        close(rid)
        audit(f"Closed live classroom {rid}")
        db.session.commit()
        flash("School joining is closed. End the meeting for everyone in Google Meet too.", "success")
        return redirect(url_for("classroom", rid=rid))

    @app.get("/classrooms/<int:rid>/live/status")
    @roles_required("admin", "teacher", "learner")
    def live_status(rid):
        room = room_for(rid)
        access(room)
        session = active(rid)
        # Only the internal join route is shown, not the external meeting URL.
        if not session:
            return jsonify(open=False)
        end = session.expires.replace(tzinfo=timezone.utc)
        return jsonify(open=True, topic=session.topic, host=session.host.full_name,
                       expires=end.isoformat(), join_url=url_for("live_join", rid=rid))

    @app.route("/classrooms/<int:rid>/live/join",methods=["GET","POST"])
    @roles_required("admin", "teacher", "learner")
    def live_join(rid):
        room = room_for(rid,locked=request.method=="POST")
        access(room)
        session = active(rid)
        if not session:
            flash("Joining is closed. Wait for the teacher to open a live class.", "info")
            return redirect(url_for("classroom", rid=rid))
        # A POST from the actual learner button is a check-in attempt only.
        # GET navigation/prefetch must never record attendance.
        destination = meet_link(session.meeting_url)
        if request.method=="POST" and current_user.role=="learner":
            record = history_for(session)
            if record:
                row = db.session.get(LiveAttendance,(record.id,current_user.id))
                if row is None:
                    row=LiveAttendance(lesson_id=record.id,learner_id=current_user.id,status="Pending")
                    db.session.add(row)
                if row.checked_in_at is None:
                    row.checked_in_at=utc_now()
                db.session.commit()
        # Keep the POST/redirect on AGEB. Chromium can enforce form-action
        # 'self' on a form's cross-origin redirect, leaving a blank tab.
        # The GET page provides a normal top-level link (no popup or iframe).
        if request.method == "POST":
            return redirect(url_for("live_join", rid=rid), code=303)
        return render_template("live_join.html", room=room, live_class=session,
                               meeting_url=destination,
                               meeting_code=destination.rsplit("/", 1)[-1],
                               is_learner=current_user.role == "learner")

    @app.get("/classrooms/<int:rid>/live/attendance")
    @roles_required("admin","teacher")
    def live_attendance_register(rid):
        room=room_for(rid)
        if not can_manage(room): abort(403)
        rows=LiveLessonRecord.query.filter_by(room_id=rid).order_by(LiveLessonRecord.opened_at.desc()).limit(100).all()
        ids=[lesson.id for lesson in rows]
        counts={}
        for lesson_id,status,n in (db.session.query(LiveAttendance.lesson_id,LiveAttendance.status,db.func.count())
                                    .filter(LiveAttendance.lesson_id.in_(ids))
                                    .group_by(LiveAttendance.lesson_id,LiveAttendance.status).all()):
            counts.setdefault(lesson_id,{})[status]=n
        current=active(rid)
        current_record=history_for(current) if current else None
        return render_template("live_attendance_register.html",room=room,rows=rows,counts=counts,active_record_id=current_record.id if current_record else None)

    @app.route("/classrooms/<int:rid>/live/attendance/<int:lid>",methods=["GET","POST"])
    @roles_required("admin","teacher")
    def live_attendance_review(rid,lid):
        room=room_for(rid,locked=request.method=="POST")
        if not can_manage(room): abort(403)
        lesson=LiveLessonRecord.query.filter_by(id=lid,room_id=rid).first_or_404()
        rows=(LiveAttendance.query.filter_by(lesson_id=lid).join(User,LiveAttendance.learner_id==User.id)
              .order_by(User.full_name, User.id).all())
        if request.method=="POST":
            # Require a complete, exact roster. Refresh if another learner joined.
            fields={f"status_{row.learner_id}" for row in rows}
            submitted={k for k in request.form if k.startswith("status_")}
            if fields!=submitted:
                abort(400,description="The roster changed. Reload the attendance page and review again.")
            allowed={"Pending","Present","Absent","Excused"}
            updated=0
            for row in rows:
                state=request.form.get(f"status_{row.learner_id}","")
                if state not in allowed: abort(400,description="Invalid attendance status.")
                if state!=row.status:
                    old=row.status
                    row.status=state
                    audit(f"Live lesson {lid}, learner {row.learner_id}: {old} -> {state}")
                    updated+=1
                    if state!="Pending":
                        app.extensions["ageb_attendance_notice"](row.learner_id)
            db.session.commit()
            flash(f"Saved attendance; {updated} learner record(s) changed.","success")
            return redirect(url_for("live_attendance_review",rid=rid,lid=lid))
        return render_template("live_attendance_review.html",room=room,lesson=lesson,rows=rows,now=utc_now())


    from live_companion import install_live_companion
    install_live_companion(app, db, User, roles_required, room_for, access,
                           can_manage, active, history_for, utc_now)
