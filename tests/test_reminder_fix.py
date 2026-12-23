import unittest
import test_school as base
from unittest.mock import patch
from app import app
class ReminderConnectionTests(unittest.TestCase):
    setUp=base.SchoolTest.setUp
    tearDown=base.SchoolTest.tearDown
    csrf=base.SchoolTest.csrf
    post=base.SchoolTest.post
    login=base.SchoolTest.login
    def test_custom_header_and_diagnostic(self):
        token="a"*43
        with patch.dict("os.environ",dict(AGEB_REMINDER_TOKEN=" "+token+"\n",BREVO_API_KEY="fake",BREVO_SENDER_EMAIL="test@example.com")),patch("lesson_reminders.send_reminder") as send:
            c=app.test_client()
            r=c.post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":token,"X-AGEB-Reminder-Check":"1"})
            self.assertEqual(r.status_code,200,r.data)
            self.assertTrue(r.json["authenticated"])
            send.assert_not_called()
            self.assertEqual(c.post("/jobs/lesson-reminders",headers={"X-AGEB-Reminder-Token":"b"*43}).status_code,403)
            self.assertEqual(c.post("/jobs/lesson-reminders").status_code,403)
            self.assertEqual(c.post("/jobs/lesson-reminders",headers={"Authorization":"Bearer "+token,"X-AGEB-Reminder-Check":"1"}).status_code,200)
            self.login("admin")
            r=self.c.get("/admin/reminders")
            self.assertIn(b"Effective length: 43",r.data)
            self.assertEqual(r.data.count(b"Scheduler connection diagnostics"),1)
            self.assertIn(b"<title>Email reminder status | AGEB</title>",r.data)
            self.assertNotIn(token.encode(),r.data)
            self.post("/admin/reminders/check-token",dict(token=token),"/admin/reminders")
            self.assertIn(b"Token matches",self.c.get("/admin/reminders").data)
            self.login("learner")
            self.post("/admin/reminders/check-token",dict(token=token),status=403)
    def test_admin_email_only(self):
        with patch.dict("os.environ",dict(AGEB_REMINDER_TOKEN="t"*43,BREVO_API_KEY="fake",BREVO_SENDER_EMAIL="test@example.com")),patch("lesson_reminders.send_email") as send:
            self.login("learner");self.post("/admin/reminders/test-email",dict(confirm="yes"),status=403)
            self.login("admin");self.post("/admin/reminders/test-email",dict(confirm="yes"),"/admin/reminders")
            self.assertEqual(send.call_args.args[0],"admin@example.com")
            self.post("/admin/reminders/test-email",dict(confirm="yes"),"/admin/reminders")
            self.assertEqual(send.call_count,1)
