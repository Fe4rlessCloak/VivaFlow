# VivaFlow — Viva Notes

A living plain-language guide to **what we are building, why we chose it, and how it works** — written for the final viva.

Related documents:
- Proposal: `docs/proposal/CSC336_ProjectProposal_TeamXX_VivaFlow.pdf`
- Shared vocabulary: `GLOSSARY.md`
- Decision records: `docs/adr/0001`–`0003`
- Build spec and tickets: GitHub Issue #1 and its sub-issues #2–#14
- Local setup, frontend setup/verification and API overview: `README.md`
- Frontend viva notes and demo sequence: `frontend/VIVA_GUIDE.md`
- Implemented schema / ER diagram: `docs/er-diagram.md`
- Design justification note: `docs/design-justification.md`

> Keep this file updated when a decision changes. See "How to maintain these notes" at the end.

---

## 1. The 60-second pitch

Lab vivas today run from spreadsheets and sign-up sheets. When one viva runs long or someone does not show up, every student behind them is left guessing when their turn will be, TAs grade against inconsistent rubrics, and late-submission deductions are applied by hand.

**VivaFlow** is a web app that runs the whole lab evaluation live:

- **Instructors** create an Evaluation Session: the time window, how long each viva takes, where the breaks are, the weighted rubric (must total 100%), the submission deadline, and late-penalty rules.
- **Students** book a Slot (or an instructor/TA assigns one), check in when they arrive, and watch their live position and estimated start time (ETA).
- **TAs and instructors** move students through the queue (`waiting → checked in → in progress → completed`, or `no-show`), score them against the rubric, and the system computes the weighted total and any late penalty automatically.
- Whenever a viva runs over, finishes early, gets a break, or becomes a no-show, a **ripple engine** recalculates the ETAs of everyone waiting behind it.
- Instructors get live analytics, a per-TA consistency view, an audit trail, and CSV grade export.

**Team split:** Abdullah builds the backend (FastAPI + PostgreSQL, auth, queue engine, scoring, tests). Hashaam builds the frontend (React + Tailwind portals). Both review the schema and API contract.

---

## 2. Who uses it

| Role | What they do |
|---|---|
| **Student** | Registers, books one Slot in an open session, checks in when present, watches their own position/ETA, and sees only their own finalized score breakdown. |
| **TA (Teaching Assistant)** | Runs their own Lane: starts and completes vivas, scores with the rubric, posts breaks, handles no-shows. |
| **Instructor** | Owns sessions: configures and publishes them, assigns TAs, starts/completes the session, fixes finalized scores with a reason, reviews analytics and exports grades. |
| **System** | Performs automatic work: generates Slots, recalculates ETAs, sweeps overdue no-shows, computes penalties. |

No Admin / Course Coordinator role in v1 — the proposal contradicted itself on this, so we kept the three roles that match the functional requirements, schema, and 12-week plan. Staff accounts come from a seed script. Admin can be added later.

---

## 3. How a session runs (end-to-end)

1. **Instructor drafts a session** (`draft`): window, Slot length, queue settings (grace window, re-queue window), submission deadline, penalty tiers, rubric criteria, TAs (each gets a Lane), scheduled breaks.
2. **Instructor publishes** (`open`): backend validates everything (weights sum to 100%, at least one TA, valid tiers, window fits a Slot) and generates Slots per Lane. The config is now **frozen**.
3. **Students book**: a student self-books one free Slot, cancels/rebooks before the session starts, or an instructor/TA runs **Auto-assign** with a supplied list of students.
4. **Instructor starts the session** (`active`).
5. **During the session**:
   - Students check in.
   - A TA starts the next checked-in student in their Lane and completes the viva; scores are entered against the rubric and the Evaluation is finalized.
   - If a TA needs a pause, they post a live Break ("Break for 10 minutes").
   - If a student does not check in within the grace window after their booked start, they are automatically marked no-show: first time they get one re-queue (3 positions back); second time is terminal.
   - After every transition, ETAs for waiting students are recalculated.
   - Staff can upload a **Submission Import CSV** (reg no + external submission time) so late penalties are computed automatically.
6. **Instructor completes the session** (`completed`): only allowed when no booked Slot is still waiting/checked-in/in-progress and no viva is running. Then analytics, the TA consistency view, and the CSV grade export are read-only.

---

## 4. Web tech stack and why

| Layer | Technology | Why we picked it |
|---|---|---|
| **Frontend** (Hashaam) | React.js + Vite, Tailwind CSS, React Router, Fetch API | Component structure fits three separate portals (Student, TA, Instructor). Vite gives a fast dev setup. Tailwind makes responsive layouts quick — students check the queue on phones, staff grade on desktops. Fetch handles REST polling with no extra library. |
| **Backend** (Abdullah) | Python 3.11+, FastAPI, Pydantic v2, Uvicorn | FastAPI is explicitly in the course stack, gives typed validation through Pydantic, and produces automatic OpenAPI/Swagger docs — useful as the contract for the frontend and for demonstrating endpoints in the viva. |
| **Database** | PostgreSQL, SQLAlchemy 2.0 (synchronous), Alembic | Relational data with strict rules: bookings, queues, rubric scores, audit logs. PostgreSQL gives ACID transactions and row locking to stop double-booking. SQLAlchemy models map to Python; Alembic versions schema changes. |
| **Auth / Security** | JWT access token (HS256), bcrypt, FastAPI role dependencies | Stateless login fits the REST API; bcrypt hashes passwords; role checks are central dependencies so every route enforces who may call it. |
| **Testing** | pytest + HTTP client against real PostgreSQL, injectable clock | Tests drive the real HTTP API, so they check behaviour users see. The injected clock lets tests jump past grace windows, breaks, and deadlines without sleeping. |
| **Tools** | Git/GitHub, Swagger/Postman, GitHub Issues | Version control, API verification, and issue tracking with blocking links. |

---

## 5. Architecture (how the pieces fit)

The backend is **one FastAPI application** — not microservices — with clear layers:

```
React frontends (Student / TA / Instructor)
        │   REST JSON over /api/v1
        │   polls live queue every 5–10 seconds
        ▼
┌──────────────────────────────────────────────────────────┐
│ FastAPI app                                              │
│                                                          │
│  Auth + RBAC dependencies   (who are you? may you?)     │
│        ▼                                                 │
│  Routes / API endpoints                                  │
│   auth · students · sessions · rubric/lanes · queue ·    │
│   evaluations · submission import · analytics · export   │
│        ▼                                                 │
│  Domain services (the business rules)                    │
│   • Slot generator          • Hybrid ripple engine       │
│   • No-show sweep / re-queue• Scoring + late penalty     │
│   • Auto-assign             • Analytics + CSV            │
│        ▼                                                 │
│  SQLAlchemy 2.0  →  PostgreSQL (Alembic migrations)      │
└──────────────────────────────────────────────────────────┘
```

Key architectural facts:

