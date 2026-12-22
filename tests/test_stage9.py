"""Stage 9 access controls, data preservation and email integration tests."""
import test_school as base
from datetime import datetime,timedelta
from io import BytesIO
from unittest.mock import patch
import unittest
from app import app,db,User,Classroom
from academic_planning import EAT,local_today

class Stage9Test(unittest.TestCase):
    setUp=base.SchoolTest.setUp
    tearDown=base.SchoolTest.tearDown
    csrf=base.SchoolTest.csrf
    post=base.SchoolTest.post
    login=base.SchoolTest.login

    def context(self):
        self.login("admin")
        m=app.extensions["ageb_models"]
        room=Classroom(name="Maths",level="Primary",subject="Maths",description="Test",created_by_id=self.ids["teacher"])
        db.session.add(room);db.session.flush()
        db.session.add(m["Enrollment"](room_id=room.id,learner_id=self.ids["learner"]))
        db.session.add(m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.ids["learner"]))
        db.session.commit()
        return m,room.id

    def test_quiz(self):
        m,rid=self.context();self.login("teacher")
        route=f"/classrooms/{rid}/quiz/create"
        self.assertEqual(self.c.get(route).status_code,200)
        data=dict(title="Math exam",instructions="Answer all",due=local_today().isoformat(),prompt=["2+2?","3+3?"],option_a=["4","6"],option_b=["5","7"],option_c=["6","8"],option_d=["7","9"],correct=["A","A"])
        self.post(route,data,route);quiz=m["Assessment"].query.one()
        questions=m["QuizQuestion"].query.order_by(m["QuizQuestion"].position).all()
        aid=quiz.id;answers={f"answer_{questions[0].id}":"A",f"answer_{questions[1].id}":"B"}
        url=f"/quiz/{aid}"
        self.assertIn("✓ Correct".encode(),self.c.get(url).data)
        self.login("other");self.assertEqual(self.c.get(url).status_code,403)
        self.login("second");self.assertEqual(self.c.get(url).status_code,403)
        self.login("learner")
        self.assertNotIn("✓ Correct".encode(),self.c.get(url).data)
        self.post(f"/assessment/{aid}",dict(answer="fake"),status=400)
        self.post(url,{},url,400)
        self.post(url,answers,url)
        self.assertIn(b"1 / 2",self.c.get(url).data)
        self.post(url,answers,status=400)
        submission=m["Submission"].query.one();self.assertEqual(submission.mark,1)
        self.login("teacher")
        self.post(f"/submission/{submission.id}/mark",dict(mark=2),status=400)
        self.assertIn(b"1/2",self.c.get(url).data)

    def test_cards(self):
        m,rid=self.context();uid=self.ids["learner"]
        self.login("learner")
        self.post(f"/school-id/{uid}/issue",{},f"/school-id/{uid}")
        card=db.session.get(m["SchoolCard"],uid);token=card.token
        self.assertIn(b"Print / save",self.c.get(f"/school-id/{uid}").data)
        response=self.c.get(f"/school-id/qr/{token}")
        self.assertEqual(response.status_code,200);self.assertIn(b"<svg",response.data)
        verify=f"/school-id/verify/{token}"
        self.login("parent");self.assertIn(b"Valid identity card",self.c.get(verify).data)
        self.login("otherparent");self.assertEqual(self.c.get(verify).status_code,403)
        self.login("second");self.assertEqual(self.c.get(verify).status_code,403)
        self.login("admin");self.post(f"/school-id/{uid}/revoke",{})
        self.assertEqual(self.c.get(verify).status_code,404)
        self.login("learner");self.post(f"/school-id/{uid}/issue",{},status=403)

    def test_library(self):
        m,rid=self.context();self.login("teacher")
        self.post("/library/publish",dict(room_id=rid,title="Private fractions",category="Maths",description="notes",pdf=(BytesIO(b"%PDF-1.4\ntest"),"notes.pdf"),authorised="yes"),"/library")
        iid=m["LibraryItem"].query.one().id;url=f"/library/{iid}/download"
        self.login("second");self.assertNotIn(b"Private fractions",self.c.get("/library").data)
        self.assertEqual(self.c.get(url).status_code,403)
        self.login("parent");self.assertEqual(self.c.get(url).status_code,403)
        self.login("learner");self.assertIn(b"Private fractions",self.c.get("/library").data)
        response=self.c.get(url);self.assertEqual(response.status_code,200);self.assertIn("attachment",response.headers["Content-Disposition"])
        self.login("other");self.post(f"/library/{iid}/archive",{},status=403)
        self.login("teacher");self.post(f"/library/{iid}/archive",{})
        self.login("learner");self.assertEqual(self.c.get(url).status_code,404)

    def test_announcements_messages_and_deletion(self):
        m,rid=self.context();uid=self.ids["learner"]
        self.login("teacher");self.post("/announcements/publish",dict(room_id=rid,audience="parent",title="Parent briefing",body="Classroom parent notice"),"/announcements")
        self.login("learner");self.assertNotIn(b"Parent briefing",self.c.get("/announcements").data)
        self.login("parent");self.assertIn(b"Parent briefing",self.c.get("/announcements").data)
        self.post("/parent-messages/start",dict(context=f"{self.ids['parent']}:{uid}:{rid}",body="Private message"),"/parent-messages")
        tid=m["ParentConversation"].query.one().id
        self.login("otherparent");self.assertEqual(self.c.get(f"/parent-messages/{tid}").status_code,403)
        self.login("teacher");self.assertIn(b"Private message",self.c.get(f"/parent-messages/{tid}").data)
        self.post(f"/parent-messages/{tid}",dict(body="Reply"))
        self.login("parent");self.assertIn(b"Reply",self.c.get(f"/parent-messages/{tid}").data)
        self.login("learner");self.post(f"/school-id/{uid}/issue",{})
        self.post("/reminders",dict(enabled="yes",consent="yes"),"/reminders")
        self.login("admin");self.post(f"/admin/users/{uid}/disable",{})
        self.post(f"/admin/learners/{uid}/delete",dict(confirm="DELETE"))
        self.assertIsNone(db.session.get(User,uid))
        self.assertEqual(m["ParentConversation"].query.count(),0)
        self.assertEqual(m["ParentMessage"].query.count(),0)
        self.assertEqual(m["SchoolCard"].query.count(),0)
        self.assertEqual(m["ReminderPreference"].query.count(),0)

    def test_reminders(self):
        m,rid=self.context();start=datetime.now(EAT)+timedelta(minutes=25)
        db.session.add(m["ScheduleEntry"](room_id=rid,title="Maths",day=start.date(),start_time=start.time(),end_time=(start+timedelta(minutes=10)).time(),cancelled=False));db.session.commit()
        for who in ("learner","parent","second","otherparent"):
            self.login(who);self.post("/reminders",dict(enabled="yes",consent="yes"),"/reminders")
        self.login("admin");self.assertEqual(self.c.get("/admin/reminders").status_code,200)
        self.assertEqual(self.c.post("/jobs/lesson-reminders").status_code,403)
        token="t"*40
        with patch.dict("os.environ",dict(AGEB_REMINDER_TOKEN=token,BREVO_API_KEY="fake",BREVO_SENDER_EMAIL="test@example.com")),patch("lesson_reminders.send_reminder") as sender:
            c=app.test_client()
            result=c.post("/jobs/lesson-reminders",headers={"Authorization":"Bearer "+token})
            self.assertEqual(result.status_code,200,result.data)
            self.assertEqual(result.json["accepted"],2)
            self.assertEqual({call.args[0] for call in sender.call_args_list},{"learner@example.com","parent@example.com"})
            result=c.post("/jobs/lesson-reminders",headers={"Authorization":"Bearer "+token})
            self.assertEqual(result.json["attempted"],0)
            self.assertEqual(sender.call_count,2)
