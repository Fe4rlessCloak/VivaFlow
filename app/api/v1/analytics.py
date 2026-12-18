from typing import Annotated

from fastapi import APIRouter, Depends, Response

from app.api.deps import DbSession, Now, require_roles
from app.models.user import Role, User
from app.schemas.analytics import (
    SessionAnalyticsRead,
    TAConsistencyViewRead,
)
from app.services import analytics as analytics_service
from app.services import grade_export as grade_export_service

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


@router.get("/{session_id}/grades/export")
def export_session_grades(
    session_id: int,
    db: DbSession,
    current_user: InstructorUser,
) -> Response:
    export = grade_export_service.build_grade_export(
        db,
        session_id=session_id,
        user=current_user,
    )
    return Response(
        content=export.content,
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": (
                f'attachment; filename="{export.filename}"'
            )
        },
    )
