import pytest
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.session import EvaluationSession, Slot
from app.models.user import Role
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    register_student,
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


def _register_and_login_student(
    client, suffix: str = "one"
) -> tuple[dict, dict[str, str]]:
    email = f"student.{suffix}.t4@vivaflow.dev"
    user = register_student(
        client,
        full_name=f"Student {suffix}",
        registration_number=f"FA23-BCS-T4-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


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
        "The Evaluation Session window cannot fit at least one Slot for every "
        "Lane."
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


def test_published_session_configuration_is_frozen(
    client, clock, instructor_headers
) -> None:
    session, lane, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    session_id = session["id"]
    draft_detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    ).json()
    criterion_id = draft_detail["rubric_criteria"][0]["id"]
    lane_break = _create_break(
        client,
        instructor_headers,
        session_id,
        lane["id"],
        {"after_slot_number": 1, "duration_mins": 5},
    )
    other_ta = _provision_ta(clock, "frozen-other")

    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200, published.text
    frozen_detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    ).json()
    assert frozen_detail["status"] == "open"
    assert len(frozen_detail["slots"]) > 0

    mutations = [
        (
            "patch",
            f"/api/v1/sessions/{session_id}",
            {
                "title": "Changed",
                "course_code": "CSC999",
                "start_time": "2026-01-21T09:00:00Z",
                "end_time": "2026-01-21T12:00:00Z",
                "slot_duration_mins": 30,
                "grace_minutes": 10,
                "requeue_window": 1,
                "submission_deadline": "2026-01-21T23:59:00Z",
                "penalty_tiers": [{"min_late_minutes": 1, "penalty_percent": 5}],
                "timezone": "UTC",
            },
        ),
        ("delete", f"/api/v1/sessions/{session_id}", None),
        (
            "post",
            f"/api/v1/sessions/{session_id}/rubric-criteria",
            {"title": "New", "max_score": 10, "weight_percent": 10},
        ),
        (
            "patch",
            f"/api/v1/sessions/{session_id}/rubric-criteria/{criterion_id}",
            {"title": "Changed"},
        ),
        (
            "put",
            f"/api/v1/sessions/{session_id}/rubric-criteria/reorder",
            {"criterion_ids": [criterion_id]},
        ),
        (
            "delete",
            f"/api/v1/sessions/{session_id}/rubric-criteria/{criterion_id}",
            None,
        ),
        (
            "post",
            f"/api/v1/sessions/{session_id}/lanes",
            {"ta_id": other_ta},
        ),
        (
            "patch",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}",
            {"ta_id": other_ta},
        ),
        (
            "delete",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}",
            None,
        ),
        (
            "post",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
            {"after_slot_number": 2, "duration_mins": 5},
        ),
        (
            "patch",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks/{lane_break['id']}",
            {"after_slot_number": 2, "duration_mins": 5},
        ),
        (
            "delete",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks/{lane_break['id']}",
            None,
        ),
    ]
    for method, path, payload in mutations:
        kwargs = {"headers": instructor_headers}
        if payload is not None:
            kwargs["json"] = payload
        response = getattr(client, method)(path, **kwargs)
        assert_error_envelope(response, 409, "session_not_draft")

    still_frozen = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    )
    assert still_frozen.status_code == 200
    assert still_frozen.json() == frozen_detail


def test_publish_is_owner_instructor_only_and_cannot_repeat(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    session_id = session["id"]
    _, student_headers = _register_and_login_student(client, "publish")
    ta_headers = _ta_headers(client, "one")
    other_instructor = _login_second_instructor(client, clock)

    unauth = client.post(f"/api/v1/sessions/{session_id}/publish")
    assert_error_envelope(unauth, 401, "not_authenticated")
    student = client.post(
        f"/api/v1/sessions/{session_id}/publish", headers=student_headers
    )
    assert_error_envelope(student, 403, "forbidden")
    ta = client.post(
        f"/api/v1/sessions/{session_id}/publish", headers=ta_headers
    )
    assert_error_envelope(ta, 403, "forbidden")
    other = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=other_instructor,
    )
    assert_error_envelope(other, 404, "session_not_found")

    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200, published.text
    slot_count = len(published.json()["slots"])

    repeat = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert_error_envelope(repeat, 409, "invalid_session_transition")
    detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    ).json()
    assert detail["status"] == "open"
    assert len(detail["slots"]) == slot_count


