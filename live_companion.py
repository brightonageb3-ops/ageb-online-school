"""A low-data, lesson-scoped companion for teacher-led live classes.

Video/audio remain on Google Meet. No learner-to-learner chat or media capture.
"""
from datetime import timedelta
import re
from flask import abort, flash, jsonify, redirect, render_template, request, url_for
from flask_login import current_user


def install_live_companion(app, db, User, roles_required, room_for, access,
                           can_manage, active, history_for, utc_now):
    models = app.extensions["ageb_models"]
    Enrollment, Attendance = models["Enrollment"], models["LiveAttendance"]

    class LiveBoard(db.Model):
        __tablename__ = "live_companion_board"
        lesson_id = db.Column(db.Integer, db.ForeignKey("live_lesson_record.id", ondelete="CASCADE"), primary_key=True)
        content = db.Column(db.Text, nullable=False, default="")
        revision = db.Column(db.Integer, nullable=False, default=0)

    class LiveParticipation(db.Model):
        __tablename__ = "live_companion_participation"
        lesson_id = db.Column(db.Integer, db.ForeignKey("live_lesson_record.id", ondelete="CASCADE"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        hand_up = db.Column(db.Boolean, nullable=False, default=False)
        question = db.Column(db.String(500), nullable=False, default="")
        question_pending = db.Column(db.Boolean, nullable=False, default=False)

    models.update(LiveBoard=LiveBoard, LiveParticipation=LiveParticipation)

    def purge(lesson_ids):
        if lesson_ids:
            LiveParticipation.query.filter(LiveParticipation.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)
            LiveBoard.query.filter(LiveBoard.lesson_id.in_(lesson_ids)).delete(synchronize_session=False)

    app.extensions["ageb_live_companion_purge"] = purge

    def context(rid, locked=False):
        room = room_for(rid, locked=locked)
        access(room)
        live = active(rid)
        lesson = history_for(live) if live else None
        return room, live, lesson, can_manage(room)

    def participating(lesson_id):
        return db.session.get(LiveParticipation, (lesson_id, current_user.id))

    def open_queue(lesson_id, rid):
        # Only managing staff receive the question queue; departed, disabled or
        # unapproved learners are excluded even if they submitted earlier.
        return (db.session.query(LiveParticipation, User.full_name)
                .join(User, User.id == LiveParticipation.learner_id)
                .join(Enrollment, db.and_(Enrollment.learner_id == User.id, Enrollment.room_id == rid))
                .filter(LiveParticipation.lesson_id == lesson_id,
                        User.active.is_(True), User.approved.is_(True), User.role == "learner",
                        db.or_(LiveParticipation.hand_up.is_(True), LiveParticipation.question_pending.is_(True)))
                .order_by(LiveParticipation.learner_id).limit(200).all())

    def shareable_resources(rid):
        # The library is installed after live classrooms. Resolve the model at request time.
        Item = models["LibraryItem"]
        return Item.query.filter(Item.archived.is_(False),
                                 db.or_(Item.room_id.is_(None), Item.room_id == rid))

    def shared_links(room, content):
        # Only explicit school reader paths become clickable. Never trust arbitrary hrefs.
        ids = list(dict.fromkeys(int(i) for i in re.findall(
            r"(?m)^/library/([1-9][0-9]{0,9})/read$", content) if int(i) <= 2147483647))[:50]
        if not ids:
            return []
        Item = models["LibraryItem"]
        allowed = {r.id: r for r in shareable_resources(room.id).filter(Item.id.in_(ids)).all()}
        return [{"title": allowed[i].title, "url": url_for("library_read", iid=i)}
                for i in ids if i in allowed]

    def resource_options(room, manage):
        if not manage:
            return []
        Item = models["LibraryItem"]
        return shareable_resources(room.id).order_by(Item.created.desc(), Item.id.desc()).limit(100).all()

    def snapshot(room, lesson, manage):
        board = db.session.get(LiveBoard, lesson.id)
        result = {"open": True, "lesson_id": lesson.id, "board": board.content if board else "",
                  "revision": board.revision if board else 0,
                  "resources": shared_links(room, board.content if board else "")}
        if manage:
            result["queue"] = [
                {"id": item.learner_id, "name": name, "hand": item.hand_up,
                 "question": item.question if item.question_pending else "",
                 "pending": item.question_pending}
                for item, name in open_queue(lesson.id, room.id)
            ]
        else:
            row = participating(lesson.id)
            attendance = db.session.get(Attendance, (lesson.id, current_user.id))
            result["mine"] = {"hand": bool(row and row.hand_up), "question": row.question if row else "",
                              "pending": bool(row and row.question_pending),
                              "checked_in": bool(attendance and attendance.checked_in_at)}
        return result

    def integer(name):
        try:
            value = int(request.form.get(name, ""))
        except (ValueError, TypeError):
            abort(400, description="Invalid classroom action.")
        if not 0 <= value <= 2147483647:
            abort(400, description="Invalid classroom action.")
        return value

    @app.get("/classrooms/<int:rid>/live/companion/state")
    @roles_required("admin", "teacher", "learner")
    def live_companion_state(rid):
        room, live, lesson, manage = context(rid)
        response = jsonify(snapshot(room, lesson, manage) if lesson else {"open": False})
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.route("/classrooms/<int:rid>/live/companion", methods=["GET", "POST"])
    @roles_required("admin", "teacher", "learner")
    def live_companion(rid):
        room, live, lesson, manage = context(rid, locked=request.method == "POST")
        if not lesson:
            flash("The live classroom is closed. Wait for your teacher to open another lesson.", "info")
            return redirect(url_for("classroom", rid=rid))

        if request.method == "POST":
            if integer("lesson_id") != lesson.id:
                abort(409, description="The lesson changed. Return to the classroom and open the current lesson.")
            action = request.form.get("action", "")
            if manage:
                if action == "publish":
                    text = request.form.get("board", "").strip()
                    if len(text) > 3000:
                        abort(400, description="Shared notes must be at most 3,000 characters.")
                    board = db.session.get(LiveBoard, lesson.id)
                    if integer("revision") != (board.revision if board else 0):
                        flash("The board changed while you were editing. Review the current notes before publishing again.", "warning")
                        db.session.rollback()
                        return render_template("live_companion.html", room=room, live=live,
                            lesson=lesson, manage=manage, state=snapshot(room, lesson, manage),
                            ends=(live.expires+timedelta(hours=3)).strftime("%H:%M EAT"),
                            draft=text, library_options=resource_options(room, manage)), 409
                    if board is None:
                        board = LiveBoard(lesson_id=lesson.id, content="", revision=0)
                        db.session.add(board)
                    board.content = text
                    board.revision += 1
                    flash("Shared lesson notes updated.", "success")
                elif action == "share_library":
                    item_id = integer("item_id")
                    Item = models["LibraryItem"]
                    item = shareable_resources(room.id).filter(Item.id == item_id).first_or_404()
                    board = db.session.get(LiveBoard, lesson.id)
                    link = url_for("library_read", iid=item.id)
                    content = board.content if board else ""
                    if link not in content.splitlines():
                        updated = (content.rstrip() + "\n\n" + link).strip()
                        if len(updated) > 3000:
                            abort(400, description="The notes board is full. Shorten the existing notes first.")
                        if board is None:
                            board = LiveBoard(lesson_id=lesson.id, content="", revision=0)
                            db.session.add(board)
                        board.content = updated
                        board.revision += 1
                    flash("Library reading link shared with enrolled learners.", "success")
                elif action in ("lower", "answer"):
                    learner_id = integer("learner_id")
                    row = db.session.get(LiveParticipation, (lesson.id, learner_id))
                    learner = db.session.get(User, learner_id)
                    enrolled = db.session.get(Enrollment, (rid, learner_id))
                    if (not row or not learner or not enrolled or not learner.active or
                            not learner.approved or learner.role != "learner"):
                        abort(404)
                    if action == "lower":
                        row.hand_up = False
                    else:
                        row.question_pending = False
                else:
                    abort(403)
            else:
                if action == "checkin":
                    # This is an explicit portal check-in only, not proof of
                    # attendance or a claim that Google Meet was joined.
                    row = db.session.get(Attendance, (lesson.id, current_user.id))
                    if row is None:
                        row = Attendance(lesson_id=lesson.id, learner_id=current_user.id, status="Pending")
                        db.session.add(row)
                    if row.checked_in_at is None:
                        row.checked_in_at = utc_now()
                    flash("Your check-in was recorded. Your teacher confirms attendance.", "success")
                elif action in ("raise", "lower", "question", "withdraw"):
                    row = participating(lesson.id)
                    if row is None:
                        row = LiveParticipation(lesson_id=lesson.id, learner_id=current_user.id,
                                                hand_up=False, question="", question_pending=False)
                        db.session.add(row)
                    if action == "raise":
                        row.hand_up = True
                    elif action == "lower":
                        row.hand_up = False
                    elif action == "withdraw":
                        row.question = ""
                        row.question_pending = False
                    elif action == "question":
                        question = request.form.get("question", "").strip()
                        if not 1 <= len(question) <= 500:
                            abort(400, description="Enter a question of 1–500 characters.")
                        if row.question_pending:
                            abort(409, description="Wait for your teacher or withdraw your previous question.")
                        row.question = question
                        row.question_pending = True
                        flash("Your question was sent to the teacher.", "success")
                else:
                    abort(403)
            db.session.commit()
            return redirect(url_for("live_companion", rid=rid), code=303)

        return render_template("live_companion.html", room=room, live=live,
            lesson=lesson, manage=manage, state=snapshot(room, lesson, manage),
            ends=(live.expires+timedelta(hours=3)).strftime("%H:%M EAT"), draft=None,
            library_options=resource_options(room, manage))
