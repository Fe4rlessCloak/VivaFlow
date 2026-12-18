from fastapi import Depends
from fastapi.testclient import TestClient

from app.api.deps import require_roles
from app.core.clock import get_now
from app.db.session import SessionLocal
from app.main import create_app
from app.models.user import Role, User
from app.services.accounts import provision_account
from tests.conftest import FakeClock
from tests.helpers import assert_error_envelope, auth_headers, register_student


def _login(client, email: str, password: str) -> str:
    response = client.post(
        "/api/v1/auth/login", json={"email": email, "password": password}
    )
    assert response.status_code == 200, response.text
    return response.json()["access_token"]


def test_role_dependencies_allow_matching_roles_and_forbid_others(
    client, clock: FakeClock
) -> None:
    with SessionLocal() as session:
        instructor = provision_account(
            session,
            role=Role.INSTRUCTOR,
            full_name="Dr Sara Ahmed",
            registration_number="STAFF-INS-RBAC",
            email="sara.rbac@vivaflow.dev",
            password="instructor-pass",
            now=clock.current,
        ).user
        ta = provision_account(
            session,
            role=Role.TA,
            full_name="Bilal Tariq",
            registration_number="STAFF-TA-RBAC",
            email="bilal.rbac@vivaflow.dev",
            password="ta-password-123",
            now=clock.current,
        ).user
        session.commit()

    register_student(
        client,
        email="student.rbac@vivaflow.dev",
        registration_number="FA23-BCS-RBAC",
    )

    tokens = {
        "instructor": _login(client, "sara.rbac@vivaflow.dev", "instructor-pass"),
        "ta": _login(client, "bilal.rbac@vivaflow.dev", "ta-password-123"),
        "student": _login(client, "student.rbac@vivaflow.dev", "correct-horse-battery"),
    }

    probe_app = create_app()
    probe_app.dependency_overrides[get_now] = clock.now

    @probe_app.get("/api/v1/_probe/instructor-only")
    def instructor_probe(
        user: User = Depends(require_roles(Role.INSTRUCTOR)),
    ) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    @probe_app.get("/api/v1/_probe/staff-only")
    def staff_probe(
        user: User = Depends(require_roles(Role.INSTRUCTOR, Role.TA)),
    ) -> dict[str, object]:
        return {"user_id": user.id, "role": user.role}

    with TestClient(probe_app) as probe_client:
        allowed = probe_client.get(
            "/api/v1/_probe/instructor-only",
            headers=auth_headers(tokens["instructor"]),
        )
        assert allowed.status_code == 200
        assert allowed.json() == {"user_id": instructor.id, "role": "instructor"}

        for role in ("ta", "student"):
            forbidden = probe_client.get(
                "/api/v1/_probe/instructor-only",
                headers=auth_headers(tokens[role]),
            )
            error = assert_error_envelope(forbidden, 403, "forbidden")
            assert error["message"] == (
                "You do not have permission to perform this action."
            )

        for role, user_id in (("instructor", instructor.id), ("ta", ta.id)):
            staff_allowed = probe_client.get(
                "/api/v1/_probe/staff-only",
                headers=auth_headers(tokens[role]),
            )
            assert staff_allowed.status_code == 200
            assert staff_allowed.json() == {"user_id": user_id, "role": role}

        student_forbidden = probe_client.get(
            "/api/v1/_probe/staff-only",
            headers=auth_headers(tokens["student"]),
        )
        assert_error_envelope(student_forbidden, 403, "forbidden")

        no_token = probe_client.get("/api/v1/_probe/staff-only")
        assert_error_envelope(no_token, 401, "not_authenticated")
