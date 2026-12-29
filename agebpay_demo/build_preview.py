"""Generate a static, fictitious-data-only public preview from the real receipt component.

Run with the existing development requirements. No database, service secrets,
account information, payment credentials, or external network requests.
"""
from pathlib import Path
import shutil
from types import SimpleNamespace
from jinja2 import Environment, FileSystemLoader, select_autoescape

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'agebpay_demo'/'public'
OUT.mkdir(parents=True,exist_ok=True)
env=Environment(loader=FileSystemLoader(ROOT/'agebpay_portal'/'templates'),autoescape=select_autoescape(['html']))
def shell(title,body):
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="robots" content="noindex, nofollow"><meta name="referrer" content="no-referrer"><meta name="description" content="AGEB Pay pre-launch demonstration. No live payments."><title>{title} | AGEB Pay preview</title><link rel="stylesheet" href="pay.css"></head>
<body><header><nav class="wrap"><a class="brand" href="index.html"><img class="brand-logo" src="agebpay-logo.png" alt="AGEB Pay"></a><div class="navlinks"><a href="index.html">Overview</a><a href="school-dashboard.html">School demo</a><a href="business-dashboard.html">Business demo</a></div></nav></header>
<main class="wrap"><p class="notice no-print">PRE-LAUNCH DEMONSTRATION · Fictitious sample records only · No registration, banking, or collection of money</p>{body}</main>
<footer><div class="wrap"><strong>AGEB Pay</strong><span>Independent billing platform for education and commerce.</span><small>Development preview only. Do not submit real learner, customer, banking or payment information.</small></div></footer></body></html>"""

home="""<section class="hero"><div><p class="eyebrow">SCHOOLS &amp; BUSINESSES</p><h1>Every payment.<br>Clearly accounted for.</h1><p>See the planned AGEB Pay experience: one permanent merchant code for businesses, an individual tuition code for each learner, and distinct receipts showing the organization that issued them.</p><div class="actions"><a class="btn" href="school-dashboard.html">Explore school demo</a><a class="outline" href="business-dashboard.html">Explore business demo</a></div><p class="small">No live payments. This demonstration uses sample data only.</p></div>
<aside class="hero-panel"><p class="eyebrow">TUITION SAMPLE</p><h2>Example Community School (Demo)</h2><p>Term 1 tuition invoice</p><strong class="hero-amount">UGX 150,000</strong><div class="meter" aria-label="60% sample payment"><span class="sample-meter"></span></div><div class="split"><span>UGX 90,000 sample payment</span><span>60%</span></div><hr><div class="split"><span>Sample balance</span><strong>UGX 60,000</strong></div><p class="small">Illustration only. No real transaction.</p></aside></section>
<section class="section"><h2>One platform, two ways to work</h2><div class="grid two"><article><h3>Schools and education</h3><p>Each learner has an individual payment code. The school name, learner name, admission reference, invoice, term, installment and balance appear together on the receipt.</p><a href="school-receipt.html" class="outline">View sample tuition receipt</a></article><article><h3>Businesses and organizations</h3><p>A merchant code identifies the business. Everyday sales do not require a personal customer code, and each record has its own transaction reference.</p><a href="business-receipt.html" class="outline">View sample business receipt</a></article></div></section>
<section class="callout"><h2>Payment processing is not active</h2><p>Authorized bank and payment-provider arrangements, merchant onboarding, secure account controls and independent database validation are required before real payment services are enabled. This static preview has no accounts, forms, checkout or database.</p></section>"""
(OUT/'index.html').write_text(shell('Overview',home))
sample=env.get_template('receipt_content.html')
for kind in ('school','business'):
    school=kind=='school'
    name='Example Community School (Demo)' if school else 'Example Market Shop (Demo)'
    details=dict(organization_name=name,organization_kind=kind,organization_code='DEMO-ORG',
                 merchant_code=None if school else 'DEMO-APM-001',person_name='Sample Learner' if school else None,
                 person_code='DEMO-APL-001' if school else None,learner_ref='DEMO-ADM-001' if school else None,
                 invoice_number='DEMO-INV-001' if school else 'DEMO-SALE-001',
                 billing_period='2027 Term 1 (sample)' if school else 'Sample purchase',
                 description='Tuition fees (sample)' if school else 'Counter sale (sample)',
                 invoice_amount=150000 if school else 25000,previous_paid=0,amount=90000 if school else 25000,
                 total_paid=90000 if school else 25000,remaining=60000 if school else 0,currency='UGX')
    p=SimpleNamespace(status='verified',channel='Sandbox only',receipt='DEMO-NOT-VALID-001' if school else 'DEMO-NOT-VALID-002',reference='DEMO-REFERENCE-ONLY')
    content=sample.render(details=details,p=p,verified_at='Sample date only (EAT)',reversed_at='',logo_url='agebpay-logo.png')
    body='<article class="receipt"><a href="index.html" class="no-print">← Overview</a><p class="receipt-alert">SAMPLE ONLY — NOT VALID AS PROOF OF PAYMENT</p>'+content+'<p class="small no-print">Use your browser Print menu to print or save a sample PDF.</p></article>'
    (OUT/f'{kind}-receipt.html').write_text(shell('Sample '+kind+' receipt',body))
school_dashboard='''<div class="heading"><div><p class="eyebrow">SCHOOL DASHBOARD · DEMO</p><h1>Example Community School</h1><p>Tuition records · Sample data</p></div><span class="badge">Preview only</span></div>
<div class="grid kpis"><article><p>Total billed</p><strong>UGX 325,000</strong></article><article><p>Verified sample payments</p><strong>UGX 90,000</strong></article><article><p>Outstanding</p><strong>UGX 235,000</strong></article><article><p>Sample learners</p><strong>2</strong></article></div>
<section class="section"><h2>Learner payment codes</h2><div class="tablewrap"><table><thead><tr><th>Learner</th><th>Code</th><th>Fees</th><th>Paid</th><th>Balance</th></tr></thead><tbody><tr><td>Sample Learner</td><td>DEMO-APL-001</td><td>150,000</td><td>90,000</td><td>60,000</td></tr><tr><td>Sample Learner Two</td><td>DEMO-APL-002</td><td>175,000</td><td>0</td><td>175,000</td></tr></tbody></table></div></section>
<section class="section"><article><div class="split"><div><h3>Sample Learner · Term 1</h3><p>School name: Example Community School (Demo)</p><p>Tuition paid: UGX 90,000 of UGX 150,000 · 60%</p></div><a class="btn" href="school-receipt.html">View sample receipt</a></div><div class="meter" aria-label="60% sample payment"><span class="sample-meter"></span></div></article></section>
<p class="small">This sample dashboard cannot add learners, send payments or change these records.</p>'''
business_dashboard='''<div class="heading"><div><p class="eyebrow">BUSINESS DASHBOARD · DEMO</p><h1>Example Market Shop</h1><p>Merchant sales · Sample data</p></div><span class="badge">Preview only</span></div>
<section class="section"><article><p class="eyebrow">BUSINESS MERCHANT CODE</p><h2>DEMO-APM-001</h2><p>One merchant code for every sale. This demo code cannot receive any money.</p></article></section>
<div class="grid kpis"><article><p>Total sample sales</p><strong>UGX 40,000</strong></article><article><p>Verified sample records</p><strong>UGX 25,000</strong></article><article><p>Outstanding</p><strong>UGX 15,000</strong></article><article><p>Sales records</p><strong>2</strong></article></div>
<section class="section"><h2>Recent sales</h2><div class="tablewrap"><table><thead><tr><th>Sale reference</th><th>Description</th><th>Amount</th><th>Status</th></tr></thead><tbody><tr><td>DEMO-SALE-001</td><td>Counter sale</td><td>UGX 25,000</td><td>Sample verified</td></tr><tr><td>DEMO-SALE-002</td><td>Counter sale</td><td>UGX 15,000</td><td>Sample pending</td></tr></tbody></table></div></section>
<section class="section"><article><div class="split"><div><h3>Counter sale · UGX 25,000</h3><p>Customer account not required</p></div><a class="btn" href="business-receipt.html">View sample receipt</a></div></article></section><p class="small">No real sale, account registration or money transfer is possible.</p>'''
(OUT/'school-dashboard.html').write_text(shell('School dashboard',school_dashboard))
(OUT/'business-dashboard.html').write_text(shell('Business dashboard',business_dashboard))
shutil.copyfile(ROOT/'agebpay_portal'/'static'/'agebpay-logo.png',OUT/'agebpay-logo.png')
(OUT/'pay.css').write_text((ROOT/'agebpay_portal'/'static'/'pay.css').read_text())
(OUT/'robots.txt').write_text('User-agent: *\nDisallow: /\n')
