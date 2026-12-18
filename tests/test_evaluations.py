import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi.testclient import TestClient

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


def _provision_instructor(
    client,
    clock,
    *,
    email: str = "instructor.q10@vivaflow.dev",
    registration_number: str = "STAFF-INS-Q10",
    full_name: str = "Dr Sara Ahmed",
    password: str = "instructor-pass",
):
    instructor_id = provision_user(
        now=clock.now(),
        role="instructor",
        full_name=full_name,
        registration_number=registration_number,
        email=email,
        password=password,
    )
    token = login_token(client, email, password)
    return instructor_id, auth_headers(token)


def _provision_ta(client, clock, suffix: str = "one"):
    email = f"ta.{suffix}.q10@vivaflow.dev"
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-Q10-{suffix.upper()}",
        email=email,
        password="ta-password-123",
    )
    token = login_token(client, email, "ta-password-123")
    return ta_id, auth_headers(token)


def _register_student(
    client, suffix: str, *, full_name: str | None = None
):
    email = f"student.{suffix}.q10@vivaflow.dev"
    user = register_student(
        client,
        full_name=full_name or f"Student {suffix}",
        registration_number=f"FA23-BCS-Q10-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _bootstrap(
    client,
    clock,
    *,
    rubric: list[tuple[str, float, float]] | None = None,
    second_ta_suffix: str | None = None,
    start_minutes: int = 0,
    end_minutes: int = 60,
    slot_duration_mins: int = 15,
):
    clock.current = T0 - timedelta(minutes=5)
    instructor_id, instructor_headers = _provision_instructor(client, clock)
    ta_id, ta_headers = _provision_ta(client, clock, "one")
    criteria_spec = rubric or [("Code", 10, 40), ("Viva", 10, 60)]

    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(
            start_time=_iso(_at(start_minutes)),
            end_time=_iso(_at(end_minutes)),
            slot_duration_mins=slot_duration_mins,
            submission_deadline=_iso(_at(-60)),
        ),
    )
    assert response.status_code == 201, response.text
    session = response.json()

    criteria: list[dict[str, Any]] = []
    for title, max_score, weight_percent in criteria_spec:
        response = client.post(
            f"/api/v1/sessions/{session['id']}/rubric-criteria",
            headers=instructor_headers,
            json={
                "title": title,
                "max_score": max_score,
                "weight_percent": weight_percent,
            },
        )
        assert response.status_code == 201, response.text
        criteria.append(response.json())

    response = client.post(
        f"/api/v1/sessions/{session['id']}/lanes",
        headers=instructor_headers,
        json={"ta_id": ta_id},
    )
    assert response.status_code == 201, response.text
    lane = response.json()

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
        "criteria": criteria,
        "second_ta": second_ta,
    }


def _book(client, session_id: int, slot_id: int, headers: dict[str, str]) -> dict:
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/book",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _activate(client, env: dict[str, Any], clock, *, at: datetime | None = None):
    clock.current = at or T0
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/start",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response


def _check_in(client, session_id: int, slot_id: int, headers: dict[str, str]):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/check-in",
        headers=headers,
    )


def _start(client, session_id: int, slot_id: int, headers: dict[str, str]):
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/start",
        headers=headers,
    )


def _complete(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
    payload: dict[str, Any] | None = None,
):
    kwargs: dict[str, Any] = {"headers": headers}
    if payload is not None:
        kwargs["json"] = payload
    return client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/complete",
        **kwargs,
    )


def _save_draft(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
    payload: dict[str, Any],
):
    return client.put(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/evaluation",
        headers=headers,
        json=payload,
    )


def _get_staff_evaluation(
    client, session_id: int, slot_id: int, headers: dict[str, str]
):
    return client.get(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/evaluation",
        headers=headers,
    )


def _get_student_evaluation(
    client, session_id: int, headers: dict[str, str]
):
    return client.get(
        f"/api/v1/sessions/{session_id}/me/evaluation",
        headers=headers,
    )


