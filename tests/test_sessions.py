import pytest

from app.db.session import SessionLocal
from app.models.session import EvaluationSession, SessionStatus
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


def test_session_endpoints_require_authentication_and_instructor_for_create(
    client, clock
) -> None:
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

    unassigned_ta_read = client.get("/api/v1/sessions", headers=ta_headers)
    assert unassigned_ta_read.status_code == 200
    assert unassigned_ta_read.json() == []

    forbidden_create = client.post(
        "/api/v1/sessions", headers=ta_headers, json=session_payload()
    )
    assert_error_envelope(forbidden_create, 403, "forbidden")


def _create_session(client, headers, **overrides) -> dict:
    response = client.post(
        "/api/v1/sessions", headers=headers, json=session_payload(**overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


def _login_second_instructor(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-T3-B",
        email="imran.t3@vivaflow.dev",
        password="other-instructor-pass",
    )
    token = login_token(client, "imran.t3@vivaflow.dev", "other-instructor-pass")
    return auth_headers(token)


def test_owning_instructor_can_list_read_update_and_delete_draft_session(
    client, clock, instructor_headers
) -> None:
    created = _create_session(
        client,
        instructor_headers,
        submission_deadline="2026-01-19T23:59:00Z",
        penalty_tiers=[{"min_late_minutes": 1, "penalty_percent": 10}],
    )

    listed = client.get("/api/v1/sessions", headers=instructor_headers)
    assert listed.status_code == 200
    assert [item["id"] for item in listed.json()] == [created["id"]]

    read = client.get(f"/api/v1/sessions/{created['id']}", headers=instructor_headers)
    assert read.status_code == 200
    assert read.json()["title"] == "Lab 1 Viva"

    updated = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=instructor_headers,
        json={
            "title": "  Lab 1 Viva Updated  ",
            "course_code": "CSC337",
            "start_time": "2026-01-21T10:00:00+05:00",
            "end_time": "2026-01-21T14:00:00+05:00",
            "slot_duration_mins": 20,
            "grace_minutes": 7,
            "requeue_window": 4,
            "submission_deadline": None,
            "penalty_tiers": [
                {"min_late_minutes": 5, "penalty_percent": 15.5},
                {"min_late_minutes": 60, "penalty_percent": 100},
            ],
            "timezone": "UTC",
        },
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["title"] == "Lab 1 Viva Updated"
    assert body["course_code"] == "CSC337"
    assert body["start_time"] == "2026-01-21T05:00:00Z"
    assert body["end_time"] == "2026-01-21T09:00:00Z"
    assert body["slot_duration_mins"] == 20
    assert body["grace_minutes"] == 7
    assert body["requeue_window"] == 4
    assert body["submission_deadline"] is None
    assert body["penalty_tiers"] == [
        {"min_late_minutes": 5, "penalty_percent": 15.5},
        {"min_late_minutes": 60, "penalty_percent": 100.0},
    ]
    assert body["timezone"] == "UTC"

    deleted = client.delete(
        f"/api/v1/sessions/{created['id']}", headers=instructor_headers
    )
    assert deleted.status_code == 204
    gone = client.get(f"/api/v1/sessions/{created['id']}", headers=instructor_headers)
    assert_error_envelope(gone, 404, "session_not_found")


def test_session_list_supports_limit_and_offset_pagination(
    client, clock, instructor_headers
) -> None:
    created_ids = [
        _create_session(
            client, instructor_headers, title=f"Session {index}"
        )["id"]
        for index in range(3)
    ]

    page = client.get(
        "/api/v1/sessions",
        headers=instructor_headers,
        params={"limit": 2, "offset": 1},
    )
    assert page.status_code == 200, page.text
    body = page.json()
    assert isinstance(body, list)
    assert [item["id"] for item in body] == created_ids[1:3]

    invalid_limit = client.get(
        "/api/v1/sessions",
        headers=instructor_headers,
        params={"limit": 0},
    )
    assert_error_envelope(invalid_limit, 422, "validation_error")
    invalid_offset = client.get(
        "/api/v1/sessions",
        headers=instructor_headers,
        params={"offset": -1},
    )
    assert_error_envelope(invalid_offset, 422, "validation_error")


def test_other_instructor_cannot_see_or_change_unowned_session(
    client, clock, instructor_headers
) -> None:
    created = _create_session(client, instructor_headers)
    other_headers = _login_second_instructor(client, clock)

    listed = client.get("/api/v1/sessions", headers=other_headers)
    assert listed.status_code == 200
    assert listed.json() == []

    read = client.get(f"/api/v1/sessions/{created['id']}", headers=other_headers)
    assert_error_envelope(read, 404, "session_not_found")

    patched = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=other_headers,
        json={"title": "Hijacked"},
    )
    assert_error_envelope(patched, 404, "session_not_found")

    deleted = client.delete(
        f"/api/v1/sessions/{created['id']}", headers=other_headers
    )
    assert_error_envelope(deleted, 404, "session_not_found")

    still_there = client.get(
        f"/api/v1/sessions/{created['id']}", headers=instructor_headers
    )
    assert still_there.status_code == 200
    assert still_there.json()["title"] == "Lab 1 Viva"


@pytest.mark.parametrize(
    "overrides",
    [
        {"start_time": "2026-01-20T12:00:00Z", "end_time": "2026-01-20T09:00:00Z"},
        {"start_time": "2026-01-20T12:00:00Z", "end_time": "2026-01-20T12:00:00Z"},
        {"start_time": "2026-01-20T09:00:00"},
        {"timezone": "Mars/Olympus_Mons"},
        {"slot_duration_mins": 0},
        {"grace_minutes": -1},
        {"requeue_window": -1},
        {
            "penalty_tiers": [
                {"min_late_minutes": 10, "penalty_percent": 10},
                {"min_late_minutes": 5, "penalty_percent": 20},
            ]
        },
        {
            "penalty_tiers": [
                {"min_late_minutes": 10, "penalty_percent": 10},
                {"min_late_minutes": 10, "penalty_percent": 20},
            ]
        },
        {"penalty_tiers": [{"min_late_minutes": 1, "penalty_percent": 101}]},
        {"penalty_tiers": [{"min_late_minutes": 1, "penalty_percent": -1}]},
        {"penalty_tiers": [{"min_late_minutes": -1, "penalty_percent": 10}]},
        {"title": "   "},
        {"unexpected_field": True},
    ],
)
def test_session_create_validation_rejects_invalid_configuration(
    client, instructor_headers, overrides
) -> None:
    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(**overrides),
    )
    assert_error_envelope(response, 422, "validation_error")


