from sqlalchemy import func, select

from app.db.session import SessionLocal
from app.models.queue import QueueEvent
from app.models.session import (
    EvaluationSession,
    Lane,
    LaneBreak,
    RubricCriterion,
    Slot,
    SlotStatus,
)
from app.models.submission_import import (
    SubmissionImport,
    SubmissionImportOutcome,
    SubmissionImportRow,
)
from app.models.user import Role, User
from app.services.accounts import seed_accounts
from app.services.demo_seed import seed_demo
from tests.conftest import FakeClock
from tests.helpers import auth_headers, login_token


def _run_seed(now) -> object:
    with SessionLocal() as session:
        result = seed_demo(session, now=now)
        session.commit()
        return result


def _counts() -> dict[str, int]:
    with SessionLocal() as session:
        return {
            "users": session.scalar(select(func.count(User.id))) or 0,
            "instructors": session.scalar(
                select(func.count(User.id)).where(
                    User.role == Role.INSTRUCTOR.value
                )
            )
            or 0,
            "tas": session.scalar(
                select(func.count(User.id)).where(User.role == Role.TA.value)
            )
            or 0,
            "students": session.scalar(
                select(func.count(User.id)).where(
                    User.role == Role.STUDENT.value
                )
            )
            or 0,
            "sessions": session.scalar(
                select(func.count(EvaluationSession.id))
            )
            or 0,
            "criteria": session.scalar(select(func.count(RubricCriterion.id)))
            or 0,
            "lanes": session.scalar(select(func.count(Lane.id))) or 0,
            "breaks": session.scalar(select(func.count(LaneBreak.id))) or 0,
            "slots": session.scalar(select(func.count(Slot.id))) or 0,
            "waiting_slots": session.scalar(
                select(func.count(Slot.id)).where(
                    Slot.status == SlotStatus.WAITING.value
                )
            )
            or 0,
            "imports": session.scalar(
                select(func.count(SubmissionImport.id))
            )
            or 0,
            "import_rows": session.scalar(
                select(func.count(SubmissionImportRow.id))
            )
            or 0,
        }


