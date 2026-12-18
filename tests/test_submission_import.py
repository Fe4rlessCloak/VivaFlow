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
    email: str = "instructor.q11@vivaflow.dev",
    registration_number: str = "STAFF-INS-Q11",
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
    email = f"ta.{suffix}.q11@vivaflow.dev"
    ta_id = provision_user(
        now=clock.now(),
        role="ta",
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-Q11-{suffix.upper()}",
        email=email,
        password="ta-password-123",
    )
    token = login_token(client, email, "ta-password-123")
    return ta_id, auth_headers(token)


def _register_student(client, suffix: str, *, full_name: str | None = None):
    email = f"student.{suffix}.q11@vivaflow.dev"
    user = register_student(
        client,
        full_name=full_name or f"Student {suffix}",
        registration_number=f"FA23-BCS-Q11-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _bootstrap(
    client,
    clock,
    *,
    rubric: list[tuple[str, float, float]] | None = None,
    timezone_name: str = "Asia/Karachi",
    submission_deadline: str | None = "2026-01-20T09:00:00Z",
    penalty_tiers: list[dict[str, Any]] | None = None,
    publish: bool = True,
    start_minutes: int = 0,
    end_minutes: int = 60,
    slot_duration_mins: int = 15,
    second_ta_suffix: str | None = None,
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
            submission_deadline=submission_deadline,
            penalty_tiers=penalty_tiers
            if penalty_tiers is not None
            else [
                {"min_late_minutes": 1, "penalty_percent": 10},
                {"min_late_minutes": 1440, "penalty_percent": 20},
            ],
            timezone=timezone_name,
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

    slots: list[dict[str, Any]] = []
    if publish:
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


def _read_session(
    client, session_id: int, headers: dict[str, str]
) -> dict[str, Any]:
    response = client.get(f"/api/v1/sessions/{session_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()


def _upload_csv(
    client,
    session_id: int,
    headers: dict[str, str],
    csv_text: str,
    *,
    filename: str = "submissions.csv",
):
    return client.post(
        f"/api/v1/sessions/{session_id}/submission-imports",
        headers=headers,
        files={"file": (filename, csv_text.encode("utf-8"), "text/csv")},
    )


def test_instructor_uploads_csv_applies_submission_time_and_persists_import_event(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    student, student_headers = _register_student(client, "apply")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)

    clock.current = _at(-30)
    csv_text = (
        "reg_no,submitted_at\n"
        "fa23-bcs-q11-apply,2026-01-20T14:15:00+05:00\n"
    )
    response = _upload_csv(
        client, env["session_id"], env["instructor_headers"], csv_text
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["session_id"] == env["session_id"]
    assert body["uploaded_by_id"] == env["instructor_id"]
    assert body["created_at"] == _iso(_at(-30))
    assert body["original_filename"] == "submissions.csv"
    assert body["summary"] == {
        "total": 1,
        "applied": 1,
        "unknown_reg_no": 0,
        "not_booked": 0,
        "invalid": 0,
        "flagged_finalized": 0,
    }
    assert body["rows"] == [
        {
            "row_number": 2,
            "reg_no": "fa23-bcs-q11-apply",
            "submitted_at": "2026-01-20T14:15:00+05:00",
            "parsed_submitted_at": "2026-01-20T09:15:00Z",
            "outcome": "applied",
            "message": "Submission time applied to Slot.",
            "student_id": student["id"],
            "slot_id": slot_id,
            "lane_id": env["lane_id"],
        }
    ]

    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T09:15:00Z"

    detail = client.get(
        f"/api/v1/sessions/{env['session_id']}/submission-imports/{body['id']}",
        headers=env["instructor_headers"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json() == body
    history = client.get(
        f"/api/v1/sessions/{env['session_id']}/submission-imports",
        headers=env["instructor_headers"],
    )
    assert history.status_code == 200, history.text
    assert history.json() == [body]