- **REST only, no WebSockets.** The browser polls every 5–10 seconds. This is stateless, survives flaky campus Wi-Fi, and is simpler to test and defend. Cost: up to ~5–10 seconds of delay before a student sees an update.
- **No background worker or cron.** Overdue no-shows are handled by a **lazy sweep** on the next queue API request, using a single injectable clock. That keeps behaviour deterministic and testable.
- **One database, transactions for anything that can race.** Booking the last Slot and conflicting queue/evaluation changes use row locks and unique constraints.
- **Role-scoped access everywhere.** Students see only their own data; TAs only their assigned Lanes; instructors only sessions they own.
- **Append-only history.** Queue Events and Score Audit Logs are records of what happened; they are never updated or deleted through the API.

---

## 6. Data model at a glance

The implemented schema is mapped in `docs/er-diagram.md` (Mermaid `erDiagram`
matching the SQLAlchemy models in `app/models/` and Alembic migrations
`0001`–`0010`, including keys, nullability, unique constraints, and
append-only audit tables).

Main tables/entities (names match the implementation):

| Entity | What it holds |
|---|---|
| **User** | full name, reg no, email, password hash, role (`student`, `ta`, `instructor`) |
| **Evaluation Session** | instructor owner, title, course code, start/end window, Slot duration, queue settings, submission deadline, late-penalty tiers, status, timezone |
| **Rubric Criterion** | session, title, max score, weight %, display order (weights must total 100%) |
| **Lane** | one per assigned TA in a session (parallel queues) |
| **Break** | scheduled breaks per Lane, plus live breaks posted during the session |
| **Slot** | lane, student (or empty), position/number, booked start, live ETA, check-in time, submission time, actual start/end, status, requeue count |
| **Evaluation** | 1:1 with a Slot: evaluator, raw weighted score, penalty %, final score, feedback notes, finalized time |
| **Criterion Score** | awarded score for one criterion on one Evaluation |
| **Submission Import** | uploaded CSV metadata + row-level outcomes |
| **Queue Event** | every queue change (check-in, start, complete, no-show, re-queue, override, break) with actor + timestamp |
| **Score Audit Log** | every post-finalization score/penalty edit with old value, new value, actor, reason, timestamp |

Additions compared with the original proposal: `Lane`, `Break`, `end_time`, `submission_deadline`, `requeue_count`, and explicit import records. These came out of the design grilling.

---

## 7. Key decisions and why

### 7.1 Multi-TA parallel Lanes (ADR-0002)

A session can have multiple TAs evaluating at the same time. Each TA owns a Lane — their own ordered queue of students. Ripple recalculation only shifts students in the same Lane.

**Why:** the proposal lists "multi-TA parallel queues" as a real edge case and asks for per-TA analytics. Retrofitting Lanes after the queue and ripple engine exist would mean reworking the schema and core algorithm. A single-TA session is simply one Lane.

**Cost:** every queue query and ETA calculation must be Lane-scoped.

### 7.2 Hybrid ripple engine (ADR-0001)

When something changes in a Lane, the backend simulates forward in order and computes each waiting student's new ETA:

- A student who has **not checked in** keeps their booked start as a **floor** — we never promise them earlier than their booking.
- A student who **has checked in** is present and can be **pulled forward** if the Lane is free.
- **Scheduled breaks** are real gaps in the booked grid, so a small overrun can vanish into the break; while a scheduled Break is active it blocks new starts and pushes checked-in/waiting ETAs to at least the Break end (booked floor remains).
- **Live breaks** block new starts and push waiting ETAs to at least the break's end.
- Completed vivas use **actual** end times; an in-progress viva projects from its actual start plus the Slot duration.
- Open slots only start when the student is next (earlier absent students must be handled first).

**Why:** We built a clickable prototype comparing three candidate rules:
- **A — Strict FIFO shift:** every overrun shifts everyone behind it equally. Predictable in a "domino" sense, but ignores booked times and pulls everyone earlier when a viva ends early.
- **B — Fixed slots + buffers:** booked time is always a hard floor. Predictable, but never uses free time when a present student is waiting.
- **C — Hybrid (chosen):** combines B's booked-time safety with useful flexibility for present students and live breaks.

One deterministic engine is easier to test and defend than three switchable algorithms. The alternatives are recorded in ADR-0001 and the `prototype/ripple-policy` branch.

**Cost:** more rules than a naive chain, so the projection must be carefully tested (overrun, early finish, absorption, pull-forward, breaks).

### 7.3 Scheduled breaks and live breaks

