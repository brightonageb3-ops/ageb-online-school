"""School-side route isolation with synthetic data; no external HTTP."""
import os,unittest
from unittest.mock import patch
from test_school import app,db
import test_school_partnerships as fixtures
import ageb_pay_bridge as bridge

class BridgeTest(unittest.TestCase):
    setUp=fixtures.PartnershipTest.setUp;tearDown=fixtures.PartnershipTest.tearDown
    csrf=fixtures.PartnershipTest.csrf;post=fixtures.PartnershipTest.post;login=fixtures.PartnershipTest.login
    school=fixtures.PartnershipTest.school;member=fixtures.PartnershipTest.member;sign=fixtures.PartnershipTest.sign;m=fixtures.PartnershipTest.m
    def test_disabled_and_roles(self):
        a,b=self.school(),self.school('Beta School')
        self.member(a,'Alpha Coord','coordinator');self.member(a,'Alpha Learner')
        with patch.dict(os.environ,{'AGEB_PAY_PORTAL_URL':'','AGEB_PAY_BRIDGE_KEY':''}),patch('ageb_pay_bridge.exchange') as call:
            self.login('admin')
            r=self.c.get('/admin/ageb-pay')
            self.assertIn(b'Development',r.data)
            self.post('/admin/ageb-pay',dict(action='status',confirm='yes'),'/admin/ageb-pay',409)
            self.sign('Alpha Coord');self.assertEqual(self.c.get(f'/partners/schools/{a}/ageb-pay').status_code,200)
            self.assertEqual(self.c.get(f'/partners/schools/{b}/ageb-pay').status_code,403)
            self.assertEqual(self.c.get('/admin/ageb-pay').status_code,403)
            self.sign('Alpha Learner');self.assertEqual(self.c.get(f'/partners/schools/{a}/ageb-pay').status_code,403)
            call.assert_not_called()
    def test_config_and_status_validation(self):
        with patch.dict(os.environ,{'AGEB_PAY_PORTAL_URL':'https://pay.example.test','AGEB_PAY_BRIDGE_KEY':'x'*40}),patch('ageb_pay_bridge.exchange') as call:
            self.login('admin')
            r=self.c.get('/admin/ageb-pay');self.assertIn(b'Connection configured',r.data)
            self.post('/admin/ageb-pay',dict(action='status',confirm='yes'),'/admin/ageb-pay',403)
            call.assert_not_called()
        with patch.dict(os.environ,{'AGEB_PAY_PORTAL_URL':'https://pay.example.test@evil.test','AGEB_PAY_BRIDGE_KEY':'x'*40}):
            self.assertIsNone(bridge.configuration())
        self.assertIsNone(bridge.sanitized_status({'organizations':True,'approved':0,'network_linked':0},None))
        self.assertIsNone(bridge.sanitized_roster({'organizations':[{'code':'unknown'}]}))
    def test_verified_staff_connection_controls(self):
        a=self.school()
        self.login('admin')
        mfa=self.m['StaffMFA'](user_id=self.ids['admin'],encrypted_seed='synthetic-unused',recovery_hashes='[]',last_step=-1,version='synthetic-version')
        db.session.add(mfa);db.session.commit()
        with self.c.session_transaction() as session:session['staff_mfa_verified']='synthetic-version'
        code='APO-'+'A'*20
        with patch.dict(os.environ,{'AGEB_PAY_PORTAL_URL':'https://pay.example.test','AGEB_PAY_BRIDGE_KEY':'x'*40}),patch('ageb_pay_bridge.exchange') as call:
            call.return_value=dict(organizations=1,approved=0,network_linked=1,live_payments=False)
            r=self.post('/admin/ageb-pay',dict(action='status',confirm='yes'),'/admin/ageb-pay',200)
            self.assertIn(b'Organizations: 1',r.data)
            self.assertEqual(call.call_args.args[2],{})
            call.return_value=dict(invitation_code='x'*43,live_payments=False)
            r=self.post('/admin/ageb-pay',dict(action='invite',school_id=str(a),confirm='yes'),'/admin/ageb-pay',200)
            self.assertIn(b'x'*43,r.data)
            self.assertEqual(call.call_args.args[2],dict(school_key='AGEB-SCHOOL-'+str(a),school_name='Alpha School'))
            self.assertIn('no-store',r.headers['Cache-Control'])
            call.return_value=dict(organizations=[dict(code=code,name='Example Business',kind='business',status='pending',linked=False)],live_payments=False)
            r=self.post('/admin/ageb-pay',dict(action='roster',confirm='yes'),'/admin/ageb-pay',200)
            self.assertIn(b'Example Business',r.data)
            call.return_value=dict(code=code,status='approved',live_payments=False)
            r=self.post('/admin/ageb-pay',dict(action='review',code=code,decision='approve',documents_checked='yes',reason='Synthetic check',confirm='yes'),'/admin/ageb-pay',200)
            self.assertIn(b'Review recorded',r.data)
            self.assertEqual(call.call_args.args[1],'/api/network/review')
            self.assertEqual(call.call_args.args[2]['actor'],str(self.ids['admin']))
            self.assertEqual(self.m['Fee'].query.count(),0)