def test_owner_transitions_session_through_manual_lifecycle(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    session_id = session["id"]

    start_draft = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert_error_envelope(start_draft, 409, "invalid_session_transition")

    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200

    complete_open = client.post(
        f"/api/v1/sessions/{session_id}/complete",
        headers=instructor_headers,
    )
    assert_error_envelope(complete_open, 409, "invalid_session_transition")

    started = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "active"

    start_active = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert_error_envelope(start_active, 409, "invalid_session_transition")

    publish_active = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert_error_envelope(publish_active, 409, "invalid_session_transition")

    completed = client.post(
        f"/api/v1/sessions/{session_id}/complete",
        headers=instructor_headers,
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert all(
        slot["status"] == "open" for slot in completed.json()["slots"]
    )

    complete_again = client.post(
        f"/api/v1/sessions/{session_id}/complete",
        headers=instructor_headers,
    )
    assert_error_envelope(complete_again, 409, "invalid_session_transition")
    start_completed = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert_error_envelope(start_completed, 409, "invalid_session_transition")

    read = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    )
    assert read.status_code == 200
    assert read.json()["status"] == "completed"


def test_lifecycle_transitions_are_owner_instructor_only(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    session_id = session["id"]
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200
    started = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200

    _, student_headers = _register_and_login_student(client, "life")
    ta_headers = _ta_headers(client, "one")
    other_instructor = _login_second_instructor(client, clock)
    for action in ("start", "complete"):
        unauth = client.post(f"/api/v1/sessions/{session_id}/{action}")
        assert_error_envelope(unauth, 401, "not_authenticated")
        student = client.post(
            f"/api/v1/sessions/{session_id}/{action}",
            headers=student_headers,
        )
        assert_error_envelope(student, 403, "forbidden")
        ta = client.post(
            f"/api/v1/sessions/{session_id}/{action}", headers=ta_headers
        )
        assert_error_envelope(ta, 403, "forbidden")
        other = client.post(
            f"/api/v1/sessions/{session_id}/{action}",
            headers=other_instructor,
        )
        assert_error_envelope(other, 404, "session_not_found")

    still_active = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    )
    assert still_active.json()["status"] == "active"


@pytest.mark.parametrize("blocking_status", ["waiting", "checked_in", "in_progress"])
def test_complete_rejected_while_booked_slot_is_not_terminal(
    client, clock, instructor_headers, blocking_status
) -> None:
    session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers
    )
    session_id = session["id"]
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200
    started = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200
    student, _ = _register_and_login_student(client, f"block-{blocking_status}")
    with SessionLocal() as db:
        slot = db.scalar(
            select(Slot)
            .where(Slot.session_id == session_id)
            .order_by(Slot.lane_id, Slot.slot_number)
        )
        assert slot is not None
        slot.student_id = student["id"]
        slot.status = blocking_status
        db.commit()

    response = client.post(
        f"/api/v1/sessions/{session_id}/complete",
        headers=instructor_headers,
    )

    error = assert_error_envelope(
        response, 409, "session_completion_blocked"
    )
    assert error["message"] == (
        "Evaluation Session cannot be completed while booked Slots are not "
        "terminal or a Slot is in progress."
    )
    read = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    )
    assert read.json()["status"] == "active"


def test_complete_allows_terminal_booked_and_unbooked_open_slots(
    client, clock, instructor_headers
) -> None:
    session, _, _ = _create_publishable_draft(
        client,
        clock,
        instructor_headers,
        session_overrides={
            "start_time": "2026-01-20T09:00:00Z",
            "end_time": "2026-01-20T10:00:00Z",
            "slot_duration_mins": 15,
        },
    )
    session_id = session["id"]
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200
    assert len(published.json()["slots"]) == 4
    started = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200
    first_student, _ = _register_and_login_student(client, "terminal-one")
    second_student, _ = _register_and_login_student(client, "terminal-two")
    with SessionLocal() as db:
        slots = db.scalars(
            select(Slot)
            .where(Slot.session_id == session_id)
            .order_by(Slot.lane_id, Slot.slot_number)
        ).all()
        slots[0].student_id = first_student["id"]
        slots[0].status = "completed"
        slots[1].student_id = second_student["id"]
        slots[1].status = "no_show"
        db.commit()

    completed = client.post(
        f"/api/v1/sessions/{session_id}/complete",
        headers=instructor_headers,
    )

    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    slot_states = {
        slot["id"]: (slot["status"], slot["student_id"])
        for slot in completed.json()["slots"]
    }
    assert slot_states[slots[0].id] == ("completed", first_student["id"])
    assert slot_states[slots[1].id] == ("no_show", second_student["id"])
    assert slot_states[slots[2].id] == ("open", None)
    assert slot_states[slots[3].id] == ("open", None)


