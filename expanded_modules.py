"""Additive programme enrolment requests and optional verified manual payments."""
from datetime import datetime, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from course_catalog import CHOICES, COURSES, DEPARTMENTS, MONTHLY_TUITION
from class_routing import CLASS_GROUPS, valid_class
from tuition_progress import payment_percent, summarize
from parent_scope import selected_child

METHODS={"mtn":"MTN Mobile Money","airtel":"Airtel Money","bank":"Bank transfer"}

def install_expanded(app,db,User,roles_required):
    models=app.extensions["ageb_models"]
    Fee, ParentLink, Audit=models["Fee"],models["ParentLink"],models["Audit"]
    class ProgrammeRequest(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        learner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        course=db.Column(db.String(50),nullable=False)
        stage=db.Column(db.String(20),nullable=False,default="Not specified")
        status=db.Column(db.String(20),nullable=False,default="Requested")
        learner=db.relationship(User)
        __table_args__=(db.UniqueConstraint("learner_id","course"),)
    class PaymentMethod(db.Model):
        code=db.Column(db.String(20),primary_key=True)
        instructions=db.Column(db.String(500),nullable=False)
        enabled=db.Column(db.Boolean,nullable=False,default=False)
    class PaymentClaim(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        fee_id=db.Column(db.Integer,db.ForeignKey("fee.id"),nullable=False)
        payer_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        method=db.Column(db.String(20),nullable=False)
        reference=db.Column(db.String(100),nullable=False)
        amount=db.Column(db.Integer,nullable=False)
        status=db.Column(db.String(20),nullable=False,default="Pending")
        reviewed_by=db.Column(db.Integer,db.ForeignKey("user.id"))
        reviewed_at=db.Column(db.DateTime)
        created=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        fee=db.relationship(Fee)
        payer=db.relationship(User,foreign_keys=[payer_id])
        __table_args__=(db.UniqueConstraint("method","reference"),)
    models.update(ProgrammeRequest=ProgrammeRequest,PaymentMethod=PaymentMethod,PaymentClaim=PaymentClaim)
    @app.context_processor
    def course_context():
        return dict(course_choices=CHOICES,course_names=COURSES,departments=DEPARTMENTS,monthly_tuition=MONTHLY_TUITION,payment_method_names=METHODS,payment_percent=payment_percent,summarize_tuition=summarize)
    @app.get("/courses")
    def courses():
        return render_template("courses.html")
    def audit(action): db.session.add(Audit(actor_id=current_user.id,action=action))
    @app.route("/my-courses",methods=["GET","POST"])
    @roles_required("learner")
    def my_courses():
        if request.method=="POST":
            code=request.form.get("course","")
            stage=request.form.get("stage","Not specified")
            grade=request.form.get("academic_class","")
            if code not in COURSES or (code in CLASS_GROUPS and not valid_class(code,grade)) or (code not in CLASS_GROUPS and stage not in ("Not specified","Beginner","Intermediate","Advanced")): abort(400,description="Choose a valid programme and exact school class.")
            if code in CLASS_GROUPS:stage=grade
            row=ProgrammeRequest.query.filter_by(learner_id=current_user.id,course=code).first()
            if not row: db.session.add(ProgrammeRequest(learner_id=current_user.id,course=code,stage=stage))
            elif row.status=="Declined": row.status="Requested";row.stage=stage
            else: flash("This programme is already on your request list. Use My class to request a class change.","info");return redirect(url_for("my_courses"))
            if code in CLASS_GROUPS:
                app.extensions["ageb_class_routing"]["requested"](current_user.id,grade)
            db.session.commit()
            flash("Programme request saved. The school will arrange enrolment and tuition.","success")
            return redirect(url_for("my_courses"))
        return render_template("my_courses.html",requests=ProgrammeRequest.query.filter_by(learner_id=current_user.id).all())
    @app.get("/admin/programmes")
    @roles_required("admin")
    def programme_requests():
        return render_template("programme_requests.html",requests=ProgrammeRequest.query.order_by(ProgrammeRequest.id.desc()).all())
    @app.post("/admin/programmes/<int:rid>")
    @roles_required("admin")
    def programme_decision(rid):
        row=db.get_or_404(ProgrammeRequest,rid)
        status=request.form.get("status")
        if status not in ("Requested","Accepted","Declined"): abort(400)
        row.status=status;audit(f"Programme request {rid} set to {status}")
        db.session.commit()
        flash("Programme request updated. Enrol the learner in the correct classroom separately.","success")
        return redirect(url_for("programme_requests"))
    def permitted_fee(fee):
        if current_user.role=="admin": return True
        if current_user.role=="learner": return fee.learner_id==current_user.id and app.extensions["ageb_admission_bill_allowed"](current_user,fee)
        if current_user.role=="parent": return fee.learner.role=="learner" and fee.learner.active and fee.learner.approved and db.session.get(ParentLink,(current_user.id,fee.learner_id)) is not None
        return False
    def allowed_learners():
        if current_user.role=="learner": return [current_user]
        if current_user.role!="parent": return []
        ids=[l.learner_id for l in ParentLink.query.filter_by(parent_id=current_user.id).all()]
        return User.query.filter(User.id.in_(ids), User.role=="learner",User.active.is_(True),User.approved.is_(True)).order_by(User.full_name).all()
    def allowed_fees():
        return [fee for fee in Fee.query.filter(Fee.learner_id.in_([l.id for l in allowed_learners()])).order_by(Fee.id.desc()).all() if permitted_fee(fee)]
    def dashboard_tuition():
        return summarize(allowed_learners(),allowed_fees())
    app.extensions["ageb_dashboard_tuition"]=dashboard_tuition
    @app.route("/tuition/payments",methods=["GET","POST"])
    @roles_required("learner","parent")
    def tuition_payments():
        children, child = selected_child(User, ParentLink)
        methods=PaymentMethod.query.filter_by(enabled=True).all()
        if request.method=="POST":
            try: fee_id=int(request.form.get("fee_id",""));amount=int(request.form.get("amount",""))
            except ValueError: abort(400,description="Enter a valid bill and payment amount.")
            fee=Fee.query.filter_by(id=fee_id).with_for_update().first_or_404()
            if not permitted_fee(fee) or (child and fee.learner_id != child.id): abort(403)
            OnlinePayment=models.get("OnlinePayment")
            if OnlinePayment and OnlinePayment.query.filter_by(fee_id=fee.id).filter(OnlinePayment.status.in_(["Initiating","Pending","Needs review"])).first(): abort(400,description="An unresolved online checkout exists for this bill.")
            method=request.form.get("method","")
            if not any(m.code==method for m in methods): abort(400,description="Select an enabled payment method.")
            ref=request.form.get("reference","").strip().upper()
            if not ref or len(ref)>100 or not 0<amount<=fee.amount-fee.paid: abort(400,description="Enter the reference and a positive amount not exceeding the outstanding balance.")
            if PaymentClaim.query.filter_by(method=method,reference=ref).first():
                abort(400,description="That payment reference has already been submitted. Contact administration.")
            db.session.add(PaymentClaim(fee_id=fee_id,payer_id=current_user.id,method=method,reference=ref,amount=amount))
            try: db.session.commit()
            except IntegrityError: db.session.rollback();abort(400,description="Reference already submitted.")
            flash("Reference submitted. No payment has been verified yet.","success")
            return redirect(url_for("tuition_payments", child=child.id if child else None))
        bills=allowed_fees()
        if child:
            bills=[b for b in bills if b.learner_id == child.id]
        claims=PaymentClaim.query.filter(PaymentClaim.fee_id.in_([f.id for f in bills])).order_by(PaymentClaim.id.desc()).all()
        OnlinePayment=models.get("OnlinePayment")
        payments=OnlinePayment.query.filter(OnlinePayment.fee_id.in_([f.id for f in bills])).order_by(OnlinePayment.id.desc()).all() if OnlinePayment else []
        from gateway import enabled as gateway_enabled, mode as gateway_mode
        selected=request.args.get("method","")
        if selected not in ("","manual","automatic"): abort(400,description="Choose manual or automatic payment.")
        outstanding=any(f.amount>f.paid for f in bills)
        return render_template("payments.html",bills=bills,claims=claims,methods=methods,payments=payments,
                               summaries=summarize([child] if child else allowed_learners(),bills),selected=selected,
                               children=children,child=child,
                               has_outstanding=outstanding,auto_available=gateway_enabled() and (current_user.approved or gateway_mode()=="live"))
    @app.route("/admin/payment-methods",methods=["GET","POST"])
    @roles_required("admin")
    def payment_methods():
        if request.method=="POST":
            code=request.form.get("code","")
            instructions=request.form.get("instructions","").strip()
            enabled=request.form.get("enabled")=="yes"
            if code not in METHODS or len(instructions)>500 or (enabled and not instructions): abort(400)
            row=db.session.get(PaymentMethod,code)
            if not row: row=PaymentMethod(code=code);db.session.add(row)
            row.instructions=instructions;row.enabled=enabled
            audit(f"Updated manual payment method {code}");db.session.commit()
            flash("Payment method saved.","success")
            return redirect(url_for("payment_methods"))
        return render_template("payment_methods.html",methods={m.code:m for m in PaymentMethod.query.all()})
    @app.get("/admin/payments")
    @roles_required("admin")
    def review_payments():
        return render_template("review_payments.html",claims=PaymentClaim.query.order_by(PaymentClaim.id.desc()).all())
    @app.post("/admin/payments/<int:cid>")
    @roles_required("admin")
    def payment_decision(cid):
        decision=request.form.get("decision","")
        if decision not in ("Verified","Rejected"): abort(400)
        claim=PaymentClaim.query.filter_by(id=cid).with_for_update().first_or_404()
        if claim.status!="Pending": abort(400,description="This reference has already been reviewed.")
        if decision=="Verified":
            if request.form.get("externally_verified")!="yes": abort(400,description="Verify the payment in the actual merchant or bank account first.")
            # Conditional DB update prevents stale/concurrent approval from exceeding balance.
            changed=Fee.query.filter(Fee.id==claim.fee_id,Fee.paid+claim.amount<=Fee.amount).update({Fee.paid:Fee.paid+claim.amount},synchronize_session=False)
            if changed!=1: db.session.rollback();abort(400,description="Payment exceeds remaining balance. Reconcile with the payer first.")
        updated=PaymentClaim.query.filter_by(id=cid,status="Pending").update(dict(status=decision,reviewed_by=current_user.id,reviewed_at=datetime.now(timezone.utc).replace(tzinfo=None)),synchronize_session=False)
        if updated!=1: db.session.rollback();abort(400,description="This payment has already been reviewed.")
        audit(f"Manual payment claim {cid} {decision.lower()}");db.session.commit()
        flash("Payment review saved.","success")
        return redirect(url_for("review_payments"))
    @app.route("/admin/payments/<int:cid>/undo", methods=["GET", "POST"])
    @roles_required("admin")
    def undo_payment_confirmation(cid):
        query=PaymentClaim.query.filter_by(id=cid)
        if request.method=="POST":
            query=query.populate_existing().with_for_update()
        claim=query.first_or_404()
        if claim.status!="Verified":
            abort(400,description="Only a currently verified manual payment can be undone.")
        if request.method=="POST":
            reason=request.form.get("reason","").strip()
            if not 3<=len(reason)<=100 or request.form.get("confirm")!="UNDO":
                abort(400,description="Provide a correction reason and type UNDO.")
            # Reverse the school ledger credit exactly once. This is not a refund.
            changed=Fee.query.filter(Fee.id==claim.fee_id,Fee.paid>=claim.amount).update(
                {Fee.paid:Fee.paid-claim.amount},synchronize_session=False)
            if changed!=1:
                db.session.rollback()
                abort(400,description="The recorded balance is inconsistent. Reconcile this bill before correcting it.")
            old_reviewer=claim.reviewed_by
            old_time=claim.reviewed_at.isoformat() if claim.reviewed_at else "unknown"
            updated=PaymentClaim.query.filter_by(id=cid,status="Verified").update(
                dict(status="Pending",reviewed_by=None,reviewed_at=None),synchronize_session=False)
            if updated!=1:
                db.session.rollback()
                abort(400,description="The payment has already changed. Refresh the review page.")
            audit(f"Undid manual confirmation {cid}, UGX {claim.amount}; previous reviewer {old_reviewer} at {old_time}. Reason: {reason}")
            db.session.commit()
            flash("Confirmation undone. Payment returned to Pending; balance corrected and receipt no longer valid on the website.","success")
            return redirect(url_for("review_payments"))
        return render_template("undo_payment.html",claim=claim)
    @app.get("/tuition/receipt/<int:cid>")
    @roles_required("admin","learner","parent")
    def payment_receipt(cid):
        claim=db.get_or_404(PaymentClaim,cid)
        if not permitted_fee(claim.fee): abort(403)
        if claim.status!="Verified": abort(404)
        return render_template("receipt.html",claim=claim)
