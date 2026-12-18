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


def _bootstrap_lane(
    client,
    clock,
    *,
    start_minutes: int = 0,
    end_minutes: int = 60,
    slot_duration_mins: int = 15,
    grace_minutes: int = 5,
    requeue_window: int = 3,
    breaks: list[dict[str, Any]] | None = None,
    second_ta_suffix: str | None = None,
):
    clock.current = T0 - timedelta(minutes=5)
    instructor_email = "instructor.q9@vivaflow.dev"
    instructor_id = provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-Q9",
        email=instructor_email,
        password="instructor-pass",
    )
    instructor_headers = auth_headers(
        login_token(client, instructor_email, "instructor-pass")
    )
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name="TA one",
        registration_number="STAFF-TA-Q9-ONE",
        email="ta.one.q9@vivaflow.dev",
        password="ta-password-123",
    )
    ta_headers = auth_headers(
        login_token(client, "ta.one.q9@vivaflow.dev", "ta-password-123")
    )

    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(
            start_time=_iso(_at(start_minutes)),
            end_time=_iso(_at(end_minutes)),
            slot_duration_mins=slot_duration_mins,
            grace_minutes=grace_minutes,
            requeue_window=requeue_window,
            submission_deadline=_iso(_at(-60)),
        ),
    )
    assert response.status_code == 201, response.text
    session = response.json()
    session_id = session["id"]

    response = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=instructor_headers,
        json={"title": "Viva", "max_score": 10, "weight_percent": 100},
    )
    assert response.status_code == 201, response.text
    criterion_id = response.json()["id"]

    response = client.post(
        f"/api/v1/sessions/{session_id}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_id},
    )
    assert response.status_code == 201, response.text
    lane = response.json()

    for lane_break in breaks or []:
        response = client.post(
            f"/api/v1/sessions/{session_id}/lanes/{lane['id']}/breaks",
            headers=instructor_headers,
            json=lane_break,
        )
        assert response.status_code == 201, response.text

    second_ta = None
    if second_ta_suffix is not None:
        second_email = f"ta.{second_ta_suffix}.q9@vivaflow.dev"
        second_ta_id = provision_user(
            now=clock.now(),
            role="ta",
            full_name=f"TA {second_ta_suffix}",
            registration_number=f"STAFF-TA-Q9-{second_ta_suffix.upper()}",
            email=second_email,
            password="ta-password-123",
        )
        second_headers = auth_headers(
            login_token(client, second_email, "ta-password-123")
        )
        response = client.post(
            f"/api/v1/sessions/{session_id}/lanes",
            headers=instructor_headers,
            json={"ta_id": second_ta_id},
        )
        assert response.status_code == 201, response.text
        second_ta = {
            "id": second_ta_id,
            "headers": second_headers,
            "lane": response.json(),
        }

    response = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert response.status_code == 200, response.text
    published = response.json()
    slots = sorted(
        (slot for slot in published["slots"] if slot["lane_id"] == lane["id"]),
        key=lambda slot: slot["slot_number"],
    )
    return {
        "instructor_id": instructor_id,
        "instructor_headers": instructor_headers,
        "ta_id": ta_id,
        "ta_headers": ta_headers,
        "lane_id": lane["id"],
        "criterion_id": criterion_id,
        "session_id": session_id,
        "slots": slots,
        "second_ta": second_ta,
    }


