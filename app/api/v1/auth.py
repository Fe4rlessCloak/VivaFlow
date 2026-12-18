from fastapi import APIRouter
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, Now
from app.core.errors import AppError
from app.models.user import Role
from app.schemas.auth import RegisterRequest
from app.schemas.user import UserRead
from app.services.accounts import AccountConflictError, create_account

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