def test_session_update_validation_rejects_invalid_configuration(
    client, instructor_headers
) -> None:
    created = _create_session(client, instructor_headers)

    bad_window = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=instructor_headers,
        json={"start_time": "2026-01-20T13:00:00Z"},
    )
    assert_error_envelope(bad_window, 422, "validation_error")

    bad_tiers = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=instructor_headers,
        json={
            "penalty_tiers": [
                {"min_late_minutes": 60, "penalty_percent": 10},
                {"min_late_minutes": 30, "penalty_percent": 20},
            ]
        },
    )
    assert_error_envelope(bad_tiers, 422, "validation_error")

    status_edit = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=instructor_headers,
        json={"status": "open"},
    )
    assert_error_envelope(status_edit, 422, "validation_error")

    null_title = client.patch(
        f"/api/v1/sessions/{created['id']}",
        headers=instructor_headers,
        json={"title": None},
    )
    assert_error_envelope(null_title, 422, "validation_error")


def _add_criterion(client, headers, session_id, **payload) -> dict:
    body = {
        "title": "Viva",
        "max_score": 10,
        "weight_percent": 60,
        **payload,
    }
    response = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=headers,
        json=body,
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_rubric_criteria_can_be_added_edited_reordered_and_removed_in_draft(
    client, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]

    code = _add_criterion(
        client,
        instructor_headers,
        session_id,
        title="Code Quality",
        max_score=10,
        weight_percent=40,
    )
    viva = _add_criterion(
        client,
        instructor_headers,
        session_id,
        title="Viva Answers",
        max_score=20,
        weight_percent=60,
    )
    assert code["display_order"] == 1
    assert code["weight_percent"] == 40.0
    assert code["max_score"] == 10.0
    assert viva["display_order"] == 2

    config = client.get(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=instructor_headers,
    )
    assert config.status_code == 200
    assert config.json()["weight_total"] == 100.0
    assert [c["title"] for c in config.json()["rubric_criteria"]] == [
        "Code Quality",
        "Viva Answers",
    ]

    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert detail.json()["rubric_weight_total"] == 100.0
    assert [c["display_order"] for c in detail.json()["rubric_criteria"]] == [1, 2]

    edited = client.patch(
        f"/api/v1/sessions/{session_id}/rubric-criteria/{code['id']}",
        headers=instructor_headers,
        json={"title": "Implementation", "max_score": 12, "weight_percent": 35},
    )
    assert edited.status_code == 200
    assert edited.json()["title"] == "Implementation"
    assert edited.json()["max_score"] == 12.0
    assert edited.json()["weight_percent"] == 35.0

    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert detail.json()["rubric_weight_total"] == 95.0

    third = _add_criterion(
        client, instructor_headers, session_id, title="Design", weight_percent=5
    )
    reordered = client.put(
        f"/api/v1/sessions/{session_id}/rubric-criteria/reorder",
        headers=instructor_headers,
        json={"criterion_ids": [third["id"], code["id"], viva["id"]]},
    )
    assert reordered.status_code == 200
    assert reordered.json()["weight_total"] == 100.0
    assert [
        (c["id"], c["display_order"]) for c in reordered.json()["rubric_criteria"]
    ] == [(third["id"], 1), (code["id"], 2), (viva["id"], 3)]

    bad_reorder = client.put(
        f"/api/v1/sessions/{session_id}/rubric-criteria/reorder",
        headers=instructor_headers,
        json={"criterion_ids": [third["id"], code["id"]]},
    )
    assert_error_envelope(bad_reorder, 422, "validation_error")

    duplicate_reorder = client.put(
        f"/api/v1/sessions/{session_id}/rubric-criteria/reorder",
        headers=instructor_headers,
        json={"criterion_ids": [third["id"], third["id"], code["id"]]},
    )
    assert_error_envelope(duplicate_reorder, 422, "validation_error")

    removed = client.delete(
        f"/api/v1/sessions/{session_id}/rubric-criteria/{code['id']}",
        headers=instructor_headers,
    )
    assert removed.status_code == 204
    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert detail.json()["rubric_weight_total"] == 65.0
    assert [
        (c["id"], c["display_order"]) for c in detail.json()["rubric_criteria"]
    ] == [(third["id"], 1), (viva["id"], 2)]

    missing = client.patch(
        f"/api/v1/sessions/{session_id}/rubric-criteria/9999",
        headers=instructor_headers,
        json={"title": "Nope"},
    )
    assert_error_envelope(missing, 404, "rubric_criterion_not_found")