def test_assigned_ta_reads_only_own_lane_scope(
    client, clock, instructor_headers
) -> None:
    session, lane_one, _ = _create_publishable_draft(
        client, clock, instructor_headers, ta_suffix="scope1"
    )
    session_id = session["id"]
    lane_two = _create_lane(
        client,
        instructor_headers,
        session_id,
        _provision_ta(clock, "scope2"),
    )
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200, published.text

    _provision_ta(clock, "scope3")
    ta_one_headers = _ta_headers(client, "scope1")
    ta_two_headers = _ta_headers(client, "scope2")
    ta_three_headers = _ta_headers(client, "scope3")

    listed = client.get("/api/v1/sessions", headers=ta_one_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [session_id]
    listed_session = listed.json()[0]
    assert [lane["id"] for lane in listed_session["lanes"]] == [lane_one["id"]]
    assert listed_session["slots"]
    assert all(
        slot["lane_id"] == lane_one["id"]
        for slot in listed_session["slots"]
    )
    assert listed_session["rubric_weight_total"] == 100.0
    assert listed_session["submission_deadline"] is not None

    detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=ta_one_headers
    )
    assert detail.status_code == 200
    body = detail.json()
    assert [lane["id"] for lane in body["lanes"]] == [lane_one["id"]]
    assert all(slot["lane_id"] == lane_one["id"] for slot in body["slots"])
    assert lane_two["id"] not in {lane["id"] for lane in body["lanes"]}
    assert lane_two["id"] not in {slot["lane_id"] for slot in body["slots"]}

    other_lane = client.get(
        f"/api/v1/sessions/{session_id}", headers=ta_two_headers
    )
    assert other_lane.status_code == 200
    assert [lane["id"] for lane in other_lane.json()["lanes"]] == [
        lane_two["id"]
    ]
    assert all(
        slot["lane_id"] == lane_two["id"]
        for slot in other_lane.json()["slots"]
    )

    unassigned_list = client.get(
        "/api/v1/sessions", headers=ta_three_headers
    )
    assert unassigned_list.status_code == 200
    assert unassigned_list.json() == []
    unassigned_detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=ta_three_headers
    )
    assert_error_envelope(unassigned_detail, 404, "session_not_found")


def test_student_sees_only_open_sessions_bookable_info(
    client, clock, instructor_headers
) -> None:
    open_session, open_lane, _ = _create_publishable_draft(
        client, clock, instructor_headers, ta_suffix="visible"
    )
    open_id = open_session["id"]
    published = client.post(
        f"/api/v1/sessions/{open_id}/publish", headers=instructor_headers
    )
    assert published.status_code == 200, published.text

    draft_session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers, ta_suffix="drafthidden"
    )
    active_session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers, ta_suffix="activehidden"
    )
    assert client.post(
        f"/api/v1/sessions/{active_session['id']}/publish",
        headers=instructor_headers,
    ).status_code == 200
    assert client.post(
        f"/api/v1/sessions/{active_session['id']}/start",
        headers=instructor_headers,
    ).status_code == 200
    completed_session, _, _ = _create_publishable_draft(
        client, clock, instructor_headers, ta_suffix="completedhidden"
    )
    assert client.post(
        f"/api/v1/sessions/{completed_session['id']}/publish",
        headers=instructor_headers,
    ).status_code == 200
    assert client.post(
        f"/api/v1/sessions/{completed_session['id']}/start",
        headers=instructor_headers,
    ).status_code == 200
    assert client.post(
        f"/api/v1/sessions/{completed_session['id']}/complete",
        headers=instructor_headers,
    ).status_code == 200

    student, student_headers = _register_and_login_student(client, "visible")

    listed = client.get("/api/v1/sessions", headers=student_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [open_id]

    detail = client.get(
        f"/api/v1/sessions/{open_id}", headers=student_headers
    )
    assert detail.status_code == 200
    body = detail.json()
    assert set(body) == {
        "id",
        "title",
        "course_code",
        "start_time",
        "end_time",
        "slot_duration_mins",
        "status",
        "timezone",
        "lanes",
        "slots",
    }
    assert body["id"] == open_id
    assert body["status"] == "open"
    assert body["lanes"] == [
        {
            "id": open_lane["id"],
            "lane_order": open_lane["lane_order"],
            "ta_id": open_lane["ta_id"],
            "ta_full_name": "TA visible",
        }
    ]
    assert body["slots"]
    assert all(
        set(slot) == {
            "id",
            "lane_id",
            "slot_number",
            "scheduled_start",
            "status",
        }
        for slot in body["slots"]
    )
    assert all(
        slot["status"] == "open" and slot["lane_id"] == open_lane["id"]
        for slot in body["slots"]
    )

    with SessionLocal() as db:
        first_slot = db.scalar(
            select(Slot)
            .where(Slot.session_id == open_id)
            .order_by(Slot.lane_id, Slot.slot_number)
        )
        assert first_slot is not None
        first_slot.student_id = student["id"]
        first_slot.status = "waiting"
        db.commit()
    after_booking = client.get(
        f"/api/v1/sessions/{open_id}", headers=student_headers
    )
    assert after_booking.status_code == 200
    assert all(
        slot["id"] != first_slot.id
        for slot in after_booking.json()["slots"]
    )
    assert len(after_booking.json()["slots"]) == len(body["slots"]) - 1

    for hidden_id in (
        draft_session["id"],
        active_session["id"],
        completed_session["id"],
    ):
        hidden = client.get(
            f"/api/v1/sessions/{hidden_id}", headers=student_headers
        )
        assert_error_envelope(hidden, 404, "session_not_found")

    rubric = client.get(
        f"/api/v1/sessions/{open_id}/rubric-criteria",
        headers=student_headers,
    )
    assert_error_envelope(rubric, 403, "forbidden")
    unauth = client.get(f"/api/v1/sessions/{open_id}")
    assert_error_envelope(unauth, 401, "not_authenticated")
