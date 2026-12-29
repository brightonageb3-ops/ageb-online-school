"""Independent AGEB Pay merchant portal. No funds are held or transferred.

Run separately from the AGEB school service with a different database and secret.
This candidate has no live payment processing endpoint. Verified manual records
are receipts for independently checked external payments, not bank confirmations.
"""
import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from functools import wraps
from pathlib import Path

import click
from flask import Flask, abort, jsonify, redirect, render_template, request, Response, session, url_for, flash
from flask_login import LoginManager, UserMixin, current_user, login_user, logout_user, login_required
from flask_sqlalchemy import SQLAlchemy
from flask_wtf import CSRFProtect
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from werkzeug.security import generate_password_hash, check_password_hash
from .receipts import receipt_snapshot,eat_time

db=SQLAlchemy()
csrf=CSRFProtect()
MAX_AMOUNT=1000000000
CHANNELS=('Bank transfer','Mobile money','Cash','Card via authorized provider')


def now(): return datetime.now(timezone.utc).replace(tzinfo=None)
def code(prefix): return prefix+secrets.token_hex(10).upper()
def digest(value): return hashlib.sha256(value.encode()).hexdigest()


class Org(db.Model):
    __tablename__='pay_org'
    id=db.Column(db.Integer,primary_key=True)
    name=db.Column(db.String(150),nullable=False)
    kind=db.Column(db.String(15),nullable=False)
    code=db.Column(db.String(35),nullable=False,unique=True)
    network_key=db.Column(db.String(60),unique=True)
    status=db.Column(db.String(15),nullable=False,default='pending')
    records_authorized=db.Column(db.Boolean,nullable=False,default=False)
    created=db.Column(db.DateTime,nullable=False,default=now)
    @property
    def merchant_code(self):
        # Public merchant reference, separate from organization ID used by the school bridge.
        # Derived from the existing globally unique, non-sequential organization code.
        return 'APM-'+self.code[4:] if self.kind=='business' else None

    __table_args__=(db.CheckConstraint("kind IN ('school','business')"),
                    db.CheckConstraint("status IN ('pending','approved','suspended')"),)


class Customer(db.Model):
    __tablename__='pay_customer'
    id=db.Column(db.Integer,primary_key=True)
    org_id=db.Column(db.Integer,db.ForeignKey('pay_org.id'),nullable=False,index=True)
    code=db.Column(db.String(35),nullable=False,unique=True)
    name=db.Column(db.String(120),nullable=False)
    email=db.Column(db.String(255),nullable=False)
    active=db.Column(db.Boolean,nullable=False,default=True)
    learner_ref=db.Column(db.String(64))
    __table_args__=(db.UniqueConstraint('org_id','learner_ref'),)


class Account(UserMixin,db.Model):
    __tablename__='pay_account'
    id=db.Column(db.Integer,primary_key=True)
    email=db.Column(db.String(255),unique=True,nullable=False)
    name=db.Column(db.String(120),nullable=False)
    password_hash=db.Column(db.String(255),nullable=False)
    role=db.Column(db.String(12),nullable=False)
    org_id=db.Column(db.Integer,db.ForeignKey('pay_org.id'),index=True)
    customer_id=db.Column(db.Integer,db.ForeignKey('pay_customer.id'))
    active=db.Column(db.Boolean,nullable=False,default=True)
    __table_args__=(db.CheckConstraint("role IN ('admin','owner','finance','payer')"),)
    @property
    def is_active(self):return self.active
    def set_password(self,value):self.password_hash=generate_password_hash(value)
    def check_password(self,value):return check_password_hash(self.password_hash,value)


class PayerLink(db.Model):
    __tablename__='pay_payer_link'
    account_id=db.Column(db.Integer,db.ForeignKey('pay_account.id'),primary_key=True)
    customer_id=db.Column(db.Integer,db.ForeignKey('pay_customer.id'),primary_key=True)


class Invite(db.Model):
    __tablename__='pay_invite'
    id=db.Column(db.Integer,primary_key=True)
    org_id=db.Column(db.Integer,db.ForeignKey('pay_org.id'),nullable=False,index=True)
    customer_id=db.Column(db.Integer,db.ForeignKey('pay_customer.id'))
    email=db.Column(db.String(255),nullable=False)
    role=db.Column(db.String(12),nullable=False)
    token_hash=db.Column(db.String(64),nullable=False,unique=True)
    expires=db.Column(db.DateTime,nullable=False)
    used=db.Column(db.Boolean,nullable=False,default=False)


class Bill(db.Model):
    __tablename__='pay_bill'
    id=db.Column(db.Integer,primary_key=True)
    org_id=db.Column(db.Integer,db.ForeignKey('pay_org.id'),nullable=False,index=True)
    customer_id=db.Column(db.Integer,db.ForeignKey('pay_customer.id'),nullable=True,index=True)
    sale_key=db.Column(db.String(64),unique=True)
    number=db.Column(db.String(35),nullable=False,unique=True)
    period=db.Column(db.String(64),nullable=False)
    description=db.Column(db.String(180),nullable=False)
    amount=db.Column(db.Integer,nullable=False)
    due=db.Column(db.Date,nullable=False)
    voided=db.Column(db.Boolean,nullable=False,default=False)
    created=db.Column(db.DateTime,nullable=False,default=now)
    __table_args__=(db.CheckConstraint('amount>0 AND amount<=1000000000'),
                    db.UniqueConstraint('org_id','customer_id','period','description'))
    customer=db.relationship(Customer)


