from fastapi import APIRouter

from app.api.v1 import (
    analytics,
    auth,
    bookings,
    evaluations,
    health,
    queue,
    sessions,
    submission_imports,
)

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(sessions.router)
api_router.include_router(bookings.router)
api_router.include_router(queue.router)
api_router.include_router(evaluations.router)
api_router.include_router(submission_imports.router)
api_router.include_router(analytics.router)
