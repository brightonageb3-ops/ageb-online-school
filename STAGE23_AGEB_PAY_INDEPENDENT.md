# AGEB Pay — independent development candidate

**Do not merge or deploy until separately approved.** This is a records-only prototype with an isolated automatic-confirmation simulator; it is not an authorized payment service. It contains no live Pesapal/Stanbic integration, bank account, automatic withdrawals, pooled collections or credentials. No real funds are accepted. No production school migration, data copying, or external API call was performed.

## Product structure

* Independent Flask service: `agebpay_portal.wsgi:app`. Its own URL, accounts, cookies, PostgreSQL database and secrets. Independent schools, companies and organizations can apply directly without a school-platform account.
* AGEB ONLINE SCHOOL remains its own web service with the existing data, tuition, school partners and Google verification untouched. The draft adds an admin "AGEB Pay control centre" and an approved partner school connection page.
* Separate codes: **APM-…** is the permanent business merchant code (derived from the existing organization identifier); **APL-…** is a permanent individual learner payment code generated from a newly authorized billing record with a unique school admission reference. Optional repeat-business customer references use APC-… internally, never required for a merchant sale. Every counter sale has a distinct APS-… reference, a verified receipt if confirmed, and no mandatory customer account/email. Public merchant-code lookup confirms only approved business name and intended amount; it never creates a transaction or discloses learner data. Parent accounts within the same school can redeem separate private invitations for siblings with the same email; no automatic linking merely by email or by entering a code. Learner code lookup is restricted to authorized signed-in payers.
* Whole-UGX invoices, whole-UGX invoices, up to six scheduled instalments, payment percentage and outstanding balance, merchant due/overdue dashboard, payer portal, alternate external payment reference submission and separate human review, unique receipt numbers, printable receipt records, statement match, correction/reversal without deleting the historical record, audit log and merchant-scoped CSV.
* School receipts display the exact registered/approved school and learner identity, admission reference, private payment code, invoice, term, reason, receipt number, method, reference, verified timestamp in EAT, invoice amount, installment amount and paid/balance totals at issuance. The school/learner names and totals are frozen in a receipt snapshot at review, not taken from payer-supplied form text; later corrections are clearly marked reversed without changing the original receipt. Older draft receipts lacking a snapshot must be reconciled before printing.
* Invite-only payer and finance accounts; independent merchant onboarding remains pending until an administrator reviews the organization's documents and eligibility. No bank information is captured.
* School-side bridge is disabled unless both configuration values are supplied. It uses HTTPS with no redirects, a signed request body/path/timestamp and replay protection. School admin and approved school coordinators must have enabled MFA and signed in with it before sending requests. Coordinators can see and link their own school only. School admins can request global aggregate status, review minimal merchant application metadata and approve/suspend records access; invitations expire in 20 minutes. AGEB Pay review controls never enable live payments. No learner/customer or bank information crosses this bridge; school names, opaque organization codes, status, and reviewing administrator IDs are the minimum data sent. The school and payment ledgers remain separate.

## Run a local synthetic demo (no production credentials)

From a checkout of the draft, using the project's Python environment:

```sh
pip install -r requirements.txt
flask --app agebpay_portal.wsgi init-db
flask --app agebpay_portal.wsgi create-admin
flask --app agebpay_portal.wsgi run --port 5001
```

Open http://127.0.0.1:5001. For local use a generated random session key is used per process unless a separate development key is supplied. Local SQLite persists under the app instance folder; do not commit the instance folder. Use fictitious data only. Create admin via CLI; do not publish a password or give the account to other organizations. Use a different browser profile or sign out between roles. Register, review as admin, sign in as owner. For schools, register a learner using the unique school admission reference and issue tuition invoices; invite the payer privately. For businesses, use the merchant code and issue a new counter sale without creating a customer; optionally add repeat-customer billing accounts. A different authorized reviewer verifies externally reported claims. A test receipt in automated tests is labeled TEST and cannot be issued by the running local or production portal; it uses an in-memory test database only and no provider call.

## Future separate deployment (not performed)

