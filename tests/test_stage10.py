"""Stage 10 certificate, staff and cashbook tests with fake accounts."""
import unittest
import test_school as base
from datetime import datetime,timezone
from app import app,db,User,Classroom
from academic_planning import local_today
class Stage10Test(unittest.TestCase):
    setUp=base.SchoolTest.setUp
    tearDown=base.SchoolTest.tearDown
    csrf=base.SchoolTest.csrf
    post=base.SchoolTest.post
    login=base.SchoolTest.login
    def fixtures(self):
        m=app.extensions["ageb_models"];uid=self.ids["learner"]
        room=Classroom(name="Computer skills",level="Computer short courses",subject="Word processing",created_by_id=self.ids["teacher"])
        db.session.add(room);db.session.flush()
        a=m["Assessment"](room_id=room.id,title="Final exam",kind="Examination",questions="Task",total=100,due=local_today());db.session.add(a);db.session.flush()
        db.session.add_all([m["Enrollment"](room_id=room.id,learner_id=uid),m["Enrollment"](room_id=room.id,learner_id=self.ids["second"]),m["ParentLink"](parent_id=self.ids["parent"],learner_id=uid),m["Submission"](assessment_id=a.id,learner_id=uid,answer="Task",mark=80),m["Submission"](assessment_id=a.id,learner_id=self.ids["second"],answer="Task",mark=30)])
        db.session.commit()
        return m,room.id,a.id
    def test_certificate(self):
        m,rid,aid=self.fixtures()
        self.login("teacher");self.post("/admin/certificate-rules",dict(assessment_id=aid,pass_percent=60,confirm="yes"),status=403)
        self.login("admin");self.assertEqual(self.c.get("/admin/certificate-rules").status_code,200)
        self.post("/admin/certificate-rules",dict(assessment_id=aid,pass_percent=60,confirm="yes"),"/admin/certificate-rules")
        self.login("second");self.post(f"/certificates/claim/{aid}",{},status=403)
        self.login("learner");self.assertIn(b"Generate certificate",self.c.get("/certificates").data)
        self.post(f"/certificates/claim/{aid}",{});self.post(f"/certificates/claim/{aid}",{})
        self.assertEqual(m["CourseCertificate"].query.count(),1)
        c=m["CourseCertificate"].query.one();token=c.token;cid=c.id
        self.assertIn(b"Certificate of Completion",self.c.get(f"/certificates/view/{token}").data)
        self.assertIn(b"<svg",self.c.get(f"/certificates/qr/{token}").data)
        self.login("parent");self.assertIn(b"Valid school certificate",self.c.get(f"/certificates/verify/{token}").data)
        self.login("otherparent");self.assertEqual(self.c.get(f"/certificates/verify/{token}").status_code,403)
        self.login("other");self.assertEqual(self.c.get(f"/certificates/view/{token}").status_code,403)
        self.login("admin");self.post(f"/admin/certificates/{cid}/revoke",dict(reason="Correction"))
        self.assertIn(b"Revoked certificate",self.c.get(f"/certificates/verify/{token}").data)
        self.assertEqual(self.c.get(f"/certificates/qr/{token}").status_code,404)
        self.login("learner");self.post(f"/certificates/claim/{aid}",{},status=403)
        self.login("admin");self.post(f"/admin/users/{self.ids['learner']}/disable",{})
        self.post(f"/admin/learners/{self.ids['learner']}/delete",dict(confirm="DELETE"))
        self.assertEqual(m["CourseCertificate"].query.count(),0)
    def test_teacher_management(self):
        m,rid,aid=self.fixtures();uid=self.ids["teacher"]
        self.login("admin")
        self.assertIn(b"Computer skills",self.c.get("/admin/teachers").data)
        route=f"/teachers/{uid}/profile"
        self.post(route,dict(speciality="Computer skills",qualifications="School-verified training",phone="Test private"),route)
        self.assertIn(b"School-verified training",self.c.get(route).data)
        self.login("teacher");self.assertIn(b"Teaching activity",self.c.get(route).data)
        self.post(route,dict(speciality="Fake"),status=403)
        self.login("other");self.assertEqual(self.c.get(route).status_code,403)
        self.login("parent");self.assertEqual(self.c.get("/admin/teachers").status_code,403)
    def test_cashbook(self):
        m,rid,aid=self.fixtures()
        self.login("admin");today=local_today().isoformat()
        fields=dict(date=today,kind="Income",category="Donation",amount=123456,description="Test income",reference="SCHOOL-TEST-1",confirm="yes")
        self.post("/admin/cashbook",fields,"/admin/cashbook")
        self.post("/admin/cashbook",fields,"/admin/cashbook",400)
        self.post("/admin/cashbook",dict(fields,kind="Expense",category="Internet",amount=3456,reference="SCHOOL-TEST-2"),"/admin/cashbook")
        r=self.c.get("/admin/cashbook");self.assertIn(b"123,456",r.data);self.assertIn(b"3,456",r.data)
        row=m["CashbookEntry"].query.filter_by(kind="Expense").one()
        self.post(f"/admin/cashbook/{row.id}/void",dict(reason="Duplicate expense",confirm="VOID"))
        self.assertTrue(db.session.get(m["CashbookEntry"],row.id).voided)
        self.post(f"/admin/cashbook/{row.id}/void",dict(reason="Again",confirm="VOID"),status=400)
        self.login("learner");self.assertEqual(self.c.get("/admin/cashbook").status_code,403)
        self.post("/admin/cashbook",fields,status=403)

    def test_rule_pause(self):
        m,rid,aid=self.fixtures();self.login("admin")
        self.post("/admin/certificate-rules",dict(assessment_id=aid,pass_percent=60,confirm="yes"))
        self.post(f"/admin/certificate-rules/{aid}/status",dict(active="no"))
        self.login("learner");self.post(f"/certificates/claim/{aid}",{},status=403)
