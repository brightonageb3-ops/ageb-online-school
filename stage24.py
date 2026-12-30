"""Stage 24: public demos and school profiles, onboarding, referrals, support and operations.
All workflows are local and opt-in. No external payment, email, AI or monitoring service.
"""
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
from io import BytesIO
import re
import secrets
import threading
import time
from flask import abort, flash, g, redirect, render_template, request, Response, url_for
from flask_login import current_user
from sqlalchemy import text
from sqlalchemy.orm import joinedload
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

ROOT = "https://ageb-online-school.onrender.com"
LANGUAGES = {
    "en": ("English", "Learn from anywhere", "Explore online lessons and school partnerships. Ask about programmes, admission and available services.", "Register as a learner", "Apply for a school partnership", "Try the demonstration", "Contact admissions"),
    "sw": ("Kiswahili", "Jifunze kutoka popote", "Gundua masomo ya mtandaoni na ushirikiano wa shule. Uliza kuhusu programu, uandikishaji na huduma zinazopatikana.", "Jisajili kama mwanafunzi", "Omba ushirikiano wa shule", "Jaribu onyesho", "Wasiliana na ofisi ya udahili"),
    "ar": ("العربية", "تعلّم من أي مكان", "استكشف الدروس عبر الإنترنت والشراكات المدرسية. استفسر عن البرامج والتسجيل والخدمات المتاحة.", "سجّل كطالب", "قدّم طلب شراكة مدرسية", "جرّب العرض التوضيحي", "تواصل مع قسم القبول"),
    "fr": ("Français", "Apprenez où que vous soyez", "Découvrez les cours en ligne et les partenariats scolaires. Renseignez-vous sur les programmes, les inscriptions et les services disponibles.", "Inscription des élèves", "Demander un partenariat scolaire", "Essayer la démonstration", "Contacter les admissions"),
}
CURRENCIES = ("UGX", "KES", "TZS", "RWF", "USD", "EUR", "GBP", "Other")
DEMO = {
    "learner": ("Learner experience", [("Next lesson", "Primary 4 Mathematics · 10:00–10:40"), ("Revision", "Fractions · practice quiz"), ("Progress", "3 of 5 fictional activities completed")]),
    "parent": ("Parent experience", [("Child", "Sample learner · P4"), ("Attendance", "4 of 5 fictional lessons"), ("Tuition", "UGX 100,000 of 200,000 · sample only")]),
    "teacher": ("Teacher experience", [("Today's lesson", "Senior 3 Biology · 11:00–11:40"), ("Preparation", "Cell structure · sample lesson plan"), ("Assessment", "Sample quiz · 5 fictional submissions")]),
    "school": ("School coordinator experience", [("Sample school", "Example Academy (fictional)"), ("Members", "24 fictional learners · 3 teachers"), ("Services", "Shared lessons, examinations and branded reports")]),
    "admin": ("School administration experience", [("Enrolment", "5 fictional applications awaiting review"), ("School partnerships", "2 fictional requests"), ("Finance", "Illustrative UGX 350,000 recorded; not a real balance")]),
}
CATEGORIES = ("Account access", "Admission", "Lessons", "Tuition records", "School partnership", "Technical issue", "Other")


