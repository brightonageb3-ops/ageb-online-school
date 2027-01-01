# Stage 27 — Smart Operations Assistant

The assistant is a deterministic workflow engine using existing verified records. No third-party generative model, new paid service, payment provider, or continuous worker is added.

## Admin workflow

- Open **Admin assistant** (Smart Operations Assistant) from the administrator navigation.
- Existing learner admission policy, tuition threshold, published amounts, verified-email and payment safeguards remain unchanged. Learner processing remains opt-in by admin policy; previously registered applicants can explicitly prepare their own case only if they have exactly one valid request and no existing fee. Ambiguous or existing-bill cases remain manual.
- Partner schools remain pending until an authorized administrator independently verifies school identity, representative authority/contact and applicable arrangements (including payment, if required), then records a specific authorization under the prepared school application. The school queue is disabled by default. Enable it explicitly; the authenticated reminder job checks up to ten queued school authorizations per run and the admin can also run it on demand. It cannot automatically restore suspended/rejected schools or create accounts, issue payment receipts, or bypass the existing coordinator invitation/activation process.
- Authorization is tied to the exact application details and expires after seven days. A manual school status change cancels the outstanding authorization. Changed details, expired clearance, inactive reviewer, or conflicting account/membership go to review. Record actions are audited. A school representative activates their own portal after approval, using the existing Stage 26 email or manual invitation workflow. No email is automatically sent to a school on finalization.
- Prepared internal learner and school application records are assembled from stored data. Staff can print/save as PDF. They are not signed admission letters, certificates, legal agreements, or payment receipts; missing facts remain missing. Never enter private ID documents, bank details, or passwords into the review reference field.
- Operations dashboard shows pending admissions, school queue, payment claims, email jobs and support follow-up. Existing reminder, opt-in notification and exam processing are preserved. No unrestricted authority or generative decisions.

## Operating conditions

Existing GitHub Actions schedule and Render reminder token/email configuration must be enabled. Free web hosting may sleep and scheduled runs may be delayed. The existing scheduled curl request now retries temporary HTTP failures at most twice within a bounded window. The retry does not change the schedule or pre-existing per-record deduplication and is not a keep-alive. This is not an always-on hosting upgrade. No automatic bank payments, AGEB Pay activation or actual school/user approvals are performed by the release itself.

## Schema and rollback

Two additive tables: `operations_assistant_settings`, `partner_admission_clearance`. No production record migration, deletion or default activation. Roll back application code if necessary; retain additive records for audit and recovery. Verify database recovery readiness before deployment. Run isolated synthetic tests and disposable PostgreSQL compatibility checks before merge.
