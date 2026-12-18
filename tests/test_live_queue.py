import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import SessionLocal
from app.models.session import Slot
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    register_student,
    session_payload,
)

T0 = datetime(2026, 1, 20, 9, 0, tzinfo=timezone.utc)
_RUBRIC_CRITERION_IDS: dict[int, int] = {}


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
    grace_minutes: int = 5,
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
        grace_minutes=grace_minutes,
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
    _RUBRIC_CRITERION_IDS[session["id"]] = response.json()["id"]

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


def test_staff_lane_queue_view_lists_slots_with_identities_and_is_scoped(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    student, student_headers = _register_student(
        client, "view-a", full_name="Ayesha View"
    )
    _book(client, env["session_id"], env["slots"][0]["id"], student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    for headers in (env["instructor_headers"], env["ta_headers"]):
        response = client.get(
            f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["session_id"] == env["session_id"]
        assert body["lane_id"] == env["lane_id"]
        assert body["lane_order"] == 1
        assert body["ta_id"] == env["ta_id"]
        assert body["ta_full_name"] == "TA one"
        assert body["session_status"] == "active"
        assert body["slot_duration_mins"] == 15
        assert body["now"] == _iso(_at(1))
        assert body["on_break"] is False
        assert body["break_ends_at"] is None
        assert body["in_progress_slot_id"] is None
        assert body["current_projected_end"] is None
        assert body["next_unresolved_slot_id"] == env["slots"][0]["id"]
        assert [slot["id"] for slot in body["slots"]] == [
            slot["id"] for slot in env["slots"]
        ]
        first = body["slots"][0]
        assert first == {
            "id": env["slots"][0]["id"],
            "lane_id": env["lane_id"],
            "slot_number": 1,
            "queue_position": 1,
            "status": "waiting",
            "scheduled_start": _iso(_at(0)),
            "estimated_start": _iso(_at(1)),
            "check_in_time": None,
            "actual_start": None,
            "actual_end": None,
            "requeue_count": 0,
            "student_id": student["id"],
            "student_full_name": "Ayesha View",
            "student_registration_number": "FA23-BCS-Q7-VIEW-A",
            "student_email": "student.view-a.q7@vivaflow.dev",
        }
        second = body["slots"][1]
        assert second["status"] == "open"
        assert second["student_id"] is None
        assert second["student_full_name"] is None
        assert second["student_registration_number"] is None
        assert second["student_email"] is None

    second_lane = env["second_ta"]["lane"]
    other_lane = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{second_lane['id']}/queue",
        headers=env["ta_headers"],
    )
    assert_error_envelope(other_lane, 404, "lane_not_found")
    second_ta_own = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{second_lane['id']}/queue",
        headers=env["second_ta"]["headers"],
    )
    assert second_ta_own.status_code == 200, second_ta_own.text
    assert second_ta_own.json()["ta_full_name"] == "TA two"
    second_ta_other = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=env["second_ta"]["headers"],
    )
    assert_error_envelope(second_ta_other, 404, "lane_not_found")
    owner_other_lane = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{second_lane['id']}/queue",
        headers=env["instructor_headers"],
    )
    assert owner_other_lane.status_code == 200, owner_other_lane.text

    other_instructor_token = None
    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q7-B",
        email="imran.q7@vivaflow.dev",
        password="other-instructor-pass",
    )
    other_instructor_token = login_token(
        client, "imran.q7@vivaflow.dev", "other-instructor-pass"
    )
    other_instructor_headers = auth_headers(other_instructor_token)
    other_instructor = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=other_instructor_headers,
    )
    assert_error_envelope(other_instructor, 404, "session_not_found")

    student_attempt = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=student_headers,
    )
    assert_error_envelope(student_attempt, 403, "forbidden")
    unauth = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue"
    )
    assert_error_envelope(unauth, 401, "not_authenticated")
    missing_session = client.get(
        f"/api/v1/sessions/999999/lanes/{env['lane_id']}/queue",
        headers=env["instructor_headers"],
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_lane = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/999999/queue",
        headers=env["instructor_headers"],
    )
    assert_error_envelope(missing_lane, 404, "lane_not_found")