def _lane_queue(
    client, session_id: int, lane_id: int, headers: dict[str, str]
):
    response = client.get(
        f"/api/v1/sessions/{session_id}/lanes/{lane_id}/queue",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _prepare_in_progress(
    client,
    clock,
    *,
    rubric: list[tuple[str, float, float]] | None = None,
    suffix: str = "score",
    second_ta_suffix: str | None = None,
    downstream_suffix: str | None = None,
):
    env = _bootstrap(
        client,
        clock,
        rubric=rubric,
        second_ta_suffix=second_ta_suffix,
    )
    student, student_headers = _register_student(client, suffix)
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    downstream = None
    if downstream_suffix is not None:
        downstream_student, downstream_headers = _register_student(
            client, downstream_suffix
        )
        _book(
            client,
            env["session_id"],
            env["slots"][1]["id"],
            downstream_headers,
        )
        downstream = {
            "student": downstream_student,
            "headers": downstream_headers,
            "slot_id": env["slots"][1]["id"],
        }
    _activate(client, env, clock)
    clock.current = _at(1)
    response = _check_in(
        client, env["session_id"], slot_id, student_headers
    )
    assert response.status_code == 200, response.text
    clock.current = _at(2)
    response = _start(
        client, env["session_id"], slot_id, env["ta_headers"]
    )
    assert response.status_code == 200, response.text
    env.update(
        student=student,
        student_headers=student_headers,
        slot_id=slot_id,
        slot=env["slots"][0],
        downstream=downstream,
    )
    return env


def _criterion_id(env: dict[str, Any], title: str) -> int:
    return next(
        criterion["id"]
        for criterion in env["criteria"]
        if criterion["title"] == title
    )


def test_draft_scoring_validates_range_unknown_duplicate_and_numeric_values(
    client, clock
) -> None:
    env = _prepare_in_progress(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}/evaluation"
    )

    def attempt(payload: dict[str, Any]):
        return client.put(url, headers=env["ta_headers"], json=payload)

    too_high = attempt(
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 10.01}
            ]
        }
    )
    error = assert_error_envelope(
        too_high, 422, "criterion_score_out_of_range"
    )
    assert error["details"]["criterion_id"] == code_id
    assert error["details"]["max_score"] == 10.0

    negative = attempt(
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": -0.5}
            ]
        }
    )
    assert_error_envelope(negative, 422, "criterion_score_out_of_range")

    unknown = attempt(
        {
            "criterion_scores": [
                {"criterion_id": 999999, "awarded_score": 5}
            ]
        }
    )
    error = assert_error_envelope(unknown, 422, "unknown_rubric_criterion")
    assert error["details"] == {"criterion_id": 999999}

    duplicate = attempt(
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": 4},
                {"criterion_id": viva_id, "awarded_score": 5},
            ]
        }
    )
    error = assert_error_envelope(
        duplicate, 422, "duplicate_criterion_score"
    )
    assert error["details"] == {"criterion_id": viva_id}

    for non_numeric in ("8", None, True, [8]):
        response = attempt(
            {
                "criterion_scores": [
                    {"criterion_id": code_id, "awarded_score": non_numeric}
                ]
            }
        )
        assert_error_envelope(response, 422, "validation_error")

    for non_finite in ("NaN", "Infinity", "-Infinity"):
        response = client.put(
            url,
            headers={**env["ta_headers"], "Content-Type": "application/json"},
            content=(
                '{"criterion_scores": [{"criterion_id": '
                f"{code_id}, "
                f'"awarded_score": {non_finite}' "}]}"
            ),
        )
        assert_error_envelope(response, 422, "validation_error")

    no_evaluation = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert_error_envelope(no_evaluation, 404, "evaluation_not_found")

    saved = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 6}
            ],
            "feedback_notes": "Keep me",
        },
    )
    assert saved.status_code == 200, saved.text

    failed_update = attempt(
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 6},
                {"criterion_id": viva_id, "awarded_score": 11},
            ],
            "feedback_notes": "Should not persist",
        }
    )
    assert_error_envelope(
        failed_update, 422, "criterion_score_out_of_range"
    )

    unchanged = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert unchanged.status_code == 200, unchanged.text
    body = unchanged.json()
    assert body["feedback_notes"] == "Keep me"
    assert [
        (score["criterion_id"], score["awarded_score"])
        for score in body["criterion_scores"]
    ] == [(code_id, 6.0)]


