import pytest
from app.db.session import SessionLocal
from app.models.user import Role
from app.services.accounts import (
    AccountConflictError,
    provision_account,
    seed_accounts,
)
from tests.conftest import FakeClock
from tests.helpers import auth_headers


def test_provision_account_creates_instructor_ta_and_student_idempotently(
    client, clock: FakeClock
) -> None:
    specs = [
        {
            "role": Role.INSTRUCTOR,
            "full_name": "Dr Sara Ahmed",
            "registration_number": "STAFF-INS-001",
            "email": "sara.ahmed@vivaflow.dev",
            "password": "instructor-pass",
        },
        {
            "role": Role.TA,
            "full_name": "Bilal Tariq",
            "registration_number": "STAFF-TA-001",
            "email": "bilal.tariq@vivaflow.dev",
            "password": "ta-password-123",
        },
        {
            "role": Role.STUDENT,
            "full_name": "Hamza Ali",
            "registration_number": "FA23-BCS-050",
            "email": "hamza.ali@vivaflow.dev",
            "password": "student-pass-123",
        },
    ]

    with SessionLocal() as session:
        first = [
            provision_account(
                session,
                now=clock.current,
                **spec,
            )
            for spec in specs
        ]
        session.commit()
        second = [
            provision_account(
                session,
                now=clock.current,
                **spec,
            )
            for spec in specs
        ]
        session.commit()

    for spec, first_result, second_result in zip(specs, first, second):
        assert first_result.created is True
        assert second_result.created is False
        assert second_result.user.id == first_result.user.id
        assert first_result.user.role == spec["role"].value
        assert first_result.user.created_at == clock.current

        login = client.post(
            "/api/v1/auth/login",
            json={"email": spec["email"], "password": spec["password"]},
        )
        assert login.status_code == 200, login.text
        body = login.json()
        assert body["user"]["role"] == spec["role"].value
        assert body["user"]["id"] == first_result.user.id

        profile = client.get(
            "/api/v1/auth/me", headers=auth_headers(body["access_token"])
        )
        assert profile.status_code == 200
        assert profile.json() == body["user"]


def test_provision_account_rejects_conflicting_existing_identity(
    clock: FakeClock,
) -> None:
    with SessionLocal() as session:
        provision_account(
            session,
            role=Role.TA,
            full_name="Bilal Tariq",
            registration_number="STAFF-TA-001",
            email="bilal.tariq@vivaflow.dev",
            password="ta-password-123",
            now=clock.current,
        )
        session.commit()

        with pytest.raises(AccountConflictError) as error:
            provision_account(
                session,
                role=Role.INSTRUCTOR,
                full_name="Bilal Tariq",
                registration_number="STAFF-TA-001",
                email="bilal.tariq@vivaflow.dev",
                password="ta-password-123",
                now=clock.current,
            )

    assert error.value.code == "account_conflict"


def test_seed_accounts_is_idempotent_and_covers_all_roles(
    client, clock: FakeClock
) -> None:
    with SessionLocal() as session:
        first = seed_accounts(session, now=clock.current)
        session.commit()
        second = seed_accounts(session, now=clock.current)
        session.commit()

    assert {result.user.role for result in first} == {"instructor", "ta", "student"}
    assert all(result.created for result in first)
    assert all(not result.created for result in second)
    assert {result.user.id for result in first} == {
        result.user.id for result in second
    }

    for result in first:
        login = client.post(
            "/api/v1/auth/login",
            json={
                "email": result.user.email,
                "password": {
                    "instructor": "instructor123",
                    "ta": "ta123456",
                    "student": "student123",
                }[result.user.role],
            },
        )
        assert login.status_code == 200, login.text


def test_cli_provision_creates_account(
    client, clock: FakeClock, monkeypatch
) -> None:
    from app.cli import main
    import app.cli as cli_module

    monkeypatch.setattr(cli_module, "get_now", clock.now)
    exit_code = main(
        [
            "provision",
            "--role",
            "instructor",
            "--full-name",
            "Dr CLI Instructor",
            "--registration-number",
            "STAFF-INS-CLI",
            "--email",
            "cli.instructor@vivaflow.dev",
            "--password",
            "cli-password-123",
        ]
    )

    assert exit_code == 0
    login = client.post(
        "/api/v1/auth/login",
        json={
            "email": "cli.instructor@vivaflow.dev",
            "password": "cli-password-123",
        },
    )
    assert login.status_code == 200
    assert login.json()["user"]["role"] == "instructor"
