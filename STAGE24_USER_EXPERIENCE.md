# Stage 24 — AGEB ONLINE SCHOOLS experience and growth
## Standalone changes
* A: updated school emblem, same existing asset path, also in Android source.
* B: /demo provides five interactive fictional role previews; no access to live data or fake sign-in.
* C: /school-network/guide explains partnership; coordinator/admin launch checklist shows approval, coordinator, members, invitations and profile status.
* D: central admin creates agent referral codes and shares public application links. Rates are editable in UGX; new registrations alone are attributed. The administrator verifies eligibility and records actual manual commission settlement, never sends funds. Existing school referral rewards cannot be duplicated. Corrections require rechecking eligibility before paying.
* E: school directory/profile, optional bounded raster logo, public programmes, location, teaching language/curriculum, and adult admission enquiries. Profiles must be reviewed by central admin; edits return to review and suspension removes visibility. Enquiries remain within the school and central administration. Stored contacts are not indexed; duplicate adult email enquiries for one school are not copied.
* F: private account support requests, replies, close and reopen. No automatic email delivery promised. Pending applicants can use the existing admission view and contact links.
* G: central admin monitor checks a database query and recent response stats, not continuous external uptime monitoring. Free hosting may sleep; no background keepalive.
* H: compact links, responsive cards, mobile-sized actions, focus states and reduced-motion styling. Existing website/PWA and Android source remain; no app-store publishing.
* I: introductory quick access in English, Kiswahili, Arabic and French; school profile language, curriculum and currency preferences. Existing payments and invoices stay in UGX. No full-site translation, currency conversion, or payments.
* J: admin growth view aggregates actual records, not Google Analytics, projections or profit.

## Safety and deployment
Only additive tables (six), no existing schema rewrites or record deletion, no new paid provider or background service. Existing Google verification and canonical homepage stay intact. AGEB Pay is intentionally excluded. Exercise the full Python regression suite and disposable PostgreSQL upgrade before deployment. Check free hosting and private recovery readiness first. Never use production data in public CI. No real learner data, credentials, or private payment references belong in the repository.
