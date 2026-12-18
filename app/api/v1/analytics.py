from typing import Annotated

from fastapi import APIRouter, Depends

from app.api.deps import DbSession, Now, require_roles
from app.models.user import Role, User
from app.schemas.analytics import (
    SessionAnalyticsRead,
    TAConsistencyViewRead,
)
from app.services import analytics as analytics_service

router = APIRouter(prefix="/sessions", tags=["analytics"])

InstructorUser = Annotated[User, Depends(require_roles(Role.INSTRUCTOR))]


@router.get("/{session_id}/analytics", response_model=SessionAnalyticsRead)
def read_session_analytics(
    session_id: int,
    db: DbSession,
    now: Now,
    current_user: InstructorUser,
) -> SessionAnalyticsRead:
    return analytics_service.get_session_analytics(
        db,
        session_id=session_id,
        user=current_user,
        now=now,
    )


@router.get(
    "/{session_id}/analytics/ta-consistency",
    response_model=TAConsistencyViewRead,
)
def read_ta_consistency_view(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> TAConsistencyViewRead:
    return analytics_service.get_ta_consistency_view(
        db,
        session_id=session_id,
        user=current_user,
    )