def _register(client, suffix: str, *, full_name: str | None = None):
    email = f"student.{suffix}.q9@vivaflow.dev"
    user = register_student(
        client,
        full_name=full_name or f"Student {suffix}",
        registration_number=f"FA23-BCS-Q9-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _book(client, env, slot_id: int, headers: dict[str, str]) -> dict:
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/book",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _activate(client, env, clock, at: datetime | None = None) -> None:
    clock.current = at or T0
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/start",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text


def _queue(client, env, headers=None) -> dict:
    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue",
        headers=headers or env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _live(client, env, headers: dict[str, str]) -> dict:
    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=headers,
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


def test_grace_boundary_exactly_at_deadline_is_not_swept_then_later_is(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, grace_minutes=5)
    _, student_headers = _register(client, "grace")
    slot_a = env["slots"][0]
    slot_b = env["slots"][1]
    _book(client, env, slot_a["id"], student_headers)
    other, other_headers = _register(client, "grace-b")
    _book(client, env, slot_b["id"], other_headers)
    _activate(client, env, clock)

    # Exactly scheduled_start + grace is still within the grace window.
    clock.current = _at(5)
    queue = _queue(client, env)
    first = next(s for s in queue["slots"] if s["id"] == slot_a["id"])
    assert first["status"] == "waiting"
    assert first["requeue_count"] == 0
    assert _events(client, env) == []
    assert _live(client, env, student_headers)["slot"]["status"] == "waiting"

    # One second later the lazy sweep on queue access fires (no cron).
    clock.current = _at(5) + timedelta(seconds=1)
    owner_view = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert owner_view.status_code == 200, owner_view.text
    stored = next(
        s for s in owner_view.json()["slots"] if s["id"] == slot_a["id"]
    )
    assert stored["status"] == "waiting"

    queue = _queue(client, env)
    first = next(s for s in queue["slots"] if s["id"] == slot_a["id"])
    assert first["requeue_count"] == 1
    assert first["status"] == "waiting"
    events = _events(client, env)
    assert [(e["event_type"], e["slot_id"], e["actor_id"]) for e in events] == [
        ("requeue", slot_a["id"], None)
    ]


def _other_staff(client, clock):
    other_instructor_email = "other.instructor.q9@vivaflow.dev"
    provision_user(
        now=clock.now(),
        role="instructor",
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-Q9-OTHER",
        email=other_instructor_email,
        password="other-pass-123",
    )
    other_instructor_headers = auth_headers(
        login_token(client, other_instructor_email, "other-pass-123")
    )
    other_ta_email = "ta.other.q9@vivaflow.dev"
    provision_user(
        now=clock.now(),
        role="ta",
        full_name="TA other",
        registration_number="STAFF-TA-Q9-OTHER",
        email=other_ta_email,
        password="ta-pass-123",
    )
    other_ta_headers = auth_headers(
        login_token(client, other_ta_email, "ta-pass-123")
    )
    return other_instructor_headers, other_ta_headers


def test_first_no_show_requeues_behind_window_clamped_and_ripples_etas(
    client, clock
) -> None:
    env = _bootstrap_lane(
        client, clock, end_minutes=120, requeue_window=3
    )
    students = []
    for index, slot in enumerate(env["slots"][:5]):
        user, headers = _register(client, f"requeue-{index}")
        students.append((user, headers))
        _book(client, env, slot["id"], headers)
    _activate(client, env, clock)
    clock.current = _at(6)

    queue = _queue(client, env)
    slot_ids = [slot["id"] for slot in env["slots"]]
    ordered_ids = [slot["id"] for slot in queue["slots"]]
    # A (slot 1) moves behind the next 3 positions (B, C, D).
    assert ordered_ids[:5] == [
        slot_ids[1],
        slot_ids[2],
        slot_ids[3],
        slot_ids[0],
        slot_ids[4],
    ]
    by_id = {slot["id"]: slot for slot in queue["slots"]}
    moved = by_id[slot_ids[0]]
    assert moved["status"] == "waiting"
    assert moved["queue_position"] == 4
    assert moved["requeue_count"] == 1
    assert moved["scheduled_start"] == _iso(_at(0))
    # Booked floor resets to the grid time of its new position (45 min);
    # D occupies 45-60 so A's ETA is 60 and E ripples to 75.
    assert moved["estimated_start"] == _iso(_at(60))
    assert by_id[slot_ids[1]]["estimated_start"] == _iso(_at(15))
    assert by_id[slot_ids[2]]["estimated_start"] == _iso(_at(30))
    assert by_id[slot_ids[3]]["estimated_start"] == _iso(_at(45))
    assert by_id[slot_ids[4]]["estimated_start"] == _iso(_at(75))

    events = _events(client, env)
    assert events == [
        {
            "id": events[0]["id"],
            "session_id": env["session_id"],
            "lane_id": env["lane_id"],
            "slot_id": slot_ids[0],
            "event_type": "requeue",
            "actor_id": None,
            "delta_minutes": 45,
            "reason": None,
            "created_at": _iso(_at(6)),
        }
    ]

    live_a = _live(client, env, students[0][1])
    assert live_a["position"] == 4
    assert live_a["estimated_start"] == _iso(_at(60))
    assert live_a["slot"]["queue_position"] == 4
    assert live_a["slot"]["requeue_count"] == 1
    assert live_a["slot"]["status"] == "waiting"
    live_e = _live(client, env, students[4][1])
    assert live_e["position"] == 5
    assert live_e["estimated_start"] == _iso(_at(75))


def test_requeue_clamps_to_last_position_when_window_exceeds_lane(
    client, clock
) -> None:
    env = _bootstrap_lane(
        client, clock, end_minutes=30, requeue_window=3
    )
    assert len(env["slots"]) == 2
    _, student_headers = _register(client, "clamp")
    first_id = env["slots"][0]["id"]
    _book(client, env, first_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(6)

    queue = _queue(client, env)
    assert [slot["id"] for slot in queue["slots"]] == [
        env["slots"][1]["id"],
        first_id,
    ]
    moved = queue["slots"][1]
    assert moved["queue_position"] == 2
    assert moved["requeue_count"] == 1
    assert moved["estimated_start"] == _iso(_at(15))
    events = _events(client, env)
    assert len(events) == 1
    assert events[0]["event_type"] == "requeue"
    assert events[0]["actor_id"] is None
    assert events[0]["delta_minutes"] == 15


def test_second_no_show_is_terminal_and_removed_from_projection(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register(client, "second")
    first_id = env["slots"][0]["id"]
    _book(client, env, first_id, student_headers)
    _activate(client, env, clock)

    clock.current = _at(6)
    first = _queue(client, env)
    assert next(
        slot for slot in first["slots"] if slot["id"] == first_id
    )["requeue_count"] == 1

    clock.current = _at(51)
    second = _queue(client, env)
    terminal = next(
        slot for slot in second["slots"] if slot["id"] == first_id
    )
    assert terminal["status"] == "no_show"
    assert terminal["requeue_count"] == 1
    assert terminal["estimated_start"] is None
    assert second["next_unresolved_slot_id"] != first_id

    live = _live(client, env, student_headers)
    assert live["position"] is None
    assert live["estimated_start"] is None
    assert live["slot"]["status"] == "no_show"

    events = _events(client, env)
    assert [
        (
            event["event_type"],
            event["actor_id"],
            event["delta_minutes"],
            event["created_at"],
        )
        for event in events
    ] == [
        ("requeue", None, 45, _iso(_at(6))),
        ("no_show_auto", None, None, _iso(_at(51))),
    ]


def test_no_fit_first_no_show_becomes_terminal_without_requeue(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    _, student_headers = _register(client, "nofit")
    first_id = env["slots"][0]["id"]
    _book(client, env, first_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(50)

    queue = _queue(client, env)
    terminal = next(
        slot for slot in queue["slots"] if slot["id"] == first_id
    )
    assert terminal["status"] == "no_show"
    assert terminal["requeue_count"] == 0
    assert terminal["estimated_start"] is None
    events = _events(client, env)
    assert [(e["event_type"], e["actor_id"], e["delta_minutes"]) for e in events] == [
        ("no_show_auto", None, None)
    ]


def test_student_live_view_triggers_sweep_and_reflects_post_sweep_state(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register(client, "live-trigger")
    first_id = env["slots"][0]["id"]
    _book(client, env, first_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(6)

    live = _live(client, env, student_headers)
    assert live["slot"]["status"] == "waiting"
    assert live["slot"]["requeue_count"] == 1
    assert live["slot"]["queue_position"] == 4
    assert live["estimated_start"] == _iso(_at(45))
    assert live["position"] == 1
    events = _events(client, env)
    assert [e["event_type"] for e in events] == ["requeue"]
    assert events[0]["actor_id"] is None


def test_check_in_mutation_sweeps_first_then_checks_in_requeued_slot(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    student, student_headers = _register(client, "checkin-sweep")
    first_id = env["slots"][0]["id"]
    _book(client, env, first_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(6)

    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{first_id}/check-in",
        headers=student_headers,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "checked_in"
    assert body["requeue_count"] == 1
    assert body["check_in_time"] == _iso(_at(6))

    live = _live(client, env, student_headers)
    assert live["slot"]["status"] == "checked_in"
    assert live["slot"]["requeue_count"] == 1
    events = _events(client, env)
    assert [
        (e["event_type"], e["slot_id"], e["actor_id"]) for e in events
    ] == [
        ("requeue", first_id, None),
        ("check_in", first_id, student["id"]),
    ]


def test_start_and_complete_mutations_sweep_overdue_waiting_slots(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, a_headers = _register(client, "start-sweep-a")
    _, b_headers = _register(client, "start-sweep-b")
    a_id = env["slots"][0]["id"]
    b_id = env["slots"][1]["id"]
    _book(client, env, a_id, a_headers)
    _book(client, env, b_id, b_headers)
    _activate(client, env, clock)

    clock.current = _at(0)
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{a_id}/check-in",
        headers=a_headers,
    ).status_code == 200
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{a_id}/start",
        headers=env["ta_headers"],
    ).status_code == 200

    # B's grace ends at 20; completing A at 21 sweeps B first.
    clock.current = _at(21)
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{a_id}/complete",
        headers=env["ta_headers"],
        json={
            "criterion_scores": [
                {
                    "criterion_id": env["criterion_id"],
                    "awarded_score": 10,
                }
            ],
            "feedback_notes": "Queue test evaluation",
        },
    )
    assert response.status_code == 200, response.text
    queue = _queue(client, env)
    by_id = {slot["id"]: slot for slot in queue["slots"]}
    assert by_id[a_id]["status"] == "completed"
    assert by_id[b_id]["status"] == "waiting"
    assert by_id[b_id]["requeue_count"] == 1
    events = _events(client, env)
    assert [e["event_type"] for e in events] == [
        "check_in",
        "start",
        "requeue",
        "complete",
    ]
    assert events[2]["slot_id"] == b_id
    assert events[2]["actor_id"] is None


def test_start_mutation_sweeps_earlier_overdue_slot_before_starting_next(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, a_headers = _register(client, "starttrigger-a")
    _, b_headers = _register(client, "starttrigger-b")
    a_id = env["slots"][0]["id"]
    b_id = env["slots"][1]["id"]
    _book(client, env, a_id, a_headers)
    _book(client, env, b_id, b_headers)
    _activate(client, env, clock)
    clock.current = _at(0)
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{b_id}/check-in",
        headers=b_headers,
    ).status_code == 200

    clock.current = _at(6)
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{b_id}/start",
        headers=env["ta_headers"],
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "in_progress"
    queue = _queue(client, env)
    by_id = {slot["id"]: slot for slot in queue["slots"]}
    assert by_id[a_id]["requeue_count"] == 1
    assert by_id[b_id]["status"] == "in_progress"


def test_manual_reason_is_required_for_overrides(client, clock) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register(client, "reason")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"

    for action in ("no-show", "requeue", "reinstate"):
        missing = client.post(
            f"{base}/{action}", headers=env["ta_headers"], json={}
        )
        assert_error_envelope(missing, 422, "validation_error")
        blank = client.post(
            f"{base}/{action}",
            headers=env["ta_headers"],
            json={"reason": "   "},
        )
        assert_error_envelope(blank, 422, "validation_error")


def test_manual_no_show_override_records_event_and_permissions(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    other_instructor_headers, other_ta_headers = _other_staff(client, clock)
    _, student_headers = _register(client, "manual-noshow")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/no-show"
    )

    assert_error_envelope(client.post(url, json={"reason": "x"}), 401, "not_authenticated")
    assert_error_envelope(
        client.post(url, headers=student_headers, json={"reason": "x"}),
        403,
        "forbidden",
    )
    assert_error_envelope(
        client.post(
            url,
            headers=env["second_ta"]["headers"],
            json={"reason": "x"},
        ),
        404,
        "lane_not_found",
    )
    assert_error_envelope(
        client.post(
            url, headers=other_ta_headers, json={"reason": "x"}
        ),
        404,
        "session_not_found",
    )
    assert_error_envelope(
        client.post(
            url, headers=other_instructor_headers, json={"reason": "x"}
        ),
        404,
        "session_not_found",
    )

    response = client.post(
        url,
        headers=env["ta_headers"],
        json={"reason": "Student did not arrive"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "no_show"
    assert body["requeue_count"] == 0
    assert body["estimated_start"] is None

    events = _events(client, env)
    assert len(events) == 1
    assert events[0]["event_type"] == "no_show_manual"
    assert events[0]["actor_id"] == env["ta_id"]
    assert events[0]["reason"] == "Student did not arrive"
    assert events[0]["created_at"] == _iso(_at(1))
    assert events[0]["slot_id"] == slot_id

    repeat = client.post(
        url,
        headers=env["instructor_headers"],
        json={"reason": "Again"},
    )
    assert_error_envelope(repeat, 409, "slot_not_markable_no_show")


def test_manual_requeue_override_moves_slot_and_records_requeue_event(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register(client, "manual-requeue")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    url = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/requeue"

    response = client.post(
        url,
        headers=env["ta_headers"],
        json={"reason": "TA moved student later"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "waiting"
    assert body["queue_position"] == 4
    assert body["requeue_count"] == 1
    assert body["estimated_start"] == _iso(_at(45))

    events = _events(client, env)
    assert len(events) == 1
    assert events[0]["event_type"] == "requeue"
    assert events[0]["actor_id"] == env["ta_id"]
    assert events[0]["reason"] == "TA moved student later"
    assert events[0]["delta_minutes"] == 45
    assert events[0]["created_at"] == _iso(_at(1))

    invalid = client.post(
        url, headers=env["instructor_headers"], json={"reason": "again"}
    )
    assert invalid.status_code == 200, invalid.text
    assert invalid.json()["requeue_count"] == 2


def test_manual_requeue_rejects_no_fit_and_non_waiting_states(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    student_headers = []
    for index, slot in enumerate(env["slots"][:4]):
        _, headers = _register(client, f"reqstate-{index}")
        student_headers.append(headers)
        _book(client, env, slot["id"], headers)
    _activate(client, env, clock)
    clock.current = _at(0)
    first_id = env["slots"][0]["id"]
    second_id = env["slots"][1]["id"]
    student2_headers = student_headers[1]
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{second_id}/check-in",
        headers=student2_headers,
    ).status_code == 200

    no_fit = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{first_id}/requeue",
        headers=env["instructor_headers"],
        json={"reason": "Try move"},
    )
    assert_error_envelope(no_fit, 409, "requeue_no_fit")

    checked_in = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{second_id}/requeue",
        headers=env["instructor_headers"],
        json={"reason": "Try checked in"},
    )
    assert_error_envelope(checked_in, 409, "slot_not_waiting")


def test_manual_no_show_from_checked_in_then_reinstate_allows_fresh_check_in(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    student, student_headers = _register(client, "manual-checked-in")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    checked = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/check-in",
        headers=student_headers,
    )
    assert checked.status_code == 200, checked.text
    assert checked.json()["check_in_time"] == _iso(_at(1))

    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"
    marked = client.post(
        f"{base}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Present but left before viva"},
    )
    assert marked.status_code == 200, marked.text
    marked_body = marked.json()
    assert marked_body["status"] == "no_show"
    assert marked_body["estimated_start"] is None

    clock.current = _at(2)
    reinstated = client.post(
        f"{base}/reinstate",
        headers=env["instructor_headers"],
        json={"reason": "Student returned"},
    )
    assert reinstated.status_code == 200, reinstated.text
    reinstated_body = reinstated.json()
    assert reinstated_body["status"] == "waiting"
    assert reinstated_body["check_in_time"] is None
    assert reinstated_body["estimated_start"] == _iso(_at(2))

    clock.current = _at(3)
    rechecked = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/check-in",
        headers=student_headers,
    )
    assert rechecked.status_code == 200, rechecked.text
    rechecked_body = rechecked.json()
    assert rechecked_body["status"] == "checked_in"
    assert rechecked_body["check_in_time"] == _iso(_at(3))

    events = _events(client, env)
    assert [
        (event["event_type"], event["actor_id"]) for event in events
    ] == [
        ("check_in", student["id"]),
        ("no_show_manual", env["ta_id"]),
        ("reinstate", env["instructor_id"]),
        ("check_in", student["id"]),
    ]


def test_manual_no_show_rejects_in_progress_and_completed_slots(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register(client, "noshow-states")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/check-in",
        headers=student_headers,
    ).status_code == 200
    clock.current = _at(2)
    assert client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/start",
        headers=env["ta_headers"],
    ).status_code == 200
    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"
    in_progress = client.post(
        f"{base}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Still in progress"},
    )
    error = assert_error_envelope(
        in_progress, 409, "slot_not_markable_no_show"
    )
    assert "waiting or checked-in" in error["message"]
    completed = client.post(
        f"{base}/complete",
        headers=env["ta_headers"],
        json={
            "criterion_scores": [
                {
                    "criterion_id": env["criterion_id"],
                    "awarded_score": 8,
                }
            ]
        },
    )
    assert completed.status_code == 200, completed.text
    clock.current = _at(20)
    after_completed = client.post(
        f"{base}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Already completed"},
    )
    assert_error_envelope(
        after_completed, 409, "slot_not_markable_no_show"
    )


def test_manual_reinstate_override_restores_terminal_no_show(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock)
    _, student_headers = _register(client, "reinstate")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"

    marked = client.post(
        f"{base}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Marked by mistake"},
    )
    assert marked.status_code == 200, marked.text
    assert marked.json()["status"] == "no_show"

    reinstate = client.post(
        f"{base}/reinstate",
        headers=env["instructor_headers"],
        json={"reason": "Student was present"},
    )
    assert reinstate.status_code == 200, reinstate.text
    body = reinstate.json()
    assert body["status"] == "waiting"
    assert body["requeue_count"] == 0
    assert body["estimated_start"] == _iso(_at(1))

    queue = _queue(client, env)
    stored = next(slot for slot in queue["slots"] if slot["id"] == slot_id)
    assert stored["status"] == "waiting"
    assert stored["queue_position"] == 1

    events = _events(client, env)
    assert [
        (e["event_type"], e["actor_id"], e["reason"]) for e in events
    ] == [
        ("no_show_manual", env["ta_id"], "Marked by mistake"),
        ("reinstate", env["instructor_id"], "Student was present"),
    ]
    assert events[1]["slot_id"] == slot_id
    assert events[1]["created_at"] == _iso(_at(1))

    invalid = client.post(
        f"{base}/reinstate",
        headers=env["instructor_headers"],
        json={"reason": "Not terminal"},
    )
    assert_error_envelope(invalid, 409, "slot_not_no_show")


def test_reinstate_rejects_no_fit_and_completed_session(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    _, student_headers = _register(client, "reinstate-fit")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"
    assert client.post(
        f"{base}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Absent"},
    ).status_code == 200

    clock.current = _at(50)
    no_fit = client.post(
        f"{base}/reinstate",
        headers=env["ta_headers"],
        json={"reason": "Too late"},
    )
    assert_error_envelope(no_fit, 409, "reinstate_no_fit")

    completed = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text
    inactive = client.post(
        f"{base}/reinstate",
        headers=env["ta_headers"],
        json={"reason": "After complete"},
    )
    assert_error_envelope(inactive, 409, "session_not_active")


def test_manual_overrides_require_active_session_and_lane_scope(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, second_ta_suffix="two")
    _, student_headers = _register(client, "override-open")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    base = f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}"
    other_instructor_headers, _ = _other_staff(client, clock)

    for action in ("no-show", "requeue", "reinstate"):
        open_attempt = client.post(
            f"{base}/{action}",
            headers=env["ta_headers"],
            json={"reason": "Not active"},
        )
        assert_error_envelope(open_attempt, 409, "session_not_active")
        other_ta = client.post(
            f"{base}/{action}",
            headers=env["second_ta"]["headers"],
            json={"reason": "Other lane"},
        )
        assert_error_envelope(other_ta, 404, "lane_not_found")
        other_instructor = client.post(
            f"{base}/{action}",
            headers=other_instructor_headers,
            json={"reason": "Other session"},
        )
        assert_error_envelope(other_instructor, 404, "session_not_found")


def test_manual_override_endpoint_triggers_sweep_before_action(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, a_headers = _register(client, "overridesweep-a")
    _, b_headers = _register(client, "overridesweep-b")
    a_id = env["slots"][0]["id"]
    b_id = env["slots"][1]["id"]
    _book(client, env, a_id, a_headers)
    _book(client, env, b_id, b_headers)
    _activate(client, env, clock)
    clock.current = _at(6)

    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{b_id}/no-show",
        headers=env["ta_headers"],
        json={"reason": "B left"},
    )
    assert response.status_code == 200, response.text
    queue = _queue(client, env)
    by_id = {slot["id"]: slot for slot in queue["slots"]}
    assert by_id[a_id]["requeue_count"] == 1
    assert by_id[a_id]["status"] == "waiting"
    assert by_id[b_id]["status"] == "no_show"
    events = _events(client, env)
    assert [
        (e["event_type"], e["slot_id"], e["actor_id"]) for e in events
    ] == [
        ("requeue", a_id, None),
        ("no_show_manual", b_id, env["ta_id"]),
    ]


def test_reinstate_after_auto_terminal_no_show_fits_and_stays_waiting(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=120)
    _, student_headers = _register(client, "reinstate-auto")
    slot_id = env["slots"][0]["id"]
    _book(client, env, slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(6)
    assert _queue(client, env)["slots"][3]["id"] == slot_id
    clock.current = _at(51)
    terminal = _queue(client, env)
    stored = next(s for s in terminal["slots"] if s["id"] == slot_id)
    assert stored["status"] == "no_show"
    assert stored["requeue_count"] == 1

    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/reinstate",
        headers=env["ta_headers"],
        json={"reason": "Student arrived after all"},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "waiting"
    assert body["requeue_count"] == 1
    assert body["estimated_start"] == _iso(_at(51))

    # Reinstatement resets the grace clock from the override time, so a
    # same-time queue read keeps the Slot waiting.
    queue = _queue(client, env)
    stored = next(s for s in queue["slots"] if s["id"] == slot_id)
    assert stored["status"] == "waiting"
    events = _events(client, env)
    assert [e["event_type"] for e in events] == [
        "requeue",
        "no_show_auto",
        "reinstate",
    ]
    assert events[-1]["actor_id"] == env["ta_id"]
    assert events[-1]["reason"] == "Student arrived after all"


def _start_in_progress_with_pending_break(
    client, clock, env, student_headers, *, slot_id: int
) -> None:
    clock.current = _at(0)
    checked = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/check-in",
        headers=student_headers,
    )
    assert checked.status_code == 200, checked.text
    clock.current = _at(1)
    started = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/start",
        headers=env["ta_headers"],
    )
    assert started.status_code == 200, started.text
    clock.current = _at(2)
    posted = client.post(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/live-breaks",
        headers=env["ta_headers"],
        json={"duration_mins": 30},
    )
    assert posted.status_code == 201, posted.text
    assert posted.json()["status"] == "pending"


def test_auto_requeue_no_fit_with_pending_live_break_becomes_terminal(
    client, clock
) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    _, a_headers = _register(client, "pend-auto-a")
    _, b_headers = _register(client, "pend-auto-b")
    first_id = env["slots"][0]["id"]
    second_id = env["slots"][1]["id"]
    _book(client, env, first_id, a_headers)
    _book(client, env, second_id, b_headers)
    _activate(client, env, clock)
    _start_in_progress_with_pending_break(
        client, clock, env, a_headers, slot_id=first_id
    )

    clock.current = _at(21)
    queue = _queue(client, env)
    b_slot = next(slot for slot in queue["slots"] if slot["id"] == second_id)
    assert b_slot["status"] == "no_show"
    assert b_slot["requeue_count"] == 0
    events = _events(client, env)
    assert [
        (event["event_type"], event["slot_id"], event["actor_id"])
        for event in events
    ] == [
        ("check_in", first_id, events[0]["actor_id"]),
        ("start", first_id, env["ta_id"]),
        ("no_show_auto", second_id, None),
    ]


def test_manual_requeue_no_fit_with_pending_live_break(client, clock) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    _, a_headers = _register(client, "pend-manual-a")
    _, b_headers = _register(client, "pend-manual-b")
    first_id = env["slots"][0]["id"]
    second_id = env["slots"][1]["id"]
    _book(client, env, first_id, a_headers)
    _book(client, env, second_id, b_headers)
    _activate(client, env, clock)
    _start_in_progress_with_pending_break(
        client, clock, env, a_headers, slot_id=first_id
    )

    clock.current = _at(3)
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{second_id}/requeue",
        headers=env["ta_headers"],
        json={"reason": "Move behind window"},
    )
    assert_error_envelope(response, 409, "requeue_no_fit")
    owner_view = client.get(
        f"/api/v1/sessions/{env['session_id']}",
        headers=env["instructor_headers"],
    )
    assert owner_view.status_code == 200, owner_view.text
    second_slot = next(
        slot
        for slot in owner_view.json()["slots"]
        if slot["id"] == second_id
    )
    assert second_slot["status"] == "waiting"
    assert second_slot["queue_position"] == 2


def test_reinstate_no_fit_with_pending_live_break(client, clock) -> None:
    env = _bootstrap_lane(client, clock, end_minutes=60)
    _, a_headers = _register(client, "pend-reinstate-a")
    _, b_headers = _register(client, "pend-reinstate-b")
    first_id = env["slots"][0]["id"]
    second_id = env["slots"][1]["id"]
    _book(client, env, first_id, a_headers)
    _book(client, env, second_id, b_headers)
    _activate(client, env, clock)
    _start_in_progress_with_pending_break(
        client, clock, env, a_headers, slot_id=first_id
    )

    clock.current = _at(3)
    marked = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{second_id}/no-show",
        headers=env["ta_headers"],
        json={"reason": "Marked no-show"},
    )
    assert marked.status_code == 200, marked.text
    reinstated = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{second_id}/reinstate",
        headers=env["ta_headers"],
        json={"reason": "Student returned"},
    )
    assert_error_envelope(reinstated, 409, "reinstate_no_fit")
