# VivaFlow Backend

FastAPI + PostgreSQL backend for VivaFlow: authentication and RBAC foundation for live lab
evaluation sessions, parallel TA lanes, queue recalculation, rubric scoring, and analytics.

## Local setup

Requirements: Python 3.11+ (3.13 recommended), [`uv`](https://docs.astral.sh/uv/), and a running
PostgreSQL server.

```bash
cp .env.example .env          # adjust DATABASE_URL / JWT_SECRET for your local machine
uv sync                        # creates .venv and installs app + dev dependencies
createdb vivaflow              # or create the database through your PostgreSQL client
uv run alembic upgrade head    # applies all schema migrations
uv run python -m app.cli seed-accounts
uv run uvicorn app.main:app --reload
```

Once running:

- API base URL: `http://127.0.0.1:8000/api/v1`
- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

### Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow` | SQLAlchemy/psycopg PostgreSQL URL |
| `JWT_SECRET` | dev-only placeholder | HMAC signing secret; set a long random value outside local dev |
| `JWT_ALGORITHM` | `HS256` | JWT signing algorithm |
| `JWT_EXPIRY_HOURS` | `8` | Access token lifetime in hours |
| `BCRYPT_ROUNDS` | `12` | bcrypt cost factor |
| `TEST_DATABASE_URL` | `postgresql+psycopg://vivaflow:vivaflow@localhost:5432/vivaflow_t2` | Dedicated database used by the pytest suite |

## Database migrations

Alembic reads `DATABASE_URL` (falling back to the settings default):

```bash
uv run alembic upgrade head
uv run alembic revision --autogenerate -m "describe change"
```

The initial migration (`alembic/versions/0001_initial_schema.py`) creates the `users` table.

## Account provisioning and seed CLI

Public registration only creates `student` accounts. Staff accounts are provisioned through the
idempotent account service / CLI, which is safe to re-run:

```bash
# Default local instructor, TA, and student (dev-only credentials)
uv run python -m app.cli seed-accounts

# Provision a specific account
uv run python -m app.cli provision \
  --role instructor \
  --full-name "Dr Sara Ahmed" \
  --registration-number STAFF-INS-001 \
  --email sara.ahmed@vivaflow.dev \
  --password instructor123
```

Default seed accounts (development only):

| Role | Email | Password |
|---|---|---|
| instructor | `instructor@vivaflow.dev` | `instructor123` |
| ta | `ta@vivaflow.dev` | `ta123456` |
| student | `student@vivaflow.dev` | `student123` |

The same `provision_account` / `seed_accounts` functions in `app/services/accounts.py` are used by
the CLI and by tests.

## API overview (v1)

All endpoints live under `/api/v1`. Timestamps are timezone-aware UTC and returned as ISO 8601.
Authenticated routes expect `Authorization: Bearer <access_token>`.

| Method | Path | Auth | Description |
|---|---|---|---|
| `GET` | `/api/v1/health` | Public | Liveness check (`{"status": "ok"}`) |
| `POST` | `/api/v1/auth/register` | Public | Register a `student` (`full_name`, `registration_number`, `email`, `password`) |
| `POST` | `/api/v1/auth/login` | Public | Log in with `email` + `password`; returns JWT + user |
| `GET` | `/api/v1/auth/me` | Bearer | Return the authenticated user's profile |

Registration normalizes email to lowercase and registration number to uppercase, and rejects
duplicate normalized email/registration number with `409`. A non-student `role` in registration is
rejected with `403` (`role_not_allowed`).

Login returns:

```json
{
  "access_token": "<jwt>",
  "token_type": "bearer",
  "expires_in": 28800,
  "user": {
    "id": 1,
    "full_name": "Ayesha Khan",
    "registration_number": "FA23-BCS-001",
    "email": "ayesha.khan@example.com",
    "role": "student",
    "created_at": "2026-01-15T09:00:00Z"
  }
}
```

### Error envelope

All error responses use one stable envelope:

```json
{
  "error": {
    "code": "invalid_credentials",
    "message": "Invalid email or password.",
    "details": null
  }
}
```

- Validation errors return `422` with `code: "validation_error"` and Pydantic error entries in
  `details`.
- Missing bearer credentials: `401` `not_authenticated`.
- Invalid token: `401` `invalid_token`; expired token: `401` `token_expired`.
- Wrong role / ownership: `403` `forbidden`.
- Duplicate accounts: `409` `email_already_registered` or `registration_number_already_registered`.

### Auth/RBAC foundation for future tickets

- `app/api/deps.py` exposes `DbSession`, `Now`, `CurrentUser`, `get_current_user`, and
  `require_roles(*roles)` for role-gated routes.
- Time-dependent logic receives `Depends(get_now)`; tests override `get_now` with a deterministic
  clock.
- `app/api/v1/router.py` is the single `/api/v1` router; add new route modules there.
- Models live in `app/models`, Pydantic schemas in `app/schemas`, domain services in `app/services`.

## Tests

```bash
uv run pytest
```

The suite drives the real FastAPI app through `TestClient` against a real PostgreSQL database:

1. Drops and recreates the `public` schema in `TEST_DATABASE_URL`.
2. Runs Alembic migrations to `head`.
3. Truncates tables between tests.
4. Overrides the `get_now` dependency with a controllable fake clock (no sleeps).

**Warning:** the test harness wipes the database named in `TEST_DATABASE_URL`; never point it at a
database you care about.
