import random
from collections.abc import Callable
from datetime import datetime
from typing import Annotated

from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from app.core.clock import get_now
from app.core.errors import AppError
from app.core.randomness import get_rng
from app.core.security import (
    InvalidTokenError,
    TokenExpiredError,
    decode_access_token,
)
from app.db.session import get_db
from app.models.user import Role, User

bearer_scheme = HTTPBearer(auto_error=False)

DbSession = Annotated[Session, Depends(get_db)]
Now = Annotated[datetime, Depends(get_now)]
Rng = Annotated[random.Random, Depends(get_rng)]


def _unauthorized(code: str, message: str) -> AppError:
    return AppError(
        401,
        code,
        message,
        headers={"WWW-Authenticate": "Bearer"},
    )


def get_current_user(
    credentials: Annotated[
        HTTPAuthorizationCredentials | None, Depends(bearer_scheme)
    ],
    db: DbSession,
    now: Now,
) -> User:
    if (
        credentials is None
        or credentials.scheme.lower() != "bearer"
        or not credentials.credentials
    ):
        raise _unauthorized(
            "not_authenticated",
            "Authentication credentials were not provided.",
        )

    try:
        payload = decode_access_token(credentials.credentials, now=now)
    except TokenExpiredError as exc:
        raise _unauthorized(
            "token_expired", "Authentication token has expired."
        ) from exc
    except InvalidTokenError as exc:
        raise _unauthorized(
            "invalid_token", "Invalid authentication token."
        ) from exc

    user = db.get(User, payload.user_id)
    if user is None:
        raise _unauthorized("invalid_token", "Invalid authentication token.")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_roles(*roles: Role | str) -> Callable[..., User]:
    allowed = {Role(role).value for role in roles}

    def role_dependency(current_user: CurrentUser) -> User:
        if Role(current_user.role).value not in allowed:
            raise AppError(
                403,
                "forbidden",
                "You do not have permission to perform this action.",
            )
        return current_user

    return role_dependency


__all__ = [
    "CurrentUser",
    "DbSession",
    "Now",
    "Rng",
    "bearer_scheme",
    "get_current_user",
    "get_db",
    "get_rng",
    "require_roles",
]
