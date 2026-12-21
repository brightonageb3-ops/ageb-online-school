AGEB ONLINE SCHOOL — STAGE 5: SCHOOL PLATFORM & TUITION PROGRESS
Education Without Limits.
21 December 2026

This is an upgraded copy of the Stage 4 Flask project. Your current live
Render website and GitHub repository have not been modified.

STAGE 5 ADDITIONS
- Learners and linked parents can select Manual Payment or Automatic Online
  Payment from two clearly labelled choices. Each choice shows availability.
  Manual payments require verified receiving details enabled by admin;
  automatic checkout requires a configured, approved provider account.
- The learner dashboard displays confirmed paid percentage, billed tuition,
  confirmed received and outstanding balance across all recorded periods.
- The parent dashboard displays each authorized linked learner separately.
- Each monthly or termly bill also shows its own percentage and progress bar.
  The admin tuition page and learner report show the same figures.
- Percentage = confirmed received / billed tuition x 100 (shown to one
  decimal, truncated so an almost fully paid bill does not show 100%).
  Pending claims, rejected claims and unverifiable payments do not increase
  progress. Verified reversals reduce the ledger and payment percentage.
  Zero billed tuition is displayed as "No tuition billed" rather than 100%.
- No live connection or deployment is made by installing this package.
- No new database schema changes are required for Stage 5.

STAGE 4 ADDITIONS
- Languages: Kiswahili, Arabic and French (starter activities displayed publicly).
- Adult and older learner education: literacy, numeracy, digital literacy and
  business skills.
- Computer and digital skills short courses: basic computing, Word, Excel,
  PowerPoint, internet/email, graphics/Canva, web design, Python, AI tools,
  marketing, computerised accounting and video editing.
- Each selected language, adult education or computer course is UGX 150,000
  per month. Regular school termly fees remain unchanged.
- A public course catalogue, programme selections during registration, learner
  requests and administrator review, expanded classroom categories.
- Teaching content beyond introductory language examples is added by teachers
  in the existing classroom tools. Schedules and durations must be confirmed.
- Optional manual payment references and receipt pages: methods disabled until
  admin enters verified school receiving instructions.
- Optional automatic Pesapal hosted checkout: verification from the provider's
  status API, amount/currency/reference validation, duplicate-credit protection,
  reversed payments and automatic printable school-branded receipts.
- Intended settlement bank: Stanbic Bank Uganda. The application is NOT connected
  to the bank or a real merchant account. See PAYMENTS_SETUP.txt.

WHAT IS INCLUDED
- Official badge (exact supplied WebP, unaltered) in header, favicon and reports.
- Public mobile-responsive website: Primary, O'Level and A'Level all subjects;
  Primary P2–P5 UGX 200,000, P6–P7 UGX 250,000, O/A Level UGX 350,000 per term.
- Kira-Kito, Wakiso District, Uganda; WhatsApp +256 769 793 990.
- Two AI-generated illustrative learning photographs, labelled as illustrations.
- Google verification tag, metadata, canonical URL, robots.txt and sitemap.xml.
- Learner registration, approval, administrator-created accounts, role-based access.
- Classroom enrolment, teacher assignment, PDF notes (max 5 MB), lesson text,
  and external HTTPS live lesson links.
- Written-answer assignments and exams with deadlines, single final submission,
  teacher marks and feedback. No automatic marking or exam proctoring.
- Attendance, verified parent accounts linked to learners, printable reports,
  termly/monthly fee ledger, optional manual reference review, and configurable
  Pesapal hosted online checkout (not activated for real money).
- Password changes, administrator-assisted password resets, audit of selected
  academic/admin actions, CSRF protection and access restrictions.

QUICK LOCAL START (WINDOWS)
1. Back up your existing Stage 2 folder and database. Never overwrite your original.
2. Extract this ZIP. Open the inner AGEB_ONLINE_SCHOOL_STAGE5 folder.
3. If you want to keep your existing Stage 2 LOCAL accounts:
   - Copy (do not move) your original instance\ageb_school.db into the new
     project's instance folder. Create the instance folder if necessary.
   - Do this BEFORE running the newer application. The two existing database
     tables remain unchanged; new tables are created at startup.
4. Double-click START_LOCAL.bat. If Windows asks whether to run the file, inspect
   the file first. It installs dependencies, prompts to create a first admin if
   needed and starts the local Flask server.