def test_complete_with_scores_finalizes_evaluation_calculates_weighted_total_and_ripples(
    client, clock
) -> None:
    env = _prepare_in_progress(
        client, clock, downstream_suffix="complete-b"
    )
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    assert env["downstream"] is not None
    downstream = env["downstream"]["student"]
    downstream_headers = env["downstream"]["headers"]
    second_slot_id = env["downstream"]["slot_id"]

    clock.current = _at(20)
    response = _complete(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "Strong answer",
        },
    )
    assert response.status_code == 200, response.text
    slot = response.json()
    assert slot["id"] == env["slot_id"]
    assert slot["status"] == "completed"
    assert slot["actual_start"] == _iso(_at(2))
    assert slot["actual_end"] == _iso(_at(20))

    expected_scores = [
        {
            "criterion_id": code_id,
            "title": "Code",
            "max_score": 10.0,
            "weight_percent": 40.0,
            "display_order": 1,
            "awarded_score": 8.0,
        },
        {
            "criterion_id": viva_id,
            "title": "Viva",
            "max_score": 10.0,
            "weight_percent": 60.0,
            "display_order": 2,
            "awarded_score": 5.0,
        },
    ]
    for headers in (env["ta_headers"], env["instructor_headers"]):
        staff_read = _get_staff_evaluation(
            client, env["session_id"], env["slot_id"], headers
        )
        assert staff_read.status_code == 200, staff_read.text
        staff_body = staff_read.json()
        assert staff_body["session_id"] == env["session_id"]
        assert staff_body["slot_id"] == env["slot_id"]
        assert staff_body["evaluator_id"] == env["ta_id"]
        assert staff_body["finalized"] is True
        assert staff_body["finalized_at"] == _iso(_at(20))
        assert staff_body["raw_weighted_score"] == 62.0
        assert staff_body["penalty_percent"] == 0.0
        assert staff_body["penalty_applied"] is False
        assert staff_body["final_score"] == 62.0
        assert staff_body["feedback_notes"] == "Strong answer"
        assert staff_body["criterion_scores"] == expected_scores

    student_read = _get_student_evaluation(
        client, env["session_id"], env["student_headers"]
    )
    assert student_read.status_code == 200, student_read.text
    student_body = student_read.json()
    assert set(student_body) == {
        "id",
        "session_id",
        "slot_id",
        "raw_weighted_score",
        "penalty_percent",
        "penalty_applied",
        "final_score",
        "finalized_at",
        "criterion_scores",
    }
    assert student_body["id"] == staff_body["id"]
    assert student_body["session_id"] == env["session_id"]
    assert student_body["slot_id"] == env["slot_id"]
    assert student_body["raw_weighted_score"] == 62.0
    assert student_body["penalty_percent"] == 0.0
    assert student_body["penalty_applied"] is False
    assert student_body["final_score"] == 62.0
    assert student_body["finalized_at"] == _iso(_at(20))
    assert student_body["criterion_scores"] == expected_scores
    assert "feedback_notes" not in student_read.text
    assert "Strong answer" not in student_read.text
    assert "evaluator_id" not in student_read.text

    queue = _lane_queue(
        client, env["session_id"], env["lane_id"], env["ta_headers"]
    )
    assert queue["in_progress_slot_id"] is None
    assert queue["next_unresolved_slot_id"] == second_slot_id
    assert queue["slots"][0]["status"] == "completed"
    assert queue["slots"][0]["actual_end"] == _iso(_at(20))
    assert queue["slots"][1]["estimated_start"] == _iso(_at(20))

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert events.status_code == 200, events.text
    assert [
        (event["event_type"], event["actor_id"], event["created_at"])
        for event in events.json()
    ] == [
        ("check_in", env["student"]["id"], _iso(_at(1))),
        ("start", env["ta_id"], _iso(_at(2))),
        ("complete", env["ta_id"], _iso(_at(20))),
    ]

    repeat = _complete(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert_error_envelope(repeat, 409, "slot_not_in_progress")
    after_repeat = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert after_repeat.status_code == 200, after_repeat.text
    assert after_repeat.json() == staff_body
    assert downstream["id"] != env["student"]["id"]


def test_complete_uses_saved_draft_with_payload_merge_and_feedback_fallback(
    client, clock
) -> None:
    env = _prepare_in_progress(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    clock.current = _at(4)
    saved = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 7},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "Draft feedback",
        },
    )
    assert saved.status_code == 200, saved.text
    draft_id = saved.json()["id"]

    clock.current = _at(12)
    completed = _complete(
        client,
        env["session_id"],
        env["slot_id"],
        env["instructor_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
            ],
        },
    )
    assert completed.status_code == 200, completed.text
    final = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["instructor_headers"]
    )
    assert final.status_code == 200, final.text
    body = final.json()
    assert body["id"] == draft_id
    assert body["finalized"] is True
    assert body["finalized_at"] == _iso(_at(12))
    assert body["evaluator_id"] == env["instructor_id"]
    assert body["raw_weighted_score"] == 62.0
    assert body["final_score"] == 62.0
    assert body["feedback_notes"] == "Draft feedback"
    assert [
        (score["criterion_id"], score["awarded_score"])
        for score in body["criterion_scores"]
    ] == [(code_id, 8.0), (viva_id, 5.0)]


