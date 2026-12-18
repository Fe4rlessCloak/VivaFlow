from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt

from app.core.clock import get_now, to_utc
from app.core.config import get_settings
from app.models.user import Role

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(
            f"Password must be at least {MIN_PASSWORD_LENGTH} characters long."
        )
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(
            f"Password must be at most {MAX_PASSWORD_BYTES} bytes long."
        )


def hash_password(password: str) -> str:
    validate_password(password)
    rounds = get_settings().bcrypt_rounds
    hashed = bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt(rounds=rounds))
    return hashed.decode("utf-8")


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return bcrypt.checkpw(
            password.encode("utf-8"), password_hash.encode("utf-8")
        )
    except (ValueError, TypeError):
        return False


class TokenError(Exception):
    pass


class InvalidTokenError(TokenError):
    pass


class TokenExpiredError(TokenError):
    pass


@dataclass(frozen=True)
class TokenPayload:
    user_id: int
    role: Role
    issued_at: datetime
    expires_at: datetime


def create_access_token(
    *,
    user_id: int,
    role: Role | str,
    now: datetime | None = None,
    expires_hours: int | None = None,
) -> str:
    settings = get_settings()
    current_time = to_utc(now) if now is not None else to_utc(get_now())
    role_value = role.value if isinstance(role, Role) else Role(role).value
    expiry_hours = (
        expires_hours if expires_hours is not None else settings.jwt_expiry_hours
    )
    expires_at = current_time + timedelta(hours=expiry_hours)
    payload = {
        "sub": str(user_id),
        "role": role_value,
        "type": "access",
        "iat": int(current_time.timestamp()),
        "exp": int(expires_at.timestamp()),
    }
    return jwt.encode(
        payload,
        settings.jwt_secret,
        algorithm=settings.jwt_algorithm,
    )


def decode_access_token(token: str, *, now: datetime) -> TokenPayload:
    settings = get_settings()
    try:
        payload = jwt.decode(
            token,
            settings.jwt_secret,
            algorithms=[settings.jwt_algorithm],
            options={
                "verify_exp": False,
                "verify_iat": False,
                "verify_nbf": False,
                "require": ["sub", "role", "type", "iat", "exp"],
            },
        )
    except jwt.PyJWTError as exc:
        raise InvalidTokenError("Invalid authentication token.") from exc

    try:
        if payload["type"] != "access":
            raise InvalidTokenError("Invalid authentication token.")
        user_id = int(payload["sub"])
        role = Role(payload["role"])
        issued_at = datetime.fromtimestamp(int(payload["iat"]), tz=timezone.utc)
        expires_at = datetime.fromtimestamp(int(payload["exp"]), tz=timezone.utc)
    except InvalidTokenError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidTokenError("Invalid authentication token.") from exc

    current_time = to_utc(now)
    if current_time >= expires_at:
        raise TokenExpiredError("Authentication token has expired.")

    return TokenPayload(
        user_id=user_id,
        role=role,
        issued_at=issued_at,
        expires_at=expires_at,
    )
