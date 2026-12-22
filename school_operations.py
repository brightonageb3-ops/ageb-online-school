"""Stage 10: assessment certificates, teacher administration, private cashbook."""
from datetime import timedelta
from io import BytesIO
import secrets
import qrcode
from qrcode.image.svg import SvgPathImage
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from academic_planning import local_today, parse_day, utc_boundary
from school_hub import SCHOOL_URL


def install_school_operations(app, db, User, Classroom, roles_required):
    m=app.extensions["ageb_models"]
    Assessment, Submission, Enrollment, ParentLink, Audit, Schedule, Live, Fee, Claim, Online=(
        m[k] for k in ("Assessment","Submission","Enrollment","ParentLink","Audit","ScheduleEntry","LiveLessonRecord","Fee","PaymentClaim","OnlinePayment"))
    everyone=("admin","teacher","learner","parent")

    class CertificateRule(db.Model):
        __tablename__="certificate_rule"
        assessment_id=db.Column(db.Integer,db.ForeignKey("assessment.id"),primary_key=True)
        pass_percent=db.Column(db.Integer,nullable=False)
        active=db.Column(db.Boolean,nullable=False,default=True)
        assessment=db.relationship(Assessment)

    class CourseCertificate(db.Model):
        __tablename__="course_certificate"
        id=db.Column(db.Integer,primary_key=True)
        assessment_id=db.Column(db.Integer,db.ForeignKey("assessment.id"),nullable=False)
        learner_id=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False,index=True)
        token=db.Column(db.String(64),nullable=False,unique=True)
        holder_name=db.Column(db.String(120),nullable=False)
        course_name=db.Column(db.String(100),nullable=False)
        assessment_name=db.Column(db.String(150),nullable=False)
        mark=db.Column(db.Integer,nullable=False)
        total=db.Column(db.Integer,nullable=False)
        issued=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        revoked=db.Column(db.Boolean,nullable=False,default=False)
        reason=db.Column(db.String(160))
        learner=db.relationship(User)
        assessment=db.relationship(Assessment)
        __table_args__=(db.UniqueConstraint("assessment_id","learner_id"),)

    class TeacherProfile(db.Model):
        __tablename__="teacher_profile"
        teacher_id=db.Column(db.Integer,db.ForeignKey("user.id"),primary_key=True)
        speciality=db.Column(db.String(150),nullable=False)
        qualifications=db.Column(db.String(300),nullable=False)
        phone=db.Column(db.String(35),nullable=False)

    class CashbookEntry(db.Model):
        __tablename__="cashbook_entry"
        id=db.Column(db.Integer,primary_key=True)
        date=db.Column(db.Date,nullable=False,index=True)
        kind=db.Column(db.String(10),nullable=False)
        category=db.Column(db.String(60),nullable=False)
        amount=db.Column(db.Integer,nullable=False)
        description=db.Column(db.String(200),nullable=False)
        reference=db.Column(db.String(100),nullable=False,unique=True)
        created_by=db.Column(db.Integer,db.ForeignKey("user.id"),nullable=False)
        created_at=db.Column(db.DateTime,nullable=False,server_default=db.func.now())
        voided=db.Column(db.Boolean,nullable=False,default=False)
        void_reason=db.Column(db.String(160))

    m.update(CertificateRule=CertificateRule,CourseCertificate=CourseCertificate,TeacherProfile=TeacherProfile,CashbookEntry=CashbookEntry)
    def log(action): db.session.add(Audit(actor_id=current_user.id,action=action))
    def field(name,limit,optional=False):
        val=request.form.get(name,"").strip()
        if len(val)>limit or (not optional and not val): abort(400,description=f"Enter a valid {name.replace('_',' ')}.")
        return val
    def integer(name,lo,hi):
        try: n=int(request.form.get(name,""))
        except ValueError: abort(400,description=f"Enter a valid {name}.")
        if not lo<=n<=hi: abort(400,description=f"Enter a valid {name}.")
        return n
    def can_view(c):
        if current_user.role=="admin": return True
        if not c.learner.active or not c.learner.approved: return False
        if current_user.role=="learner": return current_user.id==c.learner_id
        if current_user.role=="parent": return db.session.get(ParentLink,(current_user.id,c.learner_id)) is not None
        return current_user.role=="teacher" and db.session.get(Classroom,c.assessment.room_id).created_by_id==current_user.id
    def certificate_for(token):
        c=CourseCertificate.query.filter_by(token=token).first_or_404()
        if not can_view(c): abort(403)
        return c
    def eligible(rule,uid):
        a=rule.assessment
        if not rule.active or not db.session.get(Enrollment,(a.room_id,uid)): return None
        s=Submission.query.filter_by(assessment_id=a.id,learner_id=uid).first()
        return s if s and a.total>0 and s.mark is not None and 0<=s.mark<=a.total and s.mark*100>=a.total*rule.pass_percent else None

    @app.get("/certificates")
    @roles_required(*everyone)
    def certificates():
        q=CourseCertificate.query
        role=current_user.role
        if role=="learner": q=q.filter_by(learner_id=current_user.id)
        elif role=="parent":
            q=q.filter(CourseCertificate.learner_id.in_(db.session.query(ParentLink.learner_id).filter_by(parent_id=current_user.id)))
        elif role=="teacher":
            q=q.join(Assessment).join(Classroom,Assessment.room_id==Classroom.id).filter(Classroom.created_by_id==current_user.id)
        rows=[c for c in q.order_by(CourseCertificate.id.desc()).all() if can_view(c)]
        opportunities=[]
        if role=="learner":
            already={c.assessment_id for c in rows}
            rules=CertificateRule.query.join(Assessment).join(Enrollment,Enrollment.room_id==Assessment.room_id).filter(Enrollment.learner_id==current_user.id,CertificateRule.active.is_(True)).all()
            for rule in rules:
                if rule.assessment_id not in already and eligible(rule,current_user.id):
                    opportunities.append(rule)
        return render_template("certificates.html",rows=rows,opportunities=opportunities)

    @app.get("/admin/certificate-rules")
    @roles_required("admin")
    def certificate_rules():
        rules=CertificateRule.query.order_by(CertificateRule.assessment_id.desc()).all()
        used={r.assessment_id for r in rules}
        assessments=[(a,room) for a,room in db.session.query(Assessment,Classroom).join(Classroom,Assessment.room_id==Classroom.id).filter(Assessment.kind.in_(("Examination","Multiple choice"))).order_by(Assessment.id.desc()).all() if a.id not in used]
        return render_template("certificate_rules.html",rules=rules,assessments=assessments)

    @app.post("/admin/certificate-rules")
    @roles_required("admin")
    def add_certificate_rule():
        aid=integer("assessment_id",1,2147483647)
        a=db.get_or_404(Assessment,aid)
        if a.kind not in ("Examination","Multiple choice") or a.total<=0 or request.form.get("confirm")!="yes":
            abort(400,description="Choose an eligible examination and confirm it is a completion assessment.")
        threshold=integer("pass_percent",1,100)
        db.session.add(CertificateRule(assessment_id=aid,pass_percent=threshold,active=True))
        log(f"Enabled certificate eligibility for assessment {aid} at {threshold}%")
        try: db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(400,description="A rule already exists for this examination.")
        flash("Certificate rule saved.","success")
        return redirect(url_for("certificate_rules"))

    @app.post("/admin/certificate-rules/<int:aid>/status")
    @roles_required("admin")
    def certificate_rule_status(aid):
        value=request.form.get("active")
        if value not in ("yes","no"): abort(400)
        rule=CertificateRule.query.filter_by(assessment_id=aid).with_for_update().first_or_404()
        rule.active=value=="yes"
        log(f"Certificate rule {aid} active={rule.active}");db.session.commit()
        return redirect(url_for("certificate_rules"))

    @app.post("/certificates/claim/<int:aid>")
    @roles_required("learner")
    def claim_certificate(aid):
        rule=CertificateRule.query.filter_by(assessment_id=aid).with_for_update().first_or_404()
        present=CourseCertificate.query.filter_by(assessment_id=aid,learner_id=current_user.id).first()
        if present:
            if present.revoked: abort(403)
            return redirect(url_for("view_certificate",token=present.token))
        result=eligible(rule,current_user.id)
        if not result: abort(403)
        a=rule.assessment;room=db.get_or_404(Classroom,a.room_id)
        c=CourseCertificate(assessment_id=aid,learner_id=current_user.id,token=secrets.token_urlsafe(32),
          holder_name=current_user.full_name,course_name=room.name,assessment_name=a.title,mark=result.mark,total=a.total)
        db.session.add(c);log(f"Issued school completion certificate for assessment {aid}")
        try: db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(400,description="Certificate already issued. Refresh your certificates.")
        return redirect(url_for("view_certificate",token=c.token))

    @app.get("/certificates/view/<token>")
    @roles_required(*everyone)
    def view_certificate(token):
        c=certificate_for(token)
        return render_template("certificate.html",certificate=c)

    @app.get("/certificates/qr/<token>")
    @roles_required(*everyone)
    def certificate_qr(token):
        c=certificate_for(token)
        if c.revoked: abort(404)
        buf=BytesIO()
        qrcode.make(SCHOOL_URL+url_for("verify_certificate",token=token),image_factory=SvgPathImage,box_size=8,border=4).save(buf)
        buf.seek(0)
        return send_file(buf,mimetype="image/svg+xml",max_age=0)

    @app.get("/certificates/verify/<token>")
    @roles_required(*everyone)
    def verify_certificate(token):
        return render_template("certificate_verify.html",certificate=certificate_for(token))

    @app.post("/admin/certificates/<int:cid>/revoke")
    @roles_required("admin")
    def revoke_certificate(cid):
        c=CourseCertificate.query.filter_by(id=cid).with_for_update().first_or_404()
        if c.revoked: abort(400,description="Certificate already revoked.")
        c.reason=field("reason",160);c.revoked=True
        log(f"Revoked certificate {cid}");db.session.commit()
        return redirect(url_for("certificates"))

    def period():
        today=local_today()
        start=parse_day(request.args.get("start",today.replace(day=1).isoformat()),"start date")
        end=parse_day(request.args.get("end",today.isoformat()),"end date")
        if start>end or (end-start).days>366 or end>today: abort(400,description="Select a past or current period of at most 367 days.")
        return start,end

    @app.get("/admin/teachers")
    @roles_required("admin")
    def teachers():
        rows=User.query.filter_by(role="teacher").order_by(User.full_name).all()
        rooms=Classroom.query.order_by(Classroom.name).all()
        return render_template("teacher_directory.html",teachers=rows,rooms=rooms)

    @app.route("/teachers/<int:uid>/profile",methods=["GET","POST"])
    @roles_required("admin","teacher")
    def teacher_profile(uid):
        teacher=User.query.filter_by(id=uid,role="teacher").first_or_404()
        if current_user.role!="admin" and current_user.id!=uid: abort(403)
        profile=db.session.get(TeacherProfile,uid)
        if request.method=="POST":
            if current_user.role!="admin": abort(403)
            User.query.filter_by(id=uid).with_for_update().first_or_404()
            profile=db.session.get(TeacherProfile,uid,populate_existing=True)
            if profile is None:
                profile=TeacherProfile(teacher_id=uid);db.session.add(profile)
            profile.speciality=field("speciality",150,True)
            profile.qualifications=field("qualifications",300,True)
            profile.phone=field("phone",35,True)
            log(f"Updated teacher profile {uid}");db.session.commit()
            return redirect(url_for("teacher_profile",uid=uid))
        start,end=period();rooms=Classroom.query.filter_by(created_by_id=uid).order_by(Classroom.name).all()
        ids=[r.id for r in rooms]
        scheduled=Schedule.query.filter(Schedule.room_id.in_(ids),Schedule.day>=start,Schedule.day<=end,Schedule.cancelled.is_(False)).count()
        lessons=Live.query.filter(Live.host_id==uid,Live.opened_at>=utc_boundary(start),Live.opened_at<utc_boundary(end+timedelta(days=1))).count()
        learners=db.session.query(Enrollment.learner_id).join(User,User.id==Enrollment.learner_id).filter(Enrollment.room_id.in_(ids),User.active.is_(True),User.approved.is_(True)).distinct().count()
        work=Submission.query.join(Assessment).filter(Assessment.room_id.in_(ids),Submission.submitted>=utc_boundary(start),Submission.submitted<utc_boundary(end+timedelta(days=1)))
        submitted=work.count();marked=work.filter(Submission.mark.is_not(None)).count()
        return render_template("teacher_profile.html",teacher=teacher,profile=profile,rooms=rooms,start=start,end=end,scheduled=scheduled,lessons=lessons,learners=learners,submitted=submitted,marked=marked)

    @app.get("/admin/cashbook")
    @roles_required("admin")
    def cashbook():
        start,end=period();q=CashbookEntry.query.filter(CashbookEntry.date>=start,CashbookEntry.date<=end)
        active=q.filter(CashbookEntry.voided.is_(False))
        totals=dict(active.with_entities(CashbookEntry.kind,db.func.sum(CashbookEntry.amount)).group_by(CashbookEntry.kind).all())
        lo=utc_boundary(start);hi=utc_boundary(end+timedelta(days=1))
        manual=db.session.query(db.func.coalesce(db.func.sum(Claim.amount),0)).filter(Claim.status=="Verified",Claim.reviewed_at>=lo,Claim.reviewed_at<hi).scalar()
        online=db.session.query(db.func.coalesce(db.func.sum(Online.amount),0)).filter(Online.status=="Verified",Online.mode=="live",Online.verified_at>=lo,Online.verified_at<hi).scalar()
        billed,paid=db.session.query(db.func.coalesce(db.func.sum(Fee.amount),0),db.func.coalesce(db.func.sum(Fee.paid),0)).one()
        return render_template("cashbook.html",rows=q.order_by(CashbookEntry.date.desc(),CashbookEntry.id.desc()).all(),income=totals.get("Income",0),expense=totals.get("Expense",0),manual=manual,online=online,billed=billed,paid=paid,start=start,end=end,today=local_today())

    @app.post("/admin/cashbook")
    @roles_required("admin")
    def add_cashbook_entry():
        day=parse_day(request.form.get("date"),"transaction date");kind=request.form.get("kind")
        if day>local_today() or kind not in ("Income","Expense") or request.form.get("confirm")!="yes":
            abort(400,description="Use a valid recorded transaction and confirm it is not duplicate tuition income.")
        reference=field("reference",100).upper()
        if len(reference)>100: abort(400,description="Reference is too long.")
        row=CashbookEntry(date=day,kind=kind,category=field("category",60),amount=integer("amount",1,2147483647),description=field("description",200),reference=reference,created_by=current_user.id)
        db.session.add(row)
        try:
            db.session.flush();log(f"Recorded cashbook entry {row.id} ({kind})");db.session.commit()
        except IntegrityError:
            db.session.rollback();abort(400,description="That cashbook reference already exists. Do not enter the same transaction twice.")
        flash("Cashbook record saved.","success")
        return redirect(url_for("cashbook",start=day.replace(day=1),end=day))

    @app.post("/admin/cashbook/<int:eid>/void")
    @roles_required("admin")
    def void_cashbook(eid):
        row=CashbookEntry.query.filter_by(id=eid).with_for_update().first_or_404()
        if row.voided: abort(400,description="Entry already voided.")
        row.void_reason=field("reason",160)
        if request.form.get("confirm")!="VOID": abort(400,description="Type VOID to confirm.")
        row.voided=True;log(f"Voided cashbook entry {eid}");db.session.commit()
        flash("Entry voided; transaction history retained.","success")
        return redirect(url_for("cashbook"))
