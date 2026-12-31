"""Synthetic image and account fixtures; no real learner photos."""
import unittest
from io import BytesIO
from PIL import Image
from test_school import app, db, User
import test_school_partnerships as fixtures
import profile_images


def picture(color="blue", size=(1250, 800), fmt="JPEG"):
    stream = BytesIO()
    image = Image.new("RGB", size, color)
    exif = Image.Exif()
    exif[270] = "Synthetic private metadata"
    image.save(stream, fmt, exif=exif)
    stream.seek(0)
    return stream, "example.jpg" if fmt == "JPEG" else "example.png"


class ProfileImageTests(unittest.TestCase):
    setUp = fixtures.PartnershipTest.setUp
    tearDown = fixtures.PartnershipTest.tearDown
    csrf = fixtures.PartnershipTest.csrf
    post = fixtures.PartnershipTest.post
    login = fixtures.PartnershipTest.login
    sign = fixtures.PartnershipTest.sign
    school = fixtures.PartnershipTest.school
    member = fixtures.PartnershipTest.member
    invite = fixtures.PartnershipTest.invite
    m = fixtures.PartnershipTest.m

    photo = "/account/profile-photo"
    photo_image = photo + "/image"

    def register(self, email, status=302, **extra):
        self.c = app.test_client()
        assert b'capture="user"' in self.c.get("/register").data
        values = dict(full_name="Synthetic Learner", email=email, password="TestPassword!123",
                      confirm_password="TestPassword!123", course="primary", academic_class="P4")
        values.update(extra)
        return self.post("/register", values, "/register", status)

    def test_new_learner_photo_pending_then_approved(self):
        self.register("newphoto@example.com", profile_camera=picture(), photo_permission="yes")
        uid = User.query.filter_by(email="newphoto@example.com").one().id
        self.assertTrue(db.session.get(self.m["ProfilePhoto"], uid))
        self.assertEqual(self.c.get(self.photo_image).status_code, 302)
        self.c = app.test_client()
        r = self.post("/login", dict(email="newphoto@example.com",password="TestPassword!123"), "/login")
        self.assertIn("admission", r.location)
        image = self.c.get(self.photo_image)
        self.assertEqual(image.status_code, 200)
        self.assertEqual(image.mimetype, "image/webp")
        self.assertIn("no-store", image.headers["Cache-Control"])
        self.assertIn("noimageindex", image.headers["X-Robots-Tag"])
        self.assertEqual(image.headers["Cross-Origin-Resource-Policy"], "same-origin")
        decoded = Image.open(BytesIO(image.data))
        self.assertLessEqual(max(decoded.size), 384)
        self.assertFalse(decoded.getexif())
        self.assertNotIn(b"Synthetic private metadata", image.data)
        self.assertIn(self.photo_image.encode(), self.c.get(r.location).data)
        self.login("admin")
        self.post(f"/admin/users/{uid}/approve", {}, "/admin/users")
        self.login("newphoto")
        self.assertIn(self.photo_image.encode(), self.c.get("/dashboard").data)
        self.login("second")
        self.assertEqual(self.c.get(self.photo_image).status_code, 404)
        self.assertEqual(self.c.get(self.photo_image+"?uid="+str(uid)).status_code,404)

    def test_existing_teacher_replace_remove_and_validation(self):
        self.login("teacher")
        self.assertIn(b"Take a photo",self.c.get(self.photo).data)
        self.assertEqual(self.c.post(self.photo, data=dict(action="save", profile_photo=picture(),photo_permission="yes")).status_code,400)
        self.post(self.photo,dict(action="save",profile_photo=picture()),self.photo,400)
        self.post(self.photo,dict(action="save",profile_photo=(BytesIO(b"<svg>"),"fake.png"),photo_permission="yes"),self.photo,400)
        self.post(self.photo,dict(action="save",profile_photo=picture(),profile_camera=picture(),photo_permission="yes"),self.photo,400)
        self.post(self.photo,dict(action="save",profile_photo=(BytesIO(b"0"*(profile_images.MAX_INPUT+1)),"oversize.jpg"),photo_permission="yes"),self.photo,400)
        self.post(self.photo,dict(action="save",profile_photo=picture(),photo_permission="yes"),self.photo)
        first = self.c.get(self.photo_image).data
        self.assertIn(self.photo_image.encode(),self.c.get("/dashboard").data)
        self.post(self.photo,dict(action="save",profile_camera=picture("red"),photo_permission="yes"),self.photo)
        self.assertNotEqual(first,self.c.get(self.photo_image).data)
        self.post(self.photo,dict(action="remove"),self.photo)
        self.assertEqual(self.c.get(self.photo_image).status_code,404)
        self.assertEqual(self.m["ProfilePhoto"].query.count(),0)

    def test_failed_registration_does_not_create_user(self):
        self.register("badphoto@example.com",status=400,profile_photo=(BytesIO(b"not an image"),"bad.png"),photo_permission="yes")
        self.assertIsNone(User.query.filter_by(email="badphoto@example.com").first())
        self.register("noconsent@example.com",status=400,profile_photo=picture())
        self.assertIsNone(User.query.filter_by(email="noconsent@example.com").first())
        self.register("optional@example.com")
        self.assertEqual(self.m["ProfilePhoto"].query.count(),0)

    def test_admin_created_teacher_can_have_photo(self):
        self.login("admin")
        self.post("/admin/users/create",dict(full_name="Synthetic Teacher",email="newteacher@example.com",role="teacher",
                  password="TestPassword!123",profile_photo=picture(),photo_permission="yes"),"/admin/users/create")
        uid=User.query.filter_by(email="newteacher@example.com").one().id
        self.assertIsNotNone(db.session.get(self.m["ProfilePhoto"],uid))

    def test_school_registration_logo_review_and_scope(self):
        data=dict(school_name="Example Badge School",district="Wakiso",contact_name="Synthetic Adult",
                  email="badge@example.test",interest="Shared teaching",authority="yes")
        self.assertIn(b"Official school logo",self.c.get("/school-partnerships").data)
        self.post("/school-partnerships",dict(data,logo=(BytesIO(b"invalid"),"image.png")),"/school-partnerships",400)
        self.assertEqual(self.m["PartnerSchool"].query.count(),0)
        self.post("/school-partnerships",dict(data,logo=picture(fmt="PNG")),"/school-partnerships")
        sid=self.m["PartnerSchool"].query.one().id
        profile=db.session.get(self.m["Stage24SchoolProfile"],sid)
        self.assertEqual(profile.state,"draft")
        slug=profile.slug
        path=f"/partners/schools/{sid}/logo-settings"
        image=f"/partners/schools/{sid}/logo-image"
        self.assertEqual(self.c.get(image).status_code,302)
        self.assertEqual(self.c.get(f"/schools/{slug}/logo").status_code,404)
        self.login("admin")
        self.assertIn(image.encode(), self.c.get(f"/partners/schools/{sid}").data)
        self.assertEqual(self.c.get(image).status_code,200)
        self.post(f"/admin/partnerships/{sid}/status",dict(status="approved",confirm="yes"),f"/partners/schools/{sid}")
        self.member(sid,"Badge Coordinator","coordinator")
        self.member(sid,"Badge Learner")
        other=self.school("Other Example")
        self.member(other,"Other Coordinator","coordinator")
        self.sign("Badge Learner")
        self.assertEqual(self.c.get(image).status_code,200)
        self.assertEqual(self.c.get(path).status_code,403)
        # Use a real CSRF token on a forbidden action.
        self.post(path,dict(action="save",logo_permission="yes",logo=picture()),"/partners",403)
        self.sign("Other Coordinator")
        self.assertEqual(self.c.get(image).status_code,403)
        self.assertEqual(self.c.get(path).status_code,403)
        self.sign("Badge Coordinator")
        self.assertIn(image.encode(),self.c.get("/partners").data)
        self.post(path,dict(action="save",logo_permission="yes",logo=picture("red")),path)
        launch=f"/partners/schools/{sid}/launch"
        self.post(launch,dict(action="save",confirm="yes",about="Synthetic school",programmes="Primary",country="Uganda",
                   curriculum="Test",languages="English",preferred_currency="UGX"),launch)
        self.login("admin")
        self.post(launch,dict(action="publish",confirm="yes"),launch)
        self.c=app.test_client()
        self.assertEqual(self.c.get(f"/schools/{slug}/logo").status_code,200)
        self.sign("Badge Coordinator")
        self.post(path,dict(action="save",logo_permission="yes",logo=picture("green")),path)
        self.c=app.test_client()
        self.assertEqual(self.c.get(f"/schools/{slug}/logo").status_code,404)
        self.sign("Badge Coordinator")
        self.post(path,dict(action="remove",logo_permission="yes"),path)
        self.assertEqual(self.c.get(image).status_code,404)

    def test_invited_teacher_photo_and_suspended_members(self):
        sid=self.school()
        self.login("admin")
        code=self.invite(sid,role="teacher",email="invitephoto@example.com",grade="P4")
        self.c=app.test_client()
        self.post("/partners/join",dict(code=code,email="invitephoto@example.com",full_name="Invited Teacher",
             password="TestPassword!123",confirm="TestPassword!123",profile_photo=picture(),photo_permission="yes"),"/partners/join")
        self.login("invitephoto")
        self.assertIn(self.photo_image.encode(),self.c.get("/partners").data)
        self.assertEqual(self.c.get(self.photo_image).status_code,200)
        self.login("admin")
        self.post(f"/admin/partnerships/{sid}/status",dict(status="suspended",confirm="yes"),f"/partners/schools/{sid}")
        self.login("invitephoto")
        self.assertEqual(self.c.get(self.photo_image).status_code,403)

    def test_storage_quota_blocks_growth_not_removal(self):
        self.login("learner")
        self.post(self.photo,dict(action="save",profile_photo=picture(),photo_permission="yes"),self.photo)
        old=profile_images.TOTAL_IMAGE_BUDGET
        try:
            profile_images.TOTAL_IMAGE_BUDGET=1
            self.login("teacher")
            self.post(self.photo,dict(action="save",profile_photo=picture(),photo_permission="yes"),self.photo,400)
            self.login("learner")
            self.post(self.photo,dict(action="remove"),self.photo)
        finally:
            profile_images.TOTAL_IMAGE_BUDGET=old
        self.assertEqual(self.m["ProfilePhoto"].query.count(),0)

if __name__ == "__main__":
    unittest.main()
