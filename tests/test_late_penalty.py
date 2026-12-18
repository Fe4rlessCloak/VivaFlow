from typing import Any

import pytest

from tests.test_submission_import import (
    T0,
    _at,
    _bootstrap,
    _book,
    _check_in,
    _complete,
    _get_staff_evaluation,
    _read_session,
    _register_student,
    _start,
    _upload_csv,
    _activate,
)


def _finalize_new_session(
    client,
    clock,
    *,
    tiers: list[dict[str, Any]] | None,
    deadline: str = "2026-01-20T09:00:00Z",
    submission_at: str | None = None,
    rubric: list[tuple[str, float, float]] | None = None,
    awarded_by_title: dict[str, float] | None = None,
) -> dict[str, Any]:
    env = _bootstrap(
        client,
        clock,
        penalty_tiers=tiers,
        submission_deadline=deadline,
        rubric=rubric,
    )
    student, student_headers = _register_student(client, "late")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)

    if submission_at is not None:
        uploaded = _upload_csv(
            client,
            env["session_id"],
            env["instructor_headers"],
            "reg_no,submitted_at\n"
            f"FA23-BCS-Q11-LATE,{submission_at}\n",
        )
        assert uploaded.status_code == 201, uploaded.text
        assert uploaded.json()["rows"][0]["outcome"] == "applied"

    _activate(client, env, clock)
    clock.current = _at(1)
    _check_in(client, env["session_id"], slot_id, student_headers)
    clock.current = _at(2)
    _start(client, env["session_id"], slot_id, env["ta_headers"])
    clock.current = _at(20)
    scores = awarded_by_title or {"Code": 8, "Viva": 5}
    _complete(
        client,
        env["session_id"],
        slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {
                    "criterion_id": criterion["id"],
                    "awarded_score": scores[criterion["title"]],
                }
                for criterion in env["criteria"]
            ]
        },
    )
    evaluation = _get_staff_evaluation(
        client, env["session_id"], slot_id, env["ta_headers"]
    )
    return {
        "env": env,
        "student_id": student["id"],
        "student_headers": student_headers,
        "slot_id": slot_id,
        "evaluation": evaluation,
    }


DEFAULT_TIERS = [
    {"min_late_minutes": 1, "penalty_percent": 10},
    {"min_late_minutes": 1440, "penalty_percent": 20},
]


def test_missing_submission_timestamp_incurs_no_penalty(client, clock) -> None:
    result = _finalize_new_session(client, clock, tiers=DEFAULT_TIERS)
    evaluation = result["evaluation"]
    assert evaluation["raw_weighted_score"] == 62.0
    assert evaluation["penalty_percent"] == 0.0
    assert evaluation["penalty_applied"] is False
    assert evaluation["final_score"] == 62.0


def test_submission_exactly_on_deadline_incurs_no_penalty(
    client, clock
) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=DEFAULT_TIERS,
        submission_at="2026-01-20T09:00:00Z",
    )
    evaluation = result["evaluation"]
    assert evaluation["penalty_percent"] == 0.0
    assert evaluation["penalty_applied"] is False
    assert evaluation["final_score"] == 62.0


def test_no_penalty_tiers_means_no_late_penalty(client, clock) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[],
        submission_at="2026-01-20T09:45:00Z",
    )
    evaluation = result["evaluation"]
    assert evaluation["penalty_percent"] == 0.0
    assert evaluation["penalty_applied"] is False
    assert evaluation["final_score"] == 62.0


@pytest.mark.parametrize(
    "submission_at,expected_percent,expected_applied,expected_final",
    [
        ("2026-01-20T09:00:59Z", 0.0, False, 62.0),
        ("2026-01-20T09:01:00Z", 10.0, True, 55.8),
        ("2026-01-20T09:29:59Z", 10.0, True, 55.8),
        ("2026-01-20T09:30:00Z", 20.0, True, 49.6),
        ("2026-01-20T09:59:59Z", 20.0, True, 49.6),
        ("2026-01-21T08:59:59Z", 20.0, True, 49.6),
        ("2026-01-21T09:00:00Z", 50.0, True, 31.0),
    ],
)
def test_penalty_selects_greatest_tier_threshold_at_boundaries(
    client,
    clock,
    submission_at: str,
    expected_percent: float,
    expected_applied: bool,
    expected_final: float,
) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[
            {"min_late_minutes": 1, "penalty_percent": 10},
            {"min_late_minutes": 30, "penalty_percent": 20},
            {"min_late_minutes": 1440, "penalty_percent": 50},
        ],
        submission_at=submission_at,
    )
    evaluation = result["evaluation"]
    assert evaluation["raw_weighted_score"] == 62.0
    assert evaluation["penalty_percent"] == expected_percent
    assert evaluation["penalty_applied"] is expected_applied
    assert evaluation["final_score"] == expected_final


