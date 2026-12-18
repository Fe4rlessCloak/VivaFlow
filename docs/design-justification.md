# Design Justification Note

This note explains the main design decisions behind the VivaFlow backend and
links each one to the artefact that records the full reasoning: the ADRs, the
interactive prototype, the viva notes, and the API contract.

Related documents:
- Specification and tickets: GitHub Issue #1 and #2–#14
- Vocabulary: [`GLOSSARY.md`](../GLOSSARY.md)
- Decision records: [`docs/adr/`](adr/)
- Prototype: branch `prototype/ripple-policy`, `prototype/ripple-policy.html` (commit `22f9d4a`)
- Plain-language guide: [`docs/viva-notes.md`](viva-notes.md)
- Implemented schema: [`docs/er-diagram.md`](er-diagram.md)
- Local setup and API overview: [`README.md`](../README.md)

## 1. Hybrid Ripple Recalculation engine

**Decision:** one deterministic engine recalculates downstream Estimated
Starts for a Lane after every queue mutation and after the lazy no-show
sweep. Not-checked-in waiting Slots keep their booked start as a floor;
checked-in Slots may be pulled forward when the Lane is free; scheduled
Breaks are real gaps in the booked grid that absorb overruns; live Breaks
block new starts until they end; completed Slots use actual end times and an
in-progress Slot projects from `actual_start + slot_duration_mins`.

**Why:** students need predictable ETAs, but a fixed-slot-only policy wastes
free time when a present student is waiting, while a strict FIFO policy
promises everyone earlier than their Slot's booked start when a Slot ends early. We
explored the three candidate rules with a clickable prototype before writing
the backend; Hybrid balanced booked-time safety with useful live
flexibility. Maintaining three runtime-switchable engines would add
complexity with no product requirement, so only Hybrid shipped.

**Evidence:** [`ADR-0001`](adr/0001-hybrid-ripple-recalculation-engine.md),
branch `prototype/ripple-policy`, `app/services/queue_engine.py`, and the
ripple/live-break tests in `tests/test_live_queue.py` and
`tests/test_live_breaks.py`.

**Trade-off:** more rules than a simple chain, so the projection is a pure
function over ordered Slots plus `now`, actual timestamps, scheduled grid,
and Break intervals, and is covered by deterministic clock-driven tests.

## 2. Parallel TA Lanes

**Decision:** an Evaluation Session can assign multiple TAs. Each TA owns one
Lane — an ordered Slot sequence — and all ETA recalculation and queue
mutations are scoped to that Lane. A single-TA Evaluation Session is simply one Lane.

**Why:** the domain requires multiple TAs to evaluate in parallel and asks
for per-TA analytics and the TA Consistency View. Retrofitting a Lane
dimension after Slots, queues, and ripple calculations existed would mean
reworking the schema and the core algorithm. Lanes make TA ownership and row
locking boundaries explicit: one in-progress Slot per Lane, one live Break
per Lane, and per-Lane averages for analytics. Scheduled Breaks belong to a
Lane, so different TAs can pause at different times inside the shared
Evaluation Session window.

**Evidence:** [`ADR-0002`](adr/0002-sessions-run-parallel-ta-lanes.md),
`lanes` / `slots.lane_id` / `lane_breaks.lane_id` in
[`docs/er-diagram.md`](er-diagram.md), and `app/services/live_queue.py`.

**Trade-off:** every queue read/write and analytics query carries a Lane
scope, and TA authorization is checked against `lanes.ta_id` for the target
session.

## 3. Lazy no-show sweep with one bounded Re-queue

**Decision:** for an `active` session, a waiting Slot whose
`booked_floor_start + grace_minutes` has passed without Check-in is swept to
a no-show when the next queue API request touches that Lane — no cron or
background worker. A first no-show is Re-queued three positions back in the
same Lane once if it fits before `end_time`; a second miss (or no fit) is
terminal. Manual overrides (mark no-show, re-queue, reinstate) require a
reason, record actor/time, and recalculate ETAs.

**Why:** no scheduler infrastructure to build, monitor, or defend; ETAs stay
truthful as soon as a student or TA polls. The single injectable clock makes
the boundary (`now > floor + grace`) deterministic to test without sleeping.
One bounded second chance matches the proposal's rolling-window language:
removing a student immediately is harsh, while endless re-queueing starves
everyone behind them. The Re-queue keeps `scheduled_start` on the fixed grid
and resets `booked_floor_start` to the new position's grid time so both the
Hybrid floor and the next grace deadline use the new position.

