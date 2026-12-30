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
        for phrase in [b"AGEB ONLINE SCHOOLS",b"200,000",b"250,000",b"350,000",b"google-site-verification"]:
            self.assertIn(phrase,r.data)
        for path in ["/health","/sitemap.xml","/robots.txt","/static/images/ageb-logo.webp","/static/images/online-learning.png","/static/images/online-teacher.png","/login","/register"]:
            with self.c.get(path) as response: self.assertEqual(response.status_code,200,path)
        self.assertEqual(self.c.get("/classrooms").status_code,302)
        self.assertEqual(self.c.post("/register",data={}).status_code,400)
    def test_workflow_and_permissions(self):
        learner=self.ids["learner"];second=self.ids["second"];parent=self.ids["parent"]
        self.post("/register",dict(full_name="New Learner",email="new@example.com",password="NewPassword!123",confirm_password="NewPassword!123",course="primary",academic_class="P4"),"/register")
        new=User.query.filter_by(email="new@example.com").one();self.assertFalse(new.approved)
        self.login("admin")
        self.post("/admin/users/%d/approve"%new.id,{},"/admin/users")
        self.assertTrue(db.session.get(User,new.id).approved)
        self.post("/admin/parents",dict(parent_id=parent,learner_id=learner),"/admin/parents")
        self.post("/admin/fees",dict(learner_id=learner,term="2027 Term 1",amount=200000,paid=50000),"/admin/fees")
        self.assertEqual(self.c.get("/admin/audit").status_code,200)
        self.login("teacher")
        self.post("/classrooms",dict(name="P4 Maths",level="Primary",academic_class="P4",subject="Mathematics",description="Class four"),"/classrooms")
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


    def test_edit_learner_and_individual_bill(self):
        uid=self.ids["learner"]
        edit=f"/admin/learners/{uid}/edit"
        self.login("learner")
        self.assertEqual(self.c.get(edit).status_code,403)
        self.post(edit,dict(full_name="Changed",email="other@example.com"),"/dashboard",403)
        self.login("admin")
        self.assertIn(b"Edit details / tuition",self.c.get("/admin/users").data)
        self.assertEqual(self.c.get(f"/admin/learners/{self.ids['admin']}/edit").status_code,404)
        self.post(edit,dict(full_name="Corrected Learner",email="second@example.com"),edit,400)
        self.post(edit,dict(full_name="Corrected Learner",email="invalid@"),edit,400)
        self.post(edit,dict(full_name="Corrected Learner",email="Corrected@Example.com"),edit)
        self.assertEqual(db.session.get(User,uid).email,"corrected@example.com")
        self.assertEqual(db.session.get(User,uid).full_name,"Corrected Learner")
        self.post("/admin/fees",dict(learner_id=uid,term="January",amount=150000,paid=75000),"/admin/fees")
        models=app.extensions["ageb_models"];fid=models["Fee"].query.one().id
        path=f"/admin/fees/{fid}/edit"
        self.assertIn(b"Edit bill",self.c.get(edit).data)
        self.post(path,dict(amount=50000,paid=75000,reason="Invalid amount"),path,400)
        self.post(path,dict(amount=200000,paid=100000,reason=""),path,400)
        self.post(path,dict(amount=200000,paid=100000,reason="Verified ledger correction"),path)
        self.assertEqual(db.session.get(models["Fee"],fid).paid,100000)
        self.login("corrected")
        self.assertIn(b"50.0% paid",self.c.get("/dashboard").data)
        self.assertEqual(self.c.get(path).status_code,403)
        self.assertNotIn(b"Edit bill",self.c.get("/tuition/payments").data)

    def test_manual_confirmation_undo_exactly_once(self):
        uid=self.ids["learner"]
        self.login("admin")
        self.post("/admin/fees",dict(learner_id=uid,term="January",amount=150000,paid=0),"/admin/fees")
        self.post("/admin/payment-methods",dict(code="bank",instructions="TEST ONLY",enabled="yes"),"/admin/payment-methods")
        models=app.extensions["ageb_models"];fid=models["Fee"].query.one().id
        self.login("learner")
        self.post("/tuition/payments",dict(fee_id=fid,method="bank",reference="TEST-UNDO",amount=75000),"/tuition/payments")
        cid=models["PaymentClaim"].query.one().id
        undo=f"/admin/payments/{cid}/undo"
        self.assertEqual(self.c.get(undo).status_code,403)
        self.login("admin")
        edit=f"/admin/fees/{fid}/edit"
        self.post(edit,dict(amount=200000,reason="Pending payment"),edit,400)
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments")
        self.assertEqual(db.session.get(models["Fee"],fid).paid,75000)
        self.assertIn(b"Undo confirmation",self.c.get("/admin/payments").data)
        self.assertEqual(self.c.get(f"/tuition/receipt/{cid}").status_code,200)
        self.post(edit,dict(amount=150000,paid=0,reason="Not allowed"),edit,400)
        self.post(undo,dict(reason="Confirmed accidentally",confirm="wrong"),undo,400)
        self.assertEqual(self.c.post(undo,data=dict(reason="Confirmed accidentally",confirm="UNDO")).status_code,400)
        self.post(undo,dict(reason="Confirmed accidentally",confirm="UNDO"),undo)
        self.assertEqual(db.session.get(models["PaymentClaim"],cid).status,"Pending")
        self.assertEqual(db.session.get(models["Fee"],fid).paid,0)
        self.assertEqual(self.c.get(f"/tuition/receipt/{cid}").status_code,404)
        self.post(undo,dict(reason="Duplicate reversal",confirm="UNDO"),"/dashboard",400)
        self.assertEqual(db.session.get(models["Fee"],fid).paid,0)
        self.assertTrue(models["Audit"].query.filter(models["Audit"].action.contains("Confirmed accidentally")).first())
        self.login("learner")
        self.assertIn(b"0.0% paid",self.c.get("/dashboard").data)
        self.login("admin")
        self.post(f"/admin/payments/{cid}",dict(decision="Verified",externally_verified="yes"),"/admin/payments")
        self.assertEqual(db.session.get(models["Fee"],fid).paid,75000)
        self.post(edit,dict(amount=200000,reason="Updated tuition"),edit)
        self.assertEqual(db.session.get(models["Fee"],fid).paid,75000)
        self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"),"/admin/users",400)
        self.assertIsNotNone(db.session.get(User,uid))

    def test_delete_learner_and_dependent_records(self):
        from sqlalchemy import text
        db.session.commit()
        db.session.execute(text("PRAGMA foreign_keys=ON"))
        uid=self.ids["learner"]; pid=self.ids["parent"]; other=self.ids["second"]
        models=app.extensions["ageb_models"]
        room=Classroom(name="Test",level="Primary",subject="Maths",created_by_id=self.ids["teacher"])
        db.session.add(room);db.session.flush()
        assessment=models["Assessment"](room_id=room.id,kind="Examination",title="Test",questions="Question",total=10,due=date.today())
        db.session.add(assessment);db.session.flush()
        db.session.add_all([models["Enrollment"](learner_id=uid,room_id=room.id),
                            models["Attendance"](learner_id=uid,room_id=room.id,day=date.today(),status="Present"),
                            models["Submission"](learner_id=uid,assessment_id=assessment.id,answer="Answer"),
                            models["ParentLink"](learner_id=uid,parent_id=pid),
                            models["Fee"](learner_id=uid,term="Unpaid",amount=150000,paid=0),
                            models["ProgrammeRequest"](learner_id=uid,course="french"),
                            models["ResetRequired"](user_id=uid),
                            models["Audit"](actor_id=uid,action="Changed account password"),
                            models["Fee"](learner_id=other,term="Other",amount=150000,paid=0)])
        db.session.commit()
        path=f"/admin/learners/{uid}/delete"
        self.login("teacher")
        self.assertEqual(self.c.get(path).status_code,403)
        self.post(path,dict(confirm="DELETE"),"/dashboard",403)
        self.login("admin")
        self.post(path,dict(confirm="DELETE"),"/admin/users",400)
        self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
        self.assertIn(b"Permanently delete learner",self.c.get(path).data)
        self.post(path,dict(confirm="wrong"),path,400)
        self.post(path,dict(confirm="DELETE"),path)
        self.assertIsNone(db.session.get(User,uid))
        for model,key in (("Enrollment","learner_id"),("Attendance","learner_id"),("Submission","learner_id"),("ParentLink","learner_id"),("Fee","learner_id"),("ProgrammeRequest","learner_id"),("ResetRequired","user_id"),("Audit","actor_id")):
            self.assertFalse(models[model].query.filter_by(**{key:uid}).first(),model)
        self.assertIsNotNone(db.session.get(User,pid))
        self.assertIsNotNone(db.session.get(User,other))
        self.assertEqual(models["Fee"].query.filter_by(learner_id=other).count(),1)
        self.assertEqual(Classroom.query.count(),1)
        self.assertTrue(models["Audit"].query.filter(models["Audit"].action.contains("Permanently deleted")).first())

    def test_deletion_protects_financial_records_and_stale_sessions(self):
        models=app.extensions["ageb_models"];uid=self.ids["learner"]
        self.login("admin")
        self.post("/admin/fees",dict(learner_id=uid,term="January",amount=150000,paid=50000),"/admin/fees")
        self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"),"/admin/users",400)
        self.assertEqual(models["Fee"].query.one().paid,50000)
        # Even a reused local SQLite id cannot revive a deleted account's old session.
        temp=User(full_name="Temporary",email="temp@example.com",role="learner",active=True,approved=True)
        temp.set_password("TestPassword!123");db.session.add(temp);db.session.commit();tid=temp.id
        self.login("temp");old_client=self.c
        self.login("admin")
        self.post(f"/admin/users/{tid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{tid}/delete",dict(confirm="DELETE"),"/admin/users")
        replacement=User(id=tid,full_name="Replacement",email="replacement@example.com",role="learner",active=True,approved=True)
        replacement.set_password("OtherPassword!123");db.session.add(replacement);db.session.commit()
        self.assertEqual(old_client.get("/dashboard").status_code,302)


    def test_live_class_access_and_lifecycle(self):
        from live_classrooms import utc_now
        models=app.extensions["ageb_models"]
        learner=self.ids["learner"]
        self.login("teacher")
        self.post("/classrooms",dict(name="Live class",level="Primary",academic_class="P4",subject="Mathematics"),"/classrooms")
        rid=Classroom.query.one().id
        room=f"/classrooms/{rid}"
        self.post(room+"/enrol",dict(learner_id=learner),room)
        self.assertFalse(self.c.get(room+"/live/status").json["open"])
        self.assertIn(b"Live classroom",self.c.get(room).data)
        payload=dict(topic="Fractions",meeting_url="https://meet.google.com/abc-defg-hij?authuser=1",duration="60",host_ready="yes")
        for unsafe in ["http://meet.google.com/abc-defg-hij","https://meet.google.com.evil.test/abc-defg-hij","https://meet.google.com@evil.test/abc-defg-hij","https://meet.google.com/lookup/foo","https://meet.google.com:443/abc-defg-hij"]:
            self.post(room+"/live/start",dict(payload,meeting_url=unsafe),room,400)
        self.assertEqual(self.c.post(room+"/live/start",data=payload).status_code,400)
        self.login("other")
        self.post(room+"/live/start",payload,"/dashboard",403)
        self.login("learner")
        self.post(room+"/live/start",payload,room,403)
        self.assertNotIn("meet.google.com",self.c.get(room+"/live/join").location)
        self.login("teacher")
        self.post(room+"/live/start",payload,room)
        self.post(room+"/live/start",payload,room,400)
        self.assertIn(b"Open Google Meet",self.c.get(room).data)
        self.assertIn(b'href="https://meet.google.com/abc-defg-hij"',self.c.get(room+"/live/join").data)
        self.login("learner")
        state=self.c.get(room+"/live/status")
        self.assertTrue(state.json["open"])
        self.assertEqual(state.json["topic"],"Fractions")
        self.assertNotIn(b"meet.google.com",state.data)
        self.assertIn("no-store",state.headers["Cache-Control"])
        self.assertIn(b"Join live class",self.c.get(room).data)
        self.assertNotIn(b"abc-defg-hij",self.c.get(room).data)
        self.assertIn(b'href="https://meet.google.com/abc-defg-hij"',self.c.get(room+"/live/join").data)
        self.assertIn(b'referrerpolicy="no-referrer"',self.c.get(room+"/live/join").data)
        self.post(room+"/live/end",{},room,403)
        for who in ["second","parent","other"]:
            self.login(who)
            self.assertEqual(self.c.get(room+"/live/status").status_code,403)
            self.assertEqual(self.c.get(room+"/live/join").status_code,403)
        self.login("admin")
        self.post(room+"/live/end",{},room)
        self.login("learner")
        self.assertFalse(self.c.get(room+"/live/status").json["open"])
        self.login("teacher")
        self.post(room+"/live/start",payload,room)
        models["LiveClass"].query.one().expires=utc_now()-timedelta(minutes=1)
        db.session.commit()
        self.assertFalse(self.c.get(room+"/live/status").json["open"])
        self.post(room+"/live/start",payload,room)
        self.login("admin")
        self.post(room+"/assign-teacher",dict(teacher_id=self.ids["other"]),room)
        self.assertFalse(self.c.get(room+"/live/status").json["open"])
        self.login("other")
        self.post(room+"/live/start",payload,room)
        self.login("admin")
        self.post(f"/admin/users/{self.ids['other']}/disable",{},"/admin/users")
        self.login("learner")
        self.assertFalse(self.c.get(room+"/live/status").json["open"])
        self.assertNotIn("meet.google.com",self.c.get(room+"/live/join").location)
        self.assertEqual(self.c.get("/classrooms").status_code,200)

    def test_private_pdf_materials(self):
        models=app.extensions["ageb_models"]
        self.login("teacher")
        self.post("/classrooms",dict(name="Private PDF",level="Primary",academic_class="P4",subject="English"),"/classrooms")
        rid=Classroom.query.one().id
        room=f"/classrooms/{rid}"
        self.post(room+"/enrol",dict(learner_id=self.ids["learner"]),room)
        self.post(room+"/lesson",dict(title="Empty"),room,400)
        self.post(room+"/lesson",dict(title="Bad",pdf=(BytesIO(b"not pdf"),"notes.pdf")),room,400)
        raw=b"%PDF-1.4\nExample material"
        self.post(room+"/lesson",dict(title="PDF notes",pdf=(BytesIO(raw),"notes.pdf")),room)
        lid=models["Lesson"].query.one().id
        self.login("admin")
        self.post(room+"/assessment",dict(kind="Examination",title="PDF examination",total=50,due=(date.today()+timedelta(days=1)).isoformat(),pdf=(BytesIO(raw),"paper.pdf")),room)
        aid=models["Assessment"].query.one().id
        lesson_url=f"/lessons/{lid}/download"
        exam_url=f"/assessment/{aid}/download"
        for who in ["admin","teacher","learner"]:
            self.login(who)
            self.assertIn(b"PDF notes",self.c.get(room).data)
            self.assertIn(b"Download PDF paper",self.c.get(f"/assessment/{aid}").data)
            for url in (lesson_url,exam_url):
                response=self.c.get(url)
                self.assertEqual(response.status_code,200)
                self.assertEqual(response.data,raw)
                self.assertIn("attachment",response.headers["Content-Disposition"])
                self.assertIn("no-store",response.headers["Cache-Control"])
        for who in ["other","second","parent"]:
            self.login(who)
            for url in (room,lesson_url,exam_url,f"/assessment/{aid}"):
                self.assertEqual(self.c.get(url).status_code,403)
        self.c=app.test_client()
        for url in (lesson_url,exam_url):
            self.assertEqual(self.c.get(url).status_code,302)
        self.login("learner")
        self.post(room+"/lesson",dict(title="Forbidden",notes="No"),room,403)
        learner=db.session.get(User,self.ids["learner"])
        learner.approved=False;db.session.commit()
        for url in (room,lesson_url,exam_url):
            self.assertEqual(self.c.get(url).status_code,302)


    def test_timetable_roles_repeat_conflicts_and_cancel(self):
        from academic_planning import local_today
        models=app.extensions["ageb_models"]
        self.login("teacher")
        self.post("/classrooms",dict(name="Maths group",level="Primary",academic_class="P4",subject="Maths"),"/classrooms")
        app.extensions["ageb_class_routing"]["confirmed"](self.ids["learner"],"P4");db.session.commit()
        rid=Classroom.query.one().id
        room=f"/classrooms/{rid}"
        self.post(room+"/enrol",dict(learner_id=self.ids["learner"]),room)
        today=local_today()
        form=dict(room_id=rid,title="Fractions workshop",day=today.isoformat(),start_time="09:00",end_time="10:00",weeks="3")
        self.post("/timetable/create",form,"/timetable")
        self.assertEqual(models["ScheduleEntry"].query.count(),3)
        first=models["ScheduleEntry"].query.order_by(models["ScheduleEntry"].day).first()
        sid=first.id
        page=self.c.get("/timetable?week="+today.isoformat())
        self.assertIn(b"Fractions workshop",page.data)
        self.assertIn(b"09:00",page.data)
        self.post("/timetable/create",dict(form,start_time="09:30"),"/timetable",400)
        self.post("/timetable/create",dict(form,start_time="12:00",end_time="11:00"),"/timetable",400)
        self.post("/timetable/create",dict(form,day=(today-timedelta(days=1)).isoformat()),"/timetable",400)
        self.post(f"/timetable/{sid}/edit",dict(title="Updated fractions",day=today.isoformat(),start_time="11:00",end_time="12:00"),"/timetable")
        self.assertEqual(db.session.get(models["ScheduleEntry"],sid).title,"Updated fractions")
        self.login("other")
        self.post("/timetable/create",form,"/dashboard",403)
        self.assertEqual(self.c.get(f"/timetable?room={rid}").status_code,403)
        self.login("second")
        self.assertNotIn(b"Updated fractions",self.c.get("/timetable").data)
        self.login("learner")
        self.assertIn(b"Updated fractions",self.c.get("/timetable").data)
        self.post("/timetable/create",form,"/timetable",403)
        self.login("admin")
        self.post("/admin/parents",dict(parent_id=self.ids["parent"],learner_id=self.ids["learner"]),"/admin/parents")
        self.post(f"/timetable/{sid}/cancel",{},"/timetable")
        self.login("parent")
        page=self.c.get("/timetable")
        self.assertIn(b"Updated fractions",page.data)
        self.assertIn(b"Cancelled",page.data)
        self.login("otherparent")
        self.assertNotIn(b"Updated fractions",self.c.get("/timetable").data)

    def test_live_checkin_and_teacher_verified_attendance(self):
        models=app.extensions["ageb_models"]
        self.login("teacher")
        self.post("/classrooms",dict(name="Live attendance",level="Primary",academic_class="P4",subject="English"),"/classrooms")
        rid=Classroom.query.one().id
        room=f"/classrooms/{rid}"
        self.post(room+"/enrol",dict(learner_id=self.ids["learner"]),room)
        self.post(room+"/enrol",dict(learner_id=self.ids["second"]),room)
        self.post(room+"/live/start",dict(topic="Reading",meeting_url="https://meet.google.com/abc-defg-hij",duration="60",host_ready="yes"),room)
        record=models["LiveLessonRecord"].query.one()
        lid=record.id
        uid=self.ids["learner"]
        other=self.ids["second"]
        self.assertEqual(models["LiveAttendance"].query.count(),2)
        path=room+f"/live/attendance/{lid}"
        self.login("learner")
        self.assertEqual(self.c.get(path).status_code,403)
        self.assertEqual(self.c.get(room+"/live/join").status_code,200)
        row=db.session.get(models["LiveAttendance"],(lid,uid))
        self.assertIsNone(row.checked_in_at)
        response=self.post(room+"/live/join",{},room,303)
        self.assertEqual(response.location,room+"/live/join")
        self.assertIn(b'href="https://meet.google.com/abc-defg-hij"',self.c.get(response.location).data)
        row=db.session.get(models["LiveAttendance"],(lid,uid))
        initial=row.checked_in_at
        self.assertIsNotNone(initial)
        self.assertEqual(row.status,"Pending")
        self.post(room+"/live/join",{},room,303)
        self.assertEqual(db.session.get(models["LiveAttendance"],(lid,uid)).checked_in_at,initial)
        self.login("other")
        self.assertEqual(self.c.get(path).status_code,403)
        self.login("teacher")
        self.assertIn(b"First AGEB check-in",self.c.get(path).data)
        self.post(path,{f"status_{uid}":"Present"},path,400)
        self.post(path,{f"status_{uid}":"Present",f"status_{other}":"Invalid"},path,400)
        self.post(path,{f"status_{uid}":"Present",f"status_{other}":"Absent"},path)
        self.post(room+"/live/end",{},room)
        self.assertIsNotNone(db.session.get(models["LiveLessonRecord"],lid).closed_at)
        self.assertEqual(db.session.get(models["LiveAttendance"],(lid,uid)).status,"Present")
        self.assertEqual(db.session.get(models["LiveAttendance"],(lid,other)).status,"Absent")
        self.assertIn(b"Reading",self.c.get(room+"/live/attendance").data)
        self.assertTrue(models["Audit"].query.filter(models["Audit"].action.contains("Pending -> Present")).first())
        # Permanent deletion of a nonfinancial learner removes the new dependent records.
        self.login("admin")
        self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"),"/admin/users")
        self.assertIsNone(db.session.get(models["LiveAttendance"],(lid,uid)))
        self.assertIsNotNone(db.session.get(models["LiveLessonRecord"],lid))

    def test_report_card_weighted_marks_and_permission_scope(self):
        from academic_planning import local_today
        from live_classrooms import utc_now
        models=app.extensions["ageb_models"]
        uid=self.ids["learner"]
        today=local_today()
        a=Classroom(name="Mathematics group",level="Primary",subject="Mathematics",created_by_id=self.ids["teacher"])
        b=Classroom(name="Private French group",level="Languages",subject="French",created_by_id=self.ids["other"])
        db.session.add_all([a,b]);db.session.flush()
        db.session.add_all([models["Enrollment"](room_id=a.id,learner_id=uid),models["Enrollment"](room_id=b.id,learner_id=uid)])
        for room,title,total,mark,day in ((a,"Quiz A",20,18,today),(a,"Quiz B",40,20,today),(a,"Unmarked",25,None,today),(b,"French exam",100,90,today),(a,"Earlier",30,30,today-timedelta(days=40))):
            task=models["Assessment"](room_id=room.id,title=title,kind="Assignment",questions="Demo",total=total,due=day)
            db.session.add(task);db.session.flush()
            db.session.add(models["Submission"](assessment_id=task.id,learner_id=uid,answer="Demo",mark=mark))
        db.session.add(models["Attendance"](room_id=a.id,learner_id=uid,day=today,status="Present"))
        lesson=models["LiveLessonRecord"](room_id=a.id,host_id=self.ids["teacher"],topic="Demo live",opened_at=utc_now(),expires=utc_now()+timedelta(minutes=2))
        db.session.add(lesson);db.session.flush()
        db.session.add(models["LiveAttendance"](lesson_id=lesson.id,learner_id=uid,status="Present"))
        db.session.add(models["ParentLink"](parent_id=self.ids["parent"],learner_id=uid))
        db.session.commit()
        url=f"/reports/{uid}/card?start={today.isoformat()}&end={today.isoformat()}"
        self.login("learner")
        r=self.c.get(url)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"80.0%",r.data)
        self.assertIn(b"38/60",r.data)
        self.assertIn(b"63.3%",r.data)
        self.assertIn(b"90/100",r.data)
        self.assertNotIn(b"68/90",r.data)
        self.assertNotIn(b"Tuition records",r.data)
        self.assertIn(b"Live lessons",r.data)
        self.assertIn(b"no-store",r.headers["Cache-Control"].encode())
        self.login("teacher")
        r=self.c.get(url)
        self.assertIn(b"63.3%",r.data);self.assertNotIn(b"Private French group",r.data)
        self.login("parent")
        self.assertEqual(self.c.get(url).status_code,200)
        self.login("otherparent")
        self.assertEqual(self.c.get(url).status_code,403)
        self.login("second")
        self.assertEqual(self.c.get(url).status_code,403)
        self.login("admin")
        self.assertEqual(self.c.get(url).status_code,200)
        self.assertEqual(self.c.get(f"/reports/{uid}/card?start=bad&end={today}").status_code,400)

if __name__=="__main__": unittest.main()

