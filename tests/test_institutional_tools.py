"""No production data, messages, or payment provider requests."""
from datetime import datetime, timedelta, timezone
from unittest import TestCase, mock
import re
from test_school import app, db, User
import test_school_partnerships as fixtures
from academic_planning import EAT

class InstitutionalToolsTest(TestCase):
    setUp=fixtures.PartnershipTest.setUp
    tearDown=fixtures.PartnershipTest.tearDown
    csrf=fixtures.PartnershipTest.csrf
    post=fixtures.PartnershipTest.post
    login=fixtures.PartnershipTest.login
    school=fixtures.PartnershipTest.school
    member=fixtures.PartnershipTest.member
    sign=fixtures.PartnershipTest.sign
    m=fixtures.PartnershipTest.m
    def test_bulk_invites_all_or_nothing_private(self):
        a,b=self.school(),self.school('Beta School')
        self.member(a,'Alpha Coord','coordinator');self.member(b,'Beta Coord','coordinator')
        path=f'/partners/schools/{a}/bulk-invitations'
        self.sign('Beta Coord');self.assertEqual(self.c.get(path).status_code,403)
        self.sign('Alpha Coord');self.post(path,dict(entries='learner@example.test,learner,P4\ninvalid,teacher,P4',confirm='yes'),path,400)
        self.assertEqual(self.m['PartnerInvite'].query.count(),0)
        result=self.post(path,dict(entries='email,role,class\nstudent@example.test,learner,P4\nmentor@example.test,teacher,S3',confirm='yes'),path,200)
        self.assertIn('no-store',result.headers['Cache-Control']);self.assertEqual(result.headers['X-Robots-Tag'],'noindex')
        codes=re.findall(rb'<code>([A-Za-z0-9_-]{43})</code>',result.data);self.assertEqual(len(codes),2)
        self.assertEqual(self.m['PartnerInvite'].query.count(),2)
        self.assertEqual(User.query.filter_by(email='student@example.test').count(),0)
        for code in codes:self.assertFalse(self.m['PartnerInvite'].query.filter_by(digest=code.decode()).first())
        self.post(path,dict(entries='mentor@example.test,teacher,S3',confirm='yes'),path,409)
        self.assertEqual(self.m['PartnerInvite'].query.count(),2)
        self.c=app.test_client();self.post('/partners/join',dict(code=codes[0].decode(),email='student@example.test',full_name='Synthetic test learner',password='SyntheticPass!123',confirm='SyntheticPass!123'),'/partners/join')
        u=User.query.filter_by(email='student@example.test').one();self.assertEqual(u.role,'partner');self.assertEqual(db.session.get(self.m['PartnerMember'],u.id).school_id,a)
    def test_timed_exam_school_class_and_release(self):
        a,b=self.school(),self.school('Beta School')
        self.member(a,'Alpha Coord','coordinator');self.member(a,'Alpha Teacher','teacher');self.member(a,'Alpha Learner');self.member(a,'Alpha Other',grade='P5');self.member(b,'Beta Learner');self.member(b,'Beta Coord','coordinator')
        path=f'/partners/schools/{a}/examinations'
        now=datetime.now(timezone.utc).replace(tzinfo=None,second=0,microsecond=0)
        def eat(t):return t.replace(tzinfo=timezone.utc).astimezone(EAT).replace(tzinfo=None).isoformat(timespec='minutes')
        data=dict(title='Maths 1',subject='Mathematics',grade='P4',starts=eat(now+timedelta(minutes=5)),ends=eat(now+timedelta(minutes=60)),duration='10',q1='Two plus two?',q1_0='3',q1_1='4',q1_2='5',q1_3='6',correct1='1',confirm='yes')
        with mock.patch('institutional_tools.utc_now',return_value=now):
            self.sign('Alpha Teacher');self.post(path,dict(data,grade='P5'),path,403);self.post(path,data,path)
            exam=self.m['InstitutionExam'].query.one();eid=exam.id;detail=f'{path}/{eid}'
            self.post(detail+'/review',dict(action='published',confirm='yes'),path,403)
            self.sign('Alpha Learner');self.assertEqual(self.c.get(detail).status_code,404)
            self.sign('Beta Coord');self.assertEqual(self.c.get(path).status_code,403)
            self.sign('Alpha Coord');self.post(detail+'/review',dict(action='published',confirm='yes'),detail)
            self.sign('Alpha Learner');self.assertNotIn(b'Two plus two?',self.c.get(detail).data)
            self.post(detail,dict(action='start'),'/partners',409)
        with mock.patch('institutional_tools.utc_now',return_value=now+timedelta(minutes=6)):
            self.sign('Alpha Other');self.assertEqual(self.c.get(detail).status_code,404)
            self.sign('Beta Learner');self.assertEqual(self.c.get(detail).status_code,403)
            self.sign('Alpha Learner');self.post(detail,dict(action='start'),detail)
            body=self.c.get(detail).data;self.assertIn(b'Two plus two?',body);self.assertNotIn(b'Correct:',body)
            self.post(detail,dict(action='submit',answer0='1'),detail)
            self.assertNotIn(b'Result: 1/1',self.c.get(detail).data)
            self.post(detail,dict(action='submit',answer0='2'),'/partners',409)
            self.sign('Alpha Coord');self.post(detail+'/review',dict(action='released',confirm='yes'),'/partners',409)
        with mock.patch('institutional_tools.utc_now',return_value=now+timedelta(minutes=61)):
            self.sign('Alpha Coord');self.post(detail+'/review',dict(action='released',confirm='yes'),detail)
            self.sign('Alpha Learner');self.assertIn(b'Result: 1/1',self.c.get(detail).data)
            self.assertEqual(self.m['InstitutionExamAttempt'].query.count(),1)
    def test_additive_tables(self):
        from sqlalchemy.schema import CreateTable
        from sqlalchemy.dialects import postgresql
        for key in ('InstitutionExam','InstitutionExamAttempt'):
            self.assertIn('CREATE TABLE',str(CreateTable(self.m[key].__table__).compile(dialect=postgresql.dialect())))
