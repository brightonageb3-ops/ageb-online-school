"""Stage 20I: isolated, invitation-only partner school collaboration pilot."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import hmac
from io import BytesIO
import json
import re
import secrets
import time

import lesson_reminders as mail

from pdf_reader import reader_response
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import joinedload
from werkzeug.utils import secure_filename

from academic_planning import EAT, local_stamp
from class_routing import CLASS_NAMES
from live_classrooms import meet_link

PARTNER = "partner"
MEMBER_ROLES = ("coordinator", "teacher", "learner")
SCHOOL_STATES = ("pending", "approved", "rejected", "suspended")
MAX_PDF = 5 * 1024 * 1024


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def install_school_partnerships(app, db, User, roles_required):
    m = app.extensions["ageb_models"]
    Audit = m["Audit"]

    class PartnerSchool(db.Model):
        __tablename__ = "partner_school"
        id = db.Column(db.Integer, primary_key=True)
        name = db.Column(db.String(150), nullable=False)
        district = db.Column(db.String(100), nullable=False)
        contact_name = db.Column(db.String(120), nullable=False)
        contact_email = db.Column(db.String(255), nullable=False, unique=True)
        interest = db.Column(db.String(1000), nullable=False)
        status = db.Column(db.String(12), nullable=False, default="pending", index=True)
        created = db.Column(db.DateTime, nullable=False, default=now)

    class PartnerMember(db.Model):
        __tablename__ = "partner_member"
        user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), nullable=False, index=True)
        role = db.Column(db.String(12), nullable=False)
        grade = db.Column(db.String(12))
        active = db.Column(db.Boolean, nullable=False, default=True)
        user = db.relationship(User)
        school = db.relationship(PartnerSchool)

    class PartnerInvite(db.Model):
        __tablename__ = "partner_invite"
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), nullable=False, index=True)
        email = db.Column(db.String(255), nullable=False)
        role = db.Column(db.String(12), nullable=False)
        grade = db.Column(db.String(12))
        digest = db.Column(db.String(64), nullable=False, unique=True)
        created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        expires = db.Column(db.DateTime, nullable=False)
        used_at = db.Column(db.DateTime)
        revoked = db.Column(db.Boolean, nullable=False, default=False)
        school = db.relationship(PartnerSchool)

    class PartnerPortalActivation(db.Model):
        """One short-lived, hashed first-coordinator activation per school."""
        __tablename__ = "partner_portal_activation"
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id", ondelete="CASCADE"), primary_key=True)
        email = db.Column(db.String(255), nullable=False)
        digest = db.Column(db.String(64), nullable=False)
        expires = db.Column(db.DateTime, nullable=False)
        requested_at = db.Column(db.DateTime, nullable=False)
        day = db.Column(db.String(10), nullable=False)
        requests = db.Column(db.Integer, nullable=False, default=1)

    class PartnerLesson(db.Model):
        __tablename__ = "partner_lesson"
        id = db.Column(db.Integer, primary_key=True)
        title = db.Column(db.String(150), nullable=False)
        subject = db.Column(db.String(100), nullable=False)
        grade = db.Column(db.String(12), nullable=False)
        host = db.Column(db.String(120), nullable=False)
        starts = db.Column(db.DateTime, nullable=False, index=True)
        ends = db.Column(db.DateTime, nullable=False)
        notes = db.Column(db.Text, nullable=False)
        meeting_url = db.Column(db.String(100))
        filename = db.Column(db.String(150))
        pdf = db.deferred(db.Column(db.LargeBinary))
        quiz = db.Column(db.Text, nullable=False, default="[]")
        archived = db.Column(db.Boolean, nullable=False, default=False)
        created_by = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)

    class PartnerGrant(db.Model):
        __tablename__ = "partner_lesson_grant"
        lesson_id = db.Column(db.Integer, db.ForeignKey("partner_lesson.id"), primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id"), primary_key=True, index=True)

    class PartnerProgress(db.Model):
        __tablename__ = "partner_lesson_progress"
        lesson_id = db.Column(db.Integer, db.ForeignKey("partner_lesson.id"), primary_key=True)
        user_id = db.Column(db.Integer, db.ForeignKey("partner_member.user_id", ondelete="CASCADE"), primary_key=True, index=True)
        completed_at = db.Column(db.DateTime)
        join_opened_at = db.Column(db.DateTime)
        quiz_score = db.Column(db.Integer)
        quiz_total = db.Column(db.Integer)

    m.update(PartnerSchool=PartnerSchool, PartnerMember=PartnerMember, PartnerInvite=PartnerInvite,
             PartnerLesson=PartnerLesson, PartnerGrant=PartnerGrant, PartnerProgress=PartnerProgress,
             PartnerPortalActivation=PartnerPortalActivation)

    def audit(message):
        db.session.add(Audit(actor_id=current_user.id, action=message))

    def field(key, maximum, required=True):
        value = request.form.get(key, "").strip()
        if len(value) > maximum or (required and not value):
            abort(400, description=f"Enter a valid {key.replace('_', ' ')}.")
        return value

    def email_field(key):
        address = field(key, 255).lower()
        if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", address):
            abort(400, description="Enter a valid email address.")
        return address

    def rate(purpose, cap):
        key = "partner:" + purpose + ":" + hmac.new(
            app.config["SECRET_KEY"].encode(), str(request.remote_addr).encode(), sha256).hexdigest()
        bucket = str(int(time.time()) // 900)
        m["Stage18Counter"].query.filter(m["Stage18Counter"].expires < now()).delete(synchronize_session=False)
        return app.extensions["ageb_rate_attempt"](key, bucket, now() + timedelta(minutes=20), cap=cap)

    def membership():
        if not current_user.is_authenticated or current_user.role != PARTNER:
            abort(403)
        row = db.session.get(PartnerMember, current_user.id, populate_existing=True)
        if not row or not row.active or row.school.status != "approved" or not current_user.active or not current_user.approved:
            abort(403, description="Your partner school access is not active.")
        return row

    # Fail closed even if an existing or future legacy route lacks a role decorator.
    safe_account_endpoints = {"dashboard", "home", "login", "logout", "static", "health",
                              "robots", "sitemap", "password", "school_email_preferences",
                              "forgot_password", "school_email_reset", "staff_mfa_settings", "staff_mfa_login"}

    @app.before_request
    def partner_boundary():
        if current_user.is_authenticated and current_user.role == PARTNER:
            endpoint = request.endpoint
            if endpoint and endpoint not in safe_account_endpoints and not endpoint.startswith("partner_"):
                abort(403)

    def school_lock(sid):
        return PartnerSchool.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()

    def managed_school(sid, lock=False):
        if current_user.role != "admin":
            member = membership()
            if member.role != "coordinator" or member.school_id != sid:
                abort(403)
        school = school_lock(sid) if lock else db.get_or_404(PartnerSchool, sid)
        if current_user.role != "admin":
            if school.status != "approved":
                abort(403)
            # Recheck the membership after taking the school lock.
            if not membership().active:
                abort(403)
        return school

    def lesson_access(lid):
        lesson = db.get_or_404(PartnerLesson, lid)
        if current_user.role == "admin":
            return lesson, None
        member = membership()
        allowed = app.extensions.get("ageb_specialist_lesson_allowed", lambda lid: True)
        if (lesson.archived or not allowed(lid) or not db.session.get(PartnerGrant, (lid, member.school_id))
                or (member.role in ("learner", "teacher") and lesson.grade not in ("all", member.grade))):
            abort(404)
        return lesson, member

    def lessons_for(member):
        query = (PartnerLesson.query.join(PartnerGrant, PartnerGrant.lesson_id == PartnerLesson.id)
                 .filter(PartnerGrant.school_id == member.school_id, PartnerLesson.archived.is_(False)))
        if member.role in ("learner", "teacher"):
            query = query.filter(PartnerLesson.grade.in_(("all", member.grade)))
        return query

    @app.route("/school-partnerships", methods=["GET", "POST"])
    def partner_apply():
        if request.method == "POST":
            if current_user.is_authenticated:
                abort(403)
            # A shared network must not block unrelated schools. The hidden
            # spam field, CSRF, validated fields, unique contact email and
            # manual approval protect new applications without an IP quota.
            if request.form.get("company_website_extra", "").strip():
                flash("Application received. After AGEB approves your school, activate your school portal using the registered contact email.", "success")
                return redirect(url_for("partner_apply"))
            name, district = field("school_name", 150), field("district", 100)
            contact, email = field("contact_name", 120), email_field("email")
            interest = field("interest", 1000)
            if request.form.get("authority") != "yes":
                abort(400, description="Confirm that you are authorized to contact AGEB for this school.")
            if not PartnerSchool.query.filter_by(contact_email=email).first():
                from profile_images import read_image_upload
                logo = read_image_upload("logo", logo=True)
                school = PartnerSchool(name=name, district=district, contact_name=contact,
                                       contact_email=email, interest=interest)
                db.session.add(school)
                try:
                    db.session.flush()
                    app.extensions["ageb_set_school_logo"](school, logo)
                    app.extensions["ageb_stage24_attribute"]("school", school.id, request.form.get("referral_code",""))
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
            # Same response for duplicates; don't expose registered school records.
            flash("Application received. After AGEB approves your school, activate your school portal using the registered contact email.", "success")
            return redirect(url_for("partner_apply"))
        return render_template("partner_apply.html")

    @app.get("/admin/partnerships")
    @roles_required("admin")
    def partner_admin():
        schools = PartnerSchool.query.order_by(PartnerSchool.created.desc()).limit(200).all()
        lessons = PartnerLesson.query.order_by(PartnerLesson.starts.desc()).limit(100).all()
        counts = dict(db.session.query(PartnerSchool.status, db.func.count(PartnerSchool.id)).group_by(PartnerSchool.status).all())
        return render_template("partner_admin.html", schools=schools, lessons=lessons, counts=counts,
                               approved=PartnerSchool.query.filter_by(status="approved").order_by(PartnerSchool.name).all(),
                               grades=CLASS_NAMES)

    @app.post("/admin/partnerships/<int:sid>/status")
    @roles_required("admin")
    def partner_school_status(sid):
        school = school_lock(sid)
        status = request.form.get("status")
        transitions = {"pending": ("approved", "rejected"), "approved": ("suspended",),
                       "suspended": ("approved",), "rejected": ("pending",)}
        if status not in transitions.get(school.status, ()) or request.form.get("confirm") != "yes":
            abort(400, description="Choose a valid status change and confirm that you verified the school.")
        app.extensions["ageb_operations_invalidate"](sid)
        school.status = status
        if status != "approved":
            activation = db.session.get(PartnerPortalActivation, sid)
            if activation:
                activation.digest = ""
                activation.expires = now()
            PartnerInvite.query.filter_by(school_id=sid, used_at=None, revoked=False).update({"revoked": True}, synchronize_session=False)
        audit(f"Partner school {sid} status changed to {status}")
        db.session.commit()
        flash("Partnership approved. The verified school representative can now activate the school portal using the registered contact email, or you can create a private coordinator invitation." if status == "approved" else "Partnership status updated.", "success")
        return redirect(url_for("partner_manage", sid=sid))

    @app.get("/partners/schools/<int:sid>")
    @roles_required("admin", PARTNER)
    def partner_manage(sid):
        school = managed_school(sid)
        members = (PartnerMember.query.options(joinedload(PartnerMember.user))
                   .filter_by(school_id=sid).order_by(PartnerMember.role, PartnerMember.user_id).limit(300).all())
        invites = PartnerInvite.query.filter_by(school_id=sid).order_by(PartnerInvite.id.desc()).limit(100).all()
        grants = (PartnerLesson.query.join(PartnerGrant, PartnerGrant.lesson_id == PartnerLesson.id)
                  .filter(PartnerGrant.school_id == sid).order_by(PartnerLesson.starts.desc()).limit(100).all())
        has_coordinator = PartnerMember.query.filter_by(school_id=sid, role="coordinator").first() is not None
        return render_template("partner_manage.html", school=school, members=members, invites=invites, grants=grants,
                               has_coordinator=has_coordinator, activation_email_ready=app.extensions["ageb_pending_email"]["ready"](),
                               roles=MEMBER_ROLES if current_user.role == "admin" else ("teacher", "learner"),
                               grades=CLASS_NAMES, now=now())

    def may_activate(school):
        # The registered contact is eligible only after explicit school approval,
        # and only for the FIRST coordinator. Never take over an existing account
        # or bypass a coordinator who has been disabled by AGEB.
        return bool(school and school.status == "approved"
                    and not PartnerMember.query.filter_by(school_id=school.id, role="coordinator").first()
                    and not User.query.filter_by(email=school.contact_email).first()
                    and PartnerMember.query.filter_by(school_id=school.id).count()
                    < app.extensions.get("ageb_commercial_account_limit", lambda sid: 300)(school.id))

    def activation_school(email):
        return PartnerSchool.query.filter_by(contact_email=email).populate_existing().with_for_update().first()

    @app.route("/partners/activate", methods=["GET", "POST"])
    def partner_activate():
        if request.method == "POST":
            if current_user.is_authenticated:
                abort(403)
            email = email_field("email")
            action = request.form.get("action")
            if action == "request":
                # No public endpoint exposes a school's approval or account status.
                # Email only the stored approved contact; no arbitrary recipients.
                message = ("If this is an approved school with no coordinator account and email delivery is enabled, "
                           "a code may be sent to the registered contact email. Check your inbox and spam folder. "
                           "If you already have an account, sign in; otherwise contact AGEB for a private invitation.")
                if request.form.get("company_website_extra", "").strip():
                    flash(message, "info")
                    return redirect(url_for("partner_activate"))
                if app.extensions["ageb_pending_email"]["ready"]():
                    school = activation_school(email)
                    stamp = now()
                    if may_activate(school):
                        row = db.session.get(PartnerPortalActivation, school.id, populate_existing=True)
                        day = stamp.date().isoformat()
                        if (row is None or (row.requested_at <= stamp-timedelta(minutes=20)
                                and (row.day != day or row.requests < 3))):
                            # Reserve a global daily cap in an atomic counter, then
                            # reacquire the school lock because the counter commits.
                            sid = school.id
                            if app.extensions["ageb_rate_attempt"]("partner-activation-mail", day,
                                    stamp+timedelta(days=2), cap=20):
                                school = school_lock(sid)
                                row = db.session.get(PartnerPortalActivation, sid, populate_existing=True)
                                if (may_activate(school) and school.contact_email == email and
                                        (row is None or (row.requested_at <= stamp-timedelta(minutes=20)
                                         and (row.day != day or row.requests < 3)))):
                                    code = secrets.token_urlsafe(32)
                                    if row is None:
                                        row = PartnerPortalActivation(school_id=sid, requests=0)
                                        db.session.add(row)
                                    row.requests = row.requests+1 if row.day == day else 1
                                    row.day = day
                                    row.email = email
                                    row.digest = sha256(code.encode()).hexdigest()
                                    row.expires = stamp+timedelta(minutes=45)
                                    row.requested_at = stamp
                                    # Only a digest is stored. Reserve before the network
                                    # call; ambiguous failures must not cause auto-resends.
                                    db.session.commit()
                                    try:
                                        mail.send_email(email, "AGEB: activate your approved school portal",
                                            f"Open {mail.SITE}/partners/activate and enter your registered school email and this one-time code:\n\n{code}\n\n"
                                            "Create your own password. The code expires in 45 minutes. Do not share it. "
                                            "Ignore this message if you did not request school portal activation.")
                                    except Exception:
                                        app.logger.warning("Partner activation email not confirmed; details withheld.")
                flash(message, "info")
                return redirect(url_for("partner_activate"))
            if action != "activate":
                abort(400)
            code = request.form.get("code", "").strip()
            password = request.form.get("password", "")
            if not 12 <= len(password) <= 200 or password != request.form.get("confirm"):
                abort(400, description="Enter matching passwords of 12–200 characters.")
            school = activation_school(email)
            row = db.session.get(PartnerPortalActivation, school.id, populate_existing=True) if school else None
            valid = (may_activate(school) and row is not None and row.email == email
                     and row.expires > now() and re.fullmatch(r"[A-Za-z0-9_-]{43}", code)
                     and hmac.compare_digest(row.digest, sha256(code.encode()).hexdigest()))
            if not valid:
                db.session.rollback()
                if not rate("activation-invalid", 25):
                    abort(429, description="Too many invalid codes. A valid code can still be used immediately.")
                abort(400, description="The activation code or account is invalid or expired. Request a new code or contact AGEB.")
            # The school row lock serializes against suspension and invitation
            # acceptance. Unique user email also protects simultaneous registrations.
            user = User(full_name=school.contact_name, email=email, role=PARTNER, approved=True, active=True)
            user.set_password(password)
            db.session.add(user)
            try:
                db.session.flush()
                db.session.add(PartnerMember(user_id=user.id, school_id=school.id, role="coordinator", active=True))
                db.session.add(m["SchoolEmailPreference"](user_id=user.id, email=email, verified=True))
                row.digest = ""
                row.expires = now()
                PartnerInvite.query.filter_by(school_id=school.id, email=email, used_at=None, revoked=False).update(
                    {"revoked": True}, synchronize_session=False)
                db.session.add(Audit(actor_id=user.id, action=f"Activated first coordinator for partner school {school.id}"))
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                abort(400, description="The account could not be activated. Sign in or contact AGEB.")
            flash("Your school portal is activated. Sign in with your registered contact email and new password.", "success")
            return redirect(url_for("partner_sign_in"))
        return render_template("partner_activate.html", email_ready=app.extensions["ageb_pending_email"]["ready"]())

    @app.post("/partners/schools/<int:sid>/invite")
    @roles_required("admin", PARTNER)
    def partner_invite(sid):
        school = managed_school(sid, lock=True)
        if school.status != "approved":
            abort(403)
        role = request.form.get("role")
        if role not in MEMBER_ROLES or (role == "coordinator" and current_user.role != "admin"):
            abort(403)
        grade = request.form.get("grade", "")
        if role in ("learner", "teacher") and grade not in CLASS_NAMES:
            abort(400, description="Select the member's assigned exact class.")
        if request.form.get("confirm") != "yes":
            abort(400, description="Confirm authorization and, for learners, appropriate guardian permission.")
        email = email_field("email")
        if (PartnerMember.query.filter_by(school_id=sid).count() >= app.extensions.get("ageb_commercial_account_limit", lambda sid: 300)(sid) or
                PartnerInvite.query.filter(PartnerInvite.school_id == sid, PartnerInvite.used_at.is_(None),
                                           PartnerInvite.revoked.is_(False), PartnerInvite.expires > now()).count() >= 50):
            abort(400, description="The pilot capacity is reached. Contact AGEB administration.")
        # Only one outstanding invitation for the same address in this school.
        outstanding = PartnerInvite.query.filter_by(school_id=sid, email=email, used_at=None, revoked=False)
        if current_user.role != "admin" and outstanding.filter_by(role="coordinator").first():
            abort(403)
        outstanding.update({"revoked": True}, synchronize_session=False)
        code = secrets.token_urlsafe(32)
        row = PartnerInvite(school_id=sid, email=email, role=role, grade=grade if role in ("learner", "teacher") else None,
                            digest=sha256(code.encode()).hexdigest(), created_by=current_user.id,
                            expires=now() + timedelta(hours=72))
        db.session.add(row)
        audit(f"Issued {role} invitation for partner school {sid}")
        db.session.commit()
        # Display the secret once, in a no-store page, never in a URL, email log or audit entry.
        return render_template("partner_invite_code.html", school=school, code=code, invite=row)

    @app.post("/partners/schools/<int:sid>/invites/<int:iid>/revoke")
    @roles_required("admin", PARTNER)
    def partner_revoke_invite(sid, iid):
        managed_school(sid, lock=True)
        row = PartnerInvite.query.filter_by(id=iid, school_id=sid).with_for_update().first_or_404()
        if row.role == "coordinator" and current_user.role != "admin":
            abort(403)
        row.revoked = True
        audit(f"Revoked partnership invitation {iid}")
        db.session.commit()
        return redirect(url_for("partner_manage", sid=sid))

    @app.route("/partners/join", methods=["GET", "POST"])
    def partner_join():
        if request.method == "POST":
            if current_user.is_authenticated:
                abort(403)
            # Check the high-entropy invitation first. Only invalid
            # invitation attempts count against the shared abuse bucket.
            code = field("code", 80)
            name = field("full_name", 120)
            email = email_field("email")
            password = request.form.get("password", "")
            if not 12 <= len(password) <= 200 or password != request.form.get("confirm"):
                abort(400, description="Enter matching passwords of 12–200 characters.")
            digest = sha256(code.encode()).hexdigest()
            preliminary = PartnerInvite.query.filter_by(digest=digest).first()
            def invalid():
                if not rate("join", 25):
                    abort(429, description="Too many invalid invitation attempts. A valid invitation can still be accepted immediately.")
                abort(400, description="The invitation cannot be used. Ask your school coordinator or AGEB for a new invitation.")
            if not preliminary:
                invalid()
            school = school_lock(preliminary.school_id)
            invite = PartnerInvite.query.filter_by(id=preliminary.id).populate_existing().with_for_update().first_or_404()
            issuer = db.session.get(User, invite.created_by, populate_existing=True)
            issuer_member = db.session.get(PartnerMember, invite.created_by, populate_existing=True)
            issuer_allowed = bool(issuer and issuer.active and issuer.approved and (
                issuer.role == "admin" or (issuer.role == PARTNER and issuer_member and issuer_member.active
                and issuer_member.school_id == school.id and issuer_member.role == "coordinator"
                and invite.role != "coordinator")))
            if (not issuer_allowed or school.status != "approved" or invite.used_at or invite.revoked or invite.expires <= now()
                    or invite.email != email or User.query.filter_by(email=email).first()
                    or PartnerMember.query.filter_by(school_id=school.id).count() >= app.extensions.get("ageb_commercial_account_limit", lambda sid: 300)(school.id)):
                invalid()
            # A single partner role deliberately does not inherit legacy teacher/learner privileges.
            photo = app.extensions["ageb_read_profile_photo"]()
            user = User(full_name=name, email=email, role=PARTNER, approved=True, active=True)
            user.set_password(password)
            db.session.add(user)
            try:
                db.session.flush()
                app.extensions["ageb_set_profile_photo"](user.id, photo)
                db.session.add(PartnerMember(user_id=user.id, school_id=school.id, role=invite.role, grade=invite.grade))
                invite.used_at = now()
                db.session.add(Audit(actor_id=user.id, action=f"Accepted partnership invitation for school {school.id}"))
                db.session.commit()
            except IntegrityError:
                db.session.rollback()
                invalid()
            flash("Partner account created. Sign in with your invitation email and new password.", "success")
            return redirect(url_for("login"))
        return render_template("partner_join.html")

    @app.post("/partners/schools/<int:sid>/members/<int:uid>/status")
    @roles_required("admin", PARTNER)
    def partner_member_status(sid, uid):
        school = managed_school(sid, lock=True)
        row = PartnerMember.query.filter_by(user_id=uid, school_id=sid).with_for_update().first_or_404()
        if uid == current_user.id or (row.role == "coordinator" and current_user.role != "admin"):
            abort(403)
        action = request.form.get("action")
        if action not in ("enable", "disable") or (action == "enable" and school.status != "approved"):
            abort(400)
        if request.form.get("confirm") != "yes":
            abort(400, description="Confirm the account change.")
        row.active = action == "enable"
        user = User.query.filter_by(id=uid, role=PARTNER).populate_existing().with_for_update().first_or_404()
        user.active = row.active
        if not row.active:
            PartnerInvite.query.filter_by(school_id=sid, created_by=uid, used_at=None, revoked=False).update({"revoked": True}, synchronize_session=False)
        audit(f"Partner school {sid} member {uid} {action}d")
        db.session.commit()
        flash("Member access updated.", "success")
        return redirect(url_for("partner_manage", sid=sid))

    @app.post("/partners/schools/<int:sid>/members/<int:uid>/class")
    @roles_required("admin", PARTNER)
    def partner_member_class(sid, uid):
        school = managed_school(sid, lock=True)
        row = PartnerMember.query.filter_by(user_id=uid, school_id=sid).with_for_update().first_or_404()
        grade = request.form.get("grade")
        if school.status != "approved" or row.role not in ("learner", "teacher"):
            abort(403)
        if grade not in CLASS_NAMES or request.form.get("confirm") != "yes":
            abort(400, description="Select and confirm the exact class.")
        row.grade = grade
        audit(f"Updated partner school {sid} member {uid} assigned class")
        db.session.commit()
        flash("Assigned class changed. Shared lesson access follows the new class.", "success")
        return redirect(url_for("partner_manage", sid=sid))

    @app.get("/partners")
    @roles_required(PARTNER)
    def partner_portal():
        member = membership()
        lessons = lessons_for(member).order_by(PartnerLesson.starts.desc()).limit(100).all()
        allowed = app.extensions.get("ageb_specialist_lesson_allowed", lambda lid: True)
        lessons = [lesson for lesson in lessons if allowed(lesson.id)]
        progress = {row.lesson_id: row for row in PartnerProgress.query.filter_by(user_id=current_user.id).all()}
        return render_template("partner_portal.html", member=member, lessons=lessons, progress=progress,
                               grades=CLASS_NAMES, now=now())

    def timestamp(name):
        try:
            value = datetime.fromisoformat(request.form.get(name, ""))
            if value.tzinfo or not 2020 <= value.year <= 2099:
                raise ValueError()
            return value.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)
        except (ValueError, TypeError):
            abort(400, description="Choose valid dates and times in Uganda time.")

    def quiz_fields():
        rows = []
        for i in range(1, 4):
            question = field(f"q{i}", 500, required=False)
            options = [field(f"q{i}_{c}", 200, required=False) for c in "abcd"]
            answer = request.form.get(f"q{i}_correct", "")
            if not question and not any(options) and not answer:
                continue
            if not question or not all(options) or len({v.casefold() for v in options}) != 4 or answer not in "abcd" or len(answer) != 1:
                abort(400, description="Complete all fields and select one correct answer for every practice question.")
            rows.append(dict(prompt=question, options=options, correct="abcd".index(answer)))
        return rows

    @app.post("/admin/partnerships/lessons")
    @roles_required("admin")
    def partner_create_lesson():
        title, subject, host = field("title", 150), field("subject", 100), field("host", 120)
        grade = request.form.get("grade")
        if grade not in ("all", *CLASS_NAMES):
            abort(400, description="Select an exact class or all classes.")
        starts, ends = timestamp("starts"), timestamp("ends")
        if starts < now() - timedelta(minutes=10) or not starts < ends <= starts + timedelta(hours=3):
            abort(400, description="Choose an upcoming class with a duration of up to three hours.")
        ids = set(request.form.getlist("school_ids", type=int))
        schools = PartnerSchool.query.filter(PartnerSchool.id.in_(ids), PartnerSchool.status == "approved").all()
        if not ids or len(schools) != len(ids):
            abort(400, description="Choose one or more approved schools.")
        link = field("meeting_url", 500, required=False)
        link = meet_link(link) if link else None
        notes = field("notes", 10000)
        quiz = quiz_fields()
        upload = request.files.get("pdf")
        filename, pdf = None, None
        if upload and upload.filename:
            filename = secure_filename(upload.filename)[:150]
            pdf = upload.stream.read(MAX_PDF + 1)
            if not filename.lower().endswith(".pdf") or not pdf.startswith(b"%PDF-") or len(pdf) > MAX_PDF:
                abort(400, description="Upload a PDF no larger than 5 MB.")
        if request.form.get("confirm") != "yes":
            abort(400, description="Confirm permission to share materials and host supervision.")
        lesson = PartnerLesson(title=title, subject=subject, host=host, grade=grade, starts=starts,
                               ends=ends, notes=notes, meeting_url=link, filename=filename,
                               pdf=pdf, quiz=json.dumps(quiz, ensure_ascii=False), created_by=current_user.id)
        db.session.add(lesson)
        db.session.flush()
        db.session.add_all([PartnerGrant(lesson_id=lesson.id, school_id=s.id) for s in schools])
        audit(f"Published partner collaboration lesson {lesson.id} for {len(schools)} schools")
        db.session.commit()
        flash("Shared lesson published only to the selected schools.", "success")
        return redirect(url_for("partner_lesson", lid=lesson.id))

    @app.post("/admin/partnerships/lessons/<int:lid>/access")
    @roles_required("admin")
    def partner_lesson_access(lid):
        lesson = PartnerLesson.query.filter_by(id=lid).populate_existing().with_for_update().first_or_404()
        if app.extensions.get("ageb_specialist_is_coordinated", lambda lid: False)(lid):
            abort(400, description="Manage this specialist lesson through Teacher coordination.")
        action = request.form.get("action")
        if request.form.get("confirm") != "yes":
            abort(400, description="Confirm the change to lesson access.")
        if action == "archive":
            lesson.archived = True
        elif action == "restore":
            lesson.archived = False
        elif action in ("grant", "revoke"):
            school = db.get_or_404(PartnerSchool, request.form.get("school_id", type=int))
            grant = db.session.get(PartnerGrant, (lid, school.id))
            if action == "grant":
                if school.status != "approved":
                    abort(400, description="Only approved schools can receive access.")
                if grant is None:
                    db.session.add(PartnerGrant(lesson_id=lid, school_id=school.id))
            elif grant is not None:
                db.session.delete(grant)
        else:
            abort(400)
        audit(f"Partner lesson {lid} access action: {action}")
        db.session.commit()
        flash("Lesson access updated.", "success")
        return redirect(url_for("partner_lesson", lid=lid))

    @app.get("/partners/lessons/<int:lid>")
    @roles_required("admin", PARTNER)
    def partner_lesson(lid):
        lesson, member = lesson_access(lid)
        quiz = json.loads(lesson.quiz)
        # Do not supply answer keys even to the Jinja learner context.
        prompts = [dict(prompt=q["prompt"], options=q["options"]) for q in quiz]
        progress, grants, school_options = None, [], []
        if member:
            progress = db.session.get(PartnerProgress, (lid, member.user_id))
        else:
            grants = PartnerSchool.query.join(PartnerGrant, PartnerGrant.school_id == PartnerSchool.id).filter(PartnerGrant.lesson_id == lid).order_by(PartnerSchool.name).all()
            school_options = PartnerSchool.query.filter_by(status="approved").order_by(PartnerSchool.name).all()
        return render_template("partner_lesson.html", lesson=lesson, member=member, prompts=prompts,
                               progress=progress, grants=grants, school_options=school_options,
                               grades=CLASS_NAMES, coordinated=app.extensions.get("ageb_specialist_is_coordinated", lambda lid: False)(lid), joining=bool(lesson.meeting_url and not lesson.archived and
                                                               lesson.starts-timedelta(minutes=10) <= now() < lesson.ends))

    @app.get("/partners/lessons/<int:lid>/lite")
    @roles_required("admin", PARTNER)
    def partner_lesson_lite(lid):
        lesson, member = lesson_access(lid)
        prompts = [dict(prompt=q["prompt"], options=q["options"]) for q in json.loads(lesson.quiz)]
        progress = db.session.get(PartnerProgress, (lid, member.user_id)) if member else None
        return render_template("lesson_lite.html", lesson=lesson, partner=True, member=member,
                               prompts=prompts, progress=progress, grades=CLASS_NAMES,
                               back=url_for("partner_lesson",lid=lid),
                               joining=bool(lesson.meeting_url and not lesson.archived and lesson.starts-timedelta(minutes=10)<=now()<lesson.ends))

    @app.get("/partners/lessons/<int:lid>/download")
    @roles_required("admin", PARTNER)
    def partner_download(lid):
        lesson, _ = lesson_access(lid)
        if not lesson.filename or not lesson.pdf:
            abort(404)
        return send_file(BytesIO(lesson.pdf), download_name=lesson.filename, as_attachment=True, mimetype="application/pdf", max_age=0)

    @app.get("/partners/lessons/<int:lid>/read")
    @roles_required("admin", PARTNER)
    def partner_read(lid):
        lesson, _ = lesson_access(lid)
        if not lesson.filename or not lesson.pdf: abort(404)
        return reader_response(lesson.title,lesson.pdf,url_for("partner_lesson",lid=lid),
                               url_for("partner_download",lid=lid),url_for("partner_inline",lid=lid),
                               url_for("partner_read",lid=lid))

    @app.get("/partners/lessons/<int:lid>/original")
    @roles_required("admin", PARTNER)
    def partner_inline(lid):
        lesson, _ = lesson_access(lid)
        if not lesson.filename or not lesson.pdf: abort(404)
        return send_file(BytesIO(lesson.pdf),download_name=lesson.filename,as_attachment=False,
                         mimetype="application/pdf",max_age=0)

    def progress_lock(lid, member):
        # Serialize learner submissions and join records on the user row.
        User.query.filter_by(id=member.user_id).with_for_update().first_or_404()
        progress = db.session.get(PartnerProgress, (lid, member.user_id))
        if not progress:
            progress = PartnerProgress(lesson_id=lid, user_id=member.user_id)
            db.session.add(progress)
        return progress

    @app.post("/partners/lessons/<int:lid>/join")
    @roles_required(PARTNER)
    def partner_join_lesson(lid):
        lesson, member = lesson_access(lid)
        app.extensions.get("ageb_delivery_lock_lesson", lambda lid: None)(lid)
        db.session.refresh(lesson)
        lesson, member = lesson_access(lid)
        if (not lesson.meeting_url or not lesson.starts-timedelta(minutes=10) <= now() < lesson.ends
                or request.form.get("confirm") != "yes"):
            abort(400, description="The joining window is closed or you have not confirmed.")
        if member.role == "learner":
            row = progress_lock(lid, member)
            row.join_opened_at = row.join_opened_at or now()
            db.session.commit()
        return redirect(meet_link(lesson.meeting_url), code=303)

    @app.post("/partners/lessons/<int:lid>/complete")
    @roles_required(PARTNER)
    def partner_complete(lid):
        lesson, member = lesson_access(lid)
        app.extensions.get("ageb_delivery_lock_lesson", lambda lid: None)(lid)
        db.session.refresh(lesson)
        lesson, member = lesson_access(lid)
        if member.role != "learner":
            abort(403)
        quiz = json.loads(lesson.quiz)
        progress = progress_lock(lid, member)
        if progress.completed_at:
            abort(400, description="Your completion has already been recorded.")
        if quiz:
            answers = [request.form.get(f"answer_{i}", "") for i in range(len(quiz))]
            if any(a not in ("0", "1", "2", "3") for a in answers):
                abort(400, description="Answer each practice question.")
            progress.quiz_score = sum(int(a) == q["correct"] for a, q in zip(answers, quiz))
            progress.quiz_total = len(quiz)
        elif request.form.get("reviewed") != "yes":
            abort(400, description="Confirm you reviewed the lesson resources.")
        progress.completed_at = now()
        db.session.commit()
        flash("Learning progress recorded.", "success")
        return redirect(url_for("partner_lesson", lid=lid))

    @app.get("/partners/schools/<int:sid>/progress")
    @roles_required("admin", PARTNER)
    def partner_progress(sid):
        teacher_grade = None
        if current_user.role == PARTNER:
            member = membership()
            if member.school_id != sid or member.role not in ("coordinator", "teacher"):
                abort(403)
            if member.role == "teacher":
                teacher_grade = member.grade
                if teacher_grade not in CLASS_NAMES:
                    abort(403)
            school = member.school
        else:
            school = db.get_or_404(PartnerSchool, sid)
        # Each school has separate records. Teachers see only their assigned exact class.
        query = (db.session.query(PartnerProgress, PartnerLesson.title, User.full_name, PartnerMember.grade)
                 .join(PartnerLesson, PartnerLesson.id == PartnerProgress.lesson_id)
                 .join(PartnerMember, PartnerMember.user_id == PartnerProgress.user_id)
                 .join(User, User.id == PartnerMember.user_id)
                 .filter(PartnerMember.school_id == sid, PartnerMember.role == "learner"))
        if teacher_grade:
            query = query.filter(PartnerMember.grade == teacher_grade, PartnerLesson.grade.in_(("all", teacher_grade)))
        rows = query.order_by(PartnerLesson.starts.desc(), User.full_name).limit(500).all()
        return render_template("partner_progress.html", school=school, rows=rows, grades=CLASS_NAMES)
