from datetime import datetime, timedelta, timezone
from typing import Any

from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    register_student,
    session_payload,
)

T0 = datetime(2026, 1, 20, 9, 0, tzinfo=timezone.utc)


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _provision_instructor(client, clock, *, email: str = "instructor.q7@vivaflow.dev"):
    instructor_id = provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-Q7",
        email=email,
        password="instructor-pass",
    )
    token = login_token(client, email, "instructor-pass")
    return instructor_id, auth_headers(token)


def _provision_ta(
    client,
    clock,
    suffix: str = "one",
    *,
    full_name: str | None = None,
):
    email = f"ta.{suffix}.q7@vivaflow.dev"
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=full_name or f"TA {suffix}",
        registration_number=f"STAFF-TA-Q7-{suffix.upper()}",
        email=email,
        password="ta-password-123",
    )
    token = login_token(client, email, "ta-password-123")
    return ta_id, auth_headers(token)


def _register_student(client, suffix: str, *, full_name: str | None = None):
    email = f"student.{suffix}.q7@vivaflow.dev"
    payload = {
        "full_name": full_name or f"Student {suffix}",
        "registration_number": f"FA23-BCS-Q7-{suffix.upper()}",
        "email": email,
    }
    user = register_student(client, **payload)
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _bootstrap_lane(
    client,
    clock,
    *,
    start_minutes: int = 0,
    end_minutes: int = 60,
    slot_duration_mins: int = 15,
    breaks: list[dict[str, Any]] | None = None,
    second_ta_suffix: str | None = None,
):
    """Create an instructor, TA(s), a published open session and return handles."""
    clock.current = T0 - timedelta(minutes=5)
    instructor_id, instructor_headers = _provision_instructor(client, clock)
    ta_id, ta_headers = _provision_ta(client, clock, "one")

    payload = session_payload(
        start_time=_iso(_at(start_minutes)),
        end_time=_iso(_at(end_minutes)),
        slot_duration_mins=slot_duration_mins,
        submission_deadline=_iso(_at(-60)),
    )
    response = client.post(
        "/api/v1/sessions", headers=instructor_headers, json=payload
    )
    assert response.status_code == 201, response.text
    session = response.json()

    response = client.post(
        f"/api/v1/sessions/{session['id']}/rubric-criteria",
        headers=instructor_headers,
        json={"title": "Viva", "max_score": 10, "weight_percent": 100},
    )
    assert response.status_code == 201, response.text

    response = client.post(
        f"/api/v1/sessions/{session['id']}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_id},
    )
    assert response.status_code == 201, response.text
    lane = response.json()

    for lane_break in breaks or []:
        response = client.post(
            f"/api/v1/sessions/{session['id']}/lanes/{lane['id']}/breaks",
            headers=instructor_headers,
            json=lane_break,
        )
        assert response.status_code == 201, response.text

    second_ta = None
    if second_ta_suffix is not None:
        second_ta_id, second_ta_headers = _provision_ta(
            client, clock, second_ta_suffix
        )
        response = client.post(
            f"/api/v1/sessions/{session['id']}/lanes",
            headers=instructor_headers,
            json={"ta_id": second_ta_id},
        )
        assert response.status_code == 201, response.text
        second_ta = {
            "id": second_ta_id,
            "headers": second_ta_headers,
            "lane": response.json(),
        }

    response = client.post(
        f"/api/v1/sessions/{session['id']}/publish",
        headers=instructor_headers,
    )
    assert response.status_code == 200, response.text
    published = response.json()
    slots = sorted(
        (
            slot
            for slot in published["slots"]
            if slot["lane_id"] == lane["id"]
        ),
        key=lambda slot: slot["slot_number"],
    )
    return {
        "instructor_id": instructor_id,
        "instructor_headers": instructor_headers,
        "ta_id": ta_id,
        "ta_headers": ta_headers,
        "lane_id": lane["id"],
        "session_id": session["id"],
        "slots": slots,
        "second_ta": second_ta,
    }


def _book(client, session_id: int, slot_id: int, headers: dict[str, str]) -> dict:
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/book",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _activate(
    client,
    session_id: int,
    instructor_headers: dict[str, str],
    clock,
    at: datetime | None = None,
) -> None:
    clock.current = at or T0
    response = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=instructor_headers,
    )
    assert response.status_code == 200, response.text


def _check_in(
    client,
    session_id: int,
    slot_id: int,
    student_headers: dict[str, str],
):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/check-in",
        headers=student_headers,
    )


def test_check_in_marks_slot_and_records_queue_event(client, clock) -> None:
    env = _bootstrap_lane(client, clock)
    student, student_headers = _register_student(client, "checkin")
    _book(client, env["session_id"], env["slots"][0]["id"], student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(2)

    response = _check_in(
        client, env["session_id"], env["slots"][0]["id"], student_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == env["slots"][0]["id"]
    assert body["student_id"] == student["id"]
    assert body["status"] == "checked_in"
    assert body["check_in_time"] == _iso(_at(2))

    for headers in (env["instructor_headers"], env["ta_headers"]):
        events = client.get(
            f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
            headers=headers,
        )
        assert events.status_code == 200, events.text
        assert events.json() == [
            {
                "id": events.json()[0]["id"],
                "session_id": env["session_id"],
                "lane_id": env["lane_id"],
                "slot_id": env["slots"][0]["id"],
                "event_type": "check_in",
                "actor_id": student["id"],
                "delta_minutes": None,
                "reason": None,
                "created_at": _iso(_at(2)),
            }
        ]

    patch = client.patch(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
        json={},
    )
    assert_error_envelope(patch, 405, "method_not_allowed")
    delete = client.delete(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert_error_envelope(delete, 405, "method_not_allowed")
    unchanged = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert len(unchanged.json()) == 1


def test_check_in_guards_non_active_wrong_student_and_repeat(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(client, "guard-a")
    _, student_b_headers = _register_student(client, "guard-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)

    open_attempt = _check_in(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert_error_envelope(open_attempt, 409, "session_not_active")

    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    missing_session = _check_in(
        client, 999999, first_slot_id, student_a_headers
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_slot = _check_in(
        client, env["session_id"], 999999, student_a_headers
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")
    unauth = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{first_slot_id}/check-in"
    )
    assert_error_envelope(unauth, 401, "not_authenticated")
    ta_attempt = _check_in(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(ta_attempt, 403, "forbidden")
    instructor_attempt = _check_in(
        client, env["session_id"], first_slot_id, env["instructor_headers"]
    )
    assert_error_envelope(instructor_attempt, 403, "forbidden")
    other_student = _check_in(
        client, env["session_id"], first_slot_id, student_b_headers
    )
    assert_error_envelope(other_student, 404, "slot_not_found")

    owner_view = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "waiting"
    assert slots_by_id[first_slot_id]["check_in_time"] is None

    clock.current = _at(3)
    success = _check_in(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert success.status_code == 200, success.text
    assert success.json()["check_in_time"] == _iso(_at(3))

    clock.current = _at(4)
    repeat = _check_in(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert_error_envelope(repeat, 409, "slot_not_waiting")
    owner_view = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["check_in_time"] == _iso(_at(3))

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert events.status_code == 200, events.text
    assert [event["event_type"] for event in events.json()] == ["check_in"]
    assert events.json()[0]["actor_id"] == student_a["id"]
