"""Stage 20I synthetic end-to-end isolation, invitation and collaboration tests."""
from datetime import datetime, timedelta, timezone
from io import BytesIO
import re
import unittest

import test_school
from test_school import app, db, User
from academic_planning import EAT

class PartnershipTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login

    @property
    def m(self):
        return app.extensions["ageb_models"]

    def school(self, name="Alpha School", state="approved"):
        row = self.m["PartnerSchool"](name=name, district="Wakiso", contact_name="Synthetic Contact",
                 contact_email=name.lower().replace(" ","")+"@example.test", interest="Shared mathematics", status=state)
        db.session.add(row); db.session.commit(); return row.id

    def member(self, sid, name, role="learner", grade="P4"):
        user = User(full_name=name, email=name.lower().replace(" ","")+"@example.com", role="partner", active=True, approved=True)
        user.set_password("TestPassword!123")
        db.session.add(user);db.session.flush()
        db.session.add(self.m["PartnerMember"](user_id=user.id,school_id=sid,role=role,grade=grade if role in ("learner","teacher") else None))
        db.session.commit();return user.id

    def sign(self, name):
        self.login(name.lower().replace(" ",""))

    def invite(self, sid, role="coordinator", email="coordinator@example.test", grade="", status=200):
        r=self.post(f"/partners/schools/{sid}/invite",dict(role=role,email=email,grade=grade,confirm="yes"),
                    f"/partners/schools/{sid}",status)
        if status==200:
            code=re.search(rb'Private invitation code<input value="([^"]+)"',r.data).group(1).decode()
            self.assertNotIn(code,self.m["PartnerInvite"].query.order_by(self.m["PartnerInvite"].id.desc()).first().digest)
            self.assertIn("no-store",r.headers["Cache-Control"])
            return code

    def join(self, code,email="coordinator@example.test",status=302):
        self.c=app.test_client()
        return self.post("/partners/join",dict(code=code,email=email,full_name="Invited member",password="TestPassword!123",
                         confirm="TestPassword!123"),"/partners/join",status)

    def lesson(self, sid, title="Shared fractions", grade="P4", status=302, **extra):
        n=datetime.now(EAT)
        values=dict(title=title,subject="Maths",host="Approved teacher",grade=grade,starts=(n+timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M"),
                    ends=(n+timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M"),school_ids=str(sid),notes="Synthetic private notes",
                    meeting_url="https://meet.google.com/abc-defg-hij",confirm="yes",
                    q1="What is 1+1?",q1_a="1",q1_b="2",q1_c="3",q1_d="4",q1_correct="b",
                    pdf=(BytesIO(b"%PDF-1.4\nprivate material"),"lesson.pdf"))
        values.update(extra)
        r=self.post("/admin/partnerships/lessons",values,"/admin/partnerships",status)
        if status==302:
            return self.m["PartnerLesson"].query.filter_by(title=title).one().id

    def test_application_approval_and_invitation_one_time(self):
        self.post("/school-partnerships",dict(school_name="Example Academy",district="Wakiso",contact_name="Adult representative",
                  email="partnership@example.test",interest="Science teaching",authority="yes"),"/school-partnerships")
        school=self.m["PartnerSchool"].query.one();sid=school.id
        self.assertEqual(school.status,"pending")
        self.login("admin");self.invite(sid,status=403)
        self.post(f"/admin/partnerships/{sid}/status",dict(status="approved",confirm="yes"),f"/partners/schools/{sid}")
        code=self.invite(sid)
        self.join(code,email="wrong@example.test",status=400)
        self.join(code)
        self.join(code,status=400)
        user=User.query.filter_by(email="coordinator@example.test").one()
        member=db.session.get(self.m["PartnerMember"],user.id)
        self.assertEqual((user.role,member.role,member.school_id),("partner","coordinator",sid))
        self.c=app.test_client();r=self.post("/login",dict(email=user.email,password="TestPassword!123"),"/login")
        self.assertIn("/dashboard",r.location)
        self.assertIn("/partners",self.c.get("/dashboard").location)
        self.assertIn(b"Example Academy",self.c.get("/partners").data)

    def test_school_isolation_and_old_portal_denial(self):
        a,b=self.school(),self.school("Beta School")
        self.member(a,"Alpha Coord","coordinator");self.member(a,"Alpha Learner")
        victim=self.member(b,"Beta Learner")
        self.sign("Alpha Coord")
        self.assertIn(b"Alpha Learner",self.c.get(f"/partners/schools/{a}").data)
        self.assertNotIn(b"Beta Learner",self.c.get(f"/partners/schools/{a}").data)
        self.assertEqual(self.c.get(f"/partners/schools/{b}").status_code,403)
        self.assertEqual(self.c.get(f"/partners/schools/{b}/progress").status_code,403)
        for url in ("/classrooms","/library","/announcements","/reports","/admin/users","/notifications","/timetable","/parent-messages","/admin/partnerships"):
            self.assertEqual(self.c.get(url).status_code,403,url)
        self.post(f"/partners/schools/{a}/members/{victim}/status",dict(action="disable",confirm="yes"),f"/partners/schools/{a}",404)
        self.assertTrue(db.session.get(User,victim).active)
        self.invite(a,role="coordinator",status=403)
        self.invite(a,role="learner",grade="not-valid",status=400)
        code=self.invite(a,role="learner",grade="P4",email="new@example.test")
        self.join(code,email="new@example.test")
        self.assertEqual(User.query.filter_by(email="new@example.test").one().role,"partner")

    def test_private_lessons_grants_exact_class_and_results(self):
        a,b=self.school(),self.school("Beta School")
        self.member(a,"Alpha Coord","coordinator");self.member(a,"Alpha Learner")
        self.member(a,"Other Grade",grade="P5");self.member(b,"Beta Learner");self.member(b,"Beta Coord","coordinator")
        self.login("admin");lid=self.lesson(a)
        path=f"/partners/lessons/{lid}"
        self.sign("Beta Learner")
        self.assertNotIn(b"Shared fractions",self.c.get("/partners").data)
        self.assertEqual(self.c.get(path).status_code,404)
        self.assertEqual(self.c.get(path+"/download").status_code,404)
        self.post(path+"/complete",dict(answer_0="1"),"/partners",404)
        self.sign("Other Grade");self.assertEqual(self.c.get(path).status_code,404)
        self.sign("Alpha Learner")
        r=self.c.get(path);self.assertEqual(r.status_code,200)
        self.assertIn(b"Synthetic private notes",r.data)
        self.assertNotIn(b"https://meet.google.com/abc-defg-hij",r.data)
        self.assertNotIn(b'"correct"',r.data)
        d=self.c.get(path+"/download");self.assertEqual(d.status_code,200);self.assertIn(b"private material",d.data);self.assertIn("attachment",d.headers["Content-Disposition"])
        self.post(path+"/join",dict(confirm="yes"),path,303)
        self.post(path+"/complete",dict(answer_0="1"),path)
        self.assertIn(b"1 / 1",self.c.get(path).data)
        self.post(path+"/complete",dict(answer_0="0"),path,400)
        self.sign("Alpha Coord");self.assertIn(b"Alpha Learner",self.c.get(f"/partners/schools/{a}/progress").data)
        self.sign("Beta Coord");self.assertNotIn(b"Alpha Learner",self.c.get(f"/partners/schools/{b}/progress").data)
        self.login("admin");self.post(f"/admin/partnerships/lessons/{lid}/access",dict(action="grant",school_id=b,confirm="yes"),path)
        self.sign("Beta Learner");self.assertEqual(self.c.get(path).status_code,200)
        self.login("admin");self.post(f"/admin/partnerships/lessons/{lid}/access",dict(action="revoke",school_id=a,confirm="yes"),path)
        self.sign("Alpha Learner");self.assertEqual(self.c.get(path).status_code,404)

    def test_suspend_revokes_invites_and_access(self):
        a=self.school();self.member(a,"Alpha Coord","coordinator");self.member(a,"Alpha Learner")
        self.login("admin");code=self.invite(a,email="pending@example.test")
        lid=self.lesson(a)
        self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),f"/partners/schools/{a}")
        self.assertTrue(self.m["PartnerInvite"].query.one().revoked)
        self.join(code,email="pending@example.test",status=400)
        self.sign("Alpha Learner");self.assertEqual(self.c.get("/partners").status_code,403)
        self.assertEqual(self.c.get(f"/partners/lessons/{lid}/download").status_code,403)

    def test_disable_and_reenable_own_member(self):
        a=self.school();uid=self.member(a,"Alpha Learner");co=self.member(a,"Alpha Coord","coordinator")
        self.sign("Alpha Coord")
        self.post(f"/partners/schools/{a}/members/{co}/status",dict(action="disable",confirm="yes"),f"/partners/schools/{a}",403)
        self.post(f"/partners/schools/{a}/members/{uid}/status",dict(action="disable",confirm="yes"),f"/partners/schools/{a}")
        self.assertFalse(db.session.get(User,uid).active)
        self.post(f"/partners/schools/{a}/members/{uid}/status",dict(action="enable",confirm="yes"),f"/partners/schools/{a}")
        self.sign("Alpha Learner");self.assertEqual(self.c.get("/partners").status_code,200)

    def test_validation_and_old_school_roles(self):
        a=self.school()
        self.assertEqual(self.c.get("/partners").status_code,302)
        self.assertEqual(self.c.post("/school-partnerships",data={}).status_code,400)
        self.login("teacher")
        self.assertEqual(self.c.get("/admin/partnerships").status_code,403)
        self.assertEqual(self.c.get(f"/partners/schools/{a}").status_code,403)
        self.login("admin")
        self.lesson(a,status=400,meeting_url="https://example.com/evil")
        self.lesson(a,status=400,pdf=(BytesIO(b"bad"),"not.pdf"))
        self.lesson(a,status=400,school_ids="99999")
        self.lesson(a,status=400,q1_correct="")
        self.assertEqual(self.m["PartnerLesson"].query.count(),0)

    def test_partner_recovery_and_two_factor_routes(self):
        a=self.school();self.member(a,"Alpha Coord","coordinator");self.sign("Alpha Coord")
        for url in ("/account/password","/account/email","/account/two-factor"):
            self.assertEqual(self.c.get(url).status_code,200,url)
        self.assertNotIn(b"Tuition records",self.c.get("/partners").data)
        self.login("admin");self.assertNotIn(b"Alpha Coord",self.c.get("/admin/users").data)

    def test_teacher_grade_scope_and_grade_changes(self):
        a,b=self.school(),self.school("Beta School")
        alpha=self.member(a,"Alpha Learner");self.member(a,"Alpha Coord","coordinator")
        self.member(a,"Teacher Four","teacher","P4");self.member(a,"Teacher Five","teacher","P5")
        self.member(b,"Beta Learner")
        self.login("admin");lid=self.lesson(a)
        path=f"/partners/lessons/{lid}"
        self.sign("Alpha Learner");self.post(path+"/complete",dict(answer_0="1"),path)
        self.sign("Teacher Four");self.assertEqual(self.c.get(path).status_code,200)
        self.assertIn(b"Alpha Learner",self.c.get(f"/partners/schools/{a}/progress").data)
        self.assertEqual(self.c.get(f"/partners/schools/{b}/progress").status_code,403)
        self.assertEqual(self.c.get(f"/partners/schools/{a}").status_code,403)
        self.sign("Teacher Five");self.assertEqual(self.c.get(path).status_code,404)
        self.assertNotIn(b"Alpha Learner",self.c.get(f"/partners/schools/{a}/progress").data)
        self.sign("Alpha Coord")
        self.post(f"/partners/schools/{a}/members/{alpha}/class",dict(grade="P5",confirm="yes"),f"/partners/schools/{a}")
        self.sign("Alpha Learner");self.assertEqual(self.c.get(path).status_code,404)

    def test_disabled_coordinator_cannot_issue_or_redeem_old_invites(self):
        a=self.school();uid=self.member(a,"Alpha Coord","coordinator")
        self.sign("Alpha Coord")
        code=self.invite(a,role="learner",email="pending@example.test",grade="P4")
        self.login("admin")
        self.post(f"/partners/schools/{a}/members/{uid}/status",dict(action="disable",confirm="yes"),f"/partners/schools/{a}")
        self.join(code,email="pending@example.test",status=400)
        self.assertIsNone(User.query.filter_by(email="pending@example.test").first())
        # Enrollment in the partner portal never creates a legacy learner record.
        self.assertFalse(self.m["Enrollment"].query.count())
