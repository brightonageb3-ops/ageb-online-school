"""Synthetic notification scope, read state and supervised question tests."""
from datetime import datetime, timedelta, time, timezone
import re
import unittest
import test_school
from test_school import app, db, User, Classroom
from academic_planning import local_today

class CommunicationCentreTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login

    @property
    def m(self):
        return app.extensions["ageb_models"]

    def rooms(self):
        a = Classroom(name="P4 mathematics", subject="Maths", level="Primary", created_by_id=self.ids["teacher"])
        b = Classroom(name="Hidden P5", subject="Science", level="Primary", created_by_id=self.ids["other"])
        db.session.add_all([a,b]); db.session.flush(); self.a,self.b = a.id,b.id
        db.session.add_all([self.m["RoomClass"](room_id=self.a,grade="P4"),
                            self.m["RoomClass"](room_id=self.b,grade="P5"),
                            self.m["LearnerClass"](user_id=self.ids["learner"],confirmed="P4"),
                            self.m["Enrollment"](room_id=self.a,learner_id=self.ids["learner"]),
                            self.m["Enrollment"](room_id=self.b,learner_id=self.ids["second"]),
                            self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.ids["learner"]),
                            self.m["ParentLink"](parent_id=self.ids["otherparent"],learner_id=self.ids["second"])])
        db.session.commit()

    def notice(self,rid,title,audience="all"):
        db.session.add(self.m["Announcement"](owner_id=self.ids["admin"],room_id=rid,title=title,body="Synthetic",audience=audience))
        db.session.commit()

    def schedule(self,rid,title):
        row=self.m["ScheduleEntry"](room_id=rid,title=title,day=local_today()+timedelta(days=1),start_time=time(9),end_time=time(10))
        db.session.add(row);db.session.commit();return row.id

    def task(self,rid,title,kind="Assignment"):
        row=self.m["Assessment"](room_id=rid,title=title,kind=kind,questions="PRIVATE EXAM CONTENT",total=10,due=local_today()+timedelta(days=3))
        db.session.add(row);db.session.commit();return row.id

    def page(self,path="/notifications"):
        response=self.c.get(path)
        self.assertEqual(response.status_code,200,response.data[:500])
        self.assertIn("no-store",response.headers["Cache-Control"])
        return response.data

    def test_notices_and_timetable_scope(self):
        self.rooms()
        self.notice(None,"School notice")
        self.notice(self.a,"Public maths notice")
        self.notice(self.a,"Parent only notice","parent")
        self.notice(self.b,"Hidden science notice")
        aid=self.schedule(self.a,"Maths lesson")
        self.schedule(self.b,"Secret lesson")
        self.login("learner")
        data=self.page()
        for value in (b"School notice",b"Public maths notice",b"Maths lesson",b"09:00",b"10:00"):self.assertIn(value,data)
        for value in (b"Parent only notice",b"Hidden science notice",b"Secret lesson"):self.assertNotIn(value,data)
        self.login("parent")
        self.assertIn(b"Parent only notice",self.page())
        self.assertNotIn(b"Secret lesson",self.page())
        self.login("teacher");self.assertNotIn(b"Secret lesson",self.page())
        self.login("admin");self.assertIn(b"Secret lesson",self.page())
        self.login("learner")
        self.post("/notifications/read",{"action":"all"},"/notifications")
        self.assertNotIn(b"Maths lesson",self.page("/notifications?state=unread"))
        row=db.session.get(self.m["ScheduleEntry"],aid);row.cancelled=True;db.session.commit()
        self.assertIn(b"Cancelled: Maths lesson",self.page("/notifications?state=unread"))
        self.login("parent");self.assertIn(b"Cancelled: Maths lesson",self.page("/notifications?state=unread"))

    def test_grade_schedule_does_not_grant_private_access(self):
        self.rooms();self.notice(self.a,"Enrolled notice");self.schedule(self.a,"Grade lesson")
        self.task(self.a,"Private task")
        db.session.delete(db.session.get(self.m["Enrollment"],(self.a,self.ids["learner"])));db.session.commit()
        self.login("learner");data=self.page()
        self.assertIn(b"Grade lesson",data);self.assertNotIn(b"Enrolled notice",data);self.assertNotIn(b"Private task",data)
        self.post("/academic-questions",dict(room_id=self.a,subject="Maths",question="Help"),"/academic-questions",403)

    def test_assessment_and_results(self):
        self.rooms();aid=self.task(self.a,"Maths homework");self.task(self.b,"Secret homework")
        timed=self.task(self.a,"Timed maths","Timed exam")
        now=datetime.now(timezone.utc).replace(tzinfo=None)
        exam=self.m["TimedExam"](assessment_id=timed,opens_at=now+timedelta(days=1),closes_at=now+timedelta(days=3),duration_minutes=30)
        db.session.add(exam);db.session.commit()
        self.login("learner");data=self.page()
        self.assertIn(b"Maths homework",data);self.assertIn(b"Timed maths",data)
        self.assertNotIn(b"Secret homework",data);self.assertNotIn(b"PRIVATE EXAM CONTENT",data)
        db.session.add_all([self.m["Submission"](assessment_id=aid,learner_id=self.ids["learner"],answer="PRIVATE ANSWER",mark=8,feedback="PRIVATE FEEDBACK"),
                            self.m["Submission"](assessment_id=timed,learner_id=self.ids["learner"],answer="PRIVATE ANSWER",mark=9)])
        db.session.commit()
        data=self.page();self.assertIn(b"Result available: Maths homework",data);self.assertNotIn(b"Result available: Timed maths",data)
        self.assertNotIn(b"PRIVATE ANSWER",data);self.assertNotIn(b"PRIVATE FEEDBACK",data)
        exam.released_at=now;db.session.commit()
        self.assertIn(b"Result available: Timed maths",self.page())
        self.login("parent");data=self.page()
        self.assertIn(b"Result available: Maths homework",data)
        self.assertIn(f"/parent-overview?child={self.ids['learner']}".encode(),data)
        self.assertNotIn(b"PRIVATE ANSWER",data)
        self.login("otherparent");self.assertNotIn(b"Maths homework",self.page())

    def test_read_security_and_independence(self):
        self.rooms();self.notice(self.a,"Scoped notice")
        self.login("learner");data=self.page()
        key=re.search(rb'name="key" value="([^"]+)"',data).group(1).decode()
        self.assertEqual(self.c.post("/notifications/read",data={"action":"one","key":key}).status_code,400)
        self.post("/notifications/read",{"action":"one","key":key},"/notifications")
        self.post("/notifications/read",{"action":"one","key":key},"/notifications")
        self.assertNotIn(b"Scoped notice",self.page("/notifications?state=unread"))
        self.assertEqual(self.m["NotificationRead"].query.count(),1)
        self.login("second")
        self.post("/notifications/read",{"action":"one","key":key},"/notifications",404)
        self.login("parent");self.assertIn(b"Scoped notice",self.page("/notifications?state=unread"))
        self.assertEqual(self.c.get("/notifications?category=bad").status_code,400)

    def test_parent_message_scope_revocation(self):
        self.rooms();self.login("parent")
        self.post("/parent-messages/start",{"context":f"{self.ids['parent']}:{self.ids['learner']}:{self.a}","body":"SECRET MESSAGE BODY"},"/parent-messages")
        self.login("teacher");data=self.page()
        self.assertIn(b"New parent conversation message",data);self.assertNotIn(b"SECRET MESSAGE BODY",data)
        self.login("other");self.assertNotIn(b"New parent conversation message",self.page())
        self.login("teacher")
        db.session.delete(db.session.get(self.m["ParentLink"],(self.ids["parent"],self.ids["learner"])));db.session.commit()
        self.assertNotIn(b"New parent conversation message",self.page())

    def test_supervised_question_and_reply(self):
        self.rooms();self.login("learner")
        self.post("/academic-questions",dict(room_id=self.b,subject="Hidden",question="Help"),"/academic-questions",403)
        self.post("/academic-questions",dict(room_id=self.a,subject="Fractions help",question="How do fractions work?"),"/academic-questions")
        row=self.m["AcademicQuestion"].query.one();url=f"/academic-questions/{row.id}"
        self.post(url,{"reply":"Self reply"},url,403)
        self.login("second");self.assertEqual(self.c.get(url).status_code,404)
        self.login("other");self.assertEqual(self.c.get(url).status_code,404)
        self.login("parent");self.assertEqual(self.c.get(url).status_code,403)
        self.login("teacher");self.assertIn(b"Academic question: Fractions help",self.page())
        self.post(url,{"reply":"Use equal parts."},url)
        self.post(url,{"reply":"Overwrite"},url,400)
        self.login("learner");self.assertIn(b"Teacher response: Fractions help",self.page())
        self.assertIn(b"Use equal parts.",self.page(url))
        self.login("admin");self.assertIn(b"Use equal parts.",self.page(url))
        self.login("learner");db.session.delete(db.session.get(self.m["Enrollment"],(self.a,self.ids["learner"])));db.session.commit()
        self.assertEqual(self.c.get(url).status_code,404)
        self.assertNotIn(b"Fractions help",self.page())

    def test_approval_and_learner_deletion(self):
        self.rooms();self.login("learner")
        self.notice(self.a,"Notice")
        self.post("/notifications/read",{"action":"all"},"/notifications")
        self.post("/academic-questions",dict(room_id=self.a,subject="Topic",question="Help"),"/academic-questions")
        self.login("admin")
        uid=self.ids["learner"]
        u=db.session.get(User,uid);u.active=False;db.session.commit()
        self.post(f"/admin/learners/{uid}/delete",{"confirm":"DELETE"},f"/admin/learners/{uid}/delete")
        self.assertEqual(self.m["NotificationRead"].query.filter_by(user_id=uid).count(),0)
        self.assertEqual(self.m["AcademicQuestion"].query.filter_by(learner_id=uid).count(),0)
        self.login("second");u=db.session.get(User,self.ids["second"]);u.approved=False;db.session.commit()
        self.assertEqual(self.c.get("/notifications").status_code,302)

    def test_anonymous_and_navigation(self):
        self.assertEqual(self.c.get("/notifications").status_code,302)
        self.assertEqual(self.c.get("/academic-questions").status_code,302)
        self.login("admin");self.assertIn(b"/notifications",self.page("/dashboard"))
        self.assertIn(b"/academic-questions",self.page("/dashboard"))
        with self.c.get("/static/css/communication-centre.css") as response: self.assertEqual(response.status_code,200)