def test_seed_demo_creates_full_idempotent_demo_dataset(
    client, clock: FakeClock
) -> None:
    first = _run_seed(clock.current)
    assert first.session_created is True
    assert first.accounts_created == 29
    assert first.accounts_existing == 0

    counts_after_first = _counts()
    assert counts_after_first["users"] == 29
    assert counts_after_first["instructors"] == 1
    assert counts_after_first["tas"] == 3
    assert counts_after_first["students"] == 25
    assert counts_after_first["sessions"] == 1
    assert counts_after_first["criteria"] == 3
    assert counts_after_first["lanes"] == 3
    assert counts_after_first["breaks"] == 4
    assert counts_after_first["slots"] >= 25
    assert counts_after_first["waiting_slots"] == 20
    assert counts_after_first["imports"] == 1
    assert counts_after_first["import_rows"] == 15

    second = _run_seed(clock.current)
    assert second.session_created is False
    assert second.accounts_created == 0
    assert second.accounts_existing == 29
    assert second.session_id == first.session_id
    assert _counts() == counts_after_first

    # No duplicate queue events either when re-running the seed.
    with SessionLocal() as session:
        assert session.scalar(select(func.count(QueueEvent.id))) == 0

    instructor_headers = auth_headers(
        login_token(client, "instructor@vivaflow.dev", "instructor123")
    )
    sessions = client.get(
        "/api/v1/sessions", headers=instructor_headers
    ).json()
    assert len(sessions) == 1
    session_summary = sessions[0]
    assert session_summary["status"] == "open"
    assert session_summary["course_code"] == "CSC336"

    session_id = session_summary["id"]
    detail_response = client.get(
        f"/api/v1/sessions/{session_id}", headers=instructor_headers
    )
    assert detail_response.status_code == 200
    detail = detail_response.json()
    assert detail["status"] == "open"
    assert detail["rubric_weight_total"] == 100.0
    assert len(detail["rubric_criteria"]) == 3
    assert len(detail["lanes"]) == 3
    for lane in detail["lanes"]:
        assert 0 <= len(lane["breaks"]) <= 2
        for lane_break in lane["breaks"]:
            assert lane_break["break_type"] == "scheduled"
            if lane_break["after_slot_number"] is not None:
                assert lane_break["duration_mins"] >= 1
            else:
                assert lane_break["starts_at"] is not None
                assert lane_break["ends_at"] is not None
                assert lane_break["starts_at"] < lane_break["ends_at"]

    slots = detail["slots"]
    assert len(slots) >= 25
    booked_student_ids = [
        slot["student_id"] for slot in slots if slot["student_id"] is not None
    ]
    assert len(booked_student_ids) == 20
    assert len(set(booked_student_ids)) == 20
    assert sum(slot["status"] == "waiting" for slot in slots) == 20
    assert sum(slot["status"] == "open" for slot in slots) > 0
    for lane_id in {lane["id"] for lane in detail["lanes"]}:
        assert any(slot["lane_id"] == lane_id for slot in slots)

    import_response = client.get(
        f"/api/v1/sessions/{session_id}/submission-imports",
        headers=instructor_headers,
    )
    assert import_response.status_code == 200
    imports = import_response.json()
    assert len(imports) == 1
    summary = imports[0]["summary"]
    assert summary["total"] == 15
    assert summary["applied"] == 12
    assert summary["unknown_reg_no"] == 1
    assert summary["not_booked"] == 1
    assert summary["invalid"] == 1
    assert summary["flagged_finalized"] == 0
    outcomes = {row["outcome"] for row in imports[0]["rows"]}
    assert outcomes == {
        SubmissionImportOutcome.APPLIED.value,
        SubmissionImportOutcome.UNKNOWN_REG_NO.value,
        SubmissionImportOutcome.NOT_BOOKED.value,
        SubmissionImportOutcome.INVALID.value,
    }
    applied_rows = [
        row
        for row in imports[0]["rows"]
        if row["outcome"] == SubmissionImportOutcome.APPLIED.value
    ]
    assert all(row["parsed_submitted_at"] is not None for row in applied_rows)
    applied_slot_ids = {row["slot_id"] for row in applied_rows}
    assert len(applied_slot_ids) == 12

    # Demo credentials documented in README work for every role.
    for email, password, expected_role in [
        ("ta@vivaflow.dev", "ta123456", "ta"),
        ("ta2@vivaflow.dev", "ta123456", "ta"),
        ("ta3@vivaflow.dev", "ta123456", "ta"),
        ("student@vivaflow.dev", "student123", "student"),
        ("student25@vivaflow.dev", "student123", "student"),
    ]:
        token = login_token(client, email, password)
        me = client.get("/api/v1/auth/me", headers=auth_headers(token))
        assert me.status_code == 200
        assert me.json()["role"] == expected_role


def test_seed_demo_converges_when_default_seed_accounts_already_exist(
    client, clock: FakeClock
) -> None:
    with SessionLocal() as session:
        initial = seed_accounts(session, now=clock.current)
        session.commit()
    assert len(initial) == 3

    first = _run_seed(clock.current)
    assert first.accounts_created == 26
    assert first.accounts_existing == 3
    counts = _counts()
    assert counts["users"] == 29
    assert counts["sessions"] == 1

    second = _run_seed(clock.current)
    assert second.accounts_created == 0
    assert second.accounts_existing == 29
    assert second.session_created is False
    assert _counts() == counts


def test_cli_seed_demo_is_idempotent_and_seed_accounts_still_works(
    client, clock: FakeClock, monkeypatch
) -> None:
    from app.cli import main
    import app.cli as cli_module

    monkeypatch.setattr(cli_module, "get_now", clock.now)

    assert main(["seed-demo"]) == 0
    counts = _counts()
    assert main(["seed-demo"]) == 0
    assert _counts() == counts

    # Re-running the original account seed converges on the existing accounts.
    assert main(["seed-accounts"]) == 0
    assert _counts() == counts
