# Stage 20I — School Partnership and Collaboration System

## Pilot onboarding
- Schools use /school-partnerships. Only an authorized adult representative should submit the school name, district, contact and interests.
- AGEB administrator: Dashboard → School partnerships → Review school. Verify the representative and school outside the platform, then approve. A public application cannot grant access automatically.
- The AGEB administrator issues a coordinator invitation for an approved school. Send the displayed code privately to the verified representative; the recipient opens /partners/join, types the invitation email/code and creates a password. Codes expire after 72 hours, can be revoked and are stored only as SHA-256 hashes. Never publish or log invite codes. Duplicate existing AGEB emails cannot create partner accounts: use a separate authorized email.
- Coordinators invite verified teachers and learners for their school, including appropriate guardian/school permission. Teachers and learners have one assigned exact class; coordinators or AGEB may update it. Coordinators manage their own school's members, revoke invitations, disable or re-enable teachers and learners, and view school progress. Teachers have read-only progress for their own assigned class. Partner learners see their own practice results.
- Partner accounts use the ordinary AGEB sign-in with an isolated partner role, not legacy administrator, teacher or learner privileges. Password recovery is available after email verification using the existing optional email provider. Authenticator MFA is available; recommend enabling it, especially for coordinators.
- Suspension blocks all school lesson/management access and revokes unused invitations. Restoring approval does not re-enable explicitly disabled users or previously revoked codes.

## Shared learning
- AGEB administrators publish new collaborative lessons to explicitly selected schools: subject, class, host, Uganda-time start/end, notes, optional Google Meet link, optional authorized PDF (5 MB), and up to 3 optional practice questions.
- Partner teachers and learners may only see granted lessons matching their assigned class or all classes. Coordinators see all lessons granted to their school. AGEB can add/revoke school grants or archive/restore a lesson. No existing private AGEB classes, assessments, payment records or library materials are copied or exposed.
- External meeting links are available only through a CSRF-protected join action in the joining window (10 minutes before start to end). Host must manage admission, safety and meeting limits; revoking access cannot retract a previously opened link or downloaded PDF.
- Record self-confirmed material review or one automatically scored practice attempt. Opening a meeting link is recorded separately from completion and is not verified attendance. These are practice results, not formal examination grades.
- The pilot does not provision separate tenant databases, delegated school administrators with global privileges, private partner-to-partner chat, automatic invitation email, fees, or a new video provider. Existing AGEB tools continue independently. Partner data is logically separated within the existing database. AGEB system administrators can see all partnership records.
- Pilot capacity: 300 members per school, 50 outstanding invitations per school, 5 MB per PDF. Lists are bounded; no additional paid services are required, but hosting/database/Google Meet limits still apply. Review capacity, backup strategy, and school/guardian consent before expanding.

## Deployment
Six additive tables: partner_school, partner_member, partner_invite, partner_lesson, partner_lesson_grant, partner_lesson_progress.
Existing app startup creates missing tables; no destructive migrations.
Run tests on synthetic SQLite only; PostgreSQL DDL compilation is checked.
