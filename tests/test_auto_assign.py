import random

from app.core.randomness import get_rng
from app.models.user import Role
from tests.helpers import (
    auth_headers,
    login_token,
    provision_user,
    register_student,
    session_payload,
)


def _setup_instructor(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-A6",
        email="sara.a6@vivaflow.dev",
        password="instructor-pass",
    )
    token = login_token(client, "sara.a6@vivaflow.dev", "instructor-pass")
    return auth_headers(token)


def _provision_ta(clock, suffix: str) -> int:
    return provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-A6-{suffix.upper()}",
        email=f"ta.{suffix}.a6@vivaflow.dev",
        password="ta-password-123",
    )


def _register_student(client, suffix: str, *, reg_no: str | None = None):
    email = f"student.{suffix}.a6@vivaflow.dev"
    return register_student(
        client,
        full_name=f"Student {suffix}",
        registration_number=reg_no or f"FA23-BCS-A6-{suffix.upper()}",
        email=email,
    )


def _login_student(client, suffix: str) -> dict[str, str]:
    token = login_token(
        client, f"student.{suffix}.a6@vivaflow.dev", "correct-horse-battery"
    )
    return auth_headers(token)


def _create_open_session(
    client,
    clock,
    instructor_headers,
    *,
    ta_suffixes: tuple[str, ...] = ("one",),
    **session_overrides,
) -> dict:
    payload = session_payload()
    payload["submission_deadline"] = "2026-01-19T23:59:00Z"
    payload.update(session_overrides)
    created = client.post(
        "/api/v1/sessions", headers=instructor_headers, json=payload
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    criterion = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=instructor_headers,
        json={"title": "Viva", "max_score": 10, "weight_percent": 100},
    )
    assert criterion.status_code == 201, criterion.text
    lanes = []
    ta_ids = []
    for suffix in ta_suffixes:
        ta_id = _provision_ta(clock, suffix)
        lane = client.post(
            f"/api/v1/sessions/{session_id}/lanes",
            headers=instructor_headers,
            json={"ta_id": ta_id},
        )
        assert lane.status_code == 201, lane.text
        lanes.append(lane.json())
        ta_ids.append(ta_id)
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200, published.text
    return {
        "id": session_id,
        "lanes": lanes,
        "ta_ids": ta_ids,
        "slots": published.json()["slots"],
    }


def _use_seed(app, seed: int) -> None:
    app.dependency_overrides[get_rng] = lambda: random.Random(seed)


def _auto_assign_url(session_id: int) -> str:
    return f"/api/v1/sessions/{session_id}/auto-assign"


def _ordered_free_slots(session: dict) -> list[dict]:
    lane_order = {lane["id"]: lane["lane_order"] for lane in session["lanes"]}
    return sorted(
        session["slots"],
        key=lambda slot: (
            slot["scheduled_start"],
            lane_order[slot["lane_id"]],
            slot["lane_id"],
            slot["slot_number"],
        ),
    )


