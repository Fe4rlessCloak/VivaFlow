# VivaFlow

**VivaFlow** is a full-stack lab-viva workflow app: a React + Tailwind frontend with
separate Instructor, TA, and Student portals backed by a FastAPI + PostgreSQL API.
The backend provides authentication and RBAC, Evaluation Session configuration and
lifecycle, parallel TA Lanes with deterministic Slot generation, student self-booking
and Auto-assign, live queue transitions with a Hybrid Ripple ETA engine, scheduled
and live Breaks, lazy No-show sweep with one bounded Re-queue, rubric scoring, Late
Penalty from a staff CSV Submission Import, immutable audit trails, instructor
analytics, the TA Consistency View, and CSV grade export.

Related documents:
- [Frontend viva guide](frontend/VIVA_GUIDE.md) — frontend implementation notes, demo sequence, likely questions
- [ER diagram](docs/er-diagram.md) — matches the implemented SQLAlchemy models / Alembic migrations
- [Design justification note](docs/design-justification.md) — decisions and trade-offs linked to ADRs/prototype
- [Plain-language project notes](docs/viva-notes.md) — plain-language guide, likely questions, build status
- [Glossary](GLOSSARY.md) and [ADRs](docs/adr/)

---

## Local setup

### Prerequisites

- **Python 3.11+** (3.13 is what the project was developed and tested with)
- [`uv`](https://docs.astral.sh/uv/) for dependency management and virtualenvs
- **PostgreSQL 16** running locally, or Docker for the provided container command
- **Node.js** (tested with 26.15.1) for the React frontend in `frontend/`

### 1. Start PostgreSQL

Using the Docker image (matches local development defaults):

```bash
docker run --name vivaflow-postgres \
  -e POSTGRES_USER=vivaflow \
  -e POSTGRES_PASSWORD=vivaflow \
  -e POSTGRES_DB=vivaflow \
  -p 5432:5432 \
  -d postgres:16-alpine
```

If the container already exists, start it with `docker start vivaflow-postgres`.
Create additional databases (for example a dedicated test database) with:

```bash
docker exec vivaflow-postgres createdb -U vivaflow vivaflow_test
```

Alternatively, with a local PostgreSQL installation:

```bash
psql -d postgres -c "CREATE ROLE vivaflow LOGIN PASSWORD 'vivaflow' CREATEDB;"
createdb -O vivaflow vivaflow
createdb -O vivaflow vivaflow_test
```

### 2. Configure the environment

```bash
cp .env.example .env    # adjust DATABASE_URL / JWT_SECRET for your machine
uv sync                 # creates .venv and installs app + dev dependencies
```

### 3. Run migrations

```bash
uv run alembic upgrade head    # applies migrations 0001 through 0010
```

### 4. Seed local demo data

```bash
uv run python -m app.cli seed-demo
```

`seed-demo` is idempotent: running it again on the same database does not duplicate
accounts, the Evaluation Session, Rubric Criteria, Lanes, Breaks, Slots, bookings,
or the Submission Import. It also converges safely if `seed-accounts` was run first.

### 5. Start the API server

```bash
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

Once running:

- API base URL: `http://127.0.0.1:8000/api/v1`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`
- Health check: `curl http://127.0.0.1:8000/api/v1/health` → `{"status":"ok"}`

Quick login smoke test (after `seed-demo`):

```bash
curl -s -X POST http://127.0.0.1:8000/api/v1/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"email":"instructor@vivaflow.dev","password":"instructor123"}'
```

### 6. Start the frontend

With the API running, open another terminal at the repository root and start the React
portal:

```bash
cd frontend
npm ci
npm run dev
```

On Windows use `npm.cmd` instead of `npm`. Open the URL printed by Vite, normally
http://localhost:5173. The dev server forwards `/api` to FastAPI at 127.0.0.1:8000, so
no frontend environment variables are required. For deployment, route `/api` to
FastAPI and send other browser routes to `index.html`.

### Environment variables

Settings are loaded by `app/core/config.py` from `.env` and process environment.
Copy `.env.example` to `.env` and adjust as needed.

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow` | SQLAlchemy/psycopg PostgreSQL URL used by the app, Alembic, and CLI |
| `JWT_SECRET` | dev-only placeholder | HMAC signing secret; set a long random value outside local dev |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm |
| `JWT_EXPIRY_HOURS` | `8` | Access token lifetime in hours |
| `BCRYPT_ROUNDS` | `12` | bcrypt cost factor (tests set this lower for speed) |
| `ENVIRONMENT` | `development` | Informational environment label |
| `TEST_DATABASE_URL` | `postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow_t2` | Dedicated database used by pytest; read from the **shell environment** by `tests/conftest.py`, not from `.env` |

---

## Database migrations

Alembic reads `DATABASE_URL` (falling back to the settings default):

```bash
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "describe change"
uv run alembic downgrade -1
```

Migrations `0001`–`0010` create the full schema (users, Evaluation Sessions, Rubric
Criteria, Lanes, Lane Breaks, Slots, Queue Events, Evaluations, Criterion Scores,
Submission Imports/Rows, and Score Audit Logs). See the
[ER diagram](docs/er-diagram.md) for all tables and constraints.

---

## Seed CLI and demo credentials

Public registration only creates `student` accounts. Staff accounts, demo students,
and sample Evaluation Session data come from the idempotent account/demo seed services and CLI:

```bash
# Full demo dataset: accounts + sample open Evaluation Session + bookings + import
uv run python -m app.cli seed-demo

# Only the three default accounts (instructor, TA, student)
uv run python -m app.cli seed-accounts

# Provision a specific account
uv run python -m app.cli provision \
  --role instructor \
  --full-name "Dr Sara Ahmed" \
  --registration-number STAFF-INS-001 \
  --email sara.ahmed@vivaflow.dev \
  --password instructor123
```

### Demo accounts (development only)

`seed-demo` creates 1 instructor, 3 TAs, and 25 students. All passwords are
dev-only defaults and must not be reused outside local demos. The frontend browser
scripts read these rows locally through `frontend/demo.mjs`; no password or token
belongs in the browser bundle.

| Role | Name | Email | Password | Registration number |
|---|---|---|---|---|
| instructor | Demo Instructor | `instructor@vivaflow.dev` | `instructor123` | `STAFF-INS-001` |
| ta | Demo TA | `ta@vivaflow.dev` | `ta123456` | `STAFF-TA-001` |
| ta | Demo TA 2 | `ta2@vivaflow.dev` | `ta123456` | `STAFF-TA-002` |
| ta | Demo TA 3 | `ta3@vivaflow.dev` | `ta123456` | `STAFF-TA-003` |
| student | Demo Student | `student@vivaflow.dev` | `student123` | `FA23-BCS-101` |
| student | Demo Student 02 … 25 | `student2@vivaflow.dev` … `student25@vivaflow.dev` | `student123` | `FA23-BCS-102` … `FA23-BCS-125` |

`seed-accounts` creates only the first instructor, first TA, and `Demo Student`.

### What `seed-demo` creates

From a clean migrated database, `seed-demo` creates:

- The demo instructor, 3 TAs (3 Lanes), and 25 student accounts (`FA23-BCS-101`–`125`).
- One published (`open`) Evaluation Session titled **CSC336 Demo Lab Viva**, course
  code `CSC336`, scheduled for **09:00–12:00 Asia/Karachi on the next local day**
  with 15-minute Slots, 5-minute grace window, 3-position re-queue window,
  Submission Deadline two days before the Evaluation Session at 09:00 local, and Late Penalty
  tiers `1 min → 10%` and `1440 min → 20%`.
- Three Rubric Criteria totaling exactly 100%: **Code Quality** (40%, max 10),
  **Viva Defense** (40%, max 10), **Documentation** (20%, max 10).
- Four scheduled Breaks across the Lanes within the two-per-Lane limit, using both
  after-slot and clock-window shapes (Lane 1: 10 min after Slot 4; Lane 2:
  10:30–10:40 local clock window; Lane 3: 5 min after Slot 4 and 11:00–11:05 local).
- Generated Slots for every Lane, with the first 20 students deterministically
  booked across the Lanes (one Slot per student per Evaluation Session) and remaining Slots
  open for self-booking/Auto-assign demos.
- One sample Submission Import (`demo-submission-import.csv`, 15 data rows):
  12 `applied` (6 on time, 3 at the 10% tier, 3 at the 20% tier), 1
  `not_booked`, 1 `unknown_reg_no`, and 1 `invalid` timestamp.

The account service (`app/services/accounts.py`) and demo seed service
(`app/services/demo_seed.py`) are the same functions used by the CLI and tests.

---

## Tests

### Backend tests

Create the dedicated test database once (pytest drops and recreates its `public`
schema, then runs Alembic to `head`):

```bash
docker exec vivaflow-postgres createdb -U vivaflow vivaflow_test
TEST_DATABASE_URL=postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow_test \
  uv run pytest
```

The suite drives the real FastAPI app through `TestClient` against a real PostgreSQL
database:

1. Drops and recreates the `public` schema in `TEST_DATABASE_URL`.
2. Runs Alembic migrations to `head`.
3. Truncates tables between tests.
4. Overrides the `get_now` dependency with a controllable fake clock (no sleeps) and
   the RNG dependency where deterministic Auto-assign ordering is needed.
5. Exercises concurrent Slot booking/queue behavior and activation-vs-booking/cancel/
   reassignment races with parallel HTTP requests against real PostgreSQL.

**Warning:** the test harness wipes the database named in `TEST_DATABASE_URL`; never
point it at a database you care about. If `TEST_DATABASE_URL` is unset, it defaults
to `vivaflow_t2`, so always pass a dedicated database name explicitly.

### Frontend verification

From `frontend/`, run `npm test` for the Node unit tests (queue payload builders and
correction rounding/diffing, scheduled-Break intervals, validated saved-Slot shortcut
storage, Fetch/API error details and demo-table parsing) and
`npm run build` for the production bundle (use `npm.cmd` on Windows).

Run `node smoke.mjs` with a fresh open `seed-demo` dataset, FastAPI running, port 5192
free, and Edge installed. Set `BROWSER_CHANNEL` to `chrome` for Google Chrome. The
browser check signs in as the three demo roles, visits their first Evaluation Session,
reloads, checks profile, and signs out. Separate intercepted browser flows use strict
mocks (unexpected API routes/methods or browser page errors fail the run) to simulate
booking through grading, failed Live and Lane queue polling with Retry (preserving an
unsaved grading draft and its form across a failed queue poll), No-show reinstatement
polling, and corrected-result refresh discovered through Find my Slot. Use a disposable
demo database for demonstrations; reading an active queue can trigger the backend
No-show sweep.

For the real write test run `node integration.mjs` from `frontend/` with port 5193
free. This creates a new local Evaluation Session on every run and uses the seeded
users. Consequential mutations (manual assignment, Auto-assign, Queue overrides, Live
Break post/end and instructor correction) are driven through visible browser controls
with independent API assertions. It changes only that new Evaluation Session and its
related records. Successful runs leave a completed record. Interrupted runs can leave
test records in an earlier state. Do not run it against a shared production environment.

---

## Project structure

```text
app/
  main.py                 FastAPI app factory, exception handlers, /api/v1 router
  cli.py                  seed-demo / seed-accounts / provision CLI
  core/
    config.py             Pydantic settings (.env + environment)
    clock.py              Single injectable UTC `get_now` clock seam
    errors.py             Stable error envelope + FastAPI handlers
    security.py           bcrypt hashing, HS256 JWT create/decode
    randomness.py         Injectable RNG dependency for Auto-assign
  db/                     SQLAlchemy engine/session (`SessionLocal`)
  models/                 SQLAlchemy 2.0 models for all tables
  schemas/                Pydantic v2 request/response models
  services/
    accounts.py           Normalized account provisioning / seed
    demo_seed.py          Idempotent demo dataset seed
    access.py             Shared Evaluation Session/Lane/Slot lookup + role/ownership guards
    scheduling.py         Deterministic Lane Slot generator + Breaks
    session_config.py     Draft/lifecycle guards and publish/Break validation
    bookings.py           Self-booking, cancel/rebook, manual assignment
    auto_assign.py        List-based random Auto-assign with report
    queue_engine.py       Pure Hybrid Ripple ETA projection
    queue_projection.py   Lane projection glue + staff/student live read views
    queue_transitions.py  Check-in, start and complete transitions
    queue_events.py       Append-only Queue Event recording and reads
    queue_overrides.py    Manual No-show, Re-queue and reinstate overrides
    queue_errors.py       Stable live-queue transition errors
    live_breaks.py        Live Break lifecycle, expiry events and view state
    no_show_sweep.py      Lazy No-show sweep and Re-queue planning
    live_queue.py         Public facade re-exporting the queue modules
    scoring.py            Weighted total + Late Penalty math (Decimal)
    evaluations.py        Draft/finalized scoring, corrections, audit logs
    submission_imports.py CSV parsing, per-row report, timestamp application
    analytics.py          Evaluation Session analytics + TA Consistency View
    grade_export.py       CSV grade export for owned Evaluation Sessions
  api/v1/                 Route modules: auth, students, sessions, rubric, lanes,
                          bookings, queue, evaluations, submission_imports,
                          analytics, health
alembic/versions/         Migrations 0001–0010
docs/                     Proposal, ADRs, ER diagram, design justification, viva notes
tests/                    pytest HTTP-seam suite against real PostgreSQL
frontend/
  index.html, vite.config.js  Vite + React + Tailwind entry/config and `/api` dev proxy
  src/main.jsx            Registration, login, user profile, role routes and Evaluation Session lists
  src/api.js, ui.jsx      Authenticated Fetch, error handling, polling, forms and status labels
  src/storage.js          Validated browser-local saved-Slot shortcut storage
  src/Staff.jsx           Scheduling, weighted rubric CRUD, Lanes, scheduled Breaks, lifecycle actions, assignments and CSV imports
  src/Student.jsx         Booking, cancellation, Check-in, live ETA and private results
  src/Queue.jsx           Live Lane controls, overrides, Breaks, grading, draft notes and corrections
  src/queueLogic.js       Pure queue payload builders and scheduled-Break helpers
  src/Reports.jsx         Score, duration, penalty and TA charts, consistency, paginated history and grade CSV
  src/style.css           Tailwind styles
  test/, browserTestSupport.mjs, smoke.mjs, integration.mjs, demo.mjs  Node tests, shared browser/Vite/auth helpers, browser checks, live integration exercise and demo-table lookup
  VIVA_GUIDE.md           Frontend viva notes, questions and presentation sequence
```

### Frontend portals and limits

The React + Tailwind frontend implements all three role portals: authentication and
role routing, instructor scheduling/rubric/Lanes/Breaks/lifecycle/assignments/imports,
student booking/Check-in/live ETA/results, TA live queue controls/overrides/grading,
and instructor reports/consistency views/CSV export. See the
[frontend viva guide](frontend/VIVA_GUIDE.md) for design decisions, likely questions
and the presentation sequence.

Known limits: the backend lists only open Evaluation Sessions to students — use My
Slots or the ID for active and completed work. TA lookup requires a profile ID. The
posting browser remembers a live Break ID in browser local storage for that Lane and
prefills the End/Cancel form. Queue reads do not expose the live Break ID, so the UI
cannot confirm the remembered ID; the server validates the supplied ID (that Lane's
pending/active live Break) when End/Cancel is submitted, and another browser needs the
numeric ID to end it early. Scheduled Break creation in the UI supports the
after-Slot format; advanced draft operations (criterion reorder, draft delete, Lane TA
reassignment, clock-window Break creation and scheduled Break editing) remain API-only.
History is paginated; the student directory shows the first API page. Refresh after
lifecycle changes and click Update reports for the latest statistics (an ordinary
Refresh does not refresh the independent analytics hooks).

---

## API overview (v1)

All endpoints live under `/api/v1`. Requests/responses are JSON (except the CSV
grade-export download and CSV Submission Import upload). Authenticated routes expect
`Authorization: Bearer <access_token>`. Timestamps are stored and returned as
timezone-aware UTC ISO 8601.

**Roles:** `student`, `ta`, `instructor`. Students see/act only on their own
Slots/Evaluations; TAs only on Evaluation Sessions whose Lane is assigned to them;
instructors only on Evaluation Sessions they own (they may act on any Lane in an
owned Evaluation Session).

**Evaluation Session lifecycle:** `draft → open → active → completed` (forward-only,
manual by the owning instructor). `open` allows Slot booking/assignment changes and
Submission Import; `active` allows Check-in, queue/scoring, live Breaks, corrections,
analytics; `completed` is read-only analytics/export. Live queue read endpoints and
post-finalization corrections require `active`.

### Error envelope

All error responses use one stable shape:

```json
{
  "error": {
    "code": "invalid_credentials",
    "message": "Invalid email or password.",
    "details": null
  }
}
```

- Validation errors: `422` with `code: "validation_error"` and Pydantic entries in
  `details` (domain-specific `422` codes are also used, e.g.
  `invalid_submission_import_header`, `criterion_score_out_of_range`).
- Missing credentials: `401 not_authenticated`; invalid token: `401 invalid_token`;
  expired token: `401 token_expired`; bad login: `401 invalid_credentials`.
- Wrong role / ownership: `403 forbidden` (unowned resources often return
  `404 not_found` to avoid leaking existence).
- Duplicate accounts: `409 email_already_registered` /
  `registration_number_already_registered`; public registration with a non-student
  `role` is `403 role_not_allowed`.
- State conflicts use `409` with machine-readable codes such as
  `session_not_open`, `session_not_draft`, `session_not_active`,
  `invalid_session_transition`, `session_completion_blocked`,
  `slot_not_available`, `already_booked`, `slot_not_next`,
  `slot_not_checked_in`, `slot_in_progress`, `slot_not_markable_no_show`,
  `slot_not_booked`, `lane_on_break`, `incomplete_evaluation`,
  `evaluation_already_finalized`,
  `submission_import_not_allowed`, `analytics_not_available`,
  `export_not_available`.

### Auth and health

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness check: `{"status": "ok"}` |
| `POST` | `/auth/register` | Public | Register a `student` with exactly `full_name`, `registration_number`, `email`, `password` (these are the only fields advertised in OpenAPI). A raw attempt to supply a non-student `role` is still rejected with `403 role_not_allowed`; no staff account can be self-registered. Returns `201` with user |
| `POST` | `/auth/login` | Public | `email` + `password` → `{access_token, token_type, expires_in, user}` |
| `GET` | `/auth/me` | Bearer | Return authenticated user profile |
| `GET` | `/students` | Instructor only | Paginated student directory (`search`, `limit` default 50 max 200, `offset`) returning `UserRead` student accounts only, ordered by id; `search` case-insensitively matches full name, registration number, or email. Instructors use it to find `student_id`s for manual assignment; students and TAs get `403` so students cannot enumerate peers |

Email is normalized lowercase, registration number uppercase; duplicates return
`409`. Passwords are bcrypt hashes (min 8 chars, max 72 bytes).

### Evaluation Sessions, rubric, lanes, breaks

| Method | Path | Role | Description |
|---|---|---|---|
| `POST` | `/sessions` | Instructor | Create a `draft` Evaluation Session: `title`, `course_code`, `start_time`, `end_time`, `slot_duration_mins`, optional `grace_minutes` (5), `requeue_window` (3), `submission_deadline`, `penalty_tiers` (`[{min_late_minutes, penalty_percent}]`), `timezone` (`Asia/Karachi`) |
| `GET` | `/sessions` | Bearer | Role-scoped paginated list (`limit` default 50 max 200, `offset`, list response shape): owned Evaluation Sessions for instructor, Laned Evaluation Sessions for TA, `open` public bookable view for student |
| `GET` | `/sessions/{id}` | Bearer | Role-scoped detail; owner/TA include Slots and config, student gets public bookable info while `open` |
| `PATCH` | `/sessions/{id}` | Instructor owner | Edit draft configuration (including penalty tiers/deadline) |
| `DELETE` | `/sessions/{id}` | Instructor owner | Delete a draft Evaluation Session (`204`) |
| `POST` | `/sessions/{id}/publish` | Instructor owner | `draft → open`: validates lanes/TA, exact 100% rubric weights, valid tiers, Submission Deadline, window fits; generates Slots per Lane; freezes config |
| `POST` | `/sessions/{id}/start` | Instructor owner | `open → active` |
| `POST` | `/sessions/{id}/complete` | Instructor owner | `active → completed`; blocked (`409 session_completion_blocked`) while any booked Slot is waiting/checked_in/in_progress |
| `GET` | `/sessions/{id}/rubric-criteria` | Instructor owner | List criteria + `weight_total` |
| `POST` | `/sessions/{id}/rubric-criteria` | Instructor owner | Add criterion: `title`, `max_score`, `weight_percent`, optional `display_order` |
| `PATCH` | `/sessions/{id}/rubric-criteria/{criterion_id}` | Instructor owner | Update criterion (draft only) |
| `DELETE` | `/sessions/{id}/rubric-criteria/{criterion_id}` | Instructor owner | Delete criterion and renumber order (`204`) |
| `PUT` | `/sessions/{id}/rubric-criteria/reorder` | Instructor owner | Reorder all criteria via `{"criterion_ids": [...]}` |
| `GET` | `/sessions/{id}/lanes` | Instructor owner | List Lanes (scheduled Breaks embedded as `breaks`) |
| `POST` | `/sessions/{id}/lanes` | Instructor owner | Assign TA to a new Lane: `{"ta_id": ...}` (one Lane per TA) |
| `PATCH` | `/sessions/{id}/lanes/{lane_id}` | Instructor owner | Reassign Lane TA: `{"ta_id": ...}` |
| `DELETE` | `/sessions/{id}/lanes/{lane_id}` | Instructor owner | Remove Lane (`204`) |
| `POST` | `/sessions/{id}/lanes/{lane_id}/breaks` | Instructor owner | Add scheduled Break (max 2/Lane): after-slot `{after_slot_number, duration_mins}` or clock `{starts_at, ends_at}` |
| `PATCH` | `/sessions/{id}/lanes/{lane_id}/breaks/{break_id}` | Instructor owner | Update scheduled Break (draft only) |
| `DELETE` | `/sessions/{id}/lanes/{lane_id}/breaks/{break_id}` | Instructor owner | Delete scheduled Break (`204`) |

Important publish errors: `422 no_lanes`, `422 rubric_weights_not_100`,
`422 invalid_penalty_tiers`, `422 submission_deadline_required`,
`422 window_too_short`; draft-only edits return `409 session_not_draft`.

### Slots, booking and Auto-assign

| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/sessions/{id}/me/slot` | Student | Read own booked Slot (`SlotRead`) while the Evaluation Session is `open`, `active`, or `completed` (read-only). Unbooked students get `404 slot_not_booked`; draft Evaluation Sessions return `404 session_not_found`; peers/other bookings are never exposed |
| `POST` | `/sessions/{id}/slots/{slot_id}/book` | Student | Self-book free Slot while Evaluation Session is `open`; one Slot per student per Evaluation Session |
| `DELETE` | `/sessions/{id}/slots/{slot_id}/booking` | Student | Cancel own Slot booking and return Slot to `open` (`404 slot_not_booked` if not own; the route path is kept for contract stability) |
| `PUT` | `/sessions/{id}/slots/{slot_id}/assignment` | Instructor owner | Manual assign/reassign student to free Slot: `{"student_id": ...}` |
| `POST` | `/sessions/{id}/auto-assign` | Instructor owner or assigned TA | Randomly assign student list `{"entries": ["FA23-BCS-101", "student@…"]}` to free Slots; reports per-row `assigned` / `already_booked` / `unmatched` / `ineligible` / `invalid` / `overflow` + `summary` |

Slot booking races are resolved with row locking and the partial unique
`(session_id, student_id)` index: exactly one winner, others get
`409 slot_not_available` / `already_booked`. Booking, cancel, manual assignment
(and Auto-assign) lock the Evaluation Session row before the status check, and the
`open → active` start transition takes the same row lock, so Slot changes serialize
with activation; once `active`/`completed` they fail with `409 session_not_open`.
The `already_booked` Auto-assign outcome and summary token is kept as the
spec-mandated per-row report contract.

### Live queue, Check-in, live Breaks, no-show overrides

| Method | Path | Role | Description |
|---|---|---|---|
| `POST` | `/sessions/{id}/slots/{slot_id}/check-in` | Student | Check in own Slot once Evaluation Session is `active` (`waiting → checked_in`) |
| `GET` | `/sessions/{id}/me/live` | Student | Private live view: own `position`, `estimated_start`, `slot` state, `slot_in_progress`, `current_projected_end`, `on_break`/`break_ends_at`/`break_status`/`pending_break_ends_at`. Never exposes peers, scores, or notes |
| `GET` | `/sessions/{id}/lanes/{lane_id}/queue` | Assigned TA or Instructor owner | Staff Lane queue view with full Slot/student details, `in_progress_slot_id`, `current_projected_end`, `next_unresolved_slot_id`, Break state; triggers lazy no-show sweep + ETA recalculation |
| `POST` | `/sessions/{id}/slots/{slot_id}/start` | Assigned TA or Instructor owner | Start Slot (`checked_in → in_progress`): next unresolved Slot only, no Slot already in progress in Lane, not during a scheduled or live Break (`409 lane_on_break` with `break_ends_at`) |
| `POST` | `/sessions/{id}/slots/{slot_id}/complete` | Assigned TA or Instructor owner | Complete Slot (`in_progress → completed`), finalize Evaluation atomically, record actual timestamps, recalc ETAs. Optional body `{"criterion_scores": [{"criterion_id", "awarded_score"}], "feedback_notes": "..."}` merges over saved draft and must cover every criterion |
| `POST` | `/sessions/{id}/lanes/{lane_id}/live-breaks` | Assigned TA or Instructor owner | Post live Break: `{"duration_mins": 10, "note"?: "..."}`; starts after current Slot (or immediately if idle), blocks starts, pushes ETAs |
| `POST` | `/sessions/{id}/lanes/{lane_id}/live-breaks/{break_id}/end` | Assigned TA or Instructor owner | End live Break early and pull ETAs back |
| `POST` | `/sessions/{id}/lanes/{lane_id}/live-breaks/{break_id}/cancel` | Assigned TA or Instructor owner | Cancel a pending live Break |
| `GET` | `/sessions/{id}/lanes/{lane_id}/queue-events` | Assigned TA or Instructor owner | Append-only queue event log (paginated `limit`/`offset`) |
| `POST` | `/sessions/{id}/slots/{slot_id}/no-show` | Assigned TA or Instructor owner | Manual override: mark No-show with `{"reason": "..."}` from `waiting` or `checked_in` (`409 slot_not_markable_no_show` otherwise) |
| `POST` | `/sessions/{id}/slots/{slot_id}/requeue` | Assigned TA or Instructor owner | Manual override: re-queue with `{"reason": "..."}`; records a `requeue` Queue Event with actor, reason, and delta |
| `POST` | `/sessions/{id}/slots/{slot_id}/reinstate` | Assigned TA or Instructor owner | Manual override: reinstate terminal No-show to `waiting` with `{"reason": "..."}`; clears `check_in_time` so the student can Check in again cleanly |

No-show sweep is lazy: while the Evaluation Session is `active`, queue reads and
mutations — including posting, ending, or cancelling a live Break and manual
overrides — sweep waiting Slots past `booked_floor_start + grace_minutes` without
Check-in before the mutation is applied. The first miss is re-queued 3 positions back
once if it fits; the second is terminal `no_show`. Re-queue and reinstate fit checks
use the full projection, including pending/active live Breaks and scheduled Break
effects. All transitions are recorded as Queue Events (system actor has
`actor_id: null`). Live Break starts/ends/cancels are also Queue Events and are
visible in Lane and student live responses. Natural Break expiry is recorded once as
a system `live_break_end` event (`actor_id: null`) timestamped at the Break's planned
end.

Scheduled Breaks also block starts and push ETAs: a clock-window scheduled Break is
active during `starts_at`–`ends_at`, and an after-slot Break is active after the Kth
Slot ends (`scheduled_start + slot_duration_mins`) for `duration_mins`. While one is
active, `POST .../start` returns `409 lane_on_break` (with `break_ends_at`) and
waiting/checked-in ETAs are at least the Break end while the booked floor remains.
All live queue reads require an `active` Evaluation Session: draft, open, and
completed Evaluation Sessions return `409 session_not_active`, and completed
Evaluation Sessions are never mutated by queue reads. Manual re-queue records
`requeue` with the staff actor; manual No-show records `no_show_manual`; reinstate
records `reinstate`.

### Evaluations, scoring, corrections, audit

| Method | Path | Role | Description |
|---|---|---|---|
| `PUT` | `/sessions/{id}/slots/{slot_id}/evaluation` | Assigned TA or Instructor owner | Save/update draft criterion scores and `feedback_notes` while the Slot is `in_progress`; body `{"criterion_scores"?: [...], "feedback_notes"?: "..."}` |
| `GET` | `/sessions/{id}/slots/{slot_id}/evaluation` | Assigned TA or Instructor owner | Staff Evaluation detail (draft or finalized): scores, totals, penalty, feedback, `penalty_overridden` |
| `GET` | `/sessions/{id}/me/evaluation` | Student | Own finalized Evaluation breakdown only; draft scores and staff `feedback_notes` are never exposed |
| `POST` | `/sessions/{id}/slots/{slot_id}/evaluation/corrections` | Instructor owner | Correct finalized Evaluation while the Evaluation Session is `active`; body requires non-empty `reason` plus any of partial `criterion_scores`, `feedback_notes` (null clears), `penalty_percent` (0–100). TAs get `403`; non-`active` Evaluation Sessions (including `completed`) return `409 session_not_active` |
| `GET` | `/sessions/{id}/slots/{slot_id}/evaluation/audit-logs` | Assigned TA or Instructor owner | Chronological append-only Score Audit Log entries (paginated `limit`/`offset`) |

Weighted total = `round(sum((awarded_score / max_score) * weight_percent), 2)`
(`Decimal`, `ROUND_HALF_UP`). Late Penalty is selected from the Slot's
`submission_time` vs Evaluation Session Submission Deadline and applied with a
floor of 0. Each post-finalization changed field appends an immutable audit row.
Completed Evaluation Sessions are read-only: corrections/penalty overrides are
rejected with `409 session_not_active` without changing the Evaluation or audit
logs, while staff/student Evaluation reads and audit-log reads remain available.

### Submission Import (CSV)

| Method | Path | Role | Description |
|---|---|---|---|
| `POST` | `/sessions/{id}/submission-imports` | Instructor owner or assigned TA | Upload CSV while Evaluation Session is `open` or `active`. Accepts multipart `file` or a plain-text CSV body (JSON envelopes are rejected with `422 invalid_submission_import_payload`). Exact header `reg_no,submitted_at` required; naive timestamps interpreted in Evaluation Session timezone. Returns persisted import with per-row outcomes + `summary` (`total`, `applied`, `unknown_reg_no`, `not_booked`, `invalid`, `flagged_finalized`) |
| `GET` | `/sessions/{id}/submission-imports` | Instructor owner or assigned TA | List import history/reports (paginated `limit`/`offset`) |
| `GET` | `/sessions/{id}/submission-imports/{import_id}` | Instructor owner or assigned TA | Read one import report |

Re-uploading overwrites `submission_time` only for unfinalized Evaluations; rows
matching finalized Evaluations are `flagged_finalized` and never change scores.
Missing timestamps incur no Late Penalty. Draft/completed Evaluation Sessions
return `409 submission_import_not_allowed`.

### Analytics, TA Consistency View, grade export

| Method | Path | Role | Description |
|---|---|---|---|
| `GET` | `/sessions/{id}/analytics` | Instructor owner | Live/completed analytics while `active` or `completed`: Slot progress counts, planned vs actual durations, score distribution, per-TA averages, penalty summary, live Lane status with `current_slot` |
| `GET` | `/sessions/{id}/analytics/ta-consistency` | Instructor owner | Informational only (`informational_only: true`): per-TA average awarded percentage per criterion and overall average final score vs the TA-attributed mean; flags deviations strictly beyond 15 percentage points |
| `GET` | `/sessions/{id}/grades/export` | Instructor owner | Download CSV (`text/csv`, attachment `session-{id}-grades.csv`): one row per booked Slot with student/lane/TA/timing/status/score/penalty/finalized/submission columns |

Per-TA analytics and the TA Consistency View group finalized Evaluations by actual
`evaluator_id` matching the assigned TA user IDs, not merely by the Slot's Lane.
Instructor-finalized Evaluations are never attributed to a TA; they remain in the
overall score distribution, penalty summary, and grade export, but are excluded from
per-TA rows and the TA Consistency View mean. TAs with zero evaluations keep
null averages, null deviations, and `flagged: false`.

Analytics/export return `409 analytics_not_available` / `409 export_not_available`
while the Evaluation Session is `draft` or `open`, `403` for non-instructors, and
`404` for unowned Evaluation Sessions.

### Frontend flows

The React portals follow these API flows:

1. **Auth:** `POST /auth/register` or `/auth/login`, store the bearer token, call
   `GET /auth/me` to bootstrap the portal for the user's role.
2. **Instructor setup:** create a draft Evaluation Session → add Rubric Criteria,
   assign TAs (Lanes) with scheduled Breaks → publish (`open`) → share the Evaluation
   Session ID or let students browse `GET /sessions`. Start (`POST /sessions/{id}/start`)
   when the lab begins and complete once all booked Slots are terminal.
3. **Student Slot booking:** browse open Evaluation Sessions (`GET /sessions`,
   `GET /sessions/{id}`), book a free Slot (`POST .../slots/{slot_id}/book`), and on
   page refresh recover the booked Slot ID via `GET /sessions/{id}/me/slot` (works
   while `open`, `active`, or `completed`) so cancel/rebook still works before the
   Evaluation Session becomes `active`.
4. **Live queue:** students Check in, then poll `GET /me/live`; TAs poll
   `GET /lanes/{lane_id}/queue`, start the next checked-in Slot, post/end live
   Breaks, complete Slots with rubric scores, and use override endpoints with a
   reason when real-world exceptions happen.
5. **Marks and audit:** TAs save drafts during the Slot; completion finalizes.
   Instructors upload Submission Import CSVs before or during the Evaluation
   Session, correct finalized scores/penalties with a reason only while `active`,
   and review `audit-logs` and `queue-events`.
6. **Reporting:** once `active`/`completed`, instructors call `/analytics`,
   `/analytics/ta-consistency`, and `/grades/export`.

See Swagger (`/docs`) and `/openapi.json` for exact field schemas. The
[ER diagram](docs/er-diagram.md) shows persistence relationships and constraints.
