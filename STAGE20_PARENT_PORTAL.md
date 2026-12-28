# Stage 20E — Advanced Parent Portal

Open Dashboard → My children / Open parent portal. The portal defaults to the first alphabetically sorted, approved and active linked learner, and has a child selector. The selected child is re-authorized on every request. An unlinked/inactive/unapproved/non-learner ID is not substituted or accepted.

* Academic cards reuse Stage 20D valid weighted mark and attendance calculations for the last 90 days, including historical records. Missing data is not zero; pending/excused attendance does not reduce the confirmed attendance rate.
* Next five current lesson periods, separately displayed upcoming cancellations and a child-filtered weekly timetable. Uses the same confirmed class and non-classified enrollment routing as the existing timetable, not a new scheduling database.
* Up to eight assessment due dates in the next 14 days, from current private classroom enrollments; no question content, learner answers, assessment files or direct exam access. Missing submissions are not evidence of missed work.
* All recorded fees for the selected child, percentage from confirmed funds, outstanding balance per bill, latest five bills, and links to the existing manual/automatic payment and receipt flows. No changes to verification or gateway activation. Where a child filter is present, both checkout and manual submission enforce that child's bill.
* School-wide and enrolled class parent/all notices, up to five recent; up to four current private parent/teacher conversations. Existing authorization and admin oversight retained, with child-filtered full listings. Conversation timestamps are not unread counts.
* Existing email lesson reminder preference remains account-wide. No new emails, automatic notifications, external integrations, database tables, records or dependencies are created.

Test data is synthetic in the isolated local test database. Live authenticated account and real-device mobile validation must follow deployment.