def test_complete_without_body_uses_fully_saved_draft(client, clock) -> None:
    env = _prepare_in_progress(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    saved = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "Saved draft feedback",
        },
    )
    assert saved.status_code == 200, saved.text

    clock.current = _at(18)
    completed = _complete(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["actual_end"] == _iso(_at(18))

    final = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert final.status_code == 200, final.text
    body = final.json()
    assert body["finalized"] is True
    assert body["finalized_at"] == _iso(_at(18))
    assert body["raw_weighted_score"] == 62.0
    assert body["final_score"] == 62.0
    assert body["feedback_notes"] == "Saved draft feedback"
    assert body["evaluator_id"] == env["ta_id"]


def test_failed_complete_is_atomic_and_leaves_draft_queue_and_etas_unchanged(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    student, student_headers = _register_student(client, "atomic-a")
    downstream, downstream_headers = _register_student(client, "atomic-b")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_headers)
    _book(client, env["session_id"], second_slot_id, downstream_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    assert (
        _check_in(client, env["session_id"], first_slot_id, student_headers)
        .status_code
        == 200
    )
    clock.current = _at(2)
    assert (
        _start(client, env["session_id"], first_slot_id, env["ta_headers"])
        .status_code
        == 200
    )
    clock.current = _at(5)
    saved = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 6}
            ],
            "feedback_notes": "Draft before failure",
        },
    )
    assert saved.status_code == 200, saved.text
    draft_before = saved.json()

    queue_before = _lane_queue(
        client, env["session_id"], env["lane_id"], env["ta_headers"]
    )
    events_url = (
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events"
    )
    events_before = client.get(events_url, headers=env["ta_headers"]).json()
    etas_before = {
        slot["id"]: slot["estimated_start"] for slot in queue_before["slots"]
    }
    assert queue_before["slots"][0]["status"] == "in_progress"
    assert queue_before["slots"][0]["actual_end"] is None

    def assert_unchanged() -> None:
        staff_eval = _get_staff_evaluation(
            client, env["session_id"], first_slot_id, env["ta_headers"]
        )
        assert staff_eval.status_code == 200, staff_eval.text
        assert staff_eval.json() == draft_before
        queue = _lane_queue(
            client, env["session_id"], env["lane_id"], env["ta_headers"]
        )
        assert queue["in_progress_slot_id"] == first_slot_id
        assert queue["next_unresolved_slot_id"] == first_slot_id
        assert queue["slots"][0]["status"] == "in_progress"
        assert queue["slots"][0]["actual_end"] is None
        assert {
            slot["id"]: slot["estimated_start"] for slot in queue["slots"]
        } == etas_before
        assert client.get(events_url, headers=env["ta_headers"]).json() == (
            events_before
        )

    incomplete_no_body = _complete(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    error = assert_error_envelope(
        incomplete_no_body, 409, "incomplete_evaluation"
    )
    assert error["details"] == {"missing_criterion_ids": [viva_id]}
    assert_unchanged()

    incomplete_payload = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8}
            ]
        },
    )
    error = assert_error_envelope(
        incomplete_payload, 409, "incomplete_evaluation"
    )
    assert error["details"] == {"missing_criterion_ids": [viva_id]}
    assert_unchanged()

    out_of_range = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": 10.01}
            ]
        },
    )
    assert_error_envelope(out_of_range, 422, "criterion_score_out_of_range")
    assert_unchanged()

    unknown = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": 999999, "awarded_score": 5}
            ]
        },
    )
    assert_error_envelope(unknown, 422, "unknown_rubric_criterion")
    assert_unchanged()

    duplicate = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": 4},
                {"criterion_id": viva_id, "awarded_score": 5},
            ]
        },
    )
    assert_error_envelope(duplicate, 422, "duplicate_criterion_score")
    assert_unchanged()

    non_numeric = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": "five"}
            ]
        },
    )
    assert_error_envelope(non_numeric, 422, "validation_error")
    assert_unchanged()

    clock.current = _at(20)
    completed = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": 5}
            ]
        },
    )
    assert completed.status_code == 200, completed.text
    assert completed.json()["status"] == "completed"
    assert completed.json()["actual_end"] == _iso(_at(20))
    final = _get_staff_evaluation(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert final.status_code == 200, final.text
    body = final.json()
    assert body["id"] == draft_before["id"]
    assert body["finalized"] is True
    assert body["finalized_at"] == _iso(_at(20))
    assert body["raw_weighted_score"] == 54.0
    assert body["final_score"] == 54.0
    assert body["feedback_notes"] == "Draft before failure"
    assert {
        score["criterion_id"]: score["awarded_score"]
        for score in body["criterion_scores"]
    } == {code_id: 6.0, viva_id: 5.0}
    queue_after = _lane_queue(
        client, env["session_id"], env["lane_id"], env["ta_headers"]
    )
    assert queue_after["slots"][0]["status"] == "completed"
    assert queue_after["slots"][1]["estimated_start"] == _iso(_at(20))
    events_after = client.get(events_url, headers=env["ta_headers"]).json()
    assert len(events_after) == len(events_before) + 1
    assert events_after[-1]["event_type"] == "complete"
    assert downstream["id"] != student["id"]


def test_weighted_score_rounds_half_up_to_two_decimals(client, clock) -> None:
    env = _prepare_in_progress(
        client, clock, rubric=[("Precision", 32, 100)]
    )
    precision_id = _criterion_id(env, "Precision")
    completed = _complete(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": precision_id, "awarded_score": 1}
            ],
            "feedback_notes": "One out of thirty-two",
        },
    )
    assert completed.status_code == 200, completed.text
    staff_read = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert staff_read.status_code == 200, staff_read.text
    staff_body = staff_read.json()
    assert staff_body["raw_weighted_score"] == 3.13
    assert staff_body["final_score"] == 3.13
    student_read = _get_student_evaluation(
        client, env["session_id"], env["student_headers"]
    )
    assert student_read.status_code == 200, student_read.text
    assert student_read.json()["raw_weighted_score"] == 3.13
    assert student_read.json()["final_score"] == 3.13


