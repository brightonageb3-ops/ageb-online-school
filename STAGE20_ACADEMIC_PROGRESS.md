# Stage 20D — Academic performance tracking

Approved learners, their linked parents, staff and administrators can open Academic performance from reports. Teachers only see their currently managed classrooms where a learner is enrolled. Class performance is staff-only and restricted to the classroom owner or administrator.

- Date and classroom filters (default last 90 days, maximum one year).
- Weighted released valid marks, previous equal-length period, subject-level results and due-month trends; zero valid marks are not the same as no data.
- Pending submissions and work without a recorded submission separately; current enrollment dates are unknown, so the latter does not prove work was assigned or missed.
- Separate daily and live attendance rates, with present/(present+absent) and explicit excused/pending counts.
- Staff class summaries for the currently active approved roster, alphabetical and paginated rather than ranking learners; link to individual classroom-scoped performance.
- Existing reports, grades and printable report cards remain available. The original teacher record view now also enforces current classroom enrollment, matching the new dashboard and printable cards; report lists exclude inactive/unapproved non-learners. Printable cards continue using the existing date-filtered scope (not the new individual classroom filter).
- No new DB schema, no assessment changes, no student ranking, no AI or new hosting service. Queries only use necessary fields and do not return private submission text, tuition or other learners' records.

Local tests use synthetic records and an isolated database; live account and mobile testing should follow deployment.
