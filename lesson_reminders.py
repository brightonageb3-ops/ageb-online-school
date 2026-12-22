"""Opt-in timetable email reminders. External scheduler and verified sender required."""
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
from urllib.request import Request, urlopen
from flask import abort, flash, redirect, render_template, request, url_for, jsonify
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT

SITE="https://ageb-online-school.onrender.com"
def configured():
    return bool(os.environ.get("BREVO_API_KEY") and "@" in os.environ.get("BREVO_SENDER_EMAIL","") and len(os.environ.get("AGEB_REMINDER_TOKEN",""))>=32)

def send_reminder(email, start):
    data={"sender":{"name":"AGEB ONLINE SCHOOL","email":os.environ["BREVO_SENDER_EMAIL"]},
          "to":[{"email":email}],
          "subject":"AGEB: upcoming lesson reminder",
          "textContent":f"A lesson on your AGEB timetable starts on {start:%d %b %Y at %H:%M} East Africa Time. Sign in to view your timetable: {SITE}/timetable\nManage reminders: {SITE}/reminders"}
    req=Request("https://api.brevo.com/v3/smtp/email",data=json.dumps(data).encode("utf-8"),
                headers={"api-key":os.environ["BREVO_API_KEY"],"Content-Type":"application/json","Accept":"application/json"},method="POST")
    with urlopen(req,timeout=2.5) as response:
        if not 200<=response.status<300: raise RuntimeError("Email was not accepted.")

def install_lesson_reminders(app,db,User,Classroom,roles_required,csrf):
    models=app.extensions["ageb_models"]
    Schedule,Enrollment,ParentLink=(models[k] for k in ("ScheduleEntry","Enrollment","ParentLink"))
    class ReminderPreference(db.Model):
        __tablename__="reminder_preference"
        user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        email=db.Column(db.String(255),nullable=False)
        enabled=db.Column(db.Boolean,nullable=False,default=False)
    class ReminderDelivery(db.Model):
        __tablename__="reminder_delivery"
        schedule_id=db.Column(db.Integer,db.ForeignKey("schedule_entry.id"),primary_key=True)
        user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        status=db.Column(db.String(20),nullable=False)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
    models.update(ReminderPreference=ReminderPreference,ReminderDelivery=ReminderDelivery)
    @app.route("/reminders",methods=["GET","POST"])
    @roles_required("learner","parent")
    def reminders():
        row=db.session.get(ReminderPreference,current_user.id)
        if request.method=="POST":
            choice=request.form.get("enabled")
            if choice not in ("yes","no"): abort(400,description="Choose a reminder preference.")
            if choice=="yes" and request.form.get("consent")!="yes": abort(400,description="Confirm that this email belongs to you or is authorised for your use.")
            if row is None:
                row=ReminderPreference(user_id=current_user.id,email=current_user.email,enabled=False);db.session.add(row)
            row.enabled=choice=="yes";row.email=current_user.email
            db.session.commit()
            flash("Reminder preference saved.","success")
            return redirect(url_for("reminders"))
        return render_template("reminders.html",enabled=bool(row and row.enabled and row.email==current_user.email),configured=configured())
    @app.get("/admin/reminders")
    @roles_required("admin")
    def reminder_admin():
        counts=dict(db.session.query(ReminderDelivery.status,db.func.count()).group_by(ReminderDelivery.status).all())
        return render_template("reminder_admin.html",configured=configured(),counts=counts,subscribers=ReminderPreference.query.filter_by(enabled=True).count())

    @app.post("/jobs/lesson-reminders")
    @csrf.exempt
    def reminder_job():
        token=os.environ.get("AGEB_REMINDER_TOKEN","")
        if len(token)<32 or not hmac.compare_digest(request.headers.get("Authorization","").encode("utf-8"),("Bearer "+token).encode("utf-8")): abort(403)
        if not configured(): return jsonify(error="Email reminders are not configured."),503
        now=datetime.now(EAT);end=now+timedelta(hours=1)
        schedules=Schedule.query.filter(Schedule.cancelled.is_(False),Schedule.day>=now.date(),Schedule.day<=end.date()).order_by(Schedule.day,Schedule.start_time,Schedule.id).all()
        accepted=failed=reserved=0
        for schedule in schedules:
            start=datetime.combine(schedule.day,schedule.start_time,tzinfo=EAT)
            if not now<=start<=end: continue
            learners=db.session.query(User.id).join(Enrollment,Enrollment.learner_id==User.id).filter(
                Enrollment.room_id==schedule.room_id,User.role=="learner",User.active.is_(True),User.approved.is_(True))
            parents=db.session.query(ParentLink.parent_id).filter(ParentLink.learner_id.in_(learners))
            candidates=(db.session.query(User.id).join(ReminderPreference,ReminderPreference.user_id==User.id)
                .filter(User.active.is_(True),User.approved.is_(True),ReminderPreference.enabled.is_(True),ReminderPreference.email==User.email,
                    db.or_(db.and_(User.role=="learner",User.id.in_(learners)),db.and_(User.role=="parent",User.id.in_(parents))))
                .order_by(User.id).all())
            for (uid,) in candidates:
                if reserved>=8: break
                key=(schedule.id,uid)
                if db.session.get(ReminderDelivery,key): continue
                user=db.session.get(User,uid);pref=db.session.get(ReminderPreference,uid)
                if not user or not user.active or not user.approved or not pref or not pref.enabled or pref.email!=user.email: continue
                email=user.email
                db.session.add(ReminderDelivery(schedule_id=schedule.id,user_id=uid,status="Reserved"))
                try: db.session.commit()
                except IntegrityError:
                    db.session.rollback();continue
                reserved+=1
                try:
                    send_reminder(email,start);status="Accepted";accepted+=1
                except Exception:
                    # No secret or email addresses in logs; do not retry ambiguous sends.
                    status="Failed";failed+=1
                delivery=db.session.get(ReminderDelivery,key)
                if delivery: delivery.status=status;db.session.commit()
            if reserved>=8: break
        return jsonify(accepted=accepted,failed=failed,attempted=reserved)
