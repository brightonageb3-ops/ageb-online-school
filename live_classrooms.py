"""Teacher-controlled live class access using a teacher-hosted Google Meet.
The school never handles media or claims to control the external meeting.
"""
from datetime import datetime, timedelta, timezone
import re
from urllib.parse import urlsplit

from flask import abort, flash, jsonify, redirect, request, url_for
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

    models["LiveClass"] = LiveClass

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

    def close(rid):
        LiveClass.query.filter_by(room_id=rid).delete(synchronize_session=False)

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
        existing = db.session.get(LiveClass, rid)
        if existing:
            existing.host_id = current_user.id
            existing.topic = topic
            existing.meeting_url = link
            existing.expires = utc_now() + timedelta(minutes=int(duration))
        else:
            db.session.add(LiveClass(room_id=rid, host_id=current_user.id, topic=topic,
                                     meeting_url=link, expires=utc_now() + timedelta(minutes=int(duration))))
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

    @app.get("/classrooms/<int:rid>/live/join")
    @roles_required("admin", "teacher", "learner")
    def live_join(rid):
        room = room_for(rid)
        access(room)
        session = active(rid)
        if not session:
            flash("Joining is closed. Wait for the teacher to open a live class.", "info")
            return redirect(url_for("classroom", rid=rid))
        response = redirect(meet_link(session.meeting_url))
        response.headers["Referrer-Policy"] = "no-referrer"
        return response
