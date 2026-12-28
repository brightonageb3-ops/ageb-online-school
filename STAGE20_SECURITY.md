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

## Confirmed member access during a cooldown
An active, approved administrator, teacher, learner or parent with the correct
password may proceed even if the password attempt counter has reached its
limit. Pending, disabled and unknown accounts do not receive this exception;
incorrect credentials are rejected. The existing admission and role-based
authorization requirements are unchanged. This prioritizes legitimate access,
but also reduces the effectiveness of automatic password-guessing limits for
approved accounts. Use a strong unique password and enable two-factor
authentication for staff. Two-factor verification remains required for enrolled
staff. Setup and sign-in verification use separate counters; successful
verification clears the sign-in counter. An active, approved staff member
whose six-digit authenticator attempts are exhausted can sign in immediately
using the correct password and a valid unused high-entropy recovery code.
Keep recovery codes offline and private.
