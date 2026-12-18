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

ANALYTICS_HEADER = [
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
            "current_viva": None,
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
            "current_viva": {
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
            "current_viva": None,
            "on_break": True,
            "break_ends_at": _iso(_at(35)),
            "break_status": "active",
            "pending_break_ends_at": None,
        },
    ]
