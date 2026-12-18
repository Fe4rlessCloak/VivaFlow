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


def test_finalized_corrections_enforce_owner_permission_and_validation(
    client, clock
) -> None:
    env = _setup_finalized(
        client, clock, second_ta_suffix="two", suffix="perm"
    )
    code_id = _criterion_id(env, "Code")
    _, other_instructor_headers = _provision_other_instructor(client, clock)
    _, unassigned_ta_headers = _provision_unassigned_ta(client, clock)
    original = env["evaluation"]
    valid_payload = {
        "criterion_scores": [
            {"criterion_id": code_id, "awarded_score": 9}
        ],
        "reason": "Owner correction",
    }

    assert_error_envelope(
        _correct(client, env, valid_payload, headers={}),
        401,
        "not_authenticated",
    )
    for headers, status_code, code in (
        (env["ta_headers"], 403, "forbidden"),
        (env["second_ta"]["headers"], 403, "forbidden"),
        (unassigned_ta_headers, 403, "forbidden"),
        (env["student_headers"], 403, "forbidden"),
        (other_instructor_headers, 404, "session_not_found"),
    ):
        response = _correct(client, env, valid_payload, headers=headers)
        assert_error_envelope(response, status_code, code)

    validation_cases: list[dict[str, Any]] = [
        {"criterion_scores": [{"criterion_id": code_id, "awarded_score": 9}]},
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 9}
            ],
            "reason": "",
        },
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 9}
            ],
            "reason": "   ",
        },
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 9}
            ],
            "reason": None,
        },
        {"reason": "Nothing supplied"},
        {"criterion_scores": None, "reason": "Null scores"},
        {"penalty_percent": None, "reason": "Null penalty"},
        {"criterion_scores": [], "reason": "Empty scores"},
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": "9"}
            ],
            "reason": "String score",
        },
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": True}
            ],
            "reason": "Boolean score",
        },
        {"penalty_percent": -1, "reason": "Negative penalty"},
        {"penalty_percent": 100.01, "reason": "Too high penalty"},
        {"penalty_percent": "10", "reason": "String penalty"},
        {"penalty_percent": True, "reason": "Boolean penalty"},
    ]
    for payload in validation_cases:
        response = _correct(client, env, payload)
        assert_error_envelope(response, 422, "validation_error")

    # Unknown/duplicate/range checks are service-level 422 errors, still
    # through the public error envelope.
    for payload, code in (
        (
            {
                "criterion_scores": [
                    {"criterion_id": 999999, "awarded_score": 9}
                ],
                "reason": "Unknown criterion",
            },
            "unknown_rubric_criterion",
        ),
        (
            {
                "criterion_scores": [
                    {"criterion_id": code_id, "awarded_score": 4},
                    {"criterion_id": code_id, "awarded_score": 5},
                ],
                "reason": "Duplicate criterion",
            },
            "duplicate_criterion_score",
        ),
        (
            {
                "criterion_scores": [
                    {"criterion_id": code_id, "awarded_score": 10.01}
                ],
                "reason": "Out of range",
            },
            "criterion_score_out_of_range",
        ),
        (
            {
                "criterion_scores": [
                    {"criterion_id": code_id, "awarded_score": -0.01}
                ],
                "reason": "Out of range",
            },
            "criterion_score_out_of_range",
        ),
    ):
        response = _correct(client, env, payload)
        assert_error_envelope(response, 422, code)

    for raw_suffix, field in (
        ("NaN", "score"),
        ("Infinity", "score"),
        ("NaN", "penalty"),
        ("Infinity", "penalty"),
    ):
        if field == "score":
            raw_body = (
                '{"criterion_scores": [{"criterion_id": '
                f"{code_id}, "
                f'"awarded_score": {raw_suffix}' + '}], "reason": "Non-finite"}'
            )
        else:
            raw_body = (
                '{"penalty_percent": '
                + raw_suffix
                + ', "reason": "Non-finite"}'
            )
        response = client.post(
            f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}"
            "/evaluation/corrections",
            headers={
                **env["instructor_headers"],
                "Content-Type": "application/json",
            },
            content=raw_body,
        )
        assert_error_envelope(response, 422, "validation_error")

    unchanged = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["instructor_headers"]
    )
    assert unchanged == original
    assert _read_audit_logs(client, env).json() == []


