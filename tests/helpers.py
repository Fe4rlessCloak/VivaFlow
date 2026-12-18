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


def provision_user(
    *,
    now,
    role,
    full_name: str,
    registration_number: str,
    email: str,
    password: str,
) -> int:
    from app.db.session import SessionLocal
    from app.services.accounts import provision_account

    with SessionLocal() as session:
        user = provision_account(
            session,
            role=role,
            full_name=full_name,
            registration_number=registration_number,
            email=email,
            password=password,
            now=now,
        ).user
        session.commit()
        return user.id


def login_token(client, email: str, password: str) -> str:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def session_payload(**overrides: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "title": "Lab 1 Viva",
        "course_code": "CSC336",
        "start_time": "2026-01-20T09:00:00Z",
        "end_time": "2026-01-20T12:00:00Z",
        "slot_duration_mins": 15,
    }
    payload.update(overrides)
    return payload
