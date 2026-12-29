"""Controlled multi-school reporting, billing and access policy (additive schema)."""
from datetime import date, datetime, timezone
import json
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from class_routing import CLASS_NAMES

def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def install_multi_school(app, db, User, roles_required):
    m = app.extensions['ageb_models']
    School, Member, Audit = (m[k] for k in ('PartnerSchool','PartnerMember','Audit'))

    class SchoolPolicy(db.Model):
        __tablename__ = 'partner_school_policy'
        school_id = db.Column(db.Integer, db.ForeignKey('partner_school.id'), primary_key=True)
        motto = db.Column(db.String(160), nullable=False, default='')
        require_mfa = db.Column(db.Boolean, nullable=False, default=False)

    class SchoolReport(db.Model):
        __tablename__ = 'partner_school_report'
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey('partner_school.id'), nullable=False, index=True)
        learner_id = db.Column(db.Integer, db.ForeignKey('partner_member.user_id'), nullable=False, index=True)
        school_name = db.Column(db.String(150), nullable=False)
        motto = db.Column(db.String(160), nullable=False, default='')
        learner_name = db.Column(db.String(150), nullable=False)
        grade = db.Column(db.String(12), nullable=False)
        period = db.Column(db.String(64), nullable=False)
        marks = db.Column(db.Text, nullable=False)
        comment = db.Column(db.String(500), nullable=False)
        certificate = db.Column(db.Boolean, nullable=False, default=False)
        status = db.Column(db.String(12), nullable=False, default='pending', index=True)
        created_at = db.Column(db.DateTime, nullable=False, default=now)
        reviewed_by = db.Column(db.Integer, db.ForeignKey('user.id'))
        reviewed_at = db.Column(db.DateTime)

    class SchoolInvoice(db.Model):
        __tablename__ = 'partner_school_invoice'
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey('partner_school.id'), nullable=False, index=True)
        period = db.Column(db.String(64), nullable=False)
        description = db.Column(db.String(200), nullable=False)
        amount = db.Column(db.Integer, nullable=False)
        due = db.Column(db.Date, nullable=False)
        created_at = db.Column(db.DateTime, nullable=False, default=now)
        voided = db.Column(db.Boolean, nullable=False, default=False)
        __table_args__ = (db.CheckConstraint('amount > 0'), db.UniqueConstraint('school_id','period','description'),)

    class SchoolReceipt(db.Model):
        __tablename__ = 'partner_school_receipt'
        id = db.Column(db.Integer, primary_key=True)
        invoice_id = db.Column(db.Integer, db.ForeignKey('partner_school_invoice.id'), nullable=False, index=True)
        amount = db.Column(db.Integer, nullable=False)
        reference = db.Column(db.String(100), nullable=False, unique=True)
        verified_at = db.Column(db.DateTime, nullable=False, default=now)
        verified_by = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
        voided = db.Column(db.Boolean, nullable=False, default=False)
        __table_args__ = (db.CheckConstraint('amount > 0'),)

    m.update(SchoolPolicy=SchoolPolicy, SchoolReport=SchoolReport, SchoolInvoice=SchoolInvoice, SchoolReceipt=SchoolReceipt)
    def audit(message):
        db.session.add(Audit(actor_id=current_user.id, action=message))

    def confirm():
        if request.form.get('confirm') != 'yes':
            abort(400, description='Confirm the requested change.')

    def field(name, size, optional=False):
        value = request.form.get(name, '').strip()
        if len(value)>size or (not value and not optional):
            abort(400, description='Check all required fields.')
        return value

    def integer(name, lower, upper):
        raw=request.form.get(name,'')
        if len(raw)>12 or not raw.isascii() or not raw.isdigit():
            abort(400, description='Enter a valid whole number.')
        value=int(raw)
        if not lower<=value<=upper:
            abort(400, description='Amount or mark is outside the permitted range.')
        return value

    def member():
        if current_user.role!='partner': abort(403)
        row=db.session.get(Member,current_user.id,populate_existing=True)
        if not row or not row.active or row.school.status!='approved' or not current_user.active or not current_user.approved:
            abort(403)
        return row

    def school_for(sid, allowed=('coordinator',), lock=False):
        if current_user.role != 'admin':
            row=member()
            if row.school_id!=sid or row.role not in allowed:
                abort(403)
        school=(School.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()
                if lock else db.get_or_404(School,sid))
        if current_user.role!='admin' and (school.status!='approved' or member().school_id!=sid):
            abort(403)
        return school

    def mfa_ready(uid):
        return db.session.get(m['StaffMFA'],uid) is not None

    @app.before_request
    def enforce_school_policy():
        # Existing schools are not locked out by installation. The administrator
        # may enable strict coordinator write protection after enrolment.
        if (not current_user.is_authenticated or current_user.role!='partner'
            or request.method not in ('POST','PUT','PATCH','DELETE')
            or not (request.endpoint or '').startswith('partner_')):
            return
        row=member()
        policy=db.session.get(SchoolPolicy,row.school_id)
        if row.role=='coordinator' and policy and policy.require_mfa and not mfa_ready(row.user_id):
            abort(403, description='Enable two-factor authentication in Account before managing this school.')

    @app.context_processor
    def multi_school_navigation():
        def own_school():
            if current_user.is_authenticated and current_user.role=='partner':
                row=db.session.get(Member,current_user.id)
                if row and row.active and row.school.status=='approved':
                    return row
            return None
        return {'multi_school_member':own_school}

    @app.get('/admin/school-network')
    @roles_required('admin')
    def partner_network():
        schools=School.query.order_by(School.name,School.id).limit(300).all()
        billed = dict(db.session.query(SchoolInvoice.school_id,db.func.sum(SchoolInvoice.amount)).filter_by(voided=False).group_by(SchoolInvoice.school_id).all())
        received = dict(db.session.query(SchoolInvoice.school_id,db.func.sum(SchoolReceipt.amount)).join(SchoolReceipt,SchoolReceipt.invoice_id==SchoolInvoice.id).filter(SchoolInvoice.voided.is_(False),SchoolReceipt.voided.is_(False)).group_by(SchoolInvoice.school_id).all())
        return render_template('school_network.html',schools=schools,billed=billed,received=received)

    @app.get('/partners/schools/<int:sid>/office')
    @roles_required('admin','partner')
    def partner_office(sid):
        school=school_for(sid)
        policy=db.session.get(SchoolPolicy,sid)
        learners=Member.query.join(User,Member.user_id==User.id).filter(Member.school_id==sid,Member.role=='learner',Member.active.is_(True),User.active.is_(True),User.approved.is_(True)).order_by(User.full_name).limit(300).all()
        reports=SchoolReport.query.filter_by(school_id=sid).order_by(SchoolReport.id.desc()).limit(300).all()
        invoices=SchoolInvoice.query.filter_by(school_id=sid).order_by(SchoolInvoice.id.desc()).limit(300).all()
        totals=dict(db.session.query(SchoolReceipt.invoice_id,db.func.sum(SchoolReceipt.amount))
                    .filter(SchoolReceipt.invoice_id.in_([r.id for r in invoices]),SchoolReceipt.voided.is_(False))
                    .group_by(SchoolReceipt.invoice_id).all())
        totals={r.id:totals.get(r.id,0) for r in invoices}
        return render_template('school_office.html',school=school,policy=policy,learners=learners,reports=reports,invoices=invoices,totals=totals,grades=CLASS_NAMES)

    @app.post('/partners/schools/<int:sid>/policy')
    @roles_required('admin')
    def partner_policy(sid):
        school_for(sid,lock=True);confirm()
        required=request.form.get('require_mfa')=='yes'
        if required:
            coordinators=Member.query.join(User,Member.user_id==User.id).filter(Member.school_id==sid,Member.role=='coordinator',Member.active.is_(True),User.active.is_(True),User.approved.is_(True)).all()
            if not coordinators or not all(mfa_ready(c.user_id) for c in coordinators):
                abort(400,description='All active coordinators must enrol in two-factor authentication first.')
        row=db.session.get(SchoolPolicy,sid)
        if not row:
            row=SchoolPolicy(school_id=sid);db.session.add(row)
        row.motto=field('motto',160,True);row.require_mfa=required
        audit(f'Updated school {sid} branding and coordinator security policy')
        db.session.commit()
        return redirect(url_for('partner_office',sid=sid))

    @app.post('/partners/schools/<int:sid>/reports')
    @roles_required('admin','partner')
    def partner_report_create(sid):
        school=school_for(sid,lock=True);confirm()
        if school.status!='approved':abort(403)
        if current_user.role=='partner' and not mfa_ready(current_user.id):
            abort(403,description='Enrol in two-factor authentication before submitting official reports.')
        uid=integer('learner_id',1,2147483647)
        learner=Member.query.filter_by(school_id=sid,user_id=uid,role='learner',active=True).first_or_404()
        if not learner.user.active or not learner.user.approved or learner.grade not in CLASS_NAMES:abort(400)
        period=field('period',64);marks=[];seen=set()
        for i in range(1,9):
            subject=field('subject'+str(i),80,True)
            raw=request.form.get('mark'+str(i),'').strip()
            if not subject and not raw:continue
            if not subject or subject.casefold() in seen:abort(400,description='Enter unique subjects and their marks.')
            score=integer('mark'+str(i),0,100);seen.add(subject.casefold())
            marks.append({'subject':subject,'mark':score})
        if not marks:abort(400,description='Enter at least one verified subject mark.')
        if SchoolReport.query.filter(SchoolReport.school_id==sid,SchoolReport.learner_id==uid,SchoolReport.period==period,SchoolReport.status.in_(('pending','approved'))).first():abort(409,description='An active report already exists for this learner and period.')
        policy=db.session.get(SchoolPolicy,sid)
        row=SchoolReport(school_id=sid,learner_id=uid,school_name=school.name,motto=policy.motto if policy else '',
                         learner_name=learner.user.full_name,grade=learner.grade,period=period,marks=json.dumps(marks),
                         comment=field('comment',500,True),certificate=request.form.get('certificate')=='yes')
        db.session.add(row);db.session.flush();audit(f'Submitted partner report {row.id} for school {sid}');db.session.commit()
        return redirect(url_for('partner_office',sid=sid))

    @app.post('/partners/schools/<int:sid>/reports/<int:rid>/review')
    @roles_required('admin')
    def partner_report_review(sid,rid):
        school=school_for(sid,lock=True);confirm()
        row=SchoolReport.query.filter_by(id=rid,school_id=sid).with_for_update().first_or_404()
        action=request.form.get('action')
        if (row.status,action) not in (('pending','approved'),('pending','rejected'),('approved','revoked')):abort(400)
        if action=='approved' and school.status!='approved':abort(403)
        if action=='approved':
            learner=Member.query.filter_by(school_id=sid,user_id=row.learner_id,role='learner',active=True).first()
            if not learner or not learner.user.active or not learner.user.approved or learner.grade!=row.grade:abort(409,description='Verify current learner membership and class before approval.')
        row.status=action;row.reviewed_by=current_user.id;row.reviewed_at=now()
        audit(f'Partner report {rid} school {sid}: {action}');db.session.commit()
        return redirect(url_for('partner_office',sid=sid))

    @app.get('/partners/my-reports')
    @roles_required('partner')
    def partner_my_reports():
        row=member()
        if row.role!='learner':abort(403)
        reports=SchoolReport.query.filter_by(school_id=row.school_id,learner_id=row.user_id,status='approved').order_by(SchoolReport.id.desc()).limit(100).all()
        return render_template('school_my_reports.html',reports=reports)

    @app.get('/partners/schools/<int:sid>/reports/<int:rid>')
    @roles_required('admin','partner')
    def partner_report_print(sid,rid):
        school_for(sid,('coordinator','learner'))
        row=SchoolReport.query.filter_by(id=rid,school_id=sid).first_or_404()
        if current_user.role=='partner':
            own=member()
            if own.role=='learner' and (row.learner_id!=own.user_id or row.status!='approved'):abort(404)
        cert=request.args.get('certificate')=='yes'
        if cert and (not row.certificate or row.status!='approved'):abort(404)
        return render_template('school_report_print.html',report=row,marks=json.loads(row.marks),grades=CLASS_NAMES,certificate=cert)

    def paid(iid):
        return db.session.query(db.func.coalesce(db.func.sum(SchoolReceipt.amount),0)).filter_by(invoice_id=iid,voided=False).scalar()

    @app.post('/partners/schools/<int:sid>/invoices')
    @roles_required('admin')
    def partner_invoice_create(sid):
        school=school_for(sid,lock=True);confirm()
        if school.status!='approved':abort(403)
        period=field('period',64);description=field('description',200);amount=integer('amount',1,1000000000)
        try:
            due=date.fromisoformat(request.form.get('due',''))
            if not 2020<=due.year<=2099:raise ValueError()
        except ValueError:abort(400,description='Enter a valid due date.')
        row=SchoolInvoice(school_id=sid,period=period,description=description,amount=amount,due=due)
        db.session.add(row)
        try:
            db.session.flush();audit(f'Created partner invoice {row.id} school {sid}');db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(409,description='An invoice with these details already exists.')
        return redirect(url_for('partner_office',sid=sid))

    @app.get('/partners/schools/<int:sid>/invoices/<int:iid>')
    @roles_required('admin','partner')
    def partner_invoice(sid,iid):
        school=school_for(sid)
        invoice=SchoolInvoice.query.filter_by(id=iid,school_id=sid).first_or_404()
        receipts=SchoolReceipt.query.filter_by(invoice_id=iid).order_by(SchoolReceipt.id).all()
        return render_template('school_invoice.html',school=school,invoice=invoice,receipts=receipts,paid=paid(iid))

    @app.post('/partners/schools/<int:sid>/invoices/<int:iid>/payment')
    @roles_required('admin')
    def partner_invoice_payment(sid,iid):
        school_for(sid,lock=True);confirm()
        invoice=SchoolInvoice.query.filter_by(id=iid,school_id=sid).with_for_update().first_or_404()
        if invoice.voided:abort(400)
        amount=integer('amount',1,1000000000)
        if amount>invoice.amount-paid(iid):abort(400,description='Payment exceeds outstanding invoice balance.')
        ref=field('reference',100).upper()
        row=SchoolReceipt(invoice_id=iid,amount=amount,reference=ref,verified_by=current_user.id)
        db.session.add(row)
        try:
            db.session.flush();audit(f'Recorded verified partner payment {row.id} school {sid} invoice {iid}');db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(409,description='Payment reference already recorded.')
        return redirect(url_for('partner_invoice',sid=sid,iid=iid))

    @app.post('/partners/schools/<int:sid>/invoices/<int:iid>/correction')
    @roles_required('admin')
    def partner_invoice_correct(sid,iid):
        school_for(sid,lock=True);confirm()
        row=SchoolInvoice.query.filter_by(id=iid,school_id=sid).with_for_update().first_or_404()
        action=request.form.get('action')
        reason=field('reason',100)
        if action=='void_invoice':
            if row.voided or paid(iid):abort(400,description='Correct active payments before voiding the invoice.')
            row.voided=True
        elif action=='void_payment':
            receipt=SchoolReceipt.query.filter_by(id=integer('receipt_id',1,2147483647),invoice_id=iid,voided=False).with_for_update().first_or_404()
            receipt.voided=True
        else:abort(400)
        audit(f'Partner invoice {iid} {action}: {reason}');db.session.commit()
        return redirect(url_for('partner_invoice',sid=sid,iid=iid))
