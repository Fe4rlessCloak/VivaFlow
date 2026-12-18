import csv
import io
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

GRADE_EXPORT_HEADER = [
    "registration_number",
    "full_name",
    "email",
    "lane",
    "ta",
    "slot_number",
    "scheduled_start",
    "check_in_time",
    "actual_start",
    "actual_end",
    "slot_status",
    "raw_weighted_score",
    "penalty_percent",
    "penalty_applied",
    "final_score",
    "finalized_at",
    "submission_time",
]


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _provision_instructor(
    client,
    clock,
    *,
    suffix: str = "",
    full_name: str = "Dr Sara Ahmed",
    password: str = "instructor-pass",
):
    tag = f"-{suffix.upper()}" if suffix else ""
    email = f"instructor{suffix}.q13@vivaflow.dev" if suffix else "instructor.q13@vivaflow.dev"
    registration_number = f"STAFF-INS-Q13{tag}"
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
    email = f"ta.{suffix}.q13@vivaflow.dev"
    password = "ta-password-123"
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=f"TA {suffix.capitalize()}",
        registration_number=f"STAFF-TA-Q13-{suffix.upper()}",
        email=email,
        password=password,
    )
    token = login_token(client, email, password)
    return ta_id, auth_headers(token)


def _register_student(
    client, suffix: str, *, full_name: str | None = None
):
    email = f"student.{suffix.lower()}.q13@vivaflow.dev"
    user = register_student(
        client,
        full_name=full_name or f"Student {suffix}",
        registration_number=f"FA23-BCS-Q13-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _bootstrap(
    client,
    clock,
    *,
    rubric: list[tuple[str, float, float]] | None = None,
    penalty_tiers: list[dict[str, Any]] | None = None,
    submission_deadline: str | None = "2026-01-20T09:00:00Z",
    start_minutes: int = 0,
    end_minutes: int = 60,
    slot_duration_mins: int = 15,
    ta_suffixes: list[str] | None = None,
    publish: bool = True,
):
    clock.current = T0 - timedelta(minutes=5)
    instructor_id, instructor_headers = _provision_instructor(client, clock)
    criteria_spec = rubric or [("Code", 10, 40), ("Viva", 10, 60)]

    response = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(
            start_time=_iso(_at(start_minutes)),
            end_time=_iso(_at(end_minutes)),
            slot_duration_mins=slot_duration_mins,
            submission_deadline=submission_deadline,
            penalty_tiers=penalty_tiers if penalty_tiers is not None else [],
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

    lanes: list[dict[str, Any]] = []
    for suffix in ta_suffixes or ["one"]:
        ta_id, ta_headers = _provision_ta(client, clock, suffix)
        response = client.post(
            f"/api/v1/sessions/{session['id']}/lanes",
            headers=instructor_headers,
            json={"ta_id": ta_id},
        )
        assert response.status_code == 201, response.text
        lane = response.json()
        lanes.append(
            {
                "id": lane["id"],
                "lane_order": lane["lane_order"],
                "ta_id": ta_id,
                "ta_full_name": f"TA {suffix.capitalize()}",
                "ta_headers": ta_headers,
                "slots": [],
            }
        )

    if publish:
        response = client.post(
            f"/api/v1/sessions/{session['id']}/publish",
            headers=instructor_headers,
        )
        assert response.status_code == 200, response.text
        published = response.json()
        for lane in lanes:
            lane["slots"] = sorted(
                (
                    slot
                    for slot in published["slots"]
                    if slot["lane_id"] == lane["id"]
                ),
                key=lambda slot: slot["slot_number"],
            )

    return {
        "session_id": session["id"],
        "instructor_id": instructor_id,
        "instructor_headers": instructor_headers,
        "criteria": criteria,
        "lanes": lanes,
    }


def _book(client, session_id: int, slot_id: int, headers: dict[str, str]) -> dict:
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/book",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _activate(client, env: dict[str, Any], clock, *, at_minutes: int = 0):
    clock.current = _at(at_minutes)
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/start",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _check_in(
    client, session_id: int, slot_id: int, headers: dict[str, str], clock, *, at_minutes: int
):
    clock.current = _at(at_minutes)
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/check-in",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _start(
    client, session_id: int, slot_id: int, headers: dict[str, str], clock, *, at_minutes: int
):
    clock.current = _at(at_minutes)
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/start",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _complete(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
    clock,
    *,
    at_minutes: int,
    criterion_scores: list[dict[str, Any]] | None = None,
):
    clock.current = _at(at_minutes)
    payload: dict[str, Any] = {}
    if criterion_scores is not None:
        payload["criterion_scores"] = criterion_scores
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/complete",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _scores(env: dict[str, Any], values: dict[str, float]) -> list[dict[str, Any]]:
    return [
        {
            "criterion_id": criterion["id"],
            "awarded_score": values[criterion["title"]],
        }
        for criterion in env["criteria"]
    ]


