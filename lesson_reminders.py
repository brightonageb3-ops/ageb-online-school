"""Opt-in timetable email reminders. External scheduler and verified sender required."""
from datetime import datetime, timedelta, timezone
import hmac
import json
import os
import re
from urllib.error import HTTPError
from urllib.request import Request, build_opener, HTTPRedirectHandler
from flask import abort, flash, redirect, render_template, request, url_for, jsonify, session
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT

SITE="https://ageb-online-school.onrender.com"
def contact_email():
    email=os.environ.get("AGEB_CONTACT_EMAIL","").strip()
    return email if re.fullmatch(r"[A-Za-z0-9._+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}",email) else ""
def scheduler_token():
    # Trim accidental outer whitespace; require an opaque URL-safe token.
    raw=os.environ.get("AGEB_REMINDER_TOKEN","").strip()
    return raw if re.fullmatch(r"[A-Za-z0-9_-]{32,128}",raw) else ""

def configured():
    return bool(os.environ.get("BREVO_API_KEY","").strip() and "@" in os.environ.get("BREVO_SENDER_EMAIL","").strip() and scheduler_token())

def token_matches(candidate):
    token=scheduler_token()
    return bool(token and hmac.compare_digest(candidate.encode("utf-8"),token.encode("utf-8")))

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs): return None

def send_email(email,subject,body,timeout=2.5):
    data={"sender":{"name":"AGEB ONLINE SCHOOLS","email":os.environ["BREVO_SENDER_EMAIL"].strip()},
          "to":[{"email":email}],"subject":subject,"textContent":body}
    reply=contact_email()
    if reply:
        data["replyTo"]={"email":reply,"name":"AGEB ONLINE SCHOOLS"}
    req=Request("https://api.brevo.com/v3/smtp/email",data=json.dumps(data).encode("utf-8"),
                headers={"api-key":os.environ["BREVO_API_KEY"].strip(),"Content-Type":"application/json","Accept":"application/json"},method="POST")
    with build_opener(NoRedirect()).open(req,timeout=timeout) as response:
        if not 200<=response.status<300: raise RuntimeError("Email was not accepted.")

