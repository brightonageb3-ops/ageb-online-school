"""Opt-in authenticator MFA for staff, with offline single-use recovery codes."""
import base64
import hashlib
import hmac
import io
import json
import re
import secrets
import time
from datetime import timedelta

import pyotp
import qrcode
import qrcode.image.svg
from cryptography.fernet import Fernet, InvalidToken
from flask import flash, redirect, render_template, request, session, url_for
from flask_login import current_user, login_user, logout_user
from stage18 import utc_now

STAFF = ("admin", "teacher")
PERIOD = 30
SETUP_TTL = 600
LOGIN_TTL = 300

def recovery_digest(uid, code):
    return hashlib.sha256(f"ageb-recovery-v1:{uid}:{code}".encode()).hexdigest()

def display_code(code):
    return "-".join(code[i:i+8] for i in range(0, len(code), 8))

def matched_step(seed, code, now, last_step=-1):
    if not re.fullmatch(r"[0-9]{6}", code):
        return None
    totp = pyotp.TOTP(seed, interval=PERIOD)
    step = int(now) // PERIOD
    for candidate in (step, step-1):
        if candidate > last_step and hmac.compare_digest(totp.at(candidate*PERIOD), code):
            return candidate
    return None

def install_staff_mfa(app, db, User, roles_required):
    Audit = app.extensions["ageb_models"]["Audit"]
    class StaffMFA(db.Model):
        __tablename__ = "staff_mfa"
        user_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), primary_key=True)
        encrypted_seed = db.Column(db.Text, nullable=False)
        recovery_hashes = db.Column(db.Text, nullable=False)
        last_step = db.Column(db.BigInteger, nullable=False)
        version = db.Column(db.String(64), nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=utc_now)
    app.extensions["ageb_models"]["StaffMFA"] = StaffMFA

    def cipher():
        # Domain-separated encryption key, not stored in the database.
        # Keep SECRET_KEY backed up securely; recovery codes remain usable after rotation.
        key = hmac.new(app.config["SECRET_KEY"].encode(), b"AGEB:staff-mfa:seed:v1", hashlib.sha256).digest()
        return Fernet(base64.urlsafe_b64encode(key))

    def seal(uid, seed):
        return cipher().encrypt(f"{uid}:{seed}".encode()).decode()

    def unseal(uid, token):
        try:
            value = cipher().decrypt(token.encode()).decode()
            owner, seed = value.split(":", 1)
            if owner != str(uid):
                return None
            return seed
        except (InvalidToken, UnicodeError, ValueError, AttributeError):
            return None

    def state(uid):
        return db.session.get(StaffMFA, uid)

    def staff_session_valid(user):
        if user.role not in STAFF:
            return True
        row = state(user.id)
        return row is None or hmac.compare_digest(row.version, str(session.get("staff_mfa_verified", "")))

    def begin_login(user):
        if user.role not in STAFF or state(user.id) is None:
            return False
        logout_user()
        session.clear()
        session["staff_mfa_pending"] = {"uid": user.id, "identity": user.get_id(),
                                        "until": int(time.time()) + LOGIN_TTL}
        return True

    def clear_pending():
        session.pop("staff_mfa_pending", None)
        session.pop("staff_mfa_setup", None)
        session.pop("staff_mfa_verified", None)
        session.pop("staff_mfa_recovery_grant", None)

    app.extensions.update(ageb_mfa_session_valid=staff_session_valid,
                          ageb_mfa_begin_login=begin_login,
                          ageb_mfa_clear=clear_pending)

    def rate(uid, purpose):
        bucket = str(int(time.time()) // 900)
        key = "staff-mfa:" + purpose + ":" + str(uid)
        allowed = app.extensions["ageb_rate_attempt"](key, bucket, utc_now()+timedelta(minutes=20), cap=8)
        return allowed, key, bucket

    def clear_rate(key, bucket):
        # Enlist the deletion in the same transaction as the verified factor.
        Counter = app.extensions["ageb_models"]["Stage18Counter"]
        Counter.query.filter_by(key=key, period=bucket).delete(synchronize_session=False)

    def lock_user(uid):
        # All changes to factor state serialize on the same user row on PostgreSQL.
        return User.query.filter_by(id=uid).populate_existing().with_for_update().first()

    def check_factor(row, supplied, allow_authenticator=True):
        if len(supplied) > 80:
            return None
        code = supplied.strip()
        seed = unseal(row.user_id, row.encrypted_seed) if allow_authenticator else None
        if seed:
            step = matched_step(seed, code, time.time(), row.last_step)
            if step is not None:
                row.last_step = step
                return "authenticator"
        recovery = code.lower().replace("-", "")
        if re.fullmatch(r"[0-9a-f]{32}", recovery):
            digest = recovery_digest(row.user_id, recovery)
            hashes = json.loads(row.recovery_hashes)
            found = next((v for v in hashes if hmac.compare_digest(v, digest)), None)
            if found:
                row.recovery_hashes = json.dumps([v for v in hashes if v != found])
                return "recovery code"
        return None

    def audit(uid, action):
        db.session.add(Audit(actor_id=uid, action=action))

    def recent_recovery(row):
        grant = session.get("staff_mfa_recovery_grant")
        return (isinstance(grant, dict) and grant.get("until", 0) > time.time()
                and hmac.compare_digest(str(grant.get("version", "")), row.version))

    def authenticated(user, row=None):
        session.clear()
        login_user(user)
        if row:
            session["staff_mfa_verified"] = row.version

    @app.route("/login/two-factor", methods=["GET", "POST"])
    def staff_mfa_login():
        pending = session.get("staff_mfa_pending")
        if not isinstance(pending, dict) or pending.get("until", 0) <= time.time():
            session.pop("staff_mfa_pending", None)
            flash("Sign in again to continue.", "warning")
            return redirect(url_for("login"))
        uid = pending["uid"]
        if request.method == "POST":
            allowed, rate_key, rate_bucket = rate(uid, "login")
            user = lock_user(uid)
            row = db.session.get(StaffMFA, uid, populate_existing=True)
            if (not user or not row or not user.active or not user.approved or user.role not in STAFF
                    or not hmac.compare_digest(user.get_id(), pending["identity"])):
                db.session.rollback()
                session.pop("staff_mfa_pending", None)
                return redirect(url_for("login"))
            # Keep a six-digit authenticator's guessing limit. After a cooldown,
            # a password-verified administrator can use a high-entropy unused
            # recovery code immediately; other roles retain the existing limit.
            if not allowed and user.role != "admin":
                db.session.rollback()
                flash("Too many verification attempts. Wait up to 15 minutes and sign in again.", "warning")
                session.pop("staff_mfa_pending", None)
                return render_template("staff_mfa_login.html", blocked=True), 429
            method = check_factor(row, request.form.get("code", ""), allow_authenticator=allowed)
            if method:
                clear_rate(rate_key, rate_bucket)
                audit(uid, "Staff sign-in verified using " + method)
                db.session.commit()
                authenticated(user, row)
                if method == "recovery code":
                    session["staff_mfa_recovery_grant"] = {"version": row.version, "until": int(time.time()) + LOGIN_TTL}
                    flash("Recovery code accepted and consumed. If your phone is lost, visit two-factor settings within five minutes.", "warning")
                else:
                    flash("Welcome back, " + user.full_name + ".", "success")
                return redirect(url_for("dashboard"))
            db.session.rollback()
            if not allowed:
                flash("Too many authenticator attempts. As an administrator, you can sign in now using an unused recovery code, or wait up to 15 minutes for authenticator attempts to reset.", "warning")
                return render_template("staff_mfa_login.html", blocked=False, recovery_only=True), 429
            flash("Invalid or already used code. Wait for a new code or use a recovery code.", "danger")
        return render_template("staff_mfa_login.html", blocked=False)

    def pending_seed(user):
        setup = session.get("staff_mfa_setup")
        if (isinstance(setup, dict) and setup.get("until", 0) > time.time()
                and hmac.compare_digest(str(setup.get("identity", "")), user.get_id())):
            return unseal(user.id, setup.get("token", ""))
        session.pop("staff_mfa_setup", None)
        return None

    def setup_view(user):
        seed = pending_seed(user)
        image = None
        if seed:
            uri = pyotp.TOTP(seed).provisioning_uri(name=user.email, issuer_name="AGEB ONLINE SCHOOL")
            qr = qrcode.make(uri, image_factory=qrcode.image.svg.SvgPathImage, box_size=8, border=4)
            buf = io.BytesIO()
            qr.save(buf)
            image = "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()
        return render_template("staff_mfa_settings.html", enabled=False, seed=seed, qr=image)

    @app.route("/account/two-factor", methods=["GET", "POST"])
    @roles_required(*STAFF)
    def staff_mfa_settings():
        uid = current_user.id
        if request.method == "GET":
            row = state(uid)
            if row:
                return render_template("staff_mfa_settings.html", enabled=True,
                    remaining=len(json.loads(row.recovery_hashes)), recent_recovery=recent_recovery(row))
            return setup_view(current_user)
        action = request.form.get("action")
        if action == "cancel":
            session.pop("staff_mfa_setup", None)
            return redirect(url_for("staff_mfa_settings"))
        if action not in ("start", "enable", "disable"):
            return "Invalid action", 400
        identity = current_user.get_id()
        allowed, _, _ = rate(uid, "settings")
        if not allowed:
            flash("Too many security attempts. Wait up to 15 minutes.", "warning")
            return redirect(url_for("staff_mfa_settings"))
        user = lock_user(uid)
        row = db.session.get(StaffMFA, uid, populate_existing=True)
        password = request.form.get("password", "")
        if (not user or not user.active or not user.approved or user.role not in STAFF
                or not hmac.compare_digest(user.get_id(), identity)
                or (row is not None and not staff_session_valid(user))
                or not 1 <= len(password) <= 200 or not user.check_password(password)):
            db.session.rollback()
            flash("Enter your current password.", "danger")
            return redirect(url_for("staff_mfa_settings"))
        if action == "start" and row is None:
            seed = pyotp.random_base32()
            session["staff_mfa_setup"] = {"token": seal(uid, seed), "identity": user.get_id(),
                                          "until": int(time.time())+SETUP_TTL}
            db.session.rollback()
            return redirect(url_for("staff_mfa_settings"))
        if action == "enable" and row is None:
            seed = pending_seed(user)
            step = matched_step(seed, request.form.get("code", "").strip(), time.time()) if seed else None
            if step is None or request.form.get("acknowledge") != "yes":
                db.session.rollback()
                flash("Enter a valid new authenticator code and confirm that you will save the recovery codes.", "danger")
                return redirect(url_for("staff_mfa_settings"))
            codes = [secrets.token_hex(16) for _ in range(8)]
            row = StaffMFA(user_id=uid, encrypted_seed=seal(uid, seed), last_step=step,
                           version=secrets.token_hex(32), recovery_hashes=json.dumps([recovery_digest(uid,c) for c in codes]))
            db.session.add(row)
            # Rehash the verified password with a new salt to invalidate all old sessions.
            user.set_password(password)
            audit(uid, "Enabled staff two-factor authentication")
            db.session.commit()
            authenticated(user, row)
            return render_template("staff_mfa_recovery.html", codes=[display_code(c) for c in codes])
        if action == "disable" and row is not None:
            method = ("recent recovery sign-in" if recent_recovery(row) else check_factor(row, request.form.get("code", "")))
            if method and request.form.get("acknowledge") == "yes":
                db.session.delete(row)
                user.set_password(password)
                audit(uid, "Disabled staff two-factor authentication using " + method)
                db.session.commit()
                authenticated(user)
                flash("Two-factor authentication disabled. Previous sessions were signed out.", "warning")
                return redirect(url_for("staff_mfa_settings"))
        db.session.rollback()
        flash("This change could not be verified. Enter your current password and a fresh code.", "danger")
        return redirect(url_for("staff_mfa_settings"))