class Installment(db.Model):
    __tablename__='pay_installment'
    id=db.Column(db.Integer,primary_key=True)
    bill_id=db.Column(db.Integer,db.ForeignKey('pay_bill.id'),nullable=False,index=True)
    due=db.Column(db.Date,nullable=False)
    amount=db.Column(db.Integer,nullable=False)
    __table_args__=(db.CheckConstraint('amount>0 AND amount<=1000000000'),db.UniqueConstraint('bill_id','due'))


class Entry(db.Model):
    __tablename__='pay_entry'
    id=db.Column(db.Integer,primary_key=True)
    bill_id=db.Column(db.Integer,db.ForeignKey('pay_bill.id'),nullable=False,index=True)
    number=db.Column(db.String(35),nullable=False,unique=True)
    channel=db.Column(db.String(40),nullable=False)
    reference=db.Column(db.String(100),nullable=False,unique=True)
    amount=db.Column(db.Integer,nullable=False)
    status=db.Column(db.String(15),nullable=False,default='pending')
    created_by=db.Column(db.Integer,db.ForeignKey('pay_account.id'),nullable=False)
    created=db.Column(db.DateTime,nullable=False,default=now)
    reviewed_by=db.Column(db.Integer,db.ForeignKey('pay_account.id'))
    reviewed=db.Column(db.DateTime)
    note=db.Column(db.String(250),nullable=False,default='')
    receipt=db.Column(db.String(35),unique=True)
    receipt_details=db.Column(db.JSON)
    reversal_note=db.Column(db.String(250))
    reversed_at=db.Column(db.DateTime)
    tracking=db.Column(db.String(100),unique=True)
    confirmation=db.Column(db.String(100),unique=True)
    __table_args__=(db.CheckConstraint('amount>0 AND amount<=1000000000'),
                    db.CheckConstraint("status IN ('pending','verified','rejected','reversed')"),)


class Match(db.Model):
    __tablename__='pay_statement_match'
    id=db.Column(db.Integer,primary_key=True)
    entry_id=db.Column(db.Integer,db.ForeignKey('pay_entry.id'),nullable=False,unique=True)
    reference=db.Column(db.String(100),nullable=False,unique=True)
    amount=db.Column(db.Integer,nullable=False)
    checked_by=db.Column(db.Integer,db.ForeignKey('pay_account.id'),nullable=False)
    checked_at=db.Column(db.DateTime,nullable=False,default=now)


class Audit(db.Model):
    __tablename__='pay_audit'
    id=db.Column(db.Integer,primary_key=True)
    org_id=db.Column(db.Integer,db.ForeignKey('pay_org.id'),index=True)
    actor_id=db.Column(db.Integer,db.ForeignKey('pay_account.id'))
    description=db.Column(db.String(250),nullable=False)
    created=db.Column(db.DateTime,nullable=False,default=now)


class NetworkInvite(db.Model):
    __tablename__='pay_network_invite'
    id=db.Column(db.Integer,primary_key=True)
    key=db.Column(db.String(60),nullable=False,index=True)
    name=db.Column(db.String(150),nullable=False)
    token_hash=db.Column(db.String(64),nullable=False,unique=True)
    expires=db.Column(db.DateTime,nullable=False)
    used=db.Column(db.Boolean,nullable=False,default=False)


class Replay(db.Model):
    __tablename__='pay_bridge_replay'
    nonce=db.Column(db.String(64),primary_key=True)
    seen=db.Column(db.DateTime,nullable=False,default=now)


class Rate(db.Model):
    __tablename__='pay_rate'
    key=db.Column(db.String(64),primary_key=True)
    attempts=db.Column(db.Integer,nullable=False,default=1)
    expires=db.Column(db.DateTime,nullable=False)


def provider_confirmation(result, merchant_reference, tracking, amount):
    """Test the contract of independently fetched Pesapal status, not callback input."""
    try:
        if (not isinstance(result,dict) or not tracking
            or Decimal(str(result.get('amount'))) != Decimal(amount)
            or result.get('currency')!='UGX' or result.get('merchant_reference')!=merchant_reference
            or result.get('order_tracking_id',tracking)!=tracking
            or str(result.get('status_code'))!='1'
            or str(result.get('payment_status_description','')).upper()!='COMPLETED'):
            return None
        value=result.get('confirmation_code')
        return value.upper() if isinstance(value,str) and re.fullmatch(r'[A-Za-z0-9._/-]{5,100}',value) else None
    except (InvalidOperation,ValueError,TypeError):return None


