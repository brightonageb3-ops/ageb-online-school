"""Stage 21B, with synthetic users, class isolation and curriculum evidence."""
import unittest
from datetime import datetime, time, timedelta
from test_school import app, db, User, Classroom
from academic_planning import EAT, local_today
from school_partnerships import now
import test_teacher_coordination as tc

class CurriculumTest(unittest.TestCase):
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
    base="/curriculum"

    def room(self, grade="P4", name="P4 maths"):
        self.login("teacher")
        self.post("/classrooms",dict(name=name,level="Primary",academic_class=grade,subject="Mathematics",
                    description="Synthetic classroom"),"/classrooms")
        return Classroom.query.filter_by(name=name).one().id

    def term(self):
        day=local_today()
        # Stable over New Year: use a term wholly in the local year.
        return dict(year=day.year,term=3,starts=max(day.replace(month=1,day=1),day-timedelta(days=30)).isoformat(),
                    ends=min(day.replace(month=12,day=31),day+timedelta(days=30)).isoformat(),source="School-approved syllabus draft")

    def plan(self, **scope):
        self.post(self.base+"/create",dict(**self.term(),**scope),self.base)
        return self.m["CurriculumPlan"].query.order_by(self.m["CurriculumPlan"].id.desc()).first().id

    def topic(self,pid,title="Equivalent fractions",**overrides):
        fields=dict(week=1,title=title,subtopic="Common denominators",objectives="Explain equivalent fractions",
                    activities="Show a model and guide practice",materials="Fraction strips",assessment="PRIVATE STAFF CHECK")
        fields.update(overrides)
        self.post(f"{self.base}/{pid}/topics",fields,f"{self.base}/{pid}")
        return self.m["CurriculumTopic"].query.order_by(self.m["CurriculumTopic"].id.desc()).first().id

    def submit(self,pid):
        p=f"{self.base}/{pid}"
        self.post(p+"/review",dict(action="submit",confirm="yes"),p)

    def approve(self,pid):
        self.login("admin")
        p=f"{self.base}/{pid}"
        self.post(p+"/review",dict(action="approve",confirm="yes"),p)

    def test_review_and_exact_class_parent_scope(self):
        rid=self.room()
        pid=self.plan(room_id=rid); t=self.topic(pid)
        p=f"{self.base}/{pid}"
        learner=self.ids["learner"];other=self.ids["second"]
        for uid,g in [(learner,"P4"),(other,"P5")]:
            db.session.add(self.m["LearnerClass"](user_id=uid,confirmed=g))
        db.session.add(self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=learner))
        db.session.add(self.m["ParentLink"](parent_id=self.ids["otherparent"],learner_id=other))
        db.session.commit()
        self.login("learner")
        self.assertNotIn(b"Equivalent fractions",self.c.get(self.base).data)
        self.assertEqual(self.c.get(p).status_code,404)
        self.login("other"); self.assertEqual(self.c.get(p).status_code,404)
        self.post(p+"/review",dict(action="approve",confirm="yes"),self.base,404)
        self.login("teacher")
        self.post(p+"/review",dict(action="approve",confirm="yes"),p,400)
        self.submit(pid)
        self.login("admin")
        self.post(p+"/review",dict(action="return",confirm="yes",review_notes="Check objectives"),p)
        self.login("teacher");self.assertIn(b"Check objectives",self.c.get(p).data)
        self.topic(pid,title="Revised fractions",topic_id=t)
        self.submit(pid);self.approve(pid)
        self.login("teacher")
        self.post(p+"/topics",dict(week=1,title="Forbidden"),p,400)
        self.login("learner");reply=self.c.get(p)
        self.assertEqual(reply.status_code,200);self.assertIn(b"Revised fractions",reply.data)
        self.assertNotIn(b"PRIVATE STAFF CHECK",reply.data)
        self.assertIn(b"0%",reply.data)
        self.login("second");self.assertEqual(self.c.get(p).status_code,404)
        self.login("parent");self.assertIn(b"Revised fractions",self.c.get(p+f"?child={learner}").data)
        self.assertEqual(self.c.get(p+f"?child={other}").status_code,403)
        self.login("otherparent");self.assertEqual(self.c.get(p).status_code,404)

    def test_regular_coverage_and_corrections(self):
        rid=self.room();wrong=self.room("P5","Other room")
        pid=self.plan(room_id=rid); tid=self.topic(pid); self.topic(pid,title="Ordering fractions")
        self.submit(pid);self.approve(pid)
        self.login("teacher")
        day=local_today()
        Schedule=self.m["ScheduleEntry"]
        rows=[Schedule(room_id=room,title=title,day=day,start_time=start,end_time=end,cancelled=cancelled)
              for room,title,start,end,cancelled in [(rid,"Completed period",time(0),time(0,1),False),
              (wrong,"Wrong class",time(0),time(0,1),False),(rid,"Cancelled period",time(0),time(0,1),True)]]
        # Guarantee past end even near midnight. Test term is adjusted for this synthetic edge.
        if datetime.now(EAT).time()<time(0,1):
            day-=timedelta(days=1)
            db.session.get(self.m["CurriculumPlan"],pid).starts=day
            for row in rows:row.day=day
        db.session.add_all(rows);db.session.commit()
        good,bad,cancelled=[r.id for r in rows]
        p=f"{self.base}/{pid}"; c=f"{p}/topics/{tid}/coverage"
        for invalid in [bad,cancelled]:
            self.post(c,dict(period_id=invalid,action="cover",confirm="yes"),p,400)
        self.post(c,dict(period_id=good,action="link",confirm="yes"),p)
        self.assertIn(b"Completed period",self.c.get(p).data)
        self.assertIn(b"Curriculum: Equivalent fractions",self.c.get(f"/timetable?week={day.isoformat()}").data)
        self.post(c,dict(period_id=good,action="cover",confirm="yes"),p)
        self.assertIn(b"50%",self.c.get(p).data)
        self.post(f"/timetable/{good}/cancel",{}, "/timetable",400)
        self.post(c,dict(period_id=good,action="cover",confirm="yes"),p,400)
        self.post(c,dict(action="reopen",confirm="yes"),p)
        self.assertIn(b"0%",self.c.get(p).data)
        self.post(c,dict(action="unlink",confirm="yes"),p)
        self.assertIsNone(db.session.get(self.m["CurriculumTopic"],tid).schedule_id)

    def test_partner_scope_and_specialist_coverage(self):
        a,b=self.example()
        self.member(a,"Alpha Teacher","teacher","P4")
        self.sign("Alpha Coord")
        pid=self.plan(school_id=a,grade="P4",subject="Mathematics");tid=self.topic(pid)
        p=f"{self.base}/{pid}";c=f"{p}/topics/{tid}/coverage"
        self.post(self.base+"/create",dict(**self.term(),school_id=b,grade="P4",subject="Mathematics"),self.base,403)
        self.submit(pid);self.approve(pid)
        self.sign("Beta Coord");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Beta Learner");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Wrong Class");self.assertEqual(self.c.get(p).status_code,404)
        self.sign("Alpha Learner");reply=self.c.get(p);self.assertIn(b"Equivalent fractions",reply.data)
        self.assertNotIn(b"PRIVATE STAFF CHECK",reply.data)
        self.sign("Alpha Teacher");self.assertIn(b"PRIVATE STAFF CHECK",self.c.get(p).data)
        self.post(c,dict(action="reopen",confirm="yes"),p,403)
        # Integrated real specialist workflow.
        period=self.period(offset=1)
        profile=self.profile(teacher="teacher");self.slot("teacher",period)
        booking=self.request("Alpha Coord",period)
        lesson=self.assign(booking,profile)
        row=db.session.get(self.m["SpecialistRequest"],booking)
        day=row.starts.replace(tzinfo=__import__("datetime").timezone.utc).astimezone(EAT).date()
        # Keep the synthetic test independent of the New Year's calendar boundary.
        pl=db.session.get(self.m["CurriculumPlan"],pid)
        pl.ends=max(pl.ends,day);db.session.commit()
        self.login("teacher")
        self.assertEqual(self.c.get(p).status_code,200)
        self.post(c,dict(action="link",period_id=booking,confirm="yes"),p,403)
        self.sign("Alpha Coord")
        self.post(c,dict(action="cover",period_id=booking,confirm="yes"),p,400)
        self.post(c,dict(action="link",period_id=booking,confirm="yes"),p)
        self.sign("Alpha Learner")
        self.assertIn(b"Curriculum: Equivalent fractions",self.c.get(f"/partners/lessons/{lesson}").data)
        self.login("teacher")
        row=db.session.get(self.m["SpecialistRequest"],booking)
        l=db.session.get(self.m["PartnerLesson"],lesson)
        row.starts=l.starts=now()-timedelta(hours=2);row.ends=l.ends=now()-timedelta(hours=1)
        pl=db.session.get(self.m["CurriculumPlan"],pid)
        pl.starts=min(pl.starts,row.starts.replace(tzinfo=__import__("datetime").timezone.utc).astimezone(EAT).date())
        db.session.commit()
        self.post(f"{self.url}/request/{booking}/delivered",dict(confirm="yes"),self.url)
        self.sign("Alpha Coord")
        self.post(c,dict(action="cover",period_id=booking,confirm="yes"),p)
        self.assertIn(b"100%",self.c.get(p).data)
        self.login("admin")
        self.post(f"/admin/partnerships/{a}/status",dict(status="suspended",confirm="yes"),"/admin/partnerships")
        self.sign("Alpha Learner"); self.assertEqual(self.c.get(p).status_code,403)

    def test_invalid_and_csrf(self):
        rid=self.room();pid=self.plan(room_id=rid);p=f"{self.base}/{pid}"
        self.post(self.base+"/create",dict(**self.term(),room_id=rid),self.base,400)
        self.post(p+"/topics",dict(week=99,title="invalid"),p,400)
        self.post(p+"/review",dict(action="submit",confirm="yes"),p,400)
        self.assertEqual(self.c.post(p+"/topics",data={}).status_code,400)
        self.login("learner");self.post(self.base+"/create",dict(**self.term(),room_id=rid),self.base,403)

    def test_details_revision_and_future_period(self):
        rid=self.room(); pid=self.plan(room_id=rid); tid=self.topic(pid)
        p=f"{self.base}/{pid}"; c=f"{p}/topics/{tid}/coverage"
        details=dict(**self.term()); details["source"]="Revised school syllabus reference"
        self.post(p+"/details",details,p)
        self.assertIn(b"Revised school syllabus reference",self.c.get(p).data)
        self.submit(pid);self.approve(pid)
        self.login("teacher")
        row=self.m["ScheduleEntry"](room_id=rid,title="Future period",day=local_today()+timedelta(days=1),
                                    start_time=time(9),end_time=time(10))
        db.session.add(row)
        pl=db.session.get(self.m["CurriculumPlan"],pid)
        pl.ends=max(pl.ends,row.day)
        db.session.commit();sid=row.id
        self.post(c,dict(period_id=sid,action="cover",confirm="yes"),p,400)
        self.post(c,dict(period_id=sid,action="link",confirm="yes"),p)
        self.post(p+"/details",details,p,400)
        self.post(p+"/review",dict(action="revise",confirm="yes",review_notes="Revise"),p,400)
        self.login("admin")
        self.post(p+"/review",dict(action="revise",confirm="yes",review_notes="Revise"),p)
        self.assertEqual(db.session.get(self.m["CurriculumPlan"],pid).status,"draft")
        self.assertIsNone(db.session.get(self.m["CurriculumTopic"],tid).schedule_id)
        self.login("teacher")
        self.topic(pid,title="Corrected weekly topic",topic_id=tid)
        self.submit(pid);self.approve(pid)
        self.assertIn(b"Corrected weekly topic",self.c.get(p).data)