5. Visit http://127.0.0.1:5000 in your browser.
6. Sign in with your existing admin account or the one you created. Never share
   your password with anyone.

Manual commands (open CMD in the extracted INNER project folder):
    py -m venv .venv
    .venv\Scripts\activate
    py -m pip install -r requirements.txt
    py -m flask --app app create-admin
    py -m flask --app app run

HOW TO USE THE PLATFORM
Admin: approve registrations; create teachers, parents and learners; manage
classrooms; assign a classroom to a teacher; enrol learners; link verified
parents to their child; record tuition; inspect reports and activity.
Teacher: create classrooms or manage assigned classrooms. Add lessons and PDF
files; add a valid external meeting link if needed; post written assessments
with a due date; manually mark submissions; record attendance.
Learner: register, wait for admin approval and enrolment. Sign in to access
your classrooms, lessons, assessments and your own report.
Parent: request an account from school administration. A verified admin must
link you to the correct learner. You can then view only linked learners' reports.
To print a report: open the report, Ctrl+P, select Save as PDF or a printer.
All school staff must be verified before approval or parent linking.

IMPORTANT: DEPLOYMENT TO THE EXISTING RENDER SITE IS NOT AUTOMATIC.
Do NOT replace the working site until the local version is tested and your
persistent database is ready. Never commit passwords or the SQLite database.
This ZIP contains source code, not your previous user database.

PERSISTENT HOSTING CHECKLIST
A. Confirm local workflows using dummy/demo data first. Create a private backup
   of your existing GitHub version (tag or branch).
B. Obtain a persistent PostgreSQL database from your chosen provider. Pricing
   and free-tier limits vary; confirm current terms before relying on it.
   A temporary Render filesystem is NOT suitable for learner records.
C. In the existing Render service environment settings, set:
   SECRET_KEY        a random private value of at least 32 characters
   DATABASE_URL      the private PostgreSQL connection string
   COOKIE_SECURE     1
   AGEB_PRODUCTION   1
   If no administrator exists in the NEW PostgreSQL database and you cannot
   run the create-admin command on the server, temporarily set:
   AGEB_ADMIN_EMAIL     your own verified administrator email
   AGEB_ADMIN_PASSWORD  your unique strong initial password (12+ characters)
   The application creates the first administrator only when none exists.
   Remove the two bootstrap settings after successful creation and redeploy.
   Never send or paste these secrets into chat or GitHub.
   To move existing SQLite accounts into PostgreSQL, plan a private migration;
   this ZIP does not automatically transfer database contents between engines.
D. Upload the CONTENTS of the inner project folder into the same GitHub repository
   root, preserving paths exactly: app.py, school_modules.py, requirements.txt,
   templates/, static/, etc. Do not upload your instance folder, .venv, or secrets.
   Stage changes on a separate branch, review them, then merge/deploy deliberately.
   Keep the previous working revision for rollback.
E. Use build command: pip install -r requirements.txt
   Start command: gunicorn app:app
   Health endpoint: /health
   The provided render.yaml contains suggested settings; existing service settings
   need to be checked manually.
F. When service reports Live, verify / (homepage), /health (status OK),
   /sitemap.xml and /robots.txt. Check sign-in, enrolment, a dummy exam, mark,
   linked parent access and fee record in the actual deployed environment.
G. Only after passing real deployment checks, arrange private backups, recovery
   procedures, privacy/guardian consent, monitoring and security review before
   collecting real children's details. The supplied test suite is not an
   independent security audit. Add production rate limiting and password/session
   management appropriate for actual school use.

GOOGLE SEARCH
The code preserves your verification token and sitemap URL. Test the live
homepage after deployment, submit sitemap.xml if necessary and wait for
Google's indexing rather than repeatedly requesting it. Indexing is not guaranteed.

TESTS
Run: py -m unittest discover -s tests -v
These tests use an isolated temporary in-memory database and cover the public
routes, registration, approvals, enrolment, lessons and PDF downloads, exam
submissions, mark limits, attendance, fee ledger, parent links, role restrictions,
password reset/change, disabled login and CSRF. Do not enter real learner
information during testing.

LIMITATIONS
No actual live deployment, PostgreSQL migration, video-conferencing integration,
automatic exams, live merchant activation, email password recovery, parent QR access
cards, independent security audit or populated school records are included.
Teacher/learner photos are AI-generated illustrations, not documentary photos.
