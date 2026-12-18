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


def _upload_plain_text(
    client,
    session_id: int,
    headers: dict[str, str],
    csv_text: str,
):
    return client.post(
        f"/api/v1/sessions/{session_id}/submission-imports",
        headers={**headers, "Content-Type": "text/csv"},
        content=csv_text.encode("utf-8"),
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


def test_import_report_cases_header_validation_and_blank_rows(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    student, student_headers = _register_student(client, "report")
    not_booked_student, _ = _register_student(client, "notbooked")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)

    bad_header = _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted\nFA23-BCS-Q11-REPORT,2026-01-20T09:15:00Z\n",
    )
    error = assert_error_envelope(
        bad_header, 422, "invalid_submission_import_header"
    )
    assert error["details"] == {
        "expected": ["reg_no", "submitted_at"],
        "actual": ["reg_no", "submitted"],
    }
    extra_header = _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted_at,extra\n",
    )
    assert_error_envelope(
        extra_header, 422, "invalid_submission_import_header"
    )
    empty_body = _upload_csv(client, env["session_id"], env["instructor_headers"], "")
    assert_error_envelope(empty_body, 422, "invalid_submission_import_header")

    history_empty = client.get(
        f"/api/v1/sessions/{env['session_id']}/submission-imports",
        headers=env["instructor_headers"],
    )
    assert history_empty.status_code == 200
    assert history_empty.json() == []
    session = _read_session(client, env["session_id"], env["instructor_headers"])
    assert all(slot["submission_time"] is None for slot in session["slots"])

    csv_text = (
        "\ufeff reg_no , submitted_at \n"
        "\n"
        " FA23-BCS-Q11-REPORT , 2026-01-20T09:15:00Z \n"
        "FA23-UNKNOWN-999,2026-01-20T09:20:00Z\n"
        "FA23-BCS-Q11-NOTBOOKED,2026-01-20T09:25:00Z\n"
        "FA23-BCS-Q11-REPORT,\n"
        "FA23-BCS-Q11-REPORT,not-a-timestamp\n"
        "FA23-BCS-Q11-REPORT,2026-01-20T09:30:00Z,extra\n"
        ",2026-01-20T09:35:00Z\n"
    )
    response = _upload_csv(
        client, env["session_id"], env["instructor_headers"], csv_text
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["summary"] == {
        "total": 7,
        "applied": 1,
        "unknown_reg_no": 1,
        "not_booked": 1,
        "invalid": 4,
        "flagged_finalized": 0,
    }
    rows = body["rows"]
    assert [row["row_number"] for row in rows] == [3, 4, 5, 6, 7, 8, 9]
    assert [row["outcome"] for row in rows] == [
        "applied",
        "unknown_reg_no",
        "not_booked",
        "invalid",
        "invalid",
        "invalid",
        "invalid",
    ]

    applied, unknown, not_booked, missing_ts, bad_ts, extra_col, missing_reg = rows
    assert applied["reg_no"] == "FA23-BCS-Q11-REPORT"
    assert applied["submitted_at"] == "2026-01-20T09:15:00Z"
    assert applied["parsed_submitted_at"] == "2026-01-20T09:15:00Z"
    assert applied["student_id"] == student["id"]
    assert applied["slot_id"] == slot_id
    assert applied["lane_id"] == env["lane_id"]
    assert applied["message"] == "Submission time applied to Slot."

    assert unknown["reg_no"] == "FA23-UNKNOWN-999"
    assert unknown["parsed_submitted_at"] == "2026-01-20T09:20:00Z"
    assert unknown["student_id"] is None
    assert unknown["slot_id"] is None

    assert not_booked["reg_no"] == "FA23-BCS-Q11-NOTBOOKED"
    assert not_booked["parsed_submitted_at"] == "2026-01-20T09:25:00Z"
    assert not_booked["student_id"] == not_booked_student["id"]
    assert not_booked["slot_id"] is None

    assert missing_ts["submitted_at"] is None
    assert missing_ts["parsed_submitted_at"] is None
    assert bad_ts["parsed_submitted_at"] is None
    assert extra_col["parsed_submitted_at"] is None
    assert missing_reg["parsed_submitted_at"] == "2026-01-20T09:35:00Z"
    assert all(row["message"] for row in rows)

    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T09:15:00Z"


def test_naive_timestamp_uses_session_timezone_and_reupload_overwrites_unfinalized(
    client, clock
) -> None:
    env = _bootstrap(client, clock, timezone_name="Asia/Karachi")
    student, student_headers = _register_student(client, "timezone")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)

    first = _upload_csv(
        client,
        env["session_id"],
        env["ta_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-TIMEZONE,2026-01-20T14:15:00\n",
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["uploaded_by_id"] == env["ta_id"]
    assert first_body["rows"][0]["parsed_submitted_at"] == "2026-01-20T09:15:00Z"
    assert first_body["rows"][0]["submitted_at"] == "2026-01-20T14:15:00"
    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T09:15:00Z"

    second = _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-TIMEZONE,2026-01-20T15:00:00\n",
    )
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["uploaded_by_id"] == env["instructor_id"]
    assert second_body["rows"][0]["outcome"] == "applied"
    assert second_body["rows"][0]["parsed_submitted_at"] == "2026-01-20T10:00:00Z"
    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T10:00:00Z"

    history = client.get(
        f"/api/v1/sessions/{env['session_id']}/submission-imports",
        headers=env["ta_headers"],
    )
    assert history.status_code == 200, history.text
    assert [item["id"] for item in history.json()] == [
        first_body["id"],
        second_body["id"],
    ]


def _activate(client, env: dict[str, Any], clock, *, at: datetime | None = None):
    clock.current = at or T0
    response = client.post(
        f"/api/v1/sessions/{env['session_id']}/start",
        headers=env["instructor_headers"],
    )
    assert response.status_code == 200, response.text
    return response


def _check_in(client, session_id: int, slot_id: int, headers: dict[str, str]):
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/check-in",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response


def _start(client, session_id: int, slot_id: int, headers: dict[str, str]):
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/start",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response


def _complete(
    client,
    session_id: int,
    slot_id: int,
    headers: dict[str, str],
    payload: dict[str, Any],
):
    response = client.post(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/complete",
        headers=headers,
        json=payload,
    )
    assert response.status_code == 200, response.text
    return response


def _get_staff_evaluation(
    client, session_id: int, slot_id: int, headers: dict[str, str]
):
    response = client.get(
        f"/api/v1/sessions/{session_id}/slots/{slot_id}/evaluation",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_import_flags_finalized_rows_without_changing_slot_or_score(
    client, clock
) -> None:
    env = _bootstrap(
        client, clock, submission_deadline="2026-01-20T10:00:00Z"
    )
    student, student_headers = _register_student(client, "finalized")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    _activate(client, env, clock)
    clock.current = _at(1)
    _check_in(client, env["session_id"], slot_id, student_headers)
    clock.current = _at(2)
    _start(client, env["session_id"], slot_id, env["ta_headers"])

    first = _upload_csv(
        client,
        env["session_id"],
        env["ta_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-FINALIZED,2026-01-20T09:45:00Z\n",
    )
    assert first.status_code == 201, first.text
    assert first.json()["rows"][0]["outcome"] == "applied"

    code_id = next(c["id"] for c in env["criteria"] if c["title"] == "Code")
    viva_id = next(c["id"] for c in env["criteria"] if c["title"] == "Viva")
    clock.current = _at(20)
    _complete(
        client,
        env["session_id"],
        slot_id,
        env["ta_headers"],
        {
            "criterion_scores": [
                {"criterion_id": code_id, "awarded_score": 8},
                {"criterion_id": viva_id, "awarded_score": 5},
            ]
        },
    )
    evaluation_before = _get_staff_evaluation(
        client, env["session_id"], slot_id, env["ta_headers"]
    )
    assert evaluation_before["finalized"] is True
    assert evaluation_before["raw_weighted_score"] == 62.0
    assert evaluation_before["final_score"] == 62.0
    assert evaluation_before["penalty_percent"] == 0.0

    clock.current = _at(25)
    second = _upload_csv(
        client,
        env["session_id"],
        env["instructor_headers"],
        "reg_no,submitted_at\nFA23-BCS-Q11-FINALIZED,2026-01-20T11:00:00Z\n",
    )
    assert second.status_code == 201, second.text
    second_body = second.json()
    assert second_body["summary"] == {
        "total": 1,
        "applied": 0,
        "unknown_reg_no": 0,
        "not_booked": 0,
        "invalid": 0,
        "flagged_finalized": 1,
    }
    flagged = second_body["rows"][0]
    assert flagged["outcome"] == "flagged_finalized"
    assert flagged["student_id"] == student["id"]
    assert flagged["slot_id"] == slot_id
    assert flagged["lane_id"] == env["lane_id"]
    assert flagged["parsed_submitted_at"] == "2026-01-20T11:00:00Z"
    assert flagged["submitted_at"] == "2026-01-20T11:00:00Z"

    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T09:45:00Z"
    evaluation_after = _get_staff_evaluation(
        client, env["session_id"], slot_id, env["ta_headers"]
    )
    assert evaluation_after == evaluation_before

    detail = client.get(
        f"/api/v1/sessions/{env['session_id']}/submission-imports/"
        f"{second_body['id']}",
        headers=env["ta_headers"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json() == second_body


def test_import_permissions_and_draft_gating(client, clock) -> None:
    env = _bootstrap(client, clock, publish=False)
    student, student_headers = _register_student(client, "perm")
    unassigned_ta_id, unassigned_ta_headers = _provision_ta(
        client, clock, "unassigned"
    )
    other_instructor_id, other_instructor_headers = _provision_instructor(
        client,
        clock,
        email="other.instructor.q11@vivaflow.dev",
        registration_number="STAFF-INS-Q11-OTHER",
        full_name="Dr Imran Malik",
        password="other-instructor-pass",
    )
    assert unassigned_ta_id != env["ta_id"]
    assert other_instructor_id != env["instructor_id"]

    csv_text = (
        "reg_no,submitted_at\n"
        "FA23-BCS-Q11-PERM,2026-01-20T09:15:00Z\n"
    )
    upload_url = f"/api/v1/sessions/{env['session_id']}/submission-imports"

    assert_error_envelope(
        _upload_plain_text(client, env["session_id"], env["instructor_headers"], csv_text),
        409,
        "submission_import_not_allowed",
    )
    assert_error_envelope(
        _upload_plain_text(client, env["session_id"], env["ta_headers"], csv_text),
        409,
        "submission_import_not_allowed",
    )
    for blocked_headers, status_code, code in (
        (unassigned_ta_headers, 404, "session_not_found"),
        (other_instructor_headers, 404, "session_not_found"),
        (student_headers, 403, "forbidden"),
    ):
        assert_error_envelope(
            _upload_plain_text(
                client, env["session_id"], blocked_headers, csv_text
            ),
            status_code,
            code,
        )
    assert_error_envelope(
        _upload_plain_text(client, env["session_id"], {}, csv_text),
        401,
        "not_authenticated",
    )

    published = client.post(
        f"/api/v1/sessions/{env['session_id']}/publish",
        headers=env["instructor_headers"],
    )
    assert published.status_code == 200, published.text
    slots = sorted(
        (
            slot
            for slot in published.json()["slots"]
            if slot["lane_id"] == env["lane_id"]
        ),
        key=lambda slot: slot["slot_number"],
    )
    slot_id = slots[0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)

    uploaded = _upload_plain_text(
        client, env["session_id"], env["ta_headers"], csv_text
    )
    assert uploaded.status_code == 201, uploaded.text
    import_body = uploaded.json()
    assert import_body["uploaded_by_id"] == env["ta_id"]
    assert import_body["rows"][0]["outcome"] == "applied"

    for allowed_headers in (env["instructor_headers"], env["ta_headers"]):
        detail = client.get(
            f"{upload_url}/{import_body['id']}", headers=allowed_headers
        )
        assert detail.status_code == 200, detail.text
        assert detail.json() == import_body
        history = client.get(upload_url, headers=allowed_headers)
        assert history.status_code == 200, history.text
        assert history.json() == [import_body]

    missing_detail = client.get(
        f"{upload_url}/999999", headers=env["instructor_headers"]
    )
    assert_error_envelope(missing_detail, 404, "submission_import_not_found")
    for blocked_headers, status_code, code in (
        (student_headers, 403, "forbidden"),
        (unassigned_ta_headers, 404, "session_not_found"),
        (other_instructor_headers, 404, "session_not_found"),
    ):
        assert_error_envelope(
            client.get(upload_url, headers=blocked_headers), status_code, code
        )
        assert_error_envelope(
            client.get(
                f"{upload_url}/{import_body['id']}",
                headers=blocked_headers,
            ),
            status_code,
            code,
        )
    assert_error_envelope(
        client.get(upload_url), 401, "not_authenticated"
    )
    assert_error_envelope(
        _upload_plain_text(
            client,
            env["session_id"],
            unassigned_ta_headers,
            csv_text,
        ),
        404,
        "session_not_found",
    )
    assert_error_envelope(
        _upload_plain_text(
            client,
            env["session_id"],
            other_instructor_headers,
            csv_text,
        ),
        404,
        "session_not_found",
    )


def test_import_rejected_when_completed_but_history_remains_readable(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    upload_url = f"/api/v1/sessions/{env['session_id']}/submission-imports"
    csv_text = "reg_no,submitted_at\n"
    first = _upload_plain_text(
        client, env["session_id"], env["instructor_headers"], csv_text
    )
    assert first.status_code == 201, first.text
    first_body = first.json()
    assert first_body["summary"]["total"] == 0
    assert first_body["rows"] == []

    started = client.post(
        f"/api/v1/sessions/{env['session_id']}/start",
        headers=env["instructor_headers"],
    )
    assert started.status_code == 200, started.text
    completed = client.post(
        f"/api/v1/sessions/{env['session_id']}/complete",
        headers=env["instructor_headers"],
    )
    assert completed.status_code == 200, completed.text

    blocked = _upload_plain_text(
        client, env["session_id"], env["instructor_headers"], csv_text
    )
    assert_error_envelope(blocked, 409, "submission_import_not_allowed")
    history = client.get(upload_url, headers=env["instructor_headers"])
    assert history.status_code == 200, history.text
    assert history.json() == [first_body]
    detail = client.get(
        f"{upload_url}/{first_body['id']}",
        headers=env["instructor_headers"],
    )
    assert detail.status_code == 200, detail.text
    assert detail.json() == first_body


def test_import_accepts_plain_text_and_rejects_json_envelope(
    client, clock
) -> None:
    env = _bootstrap(client, clock)
    student, student_headers = _register_student(client, "shapes")
    slot_id = env["slots"][0]["id"]
    _book(client, env["session_id"], slot_id, student_headers)
    upload_url = f"/api/v1/sessions/{env['session_id']}/submission-imports"

    plain = _upload_plain_text(
        client,
        env["session_id"],
        env["instructor_headers"],
        (
            "reg_no,submitted_at\n"
            "FA23-BCS-Q11-SHAPES,2026-01-20T09:15:00Z\n"
        ),
    )
    assert plain.status_code == 201, plain.text
    plain_body = plain.json()
    assert plain_body["original_filename"] is None
    assert plain_body["rows"][0]["outcome"] == "applied"
    assert plain_body["rows"][0]["parsed_submitted_at"] == "2026-01-20T09:15:00Z"

    as_json = client.post(
        upload_url,
        headers=env["instructor_headers"],
        json={
            "csv": (
                "reg_no,submitted_at\n"
                "FA23-BCS-Q11-SHAPES,2026-01-20T09:30:00Z\n"
            )
        },
    )
    assert_error_envelope(
        as_json, 422, "invalid_submission_import_payload"
    )

    session = _read_session(client, env["session_id"], env["instructor_headers"])
    slot = next(item for item in session["slots"] if item["id"] == slot_id)
    assert slot["submission_time"] == "2026-01-20T09:15:00Z"

    missing_file = client.post(
        upload_url,
        headers=env["instructor_headers"],
        files={"other": ("x.txt", b"ignored", "text/plain")},
    )
    assert_error_envelope(
        missing_file, 422, "invalid_submission_import_payload"
    )
    bad_json = client.post(
        upload_url,
        headers={
            **env["instructor_headers"],
            "Content-Type": "application/json",
        },
        content=b"{not json",
    )
    assert_error_envelope(bad_json, 422, "invalid_submission_import_payload")
    missing_csv_json = client.post(
        upload_url,
        headers=env["instructor_headers"],
        json={"not_csv": "x"},
    )
    assert_error_envelope(
        missing_csv_json, 422, "invalid_submission_import_payload"
    )
    bad_utf8 = client.post(
        upload_url,
        headers={
            **env["instructor_headers"],
            "Content-Type": "text/csv",
        },
        content=b"\xff\xfe\xfa",
    )
    assert_error_envelope(bad_utf8, 422, "invalid_submission_import_payload")
