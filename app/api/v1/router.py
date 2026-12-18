from fastapi import APIRouter

from app.api.v1 import auth, bookings, health, queue, sessions

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(auth.router)
api_router.include_router(sessions.router)
api_router.include_router(bookings.router)
api_router.include_router(queue.router)
