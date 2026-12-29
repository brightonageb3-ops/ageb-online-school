"""Synthetic marketplace tests: review, scoped licenses and teacher consent."""
from datetime import timedelta
from io import BytesIO
import unittest
from test_school import app,db,User
from academic_planning import local_today
import test_teacher_coordination as tc

class MarketTest(unittest.TestCase):
    setUp=tc.CoordinationTest.setUp
    tearDown=tc.CoordinationTest.tearDown
    csrf=tc.CoordinationTest.csrf
    post=tc.CoordinationTest.post
    login=tc.CoordinationTest.login
    sign=tc.CoordinationTest.sign
    school=tc.CoordinationTest.school
    member=tc.CoordinationTest.member
    m=tc.CoordinationTest.m
    profile=tc.CoordinationTest.profile
    example=tc.CoordinationTest.example
    url="/partners/coordination"
    base="/marketplace"
    pdf=b"%PDF-1.4\nSYNTHETIC LICENSED FILE\n%%EOF"

    def fields(self,**kw):
        d=dict(title="Fractions practice",subject="Mathematics",grade="P4",kind="Notes",
               description="Teacher-created fractions material",rights="Original school-use permission",price=0,
               pdf=(BytesIO(self.pdf),"fractions.pdf"),confirm="yes",rights_confirm="yes")
        d.update(kw);return d
    def upload(self,**kw):
        self.post(self.base+"/resources",self.fields(**kw),self.base+"?view=mine")
        return self.m["MarketResource"].query.order_by(self.m["MarketResource"].id.desc()).first().id
    def publish(self,rid):
        self.login("admin");p=f"{self.base}/resources/{rid}"
        self.post(p+"/review",dict(action="publish",confirm="yes"),p)
    def download(self,path,status=200):
        r=self.post(path+"/download",{},path,status)
        if status==200:
            self.assertEqual(r.data,self.pdf);self.assertIn("attachment",r.headers["Content-Disposition"])
            self.assertIn("no-store",r.headers["Cache-Control"])
        return r

    def test_resource_review_free_and_withdrawal(self):
        self.login("teacher");rid=self.upload();p=f"{self.base}/resources/{rid}"
        self.assertIn(b"Pending",self.c.get(p).data)
        self.download(p)
        self.assertEqual(db.session.get(self.m["MarketResource"],rid).staff_downloads,0)
        self.post(p+"/review",dict(action="publish",confirm="yes"),p,400)
        self.login("other");self.assertEqual(self.c.get(p).status_code,404)
        self.assertNotIn(b"Fractions practice",self.c.get(self.base).data)
        self.publish(rid)
        self.login("other");self.assertIn(b"Fractions practice",self.c.get(self.base).data)
        self.assertEqual(self.c.post(p+"/download",data={}).status_code,400)
        self.download(p)
        self.assertEqual(db.session.get(self.m["MarketResource"],rid).staff_downloads,1)
        self.login("learner");self.assertEqual(self.c.get(self.base).status_code,403)
        self.assertEqual(self.c.get(p).status_code,403)
        self.login("parent");self.assertEqual(self.c.get(self.base).status_code,403)
        self.login("teacher");self.post(p+"/review",dict(action="withdraw",review_note="Correct material",confirm="yes"),p)
        self.login("other");self.assertEqual(self.c.get(p).status_code,404)
        self.post(p+"/download",{},self.base,404)

    def test_partner_paid_license_isolation(self):
        a,b=self.example();self.member(a,"Alpha teacher","teacher","P4");self.member(a,"Wrong teacher","teacher","P5");self.member(b,"Beta teacher","teacher","P4")
        self.login("teacher");rid=self.upload(price=15000)
        p=f"{self.base}/resources/{rid}";self.publish(rid)
        self.login("other");self.download(p,404)
        self.sign("Alpha Coord");self.post(p+"/request",dict(confirm="yes"),p)
        self.post(p+"/request",dict(confirm="yes"),p,400)
        self.download(p,404)
        self.sign("Alpha teacher");self.download(p,404);self.post(p+"/request",dict(confirm="yes"),p,403)
        self.sign("Wrong teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Learner");self.assertEqual(self.c.get(self.base).status_code,403)
        self.login("admin");g=f"{p}/grants/{a}"
        self.post(g,dict(action="approve",confirm="yes"),p,400)
        self.post(g,dict(action="approve",confirm="yes",payment_verified="yes",verified_reference="Internal test authorization"),p)
        self.sign("Alpha Coord");self.assertIn(b"Approved",self.c.get(p).data);self.assertNotIn(b"Internal test authorization",self.c.get(p).data)
        self.sign("Alpha teacher");self.download(p)
        self.assertEqual(db.session.get(self.m["MarketGrant"],(rid,a)).downloads,1)
        self.sign("Beta teacher");self.download(p,404)
        self.sign("Beta Coord");self.assertNotIn(b"Alpha School",self.c.get(self.base+"?view=requests").data)
        self.login("admin");self.post(g,dict(action="revoke",confirm="yes",review_note="Correct authorization"),p)
        self.sign("Alpha teacher");self.download(p,404)
        self.login("admin");self.post(g,dict(action="approve",confirm="yes",payment_verified="yes",verified_reference="Internal recheck"),p)
        self.sign("Alpha teacher");self.download(p)
        self.login("admin");self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),"/admin/partnerships")
        self.sign("Alpha teacher");self.assertEqual(self.c.get(p).status_code,403)

    def test_creator_rights_and_school_suspension(self):
        a,b=self.example();self.member(a,"Alpha teacher","teacher","P4")
        self.sign("Alpha teacher")
        self.post(self.base+"/resources",self.fields(rights_confirm=""),self.base,400)
        self.post(self.base+"/resources",self.fields(grade="P5"),self.base,403)
        self.post(self.base+"/resources",self.fields(pdf=(BytesIO(b"not a pdf"),"bad.pdf")),self.base,400)
        self.post(self.base+"/resources",self.fields(price=-1),self.base,400)
        rid=self.upload();p=f"{self.base}/resources/{rid}"
        self.publish(rid)
        self.sign("Beta Coord");self.post(p+"/request",dict(confirm="yes"),p)
        self.login("admin");self.post(f"{p}/grants/{b}",dict(action="approve",confirm="yes"),p)
        self.sign("Beta Coord");self.download(p)
        self.login("admin");self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),"/admin/partnerships")
        self.sign("Beta Coord");self.assertEqual(self.c.get(p).status_code,404)
        self.post(p+"/download",{},self.base,404)

    def proposal(self,sid,pid,**kw):
        d=dict(school=sid,profile=pid,title="Specialist maths support",responsibilities="Prepare two practice lessons and coordinate dates",
               fee=50000,starts=local_today().isoformat(),ends=local_today().isoformat(),confirm="yes")
        d.update(kw);return d

    def test_service_agreement_consent_and_scope(self):
        a,b=self.example();pid=self.profile(teacher="teacher")
        self.sign("Alpha Coord")
        page=self.c.get(self.base+"?view=specialists&grade=P4&subject=Mathematics")
        self.assertEqual(page.status_code,200);self.assertIn(b"Teacher",page.data);self.assertNotIn(b"teacher@example.com",page.data)
        self.post(self.base+"/agreements",self.proposal(b,pid),self.base,403)
        self.post(self.base+"/agreements",self.proposal(a,pid),self.base)
        aid=self.m["MarketAgreement"].query.one().id;p=f"{self.base}/agreements/{aid}"
        self.post(self.base+"/agreements",self.proposal(a,pid),self.base,400)
        self.post(p,dict(action="accept",confirm="yes"),p,400)
        self.sign("Beta Coord");self.assertEqual(self.c.get(p).status_code,404);self.assertNotIn(b"Specialist maths support",self.c.get(self.base+"?view=agreements").data)
        self.login("other");self.assertEqual(self.c.get(p).status_code,404)
        self.login("admin");self.post(p,dict(action="approve",admin_note="Verified",confirm="yes"),p,400)
        self.login("teacher");self.assertIn(b"50,000",self.c.get(p).data)
        self.post(p,dict(action="accept",teacher_note="Agreed",confirm="yes"),p)
        self.login("admin");self.post(p,dict(action="approve",admin_note="Confirmed terms",confirm="yes"),p)
        row=db.session.get(self.m["MarketAgreement"],aid);self.assertEqual(row.status,"active");self.assertIsNotNone(row.accepted_at)
        self.assertEqual(self.m["SpecialistRequest"].query.count(),0)
        self.sign("Alpha Coord");self.assertIn(b"Active",self.c.get(p).data)
        self.post(p,dict(action="cancel",reason="Change",confirm="yes"),p,400)
        self.login("admin");self.post(p,dict(action="complete",admin_note="Completion reviewed",confirm="yes"),p)
        self.assertEqual(db.session.get(self.m["MarketAgreement"],aid).status,"completed")

    def test_profile_revocation_blocks_approval(self):
        a,b=self.example();pid=self.profile(teacher="teacher",verify=False)
        self.sign("Alpha Coord");self.post(self.base+"/agreements",self.proposal(a,pid),self.base,400)
        self.login("admin");self.post(self.url+f"/profile/{pid}/review",dict(status="verified",confirm="yes"),self.url)
        self.sign("Alpha Coord");self.post(self.base+"/agreements",self.proposal(a,pid,ends=(local_today()+timedelta(days=20)).isoformat()),self.base)
        aid=self.m["MarketAgreement"].query.one().id;p=f"{self.base}/agreements/{aid}"
        self.login("teacher");self.post(p,dict(action="accept",confirm="yes"),p)
        self.login("admin");db.session.get(self.m["SpecialistProfile"],pid).status="rejected";db.session.commit()
        self.post(p,dict(action="approve",admin_note="Should be blocked",confirm="yes"),p,400)
        self.assertEqual(db.session.get(self.m["MarketAgreement"],aid).status,"accepted")
        self.post(p,dict(action="cancel",reason="Profile revoked",confirm="yes"),p)
        self.assertEqual(db.session.get(self.m["MarketAgreement"],aid).status,"cancelled")