def test_correction_requires_finalized_evaluation_and_preserves_draft_flow(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    _, student_headers = _register_student(client, "draft")
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    _check_in(client, env["session_id"], slot_id, student_headers)
    clock.current = _at(2)
    _start(client, env["session_id"], slot_id, env["ta_headers"])
    draft_url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/evaluation"
    )

    draft = client.put(
        draft_url,
        headers=env["ta_headers"],
        json={
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 6},
                {"criterion_id": viva_id, "awarded_score": 5},
            ],
            "feedback_notes": "TA draft",
        },
    )
    assert draft.status_code == 200, draft.text
    draft_id = draft.json()["id"]

    correction = _correct(
        client,
        {**env, "slot_id": slot_id},
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8}
            ],
            "reason": "Attempt before finalization",
        },
    )
    assert_error_envelope(correction, 409, "evaluation_not_finalized")

    missing_slot = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/999999/evaluation/corrections",
        headers=env["instructor_headers"],
        json={"feedback_notes": "x", "reason": "Missing slot"},
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")
    missing_session = client.post(
        "/api/v1/sessions/999999/slots/1/evaluation/corrections",
        headers=env["instructor_headers"],
        json={"feedback_notes": "x", "reason": "Missing session"},
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_eval = _correct(
        client,
        {**env, "slot_id": env["slots"][1]["id"]},
        {"feedback_notes": "x", "reason": "No evaluation yet"},
    )
    assert_error_envelope(missing_eval, 404, "evaluation_not_found")

    # Draft editing by the assigned TA continues through the draft route.
    edited = client.put(
        draft_url,
        headers=env["ta_headers"],
        json={"feedback_notes": "TA edit while in progress"},
    )
    assert edited.status_code == 200, edited.text
    assert edited.json()["id"] == draft_id
    assert edited.json()["finalized"] is False
    assert edited.json()["feedback_notes"] == "TA edit while in progress"

    clock.current = _at(15)
    completed = _complete(
        client, env["session_id"], slot_id, env["ta_headers"], {}
    )
    assert completed.status_code == 200, completed.text
    ta_locked = _correct(
        client,
        {**env, "slot_id": slot_id},
        {"feedback_notes": "TA tries after finalize", "reason": "Late edit"},
        headers=env["ta_headers"],
    )
    assert_error_envelope(ta_locked, 403, "forbidden")


def test_owner_overrides_penalty_percent_with_validation_and_zero_floor(
    client, clock
) -> None:
    env = _setup_finalized(client, clock)
    original = env["evaluation"]
    assert original["raw_weighted_score"] == 62.0
    assert original["penalty_percent"] == 10.0
    assert original["final_score"] == 55.8
    assert original["penalty_overridden"] is False

    clock.current = _at(30)
    overridden = _correct(
        client,
        env,
        {
            "penalty_percent": 25,
            "reason": "Approved late-penalty override",
        },
    )
    assert overridden.status_code == 200, overridden.text
    body = overridden.json()
    assert body["raw_weighted_score"] == 62.0
    assert body["penalty_percent"] == 25.0
    assert body["penalty_applied"] is True
    assert body["penalty_overridden"] is True
    assert body["final_score"] == 46.5

    entries = _read_audit_logs(client, env).json()
    assert [
        (
            entry["field"],
            entry["criterion_id"],
            entry["previous_value"],
            entry["new_value"],
            entry["changed_by_id"],
            entry["reason"],
            entry["changed_at"],
        )
        for entry in entries
    ] == [
        (
            "penalty_percent",
            None,
            10.0,
            25.0,
            env["instructor_id"],
            "Approved late-penalty override",
            _iso(_at(30)),
        ),
        (
            "final_score",
            None,
            55.8,
            46.5,
            env["instructor_id"],
            "Approved late-penalty override",
            _iso(_at(30)),
        ),
    ]

    clock.current = _at(32)
    floored = _correct(
        client, env, {"penalty_percent": 100, "reason": "Full penalty"}
    )
    assert floored.status_code == 200, floored.text
    floored_body = floored.json()
    assert floored_body["penalty_percent"] == 100.0
    assert floored_body["penalty_applied"] is True
    assert floored_body["final_score"] == 0.0
    assert floored_body["penalty_overridden"] is True

    clock.current = _at(34)
    cleared = _correct(
        client, env, {"penalty_percent": 0, "reason": "Penalty waived"}
    )
    assert cleared.status_code == 200, cleared.text
    cleared_body = cleared.json()
    assert cleared_body["penalty_percent"] == 0.0
    assert cleared_body["penalty_applied"] is False
    assert cleared_body["final_score"] == 62.0
    assert cleared_body["penalty_overridden"] is True

    for invalid in (-0.01, 100.01, 150, "10", True):
        rejected = _correct(
            client,
            env,
            {"penalty_percent": invalid, "reason": "Invalid penalty"},
        )
        assert_error_envelope(rejected, 422, "validation_error")

    all_entries = _read_audit_logs(client, env).json()
    assert [
        (entry["field"], entry["previous_value"], entry["new_value"])
        for entry in all_entries
    ] == [
        ("penalty_percent", 10.0, 25.0),
        ("final_score", 55.8, 46.5),
        ("penalty_percent", 25.0, 100.0),
        ("final_score", 46.5, 0.0),
        ("penalty_percent", 100.0, 0.0),
        ("final_score", 0.0, 62.0),
    ]
    unchanged = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["instructor_headers"]
    )
    assert unchanged == cleared_body


