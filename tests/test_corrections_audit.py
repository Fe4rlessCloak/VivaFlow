from typing import Any

from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
)
from tests.test_submission_import import (
    _activate,
    _at,
    _book,
    _bootstrap,
    _check_in,
    _complete,
    _get_staff_evaluation,
    _iso,
    _register_student,
    _start,
    _upload_csv,
)


def _criterion_id(env: dict[str, Any], title: str) -> int:
    return next(
        criterion["id"]
        for criterion in env["criteria"]
        if criterion["title"] == title
    )


def _setup_finalized(
    client,
    clock,
    *,
    suffix: str = "corr",
    late_at: str | None = "2026-01-20T09:45:00Z",
    rubric: list[tuple[str, float, float]] | None = None,
    scores_by_title: dict[str, float] | None = None,
    feedback: str | None = "Original feedback",
    deadline: str | None = "2026-01-20T09:00:00Z",
    tiers: list[dict[str, Any]] | None = None,
    second_ta_suffix: str | None = None,
) -> dict[str, Any]:
    env = _bootstrap(
        client,
        clock,
        rubric=rubric,
        submission_deadline=deadline,
        penalty_tiers=tiers,
        second_ta_suffix=second_ta_suffix,
    )
    student, student_headers = _register_student(client, suffix)
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    if late_at is not None:
        uploaded = _upload_csv(
            client,
            env["session_id"],
            env["instructor_headers"],
            "reg_no,submitted_at\n"
            f"FA23-BCS-Q11-{suffix.upper()},{late_at}\n",
        )
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["rows"][0]["outcome"] == "applied"
    _activate(client, env, clock)
    clock.current = _at(1)
    _check_in(client, env["session_id"], slot_id, student_headers)
    clock.current = _at(2)
    _start(client, env["session_id"], slot_id, env["ta_headers"])
    clock.current = _at(20)
    scores = scores_by_title or {"Code": 8, "Viva": 5}
    payload: dict[str, Any] = {
        "criterion_scores": [
            {
                "criterion_id": criterion["id"],
                "awarded_score": scores[criterion["title"]],
            }
            for criterion in env["criteria"]
        ]
    }
    if feedback is not None:
        payload["feedback_notes"] = feedback
    _complete(client, env["session_id"], slot_id, env["ta_headers"], payload)
    env.update(
        student=student,
        student_headers=student_headers,
        slot_id=slot_id,
        evaluation=_get_staff_evaluation(
            client, env["session_id"], slot_id, env["ta_headers"]
        ),
    )
    return env


def _correct(
    client,
    env: dict[str, Any],
    payload: dict[str, Any],
    headers: dict[str, str] | None = None,
):
    return client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}"
        "/evaluation/corrections",
        headers=env["instructor_headers"] if headers is None else headers,
        json=payload,
    )


def _read_audit_logs(
    client,
    env: dict[str, Any],
    headers: dict[str, str] | None = None,
    **params: Any,
):
    return client.get(
        f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}"
        "/evaluation/audit-logs",
        headers=env["instructor_headers"] if headers is None else headers,
        params=params,
    )


def _provision_other_instructor(client, clock, suffix: str = "other"):
    email = f"instructor.{suffix}.q12@vivaflow.dev"
    user_id = provision_user(
        now=clock.now(),
        role="instructor",
        full_name=f"Dr {suffix.title()} Instructor",
        registration_number=f"STAFF-INS-Q12-{suffix.upper()}",
        email=email,
        password="other-instructor-pass",
    )
    token = login_token(client, email, "other-instructor-pass")
    return user_id, auth_headers(token)


def _provision_unassigned_ta(client, clock, suffix: str = "extra"):
    email = f"ta.{suffix}.q12@vivaflow.dev"
    user_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-Q12-{suffix.upper()}",
        email=email,
        password="unassigned-ta-pass",
    )
    token = login_token(client, email, "unassigned-ta-pass")
    return user_id, auth_headers(token)


def test_owner_corrects_finalized_score_and_audit_trail_records_changes(
    client, clock
) -> None:
    env = _setup_finalized(client, clock)
    code_id = _criterion_id(env, "Code")
    original = env["evaluation"]
    assert original["raw_weighted_score"] == 62.0
    assert original["penalty_percent"] == 10.0
    assert original["penalty_applied"] is True
    assert original["final_score"] == 55.8

    clock.current = _at(35)
    response = _correct(
        client,
        env,
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 10}
            ],
            "reason": "Misread rubric for code criterion",
        },
    )
    assert response.status_code == 200, response.text
    corrected = response.json()
    assert corrected["id"] == original["id"]
    assert corrected["finalized"] is True
    assert corrected["finalized_at"] == original["finalized_at"]
    assert corrected["evaluator_id"] == env["ta_id"]
    assert corrected["feedback_notes"] == "Original feedback"
    assert corrected["raw_weighted_score"] == 70.0
    assert corrected["penalty_percent"] == 10.0
    assert corrected["penalty_applied"] is True
    assert corrected["penalty_overridden"] is False
    assert corrected["final_score"] == 63.0
    assert [
        (score["criterion_id"], score["awarded_score"])
        for score in corrected["criterion_scores"]
    ] == [(code_id, 10.0), (_criterion_id(env, "Viva"), 5.0)]

    fetched = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["instructor_headers"]
    )
    assert fetched == corrected

    audit = _read_audit_logs(client, env)
    assert audit.status_code == 200, audit.text
    entries = audit.json()
    reason = "Misread rubric for code criterion"
    assert [
        (
            entry["field"],
            entry["criterion_id"],
            entry["previous_value"],
            entry["new_value"],
            entry["changed_by_id"],
            entry["reason"],
            entry["changed_at"],
            entry["evaluation_id"],
        )
        for entry in entries
    ] == [
        (
            "criterion_score",
            code_id,
            8.0,
            10.0,
            env["instructor_id"],
            reason,
            _iso(_at(35)),
            original["id"],
        ),
        (
            "raw_weighted_score",
            None,
            62.0,
            70.0,
            env["instructor_id"],
            reason,
            _iso(_at(35)),
            original["id"],
        ),
        (
            "final_score",
            None,
            55.8,
            63.0,
            env["instructor_id"],
            reason,
            _iso(_at(35)),
            original["id"],
        ),
    ]
    assert [entry["id"] for entry in entries] == sorted(
        entry["id"] for entry in entries
    )
