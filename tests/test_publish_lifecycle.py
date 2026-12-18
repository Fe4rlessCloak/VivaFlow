import pytest

from app.db.session import SessionLocal
from app.models.session import EvaluationSession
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
        registration_number="STAFF-INS-T4",
        email="sara.t4@vivaflow.dev",
        password="instructor-pass",
    )
    token = login_token(client, "sara.t4@vivaflow.dev", "instructor-pass")
    return auth_headers(token)


def _login_second_instructor(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-T4-B",
        email="imran.t4@vivaflow.dev",
        password="other-instructor-pass",
    )
    token = login_token(client, "imran.t4@vivaflow.dev", "other-instructor-pass")
    return auth_headers(token)


def _provision_ta(clock, suffix: str) -> int:
    return provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-T4-{suffix.upper()}",
        email=f"ta.{suffix}.t4@vivaflow.dev",
        password="ta-password-123",
    )


def _ta_headers(client, suffix: str) -> dict[str, str]:
    token = login_token(
        client, f"ta.{suffix}.t4@vivaflow.dev", "ta-password-123"
    )
    return auth_headers(token)


def _create_session(client, headers, **overrides) -> dict:
    payload = session_payload()
    payload["submission_deadline"] = "2026-01-19T23:59:00Z"
    payload.update(overrides)
    response = client.post(
        "/api/v1/sessions", headers=headers, json=payload
    )
    assert response.status_code == 201, response.text
    return response.json()


def _add_criterion(client, headers, session_id, **overrides) -> dict:
    body = {"title": "Viva", "max_score": 10, "weight_percent": 100}
    body.update(overrides)
    response = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=headers,
        json=body,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_lane(client, headers, session_id, ta_id: int) -> dict:
    response = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=headers,
        json={"ta_id": ta_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_break(
    client, headers, session_id, lane_id: int, payload: dict
) -> dict:
    response = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_publishable_draft(
    client,
    clock,
    headers,
    *,
    ta_suffix: str = "one",
    criteria: list[dict] | None = None,
    session_overrides: dict | None = None,
) -> tuple[dict, dict, int]:
    session = _create_session(
        client, headers, **(session_overrides or {})
    )
    for criterion in criteria if criteria is not None else [{}]:
        _add_criterion(client, headers, session["id"], **criterion)
    ta_id = _provision_ta(clock, ta_suffix)
    lane = _create_lane(client, headers, session["id"], ta_id)
    return session, lane, ta_id


def test_publish_requires_at_least_one_lane(
    client, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    _add_criterion(client, instructor_headers, session["id"])

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )

    error = assert_error_envelope(response, 422, "no_lanes")
    assert error["message"] == (
        "At least one TA/Lane is required to publish an Evaluation Session."
    )
    detail = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert detail.json()["status"] == "draft"


def test_publish_requires_rubric_weights_to_total_exactly_100(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        criteria=[{"title": "Code", "weight_percent": 60}],
    )

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )

    error = assert_error_envelope(response, 422, "rubric_weights_not_100")
    assert error["message"] == (
        "Rubric Criterion weights must total exactly 100%."
    )
    detail = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert detail.json()["status"] == "draft"


def test_publish_requires_submission_deadline(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        session_overrides={"submission_deadline": None},
    )

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )

    error = assert_error_envelope(
        response, 422, "submission_deadline_required"
    )
    assert error["message"] == (
        "Submission Deadline is required to publish an Evaluation Session."
    )
    detail = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert detail.json()["status"] == "draft"


def test_publish_rejects_invalid_penalty_tiers(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    with SessionLocal() as db:
        row = db.get(EvaluationSession, session["id"])
        assert row is not None
        row.penalty_tiers = [
            {"min_late_minutes": 60, "penalty_percent": 10},
            {"min_late_minutes": 30, "penalty_percent": 20},
        ]
        db.commit()

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )

    error = assert_error_envelope(response, 422, "invalid_penalty_tiers")
    assert error["message"] == "Late Penalty tiers are invalid."


def test_publish_generates_deterministic_slots_for_each_lane_with_exact_fit(
    client, clock, instructor_headers
) -> None:
    session = _create_session(
        client,
        instructor_headers,
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T10:00:00Z",
        slot_duration_mins=15,
    )
    _add_criterion(client, instructor_headers, session["id"])
    lane_one = _create_lane(
        client,
        instructor_headers,
        session["id"],
        _provision_ta(clock, "fit1"),
    )
    lane_two = _create_lane(
        client,
        instructor_headers,
        session["id"],
        _provision_ta(clock, "fit2"),
    )

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "open"
    slots = body["slots"]
    assert len(slots) == 8
    for lane in (lane_one, lane_two):
        lane_slots = sorted(
            (slot for slot in slots if slot["lane_id"] == lane["id"]),
            key=lambda slot: slot["slot_number"],
        )
        assert [
            (
                slot["session_id"],
                slot["slot_number"],
                slot["queue_position"],
                slot["scheduled_start"],
                slot["estimated_start"],
                slot["status"],
                slot["student_id"],
                slot["requeue_count"],
            )
            for slot in lane_slots
        ] == [
            (session["id"], 1, 1, "2026-01-20T09:00:00Z", "2026-01-20T09:00:00Z", "open", None, 0),
            (session["id"], 2, 2, "2026-01-20T09:15:00Z", "2026-01-20T09:15:00Z", "open", None, 0),
            (session["id"], 3, 3, "2026-01-20T09:30:00Z", "2026-01-20T09:30:00Z", "open", None, 0),
            (session["id"], 4, 4, "2026-01-20T09:45:00Z", "2026-01-20T09:45:00Z", "open", None, 0),
        ]
    assert len({slot["id"] for slot in slots}) == 8
    read = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert read.status_code == 200
    assert read.json()["slots"] == slots