def test_owner_instructor_auto_assigns_shuffled_students_to_free_slots_in_order(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        ta_suffixes=("one", "two"),
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T09:30:00Z",
        slot_duration_mins=15,
    )
    student_a = _register_student(client, "a")
    student_b = _register_student(client, "b")
    student_c = _register_student(client, "c")
    # Seeded shuffle of [A, B, C] with random.Random(7) is [C, A, B].
    _use_seed(app, 7)
    ordered_free = _ordered_free_slots(session)

    response = client.post(
        _auto_assign_url(session["id"]),
        headers=instructor_headers,
        json={
            "entries": [
                student_a["registration_number"],
                student_b["registration_number"],
                student_c["registration_number"],
            ]
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["session_id"] == session["id"]
    assert body["summary"] == {
        "total": 3,
        "assigned": 3,
        "already_booked": 0,
        "unmatched": 0,
        "ineligible": 0,
        "invalid": 0,
        "overflow": 0,
    }
    assert [entry["row_number"] for entry in body["entries"]] == [1, 2, 3]
    assigned = {
        student_a["registration_number"]: (student_a["id"], ordered_free[1]),
        student_b["registration_number"]: (student_b["id"], ordered_free[2]),
        student_c["registration_number"]: (student_c["id"], ordered_free[0]),
    }
    for row_number, (reg_no, (student_id, slot)) in enumerate(
        assigned.items(), start=1
    ):
        entry = body["entries"][row_number - 1]
        assert set(entry) == {
            "row_number",
            "input",
            "outcome",
            "student_id",
            "slot_id",
            "lane_id",
            "slot_number",
            "scheduled_start",
            "message",
        }
        assert entry["row_number"] == row_number
        assert entry["input"] == reg_no
        assert entry["outcome"] == "assigned"
        assert entry["student_id"] == student_id
        assert entry["slot_id"] == slot["id"]
        assert entry["lane_id"] == slot["lane_id"]
        assert entry["slot_number"] == slot["slot_number"]
        assert entry["scheduled_start"] == slot["scheduled_start"]
        assert isinstance(entry["message"], str) and entry["message"]

    assert ordered_free[0]["scheduled_start"] == "2026-01-20T09:00:00Z"
    assert ordered_free[0]["lane_id"] == session["lanes"][0]["id"]
    assert ordered_free[1]["scheduled_start"] == "2026-01-20T09:00:00Z"
    assert ordered_free[1]["lane_id"] == session["lanes"][1]["id"]
    assert ordered_free[2]["scheduled_start"] == "2026-01-20T09:15:00Z"
    assert ordered_free[2]["lane_id"] == session["lanes"][0]["id"]

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    for _, slot in assigned.values():
        stored = slots_by_id[slot["id"]]
        assert stored["status"] == "waiting"
        assert stored["requeue_count"] == 0
        assert stored["estimated_start"] == stored["scheduled_start"]
    remaining_open = [
        slot for slot in slots_by_id.values() if slot["status"] == "open"
    ]
    assert len(remaining_open) == 1
    assert remaining_open[0]["id"] == ordered_free[3]["id"]


def test_auto_assign_never_moves_existing_bookings_and_reports_already_booked(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T10:00:00Z",
        slot_duration_mins=15,
    )
    ordered_slots = _ordered_free_slots(session)
    assert len(ordered_slots) == 4
    prebooked = _register_student(client, "prebooked")
    prebooked_headers = _login_student(client, "prebooked")
    student_a = _register_student(client, "a")
    student_b = _register_student(client, "b")

    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{ordered_slots[1]['id']}/book",
        headers=prebooked_headers,
    )
    assert booked.status_code == 200, booked.text

    _use_seed(app, 1)
    # Seeded shuffle of [A, B] with random.Random(1) is [B, A].
    response = client.post(
        _auto_assign_url(session["id"]),
        headers=instructor_headers,
        json={
            "entries": [
                prebooked["registration_number"],
                student_a["registration_number"],
                student_b["registration_number"],
            ]
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"] == {
        "total": 3,
        "assigned": 2,
        "already_booked": 1,
        "unmatched": 0,
        "ineligible": 0,
        "invalid": 0,
        "overflow": 0,
    }
    entries = body["entries"]
    assert [entry["row_number"] for entry in entries] == [1, 2, 3]
    already = entries[0]
    assert already["input"] == prebooked["registration_number"]
    assert already["outcome"] == "already_booked"
    assert already["student_id"] == prebooked["id"]
    assert already["slot_id"] is None
    assert already["lane_id"] is None
    assert already["slot_number"] is None
    assert already["scheduled_start"] is None
    assert isinstance(already["message"], str) and already["message"]

    assert entries[1]["outcome"] == "assigned"
    assert entries[1]["student_id"] == student_a["id"]
    assert entries[1]["slot_id"] == ordered_slots[2]["id"]
    assert entries[2]["outcome"] == "assigned"
    assert entries[2]["student_id"] == student_b["id"]
    assert entries[2]["slot_id"] == ordered_slots[0]["id"]

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    prebooked_slot = slots_by_id[ordered_slots[1]["id"]]
    assert prebooked_slot["status"] == "waiting"
    assert prebooked_slot["student_id"] == prebooked["id"]
    for student, slot in (
        (student_a, ordered_slots[2]),
        (student_b, ordered_slots[0]),
    ):
        stored = slots_by_id[slot["id"]]
        assert stored["status"] == "waiting"
        assert stored["student_id"] == student["id"]
    open_slots = [
        slot for slot in slots_by_id.values() if slot["status"] == "open"
    ]
    assert [slot["id"] for slot in open_slots] == [ordered_slots[3]["id"]]


def test_auto_assign_reports_overflow_for_eligible_students_beyond_free_slots(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T09:30:00Z",
        slot_duration_mins=15,
    )
    ordered_slots = _ordered_free_slots(session)
    assert len(ordered_slots) == 2
    students = {
        suffix: _register_student(client, suffix) for suffix in ("a", "b", "c", "d")
    }
    _use_seed(app, 7)
    # Seeded shuffle of [A, B, C, D] with random.Random(7) is [D, B, A, C].

    response = client.post(
        _auto_assign_url(session["id"]),
        headers=instructor_headers,
        json={
            "entries": [
                students[suffix]["registration_number"]
                for suffix in ("a", "b", "c", "d")
            ]
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["summary"] == {
        "total": 4,
        "assigned": 2,
        "already_booked": 0,
        "unmatched": 0,
        "ineligible": 0,
        "invalid": 0,
        "overflow": 2,
    }
    entries = body["entries"]
    assert [entry["row_number"] for entry in entries] == [1, 2, 3, 4]
    assert [entry["input"] for entry in entries] == [
        students[suffix]["registration_number"]
        for suffix in ("a", "b", "c", "d")
    ]
    assert [entry["outcome"] for entry in entries] == [
        "overflow",
        "assigned",
        "overflow",
        "assigned",
    ]
    assert entries[1]["student_id"] == students["b"]["id"]
    assert entries[1]["slot_id"] == ordered_slots[1]["id"]
    assert entries[3]["student_id"] == students["d"]["id"]
    assert entries[3]["slot_id"] == ordered_slots[0]["id"]
    for index in (0, 2):
        overflow_entry = entries[index]
        assert overflow_entry["student_id"] == students[
            ("a", "c")[index // 2]
        ]["id"]
        assert overflow_entry["slot_id"] is None
        assert overflow_entry["lane_id"] is None
        assert overflow_entry["slot_number"] is None
        assert overflow_entry["scheduled_start"] is None
        assert isinstance(overflow_entry["message"], str)
        assert overflow_entry["message"]

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[ordered_slots[0]["id"]]["student_id"] == students["d"]["id"]
    assert slots_by_id[ordered_slots[1]["id"]]["student_id"] == students["b"]["id"]
