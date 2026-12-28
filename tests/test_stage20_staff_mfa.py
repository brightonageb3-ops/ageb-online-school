"""Staff MFA regression tests with synthetic accounts and codes only."""
import json
import re
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import pyotp
import test_school
from test_school import app, db, User
import staff_mfa

class StaffMFATests(unittest.TestCase):
    setUp=test_school.SchoolTest.setUp
    tearDown=test_school.SchoolTest.tearDown
    csrf=test_school.SchoolTest.csrf
    post=test_school.SchoolTest.post
    login=test_school.SchoolTest.login
    settings="/account/two-factor"
    challenge="/login/two-factor"
    password="TestPassword!123"

    def enable(self, who="admin"):
        self.login(who)
        old_hash=db.session.get(User,self.ids[who]).password_hash
        self.post(self.settings,{"action":"start","password":self.password},self.settings)
        setup=self.c.get(self.settings)
        seed=re.search(rb'<code>([A-Z2-7]{32})</code>',setup.data).group(1).decode()
        self.assertIn(b"data:image/svg+xml;base64,",setup.data)
        with self.c.session_transaction() as session:
            self.assertNotIn(seed,str(dict(session)))
        result=self.post(self.settings,{"action":"enable","password":self.password,
            "code":pyotp.TOTP(seed).at(staff_mfa.time.time()),"acknowledge":"yes"},self.settings,200)
        codes=[c.decode() for c in re.findall(rb'<code>([a-f0-9-]{35})</code>',result.data)]
        self.assertEqual(len(codes),8)
        row=db.session.get(app.extensions["ageb_models"]["StaffMFA"],self.ids[who])
        self.assertNotIn(seed,row.encrypted_seed)
        for code in codes:self.assertNotIn(code.replace("-",""),row.recovery_hashes)
        self.assertNotEqual(old_hash,db.session.get(User,self.ids[who]).password_hash)
        self.assertIn(b"no-store",result.headers["Cache-Control"].encode())
        return seed,codes

    def begin(self,who="admin",password=None):
        self.c=app.test_client()
        r=self.post("/login",{"email":who+"@example.com","password":password or self.password},"/login")
        self.assertIn(self.challenge,r.location)
        self.assertEqual(self.c.get("/admin/users").status_code,302)
        with self.c.session_transaction() as session:self.assertNotIn("_user_id",session)
        return self.c

    def test_staff_setup_and_replay(self):
        start=int(time.time())//30*30+5
        self.addCleanup(patch.stopall)
        patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:start)).start()
        self.login("admin"); old=self.c
        seed,codes=self.enable()
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.assertNotIn(seed.encode(), self.c.get(self.settings).data)
        self.assertEqual(old.get("/dashboard").status_code,302)
        self.begin()
        # Enrollment already consumed this time step.
        self.post(self.challenge,{"code":pyotp.TOTP(seed).at(staff_mfa.time.time())},self.challenge,200)
        self.assertEqual(self.c.get("/dashboard").status_code,302)
        advance=start+30
        with patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:advance)):
            fresh=pyotp.TOTP(seed).at(advance)
            r=self.post(self.challenge,{"code":fresh},self.challenge)
            self.assertIn("/dashboard",r.location)
            self.assertEqual(self.c.get("/admin/users").status_code,200)
            self.begin()
            self.post(self.challenge,{"code":fresh},self.challenge,200)
            self.assertEqual(self.c.get("/dashboard").status_code,302)

    def test_recovery_single_use_and_lost_phone(self):
        seed,codes=self.enable()
        self.begin()
        self.post(self.challenge,{"code":codes[0]},self.challenge)
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        row=db.session.get(app.extensions["ageb_models"]["StaffMFA"],self.ids["admin"])
        self.assertEqual(len(json.loads(row.recovery_hashes)),7)
        self.begin()
        self.post(self.challenge,{"code":codes[0]},self.challenge,200)
        self.post(self.challenge,{"code":codes[1]},self.challenge)
        self.post(self.settings,{"action":"disable","password":self.password,"acknowledge":"yes"},self.settings)
        self.assertIsNone(db.session.get(app.extensions["ageb_models"]["StaffMFA"],self.ids["admin"]))
        self.login("admin")

    def test_permissions_and_activation_validation(self):
        self.login("learner")
        self.assertEqual(self.c.get(self.settings).status_code,403)
        self.login("teacher")
        self.post(self.settings,{"action":"start","password":"wrong"},self.settings)
        self.assertNotIn(b"Manual setup key",self.c.get(self.settings).data)
        self.post(self.settings,{"action":"start","password":self.password},self.settings)
        self.post(self.settings,{"action":"enable","password":self.password,"code":"incorrect","acknowledge":"yes"},self.settings)
        self.assertIsNone(db.session.get(app.extensions["ageb_models"]["StaffMFA"],self.ids["teacher"]))
        self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.login("teacher")

    def test_expiry_and_rate_limit(self):
        start=int(time.time())//900*900+10
        self.addCleanup(patch.stopall)
        patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:start)).start()
        seed,codes=self.enable("teacher")
        self.begin("teacher")
        with self.c.session_transaction() as session:
            pending=dict(session["staff_mfa_pending"]);pending["until"]=0
            session["staff_mfa_pending"]=pending
        self.assertEqual(self.c.get(self.challenge).status_code,302)
        self.begin("teacher")
        # Setup has its own counter and does not consume login attempts.
        for _ in range(8):
            self.post(self.challenge,{"code":"invalid"},self.challenge,200)
        self.post(self.challenge,{"code":"invalid"},self.challenge,429)
        self.assertEqual(self.c.get("/dashboard").status_code,302)
        with patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:start+30)):
            self.post(self.challenge,{"code":pyotp.TOTP(seed).at(start+30)},self.challenge,429)
            self.post(self.challenge,{"code":codes[0]},self.challenge)
            self.assertEqual(self.c.get("/dashboard").status_code,200)
            self.assertEqual(self.c.get("/admin/users").status_code,403)
            self.begin("teacher")
            self.post(self.challenge,{"code":codes[0]},self.challenge,200)
            self.assertEqual(self.c.get("/dashboard").status_code,302)
            self.post(self.challenge,{"code":pyotp.TOTP(seed).at(start+30)},self.challenge)
            self.assertEqual(self.c.get("/dashboard").status_code,200)

    def test_admin_recovery_during_cooldown(self):
        start=int(time.time())//900*900+10
        self.addCleanup(patch.stopall)
        patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:start)).start()
        seed,codes=self.enable()
        self.begin()
        for _ in range(8):
            self.post(self.challenge,{"code":"invalid"},self.challenge,200)
        response=self.post(self.challenge,{"code":"invalid"},self.challenge,429)
        self.assertIn(b"unused recovery codes",response.data)
        self.assertEqual(self.c.get("/dashboard").status_code,302)
        # Six-digit guessing protection is maintained; strong recovery is allowed.
        with patch.object(staff_mfa,"time",SimpleNamespace(time=lambda:start+30)):
            self.post(self.challenge,{"code":pyotp.TOTP(seed).at(start+30)},self.challenge,429)
            self.post(self.challenge,{"code":codes[0]},self.challenge)
            self.assertEqual(self.c.get("/dashboard").status_code,200)
            # Successful recovery clears the login-specific attempt counter.
            self.begin()
            self.post(self.challenge,{"code":pyotp.TOTP(seed).at(start+30)},self.challenge)
            self.assertEqual(self.c.get("/dashboard").status_code,200)
        self.begin()
        self.post(self.challenge,{"code":codes[0]},self.challenge,200)
        self.assertEqual(self.c.get("/dashboard").status_code,302)

    def test_staff_password_cooldown_does_not_bypass_mfa(self):
        for who in ("admin","teacher"):
            seed,codes=self.enable(who)
            self.c=app.test_client()
            for _ in range(12):
                self.post("/login",{"email":who+"@example.com","password":"wrong"},"/login",200)
            self.post("/login",{"email":who+"@example.com","password":"wrong"},"/login",429)
            self.begin(who)
            self.post(self.challenge,{"code":codes[0]},self.challenge)
            self.assertEqual(self.c.get("/dashboard").status_code,200)
            self.assertEqual(self.c.get("/admin/users").status_code,200 if who=="admin" else 403)

    def test_password_change_does_not_remove_mfa(self):
        seed,codes=self.enable()
        self.post("/account/password",{"current_password":self.password,"new_password":"NewTestPassword!321","confirm":"NewTestPassword!321"},"/account/password")
        self.begin(password="NewTestPassword!321")
        self.post(self.challenge,{"code":codes[0]},self.challenge)
        self.assertEqual(self.c.get("/dashboard").status_code,200)

if __name__=="__main__":unittest.main()
