# AGEB combined completion candidate (remaining upgrades)

Base: live Stage 22 (`2868b111417279597e87b452ceb712c512f28c2c`), which already provides school branding/report review, invoice/receipt ledger, coordinator MFA policy, public SEO and public-only GA4. The earlier draft was merged by a concurrent workflow; this follow-up preserves that base and remains a **draft** until the owner authorizes the combined remaining release.

## Implemented in this candidate
- Up to 25 school-scoped, individually redeemed invitations per batch. No automatic learner approval, passwords, messaging, or legacy role grants. Guardian permission/authority required; validation is all-or-nothing, with existing pilot caps and unique secret invitation codes.
- School-scoped timed examinations: exact-class teacher drafts, coordinator or AGEB administrator publication and result release, fixed server deadline, one attempt, automatic MCQ scoring, no answer keys sent to learners. Results are separate from existing verified school reports until an authorized reviewer enters verified marks. Two additive tables.
- Existing payment gateway readiness indicators and transaction reconciliation order lock; invalid HTTPS checkout ports are rejected, concurrent duplicated confirmations roll back. No live payments activated, no bank details changed, no fee changes. Pesapal merchant review, verified Stanbic settlement, real sandbox provider test and formal payment security review remain separate gates.
- Recovery tools for authenticated encrypted PostgreSQL archive, private destination, private scheduler and isolated restore. No backups in the public repo, no secrets in CI, no automatic retention deletion, no production restore. A working backup schedule requires an authorized private operator runner, secrets and destination. Earlier Stage 22 recovery branch drill is not an independent encrypted portable backup.
- Native Android Java companion (existing badge and HTTPS portal). Browser handles live Meet, sign-in, permissions and secure checkout. CI builds only a test APK; verify physical device and signed release before distribution. No store publication or paid account.
- Mobile live-class status requests time out and retry when network returns; direct Meet code and low-bandwidth alternatives remain available. Real calling quality depends on provider and device; free hosting may sleep.
- Retain public-school canonical URLs, logo, verification and privacy-aware GA4 changes from Stage 22. Real Google indexing and GA4 event delivery need verification after release, not a ranking guarantee.
- Full isolated per-file tests plus inherited disposable PostgreSQL CI migration/concurrent payment check. No production database mutations in CI.

## Pending operational gates
1. Confirm latest main and recovery point, run required CI and verify Android debug APK/lint and actual devices.
2. Securely enable private encrypted backup scheduling and perform an isolated archive restore using authorized free resources. Test restoration without overwriting production; do not claim off-provider backup until configured and verified.
3. Merchant onboarding and sandbox-to-live approval; no live checkout without verified merchant/settlement and security review. Free hosting limits and payment processing fees are independent of website code.
4. One final owner approval before merging/deploying the draft into the existing free Render service. Monitor production and preserve the recovery copy. These remaining external actions cannot be guaranteed at zero cost. Do not purchase or activate paid services.
