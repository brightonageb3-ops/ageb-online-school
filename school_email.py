"""Opt-in school email automation, verified recovery, and bounded durable queue."""
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import os
import re
import secrets

from flask import abort, flash, redirect, render_template, request, url_for, session
from flask_login import current_user, logout_user
from sqlalchemy.exc import IntegrityError
from academic_planning import EAT
import lesson_reminders as mail

SITE = mail.SITE
ROLES = ("admin", "teacher", "learner", "parent", "partner")
CODE_RE = re.compile(r"[A-Za-z0-9_-]{43}")
KINDS = ("verify", "reset", "admit_verify", "registered", "admitted", "tuition", "attendance")

def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def fingerprint(user):
    return hashlib.sha256((user.email+"\0"+user.password_hash).encode()).hexdigest()

def code_digest(code):
    return hashlib.sha256(code.encode()).hexdigest()

def install_school_email(app, db, User, roles_required):
    m = app.extensions["ageb_models"]
    Fee, ParentLink, ResetRequired = (m[k] for k in ("Fee", "ParentLink", "ResetRequired"))

    class SchoolEmailSettings(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        enabled = db.Column(db.Boolean, nullable=False, default=False)

    class SchoolEmailPreference(db.Model):
        user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        email = db.Column(db.String(255), nullable=False)
        verified = db.Column(db.Boolean, nullable=False, default=False)
        tuition = db.Column(db.Boolean, nullable=False, default=False)
        attendance = db.Column(db.Boolean, nullable=False, default=False)
        admission = db.Column(db.Boolean, nullable=False, default=False)

    class SchoolEmailCode(db.Model):
        user_id = db.Column(db.Integer, db.ForeignKey("user.id"), primary_key=True)
        purpose = db.Column(db.String(12), primary_key=True)
        email = db.Column(db.String(255), nullable=False)
        fingerprint = db.Column(db.String(64), nullable=False)
        digest = db.Column(db.String(64), nullable=False)
        expires = db.Column(db.DateTime, nullable=False)

    class SchoolEmailJob(db.Model):
        id = db.Column(db.Integer, primary_key=True)
        user_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False, index=True)
        email = db.Column(db.String(255), nullable=False)
        kind = db.Column(db.String(15), nullable=False)
        event = db.Column(db.String(180), nullable=False, unique=True)
        learner_id = db.Column(db.Integer, index=True)
        state = db.Column(db.String(15), nullable=False, default="Queued", index=True)
        created = db.Column(db.DateTime, nullable=False, default=now_utc)
        attempted = db.Column(db.DateTime)
        fingerprint = db.Column(db.String(64))

    m.update(SchoolEmailSettings=SchoolEmailSettings, SchoolEmailPreference=SchoolEmailPreference,
             SchoolEmailCode=SchoolEmailCode, SchoolEmailJob=SchoolEmailJob)

    def enabled():
        row = db.session.get(SchoolEmailSettings, 1)
        return bool(row and row.enabled)

    def pref(user, create=False):
        row = db.session.get(SchoolEmailPreference, user.id)
        if not create:
            return row if row and row.email == user.email else None
        if row is None:
            row = SchoolEmailPreference(user_id=user.id, email=user.email)
            db.session.add(row)
        elif row.email != user.email:
            row.email = user.email
            row.verified = row.tuition = row.attendance = row.admission = False
        return row

    def verified(user):
        row = pref(user)
        return bool(row and row.verified)

    def add_job(user, kind, event, learner_id=None):
        # No arbitrary destination or body can be supplied by a browser.
        if not enabled() or kind not in KINDS:
            return False
        event = f"{kind}:{user.id}:{event}"
        if SchoolEmailJob.query.filter_by(event=event).first():
            return False
        if SchoolEmailJob.query.filter_by(state="Queued").count() >= 250:
            return False
        try:
            with db.session.begin_nested():
                db.session.add(SchoolEmailJob(user_id=user.id, email=user.email, kind=kind,
                    event=event, learner_id=learner_id,
                    fingerprint=fingerprint(user) if kind in ("verify","reset","admit_verify") else None))
                db.session.flush()
        except IntegrityError:
            return False
        return True

    def registration(user, consent):
        if consent:
            row = pref(user, True)
            row.admission = True
            add_job(user, "registered", "registration")

    def admitted(user):
        row = pref(user)
        if user.role == "learner" and row and row.admission:
            add_job(user, "admitted", "approval")

    def admin_created(user, consent):
        if consent and user.role=="learner":
            row=pref(user,True)
            row.admission=True
            admitted(user)

    def attendance_notice(learner_id):
        if not enabled():
            return
        learner = db.session.get(User, learner_id)
        if not learner or not (learner.active and learner.approved):
            return
        day = datetime.now(EAT).date().isoformat()
        parents = User.query.join(ParentLink, ParentLink.parent_id == User.id).filter(
            ParentLink.learner_id == learner_id,User.role=="parent",User.active.is_(True),User.approved.is_(True)).all()
        for parent in parents:
            row = pref(parent)
            if row and row.verified and row.attendance:
                add_job(parent,"attendance",f"{learner_id}:{day}",learner_id)

    def has_balance(user):
        if user.role == "learner":
            return Fee.query.filter(Fee.learner_id==user.id, Fee.amount>Fee.paid).first() is not None
        if user.role == "parent":
            linked = db.session.query(ParentLink.learner_id).join(User,User.id==ParentLink.learner_id).filter(
                ParentLink.parent_id==user.id, User.active.is_(True),User.approved.is_(True),User.role=="learner")
            return Fee.query.filter(Fee.learner_id.in_(linked),Fee.amount>Fee.paid).first() is not None
        return False

    def plan_tuition():
        # No due-date field exists. Remind about an open recorded balance,
        # not "overdue" debt. At most once each Uganda calendar week.
        week = datetime.now(EAT).strftime("%G-W%V")
        recipients = User.query.join(SchoolEmailPreference).filter(
            User.active.is_(True), User.approved.is_(True), User.role.in_(("learner","parent")),
            SchoolEmailPreference.email==User.email, SchoolEmailPreference.verified.is_(True),
            SchoolEmailPreference.tuition.is_(True)).order_by(User.id).all()
        for user in recipients:
            if has_balance(user):
                add_job(user,"tuition",week)

    def request_code(user, kind):
        if not enabled() or not mail.configured():
            return False
        User.query.filter_by(id=user.id).with_for_update().first()
        now = now_utc()
        recent = SchoolEmailJob.query.filter_by(user_id=user.id,kind=kind).filter(
            SchoolEmailJob.created >= now-timedelta(hours=24))
        if recent.count() >= 3 or recent.filter(SchoolEmailJob.created >= now-timedelta(minutes=20)).first():
            return False
        return add_job(user,kind,str(int(now.replace(tzinfo=timezone.utc).timestamp())//1200))

    def valid_job(job, user):
        if not user or not user.active or user.email != job.email:
            return False
        row = pref(user)
        if job.kind == "registered":
            return bool(row and row.admission and user.role=="learner")
        if job.kind=="admit_verify":
            return bool(app.extensions["ageb_admission_session"](user) and job.fingerprint==fingerprint(user))
        if not user.approved:
            return False
        if job.kind == "verify":
            return job.fingerprint == fingerprint(user)
        if job.kind == "reset":
            return job.fingerprint == fingerprint(user) and verified(user)
        if job.kind == "admitted":
            return bool(row and row.admission and user.role=="learner")
        if not row or not row.verified:
            return False
        if job.kind == "tuition":
            return row.tuition and job.event.endswith(datetime.now(EAT).strftime("%G-W%V")) and has_balance(user)
        if job.kind == "attendance":
            learner = db.session.get(User,job.learner_id)
            return bool(user.role=="parent" and row.attendance and learner and learner.active and learner.approved
                        and db.session.get(ParentLink,(user.id,job.learner_id)))
        return False

    def code_message(user, purpose):
        code = secrets.token_urlsafe(32)
        old = db.session.get(SchoolEmailCode,(user.id,purpose))
        if old is None:
            old = SchoolEmailCode(user_id=user.id,purpose=purpose)
            db.session.add(old)
        old.email, old.fingerprint, old.digest, old.expires = (
            user.email, fingerprint(user), code_digest(code), now_utc()+timedelta(minutes=45))
        if purpose=="admit_verify":
            return ("AGEB: verify your admissions email",
                f"Sign in at {SITE}/login and enter this one-time code in your admission portal:\n\n{code}\n\n"
                "Expires in 45 minutes. Do not share this code. Ignore if you did not request it.")
        if purpose=="verify":
            return ("AGEB: verify your recovery email",
                f"Open {SITE}/account/email and enter this one-time code while signed in:\n\n{code}\n\n"
                "Expires in 45 minutes. Do not share this code. Ignore if you did not request it.")
        return ("AGEB: password recovery",
            f"Open {SITE}/reset-password and enter your email and this one-time code:\n\n{code}\n\n"
            "Expires in 45 minutes. Do not share this code. Ignore if you did not request it.")

    def content(job,user):
        if job.kind in ("verify","reset","admit_verify"):
            return code_message(user,job.kind)
        messages = {
            "registered": ("AGEB: registration received","A learner registration using this email address has been received. School approval is required. If you did not register, you may ignore this message."),
            "admitted": ("AGEB: account approved","Your AGEB learner account has been approved. Sign in to view your dashboard and programme arrangements."),
            "tuition": ("AGEB: tuition account reminder","A recorded tuition balance is open on your school account. Sign in to review current bills and confirmed payments. This is not a claim that a bill is overdue."),
            "attendance": ("AGEB: attendance update","A teacher or administrator recorded or updated attendance for a linked learner. Sign in to view the current attendance report."),
        }
        subject, body = messages[job.kind]
        link = "/reports" if job.kind=="attendance" else "/dashboard"
        return subject, body+"\n"+SITE+link+"\nManage email preferences: "+SITE+"/account/email"

    def run(limit=4):
        """Called only after the existing scheduler authentication and check-only guard."""
        counters = dict(accepted=0,failed=0,attempted=0,skipped=0)
        if not enabled() or not mail.configured():
            return counters
        now = now_utc()
        # Drop stale requests and limit extra provider calls, including failures.
        SchoolEmailJob.query.filter(SchoolEmailJob.state=="Queued",SchoolEmailJob.created<now-timedelta(days=2)).update({"state":"Skipped"},synchronize_session=False)
        SchoolEmailJob.query.filter(SchoolEmailJob.kind.in_(("verify","reset","admit_verify")),SchoolEmailJob.state=="Queued",
            SchoolEmailJob.created<now-timedelta(hours=1)).update({"state":"Skipped"},synchronize_session=False)
        SchoolEmailCode.query.filter(SchoolEmailCode.expires<now).delete(synchronize_session=False)
        # Keep bounded historical metadata; never retain actual codes.
        SchoolEmailJob.query.filter(SchoolEmailJob.created<now-timedelta(days=90)).delete(synchronize_session=False)
        plan_tuition()
        db.session.commit()
        today = datetime.now(EAT).replace(hour=0,minute=0,second=0,microsecond=0).astimezone(timezone.utc).replace(tzinfo=None)
        used = SchoolEmailJob.query.filter(SchoolEmailJob.attempted>=today).count()
        limit = min(limit,max(0,100-used))
        for _ in range(40):
            if counters["attempted"]>=limit:
                break
            job = SchoolEmailJob.query.filter_by(state="Queued").order_by(
                db.case((SchoolEmailJob.kind.in_(("verify","reset","admit_verify")),0),else_=1),
                SchoolEmailJob.created, SchoolEmailJob.id).with_for_update(skip_locked=True).first()
            if not job:
                break
            user = db.session.get(User,job.user_id)
            if not valid_job(job,user):
                job.state="Skipped";db.session.commit();counters["skipped"]+=1;continue
            # Durable reservation before network call. Never resend an ambiguous attempt.
            subject, body = content(job,user)
            recipient, jid = user.email, job.id
            job.state="Reserved"; job.attempted=now_utc()
            db.session.commit()
            counters["attempted"]+=1
            try:
                mail.send_email(recipient,subject,body)
                state="Accepted";counters["accepted"]+=1
            except Exception:
                state="Failed";counters["failed"]+=1
            job=db.session.get(SchoolEmailJob,jid)
            if job:
                job.state=state;db.session.commit()
        return counters

    def consume(user, purpose, candidate):
        if not user or not user.active or not CODE_RE.fullmatch(candidate):
            return False
        if purpose=="admit_verify":
            if not app.extensions["ageb_admission_session"](user): return False
        elif not user.approved: return False
        row = SchoolEmailCode.query.filter_by(user_id=user.id,purpose=purpose).with_for_update().first()
        if (not row or row.expires <= now_utc() or row.email != user.email or
                row.fingerprint != fingerprint(user) or not hmac.compare_digest(row.digest,code_digest(candidate))):
            return False
        db.session.delete(row)
        return True

    @app.route("/account/email",methods=["GET","POST"])
    @roles_required(*ROLES)
    def school_email_preferences():
        user=db.session.get(User,current_user.id)
        row=pref(user)
        if request.method=="POST":
            action=request.form.get("action")
            if action=="request_verify":
                if not user.check_password(request.form.get("password","")[:201]):
                    flash("Enter your current password to request a verification code.","danger")
                elif request_code(user,"verify"):
                    db.session.commit()
                    flash("Verification code queued. Allow the scheduler time to deliver it.","success")
                else:
                    flash("Email service is paused or the request limit was reached. Try later.","warning")
            elif action=="verify":
                if consume(user,"verify",request.form.get("code","").strip()):
                    row=pref(user,True);row.verified=True;db.session.commit()
                    flash("Your email has been verified. Password recovery is enabled.","success")
                else:
                    flash("Invalid or expired verification code.","danger")
            elif action=="preferences":
                if not verified(user) or request.form.get("consent")!="yes":
                    abort(400,description="Verify your address and confirm consent before changing email preferences.")
                row=pref(user,True)
                row.tuition = user.role in ("learner","parent") and request.form.get("tuition")=="yes"
                row.attendance = user.role=="parent" and request.form.get("attendance")=="yes"
                if user.role=="learner":
                    row.admission=request.form.get("admission")=="yes"
                db.session.commit();flash("Email preferences saved.","success")
            elif action=="disable":
                if row:
                    row.tuition=row.attendance=row.admission=False;db.session.commit()
                flash("Optional notifications disabled.","success")
            else:
                abort(400)
            return redirect(url_for("school_email_preferences"))
        return render_template("school_email_preferences.html",preference=row,enabled=enabled(),configured=mail.configured())

    @app.route("/forgot-password",methods=["GET","POST"])
    def forgot_password():
        if request.method=="POST":
            email=request.form.get("email","").strip().lower()[:255]
            # Return the same message for all addresses. No synchronous provider call.
            now=now_utc().replace(tzinfo=timezone.utc).timestamp()
            if now-float(session.get("last_recovery_request",0))>=20:
                session["last_recovery_request"]=now
                user=User.query.filter_by(email=email,active=True,approved=True).first()
                if user and verified(user):
                    request_code(user,"reset")
                    db.session.commit()
            flash("If the account is eligible for email recovery, a code will be queued. Allow time for delivery. Otherwise contact AGEB administration.","info")
            return redirect(url_for("school_email_reset"))
        return render_template("forgot_password.html")

    @app.route("/reset-password",methods=["GET","POST"])
    def school_email_reset():
        if request.method=="POST":
            email=request.form.get("email","").strip().lower()[:255]
            new=request.form.get("password","")
            if not 10<=len(new)<=200 or new!=request.form.get("confirm"):
                flash("Enter matching passwords of 10–200 characters.","danger")
            else:
                # Row locks serialize a successful reset with another reset request.
                user=User.query.filter_by(email=email,active=True,approved=True).with_for_update().first()
                if enabled() and user and verified(user) and consume(user,"reset",request.form.get("code","").strip()):
                    user.set_password(new)
                    old=db.session.get(ResetRequired,user.id)
                    if old: db.session.delete(old)
                    db.session.add(m["Audit"](actor_id=user.id,action="Completed verified email password recovery"))
                    db.session.commit()
                    if current_user.is_authenticated: logout_user()
                    flash("Password changed. Sign in with your new password.","success")
                    return redirect(url_for("login"))
                flash("The code or account is invalid or expired. Request another code or contact AGEB.","danger")
        return render_template("school_email_reset.html")

    @app.route("/admin/school-email",methods=["GET","POST"])
    @roles_required("admin")
    def school_email_admin():
        if request.method=="POST":
            action=request.form.get("enabled")
            if action not in ("yes","no"): abort(400)
            if action=="yes" and not mail.configured(): abort(400,description="Configure and test email reminders first.")
            row=db.session.get(SchoolEmailSettings,1)
            if not row:
                row=SchoolEmailSettings(id=1,enabled=False);db.session.add(row)
            row.enabled=(action=="yes")
            if not row.enabled:
                SchoolEmailJob.query.filter_by(state="Queued").update({"state":"Skipped"},synchronize_session=False)
                SchoolEmailCode.query.delete(synchronize_session=False)
            db.session.add(m["Audit"](actor_id=current_user.id,action="School email automation "+("enabled" if row.enabled else "paused")))
            db.session.commit()
            flash("School email automation settings saved.","success")
            return redirect(url_for("school_email_admin"))
        counts=dict(db.session.query(SchoolEmailJob.state,db.func.count()).group_by(SchoolEmailJob.state).all())
        return render_template("school_email_admin.html",enabled=enabled(),configured=mail.configured(),counts=counts,
            verified_count=SchoolEmailPreference.query.filter_by(verified=True).count(),
            sender=os.environ.get("BREVO_SENDER_EMAIL","").strip(),jobs=SchoolEmailJob.query.order_by(SchoolEmailJob.id.desc()).limit(30).all())

    def pending_request(user):
        if not app.extensions["ageb_admission_session"](user): return False
        return request_code(user,"admit_verify")
    def pending_consume(user, candidate):
        if not enabled() or not app.extensions["ageb_admission_session"](user): return False
        User.query.filter_by(id=user.id).populate_existing().with_for_update().first()
        if not consume(user,"admit_verify",candidate): return False
        row=pref(user,True);row.verified=True
        return True
    app.extensions["ageb_pending_email"] = dict(request=pending_request,consume=pending_consume,ready=lambda:enabled() and mail.configured())
    app.extensions.update(ageb_email_registration=registration,ageb_email_admitted=admitted,ageb_email_admin_created=admin_created,
        ageb_attendance_notice=attendance_notice,ageb_school_email_run=run)
