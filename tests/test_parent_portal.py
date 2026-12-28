import unittest
from unittest.mock import patch
from datetime import datetime, time, timedelta, timezone

import test_school
from test_school import app, db, User, Classroom
from academic_planning import local_today, utc_boundary


class ParentPortalTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login

    @property
    def m(self):
        return app.extensions["ageb_models"]

    def data(self):
        m = self.m
        self.first = self.ids["learner"]
        self.second = self.ids["second"]
        self.parent = self.ids["parent"]
        self.today = local_today()
        today = self.today
        other = User(full_name="Unlinked learner", email="unlinked@example.test", role="learner",
                     approved=True, active=True, password_hash="not-a-login")
        db.session.add(other); db.session.flush()
        self.other = other.id
        routing = app.extensions["ageb_class_routing"]
        for uid, grade in ((self.first,"P4"),(self.second,"S2"),(self.other,"P6")):
            routing["confirmed"](uid,grade)
        self.rooms = {}
        for label,level,grade,subject in (("Blue maths","Primary","P4","Mathematics"),
            ("Blue science","Primary","P4","Science"),("Green history","O'Level","S2","History"),
            ("Secret group","Primary","P6","English"),("French language","Language",None,"French"),
            ("Old subject","Primary","P3","Art")):
            room = Classroom(name=label,level=level,subject=subject,created_by_id=self.ids["teacher"])
            db.session.add(room);db.session.flush()
            self.rooms[label]=room.id
            if grade: routing["tag_room"](room,grade)
        for uid,r in ((self.first,"Blue maths"),(self.first,"French language"),
                      (self.second,"Green history"),(self.other,"Secret group"),(self.first,"Old subject")):
            db.session.add(m["Enrollment"](learner_id=uid,room_id=self.rooms[r]))
        for uid,pid in ((self.first,self.parent),(self.second,self.parent),(self.other,self.ids["otherparent"])):
            db.session.add(m["ParentLink"](parent_id=pid,learner_id=uid))
        self.fees={}
        for uid,term,amount,paid in ((self.first,"BLUE BILL",200000,50000),(self.second,"GREEN BILL",450000,90000),
                                     (self.other,"SECRET BILL",800000,0)):
            f=m["Fee"](learner_id=uid,term=term,amount=amount,paid=paid);db.session.add(f);db.session.flush()
            self.fees[uid]=f.id
        db.session.add(m["PaymentMethod"](code="bank",enabled=True,instructions="Synthetic bank instruction"))
        db.session.add(m["PaymentClaim"](fee_id=self.fees[self.first],payer_id=self.parent,method="bank",
                                        reference="TESTPENDING",amount=25000,status="Pending"))
        for i,(room,title,cancel) in enumerate((("Blue maths","Blue current lesson",False),
          ("Blue science","Same grade not enrolled",False),("Green history","Green current lesson",False),
          ("Secret group","Secret current lesson",False),("French language","French current lesson",False),
          ("Old subject","Wrong grade lesson",False),("Blue maths","Blue cancelled lesson",True))):
            db.session.add(m["ScheduleEntry"](room_id=self.rooms[room],title=title,day=today+timedelta(days=1),
                           start_time=time(8+i,0),end_time=time(8+i,45),cancelled=cancel))
        for uid,room,task,mark,total in ((self.first,"Blue maths","BLUE TEST",15,20),
                                        (self.first,"Old subject","Historic marked work",5,10),
                                        (self.second,"Green history","GREEN TEST",9,10),
                                        (self.other,"Secret group","SECRET TEST",1,10)):
            a=m["Assessment"](room_id=self.rooms[room],kind="Assignment",title=task,questions="PRIVATE EXAM QUESTIONS",due=today,total=total)
            db.session.add(a);db.session.flush()
            db.session.add(m["Submission"](assessment_id=a.id,learner_id=uid,answer="PRIVATE ANSWER", mark=mark,feedback="PRIVATE FEEDBACK"))
        for room,title in (("Blue maths","Blue next exam"),("Blue science","Non-enrolled exam"),
                           ("Green history","Green next exam"),("Secret group","Secret next exam")):
            db.session.add(m["Assessment"](room_id=self.rooms[room],kind="Examination",title=title,questions="HIDDEN EXAM",due=today+timedelta(days=3),total=20))
        db.session.add_all([m["Attendance"](room_id=self.rooms["Blue maths"],learner_id=self.first,day=today,status="Present"),
                            m["Attendance"](room_id=self.rooms["French language"],learner_id=self.first,day=today,status="Absent"),
                            m["Attendance"](room_id=self.rooms["Old subject"],learner_id=self.first,day=today,status="Excused")])
        live=m["LiveLessonRecord"](room_id=self.rooms["Blue maths"],host_id=self.ids["teacher"],topic="Live lesson",
                  opened_at=utc_boundary(today)+timedelta(hours=1),expires=utc_boundary(today)+timedelta(hours=2))
        db.session.add(live);db.session.flush()
        db.session.add(m["LiveAttendance"](lesson_id=live.id,learner_id=self.first,status="Pending"))
        for room,aud,title,archived in ((None,"parent","School-wide parent notice",False),
             ("Blue maths","all","Blue class notice",False),("Green history","parent","Green class notice",False),
             ("Blue science","parent","Notice in non-enrolled room",False),("Secret group","parent","Secret notice",False),
             ("Blue maths","learner","Learner-only notice",False),("Blue maths","parent","Archived notice",True)):
            db.session.add(m["Announcement"](owner_id=self.ids["admin"],room_id=self.rooms.get(room),audience=aud,title=title,
                                            body="Notice text",archived=archived))
        self.threads={}
        for uid,pid,room in ((self.first,self.parent,"Blue maths"),(self.second,self.parent,"Green history"),
                              (self.other,self.ids["otherparent"],"Secret group")):
            t=m["ParentConversation"](parent_id=pid,learner_id=uid,room_id=self.rooms[room],updated=datetime.now(timezone.utc).replace(tzinfo=None))
            db.session.add(t);db.session.flush();self.threads[uid]=t.id
            db.session.add(m["ParentMessage"](conversation_id=t.id,author_id=self.ids["teacher"],text="Private conversation "+room))
        db.session.commit()

    def test_parent_overview_child_data_and_privacy(self):
        self.data();self.login("parent")
        r=self.c.get("/parent-overview")
        self.assertEqual(r.status_code,200,r.data[:400])
        for v in (b"Primary 4 (P4)",b"66.7%",b"20/30",b"50.0%",b"1 pending",b"25.0%",b"UGX 150,000",
                  b"BLUE BILL",b"Blue current lesson",b"Same grade not enrolled",b"French current lesson",
                  b"Blue cancelled lesson",b"Blue next exam",b"School-wide parent notice",b"Blue class notice"):
            self.assertIn(v,r.data,v)
        for v in (b"GREEN BILL",b"SECRET BILL",b"Green current lesson",b"Secret current lesson",b"Wrong grade lesson",
                  b"Green next exam",b"Secret next exam",b"Non-enrolled exam",b"Notice in non-enrolled room",
                  b"Green class notice",b"Secret notice",b"Learner-only notice",b"Archived notice",
                  b"PRIVATE ANSWER",b"PRIVATE EXAM QUESTIONS",b"PRIVATE FEEDBACK",b"HIDDEN EXAM",
                  b"Private conversation",b"unlinked@example.test"):
            self.assertNotIn(v,r.data,v)
        self.assertIn("no-store",r.headers["Cache-Control"])
        self.assertIn("noindex",r.headers["X-Robots-Tag"])
        self.assertIn(f"/parent-messages/{self.threads[self.first]}".encode(),r.data)
        self.assertNotIn(f"/parent-messages/{self.threads[self.second]}".encode(),r.data)
        r=self.c.get(f"/parent-overview?child={self.second}")
        for v in (b"Senior 2 (S2)",b"90.0%",b"GREEN BILL",b"Green current lesson",b"Green next exam",b"Green class notice"):
            self.assertIn(v,r.data,v)
        self.assertNotIn(b"BLUE BILL",r.data)

    def test_filtered_pages_and_links(self):
        self.data();self.login("parent")
        cases=(("/timetable","Blue current lesson","Green current lesson"),
               ("/tuition/payments","BLUE BILL","GREEN BILL"),
               ("/announcements","Blue class notice","Green class notice"),
               ("/parent-messages","Blue maths","Green history"))
        for path,visible,hidden in cases:
            query=f"?child={self.first}"
            if path=="/timetable": query+=f"&week={self.today+timedelta(days=1)}"
            r=self.c.get(path+query)
            self.assertEqual(r.status_code,200,path)
            self.assertIn(visible.encode(),r.data)
            self.assertNotIn(hidden.encode(),r.data)
            self.assertEqual(self.c.get(path+f"?child={self.other}").status_code,403)
            self.assertEqual(self.c.get(path+"?child=oops").status_code,400)
        r=self.c.get(f"/tuition/payments?child={self.first}&method=manual")
        self.assertIn(f'child={self.first}'.encode(),r.data)
        self.assertNotIn(b"GREEN BILL",r.data)
        self.assertEqual(self.c.get(f"/timetable?child={self.first}&room={self.rooms['Green history']}").status_code,403)
        self.assertEqual(self.c.get(f"/parent-messages/{self.threads[self.other]}").status_code,403)
        self.assertIn(b"Open parent portal",self.c.get("/dashboard").data)
        self.post(f"/tuition/payments?child={self.first}",dict(fee_id=self.fees[self.second],method="bank",reference="BADCHILD",amount=1000),status=403)
        self.assertIsNone(self.m["PaymentClaim"].query.filter_by(reference="BADCHILD").first())
        with patch("gateway.enabled",return_value=True),patch("gateway.create_order") as order:
            self.post(f"/tuition/checkout?child={self.first}",dict(fee_id=self.fees[self.second],amount=1000),status=403)
            order.assert_not_called()
            self.assertEqual(self.m["OnlinePayment"].query.count(),0)
        self.post(f"/tuition/payments?child={self.first}",dict(fee_id=self.fees[self.first],method="bank",reference="FRESHREFERENCE",amount=1000))
        self.assertEqual(db.session.get(self.m["Fee"],self.fees[self.first]).paid,50000)

    def test_revoked_link_inactive_and_wrong_role(self):
        self.data();self.login("parent")
        for endpoint in ("/parent-overview","/timetable","/tuition/payments","/announcements","/parent-messages"):
            self.assertEqual(self.c.get(endpoint+f"?child={self.other}").status_code,403)
        db.session.delete(db.session.get(self.m["ParentLink"],(self.parent,self.first)));db.session.commit()
        self.assertEqual(self.c.get(f"/parent-overview?child={self.first}").status_code,403)
        self.assertEqual(self.c.get(f"/parent-messages/{self.threads[self.first]}").status_code,403)
        db.session.get(User,self.second).active=False;db.session.commit()
        self.assertEqual(self.c.get(f"/parent-overview?child={self.second}").status_code,403)
        self.assertIn(b"No linked learners yet",self.c.get("/parent-overview").data)
        for role in ("learner","teacher","admin"):
            self.login(role)
            self.assertEqual(self.c.get("/parent-overview").status_code,403)
            self.assertEqual(self.c.get(f"/timetable?child={self.first}").status_code,403)
        self.c=app.test_client()
        self.assertEqual(self.c.get("/parent-overview").status_code,302)

    def test_no_marks_no_bills_and_missing_class(self):
        self.login("parent")
        self.assertIn(b"No linked learners yet",self.c.get("/parent-overview").data)
        db.session.add(self.m["ParentLink"](parent_id=self.ids["parent"],learner_id=self.ids["learner"]))
        db.session.commit()
        r=self.c.get("/parent-overview")
        self.assertEqual(r.status_code,200)
        for v in (b"No valid marks released",b"No tuition billed yet",b"No upcoming lessons",b"No private conversations yet",b"Not confirmed"):
            self.assertIn(v,r.data)
        self.assertNotIn(b"0.0%",r.data)
