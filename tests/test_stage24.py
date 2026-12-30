"""Stage 24 regression exercises actual Flask routes and synthetic records only."""
import unittest
from io import BytesIO
from datetime import datetime, timezone
from PIL import Image
import test_school_partnerships as fixture
from test_school import app, db, User

class Stage24Test(unittest.TestCase):
    setUp=fixture.PartnershipTest.setUp
    tearDown=fixture.PartnershipTest.tearDown
    csrf=fixture.PartnershipTest.csrf
    post=fixture.PartnershipTest.post
    login=fixture.PartnershipTest.login
    sign=fixture.PartnershipTest.sign
    school=fixture.PartnershipTest.school
    member=fixture.PartnershipTest.member
    m=fixture.PartnershipTest.m

    def profile_fields(self, **changes):
        d=dict(action="save",confirm="yes",about="Fictional school offering mathematics.",programmes="Primary and secondary",country="Uganda",curriculum="Uganda national curriculum",languages="English, Kiswahili",preferred_currency="UGX")
        d.update(changes);return d

    def test_public_demo_and_languages(self):
        for role in ("learner","teacher","parent","school","admin"):
            page=self.c.get("/demo?role="+role)
            self.assertEqual(page.status_code,200)
            self.assertIn(b"fictional",page.data)
            self.assertNotIn(b"admin@example.com",page.data)
            self.assertIn("noindex",page.headers["X-Robots-Tag"])
        self.assertEqual(self.c.get("/demo?role=unknown").status_code,404)
        for lang,word in (("en","Learn from anywhere"),("sw","Jifunze kutoka popote"),("ar","تعلّم من أي مكان"),("fr","Apprenez où que vous soyez")):
            page=self.c.get("/quick-access?language="+lang)
            self.assertEqual(page.status_code,200);self.assertIn(word.encode(),page.data)
        self.assertIn(b'dir="rtl"',self.c.get("/quick-access?language=ar").data)
        self.assertEqual(self.c.get("/school-network/guide").status_code,200)
        self.assertEqual(self.m["Stage24SchoolProfile"].query.count(),0)

    def test_profiles_publication_private_enquiries_and_isolation(self):
        a,b=self.school(),self.school("Beta School")
        self.member(a,"Alpha Coord","coordinator");self.member(b,"Beta Coord","coordinator")
        self.member(a,"Alpha Learner")
        path=f"/partners/schools/{a}/launch"
        self.sign("Alpha Coord")
        self.assertEqual(self.c.get(path).status_code,200)
        self.assertEqual(self.c.get(f"/partners/schools/{b}/launch").status_code,403)
        self.post(path,self.profile_fields(logo=(BytesIO(b"invalid"),"wrong.webp")),path,400)
        self.post(path,self.profile_fields(preferred_currency="INVALID"),path,400)
        img=BytesIO();Image.new("RGB",(64,64),"blue").save(img,"PNG");img.seek(0)
        self.post(path,self.profile_fields(logo=(img,"badge.png")),path)
        profile=db.session.get(self.m["Stage24SchoolProfile"],a);slug=profile.slug
        public=f"/schools/{slug}"
        self.assertEqual(profile.state,"review")
        self.post(path,dict(action="publish",confirm="yes"),path,403)
        self.c=app.test_client()
        self.assertEqual(self.c.get(public).status_code,404)
        self.assertNotIn(public.encode(),self.c.get("/sitemap.xml").data)
        self.login("admin")
        self.post(path,dict(action="publish",confirm="yes"),path)
        self.c=app.test_client()
        page=self.c.get(public)
        self.assertEqual(page.status_code,200)
        self.assertIn(b"Alpha School",page.data)
        self.assertNotIn(b"alphaschool@example.test",page.data)
        self.assertNotIn("noindex",page.headers.get("X-Robots-Tag",""))
        self.assertIn(public.encode(),self.c.get("/sitemap.xml").data)
        self.assertIn(b"Alpha School",self.c.get("/schools").data)
        logo=self.c.get(public+"/logo");self.assertEqual(logo.mimetype,"image/webp")
        self.assertEqual(Image.open(BytesIO(logo.data)).size,(64,64))
        enquiry=dict(adult_name="Test Parent",email="parent@synthetic.test",programme="Primary 4",message="Question about entry.",confirm="yes")
        self.assertEqual(self.c.post(public,data=enquiry).status_code,400)
        self.post(public,dict(enquiry,website_extra="bot"),public)
        self.assertEqual(self.m["Stage24SchoolEnquiry"].query.count(),0)
        self.post(public,enquiry,public);self.post(public,enquiry,public)
        row=self.m["Stage24SchoolEnquiry"].query.one();eid=row.id
        self.assertEqual(row.state,"new")
        self.assertNotIn(b"parent@synthetic.test",self.c.get(public).data)
        self.sign("Beta Coord");self.assertEqual(self.c.get(path).status_code,403)
        self.post(f"/partners/schools/{b}/launch/enquiries/{eid}",dict(state="closed",confirm="yes"),f"/partners/schools/{b}/launch",404)
        self.sign("Alpha Learner");self.assertEqual(self.c.get(path).status_code,403)
        self.sign("Alpha Coord");self.assertIn(b"parent@synthetic.test",self.c.get(path).data)
        self.post(f"{path}/enquiries/{eid}",dict(state="contacted",confirm="yes"),path)
        self.assertEqual(db.session.get(self.m["Stage24SchoolEnquiry"],eid).state,"contacted")
        self.assertIn("noindex",self.c.get(public).headers.get("X-Robots-Tag",""))
        self.post(path,self.profile_fields(about="Edited profile"),path)
        self.c=app.test_client();self.assertEqual(self.c.get(public).status_code,404)
        self.login("admin");self.post(path,dict(action="publish",confirm="yes"),path)
        self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),f"/partners/schools/{a}")
        self.c=app.test_client();self.assertEqual(self.c.get(public).status_code,404)
        self.assertEqual(self.c.get(public+"/logo").status_code,404)
        self.assertNotIn(public.encode(),self.c.get("/sitemap.xml").data)

    def make_agent(self):
        self.login("admin")
        path="/admin/stage24/referrals"
        self.post(path,dict(action="create",label="Synthetic agency",school_reward="20000",learner_reward="5000",confirm="yes"),path)
        return self.m["Stage24ReferralAgent"].query.one().code

    def test_learner_referrals_only_new_and_verified_payment(self):
        code=self.make_agent();self.c=app.test_client()
        values=dict(full_name="New Synthetic Learner",email="referral@example.test",password="TestPassword!123",confirm_password="TestPassword!123",course="primary",academic_class="P4",referral_code=code)
        self.assertIn(code.encode(),self.c.get("/register?ref="+code).data)
        self.post("/register",values,"/register")
        self.post("/register",values,"/register",200)
        lead=self.m["Stage24ReferralLead"].query.one();lid=lead.id;uid=lead.learner_id
        self.assertEqual(lead.state,"pending")
        self.login("admin");path="/admin/stage24/referrals";review=f"{path}/{lid}"
        self.post(review,dict(action="approve",confirm="yes"),path,409)
        user=db.session.get(User,uid);user.approved=True
        fee=self.m["Fee"](learner_id=uid,term="Test",amount=200000,paid=0)
        db.session.add(fee);db.session.flush()
        claim=self.m["PaymentClaim"](fee_id=fee.id,payer_id=uid,method="bank",reference="SYNTH-24",amount=100000,status="Pending")
        db.session.add(claim);db.session.commit();cid=claim.id
        self.post(review,dict(action="approve",confirm="yes"),path,409)
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments")
        self.post(review,dict(action="approve",confirm="yes"),path)
        lead=db.session.get(self.m["Stage24ReferralLead"],lid);self.assertEqual((lead.state,lead.reward),("approved",5000))
        self.post(f"/admin/payments/{cid}/undo",dict(reason="Synthetic correction",confirm="UNDO"),f"/admin/payments/{cid}/undo")
        self.post(review,dict(action="paid",confirm="yes",reference="NOT-PAID"),path,409)
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments")
        self.post(review,dict(action="paid",confirm="yes",reference="MANUAL-SYNTHETIC"),path)
        self.assertEqual(db.session.get(self.m["Stage24ReferralLead"],lid).state,"paid")
        self.post(review,dict(action="paid",confirm="yes",reference="SECOND"),path,400)
        self.assertEqual(self.m["Stage24ReferralLead"].query.count(),1)

    def test_school_referral_and_no_duplicate_commercial_reward(self):
        code=self.make_agent();self.c=app.test_client()
        data=dict(school_name="Referred School",district="Wakiso",contact_name="Synthetic Adult",email="referred@example.test",interest="Subscription",authority="yes",referral_code=code)
        self.post("/school-partnerships",data,"/school-partnerships")
        self.post("/school-partnerships",data,"/school-partnerships")
        lead=self.m["Stage24ReferralLead"].query.one();sid=lead.school_id;lid=lead.id
        other=self.school("Referring School")
        self.login("admin");path="/admin/stage24/referrals";review=f"{path}/{lid}"
        self.post(review,dict(action="approve",confirm="yes"),path,409)
        self.post(f"/admin/partnerships/{sid}/status",dict(status="approved",confirm="yes"),f"/partners/schools/{sid}")
        base=f"/partners/schools/{sid}/commercial"
        self.post(base+"/request",dict(code="starter:50000:75",quantity=1,period="2027-01",confirm="yes"),base)
        order=self.m["CommercialOrder"].query.one();oid=order.id
        self.post(f"{base}/{oid}/review",dict(action="invoice",due="2027-01-20",confirm="yes"),base)
        iid=db.session.get(self.m["CommercialOrder"],oid).invoice_id
        self.post(review,dict(action="approve",confirm="yes"),path,409)
        ip=f"/partners/schools/{sid}/invoices/{iid}"
        self.post(ip+"/payment",dict(amount=50000,reference="SYNTH-24-SCHOOL",confirm="yes"),ip)
        self.post(f"{base}/{oid}/review",dict(action="fulfil",confirm="yes"),base)
        self.post(review,dict(action="approve",confirm="yes"),path)
        self.assertEqual(db.session.get(self.m["Stage24ReferralLead"],lid).reward,20000)
        self.post("/admin/commercial-services/referral",dict(school_id=sid,referrer_id=other,order_id=oid,confirm="yes"),"/admin/commercial-services",409)
        self.assertEqual(self.m["CommercialReferral"].query.count(),0)

    def test_private_support_operations_and_roles(self):
        self.login("learner");path="/support-centre"
        self.assertEqual(self.c.get(path).status_code,200)
        self.post(path,dict(subject="Synthetic lesson issue",category="Lessons",body="Private test message",confirm="yes"),path)
        ticket=self.m["Stage24SupportTicket"].query.one();tid=ticket.id;tp=f"{path}/{tid}"
        self.assertIn(b"Private test message",self.c.get(tp).data)
        self.login("second");self.assertEqual(self.c.get(tp).status_code,404)
        self.post(tp,dict(action="reply",body="Intrusion",confirm="yes"),path,404)
        for private in ("/admin/stage24/monitor","/admin/stage24/growth","/admin/stage24/referrals"):
            self.assertEqual(self.c.get(private).status_code,403)
        self.login("admin")
        self.assertIn(b"Synthetic lesson issue",self.c.get(path).data)
        self.post(tp,dict(action="reply",body="Support response",confirm="yes"),tp)
        self.post(tp,dict(action="close",confirm="yes"),tp)
        self.login("learner");self.assertIn(b"Support response",self.c.get(tp).data)
        self.assertEqual(self.c.get(tp).headers["X-Robots-Tag"],"noindex")
        self.post(tp,dict(action="reply",body="Closed",confirm="yes"),tp,403)
        self.login("admin")
        for private in ("/admin/stage24/monitor","/admin/stage24/growth","/admin/stage24/referrals"):
            page=self.c.get(private)
            self.assertEqual(page.status_code,200);self.assertEqual(page.headers["X-Robots-Tag"],"noindex")
        self.assertIn(b"Connected",self.c.get("/admin/stage24/monitor").data)
        self.assertEqual(User.query.count(),7)

    def test_additive_schema_preserves_records(self):
        sid=self.school()
        uid=self.ids["learner"]
        fee=self.m["Fee"](learner_id=uid,term="Synthetic old record",amount=200000,paid=50000)
        db.session.add(fee);db.session.commit();fid=fee.id
        names=("Stage24SchoolProfile","Stage24SchoolEnquiry","Stage24ReferralAgent","Stage24ReferralLead","Stage24SupportTicket","Stage24SupportMessage")
        for name in reversed(names):
            self.m[name].__table__.drop(db.engine)
        db.create_all()
        self.assertEqual(db.session.get(self.m["Fee"],fid).paid,50000)
        self.assertEqual(db.session.get(self.m["PartnerSchool"],sid).name,"Alpha School")
        self.assertTrue(db.session.get(User,uid).approved)

    def test_old_learner_deletion_removes_private_support_and_unlinks_referral(self):
        uid=self.ids["learner"]
        code=self.make_agent()
        app.extensions["ageb_stage24_attribute"]("learner",uid,code)
        db.session.commit()
        self.login("learner")
        self.post("/support-centre",dict(subject="Synthetic issue",category="Other",body="Private message",confirm="yes"),"/support-centre")
        self.login("admin")
        self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"),"/admin/users")
        self.assertIsNone(db.session.get(User,uid))
        lead=self.m["Stage24ReferralLead"].query.one()
        self.assertEqual((lead.learner_id,lead.state),(None,"rejected"))
        self.assertEqual(self.m["Stage24SupportTicket"].query.count(),0)
        self.assertEqual(self.m["Stage24SupportMessage"].query.count(),0)
