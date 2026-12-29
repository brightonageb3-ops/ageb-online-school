# Private recovery and release operations

Do not upload database dumps, encrypted backups, production connection strings, signing keys, or secrets to this public repository. These tools are for a trusted operator device or a **separate private runner**. This does not configure automatic backups or create a paid resource.

1. Install PostgreSQL client tools matching or newer than the database server and the pinned application's `cryptography` package. Keep the device encrypted and the backup directory outside all Git working trees. Back up the application's secret configuration separately in authorized secret storage; it is needed for MFA recovery.
2. Create a Fernet key offline via `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`. Save securely, separately from backups. Set `AGEB_BACKUP_KEY` and direct `DATABASE_URL` in the private execution environment. Do not paste them in chat or command history.
3. Run `python ops/recovery_tools.py backup --destination /path/to/private/ageb-backups`. Schedule the same command daily via Windows Task Scheduler or an existing authorized private runner with protected secret injection. Keep at least two separately verified offline/private copies and control access. The command never prunes backups. The archive size cap is 256 MiB; monitor growth and use an approved streaming solution if needed.
4. For a drill, create an **empty** recovery-only PostgreSQL database on a separate isolated host/branch, named `ageb_recovery_<suffix>`; use only a confirmed free allocation. Set `AGEB_RECOVERY_DATABASE_URL` securely. Explicitly verify target and source are different. Run `python ops/recovery_tools.py drill --archive /path/to/private/ageb-....pgdump.fernet --confirm-isolated-target`. This tool refuses the source host and nonempty targets, checks authenticated decryption, restores atomically, and validates table counts without displaying student data. Never overwrite production for a drill. A branch clone read check is valuable but not a portable archive restore test.
5. After restoring the isolated copy, test login and appropriate synthetic workflows without contacting real users, gateways or external notification systems. Compare aggregate counts and integrity constraints privately. Record only pass/fail, time and non-sensitive counts. Retain the original recovery checkpoint.

## Release checklist
- Confirm latest main and that all draft changes remain solely on the candidate branch.
- Confirm recent production checkpoint and independent recovery drill. Backups stay private; no paid upgrades without approval.
- Run isolated tests across all modules and confirm cross-school access, payment idempotency, report confidentiality, invitation bounds, mobile joins and public metadata.
- Run Android debug APK and lint in an authorized free CI build, verify signature; test on a phone. Debug APK is not a signed public release, and app stores need their own account/signing/review.
- Confirm actual Pesapal onboarding, sandbox credentials and verified bank settlement outside source code; do not set live mode or simulate real funds in production.
- Production free hosting still sleeps; no artificial keep-alive traffic or paid plan change.
- After a single owner authorization, merge; monitor Render health, logs, public endpoints, protected routes, schema metadata and actual role workflows. Keep Google verification, canonical base and sitemap. Confirm GA4 events independently. Code rollback does not reverse database writes or schema changes.
