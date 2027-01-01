import os
import secrets
import hashlib
import hmac
from course_catalog import COURSES
from seasonal_theme import holiday_greeting
from admission_assistant import PAYMENT_ENDPOINTS
from class_routing import CLASS_GROUPS, CLASS_NAMES, LEVEL_COURSE, NON_SCHOOL, valid_class
from flask import Response
from functools import wraps
from getpass import getpass

import click
from flask import Flask, flash, redirect, render_template, request, url_for, abort
from flask_sqlalchemy import SQLAlchemy
from flask_login import LoginManager, UserMixin, login_user, logout_user, login_required, current_user
from flask_wtf.csrf import CSRFProtect
from werkzeug.security import generate_password_hash, check_password_hash
from sqlalchemy import or_
from sqlalchemy.exc import DBAPIError, OperationalError, SQLAlchemyError

app = Flask(__name__)
production = os.environ.get("RENDER") == "true" or os.environ.get("AGEB_PRODUCTION") == "1"
if production and (len(os.environ.get("SECRET_KEY", "")) < 32 or not os.environ.get("DATABASE_URL")):
    raise RuntimeError("Configure SECRET_KEY (32+ characters) and a persistent DATABASE_URL before deploying.")
app.config["SECRET_KEY"] = os.environ.get("SECRET_KEY") or secrets.token_hex(32)
app.config["MAX_CONTENT_LENGTH"] = 7 * 1024 * 1024
database_url = os.environ.get("DATABASE_URL", "sqlite:///ageb_school.db")
if database_url.startswith(("postgres://", "postgresql://")):
    database_url = "postgresql+psycopg://" + database_url.split("://", 1)[1]
if production and not database_url.startswith("postgresql+psycopg://"):
    raise RuntimeError("Production requires PostgreSQL, not temporary SQLite.")
app.config["SQLALCHEMY_DATABASE_URI"] = database_url
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
# PostgreSQL (including Neon) can close idle SSL connections while a web
# worker remains running. Validate pooled connections before checkout and
# recycle old ones; never retry a failed write or payment automatically.
if database_url.startswith("postgresql+"):
    app.config["SQLALCHEMY_ENGINE_OPTIONS"] = {
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "connect_args": {"connect_timeout": 10},
    }

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["SESSION_COOKIE_SECURE"] = production or os.environ.get("COOKIE_SECURE", "0") == "1"

db = SQLAlchemy(app)
login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please sign in to continue."
csrf = CSRFProtect(app)

class User(UserMixin, db.Model):
    id = db.Column(db.Integer, primary_key=True)
    full_name = db.Column(db.String(120), nullable=False)
    email = db.Column(db.String(255), unique=True, nullable=False, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    role = db.Column(db.String(20), nullable=False, default="learner")
    approved = db.Column(db.Boolean, nullable=False, default=False)
    active = db.Column(db.Boolean, nullable=False, default=True)

    def set_password(self, password):
        self.password_hash = generate_password_hash(password)

    def check_password(self, password):
        return check_password_hash(self.password_hash, password)

    def get_id(self):
        # Binding sessions to the current password hash prevents deleted IDs from
        # reviving a former user's session if SQLite ever reuses an integer ID.
        fingerprint = hmac.new(app.config["SECRET_KEY"].encode(),
                               self.password_hash.encode(), hashlib.sha256).hexdigest()
        return f"{self.id}:{fingerprint}"


class Classroom(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(100), nullable=False)
    level = db.Column(db.String(30), nullable=False)
    subject = db.Column(db.String(100), nullable=False)
    description = db.Column(db.Text, nullable=True)
    created_by_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, server_default=db.func.now())
    creator = db.relationship("User", backref=db.backref("classrooms_created", lazy=True))

