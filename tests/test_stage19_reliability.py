"""Exercise database failures without contacting production data."""
import unittest
from unittest.mock import patch

from sqlalchemy.exc import OperationalError, IntegrityError
from werkzeug.exceptions import InternalServerError

import test_school as fixtures
from test_school import app, db


class ReliabilityTests(unittest.TestCase):
    setUp = fixtures.SchoolTest.setUp
    tearDown = fixtures.SchoolTest.tearDown
    csrf = fixtures.SchoolTest.csrf
    post = fixtures.SchoolTest.post
    login = fixtures.SchoolTest.login

    def test_failed_session_load_has_database_independent_response(self):
        self.login("admin")
        failure = OperationalError("SELECT secret-data", {"email": "private@example.test"},
                                   Exception("SSL connection closed"), connection_invalidated=True)
        with patch.object(db.session, "get", side_effect=failure):
            result = self.c.get("/dashboard")
        self.assertEqual(result.status_code, 503)
        self.assertIn(b"Temporarily unavailable", result.data)
        self.assertNotIn(b"private@example.test", result.data)
        self.assertNotIn(b"secret-data", result.data)
        self.assertEqual(result.headers["Cache-Control"], "no-store")
        self.assertEqual(result.headers["Retry-After"], "30")
        # The original logged-in account can continue when the database returns.
        self.assertEqual(self.c.get("/dashboard").status_code, 200)

    def test_integrity_error_does_not_automatically_retry(self):
        failure = IntegrityError("INSERT private", {}, Exception("invalid constraint"))
        with patch.dict(app.view_functions, {"dashboard": lambda: (_ for _ in ()).throw(failure)}):
            result = self.c.get("/dashboard")
        self.assertEqual(result.status_code, 500)
        self.assertNotIn(b"INSERT private", result.data)
        self.assertEqual(result.headers["Cache-Control"], "no-store")

    def test_generic_500_page_does_not_depend_on_current_user(self):
        with patch.dict(app.view_functions, {"dashboard": lambda: (_ for _ in ()).throw(InternalServerError())}), \
             patch.object(db.session, "get", side_effect=AssertionError("Error page queried user")):
            result = self.c.get("/dashboard")
        self.assertEqual(result.status_code, 500)
        self.assertIn(b"Something went wrong", result.data)
        self.assertEqual(result.headers["X-Robots-Tag"], "noindex")


if __name__ == "__main__":
    unittest.main()
