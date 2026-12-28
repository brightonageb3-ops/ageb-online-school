# Stage 20 — Staff account protection

This release makes authenticator-based two-factor authentication available to administrators and teachers. It is optional; no existing account is enrolled automatically. Learner and parent sign-in remains unchanged.

## Staff setup
1. Sign in to the school. Open Dashboard, My account, Two-factor authentication.
2. Verify your current password and scan the setup QR code with an authenticator app (or enter the manual key).
3. Enter a current six-digit code. Save the eight recovery codes offline before leaving the page; they are shown once. Do not share these codes.
4. Subsequent sign-ins require the password and a fresh authenticator code or unused recovery code.

A recovery code works once. If the phone is lost, sign in with a recovery code and open two-factor settings within five minutes. Confirm your password and disable the old factor, then enroll your replacement phone. Password recovery alone does not remove two-factor protection. If both the authenticator and every recovery code are lost, contact the school for a separately verified recovery process; this release does not implement automatic staff-factor resets.

## Deployment and backup
The application creates an additive staff_mfa table through its existing startup schema initialization. No existing learner data is migrated or deleted. Staff enrollment and removal invalidate previous login sessions. Authenticator seeds are encrypted using a key derived from the application's SECRET_KEY; recovery codes are stored as hashes. Securely retain the production SECRET_KEY separately from database backups. Rotating it invalidates sessions and makes previously enrolled seeds unreadable; plan verified recovery and reenrollment if rotation is required. Never commit credentials, database dumps, recovery codes, or learner data to the public repository.

Existing Neon manual snapshots are not automatic backups. A private backup destination, encryption, retention, and a restore drill must be agreed before automating backups. Do not restore a snapshot directly into production as a test. No cloud service, hosting plan, or billing changes are made in this release.

## Verification
Run the tests with an isolated test database, never the production DATABASE_URL. The local tests exercise synthetic accounts, permissions, password changes, replay, recovery, rate limits and session invalidation. PostgreSQL concurrency and live authenticator setup still require verification after deployment. This is not a full security audit.

## Administrator access during cooldown
An active, approved administrator with the correct password may proceed even if
the password attempt counter has reached its limit. Other roles and incorrect
passwords retain the cooldown response. This deliberately prioritizes legitimate
administrator access; it makes password guessing less constrained for admins, so
use a strong unique password and enroll in two-factor authentication.
Two-factor authentication is still required when enrolled. Setup attempts and
sign-in verification attempts have separate counters. Successful verification
clears the sign-in counter. To preserve protection for six-digit codes, an
administrator who exhausts authenticator attempts can immediately sign in with
a valid unused high-entropy recovery code and the correct password, without
waiting for the authenticator limit to reset. Other staff retain the usual
verification cooldown. Keep recovery codes offline and private.