@pytest.mark.parametrize(
    "payload",
    [
        {"title": "Bad", "max_score": 10, "weight_percent": 0},
        {"title": "Bad", "max_score": 10, "weight_percent": 100.01},
        {"title": "Bad", "max_score": 0, "weight_percent": 10},
        {"title": "   ", "max_score": 10, "weight_percent": 10},
    ],
)
def test_rubric_criterion_validation_rejects_invalid_weights_and_scores(
    client, instructor_headers, payload
) -> None:
    session = _create_session(client, instructor_headers)
    response = client.post(
        f"/api/v1/sessions/{session['id']}/rubric-criteria",
        headers=instructor_headers,
        json=payload,
    )
    assert_error_envelope(response, 422, "validation_error")


def test_rubric_criterion_display_order_conflict_and_ownership(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    first = _add_criterion(
        client, instructor_headers, session_id, title="First", display_order=1
    )
    conflict = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=instructor_headers,
        json={
            "title": "Second",
            "max_score": 10,
            "weight_percent": 10,
            "display_order": 1,
        },
    )
    assert_error_envelope(conflict, 409, "display_order_conflict")

    other_headers = _login_second_instructor(client, clock)
    forbidden = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=other_headers,
        json={"title": "Hijack", "max_score": 10, "weight_percent": 10},
    )
    assert_error_envelope(forbidden, 404, "session_not_found")
    forbidden_update = client.patch(
        f"/api/v1/sessions/{session_id}/rubric-criteria/{first['id']}",
        headers=other_headers,
        json={"title": "Hijack"},
    )
    assert_error_envelope(forbidden_update, 404, "session_not_found")


def _provision_ta(clock, suffix: str) -> int:
    return provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-T3-{suffix.upper()}",
        email=f"ta.{suffix}.t3@vivaflow.dev",
        password="ta-password-123",
    )


