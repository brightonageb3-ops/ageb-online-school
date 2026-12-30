"""Additional school records. Existing Stage 2 user and classroom tables are unchanged."""
from datetime import date, datetime, timezone, timedelta
from io import BytesIO
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user, logout_user
from werkzeug.utils import secure_filename
from learner_management import validate_fee_change
from pdf_reader import reader_response

def install(app, db, User, Classroom, roles_required):
    all_roles = ("admin", "teacher", "learner", "parent")
    staff = ("admin", "teacher")
    def field(name, limit=500, required=True):
        value = request.form.get(name, "").strip()
        if len(value) > limit or (required and not value):
            abort(400, description=f"Please enter a valid {name.replace('_', ' ')}.")
        return value
    def number(name, low=1, high=2147483647):
        try: value = int(request.form.get(name, ""))
        except ValueError: abort(400, description=f"Invalid {name}.")
        if not low <= value <= high: abort(400, description=f"Invalid {name}.")
        return value
    def day(name):
        try: return date.fromisoformat(request.form.get(name, ""))
        except ValueError: abort(400, description="Choose a valid date.")
    def person(uid, role):
        u = db.get_or_404(User, uid)
        if u.role != role or not u.active or not u.approved: abort(400, description=f"Select an active {role}.")
        return u
    def owns(room):
        return current_user.role == 'admin' or (current_user.role == 'teacher' and room.created_by_id == current_user.id)
    def managed(room):
        if not owns(room): abort(403)
    class Enrollment(db.Model):
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        learner = db.relationship(User)
        room = db.relationship(Classroom)
    class Lesson(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=False)
        title = db.Column(db.String(150), nullable=False)
        notes = db.Column(db.Text, nullable=False)
        meeting_url = db.Column(db.String(500))
        filename = db.Column(db.String(150))
        pdf = db.deferred(db.Column(db.LargeBinary))
    class Assessment(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), nullable=False)
        kind = db.Column(db.String(20), nullable=False)
        title = db.Column(db.String(150), nullable=False)
        questions = db.Column(db.Text, nullable=False)
        total = db.Column(db.Integer, nullable=False)
        due = db.Column(db.Date, nullable=False)
    class AssessmentPDF(db.Model):
        assessment_id = db.Column(db.Integer, db.ForeignKey("assessment.id"), primary_key=True)
        filename = db.Column(db.String(150), nullable=False)
        pdf = db.deferred(db.Column(db.LargeBinary, nullable=False))
    class Submission(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        assessment_id = db.Column(db.Integer, db.ForeignKey("assessment.id"), nullable=False)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        answer = db.Column(db.Text, nullable=False)
        mark = db.Column(db.Integer)
        feedback = db.Column(db.Text)
        submitted = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
        learner = db.relationship(User)
        assessment = db.relationship(Assessment)
        __table_args__ = (db.UniqueConstraint("assessment_id", "learner_id"),)
    class Attendance(db.Model):
        room_id = db.Column(db.Integer, db.ForeignKey("classroom.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        day = db.Column(db.Date, primary_key=True)
        status = db.Column(db.String(20), nullable=False)
        learner = db.relationship(User)
        room = db.relationship(Classroom)
    class ParentLink(db.Model):
        parent_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        parent = db.relationship(User, foreign_keys=[parent_id])
        learner = db.relationship(User, foreign_keys=[learner_id])
    class Fee(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        term = db.Column(db.String(80), nullable=False)
        amount = db.Column(db.Integer, nullable=False)
        paid = db.Column(db.Integer, nullable=False, default=0)
        learner = db.relationship(User)
        __table_args__ = (db.UniqueConstraint("learner_id", "term"),)
    class ResetRequired(db.Model):
        user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
    class Audit(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        actor_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        action = db.Column(db.String(250), nullable=False)
        created = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
        actor = db.relationship(User)
    def record(action): db.session.add(Audit(actor_id=current_user.id, action=action))
    def local_day():
        return datetime.now(timezone(timedelta(hours=3))).date()
    def enrolled(room_id, uid):
        return db.session.get(Enrollment, (room_id, uid)) is not None
    def access(room):
        if owns(room) or (current_user.role == 'learner' and enrolled(room.id, current_user.id)): return
        abort(403)
    def room_for(rid): return db.get_or_404(Classroom, rid)
    def people(role): return User.query.filter_by(role=role, approved=True, active=True).order_by(User.full_name).all()
    app.extensions["ageb_models"] = dict(Enrollment=Enrollment, Lesson=Lesson, Assessment=Assessment, AssessmentPDF=AssessmentPDF, Submission=Submission, Attendance=Attendance, ParentLink=ParentLink, Fee=Fee, ResetRequired=ResetRequired, Audit=Audit)
    @app.before_request
    def force_password_change():
        if current_user.is_authenticated and current_user.active and current_user.approved and request.endpoint not in ("password", "logout", "static"):
            if db.session.get(ResetRequired, current_user.id): return redirect(url_for("password"))
    @app.route("/account/password", methods=["GET", "POST"])
    @roles_required(*all_roles, "partner")
    def password():
        if request.method == "POST":
            old = field("current_password", 200)
            new = field("new_password", 200)
            if not current_user.check_password(old) or len(new) < 10 or new != request.form.get("confirm") or old == new:
                flash("Enter your current password and a different new password (10+ characters) twice.", "danger")
            else:
                current_user.set_password(new)
                reset = db.session.get(ResetRequired, current_user.id)
                if reset: db.session.delete(reset)
                record("Changed account password")
                db.session.commit()
                logout_user()
                flash("Password changed. Sign in again.", "success")
                return redirect(url_for("login"))
        return render_template("password.html")
    @app.post("/admin/users/<int:uid>/reset")
    @roles_required("admin")
    def reset_password(uid):
        u = db.get_or_404(User, uid)
        if u.id == current_user.id or u.role == "admin": abort(403)
        new = field("temporary_password", 200)
        if len(new) < 12: abort(400, description="Temporary password must be at least 12 characters.")
        u.set_password(new)
        if not db.session.get(ResetRequired, uid): db.session.add(ResetRequired(user_id=uid))
        record(f"Reset password for account {uid}")
        db.session.commit()
        flash("Temporary password set. Share it privately with the verified user; they must change it at sign-in.", "success")
        return redirect(url_for("admin_users"))
    @app.route("/classrooms/<int:rid>")
    @roles_required("admin", "teacher", "learner")
    def classroom(rid):
        room = room_for(rid)
        access(room)
        roster = Enrollment.query.filter_by(room_id=rid).all() if owns(room) else []
        lessons = Lesson.query.filter_by(room_id=rid).order_by(Lesson.id.desc()).all()
        tasks = Assessment.query.filter_by(room_id=rid).order_by(Assessment.due).all()
        return render_template("room.html", room=room, manage=owns(room), roster=roster, learners=people("learner") if owns(room) else [], teachers=people("teacher") if current_user.role=="admin" else [], lessons=lessons, tasks=tasks, today=local_day(), live_class=app.extensions["ageb_live_active"](rid))
    @app.post("/classrooms/<int:rid>/enrol")
    @roles_required(*staff)
    def enrol(rid):
        managed(room_for(rid))
        uid = person(number("learner_id"), "learner").id
        if not enrolled(rid, uid):
            db.session.add(Enrollment(room_id=rid, learner_id=uid))
            record(f"Enrolled learner {uid} in classroom {rid}")
            db.session.commit()
        flash("Learner is enrolled.", "success")
        return redirect(url_for("classroom", rid=rid))
    @app.post("/classrooms/<int:rid>/assign-teacher")
    @roles_required("admin")
    def assign_teacher(rid):
        room=Classroom.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
        teacher=person(number("teacher_id"),"teacher")
        if room.created_by_id != teacher.id:
            app.extensions["ageb_live_close"](rid)
        room.created_by_id=teacher.id
        record(f"Assigned teacher {teacher.id} to classroom {rid}")
        db.session.commit()
        flash("Classroom teacher assigned.", "success")
        return redirect(url_for("classroom",rid=rid))
    @app.post("/classrooms/<int:rid>/unenrol/<int:uid>")
    @roles_required(*staff)
    def unenrol(rid,uid):
        managed(room_for(rid))
        entry=db.session.get(Enrollment,(rid,uid))
        if entry:
            db.session.delete(entry)
            record(f"Removed learner {uid} from classroom {rid}")
            db.session.commit()
        flash("Classroom access removed. Historical records retained.", "success")
        return redirect(url_for("classroom",rid=rid))
    def read_pdf():
        upload = request.files.get("pdf")
        if not upload or not upload.filename:
            return None, None
        data = upload.read(5*1024*1024+1)
        safe = secure_filename(upload.filename)
        if not safe.lower().endswith(".pdf") or not data.startswith(b"%PDF-") or len(data)>5*1024*1024:
            abort(400, description="Upload a PDF up to 5 MB.")
        return data, safe[:-4][:140] + ".pdf"

    @app.post("/classrooms/<int:rid>/lesson")
    @roles_required(*staff)
    def add_lesson(rid):
        managed(room_for(rid))
        from urllib.parse import urlsplit
        link = field("meeting_url", 500, False)
        if link:
            parsed = urlsplit(link)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username: abort(400, description="Use a valid HTTPS lesson link.")
        data, filename = read_pdf()
        notes = field("notes",24000,False)
        if not notes and not data:
            abort(400, description="Enter lesson notes or upload a PDF.")
        db.session.add(Lesson(room_id=rid,title=field("title",150),notes=notes,meeting_url=link,filename=filename,pdf=data))
        record(f"Added lesson in classroom {rid}")
        db.session.commit()
        flash("Lesson published.", "success")
        return redirect(url_for("classroom", rid=rid))
    @app.get("/lessons/<int:lid>/lite")
    @roles_required("admin","teacher","learner")
    def lesson_lite(lid):
        lesson=db.get_or_404(Lesson,lid)
        room=room_for(lesson.room_id)
        access(room)
        return render_template("lesson_lite.html",lesson=lesson,room=room,partner=False,
                               back=url_for("classroom",rid=room.id))

    @app.get("/lessons/<int:lid>/download")
    @roles_required("admin","teacher","learner")
    def lesson_download(lid):
        lesson=db.get_or_404(Lesson,lid)
        access(room_for(lesson.room_id))
        if not lesson.pdf: abort(404)
        return send_file(BytesIO(lesson.pdf), mimetype="application/pdf", as_attachment=True, download_name=lesson.filename, max_age=0)
    @app.get("/lessons/<int:lid>/read")
    @roles_required("admin","teacher","learner")
    def lesson_read(lid):
        lesson=db.get_or_404(Lesson,lid);access(room_for(lesson.room_id))
        if not lesson.pdf: abort(404)
        return reader_response(lesson.title,lesson.pdf,url_for("classroom",rid=lesson.room_id),
                               url_for("lesson_download",lid=lid),url_for("lesson_inline",lid=lid),
                               url_for("lesson_read",lid=lid))

    @app.get("/lessons/<int:lid>/original")
    @roles_required("admin","teacher","learner")
    def lesson_inline(lid):
        lesson=db.get_or_404(Lesson,lid);access(room_for(lesson.room_id))
        if not lesson.pdf: abort(404)
        return send_file(BytesIO(lesson.pdf),mimetype="application/pdf",as_attachment=False,
                         download_name=lesson.filename,max_age=0)

    @app.post("/classrooms/<int:rid>/assessment")
    @roles_required(*staff)
    def add_assessment(rid):
        managed(room_for(rid))
        kind=field("kind",20)
        if kind not in ("Assignment","Examination"): abort(400)
        due=day("due")
        if due<local_day(): abort(400,description="Deadline must be today or later.")
        data, filename = read_pdf()
        questions = field("questions",24000,False)
        if not questions and not data:
            abort(400, description="Enter questions or upload a PDF examination or assignment.")
        task = Assessment(room_id=rid,kind=kind,title=field("title",150),questions=questions,total=number("total",1,1000),due=due)
        db.session.add(task)
        if data:
            db.session.flush()
            db.session.add(AssessmentPDF(assessment_id=task.id,filename=filename,pdf=data))
        record(f"Published {kind.lower()} in classroom {rid}")
        db.session.commit()
        flash("Assessment published.", "success")
        return redirect(url_for("classroom",rid=rid))
    @app.get("/assessment/<int:aid>/download")
    @roles_required("admin","teacher","learner")
    def assessment_download(aid):
        task = db.get_or_404(Assessment, aid)
        access(room_for(task.room_id))
        attachment = db.get_or_404(AssessmentPDF, aid)
        return send_file(BytesIO(attachment.pdf), mimetype="application/pdf", as_attachment=True,
                         download_name=attachment.filename, max_age=0)

    @app.route("/assessment/<int:aid>",methods=["GET","POST"])
    @roles_required("admin","teacher","learner")
    def assessment(aid):
        task=db.get_or_404(Assessment,aid)
        room=room_for(task.room_id)
        access(room)
        if task.kind=="Timed exam":
            if request.method=="POST": abort(400,description="Use the timed examination form.")
            return redirect(url_for("timed_exam",aid=aid))
        if task.kind=="Multiple choice":
            if request.method=="POST": abort(400,description="Use the multiple-choice examination form.")
            return redirect(url_for("quiz",aid=aid))
        mine=Submission.query.filter_by(assessment_id=aid,learner_id=current_user.id).first()
        if request.method=="POST":
            if current_user.role!="learner": abort(403)
            if mine or local_day()>task.due: abort(400,description="Already submitted or deadline passed.")
            db.session.add(Submission(assessment_id=aid,learner_id=current_user.id,answer=field("answer",24000)))
            db.session.commit()
            flash("Answer submitted for marking.", "success")
            return redirect(url_for("assessment",aid=aid))
        submissions=Submission.query.filter_by(assessment_id=aid).all() if owns(room) else []
        return render_template("assessment.html",task=task,room=room,mine=mine,submissions=submissions,manage=owns(room),today=local_day(),paper=db.session.get(AssessmentPDF,aid))
    @app.post("/submission/<int:sid>/mark")
    @roles_required(*staff)
    def mark(sid):
        sub=db.get_or_404(Submission,sid)
        managed(room_for(sub.assessment.room_id))
        if sub.assessment.kind in ("Multiple choice","Timed exam"): abort(400,description="Automatically marked exams cannot be changed here.")
        sub.mark=number("mark",0,sub.assessment.total)
        sub.feedback=field("feedback",4000,False)
        record(f"Marked submission {sid}")
        db.session.commit()
        flash("Mark and feedback released.", "success")
        return redirect(url_for("assessment",aid=sub.assessment_id))
    @app.post("/classrooms/<int:rid>/attendance")
    @roles_required(*staff)
    def attendance(rid):
        managed(room_for(rid))
        uid=person(number("learner_id"),"learner").id
        if not enrolled(rid,uid): abort(400)
        when=day("day"); status=field("status",20)
        if when>local_day() or status not in ("Present","Absent","Excused"): abort(400)
        row=db.session.get(Attendance,(rid,uid,when))
        changed = row is None or row.status != status
        if row: row.status=status
        else: db.session.add(Attendance(room_id=rid,learner_id=uid,day=when,status=status))
        record(f"Recorded attendance for learner {uid} in room {rid}")
        if changed:
            app.extensions["ageb_attendance_notice"](uid)
        db.session.commit()
        flash("Attendance saved.", "success")
        return redirect(url_for("classroom",rid=rid))
    @app.get("/classrooms/<int:rid>/attendance")
    @roles_required(*staff)
    def attendance_register(rid):
        room=room_for(rid); managed(room)
        return render_template("attendance.html",room=room,rows=Attendance.query.filter_by(room_id=rid).order_by(Attendance.day.desc()).all())
    @app.route("/admin/parents",methods=["GET","POST"])
    @roles_required("admin")
    def parents():
        if request.method=="POST":
            p=person(number("parent_id"),"parent"); l=person(number("learner_id"),"learner")
            if not db.session.get(ParentLink,(p.id,l.id)):
                db.session.add(ParentLink(parent_id=p.id,learner_id=l.id)); record(f"Linked parent {p.id} and learner {l.id}"); db.session.commit()
            flash("Parent link saved.", "success")
            return redirect(url_for("parents"))
        return render_template("parents.html",parents=people("parent"),learners=people("learner"),links=ParentLink.query.all())
    @app.post("/admin/parents/<int:pid>/<int:uid>/remove")
    @roles_required("admin")
    def unlink(pid,uid):
        row=db.session.get(ParentLink,(pid,uid))
        if row: db.session.delete(row); record(f"Removed parent {pid} link to learner {uid}"); db.session.commit()
        return redirect(url_for("parents"))
    @app.route("/reports")
    @roles_required(*all_roles)
    def reports():
        role=current_user.role
        if role=="admin": learners=people("learner")
        elif role=="parent": learners=[x.learner for x in ParentLink.query.filter_by(parent_id=current_user.id).all() if x.learner.active and x.learner.approved and x.learner.role=="learner"]
        elif role=="learner": learners=[current_user]
        else:
            rid=[r.id for r in Classroom.query.filter_by(created_by_id=current_user.id).all()]
            learners=User.query.join(Enrollment,Enrollment.learner_id==User.id).filter(Enrollment.room_id.in_(rid),User.active.is_(True),User.approved.is_(True),User.role=="learner").distinct().all()
        return render_template("reports.html",learners=learners)
    @app.get("/reports/<int:uid>")
    @roles_required(*all_roles)
    def report(uid):
        learner=person(uid,"learner")
        role=current_user.role
        if role=="learner" and uid!=current_user.id: abort(403)
        if role=="parent" and not db.session.get(ParentLink,(current_user.id,uid)): abort(403)
        s=Submission.query.filter_by(learner_id=uid)
        a=Attendance.query.filter_by(learner_id=uid)
        if role=="teacher":
            # Limit the original record view to the same current enrolled rooms as
            # the printable report and the performance dashboard.
            ids=[r.id for r in Classroom.query.join(Enrollment,Enrollment.room_id==Classroom.id).filter(
                Classroom.created_by_id==current_user.id,Enrollment.learner_id==uid).all()]
            if not ids: abort(403)
            s=s.join(Assessment).filter(Assessment.room_id.in_(ids))
            a=a.filter(Attendance.room_id.in_(ids))
        fees=Fee.query.filter_by(learner_id=uid).all() if role!="teacher" else []
        return render_template("report.html",learner=learner,submissions=s.all(),attendance=a.order_by(Attendance.day.desc()).all(),fees=fees)
    @app.route("/admin/fees",methods=["GET","POST"])
    @roles_required("admin")
    def fees():
        if request.method=="POST":
            learner=person(number("learner_id"),"learner")
            term=field("term",80); amount=number("amount",0,100000000)
            paid=number("paid",0,amount)
            row=Fee.query.filter_by(learner_id=learner.id,term=term).with_for_update().first()
            if row:
                validate_fee_change(app.extensions["ageb_models"],row,amount,paid)
                if (amount,paid)!=(row.amount,row.paid):
                    reason=field("reason",100)
                    if len(reason)<3: abort(400,description="Provide a reason for changing an existing bill.")
                    record(f"Fee {row.id}, learner {learner.id}: billed {row.amount}->{amount}; received {row.paid}->{paid}. Reason: {reason}")
                    row.amount=amount; row.paid=paid
            else:
                db.session.add(Fee(learner_id=learner.id,term=term,amount=amount,paid=paid))
                record(f"Created fee record for learner {learner.id}: billed {amount}; received {paid}")
            db.session.commit()
            flash("Fee record saved.", "success")
            return redirect(url_for("fees"))
        return render_template("fees.html",learners=people("learner"),fees=Fee.query.order_by(Fee.term.desc()).all(),admin_bill_actions=True,selected_learner=request.args.get("learner_id",type=int))
    @app.get("/admin/audit")
    @roles_required("admin")
    def audit():
        return render_template("audit.html",rows=Audit.query.order_by(Audit.id.desc()).limit(200).all())
