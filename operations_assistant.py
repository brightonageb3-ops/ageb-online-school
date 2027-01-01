"""Bounded administration automation; no generative model or payment authority."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json

from flask import abort, flash, redirect, render_template, request, url_for, make_response
from flask_login import current_user
from sqlalchemy.exc import IntegrityError

from course_catalog import COURSES


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def school_fingerprint(school):
    # Bind staff clearance to the exact submitted details, not merely an ID.
    data = [school.id, school.name, school.district, school.contact_name,
            school.contact_email, school.interest]
    return sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


def install_operations_assistant(app, db, User, roles_required):
    m = app.extensions["ageb_models"]
    School, Audit, Programme, AdmissionCase = (m[k] for k in
        ("PartnerSchool", "Audit", "ProgrammeRequest", "AdmissionCase"))

    class OperationsSettings(db.Model):
        __tablename__ = "operations_assistant_settings"
        id = db.Column(db.Integer, primary_key=True)
        enabled = db.Column(db.Boolean, nullable=False, default=False)
        last_run = db.Column(db.DateTime)
        last_checked = db.Column(db.Integer, nullable=False, default=0)
        last_finalized = db.Column(db.Integer, nullable=False, default=0)
        last_alerts = db.Column(db.Integer, nullable=False, default=0)

    class PartnerClearance(db.Model):
        __tablename__ = "partner_admission_clearance"
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id", ondelete="CASCADE"), primary_key=True)
        reviewer_id = db.Column(db.Integer, db.ForeignKey("user.id"), nullable=False)
        snapshot = db.Column(db.String(64), nullable=False)
        reference = db.Column(db.String(120), nullable=False)
        state = db.Column(db.String(16), nullable=False, default="queued", index=True)
        authorized_at = db.Column(db.DateTime, nullable=False)
        expires = db.Column(db.DateTime, nullable=False)
        processed_at = db.Column(db.DateTime)
        outcome = db.Column(db.String(180), nullable=False, default="")
        school = db.relationship(School)

    m.update(OperationsSettings=OperationsSettings, PartnerClearance=PartnerClearance)

    def settings(lock=False):
        q = OperationsSettings.query.filter_by(id=1)
        return q.populate_existing().with_for_update().first() if lock else q.first()

    def school_lock(sid):
        return School.query.filter_by(id=sid).populate_existing().with_for_update().first()

    def clearance_lock(sid):
        return PartnerClearance.query.filter_by(school_id=sid).populate_existing().with_for_update().first()

    def invalidate(sid, reason="School status was changed by staff; review again."):
        # Caller holds the school row lock. Never silently reapprove a reopened
        # or suspended school using an earlier clearance.
        row = clearance_lock(sid)
        if row and row.state == "queued":
            row.state = "cancelled"
            row.outcome = reason
            row.processed_at = utc_now()

    def run(limit=10):
        policy = settings(lock=True)
        if not policy or not policy.enabled:
            db.session.rollback()
            return {"enabled": False, "checked": 0, "finalized": 0, "alerts": 0}
        ids = [sid for (sid,) in db.session.query(PartnerClearance.school_id)
            .filter_by(state="queued").order_by(PartnerClearance.authorized_at, PartnerClearance.school_id)
            .limit(max(1, min(int(limit), 20))).all()]
        finalized = alerts = checked = 0
        for sid in ids:
            school = school_lock(sid)
            row = clearance_lock(sid)
            if not row or row.state != "queued":
                continue
            checked += 1
            stamp = utc_now()
            reviewer = User.query.filter_by(id=row.reviewer_id).populate_existing().with_for_update().first()
            reason = None
            if not school or school.status != "pending":
                reason = "School is no longer pending. No status changed."
            elif row.expires <= stamp:
                reason = "Staff clearance expired. A new review is required."
            elif not reviewer or not reviewer.active or not reviewer.approved or reviewer.role != "admin":
                reason = "Authorizing administrator is no longer eligible."
            elif row.snapshot != school_fingerprint(school):
                reason = "Application details changed after review. Verify again."
            elif User.query.filter_by(email=school.contact_email).first():
                reason = "Contact email is already used by an account. Review coordinator access."
            elif m["PartnerMember"].query.filter_by(school_id=sid).first():
                reason = "School already has a member record. Review existing access."
            row.processed_at = stamp
            if reason:
                row.state = "review"
                row.outcome = reason
                alerts += 1
                continue
            # This executes a specific, previously recorded human authorization;
            # it is not a new AI decision, and does not create a coordinator or
            # authenticate the contact. Stage 26 activation remains mandatory.
            school.status = "approved"
            row.state = "completed"
            row.outcome = "Approved by assistant under recorded staff authorization. Portal activation required."
            db.session.add(Audit(actor_id=row.reviewer_id,
                action=f"Operations assistant executed recorded approval authorization for partner school {sid}"))
            finalized += 1
        policy.last_run = utc_now()
        policy.last_checked = checked
        policy.last_finalized = finalized
        policy.last_alerts = alerts
        db.session.commit()
        return {"enabled": True, "checked": checked, "finalized": finalized, "alerts": alerts}

    def private_response(template, **context):
        response = make_response(render_template(template, **context))
        response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.route("/admin/operations-assistant", methods=["GET", "POST"])
    @roles_required("admin")
    def operations_assistant():
        if request.method == "POST":
            action = request.form.get("action")
            if action == "save":
                enabled = request.form.get("enabled") == "yes"
                if enabled and request.form.get("confirm") != "yes":
                    abort(400, description="Confirm the bounded school approval policy.")
                policy = settings(lock=True)
                if not policy:
                    policy = OperationsSettings(id=1)
                    db.session.add(policy)
                policy.enabled = enabled
                db.session.add(Audit(actor_id=current_user.id, action=f"Operations assistant school queue {'enabled' if enabled else 'paused'}"))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
                    abort(409, description="Policy changed in a concurrent request; reload and retry.")
                flash("School approval queue policy saved.", "success")
            elif action == "run":
                result = run()
                flash(f"School queue checked {result['checked']}; finalized {result['finalized']}; needs review {result['alerts']}.", "info")
            else:
                abort(400)
            return redirect(url_for("operations_assistant"))
        policy = settings()
        admission = db.session.get(m["AdmissionSettings"], 1)
        pending = School.query.filter_by(status="pending").order_by(School.created, School.id).limit(50).all()
        school_ids = [school.id for school in pending]
        clearances = {row.school_id: row for row in PartnerClearance.query.filter(PartnerClearance.school_id.in_(school_ids)).all()}
        history = PartnerClearance.query.filter(PartnerClearance.state.in_(("completed", "review", "cancelled"))).order_by(PartnerClearance.processed_at.desc()).limit(25).all()
        counts = dict(learners=User.query.filter_by(role="learner",active=True,approved=False).count(),
                      schools=School.query.filter_by(status="pending").count(),
                      queued=PartnerClearance.query.filter_by(state="queued").count(),
                      completed=PartnerClearance.query.filter_by(state="completed").count(),
                      payments=m["PaymentClaim"].query.filter_by(status="Pending").count(),
                      email=m["SchoolEmailJob"].query.filter_by(state="Queued").count(),
                      support=m["Stage24SupportTicket"].query.filter_by(state="open").count())
        learner_list = User.query.filter_by(role="learner",active=True,approved=False).order_by(User.id).limit(30).all()
        import lesson_reminders as reminders
        return private_response("operations_assistant.html", policy=policy, admission=admission, pending=pending,
            clearances=clearances, history=history, counts=counts, learner_list=learner_list,
            scheduler_configured=bool(reminders.scheduler_token()), email_ready=app.extensions["ageb_pending_email"]["ready"]())

    @app.route("/admin/operations-assistant/schools/<int:sid>", methods=["GET", "POST"])
    @roles_required("admin")
    def operations_school(sid):
        school = school_lock(sid) if request.method == "POST" else db.session.get(School, sid)
        if not school:
            abort(404)
        if request.method == "POST":
            row = clearance_lock(sid)
            action = request.form.get("action")
            if action == "cancel":
                if not row or row.state != "queued": abort(400)
                invalidate(sid, "Cancelled by administrator before processing.")
                db.session.add(Audit(actor_id=current_user.id, action=f"Cancelled school approval authorization for {sid}"))
            elif action == "authorize":
                if school.status != "pending" or (row and row.state == "queued"):
                    abort(400, description="Only a pending school without an outstanding authorization can be queued.")
                if any(request.form.get(k) != "yes" for k in ("school_verified", "representative_verified", "arrangements_verified", "confirm")):
                    abort(400, description="Verify every requirement and explicitly authorize approval first.")
                # Optimistic token prevents clearance of details changed after the
                # form was displayed. No legal signatures or attachments here.
                snapshot = school_fingerprint(school)
                if request.form.get("snapshot") != snapshot:
                    abort(409, description="The application changed. Reload and review the current details.")
                if User.query.filter_by(email=school.contact_email).first() or m["PartnerMember"].query.filter_by(school_id=sid).first():
                    abort(400, description="Existing account or school membership requires staff review.")
                ref = request.form.get("reference", "").strip()
                if not ref or len(ref) > 120:
                    abort(400, description="Enter an internal verification reference of 1–120 characters.")
                if not row:
                    row = PartnerClearance(school_id=sid)
                    db.session.add(row)
                stamp = utc_now()
                row.reviewer_id = current_user.id
                row.snapshot = snapshot
                row.reference = ref
                row.state = "queued"
                row.authorized_at = stamp
                row.expires = stamp + timedelta(days=7)
                row.processed_at = None
                row.outcome = "Waiting for scheduled processing."
                db.session.add(Audit(actor_id=current_user.id, action=f"Verified school requirements and authorized scheduled approval of {sid}"))
            else:
                abort(400)
            db.session.commit()
            flash("School approval authorization saved." if action == "authorize" else "Authorization cancelled.", "success")
            return redirect(url_for("operations_school", sid=sid))
        row = db.session.get(PartnerClearance, sid)
        return private_response("operations_school.html", school=school, clearance=row, policy=settings(),
            snapshot=school_fingerprint(school))

    @app.get("/admin/operations-assistant/learners/<int:uid>")
    @roles_required("admin")
    def operations_learner(uid):
        user = User.query.filter_by(id=uid, role="learner").first_or_404()
        case = db.session.get(AdmissionCase, uid)
        programmes = Programme.query.filter_by(learner_id=uid).order_by(Programme.id).limit(20).all()
        policy = db.session.get(m["AdmissionSettings"], 1)
        status, money = app.extensions["ageb_admission_review"](case, policy.minimum if policy else 50) if case else ("Staff review — no admission case", None)
        return private_response("operations_learner.html", learner=user, case=case, programmes=programmes,
            status=status, money=money, policy=policy, course_names=COURSES,
            verified=app.extensions["ageb_admission_verified"](user))

    app.extensions.update(ageb_operations_run=run, ageb_operations_invalidate=invalidate)