def test_combined_score_feedback_and_penalty_correction_audits_each_change(
    client, clock
) -> None:
    env = _setup_finalized(client, clock)
    code_id = _criterion_id(env, "Code")
    viva_id = _criterion_id(env, "Viva")
    clock.current = _at(40)
    combined = _correct(
        client,
        env,
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 10}
            ],
            "feedback_notes": "Corrected feedback",
            "penalty_percent": 20,
            "reason": "Combined correction",
        },
    )
    assert combined.status_code == 200, combined.text
    body = combined.json()
    assert body["raw_weighted_score"] == 70.0
    assert body["penalty_percent"] == 20.0
    assert body["penalty_applied"] is True
    assert body["penalty_overridden"] is True
    assert body["final_score"] == 56.0
    assert body["feedback_notes"] == "Corrected feedback"

    entries = _read_audit_logs(client, env).json()
    assert [
        (
            entry["field"],
            entry["criterion_id"],
            entry["previous_value"],
            entry["new_value"],
            entry["reason"],
            entry["changed_at"],
        )
        for entry in entries
    ] == [
        (
            "criterion_score",
            code_id,
            8.0,
            10.0,
            "Combined correction",
            _iso(_at(40)),
        ),
        (
            "feedback_notes",
            None,
            "Original feedback",
            "Corrected feedback",
            "Combined correction",
            _iso(_at(40)),
        ),
        (
            "penalty_percent",
            None,
            10.0,
            20.0,
            "Combined correction",
            _iso(_at(40)),
        ),
        (
            "raw_weighted_score",
            None,
            62.0,
            70.0,
            "Combined correction",
            _iso(_at(40)),
        ),
        (
            "final_score",
            None,
            55.8,
            56.0,
            "Combined correction",
            _iso(_at(40)),
        ),
    ]

    clock.current = _at(45)
    later = _correct(
        client,
        env,
        {
            "criterion_scores": [
                {"criterion_id": viva_id, "awarded_score": 10}
            ],
            "reason": "Recheck viva score",
        },
    )
    assert later.status_code == 200, later.text
    later_body = later.json()
    assert later_body["raw_weighted_score"] == 100.0
    assert later_body["penalty_percent"] == 20.0
    assert later_body["final_score"] == 80.0
    assert later_body["penalty_overridden"] is True
    assert later_body["feedback_notes"] == "Corrected feedback"

    all_entries = _read_audit_logs(client, env).json()
    assert [entry["changed_at"] for entry in all_entries] == [
        _iso(_at(40)),
        _iso(_at(40)),
        _iso(_at(40)),
        _iso(_at(40)),
        _iso(_at(40)),
        _iso(_at(45)),
        _iso(_at(45)),
        _iso(_at(45)),
    ]
    assert [
        (entry["field"], entry["previous_value"], entry["new_value"])
        for entry in all_entries[5:]
    ] == [
        ("criterion_score", 5.0, 10.0),
        ("raw_weighted_score", 70.0, 100.0),
        ("final_score", 56.0, 80.0),
    ]
    assert all_entries[5]["criterion_id"] == viva_id