def test_live_queue_reads_require_active_session(client, clock) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register_student(client, "gate-open")
    _book(client, env["session_id"], env["slots"][0]["id"], student_headers)
    queue_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue"
    )
    events_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events"
    )
    live_url = f"/api/v1/sessions/{env['session_id']}/me/live"

    for url, headers in (
        (queue_url, env["instructor_headers"]),
        (queue_url, env["ta_headers"]),
        (events_url, env["instructor_headers"]),
        (live_url, student_headers),
    ):
        response = client.get(url, headers=headers)
        assert_error_envelope(response, 409, "session_not_active")

    draft = client.post(
        "/api/v1/sessions",
        headers=env["instructor_headers"],
        json=session_payload(
            title="Draft queue read",
            start_time=_iso(_at(0)),
            end_time=_iso(_at(30)),
            submission_deadline=_iso(_at(-60)),
        ),
    )
    assert draft.status_code == 201, draft.text
    draft_lane = client.post(
        f"/api/v1/sessions/{draft.json()['id']}/lanes",
        headers=env["instructor_headers"],
        json={"ta_id": env["ta_id"]},
    )
    assert draft_lane.status_code == 201, draft_lane.text
    draft_queue = client.get(
        f"/api/v1/sessions/{draft.json()['id']}/lanes/{draft_lane.json()['id']}/queue",
        headers=env["instructor_headers"],
    )
    assert_error_envelope(draft_queue, 409, "session_not_active")


def test_completed_session_queue_reads_are_rejected_without_mutating(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=15)
    _, student_headers = _register_student(client, "gate-completed")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    marked = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Absent"},
    )
    assert marked.status_code == 200, marked.text
    clock.current = _at(2)
    completed = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text

    before_session = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    ).json()
    before_slot = next(
        slot for slot in before_session["slots"] if slot["id"] == slot_id
    )
    queue_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue"
    )
    events_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events"
    )
    live_url = f"/api/v1/sessions/{env['session_id']}/me/live"

    clock.current = _at(30)
    for url, headers in (
        (queue_url, env["instructor_headers"]),
        (events_url, env["ta_headers"]),
        (live_url, student_headers),
    ):
        response = client.get(url, headers=headers)
        assert_error_envelope(response, 409, "session_not_active")

    after_session = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    ).json()
    after_slot = next(
        slot for slot in after_session["slots"] if slot["id"] == slot_id
    )
    assert after_session["status"] == "completed"
    assert after_session["updated_at"] == before_session["updated_at"]
    assert after_slot["estimated_start"] == before_slot["estimated_start"]
    assert after_slot["updated_at"] == before_slot["updated_at"]


