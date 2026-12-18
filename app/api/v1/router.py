from fastapi import APIRouter

from app.api.v1 import (
    analytics,
    auth,
    bookings,
    evaluations,
    health,
    lanes,
    queue,
    rubric,
    sessions,
    students,
    submission_imports,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(students.router)
api_router.include_router(sessions.router)
api_router.include_router(rubric.router)
api_router.include_router(lanes.router)
api_router.include_router(bookings.router)
api_router.include_router(queue.router)
api_router.include_router(evaluations.router)
api_router.include_router(submission_imports.router)
api_router.include_router(analytics.router)
