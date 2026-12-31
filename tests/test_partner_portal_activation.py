"""Synthetic school application, first coordinator activation and tenant isolation."""
from datetime import timedelta
import re
import unittest
from unittest.mock import patch

import test_school
from test_school import app, db, User
from school_partnerships import now

class PartnerActivationTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login

    @property
    def m(self): return app.extensions["ageb_models"]

    def apply(self, email="school@example.test", name="Synthetic Academy"):
        self.c = app.test_client()
        self.post("/school-partnerships", dict(school_name=name,district="Wakiso",contact_name="Synthetic Coordinator",
            email=email,interest="Shared lessons",authority="yes"), "/school-partnerships")
        return self.m["PartnerSchool"].query.filter_by(contact_email=email).one().id

    def status(self,sid,status):
        self.login("admin")
        self.post(f"/admin/partnerships/{sid}/status",dict(status=status,confirm="yes"),f"/partners/schools/{sid}")

    def ready(self):
        db.session.add(self.m["SchoolEmailSettings"](id=1,enabled=True))
        db.session.commit()

    def request_code(self,email):
        self.c=app.test_client()
        with patch("school_partnerships.mail.configured",return_value=True), patch("school_partnerships.mail.send_email") as send:
            self.post("/partners/activate",dict(action="request",email=email),"/partners/activate")
            if send.called:
                to,subject,body=send.call_args.args
                self.assertEqual(to,email)
                self.assertIn("/partners/activate",body)
                return re.search(r"\b[A-Za-z0-9_-]{43}\b",body).group()
            return None

    def activate(self,email,code,status=302):
        self.c=app.test_client()
        return self.post("/partners/activate",dict(action="activate",email=email,code=code,password="SchoolPassword!123",
                confirm="SchoolPassword!123"),"/partners/activate",status)

    def school_login(self,email,password="SchoolPassword!123",status=302):
        self.c=app.test_client()
        return self.post("/partners/sign-in",dict(email=email,password=password),"/partners/sign-in",status)

    def test_approved_school_self_service_and_isolation(self):
        self.ready()
        sid=self.apply()
        self.assertIsNone(self.request_code("school@example.test"))
        self.assertIsNone(User.query.filter_by(email="school@example.test").first())
        self.status(sid,"approved")
        self.assertIn(b"No coordinator account yet",self.c.get(f"/partners/schools/{sid}").data)
        code=self.request_code("school@example.test")
        self.assertIsNotNone(code)
        row=db.session.get(self.m["PartnerPortalActivation"],sid)
        self.assertNotEqual(row.digest,code)
        self.assertIsNone(self.request_code("school@example.test"))  # Do not flood email.
        self.activate("other@example.test",code,400)
        self.activate("school@example.test","x"*43,400)
        result=self.activate("school@example.test",code)
        self.assertTrue(result.location.endswith("/partners/sign-in"))
        user=User.query.filter_by(email="school@example.test").one()
        member=db.session.get(self.m["PartnerMember"],user.id)
        self.assertEqual((member.school_id,member.role,user.role,user.approved),(sid,"coordinator","partner",True))
        self.assertTrue(db.session.get(self.m["SchoolEmailPreference"],user.id).verified)
        self.assertEqual(db.session.get(self.m["PartnerPortalActivation"],sid).digest,"")
        self.activate("school@example.test",code,400)
        self.assertIsNone(self.request_code("school@example.test"))
        other=self.apply("other@example.test","Other Academy");self.status(other,"approved")
        self.school_login("school@example.test")
        self.assertIn("/partners",self.c.get("/dashboard").location)
        response=self.c.get("/partners")
        self.assertEqual(response.status_code,200);self.assertIn(b"Synthetic Academy",response.data)
        self.assertIn(b"School dashboard",response.data)
        self.assertEqual(self.c.get(f"/partners/schools/{sid}").status_code,200)
        self.assertEqual(self.c.get(f"/partners/schools/{other}").status_code,403)
        self.assertEqual(self.c.get("/admin/users").status_code,403)
        self.assertEqual(self.c.get(f"/partners/schools/{sid}/office").status_code,200)

    def test_suspension_invalidates_code_and_existing_portal(self):
        self.ready();sid=self.apply();self.status(sid,"approved")
        code=self.request_code("school@example.test")
        self.status(sid,"suspended")
        self.activate("school@example.test",code,400)
        self.status(sid,"approved")
        self.activate("school@example.test",code,400)
        row=db.session.get(self.m["PartnerPortalActivation"],sid);row.requested_at=now()-timedelta(minutes=21);db.session.commit()
        code=self.request_code("school@example.test");self.activate("school@example.test",code)
        self.school_login("school@example.test")
        school_client=self.c
        self.status(sid,"suspended")
        self.assertEqual(school_client.get("/partners").status_code,403)

    def test_expired_and_email_disabled_and_no_account_takeover(self):
        sid=self.apply()
        self.status(sid,"approved")
        self.assertIsNone(self.request_code("school@example.test")) # Paused by AGEB.
        self.ready()
        code=self.request_code("school@example.test")
        row=db.session.get(self.m["PartnerPortalActivation"],sid);row.expires=now()-timedelta(seconds=1);db.session.commit()
        self.activate("school@example.test",code,400)
        colliding=self.apply("admin@example.com","Collision School");self.status(colliding,"approved")
        self.assertIsNone(self.request_code("admin@example.com"))
        self.school_login("admin@example.com","TestPassword!123",status=200)
        self.assertFalse(User.query.filter_by(email="admin@example.com").one().role=="partner")

    def test_disabled_coordinator_and_manual_invite_fallback(self):
        self.ready();sid=self.apply();self.status(sid,"approved")
        self.login("admin")
        r=self.post(f"/partners/schools/{sid}/invite",dict(role="coordinator",email="school@example.test",grade="",confirm="yes"),f"/partners/schools/{sid}",200)
        code=re.search(rb'Private invitation code<input value="([^"]+)"',r.data).group(1).decode()
        self.c=app.test_client()
        self.post("/partners/join",dict(email="school@example.test",code=code,full_name="Coordinator",password="SchoolPassword!123",confirm="SchoolPassword!123"),"/partners/join")
        user=User.query.filter_by(email="school@example.test").one()
        self.login("admin")
        self.post(f"/partners/schools/{sid}/members/{user.id}/status",dict(action="disable",confirm="yes"),f"/partners/schools/{sid}")
        self.assertIsNone(self.request_code("school@example.test"))
        self.school_login("school@example.test",status=200)
        self.assertFalse(db.session.get(User,user.id).active)

    def test_navigation_and_csrf(self):
        for path in ("/","/school-partnerships","/login","/quick-access"):
            r=self.c.get(path)
            self.assertEqual(r.status_code,200)
            self.assertIn(b"/partners/sign-in",r.data)
        r=self.c.get("/partners/activate");self.assertEqual(r.status_code,200)
        self.assertIn("no-store",r.headers["Cache-Control"])
        self.assertEqual(self.c.post("/partners/activate",data={"email":"school@example.test","action":"request"}).status_code,400)
        self.assertEqual(self.c.get("/partners").status_code,302)

if __name__=="__main__": unittest.main()