@login_manager.user_loader
def load_user(user_id):
    try:
        uid, _ = user_id.split(":", 1)
        user = db.session.get(User, int(uid))
    except (AttributeError, ValueError, TypeError):
        return None
    if not user or not user.active or not hmac.compare_digest(user.get_id(), user_id):
        return None
    if user.approved:
        return user if app.extensions["ageb_mfa_session_valid"](user) else None
    if app.extensions["ageb_pending_access"](user, request.endpoint):
        return user
    return None

def roles_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if not current_user.active or not current_user.approved:
                pending = app.extensions["ageb_pending_access"](current_user, request.endpoint)
                if not pending:
                    logout_user()
                    flash("Your account is awaiting approval or has been disabled.", "warning")
                    return redirect(url_for("login"))
                if request.endpoint in PAYMENT_ENDPOINTS and not app.extensions["ageb_admission_verified"](current_user):
                    flash("Verify your email before accessing tuition payments.", "warning")
                    return redirect(url_for("admission_portal"))
            if current_user.role not in roles:
                abort(403)
            return view(*args, **kwargs)
        return wrapped
    return decorator

@app.context_processor
def inject_school_details():
    admission_enabled = False
    if request.endpoint in ("home", "register"):
        try:
            admission_enabled = app.extensions["ageb_admission_enabled"]()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.warning("Admission policy unavailable; displaying manual admission information.")
    return {"school_name": "AGEB ONLINE SCHOOLS", "school_motto": "Education Without Limits.",
            "school_contact_email": contact_email(), "admission_enabled": admission_enabled}

