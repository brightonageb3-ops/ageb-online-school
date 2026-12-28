# Stage 20J — Smart Teacher and School Coordination
AGEB ONLINE SCHOOL · Education Without Limits.

## Workflow
1. Administrator approves a partner school and its coordinator using School partnerships (Stage 20I).
2. An approved AGEB teacher or approved partner teacher opens Teacher coordination, submits a subject and exact-class specialist profile, and adds Uganda-time availability.
3. Administrator checks qualifications independently and verifies the profile. Updating a profile pauses undelivered bookings until it is reviewed again.
4. School coordinator requests a subject, class, topic and future period. Only verified, approved, available profiles for the same subject and class are proposed to the administrator.
5. Administrator confirms a match. A shared lesson is created atomically and granted only to the requesting school. Learners see it in their partner portal if their assigned class matches. The system checks the AGEB instructor's regular timetable, other specialist assignments, and the requesting school's same-class specialist bookings. Manually published Stage 20I shared lessons are not linked to teacher accounts; coordinate these separately.
6. Assigned teacher adds the Google Meet code and notes, and opens the host meeting. Learners can join from ten minutes before the period until its end. Host admission and external meeting limits remain in effect.
7. Teacher or administrator marks the lesson delivered after the scheduled end. School coordinator can send one rating and comment. Aggregates show learner meeting-link openings and self-reported material completion; they are not proof of attendance or an exam grade.
8. Administrator can cancel an undelivered assignment; the shared lesson is archived and its meeting link removed. Suspending a profile, teacher or teacher's school blocks unfinished lesson access. Previously opened external meeting URLs cannot be revoked by AGEB.

## Pilot boundaries
- Exact P1–P7 and S1–S6 classes; curated subject list; one school and one specialist per request. Availability and request periods must be within 60 days.
- No external AI API, automatic credential verification, hiring, payroll, email delivery or new paid services. This is deterministic scheduling and the new coordination page, not a separate AI model.
- Separate school and role boundaries; no partner access to AGEB internal learner accounts, private contact records or unrelated school requests. Teacher sees assigned school, topic, period, aggregate participation and school feedback; no individual partner learner records through this module.
- The five additive tables are created by the existing application initialization. No destructive migration or new environment variables. Back up the production database before deployment as usual.
- Recent records: 100 requests, 200 admin profiles; current pilot is designed for modest school volumes.