After separate approval and a private recovery checkpoint, use a new service, not the school service, with `gunicorn agebpay_portal.wsgi:app`, a distinct database/project, unique long random secret, HTTPS and `/health`. Set `AGEBPAY_PRODUCTION=1`, `AGEBPAY_DATABASE_URL`, `AGEBPAY_SECRET_KEY`, and `AGEBPAY_BRIDGE_KEY`. Initialize the separate schema through its own database CLI with backups and test migrations. The merchant-code and learner-code revision changes the never-deployed draft schema (nullable sale customer, unique school admission reference, payer-link table, sale idempotency key, and receipt identity/totals snapshot). Use a new synthetic local database for this version; preserve any prior demonstration data separately. Do not assume create_all migrates the older schema, or delete an existing database. A tested migration is required if retaining older draft records. Do not point either app at the other's database. School configuration: `AGEB_PAY_PORTAL_URL` (exact verified HTTPS origin) and `AGEB_PAY_BRIDGE_KEY` (same separate long bridge secret). Set only after private validation. Keep separate school/payment backups, rotate exposed credentials, protect environment secrets and never commit private learner/financial records.

## Before accepting money or marketing as an operational processor

* Agree merchant onboarding and individual settlement with a licensed payment provider/bank; confirm applicable business registration, tax, school licensing, privacy/data protection and payment-service obligations with the relevant authorities and provider. A personal bank account must not be presumed suitable for multi-merchant collections. Do not bypass KYC or collect funds on behalf of others. Each organization must have its own verified recipient account and authorized processing arrangement.
* This code is not a live payment API. A payment code is an internal identifier, not a bank-issued code. A future authorized integration must create actual payment orders, verify transactions server-to-server using provider credentials, match amount/currency/merchant/order/tracking reference, enforce idempotency, issue accurate receipts after verification, handle refunds/disputes and reconcile settlements. The synthetic test confirms only a fixture generated inside the test application.
* Add independent portal MFA, verified email and password recovery, explicit consent/privacy and data retention, cross-organization payer memberships, pagination and accessibility/usability tests (the current account model supports one organization per email; multiple explicitly invited learner records in the same organization are supported), rigorous security review, rate limits and lock/concurrency tests on the intended PostgreSQL service, restore testing, lawful accounting and support/complaints process. Existing portal limits reflect a pilot, not production scale. The current manual record workflow does not substitute for real bank confirmation. Separate school and merchant billing ledgers are not automatically synchronized to avoid duplicating existing records; a verified migration/reconciliation plan is needed before enabling such synchronization.
* Promote the future product as a proposed alternative, not a claim of exclusive features or superior performance. Suggested positioning: one independent billing platform for schools AND businesses, transparent installment balances, traceable receipts and optional school-network integration. Do not advertise AGEB Pay as collecting/settling funds until fully authorized and tested.

## Testing

Run each module individually (same pattern as existing regression workflow):

```sh
python -m unittest discover -s tests -p 'test_agebpay_portal.py'
python -m unittest discover -s tests -p 'test_agebpay_bridge.py'
```

Tests use synthetic in-memory SQLite, no live provider, no real school data, and no private credentials. CI on a draft PR also runs the existing school regression and disposable PostgreSQL school-upgrade tests. Standalone PostgreSQL transaction/concurrency and live provider tests remain separate pre-launch gates.

### Optional pre-launch static preview
The generated `agebpay_demo/public` directory is a separate fictitious-data-only demonstration of the receipt layout and proposed workflows. It contains no forms, database, user credentials, live integrations or real learner/customer data. It may be hosted on a free-tier static service **only with approval**; it is not the full independent web application or a functioning payment service. Rebuild the sample via `python agebpay_demo/build_preview.py`. Leave the full portal and school bridge undeployed until production-readiness checks and authorization are complete.

The proposed original AGEB Pay navy-and-teal logo is in `agebpay_portal/static/agebpay-logo.png` and used in the independent portal and receipts. The five preview pages show an overview, both example dashboards, and both example receipts. They must remain clearly marked synthetic and must not be connected to real payment endpoints.