def test_assigning_tas_creates_lanes_and_allows_reassignment_and_removal_in_draft(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    ta_one = _provision_ta(clock, "one")
    ta_two = _provision_ta(clock, "two")
    ta_three = _provision_ta(clock, "three")

    lane_one = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_one},
    )
    assert lane_one.status_code == 201, lane_one.text
    assert lane_one.json()["ta_id"] == ta_one
    assert lane_one.json()["lane_order"] == 1
    assert lane_one.json()["breaks"] == []

    lane_two = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_two},
    )
    assert lane_two.status_code == 201, lane_two.text
    assert lane_two.json()["lane_order"] == 2

    duplicate = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_one},
    )
    assert_error_envelope(duplicate, 409, "ta_already_assigned")

    lanes = client.get(
        f"/api/v1/sessions/{session_id}/lanes", headers=instructor_headers
    )
    assert lanes.status_code == 200
    assert [(lane["ta_id"], lane["lane_order"]) for lane in lanes.json()] == [
        (ta_one, 1),
        (ta_two, 2),
    ]

    reassign_conflict = client.patch(
        f"/api/v1/sessions/{session_id}/lanes/{lane_one.json()['id']}",
        headers=instructor_headers,
        json={"ta_id": ta_two},
    )
    assert_error_envelope(reassign_conflict, 409, "ta_already_assigned")

    reassigned = client.patch(
        f"/api/v1/sessions/{session_id}/lanes/{lane_one.json()['id']}",
        headers=instructor_headers,
        json={"ta_id": ta_three},
    )
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["ta_id"] == ta_three
    assert reassigned.json()["lane_order"] == 1

    removed = client.delete(
        f"/api/v1/sessions/{session_id}/lanes/{lane_two.json()['id']}",
        headers=instructor_headers,
    )
    assert removed.status_code == 204
    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert [
        (lane["ta_id"], lane["lane_order"]) for lane in detail.json()["lanes"]
    ] == [(ta_three, 1)]

    missing_lane = client.patch(
        f"/api/v1/sessions/{session_id}/lanes/9999",
        headers=instructor_headers,
        json={"ta_id": ta_one},
    )
    assert_error_envelope(missing_lane, 404, "lane_not_found")


def test_lane_creation_rejects_non_ta_and_unowned_session(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    student = provision_user(
        now=clock.now(),
        role=Role.STUDENT,
        full_name="Ayesha Khan",
        registration_number="FA23-BCS-T3",
        email="ayesha.t3@vivaflow.dev",
        password="student-pass-123",
    )
    ta = _provision_ta(clock, "valid")

    student_assign = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": student},
    )
    assert_error_envelope(student_assign, 422, "invalid_ta")

    missing_user = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": 99999},
    )
    assert_error_envelope(missing_user, 422, "invalid_ta")

    other_headers = _login_second_instructor(client, clock)
    unowned = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=other_headers,
        json={"ta_id": ta},
    )
    assert_error_envelope(unowned, 404, "session_not_found")


