from datetime import datetime, timedelta, timezone
from typing import Any

import pytest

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


def _provision_instructor(
    client, clock, *, email: str = "instructor.q8@vivaflow.dev"
):
    instructor_id = provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-Q8",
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
    email = f"ta.{suffix}.q8@vivaflow.dev"
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=full_name or f"TA {suffix}",
        registration_number=f"STAFF-TA-Q8-{suffix.upper()}",
        email=email,
        password="ta-password-123",
    )
    token = login_token(client, email, "ta-password-123")
    return ta_id, auth_headers(token)


def _register_student(client, suffix: str, *, full_name: str | None = None):
    email = f"student.{suffix}.q8@vivaflow.dev"
    payload = {
        "full_name": full_name or f"Student {suffix}",
        "registration_number": f"FA23-BCS-Q8-{suffix.upper()}",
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


def _check_in(client, session_id: int, slot_id: int, headers):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/check-in",
        headers=headers,
    )


def _start(client, session_id: int, slot_id: int, headers):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/start",
        headers=headers,
    )


def _complete(client, session_id: int, slot_id: int, headers):
    kwargs: dict[str, Any] = {"headers": headers}
    criterion_id = _RUBRIC_CRITERION_IDS.get(session_id)
    if criterion_id is not None:
        kwargs["json"] = {
            "criterion_scores": [
                {"criterion_id": criterion_id, "awarded_score": 10}
            ],
            "feedback_notes": "Live break test evaluation",
        }
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/complete",
        **kwargs,
    )


def _post_live_break(
    client, session_id: int, lane_id: int, headers, json: dict | None = None
):
    return client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/live-breaks",
        headers=headers,
        json=json if json is not None else {"duration_mins": 10},
    )


def _end_live_break(client, session_id: int, lane_id: int, break_id: int, headers):
    return client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/live-breaks/{break_id}/end",
        headers=headers,
    )


def _cancel_live_break(client, session_id: int, lane_id: int, break_id: int, headers):
    return client.post(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/live-breaks/{break_id}/cancel",
        headers=headers,
    )


