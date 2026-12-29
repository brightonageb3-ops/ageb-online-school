import re
from datetime import date,timedelta
from unittest.mock import patch
import unittest
import test_school as base
from app import app,db,User,Classroom

TOKEN="t"*43
ENV=dict(AGEB_REMINDER_TOKEN=TOKEN,BREVO_API_KEY="fake",BREVO_SENDER_EMAIL="test@example.com")

class EmailAutomationTests(unittest.TestCase):
    setUp=base.SchoolTest.setUp
    tearDown=base.SchoolTest.tearDown
    csrf=base.SchoolTest.csrf
    post=base.SchoolTest.post
    login=base.SchoolTest.login
    @property
    def m(self):
        return app.extensions["ageb_models"]
    def enable(self):
        self.login("admin")
        self.post("/admin/school-email",dict(enabled="yes"),"/admin/school-email")
    def run_job(self,check=False):
        headers={"X-AGEB-Reminder-Token":TOKEN}
        if check: headers["X-AGEB-Reminder-Check"]="1"
        r=app.test_client().post("/jobs/lesson-reminders",headers=headers)
        self.assertEqual(r.status_code,200,r.data)
        return r.json
    def verify_account(self, who, sender):
        self.login(who)
        previous=sender.call_count
        self.post("/account/email",dict(action="request_verify",password="TestPassword!123"),"/account/email")
        self.assertEqual(sender.call_count,previous)
        self.assertEqual(self.run_job()["school_email"]["accepted"],1)
        self.assertEqual(sender.call_count,previous+1)
        self.assertEqual(sender.call_args.args[0],who+"@example.com")
        token=re.search(r"\n\n([A-Za-z0-9_-]{43})\n\n",sender.call_args.args[2]).group(1)
        row=db.session.get(self.m["SchoolEmailCode"],(self.ids[who],"verify"))
        self.assertNotEqual(row.digest,token)
        self.post("/account/email",dict(action="verify",code=token),"/account/email")
        self.assertTrue(db.session.get(self.m["SchoolEmailPreference"],self.ids[who]).verified)
    def test_opt_in_and_admission(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email") as sender:
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            self.enable()
            c=app.test_client()
            self.assertEqual(c.post("/jobs/lesson-reminders").status_code,403)
            self.c=c
            self.post("/register",dict(full_name="New Learner",email="new@example.com",password="NewPassword!123",confirm_password="NewPassword!123",course="primary",academic_class="P4",admission_email="yes"),"/register")
            new=User.query.filter_by(email="new@example.com").one()
            self.assertFalse(new.approved)
            self.assertEqual(self.run_job(True)["attempted"],0)
            sender.assert_not_called()
            self.assertEqual(self.run_job()["school_email"]["accepted"],1)
            self.assertEqual(sender.call_args.args[0],"new@example.com")
            self.assertIn("registration",sender.call_args.args[1])
            self.login("admin")
            self.post(f"/admin/users/{new.id}/approve",{},"/admin/users")
            self.post(f"/admin/users/{new.id}/approve",{},"/admin/users")
            self.assertEqual(self.run_job()["school_email"]["accepted"],1)
            self.assertIn("approved",sender.call_args.args[1])
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            self.assertEqual(sender.call_count,2)
            self.login("learner")
            self.assertEqual(self.c.get("/admin/school-email").status_code,403)
    def test_verified_password_recovery_and_one_use(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email") as sender:
            self.enable()
            self.c=app.test_client()
            self.post("/forgot-password",dict(email="learner@example.com"),"/forgot-password")
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            self.verify_account("learner",sender)
            self.c=app.test_client()
            self.post("/forgot-password",dict(email="learner@example.com"),"/forgot-password")
            self.assertEqual(self.run_job()["school_email"]["accepted"],1)
            code=re.search(r"\n\n([A-Za-z0-9_-]{43})\n\n",sender.call_args.args[2]).group(1)
            self.assertNotIn(code,self.c.get("/reset-password").data.decode())
            self.post("/reset-password",dict(email="second@example.com",code=code,password="ChangedPwd!456",confirm="ChangedPwd!456"),"/reset-password",200)
            user=db.session.get(User,self.ids["learner"])
            self.assertTrue(user.check_password("TestPassword!123"))
            self.post("/reset-password",dict(email=user.email,code=code,password="ChangedPwd!456",confirm="ChangedPwd!456"),"/reset-password")
            self.assertTrue(db.session.get(User,user.id).check_password("ChangedPwd!456"))
            self.assertIsNone(db.session.get(self.m["SchoolEmailCode"],(user.id,"reset")))
            self.post("/reset-password",dict(email=user.email,code=code,password="AnotherPwd!456",confirm="AnotherPwd!456"),"/reset-password",200)
            self.login("learner","ChangedPwd!456")
    def test_tuition_and_attendance_privacy(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email") as sender:
            self.enable()
            self.verify_account("parent",sender)
            self.post("/account/email",dict(action="preferences",consent="yes",tuition="yes",attendance="yes"),"/account/email")
            self.login("admin")
            learner=self.ids["learner"];parent=self.ids["parent"]
            self.post("/admin/parents",dict(parent_id=parent,learner_id=learner),"/admin/parents")
            self.post("/admin/fees",dict(learner_id=learner,term="Test",amount=150000,paid=0),"/admin/fees")
            self.assertEqual(self.run_job()["school_email"]["accepted"],1)
            self.assertEqual(sender.call_args.args[0],"parent@example.com")
            self.assertNotIn("150000",sender.call_args.args[2])
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            self.post("/classrooms",dict(name="Test",level="Primary",academic_class="P4",subject="Math",description=""),"/classrooms")
            rid=Classroom.query.one().id
            self.post(f"/classrooms/{rid}/enrol",dict(learner_id=learner),f"/classrooms/{rid}")
            fields=dict(learner_id=learner,day=date.today().isoformat(),status="Absent")
            self.post(f"/classrooms/{rid}/attendance",fields,f"/classrooms/{rid}")
            self.post(f"/classrooms/{rid}/attendance",dict(fields,status="Present"),f"/classrooms/{rid}")
            self.assertEqual(self.run_job()["school_email"]["accepted"],1)
            self.assertIn("attendance",sender.call_args.args[1])
            self.assertEqual(sender.call_args.args[0],"parent@example.com")
            self.assertNotIn("Absent",sender.call_args.args[2])
            self.assertNotIn("Present",sender.call_args.args[2])
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            self.login("parent")
            self.post("/account/email",dict(action="disable"),"/account/email")
            self.assertFalse(db.session.get(self.m["SchoolEmailPreference"],parent).attendance)
    def test_pause_and_stale_recipient(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email") as sender:
            self.enable()
            self.login("learner")
            self.post("/account/email",dict(action="request_verify",password="TestPassword!123"),"/account/email")
            self.login("admin")
            self.post("/admin/school-email",dict(enabled="no"),"/admin/school-email")
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            sender.assert_not_called()
            self.assertEqual(self.m["SchoolEmailJob"].query.one().state,"Skipped")
    def test_expired_recovery_and_email_change(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email") as sender:
            self.enable();self.verify_account("learner",sender)
            self.c=app.test_client()
            self.post("/forgot-password",dict(email="learner@example.com"),"/forgot-password")
            self.run_job()
            code=re.search(r"\n\n([A-Za-z0-9_-]{43})\n\n",sender.call_args.args[2]).group(1)
            row=db.session.get(self.m["SchoolEmailCode"],(self.ids["learner"],"reset"))
            row.expires-=timedelta(hours=2);db.session.commit()
            self.post("/reset-password",dict(email="learner@example.com",code=code,password="NewChanged!123",confirm="NewChanged!123"),"/reset-password",200)
            self.assertTrue(db.session.get(User,self.ids["learner"]).check_password("TestPassword!123"))
            self.login("admin")
            self.post(f"/admin/learners/{self.ids['learner']}/edit",dict(full_name="Learner",email="changed@example.com"),f"/admin/learners/{self.ids['learner']}/edit")
            self.c=app.test_client()
            self.post("/forgot-password",dict(email="changed@example.com"),"/forgot-password")
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
    def test_admin_admission_failure_no_duplicate(self):
        with patch.dict("os.environ",ENV),patch("lesson_reminders.send_email",side_effect=RuntimeError("mock failure")) as sender:
            self.enable()
            self.post("/admin/users/create",dict(full_name="Admissions Test",email="new@example.com",role="learner",academic_class="P4",password="Temporary!12345",admission_email="yes"),"/admin/users/create")
            new=User.query.filter_by(email="new@example.com").one()
            self.assertTrue(new.approved)
            result=self.run_job()["school_email"]
            self.assertEqual(result["failed"],1)
            self.assertEqual(sender.call_count,1)
            self.assertNotIn("Temporary!12345",sender.call_args.args[2])
            self.assertEqual(self.run_job()["school_email"]["attempted"],0)
            uid=new.id
            self.post(f"/admin/users/{uid}/disable",{},"/admin/users")
            self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"),f"/admin/learners/{uid}/delete")
            self.assertIsNone(db.session.get(User,uid))
            self.assertEqual(self.m["SchoolEmailJob"].query.filter_by(user_id=uid).count(),0)