Each Lane can have 0–2 **scheduled breaks** set at draft time (after Slot #K or a clock window), slotted into its booked grid. Clock-window Breaks are active during `starts_at`–`ends_at`; after-slot Breaks are active for `duration_mins` after the Kth Slot ends (`scheduled_start + slot_duration_mins`). While a scheduled Break is active, starting a Slot returns `409 lane_on_break` with `break_ends_at`, and waiting/checked-in ETAs are at least the Break end while the booked floor remains. During an active Evaluation Session a TA/instructor can also post a **live break** ("Break for 10 minutes").

A live break waits for the current viva to finish (or starts immediately if the Lane is idle); it blocks new starts and pushes downstream ETAs. Posting, ending, or cancelling a live Break first runs the lazy no-show sweep for the Lane, then applies the Break mutation/event and recalculates ETAs. Ending it early pulls ETAs back. If it runs to its planned end, the next queue read lazily closes it and records exactly one system `live_break_end` Queue Event (`actor_id = null`, timestamped at the planned Break end).

**Why:** TAs take breaks at their own pace. A scheduled break acts as natural slack for the ripple engine; a live break handles real-time interruptions without needing a separate "pause" feature. Finishing the current viva before the break avoids a half-paused viva state.

**Cost:** live breaks add one more time interval the ETA projection must respect.

### 7.4 No-show sweep is lazy, not a cron job (ADR-0003)

A waiting student becomes a no-show automatically once `scheduled start + grace` (default 5 minutes) has passed without check-in. The sweep runs at the start of the next queue-related API request or mutation (a student polling, a TA opening the Lane, Check-in/start/complete, a manual override, or posting/ending/cancelling a live Break), inside the same transaction. Live queue read endpoints (`lanes/{lane_id}/queue`, `me/live`, `queue-events`) require an `active` session; draft/open/completed sessions return `409 session_not_active`, so reads never mutate a completed session.

**Why:** no background scheduler to build, monitor, or defend. ETAs stay truthful as soon as anyone polls. The rule uses the injected clock, so tests can jump past the grace window exactly.

**Cost:** a "read" request can change state. That is deliberate, not an accident — ADR-0003 explains why — and all changes are recorded as Queue Events with the system actor.

### 7.5 One bounded second chance for no-shows

A first no-show re-queues the student **3 positions back** in the same Lane (only if it fits before Evaluation Session end); a second no-show is terminal. Re-queue and reinstate fit checks share one full Break-aware projection, including pending/active live Breaks and scheduled Break effects, so a change is rejected if the projected finish would exceed `end_time`. TAs/instructors can override manually (mark No-show from `waiting` or `checked_in`, re-queue, reinstate) with a reason; a manual re-queue records a staff-attributed `requeue` Queue Event, and reinstating clears `check_in_time` so the student can Check in again cleanly.

**Why:** It is deterministic, fair, and testable. Removing the student immediately is harsh; endless re-queueing starves everyone behind them. "One bounded re-queue" is the middle ground, matching the proposal's rolling-window language.

**How the new floor is modelled:** A re-queued Slot keeps its original `scheduled_start` on the Lane's fixed grid, while a separate `booked_floor_start` column resets to the grid time of its new queue position. The Hybrid engine uses that floor for the waiting ETA's booked floor, and the lazy sweep uses it for the next grace deadline, so the student's second chance is timed from the new position.

### 7.6 Only checked-in students can be started — and can be started early

A TA can start a viva only if the student is next in the Lane and has checked in. If the Lane is running ahead and the student is already present, they can be started before their booked time. If they are absent, the TA cannot start them (they are handled by the no-show rule).

**Why:** It prevents "starting" someone who is not there, while still rewarding punctuality and keeping the lab moving when the queue runs ahead.

### 7.7 One Evaluation per Slot

Each Slot produces exactly one Evaluation by its assigned TA (or the owning instructor). Per-TA analytics and the TA Consistency View group finalized Evaluations by actual `evaluator_id` matching assigned TA user IDs, not merely by the Slot's Lane; instructor-finalized Evaluations are never attributed to a TA and are excluded from per-TA rows and from the TA Consistency View mean, while overall score distribution, penalty summary, and export still include all finalized Evaluations. TAs with zero attributed evaluations stay null/unflagged. There is no double-marking or averaging of multiple evaluators.

**Why:** simple, matches the proposed schema (1:1), and keeps the scoring screen and audit trail clean. The "TA Consistency View" compares each TA's average per criterion with the TA-attributed session mean — a signal, not an accusation; excluding instructor-finalized grades keeps instructor overrides from skewing TA comparisons.

Draft criterion scores and `feedback_notes` can be saved freely while the Slot is `in_progress`. Completing the Slot merges any scores supplied in the completion request with the saved draft, requires every Rubric Criterion to be scored within range, and finalizes the Evaluation in the same transaction as Slot completion and Ripple Recalculation. The `evaluator_id` is the staff member who finalizes (the draft creator while still draft); after finalization, draft edits are rejected, and only the owning instructor can apply audited corrections (`POST /api/v1/sessions/{id}/slots/{slot_id}/evaluation/corrections`) while the Evaluation Session is `active` — `completed` (in fact any non-`active` state) rejects corrections and penalty overrides with `409 session_not_active` without changing the Evaluation or audit logs. Corrections require a non-empty `reason`, append immutable Score Audit Log entries, and recompute totals.

### 7.8 Late arrival is not late submission

Two separate concerns:

- **Late arrival / no-show** affects the **queue** only: check-in after the grace window or a missed Slot triggers the no-show/re-queue handling. No marks are deducted for arriving late.
- **Late submission** affects **marks**: a student's external submission time is compared with the session's **submission deadline**, and a tiered percentage penalty is applied to the weighted score.

**Why:** the proposal's "late penalty" wording mixed two different problems. Separating them makes each rule clear and avoids punishing a student's grade for a queue delay.

### 7.9 Submission timestamps come from a staff CSV upload

Instructors or assigned TAs upload a simple CSV (multipart `file` or plain-text body; JSON envelopes are rejected with `422 invalid_submission_import_payload`): exact header `reg_no, submitted_at` (whitespace-trimmed, UTF-8/BOM tolerant), while the session is `open` or `active`. The backend matches rows to Slots by normalized registration number, stores the UTC submission time, reports per-row outcomes (`applied`, `unknown_reg_no`, `not_booked`, `invalid`, `flagged_finalized`), persists the import record with actor/timestamp and row report for staff read-back, and computes the penalty when the Evaluation is finalized. Re-uploads overwrite unfinalized Slots' timestamps; rows matching finalized Evaluations are flagged and never changed. Missing timestamp means no penalty.

**Why:** VivaFlow is a course project, not a production integration with Teams or the COMSATS portal. Student-entered timestamps could be dishonest; portal integrations are out of scope. CRs/TAs already have the submission data, so one CSV upload automates it with minimal complexity.

**Cost:** timestamps must be formatted correctly and interpreted in the session's timezone; the per-row report makes failures visible. Already-finalized rows are flagged rather than silently changed.

### 7.10 Session config freezes at publish

Session states: `draft → open → active → completed`, moved manually by the owning instructor.

- `draft`: everything editable.
- `open`: published for booking; schedule, Lanes/TAs, breaks, rubric, penalty tiers, and deadline are **frozen**.
- `active`: live queue and scoring; no booking changes.
- `completed`: read-only analytics and export.

**Why:** once students have booked Slots, changing the slot length, breaks, or rubric would invalidate their expectations and corrupt scores already being entered. Freezing at publish gives a clean, defensible rule.

### 7.11 Completion is guarded

A session cannot move to `completed` while any **booked** Slot is still waiting, checked in, or in progress, or a Slot is `in_progress`. Unbooked open Slots do not block completion.

**Why:** prevents silently dropping students and keeps analytics and the CSV export complete. Unbooked Slots are just unused capacity, so they should not hold the session hostage.

### 7.12 Slot booking is transaction-safe

Students self-book one Slot per Evaluation Session and may cancel/rebook before it goes active; instructors can manually assign/reassign while open, and students can always read their own booked Slot via `GET /api/v1/sessions/{id}/me/slot` (`404 slot_not_booked` when unbooked, peers never exposed). Concurrent attempts on the last free Slot are resolved with a database row lock plus a unique constraint, so exactly one wins. Booking, cancel, manual assignment, and Auto-assign lock the Evaluation Session row before checking `open`, and the `open → active` start transition takes the same row lock, so Slot changes serialize with activation and cannot commit after it.

**Why:** double-booking is the classic race condition in this domain; a database guarantee is far stronger than client-side checks.

### 7.13 Auto-assign works from a supplied list

Instructors or assigned TAs can submit a list of student registration numbers/emails while the session is `open`; the backend validates they are real student accounts not already booked, shuffles them randomly, and fills free Slots across the session's Lanes. Entries are trimmed and normalized like accounts (emails lower-case, registration numbers upper-case): blanks are `invalid`, unknown accounts `unmatched`, non-student accounts `ineligible`, and a repeated student later in the same list is also `ineligible` with a duplicate message rather than assigned twice. Eligible students are shuffled through an injectable RNG dependency and fill free Slots ordered by `scheduled_start` then `lane_order` (existing bookings are never moved, and free Slot rows are locked during assignment). The response reports each original row as `assigned` (with Slot/Lane IDs, slot number, and scheduled start), `already_booked`, `unmatched`, `ineligible`, `invalid`, or `overflow`, plus summary counts.

**Why:** the proposal mentioned "auto-assigned slots" but there is no course-enrollment table. A TA-provided list solves the missing eligibility question. Random order is fairer than first-come for a generated schedule. This adds a little scope but avoids inventing a roster system.

### 7.14 Finalized marks: instructor-only edits, append-only audit

Completing a Slot finalizes its Evaluation. Before that, the assigned TA can edit scores freely. After finalization:

- TAs cannot edit (post-finalization corrections reject them with `403`, even on their own Lane).
- The owning instructor can edit criterion scores (partial updates merged over the existing scores, which must cover every Rubric Criterion), edit or clear `feedback_notes`, or override `penalty_percent` (0–100), **with a required non-empty reason**, through `POST /api/v1/sessions/{id}/slots/{slot_id}/evaluation/corrections` while the Evaluation Session is `active`. On a `completed` Evaluation Session (or any non-`active` state) corrections and penalty overrides return `409 session_not_active`, leaving the Evaluation and audit logs unchanged; staff/student Evaluation reads and audit-log reads remain available read-only.
- Every change recomputes `raw_weighted_score` and `final_score` with the current penalty (`max(0, round(raw × (1 − penalty_percent/100), 2))`, ROUND_HALF_UP). A penalty override sets `penalty_overridden = true` (keeping `penalty_applied = penalty_percent > 0`) so analytics can distinguish overridden penalties from computed ones.
- Every changed field appends one immutable Score Audit Log entry (`score_audit_logs`: evaluation, actor, field, criterion id for scores, previous value, new value, reason, `changed_at` from the injectable clock) in the same transaction. There is no update/delete API for audit logs.
- `GET /api/v1/sessions/{id}/slots/{slot_id}/evaluation/audit-logs` returns the trail in chronological order (paginated `limit`/`offset`) to the owning instructor or the assigned Lane TA (consistent with staff Evaluation visibility); students get `403`, and other instructors/unassigned TAs do not see the resource.

**Why:** matches the proposal's auditability requirement and "instructor override" idea. Live scoring stays fast for TAs; accountability is preserved by making after-the-fact changes privileged and logged.

### 7.15 Scoring and late-penalty math

- Each Rubric Criterion has a max score and a weight %. All weights in a session must total 100%.
- Weighted total = `sum((awarded_score / max_score) × weight_percent)`, rounded to 2 decimals, out of 100. Arithmetic uses `Decimal` with round-half-up.
- Penalty tiers are ordered `{min_late_minutes, penalty_percent}`. Pick the tier with the largest threshold ≤ lateness. No timestamp or on time → 0%.
- Final score = `max(0, round(raw_weighted_score × (1 − penalty_percent / 100), 2))`. Finalization selects the tier from the Slot's stored `submission_time` versus the session's Submission Deadline using floored whole minutes of lateness; missing timestamps, on/before deadline, or no tiers yield 0%. `penalty_applied` is `true` only when a positive penalty percentage was applied (a matched 0% tier leaves it `false`).

**Worked example:** criteria are Code (40% weight, max 10 — awarded 8) and Viva (60% weight, max 10 — awarded 5). Weighted total = 0.8×40 + 0.5×60 = 32 + 30 = 62. Submitted 45 minutes late, tier says 10% off → final = 62 × 0.9 = 55.8.

**Why:** percentage weights let different criteria have different max scores; applying the penalty to the total with a zero floor is transparent and easy to verify in tests and in the viva.

### 7.16 Auth scope is deliberately small

- Three roles only; public registration always creates a student and exposes only the four input fields in OpenAPI (a raw non-student `role` is still rejected with `403 role_not_allowed`); staff accounts come from the seed script. Instructors get a paginated `GET /students` directory for manual assignment; students and TAs cannot enumerate students.
- Single JWT access token (default 8 hours), bcrypt password hashing.
- No refresh tokens, no email verification, no self-service password reset.
- No file uploads for submitted work (only the timestamp CSV import).

**Why:** enough security for the course scope (hashed passwords, signed tokens, role checks, server-side validation) without building flows the proposal does not need. Fewer moving parts are easier to defend.

### 7.17 Student privacy

Students see their own Slot (including `GET /api/v1/sessions/{id}/me/slot` while the Evaluation Session is `open`, `active`, or `completed` so a page refresh can recover the booked Slot ID for cancel/rebook), live position/ETA, and — only after finalization — their own criterion scores, penalty, and final score. They never see peers' names/scores, draft scores, or staff `feedback_notes` (which stay staff-only).

**Why:** matches the proposal's "transparency vs privacy" conflict. Queue visibility should help a student plan, not expose the class.

### 7.18 Polling, not WebSockets

The frontend polls REST endpoints every 5–10 seconds instead of maintaining WebSocket connections.

**Why:** stateless HTTP is simple, uses the standard course stack, degrades gracefully on unstable Wi-Fi, and is easier to test and defend. The cost is a bounded delay of a few seconds, which is acceptable for a lab queue.

### 7.19 Student directory and list pagination

The frontend needs real `student_id`s for instructor manual assignment, so `GET /api/v1/students` exposes a paginated, searchable student directory (`search`, `limit`, `offset`) returning only `student` accounts. It is instructor-only (`403` for TAs and students) so students cannot enumerate peers. `GET /api/v1/sessions` also accepts optional `limit`/`offset` while keeping its list response shape compatible with polling clients; queue events, Submission Imports, and audit logs were already paginated.

**Why:** the spec requires list endpoints to paginate where lists can grow (students, session lists, queue events, imports). Least-privilege authorization keeps the roster staff-only.

### 7.20 Queue reads are active-only; completed is read-only

`GET .../lanes/{lane_id}/queue`, `GET .../me/live`, and `GET .../lanes/{lane_id}/queue-events` require an `active` Evaluation Session and return `409 session_not_active` otherwise. The lazy no-show sweep and ETA persistence therefore only ever run while active; completed Evaluation Sessions are never rewritten by reads and remain analytics/export read-only, and post-finalization corrections are rejected with `409 session_not_active`.

**Why:** the spec defines `completed` as read-only. Before this guard, a completed-session queue read still recalculated ETAs and committed `updated_at` changes.

### 7.21 Testing through the HTTP API only

One test seam: pytest sends HTTP requests to the FastAPI app against a real PostgreSQL test database, using an overridden clock and an injected RNG for deterministic Auto-assign shuffles. Concurrency tests hit the API from parallel requests, including activation-vs-booking/cancel/reassignment races that hold the Slot row lock to ensure an in-flight Slot change commits before `open → active` can and that activation waits behind it.

**Why:** testing at the highest seam checks what the frontend actually uses — statuses, JSON, ETAs, scores, audit entries, CSV output — without tying tests to internal functions. A real Postgres database is needed to honestly test row locking and unique constraints; the injected clock removes sleep-based flakiness.

---

## 8. What we deliberately excluded (and why)

- **Admin / Course Coordinator role** — scope; three roles match FR1 and the 12-week plan.
- **Course enrollment model / LMS / Teams / portal integrations** — not needed; the CSV import covers submission timestamps.
- **Excel parsing / file uploads** — CSV only; avoids extra parsing dependencies.
- **Refresh tokens, email verification, password reset** — course scope; single JWT is enough.
- **WebSockets** — polling is simpler and sufficient.
- **Multiple ripple engines** — Hybrid only; alternatives are recorded in ADR-0001 and the prototype branch.
- **Multi-evaluator averaging** — one Evaluation per viva.
- **Production deployment/CI** — local setup, migrations, seed, and pytest suite are the deliverables.

---

## 9. Likely viva questions (short answers)

**Q: Why not WebSockets for the live queue?**
Stateless REST polling every 5–10 seconds is simpler, survives flaky Wi-Fi, and is easy to test/defend. The trade-off is up to ~10 seconds of delay, which is fine for a lab queue.

**Q: How do you prevent two students booking the last Slot?**
Inside a transaction we lock the Slot row and rely on a unique constraint for one Slot per student per session. Concurrent requests are tested with parallel HTTP calls against real PostgreSQL; exactly one succeeds.

**Q: How does the ripple engine recalculate ETAs?**
It walks a Lane's Slots in order using actual timestamps for completed/in-progress vivas and projected durations for waiting ones. Not-checked-in students keep their booked time as a floor; checked-in students can be pulled earlier if the Lane is free; scheduled breaks absorb overruns; live breaks push ETAs to their end. It runs after every queue change and after the lazy no-show sweep.

**Q: What happens if a viva overruns by 10 minutes?**
Students behind it are pushed forward from the viva's actual finish; if a scheduled break fits within that delay, later students can stay on their booked times. Showing a checked-in student earlier is only allowed for present students.

**Q: What happens if a student doesn't show up?**
Once booked start + 5-minute grace passes without check-in, the next queue request sweeps them to no-show. First miss: re-queued 3 positions back once (if it fits before session end). Second miss: terminal no-show. TAs/instructors can override with a reason.

**Q: Why does a GET request sometimes change data (the no-show sweep)?**
It is a deliberate lazy sweep so ETAs stay accurate without a cron worker. It runs in one transaction and is recorded as a system Queue Event; the injected clock makes it deterministic to test.

**Q: Can a TA change a score after finalizing?**
No. Only the owning instructor can edit a finalized score or override the penalty, with a required reason; every change is appended to the immutable Score Audit Log. TAs can edit freely before finalization.

**Q: Why is the late penalty based on a CSV file instead of the Teams/portal?**
Integrations are out of scope for a course project and student-entered times are not trustworthy. The CR/TA already has the submission times, so a simple `reg_no, submitted_at` CSV keeps the workflow automated without external dependencies.

**Q: Why is the session frozen once it is published?**
Students have booked Slots based on the schedule; changing slot length, breaks, or rubric after booking would break their expectations and corrupt scores. Draft is fully editable; publish locks it.

**Q: Why one ripple engine instead of three policies?**
A prototype compared three rules; Hybrid balanced predictability with flexibility (present students can move earlier, breaks absorb drift, absent students keep their booked floor). One parameterised engine is much easier to test and defend than three switchable algorithms.

**Q: Why PostgreSQL instead of something simpler like SQLite?**
We need real transactions, row locking for concurrent bookings, foreign-key integrity, and aggregate queries for analytics. PostgreSQL also gives us a realistic test database.

**Q: How do you stop a student from seeing others' data?**
Every route checks the JWT role and ownership. Student responses include only their own Slot/live progress and, once finalized, their own Evaluation; peer names, scores, and staff feedback notes are never returned.

**Q: Why no Admin role?**
The proposal mentioned a Course Coordinator in one table but listed only three roles in FR1, the schema, and the development plan. Three roles with script-provisioned staff keep scope realistic; Admin can be added later.

---

## 10. Build status (update as we go)

- ✅ Proposal, glossary, decision records (ADRs), backend spec (Issue #1), ticket breakdown (#2–#14)
- ✅ Clickable ripple-policy prototype on branch `prototype/ripple-policy` (not merged; decision recorded in ADR-0001)
- ✅ **#2 — Backend scaffold, auth & RBAC foundation**: FastAPI app under `/api/v1` with Swagger/OpenAPI, PostgreSQL + SQLAlchemy 2.0 + Alembic initial migration, student registration, bcrypt password hashes, HS256 JWT login (8h default), profile endpoint, role dependencies, stable error envelope, idempotent account provisioning/seed CLI, and pytest HTTP-seam harness against real PostgreSQL with an injectable clock.
- ✅ **#3 — Instructor drafts an Evaluation Session**: instructor-owned draft session CRUD with schedule, queue policy defaults, Submission Deadline, validated Late Penalty tiers, weighted Rubric Criteria with reported weight total and reorder, one Lane per assigned TA with reassignment/removal, and up to 2 scheduled Breaks per Lane (after-slot or clock window) validated against the session window; draft-only editing enforced.
- ✅ **#4 — Publish session: validation, freeze, Slot generation & lifecycle**: owner-only publish validates TAs/Lanes, exact 100% rubric weights, valid Late Penalty tiers, Submission Deadline, and a window that fits every Lane; generates deterministic Slots per Lane honoring slot duration and scheduled Breaks (after-slot Breaks carry a gap `duration_mins`; clock-window Breaks never overlap a Slot; leftover time ignored), freezes configuration, adds owner-only manual `open → active → completed` transitions with a non-terminal Slot completion guard, and makes session reads role-scoped (owner full, TA own Lane(s), student open-session bookable info only).
- ✅ **#5 — Self-booking, cancellation & instructor manual assignment**: students browse open sessions and free Slots with Lane/TA identity (`PublicLaneRead.ta_id`, `ta_full_name`) and scheduled starts; `POST /sessions/{id}/slots/{slot_id}/book` and `DELETE /sessions/{id}/slots/{slot_id}/booking` enforce one Slot per student per session while `open` (row lock `SELECT … FOR UPDATE` plus the partial unique `(session_id, student_id)` index; parallel last-Slot attempts yield exactly one winner and 409 `slot_not_available`), allow cancel/rebook before `active`, and reject changes once non-open with 409 `session_not_open`; owning instructors manually assign/reassign via `PUT /sessions/{id}/slots/{slot_id}/assignment` with `{"student_id": …}`, atomically moving an already-booked student to the free target Slot (old Slot returns to `open`) and rejecting duplicates/occupied targets/other roles/ownership without leaking. Students cannot touch other students' bookings (404 `slot_not_booked`); TAs get 403; other instructors get 404. The `DELETE .../slots/{slot_id}/booking` route path and Auto-assign `already_booked` outcome token stay as documented contract vocabulary; messages and helpers use Slot language. No new migration was needed — booking persistence reuses the #4 Slots schema and partial unique index.
- ✅ **#6 — List-based random Auto-assign**: `POST /api/v1/sessions/{id}/auto-assign` with `{"entries": [...]}` accepted for the owning instructor or any assigned TA only while the session is `open` (students 403; other instructors and unassigned TAs 404 without leaking existence). Trims/normalizes reg nos/emails, de-duplicates by student (`ineligible` duplicate message), and returns stable per-row `row_number`/`input`/`outcome`/`message` plus `student_id`, Slot/Lane identifiers and `scheduled_start` on `assigned`, and `summary` counts for `assigned`, `already_booked`, `unmatched`, `ineligible`, `invalid`, and `overflow`. Eligible students are shuffled via the overridable `get_rng` dependency and fill free Slots ordered by `scheduled_start` then Lane order (`lane_order`, `lane_id`, `slot_number`) under `SELECT … FOR UPDATE`; existing bookings stay put and parallel last-Slot booking/auto-assign yields one winner. No migration was needed — Auto-assign reuses the #4 Slots schema.
- ✅ **#7 — Live queue: Check-in, start & complete with Hybrid Ripple ETAs**: append-only `queue_events` audit table (with reserved types for live Breaks, no-shows, re-queue/reinstate/overrides); student Check-in while the session is `active`; TA/owner-only guarded Start (`checked_in`, next unresolved Slot, no in-progress viva/Lane, no live Break hook) and Complete with actual timestamps; deterministic pure Hybrid Ripple projection (`app/services/queue_engine.py`) recalculated and persisted on every queue mutation/read (booked floor for not-checked-in waiting Slots, pull-forward for checked-in Slots, scheduled-Break absorption via the booked grid, in-progress projected finish, terminal no-shows and open Slots skipped, optional live-Break end hook); scoped staff Lane queue view with student identities and append-only queue-events read; private student `me/live` view with own position/ETA/status, `slot_in_progress` projected end, and `on_break`/`break_ends_at` placeholders, exposing no peer identities/scores/notes; start/complete request schema is `CompleteEvaluationRequest` and in-progress conflicts use `409 slot_in_progress`.
- ✅ **#8 — Live Breaks on a Lane**: Alembic revision `0008` adds live-Break `status` (`pending`/`active`/`ended`/`cancelled`), `actor_id`, and `note` to `lane_breaks` with a partial unique index allowing one pending/active live Break per Lane while leaving scheduled Break CRUD/serialization unchanged. New staff-only routes `POST /sessions/{id}/lanes/{lane_id}/live-breaks` (`{"duration_mins", "note"?}`), `POST .../live-breaks/{break_id}/end`, and `POST .../live-breaks/{break_id}/cancel` require an `active` session and Lane's TA or owning instructor. Posting on an idle Lane starts an active Break at `now`; posting during an in-progress Slot stores a `pending` Break that activates at the Slot's actual end in Complete. Pending and active Breaks feed the ripple projection (next start blocked with `409 lane_on_break`; waiting/checked-in ETAs pushed to at least Break end while booked floor remains), and end/cancel recalculate ETAs immediately; natural expiry lazily closes active Breaks and records exactly one system `live_break_end` Queue Event at the planned Break end. Lane and student live views add `break_status` and pending projected `pending_break_ends_at` alongside `on_break`/`break_ends_at`. `live_break_start` (at actual start), `live_break_end` (early end), and `live_break_cancel` Queue Events record actor, timestamp, duration, and note.
- ✅ **#9 — Automatic No-show sweep, Re-queue & manual overrides**: lazy ADR-0003 sweep runs inside queue reads/mutations for `active` sessions using the injectable clock (no cron); waiting Slots past `booked_floor_start + grace_minutes` with no Check-in are swept to a system `requeue` (`actor_id = null`, delta = booked-floor shift) when `requeue_count == 0`, moved behind `requeue_window` positions (clamped to last) with `booked_floor_start` reset to the new grid time and projected finish within `end_time`, or to terminal `no_show` with system `no_show_auto` on a second miss/no fit. Added migration `0006` (`slots.booked_floor_start`), swept triggers on staff Lane queue read, student live view, queue-events read, Check-in, start, complete, and override endpoints before validating/responding in the same transaction; re-queued waiting Slots remain checkable-in and expose `requeue_count = 1` as the Re-queued marker. Added TA/owning-instructor-only active-session override routes `POST /sessions/{id}/slots/{slot_id}/no-show`, `/requeue`, and `/reinstate` with required non-empty `reason` bodies, stable errors (`slot_not_markable_no_show` for statuses other than waiting/checked-in, `slot_not_waiting`, `requeue_no_fit`, `slot_not_no_show`, `reinstate_no_fit`, `session_not_active`), Queue Events (`no_show_manual`, manual `requeue` with staff actor, `reinstate`) carrying actor/reason/timestamp, and ripple recalculation; manual No-show accepts `waiting` or `checked_in`, manual re-queue moves a `waiting` Slot and records `requeue` (system auto re-queue keeps `actor_id = null`), and reinstating resets the booked floor no earlier than the override time while clearing `check_in_time` so a fresh Check-in works cleanly.
- ✅ **#10 — Rubric scoring & Evaluation finalization**: migration `0007` adds 1:1 `evaluations` (unique `slot_id`, evaluator, nullable draft totals, `penalty_percent` default 0, `penalty_applied` default false, `final_score`, `feedback_notes`, `finalized_at`) and `criterion_scores` (unique evaluation+criterion with awarded score). `PUT /api/v1/sessions/{id}/slots/{slot_id}/evaluation` saves/upserts draft scores and feedback while a Slot is `in_progress` (assigned TA or owning instructor only, freely editable before finalization, 0..max_score and rubric membership/duplicate/finite validation); `GET .../evaluation` exposes staff detail (draft/final state, feedback, scores, totals); student `GET /api/v1/sessions/{id}/me/evaluation` returns only the student's own finalized breakdown and never drafts, peers, or `feedback_notes`. `POST /api/v1/sessions/{id}/slots/{slot_id}/complete` now accepts an optional `{"criterion_scores": [{"criterion_id": …, "awarded_score": …}], "feedback_notes": …}` body merged over any saved draft, rejects incomplete/out-of-range/unknown/duplicate/non-numeric criteria with no state change (`409 incomplete_evaluation`, `422` score errors), computes `raw_weighted_score = round(sum((awarded/max) × weight_percent), 2)` with `Decimal` `ROUND_HALF_UP`, applies the neutral 0% penalty hook (ready for #11), finalizes the Evaluation (`finalized_at`, finalizing evaluator), marks the Slot completed, records the complete Queue Event, and ripples ETAs in one transaction; repeated/concurrent completion finalizes exactly once (`unique slot_id`, `409 slot_not_in_progress`). Post-finalization draft edits are blocked (`409 evaluation_already_finalized`) pending the instructor audited override path; validation error envelopes safely serialize non-finite input values.
- ✅ **#11 — Late Penalty & Submission Import CSV**: migration `0009` adds `submission_imports` (session, uploaded_by actor, filename, created/updated timestamps) and `submission_import_rows` (row_number, reg_no, raw submitted_at, parsed UTC timestamp, outcome, message, student/slot/lane IDs). Staff upload `POST /api/v1/sessions/{id}/submission-imports` accepts multipart `file` or a plain-text CSV body while the session is `open`/`active` (JSON envelopes are rejected with `422 invalid_submission_import_payload`) (draft/completed return `409 submission_import_not_allowed`), requires exact `reg_no,submitted_at` header (`422 invalid_submission_import_header`), interprets naive ISO timestamps in the session timezone via `zoneinfo` and normalizes aware timestamps to UTC, trims/normalizes registration numbers, skips blank lines, reports per-row outcomes (`applied`, `unknown_reg_no`, `not_booked`, `invalid`, `flagged_finalized`) with summary counts, applies/overwrites `Slot.submission_time` only for unfinalized Slots, and flags finalized rows without changing data; `GET .../submission-imports` and `GET .../submission-imports/{import_id}` return persisted import history/reports to the owning instructor or any assigned TA (students 403; unassigned TA/other instructor 404). Finalization now computes the Late Penalty from Slot `submission_time` vs Submission Deadline (missing/on-time/no tiers → 0%), selects the greatest `min_late_minutes <=` floored lateness minutes, sets `penalty_percent`, `penalty_applied = penalty_percent > 0`, and `final_score = max(0, round(raw × (1 − percent/100), 2))` atomically with completion, ripple and queue event. Import record itself carries actor/timestamp as the event.
- ✅ **#12 — Post-finalization corrections & immutable audit trail**: migration `0010` adds append-only `score_audit_logs` (evaluation, `changed_by_id`, field, criterion id for criterion scores, JSONB previous/new value, reason, `changed_at`; no `updated_at`, no mutation routes) and `evaluations.penalty_overridden`. Owning instructor only: `POST /api/v1/sessions/{id}/slots/{slot_id}/evaluation/corrections` takes required non-empty `reason` plus any of partial `criterion_scores` (validated against session rubric/range/duplicates/finite and merged over existing scores, which must cover all criteria), `feedback_notes` (null clears), and `penalty_percent` (0–100 numeric); validates all before mutating, recomputes `raw_weighted_score` with existing Decimal ROUND_HALF_UP helpers and `final_score` with the effective penalty (floor 0), sets `penalty_overridden` / `penalty_applied = penalty_percent > 0`, and appends one audit entry per changed field (criterion score, feedback, penalty, raw, final) with actor/reason/clock timestamp in one transaction. TAs (403 even on own Lane), students (403), and non-owning instructors/unassigned TAs (404 without leaking) are blocked; drafts keep using the existing `PUT .../evaluation` route (correction route returns `409 evaluation_not_finalized` on drafts, `404 evaluation_not_found` when absent). Staff read `GET .../evaluation/audit-logs` (chronological, paginated, owning instructor or assigned Lane TA; students 403, other instructors/unassigned TAs 404); existing staff/student Evaluation reads unchanged except staff detail adds `penalty_overridden`.
- ✅ **#13 — Analytics, TA Consistency View & CSV grade export**: instructor-only, owned-session-only read endpoints available while the session is `active` or `completed` (draft/open return `409 analytics_not_available` / `409 export_not_available`; students/TAs `403`; other instructors `404`; unauthenticated `401`). `GET /api/v1/sessions/{id}/analytics` returns Slot progress counts, planned vs actual Slot duration (planned = `slot_duration_mins`; actual from completed Slots' `actual_start`/`actual_end` with count/average/min/max/list), finalized-Evaluation final-score distribution (count/mean/median/min/max), per-TA averages grouped by actual evaluator matching each assigned TA's user ID (final raw/awarded-percent averages and count, including zero-evaluation TAs; instructor-finalized Evaluations are never attributed to a TA), penalty summary (evaluated/penalized counts, penalty-percent total/average, deduction total/average, and isolated `override_count` counting finalized Evaluations with `penalty_overridden = true` from #12's audited penalty-override marker), and live Lane status (per-Lane progress, `current_slot` for the in-progress Slot, active/pending live Break state with ends-at values using the injected clock; completed sessions report static non-break state). `GET /api/v1/sessions/{id}/analytics/ta-consistency` is informational only (`informational_only: true` and note), compares each lane TA's average awarded percentage per Rubric Criterion and overall average final score against TA-attributed session means (Evaluations finalized by assigned TAs only; instructor-finalized Evaluations excluded), reports deviations in percentage points, and flags only strict `abs(deviation) > 15`pp (exactly ±15 is not flagged; zero-evaluation TAs return null averages/deviations and unflagged). `GET /api/v1/sessions/{id}/grades/export` returns `text/csv` attachment `session-{id}-grades.csv` with one row per booked Slot (unbooked excluded, no-shows included with blank evaluation fields), header `registration_number,full_name,email,lane,ta,slot_number,scheduled_start,check_in_time,actual_start,actual_end,slot_status,raw_weighted_score,penalty_percent,penalty_applied,final_score,finalized_at,submission_time` (`lane` = Lane order, `ta` = TA full name, ISO 8601 UTC timestamps, empty strings for absent values, csv-module escaping). No schema migration needed.
- ✅ **#14 — Demo seed data, README & backend docs**: idempotent `python -m app.cli seed-demo` (service in `app/services/demo_seed.py`, original `seed-accounts`/`provision` preserved) creates the demo instructor, 3 TAs, 25 student accounts, and an `open` **CSC336 Demo Lab Viva** Evaluation Session scheduled for the next local day 09:00–12:00 `Asia/Karachi` with 3 Rubric Criteria totaling exactly 100% (40/40/20), 4 valid scheduled Breaks across 3 Lanes (after-slot and clock-window shapes, ≤2 per Lane), deterministic 15-minute Slots, 20 booked students spread across Lanes with remaining open Slots, and a sample CSV Submission Import reporting `applied` (12, across on-time/10%/20% tiers), `not_booked`, `unknown_reg_no`, and `invalid` rows; re-running converges without duplicates and converges after `seed-accounts`. Added a comprehensive root `README.md` (prerequisites, Docker/local PostgreSQL setup, env vars, migrations, seeding/demo credentials, running Uvicorn/Swagger, pytest against real PostgreSQL, project structure, role-scoped API flows and error envelope), `docs/er-diagram.md` (Mermaid ER diagram matching the implemented tables/columns/constraints), and `docs/design-justification.md` (links Hybrid engine to ADR-0001/prototype, parallel Lanes to ADR-0002, lazy sweep/Re-queue to ADR-0003, plus CSV import/late penalty, scoring math, audit trail, auth/RBAC, and testing seam). Added `tests/test_demo_seed.py` proving idempotency/counts/observable dataset; full pytest suite and a fresh README-only setup walkthrough pass.
- ✅ All backend tickets **#2–#14** are complete. The full details live in the ADRs, spec (#1), README, ER diagram, design justification note, and viva notes.
- ✅ **Frontend portals merged into `main`**: React + Vite + Tailwind app in `frontend/` covering authentication and role routing, instructor scheduling/weighted rubric/Lanes/scheduled Breaks/lifecycle/assignments/CSV imports/analytics/TA consistency/history/finalized-score corrections/grade CSV, student booking/cancellation/Check-in/private live ETA and results, and TA live Lane controls/overrides/Breaks/grading/draft notes, plus Node unit tests, browser smoke check, live integration exercise and `frontend/VIVA_GUIDE.md`. Frontend verification commands (run from `frontend/`) are `npm test` (also `cd frontend && npm test`), `npm run build`, `node smoke.mjs` and `node integration.mjs`. The root `README.md` is now the single project README covering both backend and frontend setup/verification; `frontend/README.md` was removed. Known frontend limits: students list only open Evaluation Sessions (use My Slots/ID for active/completed work), TA lookup needs the profile ID, History is paginated while the student directory shows the first API page, queue reads do not expose the live Break ID so the posting browser remembers it locally (the server validates the supplied ID for that Lane's pending/active live Break on End/Cancel; another browser must enter the numeric ID), and advanced draft actions (criterion reorder, draft delete, Lane TA reassignment, clock-window Break creation and scheduled Break editing) remain API-only.
- 🔧 **Frontend regression fixes**: extracted pure queue logic (`frontend/src/queueLogic.js`) so draft payloads reject clearing saved marks while allowing partial drafts (H2), corrections send only changed fields and reject no-ops with feedback clear/penalty override support (H1) using backend-compatible ROUND_HALF_UP two-decimal comparison that omits unchanged penalties and rounding-equivalent scores, and scheduled Break active intervals drive the live status display; Student result Refresh reloads corrected marks (H3), NoShowWatch polls for reinstatement, failed polls show Retry while preserving loaded data and unsaved forms on the same path, and expired/non-auth bootstrap failures are handled distinctly; Reports history is paginated with pageSize+1 lookahead and Update reports refreshes the independent analytics hooks; live Break IDs are remembered per browser Lane and stale remembered IDs clear when the queue confirms no active/pending Break; saved-Slot shortcuts use shared validated storage (`frontend/src/storage.js`) that rejects malformed nested entries and tolerates unavailable localStorage. Verification was hardened: `demo.mjs` parses the README demo table robustly, `smoke.mjs` uses strict mocks that fail on unexpected routes/methods or browser page errors with simulated failed-poll/Retry, unsaved grading-draft preservation across a failed Lane queue poll, No-show reinstatement polling and corrected-result refresh discovered through Find my Slot, `integration.mjs` drives consequential writes through visible controls (manual assignment, Auto-assign, queue overrides, live Break post/end, instructor correction) with independent API/import assertions and exact status/marker selectors, and `node --test` covers queue payload/rounding helpers, scheduled-Break helpers, validated shortcut storage, API error details and demo parsing. `frontend/VIVA_GUIDE.md` and README demo/limits text were aligned.
- 🔧 **Post-review fixes (branch `review-fixes`)**: replaced Viva API/schema vocabulary with Slot/Evaluation terms (`CompleteEvaluationRequest`, `slot_in_progress`, `CurrentSlot`/`current_slot`, `slot_in_progress` 409) and Booking-noun wording with `slot_not_booked`/Slot messages while keeping the spec-mandated `DELETE .../slots/{slot_id}/booking` path and `already_booked` Auto-assign outcome token; extracted shared access/session guards (`app/services/access.py`) and Slot reset helper; replaced tuple scoring input with `WeightedCriterionScore` and removed the `quantize_awarded_score` passthrough; typed `ProjectionSlot.status`/model status helpers with enums without a migration; split `sessions` API into sessions/rubric/lanes routers and `live_queue` into transition, projection, Break, sweep, override, event, and error modules (plus `grade_export.py`); added instructor-only paginated `GET /api/v1/students` search directory and paginated `GET /api/v1/sessions`; natural Live Break expiry now records one system `live_break_end` event at the Break end; removed Submission Import JSON envelope support (multipart/plain text only); hid registration `role` from OpenAPI while preserving `403 role_not_allowed` for raw staff-role attempts; gated live queue reads/queue-events to `active` (`409 session_not_active`) so completed sessions stay read-only; manual No-show now accepts `waiting` or `checked_in`, manual re-queue records `requeue` with actor/reason/delta, and reinstate clears `check_in_time`.
- 🔧 **Second review fixes (branch `review-fixes-2`)**: live Break post/end/cancel now run the lazy no-show sweep after locking Lane Slots before mutation/event/recalculation, and end/cancel share one closure workflow; scheduled Breaks now block starts during their active interval (clock window or after-slot `scheduled_start + slot_duration_mins` for `duration_mins`) with `409 lane_on_break` and push checked-in/waiting ETAs to at least the Break end; shared full Break-aware projection fit check (pending/active live + scheduled Breaks) applies to auto first no-show Re-queue, manual Re-queue, and reinstate; removed Live Break helper wrappers, extracted booking commit/conflict helper, introduced typed `BreakViewState` for queue snapshots, and shared the evaluation `ScoreInput` payload mapper across routes; added student-scoped `GET /api/v1/sessions/{id}/me/slot` while the Evaluation Session is open/active/completed (draft 404 `session_not_found`, unbooked/peer 404 `slot_not_booked`); rejected post-finalization corrections/penalty overrides on non-`active` Evaluation Sessions (`409 session_not_active`) leaving completed values/audit unchanged; locked the Evaluation Session row in booking/cancel/manual-assignment/Auto-assign and the `open → active` start transition with real-PostgreSQL parallel race tests; refreshed shared "Evaluation Session" wording in errors/docstrings/README; and attributed per-TA analytics and the TA Consistency View only to the actual `evaluator_id` matching assigned TA user IDs, excluding instructor-finalized Evaluations from per-TA rows and the TA Consistency View mean while keeping them in overall score distribution/penalty/export. No new migration (head remains `0010`).

---

## 11. How to maintain these notes

When a decision changes during implementation:

1. Check whether the domain wording changed → update `GLOSSARY.md`.
2. If it is a hard-to-reverse, surprising trade-off → add or update an ADR in `docs/adr/`.
3. Update the matching section here in `docs/viva-notes.md` (and the build status if a ticket finishes).
4. Mention it in the commit message.

This keeps the viva notes honest and short — the full detail always lives in the ADRs, spec, and issues.