def _lane_queue(client, env, headers=None) -> dict:
    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=headers or env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _events(client, env, headers=None) -> list[dict]:
    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=headers or env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _live(client, session_id: int, headers) -> dict:
    response = client.get(
        f"/api/v1/sessions/{session_id}/me/live", headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_post_live_break_on_idle_lane_starts_now_blocks_start_and_pushes_etas(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    student_a, student_a_headers = _register_student(client, "idle-a")
    _, student_b_headers = _register_student(client, "idle-b")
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

    clock.current = _at(2)
    response = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 10, "note": "Short break"},
    )
    assert response.status_code == 201, response.text
    break_body = response.json()
    assert break_body["lane_id"] == env["lane_id"]
    assert break_body["break_type"] == "live"
    assert break_body["status"] == "active"
    assert break_body["duration_mins"] == 10
    assert break_body["actor_id"] == env["ta_id"]
    assert break_body["note"] == "Short break"
    assert break_body["starts_at"] == _iso(_at(2))
    assert break_body["ends_at"] == _iso(_at(12))

    blocked = _start(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    error = assert_error_envelope(blocked, 409, "lane_on_break")
    assert datetime.fromisoformat(error["details"]["break_ends_at"]) == _at(12)

    queue = _lane_queue(client, env)
    assert queue["on_break"] is True
    assert queue["break_ends_at"] == _iso(_at(12))
    assert queue["break_status"] == "active"
    assert queue["pending_break_ends_at"] is None
    assert queue["slots"][0]["estimated_start"] == _iso(_at(12))
    assert queue["slots"][1]["estimated_start"] == _iso(_at(27))

    live = _live(client, env["session_id"], student_a_headers)
    assert live["on_break"] is True
    assert live["break_ends_at"] == _iso(_at(12))
    assert live["break_status"] == "active"
    assert live["pending_break_ends_at"] is None
    assert live["estimated_start"] == _iso(_at(12))

    events = _events(client, env, env["ta_headers"])
    break_events = [
        event for event in events if event["event_type"].startswith("live_break")
    ]
    assert break_events == [
        {
            "id": break_events[0]["id"],
            "session_id": env["session_id"],
            "lane_id": env["lane_id"],
            "slot_id": None,
            "event_type": "live_break_start",
            "actor_id": env["ta_id"],
            "delta_minutes": 10,
            "reason": "Short break",
            "created_at": _iso(_at(2)),
        }
    ]


def test_live_break_posted_during_slot_is_pending_then_starts_at_actual_end(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_a_headers = _register_student(client, "pending-a")
    _, student_b_headers = _register_student(client, "pending-b")
    _, student_c_headers = _register_student(client, "pending-c")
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
    clock.current = _at(2)
    started = _start(
        client, env["session_id"], slot_ids[0], env["ta_headers"]
    )
    assert started.status_code == 200, started.text

    clock.current = _at(5)
    response = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 10, "note": "After viva"},
    )
    assert response.status_code == 201, response.text
    break_body = response.json()
    assert break_body["status"] == "pending"
    assert break_body["starts_at"] is None
    assert break_body["ends_at"] is None
    assert break_body["duration_mins"] == 10
    assert break_body["actor_id"] == env["ta_id"]
    assert break_body["note"] == "After viva"

    pending_queue = _lane_queue(client, env)
    assert pending_queue["in_progress_slot_id"] == slot_ids[0]
    assert pending_queue["current_projected_end"] == _iso(_at(17))
    assert pending_queue["on_break"] is False
    assert pending_queue["break_ends_at"] is None
    assert pending_queue["break_status"] == "pending"
    assert pending_queue["pending_break_ends_at"] == _iso(_at(27))
    assert pending_queue["slots"][1]["estimated_start"] == _iso(_at(27))
    assert pending_queue["slots"][2]["estimated_start"] == _iso(_at(42))

    pending_live = _live(client, env["session_id"], student_b_headers)
    assert pending_live["position"] == 2
    assert pending_live["slot_in_progress"] is True
    assert pending_live["on_break"] is False
    assert pending_live["break_status"] == "pending"
    assert pending_live["pending_break_ends_at"] == _iso(_at(27))
    assert pending_live["estimated_start"] == _iso(_at(27))

    events_after_post = _events(client, env)
    assert [
        event["event_type"] for event in events_after_post
    ] == ["check_in", "start"]

    clock.current = _at(20)
    completed = _complete(
        client, env["session_id"], slot_ids[0], env["ta_headers"]
    )
    assert completed.status_code == 200, completed.text

    active_queue = _lane_queue(client, env)
    assert active_queue["in_progress_slot_id"] is None
    assert active_queue["on_break"] is True
    assert active_queue["break_ends_at"] == _iso(_at(30))
    assert active_queue["break_status"] == "active"
    assert active_queue["pending_break_ends_at"] is None
    assert active_queue["slots"][1]["estimated_start"] == _iso(_at(30))
    assert active_queue["slots"][2]["estimated_start"] == _iso(_at(45))

    active_live = _live(client, env["session_id"], student_b_headers)
    assert active_live["on_break"] is True
    assert active_live["break_ends_at"] == _iso(_at(30))
    assert active_live["break_status"] == "active"
    assert active_live["estimated_start"] == _iso(_at(30))
    assert active_live["slot_in_progress"] is False

    events = _events(client, env)
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events
    ] == [
        ("check_in", events[0]["actor_id"], _iso(_at(0))),
        ("start", env["ta_id"], _iso(_at(2))),
        ("complete", env["ta_id"], _iso(_at(20))),
        ("live_break_start", env["ta_id"], _iso(_at(20))),
    ]
    start_event = events[-1]
    assert start_event["slot_id"] is None
    assert start_event["delta_minutes"] == 10
    assert start_event["reason"] == "After viva"


