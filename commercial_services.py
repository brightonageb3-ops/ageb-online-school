"""Commercial school services: editable prices, explicit school orders and settled invoices.

No payment provider, scheduled charging, transfers, or automatic change to legacy access.
"""
from datetime import date, datetime, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

CATALOG = {
    "starter": ("Starter subscription", 50000, "school/month", 75),
    "professional": ("Professional subscription", 100000, "school/month", 150),
    "premium": ("Premium subscription", 200000, "school/month", 300),
    "exam": ("Examination package", 2000, "learner/session", 0),
    "revision": ("Premium revision package", 5000, "learner/package", 0),
    "branding": ("School portal branding setup", 50000, "school/setup", 0),
    "tutoring": ("Specialist teaching coordination", 10000, "session", 0),
    "billing": ("Billing administration", 20000, "school/month", 0),
    "referral": ("School referral reward", 20000, "eligible school", 0),
}
def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def install_commercial(app, db, User, roles_required):
    m=app.extensions["ageb_models"]
    School, Member, Invoice, Receipt, Audit=(m[k] for k in ("PartnerSchool","PartnerMember","SchoolInvoice","SchoolReceipt","Audit"))

    class CommercialPrice(db.Model):
        __tablename__="commercial_price"
        code=db.Column(db.String(24),primary_key=True)
        amount=db.Column(db.Integer,nullable=False)
        limit=db.Column(db.Integer,nullable=False,default=0)
        updated=db.Column(db.DateTime,nullable=False,default=now)
        __table_args__=(db.CheckConstraint("amount >= 0 AND amount <= 100000000"),db.CheckConstraint('"limit" >= 0 AND "limit" <= 300'))

    class CommercialOrder(db.Model):
        __tablename__="commercial_order"
        id=db.Column(db.Integer,primary_key=True)
        school_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),nullable=False,index=True)
        code=db.Column(db.String(24),nullable=False)
        quantity=db.Column(db.Integer,nullable=False)
        unit_price=db.Column(db.Integer,nullable=False)
        account_limit=db.Column(db.Integer,nullable=False,default=0)
        period=db.Column(db.String(64),nullable=False)
        status=db.Column(db.String(16),nullable=False,default="requested",index=True)
        invoice_id=db.Column(db.Integer,db.ForeignKey("partner_school_invoice.id"),unique=True)
        created=db.Column(db.DateTime,nullable=False,default=now)
        __table_args__=(db.UniqueConstraint("school_id","code","period"),db.CheckConstraint("quantity > 0 AND unit_price >= 0"))

    class CommercialPlan(db.Model):
        __tablename__="commercial_plan"
        school_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),primary_key=True)
        order_id=db.Column(db.Integer,db.ForeignKey("commercial_order.id"),unique=True,nullable=False)
        account_limit=db.Column(db.Integer,nullable=False)
        # Quotas are deliberate capacity allocations, not automated suspensions at expiry.
        __table_args__=(db.CheckConstraint("account_limit BETWEEN 1 AND 300"),)

    class CommercialReferral(db.Model):
        __tablename__="commercial_referral"
        school_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),primary_key=True)
        referrer_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),nullable=False,index=True)
        order_id=db.Column(db.Integer,db.ForeignKey("commercial_order.id"),unique=True,nullable=False)
        reward=db.Column(db.Integer,nullable=False)
        created=db.Column(db.DateTime,nullable=False,default=now)
        __table_args__=(db.CheckConstraint("school_id <> referrer_id"),db.CheckConstraint("reward >= 0"))

    m.update(CommercialPrice=CommercialPrice,CommercialOrder=CommercialOrder,CommercialPlan=CommercialPlan,CommercialReferral=CommercialReferral)
    def audit(action):
        db.session.add(Audit(actor_id=current_user.id,action=action))
    def catalog():
        overrides={p.code:p for p in CommercialPrice.query.all()}
        return {key:dict(label=v[0],amount=overrides[key].amount if key in overrides else v[1],unit=v[2],limit=overrides[key].limit if key in overrides else v[3]) for key,v in CATALOG.items()}
    def confirm():
        if request.form.get("confirm")!="yes":abort(400,description="Confirm this change.")
    def integer(key,minimum,maximum):
        raw=request.form.get(key,"")
        if len(raw)>10 or not raw.isascii() or not raw.isdigit() or not minimum<=int(raw)<=maximum:abort(400,description="Enter a valid amount or quantity.")
        return int(raw)
    def school(sid,lock=False):
        if current_user.role!="admin":
            member=db.session.get(Member,current_user.id)
            if not member or not member.active or member.role!="coordinator" or member.school_id!=sid:abort(403)
        q=School.query.filter_by(id=sid)
        if lock:q=q.populate_existing().with_for_update()
        row=q.first_or_404()
        if row.status!="approved":abort(403)
        return row
    def payment_total(order):
        if not order.invoice_id:return 0
        invoice=db.session.get(Invoice,order.invoice_id,populate_existing=True)
        if not invoice or invoice.voided or invoice.school_id!=order.school_id:return 0
        return db.session.query(db.func.coalesce(db.func.sum(Receipt.amount),0)).filter_by(invoice_id=invoice.id,voided=False).scalar()
    def quota(sid):
        plan=db.session.get(CommercialPlan,sid,populate_existing=True)
        return plan.account_limit if plan else 300
    app.extensions["ageb_commercial_account_limit"]=quota

    @app.context_processor
    def public_commercial_catalog():
        # No new database query on general landing, login or learner pages.
        if request.endpoint!="partner_apply":return {}
        try:return {"commercial_public_prices":catalog()}
        except SQLAlchemyError:
            db.session.rollback()
            return {"commercial_public_prices":{}}

    @app.get("/admin/commercial-services")
    @roles_required("admin")
    def commercial_admin():
        schools=School.query.filter_by(status="approved").order_by(School.name).limit(300).all()
        referrals=CommercialReferral.query.order_by(CommercialReferral.created.desc()).limit(100).all()
        return render_template("commercial_services.html",prices=catalog(),schools=schools,referrals=referrals,school=None)

    @app.post("/admin/commercial-services/prices/<code>")
    @roles_required("admin")
    def commercial_price(code):
        confirm()
        if code not in CATALOG:abort(404)
        amount=integer("amount",0 if code=="referral" else 1,100000000)
        limit=integer("limit",1,300) if CATALOG[code][3] else 0
        row=db.session.get(CommercialPrice,code)
        if not row:
            row=CommercialPrice(code=code);db.session.add(row)
        row.amount=amount;row.limit=limit;row.updated=now()
        audit(f"Updated commercial catalog {code} price {amount} account limit {limit}")
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(409)
        flash("Price updated for future requests. Existing invoices and offers are unchanged.","success")
        return redirect(url_for("commercial_admin"))

    @app.get("/partners/schools/<int:sid>/commercial")
    @roles_required("admin","partner")
    def partner_commercial(sid):
        row=school(sid)
        orders=CommercialOrder.query.filter_by(school_id=sid).order_by(CommercialOrder.id.desc()).limit(100).all()
        ids=[r.invoice_id for r in orders if r.invoice_id]
        totals=dict(db.session.query(Receipt.invoice_id,db.func.sum(Receipt.amount)).join(Invoice,Receipt.invoice_id==Invoice.id).filter(Receipt.invoice_id.in_(ids),Receipt.voided.is_(False),Invoice.voided.is_(False)).group_by(Receipt.invoice_id).all())
        return render_template("commercial_services.html",school=row,prices=catalog(),orders=orders,totals=totals,plan=db.session.get(CommercialPlan,sid),usage=Member.query.filter_by(school_id=sid).count())

    @app.post("/partners/schools/<int:sid>/commercial/request")
    @roles_required("admin","partner")
    def partner_commercial_request(sid):
        school(sid,True);confirm()
        quote=request.form.get("code","").split(":")
        if len(quote)!=3 or quote[0] not in CATALOG or quote[0]=="referral":abort(400)
        code=quote[0]
        v=catalog()[code]
        if quote[1:]!=[str(v["amount"]),str(v["limit"])]:abort(409,description="The price or capacity changed. Reload to review the new offer.")
        qty=integer("quantity",1,300)
        if v["limit"] or code in ("branding","billing"):
            if qty!=1:abort(400,description="This service is priced per school.")
        period=request.form.get("period","").strip()
        if not period or len(period)>64 or qty*v["amount"]>1000000000:abort(400)
        db.session.add(CommercialOrder(school_id=sid,code=code,quantity=qty,unit_price=v["amount"],account_limit=v["limit"],period=period))
        audit(f"Requested commercial service {code} school {sid}")
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(409,description="A request already exists for this service and period.")
        return redirect(url_for("partner_commercial",sid=sid))

    @app.post("/partners/schools/<int:sid>/commercial/<int:oid>/review")
    @roles_required("admin")
    def partner_commercial_review(sid,oid):
        school(sid,True);confirm()
        order=CommercialOrder.query.filter_by(school_id=sid,id=oid).with_for_update().first_or_404()
        action=request.form.get("action")
        if action=="invoice" and order.status=="requested":
            try:
                due=date.fromisoformat(request.form.get("due",""))
                if not 2020<=due.year<=2099:raise ValueError()
            except ValueError:abort(400)
            inv=Invoice(school_id=sid,period=order.period,description=f"Commercial {CATALOG[order.code][0]} (order {oid})",amount=order.unit_price*order.quantity,due=due)
            db.session.add(inv);db.session.flush()
            order.invoice_id=inv.id;order.status="invoiced"
        elif action=="reject" and order.status=="requested":order.status="rejected"
        elif action=="fulfil" and order.status=="invoiced":
            # Existing receipt controls own payment verification. No provider or automatic charge.
            Invoice.query.filter_by(id=order.invoice_id,school_id=sid).with_for_update().first_or_404()
            if payment_total(order)!=order.unit_price*order.quantity:abort(409,description="Full verified payment is required.")
            if order.account_limit:
                if Member.query.filter_by(school_id=sid).count()>order.account_limit:abort(409,description="Select a plan that accommodates existing accounts.")
                plan=db.session.get(CommercialPlan,sid)
                if not plan:plan=CommercialPlan(school_id=sid);db.session.add(plan)
                plan.order_id=oid;plan.account_limit=order.account_limit
            order.status="fulfilled"
        else:abort(400)
        audit(f"Commercial order {oid} school {sid}: {action}")
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(409)
        return redirect(url_for("partner_commercial",sid=sid))

    @app.post("/admin/commercial-services/referral")
    @roles_required("admin")
    def commercial_referral():
        confirm()
        sid=integer("school_id",1,2147483647);ref=integer("referrer_id",1,2147483647)
        if sid==ref:abort(400)
        # Lock both in stable order.
        for key in sorted((sid,ref)):school(key,True)
        if app.extensions.get("ageb_stage24_school_reward", lambda sid:False)(sid):
            abort(409,description="A referral reward was already approved for this school.")
        oid=integer("order_id",1,2147483647)
        order=CommercialOrder.query.filter_by(id=oid,school_id=sid,status="fulfilled").first_or_404()
        if not order.account_limit or not order.invoice_id:abort(400)
        Invoice.query.filter_by(id=order.invoice_id,school_id=sid).with_for_update().first_or_404()
        if payment_total(order)!=order.quantity*order.unit_price:abort(409)
        # Record an approved referral reward for manual reconciliation only.
        reward=catalog()["referral"]["amount"]
        db.session.add(CommercialReferral(school_id=sid,referrer_id=ref,order_id=oid,reward=reward))
        audit(f"Recorded referral reward school {ref}, referred {sid}, order {oid}, UGX {reward}")
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(409,description="Referral already recorded.")
        return redirect(url_for("commercial_admin"))
