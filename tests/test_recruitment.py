"""Synthetic recruitment tests: scope, documents, independent decisions and interview consent."""
from datetime import datetime,timedelta
from io import BytesIO
import unittest
import test_school_partnerships as partnership
from test_school import app,db
from academic_planning import EAT,local_today
from school_partnerships import now

class RecruitmentTest(unittest.TestCase):
    setUp=partnership.PartnershipTest.setUp
    tearDown=partnership.PartnershipTest.tearDown
    login=partnership.PartnershipTest.login
    post=partnership.PartnershipTest.post
    csrf=partnership.PartnershipTest.csrf
    school=partnership.PartnershipTest.school
    member=partnership.PartnershipTest.member
    sign=partnership.PartnershipTest.sign
    m=partnership.PartnershipTest.m
    base='/recruitment'
    pdf=b'%PDF-1.4\nSynthetic teaching qualification test\n%%EOF'
    def vacancy_fields(self,**kw):
        d=dict(title='Maths teaching opportunity',grade='P4',subject='Mathematics',work_type='Part-time',responsibilities='Deliver supervised lessons',requirements='Relevant teaching experience',terms='Online, proposed hours and compensation subject to agreement',deadline=(local_today()+timedelta(days=10)).isoformat(),confirm='yes');d.update(kw);return d
    def vacancy(self,school=None):
        self.post(self.base+'/vacancies',self.vacancy_fields(**({'school':str(school)} if school else {})),self.base)
        return self.m['RecruitVacancy'].query.order_by(self.m['RecruitVacancy'].id.desc()).first().id
    def publish(self,vid):
        self.login('admin');p=f'{self.base}/vacancies/{vid}';self.post(p+'/review',dict(action='publish',confirm='yes'),p)
    def fields(self,with_pdf=True,**kw):
        d=dict(qualifications='Synthetic teaching course',statement='Teaching application statement',share_consent='yes',confirm='yes',document_consent='yes')
        if with_pdf:d['document']=(BytesIO(self.pdf),'qualification.pdf')
        d.update(kw);return d
    def apply(self,vid,**kw):
        p=f'{self.base}/vacancies/{vid}';self.post(p+'/apply',self.fields(**kw),p);return self.m['RecruitApplication'].query.order_by(self.m['RecruitApplication'].id.desc()).first().id
    def action(self,aid,action,status=302,**extra):
        p=f'{self.base}/applications/{aid}';self.post(p+'/action',dict(action=action,confirm='yes',**extra),p,status)
    def verify(self,aid):
        self.login('admin');self.action(aid,'verify',verified='yes',review_note='Synthetic independently verified credential')
    def test_partner_scope_and_private_pdf(self):
        a,b=self.school(),self.school('Beta school');self.member(a,'Alpha Recruiter','coordinator');self.member(b,'Beta Recruiter','coordinator');self.member(a,'Partner Teacher','teacher','P4');self.member(a,'Wrong Grade','teacher','P5');self.member(a,'Partner Learner','learner','P4')
        self.sign('Alpha Recruiter');self.post(self.base+'/vacancies',self.vacancy_fields(school=str(b)),self.base,403);vid=self.vacancy();vp=f'{self.base}/vacancies/{vid}'
        self.post(vp+'/review',dict(action='publish',confirm='yes'),vp,400)
        self.login('teacher');self.assertEqual(self.c.get(vp).status_code,404)
        self.publish(vid);self.sign('Wrong Grade');self.assertEqual(self.c.get(vp).status_code,404)
        self.sign('Partner Learner');self.assertEqual(self.c.get(self.base).status_code,403)
        self.sign('Partner Teacher');aid=self.apply(vid);ap=f'{self.base}/applications/{aid}'
        self.assertEqual(self.c.get(ap).status_code,200);self.assertIn(b'Private qualification evidence',self.c.get(ap).data)
        r=self.post(ap+'/document',dict(action='download',confirm='yes'),ap,200);self.assertEqual(r.data,self.pdf);self.assertIn('attachment',r.headers['Content-Disposition']);self.assertEqual(r.headers['Cache-Control'],'no-store')
        self.sign('Alpha Recruiter');self.assertEqual(self.c.get(ap).status_code,404)
        self.verify(aid);self.sign('Alpha Recruiter');r=self.c.get(ap);self.assertEqual(r.status_code,200);self.assertIn(b'Synthetic teaching course',r.data);self.assertNotIn(b'Synthetic independently verified credential',r.data);self.assertNotIn(b'Private qualification evidence',r.data);self.assertNotIn(b'partnerteacher@example.com',r.data)
        self.post(ap+'/document',dict(action='download',confirm='yes'),ap,404)
        self.sign('Beta Recruiter');self.assertEqual(self.c.get(ap).status_code,404);self.assertEqual(self.c.get(vp).status_code,404)
        self.login('other');self.assertEqual(self.c.get(ap).status_code,404)
        self.sign('Partner Teacher');self.action(aid,'withdraw',reason='No longer available');self.post(ap+'/document',dict(action='remove',confirm='yes'),ap)
        self.assertEqual(db.session.get(self.m['RecruitApplication'],aid).size,0)
        self.sign('Alpha Recruiter');self.assertEqual(self.c.get(ap).status_code,404)
    def test_application_validation_and_human_review(self):
        self.login('admin');vid=self.vacancy();self.publish(vid);vp=f'{self.base}/vacancies/{vid}';self.login('teacher')
        self.post(vp+'/apply',self.fields(share_consent=''),vp,400)
        self.post(vp+'/apply',self.fields(document=(BytesIO(b'bad file'),'bad.pdf')),vp,400)
        self.post(vp+'/apply',self.fields(document_consent=''),vp,400)
        self.post(vp+'/apply',self.fields(document=(BytesIO(b'%PDF-'+b'a'*(1024*1024)+b'%%EOF'),'big.pdf')),vp,400)
        self.assertEqual(self.c.post(vp+'/apply',data=self.fields()).status_code,400)
        aid=self.apply(vid,with_pdf=False);ap=f'{self.base}/applications/{aid}'
        self.post(vp+'/apply',self.fields(),vp,400)
        self.post(ap+'/document',dict(self.fields(),action='replace'),ap)
        self.action(aid,'verify',400,verified='yes',review_note='Fake review')
        self.login('admin');self.action(aid,'verify',400,review_note='Missing explicit verification');self.action(aid,'offer',400,offer_terms='Premature')
        self.verify(aid);self.login('teacher');self.post(ap+'/document',dict(self.fields(),action='replace'),ap,400)
        self.login('learner');self.assertEqual(self.c.get(self.base).status_code,403);self.login('parent');self.assertEqual(self.c.get(ap).status_code,403)
    def test_interview_and_appointment(self):
        self.login('admin');vid=self.vacancy();self.publish(vid)
        self.login('teacher');aid=self.apply(vid,with_pdf=False);self.verify(aid);self.action(aid,'shortlist',reason='Relevant teaching review')
        self.action(aid,'offer',400,offer_terms='Premature')
        t=(datetime.now(EAT)+timedelta(days=1)).strftime('%Y-%m-%dT%H:%M')
        self.action(aid,'interview',400,interview_at=t,meeting_url='https://example.com/meeting')
        self.action(aid,'interview',interview_at=t,meeting_url='https://meet.google.com/abc-defg-hij',interview_note='Bring lesson plan')
        self.action(aid,'accept_interview',400);self.login('teacher');self.action(aid,'accept_interview')
        self.login('admin');self.action(aid,'complete_interview',400)
        a=db.session.get(self.m['RecruitApplication'],aid);a.interview_at=now()-timedelta(hours=1);db.session.commit();self.action(aid,'complete_interview');self.action(aid,'offer',offer_terms='Proposed role: teaching two lessons weekly, separate formal agreement')
        self.action(aid,'appoint',400,reason='Applicant has not accepted')
        self.login('teacher');self.action(aid,'accept_offer');self.login('admin');self.action(aid,'appoint',reason='Human approved and formal arrangements to be handled separately')
        a=db.session.get(self.m['RecruitApplication'],aid);self.assertEqual(a.status,'appointed');self.assertEqual(a.vacancy.status,'closed');self.assertIsNotNone(a.appointed_at)
        self.assertEqual(self.m['PayrollBill'].query.count(),0);self.assertEqual(self.m['SpecialistAssignment'].query.count(),0)
        self.action(aid,'appoint',400,reason='Duplicate')
    def test_school_suspension_and_offer_capacity(self):
        sid=self.school();self.login('admin');vid=self.vacancy(sid);self.publish(vid)
        self.login('teacher');first=self.apply(vid,with_pdf=False);self.login('other');second=self.apply(vid,with_pdf=False)
        for aid in (first,second):
            self.verify(aid);self.action(aid,'shortlist',reason='Human shortlist')
            row=db.session.get(self.m['RecruitApplication'],aid);row.interview_at=now()-timedelta(hours=1);row.interview_state='completed';db.session.commit()
        self.action(first,'offer',offer_terms='Proposed one position');self.action(second,'offer',400,offer_terms='Second offer')
        self.post(f'/admin/partnerships/{sid}/status',dict(status='suspended',confirm='yes'),'/admin/partnerships')
        self.login('teacher');self.action(first,'accept_offer',400);self.action(first,'withdraw',reason='School unavailable')
    def test_development_privacy(self):
        self.login('teacher');p=self.base+'?view=development';self.post(self.base+'/development',dict(title='Training activity',activity_day=local_today().isoformat(),reflection='Practised lesson delivery',confirm='yes'),p)
        did=self.m['RecruitDevelopment'].query.one().id;path=self.base+f'/development/{did}'
        self.assertEqual(self.c.get(path).status_code,200);self.login('other');self.assertEqual(self.c.get(path).status_code,404)
        self.login('admin');self.post(path+'/review',dict(action='reviewed',confirm='yes',review_note='Reviewed activity description'),path)
        self.login('teacher');self.assertIn(b'Reviewed activity description',self.c.get(path).data)
        self.post(path+'/review',dict(action='reviewed',confirm='yes',review_note='Unauthorized'),path,403)
    def test_profile_match_and_expiry(self):
        self.login('admin');vid=self.vacancy();self.publish(vid);self.login('teacher');vp=f'{self.base}/vacancies/{vid}'
        self.assertNotIn(b'Verified subject/class match',self.c.get(self.base).data)
        db.session.add(self.m['SpecialistProfile'](teacher_id=self.ids['teacher'],subject='Mathematics',grade='P4',qualifications='Synthetic',status='verified'));db.session.commit()
        self.assertIn(b'Verified subject/class match',self.c.get(self.base).data)
        v=db.session.get(self.m['RecruitVacancy'],vid);v.deadline=local_today()-timedelta(days=1);db.session.commit()
        self.assertNotIn(b'Maths teaching opportunity',self.c.get(self.base).data);self.post(vp+'/apply',self.fields(),vp,400)
