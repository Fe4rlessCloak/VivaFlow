from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.api.deps import DbSession, require_roles
from app.models.user import Role, User
from app.schemas.user import UserRead

router = APIRouter(prefix="/students", tags=["students"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


@router.get("", response_model=list[UserRead])
def list_student_directory(
    db: DbSession,
    current_user: InstructorUser,
    search: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> list[UserRead]:
    statement = select(User).where(User.role == Role.STUDENT.value)
    term = (search or "").strip()
    if term:
        pattern = f"%{term}%"
        statement = statement.where(
            or_(
                User.full_name.ilike(pattern),
                User.registration_number.ilike(pattern),
                User.email.ilike(pattern),
            )
        )
    students = db.scalars(
        statement.order_by(User.id).offset(offset).limit(limit)
    ).all()
    return [UserRead.model_validate(student) for student in students]
