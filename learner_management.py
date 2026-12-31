"""Admin-only profile and tuition maintenance. No schema migration is required."""
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy import or_
from sqlalchemy.exc import IntegrityError


def payment_state(models, fee_id):
    Claim, Online = models["PaymentClaim"], models["OnlinePayment"]
    manual = Claim.query.filter_by(fee_id=fee_id)
    online = Online.query.filter_by(fee_id=fee_id)
    has_history = bool(manual.first() or online.first())
    unresolved = bool(manual.filter(Claim.status == "Pending").first() or
                      online.filter(Online.status.in_(("Initiating", "Pending", "Needs review"))).first())
    return has_history, unresolved


def validate_fee_change(models, fee, amount, paid):
    if not 0 <= paid <= amount <= 100000000:
        abort(400, description="Tuition cannot be less than confirmed paid, or exceed UGX 100,000,000.")
    history, unresolved = payment_state(models, fee.id)
    if history and paid != fee.paid:
        abort(400, description="This bill has payment records. Correct manual confirmations in Payment review; online payments must be reconciled with the provider.")
    if unresolved and amount != fee.amount:
        abort(400, description="Resolve outstanding payment references or online checkouts before changing this bill's tuition.")


def install_learner_management(app, db, User, Classroom, roles_required):
    models = app.extensions["ageb_models"]
    Fee, Audit = models["Fee"], models["Audit"]
    Claim, Online = models["PaymentClaim"], models["OnlinePayment"]

    def learner(uid, locked=False):
        q = User.query.filter_by(id=uid, role="learner")
        if locked:
            q = q.populate_existing().with_for_update()
        return q.first_or_404()

    def log(action):
        db.session.add(Audit(actor_id=current_user.id, action=action))

    def save():
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            abort(400, description="The record conflicts with another account or dependent record. Refresh and try again.")

    @app.route("/admin/learners/<int:uid>/edit", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_edit_learner(uid):
        user = learner(uid, request.method == "POST")
        if request.method == "POST":
            name = request.form.get("full_name", "").strip()
            email = request.form.get("email", "").strip().lower()
            if not name or len(name) > 120 or len(email) > 255 or email.count("@") != 1 or any(c.isspace() for c in email):
                abort(400, description="Enter a valid name and email address.")
            local, domain = email.split("@")
            if not local or not domain or "." not in domain or domain.startswith(".") or domain.endswith("."):
                abort(400, description="Enter a valid email address.")
            if User.query.filter(User.id != uid, User.email == email).first():
                abort(400, description="That email address belongs to another account.")
            changed = []
            if user.full_name != name:
                changed.append("name")
            if user.email != email:
                changed.append("email")
                if "SchoolEmailPreference" in models:
                    models["SchoolEmailPreference"].query.filter_by(user_id=uid).delete(synchronize_session=False)
                    models["SchoolEmailCode"].query.filter_by(user_id=uid).delete(synchronize_session=False)
                    models["SchoolEmailJob"].query.filter_by(user_id=uid,state="Queued").update({"state":"Skipped"},synchronize_session=False)
            if changed:
                user.full_name, user.email = name, email
                log(f"Edited learner {uid}: {', '.join(changed)}")
                save()
                flash("Learner details updated. The new email is now their login email.", "success")
            else:
                flash("No changes to save.", "info")
            return redirect(url_for("admin_edit_learner", uid=uid))
        bills = Fee.query.filter_by(learner_id=uid).order_by(Fee.term.desc()).all()
        return render_template("admin_learner_edit.html", learner=user, fees=bills, admin_bill_actions=True)

    @app.route("/admin/fees/<int:fid>/edit", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_edit_fee(fid):
        q = Fee.query.filter_by(id=fid)
        if request.method == "POST":
            q = q.populate_existing().with_for_update()
        bill = q.first_or_404()
        history, unresolved = payment_state(models, fid)
        if request.method == "POST":
            try:
                amount = int(request.form.get("amount", ""))
                # An absent paid input means preserve current value; never trust a stale read-only input.
                paid = int(request.form["paid"]) if "paid" in request.form else bill.paid
            except (ValueError, TypeError):
                abort(400, description="Enter valid whole-shilling amounts.")
            validate_fee_change(models, bill, amount, paid)
            reason = request.form.get("reason", "").strip()
            if (amount != bill.amount or paid != bill.paid) and not 3 <= len(reason) <= 100:
                abort(400, description="Provide a short reason (3–100 characters) for the correction.")
            if amount != bill.amount or paid != bill.paid:
                log(f"Fee {fid}, learner {bill.learner_id}: billed {bill.amount}->{amount}; received {bill.paid}->{paid}. Reason: {reason}")
                bill.amount, bill.paid = amount, paid
                save()
                flash("Tuition record updated; learner and parent payment progress recalculated.", "success")
            else:
                flash("No changes to save.", "info")
            return redirect(url_for("admin_edit_learner", uid=bill.learner_id))
        return render_template("admin_fee_edit.html", bill=bill, history=history, unresolved=unresolved)

    def removal_check(user, bills):
        ids = [b.id for b in bills]
        if any(b.paid != 0 for b in bills):
            return "This learner has recorded funds received. Keep the account disabled and retain the financial history."
        if Claim.query.filter(or_(Claim.fee_id.in_(ids), Claim.payer_id == user.id, Claim.reviewed_by == user.id)).first():
            return "This learner has manual payment history (including pending or rejected references). Keep the account disabled to preserve that history."
        if Online.query.filter(or_(Online.fee_id.in_(ids), Online.payer_id == user.id)).first():
            return "This learner has online transaction history. Keep the account disabled to preserve the payment and reconciliation records."
        if Classroom.query.filter_by(created_by_id=user.id).first():
            return "This account is linked to classrooms as their owner. Reassign ownership before deletion."
        if user.active:
            return "Disable this learner's account first, to stop new activity before removing records."
        return None

    @app.route("/admin/learners/<int:uid>/delete", methods=["GET", "POST"])
    @roles_required("admin")
    def admin_delete_learner(uid):
        user = learner(uid, request.method == "POST")
        q = Fee.query.filter_by(learner_id=uid).order_by(Fee.id)
        if request.method == "POST":
            q = q.populate_existing().with_for_update()
        bills = q.all()
        blocker = removal_check(user, bills)
        if request.method == "POST":
            if blocker:
                abort(400, description=blocker)
            if request.form.get("confirm", "").strip() != "DELETE":
                abort(400, description="Type DELETE to confirm permanent deletion.")
            # Remove dependencies before the user record. Role guard prevents staff deletion.
            if "AdmissionCase" in models:
                models["AdmissionCase"].query.filter_by(user_id=uid).delete(synchronize_session=False)
            if "QualityFeedback" in models:
                models["QualityFeedback"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            if "SupportPlan" in models:
                plans = models["SupportPlan"].query.filter_by(learner_id=uid)
                ids = [row.id for row in plans.all()]
                models["SupportReview"].query.filter(models["SupportReview"].plan_id.in_(ids)).delete(synchronize_session=False)
                plans.delete(synchronize_session=False)
            if "ScheduledLessonAttendance" in models:
                models["ScheduledLessonAttendance"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            if "LibrarySaved" in models:
                models["LibrarySaved"].query.filter_by(user_id=uid).delete(synchronize_session=False)
            for key, field in (("NotificationRead", "user_id"), ("AcademicQuestion", "learner_id")):
                if key in models:
                    models[key].query.filter_by(**{field: uid}).delete(synchronize_session=False)
            if "TimedAttempt" in models:
                models["TimedAttempt"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            for key, field in (("Submission", "learner_id"), ("Attendance", "learner_id"),
                               ("Enrollment", "learner_id"), ("ProgrammeRequest", "learner_id"),
                               ("ResetRequired", "user_id"), ("Audit", "actor_id")):
                models[key].query.filter_by(**{field: uid}).delete(synchronize_session=False)
            if "LiveAttendance" in models:
                models["LiveAttendance"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            if "LiveParticipation" in models:
                models["LiveParticipation"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            if "SchoolCard" in models:
                for key in ("SchoolCard","ReminderPreference","ReminderDelivery"):
                    models[key].query.filter_by(user_id=uid).delete(synchronize_session=False)
                conversations=models["ParentConversation"].query.filter_by(learner_id=uid)
                ids=[row.id for row in conversations.all()]
                models["ParentMessage"].query.filter(models["ParentMessage"].conversation_id.in_(ids)).delete(synchronize_session=False)
                conversations.delete(synchronize_session=False)
            if "CourseCertificate" in models:
                models["CourseCertificate"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            ParentLink = models["ParentLink"]
            ParentLink.query.filter(or_(ParentLink.learner_id == uid, ParentLink.parent_id == uid)).delete(synchronize_session=False)
            Fee.query.filter_by(learner_id=uid).delete(synchronize_session=False)
            if "SchoolEmailJob" in models:
                Job = models["SchoolEmailJob"]
                Job.query.filter(or_(Job.user_id==uid,Job.learner_id==uid)).delete(synchronize_session=False)
                for key in ("SchoolEmailPreference","SchoolEmailCode"):
                    models[key].query.filter_by(user_id=uid).delete(synchronize_session=False)
            if "LearnerClass" in models:
                models["LearnerClass"].query.filter_by(user_id=uid).delete(synchronize_session=False)
            if "Stage18ClassHistory" in models:
                models["Stage18ClassHistory"].query.filter_by(learner_id=uid).delete(synchronize_session=False)
            # Stage 24 tickets follow the existing explicit learner deletion.
            # Keep referral audit history without a link to a removed account.
            if "Stage24SupportTicket" in models:
                tickets = models["Stage24SupportTicket"].query.filter_by(owner_id=uid)
                ids = [row.id for row in tickets.all()]
                if ids:
                    models["Stage24SupportMessage"].query.filter(models["Stage24SupportMessage"].ticket_id.in_(ids)).delete(synchronize_session=False)
                tickets.delete(synchronize_session=False)
                models["Stage24SupportMessage"].query.filter_by(author_id=uid).update({"author_id":None},synchronize_session=False)
                leads = models["Stage24ReferralLead"].query.filter_by(learner_id=uid)
                leads.filter(models["Stage24ReferralLead"].state.in_(("pending","approved"))).update({"state":"rejected"},synchronize_session=False)
                leads.update({"learner_id":None},synchronize_session=False)
            if "ProfilePhoto" in models:
                models["ProfilePhoto"].query.filter_by(user_id=uid).delete(synchronize_session=False)
            db.session.delete(user)
            log(f"Permanently deleted non-financial learner record {uid} and dependent records")
            save()
            flash("Learner and dependent non-financial records permanently deleted.", "success")
            return redirect(url_for("admin_users"))
        return render_template("admin_learner_delete.html", learner=user, blocker=blocker)
