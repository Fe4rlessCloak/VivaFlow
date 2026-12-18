from fastapi import APIRouter
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import CurrentUser, DbSession, Now
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.security import create_access_token, verify_password
from app.models.user import Role, User
from app.schemas.auth import LoginRequest, RegisterRequest, TokenResponse
from app.schemas.user import UserRead
from app.services.accounts import (
    AccountConflictError,
    create_account,
    normalize_email,
)

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/register", response_model=UserRead, status_code=201)
def register(
    payload: RegisterRequest,
    db: DbSession,
    now: Now,
) -> UserRead:
    if payload.role is not None and payload.role.strip().lower() != Role.STUDENT.value:
        raise AppError(
            403,
            "role_not_allowed",
            "Public registration creates student accounts only.",
        )
    try:
        user = create_account(
            db,
            full_name=payload.full_name,
            registration_number=payload.registration_number,
            email=str(payload.email),
            password=payload.password,
            role=Role.STUDENT,
            now=now,
        )
        db.commit()
    except AccountConflictError as exc:
        db.rollback()
        raise AppError(409, exc.code, exc.message) from exc
    except IntegrityError as exc:
        db.rollback()
        raise AppError(
            409,
            "account_conflict",
            "An account with this email or registration number already exists.",
        ) from exc
    return UserRead.model_validate(user)


@router.post("/login", response_model=TokenResponse)
def login(payload: LoginRequest, db: DbSession, now: Now) -> TokenResponse:
    email = normalize_email(str(payload.email))
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise AppError(401, "invalid_credentials", "Invalid email or password.")

    settings = get_settings()
    token = create_access_token(user_id=user.id, role=user.role, now=now)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=settings.jwt_expiry_hours * 3600,
        user=UserRead.model_validate(user),
    )


@router.get("/me", response_model=UserRead)
def read_profile(current_user: CurrentUser) -> UserRead:
    return UserRead.model_validate(current_user)