def test_live_break_keeps_waiting_booked_floor_when_it_ends_before_booking(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register_student(client, "floor")
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], second_slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(2)
    response = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["instructor_headers"],
        {"duration_mins": 5},
    )
    assert response.status_code == 201, response.text
    assert response.json()["ends_at"] == _iso(_at(7))

    queue = _lane_queue(client, env)
    assert queue["on_break"] is True
    assert queue["break_ends_at"] == _iso(_at(7))
    assert queue["slots"][1]["scheduled_start"] == _iso(_at(15))
    assert queue["slots"][1]["estimated_start"] == _iso(_at(15))

    live = _live(client, env["session_id"], student_headers)
    assert live["on_break"] is True
    assert live["break_ends_at"] == _iso(_at(7))
    assert live["estimated_start"] == _iso(_at(15))

    clock.current = _at(8)
    expired = _lane_queue(client, env)
    assert expired["on_break"] is False
    assert expired["break_ends_at"] is None
    assert expired["break_status"] is None
    assert expired["pending_break_ends_at"] is None
    assert expired["slots"][1]["estimated_start"] == _iso(_at(15))

    expired_live = _live(client, env["session_id"], student_headers)
    assert expired_live["on_break"] is False
    assert expired_live["break_status"] is None

    events = _events(client, env)
    assert [
        event["event_type"] for event in events
    ] == ["live_break_start", "live_break_end"]
    assert events[1]["actor_id"] is None
    assert events[1]["created_at"] == _iso(_at(7))


def test_natural_live_break_expiry_records_one_system_event_across_repeated_reads(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(2)
    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 5, "note": "Short break"},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["ends_at"] == _iso(_at(7))

    # The lazy read discovers the expiry well after the Break ended; the
    # event timestamp still reflects the Break end, not the read time.
    clock.current = _at(20)
    first_read = _lane_queue(client, env)
    assert first_read["on_break"] is False
    assert first_read["break_status"] is None
    second_read = _lane_queue(client, env)
    assert second_read["on_break"] is False
    clock.current = _at(25)
    _lane_queue(client, env)

    events = _events(client, env)
    assert [
        (
            event["event_type"],
            event["actor_id"],
            event["created_at"],
            event["delta_minutes"],
            event["reason"],
            event["slot_id"],
        )
        for event in events
    ] == [
        (
            "live_break_start",
            env["ta_id"],
            _iso(_at(2)),
            5,
            "Short break",
            None,
        ),
        ("live_break_end", None, _iso(_at(7)), 5, "Short break", None),
    ]


def test_early_end_of_active_live_break_pulls_etas_back_and_records_event(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_a_headers = _register_student(client, "early-a")
    _, student_b_headers = _register_student(client, "early-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_a_headers)
    _book(client, env["session_id"], second_slot_id, student_b_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(2)
    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 30, "note": "Long pause"},
    )
    assert posted.status_code == 201, posted.text
    break_id = posted.json()["id"]
    pushed = _lane_queue(client, env)
    assert pushed["slots"][0]["estimated_start"] == _iso(_at(32))
    assert pushed["slots"][1]["estimated_start"] == _iso(_at(47))

    clock.current = _at(5)
    ended = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        break_id,
        env["instructor_headers"],
    )
    assert ended.status_code == 200, ended.text
    ended_body = ended.json()
    assert ended_body["id"] == break_id
    assert ended_body["status"] == "ended"
    assert ended_body["starts_at"] == _iso(_at(2))
    assert ended_body["ends_at"] == _iso(_at(5))
    assert ended_body["duration_mins"] == 30
    assert ended_body["note"] == "Long pause"

    recovered = _lane_queue(client, env)
    assert recovered["on_break"] is False
    assert recovered["break_ends_at"] is None
    assert recovered["break_status"] is None
    assert recovered["pending_break_ends_at"] is None
    assert recovered["slots"][0]["estimated_start"] == _iso(_at(5))
    assert recovered["slots"][1]["estimated_start"] == _iso(_at(20))

    live_b = _live(client, env["session_id"], student_b_headers)
    assert live_b["on_break"] is False
    assert live_b["break_status"] is None
    assert live_b["estimated_start"] == _iso(_at(20))

    events = _events(client, env)
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events
    ] == [
        ("live_break_start", env["ta_id"], _iso(_at(2))),
        ("live_break_end", env["instructor_id"], _iso(_at(5))),
    ]
    assert events[0]["delta_minutes"] == 30
    assert events[0]["reason"] == "Long pause"
    assert events[1]["delta_minutes"] == 30
    assert events[1]["reason"] == "Long pause"
    assert all(event["slot_id"] is None for event in events)


