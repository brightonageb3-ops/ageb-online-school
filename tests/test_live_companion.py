import unittest
from datetime import timedelta

import test_school
from test_school import app, db, User, Classroom
from live_classrooms import utc_now


class CompanionTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login

    def start(self):
        self.login("teacher")
        self.post("/classrooms", dict(name="Live Maths", level="Primary", academic_class="P4",
                                      subject="Mathematics"), "/classrooms")
        self.room = f"/classrooms/{Classroom.query.one().id}"
        self.page = self.room + "/live/companion"
        self.state = self.page + "/state"
        self.payload = dict(topic="Fractions", meeting_url="https://meet.google.com/abc-defg-hij",
                            duration="60", host_ready="yes")
        self.post(self.room + "/enrol", dict(learner_id=self.ids["learner"]), self.room)
        self.post(self.room + "/live/start", self.payload, self.room)
        self.lid = self.c.get(self.state).json["lesson_id"]
        self.models = app.extensions["ageb_models"]

    def action(self, action, status=303, **fields):
        return self.post(self.page, dict(action=action, lesson_id=self.lid, **fields),
                         self.page, status)

    def test_board_participation_and_attendance(self):
        self.start()
        self.post(self.room + "/enrol", dict(learner_id=self.ids["second"]), self.room)
        self.action("publish", board="Fractions <script>alert(1)</script>", revision=0)
        self.login("learner")
        response = self.c.get(self.page)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"&lt;script&gt;", response.data)
        self.assertNotIn(b"<script>alert(1)</script>", response.data)
        state = self.c.get(self.state)
        self.assertIn("no-store", state.headers["Cache-Control"])
        self.assertNotIn(b"meet.google.com", state.data)
        self.assertNotIn("queue", state.json)
        self.assertFalse(state.json["mine"]["checked_in"])
        self.assertIsNone(self.models["LiveAttendance"].query.one().checked_in_at)
        self.action("checkin")
        a = self.models["LiveAttendance"].query.one()
        self.assertEqual(a.status, "Pending")
        checked = a.checked_in_at
        self.action("checkin")
        self.assertEqual(self.models["LiveAttendance"].query.one().checked_in_at, checked)
        self.action("raise", learner_id=self.ids["second"])
        self.action("question", question="Private fraction question")
        self.assertTrue(self.c.get(self.state).json["mine"]["hand"])
        self.action("question", 409, question="Second")
        self.login("second")
        other = self.c.get(self.state)
        self.assertNotIn(b"Private fraction question", other.data)
        self.assertFalse(other.json["mine"]["hand"])
        self.login("teacher")
        row = self.c.get(self.state).json["queue"][0]
        self.assertEqual(row["id"], self.ids["learner"])
        self.assertEqual(row["question"], "Private fraction question")
        self.action("answer", learner_id=self.ids["learner"])
        self.action("lower", learner_id=self.ids["learner"])
        self.assertEqual(self.c.get(self.state).json["queue"], [])
        self.login("learner")
        self.assertFalse(self.c.get(self.state).json["mine"]["pending"])
        self.action("question", question="Another")
        self.action("withdraw")
        self.assertEqual(self.c.get(self.state).json["mine"]["question"], "")

    def test_permissions_concurrency_and_close(self):
        self.start()
        self.action("publish", board="First note", revision=0)
        stale = self.action("publish", 409, board="Unsaved draft", revision=0)
        self.assertIn(b"Unsaved draft", stale.data)
        self.assertEqual(self.c.get(self.state).json["board"], "First note")
        for who in ("other", "parent", "second"):
            self.login(who)
            self.assertEqual(self.c.get(self.page).status_code, 403)
            self.assertEqual(self.c.get(self.state).status_code, 403)
            self.post(self.page, dict(action="raise", lesson_id=self.lid), "/dashboard", 403)
        self.login("learner")
        self.action("publish", 403, board="Forged", revision=1)
        self.action("question", 400, question="a" * 501)
        self.assertEqual(self.c.post(self.page, data={"action": "raise", "lesson_id": self.lid}).status_code, 400)
        self.action("question", question="Question")
        self.action("checkin")
        self.login("teacher")
        self.post(self.room + "/live/end", {}, self.room)
        self.assertFalse(self.c.get(self.state).json["open"])
        self.assertEqual(self.models["LiveParticipation"].query.count(), 0)
        self.assertEqual(self.models["LiveBoard"].query.count(), 0)
        self.assertEqual(self.models["LiveAttendance"].query.count(), 1)
        old = self.lid
        self.post(self.room + "/live/start", self.payload, self.room)
        self.assertNotEqual(self.c.get(self.state).json["lesson_id"], old)
        self.assertEqual(self.c.get(self.state).json["board"], "")
        self.action("publish", 409, board="Stale", revision=0)

    def test_expired_and_disabled(self):
        self.start()
        self.action("publish", board="Temporary note", revision=0)
        self.login("learner")
        self.action("question", question="Pending text")
        self.login("admin")
        self.post(f"/admin/users/{self.ids['learner']}/disable", {}, "/admin/users")
        self.login("teacher")
        self.assertEqual(self.c.get(self.state).json["queue"], [])
        self.models["LiveClass"].query.one().expires = utc_now() - timedelta(minutes=1)
        db.session.commit()
        self.assertEqual(self.c.get(self.state).json, {"open": False})
        self.post(self.room + "/live/start", self.payload, self.room)
        self.assertEqual(self.models["LiveParticipation"].query.count(), 0)
        self.assertEqual(self.models["LiveBoard"].query.count(), 0)

    def test_learner_deletion(self):
        self.start()
        self.login("learner")
        self.action("question", question="Remove my question")
        self.login("admin")
        uid = self.ids["learner"]
        self.post(f"/admin/users/{uid}/disable", {}, "/admin/users")
        self.post(f"/admin/learners/{uid}/delete", dict(confirm="DELETE"), "/admin/users")
        self.assertIsNone(db.session.get(User, uid))
        self.assertEqual(self.models["LiveParticipation"].query.count(), 0)