def test_student_live_view_shows_own_position_and_no_peer_data(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(
        client, "live-a", full_name="Private Ayesha"
    )
    peer_b, peer_b_headers = _register_student(
        client, "live-b", full_name="Peer Bilal Secret"
    )
    _, peer_c_headers = _register_student(
        client, "live-c", full_name="Peer Chanda Secret"
    )
    _book(client, env["session_id"], env["slots"][1]["id"], student_a_headers)
    _book(client, env["session_id"], env["slots"][2]["id"], peer_b_headers)
    _book(client, env["session_id"], env["slots"][3]["id"], peer_c_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    url = f"/api/v1/sessions/{env['session_id']}/me/live"
    response = client.get(url, headers=student_a_headers)
    assert response.status_code == 200, response.text
    body = response.json()
    assert set(body) == {
        "session_id",
        "lane_id",
        "position",
        "estimated_start",
        "slot_in_progress",
        "current_projected_end",
        "on_break",
        "break_ends_at",
        "break_status",
        "pending_break_ends_at",
        "slot",
    }
    assert body["session_id"] == env["session_id"]
    assert body["lane_id"] == env["lane_id"]
    assert body["position"] == 1
    assert body["estimated_start"] == _iso(_at(15))
    assert body["slot_in_progress"] is False
    assert body["current_projected_end"] is None
    assert body["on_break"] is False
    assert body["break_ends_at"] is None
    assert body["slot"] == {
        "id": env["slots"][1]["id"],
        "lane_id": env["lane_id"],
        "slot_number": 2,
        "queue_position": 2,
        "status": "waiting",
        "scheduled_start": _iso(_at(15)),
        "estimated_start": _iso(_at(15)),
        "check_in_time": None,
        "actual_start": None,
        "actual_end": None,
        "requeue_count": 0,
    }
    serialized = response.text
    for hidden in (
        "Peer Bilal Secret",
        "Peer Chanda Secret",
        "Peer Chanda",
        str(peer_b["id"]),
        str(peer_b["email"]),
        peer_b["registration_number"],
        "student_id",
        "student_email",
        "student_full_name",
        "student_registration_number",
        "slots",
        "scores",
        "feedback",
    ):
        assert hidden not in serialized

    outsider, outsider_headers = _register_student(client, "live-none")
    no_booking = client.get(url, headers=outsider_headers)
    assert_error_envelope(no_booking, 404, "slot_not_booked")
    missing_session = client.get(
        "/api/v1/sessions/999999/me/live", headers=outsider_headers
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    unauth = client.get(url)
    assert_error_envelope(unauth, 401, "not_authenticated")
    for headers in (env["ta_headers"], env["instructor_headers"]):
        staff_attempt = client.get(url, headers=headers)
        assert_error_envelope(staff_attempt, 403, "forbidden")

    peer_b_view = client.get(url, headers=peer_b_headers)
    assert peer_b_view.status_code == 200, peer_b_view.text
    peer_body = peer_b_view.json()
    assert peer_body["position"] == 2
    assert peer_body["slot"]["id"] == env["slots"][2]["id"]
    assert "Private Ayesha" not in peer_b_view.text
    assert student_a["id"] != peer_b["id"]


def _start(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/start",
        headers=headers,
    )


def test_start_marks_in_progress_and_records_event_with_projection(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(client, "start-a")
    _, student_b_headers = _register_student(client, "start-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], first_slot_id, student_a_headers
        ).status_code
        == 200
    )
    clock.current = _at(2)
    response = _start(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == first_slot_id
    assert body["student_id"] == student_a["id"]
    assert body["status"] == "in_progress"
    assert body["check_in_time"] == _iso(_at(1))
    assert body["actual_start"] == _iso(_at(2))
    assert body["actual_end"] is None

    queue = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=env["instructor_headers"],
    )
    assert queue.status_code == 200, queue.text
    queue_body = queue.json()
    assert queue_body["in_progress_slot_id"] == first_slot_id
    assert queue_body["current_projected_end"] == _iso(_at(17))
    assert queue_body["next_unresolved_slot_id"] == first_slot_id
    assert queue_body["slots"][0]["status"] == "in_progress"
    assert queue_body["slots"][1]["estimated_start"] == _iso(_at(17))

    live = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_a_headers,
    )
    assert live.status_code == 200, live.text
    live_body = live.json()
    assert live_body["slot_in_progress"] is True
    assert live_body["current_projected_end"] == _iso(_at(17))
    assert live_body["position"] == 1
    assert live_body["slot"]["status"] == "in_progress"
    assert live_body["slot"]["actual_start"] == _iso(_at(2))

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["ta_headers"],
    )
    assert events.status_code == 200, events.text
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events.json()
    ] == [
        ("check_in", student_a["id"], _iso(_at(1))),
        ("start", env["ta_id"], _iso(_at(2))),
    ]
    assert all(event["slot_id"] == first_slot_id for event in events.json())