def test_feedback_only_correction_and_clearing_notes(client, clock) -> None:
    env = _setup_finalized(client, clock)
    clock.current = _at(28)
    updated = _correct(
        client,
        env,
        {"feedback_notes": "Clarified feedback", "reason": "Wording fix"},
    )
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["feedback_notes"] == "Clarified feedback"
    assert body["raw_weighted_score"] == 62.0
    assert body["penalty_percent"] == 10.0
    assert body["final_score"] == 55.8
    assert body["penalty_overridden"] is False

    entries = _read_audit_logs(client, env).json()
    assert entries == [
        {
            "id": entries[0]["id"],
            "evaluation_id": body["id"],
            "changed_by_id": env["instructor_id"],
            "field": "feedback_notes",
            "criterion_id": None,
            "previous_value": "Original feedback",
            "new_value": "Clarified feedback",
            "reason": "Wording fix",
            "changed_at": _iso(_at(28)),
        }
    ]

    clock.current = _at(31)
    cleared = _correct(
        client, env, {"feedback_notes": None, "reason": "Feedback withdrawn"}
    )
    assert cleared.status_code == 200, cleared.text
    cleared_body = cleared.json()
    assert cleared_body["feedback_notes"] is None
    assert cleared_body["raw_weighted_score"] == 62.0
    assert cleared_body["final_score"] == 55.8
    assert cleared_body["updated_at"] != body["updated_at"]

    entries_after = _read_audit_logs(client, env).json()
    assert [
        (
            entry["field"],
            entry["previous_value"],
            entry["new_value"],
            entry["reason"],
            entry["changed_at"],
        )
        for entry in entries_after
    ] == [
        (
            "feedback_notes",
            "Original feedback",
            "Clarified feedback",
            "Wording fix",
            _iso(_at(28)),
        ),
        (
            "feedback_notes",
            "Clarified feedback",
            None,
            "Feedback withdrawn",
            _iso(_at(31)),
        ),
    ]


def test_correction_recomputes_with_decimal_half_up_rounding(
    client, clock
) -> None:
    env = _setup_finalized(
        client,
        clock,
        rubric=[("Only", 20, 100)],
        scores_by_title={"Only": 12.41},
        late_at="2026-01-20T09:45:00Z",
    )
    original = env["evaluation"]
    assert original["raw_weighted_score"] == 62.05
    assert original["penalty_percent"] == 10.0
    assert original["final_score"] == 55.85

    clock.current = _at(36)
    overridden = _correct(
        client,
        env,
        {"penalty_percent": 5, "reason": "Reduced approved penalty"},
    )
    assert overridden.status_code == 200, overridden.text
    body = overridden.json()
    assert body["raw_weighted_score"] == 62.05
    assert body["penalty_percent"] == 5.0
    assert body["final_score"] == 58.95