**Evidence:** [`ADR-0003`](adr/0003-no-show-sweep-runs-lazily-on-queue-access.md),
`app/services/no_show_sweep.py` / `app/services/queue_overrides.py`, and
`tests/test_noshow_sweep.py`.

**Trade-off:** a GET request can perform a state-changing sweep inside the
same transaction. That is deliberate and audited as a system Queue Event
(`actor_id = null`).

## 4. CSV Submission Import and Late Penalty

**Decision:** staff upload a simple UTF-8 CSV multipart `file` or plain-text
body with the exact header `reg_no,submitted_at` for an Evaluation Session while
it is `open` or `active`. The
backend normalizes registration numbers, interprets naive timestamps in the
session's timezone (`Asia/Karachi` by default) and stores UTC
`Slot.submission_time`, then returns and persists a per-row report:
`applied`, `unknown_reg_no`, `not_booked`, `invalid`, or
`flagged_finalized`. Re-uploads overwrite only unfinalized Slots; rows
matching finalized Evaluations are flagged and never change scores. Missing
timestamps or no matched tier yield no Late Penalty.

**Why:** integration with the LMS/Teams/COMSATS portal is explicitly out of
scope for this course project, and student-entered submission times would be
untrustworthy. Course staff already hold the submission timestamps, so one
CSV upload automates bulk timestamp entry with no external dependencies.
The per-row report makes bad rows visible, and flagging finalized rows
protects marks that were already computed. This also keeps **Late Arrival**
(queue behaviour) separate from **Late Submission** (marks), matching the
glossary.

**Evidence:** `app/services/submission_imports.py`,
`tests/test_submission_import.py`, and `tests/test_late_penalty.py`. The
`seed-demo` sample import includes applied, unknown, not-booked, and invalid
rows so the report can be demonstrated immediately.

## 5. Scoring and Late Penalty math

**Decision:** an Evaluation Session's Rubric Criteria carry a max score and
a weight percentage; publishing requires weights to total exactly 100%.
`raw_weighted_score = round(sum((awarded_score / max_score) * weight_percent),
2)` using `Decimal` with `ROUND_HALF_UP`. The Late Penalty selects the tier
with the greatest `min_late_minutes <= lateness_minutes` (floored whole
minutes after the Submission Deadline) and applies
`final_score = max(0, round(raw_weighted_score * (1 - penalty_percent / 100),
2))`. A tier's percentage must be between 0 and 100; on-time or missing
submission timestamps produce 0%. Completing a Slot requires every Rubric
Criterion scored in `[0, max_score]` and finalizes the Evaluation atomically
with Slot completion and ETA recalculation.

**Why:** percentage weights let criteria have different maximum scores while
keeping totals comparable out of 100; Decimal arithmetic avoids binary
floating-point rounding inconsistencies that are hard to defend in a viva;
a zero floor ensures a penalty never produces a negative mark. Tier
validation at publish prevents impossible thresholds (descending/duplicate
thresholds, out-of-range percentages) from being frozen into an Evaluation Session.

**Evidence:** `app/services/scoring.py`, `app/services/evaluations.py`, and
`tests/test_evaluations.py` / `tests/test_late_penalty.py`.

## 6. Immutable audit trail (Queue Events and Score Audit Logs)

**Decision:** every queue transition, live Break, and override appends a
Queue Event with session, lane, optional slot, event type, actor (or system
marker), timestamp, optional delta minutes, and reason. After an Evaluation
is finalized, TAs are blocked; only the owning instructor can correct
criterion scores, feedback notes, or override `penalty_percent` with a
required non-empty reason. Each changed field appends an immutable Score
Audit Log entry storing the evaluation, actor, field, criterion ID where
applicable, old and new JSONB values, reason, and clock timestamp, all in
the same transaction. Neither table has an update/delete API or
`updated_at`.

**Why:** the proposal requires accountability for live queue changes and
post-finalization mark corrections. Append-only records let the UI show what
happened and why without allowing history to be rewritten; storing old and
new values supports transparent review. Making corrections
instructor-only preserves fast TA scoring during the Slot while keeping
after-the-fact changes privileged and traceable.

**Evidence:** `app/models/queue.py`, `app/models/evaluation.py`,
`tests/test_corrections_audit.py`, and the ER diagram notes.

## 7. Authentication and RBAC

