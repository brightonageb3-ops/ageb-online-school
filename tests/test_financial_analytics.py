"""Synthetic finance tests: private summaries, distinct streams, budgets, corrections."""
import csv
import io
import unittest
from datetime import date, timedelta
from academic_planning import utc_boundary, local_today
import test_school as base_test
from test_school import db, User, app
from financial_analytics import shift_month

class FinanceTest(unittest.TestCase):
    setUp=base_test.SchoolTest.setUp
    tearDown=base_test.SchoolTest.tearDown
    login=base_test.SchoolTest.login
    csrf=base_test.SchoolTest.csrf
    post=base_test.SchoolTest.post
    base='/admin/finance'
    @property
    def m(self):return app.extensions['ageb_models']
    @property
    def month(self):return local_today().replace(day=1)
    @property
    def path(self):return self.base+'?month='+self.month.strftime('%Y-%m')
    def export(self,month=None):
        p=self.base+'/export.csv?month='+(month or self.month).strftime('%Y-%m')
        r=self.c.get(p);self.assertEqual(r.status_code,200)
        self.assertIn('attachment',r.headers['Content-Disposition']);self.assertEqual(r.headers['Cache-Control'],'no-store')
        rows=list(csv.reader(io.StringIO(r.data.decode())))
        return {a[0]:a[1] for a in rows if len(a)==2},rows
    def cash(self,ref,amount,kind='Income',cat='Donations',day=None,voided=False):
        row=self.m['CashbookEntry'](date=day or self.month,kind=kind,category=cat,amount=amount,description='Synthetic transaction',reference=ref,created_by=self.ids['admin'],voided=voided)
        db.session.add(row);db.session.flush();return row.id
    def seed(self):
        m=self.m; month=self.month; lo=utc_boundary(month)
        f=m['Fee'](learner_id=self.ids['learner'],term='Synthetic term',amount=200000,paid=90000);db.session.add(f);db.session.flush()
        # Current verified statuses, including a payment just before the local month boundary.
        for ref,amt,status,stamp in [('MATCH-MANUAL',30000,'Verified',lo),('OLDER',10000,'Verified',lo-timedelta(seconds=1)),('UNPAID',15000,'Pending',None)]:
            db.session.add(m['PaymentClaim'](fee_id=f.id,payer_id=self.ids['learner'],method='bank',reference=ref,amount=amt,status=status,reviewed_by=self.ids['admin'] if stamp else None,reviewed_at=stamp))
        for ref,amt,mode,status,stamp in [('LIVE',20000,'live','Verified',lo),('TEST',5000,'sandbox','Verified',lo),('REVERSED',4000,'live','Reversed',lo),('WAITING',7000,'live','Needs review',None)]:
            db.session.add(m['OnlinePayment'](fee_id=f.id,payer_id=self.ids['learner'],reference=ref,mode=mode,amount=amt,status=status,verified_at=stamp))
        bill=m['PayrollBill'](teacher_id=self.ids['teacher'],month=month,basis='monthly',units=1,rate=60000,extras=10000,deductions=5000);db.session.add(bill);db.session.flush()
        for ref,amt,day,voided in [('PAY1',20000,month,False),('PAY2',10000,shift_month(month,1),False),('VOIDPAY',9000,month,True)]:
            db.session.add(m['PayrollPayment'](bill_id=bill.id,payment_date=day,amount=amt,method='bank',reference=ref,actor_id=self.ids['admin'],voided=voided))
        cash_id=self.cash('match-manual',30000,cat='Legacy matched record');self.cash('MARKET',40000,cat='Marketplace resource receipts');self.cash('GIFT',10000,cat='=1+1');self.cash('PAY1',20000,kind='Expense',cat='Staff payments');self.cash('VOID',99000,voided=True);self.cash('LAST',1000,day=month-timedelta(days=1));db.session.commit();return cash_id
    def test_separate_streams_and_boundary(self):
        self.seed();self.login('admin');data,rows=self.export()
        expected={'Cashbook other income (month)':80000,'Cashbook expenses (month)':20000,'Cashbook net (month)':60000,'Marketplace-tagged cashbook receipts (included in other income)':40000,'Verified manual tuition (verification month)':30000,'Verified live online tuition (verification month)':20000,'Payroll payments (payment month)':20000,'Payroll net bills (bill month)':65000,'Payments toward selected month bills (all dates)':30000,'Selected month payroll remaining (all dates)':35000,'Tuition billed (all periods)':200000,'Tuition recorded paid (all periods; may include sandbox and legacy credits)':90000,'Tuition outstanding (all periods)':110000,'Sandbox verified amount excluded from real receipt series (all periods)':5000,'Difference between bill credits and current verified records (all periods)':25000,'Pending manual claims (all periods; count)':1,'Pending manual claims (all periods; UGX)':15000,'Unresolved live payments (all periods; count)':1,'Unresolved live payments (all periods; UGX)':7000,'Possible matching cross-ledger cashbook references (month; count)':2}
        for k,v in expected.items():self.assertEqual(data[k],str(v),k)
        self.assertIn(['Income',"'=1+1",'10000'],rows)
        self.assertIn([self.month.strftime('%Y-%m'),'80000','20000','30000','20000','20000'],rows)
        self.assertIn([shift_month(self.month,-1).strftime('%Y-%m'),'1000','0','10000','0','0'],rows)
        page=self.c.get(self.path);self.assertEqual(page.status_code,200);self.assertIn(b'60,000',page.data);self.assertIn(b'no-store',page.headers['Cache-Control'].encode());self.assertNotIn(b'learner@example.com',page.data)
        self.assertNotIn('MATCH-MANUAL',str(rows))
    def test_adjustments_and_cashbook_void(self):
        cid=self.seed();self.login('admin');self.post(f'/admin/cashbook/{cid}/void',dict(reason='Correction',confirm='VOID'),'/admin/cashbook')
        data,_=self.export();self.assertEqual(data['Cashbook other income (month)'],'50000');self.assertEqual(data['Possible matching cross-ledger cashbook references (month; count)'],'1')
        claim=self.m['PaymentClaim'].query.filter_by(reference='MATCH-MANUAL').one();claim.status='Pending';db.session.commit()
        data,_=self.export();self.assertEqual(data['Verified manual tuition (verification month)'],'0')
        self.assertEqual(self.m['CashbookEntry'].query.filter_by(id=cid).one().voided,True)
    def test_budget_and_missing_csrf(self):
        self.login('admin');path=self.base+'/budget';f=dict(month=self.month.strftime('%Y-%m'),income_target=100000,expense_limit=60000,revision=0,confirm='yes')
        self.assertEqual(self.c.post(path,data=f).status_code,400)
        self.post(path,dict(f,income_target=-1),self.path,400)
        self.post(path,dict(f,confirm='no'),self.path,400)
        self.post(path,f,self.path);b=db.session.get(self.m['FinanceBudget'],self.month);self.assertEqual((b.income_target,b.revision),(100000,1))
        self.post(path,dict(f,expense_limit=80000),self.path,400)
        self.post(path,dict(f,expense_limit=75000,revision=1),self.path);b=db.session.get(self.m['FinanceBudget'],self.month);self.assertEqual((b.expense_limit,b.revision),(75000,2))
        self.assertEqual(self.m['Audit'].query.filter(self.m['Audit'].action.like('Cashbook budget%')).count(),2)
        self.assertEqual(self.m['CashbookEntry'].query.count(),0)
        data,_=self.export();self.assertEqual(data['Cashbook income target'],'100000');self.assertEqual(data['Cashbook expense limit'],'75000')
    def test_access_and_invalid_dates(self):
        self.assertEqual(self.c.get(self.base).status_code,302)
        self.assertEqual(self.c.get(self.base+'/export.csv').status_code,302)
        for role in ('teacher','learner','parent'):
            self.login(role);self.assertEqual(self.c.get(self.base).status_code,403);self.assertEqual(self.c.get(self.base+'/export.csv').status_code,403)
            self.post(self.base+'/budget',dict(month='2026-01',income_target=1,expense_limit=1,revision=0,confirm='yes'),'/dashboard',403)
        self.login('admin')
        for bad in ('2026-13','not-a-month','1999-01','2026-1'):
            self.assertEqual(self.c.get(self.base+'?month='+bad).status_code,400)
            self.assertEqual(self.c.get(self.base+'/export.csv?month='+bad).status_code,400)
        self.assertEqual(self.c.get(self.base+'?month=2099-12').status_code,200)
    def test_market_authorization_not_revenue(self):
        m=self.m;school=m['PartnerSchool'](name='Synthetic school',status='approved',contact_name='Synthetic person',contact_email='test@example.test',district='Wakiso',interest='Synthetic test');
        # Use the existing partner model's required fields as defined by the application.
        db.session.add(school);db.session.flush()
        r=m['MarketResource'](owner_id=self.ids['teacher'],title='Synthetic resource',subject='Math',grade='P4',kind='Notes',description='Test',rights='Original',price=50000,filename='test.pdf',size=5,pdf=b'%PDF-',status='published')
        db.session.add(r);db.session.flush();db.session.add(m['MarketGrant'](resource_id=r.id,school_id=school.id,price=50000,status='approved',verified_reference='Authorization only'));db.session.commit()
        u=User(full_name='Partner coordinator',email='partner@example.com',role='partner',active=True,approved=True);u.set_password('TestPassword!123');db.session.add(u);db.session.flush();db.session.add(m['PartnerMember'](user_id=u.id,school_id=school.id,role='coordinator'));db.session.commit()
        self.login('partner');self.assertEqual(self.c.get(self.base).status_code,403);self.assertEqual(self.c.get(self.base+'/export.csv').status_code,403)
        self.login('admin');data,_=self.export();self.assertEqual(data['Approved license fees (all periods; NOT confirmed cash)'],'50000');self.assertEqual(data['Marketplace-tagged cashbook receipts (included in other income)'],'0');self.assertEqual(data['Cashbook other income (month)'],'0')