def test_cancel_pending_live_break_before_slot_end_recalculates_etas(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_a_headers = _register_student(client, "cancelpend-a")
    _, student_b_headers = _register_student(client, "cancelpend-b")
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
    clock.current = _at(2)
    assert (
        _start(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )

    clock.current = _at(5)
    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 20, "note": "Maybe later"},
    )
    assert posted.status_code == 201, posted.text
    break_id = posted.json()["id"]
    assert posted.json()["status"] == "pending"
    queued = _lane_queue(client, env)
    assert queued["break_status"] == "pending"
    assert queued["pending_break_ends_at"] == _iso(_at(37))
    assert queued["slots"][1]["estimated_start"] == _iso(_at(37))

    clock.current = _at(6)
    cancelled = _cancel_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        break_id,
        env["ta_headers"],
    )
    assert cancelled.status_code == 200, cancelled.text
    cancelled_body = cancelled.json()
    assert cancelled_body["status"] == "cancelled"
    assert cancelled_body["starts_at"] is None
    assert cancelled_body["ends_at"] is None
    assert cancelled_body["duration_mins"] == 20
    assert cancelled_body["note"] == "Maybe later"

    recovered = _lane_queue(client, env)
    assert recovered["on_break"] is False
    assert recovered["break_ends_at"] is None
    assert recovered["break_status"] is None
    assert recovered["pending_break_ends_at"] is None
    assert recovered["in_progress_slot_id"] == first_slot_id
    assert recovered["slots"][1]["estimated_start"] == _iso(_at(17))

    live_b = _live(client, env["session_id"], student_b_headers)
    assert live_b["on_break"] is False
    assert live_b["break_status"] is None
    assert live_b["pending_break_ends_at"] is None
    assert live_b["estimated_start"] == _iso(_at(17))

    events = _events(client, env)
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events
    ] == [
        ("check_in", events[0]["actor_id"], _iso(_at(0))),
        ("start", env["ta_id"], _iso(_at(2))),
        ("live_break_cancel", env["ta_id"], _iso(_at(6))),
    ]
    assert events[-1]["delta_minutes"] == 20
    assert events[-1]["reason"] == "Maybe later"
    assert events[-1]["slot_id"] is None


def _other_instructor_headers(client, clock):
    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q8-B",
        email="imran.q8@vivaflow.dev",
        password="other-instructor-pass",
    )
    return auth_headers(
        login_token(client, "imran.q8@vivaflow.dev", "other-instructor-pass")
    )


