# Stage 20H — Advanced School Communication and Notification Centre

## Use
From any approved member's dashboard or sidebar select **Notification centre**.
The inbox is derived from current school records rather than duplicating messages,
schedules or marks. Filter by category or unread status, open the relevant tool,
and mark individual or all current updates read. Reading is per account.
Schedule edits/cancellation and changes to released marks create new read-state keys.

- Announcements: last 30 days, with existing classroom and audience restrictions.
- Lessons: current and next seven days, including cancelled future periods and EAT
  start/end times. The timetable's existing exact-class routing is used; private
  notes, assessments and questions still require actual classroom enrollment.
- Assessments: unsubmitted ordinary or timed assessments due over the next 14
  days; timed exams include opening/closing time. Parents see authorized metadata
  per linked active approved child, not exam content.
- Results: marked submissions from the last 30 days or recently released timed
  results, scoped to the learner and their current enrollment. No question answers,
  marks, or feedback content are copied into the inbox. Marked old submissions
  may be absent; the report and assessment tools remain authoritative.
- Parent messages: recent incoming messages, with the existing conversation
  permissions. The inbox shows a link rather than copying message text.
- Academic questions: learners send short academic questions to their enrolled
  classroom. The assigned teacher or administrator responds once, with a school
  audit entry; all administrators can review. Other learners and parents cannot
  access the question. No peer messaging, chat rooms or attachments. Staff can
  view a queue of pending questions and filter answered questions.

Each category shows at most 40 matching records; academic question history lists
up to 100 matching records. These are in-app updates on page open/refresh, not
real-time push or a new bulk email/SMS/WhatsApp service. Existing opt-in lesson
reminders and parent messaging continue unchanged. No additional provider, paid
service, credentials, or settings are needed.

## Technical
Two additive tables: communication_notification_read and
communication_academic_question. The existing application startup db.create_all()
creates missing tables, with no destructive schema changes or existing data migration.
Read receipt writes are idempotent via PostgreSQL/SQLite conflict handling.
All new routes use verified active/approved account roles, session-level CSRF
protection and no-store/noindex responses. The administrator's learner removal
workflow explicitly deletes question and receipt rows; foreign keys also cascade
on learner removal. No change to tuition, payroll, or email settings.

Run tests in a synthetic test database:
python -m unittest discover -s tests
Never run tests against the production database.
