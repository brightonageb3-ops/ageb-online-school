"""Private payroll ledger: record agreed compensation and confirmed manual payments.
No statutory payroll calculation, bank transfer, or automatic cashbook posting.
"""
from datetime import date, datetime
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import local_today

BASIS={"monthly":"Monthly","hour":"Hourly (whole hours)","lesson":"Per lesson"}
METHODS={"bank":"Bank transfer","mtn":"MTN Mobile Money","airtel":"Airtel Money","cash":"Cash","other":"Other verified payment"}

def install_payroll(app,db,User,roles_required):
    models=app.extensions["ageb_models"]
    Audit=models["Audit"]
    class PayrollBill(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        teacher_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
        month=db.Column(db.Date,nullable=False,index=True)
        basis=db.Column(db.String(12),nullable=False)
        units=db.Column(db.Integer,nullable=False)
        rate=db.Column(db.Integer,nullable=False)
        extras=db.Column(db.Integer,nullable=False,default=0)
        deductions=db.Column(db.Integer,nullable=False,default=0)
        note=db.Column(db.String(220),nullable=False,default="")
        teacher=db.relationship(User,foreign_keys=[teacher_id])
        __table_args__=(db.UniqueConstraint("teacher_id","month",name="uq_payroll_teacher_month"),)
        @property
        def gross(self): return self.units*self.rate+self.extras
        @property
        def net(self): return self.gross-self.deductions

    class PayrollPayment(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        bill_id=db.Column(db.Integer,db.ForeignKey("payroll_bill.id"),nullable=False,index=True)
        payment_date=db.Column(db.Date,nullable=False)
        amount=db.Column(db.Integer,nullable=False)
        method=db.Column(db.String(12),nullable=False)
        reference=db.Column(db.String(100),nullable=False,unique=True)
        actor_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        recorded=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        voided=db.Column(db.Boolean,nullable=False,default=False)
        void_reason=db.Column(db.String(160))
        bill=db.relationship(PayrollBill)
    models.update(PayrollBill=PayrollBill,PayrollPayment=PayrollPayment)
    def log(action): db.session.add(Audit(actor_id=current_user.id,action=action))
    def digits(name,lo,hi):
        try: val=int(request.form.get(name,""))
        except (ValueError,TypeError): abort(400,description="Enter valid whole-number payroll amounts.")
        if not lo<=val<=hi:abort(400,description=f"Invalid {name.replace('_',' ')}.")
        return val
    def short(name,limit,required=False):
        value=request.form.get(name,"").strip()
        if len(value)>limit or (required and not value): abort(400,description=f"Enter a valid {name.replace('_',' ')}.")
        return value
    def month_input(value):
        try:
            day=date.fromisoformat(value+"-01")
            if not 2000<=day.year<=2099:raise ValueError()
            return day
        except (ValueError,TypeError):abort(400,description="Choose a valid payroll month.")
    def read_payroll():
        basis=request.form.get("basis")
        if basis not in BASIS:abort(400)
        units=1 if basis=="monthly" else digits("units",1,1000)
        rate=digits("rate",0,100000000)
        extras=digits("extras",0,100000000)
        deductions=digits("deductions",0,100000000)
        if units*rate+extras>100000000 or deductions>units*rate+extras:
            abort(400,description="Gross pay must be at most UGX 100,000,000 and deductions cannot exceed gross pay.")
        return dict(basis=basis,units=units,rate=rate,extras=extras,deductions=deductions,note=short("note",220))
    def paid_for(bill_id):
        return int(db.session.query(db.func.coalesce(db.func.sum(PayrollPayment.amount),0)).filter(PayrollPayment.bill_id==bill_id,PayrollPayment.voided.is_(False)).scalar())
    def bill_for(bid,locked=False):
        q=PayrollBill.query.filter_by(id=bid)
        if locked:q=q.populate_existing().with_for_update()
        bill=q.first_or_404()
        if current_user.role!="admin" and bill.teacher_id!=current_user.id:abort(403)
        return bill
    def save():
        try:db.session.commit()
        except IntegrityError:
            db.session.rollback()
            abort(400,description="A payroll record or payment reference already exists. Reload and review it.")
    @app.get("/payroll")
    @roles_required("admin","teacher")
    def payroll():
        month=month_input(request.args.get("month",local_today().strftime("%Y-%m")))
        q=PayrollBill.query.filter_by(month=month)
        if current_user.role=="teacher":q=q.filter_by(teacher_id=current_user.id)
        bills=q.join(User,User.id==PayrollBill.teacher_id).order_by(User.full_name).all()
        payments=dict(db.session.query(PayrollPayment.bill_id,db.func.sum(PayrollPayment.amount)).filter(
            PayrollPayment.bill_id.in_([b.id for b in bills]),PayrollPayment.voided.is_(False)).group_by(PayrollPayment.bill_id).all())
        totals=dict(gross=sum(b.gross for b in bills),net=sum(b.net for b in bills),paid=sum(int(v) for v in payments.values()))
        teachers=User.query.filter_by(role="teacher",approved=True,active=True).order_by(User.full_name).all() if current_user.role=="admin" else []
        return render_template("payroll.html",month=month.strftime("%Y-%m"),bills=bills,paid=payments,totals=totals,teachers=teachers,basis=BASIS)
    @app.post("/admin/payroll/create")
    @roles_required("admin")
    def payroll_create():
        uid=digits("teacher_id",1,2147483647)
        teacher=User.query.filter_by(id=uid,role="teacher",approved=True,active=True).first_or_404()
        month=month_input(request.form.get("month",""))
        bill=PayrollBill(teacher_id=teacher.id,month=month,**read_payroll())
        db.session.add(bill)
        log(f"Created payroll record for teacher {uid}, {month:%Y-%m}")
        save();flash("Payroll record saved. No money has been transferred.","success")
        return redirect(url_for("payroll_bill",bid=bill.id))
    @app.route("/payroll/<int:bid>",methods=["GET","POST"])
    @roles_required("admin","teacher")
    def payroll_bill(bid):
        bill=bill_for(bid,request.method=="POST")
        if request.method=="POST":
            if current_user.role!="admin":abort(403)
            if paid_for(bid)>0:abort(400,description="A confirmed payment exists. Correct payment records before editing this bill.")
            data=read_payroll()
            reason=short("reason",100,True)
            for key,value in data.items():setattr(bill,key,value)
            log(f"Edited payroll bill {bid}: {reason}")
            save();flash("Payroll record corrected.","success")
            return redirect(url_for("payroll_bill",bid=bid))
        rows=PayrollPayment.query.filter_by(bill_id=bid).order_by(PayrollPayment.payment_date.desc(),PayrollPayment.id.desc()).all()
        return render_template("payroll_bill.html",bill=bill,rows=rows,paid=paid_for(bid),basis=BASIS,methods=METHODS,today=local_today())
    @app.post("/admin/payroll/<int:bid>/payments")
    @roles_required("admin")
    def payroll_payment(bid):
        bill=bill_for(bid,True)
        amount=digits("amount",1,100000000)
        if amount>bill.net-paid_for(bid):abort(400,description="Payment exceeds the remaining net salary.")
        method=request.form.get("method")
        if method not in METHODS or request.form.get("confirm")!="yes":
            abort(400,description="Confirm that the payment was actually made and choose its method.")
        try:when=date.fromisoformat(request.form.get("day",""))
        except ValueError:abort(400,description="Enter the payment date.")
        if when>local_today() or when.year<2000:abort(400,description="Payment date cannot be in the future.")
        reference=short("reference",100,True)
        db.session.add(PayrollPayment(bill_id=bid,payment_date=when,amount=amount,method=method,reference=reference,actor_id=current_user.id))
        log(f"Confirmed payroll payment of UGX {amount} for bill {bid}")
        save();flash("Confirmed payment recorded. The website did not transfer funds.","success")
        return redirect(url_for("payroll_bill",bid=bid))
    @app.post("/admin/payroll/<int:bid>/payments/<int:pid>/void")
    @roles_required("admin")
    def payroll_void(bid,pid):
        bill_for(bid,True)
        row=PayrollPayment.query.filter_by(id=pid,bill_id=bid).with_for_update().first_or_404()
        if row.voided or request.form.get("confirm")!="VOID":abort(400,description="Type VOID to confirm a correction to an active payment record.")
        row.voided=True;row.void_reason=short("reason",160,True)
        log(f"Voided payroll payment record {pid} for bill {bid}")
        save();flash("Payment record voided. This does not reverse a bank or mobile money transfer.","success")
        return redirect(url_for("payroll_bill",bid=bid))
