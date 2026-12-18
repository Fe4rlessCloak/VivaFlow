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