def _upload_csv(
    client,
    session_id: int,
    headers: dict[str, str],
    csv_text: str,
):
    response = client.post(
        f"/api/v1/sessions/{session_id}/submission-imports",
        headers=headers,
        files={"file": ("submissions.csv", csv_text.encode("utf-8"), "text/csv")},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _complete_session(client, env: dict[str, Any], clock, *, at_minutes: int):
    clock.current = _at(at_minutes)
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response.json()


def _analytics(client, session_id: int, headers: dict[str, str]):
    return client.get(
        f"/api/v1/sessions/{session_id}/analytics", headers=headers
    )


def test_analytics_empty_active_session_returns_zero_and_null_summaries(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    _activate(client, env, clock)
    lane = env["lanes"][0]

    response = _analytics(client, env["session_id"], env["instructor_headers"])
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["session_id"] == env["session_id"]
    assert body["status"] == "active"
    assert body["generated_at"] == _iso(_at(0))
    assert body["slot_progress"] == {
        "total": 4,
        "open": 4,
        "waiting": 0,
        "checked_in": 0,
        "in_progress": 0,
        "completed": 0,
        "no_show": 0,
    }
    assert body["duration"] == {
        "planned_minutes": 15,
        "completed_count": 0,
        "average_minutes": None,
        "min_minutes": None,
        "max_minutes": None,
        "actual_durations_minutes": [],
    }
    assert body["score_distribution"] == {
        "count": 0,
        "mean": None,
        "median": None,
        "min": None,
        "max": None,
    }
    assert body["per_ta"] == [
        {
            "ta_id": lane["ta_id"],
            "ta_full_name": lane["ta_full_name"],
            "lane_id": lane["id"],
            "lane_order": lane["lane_order"],
            "evaluation_count": 0,
            "average_final_score": None,
            "average_raw_weighted_score": None,
            "average_awarded_percent": None,
        }
    ]
    assert body["penalty"] == {
        "evaluated_count": 0,
        "penalized_count": 0,
        "average_penalty_percent": None,
        "total_penalty_percent": 0.0,
        "average_deduction": None,
        "total_deduction": 0.0,
        "override_count": 0,
    }
    assert body["lanes"] == [
        {
            "lane_id": lane["id"],
            "lane_order": lane["lane_order"],
            "ta_id": lane["ta_id"],
            "ta_full_name": lane["ta_full_name"],
            "slot_progress": {
                "total": 4,
                "open": 4,
                "waiting": 0,
                "checked_in": 0,
                "in_progress": 0,
                "completed": 0,
                "no_show": 0,
            },
            "current_slot": None,
            "on_break": False,
            "break_ends_at": None,
            "break_status": None,
            "pending_break_ends_at": None,
        }
    ]


def test_analytics_active_session_reports_progress_duration_scores_per_ta_penalty_and_live_lanes(
    client, clock
) -> None:
    env = _bootstrap(client, clock, ta_suffixes=["one", "two"])
    lane_a, lane_b = env["lanes"]
    students = {}
    for suffix in ("a1", "a2", "a3", "a4", "bn"):
        students[suffix] = _register_student(client, suffix)
    for index, suffix in enumerate(("a1", "a2", "a3", "a4")):
        _book(
            client,
            env["session_id"],
            lane_a["slots"][index]["id"],
            students[suffix][1],
        )
    _book(
        client,
        env["session_id"],
        lane_b["slots"][0]["id"],
        students["bn"][1],
    )

    _activate(client, env, clock)

    clock.current = _at(1)
    no_show = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{lane_b['slots'][0]['id']}/no-show",
        headers=env["instructor_headers"],
        json={"reason": "Did not arrive"},
    )
    assert no_show.status_code == 200, no_show.text
    _check_in(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        students["a1"][1],
        clock,
        at_minutes=1,
    )
    _start(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        lane_a["ta_headers"],
        clock,
        at_minutes=2,
    )
    _check_in(
        client,
        env["session_id"],
        lane_a["slots"][1]["id"],
        students["a2"][1],
        clock,
        at_minutes=10,
    )
    _check_in(
        client,
        env["session_id"],
        lane_a["slots"][2]["id"],
        students["a3"][1],
        clock,
        at_minutes=12,
    )
    clock.current = _at(15)
    active_break = client.post(
        f"/api/v1/sessions/{env['session_id']}/lanes/{lane_b['id']}/live-breaks",
        headers=lane_b["ta_headers"],
        json={"duration_mins": 20, "note": "Coffee"},
    )
    assert active_break.status_code == 201, active_break.text
    _complete(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        lane_a["ta_headers"],
        clock,
        at_minutes=20,
        criterion_scores=_scores(env, {"Code": 8, "Viva": 5}),
    )
    _start(
        client,
        env["session_id"],
        lane_a["slots"][1]["id"],
        lane_a["ta_headers"],
        clock,
        at_minutes=20,
    )
    clock.current = _at(21)
    draft = client.put(
        f"/api/v1/sessions/{env['session_id']}/slots/{lane_a['slots'][1]['id']}/evaluation",
        headers=lane_a["ta_headers"],
        json={
            "criterion_scores": _scores(env, {"Code": 9, "Viva": 9})
        },
    )
    assert draft.status_code == 200, draft.text
    pending_break = client.post(
        f"/api/v1/sessions/{env['session_id']}/lanes/{lane_a['id']}/live-breaks",
        headers=env["instructor_headers"],
        json={"duration_mins": 10},
    )
    assert pending_break.status_code == 201, pending_break.text

    clock.current = _at(22)
    response = _analytics(client, env["session_id"], env["instructor_headers"])
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["session_id"] == env["session_id"]
    assert body["status"] == "active"
    assert body["generated_at"] == _iso(_at(22))
    assert body["slot_progress"] == {
        "total": 8,
        "open": 3,
        "waiting": 1,
        "checked_in": 1,
        "in_progress": 1,
        "completed": 1,
        "no_show": 1,
    }
    assert body["duration"] == {
        "planned_minutes": 15,
        "completed_count": 1,
        "average_minutes": 18.0,
        "min_minutes": 18.0,
        "max_minutes": 18.0,
        "actual_durations_minutes": [18.0],
    }
    assert body["score_distribution"] == {
        "count": 1,
        "mean": 62.0,
        "median": 62.0,
        "min": 62.0,
        "max": 62.0,
    }
    a2 = students["a2"][0]
    assert body["per_ta"] == [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": lane_a["ta_full_name"],
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "evaluation_count": 1,
            "average_final_score": 62.0,
            "average_raw_weighted_score": 62.0,
            "average_awarded_percent": 65.0,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": lane_b["ta_full_name"],
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "evaluation_count": 0,
            "average_final_score": None,
            "average_raw_weighted_score": None,
            "average_awarded_percent": None,
        },
    ]
    assert body["penalty"] == {
        "evaluated_count": 1,
        "penalized_count": 0,
        "average_penalty_percent": None,
        "total_penalty_percent": 0.0,
        "average_deduction": None,
        "total_deduction": 0.0,
        "override_count": 0,
    }
    assert body["lanes"] == [
        {
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "ta_id": lane_a["ta_id"],
            "ta_full_name": lane_a["ta_full_name"],
            "slot_progress": {
                "total": 4,
                "open": 0,
                "waiting": 1,
                "checked_in": 1,
                "in_progress": 1,
                "completed": 1,
                "no_show": 0,
            },
            "current_slot": {
                "slot_id": lane_a["slots"][1]["id"],
                "slot_number": 2,
                "student_id": a2["id"],
                "student_full_name": "Student a2",
                "student_registration_number": "FA23-BCS-Q13-A2",
                "actual_start": _iso(_at(20)),
            },
            "on_break": False,
            "break_ends_at": None,
            "break_status": "pending",
            "pending_break_ends_at": _iso(_at(45)),
        },
        {
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "ta_id": lane_b["ta_id"],
            "ta_full_name": lane_b["ta_full_name"],
            "slot_progress": {
                "total": 4,
                "open": 3,
                "waiting": 0,
                "checked_in": 0,
                "in_progress": 0,
                "completed": 0,
                "no_show": 1,
            },
            "current_slot": None,
            "on_break": True,
            "break_ends_at": _iso(_at(35)),
            "break_status": "active",
            "pending_break_ends_at": None,
        },
    ]

    consistency = client.get(
        f"/api/v1/sessions/{env['session_id']}/analytics/ta-consistency",
        headers=env["instructor_headers"],
    )
    assert consistency.status_code == 200, consistency.text
    consistency_body = consistency.json()
    assert consistency_body["session_mean_final_score"] == 62.0
    assert [
        (cell["evaluation_count"], cell["average_final_score"])
        for cell in consistency_body["overall_by_ta"]
    ] == [(1, 62.0), (0, None)]