def test_draft_scoring_permissions_lifecycle_and_finalization_lock(
    client, clock
) -> None:
    env = _bootstrap(client, clock, second_ta_suffix="two")
    assert env["second_ta"] is not None
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    student, student_headers = _register_student(client, "perm-a")
    second_student, second_student_headers = _register_student(
        client, "perm-b"
    )
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_headers)
    _book(client, env["session_id"], second_slot_id, second_student_headers)
    draft_url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{first_slot_id}/evaluation"
    )

    open_attempt = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 5}
            ]
        },
    )
    assert_error_envelope(open_attempt, 409, "session_not_active")

    _activate(client, env, clock)
    clock.current = _at(1)
    waiting_attempt = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 5}
            ]
        },
    )
    assert_error_envelope(waiting_attempt, 409, "slot_not_in_progress")

    assert (
        _check_in(client, env["session_id"], first_slot_id, student_headers)
        .status_code
        == 200
    )
    clock.current = _at(2)
    assert (
        _start(client, env["session_id"], first_slot_id, env["ta_headers"])
        .status_code
        == 200
    )

    unassigned_ta_id, unassigned_ta_headers = _provision_ta(
        client, clock, "three"
    )
    assert unassigned_ta_id != env["ta_id"]
    other_instructor_id, other_instructor_headers = _provision_instructor(
        client,
        clock,
        email="other.instructor.q10@vivaflow.dev",
        registration_number="STAFF-INS-Q10-OTHER",
        full_name="Dr Imran Malik",
        password="other-instructor-pass",
    )
    assert other_instructor_id != env["instructor_id"]

    valid_payload = {
        "criterion_scores": [
            {"criterion_id": code_id, "awarded_score": 7},
            {"criterion_id": viva_id, "awarded_score": 5},
        ],
        "feedback_notes": "TA draft",
    }
    unauth = client.put(draft_url, json=valid_payload)
    assert_error_envelope(unauth, 401, "not_authenticated")
    for blocked_headers, status_code, code in (
        (student_headers, 403, "forbidden"),
        (env["second_ta"]["headers"], 404, "lane_not_found"),
        (unassigned_ta_headers, 404, "session_not_found"),
        (other_instructor_headers, 404, "session_not_found"),
    ):
        response = client.put(
            draft_url, headers=blocked_headers, json=valid_payload
        )
        assert_error_envelope(response, status_code, code)

    missing_session = client.put(
        f"/api/v1/sessions/999999/slots/{first_slot_id}/evaluation",
        headers=env["ta_headers"],
        json=valid_payload,
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_slot = client.put(
        f"/api/v1/sessions/{env['session_id']}/slots/999999/evaluation",
        headers=env["ta_headers"],
        json=valid_payload,
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")

    ta_draft = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        valid_payload,
    )
    assert ta_draft.status_code == 200, ta_draft.text
    draft_body = ta_draft.json()
    assert draft_body["evaluator_id"] == env["ta_id"]
    assert draft_body["feedback_notes"] == "TA draft"
    evaluation_id = draft_body["id"]

    owner_edit = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["instructor_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8}
            ],
            "feedback_notes": "Instructor edit",
        },
    )
    assert owner_edit.status_code == 200, owner_edit.text
    edited = owner_edit.json()
    assert edited["id"] == evaluation_id
    assert edited["evaluator_id"] == env["ta_id"]
    assert edited["feedback_notes"] == "Instructor edit"
    assert {
        score["criterion_id"]: score["awarded_score"]
        for score in edited["criterion_scores"]
    } == {code_id: 8.0, viva_id: 5.0}

    for headers in (env["ta_headers"], env["instructor_headers"]):
        fetched = _get_staff_evaluation(
            client, env["session_id"], first_slot_id, headers
        )
        assert fetched.status_code == 200, fetched.text
        assert fetched.json() == edited
    for blocked_headers, status_code, code in (
        (student_headers, 403, "forbidden"),
        (env["second_ta"]["headers"], 404, "lane_not_found"),
        (unassigned_ta_headers, 404, "session_not_found"),
        (other_instructor_headers, 404, "session_not_found"),
    ):
        response = _get_staff_evaluation(
            client, env["session_id"], first_slot_id, blocked_headers
        )
        assert_error_envelope(response, status_code, code)
    assert_error_envelope(
        _get_staff_evaluation(
            client, env["session_id"], first_slot_id, {}
        ),
        401,
        "not_authenticated",
    )

    clock.current = _at(20)
    completed = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text
    finalized = _get_staff_evaluation(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert finalized.status_code == 200, finalized.text
    finalized_body = finalized.json()
    assert finalized_body["id"] == evaluation_id
    assert finalized_body["evaluator_id"] == env["instructor_id"]
    assert finalized_body["finalized"] is True
    assert finalized_body["raw_weighted_score"] == 62.0
    assert finalized_body["final_score"] == 62.0
    assert finalized_body["feedback_notes"] == "Instructor edit"

    for headers in (env["ta_headers"], env["instructor_headers"]):
        locked = _save_draft(
            client,
            env["session_id"],
            first_slot_id,
            headers,
            {"feedback_notes": "Should not change"},
        )
        assert_error_envelope(locked, 409, "evaluation_already_finalized")
    after_lock = _get_staff_evaluation(
        client, env["session_id"], first_slot_id, env["ta_headers"]
    )
    assert after_lock.json() == finalized_body
    assert second_student["id"] != student["id"]


def test_student_evaluation_privacy_hides_drafts_peers_and_feedback(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    student, student_headers = _register_student(client, "privacy-a")
    peer, peer_headers = _register_student(client, "privacy-b")
    outsider, outsider_headers = _register_student(client, "privacy-none")
    first_slot_id = env["slots"][0]["id"]
    second_slot_id = env["slots"][1]["id"]
    _book(client, env["session_id"], first_slot_id, student_headers)
    _book(client, env["session_id"], second_slot_id, peer_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    assert (
        _check_in(client, env["session_id"], first_slot_id, student_headers)
        .status_code
        == 200
    )
    clock.current = _at(2)
    assert (
        _start(client, env["session_id"], first_slot_id, env["ta_headers"])
        .status_code
        == 200
    )

    saved = _save_draft(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 9}
            ],
            "feedback_notes": "SECRET DRAFT FEEDBACK",
        },
    )
    assert saved.status_code == 200, saved.text

    draft_read = _get_student_evaluation(
        client, env["session_id"], student_headers
    )
    assert_error_envelope(draft_read, 404, "evaluation_not_found")
    assert "SECRET DRAFT FEEDBACK" not in draft_read.text

    live = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_headers,
    )
    assert live.status_code == 200, live.text
    for forbidden in (
        "SECRET DRAFT FEEDBACK",
        "feedback_notes",
        "awarded_score",
        "raw_weighted_score",
    ):
        assert forbidden not in live.text

    peer_read = _get_student_evaluation(
        client, env["session_id"], peer_headers
    )
    assert_error_envelope(peer_read, 404, "evaluation_not_found")
    assert "SECRET DRAFT FEEDBACK" not in peer_read.text

    outsider_read = _get_student_evaluation(
        client, env["session_id"], outsider_headers
    )
    assert_error_envelope(outsider_read, 404, "booking_not_found")
    missing_session = _get_student_evaluation(
        client, 999999, student_headers
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    unauth = _get_student_evaluation(client, env["session_id"], {})
    assert_error_envelope(unauth, 401, "not_authenticated")
    for headers in (env["ta_headers"], env["instructor_headers"]):
        staff_attempt = _get_student_evaluation(
            client, env["session_id"], headers
        )
        assert_error_envelope(staff_attempt, 403, "forbidden")
    student_staff_attempt = _get_staff_evaluation(
        client, env["session_id"], first_slot_id, student_headers
    )
    assert_error_envelope(student_staff_attempt, 403, "forbidden")

    clock.current = _at(16)
    completed = _complete(
        client,
        env["session_id"],
        first_slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "SECRET FINAL FEEDBACK",
        },
    )
    assert completed.status_code == 200, completed.text

    own_read = _get_student_evaluation(
        client, env["session_id"], student_headers
    )
    assert own_read.status_code == 200, own_read.text
    assert "SECRET FINAL FEEDBACK" not in own_read.text
    assert "feedback_notes" not in own_read.text
    assert "evaluator_id" not in own_read.text
    body = own_read.json()
    assert body["raw_weighted_score"] == 62.0
    assert body["final_score"] == 62.0
    assert [score["awarded_score"] for score in body["criterion_scores"]] == [
        8.0,
        5.0,
    ]
    assert "SECRET FINAL FEEDBACK" not in live.text

    peer_after = _get_student_evaluation(
        client, env["session_id"], peer_headers
    )
    assert_error_envelope(peer_after, 404, "evaluation_not_found")
    assert peer["id"] != student["id"]
    assert outsider["id"] not in {student["id"], peer["id"]}

    live_after = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/live",
        headers=student_headers,
    )
    assert live_after.status_code == 200, live_after.text
    assert "SECRET FINAL FEEDBACK" not in live_after.text
    assert "raw_weighted_score" not in live_after.text
    assert "final_score" not in live_after.text


