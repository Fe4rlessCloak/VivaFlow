from app.models.user import Role
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    register_student,
)


def _headers_for(client, email: str, password: str) -> dict[str, str]:
    return auth_headers(login_token(client, email, password))


def _seed_directory(client, clock):
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-DIR",
        email="instructor.dir@vivaflow.dev",
        password="instructor-pass",
    )
    provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name="Bilal Tariq",
        registration_number="STAFF-TA-DIR",
        email="ta.dir@vivaflow.dev",
        password="ta-password-123",
    )
    students = [
        register_student(
            client,
            full_name="Ayesha Khan",
            registration_number="FA23-BCS-DIR-A",
            email="ayesha.dir@example.com",
        ),
        register_student(
            client,
            full_name="Bilal Ahmed",
            registration_number="FA23-BCS-DIR-B",
            email="bilal.dir@example.com",
        ),
        register_student(
            client,
            full_name="Chanda Ali",
            registration_number="FA23-BCS-DIR-C",
            email="chanda.dir@example.com",
        ),
    ]
    return {
        "students": students,
        "instructor_headers": _headers_for(
            client, "instructor.dir@vivaflow.dev", "instructor-pass"
        ),
        "ta_headers": _headers_for(
            client, "ta.dir@vivaflow.dev", "ta-password-123"
        ),
        "student_headers": _headers_for(
            client, "ayesha.dir@example.com", "correct-horse-battery"
        ),
    }


def test_instructor_lists_student_directory_with_search_and_pagination(
    client, clock
) -> None:
    env = _seed_directory(client, clock)
    url = "/api/v1/students"

    listed = client.get(url, headers=env["instructor_headers"])
    assert listed.status_code == 200, listed.text
    body = listed.json()
    assert [student["id"] for student in body] == [
        student["id"] for student in env["students"]
    ]
    assert all(student["role"] == "student" for student in body)
    assert set(body[0]) == {
        "id",
        "full_name",
        "registration_number",
        "email",
        "role",
        "created_at",
    }
    assert "STAFF-INS-DIR" not in listed.text
    assert "STAFF-TA-DIR" not in listed.text

    for search, expected_id in (
        ("  FA23-bcs-dir-b  ", env["students"][1]["id"]),
        ("chanda", env["students"][2]["id"]),
        ("AYESHA.DIR@EXAMPLE.COM", env["students"][0]["id"]),
    ):
        filtered = client.get(
            url,
            headers=env["instructor_headers"],
            params={"search": search},
        )
        assert filtered.status_code == 200, filtered.text
        assert [student["id"] for student in filtered.json()] == [expected_id]

    blank_search = client.get(
        url,
        headers=env["instructor_headers"],
        params={"search": "   "},
    )
    assert blank_search.status_code == 200
    assert len(blank_search.json()) == 3

    page = client.get(
        url,
        headers=env["instructor_headers"],
        params={"limit": 1, "offset": 1},
    )
    assert page.status_code == 200
    assert [student["id"] for student in page.json()] == [
        env["students"][1]["id"]
    ]

    no_match = client.get(
        url,
        headers=env["instructor_headers"],
        params={"search": "nobody-matches"},
    )
    assert no_match.status_code == 200
    assert no_match.json() == []

    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        invalid = client.get(
            url, headers=env["instructor_headers"], params=params
        )
        assert_error_envelope(invalid, 422, "validation_error")


def test_student_directory_is_instructor_only_and_requires_auth(
    client, clock
) -> None:
    env = _seed_directory(client, clock)
    url = "/api/v1/students"

    unauth = client.get(url)
    assert_error_envelope(unauth, 401, "not_authenticated")

    for headers in (env["ta_headers"], env["student_headers"]):
        forbidden = client.get(url, headers=headers)
        assert_error_envelope(forbidden, 403, "forbidden")
