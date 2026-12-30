"""Stage 21A: supervised delivery, scoped attendance, contingency planning and in-app alerts."""
from datetime import datetime, timedelta, timezone
from collections import Counter
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from academic_planning import EAT, local_stamp, local_today
from class_routing import CLASS_NAMES, LEVEL_COURSE
from communication_centre import notification_key
from parent_scope import selected_child
from school_partnerships import now

STATUSES = ("Present", "Late", "Absent", "Excused")
REASONS = ("Unavailable", "Connectivity difficulty", "Other scheduling issue")
EVENTS = {"assigned": "Specialist lesson assigned", "ready": "Lesson link prepared",
          "unavailable": "Teacher needs assistance", "rescheduled": "Lesson rescheduled",
          "substituted": "Replacement teacher assigned", "cancelled": "Lesson cancelled",
          "delivered": "Lesson marked delivered"}
RECENT_DAYS = 30


def install_lesson_delivery(app, db, User, Classroom, roles_required):
    m = app.extensions["ageb_models"]
    R, A, P, School, Member, Lesson, Grant, Progress, Schedule, Enrollment, ParentLink, Read, Audit, RoomClass, LearnerClass = (
        m[k] for k in ("SpecialistRequest", "SpecialistAssignment", "SpecialistProfile", "PartnerSchool",
                       "PartnerMember", "PartnerLesson", "PartnerGrant", "PartnerProgress", "ScheduleEntry",
                       "Enrollment", "ParentLink", "NotificationRead", "Audit", "RoomClass", "LearnerClass"))
    ops = app.extensions["ageb_specialist_ops"]

    class DeliveryIssue(db.Model):
        __tablename__ = "delivery_issue"
        request_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), primary_key=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        reason = db.Column(db.String(40), nullable=False)
        opened = db.Column(db.DateTime, nullable=False, default=now)
        resolved = db.Column(db.DateTime)

    class DeliveryEvent(db.Model):
        __tablename__ = "delivery_event"
        id = db.Column(db.Integer, primary_key=True)
        request_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), nullable=False, index=True)
        teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        previous_teacher_id = db.Column(db.Integer, db.ForeignKey("user.id"), index=True)
        kind = db.Column(db.String(20), nullable=False)
        starts = db.Column(db.DateTime, nullable=False)
        ends = db.Column(db.DateTime, nullable=False)
        created = db.Column(db.DateTime, nullable=False, default=now)
        booking = db.relationship(R)

    class PartnerLessonAttendance(db.Model):
        __tablename__ = "delivery_partner_attendance"
        request_id = db.Column(db.Integer, db.ForeignKey("specialist_request.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("partner_member.user_id", ondelete="CASCADE"), primary_key=True)
        status = db.Column(db.String(12), nullable=False)
        recorded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        recorded_at = db.Column(db.DateTime, nullable=False, default=now)

    class ScheduledLessonAttendance(db.Model):
        __tablename__ = "delivery_schedule_attendance"
        schedule_id = db.Column(db.Integer, db.ForeignKey("schedule_entry.id"), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True, index=True)
        status = db.Column(db.String(12), nullable=False)
        recorded_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        recorded_at = db.Column(db.DateTime, nullable=False, default=now)
        entry = db.relationship(Schedule)
        learner = db.relationship(User, foreign_keys=[learner_id])

    m.update(DeliveryIssue=DeliveryIssue, DeliveryEvent=DeliveryEvent,
             PartnerLessonAttendance=PartnerLessonAttendance, ScheduledLessonAttendance=ScheduledLessonAttendance)
    I, E, PA, SA = DeliveryIssue, DeliveryEvent, PartnerLessonAttendance, ScheduledLessonAttendance

    def log(action):
        db.session.add(Audit(actor_id=current_user.id, action=action))

    def done(message, endpoint="partner_delivery", **params):
        db.session.commit()
        flash(message, "success")
        return redirect(url_for(endpoint, **params))

    def issue(rid):
        row = db.session.get(I, rid, populate_existing=True)
        return row if row and row.resolved is None else None

    def emit(booking, teacher_id, kind, previous_teacher_id=None):
        db.session.add(E(request_id=booking.id, teacher_id=teacher_id, previous_teacher_id=previous_teacher_id,
                         kind=kind, starts=booking.starts, ends=booking.ends))
    app.extensions["ageb_delivery_event"] = emit
    app.extensions["ageb_delivery_blocked"] = lambda rid: issue(rid) is not None
    app.extensions["ageb_schedule_attendance_exists"] = lambda sid: SA.query.filter_by(schedule_id=sid).first() is not None

    def lesson_lock(lid):
        # Serialize join/review against specialist replacement and cancellation.
        A.query.filter_by(lesson_id=lid).populate_existing().with_for_update().first()
    app.extensions["ageb_delivery_lock_lesson"] = lesson_lock

    def member():
        return ops["membership"]()

    def scope_booking(query, role=None):
        role = role or current_user.role
        if role == "admin":
            return query
        if role == "teacher":
            return query.filter(A.teacher_id == current_user.id)
        mem = member()
        if mem.role == "coordinator":
            return query.filter(R.school_id == mem.school_id)
        if mem.role == "teacher":
            return query.filter(db.or_(A.teacher_id == mem.user_id,
                        db.and_(R.school_id == mem.school_id, R.grade == mem.grade)))
        return query.filter(R.school_id == mem.school_id, R.grade == mem.grade)

    def partner_roster(booking):
        return (User.query.join(Member, Member.user_id == User.id)
                .filter(Member.school_id == booking.school_id, Member.grade == booking.grade,
                        Member.role == "learner", Member.active.is_(True),
                        User.role == "partner", User.active.is_(True), User.approved.is_(True))
                .order_by(User.full_name, User.id))

    def partner_totals(booking):
        ids = partner_roster(booking).with_entities(User.id).statement
        marks = PA.query.filter(PA.request_id == booking.id, PA.learner_id.in_(ids)).all()
        tally = Counter(row.status for row in marks)
        return dict(tally=tally, recorded=len(marks), roster=partner_roster(booking).count())

    def can_plan(assignment):
        b = assignment.booking
        return (assignment.status == "scheduled" and b.school.status == "approved" and
                now() < b.starts - timedelta(minutes=10) and not Progress.query.filter_by(lesson_id=assignment.lesson_id).first())

    def needs_action(a):
        return (a.status == "scheduled" and (not a.booking.school.status == "approved" or
                  not app.extensions["ageb_specialist_lesson_allowed"](a.lesson_id)))

    @app.get("/partners/delivery")
    @roles_required("admin", "teacher", "partner")
    def partner_delivery():
        role = current_user.role
        if role == "partner":
            role = member().role
            if role == "learner":
                return redirect(url_for("partner_delivery_alerts"))
        q = scope_booking(A.query.join(R))
        cutoff = now() - timedelta(days=RECENT_DAYS)
        assignments = q.filter(R.ends >= cutoff).order_by(R.starts.desc()).limit(150).all()
        # Partner teachers can see aggregate attendance for their own school's class or their assignment.
        stats = dict(scheduled=0, delivered=0, cancelled=0, attention=0, recorded=0)
        totals, issues, attention, plannable = {}, {}, {}, {}
        for a in assignments:
            stats[a.status] = stats.get(a.status, 0) + 1
            attention[a.request_id] = needs_action(a)
            stats["attention"] += int(attention[a.request_id])
            totals[a.request_id] = partner_totals(a.booking)
            stats["recorded"] += totals[a.request_id]["recorded"]
            issues[a.request_id] = issue(a.request_id)
            plannable[a.request_id] = can_plan(a)
        return render_template("partner_delivery.html", assignments=assignments, role=role, stats=stats,
                               totals=totals, issues=issues, attention=attention, plannable=plannable,
                               reasons=REASONS, grades=CLASS_NAMES, now=now(), statuses=STATUSES)

    @app.post("/partners/delivery/<int:rid>/unavailable")
    @roles_required("teacher", "partner")
    def partner_delivery_unavailable(rid):
        if current_user.role == "partner":
            mem = member()
            if mem.role != "teacher":
                abort(403)
            ops["lock_school"](mem.school_id)
        user = ops["lock_user"](current_user.id)
        a = A.query.filter_by(request_id=rid, teacher_id=user.id).populate_existing().with_for_update().first_or_404()
        if not ops["can_teach"](user, a.booking.grade) or a.status != "scheduled" or a.booking.ends <= now():
            abort(400, description="Only your active upcoming or ongoing assignment can be flagged.")
        reason = request.form.get("reason")
        if reason not in REASONS or request.form.get("confirm") != "yes":
            abort(400, description="Select a scheduling reason and confirm.")
        if issue(rid):
            abort(400, description="The administrator has already been alerted.")
        row = db.session.get(I, rid)
        if row is None:
            row = I(request_id=rid)
            db.session.add(row)
        row.teacher_id, row.reason, row.opened, row.resolved = user.id, reason, now(), None
        # Old meeting URLs cannot be withdrawn externally. Stop new portal joins.
        a.lesson.meeting_url = None
        emit(a.booking, user.id, "unavailable")
        log(f"Specialist assignment {rid} needs delivery assistance")
        return done("Administrator and school alerted. New joins are paused until resolved.")

    def period(values):
        try:
            starts, ends = [datetime.fromisoformat(values.get(k, "")) for k in ("starts", "ends")]
            if any(v.tzinfo or v.second or v.microsecond for v in (starts, ends)):
                raise ValueError()
            starts, ends = [v.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None) for v in (starts, ends)]
            if not now()+timedelta(minutes=10) < starts < ends <= now()+timedelta(days=60) or ends-starts > timedelta(hours=3):
                raise ValueError()
            return starts, ends
        except (ValueError, OverflowError):
            abort(400, description="Choose a lesson starting more than ten minutes from now, within 60 days, up to three hours.")

    def candidate(p, a, starts, ends):
        b = a.booking
        if issue(b.id) and p.teacher_id == a.teacher_id and starts < b.ends and ends > b.starts:
            # An unavailable teacher is not suggested for an overlapping original period.
            return False
        return ops["eligible"](p, b, starts, ends, exclude=b.id)

    def school_conflict(b, starts, ends):
        return R.query.join(A).filter(R.school_id == b.school_id, R.grade == b.grade, R.id != b.id,
                   A.status == "scheduled", R.starts < ends, R.ends > starts).first() is not None

    def stamp(dt):
        return dt.replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%Y-%m-%dT%H:%M")

    @app.route("/partners/delivery/<int:rid>/plan", methods=["GET","POST"])
    @roles_required("admin")
    def partner_delivery_plan(rid):
        a = db.get_or_404(A, rid)
        b = a.booking
        if request.method == "POST":
            starts, ends = period(request.form)
            p = db.get_or_404(P, request.form.get("profile_id", type=int))
            ops["lock_school"](b.school_id)
            # Request/teacher/assignment lock order matches coordination assignment/cancellation.
            b = R.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
            current = A.query.filter_by(request_id=rid).populate_existing().first_or_404()
            old_id = current.teacher_id
            for uid in sorted(set([old_id,p.teacher_id])):
                ops["lock_user"](uid)
            a = A.query.filter_by(request_id=rid).populate_existing().with_for_update().first_or_404()
            p = P.query.filter_by(id=p.id).populate_existing().with_for_update().first_or_404()
            if (a.teacher_id != old_id or not can_plan(a) or request.form.get("confirm") != "yes"
                    or request.form.get("revision") != revision(a) or not candidate(p, a, starts, ends)
                    or school_conflict(b, starts, ends)):
                abort(400, description="The plan changed, is no longer available, or the lesson has already opened. Review again.")
            if (a.profile_id == p.id and (b.starts,b.ends)==(starts,ends) and not issue(rid)):
                abort(400, description="Choose a revised lesson period or replacement teacher.")
            changed_teacher = a.teacher_id != p.teacher_id
            a.profile_id, a.teacher_id = p.id, p.teacher_id
            b.starts, b.ends = starts, ends
            a.lesson.starts, a.lesson.ends, a.lesson.host = starts, ends, p.teacher.full_name
            a.lesson.meeting_url = None
            if changed_teacher:
                a.lesson.notes = "Replacement specialist assigned by AGEB ONLINE SCHOOLS. Updated lesson instructions will be provided."
            active_issue = issue(rid)
            if active_issue:
                active_issue.resolved = now()
            emit(b, p.teacher_id, "substituted" if changed_teacher else "rescheduled", previous_teacher_id=old_id)
            log(f"Replanned specialist assignment {rid}; teacher {old_id} to {p.teacher_id}")
            return done("Updated timetable published. The host must provide a new meeting link.")
        if not can_plan(a):
            abort(400, description="This lesson cannot be replanned after its join window opens or progress is recorded. Cancel and create a fresh request if necessary.")
        starts, ends = period(request.args) if "starts" in request.args or "ends" in request.args else (b.starts,b.ends)
        profiles = P.query.filter_by(status="verified", subject=b.subject, grade=b.grade).order_by(P.id).all()
        matches = [] if school_conflict(b, starts, ends) else [p for p in profiles if candidate(p,a,starts,ends)]
        return render_template("delivery_plan.html", booking=b, assignment=a, matches=matches,
                               starts=stamp(starts), ends=stamp(ends), revision=revision(a), grades=CLASS_NAMES)

    def revision(a):
        b=a.booking
        return notification_key("plan", b.id, a.teacher_id, a.profile_id, b.starts, b.ends,
                                a.status, issue(b.id).opened if issue(b.id) else None)

    def manage_partner_attendance(rid, lock=False):
        a = db.get_or_404(A, rid)
        b = a.booking
        if current_user.role == "partner":
            mem = member()
            if mem.role != "coordinator" or mem.school_id != b.school_id:
                abort(404)
        if lock:
            ops["lock_school"](b.school_id)
            a = A.query.filter_by(request_id=rid).populate_existing().with_for_update().first_or_404()
            b = a.booking
            if current_user.role == "partner" and (member().school_id != b.school_id or member().role != "coordinator"):
                abort(403)
        if b.school.status != "approved" or a.status != "delivered" or b.ends > now():
            abort(400, description="Confirm delivery before recording attendance for a completed lesson.")
        return a

    @app.route("/partners/delivery/<int:rid>/attendance", methods=["GET","POST"])
    @roles_required("admin","partner")
    def partner_delivery_attendance(rid):
        a = manage_partner_attendance(rid, request.method == "POST")
        b = a.booking
        if request.method == "POST":
            uid = request.form.get("learner_id", type=int)
            status = request.form.get("status")
            if status not in STATUSES or request.form.get("confirm") != "yes":
                abort(400)
            if not partner_roster(b).filter(User.id == uid).first():
                abort(404)
            row = db.session.get(PA, (rid,uid))
            if row is None:
                row = PA(request_id=rid, learner_id=uid)
                db.session.add(row)
            row.status, row.recorded_by, row.recorded_at = status, current_user.id, now()
            log(f"Recorded specialist attendance: request {rid}, learner {uid}, {status}")
            return done("Attendance saved.", "partner_delivery_attendance", rid=rid)
        people = partner_roster(b).limit(300).all()
        marks = {row.learner_id: row for row in PA.query.filter_by(request_id=rid).all()}
        return render_template("delivery_register.html", title=b.topic, detail=f"{b.school.name} · {CLASS_NAMES[b.grade]} · {local_stamp(b.starts)} EAT",
                               people=people, marks=marks, statuses=STATUSES, partner=True, back=url_for("partner_delivery"))

    # Same-lesson real classroom attendance uses the enrolled roster, not just
    # class-level timetable visibility. Existing daily records remain separate.
    def ordinary_roster(entry):
        q = (User.query.join(Enrollment, Enrollment.learner_id == User.id)
             .filter(Enrollment.room_id == entry.room_id, User.role == "learner",
                     User.active.is_(True), User.approved.is_(True)))
        if entry.room.level in LEVEL_COURSE:
            rc = db.session.get(RoomClass, entry.room_id)
            if rc is None:
                return q.filter(db.false())
            q = q.join(LearnerClass, LearnerClass.user_id == User.id).filter(LearnerClass.confirmed == rc.grade)
        return q.order_by(User.full_name,User.id)

    def ordinary_register(entry, lock=False):
        if current_user.role != "admin" and entry.room.created_by_id != current_user.id:
            abort(403)
        if lock:
            # The timetable editor uses the teacher lock; re-read schedule after it.
            ops["lock_user"](entry.room.created_by_id)
            entry = Schedule.query.filter_by(id=entry.id).populate_existing().with_for_update().first_or_404()
            if current_user.role != "admin" and entry.room.created_by_id != current_user.id:
                abort(403)
        end = datetime.combine(entry.day, entry.end_time, tzinfo=EAT)
        if entry.cancelled or datetime.now(EAT) < end:
            abort(400, description="Only completed, non-cancelled periods can be marked.")
        return entry

    @app.route("/timetable/<int:sid>/attendance", methods=["GET","POST"])
    @roles_required("admin","teacher")
    def scheduled_lesson_attendance(sid):
        entry = ordinary_register(db.get_or_404(Schedule,sid), request.method=="POST")
        if request.method == "POST":
            uid = request.form.get("learner_id",type=int)
            status = request.form.get("status")
            if status not in STATUSES or request.form.get("confirm") != "yes":
                abort(400)
            if not ordinary_roster(entry).filter(User.id == uid).first():
                abort(404)
            ops["lock_user"](uid)
            if not ordinary_roster(entry).filter(User.id == uid).first():
                abort(404)
            row = db.session.get(SA,(sid,uid))
            if row is None:
                row=SA(schedule_id=sid,learner_id=uid)
                db.session.add(row)
            row.status,row.recorded_by,row.recorded_at=status,current_user.id,now()
            log(f"Recorded period attendance: schedule {sid}, learner {uid}, {status}")
            return done("Attendance saved.", "scheduled_lesson_attendance", sid=sid)
        people=ordinary_roster(entry).limit(300).all()
        marks={row.learner_id:row for row in SA.query.filter_by(schedule_id=sid).all()}
        detail=f"{entry.room.name} · {entry.day:%d %b %Y}, {entry.start_time:%H:%M}–{entry.end_time:%H:%M} EAT"
        return render_template("delivery_register.html",title=entry.title,detail=detail,
                               people=people,marks=marks,statuses=STATUSES,partner=False,back=url_for("timetable",week=entry.day.isoformat()))

    @app.get("/lesson-attendance")
    @roles_required("admin","teacher","learner","parent")
    def lesson_attendance():
        role=current_user.role
        children, child=selected_child(User,ParentLink,default=True)
        if role in ("parent","learner"):
            uid=child.id if child else current_user.id if role=="learner" else None
            rows=[]
            if uid is not None:
                # Current enrollment AND exact class authorization. No unlinked child or classroom records.
                eligible_rooms=app.extensions["ageb_class_routing"]["rooms_for_learner_ids"]([uid]).with_entities(Classroom.id).statement
                enrolled = db.select(Enrollment.room_id).where(Enrollment.learner_id==uid)
                rows=(SA.query.join(Schedule).filter(SA.learner_id==uid, Schedule.room_id.in_(eligible_rooms),
                      Schedule.room_id.in_(enrolled), Schedule.cancelled.is_(False))
                      .order_by(Schedule.day.desc(),Schedule.start_time.desc()).limit(200).all())
            totals=Counter(row.status for row in rows)
            return render_template("lesson_attendance.html",role=role,rows=rows,children=children,child=child,totals=totals,statuses=STATUSES)
        q=Schedule.query.join(Classroom).filter(Schedule.cancelled.is_(False),Schedule.day<=local_today(),
                                              Schedule.day>=local_today()-timedelta(days=30))
        if role=="teacher":
            q=q.filter(Classroom.created_by_id==current_user.id)
        entries=[e for e in q.order_by(Schedule.day.desc(),Schedule.start_time.desc()).limit(200).all()
                 if datetime.combine(e.day,e.end_time,tzinfo=EAT)<=datetime.now(EAT)]
        return render_template("lesson_attendance.html",role=role,entries=entries,
                               tallies={e.id:SA.query.filter_by(schedule_id=e.id).count() for e in entries})

    # In-app alerts are derived from current access, not emailed or copied to other schools.
    def partner_alert_items():
        role = current_user.role
        uid = current_user.id
        mem = member() if role=="partner" else None
        cutoff=now()-timedelta(days=RECENT_DAYS)
        items={}
        def add(source, title, detail, when, target, *revision, urgent=False):
            key=notification_key("delivery",source,*revision)
            items[key]=dict(kind="lesson",key=key,title=title,detail=detail,when=when,url=target,urgent=urgent)
        q=E.query.join(R).filter(E.created>=cutoff)
        if role=="teacher":
            q=q.filter(db.or_(E.teacher_id==uid,E.previous_teacher_id==uid))
        elif mem:
            school_scope=R.school_id==mem.school_id
            if mem.role!="coordinator":
                school_scope=db.and_(school_scope,R.grade==mem.grade)
            q=q.filter(db.or_(school_scope,E.teacher_id==uid,E.previous_teacher_id==uid) if mem.role=="teacher" else school_scope)
        target=url_for("partner_delivery") if not mem or mem.role!="learner" else url_for("partner_portal")
        for e in q.order_by(E.created.desc(),E.id.desc()).limit(100).all():
            b=e.booking
            title=EVENTS.get(e.kind,"Lesson updated")
            # Previous host sees only their replacement notification, not future events.
            if e.previous_teacher_id==uid and e.teacher_id!=uid:
                title="You are no longer assigned to this lesson"
            add(f"event-{e.id}",title+": "+b.topic,
                f"{b.school.name} · {CLASS_NAMES.get(b.grade,b.grade)} · {local_stamp(e.starts)}–{local_stamp(e.ends)} EAT",
                e.created,target,e.kind,urgent=e.kind in ("unavailable","rescheduled","substituted","cancelled"))
        # Upcoming shared lessons include those published independently of specialist coordination.
        if mem:
            q=(Lesson.query.join(Grant).filter(Grant.school_id==mem.school_id,Lesson.archived.is_(False),
                       Lesson.ends>now(),Lesson.starts<=now()+timedelta(days=7)))
            if mem.role in ("teacher","learner"):
                q=q.filter(Lesson.grade.in_(("all",mem.grade)))
            for l in q.order_by(Lesson.starts).limit(80):
                if not app.extensions["ageb_specialist_lesson_allowed"](l.id):
                    continue
                add(f"lesson-{l.id}","Upcoming: "+l.title,
                    f"{l.subject} · {local_stamp(l.starts)}–{local_stamp(l.ends)} EAT", l.starts,
                    url_for("partner_lesson",lid=l.id), l.starts,l.ends,l.host,
                    urgent=l.starts<now()+timedelta(hours=24))
        if role in ("admin","teacher") or mem:
            for a in scope_booking(A.query.join(R)).filter(A.status=="scheduled",R.ends>now(),
                     R.starts<=now()+timedelta(days=60)).order_by(R.starts).limit(100).all():
                b=a.booking
                if needs_action(a):
                    add(f"attention-{b.id}",("Lesson awaiting confirmed host: " if mem and mem.role=="learner" else "Needs attention: ")+b.topic,
                        f"{b.school.name} · {local_stamp(b.starts)} EAT",now(),target,
                        a.teacher_id,b.starts,urgent=True)
                elif a.teacher_id==uid:
                    if b.starts<=now()+timedelta(days=7):
                        add(f"host-{b.id}","Upcoming teaching: "+b.topic,
                            f"{b.school.name} · {local_stamp(b.starts)}–{local_stamp(b.ends)} EAT",b.starts,
                            target,a.teacher_id,b.starts,b.ends,urgent=b.starts<now()+timedelta(hours=24))
        current = now()
        return sorted(items.values(), key=lambda x:(not x["urgent"], x["when"] >= current,
                      x["when"] if x["when"] >= current else datetime.max-(x["when"]-datetime.min)))[:150]

    app.extensions["ageb_delivery_notifications"] = partner_alert_items

    @app.get("/partners/delivery/alerts")
    @roles_required("partner")
    def partner_delivery_alerts():
        items=partner_alert_items()
        seen={r.key for r in Read.query.filter(Read.user_id==current_user.id,Read.key.in_([i["key"] for i in items])).all()}
        for i in items:
            i["read"]=i["key"] in seen
        return render_template("delivery_alerts.html",items=items,unread=sum(not i["read"] for i in items))

    @app.post("/partners/delivery/alerts/read")
    @roles_required("partner")
    def partner_delivery_alert_read():
        keys={i["key"] for i in partner_alert_items()}
        key=request.form.get("key")
        if request.form.get("action")=="one":
            if key not in keys:
                abort(404)
            keys={key}
        elif request.form.get("action")!="all":
            abort(400)
        if keys:
            if db.engine.dialect.name=="postgresql":
                from sqlalchemy.dialects.postgresql import insert
            else:
                from sqlalchemy.dialects.sqlite import insert
            db.session.execute(insert(Read).values([dict(user_id=current_user.id,key=k,read_at=now()) for k in sorted(keys)])
                               .on_conflict_do_nothing(index_elements=["user_id","key"]))
        return done("Lesson alerts marked as read.","partner_delivery_alerts")

    @app.get("/partners/delivery/my-attendance")
    @roles_required("partner")
    def partner_delivery_my_attendance():
        mem=member()
        if mem.role!="learner":
            abort(403)
        rows=(PA.query.join(R, R.id==PA.request_id).join(A,A.request_id==R.id)
              .filter(PA.learner_id==current_user.id,R.school_id==mem.school_id,R.grade==mem.grade,
                      A.status=="delivered").order_by(R.starts.desc()).limit(200).all())
        bookings={r.request_id:db.session.get(R,r.request_id) for r in rows}
        return render_template("delivery_my_attendance.html",rows=rows,bookings=bookings,
                               totals=Counter(r.status for r in rows),statuses=STATUSES)