def create_app(config=None):
    app=Flask(__name__,instance_relative_config=True)
    production=os.environ.get('AGEBPAY_PRODUCTION')=='1' or os.environ.get('RENDER')=='true'
    uri=os.environ.get('AGEBPAY_DATABASE_URL')
    secret=os.environ.get('AGEBPAY_SECRET_KEY')
    if production and (not uri or not secret or len(secret)<32 or uri.startswith('sqlite')):
        raise RuntimeError('AGEB Pay requires its own persistent database and strong secret in production.')
    if uri and uri==os.environ.get('DATABASE_URL'):
        raise RuntimeError('Do not use the school database for AGEB Pay.')
    if uri and uri.startswith(('postgres://','postgresql://')):
        uri='postgresql+psycopg://'+uri.split('://',1)[1]
    if production and not uri.startswith('postgresql+psycopg://'):
        raise RuntimeError('AGEB Pay requires PostgreSQL in production.')
    app.config.update(SECRET_KEY=secret or secrets.token_hex(32),SQLALCHEMY_DATABASE_URI=uri or 'sqlite:///'+str(Path(app.instance_path)/'agebpay-local.sqlite'),
                      SQLALCHEMY_TRACK_MODIFICATIONS=False,SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Lax',
                      SESSION_COOKIE_SECURE=production,SESSION_COOKIE_NAME='agebpay_session',MAX_CONTENT_LENGTH=65536,AGEBPAY_BRIDGE_KEY=os.getenv('AGEBPAY_BRIDGE_KEY',''),
                      PRODUCTION=production,PERMANENT_SESSION_LIFETIME=timedelta(hours=4))
    if config:app.config.update(config)
    if not app.config['TESTING'] and not app.config['PRODUCTION'] and not app.config['SQLALCHEMY_DATABASE_URI'].startswith('sqlite'):
        raise RuntimeError('Explicit production settings are required for persistent PostgreSQL.')
    if app.config['PRODUCTION'] and app.config['SQLALCHEMY_DATABASE_URI']==os.getenv('DATABASE_URL'):
        raise RuntimeError('Independent database required.')
    Path(app.instance_path).mkdir(parents=True,exist_ok=True)
    db.init_app(app);csrf.init_app(app)
    lm=LoginManager(app);lm.login_view='login'
    @lm.user_loader
    def load(uid):
        try:
            u=db.session.get(Account,int(uid))
            return u if u and u.active else None
        except (ValueError,TypeError):return None

    def role(*roles):
        def wrap(fn):
            @wraps(fn)
            @login_required
            def inner(*a,**k):
                if current_user.role not in roles:abort(403)
                return fn(*a,**k)
            return inner
        return wrap

    def commit():
        try:db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(409,description='Duplicate or conflicting record. Refresh before retrying.')

    def flush():
        try:db.session.flush()
        except IntegrityError:
            db.session.rollback();abort(409,description='Duplicate or conflicting record.')

    def field(name,n):
        s=request.form.get(name,'').strip()
        if not s or len(s)>n:abort(400,description='Check the required fields.')
        return s

    def email(name='email'):
        s=field(name,255).lower()
        if not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',s):abort(400,description='Enter a valid email.')
        return s

    def integer(name,n=MAX_AMOUNT):
        s=request.form.get(name,'')
        if not re.fullmatch(r'[0-9]{1,10}',s) or not 1<=int(s)<=n:abort(400,description='Enter a valid whole number.')
        return int(s)

    def ref(name='reference'):
        s=field(name,100).upper()
        if not re.fullmatch(r'[A-Z0-9][A-Z0-9._/-]{4,99}',s):abort(400,description='Enter a valid transaction reference only.')
        return s

    def confirmed():
        if request.form.get('confirm')!='yes':abort(400,description='Confirm the requested action.')

    def due(value):
        try:
            d=date.fromisoformat(value)
            if 2020<=d.year<=2099:return d
        except (ValueError,TypeError):pass
        abort(400,description='Enter a valid date.')

    def new_password():
        pw=request.form.get('password','')
        if not 12<=len(pw)<=128 or pw!=request.form.get('password_again'):abort(400,description='Enter a matching password of 12–128 characters.')
        return pw

    def rate(purpose,cap):
        # Atomic INSERT/UPDATE across workers. Hash network address; no raw IP stored.
        bucket=int(time.time())//900
        key=hmac.new(app.secret_key.encode(),f'{purpose}:{request.remote_addr}:{bucket}'.encode(),hashlib.sha256).hexdigest()
        insert=sqlite_insert if db.engine.dialect.name=='sqlite' else pg_insert
        stmt=insert(Rate).values(key=key,attempts=1,expires=now()+timedelta(minutes=30))
        stmt=stmt.on_conflict_do_update(index_elements=[Rate.key],set_={'attempts':Rate.attempts+1}).returning(Rate.attempts)
        count=db.session.execute(stmt).scalar_one()
        Rate.query.filter(Rate.expires<now()).delete(synchronize_session=False)
        db.session.commit()
        if count>cap:abort(429,description='Please wait before retrying.')

    def payer_people(org):
        # A matching email or knowledge of a learner code is NOT permission.
        # Each customer must have been explicitly linked via an accepted invitation.
        allowed=db.session.query(PayerLink.customer_id).filter_by(account_id=current_user.id)
        return Customer.query.filter(Customer.org_id==org.id,Customer.active.is_(True),
             db.or_(Customer.id.in_(allowed),Customer.id==current_user.customer_id)).order_by(Customer.name).all()

    def organization(require_active=True):
        org=db.session.get(Org,current_user.org_id,populate_existing=True)
        if not org:abort(403)
        if require_active and (org.status!='approved' or not org.records_authorized):abort(403,description='Organization approval is pending or suspended.')
        if current_user.role=='payer' and not payer_people(org):abort(403)
        return org

    def audit(org,desc):
        db.session.add(Audit(org_id=org.id if org else None,actor_id=current_user.id if current_user.is_authenticated else None,description=desc))

    def find_bill(bid,lock=False):
        org=organization()
        q=Bill.query.filter_by(id=bid,org_id=org.id).populate_existing()
        b=(q.with_for_update() if lock else q).first_or_404()
        if (org.kind=='school' and b.customer is None) or (b.customer is not None and b.customer.org_id!=org.id):abort(404)
        if current_user.role=='payer' and b.customer_id not in {c.id for c in payer_people(org)}:abort(404)
        return org,b

    def sum_paid(bid):
        return int(db.session.query(db.func.coalesce(db.func.sum(Entry.amount),0)).filter_by(bill_id=bid,status='verified').scalar())

    def merchant_metrics(org):
        bills=Bill.query.filter_by(org_id=org.id,voided=False).all()
        paid=dict(db.session.query(Entry.bill_id,db.func.sum(Entry.amount)).join(Bill,Bill.id==Entry.bill_id)
                 .filter(Bill.org_id==org.id,Bill.voided.is_(False),Entry.status=='verified').group_by(Entry.bill_id).all())
        total=sum(b.amount for b in bills);received=sum(paid.values())
        today=datetime.now(timezone(timedelta(hours=3))).date()
        overdue=0
        for b in bills:
            due_total=db.session.query(db.func.coalesce(db.func.sum(Installment.amount),0)).filter(Installment.bill_id==b.id,Installment.due<=today).scalar()
            overdue+=max(0,int(due_total)-paid.get(b.id,0))
        return dict(total=total,received=received,outstanding=total-received,overdue=overdue,paid=paid,bills=bills)

    @app.get('/')
    def home():return render_template('home.html')

    @app.route('/payment-code',methods=['GET','POST'])
    def payment_code():
        merchant=None;amount=None
        if request.method=='POST':
            rate('merchant-code',30)
            value=field('merchant_code',35).upper()
            if not re.fullmatch(r'APM-[A-F0-9]{20}',value):
                abort(404,description='Merchant not available. Learner codes require a private school payer sign-in.')
            merchant=Org.query.filter_by(code='APO-'+value[4:],kind='business',status='approved',records_authorized=True).first_or_404()
            if request.form.get('amount','').strip():amount=integer('amount')
        # Read-only public lookup; no purchase, claim, bank details, or payment instruction is created.
        return render_template('payment_code.html',merchant=merchant,amount=amount)

    @app.post('/learner-code')
    @role('payer')
    def learner_code():
        org=organization()
        if org.kind!='school':abort(404)
        rate('learner-code',30)
        value=field('learner_code',35).upper()
        person=next((c for c in payer_people(org) if c.code==value),None)
        if not person:abort(404,description='Learner code is not available to this account.')
        bills=Bill.query.filter_by(org_id=org.id,customer_id=person.id).order_by(Bill.id.desc()).limit(300).all()
        return render_template('dashboard.html',org=org,people=[person],bills=bills,metrics=dict(paid={b.id:sum_paid(b.id) for b in bills}),managing=False)

    @app.get('/health')
    def health():
        db.session.execute(db.text('SELECT 1'))
        return jsonify(application='AGEB Pay',status='ok',live_payments=False)

    @app.route('/login',methods=['GET','POST'])
    def login():
        if request.method=='POST':
            rate('login',30)
            u=Account.query.filter_by(email=email(),active=True).first()
            pw=request.form.get('password','')
            if not u or len(pw)>128 or not u.check_password(pw):
                flash('Invalid sign-in details.','error');return render_template('login.html'),401
            session.clear();login_user(u);session.permanent=True
            return redirect(url_for('dashboard'))
        return render_template('login.html')

    @app.post('/logout')
    @login_required
    def logout():
        logout_user();session.clear();return redirect(url_for('home'))

    @app.route('/register',methods=['GET','POST'])
    def register():
        token=request.form.get('network_token','').strip() if request.method=='POST' else ''
        link=None
        if token:
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):abort(404)
            q=NetworkInvite.query.filter_by(token_hash=digest(token),used=False).filter(NetworkInvite.expires>now())
            link=(q.with_for_update() if request.method=='POST' else q).first_or_404()
        if request.method=='POST':
            if current_user.is_authenticated:abort(403)
            rate('register',8);confirmed()
            # rate() commits; reacquire invitation immediately before use.
            if token:link=NetworkInvite.query.filter_by(token_hash=digest(token),used=False).filter(NetworkInvite.expires>now()).with_for_update().first_or_404()
            kind='school' if link else field('kind',15)
            if kind not in ('school','business'):abort(400)
            org=Org(name=link.name if link else field('organization',150),kind=kind,code=code('APO-'),
                    network_key=link.key if link else None)
            db.session.add(org);flush()
            u=Account(email=email(),name=field('name',120),role='owner',org_id=org.id);u.set_password(new_password())
            db.session.add(u)
            if link:link.used=True
            audit(org,'Organization application submitted; no payment processing enabled.')
            commit();flash('Application received. Sign in to check review status.','success');return redirect(url_for('login'))
        return render_template('register.html',link=link,token=token)

    @app.route('/join',methods=['GET','POST'])
    def join():
        if request.method=='POST':
            rate('join',12)
            token=field('token',50);mail=email()
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}',token):abort(404)
            inv=Invite.query.filter_by(token_hash=digest(token),email=mail,used=False).filter(Invite.expires>now()).with_for_update().first_or_404()
            org=db.session.get(Org,inv.org_id)
            if not org or org.status!='approved' or not org.records_authorized:abort(403)
            if inv.role=='payer':
                c=db.session.get(Customer,inv.customer_id)
                if not c or not c.active or c.org_id!=org.id:abort(403)
            if current_user.is_authenticated:
                if (current_user.role!='payer' or inv.role!='payer' or current_user.org_id!=org.id
                    or current_user.email!=mail):abort(403)
                u=db.session.get(Account,current_user.id)
                if u.customer_id!=inv.customer_id and not db.session.get(PayerLink,(u.id,inv.customer_id)):
                    db.session.add(PayerLink(account_id=u.id,customer_id=inv.customer_id))
                inv.used=True;audit(org,'Additional payer billing record linked');commit()
                return redirect(url_for('dashboard'))
            if Account.query.filter_by(email=mail).first():
                abort(409,description='Sign in with the existing authorized payer account and redeem this private invitation.')
            u=Account(name=field('name',120),email=mail,role=inv.role,org_id=org.id,customer_id=inv.customer_id)
            u.set_password(new_password());db.session.add(u);flush()
            if inv.role=='payer':
                db.session.add(PayerLink(account_id=u.id,customer_id=inv.customer_id))
            inv.used=True;audit(org,'Invited account joined');commit()
            return redirect(url_for('login'))
        return render_template('join.html')

    @app.get('/dashboard')
    @login_required
    def dashboard():
        if current_user.role=='admin':return redirect(url_for('platform'))
        org=organization(False)
        if org.status!='approved' or not org.records_authorized:return render_template('pending.html',org=org)
        managing=current_user.role in ('owner','finance')
        if managing:
            metrics=merchant_metrics(org)
            people=Customer.query.filter_by(org_id=org.id,active=True).order_by(Customer.id.desc()).limit(500).all()
            bills=Bill.query.filter_by(org_id=org.id).order_by(Bill.id.desc()).limit(300).all()
        else:
            people=payer_people(org)
            bills=Bill.query.filter(Bill.org_id==org.id,Bill.customer_id.in_([person.id for person in people])).order_by(Bill.id.desc()).limit(300).all()
            metrics=dict(paid={b.id:sum_paid(b.id) for b in bills})
        return render_template('dashboard.html',org=org,people=people,bills=bills,metrics=metrics,managing=managing,sale_key=secrets.token_hex(16))

    @app.get('/platform')
    @role('admin')
    def platform():
        orgs=Org.query.order_by(Org.id.desc()).limit(500).all()
        return render_template('platform.html',orgs=orgs)

    @app.post('/platform/<int:oid>/review')
    @role('admin')
    def review_org(oid):
        confirmed();org=Org.query.filter_by(id=oid).with_for_update().first_or_404()
        action=request.form.get('action');reason=field('reason',180)
        if action=='approve':
            if request.form.get('documents_checked')!='yes':abort(400,description='Verify registration and collection eligibility first.')
            org.status='approved';org.records_authorized=True
        elif action=='suspend':
            org.status='suspended';org.records_authorized=False
        else:abort(400)
        audit(org,f'Organization {action}: {reason}');commit();return redirect(url_for('platform'))

    @app.post('/customers')
    @role('owner','finance')
    def customer_create():
        org=organization();confirmed()
        student_ref=None
        if org.kind=='school':
            student_ref=field('learner_ref',64).upper()
            if not re.fullmatch(r'[A-Z0-9][A-Z0-9._/-]{0,63}',student_ref):abort(400,description='Enter the school admission or learner reference.')
        c=Customer(org_id=org.id,code=code('APL-' if org.kind=='school' else 'APC-'),name=field('name',120),
                   email=email(),learner_ref=student_ref)
        db.session.add(c);audit(org,'Learner payment code issued' if org.kind=='school' else 'Optional customer account created')
        commit();return redirect(url_for('dashboard'))

    @app.post('/invite')
    @role('owner')
    def invite():
        org=organization();confirmed()
        selected=request.form.get('role');cid=None
        if selected=='payer':
            c=Customer.query.filter_by(id=integer('customer_id',2147483647),org_id=org.id,active=True).first_or_404()
            mail=c.email;cid=c.id
        elif selected=='finance':mail=email()
        else:abort(400)
        existing=Account.query.filter_by(email=mail).first()
        if existing and (selected!='payer' or existing.role!='payer' or not existing.active or existing.org_id!=org.id):
            abort(409,description='This email already has a different account.')
        if existing and (existing.customer_id==cid or db.session.get(PayerLink,(existing.id,cid))):
            abort(409,description='Payer is already authorized for this billing record.')
        # Revoke only an invitation for the same role/record; siblings can be invited separately.
        Invite.query.filter_by(org_id=org.id,email=mail,role=selected,customer_id=cid,used=False).update({'used':True},synchronize_session=False)
        token=secrets.token_urlsafe(32)
        db.session.add(Invite(org_id=org.id,customer_id=cid,email=mail,role=selected,token_hash=digest(token),expires=now()+timedelta(hours=24)))
        audit(org,'Private one-time invitation issued');commit()
        return render_template('invitation.html',token=token,mail=mail)

    @app.post('/merchant-sale')
    @role('owner','finance')
    def merchant_sale():
        org=organization();confirmed()
        if org.kind!='business':abort(403)
        key=field('sale_key',64)
        if not re.fullmatch(r'[a-f0-9]{32}',key):abort(400)
        # Unique per one-shot form; a retry never creates another sale.
        sale_key=digest(str(org.id)+':'+key)
        amount=integer('amount');description=field('description',180)
        prior=Bill.query.filter_by(org_id=org.id,sale_key=sale_key).first()
        if prior:
            if prior.amount!=amount or prior.description!=description:abort(409)
            return redirect(url_for('bill_detail',bid=prior.id))
        today=datetime.now(timezone(timedelta(hours=3))).date()
        b=Bill(org_id=org.id,customer_id=None,sale_key=sale_key,number=code('APS-'),
               period=today.isoformat(),description=description,amount=amount,due=today)
        db.session.add(b);flush()
        db.session.add(Installment(bill_id=b.id,due=today,amount=amount))
        audit(org,'Merchant sale opened without a customer account');commit()
        return redirect(url_for('bill_detail',bid=b.id))

    @app.post('/bill')
    @role('owner','finance')
    def bill_create():
        org=organization();confirmed()
        c=Customer.query.filter_by(id=integer('customer_id',2147483647),org_id=org.id,active=True).first_or_404()
        amt=integer('amount')
        # Up to six scheduled installments; no automatic debit or credit.
        parts=[]
        for i in range(1,7):
            a=request.form.get(f'part{i}','').strip();d=request.form.get(f'due{i}','').strip()
            if a or d:
                if not re.fullmatch(r'[0-9]{1,10}',a) or not 1<=int(a)<=MAX_AMOUNT:abort(400)
                parts.append((due(d),int(a)))
        if parts:
            if sum(x[1] for x in parts)!=amt or len({x[0] for x in parts})!=len(parts):abort(400,description='Installment amounts must match the bill, with unique dates.')
            parts.sort()
        else:parts=[(due(request.form.get('due','')),amt)]
        b=Bill(org_id=org.id,customer_id=c.id,number=code('API-'),period=field('period',64),description=field('description',180),amount=amt,due=parts[-1][0])
        db.session.add(b);flush()
        for when,value in parts:db.session.add(Installment(bill_id=b.id,due=when,amount=value))
        audit(org,'Invoice and installment schedule issued');commit();return redirect(url_for('bill_detail',bid=b.id))

    @app.get('/bill/<int:bid>')
    @role('owner','finance','payer')
    def bill_detail(bid):
        org,b=find_bill(bid)
        entries=Entry.query.filter_by(bill_id=bid).order_by(Entry.id.desc()).all()
        parts=Installment.query.filter_by(bill_id=bid).order_by(Installment.due).all()
        matched={m.entry_id:m for m in Match.query.filter(Match.entry_id.in_([p.id for p in entries])).all()}
        credit=sum_paid(bid);balance=credit;schedule=[]
        for p in parts:
            applied=min(balance,p.amount);balance-=applied;schedule.append((p,applied))
        return render_template('bill.html',org=org,b=b,entries=entries,schedule=schedule,matched=matched,paid=credit,channels=CHANNELS,managing=current_user.role!='payer')

    @app.post('/bill/<int:bid>/claim')
    @role('owner','finance','payer')
    def claim(bid):
        org,b=find_bill(bid,True);confirmed();amount=integer('amount');method=field('channel',40)
        if b.voided or amount>b.amount-sum_paid(bid) or method not in CHANNELS or Entry.query.filter_by(bill_id=bid,status='pending').first():abort(409,description='Resolve pending claims and check balance.')
        db.session.add(Entry(bill_id=bid,number=code('APT-'),channel=method,reference=ref(),amount=amount,created_by=current_user.id))
        audit(org,'External payment claim submitted');commit();return redirect(url_for('bill_detail',bid=bid))

    @app.post('/bill/<int:bid>/entry/<int:pid>/review')
    @role('owner','finance')
    def review(bid,pid):
        org,b=find_bill(bid,True);confirmed()
        p=Entry.query.filter_by(id=pid,bill_id=bid).populate_existing().with_for_update().first_or_404()
        act=request.form.get('action');reason=field('reason',250)
        if p.channel=='Sandbox only':abort(400)
        if act=='verify':
            prior=sum_paid(bid)
            if p.status!='pending' or p.created_by==current_user.id or b.voided or p.amount>b.amount-prior:abort(409,description='A different authorized reviewer must verify the claim.')
            try:p.receipt_details=receipt_snapshot(org,b,p,prior)
            except ValueError:abort(409,description='Receipt identity or invoice totals could not be verified.')
            p.status='verified';p.receipt=code('APR-');p.reviewed=now();p.reviewed_by=current_user.id;p.note=reason
        elif act=='reject' and p.status=='pending':
            p.status='rejected';p.reviewed=now();p.reviewed_by=current_user.id;p.note=reason
        elif act=='reverse' and p.status=='verified':
            p.status='reversed';p.reversal_note=reason;p.reversed_at=now()
        else:abort(409)
        audit(org,f'Payment {p.id} {act}');commit();return redirect(url_for('bill_detail',bid=bid))

    @app.post('/bill/<int:bid>/entry/<int:pid>/match')
    @role('owner','finance')
    def statement_match(bid,pid):
        org,b=find_bill(bid,True);confirmed()
        p=Entry.query.filter_by(id=pid,bill_id=bid,status='verified').with_for_update().first_or_404()
        amount=integer('amount')
        if p.channel=='Sandbox only' or amount!=p.amount:abort(400,description='The matched statement amount must equal the verified receipt.')
        db.session.add(Match(entry_id=pid,reference=ref(),amount=amount,checked_by=current_user.id))
        audit(org,'External statement match recorded');commit();return redirect(url_for('bill_detail',bid=bid))

    @app.post('/bill/<int:bid>/void')
    @role('owner','finance')
    def void(bid):
        org,b=find_bill(bid,True);confirmed();reason=field('reason',150)
        if b.voided or sum_paid(bid) or Entry.query.filter_by(bill_id=bid,status='pending').first():abort(409)
        b.voided=True;audit(org,f'Unpaid invoice voided: {reason}');commit();return redirect(url_for('bill_detail',bid=bid))

    @app.get('/bill/<int:bid>/receipt/<int:pid>')
    @role('owner','finance','payer')
    def receipt(bid,pid):
        org,b=find_bill(bid)
        p=Entry.query.filter_by(id=pid,bill_id=bid).first_or_404()
        if p.status not in ('verified','reversed') or not p.receipt:abort(404)
        if not isinstance(p.receipt_details,dict) or p.receipt_details.get('version')!=1:
            abort(409,description='Historical receipt requires reconciliation before printing. No replacement identity is inferred.')
        if p.receipt_details.get('organization_code')!=org.code:abort(404)
        return render_template('receipt.html',b=b,p=p,details=p.receipt_details,verified_at=eat_time(p.reviewed),reversed_at=eat_time(p.reversed_at),logo_url=url_for('static',filename='agebpay-logo.png'))

    @app.get('/report.csv')
    @role('owner','finance')
    def report():
        org=organization();stream=io.StringIO();w=csv.writer(stream)
        w.writerow(['Invoice or sale','Merchant code','Learner or optional customer code','Period','Description','UGX billed','UGX verified','UGX outstanding','Status'])
        def safe(v):
            v=str(v)
            return "'"+v if v.lstrip().startswith(('=','+','-','@')) else v
        for b in Bill.query.filter_by(org_id=org.id).order_by(Bill.id).limit(10000).all():
            p=sum_paid(b.id)
            w.writerow([b.number,org.merchant_code or '',b.customer.code if b.customer else '',safe(b.period),safe(b.description),b.amount,p,b.amount-p,'Voided' if b.voided else 'Open'])
        return Response(stream.getvalue(),mimetype='text/csv',headers={'Content-Disposition':'attachment; filename=agebpay-reconciliation.csv'})

    @app.get('/audit')
    @role('owner','finance')
    def audit_view():
        org=organization()
        return render_template('audit.html',org=org,rows=Audit.query.filter_by(org_id=org.id).order_by(Audit.id.desc()).limit(300).all())

    def bridge_auth():
        key=app.config['AGEBPAY_BRIDGE_KEY'];stamp=request.headers.get('X-AGEB-Time','');nonce=request.headers.get('X-AGEB-Nonce','')
        if (len(key)<32 or not re.fullmatch(r'[0-9]{10}',stamp) or not re.fullmatch(r'[a-f0-9]{32}',nonce)
            or abs(int(stamp)-int(time.time()))>120):abort(403)
        raw=request.get_data(cache=True)
        data='\n'.join([request.method,request.path,stamp,nonce,hashlib.sha256(raw).hexdigest()])
        expected=hmac.new(key.encode(),data.encode(),hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected,request.headers.get('X-AGEB-Signature','')):abort(403)
        db.session.add(Replay(nonce=nonce));db.session.flush()
        Replay.query.filter(Replay.seen<now()-timedelta(minutes=5)).delete(synchronize_session=False)

    @app.post('/api/network/status')
    @csrf.exempt
    def network_status():
        try:bridge_auth();db.session.commit()
        except IntegrityError:db.session.rollback();abort(409)
        data=request.get_json(silent=True)
        if not isinstance(data,dict):abort(400)
        selected=data.get('school_key')
        if selected:
            if not isinstance(selected,str) or not re.fullmatch(r'AGEB-(ROOT|SCHOOL-[1-9][0-9]{0,9})',selected):abort(400)
            org=Org.query.filter_by(network_key=selected).first()
            return jsonify(linked=bool(org),status=org.status if org else 'not linked',live_payments=False)
        return jsonify(organizations=Org.query.count(),approved=Org.query.filter_by(status='approved').count(),
                       network_linked=Org.query.filter(Org.network_key.is_not(None)).count(),live_payments=False)

    @app.post('/api/network/invite')
    @csrf.exempt
    def network_invite():
        try:bridge_auth()
        except IntegrityError:db.session.rollback();abort(409)
        data=request.get_json(silent=True)
        if not isinstance(data,dict):abort(400)
        key=data.get('school_key');name=data.get('school_name')
        if not isinstance(key,str) or not re.fullmatch(r'AGEB-(ROOT|SCHOOL-[1-9][0-9]{0,9})',key) or not isinstance(name,str) or not 1<=len(name.strip())<=150:abort(400)
        if Org.query.filter_by(network_key=key).first():abort(409,description='School already linked.')
        NetworkInvite.query.filter_by(key=key,used=False).update({'used':True},synchronize_session=False)
        token=secrets.token_urlsafe(32);db.session.add(NetworkInvite(key=key,name=name.strip(),token_hash=digest(token),expires=now()+timedelta(minutes=20)))
        commit();return jsonify(invitation_code=token,expires_minutes=20,live_payments=False)

    @app.post('/api/network/organizations')
    @csrf.exempt
    def network_organizations():
        try:bridge_auth();db.session.commit()
        except IntegrityError:db.session.rollback();abort(409)
        rows=Org.query.order_by(Org.id.desc()).limit(200).all()
        return jsonify(organizations=[dict(code=o.code,name=o.name,kind=o.kind,status=o.status,
                                           linked=bool(o.network_key)) for o in rows],live_payments=False)

    @app.post('/api/network/review')
    @csrf.exempt
    def network_review():
        try:bridge_auth()
        except IntegrityError:db.session.rollback();abort(409)
        data=request.get_json(silent=True)
        if not isinstance(data,dict):abort(400)
        code_value=data.get('code');action=data.get('action');reason=data.get('reason');actor=data.get('actor')
        if (not isinstance(code_value,str) or not re.fullmatch(r'APO-[A-F0-9]{20}',code_value)
            or action not in ('approve','suspend') or not isinstance(reason,str) or not 1<=len(reason.strip())<=150
            or not isinstance(actor,str) or not re.fullmatch(r'[1-9][0-9]{0,9}',actor)):abort(400)
        org=Org.query.filter_by(code=code_value).with_for_update().first_or_404()
        if action=='approve' and data.get('documents_checked') is not True:abort(400)
        org.status='approved' if action=='approve' else 'suspended'
        org.records_authorized=action=='approve'
        audit(org,f'School control centre actor {actor}: {action}: {reason.strip()}')
        commit();return jsonify(code=org.code,status=org.status,live_payments=False)

    # Test-only automatic receipt path: never connects to a provider or credits real funds.
    def test_only():
        if (not app.testing or app.config['PRODUCTION'] or db.engine.url.get_backend_name()!='sqlite'
            or db.engine.url.database not in ('',None,':memory:')):abort(404)

    @app.post('/bill/<int:bid>/test-order')
    @role('owner','finance','payer')
    def test_order(bid):
        test_only();org,b=find_bill(bid,True);confirmed();amount=integer('amount')
        if b.voided or amount>b.amount-sum_paid(bid) or Entry.query.filter_by(bill_id=bid,status='pending').first():abort(409)
        p=Entry(bill_id=bid,number=code('TEST-APT-'),channel='Sandbox only',reference=code('TEST-REF-'),amount=amount,created_by=current_user.id,tracking=code('TEST-TRK-'))
        db.session.add(p);commit();return redirect(url_for('bill_detail',bid=bid))

    @app.post('/bill/<int:bid>/entry/<int:pid>/test-confirm')
    @role('owner','finance','payer')
    def test_confirm(bid,pid):
        test_only();org,b=find_bill(bid,True);confirmed()
        p=Entry.query.filter_by(id=pid,bill_id=bid,channel='Sandbox only').populate_existing().with_for_update().first_or_404()
        # Independently generated server-side fixture, never consumer input.
        result=dict(merchant_reference=p.number,order_tracking_id=p.tracking,currency='UGX',amount=p.amount,
                    status_code=1,payment_status_description='Completed',confirmation_code='TEST-'+p.tracking)
        conf=provider_confirmation(result,p.number,p.tracking,p.amount)
        if not conf:abort(409)
        if p.status=='verified' and p.confirmation==conf:return redirect(url_for('bill_detail',bid=bid))
        prior=sum_paid(bid)
        if p.status!='pending' or b.voided or p.amount>b.amount-prior:abort(409)
        try:p.receipt_details=receipt_snapshot(org,b,p,prior)
        except ValueError:abort(409)
        p.status='verified';p.confirmation=conf;p.receipt=code('TEST-APR-');p.reviewed=now();p.note='TEST ONLY; no money moved.'
        audit(org,'Synthetic provider receipt generated');commit();return redirect(url_for('bill_detail',bid=bid))

    @app.cli.command('init-db')
    def init_db():
        db.create_all();click.echo('Initialized independent AGEB Pay schema.')

    @app.cli.command('create-admin')
    @click.option('--email',prompt=True)
    @click.option('--name',prompt=True)
    @click.password_option()
    def create_admin(email,name,password):
        if len(password)<12 or not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+',email):raise click.ClickException('Use a valid email and password of at least 12 characters.')
        db.create_all()
        u=Account(email=email.lower(),name=name,role='admin');u.set_password(password);db.session.add(u);db.session.commit();click.echo('Administrator created.')

    @app.after_request
    def headers(res):
        res.headers['Content-Security-Policy']="default-src 'self'; style-src 'self'; img-src 'self' data:; script-src 'self'; form-action 'self'; frame-ancestors 'none'; base-uri 'self'"
        res.headers['X-Content-Type-Options']='nosniff';res.headers['X-Frame-Options']='DENY'
        res.headers['Referrer-Policy']='no-referrer'
        if request.endpoint not in ('home','static','health'):
            res.headers['Cache-Control']='no-store';res.headers['X-Robots-Tag']='noindex'
        return res

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(429)
    def error(e):
        db.session.rollback()
        if request.path.startswith('/api/'):return jsonify(error=e.name),e.code
        return render_template('error.html',error=e),e.code

    # Only explicitly initialize the local/test schema, or via CLI in production.
    if not app.config['PRODUCTION']:
        with app.app_context():
            # PostgreSQL can only be initialized explicitly; local demo uses SQLite.
            if db.engine.url.get_backend_name()=='sqlite':db.create_all()
    return app
