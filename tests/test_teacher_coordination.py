"""Synthetic Stage 20J workflow, tenant isolation and two-way conflict checks."""
from datetime import datetime, timedelta
import unittest
from test_school import app, db, User, Classroom
import test_school_partnerships
from academic_planning import EAT
from school_partnerships import now


class CoordinationTest(unittest.TestCase):
    setUp = test_school_partnerships.PartnershipTest.setUp
    tearDown = test_school_partnerships.PartnershipTest.tearDown
    csrf = test_school_partnerships.PartnershipTest.csrf
    post = test_school_partnerships.PartnershipTest.post
    login = test_school_partnerships.PartnershipTest.login
    sign = test_school_partnerships.PartnershipTest.sign
    school = test_school_partnerships.PartnershipTest.school
    member = test_school_partnerships.PartnershipTest.member
    m = test_school_partnerships.PartnershipTest.m
    url = "/partners/coordination"

    def period(self, hours=1, offset=24):
        starts = (datetime.now(EAT) + timedelta(hours=offset)).replace(second=0, microsecond=0)
        return {"starts": starts.strftime("%Y-%m-%dT%H:%M"), "ends": (starts+timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M")}

    def profile(self, teacher="teacher", grade="P4", subject="Mathematics", verify=True):
        self.sign(teacher)
        self.post(self.url+"/profile", dict(grade=grade, subject=subject, qualifications="Synthetic training"), self.url)
        p = self.m["SpecialistProfile"].query.order_by(self.m["SpecialistProfile"].id.desc()).first()
        pid = p.id
        if verify:
            self.login("admin")
            self.post(self.url+f"/profile/{pid}/review", dict(status="verified",confirm="yes"), self.url)
        return pid

    def slot(self, teacher, period):
        self.sign(teacher)
        self.post(self.url+"/availability", period, self.url)
        return self.m["SpecialistAvailability"].query.order_by(self.m["SpecialistAvailability"].id.desc()).first().id

    def request(self, coordinator, period, topic="Fractions specialist", grade="P4", subject="Mathematics"):
        self.sign(coordinator)
        self.post(self.url+"/request", dict(**period, grade=grade, subject=subject, topic=topic), self.url)
        return self.m["SpecialistRequest"].query.order_by(self.m["SpecialistRequest"].id.desc()).first().id

    def assign(self, rid, pid, status=302):
        self.login("admin")
        self.post(self.url+f"/request/{rid}/assign", dict(profile_id=pid,confirm="yes"), self.url,status)
        if status==302:
            return db.session.get(self.m["SpecialistAssignment"],rid).lesson_id

    def example(self):
        a,b=self.school(),self.school("Beta School")
        self.member(a,"Alpha Coord","coordinator");self.member(b,"Beta Coord","coordinator")
        self.member(a,"Alpha Learner");self.member(a,"Wrong Class",grade="P5");self.member(b,"Beta Learner")
        return a,b

    def test_matching_assignment_and_scope(self):
        a,b=self.example()
        period=self.period()
        pid=self.profile(verify=False)
        vid=self.slot("teacher",period)
        rid=self.request("Alpha Coord",period)
        self.assign(rid,pid,400)
        self.post(self.url+f"/profile/{pid}/review",dict(status="verified",confirm="yes"),self.url)
        self.assertIn(b'Choose a match', self.c.get(self.url).data)
        lid=self.assign(rid,pid)
        path=f"/partners/lessons/{lid}"
        self.assertEqual(self.m["PartnerGrant"].query.filter_by(lesson_id=lid).one().school_id,a)
        self.sign("other")
        self.post(self.url+f"/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/abc-defg-hij",confirm="yes"),self.url,404)
        self.sign("teacher")
        self.post(self.url+f"/request/{rid}/meeting",dict(meeting_url="https://example.com/evil",confirm="yes"),self.url,400)
        self.post(self.url+f"/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/abc-defg-hij",notes="Review equivalent fractions",confirm="yes"),self.url)
        self.assertIn(b"Open host meeting",self.c.get(self.url).data)
        self.post(self.url+f"/availability/{vid}/cancel",{},self.url,400)
        self.sign("Beta Coord")
        self.assertNotIn(b"Fractions specialist",self.c.get(self.url).data)
        self.post(self.url+f"/request/{rid}/cancel",dict(confirm="yes"),"/partners",404)
        self.sign("Beta Learner")
        self.assertEqual(self.c.get(path).status_code,404)
        self.assertEqual(self.c.get(self.url).status_code,403)
        self.sign("Wrong Class");self.assertEqual(self.c.get(path).status_code,404)
        self.sign("Alpha Learner")
        self.assertIn(b"Fractions specialist",self.c.get("/partners").data)
        self.assertNotIn(b"https://meet.google.com/abc-defg-hij",self.c.get(path).data)
        self.assertIn(b"Review equivalent fractions",self.c.get(path).data)
        self.login("admin")
        self.post(f"/admin/partnerships/lessons/{lid}/access",dict(action="grant",school_id=b,confirm="yes"),self.url,400)
        # Simulate the scheduled period for a join and later completion.
        lesson=db.session.get(self.m["PartnerLesson"],lid)
        booking=db.session.get(self.m["SpecialistRequest"],rid)
        lesson.starts=booking.starts=now()-timedelta(minutes=5);lesson.ends=booking.ends=now()+timedelta(minutes=10);db.session.commit()
        self.sign("Alpha Learner")
        self.post(path+"/join",dict(confirm="yes"),path,303)
        self.post(path+"/complete",dict(reviewed="yes"),path)
        self.sign("Alpha Coord")
        self.assertIn(b"Meeting links opened: <strong>1",self.c.get(self.url).data)
        self.post(self.url+f"/request/{rid}/feedback",dict(rating=5,comment="Good"),self.url,400)
        self.sign("teacher")
        self.post(self.url+f"/request/{rid}/delivered",dict(confirm="yes"),self.url,400)
        lesson=db.session.get(self.m["PartnerLesson"],lid);booking=db.session.get(self.m["SpecialistRequest"],rid)
        lesson.ends=booking.ends=now()-timedelta(minutes=1);db.session.commit()
        self.post(self.url+f"/request/{rid}/delivered",dict(confirm="yes"),self.url)
        self.sign("Alpha Coord")
        self.post(self.url+f"/request/{rid}/feedback",dict(rating=5,comment="Helpful specialist"),self.url)
        self.post(self.url+f"/request/{rid}/feedback",dict(rating=2,comment="Duplicate"),self.url,400)
        self.sign("teacher");self.assertIn(b"Helpful specialist",self.c.get(self.url).data)

    def test_two_way_conflicts_and_cancel(self):
        self.example();p=self.period()
        pid=self.profile();self.slot("teacher",p)
        self.login("teacher")
        self.post("/classrooms",dict(name="Synthetic P4",level="Primary",academic_class="P4",subject="Mathematics",description=""),"/classrooms")
        room=Classroom.query.one().id
        s=datetime.fromisoformat(p["starts"]);e=datetime.fromisoformat(p["ends"])
        if s.date()!=e.date():
            self.skipTest("Synthetic period crosses midnight")
        fields=dict(room_id=room,title="Normal class",day=s.date().isoformat(),start_time=s.strftime("%H:%M"),end_time=e.strftime("%H:%M"),weeks=1)
        self.post("/timetable/create",fields,"/timetable")
        rid=self.request("Alpha Coord",p)
        self.assign(rid,pid,400)
        self.m["ScheduleEntry"].query.one().cancelled=True;db.session.commit()
        lid=self.assign(rid,pid)
        self.login("teacher");self.post("/timetable/create",fields,"/timetable",400)
        rid2=self.request("Beta Coord",p,topic="Other request")
        self.assign(rid2,pid,400)
        pid2=self.profile("other");self.slot("other",p)
        rid3=self.request("Alpha Coord",p,topic="Clashing school request")
        self.assign(rid3,pid2,400)
        self.login("admin");self.post(self.url+f"/request/{rid}/cancel",dict(confirm="yes"),self.url)
        self.sign("Alpha Learner")
        self.assertEqual(self.c.get(f"/partners/lessons/{lid}").status_code,404)
        self.assign(rid2,pid)

    def test_partner_teacher_grade_and_revocation(self):
        a,b=self.example()
        self.member(b,"Partner Teacher","teacher","P4");p=self.period()
        self.sign("Partner Teacher")
        self.post(self.url+"/profile",dict(grade="P5",subject="Mathematics",qualifications="Invalid class"),self.url,403)
        pid=self.profile("Partner Teacher");self.slot("Partner Teacher",p)
        rid=self.request("Alpha Coord",p)
        lid=self.assign(rid,pid)
        self.sign("Partner Teacher")
        self.assertIn(b"Fractions specialist",self.c.get(self.url).data)
        self.assertEqual(self.c.get(f"/partners/lessons/{lid}").status_code,404)
        self.post(self.url+f"/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/abc-defg-hij",confirm="yes"),self.url)
        self.login("admin")
        self.post(self.url+f"/profile/{pid}/review",dict(status="suspended",confirm="yes"),self.url)
        self.sign("Alpha Learner")
        self.assertEqual(self.c.get(f"/partners/lessons/{lid}").status_code,404)
        self.assertNotIn(b"Fractions specialist",self.c.get("/partners").data)

    def test_validation_and_csrf(self):
        a,b=self.example()
        self.sign("Alpha Coord")
        self.post(self.url+"/request",dict(**self.period(),grade="all",subject="Mathematics",topic="Invalid"),self.url,400)
        self.post(self.url+"/request",dict(**self.period(4),grade="P4",subject="Mathematics",topic="Too long"),self.url,400)
        self.assertEqual(self.c.post(self.url+"/request",data={}).status_code,400)
        self.sign("Alpha Learner")
        self.post(self.url+"/profile",dict(grade="P4",subject="Science",qualifications="Not a teacher"),"/partners",403)
        self.assertEqual(self.m["SpecialistProfile"].query.count(),0)