def _build_completed_session(client, clock):
    env = _bootstrap(
        client,
        clock,
        ta_suffixes=["one", "two"],
        penalty_tiers=[
            {"min_late_minutes": 1, "penalty_percent": 10},
            {"min_late_minutes": 30, "penalty_percent": 20},
        ],
    )
    lane_a, lane_b = env["lanes"]
    students = {
        "a1": _register_student(client, "a1", full_name="Ayesha Khan"),
        "a2": _register_student(client, "a2", full_name='Khan, "Ayesha"'),
        "a3": _register_student(client, "a3"),
        "b1": _register_student(client, "b1"),
        "b2": _register_student(client, "b2"),
    }
    for index, suffix in enumerate(("a1", "a2", "a3")):
        _book(
            client,
            env["session_id"],
            lane_a["slots"][index]["id"],
            students[suffix][1],
        )
    for index, suffix in enumerate(("b1", "b2")):
        _book(
            client,
            env["session_id"],
            lane_b["slots"][index]["id"],
            students[suffix][1],
        )
    _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted_at\n"
        "FA23-BCS-Q13-A1,2026-01-20T09:15:00Z\n"
        "FA23-BCS-Q13-A2,2026-01-20T08:50:00Z\n"
        "FA23-BCS-Q13-A3,2026-01-20T09:31:00Z\n"
        "FA23-BCS-Q13-B1,2026-01-20T09:00:00Z\n"
        "FA23-BCS-Q13-B2,2026-01-20T09:20:00Z\n",
    )

    _activate(client, env, clock)
    _check_in(
        client, env["session_id"], lane_a["slots"][0]["id"],
        students["a1"][1], clock, at_minutes=1,
    )
    _check_in(
        client, env["session_id"], lane_b["slots"][0]["id"],
        students["b1"][1], clock, at_minutes=1,
    )
    _start(
        client, env["session_id"], lane_a["slots"][0]["id"],
        lane_a["ta_headers"], clock, at_minutes=2,
    )
    _start(
        client, env["session_id"], lane_b["slots"][0]["id"],
        lane_b["ta_headers"], clock, at_minutes=3,
    )
    _check_in(
        client, env["session_id"], lane_a["slots"][1]["id"],
        students["a2"][1], clock, at_minutes=16,
    )
    _complete(
        client, env["session_id"], lane_b["slots"][0]["id"],
        lane_b["ta_headers"], clock, at_minutes=18,
        criterion_scores=_scores(env, {"Code": 4, "Viva": 7}),
    )
    clock.current = _at(19)
    no_show = client.post(
        f"/api/v1/sessions/{env['session_id']}/slots/{lane_b['slots'][1]['id']}/no-show",
        headers=lane_b["ta_headers"],
        json={"reason": "Absent"},
    )
    assert no_show.status_code == 200, no_show.text
    _complete(
        client, env["session_id"], lane_a["slots"][0]["id"],
        lane_a["ta_headers"], clock, at_minutes=20,
        criterion_scores=_scores(env, {"Code": 8, "Viva": 5}),
    )
    _start(
        client, env["session_id"], lane_a["slots"][1]["id"],
        lane_a["ta_headers"], clock, at_minutes=21,
    )
    _check_in(
        client, env["session_id"], lane_a["slots"][2]["id"],
        students["a3"][1], clock, at_minutes=30,
    )
    _complete(
        client, env["session_id"], lane_a["slots"][1]["id"],
        lane_a["ta_headers"], clock, at_minutes=31,
        criterion_scores=_scores(env, {"Code": 6, "Viva": 8}),
    )
    _start(
        client, env["session_id"], lane_a["slots"][2]["id"],
        lane_a["ta_headers"], clock, at_minutes=32,
    )
    _complete(
        client, env["session_id"], lane_a["slots"][2]["id"],
        lane_a["ta_headers"], clock, at_minutes=44,
        criterion_scores=_scores(env, {"Code": 10, "Viva": 10}),
    )
    _complete_session(client, env, clock, at_minutes=50)
    env["students"] = students
    return env


