import unittest
from datetime import timedelta
import test_school
from test_school import app, db, User, Classroom
from academic_planning import local_today, utc_boundary

class ProgressTest(unittest.TestCase):
    setUp=test_school.SchoolTest.setUp
    tearDown=test_school.SchoolTest.tearDown
    csrf=test_school.SchoolTest.csrf
    post=test_school.SchoolTest.post
    login=test_school.SchoolTest.login
    @property
    def m(self):return app.extensions["ageb_models"]

    def data(self):
        self.today=local_today()
        self.uid=self.ids["learner"]
        a=Classroom(name="P4 mathematics",level="Primary",subject="Mathematics",created_by_id=self.ids["teacher"])
        b=Classroom(name="Private French group",level="Language",subject="French",created_by_id=self.ids["other"])
        c=Classroom(name="Former class",level="Primary",subject="Science",created_by_id=self.ids["teacher"])
        db.session.add_all([a,b,c]);db.session.flush()
        self.a,self.b,self.old=a.id,b.id,c.id
        db.session.add_all([self.m["Enrollment"](room_id=a.id,learner_id=self.uid),
          self.m["Enrollment"](room_id=b.id,learner_id=self.uid),
          self.m["Enrollment"](room_id=a.id,learner_id=self.ids["second"]),
          self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.uid)])
        def task(room,title,maxmark,mark,day,uid=None,submitted=True):
            row=self.m["Assessment"](room_id=room.id,kind="Assignment",title=title,questions="Synthetic",total=maxmark,due=day)
            db.session.add(row);db.session.flush()
            if submitted:
                db.session.add(self.m["Submission"](assessment_id=row.id,learner_id=uid or self.uid,answer="PRIVATE SUBMISSION BODY",mark=mark))
        t=self.today
        task(a,"Quiz A",20,18,t)
        task(a,"Quiz B",40,20,t)
        task(a,"Awaiting",25,None,t)
        task(a,"No recorded submission",10,None,t,submitted=False)
        task(a,"Bad mark",10,11,t)
        task(b,"French exam",100,90,t)
        task(c,"Historic science",10,10,t)
        task(a,"Earlier maths",20,10,t-timedelta(days=1))
        task(a,"Other learner only",10,0,t,uid=self.ids["second"])
        db.session.add_all([self.m["Attendance"](room_id=a.id,learner_id=self.uid,day=t,status="Present"),
            self.m["Attendance"](room_id=b.id,learner_id=self.uid,day=t,status="Absent"),
            self.m["Attendance"](room_id=a.id,learner_id=self.uid,day=t-timedelta(days=1),status="Excused")])
        for i,status in enumerate(("Present","Pending","Excused","Absent")):
            lesson=self.m["LiveLessonRecord"](room_id=a.id,host_id=self.ids["teacher"],topic="Synthetic",opened_at=utc_boundary(t)+timedelta(hours=i+1),expires=utc_boundary(t)+timedelta(hours=i+2))
            db.session.add(lesson);db.session.flush()
            db.session.add(self.m["LiveAttendance"](lesson_id=lesson.id,learner_id=self.uid,status=status))
        db.session.commit()
        self.path=f"/reports/{self.uid}/progress?start={t}&end={t}"

    def test_learner_performance_calculation(self):
        self.data();self.login("learner")
        r=self.c.get(self.path)
        self.assertEqual(r.status_code,200,r.data[:500])
        # 138/170 = 81.2%, 10/20 previous = 50%, difference 31.2 percentage points
        for v in (b"81.2%",b"138/170",b"50.0%",b"+31.2 percentage points",b"63.3%",b"38/60",
                  b"90.0%",b"Historic science",b"1 recorded mark(s)",b"No recorded submission",b"Needs correction",
                  b"1 present",b"1 absent",b"1 excused",b"1 pending"):
            self.assertIn(v,r.data,v)
        self.assertNotIn(b"PRIVATE SUBMISSION BODY",r.data)
        self.assertNotIn(b"Tuition records",r.data)
        self.assertIn("no-store",r.headers["Cache-Control"])
        self.assertIn("noindex",r.headers["X-Robots-Tag"])
        r=self.c.get(self.path+f"&room={self.a}")
        self.assertIn(b"63.3%",r.data);self.assertIn(b"38/60",r.data)
        self.assertIn(b"+13.3 percentage points",r.data)
        self.assertNotIn(b"French exam",r.data)
        self.assertNotIn(b"Historic science",r.data)

    def test_access_and_teacher_scope(self):
        self.data()
        self.assertEqual(self.c.get(self.path).status_code,302)
        for who in ("second","otherparent"):
            self.login(who);self.assertEqual(self.c.get(self.path).status_code,403)
        self.login("parent");self.assertIn(b"French exam",self.c.get(self.path).data)
        self.login("teacher")
        r=self.c.get(self.path)
        self.assertEqual(r.status_code,200)
        self.assertIn(b"63.3%",r.data)
        self.assertNotIn(b"Private French group",r.data)
        self.assertNotIn(b"Historic science",r.data)
        original=self.c.get(f"/reports/{self.uid}")
        self.assertEqual(original.status_code,200)
        self.assertNotIn(b"Historic science",original.data)
        self.assertNotIn(b"French exam",original.data)
        self.assertEqual(self.c.get(self.path+f"&room={self.b}").status_code,403)
        self.assertEqual(self.c.get(self.path+f"&room={self.old}").status_code,403)
        self.login("other")
        response=self.c.get(self.path)
        self.assertIn(b"90.0%",response.data)
        self.assertNotIn(b"Quiz A",response.data)
        db.session.delete(db.session.get(self.m["Enrollment"],(self.b,self.uid)))
        db.session.commit()
        self.assertEqual(self.c.get(self.path).status_code,403)
        self.login("admin");self.assertIn(b"81.2%",self.c.get(self.path).data)
        db.session.get(User,self.uid).active=False;db.session.commit()
        self.assertEqual(self.c.get(self.path).status_code,404)

    def test_class_performance_and_zero(self):
        self.data();self.login("teacher")
        url=f"/classrooms/{self.a}/progress?start={self.today}&end={self.today}"
        r=self.c.get(url)
        self.assertEqual(r.status_code,200)
        for v in (b"54.3%",b"38/70",b"63.3%",b"0.0%",b"0/10",b"Learner",b"Second",b"1 invalid"):
            self.assertIn(v,r.data,v)
        self.assertNotIn(b"French exam",r.data)
        self.assertNotIn(b"PRIVATE SUBMISSION BODY",r.data)
        self.assertEqual(self.c.get(url+"&page=0").status_code,400)
        self.assertEqual(self.c.get(url+"&page=2").status_code,404)
        self.login("other");self.assertEqual(self.c.get(url).status_code,403)
        self.login("learner");self.assertEqual(self.c.get(url).status_code,403)
        self.login("parent");self.assertEqual(self.c.get(url).status_code,403)
        self.login("admin");self.assertEqual(self.c.get(url).status_code,200)
        db.session.get(User,self.ids["second"]).active=False;db.session.commit()
        r=self.c.get(url)
        self.assertIn(b"63.3%",r.data)
        self.assertNotIn(b"Second",r.data)

    def test_no_data_and_invalid_filters(self):
        self.login("learner")
        url=f"/reports/{self.ids['learner']}/progress"
        r=self.c.get(url);self.assertEqual(r.status_code,200)
        self.assertIn(b"No released results to plot",r.data)
        self.assertNotIn(b"0.0%",r.data)
        self.assertEqual(self.c.get(url+"?start=bad").status_code,400)
        self.assertEqual(self.c.get(url+"?start=2025-01-01&end=2026-12-01").status_code,400)
        self.assertEqual(self.c.get(url+"?start=2026-12-02&end=2026-12-01").status_code,400)
        self.assertEqual(self.c.get(url+"?room=invalid").status_code,400)
        self.assertEqual(self.c.get(url+"?room=99999").status_code,403)
        self.assertIn(b"My performance",self.c.get("/dashboard").data)

    def test_class_roster_pagination(self):
        self.data();self.login("teacher")
        for i in range(51):
            user=User(full_name=f"Z Learner {i:02d}",email=f"synthetic{i}@example.test",role="learner",active=True,approved=True,password_hash="not-a-login")
            db.session.add(user);db.session.flush()
            db.session.add(self.m["Enrollment"](room_id=self.a,learner_id=user.id))
        db.session.commit()
        url=f"/classrooms/{self.a}/progress?start={self.today}&end={self.today}"
        first=self.c.get(url)
        self.assertIn(b"Page 1 of 2",first.data)
        self.assertNotIn(b"Z Learner 50",first.data)
        second=self.c.get(url+"&page=2")
        self.assertIn(b"Page 2 of 2",second.data)
        self.assertIn(b"Z Learner 50",second.data)
        self.assertNotIn(b"Other learner only",second.data)
