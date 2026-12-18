# Entity-Relationship Diagram

The diagram below matches the implemented SQLAlchemy 2.0 models in
`app/models/` and the Alembic migrations `0001`–`0010` in `alembic/versions/`.
Column names are the actual database column names (for example,
`evaluation_sessions.penalty_rule_json` is exposed on the model property
`penalty_tiers`). Timestamps are stored timezone-aware in UTC.

```mermaid
erDiagram
    USERS ||--o{ EVALUATION_SESSIONS : "instructor_id (RESTRICT)"
    USERS ||--o{ LANES : "ta_id (RESTRICT)"
    USERS |o--o{ SLOTS : "student_id (RESTRICT)"
    USERS ||--o{ EVALUATIONS : "evaluator_id (RESTRICT)"
    USERS |o--o{ LANE_BREAKS : "actor_id live break (RESTRICT)"
    USERS |o--o{ QUEUE_EVENTS : "actor_id (RESTRICT)"
    USERS ||--o{ SUBMISSION_IMPORTS : "uploaded_by_id (RESTRICT)"
    USERS |o--o{ SUBMISSION_IMPORT_ROWS : "student_id (SET NULL)"
    USERS ||--o{ SCORE_AUDIT_LOGS : "changed_by_id (RESTRICT)"

    EVALUATION_SESSIONS ||--o{ RUBRIC_CRITERIA : "session_id"
    EVALUATION_SESSIONS ||--o{ LANES : "session_id"
    EVALUATION_SESSIONS ||--o{ SLOTS : "session_id"
    EVALUATION_SESSIONS ||--o{ QUEUE_EVENTS : "session_id"
    EVALUATION_SESSIONS ||--o{ SUBMISSION_IMPORTS : "session_id"

    LANES ||--o{ LANE_BREAKS : "lane_id"
    LANES ||--o{ SLOTS : "lane_id"
    LANES ||--o{ QUEUE_EVENTS : "lane_id"
    LANES |o--o{ SUBMISSION_IMPORT_ROWS : "lane_id (SET NULL)"

    SLOTS ||--o| EVALUATIONS : "slot_id UNIQUE (1:1)"
    SLOTS |o--o{ QUEUE_EVENTS : "slot_id (SET NULL)"
    SLOTS |o--o{ SUBMISSION_IMPORT_ROWS : "slot_id (SET NULL)"

    EVALUATIONS ||--o{ CRITERION_SCORES : "evaluation_id"
    RUBRIC_CRITERIA ||--o{ CRITERION_SCORES : "criterion_id"
    EVALUATIONS ||--o{ SCORE_AUDIT_LOGS : "evaluation_id"
    RUBRIC_CRITERIA |o--o{ SCORE_AUDIT_LOGS : "criterion_id (SET NULL)"

    SUBMISSION_IMPORTS ||--o{ SUBMISSION_IMPORT_ROWS : "submission_import_id"

    USERS {
        int id PK
        string full_name
        string registration_number UK
        string email UK
        string password_hash
        string role "student | ta | instructor"
        datetime created_at
        datetime updated_at
    }

    EVALUATION_SESSIONS {
        int id PK
        int instructor_id FK
        string title
        string course_code
        datetime start_time
        datetime end_time
        int slot_duration_mins
        int grace_minutes "default 5"
        int requeue_window "default 3"
        datetime submission_deadline "nullable"
        jsonb penalty_rule_json "default []"
        string status "draft | open | active | completed"
        string timezone "default Asia/Karachi"
        datetime created_at
        datetime updated_at
    }

    RUBRIC_CRITERIA {
        int id PK
        int session_id FK
        string title
        numeric max_score
        numeric weight_percent
        int display_order
        datetime created_at
        datetime updated_at
    }

    LANES {
        int id PK
        int session_id FK
        int ta_id FK
        int lane_order
        datetime created_at
        datetime updated_at
    }

    LANE_BREAKS {
        int id PK
        int lane_id FK
        string break_type "scheduled | live"
        int after_slot_number "nullable"
        int duration_mins "nullable"
        datetime starts_at "nullable"
        datetime ends_at "nullable"
        string status "nullable; live: pending | active | ended | cancelled"
        int actor_id FK "nullable; live only"
        string note "nullable; live only"
        datetime created_at
        datetime updated_at
    }

    SLOTS {
        int id PK
        int session_id FK
        int lane_id FK
        int student_id FK "nullable"
        int slot_number
        int queue_position
        datetime scheduled_start
        datetime booked_floor_start
        datetime estimated_start "nullable"
        datetime check_in_time "nullable"
        datetime submission_time "nullable"
        datetime actual_start "nullable"
        datetime actual_end "nullable"
        string status "open | waiting | checked_in | in_progress | completed | no_show"
        int requeue_count "default 0"
        datetime created_at
        datetime updated_at
    }

    QUEUE_EVENTS {
        int id PK
        int session_id FK
        int lane_id FK
        int slot_id FK "nullable; SET NULL"
        string event_type
        int actor_id FK "nullable = system actor"
        int delta_minutes "nullable"
        string reason "nullable"
        datetime created_at
    }

    EVALUATIONS {
        int id PK
        int slot_id FK "UNIQUE"
        int evaluator_id FK
        numeric raw_weighted_score "nullable until finalized"
        numeric penalty_percent "default 0"
        boolean penalty_applied "default false"
        boolean penalty_overridden "default false"
        numeric final_score "nullable until finalized"
        text feedback_notes "nullable; staff only"
        datetime finalized_at "nullable; draft vs finalized"
        datetime created_at
        datetime updated_at
    }

    CRITERION_SCORES {
        int id PK
        int evaluation_id FK
        int criterion_id FK
        numeric awarded_score
        datetime created_at
        datetime updated_at
    }

    SUBMISSION_IMPORTS {
        int id PK
        int session_id FK
        int uploaded_by_id FK
        string original_filename "nullable"
        datetime created_at
        datetime updated_at
    }

    SUBMISSION_IMPORT_ROWS {
        int id PK
        int submission_import_id FK
        int row_number
        string reg_no "default empty string"
        text submitted_at_raw "nullable"
        datetime parsed_submitted_at "nullable"
        string outcome "applied | unknown_reg_no | not_booked | invalid | flagged_finalized"
        text message
        int student_id FK "nullable; SET NULL"
        int slot_id FK "nullable; SET NULL"
        int lane_id FK "nullable; SET NULL"
    }

    SCORE_AUDIT_LOGS {
        int id PK
        int evaluation_id FK
        int changed_by_id FK
        string field "criterion_score | feedback_notes | penalty_percent | raw_weighted_score | final_score"
        int criterion_id FK "nullable; SET NULL"
        jsonb previous_value "nullable"
        jsonb new_value "nullable"
        text reason
        datetime changed_at
    }
```

