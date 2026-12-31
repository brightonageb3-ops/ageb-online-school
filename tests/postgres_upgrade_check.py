"""Run ONLY on GitHub's disposable local PostgreSQL service; no school records."""
import os
from urllib.parse import urlsplit

url = urlsplit(os.environ.get("DATABASE_URL", ""))
if (os.environ.get("AGEB_DISPOSABLE_POSTGRES_TEST") != "1"
    or url.scheme != "postgresql" or url.hostname != "127.0.0.1"
    or url.port != 5432 or url.path != "/ageb_upgrade_test"
    or url.username != "ageb_test" or url.password != "disposable-test-only"):
    raise SystemExit("Refusing to run destructive fixture setup outside disposable CI database.")

import re
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from sqlalchemy import inspect
from app import app, db, User

app.config.update(TESTING=True)
m = app.extensions["ageb_models"]
with app.app_context():
    models = [m[k] for k in ("SchoolPolicy", "SchoolReport", "SchoolInvoice", "SchoolReceipt", "InstitutionExam", "InstitutionExamAttempt", "CommercialPrice", "CommercialOrder", "CommercialPlan", "CommercialReferral")]
    # Simulate the existing schema, before the new tables are added.
    for model in reversed(models):
        model.__table__.drop(db.engine)
    owner = User(full_name="Synthetic Owner", email="owner@example.test", role="admin", active=True, approved=True)
    owner.set_password("SyntheticTestPassword!123")
    school = m["PartnerSchool"](name="Synthetic School", district="Test", contact_name="Synthetic", contact_email="school@example.test", interest="Test", status="approved")
    learner = User(full_name="Synthetic Learner", email="learner@example.test", role="partner", active=True, approved=True)
    learner.set_password("SyntheticTestPassword!123")
    db.session.add_all([owner, school, learner])
    db.session.flush()
    sid, uid = school.id, learner.id
    db.session.add(m["PartnerMember"](user_id=uid, school_id=sid, role="learner", grade="P4", active=True))
    db.session.commit()
    db.create_all()
    assert all(inspect(db.engine).has_table(model.__tablename__) for model in models)
    assert db.session.get(m["PartnerSchool"], sid).name == "Synthetic School"
    assert db.session.get(m["PartnerMember"], uid).school_id == sid

def csrf(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return re.search(rb'name="csrf_token" value="([^"]+)"', response.data).group(1).decode()

def signed_client():
    client = app.test_client()
    r = client.post("/login", data={"email":"owner@example.test","password":"SyntheticTestPassword!123","csrf_token":csrf(client,"/login")})
    assert r.status_code == 302 and "/dashboard" in r.location
    return client

office = f"/partners/schools/{sid}/office"
path = f"/partners/schools/{sid}/invoices"
client = signed_client()
r = client.post(path, data={"csrf_token":csrf(client,office),"period":"2027 Term 1","description":"Synthetic agreed access","amount":"100","due":"2027-03-01","confirm":"yes"})
assert r.status_code == 302, r.status_code
with app.app_context():
    iid = m["SchoolInvoice"].query.one().id
invoice = f"{path}/{iid}"
clients = [signed_client(), signed_client()]
tokens = [csrf(c,invoice) for c in clients]
gate = Barrier(2)
def payment(i):
    gate.wait(timeout=10)
    return clients[i].post(invoice+"/payment",data={"csrf_token":tokens[i],"amount":"80","reference":f"SYNTHETIC-{i}","confirm":"yes"}).status_code
with ThreadPoolExecutor(max_workers=2) as pool:
    results = sorted(pool.map(payment,range(2)))
assert results == [302,400], results
with app.app_context():
    receipts = m["SchoolReceipt"].query.all()
    assert len(receipts) == 1 and receipts[0].amount == 80
    assert db.session.get(m["PartnerMember"], uid).school_id == sid
# Verify commercial-only migration from the previously deployed school schema.
with app.app_context():
    commercial_models = [m[k] for k in ("CommercialPrice","CommercialOrder","CommercialPlan","CommercialReferral")]
    for model in reversed(commercial_models):
        model.__table__.drop(db.engine)
    db.create_all()
    assert all(inspect(db.engine).has_table(model.__tablename__) for model in commercial_models)
    assert db.session.get(m["SchoolInvoice"], iid).amount == 100
    assert m["SchoolReceipt"].query.one().amount == 80
    assert db.session.get(m["PartnerMember"], uid).school_id == sid
print("PostgreSQL migration preserved synthetic records including existing invoice and receipt; concurrent overpayment blocked.")
# Stage 24 introduces only independent additive tables. Verify the previous
# production-like schema can acquire them without changing old records.
with app.app_context():
    stage24_models = [m[k] for k in ("Stage24SchoolProfile","Stage24SchoolEnquiry","Stage24ReferralAgent","Stage24ReferralLead","Stage24SupportTicket","Stage24SupportMessage")]
    for model in reversed(stage24_models):
        model.__table__.drop(db.engine)
    db.create_all()
    assert all(inspect(db.engine).has_table(model.__tablename__) for model in stage24_models)
    assert db.session.get(m["PartnerMember"], uid).school_id == sid
    assert db.session.get(m["SchoolInvoice"], iid).amount == 100
    assert m["SchoolReceipt"].query.one().amount == 80
print("Stage 24 additive PostgreSQL migration preserved synthetic records.")

# Verify the new photo table can be added on a previously initialized DB,
# retaining accounts, school records, and existing payments.
with app.app_context():
    photo_model = m["ProfilePhoto"]
    photo_model.__table__.drop(db.engine)
    db.create_all()
    assert inspect(db.engine).has_table(photo_model.__tablename__)
    assert db.session.get(User, uid).email == "learner@example.test"
    assert db.session.get(m["PartnerMember"], uid).school_id == sid
    assert db.session.get(m["SchoolInvoice"], iid).amount == 100
    assert m["SchoolReceipt"].query.one().amount == 80
print("Additive profile-image migration preserved synthetic account, school and financial records.")