def test_concurrent_complete_finalizes_evaluation_once(client, app, clock) -> None:
    env = _prepare_in_progress(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    clock.current = _at(15)
    barrier = threading.Barrier(2)
    url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}/complete"
    )
    payload = {
        "criterion_scores": [
            {"criterion_id": code_id, "awarded_score": 8},
            {"criterion_id": viva_id, "awarded_score": 5},
        ],
        "feedback_notes": "Concurrent finalization",
    }

    def attempt():
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.post(
                url, headers=env["ta_headers"], json=payload
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(lambda _: attempt(), range(2)))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409]
    loser = next(
        response for response in responses if response.status_code == 409
    )
    assert_error_envelope(loser, 409, "slot_not_in_progress")

    events = client.get(
        f"/api/v1/sessions/{env['session_id']}/lanes/{env['lane_id']}/queue-events",
        headers=env["instructor_headers"],
    )
    assert events.status_code == 200, events.text
    assert [event["event_type"] for event in events.json()] == [
        "check_in",
        "start",
        "complete",
    ]
    final = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert final.status_code == 200, final.text
    body = final.json()
    assert body["finalized"] is True
    assert body["raw_weighted_score"] == 62.0
    assert body["final_score"] == 62.0
    assert body["feedback_notes"] == "Concurrent finalization"
    student_read = _get_student_evaluation(
        client, env["session_id"], env["student_headers"]
    )
    assert student_read.status_code == 200, student_read.text
    assert student_read.json()["id"] == body["id"]


