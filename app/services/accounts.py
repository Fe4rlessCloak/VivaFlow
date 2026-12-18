from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import get_now, to_utc
from app.core.security import hash_password, validate_password
from app.models.user import Role, User


def normalize_email(value: str) -> str:
    return value.strip().lower()


def normalize_registration_number(value: str) -> str:
    return value.strip().upper()


class AccountConflictError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class ProvisionResult:
    user: User
    created: bool


@dataclass(frozen=True)
class SeedAccount:
    role: Role
    full_name: str
    registration_number: str
    email: str
    password: str


DEFAULT_SEED_ACCOUNTS: tuple[SeedAccount, ...] = (
    SeedAccount(
        role=Role.INSTRUCTOR,
        full_name="Demo Instructor",
        registration_number="STAFF-INS-001",
        email="instructor@vivaflow.dev",
        password="instructor123",
    ),
    SeedAccount(
        role=Role.TA,
        full_name="Demo TA",
        registration_number="STAFF-TA-001",
        email="ta@vivaflow.dev",
        password="ta123456",
    ),
    SeedAccount(
        role=Role.STUDENT,
        full_name="Demo Student",
        registration_number="FA23-BCS-101",
        email="student@vivaflow.dev",
        password="student123",
    ),
)


def _coerce_role(role: Role | str) -> Role:
    return role if isinstance(role, Role) else Role(role)


def create_account(
    session: Session,
    *,
    full_name: str,
    registration_number: str,
    email: str,
    password: str,
    role: Role | str,
    now: datetime | None = None,
) -> User:
    normalized_full_name = full_name.strip()
    if not normalized_full_name:
        raise ValueError("Full name is required.")
    normalized_email = normalize_email(email)
    normalized_registration_number = normalize_registration_number(registration_number)
    if not normalized_email:
        raise ValueError("Email is required.")
    if not normalized_registration_number:
        raise ValueError("Registration number is required.")
    role_value = _coerce_role(role).value

    existing_email = session.scalar(
        select(User).where(User.email == normalized_email)
    )
    if existing_email is not None:
        raise AccountConflictError(
            "email_already_registered", "Email is already registered."
        )
    existing_registration = session.scalar(
        select(User).where(
            User.registration_number == normalized_registration_number
        )
    )
    if existing_registration is not None:
        raise AccountConflictError(
            "registration_number_already_registered",
            "Registration number is already registered.",
        )

    created_at = to_utc(now) if now is not None else to_utc(get_now())
    user = User(
        full_name=normalized_full_name,
        registration_number=normalized_registration_number,
        email=normalized_email,
        password_hash=hash_password(password),
        role=role_value,
        created_at=created_at,
        updated_at=created_at,
    )
    session.add(user)
    session.flush()
    return user


def provision_account(
    session: Session,
    *,
    full_name: str,
    registration_number: str,
    email: str,
    password: str,
    role: Role | str,
    now: datetime | None = None,
) -> ProvisionResult:
    normalized_email = normalize_email(email)
    normalized_registration_number = normalize_registration_number(registration_number)
    role_value = _coerce_role(role).value
    validate_password(password)

    existing_by_email = session.scalar(
        select(User).where(User.email == normalized_email)
    )
    existing_by_registration = session.scalar(
        select(User).where(
            User.registration_number == normalized_registration_number
        )
    )

    if existing_by_email is None and existing_by_registration is None:
        user = create_account(
            session,
            full_name=full_name,
            registration_number=registration_number,
            email=email,
            password=password,
            role=role_value,
            now=now,
        )
        return ProvisionResult(user=user, created=True)

    if (
        existing_by_email is not None
        and existing_by_registration is not None
        and existing_by_email.id != existing_by_registration.id
    ):
        raise AccountConflictError(
            "account_conflict",
            "Email and registration number belong to different accounts.",
        )

    existing = existing_by_email or existing_by_registration
    assert existing is not None
    if (
        existing.email != normalized_email
        or existing.registration_number != normalized_registration_number
        or existing.role != role_value
    ):
        raise AccountConflictError(
            "account_conflict",
            "An account already exists with different details.",
        )
    return ProvisionResult(user=existing, created=False)


def seed_accounts(
    session: Session,
    accounts: Sequence[SeedAccount] | None = None,
    *,
    now: datetime | None = None,
) -> list[ProvisionResult]:
    selected = list(accounts) if accounts is not None else list(DEFAULT_SEED_ACCOUNTS)
    return [
        provision_account(
            session,
            full_name=account.full_name,
            registration_number=account.registration_number,
            email=account.email,
            password=account.password,
            role=account.role,
            now=now,
        )
        for account in selected
    ]