def test_start_guards_unchecked_not_next_in_progress_non_active_and_scope(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    student_a, student_a_headers = _register_student(client, "startguard-a")
    _, student_b_headers = _register_student(client, "startguard-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)

    open_attempt = _start(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(open_attempt, 409, "session_not_active")

    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    unchecked = _start(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(unchecked, 409, "slot_not_checked_in")

    assert (
        _check_in(
            client, env["session_id"], second_slot_id, student_b_headers
        ).status_code
        == 200
    )
    not_next = _start(
        client, env["session_id"], second_slot_id, env["ta_headers"]
    )
    error = assert_error_envelope(not_next, 409, "slot_not_next")
    assert error["details"] == {"blocking_slot_id": first_slot_id}

    unauth = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{first_slot_id}/start"
    )
    assert_error_envelope(unauth, 401, "not_authenticated")
    student_attempt = _start(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert_error_envelope(student_attempt, 403, "forbidden")
    other_ta = _start(
        client, env["session_id"], first_slot_id, env["second_ta"]["headers"]
    )
    assert_error_envelope(other_ta, 404, "lane_not_found")

    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q7-B",
        email="imran.q7@vivaflow.dev",
        password="other-instructor-pass",
    )
    other_instructor_headers = auth_headers(
        login_token(client, "imran.q7@vivaflow.dev", "other-instructor-pass")
    )
    other_instructor = _start(
        client, env["session_id"], first_slot_id, other_instructor_headers
    )
    assert_error_envelope(other_instructor, 404, "session_not_found")
    missing_session = _start(
        client, 999999, first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_slot = _start(client, env["session_id"], 999999, env["ta_headers"])
    assert_error_envelope(missing_slot, 404, "slot_not_found")

    clock.current = _at(2)
    checked_in = _check_in(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert checked_in.status_code == 200, checked_in.text
    started = _start(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert started.status_code == 200, started.text
    in_progress_attempt = _start(
        client, env["session_id"], second_slot_id, env["ta_headers"]
    )
    assert_error_envelope(in_progress_attempt, 409, "slot_in_progress")
    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["ta_headers"],
    )
    assert [event["event_type"] for event in events.json()] == [
        "check_in",
        "check_in",
        "start",
    ]


def _complete(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
):
    kwargs: dict[str, Any] = {"headers": headers}
    criterion_id = _RUBRIC_CRITERION_IDS.get(session_id)
    if criterion_id is not None:
        kwargs["json"] = {
            "criterion_scores": [
                {"criterion_id": criterion_id, "awarded_score": 10}
            ],
            "feedback_notes": "Queue test evaluation",
        }
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/complete",
        **kwargs,
    )


def test_complete_marks_completed_recalculates_and_records_event(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(client, "complete-a")
    student_b, student_b_headers = _register_student(client, "complete-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], first_slot_id, student_a_headers
        ).status_code
        == 200
    )
    clock.current = _at(2)
    assert (
        _start(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )
    clock.current = _at(20)
    response = _complete(
        client, env["session_id"], first_slot_id, env["instructor_headers"]
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == first_slot_id
    assert body["status"] == "completed"
    assert body["actual_start"] == _iso(_at(2))
    assert body["actual_end"] == _iso(_at(20))

    queue = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=env["ta_headers"],
    )
    assert queue.status_code == 200, queue.text
    queue_body = queue.json()
    assert queue_body["in_progress_slot_id"] is None
    assert queue_body["next_unresolved_slot_id"] == second_slot_id
    assert queue_body["slots"][0]["status"] == "completed"
    assert queue_body["slots"][1]["estimated_start"] == _iso(_at(20))

    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    live_b_body = live_b.json()
    assert live_b_body["position"] == 1
    assert live_b_body["slot_in_progress"] is False
    assert live_b_body["current_projected_end"] is None
    assert live_b_body["estimated_start"] == _iso(_at(20))
    live_a = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_a_headers,
    )
    assert live_a.status_code == 200, live_a.text
    assert live_a.json()["position"] is None
    assert live_a.json()["slot"]["status"] == "completed"

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert events.status_code == 200, events.text
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events.json()
    ] == [
        ("check_in", student_a["id"], _iso(_at(1))),
        ("start", env["ta_id"], _iso(_at(2))),
        ("complete", env["instructor_id"], _iso(_at(20))),
    ]


def test_owner_instructor_can_start_and_complete_in_own_lane(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register_student(client, "owner-op")
    first_slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], first_slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], first_slot_id, student_headers
        ).status_code
        == 200
    )
    clock.current = _at(2)
    started = _start(
        client, env["session_id"], first_slot_id, env["instructor_headers"]
    )
    assert started.status_code == 200, started.text
    assert started.json()["status"] == "in_progress"
    clock.current = _at(18)
    completed = _complete(
        client, env["session_id"], first_slot_id, env["instructor_headers"]
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["actual_end"] == _iso(_at(18))


def test_complete_guards_and_scope(client, clock) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    _, student_a_headers = _register_student(client, "completeguard-a")
    _, student_b_headers = _register_student(client, "completeguard-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)

    open_attempt = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(open_attempt, 409, "session_not_active")

    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    waiting_attempt = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(waiting_attempt, 409, "slot_not_in_progress")

    assert (
        _check_in(
            client, env["session_id"], first_slot_id, student_a_headers
        ).status_code
        == 200
    )
    clock.current = _at(2)
    assert (
        _start(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )
    clock.current = _at(3)

    unauth = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{first_slot_id}/complete"
    )
    assert_error_envelope(unauth, 401, "not_authenticated")
    student_attempt = _complete(
        client, env["session_id"], first_slot_id, student_a_headers
    )
    assert_error_envelope(student_attempt, 403, "forbidden")
    other_ta = _complete(
        client, env["session_id"], first_slot_id, env["second_ta"]["headers"]
    )
    assert_error_envelope(other_ta, 404, "lane_not_found")

    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q7-B",
        email="imran.q7@vivaflow.dev",
        password="other-instructor-pass",
    )
    other_instructor_headers = auth_headers(
        login_token(client, "imran.q7@vivaflow.dev", "other-instructor-pass")
    )
    other_instructor = _complete(
        client, env["session_id"], first_slot_id, other_instructor_headers
    )
    assert_error_envelope(other_instructor, 404, "session_not_found")
    missing_session = _complete(
        client, 999999, first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_slot = _complete(
        client, env["session_id"], 999999, env["ta_headers"]
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")
    not_in_progress = _complete(
        client, env["session_id"], second_slot_id, env["ta_headers"]
    )
    assert_error_envelope(not_in_progress, 409, "slot_not_in_progress")

    completed = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    repeat = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert_error_envelope(repeat, 409, "slot_not_in_progress")

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["ta_headers"],
    )
    assert [event["event_type"] for event in events.json()] == [
        "check_in",
        "start",
        "complete",
    ]
    assert events.json()[-1]["actor_id"] == env["ta_id"]


def _lane_queue(client, env, headers=None) -> dict:
    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=headers or env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _eta_map(queue_body: dict) -> dict[int, str | None]:
    return {
        slot["id"]: slot["estimated_start"] for slot in queue_body["slots"]
    }


def test_ripple_overrun_pushes_downstream_waiting_etas_and_recalculates(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, grace_minutes=60)
    _, student_a_headers = _register_student(client, "ripple-over-a")
    student_b, student_b_headers = _register_student(client, "ripple-over-b")
    _, student_c_headers = _register_student(client, "ripple-over-c")
    _, student_d_headers = _register_student(client, "ripple-over-d")
    slot_ids = [slot["id"] for slot in env["slots"]]
    for slot_id, headers in zip(
        slot_ids,
        (
            student_a_headers,
            student_b_headers,
            student_c_headers,
            student_d_headers,
        ),
        strict=True,
    ):
        _book(client, env["session_id"], slot_id, headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], slot_ids[0], student_a_headers
        ).status_code
        == 200
    )
    after_check_in = _lane_queue(client, env)
    assert _eta_map(after_check_in) == {
        slot_ids[0]: _iso(_at(1)),
        slot_ids[1]: _iso(_at(16)),
        slot_ids[2]: _iso(_at(31)),
        slot_ids[3]: _iso(_at(46)),
    }

    clock.current = _at(2)
    assert (
        _start(
            client, env["session_id"], slot_ids[0], env["ta_headers"]
        ).status_code
        == 200
    )
    after_start = _lane_queue(client, env)
    assert after_start["in_progress_slot_id"] == slot_ids[0]
    assert _eta_map(after_start) == {
        slot_ids[0]: _iso(_at(2)),
        slot_ids[1]: _iso(_at(17)),
        slot_ids[2]: _iso(_at(32)),
        slot_ids[3]: _iso(_at(47)),
    }

    clock.current = _at(25)
    assert (
        _complete(
            client, env["session_id"], slot_ids[0], env["ta_headers"]
        ).status_code
        == 200
    )
    persisted = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert persisted.status_code == 200, persisted.text
    persisted_by_id = {
        slot["id"]: slot for slot in persisted.json()["slots"]
    }
    assert {
        slot_id: persisted_by_id[slot_id]["estimated_start"]
        for slot_id in slot_ids
    } == {
        slot_ids[0]: _iso(_at(2)),
        slot_ids[1]: _iso(_at(25)),
        slot_ids[2]: _iso(_at(40)),
        slot_ids[3]: _iso(_at(55)),
    }

    after_complete = _lane_queue(client, env)
    assert after_complete["in_progress_slot_id"] is None
    assert after_complete["next_unresolved_slot_id"] == slot_ids[1]
    assert _eta_map(after_complete) == {
        slot_ids[0]: _iso(_at(2)),
        slot_ids[1]: _iso(_at(25)),
        slot_ids[2]: _iso(_at(40)),
        slot_ids[3]: _iso(_at(55)),
    }
    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    live_b_body = live_b.json()
    assert live_b_body["position"] == 1
    assert live_b_body["estimated_start"] == _iso(_at(25))
    assert live_b_body["slot_in_progress"] is False
    assert live_b_body["current_projected_end"] is None


