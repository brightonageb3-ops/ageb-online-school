import os
os.environ["DATABASE_URL"]="sqlite://"
os.environ["SECRET_KEY"]="test-only-not-for-deployment-123456789"
os.environ["COOKIE_SECURE"]="0"
os.environ.pop("RENDER",None)
os.environ.pop("AGEB_PRODUCTION",None)
import re, unittest
from datetime import date,timedelta
from io import BytesIO
from app import app,db,User,Classroom
from flask.testing import FlaskClient
class FreshClient(FlaskClient):
    def open(self,*args,**kwargs):
        with app.app_context():
            response=super().open(*args,**kwargs)
        db.session.expire_all()
        return response
app.test_client_class=FreshClient
class SchoolTest(unittest.TestCase):
    def setUp(self):
        app.config.update(TESTING=True)
        self.ctx=app.app_context();self.ctx.push()
        db.drop_all();db.create_all()
        self.c=app.test_client()
        for role,email in [("admin","admin"),("teacher","teacher"),("teacher","other"),("learner","learner"),("learner","second"),("parent","parent"),("parent","otherparent")]:
            u=User(full_name=email.title(),email=email+"@example.com",role=role,approved=True,active=True)
            u.set_password("TestPassword!123");db.session.add(u)
        db.session.commit()
        self.ids={u.email.split("@")[0]:u.id for u in User.query.all()}
    def tearDown(self):
        db.session.remove();db.drop_all();self.ctx.pop()
    def csrf(self,url="/login"):
        r=self.c.get(url);self.assertEqual(r.status_code,200)
        m=re.search(rb'name="csrf_token" value="([^"]+)"',r.data)
        self.assertIsNotNone(m,url)
        return m.group(1).decode()
    def post(self,url,fields,source=None,status=302):
        data=dict(fields,csrf_token=self.csrf(source or "/dashboard"))
        r=self.c.post(url,data=data)
        self.assertEqual(r.status_code,status,(url,r.status_code,r.data[:250]))
        return r
    def login(self,who,password="TestPassword!123"):
        self.c=app.test_client()
        r=self.post("/login",dict(email=who+"@example.com",password=password),"/login")
        self.assertIn(r.location,"/dashboard")
    def test_public_pages(self):
        r=self.c.get("/");self.assertEqual(r.status_code,200)
        for phrase in [b"AGEB ONLINE SCHOOL",b"200,000",b"250,000",b"350,000",b"google-site-verification"]:
            self.assertIn(phrase,r.data)
        for path in ["/health","/sitemap.xml","/robots.txt","/static/images/ageb-logo.webp","/static/images/online-learning.png","/static/images/online-teacher.png","/login","/register"]:
            with self.c.get(path) as response: self.assertEqual(response.status_code,200,path)
        self.assertEqual(self.c.get("/classrooms").status_code,302)
        self.assertEqual(self.c.post("/register",data={}).status_code,400)
    def test_workflow_and_permissions(self):
        learner=self.ids["learner"];second=self.ids["second"];parent=self.ids["parent"]
        self.post("/register",dict(full_name="New Learner",email="new@example.com",password="NewPassword!123",confirm_password="NewPassword!123"),"/register")
        new=User.query.filter_by(email="new@example.com").one();self.assertFalse(new.approved)
        self.login("admin")
        self.post("/admin/users/%d/approve"%new.id,{},"/admin/users")
        self.assertTrue(db.session.get(User,new.id).approved)
        self.post("/admin/parents",dict(parent_id=parent,learner_id=learner),"/admin/parents")
        self.post("/admin/fees",dict(learner_id=learner,term="2027 Term 1",amount=200000,paid=50000),"/admin/fees")
        self.assertEqual(self.c.get("/admin/audit").status_code,200)
        self.login("teacher")
        self.post("/classrooms",dict(name="P4 Maths",level="Primary",subject="Mathematics",description="Class four"),"/classrooms")
        rid=Classroom.query.one().id
        room=f"/classrooms/{rid}"
        self.post(room+"/enrol",dict(learner_id=learner),room)
        self.post(room+"/lesson",dict(title="Numbers",notes="Count to ten",meeting_url="https://example.com/meet",pdf=(BytesIO(b"%PDF-1.4\nexample"),"notes.pdf")),room)
        self.post(room+"/assessment",dict(kind="Examination",title="Term exam",questions="2 + 2?",total=10,due=(date.today()+timedelta(days=3)).isoformat()),room)
        self.post(room+"/attendance",dict(learner_id=learner,day=date.today().isoformat(),status="Present"),room)
        self.assertEqual(self.c.get(room+"/attendance").status_code,200)
        models=app.extensions["ageb_models"]
        aid=models["Assessment"].query.one().id
        lid=models["Lesson"].query.one().id
        self.login("other")
        self.assertEqual(self.c.get(room).status_code,403)
        self.post(room+"/lesson",dict(title="bad",notes="bad"),"/dashboard",403)
        self.login("second")
        self.assertEqual(self.c.get(room).status_code,403)
        self.assertEqual(self.c.get(f"/lessons/{lid}/download").status_code,403)
        self.assertEqual(self.c.get(f"/assessment/{aid}").status_code,403)
        self.login("learner")
        self.assertIn(b"Numbers",self.c.get(room).data)
        response=self.c.get(f"/lessons/{lid}/download")
        self.assertEqual(response.status_code,200);self.assertIn("attachment",response.headers["Content-Disposition"])
        self.post(f"/assessment/{aid}",dict(answer="4"),f"/assessment/{aid}")
        self.post(f"/assessment/{aid}",dict(answer="4"),f"/assessment/{aid}",400)
        self.assertEqual(self.c.get("/admin/users").status_code,403)
        self.assertEqual(self.c.get(f"/reports/{second}").status_code,403)
        sid=models["Submission"].query.one().id
        self.login("teacher")
        self.post(f"/submission/{sid}/mark",dict(mark=11,feedback="Invalid"),f"/assessment/{aid}",400)
        self.post(f"/submission/{sid}/mark",dict(mark=10,feedback="Excellent"),f"/assessment/{aid}")
        self.login("parent")
        report=self.c.get(f"/reports/{learner}")
        self.assertEqual(report.status_code,200)
        for v in (b"10/10",b"Present",b"150,000"): self.assertIn(v,report.data)
        self.assertEqual(self.c.get(f"/reports/{second}").status_code,403)
        self.login("otherparent")
        self.assertEqual(self.c.get(f"/reports/{learner}").status_code,403)
        self.login("admin")
        self.post(f"/admin/users/{learner}/reset",dict(temporary_password="Temporary!12345"),"/admin/users")
        self.login("learner","Temporary!12345")
        self.assertIn("/account/password",self.c.get("/dashboard").location)
        self.post("/account/password",dict(current_password="Temporary!12345",new_password="LearnerNew!123",confirm="LearnerNew!123"),"/account/password")
        self.login("learner","LearnerNew!123")
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.login("admin")
        self.post(f"/admin/users/{learner}/disable",{},"/admin/users")
        self.c=app.test_client()
        r=self.c.post("/login",data={"email":"learner@example.com","password":"LearnerNew!123","csrf_token":self.csrf("/login")})
        self.assertEqual(r.status_code,200);self.assertIn(b"disabled",r.data)
    def test_new_programmes_and_payments(self):
        c=self.c
        self.assertEqual(c.get("/courses").status_code,200)
        page=c.get("/courses").data
        for label in (b"Kiswahili",b"Arabic",b"French",b"Adult education",b"Microsoft Excel",b"150,000"):
            self.assertIn(label,page)
        self.assertIn(b'<option value="french" selected>',c.get("/register?course=french").data)
        self.post("/register",dict(full_name="French Learner",email="french@example.com",password="NewPassword!123",confirm_password="NewPassword!123",course="french",stage="Beginner"),"/register")
        models=app.extensions["ageb_models"]
        req=models["ProgrammeRequest"].query.one()
        self.assertEqual(req.course,"french")
        learner=self.ids["learner"];second=self.ids["second"];parent=self.ids["parent"]
        self.login("admin")
        self.assertEqual(self.c.get("/admin/programmes").status_code,200)
        self.post(f"/admin/programmes/{req.id}",dict(status="Accepted"),"/admin/programmes")
        self.assertEqual(db.session.get(models["ProgrammeRequest"],req.id).status,"Accepted")
        self.post("/admin/parents",dict(parent_id=parent,learner_id=learner),"/admin/parents")
        self.post("/admin/fees",dict(learner_id=learner,term="2027 January - French",amount=150000,paid=0),"/admin/fees")
        self.post("/admin/fees",dict(learner_id=second,term="2027 January - Excel",amount=150000,paid=0),"/admin/fees")
        bill=models["Fee"].query.filter_by(learner_id=learner).one()
        other=models["Fee"].query.filter_by(learner_id=second).one()
        self.login("learner")
        self.assertIn(b"No receiving details",self.c.get("/tuition/payments").data)
        self.post("/tuition/payments",dict(fee_id=bill.id,method="mtn",reference="TESTREF1",amount=50000),"/dashboard",400)
        self.login("admin")
        self.post("/admin/payment-methods",dict(code="mtn",instructions="TEST ONLY receiving account",enabled="yes"),"/admin/payment-methods")
        self.login("parent")
        self.assertIn(b"TEST ONLY",self.c.get("/tuition/payments?method=manual").data)
        self.post("/tuition/payments",dict(fee_id=other.id,method="mtn",reference="TESTREF1",amount=50000),"/tuition/payments",403)
        self.post("/tuition/payments",dict(fee_id=bill.id,method="mtn",reference="TESTREF1",amount=50000),"/tuition/payments")
        claim=models["PaymentClaim"].query.one();cid=claim.id
        self.assertEqual(db.session.get(models["Fee"],bill.id).paid,0)
        self.assertIn(b"0.0% paid",self.c.get("/dashboard").data)
        self.assertEqual(self.c.get(f"/tuition/receipt/{cid}").status_code,404)
        self.post("/tuition/payments",dict(fee_id=bill.id,method="mtn",reference="testref1",amount=50000),"/tuition/payments",400)
        self.login("admin")
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="no"),"/admin/payments",400)
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments")
        self.assertEqual(db.session.get(models["Fee"],bill.id).paid,50000)
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments",400)
        self.assertEqual(db.session.get(models["Fee"],bill.id).paid,50000)
        self.post("/admin/fees",dict(learner_id=learner,term="2027 January - French",amount=150000,paid=100000),"/admin/fees",400)
        self.login("learner")
        self.assertIn(b"100,000",self.c.get("/tuition/payments").data)
        self.assertIn(b"33.3% paid",self.c.get("/dashboard").data)
        self.assertIn(b"33.3%",self.c.get("/tuition/payments").data)
        self.assertIn(b"50,000",self.c.get(f"/tuition/receipt/{cid}").data)
        self.login("otherparent")
        self.assertEqual(self.c.get(f"/tuition/receipt/{cid}").status_code,403)
        self.login("teacher")
        self.post("/classrooms",dict(name="French beginner adults",level="Languages",subject="French",description="Online course"),"/classrooms")
        self.assertEqual(Classroom.query.filter_by(level="Languages").count(),1)

    def test_online_checkout_with_mock_provider(self):
        from unittest.mock import patch
        from app import app
        models=app.extensions["ageb_models"];learner=self.ids["learner"]
        self.login("admin")
        self.post("/admin/fees",dict(learner_id=learner,term="January 2027 - Arabic",amount=150000,paid=0),"/admin/fees")
        fee=models["Fee"].query.one()
        self.login("learner")
        self.post("/tuition/checkout",dict(fee_id=fee.id,amount=150000),"/dashboard",400)
        env=dict(PESAPAL_MODE="sandbox",AGEB_SANDBOX_DATABASE="1",PESAPAL_CONSUMER_KEY="dummy",PESAPAL_CONSUMER_SECRET="dummy",PESAPAL_IPN_ID="dummy")
        def order(ref,amount,email):
            self.assertEqual(amount,150000)
            return dict(merchant_reference=ref,order_tracking_id="TESTTRACKING",redirect_url="https://cybqa.pesapal.com/test")
        with patch.dict(os.environ,env),patch("gateway.create_order",side_effect=order):
            response=self.post("/tuition/checkout",dict(fee_id=fee.id,amount=150000),"/tuition/payments")
            self.assertEqual(response.location,"https://cybqa.pesapal.com/test")
            p=models["OnlinePayment"].query.one();pid=p.id;ref=p.reference
            self.assertEqual(db.session.get(models["Fee"],fee.id).paid,0)
            self.assertEqual(self.c.get(f"/tuition/online-receipt/{pid}").status_code,404)
            data=dict(OrderMerchantReference=ref,OrderTrackingId="TESTTRACKING",OrderNotificationType="IPNCHANGE")
            status=dict(status_code=1,payment_status_description="Completed",merchant_reference=ref,currency="UGX",amount=150000,confirmation_code="TESTCONFIRMATION")
            with patch("gateway.provider_status",return_value=dict(status,amount=100)):
                self.assertEqual(self.c.post("/payments/pesapal/ipn",json=data).status_code,500)
            self.assertEqual(db.session.get(models["Fee"],fee.id).paid,0)
            with patch("gateway.provider_status",return_value=status):
                self.assertEqual(self.c.post("/payments/pesapal/ipn",json=data).status_code,200)
                self.assertEqual(self.c.post("/payments/pesapal/ipn",json=data).status_code,200)
            self.assertEqual(db.session.get(models["Fee"],fee.id).paid,150000)
            self.assertIn(b"100.0% paid",self.c.get("/dashboard").data)
            receipt=self.c.get(f"/tuition/online-receipt/{pid}")
            self.assertEqual(receipt.status_code,200)
            self.assertIn(b"TEST RECEIPT",receipt.data)
            self.assertIn(b"AGEB-ONLINE-",receipt.data)
            self.login("otherparent")
            self.assertEqual(self.c.get(f"/tuition/online-receipt/{pid}").status_code,403)
            with patch("gateway.provider_status",return_value=dict(status,status_code=3,payment_status_description="Reversed")):
                self.assertEqual(self.c.post("/payments/pesapal/ipn",json=data).status_code,200)
            self.assertEqual(db.session.get(models["Fee"],fee.id).paid,0)
            self.login("learner")
            self.assertIn(b"0.0% paid",self.c.get("/dashboard").data)
            self.assertEqual(self.c.get(f"/tuition/online-receipt/{pid}").status_code,404)

    def test_payment_choices_and_learner_totals(self):
        from tuition_progress import payment_percent
        self.assertIsNone(payment_percent(0,0))
        self.assertEqual(payment_percent(150000,149999),99.9)
        self.assertEqual(payment_percent(150000,75000),50.0)
        self.assertEqual(payment_percent(150000,150000),100.0)
        learner=self.ids["learner"];second=self.ids["second"];parent=self.ids["parent"]
        self.login("admin")
        self.post("/admin/parents",dict(parent_id=parent,learner_id=learner),"/admin/parents")
        self.post("/admin/parents",dict(parent_id=parent,learner_id=second),"/admin/parents")
        self.post("/admin/fees",dict(learner_id=learner,term="January - French",amount=150000,paid=75000),"/admin/fees")
        self.post("/admin/fees",dict(learner_id=learner,term="February - French",amount=150000,paid=0),"/admin/fees")
        self.post("/admin/fees",dict(learner_id=second,term="January - Excel",amount=150000,paid=150000),"/admin/fees")
        self.assertIn(b"25.0% paid",self.c.get("/admin/fees").data)
        self.login("parent")
        dashboard=self.c.get("/dashboard").data
        self.assertIn(b"25.0% paid",dashboard)
        self.assertIn(b"100.0% paid",dashboard)
        self.assertIn(b"50.0%",self.c.get("/tuition/payments").data)
        p=self.c.get("/tuition/payments").data
        self.assertIn(b"Choose manual payment",p)
        self.assertIn(b"Choose automatic payment",p)
        self.assertIn(b"Online checkout is not active yet",self.c.get("/tuition/payments?method=automatic").data)
        self.assertIn(b"No receiving details",self.c.get("/tuition/payments?method=manual").data)
        self.login("learner")
        self.assertIn(b"25.0% paid",self.c.get("/dashboard").data)
        self.assertNotIn(b"January - Excel",self.c.get("/tuition/payments").data)
        self.login("otherparent")
        self.assertNotIn(b"January - French",self.c.get("/tuition/payments").data)
        self.assertIn(b"No linked learners",self.c.get("/dashboard").data)

if __name__=="__main__": unittest.main()
