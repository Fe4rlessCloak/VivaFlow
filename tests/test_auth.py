from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.core.config import get_settings
from tests.conftest import FakeClock
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    register_student,
    student_payload,
)


def login(client, email: str = "ayesha.khan@example.com", password: str = "correct-horse-battery"):
    return client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )


def test_login_returns_jwt_and_profile_returns_authenticated_user(
    client, clock: FakeClock
) -> None:
    registered = register_student(client)
    clock.advance(minutes=5)

    response = login(client, email="  AYESHA.KHAN@EXAMPLE.COM ")

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 8 * 60 * 60
    assert body["user"] == registered
    token = body["access_token"]
    assert isinstance(token, str)
    assert token.count(".") == 2
    assert "password" not in body["user"]

    profile = client.get("/api/v1/auth/me", headers=auth_headers(token))

    assert profile.status_code == 200
    assert profile.json() == registered


def test_login_rejects_wrong_password_and_unknown_email(client) -> None:
    register_student(client)

    wrong_password = login(client, password="not-the-password")
    wrong_email = login(client, email="nobody@example.com")

    for response in (wrong_password, wrong_email):
        error = assert_error_envelope(response, 401, "invalid_credentials")
        assert error["message"] == "Invalid email or password."


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer"}, {"Authorization": "Basic abc"}])
def test_profile_without_valid_bearer_returns_401(client, headers) -> None:
    response = client.get("/api/v1/auth/me", headers=headers)

    error = assert_error_envelope(response, 401, "not_authenticated")
    assert error["message"] == "Authentication credentials were not provided."
    assert response.headers["www-authenticate"] == "Bearer"


@pytest.mark.parametrize("token", ["not-a-jwt", "a.b.c", "eyJhbGciOiJub25lIn0.eyJzdWIiOiIxIn0."])
def test_profile_with_invalid_token_returns_401(client, token: str) -> None:
    response = client.get("/api/v1/auth/me", headers=auth_headers(token))

    error = assert_error_envelope(response, 401, "invalid_token")
    assert error["message"] == "Invalid authentication token."
    assert response.headers["www-authenticate"] == "Bearer"


def test_token_signed_with_wrong_secret_or_for_missing_user_is_rejected(
    client, clock: FakeClock
) -> None:
    register_student(client)
    now = clock.current
    claims = {
        "sub": "1",
        "role": "student",
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(hours=1)).timestamp()),
    }
    wrong_secret = jwt.encode(
        claims, "wrong-secret-that-is-at-least-32-bytes", algorithm="HS256"
    )
    response = client.get("/api/v1/auth/me", headers=auth_headers(wrong_secret))
    assert_error_envelope(response, 401, "invalid_token")

    missing_user_claims = {**claims, "sub": "999"}
    missing_user = jwt.encode(
        missing_user_claims, get_settings().jwt_secret, algorithm="HS256"
    )
    response = client.get("/api/v1/auth/me", headers=auth_headers(missing_user))
    assert_error_envelope(response, 401, "invalid_token")


def test_token_expires_after_eight_hours_using_injected_clock(
    client, clock: FakeClock
) -> None:
    register_student(client)
    token = login(client).json()["access_token"]
    headers = auth_headers(token)

    clock.advance(hours=7, minutes=59)
    assert client.get("/api/v1/auth/me", headers=headers).status_code == 200

    clock.advance(minutes=2)
    response = client.get("/api/v1/auth/me", headers=headers)

    error = assert_error_envelope(response, 401, "token_expired")
    assert error["message"] == "Authentication token has expired."
    assert response.headers["www-authenticate"] == "Bearer"


def test_login_validation_errors_use_envelope(client) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "not-an-email", "password": "x"},
    )

    error = assert_error_envelope(response, 422, "validation_error")
    assert any(detail["loc"] == ["body", "email"] for detail in error["details"])