def send_reminder(email,start,end):
    send_email(email,"AGEB: upcoming lesson reminder",
        f"A lesson on your AGEB timetable is scheduled for {start:%d %b %Y, %H:%M}–{end:%H:%M} East Africa Time. Sign in to check the current timetable and any changes: {SITE}/timetable\nManage reminders: {SITE}/reminders")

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
        return render_template("reminder_admin.html",configured=configured(),counts=counts,subscribers=ReminderPreference.query.filter_by(enabled=True).count(),
            token_valid=bool(scheduler_token()),token_length=len(os.environ.get("AGEB_REMINDER_TOKEN","")),normalised_length=len(scheduler_token()))

    @app.post("/admin/reminders/check-token")
    @roles_required("admin")
    def reminder_check_token():
        candidate=request.form.get("token","")
        if len(candidate)>128 or not token_matches(candidate):
            flash("The entered token does not match the active Render configuration.","danger")
        else:
            flash("Token matches the active Render configuration.","success")
        return redirect(url_for("reminder_admin"))

    @app.post("/admin/reminders/test-email")
    @roles_required("admin")
    def reminder_test_email():
        if not configured():
            flash("Email configuration is incomplete.","warning")
            return redirect(url_for("reminder_admin"))
        if request.form.get("confirm")!="yes": abort(400,description="Confirm that you want to send a test email to your own account.")
        now=datetime.now(timezone.utc).timestamp()
        if now-float(session.get("last_reminder_test",0))<60:
            flash("Please wait a minute before testing again.","warning")
            return redirect(url_for("reminder_admin"))
        session["last_reminder_test"]=now
        try:
            send_email(current_user.email,"AGEB: email connection test","This is a test from AGEB ONLINE SCHOOLS. If you received it, the school's email provider delivered the message.",timeout=7)
        except HTTPError as exc:
            flash(f"Email provider rejected the test (HTTP {exc.code}). Review your Brevo sender, permissions and API security.","danger")
        except Exception:
            flash("Email test could not be confirmed. Check Brevo transactional logs before retrying.","warning")
        else:
            flash("Brevo accepted the test email. Check your inbox or spam folder to confirm delivery.","success")
        return redirect(url_for("reminder_admin"))

    @app.post("/jobs/lesson-reminders")
    @csrf.exempt
    def reminder_job():
        # Use a dedicated header to avoid interference with the standard
        # Authorization header. Keep the previous bearer transport compatible.
        custom=request.headers.get("X-AGEB-Reminder-Token")
        auth=request.headers.get("Authorization","")
        presented=custom if custom is not None else (auth[7:] if auth.startswith("Bearer ") else "")
        if not token_matches(presented): return jsonify(error="Scheduler authentication failed."),403
        if not configured(): return jsonify(error="Email reminders are not configured."),503
        if request.headers.get("X-AGEB-Reminder-Check")=="1":
            return jsonify(authenticated=True,configured=True,attempted=0)
        try:
            exams_finalized=app.extensions["ageb_finalize_expired_exams"](limit=25)
        except Exception:
            db.session.rollback()
            app.logger.warning("Expired examination finalization failed.")
            exams_finalized=None
        try:
            admissions=app.extensions["ageb_admission_run"](limit=10)
        except Exception:
            db.session.rollback()
            app.logger.warning("Admission assistant processing failed.")
            admissions={"error":True}
        try:
            operations=app.extensions["ageb_operations_run"](limit=10)
        except Exception:
            db.session.rollback()
            app.logger.warning("Operations assistant processing failed.")
            operations={"error":True}
        try:
            additional=app.extensions["ageb_school_email_run"](limit=4)
        except Exception:
            db.session.rollback()
            # Keep the already-tested lesson scheduler operating. No sensitive details.
            app.logger.warning("School email queue processing failed.")
            additional={"accepted":0,"failed":0,"attempted":0,"skipped":0,"error":True}
        lesson_limit=8-additional["attempted"]
        now=datetime.now(EAT);end=now+timedelta(hours=2)
        schedules=Schedule.query.filter(Schedule.cancelled.is_(False),Schedule.day>=now.date(),Schedule.day<=end.date()).order_by(Schedule.day,Schedule.start_time,Schedule.id).all()
        accepted=failed=reserved=0
        for schedule in schedules:
            start=datetime.combine(schedule.day,schedule.start_time,tzinfo=EAT)
            if not now<=start<=end: continue
            learners=app.extensions["ageb_class_routing"]["eligible_learners"](schedule.room_id)
            parents=db.session.query(ParentLink.parent_id).filter(ParentLink.learner_id.in_(learners))
            candidates=(db.session.query(User.id).join(ReminderPreference,ReminderPreference.user_id==User.id)
                .filter(User.active.is_(True),User.approved.is_(True),ReminderPreference.enabled.is_(True),ReminderPreference.email==User.email,
                    db.or_(db.and_(User.role=="learner",User.id.in_(learners)),db.and_(User.role=="parent",User.id.in_(parents))))
                .order_by(User.id).all())
            for (uid,) in candidates:
                if reserved>=lesson_limit: break
                key=(schedule.id,uid)
                if db.session.get(ReminderDelivery,key): continue
                user=db.session.get(User,uid);pref=db.session.get(ReminderPreference,uid)
                if not user or not user.active or not user.approved or not pref or not pref.enabled or pref.email!=user.email: continue
                # Recheck class or manual enrolment immediately before reserving.
                eligible=app.extensions["ageb_class_routing"]["eligible_learners"](schedule.room_id)
                if user.role=="learner" and not eligible.filter(User.id==uid).first():continue
                if user.role=="parent" and not ParentLink.query.filter(ParentLink.parent_id==uid,ParentLink.learner_id.in_(eligible)).first():continue
                email=user.email
                db.session.add(ReminderDelivery(schedule_id=schedule.id,user_id=uid,status="Reserved"))
                try: db.session.commit()
                except IntegrityError:
                    db.session.rollback();continue
                reserved+=1
                try:
                    send_reminder(email,start,datetime.combine(schedule.day,schedule.end_time,tzinfo=EAT));status="Accepted";accepted+=1
                except Exception:
                    # No secret or email addresses in logs; do not retry ambiguous sends.
                    status="Failed";failed+=1
                delivery=db.session.get(ReminderDelivery,key)
                if delivery: delivery.status=status;db.session.commit()
            if reserved>=lesson_limit: break
        return jsonify(accepted=accepted,failed=failed,attempted=reserved,school_email=additional,admissions=admissions,exams_finalized=exams_finalized,operations=operations)
