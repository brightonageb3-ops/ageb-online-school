"""Synthetic independent database tests. No live provider or school database used."""
import hashlib,hmac,json,re,secrets,time,unittest
from flask.testing import FlaskClient
from agebpay_portal.app import create_app,db,Org,Account,Customer,Bill,Entry,Match,Audit,provider_confirmation

PASS='SyntheticPassword!1234'
KEY='synthetic-bridge-key-not-for-deploy-123456'
class PortalClient(FlaskClient):
    def open(self,*args,**kwargs):
        with self.application.app_context():
            result=super().open(*args,**kwargs)
        db.session.expire_all()
        return result

class PortalTest(unittest.TestCase):
    def setUp(self):
        self.app=create_app(dict(TESTING=True,SQLALCHEMY_DATABASE_URI='sqlite://',SECRET_KEY='synthetic-test-key-not-for-deploy',AGEBPAY_BRIDGE_KEY=KEY))
        self.app.test_client_class=PortalClient
        self.ctx=self.app.app_context();self.ctx.push()
        self.c=self.app.test_client()
        admin=Account(email='admin@example.test',name='Platform reviewer',role='admin')
        admin.set_password(PASS);db.session.add(admin);db.session.commit()
    def tearDown(self):
        db.session.remove();db.drop_all();self.ctx.pop()
    def csrf(self,path):
        r=self.c.get(path);self.assertEqual(r.status_code,200,(path,r.status_code,r.data[:300]))
        token=re.search(rb'name="csrf_token" value="([^"]+)"',r.data)
        self.assertIsNotNone(token,path);return token.group(1).decode()
    def post(self,path,data,source,status=302):
        values=dict(data,csrf_token=self.csrf(source))
        r=self.c.post(path,data=values)
        db.session.expire_all()
        self.assertEqual(r.status_code,status,(path,r.status_code,r.data[:300]))
        return r
    def login(self,email):
        self.c=self.app.test_client()
        self.post('/login',dict(email=email,password=PASS),'/login')
    def register(self,name,kind,email,token='',status=302):
        self.c=self.app.test_client()
        self.post('/register',dict(organization=name,kind=kind,name='Owner',email=email,password=PASS,password_again=PASS,network_token=token,confirm='yes'),'/register',status)
        return Org.query.filter_by(name=name).first()
    def approve(self,org):
        self.login('admin@example.test')
        self.post(f'/platform/{org.id}/review',dict(action='approve',reason='Synthetic documents checked',documents_checked='yes',confirm='yes'),'/platform')
    def setup_bill(self):
        org=self.register('Example Academy','school','owner@example.test')
        self.login('owner@example.test');self.assertIn(b'Pending',self.c.get('/dashboard').data)
        self.post('/customers',dict(name='Test Learner',email='payer@example.test',confirm='yes'),'/dashboard',403)
        self.approve(org);self.login('owner@example.test')
        self.post('/customers',dict(name='Test Learner',email='payer@example.test',confirm='yes'),'/dashboard')
        person=Customer.query.one()
        data=dict(customer_id=person.id,period='2027 Term 1',description='Fees',amount='150000',part1='90000',due1='2027-02-01',part2='60000',due2='2027-03-01',confirm='yes')
        self.post('/bill',dict(data,part2='50000'),'/dashboard',400)
        self.post('/bill',data,'/dashboard')
        bill=Bill.query.one()
        return org,person,bill
    def invite(self,person):
        r=self.post('/invite',dict(role='payer',customer_id=person.id,confirm='yes'),'/dashboard',200)
        token=re.search(rb'<p class="code">([A-Za-z0-9_-]{43})</p>',r.data).group(1).decode()
        self.c=self.app.test_client()
        data=dict(token=token,email=person.email,name='Parent',password=PASS,password_again=PASS)
        self.post('/join',dict(data,email='wrong@example.test'),'/join',404)
        self.post('/join',data,'/join')
        self.post('/join',data,'/join',404)
        self.login(person.email)
    def bridge(self,path,data,nonce=None,key=KEY):
        raw=json.dumps(data,separators=(',',':')).encode();stamp=str(int(time.time()));nonce=nonce or secrets.token_hex(16)
        sig=hmac.new(key.encode(),'\n'.join(['POST',path,stamp,nonce,hashlib.sha256(raw).hexdigest()]).encode(),hashlib.sha256).hexdigest()
        r=self.c.post(path,data=raw,headers={'Content-Type':'application/json','X-AGEB-Time':stamp,'X-AGEB-Nonce':nonce,'X-AGEB-Signature':sig})
        db.session.expire_all();return r
    def test_landing_security_and_csrf(self):
        self.assertEqual(self.c.get('/').status_code,200)
        self.assertIn(b'AGEB Pay',self.c.get('/').data)
        self.assertFalse(self.c.get('/health').json['live_payments'])
        self.assertEqual(self.c.post('/register',data={}).status_code,400)
        self.assertIn("frame-ancestors 'none'",self.c.get('/').headers['Content-Security-Policy'])
    def test_invoice_receipt_reconciliation_and_tenant_isolation(self):
        org,person,bill=self.setup_bill();path=f'/bill/{bill.id}'
        self.invite(person)
        self.post(path+'/claim',dict(amount='90000',channel='Bank transfer',reference='EXT-12345',confirm='yes'),path)
        p=Entry.query.one();entry=path+f'/entry/{p.id}'
        self.assertEqual(self.c.get(path+f'/receipt/{p.id}').status_code,404)
        self.post(entry+'/review',dict(action='verify',reason='Claim checked',confirm='yes'),path,403)
        self.login('owner@example.test')
        self.post(entry+'/review',dict(action='verify',reason='Bank record checked externally',confirm='yes'),path)
        self.post(entry+'/review',dict(action='verify',reason='Repeat',confirm='yes'),path,409)
        self.assertIn(b'60.0%',self.c.get(path).data)
        self.assertIn(b'60,000',self.c.get(path).data)
        self.assertIn(b'External payment record receipt',self.c.get(path+f'/receipt/{p.id}').data)
        self.post(entry+'/match',dict(amount='89999',reference='STATEMENT-001',confirm='yes'),path,400)
        self.post(entry+'/match',dict(amount='90000',reference='STATEMENT-001',confirm='yes'),path)
        self.post(entry+'/match',dict(amount='90000',reference='STATEMENT-002',confirm='yes'),path,409)
        self.assertEqual(Match.query.count(),1)
        self.assertIn(b'90000',self.c.get('/report.csv').data)
        self.assertIn(b'Payment',self.c.get('/audit').data)
        other=self.register('Example Shop','business','shop@example.test')
        self.approve(other);self.login('shop@example.test')
        self.assertEqual(self.c.get(path).status_code,404)
        self.assertNotIn(b'Example Academy',self.c.get('/dashboard').data)
        self.assertNotIn(b'Test Learner',self.c.get('/report.csv').data)
        self.login('owner@example.test')
        self.post(entry+'/review',dict(action='reverse',reason='Wrong reference',confirm='yes'),path)
        self.assertIn(b'REVERSED RECORD',self.c.get(path+f'/receipt/{p.id}').data)
        self.assertIn(b'150,000',self.c.get(path).data)
        self.post(path+'/void',dict(reason='Corrected invoice',confirm='yes'),path)
        self.assertTrue(db.session.get(Bill,bill.id).voided)
    def test_reviewer_cannot_self_verify_and_duplicate_invoice(self):
        org,person,b=self.setup_bill();path=f'/bill/{b.id}'
        self.post('/bill',dict(customer_id=person.id,period='2027 Term 1',description='Fees',amount='150000',due='2027-03-01',confirm='yes'),'/dashboard',409)
        self.post(path+'/claim',dict(amount='50000',channel='Cash',reference='CASH-1234',confirm='yes'),path)
        p=Entry.query.one()
        self.post(path+f'/entry/{p.id}/review',dict(action='verify',reason='Self review',confirm='yes'),path,409)
    def test_network_invite_and_signed_admin_review(self):
        path='/api/network/invite';values=dict(school_key='AGEB-SCHOOL-9',school_name='Network School')
        self.assertEqual(self.bridge(path,values,key='invalid-key').status_code,403)
        nonce=secrets.token_hex(16);response=self.bridge(path,values,nonce=nonce)
        self.assertEqual(response.status_code,200);token=response.json['invitation_code']
        self.assertEqual(self.bridge(path,values,nonce=nonce).status_code,409)
        self.register('Ignored name','business','network@example.test',token)
        o=Org.query.filter_by(name='Network School').one();self.assertEqual(o.kind,'school')
        self.assertEqual(o.network_key,'AGEB-SCHOOL-9')
        self.assertEqual(self.bridge(path,values).status_code,409)
        result=self.bridge('/api/network/status',{'school_key':'AGEB-SCHOOL-9'}).json
        self.assertEqual(result,dict(linked=True,status='pending',live_payments=False))
        roster=self.bridge('/api/network/organizations',{}).json
        self.assertNotIn('network@example.test',str(roster))
        review=dict(code=o.code,action='approve',reason='Verified synthetic documents',actor='1')
        self.assertEqual(self.bridge('/api/network/review',review).status_code,400)
        self.assertEqual(self.bridge('/api/network/review',dict(review,documents_checked=True)).status_code,200)
        self.assertEqual(db.session.get(Org,o.id).status,'approved')
        self.assertEqual(self.bridge('/api/network/review',dict(review,action='suspend')).status_code,200)
    def test_synthetic_confirmation_isolated(self):
        org,person,b=self.setup_bill();path=f'/bill/{b.id}'
        self.post(path+'/test-order',dict(amount='25000',confirm='yes'),path)
        p=Entry.query.one()
        self.post(path+f'/entry/{p.id}/test-confirm',dict(confirm='yes'),path)
        self.post(path+f'/entry/{p.id}/test-confirm',dict(confirm='yes'),path)
        self.assertEqual(Entry.query.count(),1)
        self.assertIn(b'TEST RECEIPT',self.c.get(path+f'/receipt/{p.id}').data)
        self.assertTrue(p.receipt.startswith('TEST-'))
        self.app.config['TESTING']=False
        self.post(path+'/test-order',dict(amount='25000',confirm='yes'),path,404)
        self.assertIsNone(provider_confirmation(dict(amount=25000,currency='USD'),'ref','track',25000))
