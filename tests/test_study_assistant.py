import os
import unittest
from unittest.mock import patch
import test_school
from test_school import app, db, Classroom, User
from study_topics import TOPICS, LEVELS

class StudyAssistantTest(unittest.TestCase):
    setUp = test_school.SchoolTest.setUp
    tearDown = test_school.SchoolTest.tearDown
    csrf = test_school.SchoolTest.csrf
    post = test_school.SchoolTest.post
    login = test_school.SchoolTest.login
    @property
    def m(self): return app.extensions["ageb_models"]

    def create_room(self):
        self.login("teacher")
        self.post("/classrooms", dict(name="P4 Maths", level="Primary", academic_class="P4",
                                      subject="Mathematics"), "/classrooms")
        rid = Classroom.query.one().id
        room = f"/classrooms/{rid}"
        self.post(room+"/enrol", dict(learner_id=self.ids["learner"]), room)
        return room

    def test_catalogue_and_practice(self):
        self.assertEqual(len(TOPICS), 18)
        self.assertEqual(set(t["level"] for t in TOPICS.values()), set(LEVELS))
        self.assertEqual(self.c.get("/learning-centre/study").status_code, 302)
        self.login("learner")
        with patch("stage18.draft_from_ai") as ai:
            response = self.c.get("/learning-centre/study")
            self.assertEqual(response.status_code, 200)
            self.assertIn("no-store", response.headers["Cache-Control"])
            for term in ["Kiswahili", "Arabic", "French", "Computer skills", "Adult education"]:
                self.assertIn(term.encode(), response.data)
            filtered = self.c.get("/learning-centre/study?level=Primary")
            self.assertIn(b"Simple fractions", filtered.data)
            self.assertNotIn(b"Newton", filtered.data)
            self.assertEqual(self.c.get("/learning-centre/study?level=bad").status_code, 400)
            self.assertEqual(self.c.get("/learning-centre/study/not-found").status_code, 404)
            for slug, t in TOPICS.items():
                path = "/learning-centre/study/"+slug
                page = self.c.get(path)
                self.assertEqual(page.status_code, 200, slug)
                answers = {f"answer_{i}": str(q["correct"]) for i,q in enumerate(t["questions"])}
                self.assertEqual(len(answers), 3)
                result = self.post(path, answers, path, 200)
                self.assertIn(b"3 / 3 correct", result.data)
            path="/learning-centre/study/fractions"
            self.post(path, {"answer_0":"99","answer_1":"2","answer_2":"0"}, path, 400)
            self.post(path, {"answer_0":"1"}, path, 400)
            self.assertEqual(self.c.post(path,data={"answer_0":"1"}).status_code,400)
            response=self.post(path, {"answer_0":"0","answer_1":"2","answer_2":"0"}, path, 200)
            self.assertIn(b"2 / 3 correct", response.data)
            self.assertIn(b"Not quite", response.data)
            ai.assert_not_called()
            self.assertEqual(self.m["Submission"].query.count(), 0)
            self.assertEqual(self.m["Stage18Counter"].query.filter_by(key="ai:school").count(),0)

    def test_staff_draft_and_review(self):
        room=self.create_room()
        path=room+"/study-guide"
        revision=room+"/revision"
        self.assertIn(b"Prepare a study guide", self.c.get(revision).data)
        with patch.dict(os.environ, {"AGEB_AI_ENABLED":"0"}), patch("stage18.draft_from_ai") as ai:
            response=self.post(path, {"topic":"fractions","mode":"free"}, path, 200)
            self.assertIn(b"Built-in study guide",response.data)
            self.assertIn(b"Publish to classroom revision cards",response.data)
            self.assertEqual(self.m["Stage18RevisionCard"].query.count(),0)
            self.post(path, {"topic":"fractions","mode":"ai","confirm":"yes"}, path,400)
            self.post(path, {"topic":"someone@example.test","mode":"free"},path,400)
            ai.assert_not_called()
        fields=dict(topic="Fractions",question="Explain fractions",explanation="Reviewed <script>example</script>",reviewed="no")
        self.post(revision,fields,revision,400)
        self.assertEqual(self.m["Stage18RevisionCard"].query.count(),0)
        self.post(revision,dict(fields,reviewed="yes"),revision)
        card=self.m["Stage18RevisionCard"].query.one().id
        self.login("learner")
        self.assertIn(b"P4 Maths",self.c.get("/learning-centre/study").data)
        self.assertIn(b"Reviewed &lt;script&gt;example&lt;/script&gt;",self.c.get(revision).data)
        self.assertEqual(self.c.get(path).status_code,403)
        self.post(path,{"topic":"fractions","mode":"free"},"/dashboard",403)
        self.post(revision,dict(fields,reviewed="yes"),revision,403)
        for who in ("second","parent","other"):
            self.login(who)
            self.assertEqual(self.c.get(path).status_code,403)
            self.assertEqual(self.c.get(revision).status_code,403)
            if who != "parent":
                self.assertNotIn(b"P4 Maths",self.c.get("/learning-centre/study").data)
            else:
                self.assertEqual(self.c.get("/learning-centre/study").status_code,403)
        self.login("admin")
        self.assertEqual(self.c.get(path).status_code,200)
        self.post(revision+f"/{card}/archive",{},revision)
        self.login("learner")
        self.assertNotIn(b"Reviewed &lt;script&gt;",self.c.get(revision).data)

    def test_optional_ai_fixed_topic_and_shared_limit(self):
        room=self.create_room()
        path=room+"/study-guide"
        with patch.dict(os.environ,{"AGEB_AI_ENABLED":"1","OPENAI_API_KEY":"fake","AGEB_AI_MODEL":"fake"}), patch("stage18.draft_from_ai",return_value="Draft <script>not published</script>") as ai:
            self.post(path, {"topic":"fractions","mode":"ai"},path,400)
            self.post(path, {"topic":"private@email.test","mode":"ai","confirm":"yes"},path,400)
            ai.assert_not_called()
            response=self.post(path, {"topic":"fractions","mode":"ai","confirm":"yes","learner_name":"Private learner"},path,200)
            self.assertIn(b"Draft &lt;script&gt;not published&lt;/script&gt;",response.data)
            ai.assert_called_once_with("Primary","Simple topic explanation","Simple fractions")
            self.assertEqual(self.m["Stage18RevisionCard"].query.count(),0)
            counter=self.m["Stage18Counter"].query.filter_by(key="ai:school").one()
            self.assertEqual(counter.count,1)
            counter.count=10
            db.session.commit()
            self.post(path,{"topic":"fractions","mode":"ai","confirm":"yes"},path,200)
            self.assertEqual(ai.call_count,1)
            self.login("learner")
            self.post(path,{"topic":"fractions","mode":"ai","confirm":"yes"},"/dashboard",403)
            self.assertEqual(ai.call_count,1)

    def test_ai_failure_and_disabled_learner_access(self):
        room=self.create_room()
        path=room+"/study-guide"
        with patch.dict(os.environ, {"AGEB_AI_ENABLED":"1","OPENAI_API_KEY":"fake","AGEB_AI_MODEL":"fake"}), patch("stage18.draft_from_ai",side_effect=RuntimeError("secret provider details")):
            response=self.post(path, {"topic":"fractions","mode":"ai","confirm":"yes"},path,200)
            self.assertIn(b"optional AI service is unavailable",response.data)
            self.assertNotIn(b"secret provider details",response.data)
            self.assertEqual(self.m["Stage18RevisionCard"].query.count(),0)
        self.login("learner"); client=self.c
        u=db.session.get(User,self.ids["learner"]);u.active=False;db.session.commit()
        self.assertEqual(client.get("/learning-centre/study").status_code,302)