def test_live_break_permissions_lifecycle_and_closed_guards(client, clock) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    _, student_headers = _register_student(client, "perm")
    other_instructor_headers = _other_instructor_headers(client, clock)
    lane_url = f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}"

    open_post = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
    )
    assert_error_envelope(open_post, 409, "session_not_active")

    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    post_url = f"{lane_url}/live-breaks"
    unauth = client.post(post_url, json={"duration_mins": 5})
    assert_error_envelope(unauth, 401, "not_authenticated")
    student_post = _post_live_break(
        client, env["session_id"], env["lane_id"], student_headers
    )
    assert_error_envelope(student_post, 403, "forbidden")
    other_ta_post = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["second_ta"]["headers"],
    )
    assert_error_envelope(other_ta_post, 404, "lane_not_found")
    other_instructor_post = _post_live_break(
        client, env["session_id"], env["lane_id"], other_instructor_headers
    )
    assert_error_envelope(other_instructor_post, 404, "session_not_found")
    missing_session_post = _post_live_break(
        client, 999999, env["lane_id"], env["instructor_headers"]
    )
    assert_error_envelope(missing_session_post, 404, "session_not_found")
    missing_lane_post = _post_live_break(
        client, env["session_id"], 999999, env["instructor_headers"]
    )
    assert_error_envelope(missing_lane_post, 404, "lane_not_found")

    posted = _post_live_break(
        client, env["session_id"], env["lane_id"], env["ta_headers"]
    )
    assert posted.status_code == 201, posted.text
    break_id = posted.json()["id"]
    assert posted.json()["note"] is None
    assert posted.json()["status"] == "active"

    overlap = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["instructor_headers"],
        {"duration_mins": 20},
    )
    error = assert_error_envelope(overlap, 409, "live_break_already_exists")
    assert error["details"]["break_id"] == break_id
    assert error["details"]["status"] == "active"
    assert datetime.fromisoformat(error["details"]["break_ends_at"]) == _at(11)

    end_url = f"{lane_url}/live-breaks/{break_id}/end"
    cancel_url = f"{lane_url}/live-breaks/{break_id}/cancel"
    unauth_end = client.post(end_url)
    assert_error_envelope(unauth_end, 401, "not_authenticated")
    student_end = _end_live_break(
        client, env["session_id"], env["lane_id"], break_id, student_headers
    )
    assert_error_envelope(student_end, 403, "forbidden")
    other_ta_end = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        break_id,
        env["second_ta"]["headers"],
    )
    assert_error_envelope(other_ta_end, 404, "lane_not_found")
    other_instructor_end = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        break_id,
        other_instructor_headers,
    )
    assert_error_envelope(other_instructor_end, 404, "session_not_found")

    clock.current = _at(3)
    ended = _end_live_break(
        client, env["session_id"], env["lane_id"], break_id, env["ta_headers"]
    )
    assert ended.status_code == 200, ended.text
    assert ended.json()["status"] == "ended"
    assert ended.json()["ends_at"] == _iso(_at(3))

    clock.current = _at(4)
    end_again = _end_live_break(
        client, env["session_id"], env["lane_id"], break_id, env["ta_headers"]
    )
    assert_error_envelope(end_again, 409, "live_break_closed")
    cancel_ended = _cancel_live_break(
        client, env["session_id"], env["lane_id"], break_id, env["ta_headers"]
    )
    assert_error_envelope(cancel_ended, 409, "live_break_closed")
    missing_break = _end_live_break(
        client, env["session_id"], env["lane_id"], 999999, env["ta_headers"]
    )
    assert_error_envelope(missing_break, 404, "live_break_not_found")

    second_post = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["instructor_headers"],
        {"duration_mins": 5},
    )
    assert second_post.status_code == 201, second_post.text
    second_id = second_post.json()["id"]
    wrong_lane_end = _end_live_break(
        client,
        env["session_id"],
        env["second_ta"]["lane"]["id"],
        second_id,
        env["instructor_headers"],
    )
    assert_error_envelope(wrong_lane_end, 404, "live_break_not_found")

    clock.current = _at(5)
    cancelled = _cancel_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        second_id,
        env["ta_headers"],
    )
    assert cancelled.status_code == 200, cancelled.text
    cancelled_body = cancelled.json()
    assert cancelled_body["status"] == "cancelled"
    assert cancelled_body["starts_at"] == _iso(_at(4))
    assert cancelled_body["ends_at"] == _iso(_at(5))
    cancel_again = _cancel_live_break(
        client, env["session_id"], env["lane_id"], second_id, env["ta_headers"]
    )
    assert_error_envelope(cancel_again, 409, "live_break_closed")

    clock.current = _at(6)
    completed = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text
    post_completed = _post_live_break(
        client, env["session_id"], env["lane_id"], env["instructor_headers"]
    )
    assert_error_envelope(post_completed, 409, "session_not_active")
    end_completed = _end_live_break(
        client, env["session_id"], env["lane_id"], second_id, env["ta_headers"]
    )
    assert_error_envelope(end_completed, 409, "session_not_active")
    cancel_completed = _cancel_live_break(
        client, env["session_id"], env["lane_id"], second_id, env["ta_headers"]
    )
    assert_error_envelope(cancel_completed, 409, "session_not_active")


