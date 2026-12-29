"""Commercial catalog and billing: synthetic test data only."""
import unittest
from test_school import app,db
from test_school_partnerships import PartnershipTest

class CommercialTest(unittest.TestCase):
    setUp=PartnershipTest.setUp
    tearDown=PartnershipTest.tearDown
    csrf=PartnershipTest.csrf
    post=PartnershipTest.post
    login=PartnershipTest.login
    sign=PartnershipTest.sign
    school=PartnershipTest.school
    member=PartnershipTest.member
    m=PartnershipTest.m

    def test_price_snapshot_and_paid_activation(self):
        a=self.school();b=self.school("Beta School")
        self.member(a,"Alpha Coordinator","coordinator")
        self.member(b,"Beta Coordinator","coordinator")
        base=f"/partners/schools/{a}/commercial"
        self.sign("Alpha Coordinator")
        self.assertEqual(self.c.get(base).status_code,200)
        self.assertEqual(self.c.get(f"/partners/schools/{b}/commercial").status_code,403)
        self.assertEqual(self.c.get("/admin/commercial-services").status_code,403)
        self.post(base+"/request",dict(code="starter:50000:75",quantity=1,period="2027-01",confirm="yes"),base)
        order=self.m["CommercialOrder"].query.one();oid=order.id
        self.login("admin")
        self.post("/admin/commercial-services/prices/starter",dict(amount=60000,limit=80,confirm="yes"),"/admin/commercial-services")
        self.assertEqual(db.session.get(self.m["CommercialOrder"],oid).unit_price,50000)
        self.post(base+"/request",dict(code="starter:50000:75",quantity=1,period="2027-02",confirm="yes"),base,409)
        self.assertIn(b'60,000',self.c.get("/school-partnerships").data)
        review=f"{base}/{oid}/review"
        self.post(review,dict(action="invoice",due="2027-01-20",confirm="yes"),base)
        iid=db.session.get(self.m["CommercialOrder"],oid).invoice_id
        invoice=db.session.get(self.m["SchoolInvoice"],iid)
        self.assertEqual(invoice.amount,50000)
        self.post(review,dict(action="fulfil",confirm="yes"),base,409)
        ip=f"/partners/schools/{a}/invoices/{iid}"
        self.post(ip+"/payment",dict(amount=50000,reference="SYNTHETIC-1",confirm="yes"),ip)
        self.post(review,dict(action="fulfil",confirm="yes"),base)
        self.assertEqual(app.extensions["ageb_commercial_account_limit"](a),75)
        self.assertEqual(app.extensions["ageb_commercial_account_limit"](b),300)
        plan=db.session.get(self.m["CommercialPlan"],a)
        plan.account_limit=1;db.session.commit()
        self.post(f"/partners/schools/{a}/invite",dict(role="learner",email="new@example.test",grade="P4",confirm="yes"),base,400)
        self.post("/admin/commercial-services/referral",dict(school_id=a,referrer_id=b,order_id=oid,confirm="yes"),"/admin/commercial-services")
        self.post("/admin/commercial-services/referral",dict(school_id=a,referrer_id=b,order_id=oid,confirm="yes"),"/admin/commercial-services",409)
        self.assertEqual(self.m["CommercialReferral"].query.one().reward,20000)

    def test_validation_and_privacy(self):
        a=self.school();self.member(a,"Alpha Learner")
        self.sign("Alpha Learner")
        base=f"/partners/schools/{a}/commercial"
        self.assertEqual(self.c.get(base).status_code,403)
        self.login("admin")
        self.assertEqual(self.c.get("/admin/commercial-services").headers["X-Robots-Tag"],"noindex")
        self.post("/admin/commercial-services/prices/starter",dict(amount=-1,limit=80,confirm="yes"),"/admin/commercial-services",400)
        self.post(base+"/request",dict(code="exam:2000:0",quantity=301,period="demo",confirm="yes"),base,400)
        self.assertEqual(self.m["CommercialOrder"].query.count(),0)

# Imported fixture is not a test module export.
del PartnershipTest
