"""Synthetic tests for consolidated school office; never uses production data."""
import unittest
from test_school import app,db,User
import test_school_partnerships as partner_fixtures

class MultiSchoolTest(unittest.TestCase):
    setUp=partner_fixtures.PartnershipTest.setUp
    tearDown=partner_fixtures.PartnershipTest.tearDown
    csrf=partner_fixtures.PartnershipTest.csrf
    post=partner_fixtures.PartnershipTest.post
    login=partner_fixtures.PartnershipTest.login
    school=partner_fixtures.PartnershipTest.school
    member=partner_fixtures.PartnershipTest.member
    sign=partner_fixtures.PartnershipTest.sign
    m=partner_fixtures.PartnershipTest.m

    def test_report_scope_and_review(self):
        a,b=self.school(),self.school('Beta School')
        learner=self.member(a,'Alpha Learner')
        self.member(a,'Alpha Coord','coordinator')
        victim=self.member(b,'Beta Learner')
        self.member(b,'Beta Coord','coordinator')
        office=f'/partners/schools/{a}/office'
        path=f'/partners/schools/{a}/reports'
        values=dict(learner_id=learner,period='2027 Term 1',subject1='Mathematics',mark1=95,comment='Verified',certificate='yes',confirm='yes')
        self.sign('Alpha Coord')
        self.assertEqual(self.c.get(office).status_code,200)
        self.assertEqual(self.c.get(f'/partners/schools/{b}/office').status_code,403)
        self.post(path,values,office,403) # must enrol before submitting
        self.login('admin')
        self.post(path,dict(values,learner_id=victim),office,404)
        self.post(path,dict(values,mark1=101),office,400)
        self.post(path,values,office)
        r=self.m['SchoolReport'].query.one();rid=r.id
        self.post(path,values,office,409)
        self.sign('Alpha Learner');self.assertEqual(self.c.get(f'{path}/{rid}').status_code,404)
        self.login('admin');self.post(f'{path}/{rid}/review',dict(action='approved',confirm='yes'),office)
        self.sign('Alpha Learner');report=self.c.get(f'{path}/{rid}');self.assertEqual(report.status_code,200);self.assertIn(b'Alpha School',report.data);self.assertIn(b'95',report.data)
        self.assertEqual(self.c.get(f'{path}/{rid}?certificate=yes').status_code,200)
        self.assertEqual(self.c.get(office).status_code,403)
        self.sign('Beta Learner');self.assertEqual(self.c.get(f'{path}/{rid}').status_code,403)
        self.sign('Beta Coord');self.assertEqual(self.c.get(f'{path}/{rid}').status_code,403)
        self.login('admin');self.post(f'{path}/{rid}/review',dict(action='revoked',confirm='yes'),office)
        self.sign('Alpha Learner');self.assertEqual(self.c.get(f'{path}/{rid}').status_code,404)

    def test_billing_and_school_scope(self):
        a,b=self.school(),self.school('Beta School')
        self.member(a,'Alpha Coord','coordinator');self.member(b,'Beta Coord','coordinator')
        self.member(a,'Alpha Learner')
        office=f'/partners/schools/{a}/office';path=f'/partners/schools/{a}/invoices'
        values=dict(period='2027 Term 1',description='Agreed access',amount=150000,due='2027-03-01',confirm='yes')
        self.login('admin');self.post(path,values,office);self.post(path,values,office,409)
        row=self.m['SchoolInvoice'].query.one();iid=row.id
        page=f'{path}/{iid}'
        self.post(page+'/payment',dict(amount=50000,reference='DEMO-001',confirm='yes'),page)
        self.post(page+'/payment',dict(amount=120000,reference='DEMO-002',confirm='yes'),page,400)
        self.post(page+'/payment',dict(amount=10000,reference='DEMO-001',confirm='yes'),page,409)
        self.sign('Alpha Coord')
        self.assertIn(b'100,000',self.c.get(page).data)
        # use the existing signed-in page's token rather than expecting a no-form invoice page
        token=self.csrf(office)
        self.assertEqual(self.c.post(page+'/payment',data=dict(amount=10000,reference='DEMO-002',confirm='yes',csrf_token=token)).status_code,403)
        self.sign('Beta Coord');self.assertEqual(self.c.get(page).status_code,403)
        self.sign('Alpha Learner');self.assertEqual(self.c.get(page).status_code,403)
        self.login('admin');rid=self.m['SchoolReceipt'].query.one().id
        self.post(page+'/correction',dict(action='void_invoice',reason='test',confirm='yes'),page,400)
        self.post(page+'/correction',dict(action='void_payment',receipt_id=rid,reason='test',confirm='yes'),page)
        self.post(page+'/correction',dict(action='void_invoice',reason='test',confirm='yes'),page)
        self.assertTrue(db.session.get(self.m['SchoolInvoice'],iid).voided)
        self.assertEqual(self.m['Fee'].query.count(),0)
        self.assertEqual(self.m['CashbookEntry'].query.count(),0)

    def test_policy_and_public_metadata(self):
        a=self.school();self.member(a,'Alpha Coord','coordinator')
        self.login('admin');office=f'/partners/schools/{a}/office';path=f'/partners/schools/{a}/policy'
        self.post(path,dict(motto='Learning together',require_mfa='yes',confirm='yes'),office,400)
        self.post(path,dict(motto='Learning together',confirm='yes'),office)
        self.sign('Alpha Coord');self.assertIn(b'Learning together',self.c.get(office).data)
        self.c=app.test_client()
        home=self.c.get('/');self.assertIn(b'google-site-verification',home.data);self.assertIn(b'public-analytics.js',home.data)
        self.assertIn('https://www.googletagmanager.com',home.headers['Content-Security-Policy'])
        self.assertNotIn("'unsafe-inline'",home.headers['Content-Security-Policy'])
        partnership=self.c.get('/school-partnerships')
        self.assertNotIn(b'name="robots" content="noindex"',partnership.data)
        self.assertIn(b'/school-partnerships',partnership.data)
        self.assertNotIn('https://www.googletagmanager.com',partnership.headers['Content-Security-Policy'])
        self.sign('Alpha Coord')
        private=self.c.get(office);self.assertEqual(private.headers['X-Robots-Tag'],'noindex');self.assertNotIn(b'public-analytics.js',private.data)

    def test_enrolled_coordinator_and_policy_gate(self):
        import re
        import pyotp
        import staff_mfa
        a=self.school();uid=self.member(a,'Alpha Coord','coordinator')
        learner=self.member(a,'Alpha Learner')
        settings='/account/two-factor'
        office=f'/partners/schools/{a}/office'
        self.sign('Alpha Coord')
        self.post(settings,dict(action='start',password='TestPassword!123'),settings)
        setup=self.c.get(settings)
        seed=re.search(rb'<code>([A-Z2-7]{32})</code>',setup.data).group(1).decode()
        self.post(settings,dict(action='enable',password='TestPassword!123',code=pyotp.TOTP(seed).at(staff_mfa.time.time()),acknowledge='yes'),settings,200)
        coordinator=self.c
        self.login('admin')
        self.post(f'/partners/schools/{a}/policy',dict(motto='Learning together',require_mfa='yes',confirm='yes'),office)
        self.c=coordinator
        self.post(f'/partners/schools/{a}/reports',dict(learner_id=learner,period='2027 Term 2',subject1='Science',mark1=88,confirm='yes'),office)
        self.assertEqual(self.m['SchoolReport'].query.count(),1)
        # Remove only synthetic test MFA record; policy must block management.
        db.session.delete(db.session.get(self.m['StaffMFA'],uid));db.session.commit()
        self.sign('Alpha Coord')
        self.post(f'/partners/schools/{a}/reports',dict(learner_id=learner,period='2027 Term 3',subject1='Science',mark1=88,confirm='yes'),office,403)

    def test_additive_migration_preserves_existing_records(self):
        from sqlalchemy.schema import CreateTable
        from sqlalchemy.dialects import postgresql
        a=self.school();learner=self.member(a,'Alpha Learner')
        models=[self.m[k] for k in ('SchoolPolicy','SchoolReport','SchoolInvoice','SchoolReceipt')]
        for model in reversed(models):
            model.__table__.drop(db.engine)
        db.create_all()
        self.assertEqual(db.session.get(self.m['PartnerSchool'],a).name,'Alpha School')
        self.assertEqual(db.session.get(self.m['PartnerMember'],learner).school_id,a)
        for model in models:
            sql=str(CreateTable(model.__table__).compile(dialect=postgresql.dialect()))
            self.assertIn('CREATE TABLE',sql)