def test_analytics_completed_session_with_penalties_and_no_show(
    client, clock
) -> None:
    env = _build_completed_session(client, clock)
    lane_a, lane_b = env["lanes"]

    response = _analytics(client, env["session_id"], env["instructor_headers"])
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["status"] == "completed"
    assert body["generated_at"] == _iso(_at(50))
    assert body["slot_progress"] == {
        "total": 8,
        "open": 3,
        "waiting": 0,
        "checked_in": 0,
        "in_progress": 0,
        "completed": 4,
        "no_show": 1,
    }
    assert body["duration"] == {
        "planned_minutes": 15,
        "completed_count": 4,
        "average_minutes": 13.75,
        "min_minutes": 10.0,
        "max_minutes": 18.0,
        "actual_durations_minutes": [18.0, 10.0, 12.0, 15.0],
    }
    assert body["score_distribution"] == {
        "count": 4,
        "mean": 66.45,
        "median": 65.0,
        "min": 55.8,
        "max": 80.0,
    }
    assert body["per_ta"] == [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": lane_a["ta_full_name"],
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "evaluation_count": 3,
            "average_final_score": 69.27,
            "average_raw_weighted_score": 78.0,
            "average_awarded_percent": 78.33,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": lane_b["ta_full_name"],
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "evaluation_count": 1,
            "average_final_score": 58.0,
            "average_raw_weighted_score": 58.0,
            "average_awarded_percent": 55.0,
        },
    ]
    assert body["penalty"] == {
        "evaluated_count": 4,
        "penalized_count": 2,
        "average_penalty_percent": 15.0,
        "total_penalty_percent": 30.0,
        "average_deduction": 13.1,
        "total_deduction": 26.2,
        "override_count": 0,
    }
    assert body["lanes"] == [
        {
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "ta_id": lane_a["ta_id"],
            "ta_full_name": lane_a["ta_full_name"],
            "slot_progress": {
                "total": 4,
                "open": 1,
                "waiting": 0,
                "checked_in": 0,
                "in_progress": 0,
                "completed": 3,
                "no_show": 0,
            },
            "current_slot": None,
            "on_break": False,
            "break_ends_at": None,
            "break_status": None,
            "pending_break_ends_at": None,
        },
        {
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "ta_id": lane_b["ta_id"],
            "ta_full_name": lane_b["ta_full_name"],
            "slot_progress": {
                "total": 4,
                "open": 2,
                "waiting": 0,
                "checked_in": 0,
                "in_progress": 0,
                "completed": 1,
                "no_show": 1,
            },
            "current_slot": None,
            "on_break": False,
            "break_ends_at": None,
            "break_status": None,
            "pending_break_ends_at": None,
        },
    ]


