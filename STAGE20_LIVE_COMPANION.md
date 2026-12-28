# Stage 20B — Live classroom companion

The existing Google Meet audio/video and screen-sharing workflow is unchanged. Open the companion from an active classroom or the Meet launch page.

- Teachers and administrators can publish up to 3,000 characters of plain-text shared notes and acknowledge raised hands or mark questions addressed.
- Approved active enrolled learners can raise/lower their hand, send one pending private question (up to 500 characters), withdraw it, and check in. A check-in is not proof of meeting attendance: staff still confirm the attendance record.
- Shared text and the participation queue refresh approximately every 25 seconds when the page is visible. This is not a video streaming service or a synchronous drawing board.
- Only managing staff see the participation queue (up to 200 learners per view); each learner sees only their own question. The queue advances as items are resolved.
- Notes and questions become inaccessible when the live class closes or expires. They are deleted when the lesson is closed or a new lesson starts; attendance records are retained. A learner deletion also removes their participation rows.
- Two additive database tables are created by the existing app initialization. Existing records need not be replaced. Before deployment, maintain a private database backup and test with a teacher and a registered mobile learner.
