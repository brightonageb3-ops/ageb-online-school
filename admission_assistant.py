"""Rule-based admissions assistant; never lets a language model authorize access or money."""
from datetime import datetime, timezone
from flask import abort, flash, redirect, render_template, request, url_for
from flask_login import current_user
from academic_planning import EAT
from class_routing import CLASS_GROUPS, NON_SCHOOL, valid_class
from course_catalog import COURSES, MONTHLY_TUITION
from tuition_progress import payment_percent

# Restricted pre-admission sessions have no access beyond these endpoints.
PAYMENT_ENDPOINTS = frozenset(("tuition_payments", "online_checkout", "refresh_online",
                              "payment_receipt", "online_receipt"))
PENDING_ENDPOINTS = PAYMENT_ENDPOINTS | frozenset(("admission_portal", "logout", "gateway_callback"))

def now_utc():
    return datetime.now(timezone.utc).replace(tzinfo=None)

def published_bill(course, grade):
    # Match the currently published price table, not an inferred P1 price.
    if course=="primary":
        if grade in ("P2","P3","P4","P5"): return 200000, "first term"
        if grade in ("P6","P7"): return 250000, "first term"
        return None
    if course in ("olevel","alevel") and valid_class(course,grade):
        return 350000, "first term"
    if course in COURSES and course not in CLASS_GROUPS:
        return MONTHLY_TUITION, "first month"
    return None