def test_ta_consistency_empty_active_session_returns_nulls_not_flagged(
    client, clock
) -> None:
    env = _bootstrap(client, clock, ta_suffixes=["one", "two"])
    _activate(client, env, clock)
    lane_a, lane_b = env["lanes"]

    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/analytics/ta-consistency",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["session_id"] == env["session_id"]
    assert body["status"] == "active"
    assert body["informational_only"] is True
    assert "Informational only" in body["note"]
    assert body["threshold_percentage_points"] == 15.0
    assert body["session_mean_final_score"] is None

    def ta_cell(lane):
        return {
            "ta_id": lane["ta_id"],
            "ta_full_name": lane["ta_full_name"],
            "lane_id": lane["id"],
            "lane_order": lane["lane_order"],
        }

    assert [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": lane_a["ta_full_name"],
            "lane_id": lane_a["id"],
            "lane_order": lane_a["lane_order"],
            "evaluation_count": 0,
            "average_final_score": None,
            "deviation_percentage_points": None,
            "flagged": False,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": lane_b["ta_full_name"],
            "lane_id": lane_b["id"],
            "lane_order": lane_b["lane_order"],
            "evaluation_count": 0,
            "average_final_score": None,
            "deviation_percentage_points": None,
            "flagged": False,
        },
    ] == body["overall_by_ta"]

    assert body["criteria"] == [
        {
            **{
                "criterion_id": criterion["id"],
                "title": criterion["title"],
                "max_score": float(criterion["max_score"]),
                "weight_percent": float(criterion["weight_percent"]),
                "display_order": criterion["display_order"],
                "session_mean_awarded_percent": None,
            },
            "by_ta": [
                {
                    **ta_cell(lane),
                    "evaluation_count": 0,
                    "average_awarded_percent": None,
                    "deviation_percentage_points": None,
                    "flagged": False,
                }
                for lane in (lane_a, lane_b)
            ],
        }
        for criterion in env["criteria"]
    ]


def test_ta_consistency_view_math_and_strict_15pp_threshold(client, clock) -> None:
    env = _bootstrap(
        client,
        clock,
        rubric=[("Design", 10, 50), ("Code", 10, 50)],
        ta_suffixes=["one", "two", "three"],
    )
    lane_a, lane_b, lane_c = env["lanes"]
    students = {
        "a1": _register_student(client, "a1"),
        "a2": _register_student(client, "a2"),
        "b1": _register_student(client, "b1"),
        "b2": _register_student(client, "b2"),
    }
    _book(client, env["session_id"], lane_a["slots"][0]["id"], students["a1"][1])
    _book(client, env["session_id"], lane_a["slots"][1]["id"], students["a2"][1])
    _book(client, env["session_id"], lane_b["slots"][0]["id"], students["b1"][1])
    _book(client, env["session_id"], lane_b["slots"][1]["id"], students["b2"][1])

    _activate(client, env, clock)
    _check_in(client, env["session_id"], lane_a["slots"][0]["id"], students["a1"][1], clock, at_minutes=1)
    _check_in(client, env["session_id"], lane_b["slots"][0]["id"], students["b1"][1], clock, at_minutes=1)
    _start(client, env["session_id"], lane_a["slots"][0]["id"], lane_a["ta_headers"], clock, at_minutes=2)
    _start(client, env["session_id"], lane_b["slots"][0]["id"], lane_b["ta_headers"], clock, at_minutes=3)
    _complete(
        client, env["session_id"], lane_a["slots"][0]["id"], lane_a["ta_headers"], clock,
        at_minutes=8, criterion_scores=_scores(env, {"Design": 8, "Code": 9}),
    )
    _complete(
        client, env["session_id"], lane_b["slots"][0]["id"], lane_b["ta_headers"], clock,
        at_minutes=9, criterion_scores=_scores(env, {"Design": 5, "Code": 5}),
    )
    _check_in(client, env["session_id"], lane_a["slots"][1]["id"], students["a2"][1], clock, at_minutes=15)
    _check_in(client, env["session_id"], lane_b["slots"][1]["id"], students["b2"][1], clock, at_minutes=15)
    _start(client, env["session_id"], lane_a["slots"][1]["id"], lane_a["ta_headers"], clock, at_minutes=16)
    _start(client, env["session_id"], lane_b["slots"][1]["id"], lane_b["ta_headers"], clock, at_minutes=17)
    _complete(
        client, env["session_id"], lane_a["slots"][1]["id"], lane_a["ta_headers"], clock,
        at_minutes=26, criterion_scores=_scores(env, {"Design": 8, "Code": 7}),
    )
    _complete(
        client, env["session_id"], lane_b["slots"][1]["id"], lane_b["ta_headers"], clock,
        at_minutes=27, criterion_scores=_scores(env, {"Design": 5, "Code": 4}),
    )
    _complete_session(client, env, clock, at_minutes=30)

    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/analytics/ta-consistency",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["status"] == "completed"
    assert body["informational_only"] is True
    assert "Informational only" in body["note"]
    assert body["threshold_percentage_points"] == 15.0
    assert body["session_mean_final_score"] == 63.75
    assert body["overall_by_ta"] == [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": "TA One",
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "evaluation_count": 2,
            "average_final_score": 80.0,
            "deviation_percentage_points": 16.25,
            "flagged": True,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": "TA Two",
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "evaluation_count": 2,
            "average_final_score": 47.5,
            "deviation_percentage_points": -16.25,
            "flagged": True,
        },
        {
            "ta_id": lane_c["ta_id"],
            "ta_full_name": "TA Three",
            "lane_id": lane_c["id"],
            "lane_order": 3,
            "evaluation_count": 0,
            "average_final_score": None,
            "deviation_percentage_points": None,
            "flagged": False,
        },
    ]
    assert body["criteria"] == [
        {
            "criterion_id": env["criteria"][0]["id"],
            "title": "Design",
            "max_score": 10.0,
            "weight_percent": 50.0,
            "display_order": 1,
            "session_mean_awarded_percent": 65.0,
            "by_ta": [
                {
                    "ta_id": lane_a["ta_id"],
                    "ta_full_name": "TA One",
                    "lane_id": lane_a["id"],
                    "lane_order": 1,
                    "evaluation_count": 2,
                    "average_awarded_percent": 80.0,
                    "deviation_percentage_points": 15.0,
                    "flagged": False,
                },
                {
                    "ta_id": lane_b["ta_id"],
                    "ta_full_name": "TA Two",
                    "lane_id": lane_b["id"],
                    "lane_order": 2,
                    "evaluation_count": 2,
                    "average_awarded_percent": 50.0,
                    "deviation_percentage_points": -15.0,
                    "flagged": False,
                },
                {
                    "ta_id": lane_c["ta_id"],
                    "ta_full_name": "TA Three",
                    "lane_id": lane_c["id"],
                    "lane_order": 3,
                    "evaluation_count": 0,
                    "average_awarded_percent": None,
                    "deviation_percentage_points": None,
                    "flagged": False,
                },
            ],
        },
        {
            "criterion_id": env["criteria"][1]["id"],
            "title": "Code",
            "max_score": 10.0,
            "weight_percent": 50.0,
            "display_order": 2,
            "session_mean_awarded_percent": 62.5,
            "by_ta": [
                {
                    "ta_id": lane_a["ta_id"],
                    "ta_full_name": "TA One",
                    "lane_id": lane_a["id"],
                    "lane_order": 1,
                    "evaluation_count": 2,
                    "average_awarded_percent": 80.0,
                    "deviation_percentage_points": 17.5,
                    "flagged": True,
                },
                {
                    "ta_id": lane_b["ta_id"],
                    "ta_full_name": "TA Two",
                    "lane_id": lane_b["id"],
                    "lane_order": 2,
                    "evaluation_count": 2,
                    "average_awarded_percent": 45.0,
                    "deviation_percentage_points": -17.5,
                    "flagged": True,
                },
                {
                    "ta_id": lane_c["ta_id"],
                    "ta_full_name": "TA Three",
                    "lane_id": lane_c["id"],
                    "lane_order": 3,
                    "evaluation_count": 0,
                    "average_awarded_percent": None,
                    "deviation_percentage_points": None,
                    "flagged": False,
                },
            ],
        },
    ]