def _publish_slot_starts(client, headers, session_id) -> list[list[str]]:
    response = client.post(
        f"/api/v1/sessions/{session_id}/publish", headers=headers
    )
    assert response.status_code == 200, response.text
    slots = response.json()["slots"]
    lane_ids = sorted({slot["lane_id"] for slot in slots})
    result = []
    for lane_id in lane_ids:
        lane_slots = sorted(
            (slot for slot in slots if slot["lane_id"] == lane_id),
            key=lambda slot: slot["slot_number"],
        )
        result.append(
            [
                slot["scheduled_start"]
                for slot in lane_slots
            ]
        )
        assert [slot["slot_number"] for slot in lane_slots] == list(
            range(1, len(lane_slots) + 1)
        )
    return result


def test_publish_ignores_leftover_time_that_cannot_fit_a_slot(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T09:50:00Z",
            "slot_duration_mins": 15,
        },
    )

    lanes = _publish_slot_starts(
        client, instructor_headers, session["id"]
    )

    assert lanes == [
        [
            "2026-01-20T09:00:00Z",
            "2026-01-20T09:15:00Z",
            "2026-01-20T09:30:00Z",
        ]
    ]


def test_publish_inserts_after_slot_break_gap_only_in_that_lane(
    client, clock, instructor_headers
) -> None:
    session, lane_one, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        ta_suffix="gap1",
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T10:15:00Z",
            "slot_duration_mins": 15,
        },
    )
    lane_two = _create_lane(
        client,
        instructor_headers,
        session["id"],
        _provision_ta(clock, "gap2"),
    )
    _create_break(
        client,
        instructor_headers,
        session["id"],
        lane_one["id"],
        {"after_slot_number": 2, "duration_mins": 10},
    )

    lanes = _publish_slot_starts(
        client, instructor_headers, session["id"]
    )

    assert len(lanes) == 2
    one_index = 0 if lane_one["id"] < lane_two["id"] else 1
    assert lanes[one_index] == [
        "2026-01-20T09:00:00Z",
        "2026-01-20T09:15:00Z",
        "2026-01-20T09:40:00Z",
        "2026-01-20T09:55:00Z",
    ]
    assert lanes[1 - one_index] == [
        "2026-01-20T09:00:00Z",
        "2026-01-20T09:15:00Z",
        "2026-01-20T09:30:00Z",
        "2026-01-20T09:45:00Z",
        "2026-01-20T10:00:00Z",
    ]


def test_publish_skips_clock_window_break_at_slot_boundary(
    client, clock, instructor_headers
) -> None:
    session, lane, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T10:00:00Z",
            "slot_duration_mins": 15,
        },
    )
    _create_break(
        client,
        instructor_headers,
        session["id"],
        lane["id"],
        {
            "starts_at": "2026-01-20T09:30:00Z",
            "ends_at": "2026-01-20T09:45:00Z",
        },
    )

    lanes = _publish_slot_starts(
        client, instructor_headers, session["id"]
    )

    assert lanes == [
        [
            "2026-01-20T09:00:00Z",
            "2026-01-20T09:15:00Z",
            "2026-01-20T09:45:00Z",
        ]
    ]


def test_publish_skips_slot_overlapping_clock_window_break(
    client, clock, instructor_headers
) -> None:
    session, lane, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T10:15:00Z",
            "slot_duration_mins": 15,
        },
    )
    _create_break(
        client,
        instructor_headers,
        session["id"],
        lane["id"],
        {
            "starts_at": "2026-01-20T09:20:00Z",
            "ends_at": "2026-01-20T09:40:00Z",
        },
    )

    lanes = _publish_slot_starts(
        client, instructor_headers, session["id"]
    )

    assert lanes == [
        [
            "2026-01-20T09:00:00Z",
            "2026-01-20T09:40:00Z",
            "2026-01-20T09:55:00Z",
        ]
    ]


def test_publish_rejects_window_that_cannot_fit_one_slot_per_lane(
    client, clock, instructor_headers
) -> None:
    too_short, _, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        ta_suffix="short1",
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T09:10:00Z",
            "slot_duration_mins": 15,
        },
    )
    response = client.post(
        f"/api/v1/sessions/{too_short['id']}/publish",
        headers=instructor_headers,
    )
    error = assert_error_envelope(response, 422, "window_too_short")
    assert error["message"] == (
        "The session window cannot fit at least one Slot for every Lane."
    )
    detail = client.get(
        f"/api/v1/sessions/{too_short['id']}", headers=instructor_headers
    )
    assert detail.json()["status"] == "draft"

    covered, lane, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        ta_suffix="short2",
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T10:00:00Z",
            "slot_duration_mins": 15,
        },
    )
    _create_break(
        client,
        instructor_headers,
        covered["id"],
        lane["id"],
        {
            "starts_at": "2026-01-20T09:00:00Z",
            "ends_at": "2026-01-20T10:00:00Z",
        },
    )
    second = client.post(
        f"/api/v1/sessions/{covered['id']}/publish",
        headers=instructor_headers,
    )
    assert_error_envelope(second, 422, "window_too_short")