def _create_lane(client, headers, session_id, clock, suffix: str) -> dict:
    ta_id = _provision_ta(clock, suffix)
    response = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=headers,
        json={"ta_id": ta_id},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_lane_scheduled_breaks_after_slot_and_clock_window_crud_in_draft(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    lane = _create_lane(client, instructor_headers, session_id, clock, "breaks")
    lane_id = lane["id"]

    after_slot = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 4, "duration_mins": 10},
    )
    assert after_slot.status_code == 201, after_slot.text
    assert after_slot.json()["break_type"] == "scheduled"
    assert after_slot.json()["after_slot_number"] == 4
    assert after_slot.json()["duration_mins"] == 10
    assert after_slot.json()["starts_at"] is None
    assert after_slot.json()["ends_at"] is None

    clock_window = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks",
        headers=instructor_headers,
        json={
            "starts_at": "2026-01-20T10:00:00Z",
            "ends_at": "2026-01-20T10:30:00Z",
        },
    )
    assert clock_window.status_code == 201, clock_window.text
    assert clock_window.json()["after_slot_number"] is None
    assert clock_window.json()["duration_mins"] is None
    assert clock_window.json()["starts_at"] == "2026-01-20T10:00:00Z"
    assert clock_window.json()["ends_at"] == "2026-01-20T10:30:00Z"

    third = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 1, "duration_mins": 5},
    )
    assert_error_envelope(third, 409, "break_limit_exceeded")

    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert len(detail.json()["lanes"][0]["breaks"]) == 2

    edited = client.patch(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks/{after_slot.json()['id']}",
        headers=instructor_headers,
        json={"after_slot_number": 5, "duration_mins": 12},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["after_slot_number"] == 5
    assert edited.json()["duration_mins"] == 12

    switched = client.patch(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks/{after_slot.json()['id']}",
        headers=instructor_headers,
        json={
            "starts_at": "2026-01-20T11:00:00Z",
            "ends_at": "2026-01-20T11:15:00Z",
        },
    )
    assert switched.status_code == 200, switched.text
    assert switched.json()["after_slot_number"] is None
    assert switched.json()["duration_mins"] is None
    assert switched.json()["starts_at"] == "2026-01-20T11:00:00Z"

    removed = client.delete(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks/{clock_window.json()['id']}",
        headers=instructor_headers,
    )
    assert removed.status_code == 204
    detail = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert [item["id"] for item in detail.json()["lanes"][0]["breaks"]] == [
        after_slot.json()["id"]
    ]

    missing = client.delete(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/breaks/9999",
        headers=instructor_headers,
    )
    assert_error_envelope(missing, 404, "break_not_found")


@pytest.mark.parametrize(
    "payload",
    [
        {"after_slot_number": 13, "duration_mins": 5},
        {"after_slot_number": 12, "duration_mins": 1},
        {"after_slot_number": 0, "duration_mins": 5},
        {"after_slot_number": -1, "duration_mins": 5},
        {"after_slot_number": 4},
        {"after_slot_number": 4, "duration_mins": None},
        {"after_slot_number": 4, "duration_mins": 0},
        {"after_slot_number": 4, "duration_mins": -5},
        {"duration_mins": 5},
        {"starts_at": "2026-01-20T08:30:00Z", "ends_at": "2026-01-20T09:30:00Z"},
        {"starts_at": "2026-01-20T11:45:00Z", "ends_at": "2026-01-20T12:15:00Z"},
        {
            "starts_at": "2026-01-20T10:00:00Z",
            "ends_at": "2026-01-20T10:30:00Z",
            "duration_mins": 5,
        },
        {"starts_at": "2026-01-20T10:30:00Z", "ends_at": "2026-01-20T10:00:00Z"},
        {"starts_at": "2026-01-20T10:00:00Z"},
        {"ends_at": "2026-01-20T10:00:00Z"},
        {
            "after_slot_number": 2,
            "duration_mins": 5,
            "starts_at": "2026-01-20T10:00:00Z",
            "ends_at": "2026-01-20T10:30:00Z",
        },
        {},
        {"starts_at": "2026-01-20T10:00:00", "ends_at": "2026-01-20T10:30:00"},
    ],
)
def test_scheduled_break_validation_against_session_window(
    client, clock, instructor_headers, payload
) -> None:
    session = _create_session(client, instructor_headers)
    lane = _create_lane(
        client, instructor_headers, session["id"], clock, "breakval"
    )
    response = client.post(
        f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json=payload,
    )
    assert_error_envelope(response, 422, "validation_error")


def test_switching_break_shapes_requires_duration_for_after_slot(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    lane = _create_lane(
        client, instructor_headers, session["id"], clock, "breakswitch"
    )
    window_break = client.post(
        f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json={
            "starts_at": "2026-01-20T10:00:00Z",
            "ends_at": "2026-01-20T10:30:00Z",
        },
    )
    assert window_break.status_code == 201, window_break.text
    break_id = window_break.json()["id"]

    missing_duration = client.patch(
        f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks/{break_id}",
        headers=instructor_headers,
        json={"after_slot_number": 2},
    )
    assert_error_envelope(missing_duration, 422, "validation_error")

    window_with_duration = client.patch(
        f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks/{break_id}",
        headers=instructor_headers,
        json={"duration_mins": 5},
    )
    assert_error_envelope(window_with_duration, 422, "validation_error")

    switched = client.patch(
        f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks/{break_id}",
        headers=instructor_headers,
        json={"after_slot_number": 2, "duration_mins": 8},
    )
    assert switched.status_code == 200, switched.text
    body = switched.json()
    assert body["after_slot_number"] == 2
    assert body["duration_mins"] == 8
    assert body["starts_at"] is None
    assert body["ends_at"] is None


def test_session_schedule_update_revalidates_existing_scheduled_breaks(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    lane = _create_lane(client, instructor_headers, session_id, clock, "revalidate")

    client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 10, "duration_mins": 10},
    )
    client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json={
            "starts_at": "2026-01-20T10:00:00Z",
            "ends_at": "2026-01-20T10:30:00Z",
        },
    )

    too_long_duration = client.patch(
        f"/api/v1/sessions/{session_id}",
        headers=instructor_headers,
        json={"slot_duration_mins": 20},
    )
    assert_error_envelope(too_long_duration, 422, "validation_error")

    window_moved = client.patch(
        f"/api/v1/sessions/{session_id}",
        headers=instructor_headers,
        json={"start_time": "2026-01-20T10:15:00Z"},
    )
    assert_error_envelope(window_moved, 422, "validation_error")

    unchanged = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert unchanged.json()["slot_duration_mins"] == 15
    assert unchanged.json()["start_time"] == "2026-01-20T09:00:00Z"

    other_headers = _login_second_instructor(client, clock)
    unowned = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
        headers=other_headers,
        json={"after_slot_number": 2, "duration_mins": 5},
    )
    assert_error_envelope(unowned, 404, "session_not_found")


