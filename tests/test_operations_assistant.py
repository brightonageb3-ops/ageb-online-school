"""Synthetic cases only: bounded school queue, printable records, self-service old admissions."""
import os
import unittest
from datetime import timedelta
from unittest.mock import patch

import test_school
from test_school import app, db, User
from operations_assistant import school_fingerprint, utc_now
from test_stage11 import ENV, TOKEN

class OperationsTests(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login
    path = "/admin/operations-assistant"

    @property
    def m(self): return app.extensions["ageb_models"]

    def school(self, email="newschool@example.test", status="pending"):
        s = self.m["PartnerSchool"](name="Synthetic Academy", district="Wakiso", contact_name="Synthetic Representative",
                contact_email=email, interest="Shared lessons", status=status)
        db.session.add(s); db.session.commit(); return s.id

    def enable(self, yes=True):
        self.login("admin")
        self.post(self.path,dict(action="save",enabled="yes" if yes else "no",confirm="yes"),self.path)

    def clearance(self, sid, status=302, **override):
        path=f"{self.path}/schools/{sid}"
        data=dict(action="authorize",school_verified="yes",representative_verified="yes",arrangements_verified="yes",
                  confirm="yes",reference="SYNTHETIC-REVIEW",snapshot=school_fingerprint(db.session.get(self.m["PartnerSchool"],sid)))
        data.update(override)
        self.post(path,data,path,status)

    def run_job(self):
        # Use the real authenticated scheduled route with a fake email provider.
        with patch.dict(os.environ, ENV), patch("lesson_reminders.send_email"):
            r=app.test_client().post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":TOKEN})
        self.assertEqual(r.status_code,200,r.data)
        return r.json["operations"]

    def assert_school(self,sid,status):
        self.assertEqual(db.session.get(self.m["PartnerSchool"],sid).status,status)

    def test_only_individually_authorized_school_finalized_and_not_twice(self):
        sid=self.school(); other=self.school("other@example.test"); suspended=self.school("suspended@example.test","suspended")
        self.login("admin")
        r=self.c.get(self.path);self.assertEqual(r.status_code,200);self.assertIn(b"Smart Operations Assistant",r.data)
        self.assertIn("no-store",r.headers["Cache-Control"])
        self.clearance(sid,400,representative_verified="no")
        self.clearance(suspended,400)
        self.clearance(sid)
        self.assert_school(sid,"pending")
        self.assertFalse(self.run_job()["enabled"])
        self.enable()
        with patch.dict(os.environ, ENV):
            r=app.test_client().post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":TOKEN,"X-AGEB-Reminder-Check":"1"})
        self.assertEqual(r.status_code,200);self.assert_school(sid,"pending")
        self.assertEqual(self.run_job()["finalized"],1)
        self.assert_school(sid,"approved");self.assert_school(other,"pending");self.assert_school(suspended,"suspended")
        self.assertEqual(self.m["PartnerMember"].query.count(),0)
        self.assertEqual(self.run_job()["finalized"],0)
        self.assertEqual(self.m["Audit"].query.filter(self.m["Audit"].action.like("Operations assistant executed%")).count(),1)

    def test_stale_expired_and_email_collision_fail_closed(self):
        sid=self.school(); expired=self.school("expired@example.test"); collision=self.school("collision@example.test")
        self.enable(); self.clearance(sid);self.clearance(expired);self.clearance(collision)
        db.session.get(self.m["PartnerSchool"],sid).contact_name="Changed representative"
        db.session.get(self.m["PartnerClearance"],expired).expires=utc_now()-timedelta(seconds=1)
        account=User(full_name="Synthetic",email="collision@example.test",role="teacher",approved=True,active=True)
        account.set_password("SyntheticTestPassword!123");db.session.add(account);db.session.commit()
        result=self.run_job(); self.assertEqual((result["finalized"],result["alerts"]),(0,3))
        for school_id in (sid,expired,collision):
            self.assert_school(school_id,"pending")
            self.assertEqual(db.session.get(self.m["PartnerClearance"],school_id).state,"review")
        self.clearance(sid,409,snapshot="wrong")

    def test_manual_status_change_and_cancel_revoke_authorization(self):
        sid=self.school(); cancelled=self.school("cancelled@example.test")
        self.enable();self.clearance(sid);self.clearance(cancelled)
        path=f"{self.path}/schools/{cancelled}"
        self.post(path,dict(action="cancel"),path)
        self.post(f"/admin/partnerships/{sid}/status",dict(status="rejected",confirm="yes"),f"/partners/schools/{sid}")
        self.post(f"/admin/partnerships/{sid}/status",dict(status="pending",confirm="yes"),f"/partners/schools/{sid}")
        self.assertEqual(self.run_job()["finalized"],0)
        self.assert_school(sid,"pending");self.assert_school(cancelled,"pending")
        self.assertEqual(db.session.get(self.m["PartnerClearance"],sid).state,"cancelled")

    def test_non_admin_and_unauthorized_scheduler_cannot_finalize(self):
        sid=self.school(); self.enable();self.clearance(sid)
        self.login("teacher")
        for path in (self.path,f"{self.path}/schools/{sid}",f"{self.path}/learners/{self.ids['learner']}"):
            self.assertEqual(self.c.get(path).status_code,403)
        self.post(f"{self.path}/schools/{sid}",dict(action="authorize"),"/dashboard",403)
        with patch.dict(os.environ, ENV):
            self.assertEqual(app.test_client().post("/jobs/lesson-reminders").status_code,403)
        self.assert_school(sid,"pending")

    def register_older(self,email="older@example.test"):
        self.c=app.test_client()
        self.post("/register",dict(full_name="Synthetic Older",email=email,password="TestPassword!123",confirm_password="TestPassword!123",course="primary",academic_class="P4"),"/register")
        return User.query.filter_by(email=email).one().id

    def test_old_learner_opt_in_creates_only_one_bill(self):
        uid=self.register_older()
        self.login("admin")
        with patch.dict(os.environ, ENV):
            self.post("/admin/school-email",{"enabled":"yes"},"/admin/school-email")
            self.post("/admin/admission-assistant",dict(action="save",minimum=50,enabled="yes",confirm="yes"),"/admin/admission-assistant")
            r=self.c.get(f"{self.path}/learners/{uid}")
            self.assertEqual(r.status_code,200);self.assertIn(b"Synthetic Older",r.data);self.assertIn(b"No assistant case",r.data)
            self.assertIn("no-store",r.headers["Cache-Control"])
            self.c=app.test_client();self.post("/login",dict(email="older@example.test",password="TestPassword!123"),"/login")
            self.assertIn(b"Prepare my admission requirements",self.c.get("/admission").data)
            self.post("/admission",dict(action="prepare",confirm="yes"),"/admission")
            self.assertIsNotNone(db.session.get(self.m["AdmissionCase"],uid))
            self.assertEqual(self.m["Fee"].query.filter_by(learner_id=uid).count(),1)
            self.post("/admission",dict(action="prepare",confirm="yes"),"/admission",400)
            self.assertFalse(db.session.get(User,uid).approved)
            self.assertEqual(self.m["Fee"].query.filter_by(learner_id=uid).count(),1)
            self.assertEqual(self.run_job()["finalized"],0)

    def test_old_learner_with_existing_bill_does_not_get_another(self):
        uid=self.register_older()
        db.session.add(self.m["Fee"](learner_id=uid,term="Existing",amount=12345,paid=0));db.session.commit()
        self.login("admin")
        with patch.dict(os.environ, ENV):
            self.post("/admin/school-email",{"enabled":"yes"},"/admin/school-email")
            self.post("/admin/admission-assistant",dict(action="save",minimum=50,enabled="yes",confirm="yes"),"/admin/admission-assistant")
            self.c=app.test_client();self.post("/login",dict(email="older@example.test",password="TestPassword!123"),"/login")
            self.post("/admission",dict(action="prepare",confirm="yes"),"/admission")
        self.assertIsNone(db.session.get(self.m["AdmissionCase"],uid))
        self.assertEqual(self.m["Fee"].query.filter_by(learner_id=uid).count(),1)
        self.assertFalse(db.session.get(User,uid).approved)