## Relationship notes

- **Users** are the only account table. `evaluation_sessions.instructor_id`
  owns an Evaluation Session; `lanes.ta_id` assigns one TA per Lane;
  `slots.student_id` is nullable until booked; `evaluations.evaluator_id`
  is the TA or instructor who finalized the Evaluation.
- **Evaluation Session → Lane** is one-to-many, constrained unique on
  `(session_id, ta_id)` and `(session_id, lane_order)`. All Evaluation Sessions
  have at least one Lane once published; a single-TA Evaluation Session is one
  Lane.
- **Lane → Lane Break** is one-to-many. Scheduled Breaks (`break_type =
  'scheduled'`) use either `(after_slot_number, duration_mins)` or
  `(starts_at, ends_at)`, with at most two scheduled Breaks per Lane enforced
  by the API. Live Breaks (`break_type = 'live'`) carry `status`, `actor_id`
  and `note`; a partial unique index (`uq_lane_breaks_one_open_live`) allows
  at most one `pending`/`active` live Break per Lane.
- **Slot** belongs to exactly one Lane and one Evaluation Session. Slot status
  transitions are enforced by the API and check constraint. Unique
  constraints: `(lane_id, slot_number)` and a partial unique index
  `uq_slots_session_student` on `(session_id, student_id) WHERE student_id IS
  NOT NULL` (one non-cancelled Slot per student per Evaluation Session).
  `booked_floor_start` is the Hybrid engine's booked floor; after a Re-queue
  it resets to the new grid position's time. `scheduled_start` stays on the
  Lane's fixed booked grid.
- **Slot → Evaluation** is optional one-to-one (`uq_evaluations_slot_id`).
  Draft scoring creates or updates the Evaluation while `finalized_at IS
  NULL`; completing the Slot finalizes it in the same transaction.
- **Evaluation → Criterion Score** is one-to-many, unique on
  `(evaluation_id, criterion_id)`. **Rubric Criterion → Criterion Score** is
  one-to-many. **Rubric Criteria** belong to an Evaluation Session; API
  validation requires weights to total exactly 100% at publish.
- **Queue Events** reference an Evaluation Session, Lane, optional Slot and
  optional User actor (`NULL` = system actor for the lazy no-show sweep and
  natural live-Break expiry). They are
  append-only: there is no `updated_at` and no update/delete API.
- **Score Audit Logs** reference an Evaluation, the acting User, an optional
  Rubric Criterion (for `criterion_score` entries), and store previous/new
  values as JSONB. They are append-only: no `updated_at`, no mutation API.
  `changed_at` comes from the injectable clock.
- **Submission Imports** record a staff CSV upload by an Evaluation Session user;
  **Submission Import Rows** persist the per-row outcome report and optional
  matched student/Slot/Lane IDs. Rows are immutable report entries (no
  timestamp mixin) and cascade with their import.
- **Timestamps** exist on every table except `queue_events`,
  `score_audit_logs` (which have their own event timestamps `created_at` /
  `changed_at`) and `submission_import_rows`.
- **Migrations**: `0001` users; `0002` sessions/rubric/lanes/breaks; `0003`
  break `duration_mins`; `0004` slots; `0005` queue events; `0006`
  `slots.booked_floor_start`; `0007` evaluations/criterion scores; `0008`
  live-break columns; `0009` submission imports/rows; `0010`
  `evaluations.penalty_overridden` and score audit logs.

See also: [design justification](design-justification.md),
[viva notes](viva-notes.md), and the [README](../README.md).
