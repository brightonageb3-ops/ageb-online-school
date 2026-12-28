"""Stage 21A synthetic regression: contingency, alerts, attendance and low-data access."""
import re
import unittest
from datetime import datetime, timedelta
from test_school import app, db, User, Classroom
import test_teacher_coordination as tc
from academic_planning import EAT
from school_partnerships import now


class DeliveryTest(unittest.TestCase):
    setUp=tc.CoordinationTest.setUp
    tearDown=tc.CoordinationTest.tearDown
    csrf=tc.CoordinationTest.csrf
    post=tc.CoordinationTest.post
    login=tc.CoordinationTest.login
    sign=tc.CoordinationTest.sign
    school=tc.CoordinationTest.school
    member=tc.CoordinationTest.member
    m=tc.CoordinationTest.m
    period=tc.CoordinationTest.period
    profile=tc.CoordinationTest.profile
    slot=tc.CoordinationTest.slot
    request=tc.CoordinationTest.request
    assign=tc.CoordinationTest.assign
    example=tc.CoordinationTest.example
    url="/partners/coordination"
    delivery="/partners/delivery"
    alerts="/partners/delivery/alerts"

    def booking(self, topic="Fractions delivery", offset=24, teacher="teacher"):
        p=self.period(offset=offset)
        pid=self.profile(teacher=teacher)
        self.slot(teacher,p)
        rid=self.request("Alpha Coord",p,topic=topic)
        lid=self.assign(rid,pid)
        return rid,lid,p,pid

    def revision(self,rid,params=""):
        r=self.c.get(f"{self.delivery}/{rid}/plan"+params)
        self.assertEqual(r.status_code,200,r.data[:500])
        match=re.search(rb'name="revision" value="([^"]+)"',r.data)
        self.assertIsNotNone(match,r.data[-1000:])
        return match[1].decode()

    def test_flag_replacement_alerts_and_revocation(self):
        self.example()
        rid,lid,p,pid=self.booking()
        other=self.profile("other")
        self.slot("other",p)
        self.login("teacher")
        self.post(f"{self.url}/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/abc-defg-hij",confirm="yes"),self.url)
        self.sign("Beta Learner")
        self.assertNotIn(b"Fractions delivery",self.c.get(self.alerts).data)
        self.sign("Wrong Class")
        self.assertNotIn(b"Fractions delivery",self.c.get(self.alerts).data)
        self.sign("Alpha Learner")
        r=self.c.get(self.alerts)
        self.assertIn(b"Fractions delivery",r.data)
        key=re.search(rb'name="key" value="([^"]+)"',r.data)[1].decode()
        self.post(self.alerts+"/read",dict(action="one",key=key),self.alerts)
        self.assertIn(b"Read",self.c.get(self.alerts).data)
        self.sign("Beta Learner")
        self.post(self.alerts+"/read",dict(action="one",key=key),self.alerts,404)
        self.login("teacher")
        self.assertIn(b"Report unavailability",self.c.get(self.delivery).data)
        self.post(f"{self.delivery}/{rid}/unavailable",dict(reason="Unavailable",confirm="yes"),self.delivery)
        self.assertIsNone(db.session.get(self.m["PartnerLesson"],lid).meeting_url)
        self.sign("Alpha Learner")
        self.assertIn(b"Teacher needs assistance",self.c.get(self.alerts).data)
        self.assertEqual(self.c.get(f"/partners/lessons/{lid}/lite").status_code,404)
        self.login("admin")
        self.assertIn(b"Needs attention",self.c.get(self.delivery).data)
        rev=self.revision(rid)
        self.post(f"{self.delivery}/{rid}/plan",dict(**p,profile_id=pid,confirm="yes",revision=rev),self.delivery+f"/{rid}/plan",400)
        self.post(f"{self.delivery}/{rid}/plan",dict(**p,profile_id=other,confirm="yes",revision=rev),self.delivery+f"/{rid}/plan")
        assignment=db.session.get(self.m["SpecialistAssignment"],rid)
        self.assertEqual(assignment.teacher_id,self.ids["other"])
        self.assertIsNotNone(db.session.get(self.m["DeliveryIssue"],rid).resolved)
        self.assertIsNone(assignment.lesson.meeting_url)
        self.login("teacher")
        self.assertIn(b"You are no longer assigned",self.c.get("/notifications").data)
        self.post(f"{self.url}/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/abc-defg-hij",confirm="yes"),self.url,404)
        self.login("other")
        self.post(f"{self.url}/request/{rid}/meeting",dict(meeting_url="https://meet.google.com/xyz-abcd-efg",notes="New fractions notes",confirm="yes"),self.url)
        self.sign("Alpha Learner")
        self.assertIn(b"Replacement teacher assigned",self.c.get(self.alerts).data)
        r=self.c.get(f"/partners/lessons/{lid}/lite")
        self.assertEqual(r.status_code,200)
        self.assertIn(b"New fractions notes",r.data)
        self.assertNotIn(b"https://meet.google.com/xyz-abcd-efg",r.data)
        self.assertNotIn(b"<script",r.data)
        self.assertNotIn(b"<img",r.data)
        self.assertIn("no-store",r.headers["Cache-Control"])

    def test_reschedule_and_preserve_progress(self):
        self.example()
        rid,lid,p,pid=self.booking()
        later=self.period(offset=48)
        self.slot("teacher",later)
        self.login("admin")
        from urllib.parse import urlencode
        rev=self.revision(rid,"?"+urlencode(later))
        self.post(f"{self.delivery}/{rid}/plan",dict(**later,profile_id=pid,confirm="yes",revision=rev),self.delivery+f"/{rid}/plan")
        b=db.session.get(self.m["SpecialistRequest"],rid);lesson=db.session.get(self.m["PartnerLesson"],lid)
        self.assertEqual((b.starts,b.ends),(lesson.starts,lesson.ends))
        self.assertEqual(b.starts.replace(tzinfo=__import__("datetime").timezone.utc).astimezone(EAT).strftime("%Y-%m-%dT%H:%M"),later["starts"])
        self.sign("Alpha Learner")
        self.assertIn(b"Lesson rescheduled",self.c.get(self.alerts).data)
        path=f"/partners/lessons/{lid}"
        self.post(path+"/complete",dict(reviewed="yes"),path)
        self.login("admin")
        self.assertEqual(self.c.get(f"{self.delivery}/{rid}/plan").status_code,400)
        self.post(f"{self.url}/request/{rid}/cancel",dict(confirm="yes"),self.url)
        self.sign("Alpha Learner")
        self.assertIn(b"Lesson cancelled",self.c.get(self.alerts).data)
        self.assertEqual(self.c.get(path+"/lite").status_code,404)

    def test_partner_attendance_scope(self):
        self.example()
        rid,lid,p,pid=self.booking()
        mark=f"{self.delivery}/{rid}/attendance"
        self.sign("Alpha Coord")
        self.assertEqual(self.c.get(mark).status_code,400)
        self.login("teacher")
        b=db.session.get(self.m["SpecialistRequest"],rid)
        l=db.session.get(self.m["PartnerLesson"],lid)
        b.starts=l.starts=now()-timedelta(hours=2)
        b.ends=l.ends=now()-timedelta(hours=1)
        db.session.commit()
        self.post(f"{self.url}/request/{rid}/delivered",dict(confirm="yes"),self.url)
        self.assertEqual(self.c.get(mark).status_code,403)
        self.sign("Beta Coord");self.assertEqual(self.c.get(mark).status_code,404)
        self.sign("Alpha Coord")
        r=self.c.get(mark)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"Alpha Learner",r.data)
        self.assertNotIn(b"Wrong Class",r.data)
        self.assertNotIn(b"Beta Learner",r.data)
        uid=User.query.filter_by(email="alphalearner@example.com").one().id
        victim=User.query.filter_by(email="betalearner@example.com").one().id
        self.post(mark,dict(learner_id=victim,status="Absent",confirm="yes"),mark,404)
        self.post(mark,dict(learner_id=uid,status="Late",confirm="yes"),mark)
        self.post(mark,dict(learner_id=uid,status="Present",confirm="yes"),mark)
        self.assertEqual(self.m["PartnerLessonAttendance"].query.count(),1)
        self.sign("Alpha Learner")
        r=self.c.get(self.delivery+"/my-attendance")
        self.assertIn(b"Fractions delivery",r.data);self.assertIn(b"Present",r.data)
        self.sign("Beta Learner")
        self.assertNotIn(b"Fractions delivery",self.c.get(self.delivery+"/my-attendance").data)
        self.login("teacher")
        r=self.c.get(self.delivery)
        self.assertIn(b"Present: 1",r.data)
        self.assertNotIn(b"Alpha Learner",r.data)

    def test_regular_attendance_and_parent_isolation(self):
        self.login("teacher")
        self.post("/classrooms",dict(name="P4 Period",level="Primary",academic_class="P4",subject="Math",description=""),"/classrooms")
        room=Classroom.query.one()
        uid=self.ids["learner"];victim=self.ids["second"]
        for u,grade in [(uid,"P4"),(victim,"P5")]:
            db.session.add(self.m["LearnerClass"](user_id=u,confirmed=grade))
            db.session.add(self.m["Enrollment"](room_id=room.id,learner_id=u))
        db.session.add(self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=uid))
        db.session.add(self.m["ParentLink"](parent_id=self.ids["otherparent"],learner_id=victim))
        from datetime import time
        entry=self.m["ScheduleEntry"](room_id=room.id,title="Past period",day=datetime.now(EAT).date()-timedelta(days=1),
                              start_time=time(9),end_time=time(10))
        db.session.add(entry);db.session.commit()
        sid=entry.id;rid=room.id
        mark=f"/timetable/{sid}/attendance"
        self.assertIn(b"Past period",self.c.get("/lesson-attendance").data)
        self.post(mark,dict(learner_id=victim,status="Absent",confirm="yes"),mark,404)
        self.post(mark,dict(learner_id=uid,status="Late",confirm="yes"),mark)
        self.post(mark,dict(learner_id=uid,status="Present",confirm="yes"),mark)
        self.assertEqual(self.m["ScheduledLessonAttendance"].query.count(),1)
        self.post(f"/classrooms/{rid}/lesson",dict(title="Low data topic",notes="Private simple notes"),f"/classrooms/{rid}")
        lid=self.m["Lesson"].query.one().id
        self.login("other");self.assertEqual(self.c.get(mark).status_code,403)
        self.assertEqual(self.c.get(f"/lessons/{lid}/lite").status_code,403)
        self.login("learner")
        self.assertIn(b"Past period",self.c.get("/lesson-attendance").data)
        response=self.c.get(f"/lessons/{lid}/lite")
        self.assertIn(b"Private simple notes",response.data);self.assertNotIn(b"<script",response.data)
        self.login("parent")
        self.assertIn(b"Past period",self.c.get(f"/lesson-attendance?child={uid}").data)
        self.assertEqual(self.c.get(f"/lesson-attendance?child={victim}").status_code,403)
        self.login("otherparent")
        self.assertNotIn(b"Past period",self.c.get("/lesson-attendance").data)
        self.assertEqual(self.c.get(f"/lesson-attendance?child={uid}").status_code,403)

    def test_join_window_and_csrf(self):
        self.example()
        rid,lid,p,pid=self.booking()
        self.login("admin")
        self.assertEqual(self.c.post(f"{self.delivery}/{rid}/plan",data={}).status_code,400)
        b=db.session.get(self.m["SpecialistRequest"],rid);l=db.session.get(self.m["PartnerLesson"],lid)
        b.starts=l.starts=now()+timedelta(minutes=5);b.ends=l.ends=now()+timedelta(minutes=50);db.session.commit()
        self.assertEqual(self.c.get(f"{self.delivery}/{rid}/plan").status_code,400)
