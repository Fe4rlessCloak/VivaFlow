from datetime import datetime

from tests.conftest import FakeClock


def test_student_registration_creates_student_and_hides_password_hash(
    client, clock: FakeClock
) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={
            "full_name": "  Ayesha Khan  ",
            "registration_number": "  fa23-bcs-001 ",
            "email": "  Ayesha.Khan@Example.COM ",
            "password": "correct-horse-battery",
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