def test_live_break_overlap_pending_and_expired_break_allows_new_post(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_a_headers = _register_student(client, "overlap-a")
    _, student_b_headers = _register_student(client, "overlap-b")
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
    clock.current = _at(2)
    assert (
        _start(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        ).status_code
        == 200
    )

    clock.current = _at(5)
    pending_post = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 10},
    )
    assert pending_post.status_code == 201, pending_post.text
    first_break_id = pending_post.json()["id"]
    assert pending_post.json()["status"] == "pending"

    overlap = _post_live_break(
        client, env["session_id"], env["lane_id"], env["instructor_headers"]
    )
    error = assert_error_envelope(overlap, 409, "live_break_already_exists")
    assert error["details"]["break_id"] == first_break_id
    assert error["details"]["status"] == "pending"

    clock.current = _at(6)
    cancelled = _cancel_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        first_break_id,
        env["ta_headers"],
    )
    assert cancelled.status_code == 200, cancelled.text

    clock.current = _at(7)
    second_post = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 5},
    )
    assert second_post.status_code == 201, second_post.text
    second_break_id = second_post.json()["id"]
    assert second_post.json()["status"] == "pending"

    clock.current = _at(10)
    completed = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert completed.status_code == 200, completed.text
    queue = _lane_queue(client, env)
    assert queue["break_status"] == "active"
    assert queue["break_ends_at"] == _iso(_at(15))

    active_overlap = _post_live_break(
        client, env["session_id"], env["lane_id"], env["instructor_headers"]
    )
    assert_error_envelope(
        active_overlap, 409, "live_break_already_exists"
    )

    clock.current = _at(16)
    expired_then_new = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["instructor_headers"],
        {"duration_mins": 10},
    )
    assert expired_then_new.status_code == 201, expired_then_new.text
    new_break_id = expired_then_new.json()["id"]
    assert expired_then_new.json()["status"] == "active"
    assert expired_then_new.json()["starts_at"] == _iso(_at(16))
    assert expired_then_new.json()["ends_at"] == _iso(_at(26))

    old_end = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        second_break_id,
        env["instructor_headers"],
    )
    assert_error_envelope(old_end, 409, "live_break_closed")

    clock.current = _at(17)
    ended = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        new_break_id,
        env["instructor_headers"],
    )
    assert ended.status_code == 200, ended.text
    assert ended.json()["ends_at"] == _iso(_at(17))


def test_live_break_validation_and_scheduled_break_crud_stays_separate(
    client, clock
) -> None:
    env = _bootstrap_lane(
        client,
        clock,
        breaks=[{"after_slot_number": 1, "duration_mins": 5}],
    )
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(1)

    invalid_payloads = [
        {},
        {"duration_mins": 0},
        {"duration_mins": -1},
        {"duration_mins": 10, "extra": "nope"},
        {"duration_mins": 10, "note": "x" * 501},
    ]
    for payload in invalid_payloads:
        response = client.post(
            f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/live-breaks",
            headers=env["ta_headers"],
            json=payload,
        )
        assert_error_envelope(response, 422, "validation_error")

    session_view = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert session_view.status_code == 200, session_view.text
    lane_view = next(
        lane
        for lane in session_view.json()["lanes"]
        if lane["id"] == env["lane_id"]
    )
    scheduled_breaks = [
        lane_break
        for lane_break in lane_view["breaks"]
        if lane_break["break_type"] == "scheduled"
    ]
    assert len(scheduled_breaks) == 1
    scheduled_break_id = scheduled_breaks[0]["id"]

    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 5, "note": "   "},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["note"] is None
    live_break_id = posted.json()["id"]

    session_with_live = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert session_with_live.status_code == 200, session_with_live.text
    lane_with_live = next(
        lane
        for lane in session_with_live.json()["lanes"]
        if lane["id"] == env["lane_id"]
    )
    assert [item["id"] for item in lane_with_live["breaks"]] == [
        scheduled_break_id
    ]
    assert all(
        item["break_type"] == "scheduled"
        for item in lane_with_live["breaks"]
    )

    scheduled_id_as_live = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        scheduled_break_id,
        env["instructor_headers"],
    )
    assert_error_envelope(scheduled_id_as_live, 404, "live_break_not_found")

    patch_scheduled = client.patch(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/breaks/{scheduled_break_id}",
        headers=env["instructor_headers"],
        json={"duration_mins": 10},
    )
    assert_error_envelope(patch_scheduled, 409, "session_not_draft")
    delete_scheduled = client.delete(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/breaks/{scheduled_break_id}",
        headers=env["instructor_headers"],
    )
    assert_error_envelope(delete_scheduled, 409, "session_not_draft")

    clock.current = _at(2)
    ended = _end_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        live_break_id,
        env["instructor_headers"],
    )
    assert ended.status_code == 200, ended.text

    scheduler_view_after = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert scheduler_view_after.status_code == 200, scheduler_view_after.text
    assert any(
        lane_break["id"] == scheduled_break_id
        and lane_break["break_type"] == "scheduled"
        and lane_break["duration_mins"] == 5
        for lane in scheduler_view_after.json()["lanes"]
        for lane_break in lane["breaks"]
    )