**Decision:** JWT bearer access tokens (HS256, default 8-hour expiry),
bcrypt password hashes, and three roles: `student`, `ta`, `instructor`.
Public registration always creates a `student` and advertises only the four
input fields; a raw attempt to supply a privileged `role` is still rejected
with `403 role_not_allowed`. Staff accounts come from the idempotent
CLI/account service. Instructors get a paginated student directory for manual
assignment; students and TAs cannot enumerate students.
Students act only on their own Slots/Evaluations; TAs only on sessions whose
Lane is assigned to them; instructors only on sessions they own (and may
override any Lane in their own session). Missing/invalid auth is `401`;
wrong role/ownership is `403` (or `404` for unowned resources where the
spec avoids leaking existence). Student responses never expose peer names,
draft scores, or staff `feedback_notes`.

**Why:** stateless bearer auth fits the REST polling frontend and the course
scope. No refresh-token rotation, email verification, or password reset is
needed. Central role dependencies plus service-level ownership checks make
the access rules consistent across routes, and never returning staff-only
fields to students enforces privacy at the contract boundary.

**Evidence:** `app/core/security.py`, `app/api/deps.py`,
`tests/test_auth.py`, `tests/test_rbac.py`, `tests/test_students.py`, and
issue #1's auth user stories.

## 8. Testing seam: HTTP API against real PostgreSQL with an injected clock

**Decision:** one primary seam: pytest drives the FastAPI app through
`TestClient` against a real PostgreSQL test database migrated by Alembic to
`head`, truncated between tests. Tests override the single `get_now`
dependency with a controllable fake clock (no sleeps or wall-clock
dependence) and, where needed, override the RNG dependency for deterministic
Auto-assign. Concurrency tests use parallel HTTP clients against real
PostgreSQL. Seed/account provisioning is also exercised through its service
and CLI boundary.

**Why:** testing through the public HTTP contract checks status codes, JSON
shapes, ETAs, scores, audit entries, and CSV output exactly as the frontend
consumes them, and stays resilient to internal refactoring. A real
PostgreSQL instance is necessary to honestly test `SELECT … FOR UPDATE`
Slot booking races and partial unique constraints; a SQLite substitute would not
prove them. The injected clock makes grace windows, Breaks, and Submission
Deadlines deterministic.

**Evidence:** `tests/conftest.py`, `tests/helpers.py`, the full suite under
`tests/`, and [`README.md`](../README.md#tests).

## Other supporting choices (summary)

- **Session configuration freezes at publish (`draft → open → active →
  completed`):** once students have booked, changing Slot length, Breaks,
  TAs/Lanes, rubric, penalty tiers, or deadline would invalidate
  expectations and corrupt in-progress marks. Draft is fully editable;
  `completed` is blocked until every booked Slot is terminal and no Slot is
  in progress.
- **Transaction-safe Slot booking:** booking/cancel/manual assignment/Auto-assign
  lock the Slot row (`SELECT … FOR UPDATE`) and the partial unique
  `(session_id, student_id)` index guarantees one Slot per student per
  Evaluation Session; concurrent last-Slot attempts yield exactly one winner and
  `409 slot_not_available` for others. Those paths also lock the Evaluation
  Session row before checking `open`, and the `open → active` transition takes the
  same lock, so Slot changes cannot commit after activation.
- **Auto-assign from a supplied list:** there is no course-enrollment table
  in scope, so staff provide registration numbers/emails; eligible students
  are shuffled through an injected RNG and fill free Slots without moving
  existing Slot bookings, with a per-row outcome report.
- **Polling REST, not WebSockets:** live queue views are polled every 5–10
  seconds. Stateless HTTP is simple, survives unstable campus Wi-Fi, and is
  directly testable; the cost is bounded refresh latency.
- **One Evaluation per Slot:** single-evaluator 1:1 records keep audit and
  analytics clear; per-TA analytics and the TA Consistency View attribute
  Evaluations by actual `evaluator_id` matching assigned TA user IDs, so
  instructor-finalized grades are never attributed to a TA and are excluded from
  the TA Consistency View mean (overall score distribution/penalty/export retain
  all finalized Evaluations). The view is informational only (flags deviations
  beyond 15 percentage points, no accusation or automatic action).
- **Deliverable artefacts:** SQLAlchemy models + Alembic migrations
  (`0001`–`0010`), idempotent `seed-demo` CLI (demo instructor, 3 TAs, 25
  students, session with rubric/breaks/Slots/bookings, sample Submission
  Import), the [ER diagram](er-diagram.md), this design justification note,
  and the pytest suite.
