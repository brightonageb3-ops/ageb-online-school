"""Synthetic checks: legitimate sign-in and enrollment never share an IP quota."""
import time
from types import SimpleNamespace
from unittest.mock import patch
import unittest
import stage18
import school_partnerships
from test_school import app, db, User
import test_school_partnerships as fixture

class OpenEnrollmentTests(unittest.TestCase):
    setUp = fixture.PartnershipTest.setUp
    tearDown = fixture.PartnershipTest.tearDown
    csrf = fixture.PartnershipTest.csrf
    post = fixture.PartnershipTest.post
    login = fixture.PartnershipTest.login
    school = fixture.PartnershipTest.school
    member = fixture.PartnershipTest.member
    invite = fixture.PartnershipTest.invite
    join = fixture.PartnershipTest.join
    m = fixture.PartnershipTest.m

    def exhaust_password_attempts(self, email):
        self.c = app.test_client()
        for _ in range(12):
            self.post("/login", {"email": email, "password": "wrong"}, "/login", 200)
        self.post("/login", {"email": email, "password": "wrong"}, "/login", 429)

    def test_partner_coordinator_immediate_access_after_failures(self):
        sid = self.school()
        self.member(sid, "School Coordinator", "coordinator")
        email = "schoolcoordinator@example.com"
        start = int(time.time()) // 900 * 900 + 10
        with patch.object(stage18, "time", SimpleNamespace(time=lambda: start)):
            self.exhaust_password_attempts(email)
            r = self.post("/login", {"email":email,"password":"TestPassword!123"}, "/login")
            self.assertIn("/dashboard", r.location)
            self.assertEqual(self.c.get("/partners").status_code, 200)
            self.assertEqual(self.c.get("/admin/users").status_code, 403)

    def test_manual_pending_learner_status_without_learning_access(self):
        start = int(time.time()) // 900 * 900 + 10
        email = "newpending@example.com"
        with patch.object(stage18, "time", SimpleNamespace(time=lambda: start)):
            self.exhaust_password_attempts(email)
            self.post("/register", {"full_name":"Pending Learner","email":email,
                 "password":"NewPassword!123","confirm_password":"NewPassword!123",
                 "course":"primary","academic_class":"P4"}, "/register")
            user = User.query.filter_by(email=email).one()
            self.assertFalse(user.approved)
            self.assertIsNone(db.session.get(self.m["AdmissionCase"], user.id))
            self.assertEqual(self.m["Fee"].query.count(), 0)
            r = self.post("/login", {"email":email,"password":"NewPassword!123"}, "/login")
            self.assertTrue(r.location.endswith("/admission"))
            self.assertIn(b"Application received", self.c.get("/admission").data)
            for path in ("/dashboard","/classrooms","/library","/reports","/tuition/payments","/admin/users"):
                self.assertIn(self.c.get(path).status_code, (302,403), path)
            self.post("/logout", {}, "/admission")
            self.assertEqual(self.c.get("/admission").status_code, 302)
            user.active = False
            db.session.commit()
            self.c = app.test_client()
            self.post("/login", {"email":email,"password":"NewPassword!123"}, "/login", 200)
            self.assertEqual(self.c.get("/admission").status_code, 302)

    def test_admission_case_sign_in_after_prior_failed_attempts(self):
        db.session.add(self.m["AdmissionSettings"](id=1, enabled=True, minimum=50))
        db.session.commit()
        email = "admissioncase@example.com"
        start = int(time.time()) // 900 * 900 + 10
        with patch.object(stage18, "time", SimpleNamespace(time=lambda: start)):
            self.exhaust_password_attempts(email)
            self.post("/register", {"full_name":"Admission Applicant","email":email,
                "password":"NewPassword!123","confirm_password":"NewPassword!123",
                "course":"primary","academic_class":"P4"}, "/register")
            user = User.query.filter_by(email=email).one()
            self.assertIsNotNone(db.session.get(self.m["AdmissionCase"], user.id))
            r = self.post("/login", {"email":email,"password":"NewPassword!123"}, "/login")
            self.assertTrue(r.location.endswith("/admission"))
            self.assertIn(b"Verify your email", self.c.get("/admission").data)
            self.assertTrue(self.c.get("/tuition/payments").location.endswith("/admission"))
            self.assertIn(self.c.get("/classrooms").status_code, (302,403))
            self.assertFalse(db.session.get(User,user.id).approved)

    def test_more_than_six_schools_same_network_and_dedup(self):
        for i in range(10):
            self.post("/school-partnerships", {"school_name":f"Example Academy {i}",
                "district":"Wakiso","contact_name":"Adult Representative",
                "email":f"school{i}@example.test","interest":"Collaboration","authority":"yes"},
                "/school-partnerships")
        args = {"school_name":"Duplicate","district":"Wakiso","contact_name":"Adult",
                "email":"school0@example.test","interest":"Collaboration","authority":"yes"}
        self.post("/school-partnerships", args, "/school-partnerships")
        self.post("/school-partnerships", dict(args,email="bot@example.test",company_website_extra="spam"), "/school-partnerships")
        self.assertEqual(self.m["PartnerSchool"].query.count(), 10)
        self.assertEqual(self.m["PartnerSchool"].query.filter_by(status="pending").count(),10)

    def test_valid_invitation_after_shared_invalid_attempts(self):
        sid = self.school()
        self.login("admin")
        code = self.invite(sid)
        start=int(time.time())//900*900+10
        with patch.object(school_partnerships,"time",SimpleNamespace(time=lambda:start)):
            for _ in range(25):
                self.join("invalid",status=400)
            self.join("invalid",status=429)
            self.join(code)
            user=User.query.filter_by(email="coordinator@example.test").one()
            self.assertEqual(db.session.get(self.m["PartnerMember"],user.id).school_id,sid)
            self.join(code,status=429)