def test_post_live_break_triggers_lazy_sweep_before_recording_break(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register_student(client, "sweep-post")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)
    clock.current = _at(6)

    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 10},
    )
    assert posted.status_code == 201, posted.text

    events = _events(client, env)
    assert [
        (event["event_type"], event["slot_id"], event["actor_id"])
        for event in events
    ] == [
        ("requeue", slot_id, None),
        ("live_break_start", None, env["ta_id"]),
    ]
    queue = _lane_queue(client, env)
    moved = next(slot for slot in queue["slots"] if slot["id"] == slot_id)
    assert moved["status"] == "waiting"
    assert moved["requeue_count"] == 1
    assert moved["queue_position"] == 4


@pytest.mark.parametrize("action", ["end", "cancel"])
def test_closing_live_break_triggers_lazy_sweep_before_recording_event(
    client, clock, action: str
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register_student(client, "sweep-close")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(1)
    posted = _post_live_break(
        client,
        env["session_id"],
        env["lane_id"],
        env["ta_headers"],
        {"duration_mins": 60},
    )
    assert posted.status_code == 201, posted.text
    break_id = posted.json()["id"]

    clock.current = _at(6)
    if action == "end":
        response = _end_live_break(
            client,
            env["session_id"],
            env["lane_id"],
            break_id,
            env["ta_headers"],
        )
    else:
        response = _cancel_live_break(
            client,
            env["session_id"],
            env["lane_id"],
            break_id,
            env["ta_headers"],
        )
    assert response.status_code == 200, response.text

    events = _events(client, env)
    assert [
        (event["event_type"], event["slot_id"], event["actor_id"])
        for event in events
    ] == [
        ("live_break_start", None, env["ta_id"]),
        ("requeue", slot_id, None),
        (f"live_break_{action}", None, env["ta_id"]),
    ]
    queue = _lane_queue(client, env)
    moved = next(slot for slot in queue["slots"] if slot["id"] == slot_id)
    assert moved["status"] == "waiting"
    assert moved["requeue_count"] == 1


@pytest.mark.parametrize(
    ("breaks", "label"),
    [
        (
            [
                {
                    "starts_at": _iso(_at(15)),
                    "ends_at": _iso(_at(25)),
                }
            ],
            "clock-window",
        ),
        (
            [{"after_slot_number": 1, "duration_mins": 10}],
            "after-slot",
        ),
    ],
)
def test_scheduled_break_blocks_start_and_pushes_checked_in_eta(
    client, clock, breaks: list[dict[str, Any]], label: str
) -> None:
    env = _bootstrap_lane(
        client,
        clock,
        end_minutes=60,
        slot_duration_mins=15,
        breaks=breaks,
    )
    assert env["slots"][0]["scheduled_start"] == _iso(_at(0))
    _, student_headers = _register_student(client, f"sched-{label}")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env["session_id"], env["instructor_headers"], clock)

    clock.current = _at(2)
    checked = _check_in(
        client, env["session_id"], slot_id, student_headers
    )
    assert checked.status_code == 200, checked.text

    clock.current = _at(17)
    assert _at(15) < clock.current < _at(25)
    queue = _lane_queue(client, env)
    slot = next(item for item in queue["slots"] if item["id"] == slot_id)
    assert slot["status"] == "checked_in"
    assert slot["estimated_start"] == _iso(_at(25))

    live = _live(client, env["session_id"], student_headers)
    assert live["estimated_start"] == _iso(_at(25))

    blocked = _start(client, env["session_id"], slot_id, env["ta_headers"])
    error = assert_error_envelope(blocked, 409, "lane_on_break")
    assert datetime.fromisoformat(error["details"]["break_ends_at"]) == _at(25)

    clock.current = _at(25)
    allowed = _start(client, env["session_id"], slot_id, env["ta_headers"])
    assert allowed.status_code == 200, allowed.text
    assert allowed.json()["status"] == "in_progress"