def test_audit_trail_is_chronological_scoped_paginated_and_append_only(
    client, clock
) -> None:
    env = _setup_finalized(
        client, clock, suffix="audit", second_ta_suffix="two"
    )
    code_id = _criterion_id(env, "Code")
    _, other_instructor_headers = _provision_other_instructor(client, clock)
    _, unassigned_ta_headers = _provision_unassigned_ta(client, clock)

    empty = _read_audit_logs(client, env)
    assert empty.status_code == 200, empty.text
    assert empty.json() == []

    clock.current = _at(30)
    first = _correct(
        client,
        env,
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 9}
            ],
            "reason": "First correction",
        },
    )
    assert first.status_code == 200, first.text
    assert first.json()["raw_weighted_score"] == 66.0
    assert first.json()["final_score"] == 59.4

    clock.current = _at(40)
    second = _correct(
        client,
        env,
        {"penalty_percent": 20, "reason": "Second correction"},
    )
    assert second.status_code == 200, second.text
    assert second.json()["raw_weighted_score"] == 66.0
    assert second.json()["final_score"] == 52.8

    owner_read = _read_audit_logs(client, env)
    assert owner_read.status_code == 200, owner_read.text
    entries = owner_read.json()
    assert [
        (entry["field"], entry["previous_value"], entry["new_value"], entry["changed_at"])
        for entry in entries
    ] == [
        ("criterion_score", 8.0, 9.0, _iso(_at(30))),
        ("raw_weighted_score", 62.0, 66.0, _iso(_at(30))),
        ("final_score", 55.8, 59.4, _iso(_at(30))),
        ("penalty_percent", 10.0, 20.0, _iso(_at(40))),
        ("final_score", 59.4, 52.8, _iso(_at(40))),
    ]

    ta_read = _read_audit_logs(client, env, headers=env["ta_headers"])
    assert ta_read.status_code == 200, ta_read.text
    assert ta_read.json() == entries

    page = _read_audit_logs(client, env, limit=2, offset=1)
    assert page.status_code == 200, page.text
    assert page.json() == entries[1:3]

    assert_error_envelope(
        _read_audit_logs(client, env, headers={}),
        401,
        "not_authenticated",
    )
    for headers, status_code, code in (
        (env["student_headers"], 403, "forbidden"),
        (other_instructor_headers, 404, "session_not_found"),
        (unassigned_ta_headers, 404, "session_not_found"),
        (env["second_ta"]["headers"], 404, "lane_not_found"),
    ):
        response = _read_audit_logs(client, env, headers=headers)
        assert_error_envelope(response, status_code, code)

    missing_eval = _read_audit_logs(
        client, {**env, "slot_id": env["slots"][1]["id"]}
    )
    assert_error_envelope(missing_eval, 404, "evaluation_not_found")
    missing_slot = _read_audit_logs(
        client, {**env, "slot_id": 999999}
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")

    audit_url = (
        f"/api/v1/sessions/{env['session_id']}/slots/{env['slot_id']}"
        "/evaluation/audit-logs"
    )
    for response in (
        client.delete(audit_url, headers=env["instructor_headers"]),
        client.put(
            audit_url,
            headers=env["instructor_headers"],
            json={"reason": "Attempt mutation"},
        ),
        client.patch(
            audit_url,
            headers=env["instructor_headers"],
            json={"reason": "Attempt mutation"},
        ),
    ):
        assert_error_envelope(response, 405, "method_not_allowed")

    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200, openapi.text
    methods = {
        path: sorted(operation.keys())
        for path, operation in openapi.json()["paths"].items()
        if "audit-logs" in path
    }
    assert methods == {
        "/api/v1/sessions/{session_id}/slots/{slot_id}/evaluation/audit-logs": [
            "get"
        ]
    }
    correction_methods = {
        path: sorted(operation.keys())
        for path, operation in openapi.json()["paths"].items()
        if "evaluation/corrections" in path
    }
    assert correction_methods == {
        "/api/v1/sessions/{session_id}/slots/{slot_id}/evaluation/corrections": [
            "post"
        ]
    }

    after_attempts = _read_audit_logs(client, env)
    assert after_attempts.status_code == 200, after_attempts.text
    assert after_attempts.json() == entries


def test_completed_session_rejects_corrections_and_penalty_override(
    client, clock
) -> None:
    env = _setup_finalized(client, clock)
    original = env["evaluation"]

    completed = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text

    clock.current = _at(60)
    code_id = _criterion_id(env, "Code")
    score_attempt = _correct(
        client,
        env,
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 1}
            ],
            "reason": "After completion",
        },
    )
    assert_error_envelope(score_attempt, 409, "session_not_active")

    penalty_attempt = _correct(
        client,
        env,
        {"penalty_percent": 0, "reason": "Override after completion"},
    )
    assert_error_envelope(penalty_attempt, 409, "session_not_active")

    audit = _read_audit_logs(client, env)
    assert audit.status_code == 200, audit.text
    assert audit.json() == []

    staff_read = _get_staff_evaluation(
        client, env["session_id"], env["slot_id"], env["instructor_headers"]
    )
    assert staff_read == original

    student_read = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/evaluation",
        headers=env["student_headers"],
    )
    assert student_read.status_code == 200, student_read.text
    body = student_read.json()
    assert body["raw_weighted_score"] == original["raw_weighted_score"]
    assert body["penalty_percent"] == original["penalty_percent"]
    assert body["final_score"] == original["final_score"]
    assert "feedback_notes" not in body


def test_analytics_penalty_override_count_tracks_overridden_evaluations(
    client, clock
) -> None:
    env = _setup_finalized(client, clock)
    analytics_url = f"/api/v1/sessions/{env['session_id']}/analytics"

    before = client.get(analytics_url, headers=env["instructor_headers"])
    assert before.status_code == 200, before.text
    assert before.json()["penalty"]["override_count"] == 0

    clock.current = _at(30)
    first = _correct(
        client,
        env,
        {"penalty_percent": 25, "reason": "Adjust late penalty"},
    )
    assert first.status_code == 200, first.text
    across_override = client.get(analytics_url, headers=env["instructor_headers"])
    assert across_override.status_code == 200, across_override.text
    assert across_override.json()["penalty"]["override_count"] == 1

    clock.current = _at(32)
    second = _correct(
        client,
        env,
        {"criterion_scores": [{"criterion_id": _criterion_id(env, "Viva"), "awarded_score": 6}], "reason": "Score review"},
    )
    assert second.status_code == 200, second.text
    after_score_correction = client.get(
        analytics_url, headers=env["instructor_headers"]
    )
    assert after_score_correction.status_code == 200, after_score_correction.text
    assert after_score_correction.json()["penalty"]["override_count"] == 1