def test_draft_scores_and_feedback_can_be_saved_and_updated_before_finalization(
    client, clock
) -> None:
    env = _prepare_in_progress(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")

    missing = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert_error_envelope(missing, 404, "evaluation_not_found")

    first = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 7}
            ],
            "feedback_notes": "Draft note",
        },
    )
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["session_id"] == env["session_id"]
    assert body["slot_id"] == env["slot_id"]
    assert body["evaluator_id"] == env["ta_id"]
    assert body["finalized"] is False
    assert body["finalized_at"] is None
    assert body["raw_weighted_score"] is None
    assert body["penalty_percent"] == 0.0
    assert body["penalty_applied"] is False
    assert body["final_score"] is None
    assert body["feedback_notes"] == "Draft note"
    assert body["criterion_scores"] == [
        {
            "criterion_id": code_id,
            "title": "Code",
            "max_score": 10.0,
            "weight_percent": 40.0,
            "display_order": 1,
            "awarded_score": 7.0,
        }
    ]
    evaluation_id = body["id"]

    second = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "Updated note",
        },
    )
    assert second.status_code == 200, second.text
    updated = second.json()
    assert updated["id"] == evaluation_id
    assert updated["evaluator_id"] == env["ta_id"]
    assert updated["finalized"] is False
    assert updated["finalized_at"] is None
    assert updated["raw_weighted_score"] is None
    assert updated["final_score"] is None
    assert updated["feedback_notes"] == "Updated note"
    assert updated["criterion_scores"] == [
        {
            "criterion_id": code_id,
            "title": "Code",
            "max_score": 10.0,
            "weight_percent": 40.0,
            "display_order": 1,
            "awarded_score": 8.0,
        },
        {
            "criterion_id": viva_id,
            "title": "Viva",
            "max_score": 10.0,
            "weight_percent": 60.0,
            "display_order": 2,
            "awarded_score": 5.0,
        },
    ]

    feedback_only = _save_draft(
        client,
        env["session_id"],
        env["slot_id"],
        env["ta_headers"],
        {"feedback_notes": "Edited again"},
    )
    assert feedback_only.status_code == 200, feedback_only.text
    final = feedback_only.json()
    assert final["id"] == evaluation_id
    assert final["feedback_notes"] == "Edited again"
    assert [score["awarded_score"] for score in final["criterion_scores"]] == [
        8.0,
        5.0,
    ]

    fetched = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["ta_headers"]
    )
    assert fetched.status_code == 200, fetched.text
    assert fetched.json() == final
