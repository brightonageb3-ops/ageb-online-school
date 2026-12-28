"""Class-level timetable routing. Private classroom membership remains separate."""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

CLASS_GROUPS = {"primary": [(f"P{i}", f"Primary {i} (P{i})") for i in range(1,8)],
                "olevel": [(f"S{i}", f"Senior {i} (S{i})") for i in range(1,5)],
                "alevel": [(f"S{i}", f"Senior {i} (S{i})") for i in range(5,7)]}
LEVEL_COURSE = {"Primary":"primary", "O'Level":"olevel", "A'Level":"alevel"}
CLASS_NAMES = dict(pair for group in CLASS_GROUPS.values() for pair in group)
NON_SCHOOL = "non-school"

def valid_class(course, code):
    return code in dict(CLASS_GROUPS.get(course, []))

def install_class_routing(app, db, User, Classroom, roles_required):
    m=app.extensions["ageb_models"]
    Enrollment, ParentLink, Audit = (m[k] for k in ("Enrollment","ParentLink","Audit"))
    class LearnerClass(db.Model):
        __tablename__="academic_learner_class"
        user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        confirmed=db.Column(db.String(12),nullable=True,index=True)
        requested=db.Column(db.String(12),nullable=True)
    class RoomClass(db.Model):
        __tablename__="academic_room_class"
        room_id=db.Column(db.Integer,db.ForeignKey("classroom.id"),primary_key=True)
        grade=db.Column(db.String(12),nullable=False,index=True)
    m.update(LearnerClass=LearnerClass,RoomClass=RoomClass)

    def profile(uid):
        return db.session.get(LearnerClass,uid)
    def room_grade(rid):
        row=db.session.get(RoomClass,rid)
        return row.grade if row else None
    def set_requested(uid,grade):
        if grade not in CLASS_NAMES: abort(400,description="Choose a valid school class.")
        row=profile(uid)
        if row is None:
            row=LearnerClass(user_id=uid);db.session.add(row)
        row.requested=grade
    def set_confirmed(uid,grade):
        if grade not in CLASS_NAMES and grade!=NON_SCHOOL:abort(400,description="Choose a valid class or non-school programme.")
        row=profile(uid)
        if row is None:
            row=LearnerClass(user_id=uid);db.session.add(row)
        row.confirmed=grade
        row.requested=None
    def confirm_registration(uid):
        row=profile(uid)
        if row and row.requested and not row.confirmed:
            set_confirmed(uid,row.requested)
    def tag_room(room,grade):
        if not valid_class(LEVEL_COURSE.get(room.level),grade):abort(400,description="Choose the exact class matching the classroom's education level.")
        row=db.session.get(RoomClass,room.id)
        if row:row.grade=grade
        else:db.session.add(RoomClass(room_id=room.id,grade=grade))
    def learner_ids_for_room(rid):
        """Single recipient rule, also used by automatic reminder job."""
        grade=room_grade(rid)
        q=db.session.query(User.id).filter(User.role=="learner",User.approved.is_(True),User.active.is_(True))
        if grade:
            return q.join(LearnerClass,LearnerClass.user_id==User.id).filter(LearnerClass.confirmed==grade)
        return q.join(Enrollment,Enrollment.learner_id==User.id).filter(Enrollment.room_id==rid)
    def rooms_for_learner_ids(ids):
        approved=db.session.query(User.id).filter(User.id.in_(ids),User.role=="learner",User.approved.is_(True),User.active.is_(True))
        grades=db.session.query(LearnerClass.confirmed).filter(LearnerClass.user_id.in_(approved),LearnerClass.confirmed.in_(list(CLASS_NAMES)))
        matched=db.session.query(RoomClass.room_id).filter(RoomClass.grade.in_(grades))
        enrolled=db.session.query(Enrollment.room_id).filter(Enrollment.learner_id.in_(approved))
        tagged=db.session.query(RoomClass.room_id)
        return Classroom.query.filter(db.or_(Classroom.id.in_(matched),db.and_(Classroom.id.in_(enrolled),~Classroom.id.in_(tagged))))
    def allowed_schedule_rooms():
        role=current_user.role
        if role=="admin":return Classroom.query
        if role=="teacher":return Classroom.query.filter_by(created_by_id=current_user.id)
        if role=="learner":return rooms_for_learner_ids([current_user.id])
        if role=="parent":
            ids=db.session.query(ParentLink.learner_id).filter_by(parent_id=current_user.id)
            return rooms_for_learner_ids(ids)
        return Classroom.query.filter(db.false())
    def can_open(rid):
        if not current_user.is_authenticated:return False
        if current_user.role in ("admin","teacher"):return True # only displayed for owned/allowed staff rooms
        return current_user.role=="learner" and db.session.get(Enrollment,(rid,current_user.id)) is not None

    @app.context_processor
    def class_context():
        learner=None
        if current_user.is_authenticated and current_user.role=="learner":
            learner=profile(current_user.id)
        reminder_enabled=False
        if current_user.is_authenticated and current_user.role in ("learner","parent"):
            reminder=db.session.get(m["ReminderPreference"],current_user.id)
            reminder_enabled=bool(reminder and reminder.enabled and reminder.email==current_user.email)
        return dict(lesson_reminder_enabled=reminder_enabled,class_groups=CLASS_GROUPS,level_courses=LEVEL_COURSE,class_names=CLASS_NAMES,
                    class_profile=profile,room_grade=room_grade,can_open_schedule_room=can_open,
                    my_class_profile=learner)

    @app.route("/account/class-level",methods=["GET","POST"])
    @roles_required("learner")
    def request_academic_class():
        if request.method=="POST":
            set_requested(current_user.id,request.form.get("academic_class",""))
            db.session.commit()
            flash("Class request saved. An administrator must confirm it before your timetable changes.","success")
            return redirect(url_for("request_academic_class"))
        return render_template("academic_class_profile.html", learner=current_user, assignment=profile(current_user.id), manage=False,
                               history=app.extensions["ageb_class_history"](current_user.id))

    @app.route("/admin/learners/<int:uid>/class",methods=["GET","POST"])
    @roles_required("admin")
    def confirm_academic_class(uid):
        learner=User.query.filter_by(id=uid,role="learner").first_or_404()
        if request.method=="POST":
            if request.form.get("confirm")!="yes":abort(400,description="Confirm the learner's class before changing timetable access.")
            grade=request.form.get("academic_class","")
            User.query.filter_by(id=uid).with_for_update().first_or_404()
            prior=profile(uid)
            previous=prior.confirmed if prior else None
            set_confirmed(uid,grade)
            if "ageb_class_history_add" in app.extensions:
                app.extensions["ageb_class_history_add"](uid,previous,grade)
            db.session.add(Audit(actor_id=current_user.id,action=f"Confirmed timetable class for learner {uid}: {grade}"))
            db.session.commit()
            flash("Learner's timetable class confirmed. Matching scheduled lessons now appear automatically.","success")
            return redirect(url_for("confirm_academic_class",uid=uid))
        return render_template("academic_class_profile.html",learner=learner,assignment=profile(uid),manage=True,
                               history=app.extensions["ageb_class_history"](uid))

    @app.post("/classrooms/<int:rid>/academic-class")
    @roles_required("admin","teacher")
    def classify_room(rid):
        room=db.get_or_404(Classroom,rid)
        if current_user.role=="teacher" and room.created_by_id!=current_user.id:abort(403)
        if request.form.get("confirm")!="yes":abort(400,description="Confirm that the selected class can see this classroom's scheduled lesson details.")
        tag_room(room,request.form.get("academic_class",""))
        db.session.add(Audit(actor_id=current_user.id,action=f"Set timetable class for classroom {rid}"))
        db.session.commit()
        flash("Classroom timetable assigned. Matching approved learners can see scheduled lessons.","success")
        return redirect(url_for("classroom",rid=rid))

    @app.post("/classrooms/<int:rid>/enrol-matching-class")
    @roles_required("admin","teacher")
    def enrol_matching_class(rid):
        room=db.get_or_404(Classroom,rid)
        if current_user.role=="teacher" and room.created_by_id!=current_user.id:abort(403)
        if not room_grade(rid) or request.form.get("confirm")!="yes":abort(400,description="Assign a class and confirm that its approved learners may access all classroom materials.")
        # Serialize bulk enrolment in this room with other bulk enrolments.
        Classroom.query.filter_by(id=rid).with_for_update().first_or_404()
        missing=learner_ids_for_room(rid).filter(~User.id.in_(db.session.query(Enrollment.learner_id).filter_by(room_id=rid))).all()
        for (uid,) in missing:db.session.add(Enrollment(room_id=rid,learner_id=uid))
        db.session.add(Audit(actor_id=current_user.id,action=f"Granted classroom access to {len(missing)} matching class learners in room {rid}"))
        try:db.session.commit()
        except IntegrityError:
            db.session.rollback()
            abort(400,description="Another enrolment changed at the same time. Reload the classroom and try again.")
        flash(f"Granted private classroom access to {len(missing)} matching approved learners.","success")
        return redirect(url_for("classroom",rid=rid))

    app.extensions["ageb_class_routing"] = dict(profile=profile,requested=set_requested,confirmed=set_confirmed,
        confirm_registration=confirm_registration,tag_room=tag_room,room_grade=room_grade,
        eligible_learners=learner_ids_for_room,allowed_schedule_rooms=allowed_schedule_rooms,
        rooms_for_learner_ids=rooms_for_learner_ids)