@app.route("/")
def home():
    response = Response(render_template("home.html", holiday=holiday_greeting()), mimetype="text/html")
    # Render the seasonal window on every request. Do not retain a holiday
    # greeting in cached pages after its expiry.
    response.headers["Cache-Control"] = "no-store"
    return response

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        course = request.form.get("course", "")
        stage = request.form.get("stage", "Not specified")
        grade = request.form.get("academic_class", "")
        if not full_name or len(full_name)>120 or not email or "@" not in email or len(email)>255 or not password or len(password)>200:
            flash("Please complete all required fields.", "danger")
        elif course not in COURSES or (course in CLASS_GROUPS and not valid_class(course, grade)) or (course not in CLASS_GROUPS and stage not in ("Not specified","Beginner","Intermediate","Advanced")):
            flash("Choose a valid programme and, for school education, its exact class.", "danger")
        elif len(password) < 10:
            flash("Use a password with at least 10 characters.", "danger")
        elif password != confirm:
            flash("The passwords do not match.", "danger")
        elif User.query.filter_by(email=email).first():
            flash("An account with that email already exists.", "danger")
        else:
            photo = app.extensions["ageb_read_profile_photo"]()
            user = User(full_name=full_name, email=email, role="learner", approved=False, active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            app.extensions["ageb_set_profile_photo"](user.id, photo)
            if course in CLASS_GROUPS:
                app.extensions["ageb_class_routing"]["requested"](user.id,grade)
                stage=grade
            else:
                app.extensions["ageb_class_routing"]["confirmed"](user.id,NON_SCHOOL)
            programme = app.extensions["ageb_models"]["ProgrammeRequest"](learner_id=user.id,course=course,stage=stage)
            db.session.add(programme)
            db.session.flush()
            admission_case = app.extensions["ageb_admission_register"](user, programme)
            if request.form.get("lesson_email")=="yes":
                db.session.add(app.extensions["ageb_models"]["ReminderPreference"](user_id=user.id,email=user.email,enabled=True))
            app.extensions["ageb_email_registration"](user, request.form.get("admission_email")=="yes")
            app.extensions["ageb_stage24_attribute"]("learner", user.id, request.form.get("referral_code",""))
            db.session.commit()
            flash("Registration received. Sign in to complete email verification and the required tuition payment." if admission_case else
                  "Registration received. Sign in to view your admission status. School administration must approve your account before opening classes.", "success")
            return redirect(url_for("login"))
    return render_template("register.html", selected_course=request.args.get("course","") if request.method=="GET" else request.form.get("course",""))

@app.route("/partners/sign-in", methods=["GET", "POST"], endpoint="partner_sign_in")
@app.route("/login", methods=["GET", "POST"])
def login():
    school_login = request.endpoint == "partner_sign_in"
    if school_login and current_user.is_authenticated:
        return redirect(url_for("dashboard"))
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")
        if len(email)>255 or len(password)>200:
            flash("The email or password is incorrect.", "danger")
            return render_template("login.html"),400
        allowed, attempt_key, attempt_period = app.extensions["ageb_login_attempt"](email)
        user = User.query.filter_by(email=email).first()
        if school_login and user and user.role != "partner":
            user = None
        # A failure bucket must never lock out correct credentials for an
        # active member or an applicant entitled to a restricted admission view.
        # Approval, partner membership checks and staff MFA remain independent.
        confirmed_access = bool(user and user.active and user.approved and
                                user.role in ("admin", "teacher", "learner", "parent", "partner"))
        pending_access = bool(user and app.extensions["ageb_pending_access"](user, "admission_portal"))
        eligible_access = confirmed_access or pending_access
        password_valid = bool(user and (allowed or eligible_access) and user.check_password(password))
        if not allowed and not (eligible_access and password_valid):
            flash("Too many sign-in attempts with incorrect or ineligible credentials. You can retry immediately with the correct credentials for an eligible account, or recover your password.", "warning")
            return render_template("login.html"),429
        if user and user.active and user.approved and password_valid:
            app.extensions["ageb_login_clear"](attempt_key,attempt_period)
            if app.extensions["ageb_mfa_begin_login"](user):
                return redirect(url_for("staff_mfa_login"))
            app.extensions["ageb_mfa_clear"]()
            login_user(user)
            flash("Welcome back, " + user.full_name + ".", "success")
            return redirect(url_for("dashboard"))
        if pending_access and password_valid:
            app.extensions["ageb_login_clear"](attempt_key,attempt_period)
            app.extensions["ageb_mfa_clear"]()
            login_user(user)
            flash("View your admission status and complete any requirements before accessing lessons.", "info")
            return redirect(url_for("admission_portal"))
        if user and (not user.approved or not user.active) and password_valid:
            flash("Your account is not yet approved or is disabled. Please contact AGEB administration.", "warning")
        else:
            flash("The email or password is incorrect.", "danger")
    return render_template("login.html")

@app.post("/logout")
@login_required
def logout():
    app.extensions["ageb_mfa_clear"]()
    logout_user()
    flash("You have signed out.", "info")
    return redirect(url_for("home"))

@app.route("/dashboard")
@roles_required("admin", "teacher", "learner", "parent", "partner")
def dashboard():
    if current_user.role == "partner":
        return redirect(url_for("partner_portal"))
    summaries=app.extensions["ageb_dashboard_tuition"]() if current_user.role in ("learner","parent") else []
    return render_template("dashboard.html",tuition_summaries=summaries,upcoming=app.extensions["ageb_upcoming_lessons"]())


@app.route("/classrooms", methods=["GET", "POST"])
@roles_required("admin", "teacher", "learner", "parent")
def classrooms():
    if request.method == "POST":
        if current_user.role not in {"admin", "teacher"}:
            abort(403)
        name = request.form.get("name", "").strip()
        level = request.form.get("level", "").strip()
        subject = request.form.get("subject", "").strip()
        description = request.form.get("description", "").strip()
        grade=request.form.get("academic_class","")
        allowed_levels = {"Primary", "O'Level", "A'Level", "Languages", "Adult education", "Computer short courses"}
        if not name or len(name)>100 or level not in allowed_levels or not subject or len(subject)>100 or len(description)>500 or (level in LEVEL_COURSE and not valid_class(LEVEL_COURSE[level],grade)):
            flash("Enter a classroom name, choose a valid level, its exact class for school education, and provide a subject.", "danger")
        else:
            room = Classroom(name=name, level=level, subject=subject,
                             description=description, created_by_id=current_user.id)
            db.session.add(room)
            db.session.flush()
            if level in LEVEL_COURSE: app.extensions["ageb_class_routing"]["tag_room"](room,grade)
            db.session.commit()
            flash("Virtual classroom created successfully.", "success")
            return redirect(url_for("classrooms"))
    query = Classroom.query
    if current_user.role == "teacher":
        query = query.filter_by(created_by_id=current_user.id)
    elif current_user.role == "learner":
        Enrollment = app.extensions["ageb_models"]["Enrollment"]
        query = query.join(Enrollment).filter(Enrollment.learner_id == current_user.id)
    elif current_user.role == "parent":
        return redirect(url_for("reports"))
    rooms = query.order_by(Classroom.level, Classroom.name, Classroom.subject).all()
    return render_template("classrooms.html", classrooms=rooms,
                           live_rooms=app.extensions["ageb_live_rooms"]([r.id for r in rooms]))


@app.route("/admin/users")
@roles_required("admin")
def admin_users():
    users = User.query.filter(User.role != "partner").order_by(User.approved.asc(), User.full_name.asc()).all()
    return render_template("admin_users.html", users=users)

@app.route("/admin/users/create", methods=["GET", "POST"])
@roles_required("admin")
def admin_create_user():
    allowed_roles = {"learner", "teacher", "parent", "admin"}
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        role = request.form.get("role", "")
        grade = request.form.get("academic_class", "")
        password = request.form.get("password", "")
        if not full_name or len(full_name)>120 or not email or "@" not in email or len(email)>255 or not password or len(password)>200 or role not in allowed_roles:
            flash("Complete all fields and choose a valid role.", "danger")
        elif len(password) < 10:
            flash("Use a password with at least 10 characters.", "danger")
        elif role=="learner" and grade not in CLASS_NAMES and grade!=NON_SCHOOL:
            flash("Select the learner's exact class or non-school programme.","danger")
        elif User.query.filter_by(email=email).first():
            flash("That email address is already registered.", "danger")
        else:
            photo = app.extensions["ageb_read_profile_photo"]()
            user = User(full_name=full_name, email=email, role=role, approved=True, active=True)
            user.set_password(password)
            db.session.add(user)
            db.session.flush()
            app.extensions["ageb_set_profile_photo"](user.id, photo)
            models = app.extensions["ageb_models"]
            if role=="learner":app.extensions["ageb_class_routing"]["confirmed"](user.id,grade)
            db.session.add(models["ResetRequired"](user_id=user.id))
            db.session.add(models["Audit"](actor_id=current_user.id, action=f"Created {role} account {user.id}"))
            app.extensions["ageb_email_admin_created"](user, request.form.get("admission_email")=="yes")
            db.session.commit()
            flash(f"Account created for {full_name}. The account is active.", "success")
            return redirect(url_for("admin_users"))
    return render_template("admin_create_user.html")

@app.route("/admin/users/<int:user_id>/approve", methods=["POST"])
@roles_required("admin")
def approve_user(user_id):
    user = User.query.filter_by(id=user_id).populate_existing().with_for_update().first_or_404()
    if user.role == "partner": abort(403, description="Manage partner accounts from School partnerships.")
    first_approval = not user.approved
    user.approved = True
    user.active = True
    if first_approval:
        if user.role=="learner":app.extensions["ageb_class_routing"]["confirm_registration"](user.id)
        app.extensions["ageb_email_admitted"](user)
    db.session.add(app.extensions["ageb_models"]["Audit"](actor_id=current_user.id,action=f"Approved or enabled account {user.id}"))
    db.session.commit()
    flash(f"{user.full_name}'s account has been approved.", "success")
    return redirect(url_for("admin_users"))

@app.route("/admin/users/<int:user_id>/disable", methods=["POST"])
@roles_required("admin")
def disable_user(user_id):
    user = User.query.filter_by(id=user_id).populate_existing().with_for_update().first_or_404()
    if user.role == "partner": abort(403, description="Manage partner accounts from School partnerships.")
    if user.id == current_user.id:
        flash("You cannot disable your own administrator account.", "danger")
    else:
        user.active = False
        db.session.add(app.extensions["ageb_models"]["Audit"](actor_id=current_user.id, action=f"Disabled account {user.id}"))
        db.session.commit()
        flash(f"{user.full_name}'s account has been disabled.", "warning")
    return redirect(url_for("admin_users"))

@app.route("/health")
def health():
    return {"status": "ok", "application": "AGEB ONLINE SCHOOLS"}

@app.cli.command("create-admin")
def create_admin():
    """Create the first administrator from the command line."""
    with app.app_context():
        db.create_all()
        if User.query.filter_by(role="admin").first():
            click.echo("An administrator account already exists. Use the admin dashboard to create more accounts.")
            return
        full_name = click.prompt("Administrator full name")
        email = click.prompt("Administrator email").strip().lower()
        password = getpass("Create a password (at least 10 characters): ")
        if len(password) < 10:
            raise click.ClickException("Password must contain at least 10 characters.")
        if User.query.filter_by(email=email).first():
            raise click.ClickException("That email is already in use.")
        user = User(full_name=full_name, email=email, role="admin", approved=True, active=True)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()
        click.echo("Administrator created. Keep the password private.")

from school_modules import install
install(app, db, User, Classroom, roles_required)
from expanded_modules import install_expanded
install_expanded(app,db,User,roles_required)
from gateway import install_gateway
install_gateway(app,db,User,roles_required,csrf)
from learner_management import install_learner_management
install_learner_management(app,db,User,Classroom,roles_required)
from live_classrooms import install_live_classrooms
install_live_classrooms(app, db, User, Classroom, roles_required)
from academic_planning import install_academic_planning
install_academic_planning(app, db, User, Classroom, roles_required)
from school_hub import install_school_hub
install_school_hub(app, db, User, Classroom, roles_required)
from multiple_choice import install_multiple_choice
install_multiple_choice(app, db, User, Classroom, roles_required)
from timed_exams import install_timed_exams
install_timed_exams(app, db, User, Classroom, roles_required, csrf)
from lesson_reminders import install_lesson_reminders, contact_email
install_lesson_reminders(app, db, User, Classroom, roles_required, csrf)
from school_operations import install_school_operations
install_school_operations(app, db, User, Classroom, roles_required)
from school_email import install_school_email
install_school_email(app, db, User, roles_required)
from payroll import install_payroll
install_payroll(app, db, User, roles_required)
from report_grades import install_report_grades
install_report_grades(app, db, roles_required)
from class_routing import install_class_routing
install_class_routing(app, db, User, Classroom, roles_required)
from admission_assistant import install_admission_assistant
install_admission_assistant(app, db, User, roles_required)
from stage18 import install_stage18
install_stage18(app, db, User, Classroom, roles_required)
from study_assistant import install_study_assistant
install_study_assistant(app, db, User, Classroom, roles_required)
from academic_progress import install_academic_progress
install_academic_progress(app, db, User, Classroom, roles_required)
from parent_portal import install_parent_portal
install_parent_portal(app, db, User, Classroom, roles_required)
from communication_centre import install_communication_centre
install_communication_centre(app, db, User, Classroom, roles_required)
from school_partnerships import install_school_partnerships
install_school_partnerships(app, db, User, roles_required)
from teacher_coordination import install_teacher_coordination
install_teacher_coordination(app, db, User, Classroom, roles_required)
from lesson_delivery import install_lesson_delivery
install_lesson_delivery(app, db, User, Classroom, roles_required)
from curriculum_planning import install_curriculum_planning
install_curriculum_planning(app, db, User, Classroom, roles_required)
from learner_support import install_learner_support
install_learner_support(app, db, User, Classroom, roles_required)
from quality_assurance import install_quality_assurance
install_quality_assurance(app, db, User, Classroom, roles_required)
from school_marketplace import install_school_marketplace
install_school_marketplace(app, db, User, Classroom, roles_required)
from financial_analytics import install_financial_analytics
install_financial_analytics(app, db, User, roles_required)
from recruitment import install_recruitment
install_recruitment(app, db, User, roles_required)
from staff_mfa import install_staff_mfa
install_staff_mfa(app, db, User, roles_required)
from multi_school_upgrade import install_multi_school
install_multi_school(app, db, User, roles_required)
from commercial_services import install_commercial
install_commercial(app, db, User, roles_required)
from institutional_tools import install_institutional_tools
install_institutional_tools(app, db, User, roles_required)
from stage24 import install_stage24
install_stage24(app, db, User, roles_required)
from profile_images import install_profile_images
install_profile_images(app, db, User, roles_required)
from operations_assistant import install_operations_assistant
install_operations_assistant(app, db, User, roles_required)

@app.get("/admin/recovery-guide")
@roles_required("admin")
def recovery_guide():
    return render_template("recovery_guide.html")

@app.get("/robots.txt")
def robots():
    return Response("User-agent: *\nAllow: /\nDisallow: /admin/\nDisallow: /dashboard\nDisallow: /classrooms\nDisallow: /assessment/\nDisallow: /reports\nDisallow: /timetable\nDisallow: /school-id\nDisallow: /library\nDisallow: /quiz\nDisallow: /timed-exams\nDisallow: /announcements\nDisallow: /parent-messages\nDisallow: /reminders\nDisallow: /jobs/\nDisallow: /account/email\nDisallow: /admission\nDisallow: /forgot-password\nDisallow: /reset-password\nDisallow: /certificates\nDisallow: /teachers/\nDisallow: /payroll\nDisallow: /learning-centre\nDisallow: /teaching/\nDisallow: /parent-overview\nDisallow: /notifications\nDisallow: /academic-questions\nDisallow: /partners\nDisallow: /quality-assurance\nDisallow: /marketplace\nDisallow: /recruitment\nSitemap: https://ageb-online-school.onrender.com/sitemap.xml\n", mimetype="text/plain")

@app.get("/sitemap.xml")
def sitemap():
    from xml.sax.saxutils import escape
    root = "https://ageb-online-school.onrender.com"
    paths = ["/", "/courses", "/trial", "/school-partnerships", "/schools"]
    try:
        paths.extend(url_for("partner_stage24_school_public", slug=slug) for slug in app.extensions["ageb_stage24_public_slugs"]())
    except SQLAlchemyError:
        db.session.rollback()
    xml = '<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
    xml += "".join("<url><loc>"+escape(root+path)+"</loc></url>" for path in paths) + "</urlset>"
    return Response(xml, mimetype="application/xml")

@app.after_request
def protect_response(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; img-src 'self' data:; script-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
    # Analytics only on public, signed-out pages. No inline-script exception.
    if response.status_code == 200 and request.endpoint in ("home", "courses") and not current_user.is_authenticated:
        response.headers["Content-Security-Policy"] = response.headers["Content-Security-Policy"].replace("script-src 'self'", "script-src 'self' https://www.googletagmanager.com").replace("img-src 'self' data:", "img-src 'self' data: https://*.google-analytics.com https://*.googletagmanager.com") + "; connect-src 'self' https://*.google-analytics.com https://*.analytics.google.com https://*.googletagmanager.com"
    if request.endpoint == "partner_apply" or (response.status_code == 200 and request.endpoint in ("home", "courses", "trial_lesson") and current_user.is_authenticated):
        response.headers["Cache-Control"] = "no-store"
    if request.endpoint in ("partner_stage24_school_public", "partner_stage24_directory") and response.status_code == 200 and request.method == "GET" and not current_user.is_authenticated:
        response.headers["Cache-Control"] = "no-store"
        return response
    if request.endpoint not in ("home","courses","trial_lesson","static","robots","sitemap","health","partner_apply"):
        response.headers["Cache-Control"] = "no-store"
        if request.endpoint in ("partner_profile_photo_image", "partner_school_logo_image"):
            response.headers["X-Robots-Tag"] = "noindex, noimageindex"
            response.headers["Cache-Control"] = "private, no-store"
        else:
            response.headers["X-Robots-Tag"] = "noindex"
    return response

def service_error_response(code):
    # Deliberately avoid Jinja context processors, current_user and database
    # queries. An authenticated user's error page must still work during an
    # outage, even if their connection failed while loading the session.
    if code == 503:
        heading = "Temporarily unavailable"
        message = ("The school database is temporarily unavailable. Please wait a moment "
                   "and try again. If you were submitting a payment or other record, "
                   "check its status before submitting again.")
    else:
        heading = "Something went wrong"
        message = "The school platform encountered an error. Please try again later."
    response = Response(
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        '<meta name="robots" content="noindex">'
        '<title>AGEB ONLINE SCHOOLS</title><link rel="stylesheet" href="/static/css/style.css">'
        '</head><body><main class="container"><h1>AGEB ONLINE SCHOOLS</h1>'
        f'<h2>{heading}</h2><p>{message}</p><p><a href="/">Return to school website</a></p>'
        '</main></body></html>',
        status=code, mimetype="text/html",
    )
    response.headers["Cache-Control"] = "no-store"
    response.headers["X-Robots-Tag"] = "noindex"
    if code == 503:
        response.headers["Retry-After"] = "30"
    return response


def rollback_failed_request():
    try:
        db.session.rollback()
    except SQLAlchemyError:
        # Discard a session that cannot be rolled back. Flask-SQLAlchemy's
        # teardown also removes the scoped session at the end of the request.
        try:
            db.session.remove()
        except SQLAlchemyError:
            app.logger.warning("Database session cleanup failed.")


@app.errorhandler(SQLAlchemyError)
def database_error_page(error):
    rollback_failed_request()
    unavailable = isinstance(error, OperationalError) or (
        isinstance(error, DBAPIError) and error.connection_invalidated
    )
    # Avoid emitting SQL statements, parameters, credentials or learner data.
    app.logger.error("Database request failed (%s).", type(error).__name__)
    return service_error_response(503 if unavailable else 500)


@app.errorhandler(400)
@app.errorhandler(403)
@app.errorhandler(404)
@app.errorhandler(409)
@app.errorhandler(413)
@app.errorhandler(500)
def error_page(error):
    code = getattr(error,"code",500)
    if code == 500:
        rollback_failed_request()
        return service_error_response(500)
    message = getattr(error,"description","") if code in (400,409) else {403:"You do not have access to this page.",404:"Page not found.",413:"The upload is too large.",500:"The school platform encountered an error. Please try again later."}.get(code,"Request could not be completed.")
    return render_template("error.html",code=code,message=message),code

with app.app_context():
    db.create_all()
    # Optional one-time bootstrap for hosting without shell access.
    email = os.environ.get("AGEB_ADMIN_EMAIL","").strip().lower()
    password = os.environ.get("AGEB_ADMIN_PASSWORD","")
    if email and password and not User.query.filter_by(role="admin").first():
        if len(password)<12 or len(password)>200 or "@" not in email or len(email)>255:
            raise RuntimeError("Set a valid initial administrator email and strong password.")
        user = User(full_name="ABANAITWE BRIGHTON AGEB",email=email,role="admin",approved=True,active=True)
        user.set_password(password)
        db.session.add(user)
        db.session.commit()

if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "0") == "1")