def install_admission_assistant(app, db, User, roles_required):
    m=app.extensions["ageb_models"]
    Fee, Programme, Pref, Claim, Online, Audit = (m[k] for k in
        ("Fee","ProgrammeRequest","SchoolEmailPreference","PaymentClaim","OnlinePayment","Audit"))
    class AdmissionSettings(db.Model):
        id=db.Column(db.Integer,primary_key=True)
        enabled=db.Column(db.Boolean,nullable=False,default=False)
        minimum=db.Column(db.Integer,nullable=False,default=50)
        cursor=db.Column(db.Integer,nullable=False,default=0)
        last_run=db.Column(db.DateTime)
        last_approved=db.Column(db.Integer,nullable=False,default=0)
    class AdmissionCase(db.Model):
        user_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        fee_id=db.Column(db.Integer,db.ForeignKey("fee.id"),nullable=False,unique=True)
        programme_id=db.Column(db.Integer,db.ForeignKey("programme_request.id"),nullable=False,unique=True)
        created=db.Column(db.DateTime,nullable=False,default=now_utc)
        approved_at=db.Column(db.DateTime)
        approved_minimum=db.Column(db.Integer)
        approved_paid=db.Column(db.Integer)
        approved_bill=db.Column(db.Integer)
        user=db.relationship(User)
        fee=db.relationship(Fee)
        programme=db.relationship(Programme)
    m.update(AdmissionSettings=AdmissionSettings,AdmissionCase=AdmissionCase)
    def settings(lock=False):
        q=AdmissionSettings.query.filter_by(id=1)
        return q.populate_existing().with_for_update().first() if lock else q.first()
    def eligible_session(user):
        return bool(user and user.role=="learner" and user.active and not user.approved
                    and db.session.get(AdmissionCase,user.id))
    def eligible_registration(user):
        # Manual applications may view their own status but cannot use
        # payment routes without an AdmissionCase or enter private classes.
        return bool(user and user.role=="learner" and user.active and not user.approved
                    and Programme.query.filter_by(learner_id=user.id).first())
    def pending_access(user, endpoint):
        return bool((endpoint in PENDING_ENDPOINTS and eligible_session(user)) or
                    (endpoint in ("admission_portal", "logout", "partner_profile_photo", "partner_profile_photo_image") and eligible_registration(user)))
    def verified(user):
        p=db.session.get(Pref,user.id)
        return bool(p and p.verified and p.email==user.email)
    def bill_allowed(user, fee):
        if user.approved: return True
        row=db.session.get(AdmissionCase,user.id)
        return bool(eligible_session(user) and verified(user) and row and row.fee_id==fee.id
                    and fee.learner_id==user.id)
    def valid_details(user, programme):
        if not programme or programme.learner_id!=user.id or programme.status not in ("Requested","Accepted") or programme.course not in COURSES:
            return False
        profile=app.extensions["ageb_class_routing"]["profile"](user.id)
        if programme.course in CLASS_GROUPS:
            return bool(valid_class(programme.course,programme.stage) and profile and
                        (profile.confirmed or profile.requested)==programme.stage)
        return bool(profile and profile.confirmed==NON_SCHOOL and programme.stage in
                    ("Not specified","Beginner","Intermediate","Advanced"))
    def create_case(user, programme, existing_fee_id=None):
        if not user or not user.active or user.approved or user.role!="learner":
            return False
        if db.session.get(AdmissionCase,user.id) or not valid_details(user,programme): return False
        if existing_fee_id is not None:
            bill=Fee.query.filter_by(id=existing_fee_id,learner_id=user.id).with_for_update().first()
            if not bill or not 0<bill.amount or not 0<=bill.paid<=bill.amount: return False
        else:
            price=published_bill(programme.course,programme.stage)
            if not price: return False
            if Fee.query.filter_by(learner_id=user.id).first(): return False # never duplicate an existing bill
            amount, period=price
            bill=Fee(learner_id=user.id,term=f"Admission - {period} - {datetime.now(EAT).date().isoformat()}",amount=amount,paid=0)
            db.session.add(bill); db.session.flush()
        db.session.add(AdmissionCase(user_id=user.id,fee_id=bill.id,programme_id=programme.id))
        return True
    def register(user,programme):
        s=settings(lock=True)
        if s and s.enabled:
            return create_case(user,programme)
        return False
    def verified_money(fee):
        # Count only actual staff-verified references and LIVE provider confirmations.
        # The ledger must agree exactly; manually entered credits alone never qualify.
        manual=db.session.query(db.func.coalesce(db.func.sum(Claim.amount),0)).filter(
            Claim.fee_id==fee.id,Claim.status=="Verified",Claim.reviewed_by.is_not(None),
            Claim.reviewed_at.is_not(None)).scalar()
        online=db.session.query(db.func.coalesce(db.func.sum(Online.amount),0)).filter(
            Online.fee_id==fee.id,Online.mode=="live",Online.status=="Verified",
            Online.confirmation.is_not(None),Online.verified_at.is_not(None)).scalar()
        return int(manual)+int(online)
    def review(row,minimum, lock=False):
        user=row.user
        if not user or not user.active or user.role!="learner": return "Account disabled or ineligible",verified_money(row.fee)
        if user.approved: return "Approved",verified_money(row.fee)
        p=row.programme
        if lock:
            p=Programme.query.filter_by(id=row.programme_id).populate_existing().with_for_update().first()
            m["LearnerClass"].query.filter_by(user_id=user.id).populate_existing().with_for_update().first()
        if not valid_details(user,p):
            return "Programme or class needs staff review",0
        fee=Fee.query.filter_by(id=row.fee_id).populate_existing()
        if lock: fee=fee.with_for_update()
        fee=fee.first()
        if not fee or fee.learner_id!=user.id or not 0<fee.amount or not 0<=fee.paid<=fee.amount:
            return "Bill needs staff review",0
        money=verified_money(fee)
        if money!=fee.paid: return "Payment ledger needs staff reconciliation",money
        if not verified(user): return "Verify email",money
        if money*100<minimum*fee.amount: return "Awaiting verified tuition",money
        return "Ready",money
    def approve_one(uid,s):
        # Lock the learner and admission bill, serialize against edits/payments.
        user=User.query.filter_by(id=uid,role="learner").populate_existing().with_for_update().first()
        row=AdmissionCase.query.filter_by(user_id=uid).populate_existing().with_for_update().first()
        if not s.enabled or not user or not row or user.approved or not user.active: return False
        status,money=review(row,s.minimum,lock=True)
        if status!="Ready": return False
        user.approved=True
        app.extensions["ageb_class_routing"]["confirm_registration"](uid)
        row.programme.status="Accepted"
        row.approved_at=now_utc();row.approved_minimum=s.minimum
        row.approved_paid=money;row.approved_bill=row.fee.amount
        # Separate admission record identifies machine action; do not impersonate admin.
        app.extensions["ageb_email_admitted"](user)
        return True
    def run(limit=10):
        s=settings(lock=True)
        if not s or not s.enabled:
            db.session.rollback();return {"enabled":False,"approved":0,"checked":0}
        # Bounded rotating scan so unpaid accounts do not block later candidates.
        q=AdmissionCase.query.join(User,AdmissionCase.user_id==User.id).filter(
            User.role=="learner",User.active.is_(True),User.approved.is_(False))
        rows=q.filter(AdmissionCase.user_id>s.cursor).order_by(AdmissionCase.user_id).limit(limit).all()
        if not rows and s.cursor:
            s.cursor=0; rows=q.order_by(AdmissionCase.user_id).limit(limit).all()
        approved=0
        for row in rows:
            s.cursor=row.user_id
            if approve_one(row.user_id,s): approved+=1
        s.last_run=now_utc();s.last_approved=approved
        db.session.commit()
        return {"enabled":True,"approved":approved,"checked":len(rows)}
    @app.route("/admission",methods=["GET","POST"])
    @roles_required("learner")
    def admission_portal():
        user=db.session.get(User,current_user.id)
        if user.approved: return redirect(url_for("dashboard"))
        if not pending_access(user, "admission_portal"): abort(403)
        row=db.session.get(AdmissionCase,user.id)
        if not row:
            # Older applicants can opt into the same published-price process,
            # but never create an invoice on top of a previous bill or ambiguous request.
            if request.method=="POST":
                if request.form.get("action")!="prepare" or request.form.get("confirm")!="yes": abort(400)
                s=settings(lock=True)
                user=User.query.filter_by(id=user.id,role="learner").populate_existing().with_for_update().first()
                if s and s.enabled and app.extensions["ageb_pending_email"]["ready"]() and user:
                    programmes=Programme.query.filter(Programme.learner_id==user.id,Programme.status.in_(("Requested","Accepted"))).all()
                    if len(programmes)==1 and create_case(user,programmes[0]):
                        db.session.commit(); flash("Your admission requirements and first bill are prepared.","success")
                        return redirect(url_for("admission_portal"))
                db.session.rollback(); flash("This application needs staff review. No additional bill was created.","warning")
                return redirect(url_for("admission_portal"))
            s=settings()
            return render_template("admission_portal.html",case=None,can_prepare=bool(s and s.enabled and app.extensions["ageb_pending_email"]["ready"]()))
        s=settings()
        email=app.extensions["ageb_pending_email"]
        if request.method=="POST":
            action=request.form.get("action")
            if action=="request_verify":
                if not user.check_password(request.form.get("password","")[:201]):
                    flash("Enter your current password to request a code.","danger")
                elif email["request"](user):
                    db.session.commit(); flash("Verification code queued. Allow time for delivery.","success")
                else: flash("Email configuration or request limit prevented sending. Try later or contact AGEB.","warning")
            elif action=="verify":
                if email["consume"](user,request.form.get("code","").strip()):
                    db.session.commit();flash("Email verified.","success")
                else:
                    db.session.rollback();flash("Invalid or expired code.","danger")
            elif action=="check":
                pass
            else: abort(400)
            # An explicit check or successful verification can finish admission immediately.
            s=settings(lock=True)
            if s and s.enabled and approve_one(user.id,s):
                db.session.commit();flash("Your admission requirements are complete. Welcome to AGEB!","success")
                return redirect(url_for("dashboard"))
            db.session.commit()
            return redirect(url_for("admission_portal"))
        minimum=s.minimum if s else 50
        status,money=review(row,minimum)
        return render_template("admission_portal.html",case=row,status=status,verified=verified(user),
            enabled=bool(s and s.enabled),minimum=minimum,progress=payment_percent(row.fee.amount,money),
            needed=max(0,(row.fee.amount*minimum+99)//100-money),money=money)
    @app.route("/admin/admission-assistant",methods=["GET","POST"])
    @roles_required("admin")
    def admission_assistant():
        if request.method=="POST":
            action=request.form.get("action")
            if action=="save":
                try: minimum=int(request.form.get("minimum",""))
                except ValueError: abort(400)
                enabled=request.form.get("enabled")=="yes"
                if not 1<=minimum<=100 or (enabled and request.form.get("confirm")!="yes"):
                    abort(400,description="Choose 1–100% and explicitly confirm the automatic admission policy.")
                if enabled and not app.extensions["ageb_pending_email"]["ready"]():
                    abort(400,description="Enable and test school email automation first.")
                s=settings(lock=True)
                if not s:
                    s=AdmissionSettings(id=1);db.session.add(s)
                s.enabled=enabled;s.minimum=minimum
                db.session.add(Audit(actor_id=current_user.id,action=f"Admission assistant {'enabled' if enabled else 'paused'}; minimum {minimum}%"))
                db.session.commit();flash("Admission policy saved.","success")
            elif action=="run":
                result=run();flash(f"Assistant checked {result['checked']} applications and approved {result['approved']}.","info")
            elif action=="invite":
                # Explicitly opt in an older application; no invoice if any existing bill.
                s=settings(lock=True)
                if not s or not s.enabled: abort(400)
                uid=request.form.get("user_id",type=int)
                user=User.query.filter_by(id=uid,role="learner",active=True,approved=False).with_for_update().first_or_404()
                rows=Programme.query.filter(Programme.learner_id==uid,Programme.status.in_(("Requested","Accepted"))).all()
                raw_bill=request.form.get("existing_bill","").strip()
                try: existing=int(raw_bill) if raw_bill else None
                except ValueError: abort(400)
                if len(rows)!=1 or not create_case(user,rows[0],existing):
                    abort(400,description="Choose a valid existing bill for this learner, or use the published price only if no bill exists and there is exactly one request.")
                db.session.add(Audit(actor_id=current_user.id,action=f"Added pending learner {uid} to admissions assistant"))
                db.session.commit();flash("Restricted admission portal and first bill prepared for learner.","success")
            else: abort(400)
            return redirect(url_for("admission_assistant"))
        s=settings(); minimum=s.minimum if s else 50
        page=max(1,min(request.args.get("page",1,type=int),10000))
        cases=AdmissionCase.query.order_by(AdmissionCase.created.desc(),AdmissionCase.user_id.desc()).offset((page-1)*30).limit(31).all()
        has_next=len(cases)>30; cases=cases[:30]
        entries=[]
        for row in cases:
            status,money=review(row,minimum)
            if row.approved_at and (not row.user.active or not row.user.approved or not verified(row.user) or money*100<row.approved_minimum*row.fee.amount or money!=row.fee.paid):
                status="Review previous automatic approval"
            entries.append((row,status,money))
        old=User.query.filter(User.role=="learner",User.active.is_(True),User.approved.is_(False),
            ~User.id.in_(db.session.query(AdmissionCase.user_id))).order_by(User.id).limit(100).all()
        from gateway import enabled as gateway_enabled, mode as gateway_mode
        payment_ready=bool(m["PaymentMethod"].query.filter_by(enabled=True).first()) or (gateway_enabled() and gateway_mode()=="live")
        return render_template("admission_assistant.html",payment_ready=payment_ready,settings=s,minimum=minimum,entries=entries,older=old,page=page,has_next=has_next,
            old_bills=Fee.query.filter(Fee.learner_id.in_([u.id for u in old]),Fee.amount>0).order_by(Fee.learner_id,Fee.id).all(),
            email_ready=app.extensions["ageb_pending_email"]["ready"](),
            totals=dict(pending=User.query.filter_by(role="learner",active=True,approved=False).count(),
                automated=AdmissionCase.query.filter(AdmissionCase.approved_at.is_not(None)).count()))
    app.extensions.update(ageb_admission_session=eligible_session,ageb_pending_access=pending_access,ageb_admission_verified=verified,
        ageb_admission_bill_allowed=bill_allowed,ageb_admission_register=register,ageb_admission_run=run,ageb_admission_review=review,
        ageb_admission_enabled=lambda: bool(settings() and settings().enabled))
