"""Stage 21C synthetic tests: advisory evidence, reviewed privacy and scope."""
import unittest
from datetime import datetime,time,timedelta
from test_school import app,db,User,Classroom
from academic_planning import EAT,local_today
from school_partnerships import now
import test_teacher_coordination as tc

class LearnerSupportTest(unittest.TestCase):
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
    base="/learner-support"
    url="/partners/coordination"

    def room(self, grade="P4", name="P4 maths", learners=True):
        self.login("teacher")
        self.post("/classrooms",dict(name=name,level="Primary",academic_class=grade,subject="Mathematics",
                    description="Synthetic classroom"),"/classrooms")
        rid=Classroom.query.filter_by(name=name).one().id
        if learners:
            for who,g in [("learner",grade),("second","P5")]:
                uid=self.ids[who]
                if not db.session.get(self.m["LearnerClass"],uid):
                    db.session.add(self.m["LearnerClass"](user_id=uid,confirmed=g))
                db.session.add(self.m["Enrollment"](room_id=rid,learner_id=uid))
            db.session.add(self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.ids["learner"]))
            db.session.add(self.m["ParentLink"](parent_id=self.ids["otherparent"],learner_id=self.ids["second"]))
            db.session.commit()
        return rid

    def data(self, **overrides):
        fields=dict(focus="Fractions support",goal="Explain equivalent fractions using diagrams",revision="Review fraction strips",
                    steps="Guided practice with teacher",family_message="We will practise together.",private_note="PRIVATE ACADEMIC NOTE",
                    review_due=(local_today()+timedelta(days=7)).isoformat(),
                    session_at=(datetime.now(EAT)+timedelta(days=2)).strftime("%Y-%m-%dT%H:%M"),session_details="Arrange supervised online support.")
        fields.update(overrides);return fields

    def new_url(self,uid,room=None,school=None,grade="P4"):
        return f"{self.base}/new/{uid}?room={room}" if room else f"{self.base}/new/{uid}?school={school}&grade={grade}"

    def create(self,uid,room=None,school=None,grade="P4",**values):
        u=self.new_url(uid,room,school,grade)
        self.post(u,self.data(**values),u)
        return self.m["SupportPlan"].query.order_by(self.m["SupportPlan"].id.desc()).first().id

    def publish(self,pid,**values):
        p=f"{self.base}/{pid}"
        self.post(p+"/update",dict(self.data(**values),action="publish",confirm="yes"),p)

    def assessment(self,rid,uid,title,days,mark,total=100,kind="Examination",release=None):
        a=self.m["Assessment"](room_id=rid,kind=kind,title=title,questions="Sample",total=total,due=local_today()-timedelta(days=days))
        db.session.add(a);db.session.flush()
        if kind=="Timed exam":
            db.session.add(self.m["TimedExam"](assessment_id=a.id,opens_at=now()-timedelta(days=2),
                closes_at=now()-timedelta(days=1),duration_minutes=20,released_at=release))
        db.session.add(self.m["Submission"](assessment_id=a.id,learner_id=uid,answer="Sample",mark=mark,submitted=now()))
        db.session.commit()

    def test_evidence_and_exact_class_scope(self):
        rid=self.room(); uid=self.ids["learner"]; other=self.ids["second"]
        for title,day,mark in [("Recent fractions",2,30),("Recent numbers",3,40),("Prior strong A",35,85),("Prior strong B",40,90),
                               ("Pending",5,None),("Invalid mark",6,200),("Future",-5,0)]:
            self.assessment(rid,uid,title,day,mark)
        self.assessment(rid,uid,"UNRELEASED EXAM",4,0,kind="Timed exam")
        self.assessment(rid,other,"Other class",5,0)
        for i in range(4):
            day=local_today()-timedelta(days=i+1)
            row=self.m["ScheduleEntry"](room_id=rid,title=f"Period {i}",day=day,start_time=time(9),end_time=time(10),cancelled=i==3)
            db.session.add(row);db.session.flush()
            db.session.add(self.m["ScheduledLessonAttendance"](schedule_id=row.id,learner_id=uid,status="Absent" if i!=2 else "Excused",
                                                            recorded_by=self.ids["teacher"]))
        db.session.commit()
        page=self.c.get(f"{self.base}?room={rid}")
        self.assertEqual(page.status_code,200,page.data[:300])
        self.assertIn(b"35.0%",page.data);self.assertIn(b"-52.5",page.data)
        self.assertIn(b"Review a decline",page.data);self.assertIn(b"Check in about recorded absences",page.data)
        self.assertIn(b"2 / 3 recorded",page.data)
        self.assertNotIn(b"Other class",page.data)
        path=self.new_url(uid,room=rid);reply=self.c.get(path)
        self.assertIn(b"Recent fractions",reply.data);self.assertNotIn(b"UNRELEASED EXAM",reply.data)
        self.assertEqual(self.c.get(self.new_url(other,room=rid)).status_code,404)
        self.login("other")
        self.assertEqual(self.c.get(f"{self.base}?room={rid}").status_code,403)
        self.assertEqual(self.c.get(path).status_code,403)

    def test_sparse_and_strength_are_not_failure(self):
        rid=self.room();uid=self.ids["learner"]
        self.assessment(rid,uid,"One low result",2,30)
        r=self.c.get(f"{self.base}?room={rid}");self.assertNotIn(b"Review recent learning results",r.data)
        self.assertIn(b"No current rule-based prompt",r.data)
        self.assessment(rid,uid,"Strong work 1",3,100)
        self.assessment(rid,uid,"Strong work 2",4,100)
        self.assessment(rid,uid,"Strong work 3",5,100)
        r=self.c.get(self.new_url(uid,room=rid))
        self.assertIn(b"Recent results suggest a strength",r.data)
        self.assertIn(b"Recent successful work",r.data)
        self.assertNotIn(b"Check in about recorded absences.",r.data)

    def test_publish_review_notification_and_withdrawal(self):
        rid=self.room();uid=self.ids["learner"];pid=self.create(uid,room=rid);p=f"{self.base}/{pid}"
        self.login("learner");self.assertEqual(self.c.get(p).status_code,404)
        self.assertNotIn(b"Learning support plan updated",self.c.get("/notifications?category=support").data)
        self.login("teacher");self.publish(pid)
        self.login("learner");r=self.c.get(p)
        self.assertEqual(r.status_code,200);self.assertIn(b"Fractions support",r.data);self.assertNotIn(b"PRIVATE ACADEMIC NOTE",r.data)
        self.assertNotIn(b"Learning evidence",r.data);self.assertIn(b"Proposed session",r.data)
        self.assertIn(b"Learning support plan updated",self.c.get("/notifications?category=support").data)
        self.login("parent");self.assertIn(b"We will practise together.",self.c.get(p).data)
        self.assertIn(b"Learning support plan updated",self.c.get("/notifications?category=support").data)
        self.login("otherparent");self.assertEqual(self.c.get(p).status_code,404)
        self.assertNotIn(b"Learning support plan updated",self.c.get("/notifications?category=support").data)
        self.login("teacher")
        fields=dict(observation="PRIVATE FOLLOW UP",shared="Good effort this week",review_due=(local_today()+timedelta(days=7)).isoformat(),confirm="yes")
        self.post(p+"/review",fields,p,400)
        self.post(p+"/review",dict(fields,share="yes"),p)
        self.login("parent");r=self.c.get(p);self.assertIn(b"Good effort this week",r.data);self.assertNotIn(b"PRIVATE FOLLOW UP",r.data)
        self.login("teacher")
        self.post(p+"/update",dict(action="close",confirm="yes"),p)
        self.login("parent");self.assertIn(b"Closed",self.c.get(p).data)
        self.login("teacher")
        self.post(p+"/update",dict(action="withdraw",confirm="yes"),p)
        self.login("parent");self.assertEqual(self.c.get(p).status_code,404)
        self.assertNotIn(b"Learning support plan updated",self.c.get("/notifications?category=support").data)
        self.login("teacher")
        self.post(p+"/update",dict(action="reopen",confirm="yes"),p)
        self.publish(pid)
        self.login("admin");db.session.query(self.m["ParentLink"]).filter_by(parent_id=self.ids["parent"],learner_id=uid).delete();db.session.commit()
        self.login("parent");self.assertEqual(self.c.get(p).status_code,404)

    def test_partner_isolation_and_practice(self):
        a,b=self.example()
        uid=User.query.filter_by(email="alphalearner@example.com").one().id
        victim=User.query.filter_by(email="betalearner@example.com").one().id
        self.member(a,"P4 teacher","teacher","P4");self.member(a,"P5 teacher","teacher","P5")
        for title,score in [("Practice fractions",1),("Practice addition",0)]:
            lesson=self.m["PartnerLesson"](title=title,subject="Mathematics",grade="P4",host="School",starts=now()-timedelta(hours=2),
                       ends=now()-timedelta(hours=1),notes="Sample",created_by=self.ids["admin"])
            db.session.add(lesson);db.session.flush()
            db.session.add(self.m["PartnerGrant"](school_id=a,lesson_id=lesson.id))
            db.session.add(self.m["PartnerProgress"](lesson_id=lesson.id,user_id=uid,completed_at=now(),quiz_score=score,quiz_total=4))
        db.session.commit()
        self.sign("Alpha Coord");r=self.c.get(f"{self.base}?school={a}&grade=P4")
        self.assertIn(b"12.5%",r.data);self.assertNotIn(b"Beta Learner",r.data)
        self.assertEqual(self.c.get(self.new_url(victim,school=a)).status_code,404)
        pid=self.create(uid,school=a);p=f"{self.base}/{pid}"
        self.sign("Beta Coord");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("P5 teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("P4 teacher");self.assertIn(b"Practice fractions",self.c.get(p).data)
        self.publish(pid)
        self.login("teacher");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Learner");self.assertIn(b"Fractions support",self.c.get(p).data)
        self.assertNotIn(b"PRIVATE ACADEMIC NOTE",self.c.get(p).data)
        self.assertEqual(self.c.get("/notifications").status_code,403)
        self.sign("Beta Learner");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Coord");self.post(f"/partners/schools/{a}/members/{uid}/class",dict(grade="P5",confirm="yes"),f"/partners/schools/{a}")
        self.sign("Alpha Learner");self.assertEqual(self.c.get(p).status_code,404)

    def test_approved_curriculum_scope_and_private_followup(self):
        from test_curriculum_planning import CurriculumTest
        rid=self.room();uid=self.ids["learner"]
        other=self.room("P5","P5 other",learners=False)
        def add_curriculum(room):
            self.login("teacher")
            self.post("/curriculum/create",dict(**CurriculumTest.term(self),room_id=room),"/curriculum")
            cp=self.m["CurriculumPlan"].query.filter_by(room_id=room).one().id
            path=f"/curriculum/{cp}"
            self.post(path+"/topics",dict(week=1,title="Equivalent fractions",subtopic="Denominators",
                      objectives="Explain fractions",activities="Practice",materials="Models",assessment="Check"),path)
            tid=self.m["CurriculumTopic"].query.filter_by(plan_id=cp).one().id
            self.post(path+"/review",dict(action="submit",confirm="yes"),path)
            self.login("admin")
            self.post(path+"/review",dict(action="approve",confirm="yes"),path)
            return cp,tid
        cp,topic=add_curriculum(rid);_,wrong=add_curriculum(other)
        self.login("teacher")
        u=self.new_url(uid,room=rid)
        self.post(u,self.data(topic_id=wrong),u,400)
        pid=self.create(uid,room=rid,topic_id=topic)
        self.publish(pid,topic_id=topic)
        p=f"{self.base}/{pid}"
        before=db.session.get(self.m["SupportPlan"],pid).published
        self.post(p+"/review",dict(observation="PRIVATE non-shared review",review_due=local_today().isoformat(),
                                  confirm="yes"),p)
        self.assertEqual(db.session.get(self.m["SupportPlan"],pid).published,before)
        self.login("learner")
        page=self.c.get(p)
        self.assertIn(b"Equivalent fractions",page.data)
        self.assertNotIn(b"PRIVATE non-shared review",page.data)
        self.login("admin")
        path=f"/curriculum/{cp}"
        self.post(path+"/review",dict(action="revise",review_notes="Update objectives",confirm="yes"),path)
        self.login("learner");self.assertNotIn(b"Equivalent fractions",self.c.get(p).data)
        self.login("teacher")
        self.post(path+"/topics",dict(topic_id=topic,action="delete",confirm="yes"),path)
        self.assertIsNone(db.session.get(self.m["SupportPlan"],pid).topic_id)
        self.assertIsNotNone(db.session.get(self.m["SupportPlan"],pid))

    def test_delete_support_history_and_csrf(self):
        rid=self.room();uid=self.ids["learner"];pid=self.create(uid,room=rid);p=f"{self.base}/{pid}"
        self.assertEqual(self.c.post(p+"/update",data={}).status_code,400)
        self.publish(pid)
        self.post(p+"/review",dict(observation="Reviewed work",review_due=local_today().isoformat(),confirm="yes"),p)
        self.login("learner")
        self.post(p+"/update",dict(action="close",confirm="yes"),p,403)
        self.login("admin")
        row=db.session.get(User,uid);row.active=False;db.session.commit()
        path=f"/admin/learners/{uid}/delete"
        self.post(path,dict(confirm="DELETE"),path)
        self.assertIsNone(db.session.get(self.m["SupportPlan"],pid))
        self.assertEqual(self.m["SupportReview"].query.count(),0)
