"""Stage 21E: licensed staff resource exchange and specialist service proposals."""
from datetime import timedelta
from io import BytesIO
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename
from academic_planning import local_today, parse_day
from class_routing import CLASS_NAMES
from school_partnerships import now
from teacher_coordination import SUBJECTS

ROLES=("admin","teacher","partner")
TYPES=("Lesson plan","Notes","Revision resource","Practice assessment","Other")
MAX_PDF=2*1024*1024
MAX_TOTAL=50*1024*1024
MAX_PRICE=100000000

def install_school_marketplace(app,db,User,Classroom,roles_required):
    m=app.extensions["ageb_models"]
    School,Member,Profile,Audit=(m[k] for k in ("PartnerSchool","PartnerMember","SpecialistProfile","Audit"))
    ops=app.extensions["ageb_specialist_ops"]

    class MarketResource(db.Model):
        __tablename__="market_resource"
        id=db.Column(db.Integer,primary_key=True)
        owner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
        title=db.Column(db.String(150),nullable=False)
        subject=db.Column(db.String(100),nullable=False,index=True)
        grade=db.Column(db.String(12),nullable=False,index=True)
        kind=db.Column(db.String(30),nullable=False)
        description=db.Column(db.String(750),nullable=False)
        rights=db.Column(db.String(500),nullable=False)
        price=db.Column(db.Integer,nullable=False,default=0)
        filename=db.Column(db.String(150),nullable=False)
        size=db.Column(db.Integer,nullable=False)
        pdf=db.deferred(db.Column(db.LargeBinary,nullable=False))
        status=db.Column(db.String(12),nullable=False,default="pending",index=True)
        review_note=db.Column(db.String(500),nullable=False,default="")
        staff_downloads=db.Column(db.Integer,nullable=False,default=0)
        created=db.Column(db.DateTime,nullable=False,default=now)
        owner=db.relationship(User)
        __table_args__=(db.CheckConstraint("price>=0 AND price<=100000000",name="market_price_range"),)

    class MarketGrant(db.Model):
        __tablename__="market_grant"
        resource_id=db.Column(db.Integer,db.ForeignKey("market_resource.id"),primary_key=True)
        school_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),primary_key=True,index=True)
        price=db.Column(db.Integer,nullable=False)
        status=db.Column(db.String(12),nullable=False,default="requested",index=True)
        review_note=db.Column(db.String(500),nullable=False,default="")
        verified_reference=db.Column(db.String(120),nullable=False,default="")
        downloads=db.Column(db.Integer,nullable=False,default=0)
        requested=db.Column(db.DateTime,nullable=False,default=now)
        updated=db.Column(db.DateTime,nullable=False,default=now)
        resource=db.relationship(MarketResource)
        school=db.relationship(School)

    class MarketAgreement(db.Model):
        __tablename__="market_agreement"
        id=db.Column(db.Integer,primary_key=True)
        school_id=db.Column(db.Integer,db.ForeignKey("partner_school.id"),nullable=False,index=True)
        profile_id=db.Column(db.Integer,db.ForeignKey("specialist_profile.id"),nullable=False)
        teacher_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
        subject=db.Column(db.String(100),nullable=False)
        grade=db.Column(db.String(12),nullable=False)
        title=db.Column(db.String(150),nullable=False)
        responsibilities=db.Column(db.String(2000),nullable=False)
        fee=db.Column(db.Integer,nullable=False)
        starts=db.Column(db.Date,nullable=False)
        ends=db.Column(db.Date,nullable=False)
        status=db.Column(db.String(12),nullable=False,default="requested",index=True)
        teacher_note=db.Column(db.String(500),nullable=False,default="")
        admin_note=db.Column(db.String(500),nullable=False,default="")
        created=db.Column(db.DateTime,nullable=False,default=now)
        accepted_at=db.Column(db.DateTime)
        approved_at=db.Column(db.DateTime)
        updated=db.Column(db.DateTime,nullable=False,default=now)
        school=db.relationship(School)
        teacher=db.relationship(User)
        profile=db.relationship(Profile)
        __table_args__=(db.CheckConstraint("fee>=0 AND fee<=100000000",name="market_agreement_fee_range"),)

    m.update(MarketResource=MarketResource,MarketGrant=MarketGrant,MarketAgreement=MarketAgreement)
    R,G,A=MarketResource,MarketGrant,MarketAgreement

    def member():
        if not current_user.active or not current_user.approved:abort(403)
        if current_user.role!="partner":return None
        p=ops["membership"]()
        if p.role not in ("teacher","coordinator"):abort(403)
        return p

    def clean(name,length,required=True):
        value=request.form.get(name,"").strip()
        if len(value)>length or (required and not value):abort(400,description=f"Enter a valid {name.replace('_',' ')}.")
        return value

    def number(name,low=1,high=2147483647,source=None):
        source=request.form if source is None else source
        raw=source.get(name,"")
        if not raw.isascii() or not raw.isdecimal() or len(raw)>10 or not low<=int(raw)<=high:
            abort(400,description=f"Choose a valid {name.replace('_',' ')}.")
        return int(raw)

    def confirm():
        if request.form.get("confirm")!="yes":abort(400,description="Confirm this action.")

    def audit(text):
        db.session.add(Audit(actor_id=current_user.id,action=text))

    def done(endpoint,message,**kwargs):
        db.session.commit();flash(message,"success")
        return redirect(url_for(endpoint,**kwargs))

    def creator_active(r):
        u=db.session.get(User,r.owner_id,populate_existing=True)
        if not u or not u.active or not u.approved:return False
        if u.role in ("teacher","admin"):return True
        p=db.session.get(Member,u.id,populate_existing=True) if u.role=="partner" else None
        return bool(p and p.active and p.school.status=="approved" and
                    (p.role=="coordinator" or p.role=="teacher" and p.grade==r.grade))

    def can_list(r,p):
        if current_user.role=="admin" or r.owner_id==current_user.id:return True
        return bool(r.status=="published" and creator_active(r) and
                    (not p or p.role=="coordinator" or p.grade==r.grade))

    def resource(rid,p,lock=False):
        q=R.query.filter_by(id=rid)
        if lock:q=q.populate_existing().with_for_update()
        r=q.first_or_404()
        if not can_list(r,p):abort(404)
        return r

    def coordinator(p):
        return bool(p and p.role=="coordinator")

    def grade_subject():
        grade,subject=request.form.get("grade"),request.form.get("subject")
        if grade not in CLASS_NAMES or subject not in SUBJECTS:abort(400,description="Choose a valid exact class and subject.")
        return grade,subject

    def valid_profile(profile):
        return bool(profile and profile.status=="verified" and ops["can_teach"](profile.teacher,profile.grade))

    def lock_partner_schools(*ids):
        for sid in sorted(set(i for i in ids if i)):
            School.query.filter_by(id=sid).populate_existing().with_for_update().first_or_404()

    def own_school(uid):
        p=db.session.get(Member,uid)
        return p.school_id if p else None

    def school_permission(p,sid):
        return current_user.role=="admin" or bool(coordinator(p) and p.school_id==sid)

    def own_grant(r,p):
        return db.session.get(G,(r.id,p.school_id)) if p else None

    def can_download(r,p,g):
        if current_user.role=="admin" or r.owner_id==current_user.id:return True
        if r.status!="published" or not creator_active(r):return False
        if current_user.role=="teacher":return r.price==0
        return bool(p and (p.role=="coordinator" or p.grade==r.grade) and g and g.status=="approved" and g.price==r.price)

    def can_agreement(a,p):
        return current_user.role=="admin" or a.teacher_id==current_user.id or bool(coordinator(p) and p.school_id==a.school_id)

    def agreement_valid(a):
        return bool(a.school.status=="approved" and valid_profile(a.profile) and a.profile.teacher_id==a.teacher_id and
                    a.profile.grade==a.grade and a.profile.subject==a.subject)

    def get_agreement(aid,p,write=False):
        a=db.get_or_404(A,aid)
        if not can_agreement(a,p):abort(404)
        if write:
            lock_partner_schools(a.school_id,own_school(a.teacher_id),p.school_id if p else None)
            User.query.filter_by(id=a.teacher_id).populate_existing().with_for_update().first_or_404()
            Profile.query.filter_by(id=a.profile_id).populate_existing().with_for_update().first_or_404()
            a=A.query.filter_by(id=aid).populate_existing().with_for_update().first_or_404()
            p=member()
            if not can_agreement(a,p):abort(404)
        return a,p

    def paginate(q,per=24):
        page=number("page",source=request.args) if request.args.get("page") else 1
        if page>10000:abort(404)
        rows=q.offset((page-1)*per).limit(per+1).all()
        return rows[:per],page,len(rows)>per

    @app.get("/marketplace")
    @roles_required(*ROLES)
    def partner_marketplace():
        p=member();admin=current_user.role=="admin"
        view=request.args.get("view","catalog")
        if view not in ("catalog","mine","requests","specialists","agreements"):abort(400)
        if view=="requests" and not (admin or coordinator(p)):abort(403)
        q=R.query
        if view=="mine":q=q if admin else q.filter_by(owner_id=current_user.id)
        else:
            q=q.filter_by(status="published")
            if p and p.role=="teacher":q=q.filter_by(grade=p.grade)
        grade=request.args.get("grade","");subject=request.args.get("subject","")
        if grade and grade not in CLASS_NAMES:abort(400)
        if subject and subject not in SUBJECTS:abort(400)
        if grade:q=q.filter_by(grade=grade)
        if subject:q=q.filter_by(subject=subject)
        rows,page,more=[],1,False
        grants=[];profiles=[];agreements=[]
        if view in ("catalog","mine"):
            raw,page,more=paginate(q.order_by(R.created.desc(),R.id.desc()))
            rows=[r for r in raw if can_list(r,p)]
            lookup={g.resource_id:g for g in G.query.filter(G.school_id==p.school_id,G.resource_id.in_([r.id for r in rows]))} if p else {}
            info=[dict(r=r,grant=lookup.get(r.id),download=can_download(r,p,lookup.get(r.id))) for r in rows]
        else:info=[]
        if view=="requests":
            q=G.query if admin else G.query.filter_by(school_id=p.school_id)
            grants,page,more=paginate(q.order_by(G.updated.desc(),G.resource_id,G.school_id))
        if view=="specialists":
            q=Profile.query.filter_by(status="verified")
            if grade:q=q.filter_by(grade=grade)
            if subject:q=q.filter_by(subject=subject)
            raw,page,more=paginate(q.order_by(Profile.subject,Profile.grade,Profile.id))
            profiles=[r for r in raw if valid_profile(r)]
        if view=="agreements":
            q=A.query
            if not admin:
                q=q.filter(db.or_(A.teacher_id==current_user.id,A.school_id==p.school_id)) if coordinator(p) else q.filter_by(teacher_id=current_user.id)
            agreements,page,more=paginate(q.order_by(A.updated.desc(),A.id.desc()))
        schools=School.query.filter_by(status="approved").order_by(School.name).all() if admin else [p.school] if coordinator(p) else []
        return render_template("market_index.html",view=view,info=info,grants=grants,profiles=profiles,agreements=agreements,
                page=page,more=more,grades=CLASS_NAMES,subjects=SUBJECTS,grade=grade,subject=subject,types=TYPES,
                p=p,admin=admin,schools=schools,coordinator=coordinator(p),today=local_today(),max_price=MAX_PRICE)

    @app.post("/marketplace/resources")
    @roles_required(*ROLES)
    def partner_market_upload():
        p=member();confirm()
        grade,subject=grade_subject()
        if p and p.role=="teacher" and p.grade!=grade:abort(403)
        price=number("price",0,MAX_PRICE)
        kind=request.form.get("kind")
        if kind not in TYPES:abort(400)
        if request.form.get("rights_confirm")!="yes":abort(400,description="Confirm rights to share and license the resource.")
        title=clean("title",150);description=clean("description",750);rights=clean("rights",500)
        upload=request.files.get("pdf")
        if not upload or not upload.filename:abort(400,description="Choose a PDF.")
        name=secure_filename(upload.filename)
        content=upload.stream.read(MAX_PDF+1)
        if not name.lower().endswith(".pdf") or not content.startswith(b"%PDF-") or b"%%EOF" not in content[-2048:] or len(content)>MAX_PDF:
            abort(400,description="Use a PDF up to 2 MB with a valid PDF header and ending.")
        lock_partner_schools(p.school_id if p else None)
        User.query.filter_by(id=current_user.id).populate_existing().with_for_update().first_or_404()
        if p:
            p=member()
            if p.role=="teacher" and p.grade!=grade:abort(403)
        if R.query.filter_by(owner_id=current_user.id).count()>=10:
            abort(400,description="Resource limit: ten listings per author.")
        total=db.session.query(db.func.coalesce(db.func.sum(R.size),0)).scalar()
        if total+len(content)>MAX_TOTAL:abort(400,description="Resource exchange storage limit reached. Contact the administrator.")
        r=R(owner_id=current_user.id,title=title,subject=subject,grade=grade,kind=kind,
            description=description,rights=rights,price=price,filename=name[:-4][:140]+".pdf",size=len(content),pdf=content)
        db.session.add(r);db.session.flush();audit(f"Submitted marketplace resource {r.id} for approval")
        return done("partner_market_resource","Resource submitted for administrator review.",rid=r.id)

    @app.get("/marketplace/resources/<int:rid>")
    @roles_required(*ROLES)
    def partner_market_resource(rid):
        p=member();r=resource(rid,p);admin=current_user.role=="admin"
        g=own_grant(r,p)
        grants=G.query.filter_by(resource_id=rid).order_by(G.updated.desc(),G.school_id).limit(200).all() if admin else []
        count=db.session.query(db.func.coalesce(db.func.sum(G.downloads),0)).filter(G.resource_id==rid).scalar() if admin or r.owner_id==current_user.id else None
        return render_template("market_resource.html",r=r,p=p,g=g,grants=grants,admin=admin,owner=r.owner_id==current_user.id,
                   allowed=can_download(r,p,g),available=r.status=="published" and creator_active(r),partner_count=count,
                   coordinator=coordinator(p))

    @app.post("/marketplace/resources/<int:rid>/review")
    @roles_required(*ROLES)
    def partner_market_review(rid):
        p=member();confirm();r=resource(rid,p)
        lock_partner_schools(own_school(r.owner_id),p.school_id if p else None)
        User.query.filter_by(id=r.owner_id).populate_existing().with_for_update().first_or_404()
        r=resource(rid,member(),True);admin=current_user.role=="admin";owner=r.owner_id==current_user.id
        action=request.form.get("action")
        if action=="publish" and admin and r.status=="pending" and creator_active(r):
            r.status="published";r.review_note=clean("review_note",500,False)
        elif action=="reject" and admin and r.status=="pending":
            r.status="rejected";r.review_note=clean("review_note",500)
        elif action=="withdraw" and (admin or owner) and r.status in ("pending","published","rejected"):
            r.status="withdrawn";r.review_note=clean("review_note",500)
            # A withdrawn title cannot be downloaded by licensees. Keep reconciled grant records.
        else:abort(400,description="This resource action is not available.")
        audit(f"Marketplace resource {rid}: {action}")
        return done("partner_market_resource","Resource status updated.",rid=rid)

    @app.post("/marketplace/resources/<int:rid>/request")
    @roles_required("partner")
    def partner_market_license_request(rid):
        p=member();confirm()
        if not coordinator(p):abort(403)
        r=resource(rid,p)
        lock_partner_schools(p.school_id,own_school(r.owner_id));p=member()
        User.query.filter_by(id=r.owner_id).populate_existing().with_for_update().first_or_404()
        r=resource(rid,p,True)
        if not coordinator(p) or r.status!="published" or not creator_active(r):abort(404)
        g=G.query.filter_by(resource_id=rid,school_id=p.school_id).populate_existing().with_for_update().first()
        if g:abort(400,description="A license request already exists. Contact the administrator for review or correction.")
        g=G(resource_id=rid,school_id=p.school_id,price=r.price);db.session.add(g)
        audit(f"Requested resource license {rid} for partner school {p.school_id}")
        try:return done("partner_market_resource","License request sent to administration. No payment has been taken.",rid=rid)
        except IntegrityError:db.session.rollback();abort(400,description="License request already exists.")

    @app.post("/marketplace/resources/<int:rid>/grants/<int:sid>")
    @roles_required("admin")
    def partner_market_grant_review(rid,sid):
        confirm();r=db.get_or_404(R,rid)
        lock_partner_schools(sid,own_school(r.owner_id))
        User.query.filter_by(id=r.owner_id).populate_existing().with_for_update().first_or_404()
        school=db.get_or_404(School,sid)
        r=R.query.filter_by(id=rid).populate_existing().with_for_update().first_or_404()
        g=G.query.filter_by(resource_id=rid,school_id=sid).populate_existing().with_for_update().first_or_404()
        action=request.form.get("action")
        if action=="approve" and g.status in ("requested","revoked","declined"):
            if school.status!="approved" or r.status!="published" or not creator_active(r):abort(400)
            if g.price!=r.price:abort(400)
            if g.price:
                if request.form.get("payment_verified")!="yes":abort(400,description="Verify manual settlement or documented authorization before granting paid access.")
                g.verified_reference=clean("verified_reference",120)
            else:g.verified_reference=""
            g.status="approved";g.review_note=clean("review_note",500,False)
        elif action=="decline" and g.status=="requested":
            g.status="declined";g.review_note=clean("review_note",500)
        elif action=="revoke" and g.status=="approved":
            g.status="revoked";g.review_note=clean("review_note",500)
        else:abort(400)
        g.updated=now();audit(f"Marketplace resource grant {rid}, school {sid}: {action}")
        return done("partner_market_resource","School license updated.",rid=rid)

    @app.post("/marketplace/resources/<int:rid>/download")
    @roles_required(*ROLES)
    def partner_market_download(rid):
        p=member();r=resource(rid,p)
        lock_partner_schools(own_school(r.owner_id),p.school_id if p else None)
        for uid in sorted({r.owner_id,current_user.id}):
            User.query.filter_by(id=uid).populate_existing().with_for_update().first_or_404()
        p=member();r=resource(rid,p,True)
        g=G.query.filter_by(resource_id=rid,school_id=p.school_id).populate_existing().with_for_update().first() if p else None
        if not can_download(r,p,g):abort(404)
        # Preview requests from owner/admin are not counted as license use.
        if current_user.role!="admin" and r.owner_id!=current_user.id:
            if g:g.downloads+=1
            else:r.staff_downloads+=1
        payload=r.pdf;name=r.filename
        db.session.commit()
        return send_file(BytesIO(payload),download_name=name,mimetype="application/pdf",as_attachment=True,max_age=0)

    @app.post("/marketplace/agreements")
    @roles_required(*ROLES)
    def partner_market_agreement_create():
        p=member();confirm()
        if not (current_user.role=="admin" or coordinator(p)):abort(403)
        sid=number("school")
        if not school_permission(p,sid):abort(403)
        pid=number("profile")
        profile=db.get_or_404(Profile,pid)
        lock_partner_schools(sid,own_school(profile.teacher_id))
        p=member()
        if not school_permission(p,sid):abort(403)
        school=School.query.filter_by(id=sid,status="approved").first_or_404()
        User.query.filter_by(id=profile.teacher_id).populate_existing().with_for_update().first_or_404()
        profile=Profile.query.filter_by(id=pid).populate_existing().with_for_update().first_or_404()
        if not valid_profile(profile):abort(400,description="This specialist is no longer verified and available for proposals.")
        starts=parse_day(request.form.get("starts"),"start date");ends=parse_day(request.form.get("ends"),"end date")
        if not local_today()<=starts<=ends<=local_today()+timedelta(days=365):abort(400,description="Choose dates within the next year.")
        if A.query.filter(A.school_id==sid,A.profile_id==pid,A.status.in_(("requested","accepted","active")),
                          A.starts<=ends,A.ends>=starts).first():
            abort(400,description="An overlapping proposal already exists for this school and profile.")
        a=A(school_id=school.id,profile_id=pid,teacher_id=profile.teacher_id,subject=profile.subject,grade=profile.grade,
            title=clean("title",150),responsibilities=clean("responsibilities",2000),fee=number("fee",0,MAX_PRICE),starts=starts,ends=ends)
        db.session.add(a);db.session.flush();audit(f"Created specialist service proposal {a.id}")
        return done("partner_market_agreement","Proposal recorded. The specialist must review it before administrator approval.",aid=a.id)

    @app.get("/marketplace/agreements/<int:aid>")
    @roles_required(*ROLES)
    def partner_market_agreement(aid):
        p=member();a,_=get_agreement(aid,p)
        return render_template("market_agreement.html",a=a,p=p,admin=current_user.role=="admin",teacher=a.teacher_id==current_user.id,
                    requester=school_permission(p,a.school_id),eligible=agreement_valid(a),today=local_today())

    @app.post("/marketplace/agreements/<int:aid>")
    @roles_required(*ROLES)
    def partner_market_agreement_update(aid):
        p=member();confirm();a,p=get_agreement(aid,p,True);admin=current_user.role=="admin";teacher=a.teacher_id==current_user.id
        action=request.form.get("action")
        if action=="accept" and teacher and a.status=="requested" and agreement_valid(a) and a.starts>=local_today():
            a.teacher_note=clean("teacher_note",500,False);a.accepted_at=now();a.status="accepted"
        elif action=="decline" and teacher and a.status=="requested":
            a.teacher_note=clean("teacher_note",500);a.status="declined"
        elif action=="approve" and admin and a.status=="accepted" and agreement_valid(a) and a.starts>=local_today():
            a.admin_note=clean("admin_note",500);a.approved_at=now();a.status="active"
        elif action=="cancel" and a.status in ("requested","accepted","active") and (admin or a.status!="active" and (teacher or school_permission(p,a.school_id))):
            if admin:a.admin_note=clean("reason",500)
            elif teacher:a.teacher_note=clean("reason",500)
            else:a.admin_note=clean("reason",500)
            a.status="cancelled"
        elif action=="complete" and admin and a.status=="active" and a.ends<=local_today():
            a.admin_note=clean("admin_note",500);a.status="completed"
        else:abort(400,description="This proposal action is not permitted.")
        a.updated=now();audit(f"Specialist service proposal {aid}: {action}")
        return done("partner_market_agreement","Service proposal updated.",aid=aid)