def test_early_finish_pulls_forward_checked_in_but_keeps_waiting_floor(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a_headers = _register_student(client, "pull-a")[1]
    student_b, student_b_headers = _register_student(client, "pull-b")
    student_c, student_c_headers = _register_student(client, "pull-c")
    student_d, student_d_headers = _register_student(client, "pull-d")
    slot_ids = [slot["id"] for slot in env["slots"]]
    for slot_id, headers in zip(
        slot_ids,
        (
            student_a_headers,
            student_b_headers,
            student_c_headers,
            student_d_headers,
        ),
        strict=True,
    ):
        _book(client, env["session_id"], slot_id, headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(0)

    for slot_id, headers in (
        (slot_ids[0], student_a_headers),
        (slot_ids[1], student_b_headers),
        (slot_ids[2], student_c_headers),
    ):
        response = _check_in(client, env["session_id"], slot_id, headers)
        assert response.status_code == 200, response.text
    assert (
        _start(
            client, env["session_id"], slot_ids[0], env["ta_headers"]
        ).status_code
        == 200
    )

    clock.current = _at(5)
    assert (
        _complete(
            client, env["session_id"], slot_ids[0], env["ta_headers"]
        ).status_code
        == 200
    )
    queue = _lane_queue(client, env)
    assert _eta_map(queue) == {
        slot_ids[0]: _iso(_at(0)),
        slot_ids[1]: _iso(_at(5)),
        slot_ids[2]: _iso(_at(20)),
        slot_ids[3]: _iso(_at(45)),
    }

    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    assert live_b.json()["position"] == 1
    assert live_b.json()["estimated_start"] == _iso(_at(5))
    assert live_b.json()["slot"]["id"] == slot_ids[1]

    live_c = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_c_headers,
    )
    assert live_c.status_code == 200, live_c.text
    assert live_c.json()["position"] == 2
    assert live_c.json()["estimated_start"] == _iso(_at(20))
    assert live_c.json()["slot"]["id"] == slot_ids[2]

    live_d = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_d_headers,
    )
    assert live_d.status_code == 200, live_d.text
    assert live_d.json()["position"] == 3
    assert live_d.json()["estimated_start"] == _iso(_at(45))


