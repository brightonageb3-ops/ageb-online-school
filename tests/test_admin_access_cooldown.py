"""Regression tests: confirmed member access during a password cooldown."""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import stage18
import test_school
from test_school import app, db, User

class ConfirmedAccessTests(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post

    def lock(self, who):
        self.c = app.test_client()
        for _ in range(12):
            self.post("/login", {"email":who+"@example.com","password":"wrong"}, "/login", 200)
        self.post("/login", {"email":who+"@example.com","password":"wrong"}, "/login", 429)
        self.assertEqual(self.c.get("/dashboard").status_code,302)

    def test_valid_admin_login_clears_cooldown(self):
        start=int(time.time())//900*900+10
        with patch.object(stage18,"time",SimpleNamespace(time=lambda:start)):
            self.lock("admin")
            self.post("/login", {"email":"admin@example.com","password":"TestPassword!123"}, "/login")
            self.assertEqual(self.c.get("/admin/users").status_code,200)
            self.c=app.test_client()
            self.post("/login", {"email":"admin@example.com","password":"wrong"}, "/login",200)

    def test_other_confirmed_roles_can_sign_in(self):
        start=int(time.time())//900*900+10
        with patch.object(stage18,"time",SimpleNamespace(time=lambda:start)):
            for who in ("teacher","learner","parent"):
                self.lock(who)
                self.post("/login", {"email":who+"@example.com","password":"TestPassword!123"}, "/login")
                self.assertEqual(self.c.get("/dashboard").status_code,200)
                self.assertEqual(self.c.get("/admin/users").status_code,403)
                self.c=app.test_client()
                self.post("/login", {"email":who+"@example.com","password":"wrong"}, "/login",200)

    def test_disabled_and_unapproved_members_not_exempt(self):
        start=int(time.time())//900*900+10
        with patch.object(stage18,"time",SimpleNamespace(time=lambda:start)):
            for who in ("teacher","learner","parent"):
                self.lock(who)
                user=db.session.get(User,self.ids[who])
                user.active=False
                db.session.commit()
                self.post("/login", {"email":who+"@example.com","password":"TestPassword!123"}, "/login",429)
                user.active=True
                user.approved=False
                db.session.commit()
                self.post("/login", {"email":who+"@example.com","password":"TestPassword!123"}, "/login",429)
                self.assertEqual(self.c.get("/dashboard").status_code,302)

    def test_disabled_and_unapproved_admin_not_exempt(self):
        start=int(time.time())//900*900+10
        with patch.object(stage18,"time",SimpleNamespace(time=lambda:start)):
            self.lock("admin")
            user=db.session.get(User,self.ids["admin"])
            user.active=False
            db.session.commit()
            self.post("/login", {"email":"admin@example.com","password":"TestPassword!123"}, "/login",429)
            user.active=True
            user.approved=False
            db.session.commit()
            self.post("/login", {"email":"admin@example.com","password":"TestPassword!123"}, "/login",429)
            self.assertEqual(self.c.get("/dashboard").status_code,302)

if __name__ == "__main__":
    unittest.main()