def test_ta_analytics_and_consistency_attribute_grades_by_actual_evaluator(
    client, clock
) -> None:
    env = _bootstrap(
        client,
        clock,
        rubric=[("Code", 10, 50), ("Viva", 10, 50)],
        ta_suffixes=["one", "two", "three"],
    )
    lane_a, lane_b, lane_c = env["lanes"]
    students = {
        "a1": _register_student(client, "a1"),
        "a2": _register_student(client, "a2"),
        "b1": _register_student(client, "b1"),
    }
    _book(client, env["session_id"], lane_a["slots"][0]["id"], students["a1"][1])
    _book(client, env["session_id"], lane_a["slots"][1]["id"], students["a2"][1])
    _book(client, env["session_id"], lane_b["slots"][0]["id"], students["b1"][1])

    _activate(client, env, clock)
    _check_in(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        students["a1"][1],
        clock,
        at_minutes=1,
    )
    _check_in(
        client,
        env["session_id"],
        lane_b["slots"][0]["id"],
        students["b1"][1],
        clock,
        at_minutes=1,
    )
    _start(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        env["instructor_headers"],
        clock,
        at_minutes=2,
    )
    _start(
        client,
        env["session_id"],
        lane_b["slots"][0]["id"],
        lane_b["ta_headers"],
        clock,
        at_minutes=2,
    )
    _complete(
        client,
        env["session_id"],
        lane_a["slots"][0]["id"],
        env["instructor_headers"],
        clock,
        at_minutes=5,
        criterion_scores=_scores(env, {"Code": 2, "Viva": 2}),
    )
    _complete(
        client,
        env["session_id"],
        lane_b["slots"][0]["id"],
        lane_b["ta_headers"],
        clock,
        at_minutes=5,
        criterion_scores=_scores(env, {"Code": 6, "Viva": 6}),
    )
    _check_in(
        client,
        env["session_id"],
        lane_a["slots"][1]["id"],
        students["a2"][1],
        clock,
        at_minutes=6,
    )
    _start(
        client,
        env["session_id"],
        lane_a["slots"][1]["id"],
        lane_a["ta_headers"],
        clock,
        at_minutes=6,
    )
    _complete(
        client,
        env["session_id"],
        lane_a["slots"][1]["id"],
        lane_a["ta_headers"],
        clock,
        at_minutes=10,
        criterion_scores=_scores(env, {"Code": 10, "Viva": 10}),
    )
    _complete_session(client, env, clock, at_minutes=15)

    analytics = _analytics(client, env["session_id"], env["instructor_headers"])
    assert analytics.status_code == 200, analytics.text
    body = analytics.json()
    assert body["score_distribution"] == {
        "count": 3,
        "mean": 60.0,
        "median": 60.0,
        "min": 20.0,
        "max": 100.0,
    }
    assert body["per_ta"] == [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": "TA One",
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "evaluation_count": 1,
            "average_final_score": 100.0,
            "average_raw_weighted_score": 100.0,
            "average_awarded_percent": 100.0,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": "TA Two",
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "evaluation_count": 1,
            "average_final_score": 60.0,
            "average_raw_weighted_score": 60.0,
            "average_awarded_percent": 60.0,
        },
        {
            "ta_id": lane_c["ta_id"],
            "ta_full_name": "TA Three",
            "lane_id": lane_c["id"],
            "lane_order": 3,
            "evaluation_count": 0,
            "average_final_score": None,
            "average_raw_weighted_score": None,
            "average_awarded_percent": None,
        },
    ]

    consistency = client.get(
        f"/api/v1/sessions/{env['session_id']}/analytics/ta-consistency",
        headers=env["instructor_headers"],
    )
    assert consistency.status_code == 200, consistency.text
    consistency_body = consistency.json()
    assert consistency_body["session_mean_final_score"] == 80.0
    assert consistency_body["overall_by_ta"] == [
        {
            "ta_id": lane_a["ta_id"],
            "ta_full_name": "TA One",
            "lane_id": lane_a["id"],
            "lane_order": 1,
            "evaluation_count": 1,
            "average_final_score": 100.0,
            "deviation_percentage_points": 20.0,
            "flagged": True,
        },
        {
            "ta_id": lane_b["ta_id"],
            "ta_full_name": "TA Two",
            "lane_id": lane_b["id"],
            "lane_order": 2,
            "evaluation_count": 1,
            "average_final_score": 60.0,
            "deviation_percentage_points": -20.0,
            "flagged": True,
        },
        {
            "ta_id": lane_c["ta_id"],
            "ta_full_name": "TA Three",
            "lane_id": lane_c["id"],
            "lane_order": 3,
            "evaluation_count": 0,
            "average_final_score": None,
            "deviation_percentage_points": None,
            "flagged": False,
        },
    ]
    assert [
        (
            criterion["title"],
            criterion["session_mean_awarded_percent"],
            [
                (
                    cell["evaluation_count"],
                    cell["average_awarded_percent"],
                    cell["deviation_percentage_points"],
                    cell["flagged"],
                )
                for cell in criterion["by_ta"]
            ],
        )
        for criterion in consistency_body["criteria"]
    ] == [
        (
            "Code",
            80.0,
            [(1, 100.0, 20.0, True), (1, 60.0, -20.0, True), (0, None, None, False)],
        ),
        (
            "Viva",
            80.0,
            [(1, 100.0, 20.0, True), (1, 60.0, -20.0, True), (0, None, None, False)],
        ),
    ]


