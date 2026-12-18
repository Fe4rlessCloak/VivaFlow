from datetime import timezone

import pytest

from app.models.user import Role
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    session_payload,
)


@pytest.fixture
def instructor_headers(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-T3",
        email="sara.t3@vivaflow.dev",
        password="instructor-pass",
    )
    token = login_token(client, "sara.t3@vivaflow.dev", "instructor-pass")
    return auth_headers(token)


def test_instructor_creates_draft_session_with_defaults(
    client, clock, instructor_headers
) -> None:
    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(
            submission_deadline="2026-01-19T23:59:00Z",
            penalty_tiers=[
                {"min_late_minutes": 1, "penalty_percent": 10},
                {"min_late_minutes": 1440, "penalty_percent": 20},
            ],
        ),
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert body["id"] == 1
    assert body["instructor_id"] == 1
    assert body["title"] == "Lab 1 Viva"
    assert body["course_code"] == "CSC336"
    assert body["start_time"] == "2026-01-20T09:00:00Z"
    assert body["end_time"] == "2026-01-20T12:00:00Z"
    assert body["slot_duration_mins"] == 15
    assert body["grace_minutes"] == 5
    assert body["requeue_window"] == 3
    assert body["submission_deadline"] == "2026-01-19T23:59:00Z"
    assert body["penalty_tiers"] == [
        {"min_late_minutes": 1, "penalty_percent": 10.0},
        {"min_late_minutes": 1440, "penalty_percent": 20.0},
    ]
    assert body["timezone"] == "Asia/Karachi"
    assert body["status"] == "draft"
    assert body["rubric_criteria"] == []
    assert body["rubric_weight_total"] == 0.0
    assert body["lanes"] == []


def test_session_endpoints_require_instructor_role(client, clock) -> None:
    provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name="Bilal Tariq",
        registration_number="STAFF-TA-T3",
        email="bilal.t3@vivaflow.dev",
        password="ta-password-123",
    )
    ta_headers = auth_headers(
        login_token(client, "bilal.t3@vivaflow.dev", "ta-password-123")
    )

    unauth = client.get("/api/v1/sessions")
    assert_error_envelope(unauth, 401, "not_authenticated")

    forbidden = client.get("/api/v1/sessions", headers=ta_headers)
    assert_error_envelope(forbidden, 403, "forbidden")

    forbidden_create = client.post(
        "/api/v1/sessions", headers=ta_headers, json=session_payload()
    )
    assert_error_envelope(forbidden_create, 403, "forbidden")
