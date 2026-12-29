"""Stage 21G: private, human-reviewed school recruitment and staff development."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
from flask import abort, flash, redirect, render_template, request, send_file, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from werkzeug.utils import secure_filename
from academic_planning import EAT, local_today, parse_day
from class_routing import CLASS_NAMES
from live_classrooms import meet_link
from school_partnerships import now
from teacher_coordination import SUBJECTS

ROLES=('admin','teacher','partner')
WORK_TYPES=('Full-time','Part-time','Fixed-term','Per lesson')
MAX_PDF=1024*1024
MAX_DOCUMENT_STORAGE=30*1024*1024
OPEN_APPLICATIONS=('submitted','verified','shortlisted','offered','accepted')

def install_recruitment(app,db,User,roles_required):
    m=app.extensions['ageb_models']
    School,Member,Profile,Assignment,Audit=(m[k] for k in ('PartnerSchool','PartnerMember','SpecialistProfile','SpecialistAssignment','Audit'))
    ops=app.extensions['ageb_specialist_ops']

    class RecruitVacancy(db.Model):
        __tablename__='recruit_vacancy'
        id=db.Column(db.Integer,primary_key=True)
        school_id=db.Column(db.Integer,db.ForeignKey('partner_school.id'),index=True)
        created_by=db.Column(db.Integer,db.ForeignKey('user.id'),nullable=False)
        title=db.Column(db.String(150),nullable=False)
        subject=db.Column(db.String(100),nullable=False,index=True)
        grade=db.Column(db.String(12),nullable=False,index=True)
        work_type=db.Column(db.String(20),nullable=False)
        responsibilities=db.Column(db.String(1500),nullable=False)
        requirements=db.Column(db.String(1500),nullable=False)
        terms=db.Column(db.String(500),nullable=False)
        deadline=db.Column(db.Date,nullable=False)
        status=db.Column(db.String(12),nullable=False,default='pending',index=True)
        review_note=db.Column(db.String(500),nullable=False,default='')
        created=db.Column(db.DateTime,nullable=False,default=now)
        updated=db.Column(db.DateTime,nullable=False,default=now)
        school=db.relationship(School)

    class RecruitApplication(db.Model):
        __tablename__='recruit_application'
        id=db.Column(db.Integer,primary_key=True)
        vacancy_id=db.Column(db.Integer,db.ForeignKey('recruit_vacancy.id'),nullable=False,index=True)
        candidate_id=db.Column(db.Integer,db.ForeignKey('user.id'),nullable=False,index=True)
        qualifications=db.Column(db.String(1000),nullable=False)
        statement=db.Column(db.String(1500),nullable=False)
        filename=db.Column(db.String(150))
        size=db.Column(db.Integer,nullable=False,default=0)
        document=db.deferred(db.Column(db.LargeBinary))
        status=db.Column(db.String(12),nullable=False,default='submitted',index=True)
        verified_at=db.Column(db.DateTime)
        review_note=db.Column(db.String(500),nullable=False,default='')
        recommendation=db.Column(db.String(500),nullable=False,default='')
        interview_at=db.Column(db.DateTime)
        interview_state=db.Column(db.String(12),nullable=False,default='none')
        interview_link=db.Column(db.String(150))
        interview_note=db.Column(db.String(500),nullable=False,default='')
        offer_terms=db.Column(db.String(1000),nullable=False,default='')
        offer_accepted_at=db.Column(db.DateTime)
        appointed_at=db.Column(db.DateTime)
        disposition_note=db.Column(db.String(500),nullable=False,default='')
        created=db.Column(db.DateTime,nullable=False,default=now)
        updated=db.Column(db.DateTime,nullable=False,default=now)
        vacancy=db.relationship(RecruitVacancy)
        candidate=db.relationship(User)
        __table_args__=(db.UniqueConstraint('vacancy_id','candidate_id',name='uq_recruit_vacancy_candidate'),db.CheckConstraint('size>=0 AND size<=1048576',name='recruit_document_size'))

    class RecruitDevelopment(db.Model):
        __tablename__='recruit_development'
        id=db.Column(db.Integer,primary_key=True)
        teacher_id=db.Column(db.Integer,db.ForeignKey('user.id'),nullable=False,index=True)
        title=db.Column(db.String(150),nullable=False)
        activity_day=db.Column(db.Date,nullable=False)
        reflection=db.Column(db.String(1500),nullable=False)
        status=db.Column(db.String(12),nullable=False,default='submitted',index=True)
        review_note=db.Column(db.String(500),nullable=False,default='')
        created=db.Column(db.DateTime,nullable=False,default=now)
        reviewed_at=db.Column(db.DateTime)
        teacher=db.relationship(User)
    m.update(RecruitVacancy=RecruitVacancy,RecruitApplication=RecruitApplication,RecruitDevelopment=RecruitDevelopment)
    V,A,D=RecruitVacancy,RecruitApplication,RecruitDevelopment

    def scope():
        if current_user.role=='admin':return 'admin',None
        if current_user.role=='teacher':return 'teacher',None
        p=ops['membership']()
        if p.role not in ('teacher','coordinator'):abort(403)
        return p.role,p
    def school_for(uid):
        p=db.session.get(Member,uid,populate_existing=True);return p.school_id if p else None
    def locked_actor(school_id=None,candidate_id=None):
        # Match partnership/coordination lock order; revalidate role after locks.
        ids={school_id,school_for(current_user.id),school_for(candidate_id) if candidate_id else None}
        for sid in sorted(i for i in ids if i):ops['lock_school'](sid)
        for uid in sorted({current_user.id,candidate_id}-{None}):ops['lock_user'](uid)
        if not current_user.active or not current_user.approved:abort(403)
        return scope()
    def recruiter(v,kind,p):return kind=='admin' or bool(kind=='coordinator' and v.school_id==p.school_id)
    def school_active(v):return v.school_id is None or v.school.status=='approved'
    def can_apply(v,kind,p):return kind=='teacher' and school_active(v) and v.status=='open' and v.deadline>=local_today() and (not p or p.grade==v.grade)
    def vacancy_visible(v,kind,p):
        return recruiter(v,kind,p) or (kind=='teacher' and (not p or p.grade==v.grade) and school_active(v) and v.status=='open') or (kind=='teacher' and A.query.filter_by(vacancy_id=v.id,candidate_id=current_user.id).first() is not None)
    def candidate_ok(a):return school_active(a.vacancy) and ops['can_teach'](db.session.get(User,a.candidate_id,populate_existing=True),a.vacancy.grade)
    def permitted(a,kind,p):
        if kind=='admin' or a.candidate_id==current_user.id:return True
        return recruiter(a.vacancy,kind,p) and a.verified_at is not None and a.status!='withdrawn' and candidate_ok(a)
    def v_for(vid,write=False):
        kind,p=scope();v=db.get_or_404(V,vid)
        if not vacancy_visible(v,kind,p):abort(404)
        if write:
            kind,p=locked_actor(v.school_id)
            v=V.query.filter_by(id=vid).populate_existing().with_for_update().first_or_404()
            if not vacancy_visible(v,kind,p):abort(404)
        return v,kind,p
    def a_for(aid,write=False):
        kind,p=scope();a=db.get_or_404(A,aid)
        if not permitted(a,kind,p):abort(404)
        if write:
            kind,p=locked_actor(a.vacancy.school_id,a.candidate_id)
            V.query.filter_by(id=a.vacancy_id).populate_existing().with_for_update().first_or_404()
            a=A.query.filter_by(id=aid).populate_existing().with_for_update().first_or_404()
            if not permitted(a,kind,p):abort(404)
        return a,kind,p
    def clean(name,limit,required=True):
        s=request.form.get(name,'').strip()
        if len(s)>limit or (required and not s):abort(400,description=f'Enter a valid {name.replace("_"," ")}.')
        return s
    def confirmed():
        if request.form.get('confirm')!='yes':abort(400,description='Confirm the displayed action.')
    def audit(message):db.session.add(Audit(actor_id=current_user.id,action=message))
    def done(endpoint,message,**kw):
        try:db.session.commit()
        except IntegrityError:db.session.rollback();abort(400,description='A record already exists or has changed. Reload and review.')
        flash(message,'success');return redirect(url_for(endpoint,**kw))
    def page_rows(q):
        raw=request.args.get('page','1')
        if not raw.isascii() or not raw.isdecimal() or len(raw)>5 or not 1<=int(raw)<=10000:abort(400)
        page=int(raw);rows=q.offset((page-1)*24).limit(25).all();return rows[:24],page,len(rows)>24
    def pdf_fields():
        f=request.files.get('document')
        if not f or not f.filename:return None
        name=secure_filename(f.filename);content=f.stream.read(MAX_PDF+1)
        if not name.lower().endswith('.pdf') or not content.startswith(b'%PDF-') or b'%%EOF' not in content[-2048:] or len(content)>MAX_PDF:abort(400,description='Upload a qualification PDF of at most 1 MiB with a valid PDF header and ending.')
        if request.form.get('document_consent')!='yes':abort(400,description='Confirm the private qualification document is yours and contains no unrelated sensitive information.')
        # Serialize the storage quota check for all PostgreSQL upload transactions.
        if db.engine.dialect.name=='postgresql':db.session.execute(db.text('SELECT pg_advisory_xact_lock(:k)'),{'k':210720271})
        return dict(document=content,filename=name[:140].removesuffix('.pdf')+'.pdf',size=len(content))
    def doc_quota(data,old_size=0):
        if not data:return
        count=A.query.filter(A.candidate_id==current_user.id,A.size>0).count()
        total=db.session.query(db.func.coalesce(db.func.sum(A.size),0)).scalar()
        if (not old_size and count>=5) or total-old_size+data['size']>MAX_DOCUMENT_STORAGE:abort(400,description='Qualification document storage limit reached. Remove an old document or contact administration.')
    def interview_time():
        try:
            raw=request.form.get('interview_at','');d=datetime.fromisoformat(raw)
            if d.tzinfo is not None or len(raw)!=16:raise ValueError()
            t=d.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)
            if not now()+timedelta(minutes=2)<t<=now()+timedelta(days=90):raise ValueError()
            return t
        except (ValueError,TypeError):abort(400,description='Choose a future East Africa Time interview within 90 days.')
    def interview_available(a,t):
        if A.query.filter(A.candidate_id==a.candidate_id,A.id!=a.id,A.interview_state.in_(['proposed','accepted']),A.interview_at>t-timedelta(minutes=30),A.interview_at<t+timedelta(minutes=30)).first():abort(400,description='The candidate already has a conflicting recruitment interview.')
        conflict=app.extensions.get('ageb_specialist_teacher_conflict')
        if conflict and conflict(a.candidate_id,t,t+timedelta(minutes=30)):abort(400,description='The candidate has a specialist lesson booking during this interview.')
    def terminal(a):return a.status not in OPEN_APPLICATIONS

    @app.get('/recruitment')
    @roles_required(*ROLES)
    def partner_recruitment_home():
        kind,p=scope();view=request.args.get('view','vacancies')
        if view not in ('vacancies','applications','development'):abort(400)
        grade=request.args.get('grade','');subject=request.args.get('subject','')
        if grade and grade not in CLASS_NAMES or subject and subject not in SUBJECTS:abort(400)
        rows=[];applications=[];dev=[];page=1;more=False;matches=set();activity=None
        if view=='vacancies':
            q=V.query
            if kind=='coordinator':q=q.filter_by(school_id=p.school_id)
            elif kind=='teacher':
                q=q.filter(V.status=='open',V.deadline>=local_today(),db.or_(V.school_id.is_(None),V.school.has(status='approved')))
                if p:q=q.filter_by(grade=p.grade)
                matches={(r.subject,r.grade) for r in Profile.query.filter_by(teacher_id=current_user.id,status='verified').all()}
            if grade:q=q.filter_by(grade=grade)
            if subject:q=q.filter_by(subject=subject)
            rows,page,more=page_rows(q.order_by(V.created.desc(),V.id.desc()))
        elif view=='applications':
            q=A.query.join(V)
            if kind=='teacher':q=q.filter(A.candidate_id==current_user.id)
            elif kind=='coordinator':q=q.filter(V.school_id==p.school_id,A.verified_at.is_not(None),A.status!='withdrawn')
            raw,page,more=page_rows(q.order_by(A.updated.desc(),A.id.desc()))
            applications=[a for a in raw if permitted(a,kind,p)]
        elif view=='development':
            if kind=='coordinator':abort(403)
            q=D.query
            if kind=='teacher':
                q=q.filter_by(teacher_id=current_user.id)
                activity=dict(profiles=Profile.query.filter_by(teacher_id=current_user.id,status='verified').count(),delivered=Assignment.query.filter_by(teacher_id=current_user.id,status='delivered').count())
            dev,page,more=page_rows(q.order_by(D.created.desc(),D.id.desc()))
        schools=School.query.filter_by(status='approved').order_by(School.name).all() if kind=='admin' else []
        return render_template('recruitment_home.html',kind=kind,p=p,view=view,rows=rows,applications=applications,dev=dev,page=page,more=more,matches=matches,activity=activity,schools=schools,grade=grade,subject=subject,grades=CLASS_NAMES,subjects=SUBJECTS,types=WORK_TYPES,today=local_today())

    @app.post('/recruitment/vacancies')
    @roles_required(*ROLES)
    def partner_recruit_vacancy_create():
        kind,p=scope();confirmed()
        if kind not in ('admin','coordinator'):abort(403)
        if kind=='coordinator':
            sid=p.school_id
            if request.form.get('school') not in (None,'',str(sid)):abort(403)
        else:
            raw=request.form.get('school','')
            if raw in ('','ageb'):sid=None
            elif raw.isascii() and raw.isdecimal() and len(raw)<=10:sid=int(raw)
            else:abort(400)
        kind,p=locked_actor(sid)
        if kind!='admin' and (kind!='coordinator' or sid!=p.school_id):abort(403)
        if sid is not None and db.get_or_404(School,sid).status!='approved':abort(403)
        grade,subject,work=request.form.get('grade'),request.form.get('subject'),request.form.get('work_type')
        if grade not in CLASS_NAMES or subject not in SUBJECTS or work not in WORK_TYPES:abort(400)
        deadline=parse_day(request.form.get('deadline',''),'closing date')
        if not local_today()<=deadline<=local_today()+timedelta(days=365):abort(400,description='Choose a closing date within one year.')
        if V.query.filter_by(school_id=sid).filter(V.status.in_(['pending','open'])).count()>=50:abort(400,description='Close old vacancies before creating more.')
        v=V(school_id=sid,created_by=current_user.id,title=clean('title',150),subject=subject,grade=grade,work_type=work,responsibilities=clean('responsibilities',1500),requirements=clean('requirements',1500),terms=clean('terms',500),deadline=deadline)
        db.session.add(v);db.session.flush();audit(f'Recruitment vacancy {v.id} submitted for review')
        return done('partner_recruit_vacancy','Vacancy saved for administrator publication.',vid=v.id)

    @app.get('/recruitment/vacancies/<int:vid>')
    @roles_required(*ROLES)
    def partner_recruit_vacancy(vid):
        v,kind,p=v_for(vid);own=A.query.filter_by(vacancy_id=vid,candidate_id=current_user.id).first() if kind=='teacher' else None
        manage=recruiter(v,kind,p);apps=[]
        if manage:
            q=A.query.filter_by(vacancy_id=vid)
            if kind=='coordinator':q=q.filter(A.verified_at.is_not(None),A.status!='withdrawn')
            apps=[a for a in q.order_by(A.created.desc()).limit(100).all() if permitted(a,kind,p)]
        return render_template('recruit_vacancy.html',v=v,kind=kind,manage=manage,apps=apps,own=own,can_apply=can_apply(v,kind,p),school_active=school_active(v),today=local_today())

    @app.post('/recruitment/vacancies/<int:vid>/review')
    @roles_required(*ROLES)
    def partner_recruit_vacancy_review(vid):
        confirmed();v,kind,p=v_for(vid,True)
        if not recruiter(v,kind,p):abort(403)
        action=request.form.get('action')
        if action=='publish' and kind=='admin' and v.status=='pending' and school_active(v) and v.deadline>=local_today():v.status='open'
        elif action=='reject' and kind=='admin' and v.status=='pending':v.status='rejected'
        elif action=='close' and v.status in ('pending','open'):v.status='closed'
        else:abort(400,description='This vacancy action is not available.')
        v.review_note=clean('reason',500,action!='publish');v.updated=now();audit(f'Recruitment vacancy {vid}: {action}')
        return done('partner_recruit_vacancy','Vacancy status updated.',vid=vid)

    @app.post('/recruitment/vacancies/<int:vid>/apply')
    @roles_required(*ROLES)
    def partner_recruit_apply(vid):
        confirmed();v,kind,p=v_for(vid,True)
        if kind!='teacher':abort(403)
        if not can_apply(v,kind,p):abort(400,description='This vacancy is not open to your account and class.')
        if request.form.get('share_consent')!='yes':abort(400,description='Agree to applicant summary sharing with the recruiting school after verification.')
        if A.query.filter_by(vacancy_id=vid,candidate_id=current_user.id).first():abort(400,description='You already applied to this vacancy.')
        if A.query.filter(A.candidate_id==current_user.id,A.status.in_(OPEN_APPLICATIONS)).count()>=20:abort(400,description='You have too many open applications.')
        data=pdf_fields();doc_quota(data)
        a=A(vacancy_id=vid,candidate_id=current_user.id,qualifications=clean('qualifications',1000),statement=clean('statement',1500),**(data or {}));db.session.add(a);db.session.flush();audit(f'Recruitment application {a.id} submitted')
        return done('partner_recruit_application','Application received for private administrator verification.',aid=a.id)

    @app.get('/recruitment/applications/<int:aid>')
    @roles_required(*ROLES)
    def partner_recruit_application(aid):
        a,kind,p=a_for(aid);owner=a.candidate_id==current_user.id
        return render_template('recruit_application.html',a=a,kind=kind,owner=owner,manage=recruiter(a.vacancy,kind,p),eligible=candidate_ok(a),terminal=terminal(a),today=local_today(),meeting_window=bool(a.interview_at and now()-timedelta(minutes=60)<=a.interview_at<=now()+timedelta(minutes=30)))

    @app.post('/recruitment/applications/<int:aid>/document')
    @roles_required(*ROLES)
    def partner_recruit_document(aid):
        a,kind,p=a_for(aid,True);confirmed();owner=a.candidate_id==current_user.id
        if kind!='admin' and not owner:abort(404)
        action=request.form.get('action')
        if action=='download':
            if not a.document:abort(404)
            return send_file(BytesIO(a.document),mimetype='application/pdf',as_attachment=True,download_name='qualification-document.pdf',max_age=0)
        if action=='remove':
            if not a.size:abort(400)
            a.document=None;a.filename=None;a.size=0
        elif action=='replace' and owner and a.status=='submitted':
            data=pdf_fields()
            if not data:abort(400)
            doc_quota(data,a.size)
            for k,v in data.items():setattr(a,k,v)
        else:abort(400)
        a.updated=now();audit(f'Recruitment application {aid} document {action}')
        return done('partner_recruit_application','Qualification document updated. Review history retained.',aid=aid)

    @app.post('/recruitment/applications/<int:aid>/action')
    @roles_required(*ROLES)
    def partner_recruit_application_action(aid):
        confirmed();a,kind,p=a_for(aid,True);v=a.vacancy;owner=a.candidate_id==current_user.id;manage=recruiter(v,kind,p);admin=kind=='admin';action=request.form.get('action')
        if terminal(a):abort(400,description='This application is closed.')
        if action=='withdraw' and owner:
            a.status='withdrawn';a.disposition_note=clean('reason',500);a.interview_state='cancelled' if a.interview_state in ('proposed','accepted') else a.interview_state
        elif action=='reject' and admin:
            a.status='rejected';a.disposition_note=clean('reason',500);a.interview_state='cancelled' if a.interview_state in ('proposed','accepted') else a.interview_state
        else:
            if not candidate_ok(a):abort(400,description='The school or applicant is no longer eligible.')
            if action=='verify' and admin and a.status=='submitted':
                if request.form.get('verified')!='yes':abort(400,description='Confirm independent human qualification review.')
                a.review_note=clean('review_note',500);a.verified_at=now();a.status='verified'
            elif action=='shortlist' and manage and a.status=='verified':a.recommendation=clean('reason',500);a.status='shortlisted'
            elif action=='interview' and manage and a.status in ('verified','shortlisted') and a.interview_state in ('none','declined','cancelled'):
                t=interview_time();interview_available(a,t)
                a.interview_at=t;a.interview_link=meet_link(clean('meeting_url',500));a.interview_note=clean('interview_note',500,False);a.interview_state='proposed'
            elif action in ('accept_interview','decline_interview') and owner and a.interview_state=='proposed' and a.status in ('verified','shortlisted'):
                if action=='accept_interview':
                    if a.interview_at<=now():abort(400,description='This interview time has passed.')
                    interview_available(a,a.interview_at)
                a.interview_state='accepted' if action=='accept_interview' else 'declined'
            elif action=='cancel_interview' and (owner or manage) and a.interview_state in ('proposed','accepted'):a.interview_state='cancelled'
            elif action=='complete_interview' and manage and a.status in ('verified','shortlisted') and a.interview_state=='accepted' and a.interview_at+timedelta(minutes=30)<=now():
                a.interview_state='completed'
            elif action=='offer' and admin and a.status=='shortlisted' and a.interview_state=='completed':
                if A.query.filter(A.vacancy_id==v.id,A.id!=a.id,A.status.in_(['offered','accepted','appointed'])).first():abort(400,description='This single-position vacancy already has an active offer or appointment.')
                a.offer_terms=clean('offer_terms',1000);a.status='offered'
            elif action in ('accept_offer','decline_offer') and owner and a.status=='offered':
                a.status='accepted' if action=='accept_offer' else 'declined';a.offer_accepted_at=now() if action=='accept_offer' else None
            elif action=='appoint' and admin and a.status=='accepted':
                if A.query.filter(A.vacancy_id==v.id,A.id!=a.id,A.status=='appointed').first():abort(400)
                a.disposition_note=clean('reason',500);a.appointed_at=now();a.status='appointed';v.status='closed';v.updated=now()
            else:abort(400,description='This recruitment action is not available for your role or the current status.')
        a.updated=now();audit(f'Recruitment application {aid}: {action}')
        return done('partner_recruit_application','Recruitment record updated. No account, payroll or actual employment contract was created.',aid=aid)

    @app.post('/recruitment/development')
    @roles_required(*ROLES)
    def partner_recruit_development_create():
        confirmed();kind,p=locked_actor()
        if kind!='teacher':abort(403)
        day=parse_day(request.form.get('activity_day',''),'activity date')
        if day>local_today():abort(400)
        if D.query.filter_by(teacher_id=current_user.id).count()>=100:abort(400,description='Professional development record limit reached.')
        r=D(teacher_id=current_user.id,title=clean('title',150),activity_day=day,reflection=clean('reflection',1500));db.session.add(r);db.session.flush();audit(f'Professional development record {r.id} submitted')
        return done('partner_recruitment_home','Development activity submitted for review.',view='development')

    @app.get('/recruitment/development/<int:did>')
    @roles_required(*ROLES)
    def partner_recruit_development(did):
        kind,p=scope();r=db.get_or_404(D,did)
        if kind!='admin' and r.teacher_id!=current_user.id:abort(404)
        return render_template('recruit_development.html',r=r,kind=kind)

    @app.post('/recruitment/development/<int:did>/review')
    @roles_required('admin')
    def partner_recruit_development_review(did):
        confirmed();r=db.get_or_404(D,did);locked_actor(candidate_id=r.teacher_id)
        r=D.query.filter_by(id=did).populate_existing().with_for_update().first_or_404()
        action=request.form.get('action')
        if action not in ('reviewed','returned') or r.status!='submitted':abort(400)
        r.status=action;r.review_note=clean('review_note',500);r.reviewed_at=now();audit(f'Professional development record {did}: {action}')
        return done('partner_recruit_development','Professional development review recorded.',did=did)