def test_csv_grade_export_headers_rows_escaping_and_no_show_blanks(
    client, clock
) -> None:
    env = _build_completed_session(client, clock)

    response = client.get(
        f"/api/v1/sessions/{env['session_id']}/grades/export",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/csv")
    assert "charset=utf-8" in response.headers["content-type"].lower()
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment")
    assert f'filename="session-{env["session_id"]}-grades.csv"' in disposition
    assert '"Khan, ""Ayesha"""' in response.text

    rows = list(csv.reader(io.StringIO(response.text)))
    assert rows[0] == GRADE_EXPORT_HEADER

    def record(values: list[str]) -> dict[str, str]:
        return dict(zip(GRADE_EXPORT_HEADER, values))

    records = [record(row) for row in rows[1:]]
    assert len(records) == 5
    assert [item["registration_number"] for item in records] == [
        "FA23-BCS-Q13-A1",
        "FA23-BCS-Q13-A2",
        "FA23-BCS-Q13-A3",
        "FA23-BCS-Q13-B1",
        "FA23-BCS-Q13-B2",
    ]
    assert records == [
        {
            "registration_number": "FA23-BCS-Q13-A1",
            "full_name": "Ayesha Khan",
            "email": "student.a1.q13@vivaflow.dev",
            "lane": "1",
            "ta": "TA One",
            "slot_number": "1",
            "scheduled_start": _iso(_at(0)),
            "check_in_time": _iso(_at(1)),
            "actual_start": _iso(_at(2)),
            "actual_end": _iso(_at(20)),
            "slot_status": "completed",
            "raw_weighted_score": "62.00",
            "penalty_percent": "10.00",
            "penalty_applied": "true",
            "final_score": "55.80",
            "finalized_at": _iso(_at(20)),
            "submission_time": "2026-01-20T09:15:00Z",
        },
        {
            "registration_number": "FA23-BCS-Q13-A2",
            "full_name": 'Khan, "Ayesha"',
            "email": "student.a2.q13@vivaflow.dev",
            "lane": "1",
            "ta": "TA One",
            "slot_number": "2",
            "scheduled_start": _iso(_at(15)),
            "check_in_time": _iso(_at(16)),
            "actual_start": _iso(_at(21)),
            "actual_end": _iso(_at(31)),
            "slot_status": "completed",
            "raw_weighted_score": "72.00",
            "penalty_percent": "0.00",
            "penalty_applied": "false",
            "final_score": "72.00",
            "finalized_at": _iso(_at(31)),
            "submission_time": "2026-01-20T08:50:00Z",
        },
        {
            "registration_number": "FA23-BCS-Q13-A3",
            "full_name": "Student a3",
            "email": "student.a3.q13@vivaflow.dev",
            "lane": "1",
            "ta": "TA One",
            "slot_number": "3",
            "scheduled_start": _iso(_at(30)),
            "check_in_time": _iso(_at(30)),
            "actual_start": _iso(_at(32)),
            "actual_end": _iso(_at(44)),
            "slot_status": "completed",
            "raw_weighted_score": "100.00",
            "penalty_percent": "20.00",
            "penalty_applied": "true",
            "final_score": "80.00",
            "finalized_at": _iso(_at(44)),
            "submission_time": "2026-01-20T09:31:00Z",
        },
        {
            "registration_number": "FA23-BCS-Q13-B1",
            "full_name": "Student b1",
            "email": "student.b1.q13@vivaflow.dev",
            "lane": "2",
            "ta": "TA Two",
            "slot_number": "1",
            "scheduled_start": _iso(_at(0)),
            "check_in_time": _iso(_at(1)),
            "actual_start": _iso(_at(3)),
            "actual_end": _iso(_at(18)),
            "slot_status": "completed",
            "raw_weighted_score": "58.00",
            "penalty_percent": "0.00",
            "penalty_applied": "false",
            "final_score": "58.00",
            "finalized_at": _iso(_at(18)),
            "submission_time": "2026-01-20T09:00:00Z",
        },
        {
            "registration_number": "FA23-BCS-Q13-B2",
            "full_name": "Student b2",
            "email": "student.b2.q13@vivaflow.dev",
            "lane": "2",
            "ta": "TA Two",
            "slot_number": "2",
            "scheduled_start": _iso(_at(15)),
            "check_in_time": "",
            "actual_start": "",
            "actual_end": "",
            "slot_status": "no_show",
            "raw_weighted_score": "",
            "penalty_percent": "",
            "penalty_applied": "",
            "final_score": "",
            "finalized_at": "",
            "submission_time": "2026-01-20T09:20:00Z",
        },
    ]


def test_analytics_consistency_and_export_authorization_and_lifecycle_gating(
    client, clock
) -> None:
    env = _bootstrap(client, clock, publish=False)
    session_id = env["session_id"]
    lane = env["lanes"][0]
    _, other_instructor_headers = _provision_instructor(
        client,
        clock,
        suffix="other",
        full_name="Dr Other",
        password="other-instructor-pass",
    )
    _, student_headers = _register_student(client, "auth")
    _, unassigned_ta_headers = _provision_ta(client, clock, "extra")

    endpoints = [
        (
            f"/api/v1/sessions/{session_id}/analytics",
            "analytics_not_available",
        ),
        (
            f"/api/v1/sessions/{session_id}/analytics/ta-consistency",
            "analytics_not_available",
        ),
        (
            f"/api/v1/sessions/{session_id}/grades/export",
            "export_not_available",
        ),
    ]

    for path, gate_code in endpoints:
        assert_error_envelope(client.get(path), 401, "not_authenticated")
        for headers in (
            student_headers,
            lane["ta_headers"],
            unassigned_ta_headers,
        ):
            assert_error_envelope(
                client.get(path, headers=headers), 403, "forbidden"
            )
        assert_error_envelope(
            client.get(path, headers=other_instructor_headers),
            404,
            "session_not_found",
        )
        error = assert_error_envelope(
            client.get(path, headers=env["instructor_headers"]),
            409,
            gate_code,
        )
        assert error["details"] == {"session_status": "draft"}

    publish = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=env["instructor_headers"],
    )
    assert publish.status_code == 200, publish.text

    for path, gate_code in endpoints:
        error = assert_error_envelope(
            client.get(path, headers=env["instructor_headers"]),
            409,
            gate_code,
        )
        assert error["details"] == {"session_status": "open"}

    clock.current = _at(0)
    start = client.post(
        f"/api/v1/sessions/{session_id}/start",
        headers=env["instructor_headers"],
    )
    assert start.status_code == 200, start.text

    for path, _ in endpoints:
        response = client.get(path, headers=env["instructor_headers"])
        assert response.status_code == 200, response.text
    export = client.get(
        f"/api/v1/sessions/{session_id}/grades/export",
        headers=env["instructor_headers"],
    )
    assert export.text == ",".join(GRADE_EXPORT_HEADER) + "\n"