@pytest.mark.parametrize(
    "submission_at,expected_percent,expected_applied,expected_final",
    [
        ("2026-01-20T09:00:00Z", 0.0, False, 62.0),
        ("2026-01-20T09:00:30Z", 15.0, True, 52.7),
    ],
)
def test_zero_minute_tier_matches_any_late_submission_but_not_exact_deadline(
    client,
    clock,
    submission_at: str,
    expected_percent: float,
    expected_applied: bool,
    expected_final: float,
) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[{"min_late_minutes": 0, "penalty_percent": 15}],
        submission_at=submission_at,
    )
    evaluation = result["evaluation"]
    assert evaluation["penalty_percent"] == expected_percent
    assert evaluation["penalty_applied"] is expected_applied
    assert evaluation["final_score"] == expected_final


def test_worked_example_ten_percent_penalty_and_finalized_row_flag(
    client, clock
) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=DEFAULT_TIERS,
        submission_at="2026-01-20T09:45:00Z",
    )
    env = result["env"]
    evaluation = result["evaluation"]
    assert evaluation["raw_weighted_score"] == 62.0
    assert evaluation["penalty_percent"] == 10.0
    assert evaluation["penalty_applied"] is True
    assert evaluation["final_score"] == 55.8

    student_read = client.get(
        f"/api/v1/sessions/{env['session_id']}/me/evaluation",
        headers=result["student_headers"],
    )
    assert student_read.status_code == 200, student_read.text
    student_body = student_read.json()
    assert student_body["raw_weighted_score"] == 62.0
    assert student_body["penalty_percent"] == 10.0
    assert student_body["penalty_applied"] is True
    assert student_body["final_score"] == 55.8

    reupload = _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-LATE,2026-01-20T08:30:00Z\n",
    )
    assert reupload.status_code == 201, reupload.text
    assert reupload.json()["rows"][0]["outcome"] == "flagged_finalized"
    unchanged = _get_staff_evaluation(
        client, env["session_id"], result["slot_id"], env["ta_headers"]
    )
    assert unchanged == evaluation
    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(
        item for item in session["slots"] if item["id"] == result["slot_id"]
    )
    assert slot["submission_time"] == "2026-01-20T09:45:00Z"


def test_hundred_percent_tier_floors_final_score_at_zero(
    client, clock
) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[{"min_late_minutes": 0, "penalty_percent": 100}],
        submission_at="2026-01-20T09:01:00Z",
    )
    evaluation = result["evaluation"]
    assert evaluation["raw_weighted_score"] == 62.0
    assert evaluation["penalty_percent"] == 100.0
    assert evaluation["penalty_applied"] is True
    assert evaluation["final_score"] == 0.0


def test_zero_percent_tier_applies_no_penalty(client, clock) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[
            {"min_late_minutes": 1, "penalty_percent": 0},
            {"min_late_minutes": 30, "penalty_percent": 25},
        ],
        submission_at="2026-01-20T09:10:00Z",
    )
    evaluation = result["evaluation"]
    assert evaluation["penalty_percent"] == 0.0
    assert evaluation["penalty_applied"] is False
    assert evaluation["final_score"] == 62.0


def test_final_score_rounds_half_up_to_two_decimals(client, clock) -> None:
    result = _finalize_new_session(
        client,
        clock,
        tiers=[{"min_late_minutes": 1, "penalty_percent": 10}],
        submission_at="2026-01-20T09:45:00Z",
        rubric=[("Only", 20, 100)],
        awarded_by_title={"Only": 12.41},
    )
    evaluation = result["evaluation"]
    assert evaluation["raw_weighted_score"] == 62.05
    assert evaluation["penalty_percent"] == 10.0
    assert evaluation["final_score"] == 55.85


def test_penalty_uses_submission_imported_after_draft_scoring_before_finalization(
    client, clock
) -> None:
    env = _bootstrap(
        client,
        clock,
        penalty_tiers=DEFAULT_TIERS,
        submission_deadline="2026-01-20T09:00:00Z",
    )
    student, student_headers = _register_student(client, "later")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    _check_in(client, env["session_id"], slot_id, student_headers)
    clock.current = _at(2)
    _start(client, env["session_id"], slot_id, env["ta_headers"])

    draft = client.put(
        f"/api/v1/sessions/{env['session_id']}/slots/{slot_id}/evaluation",
        headers=env["ta_headers"],
        json={
            "criterion_scores": [
                {
                    "criterion_id": criterion["id"],
                    "awarded_score": {"Code": 8, "Viva": 5}[criterion["title"]],
                }
                for criterion in env["criteria"]
            ]
        },
    )
    assert draft.status_code == 200, draft.text

    clock.current = _at(6)
    uploaded = _upload_csv(
        client,
        env["session_id"],
        env["ta_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-LATER,2026-01-20T09:45:00Z\n",
    )
    assert uploaded.status_code == 201, uploaded.text
    assert uploaded.json()["rows"][0]["outcome"] == "applied"

    clock.current = _at(20)
    _complete(client, env["session_id"], slot_id, env["ta_headers"], {})
    evaluation = _get_staff_evaluation(
        client, env["session_id"], slot_id, env["ta_headers"]
    )
    assert evaluation["finalized"] is True
    assert evaluation["raw_weighted_score"] == 62.0
    assert evaluation["penalty_percent"] == 10.0
    assert evaluation["final_score"] == 55.8
    assert T0.isoformat() == "2026-01-20T09:00:00+00:00"
