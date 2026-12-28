import json
import unittest
from datetime import datetime,timedelta,timezone
from unittest.mock import patch

import test_school
from test_school import app,db,User,Classroom
from academic_planning import EAT


class TimedExamTest(unittest.TestCase):
    setUp=test_school.SchoolTest.setUp
    tearDown=test_school.SchoolTest.tearDown
    csrf=test_school.SchoolTest.csrf
    post=test_school.SchoolTest.post
    login=test_school.SchoolTest.login

    @property
    def m(self):return app.extensions["ageb_models"]

    def setup_exam(self):
        self.now=datetime.now(timezone.utc).replace(tzinfo=None,second=0,microsecond=0)
        self.uid=self.ids["learner"]
        room=Classroom(name="Timed maths",level="Primary",subject="Mathematics",created_by_id=self.ids["teacher"])
        other=Classroom(name="Private bank",level="Primary",subject="Science",created_by_id=self.ids["other"])
        db.session.add_all([room,other]);db.session.flush()
        self.rid,self.other=room.id,other.id
        db.session.add_all([self.m["Enrollment"](room_id=self.rid,learner_id=self.uid),
            self.m["Enrollment"](room_id=self.rid,learner_id=self.ids["second"]),
            self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.uid)])
        db.session.commit()
        self.bank=f"/classrooms/{self.rid}/question-bank"
        self.create=f"/classrooms/{self.rid}/timed-exams/create"
        self.login("teacher")
        for i,key in enumerate("ABC"):
            self.post(self.bank,dict(prompt=f"Synthetic question {i+1}",option_a="Alpha",option_b="Beta",option_c="Gamma",option_d="Delta",correct=key),self.bank)
        self.qids=[q.id for q in self.m["BankQuestion"].query.order_by(self.m["BankQuestion"].id)]
        self.opens=self.now+timedelta(minutes=1)
        self.closes=self.now+timedelta(minutes=31)
        def eat(dt):return dt.replace(tzinfo=timezone.utc).astimezone(EAT).strftime("%Y-%m-%dT%H:%M")
        self.form=dict(title="Test timed paper",instructions="Synthetic instructions",opens_at=eat(self.opens),closes_at=eat(self.closes),
                       duration="10",questions=[str(q) for q in self.qids],confirm="yes")
        with patch("timed_exams.utc_now",return_value=self.now):
            self.post(self.create,self.form,self.create)
        self.aid=self.m["TimedExam"].query.one().assessment_id
        self.url=f"/timed-exams/{self.aid}"
        self.task=db.session.get(self.m["Assessment"],self.aid)
        self.snap=self.m["QuizQuestion"].query.filter_by(assessment_id=self.aid).order_by(self.m["QuizQuestion"].position).all()
        self.key={q.id:q.correct for q in self.snap}
        self.start=self.opens+timedelta(minutes=1)

    def begin(self,who="learner",at=None):
        self.login(who)
        with patch("timed_exams.utc_now",return_value=at or self.start):
            self.post(self.url+"/start",dict(confirm="yes"),self.url)
        return db.session.get(self.m["TimedAttempt"],(self.aid,self.ids[who]))

    def save(self,answer,action="save",revision=0,when=None,status=200):
        with patch("timed_exams.utc_now",return_value=when or self.start+timedelta(seconds=10)):
            data=dict(csrf_token=self.csrf(self.url),action=action,revision=str(revision))
            data.update({f"answer_{qid}":v for qid,v in answer.items()})
            r=self.c.post(self.url+"/attempt",data=data,headers={"X-AGEB-Autosave":"1"})
            self.assertEqual(r.status_code,status,r.data[:400])
            return r

    def test_bank_permissions_and_snapshots(self):
        self.setup_exam()
        self.assertIn(b"Synthetic question 1",self.c.get(self.url).data)
        self.assertIn(b"Question analysis and answer key",self.c.get(self.url).data)
        self.post(self.bank+f"/{self.qids[0]}/archive",{},self.bank)
        self.assertNotIn(b"Synthetic question 1",self.c.get(self.bank).data)
        self.assertIn(b"Synthetic question 1",self.c.get(self.url).data)
        self.post(self.bank,dict(prompt="bad",option_a="Same",option_b="same",option_c="C",option_d="D",correct="A"),self.bank,400)
        with patch("timed_exams.utc_now",return_value=self.now):
            self.post(self.create,self.form,self.create,400) # archived selection rejected
            self.post(self.create,dict(self.form,questions=[str(self.qids[1])]*2),self.create,400)
        self.login("other")
        for path in (self.bank,self.create,self.url):
            self.assertEqual(self.c.get(path).status_code,403)
        self.login("parent")
        self.assertEqual(self.c.get(self.url).status_code,403)
        self.login("learner")
        with patch("timed_exams.utc_now",return_value=self.now):
            page=self.c.get(self.url)
            self.assertIn(b"not yet open",page.data)
            self.assertNotIn(b"Synthetic question",page.data)
            self.assertEqual(self.c.get(self.bank).status_code,403)
            self.post(self.url+"/start",dict(confirm="yes"),self.url,400)
        self.assertEqual(self.c.get(f"/assessment/{self.aid}").status_code,302)
        self.post(f"/assessment/{self.aid}",dict(answer="bypass"),status=400)
        db.session.delete(db.session.get(self.m["Enrollment"],(self.rid,self.ids["second"])));db.session.commit()
        self.login("second")
        self.assertEqual(self.c.get(self.url).status_code,403)

    def test_timer_persists_autosave_and_late_answers_rejected(self):
        self.setup_exam()
        attempt=self.begin()
        order=attempt.question_order;deadline=attempt.deadline_at
        self.assertEqual(deadline,self.start+timedelta(minutes=10))
        self.assertEqual(set(json.loads(order)),set(self.key))
        with patch("timed_exams.utc_now",return_value=self.start+timedelta(seconds=5)):
            self.post(self.url+"/start",dict(confirm="yes"),self.url)
            r=self.c.get(self.url);self.assertIn(b"Time remaining",r.data)
            self.assertNotIn(b"Answer key",r.data)
            self.assertNotIn(b"Correct</strong>",r.data)
            self.assertIn("no-store",r.headers["Cache-Control"])
        attempt=db.session.get(self.m["TimedAttempt"],(self.aid,self.uid))
        self.assertEqual(attempt.deadline_at,deadline)
        self.assertEqual(attempt.question_order,order)
        first=self.snap[0].id
        r=self.save({first:self.key[first]});self.assertEqual(r.json["revision"],1)
        self.assertEqual(self.save({first:"D"},revision=0,status=409).json["revision"],1)
        self.save({99999:"A"},revision=1,status=400)
        self.save({first:"Z"},revision=1,status=400)
        self.assertEqual(self.c.post(self.url+"/attempt",data={"action":"save"}).status_code,400)
        token=self.csrf(self.url)
        secure=self.c.post(self.url+"/attempt",base_url="https://localhost",
                           data={"action":"save","revision":"1","csrf_token":token},
                           headers={"Referer":"https://different.example/"})
        self.assertEqual(secure.status_code,400)
        from timed_exams import validate_csrf
        with patch("timed_exams.validate_csrf",wraps=validate_csrf) as csrf_check:
            self.save({first:self.key[first]},revision=1)
            self.assertEqual(csrf_check.call_args.kwargs["time_limit"],14400)
        with patch("timed_exams.utc_now",return_value=deadline):
            self.assertIn(b"Time has expired",self.c.get(self.url).data)
            self.assertIsNone(db.session.get(self.m["TimedAttempt"],(self.aid,self.uid)).finished_at)
        r=self.save(self.key,action="submit",revision=1,when=deadline+timedelta(seconds=1))
        self.assertTrue(r.json["finished"])
        attempt=db.session.get(self.m["TimedAttempt"],(self.aid,self.uid))
        self.assertEqual(attempt.score,1);self.assertEqual(attempt.finish_reason,"Expired")
        sub=self.m["Submission"].query.filter_by(assessment_id=self.aid,learner_id=self.uid).one()
        self.assertIsNone(sub.mark)
        self.assertIn("Unanswered",sub.answer)
        with patch("timed_exams.utc_now",return_value=deadline+timedelta(minutes=1)):
            page=self.c.get(self.url)
            self.assertIn(b"when school staff release",page.data)
            self.assertNotIn(b"1 / 3",page.data)
        self.assertTrue(self.save(self.key,action="submit",revision=1,when=deadline+timedelta(minutes=1)).json["finished"])
        self.assertEqual(self.m["Submission"].query.filter_by(assessment_id=self.aid,learner_id=self.uid).count(),1)

    def test_held_marks_then_release_all_reports(self):
        self.setup_exam()
        self.begin();self.save(self.key,action="submit")
        self.login("parent")
        r=self.c.get(f"/reports/{self.uid}")
        self.assertIn(b"awaiting result release",r.data)
        self.assertNotIn(b"3/3",r.data)
        self.assertNotIn(b"100.0%",self.c.get(f"/reports/{self.uid}/progress").data)
        self.login("teacher")
        self.assertIn(b"3/3",self.c.get(self.url).data)
        sub=self.m["Submission"].query.filter_by(learner_id=self.uid).one()
        self.post(f"/submission/{sub.id}/mark",dict(mark=1,feedback="bypass"),status=400)
        with patch("timed_exams.utc_now",return_value=self.start+timedelta(minutes=12)):
            self.post(self.url+"/release",dict(confirm="yes"),self.url,400)
        other=self.begin("second",at=self.closes-timedelta(minutes=2))
        self.assertEqual(other.deadline_at,self.closes)
        self.save({self.snap[1].id:self.key[self.snap[1].id]},when=self.closes-timedelta(seconds=10))
        self.login("teacher")
        with patch("timed_exams.utc_now",return_value=self.closes+timedelta(seconds=1)):
            self.post(self.url+"/release",dict(confirm="yes"),self.url)
            self.post(self.url+"/release",dict(confirm="yes"),self.url)
            r=self.c.get(self.url)
            self.assertIn(b"Results released",r.data)
            self.assertIn(b"66.7%",r.data) # combined scores 4/6
        marks={s.learner_id:s.mark for s in self.m["Submission"].query.filter_by(assessment_id=self.aid)}
        self.assertEqual(marks,{self.uid:3,self.ids["second"]:1})
        self.login("parent")
        self.assertIn(b"3/3",self.c.get(f"/reports/{self.uid}").data)
        self.assertIn(b"100.0%",self.c.get(f"/reports/{self.uid}/progress").data)
        self.login("learner")
        self.assertIn(b"3 / 3",self.c.get(self.url).data)

    def test_scheduled_expiry_stays_private_and_idempotent(self):
        self.setup_exam()
        attempt=self.begin();self.save({self.snap[0].id:"D"})
        later=attempt.deadline_at+timedelta(seconds=1)
        token="t"*43
        with patch("timed_exams.utc_now",return_value=later),patch.dict("os.environ",dict(AGEB_REMINDER_TOKEN=token,BREVO_API_KEY="fake",BREVO_SENDER_EMAIL="test@example.com")),patch.dict(app.extensions,{"ageb_admission_run":lambda **k:{},"ageb_school_email_run":lambda **k:{"attempted":0,"accepted":0,"failed":0,"skipped":0}}):
            client=app.test_client()
            self.assertEqual(client.post("/jobs/lesson-reminders").status_code,403)
            check=client.post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":token,"X-AGEB-Reminder-Check":"1"})
            self.assertEqual(check.status_code,200)
            self.assertIsNone(db.session.get(self.m["TimedAttempt"],(self.aid,self.uid)).finished_at)
            r=client.post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":token})
            self.assertEqual(r.status_code,200,r.data);self.assertEqual(r.json["exams_finalized"],1)
            self.assertEqual(client.post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":token}).json["exams_finalized"],0)
        self.assertEqual(db.session.get(self.m["TimedAttempt"],(self.aid,self.uid)).score,0)
        self.assertIsNone(self.m["Submission"].query.filter_by(assessment_id=self.aid).one().mark)
        self.assertEqual(self.m["TimedAttempt"].query.count(),1)

    def test_learner_deletion_and_unstarted_not_awarded_zero(self):
        self.setup_exam();self.begin()
        self.login("admin")
        self.post(f"/admin/users/{self.uid}/disable",{},"/admin/users")
        self.post(f"/admin/learners/{self.uid}/delete",dict(confirm="DELETE"))
        self.assertIsNone(db.session.get(User,self.uid))
        self.assertEqual(self.m["TimedAttempt"].query.count(),0)
        with patch("timed_exams.utc_now",return_value=self.closes+timedelta(seconds=1)):
            self.post(self.url+"/release",dict(confirm="yes"),self.url)
        self.assertEqual(self.m["Submission"].query.filter_by(assessment_id=self.aid).count(),0)
        self.login("second")
        with patch("timed_exams.utc_now",return_value=self.closes+timedelta(seconds=1)):
            self.assertIn(b"No attempt was started",self.c.get(self.url).data)
