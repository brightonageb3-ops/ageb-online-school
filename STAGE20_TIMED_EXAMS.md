# Stage 20F — Advanced online examinations

## Staff workflow

From an owned classroom, open Question bank. Add private four-option questions (up to 200 active). Archive and replace to revise; copies in published papers remain unchanged. Select 1–30 questions when publishing a timed exam and set the opening/closing dates in East Africa Time, plus individual duration (1–180 minutes). The window can be up to 90 days and must provide the full duration at publication. Confirm before publishing; the paper and timing are fixed. Existing ordinary quizzes, PDF assessments and manually marked exams are unchanged.

## Learner workflow

Only active, approved, **enrolled** learners can open the paper. Starting requires confirmation and creates one immutable attempt per learner. All learners get the same objective questions shuffled in a persistent per-attempt order. Options stay in the same order. The deadline is the earlier of the individual time limit and examination closing time; refreshing, re-signing in or switching devices does not reset it.

Answers autosave to the server while connected; manual Save and final Submit also work without JavaScript. The page displays successful saves and warns about connection failures. A version check rejects stale multi-tab submissions rather than overwriting a newer saved snapshot. Late answers are ignored by the server, even if a browser clock is altered. Unanswered items receive no mark. A never-started learner is not automatically awarded zero.

For long exams the attempt-write endpoint accepts a signed session CSRF token up to four hours old, still requiring authentication, valid token, same-origin HTTPS referrer under the existing strict setting and an authorized attempt. All other ordinary CSRF token settings are unchanged.

## Expiry and results

When the browser timer expires it requests finalization. The existing authenticated scheduled reminder job additionally finalizes up to 25 expired attempts per run, provided its scheduling and email configuration are active. This is a best-effort background process, not an exact-time guarantee when Render sleeps, the device disconnects, or the schedule is delayed. Staff can explicitly finalize expired attempts; teacher release after the exam closes finalizes any remaining started attempts. Only answers received before the server deadline count. A closed, never-started exam does not create a submission.

Auto-scoring writes a private attempt score and a pending Submission with no released mark. Staff review the scores, average, per-question correct rates and answer key. Only after the closing time can the owning teacher or administrator explicitly release the full exam's results. The transaction publishes the marks into existing learner, linked parent, academic progress and report card views. No timed-paper answers or answer keys are provided to parents. The standard mark endpoint cannot override timed exam scores. Release is one-way in this version; deliberate correction/retake workflows are not implemented. The system does not promise remote proctoring or prevent external assistance.

## Database and deployment

Three additive empty tables (bank, exam schedule, attempt) are created by the existing startup create_all mechanism. Existing assessment, question and submission tables are reused, no existing column is altered, and no existing records are changed at deployment. No extra dependencies, paid Render services, or extra GitHub workflow. Learner deletion removes dependent attempt rows. Use a staging database snapshot/test first when possible; after publishing a timed exam, **do not roll back to pre-20F code while timed exams are accessible** because old code lacks the timed-exam route and enforcement. Prefer a forward fix or protect timed exams before any rollback.

Tests are local synthetic isolated SQLite with mocked clocks and scheduler; no real learner accounts or payment records. Production PostgreSQL schema creation, live authenticated mobile testing and actual scheduled job run should be verified separately.
