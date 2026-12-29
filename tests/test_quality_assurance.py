"""Synthetic Stage 21D tests — role and school isolation, feedback privacy and evidence."""
import json
import unittest
from datetime import time,timedelta
from test_school import app,db,User,Classroom
from academic_planning import local_today
from school_partnerships import now
import test_teacher_coordination as tc

class QualityTest(unittest.TestCase):
    setUp=tc.CoordinationTest.setUp
    tearDown=tc.CoordinationTest.tearDown
    csrf=tc.CoordinationTest.csrf
    post=tc.CoordinationTest.post
    login=tc.CoordinationTest.login
    sign=tc.CoordinationTest.sign
    school=tc.CoordinationTest.school
    member=tc.CoordinationTest.member
    m=tc.CoordinationTest.m
    example=tc.CoordinationTest.example
    base="/quality-assurance"
    url="/partners/coordination"

    def room(self,grade="P4",name="Quality maths"):
        self.login("teacher")
        self.post("/classrooms",dict(name=name,level="Primary",academic_class=grade,subject="Mathematics",description="Synthetic"),"/classrooms")
        return Classroom.query.filter_by(name=name).one().id

    def enroll(self,rid,who,grade="P4"):
        user=User.query.filter_by(email=who+"@example.com").first()
        if not user:
            user=User(email=who+"@example.com",full_name=who.title(),role="learner",approved=True,active=True)
            user.set_password("TestPassword!123");db.session.add(user);db.session.flush()
        if not db.session.get(self.m["LearnerClass"],user.id):
            db.session.add(self.m["LearnerClass"](user_id=user.id,confirmed=grade))
        db.session.add(self.m["Enrollment"](room_id=rid,learner_id=user.id));db.session.commit()
        return user.id

    def create(self,room=None,school=None,grade="P4",feedback=False,**overrides):
        day=local_today();d=dict(title="PRIVATE Teaching quality review",starts=(day-timedelta(days=30)).isoformat(),
                                 ends=day.isoformat(),confirm="yes")
        d.update(dict(room=room) if room else dict(school=school,grade=grade))
        if feedback:d["feedback_until"]=day.isoformat()
        d.update(overrides)
        self.post(self.base+"/create",d,self.base)
        return self.m["QualityReview"].query.order_by(self.m["QualityReview"].id.desc()).first().id

    def ratings(self,action="submit",**overrides):
        d=dict(preparation=3,delivery=2,curriculum=1,assessment=0,inclusion=2,strengths="Good preparation",
               evidence_notes="PRIVATE classroom observation",recommendation="Review formative assessment",confirm="yes",action=action)
        d.update(overrides);return d

    def submit(self,rid):
        p=f"{self.base}/{rid}";self.post(p+"/review",self.ratings(),p)

    def approve(self,rid):
        self.login("admin");p=f"{self.base}/{rid}";self.post(p+"/review",dict(action="approve",confirm="yes"),p)

    def close_feedback(self,rid):
        db.session.get(self.m["QualityReview"],rid).feedback_until=local_today()-timedelta(days=1);db.session.commit()

    def test_review_and_actions(self):
        room=self.room();rid=self.create(room=room);p=f"{self.base}/{rid}"
        self.assertEqual(self.c.get(p).status_code,200)
        self.post(p+"/review",self.ratings(preparation=9),p,400)
        self.post(p+"/review",dict(action="approve",confirm="yes"),p,400)
        self.post(p+"/actions",dict(title="Review lesson plan",steps="Document practice activities",responsible="Class teacher",
                                    due=local_today().isoformat(),confirm="yes"),p)
        a=self.m["QualityAction"].query.one().id
        self.submit(rid)
        self.login("other");self.assertEqual(self.c.get(p).status_code,404)
        self.login("learner");self.assertEqual(self.c.get(p).status_code,403)
        self.login("parent");self.assertEqual(self.c.get(self.base).status_code,403)
        self.login("admin");self.post(p+"/review",dict(action="return",admin_note="Add evidence",confirm="yes"),p)
        self.login("teacher");self.assertIn(b"Add evidence",self.c.get(p).data);self.submit(rid)
        self.approve(rid)
        self.login("teacher");self.assertIn(b"Approved evidence snapshot",self.c.get(p).data)
        self.post(p+"/review",self.ratings(action="save"),p,400)
        path=f"{p}/actions/{a}"
        self.post(path,dict(action="progress",progress="Drafted lesson",confirm="yes"),p)
        self.post(path,dict(action="complete",progress="Delivered new practice task",confirm="yes"),p)
        self.post(path,dict(action="verify",verification="Reviewed",confirm="yes"),p,400)
        self.login("admin");self.post(path,dict(action="verify",verification="Reviewed evidence",confirm="yes"),p)
        self.assertEqual(self.m["QualityAction"].query.one().status,"verified")
        self.post(path,dict(action="reopen",verification="Check next activity",confirm="yes"),p)
        self.assertEqual(self.m["QualityAction"].query.one().status,"in_progress")

    def test_feedback_scope_threshold_and_snapshot(self):
        room=self.room();rid=self.create(room=room,feedback=True);p=f"{self.base}/{rid}";fb=p+"/feedback"
        self.enroll(room,"learner");self.enroll(room,"second","P5")
        for i in range(1,5):self.enroll(room,f"sample{i}")
        self.login("second");self.assertEqual(self.c.get(fb).status_code,404)
        self.assertNotIn(b"Give feedback",self.c.get(self.base).data)
        self.login("learner")
        page=self.c.get(fb);self.assertEqual(page.status_code,200)
        self.assertNotIn(b"PRIVATE Teaching quality review",page.data)
        self.assertEqual(self.c.post(fb,data={}).status_code,400)
        self.post(fb,dict(clarity=3,practice=0,support=2,confirm="yes"),fb)
        self.post(fb,dict(clarity=3,practice=3,support=2,confirm="yes"),fb,400)
        for i in range(1,5):
            self.login(f"sample{i}")
            self.post(fb,dict(clarity=3,practice=3,support=2,confirm="yes"),fb)
        self.login("teacher");page=self.c.get(p)
        self.assertNotIn(b"100%",page.data);self.assertNotIn(b"Sample1",page.data)
        self.submit(rid)
        self.login("admin");self.post(p+"/review",dict(action="approve",confirm="yes"),p,400)
        self.close_feedback(rid);self.approve(rid)
        response=self.c.get(p);self.assertIn(b"100%",response.data);self.assertIn(b"Withheld",response.data)
        self.assertNotIn(b"Sample1",response.data)
        data=json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)["feedback"]
        self.assertEqual(data["questions"]["clarity"],dict(responded=5,usually=100))
        self.assertIsNone(data["questions"]["practice"])
        self.assertEqual(data["questions"]["support"],dict(responded=5,usually=0))
        self.login("learner");self.assertEqual(self.c.get(fb).status_code,404)
        self.login("admin");u=db.session.get(User,self.ids["learner"]);u.active=False;db.session.commit()
        delete=f"/admin/learners/{u.id}/delete";self.post(delete,dict(confirm="DELETE"),delete)
        self.assertEqual(self.m["QualityFeedback"].query.count(),4)
        # Reviewed anonymous aggregate stays frozen; no raw member identifiers in that snapshot.
        self.assertEqual(json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)["feedback"],data)

    def test_small_sample_and_no_missing_as_failure(self):
        room=self.room();rid=self.create(room=room,feedback=True);p=f"{self.base}/{rid}"
        self.enroll(room,"learner")
        self.login("learner");self.post(p+"/feedback",dict(clarity=3,practice=3,support=3,confirm="yes"),p+"/feedback")
        self.login("teacher");self.submit(rid);self.close_feedback(rid);self.approve(rid)
        page=self.c.get(p);self.assertIn(b"Results withheld",page.data);self.assertNotIn(b"100%",page.data)
        snap=json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)
        self.assertEqual(snap["periods"],0);self.assertEqual(snap["recorded"],0)
        self.assertEqual(snap["feedback"],{"available":False})

    def test_evidence_snapshot_and_scope(self):
        room=self.room();other=self.room("P5","Other classroom");uid=self.enroll(room,"learner")
        day=local_today()-timedelta(days=1)
        for rm,when,cancelled in [(room,day,False),(room,day,False),(room,day,True),(other,day,False),(room,local_today()+timedelta(days=1),False)]:
            row=self.m["ScheduleEntry"](room_id=rm,title="Period",day=when,start_time=time(9),end_time=time(10),cancelled=cancelled)
            db.session.add(row);db.session.flush()
            if rm==room and when==day and not cancelled and not self.m["ScheduledLessonAttendance"].query.count():
                db.session.add(self.m["ScheduledLessonAttendance"](schedule_id=row.id,learner_id=uid,status="Present",recorded_by=self.ids["teacher"]))
        cp=self.m["CurriculumPlan"](room_id=room,grade="P4",subject="Mathematics",subject_key="mathematics",year=day.year,
                  term=2,starts=day-timedelta(days=30),ends=day+timedelta(days=30),source="Synthetic",status="approved")
        db.session.add(cp);db.session.flush()
        for mark in (now()-timedelta(hours=2),None):
            db.session.add(self.m["CurriculumTopic"](plan_id=cp.id,week=1,title="Fractions",objectives="Practice",activities="Notes",assessment="Check",covered_at=mark))
        db.session.commit()
        rid=self.create(room=room);p=f"{self.base}/{rid}"
        self.submit(rid);self.approve(rid)
        snap=json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)
        self.assertEqual((snap["periods"],snap["cancelled"],snap["recorded"],snap["plans"],snap["topics"],snap["covered"]),(2,1,1,1,2,1))
        self.assertEqual(snap["delivery"],None)
        self.assertIn(b"Review periods with no recorded attendance",self.c.get(p).data)
        self.login("teacher")
        self.post(self.base+"/create",dict(room=room,title="Duplicate",starts=(local_today()-timedelta(days=30)).isoformat(),ends=local_today().isoformat(),confirm="yes"),self.base,400)

    def test_close_feedback_and_correct_published_review(self):
        room=self.room();rid=self.create(room=room,feedback=True);p=f"{self.base}/{rid}"
        self.enroll(room,"learner")
        self.post(p+"/review",dict(action="close_feedback",confirm="yes"),p)
        self.login("learner");self.assertEqual(self.c.get(p+"/feedback").status_code,404)
        self.login("teacher");self.submit(rid);self.approve(rid)
        original=json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)["feedback"]
        self.post(p+"/review",dict(action="revise",admin_note="Correct observation",confirm="yes"),p)
        self.assertEqual(db.session.get(self.m["QualityReview"],rid).status,"draft")
        self.login("learner");self.assertEqual(self.c.get(p+"/feedback").status_code,404)
        self.login("teacher");self.assertIn(b"Correct observation",self.c.get(p).data)
        self.submit(rid);self.approve(rid)
        self.assertEqual(json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)["feedback"],original)

    def test_partner_delivery_evidence(self):
        a,b=self.example()
        uid=User.query.filter_by(email="alphalearner@example.com").one().id
        teacher=self.ids["teacher"]
        self.login("admin")
        profile=self.m["SpecialistProfile"](teacher_id=teacher,subject="Mathematics",grade="P4",qualifications="Test",status="verified")
        db.session.add(profile);db.session.flush()
        for sid,grade,status,delivery in [(a,"P4","assigned","delivered"),(a,"P4","assigned","scheduled"),
                                            (a,"P4","cancelled","cancelled"),(a,"P5","assigned","delivered"),(b,"P4","assigned","delivered")]:
            start=now()-timedelta(hours=4);end=now()-timedelta(hours=3)
            booking=self.m["SpecialistRequest"](school_id=sid,requested_by=teacher,subject="Mathematics",grade=grade,topic="Synthetic",
                                                starts=start,ends=end,status=status)
            lesson=self.m["PartnerLesson"](title="Synthetic",subject="Mathematics",grade=grade,host="Test",
                                           starts=start,ends=end,notes="Test",created_by=teacher)
            db.session.add_all([booking,lesson]);db.session.flush()
            db.session.add(self.m["SpecialistAssignment"](request_id=booking.id,profile_id=profile.id,teacher_id=teacher,lesson_id=lesson.id,status=delivery))
            if sid==a and grade=="P4" and delivery=="delivered":
                db.session.add(self.m["PartnerLessonAttendance"](request_id=booking.id,learner_id=uid,status="Present",recorded_by=teacher))
        db.session.commit()
        rid=self.create(school=a);self.submit(rid);self.approve(rid)
        snap=json.loads(db.session.get(self.m["QualityReview"],rid).snapshot)
        self.assertEqual((snap["periods"],snap["cancelled"],snap["delivery"],snap["recorded"]),(2,1,1,1))

    def test_partner_isolation(self):
        a,b=self.example();self.member(a,"Alpha teacher","teacher","P4");self.member(a,"Wrong teacher","teacher","P5")
        self.sign("Alpha Coord")
        rid=self.create(school=a,feedback=True);p=f"{self.base}/{rid}"
        self.sign("Beta Coord");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Learner");self.assertIn(b"Give feedback",self.c.get(self.base).data)
        self.post(p+"/feedback",dict(clarity=3,practice=2,support=2,confirm="yes"),p+"/feedback")
        self.sign("Wrong Class");self.assertEqual(self.c.get(p+"/feedback").status_code,404)
        self.sign("Beta Learner");self.assertEqual(self.c.get(p+"/feedback").status_code,404)
        self.sign("Alpha teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Coord");self.submit(rid);self.close_feedback(rid);self.approve(rid)
        self.sign("Alpha teacher");self.assertEqual(self.c.get(p).status_code,200)
        self.post(p+"/actions",dict(title="Not authorized",confirm="yes"),self.base,403)
        self.sign("Wrong teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.login("teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.login("admin");self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),"/admin/partnerships")
        self.sign("Alpha Coord");self.assertEqual(self.c.get(p).status_code,403)
        self.login("admin");self.assertEqual(self.c.get(p).status_code,200)
        self.post(p+"/actions",dict(title="Blocked",confirm="yes"),p,403)