def _set_session_status(session_id: int, status: str) -> None:
    with SessionLocal() as db:
        session = db.get(EvaluationSession, session_id)
        assert session is not None
        session.status = status
        db.commit()


def test_non_draft_session_is_readable_but_all_configuration_edits_are_rejected(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    criterion = _add_criterion(client, instructor_headers, session_id)
    lane = _create_lane(client, instructor_headers, session_id, clock, "frozen")
    lane_break = client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 2, "duration_mins": 5},
    ).json()
    other_ta = _provision_ta(clock, "frozen2")

    _set_session_status(session_id, SessionStatus.OPEN.value)

    read = client.get(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert read.status_code == 200
    assert read.json()["status"] == "open"

    mutations = [
        ("patch", f"/api/v1/sessions/{session_id}", {"title": "Changed"}),
        ("delete", f"/api/v1/sessions/{session_id}", None),
        (
            "post",
            f"/api/v1/sessions/{session_id}/rubric-criteria",
            {"title": "New", "max_score": 10, "weight_percent": 10},
        ),
        (
            "patch",
            f"/api/v1/sessions/{session_id}/rubric-criteria/{criterion['id']}",
            {"title": "Changed"},
        ),
        (
            "put",
            f"/api/v1/sessions/{session_id}/rubric-criteria/reorder",
            {"criterion_ids": [criterion["id"]]},
        ),
        (
            "delete",
            f"/api/v1/sessions/{session_id}/rubric-criteria/{criterion['id']}",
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
        ("delete", f"/api/v1/sessions/{session_id}/lanes/{lane['id']}", None),
        (
            "post",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
            {"after_slot_number": 3, "duration_mins": 5},
        ),
        (
            "patch",
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks/{lane_break['id']}",
            {"after_slot_number": 3, "duration_mins": 5},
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

    for status in (SessionStatus.ACTIVE.value, SessionStatus.COMPLETED.value):
        _set_session_status(session_id, status)
        response = client.patch(
            f"/api/v1/sessions/{session_id}",
            headers=instructor_headers,
            json={"title": "Still frozen"},
        )
        assert_error_envelope(response, 409, "session_not_draft")


def test_session_create_cannot_set_lifecycle_status(client, instructor_headers) -> None:
    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(status="open"),
    )
    assert_error_envelope(response, 422, "validation_error")


def test_deleting_lane_and_draft_session_cascades_configuration(
    client, clock, instructor_headers
) -> None:
    session = _create_session(client, instructor_headers)
    session_id = session["id"]
    _add_criterion(client, instructor_headers, session_id)
    lane = _create_lane(client, instructor_headers, session_id, clock, "cascade")
    client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 1, "duration_mins": 5},
    )

    lane_deleted = client.delete(
        f"/api/v1/sessions/{session_id}/lanes/{lane['id']}",
        headers=instructor_headers,
    )
    assert lane_deleted.status_code == 204

    second_lane = _create_lane(
        client, instructor_headers, session_id, clock, "cascade2"
    )
    client.post(
        f"/api/v1/sessions/{session_id}/lanes/{second_lane['id']}/breaks",
        headers=instructor_headers,
        json={"after_slot_number": 1, "duration_mins": 5},
    )

    deleted = client.delete(f"/api/v1/sessions/{session_id}", headers=instructor_headers)
    assert deleted.status_code == 204
    listed = client.get("/api/v1/sessions", headers=instructor_headers)
    assert listed.status_code == 200
    assert listed.json() == []


def test_patch_can_clear_penalty_tiers_and_set_deadline(
    client, instructor_headers
) -> None:
    session = _create_session(
        client,
        instructor_headers,
        penalty_tiers=[{"min_late_minutes": 1, "penalty_percent": 10}],
    )
    response = client.patch(
        f"/api/v1/sessions/{session['id']}",
        headers=instructor_headers,
        json={
            "penalty_tiers": None,
            "submission_deadline": "2026-01-19T23:59:00Z",
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["penalty_tiers"] == []
    assert response.json()["submission_deadline"] == "2026-01-19T23:59:00Z"