def test_scheduled_break_absorbs_overrun(client, clock) -> None:
    env = _bootstrap_lane(
        client,
        clock,
        end_minutes=75,
        slot_duration_mins=15,
        breaks=[{"after_slot_number": 1, "duration_mins": 10}],
    )
    assert [slot["scheduled_start"] for slot in env["slots"]] == [
        _iso(_at(0)),
        _iso(_at(25)),
        _iso(_at(40)),
        _iso(_at(55)),
    ]
    student_a_headers = _register_student(client, "break-a")[1]
    student_b, student_b_headers = _register_student(client, "break-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(0)
    assert (
        _check_in(
            client, env["session_id"], first_slot_id, student_a_headers
        ).status_code
        == 200
    )
    assert (
        _start(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )
    clock.current = _at(20)
    assert (
        _complete(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )

    queue = _lane_queue(client, env)
    assert queue["slots"][1]["scheduled_start"] == _iso(_at(25))
    assert queue["slots"][1]["estimated_start"] == _iso(_at(25))
    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    assert live_b.json()["estimated_start"] == _iso(_at(25))
    assert live_b.json()["slot"]["scheduled_start"] == _iso(_at(25))


def test_in_progress_projection_tracks_now_and_persists_on_read(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a_headers = _register_student(client, "proj-a")[1]
    student_b, student_b_headers = _register_student(client, "proj-b")
    student_c_headers = _register_student(client, "proj-c")[1]
    slot_ids = [slot["id"] for slot in env["slots"]]
    for slot_id, headers in (
        (slot_ids[0], student_a_headers),
        (slot_ids[1], student_b_headers),
        (slot_ids[2], student_c_headers),
    ):
        _book(client, env["session_id"], slot_id, headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(0)
    assert (
        _check_in(
            client, env["session_id"], slot_ids[0], student_a_headers
        ).status_code
        == 200
    )
    assert (
        _start(
            client, env["session_id"], slot_ids[0], env["ta_headers"]
        ).status_code
        == 200
    )
    at_start = _lane_queue(client, env)
    assert at_start["in_progress_slot_id"] == slot_ids[0]
    assert _eta_map(at_start) == {
        slot_ids[0]: _iso(_at(0)),
        slot_ids[1]: _iso(_at(15)),
        slot_ids[2]: _iso(_at(30)),
        slot_ids[3]: _iso(_at(45)),
    }

    clock.current = _at(10)
    at_ten = _lane_queue(client, env)
    assert _eta_map(at_ten) == {
        slot_ids[0]: _iso(_at(0)),
        slot_ids[1]: _iso(_at(15)),
        slot_ids[2]: _iso(_at(30)),
        slot_ids[3]: _iso(_at(45)),
    }

    clock.current = _at(20)
    at_twenty = _lane_queue(client, env)
    assert at_twenty["in_progress_slot_id"] == slot_ids[0]
    assert _eta_map(at_twenty) == {
        slot_ids[0]: _iso(_at(0)),
        slot_ids[1]: _iso(_at(20)),
        slot_ids[2]: _iso(_at(35)),
        slot_ids[3]: _iso(_at(45)),
    }

    persisted = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert persisted.status_code == 200, persisted.text
    persisted_by_id = {
        slot["id"]: slot for slot in persisted.json()["slots"]
    }
    assert persisted_by_id[slot_ids[1]]["estimated_start"] == _iso(_at(20))
    assert persisted_by_id[slot_ids[2]]["estimated_start"] == _iso(_at(35))

    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    assert live_b.json()["slot_in_progress"] is True
    assert live_b.json()["current_projected_end"] == _iso(_at(20))
    assert live_b.json()["position"] == 2
    assert live_b.json()["estimated_start"] == _iso(_at(20))


def test_queue_events_are_scoped_to_assigned_staff_and_append_only(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    _, student_headers = _register_student(client, "events-scope")
    _book(client, env["session_id"], env["slots"][0]["id"], student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], env["slots"][0]["id"], student_headers
        ).status_code
        == 200
    )
    events_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events"
    )

    assert client.get(events_url, headers=env["instructor_headers"]).status_code == 200
    assert client.get(events_url, headers=env["ta_headers"]).status_code == 200
    other_ta = client.get(events_url, headers=env["second_ta"]["headers"])
    assert_error_envelope(other_ta, 404, "lane_not_found")

    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q7-B",
        email="imran.q7@vivaflow.dev",
        password="other-instructor-pass",
    )
    other_instructor_headers = auth_headers(
        login_token(client, "imran.q7@vivaflow.dev", "other-instructor-pass")
    )
    other_instructor = client.get(
        events_url, headers=other_instructor_headers
    )
    assert_error_envelope(other_instructor, 404, "session_not_found")
    student_attempt = client.get(events_url, headers=student_headers)
    assert_error_envelope(student_attempt, 403, "forbidden")
    unauth = client.get(events_url)
    assert_error_envelope(unauth, 401, "not_authenticated")

    scoped_events = client.get(
        events_url, headers=env["ta_headers"]
    ).json()
    assert len(scoped_events) == 1
    assert scoped_events[0]["event_type"] == "check_in"
    put = client.put(
        events_url, headers=env["instructor_headers"], json={"event_type": "complete"}
    )
    assert_error_envelope(put, 405, "method_not_allowed")
    get_one_delete = client.delete(
        f"{events_url}/{scoped_events[0]['id']}",
        headers=env["instructor_headers"],
    )
    assert get_one_delete.status_code == 404


def test_requeued_waiting_slot_can_check_in(client, clock) -> None:
    env = _bootstrap_lane(client, clock)
    student, student_headers = _register_student(client, "requeued-checkin")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    with SessionLocal() as db:
        slot = db.scalar(select(Slot).where(Slot.id == slot_id))
        assert slot is not None
        slot.requeue_count = 1
        db.commit()
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    response = _check_in(
        client, env["session_id"], slot_id, student_headers
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "checked_in"
    assert body["requeue_count"] == 1
    assert body["check_in_time"] == _iso(_at(1))


def test_terminal_no_show_slot_is_removed_from_projection_and_position(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(client, "noshow-a")
    _, student_b_headers = _register_student(client, "noshow-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    with SessionLocal() as db:
        slot = db.scalar(select(Slot).where(Slot.id == first_slot_id))
        assert slot is not None
        slot.status = "no_show"
        db.commit()

    clock.current = _at(20)
    queue = _lane_queue(client, env)
    assert queue["next_unresolved_slot_id"] == second_slot_id
    assert queue["slots"][0]["status"] == "no_show"
    assert queue["slots"][0]["estimated_start"] is None
    assert queue["slots"][1]["estimated_start"] == _iso(_at(20))

    live_b = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_b_headers,
    )
    assert live_b.status_code == 200, live_b.text
    assert live_b.json()["position"] == 1
    assert live_b.json()["estimated_start"] == _iso(_at(20))
    live_a = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_a_headers,
    )
    assert live_a.status_code == 200, live_a.text
    assert live_a.json()["position"] is None
    assert live_a.json()["slot"]["status"] == "no_show"
    assert live_a.json()["estimated_start"] is None


def test_concurrent_start_of_same_slot_has_exactly_one_winner(
    client, app, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register_student(client, "start-race")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)
    assert (
        _check_in(
            client, env["session_id"], slot_id, student_headers
        ).status_code
        == 200
    )
    clock.current = _at(2)
    barrier = threading.Barrier(2)
    url = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/start"

    def attempt():
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.post(url, headers=env["ta_headers"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: attempt(), range(2)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409]
    loser = next(response for response in responses if response.status_code == 409)
    assert_error_envelope(loser, 409, "slot_in_progress")
    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    ).json()
    assert [event["event_type"] for event in events] == ["check_in", "start"]
