from datetime import datetime

import pytest

from tests.conftest import FakeClock

BASE_PAYLOAD = {
    "full_name": "Ayesha Khan",
    "registration_number": "FA23-BCS-001",
    "email": "ayesha.khan@example.com",
    "password": "correct-horse-battery",
}


def assert_error_envelope(response, status_code: int, code: str) -> dict:
    assert response.status_code == status_code
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["message"]
    return body["error"]


def test_student_registration_creates_student_and_hides_password_hash(
    client, clock: FakeClock
) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            **BASE_PAYLOAD,
            "full_name": "  Ayesha Khan  ",
            "registration_number": "  fa23-bcs-001 ",
            "email": "  Ayesha.Khan@Example.COM ",
        },
    )

    assert response.status_code == 201
    body = response.json()
    assert isinstance(body["id"], int)
    assert body["full_name"] == "Ayesha Khan"
    assert body["registration_number"] == "FA23-BCS-001"
    assert body["email"] == "ayesha.khan@example.com"
    assert body["role"] == "student"
    assert "password" not in body
    assert "password_hash" not in body
    created_at = datetime.fromisoformat(body["created_at"].replace("Z", "+00:00"))
    assert created_at == clock.current


def test_registration_rejects_duplicate_normalized_email(client) -> None:
    assert client.post("/api/v1/auth/register", json=BASE_PAYLOAD).status_code == 201

    response = client.post(
        "/api/v1/auth/register",
        json={
            **BASE_PAYLOAD,
            "registration_number": "FA23-BCS-002",
            "email": "  AYESHA.KHAN@EXAMPLE.COM ",
        },
    )

    error = assert_error_envelope(response, 409, "email_already_registered")
    assert error["message"] == "Email is already registered."


def test_registration_rejects_duplicate_normalized_registration_number(
    client,
) -> None:
    assert client.post("/api/v1/auth/register", json=BASE_PAYLOAD).status_code == 201

    response = client.post(
        "/api/v1/auth/register",
        json={
            **BASE_PAYLOAD,
            "registration_number": " fa23-bcs-001 ",
            "email": "other.student@example.com",
        },
    )

    error = assert_error_envelope(
        response, 409, "registration_number_already_registered"
    )
    assert error["message"] == "Registration number is already registered."


@pytest.mark.parametrize("attempted_role", ["ta", "instructor", "admin"])
def test_registration_rejects_self_assigned_staff_role(
    client, attempted_role: str
) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={**BASE_PAYLOAD, "role": attempted_role},
    )

    error = assert_error_envelope(response, 403, "role_not_allowed")
    assert error["message"] == "Public registration creates student accounts only."

    # The rejected attempt must not have created an account.
    retry = client.post("/api/v1/auth/register", json=BASE_PAYLOAD)
    assert retry.status_code == 201
    assert retry.json()["role"] == "student"


def test_registration_accepts_explicit_student_role(client) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={**BASE_PAYLOAD, "role": "student"},
    )

    assert response.status_code == 201
    assert response.json()["role"] == "student"


def test_registration_rejects_weak_password_and_invalid_email(client) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={**BASE_PAYLOAD, "password": "short"},
    )
    error = assert_error_envelope(response, 422, "validation_error")
    assert any(
        detail["loc"] == ["body", "password"] for detail in error["details"]
    )

    response = client.post(
        "/api/v1/auth/register",
        json={**BASE_PAYLOAD, "email": "not-an-email"},
    )
    error = assert_error_envelope(response, 422, "validation_error")
    assert any(detail["loc"] == ["body", "email"] for detail in error["details"])


def test_registration_openapi_advertises_only_four_input_fields(client) -> None:
    openapi = client.get("/openapi.json")
    assert openapi.status_code == 200, openapi.text
    spec = openapi.json()
    request_ref = spec["paths"]["/api/v1/auth/register"]["post"][
        "requestBody"
    ]["content"]["application/json"]["schema"]["$ref"]
    schema_name = request_ref.rsplit("/", 1)[-1]
    properties = spec["components"]["schemas"][schema_name]["properties"]
    assert set(properties) == {
        "full_name",
        "registration_number",
        "email",
        "password",
    }
