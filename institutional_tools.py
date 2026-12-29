"""School-scoped bulk invitations and timed examinations; no legacy role grants."""
import csv
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from io import StringIO
import json
import re
import secrets
from flask import abort, render_template, request, redirect, url_for
from flask_login import current_user
from sqlalchemy.exc import IntegrityError
from class_routing import CLASS_NAMES
from academic_planning import EAT


def utc_now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def install_institutional_tools(app, db, User, roles_required):
    m = app.extensions['ageb_models']
    School, Member, Invite, Audit = (m[k] for k in ('PartnerSchool', 'PartnerMember', 'PartnerInvite', 'Audit'))
    class Exam(db.Model):
        __tablename__ = 'partner_school_exam'
        id = db.Column(db.Integer, primary_key=True)
        school_id = db.Column(db.Integer, db.ForeignKey('partner_school.id'), nullable=False, index=True)
        title = db.Column(db.String(150), nullable=False)
        grade = db.Column(db.String(12), nullable=False)
        subject = db.Column(db.String(80), nullable=False)
        starts_at = db.Column(db.DateTime, nullable=False)
        ends_at = db.Column(db.DateTime, nullable=False)
        duration = db.Column(db.Integer, nullable=False)
        questions = db.Column(db.Text, nullable=False)
        state = db.Column(db.String(12), nullable=False, default='draft')
        creator_id = db.Column(db.Integer, db.ForeignKey('user.id'), nullable=False)
        __table_args__ = (db.CheckConstraint('duration >= 1 AND duration <= 180'),)
    class Attempt(db.Model):
        __tablename__ = 'partner_school_exam_attempt'
        exam_id = db.Column(db.Integer, db.ForeignKey('partner_school_exam.id'), primary_key=True)
        learner_id = db.Column(db.Integer, db.ForeignKey('partner_member.user_id'), primary_key=True)
        started_at = db.Column(db.DateTime, nullable=False)
        deadline = db.Column(db.DateTime, nullable=False)
        submitted_at = db.Column(db.DateTime)
        answers = db.Column(db.Text)
        score = db.Column(db.Integer)
    m.update(InstitutionExam=Exam, InstitutionExamAttempt=Attempt)
    def audit(text):
        db.session.add(Audit(actor_id=current_user.id, action=text))
    def membership():
        row = db.session.get(Member, current_user.id, populate_existing=True)
        if current_user.role != 'partner' or not row or not row.active or row.school.status != 'approved' or not current_user.active or not current_user.approved:
            abort(403)
        return row
    def school_scope(sid, roles=('coordinator',), lock=False):
        row = None if current_user.role == 'admin' else membership()
        if row and (row.school_id != sid or row.role not in roles): abort(403)
        q = School.query.filter_by(id=sid).populate_existing()
        school = (q.with_for_update() if lock else q).first_or_404()
        if row and (membership().school_id != sid or school.status != 'approved'): abort(403)
        return school, row
    def confirmed():
        if request.form.get('confirm') != 'yes': abort(400, description='Confirm the requested change.')
    def field(key, size):
        s = request.form.get(key, '').strip()
        if not s or len(s) > size: abort(400, description='Check the required fields.')
        return s
    def extract_invites(text):
        if len(text) > 11000: abort(400)
        try: rows = list(csv.reader(StringIO(text), strict=True))
        except csv.Error: abort(400, description='Use email,role,class on each line.')
        if rows and [v.strip().lower() for v in rows[0]] == ['email','role','class']: rows.pop(0)
        if not 1 <= len(rows) <= 25: abort(400, description='Submit between 1 and 25 invitation rows.')
        clean, seen = [], set()
        for row in rows:
            if len(row) != 3: abort(400, description='Each row must contain email,role,class.')
            email, role, grade = (s.strip() for s in row)
            email, role, grade = email.lower(), role.lower(), grade.upper()
            if (not re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', email) or len(email)>255 or email in seen or role not in ('teacher','learner') or grade not in CLASS_NAMES):
                abort(400, description='Check email, unique rows, teacher/learner role and exact class.')
            seen.add(email); clean.append((email, role, grade))
        return clean
    @app.route('/partners/schools/<int:sid>/bulk-invitations', methods=['GET','POST'])
    @roles_required('admin','partner')
    def partner_bulk_invites(sid):
        school, row = school_scope(sid, lock=request.method=='POST')
        if school.status != 'approved': abort(403)
        results = None
        if request.method == 'POST':
            confirmed()
            entries = extract_invites(request.form.get('entries',''))
            emails = [email for email,_,_ in entries]
            # Reject a whole batch, avoiding partially-issued or overwritten invitations.
            outstanding = Invite.query.filter(Invite.school_id==sid,Invite.used_at.is_(None),Invite.revoked.is_(False),Invite.expires>utc_now())
            if (outstanding.count()+len(entries)>50 or Member.query.filter_by(school_id=sid).count()+len(entries)>app.extensions.get("ageb_commercial_account_limit", lambda sid: 300)(sid)
                    or User.query.filter(User.email.in_(emails)).first() or outstanding.filter(Invite.email.in_(emails)).first()):
                abort(409, description='A row already has an account or outstanding invitation, or school capacity would be exceeded. Review the batch.')
            results=[]
            for email,role,grade in entries:
                code=secrets.token_urlsafe(32)
                db.session.add(Invite(school_id=sid,email=email,role=role,grade=grade,digest=sha256(code.encode()).hexdigest(),created_by=current_user.id,expires=utc_now()+timedelta(hours=72)))
                results.append((email,role,grade,code))
            audit(f'Issued {len(results)} individual partner invitations for school {sid}')
            db.session.commit()
        return render_template('school_bulk_invites.html',school=school,results=results)
    def exam_scope(sid,eid,roles=('coordinator','teacher','learner'),lock=False):
        school,row=school_scope(sid,roles,lock=lock)
        q=Exam.query.filter_by(id=eid,school_id=sid).populate_existing()
        exam=(q.with_for_update() if lock else q).first_or_404()
        if row and row.role in ('teacher','learner') and row.grade != exam.grade: abort(404)
        if row and row.role=='learner' and exam.state not in ('published','released'): abort(404)
        return school,row,exam
    def parse_time(key):
        try:
            value=datetime.fromisoformat(field(key,32))
            if value.tzinfo or not 2020<=value.year<=2099: raise ValueError()
            return value.replace(tzinfo=EAT).astimezone(timezone.utc).replace(tzinfo=None)
        except ValueError: abort(400, description='Enter a valid East Africa Time date.')
    @app.route('/partners/schools/<int:sid>/examinations',methods=['GET','POST'])
    @roles_required('admin','partner')
    def partner_institution_exams(sid):
        school,row=school_scope(sid,('coordinator','teacher','learner'),lock=request.method=='POST')
        q=Exam.query.filter_by(school_id=sid)
        if row and row.role in ('teacher','learner'): q=q.filter_by(grade=row.grade)
        if row and row.role=='learner': q=q.filter(Exam.state.in_(['published','released']))
        if request.method=='POST':
            if school.status!='approved' or (row and row.role not in ('coordinator','teacher')): abort(403)
            confirmed(); grade=field('grade',12)
            if grade not in CLASS_NAMES or (row and row.role=='teacher' and row.grade != grade): abort(403)
            start,end=parse_time('starts'),parse_time('ends')
            try: duration=int(field('duration',3))
            except ValueError: abort(400)
            if not 1<=duration<=180 or end<=start or end-start<timedelta(minutes=duration) or start<=utc_now(): abort(400,description='Choose a future examination window long enough for the duration.')
            questions=[]
            for i in range(1,11):
                prompt=request.form.get(f'q{i}','').strip()
                options=[request.form.get(f'q{i}_{j}','').strip() for j in range(4)]
                correct=request.form.get(f'correct{i}','')
                if not prompt and not any(options):continue
                if not prompt or len(prompt)>400 or any(not s or len(s)>160 for s in options) or len({s.casefold() for s in options})!=4 or correct not in ('0','1','2','3'): abort(400,description='Each question needs four distinct answers and one correct choice.')
                questions.append({'prompt':prompt,'options':options,'correct':int(correct)})
            if not questions: abort(400,description='Enter at least one question.')
            exam=Exam(school_id=sid,title=field('title',150),subject=field('subject',80),grade=grade,starts_at=start,ends_at=end,duration=duration,questions=json.dumps(questions),creator_id=current_user.id)
            db.session.add(exam);db.session.flush();audit(f'Created school examination {exam.id} for school {sid}');db.session.commit()
            return redirect(url_for('partner_institution_exams',sid=sid))
        return render_template('school_exams.html',school=school,member=row,exams=q.order_by(Exam.starts_at.desc()).limit(100).all(),grades=CLASS_NAMES)
    @app.post('/partners/schools/<int:sid>/examinations/<int:eid>/review')
    @roles_required('admin','partner')
    def partner_institution_exam_review(sid,eid):
        school,row,exam=exam_scope(sid,eid,('coordinator',),lock=True);confirmed()
        if school.status!='approved': abort(403)
        action=request.form.get('action')
        if action=='published' and exam.state=='draft' and exam.starts_at>utc_now(): exam.state=action
        elif action=='released' and exam.state=='published' and exam.ends_at<=utc_now(): exam.state=action
        else: abort(409,description='Publish before the start and release results after the scheduled end.')
        audit(f'School {sid} examination {eid} {action}');db.session.commit()
        return redirect(url_for('partner_institution_exam',sid=sid,eid=eid))
    @app.route('/partners/schools/<int:sid>/examinations/<int:eid>',methods=['GET','POST'])
    @roles_required('admin','partner')
    def partner_institution_exam(sid,eid):
        school,row,exam=exam_scope(sid,eid,lock=request.method=='POST')
        questions=json.loads(exam.questions);learner=bool(row and row.role=='learner');attempt=None
        now=utc_now()
        if learner:
            q=Attempt.query.filter_by(exam_id=eid,learner_id=row.user_id).populate_existing()
            attempt=(q.with_for_update() if request.method=='POST' else q).first()
            if request.method=='POST':
                if exam.state!='published' or now<exam.starts_at or now>=exam.ends_at: abort(409,description='This examination is not open.')
                if request.form.get('action')=='start':
                    if attempt: abort(409)
                    attempt=Attempt(exam_id=eid,learner_id=row.user_id,started_at=now,deadline=min(now+timedelta(minutes=exam.duration),exam.ends_at))
                    db.session.add(attempt)
                    try:db.session.commit()
                    except IntegrityError:db.session.rollback();abort(409)
                elif request.form.get('action')=='submit':
                    if not attempt or attempt.submitted_at or now>=attempt.deadline: abort(409,description='This attempt is closed.')
                    answers=[]
                    for i in range(len(questions)):
                        answer=request.form.get(f'answer{i}','')
                        if answer not in ('','0','1','2','3'): abort(400)
                        answers.append(int(answer) if answer else None)
                    attempt.answers=json.dumps(answers);attempt.score=sum(v==q['correct'] for v,q in zip(answers,questions));attempt.submitted_at=now
                    db.session.commit()
                else:abort(400)
                return redirect(url_for('partner_institution_exam',sid=sid,eid=eid))
            # Do not send answer keys or questions outside an active attempt.
            active=bool(attempt and not attempt.submitted_at and exam.state=='published' and now<attempt.deadline)
            visible=[{'prompt':q['prompt'],'options':q['options']} for q in questions] if active else []
            return render_template('school_exam_detail.html',school=school,exam=exam,member=row,learner=True,attempt=attempt,questions=visible,total=len(questions),active=active,can_start=bool(not attempt and exam.state=='published' and exam.starts_at<=now<exam.ends_at),released=exam.state=='released',now=now)
        if request.method=='POST':abort(403)
        attempts=(db.session.query(Attempt,User.full_name).join(User,User.id==Attempt.learner_id).filter(Attempt.exam_id==eid).order_by(User.full_name).limit(300).all() if exam.state=='released' else [])
        return render_template('school_exam_detail.html',school=school,exam=exam,member=row,learner=False,questions=questions,total=len(questions),results=attempts,now=now)
