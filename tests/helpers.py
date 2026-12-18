from typing import Any


def assert_error_envelope(response, status_code: int, code: str) -> dict:
    assert response.status_code == status_code
    body = response.json()
    assert set(body) == {"error"}
    assert set(body["error"]) == {"code", "message", "details"}
    assert body["error"]["code"] == code
    assert isinstance(body["error"]["message"], str)
    assert body["error"]["message"]
    return body["error"]


def student_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "full_name": "Ayesha Khan",
        "registration_number": "FA23-BCS-001",
        "email": "ayesha.khan@example.com",
        "password": "correct-horse-battery",
    }
    payload.update(overrides)
    return payload


def register_student(client, **overrides: Any) -> dict[str, Any]:
    response = client.post(
        "/api/v1/auth/register", json=student_payload(**overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


def auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}