def now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def install_stage24(app, db, User, roles_required):
    m = app.extensions["ageb_models"]
    School, Member, Invite, Audit, Programme, Fee, Claim, Invoice, Receipt, Order, CommercialReferral = (
        m[k] for k in ("PartnerSchool", "PartnerMember", "PartnerInvite", "Audit", "ProgrammeRequest",
                      "Fee", "PaymentClaim", "SchoolInvoice", "SchoolReceipt", "CommercialOrder", "CommercialReferral"))

    class SchoolProfile(db.Model):
        __tablename__ = "stage24_school_profile"
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id", ondelete="CASCADE"), primary_key=True)
        slug = db.Column(db.String(100), unique=True, nullable=False)
        about = db.Column(db.String(1800), nullable=False)
        programmes = db.Column(db.String(900), nullable=False)
        country = db.Column(db.String(100), nullable=False)
        curriculum = db.Column(db.String(150), nullable=False)
        preferred_currency = db.Column(db.String(8), nullable=False, default="UGX")
        languages = db.Column(db.String(120), nullable=False)
        logo = db.deferred(db.Column(db.LargeBinary))
        state = db.Column(db.String(15), nullable=False, default="draft", index=True)
        updated = db.Column(db.DateTime, nullable=False, default=now)
        school = db.relationship(School)

    class SchoolEnquiry(db.Model):
        __tablename__ = "stage24_school_enquiry"
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id", ondelete="CASCADE"), nullable=False, index=True)
        adult_name = db.Column(db.String(120), nullable=False)
        email = db.Column(db.String(255), nullable=False)
        programme = db.Column(db.String(120), nullable=False)
        message = db.Column(db.String(800), nullable=False)
        state = db.Column(db.String(15), nullable=False, default="new")
        created = db.Column(db.DateTime, nullable=False, default=now, index=True)
        __table_args__ = (db.UniqueConstraint("school_id", "email"),)

    class ReferralAgent(db.Model):
        __tablename__ = "stage24_referral_agent"
        id = db.Column(db.Integer, primary_key=True)
        code = db.Column(db.String(24), unique=True, nullable=False)
        label = db.Column(db.String(120), nullable=False)
        active = db.Column(db.Boolean, nullable=False, default=True)
        school_reward = db.Column(db.Integer, nullable=False, default=0)
        learner_reward = db.Column(db.Integer, nullable=False, default=0)
        created = db.Column(db.DateTime, nullable=False, default=now)

    class ReferralLead(db.Model):
        __tablename__ = "stage24_referral_lead"
        id = db.Column(db.Integer, primary_key=True)
        agent_id = db.Column(db.Integer, db.ForeignKey("stage24_referral_agent.id"), nullable=False, index=True)
        kind = db.Column(db.String(10), nullable=False)
        learner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"), unique=True)
        school_id = db.Column(db.Integer, db.ForeignKey("partner_school.id", ondelete="SET NULL"), unique=True)
        state = db.Column(db.String(15), nullable=False, default="pending", index=True)
        reward = db.Column(db.Integer, nullable=False, default=0)
        recorded_reference = db.Column(db.String(100), unique=True)
        created = db.Column(db.DateTime, nullable=False, default=now, index=True)
        agent = db.relationship(ReferralAgent)

    class SupportTicket(db.Model):
        __tablename__ = "stage24_support_ticket"
        id = db.Column(db.Integer, primary_key=True)
        owner_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="CASCADE"), nullable=False, index=True)
        category = db.Column(db.String(35), nullable=False)
        subject = db.Column(db.String(120), nullable=False)
        state = db.Column(db.String(15), nullable=False, default="open", index=True)
        created = db.Column(db.DateTime, nullable=False, default=now)
        updated = db.Column(db.DateTime, nullable=False, default=now, index=True)
        owner = db.relationship(User)

    class SupportMessage(db.Model):
        __tablename__ = "stage24_support_message"
        id = db.Column(db.Integer, primary_key=True)
        ticket_id = db.Column(db.Integer, db.ForeignKey("stage24_support_ticket.id", ondelete="CASCADE"), nullable=False, index=True)
        author_id = db.Column(db.Integer, db.ForeignKey("user.id", ondelete="SET NULL"))
        staff = db.Column(db.Boolean, nullable=False, default=False)
        body = db.Column(db.String(1800), nullable=False)
        created = db.Column(db.DateTime, nullable=False, default=now)

    m.update(Stage24SchoolProfile=SchoolProfile, Stage24SchoolEnquiry=SchoolEnquiry,
             Stage24ReferralAgent=ReferralAgent, Stage24ReferralLead=ReferralLead,
             Stage24SupportTicket=SupportTicket, Stage24SupportMessage=SupportMessage)

    def audit(action):
        db.session.add(Audit(actor_id=current_user.id, action=action))

    def confirm():
        if request.form.get("confirm") != "yes":
            abort(400, description="Confirm this action.")

    def field(name, length, optional=False):
        value = request.form.get(name, "").strip()
        if len(value) > length or (not value and not optional):
            abort(400, description=f"Enter a valid {name.replace('_', ' ')}.")
        return value

    def integer(name, max_value=10000000):
        raw = request.form.get(name, "")
        if not re.fullmatch(r"[0-9]{1,10}", raw) or not 0 <= int(raw) <= max_value:
            abort(400, description="Enter a valid whole UGX amount.")
        return int(raw)

    def commit():
        try:
            db.session.commit()
        except IntegrityError:
            db.session.rollback()
            abort(409, description="This record already exists or changed. Reload and try again.")

    def member():
        row = db.session.get(Member, current_user.id, populate_existing=True)
        if not row or not row.active or row.school.status != "approved":
            abort(403)
        return row

    def school_scope(sid, lock=False):
        if current_user.role != "admin":
            row = member()
            if row.school_id != sid or row.role != "coordinator":
                abort(403)
        q = School.query.filter_by(id=sid)
        if lock:
            q = q.populate_existing().with_for_update()
        school = q.first_or_404()
        if current_user.role != "admin":
            row = member()
            if school.status != "approved" or row.school_id != sid or row.role != "coordinator":
                abort(403)
        return school

    def slug_for(school):
        return (re.sub(r"[^a-z0-9]+", "-", school.name.lower()).strip("-")[:65] or "school") + "-" + str(school.id)

    def published(slug):
        if not re.fullmatch(r"[a-z0-9-]{1,100}", slug):
            abort(404)
        return SchoolProfile.query.join(School).filter(SchoolProfile.slug == slug,
            SchoolProfile.state == "published", School.status == "approved").first_or_404()

    def profile_logo(raw):
        # Decode bounded raster files and re-encode pixels to remove metadata.
        from PIL import Image, UnidentifiedImageError
        try:
            with Image.open(BytesIO(raw)) as im:
                if im.format not in ("PNG", "JPEG", "WEBP") or not (1 <= im.width <= 1200 and 1 <= im.height <= 1200) or getattr(im, "n_frames", 1) != 1:
                    raise ValueError()
                im.load()
                out = BytesIO()
                im.convert("RGBA" if "A" in im.getbands() else "RGB").save(out, "WEBP", quality=85)
                return out.getvalue()
        except (OSError, ValueError, UnidentifiedImageError, Image.DecompressionBombError):
            abort(400, description="Upload one PNG, JPEG or WebP logo, at most 1200 × 1200 pixels.")

    @app.get("/demo")
    def partner_stage24_demo():
        role = request.args.get("role", "school")
        if role not in DEMO:
            abort(404)
        return render_template("stage24_demo.html", role=role, demos=DEMO)

    @app.get("/quick-access")
    def partner_stage24_quick():
        language = request.args.get("language", "en")
        if language not in LANGUAGES:
            abort(404)
        return render_template("stage24_quick.html", languages=LANGUAGES, language=language, words=LANGUAGES[language])

    @app.get("/school-network/guide")
    def partner_stage24_guide():
        return render_template("stage24_guide.html")

    @app.route("/partners/schools/<int:sid>/launch", methods=["GET", "POST"])
    @roles_required("admin", "partner")
    def partner_stage24_launch(sid):
        school = school_scope(sid, lock=request.method == "POST")
        profile = db.session.get(SchoolProfile, sid, populate_existing=True)
        if request.method == "POST":
            confirm()
            action = request.form.get("action")
            if action == "save":
                if school.status != "approved":
                    abort(403)
                details = {k: field(k, limit) for k, limit in (("about", 1800), ("programmes", 900), ("country", 100),
                            ("curriculum", 150), ("languages", 120))}
                currency = request.form.get("preferred_currency")
                if currency not in CURRENCIES:
                    abort(400)
                upload = request.files.get("logo")
                replacement = None
                if upload and upload.filename:
                    raw = upload.stream.read(524289)
                    if len(raw) > 524288:
                        abort(400, description="School logo must be 512 KB or smaller.")
                    replacement = profile_logo(raw)
                if not profile:
                    profile = SchoolProfile(school_id=sid, slug=slug_for(school))
                    db.session.add(profile)
                for k, v in details.items():
                    setattr(profile, k, v)
                profile.preferred_currency = currency
                profile.state = "review"
                profile.updated = now()
                if replacement is not None:
                    profile.logo = replacement
                elif request.form.get("remove_logo") == "yes":
                    profile.logo = None
                audit(f"Submitted public school profile for review: school {sid}")
            elif action in ("publish", "hide") and current_user.role == "admin" and profile:
                if action == "publish" and (profile.state != "review" or school.status != "approved"):
                    abort(400)
                profile.state = "published" if action == "publish" else "draft"
                profile.updated = now()
                audit(f"Public profile school {sid}: {action}")
            else:
                abort(403)
            commit()
            flash("School profile saved. Public access requires AGEB approval.", "success")
            return redirect(url_for("partner_stage24_launch", sid=sid))
        coordinator = db.session.query(Member.user_id).join(User, Member.user_id == User.id).filter(
            Member.school_id == sid, Member.role == "coordinator", Member.active.is_(True),
            User.active.is_(True), User.approved.is_(True)).first()
        invites = Invite.query.filter_by(school_id=sid, revoked=False, used_at=None).filter(Invite.expires > now()).count()
        count = Member.query.filter_by(school_id=sid, active=True).count()
        enquiries = SchoolEnquiry.query.filter_by(school_id=sid).order_by(SchoolEnquiry.id.desc()).limit(100).all()
        return render_template("stage24_launch.html", school=school, profile=profile, currencies=CURRENCIES,
                               coordinator=bool(coordinator), invites=invites, count=count, enquiries=enquiries)

    @app.get("/schools")
    def partner_stage24_directory():
        query = SchoolProfile.query.join(School).filter(SchoolProfile.state == "published", School.status == "approved")
        page = request.args.get("page",1,type=int)
        profiles = query.options(joinedload(SchoolProfile.school)).order_by(School.name).paginate(page=max(1,min(50,page)),per_page=20,error_out=False)
        return render_template("stage24_directory.html", profiles=profiles)

    @app.route("/schools/<slug>", methods=["GET", "POST"])
    def partner_stage24_school_public(slug):
        profile = published(slug)
        school = profile.school
        if request.method == "POST":
            # Only signed-out adults submitting enquiries, never a child's record.
            if current_user.is_authenticated:
                abort(403)
            confirm()
            if request.form.get("website_extra", "").strip():
                flash("Enquiry received. The school will review your request.", "success")
                return redirect(url_for("partner_stage24_school_public", slug=slug))
            email = field("email", 255).lower()
            if not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
                abort(400, description="Enter a valid adult contact email.")
            fields = dict(adult_name=field("adult_name",120), email=email, programme=field("programme",120), message=field("message",800))
            if not SchoolEnquiry.query.filter_by(school_id=school.id,email=email).first():
                db.session.add(SchoolEnquiry(school_id=school.id, **fields))
                try:
                    db.session.commit()
                except IntegrityError:
                    db.session.rollback()
            flash("Enquiry received. The school will review your request.", "success")
            return redirect(url_for("partner_stage24_school_public", slug=slug))
        return render_template("stage24_school_public.html", profile=profile, school=school,
                               canonical=ROOT+url_for("partner_stage24_school_public",slug=slug))

    @app.get("/schools/<slug>/logo")
    def partner_stage24_school_logo(slug):
        profile = published(slug)
        if not profile.logo:
            abort(404)
        return Response(profile.logo, mimetype="image/webp", headers={"Cache-Control":"no-store"})

    @app.post("/partners/schools/<int:sid>/launch/enquiries/<int:eid>")
    @roles_required("admin","partner")
    def partner_stage24_enquiry_state(sid, eid):
        school_scope(sid, True)
        confirm()
        row = SchoolEnquiry.query.filter_by(school_id=sid,id=eid).with_for_update().first_or_404()
        state = request.form.get("state")
        if state not in ("new","contacted","enrolled","closed"):
            abort(400)
        row.state = state
        audit(f"School enquiry {eid} status {state} for school {sid}")
        commit()
        return redirect(url_for("partner_stage24_launch",sid=sid))

    def public_slugs():
        return [v[0] for v in db.session.query(SchoolProfile.slug).join(School).filter(
            SchoolProfile.state == "published", School.status == "approved").order_by(SchoolProfile.slug).limit(1000).all()]
    app.extensions["ageb_stage24_public_slugs"] = public_slugs

    # Attribution occurs in the same transaction as a new registration only.
    def attribute(kind, row_id, code):
        code = (code or "").strip().upper()
        if not re.fullmatch(r"AG-[A-F0-9]{12}", code):
            return
        agent = ReferralAgent.query.filter_by(code=code,active=True).first()
        if not agent:
            return
        db.session.add(ReferralLead(agent_id=agent.id,kind=kind,
                       learner_id=row_id if kind=="learner" else None,
                       school_id=row_id if kind=="school" else None))
    app.extensions["ageb_stage24_attribute"] = attribute
    def has_school_reward(sid):
        return ReferralLead.query.filter(ReferralLead.school_id==sid,ReferralLead.state.in_(("approved","paid"))).first() is not None
    app.extensions["ageb_stage24_school_reward"] = has_school_reward

    def qualified(lead):
        if lead.kind == "learner":
            user = db.session.get(User,lead.learner_id) if lead.learner_id else None
            if not user or user.role!="learner" or not user.active or not user.approved:
                return False
            # A positive staff-verified manual payment plus a positive ledger credit.
            # Existing payment confirmation / correction locks claim before fee.
            # Keep the same lock order and recheck ledger credit inside this transaction.
            claims = Claim.query.join(Fee, Claim.fee_id==Fee.id).filter(
                Fee.learner_id==user.id, Claim.status=="Verified", Claim.amount>0,
                Claim.reviewed_at.is_not(None), Claim.reviewed_by.is_not(None)).order_by(Claim.id).with_for_update(of=Claim).all()
            for claim in claims:
                fee = Fee.query.filter_by(id=claim.fee_id, learner_id=user.id).populate_existing().with_for_update().first()
                if fee and fee.paid>=claim.amount:
                    return True
            return False
        school = db.session.get(School,lead.school_id) if lead.school_id else None
        if not school or school.status!="approved" or db.session.get(CommercialReferral,school.id):
            return False
        settled = db.session.query(Order.id).join(Invoice,Order.invoice_id==Invoice.id).join(Receipt,Receipt.invoice_id==Invoice.id).filter(
            Order.school_id==school.id,Order.status=="fulfilled",Order.account_limit>0,
            Invoice.school_id==school.id,Invoice.voided.is_(False),Receipt.voided.is_(False),Order.unit_price>0,Invoice.amount==Order.quantity*Order.unit_price).group_by(
            Order.id,Order.quantity,Order.unit_price).having(db.func.sum(Receipt.amount)==Order.quantity*Order.unit_price).first()
        return settled is not None

    @app.route("/admin/stage24/referrals",methods=["GET","POST"])
    @roles_required("admin")
    def partner_stage24_referrals():
        if request.method == "POST":
            confirm()
            action=request.form.get("action")
            if action == "create":
                agent=ReferralAgent(code="AG-"+secrets.token_hex(6).upper(), label=field("label",120),
                                    school_reward=integer("school_reward"), learner_reward=integer("learner_reward"))
                db.session.add(agent)
                audit("Created referral agent")
            elif action=="update":
                agent=ReferralAgent.query.filter_by(id=integer("agent_id",2147483647)).with_for_update().first_or_404()
                agent.school_reward=integer("school_reward"); agent.learner_reward=integer("learner_reward")
                agent.active=request.form.get("active")=="yes"
                audit(f"Updated agent {agent.id} rates and status")
            else: abort(400)
            commit()
            return redirect(url_for("partner_stage24_referrals"))
        agents=ReferralAgent.query.order_by(ReferralAgent.id.desc()).limit(100).all()
        leads=ReferralLead.query.options(joinedload(ReferralLead.agent)).order_by(ReferralLead.id.desc()).limit(200).all()
        return render_template("stage24_referrals.html",agents=agents,leads=leads)

    @app.post("/admin/stage24/referrals/<int:lid>")
    @roles_required("admin")
    def partner_stage24_referral_review(lid):
        confirm()
        initial=db.session.get(ReferralLead,lid)
        if not initial: abort(404)
        # Serialize school referrals with the existing institutional reward workflow.
        if initial.school_id:
            School.query.filter_by(id=initial.school_id).with_for_update().first_or_404()
        elif initial.learner_id:
            User.query.filter_by(id=initial.learner_id).with_for_update().first_or_404()
        lead=ReferralLead.query.filter_by(id=lid).populate_existing().with_for_update().first_or_404()
        action=request.form.get("action")
        if action=="approve" and lead.state=="pending":
            if not qualified(lead):
                abort(409,description="Approval requires an eligible confirmed account and verified payment; no duplicate school rewards.")
            lead.reward=lead.agent.school_reward if lead.kind=="school" else lead.agent.learner_reward
            if lead.reward<=0:
                abort(409,description="Set a positive agreed reward before approval, or reject this referral.")
            lead.state="approved"
        elif action=="paid" and lead.state=="approved":
            if not qualified(lead) or lead.reward<=0:
                abort(409,description="Recheck verified payment and the approved reward before recording an external settlement.")
            lead.recorded_reference=field("reference",100)
            lead.state="paid"
        elif action=="reject" and lead.state in ("pending","approved"):
            lead.state="rejected"
        else: abort(400)
        audit(f"Referral {lid}: {action}")
        commit()
        return redirect(url_for("partner_stage24_referrals"))

    @app.route("/support-centre",methods=["GET","POST"])
    @roles_required("admin","teacher","learner","parent","partner")
    def partner_stage24_support():
        if current_user.role=="partner": member()
        if request.method=="POST":
            confirm()
            category=request.form.get("category")
            if category not in CATEGORIES: abort(400)
            if SupportTicket.query.filter_by(owner_id=current_user.id,state="open").count()>=20:
                abort(409,description="Please continue your existing support tickets before opening another.")
            body=field("body",1800)
            ticket=SupportTicket(owner_id=current_user.id,subject=field("subject",120),category=category)
            db.session.add(ticket); db.session.flush()
            db.session.add(SupportMessage(ticket_id=ticket.id,author_id=current_user.id,staff=current_user.role=="admin",body=body))
            commit()
            return redirect(url_for("partner_stage24_ticket",tid=ticket.id))
        query=SupportTicket.query
        if current_user.role!="admin": query=query.filter_by(owner_id=current_user.id)
        tickets=query.options(joinedload(SupportTicket.owner)).order_by(SupportTicket.updated.desc()).limit(150).all()
        return render_template("stage24_support.html",tickets=tickets,categories=CATEGORIES)

    @app.route("/support-centre/<int:tid>",methods=["GET","POST"])
    @roles_required("admin","teacher","learner","parent","partner")
    def partner_stage24_ticket(tid):
        if current_user.role=="partner": member()
        q=SupportTicket.query.filter_by(id=tid)
        if current_user.role!="admin": q=q.filter_by(owner_id=current_user.id)
        ticket=(q.with_for_update() if request.method=="POST" else q).first_or_404()
        if request.method=="POST":
            confirm()
            action=request.form.get("action")
            if action=="reply" and ticket.state=="open":
                if SupportMessage.query.filter_by(ticket_id=tid).count()>=100:
                    abort(409,description="This thread is full. Contact administration for further help.")
                db.session.add(SupportMessage(ticket_id=tid,author_id=current_user.id,staff=current_user.role=="admin",body=field("body",1800)))
            elif action in ("close","reopen") and current_user.role=="admin":
                ticket.state="closed" if action=="close" else "open"
                audit(f"Support ticket {tid}: {action}")
            else: abort(403)
            ticket.updated=now()
            commit()
            return redirect(url_for("partner_stage24_ticket",tid=tid))
        messages=SupportMessage.query.filter_by(ticket_id=tid).order_by(SupportMessage.id).limit(100).all()
        return render_template("stage24_ticket.html",ticket=ticket,messages=messages)

    # Bounded, process-local aggregates. No paths, account IDs, query strings, IPs,
    # sensitive exception contents, scheduled requests or database writes.
    sample=deque(maxlen=400)
    sample_lock=threading.Lock()
    boot=now()
    @app.before_request
    def stage24_start():
        g.stage24_start=time.monotonic()
    @app.after_request
    def stage24_observe(response):
        if hasattr(g,"stage24_start") and request.endpoint not in ("static","health"):
            with sample_lock:
                sample.append((response.status_code,int((time.monotonic()-g.stage24_start)*1000)))
        return response

    @app.get("/admin/stage24/monitor")
    @roles_required("admin")
    def partner_stage24_monitor():
        with sample_lock: readings=list(sample)
        n=len(readings); counts=Counter(c//100 for c,_ in readings)
        slow=sum(ms>=1500 for _,ms in readings)
        mean=round(sum(ms for _,ms in readings)/n) if n else None
        try:
            db.session.execute(text("SELECT 1")); connected=True
        except SQLAlchemyError:
            db.session.rollback();connected=False
        return render_template("stage24_monitor.html",requests_count=n,server_errors=counts[5],
                               client_errors=counts[4],slow=slow,mean=mean,connected=connected,boot=boot)

    @app.get("/admin/stage24/growth")
    @roles_required("admin")
    def partner_stage24_growth():
        cutoff=now()-timedelta(days=30)
        school_counts=dict(db.session.query(School.status,db.func.count(School.id)).group_by(School.status).all())
        new_schools=School.query.filter(School.created>=cutoff).count()
        new_approved=School.query.filter(School.created>=cutoff,School.status=="approved").count()
        learner_counts=dict(db.session.query(User.approved,db.func.count(User.id)).filter(User.role=="learner",User.active.is_(True)).group_by(User.approved).all())
        orders=dict(db.session.query(Order.status,db.func.count(Order.id)).group_by(Order.status).all())
        referrals=dict(db.session.query(ReferralLead.state,db.func.count(ReferralLead.id)).group_by(ReferralLead.state).all())
        enquiries=dict(db.session.query(SchoolEnquiry.state,db.func.count(SchoolEnquiry.id)).group_by(SchoolEnquiry.state).all())
        confirmed_receipts=db.session.query(db.func.coalesce(db.func.sum(Receipt.amount),0)).join(Invoice,Receipt.invoice_id==Invoice.id).filter(
            Receipt.voided.is_(False),Invoice.voided.is_(False),Receipt.verified_at>=cutoff).scalar()
        due_rewards=db.session.query(db.func.coalesce(db.func.sum(ReferralLead.reward),0)).filter_by(state="approved").scalar()
        ticket_counts=dict(db.session.query(SupportTicket.state,db.func.count(SupportTicket.id)).group_by(SupportTicket.state).all())
        published_count=SchoolProfile.query.join(School).filter(SchoolProfile.state=="published",School.status=="approved").count()
        outreach=dict(db.session.query(m["Stage18Enquiry"].status,db.func.count(m["Stage18Enquiry"].id)).group_by(m["Stage18Enquiry"].status).all())
        return render_template("stage24_growth.html",schools=school_counts,new_schools=new_schools,new_approved=new_approved,
            learners=learner_counts,orders=orders,referrals=referrals,enquiries=enquiries,received=confirmed_receipts,
            due_rewards=due_rewards,tickets=ticket_counts,published_count=published_count,outreach=outreach)
