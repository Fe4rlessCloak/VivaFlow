import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from contextlib import contextmanager

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.db.session import engine
from app.models.user import Role
from tests.helpers import (
    assert_error_envelope,
    auth_headers,
    login_token,
    provision_user,
    register_student,
    session_payload,
)


def _setup_instructor(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Sara Ahmed",
        registration_number="STAFF-INS-B5",
        email="sara.b5@vivaflow.dev",
        password="instructor-pass",
    )
    token = login_token(client, "sara.b5@vivaflow.dev", "instructor-pass")
    return auth_headers(token)


def _second_instructor_headers(client, clock) -> dict[str, str]:
    provision_user(
        now=clock.now(),
        role=Role.INSTRUCTOR,
        full_name="Dr Imran Malik",
        registration_number="STAFF-INS-B5-OTHER",
        email="imran.b5@vivaflow.dev",
        password="other-instructor-pass",
    )
    token = login_token(
        client, "imran.b5@vivaflow.dev", "other-instructor-pass"
    )
    return auth_headers(token)


def _provision_ta(clock, suffix: str) -> int:
    return provision_user(
        now=clock.now(),
        role=Role.TA,
        full_name=f"TA {suffix}",
        registration_number=f"STAFF-TA-B5-{suffix.upper()}",
        email=f"ta.{suffix}.b5@vivaflow.dev",
        password="ta-password-123",
    )


def _ta_headers(client, suffix: str) -> dict[str, str]:
    token = login_token(
        client, f"ta.{suffix}.b5@vivaflow.dev", "ta-password-123"
    )
    return auth_headers(token)


def _register_and_login_student(
    client, suffix: str
) -> tuple[dict, dict[str, str]]:
    email = f"student.{suffix}.b5@vivaflow.dev"
    user = register_student(
        client,
        full_name=f"Student {suffix}",
        registration_number=f"FA23-BCS-B5-{suffix.upper()}",
        email=email,
    )
    token = login_token(client, email, "correct-horse-battery")
    return user, auth_headers(token)


def _create_open_session(
    client,
    clock,
    instructor_headers,
    *,
    ta_suffixes: tuple[str, ...] = ("one",),
    **session_overrides,
) -> dict:
    payload = session_payload()
    payload["submission_deadline"] = "2026-01-19T23:59:00Z"
    payload.update(session_overrides)
    created = client.post(
        "/api/v1/sessions", headers=instructor_headers, json=payload
    )
    assert created.status_code == 201, created.text
    session_id = created.json()["id"]
    criterion = client.post(
        f"/api/v1/sessions/{session_id}/rubric-criteria",
        headers=instructor_headers,
        json={"title": "Viva", "max_score": 10, "weight_percent": 100},
    )
    assert criterion.status_code == 201, criterion.text
    lanes = []
    ta_ids = []
    for suffix in ta_suffixes:
        ta_id = _provision_ta(clock, suffix)
        lane = client.post(
            f"/api/v1/sessions/{session_id}/lanes",
            headers=instructor_headers,
            json={"ta_id": ta_id},
        )
        assert lane.status_code == 201, lane.text
        lanes.append(lane.json())
        ta_ids.append(ta_id)
    published = client.post(
        f"/api/v1/sessions/{session_id}/publish",
        headers=instructor_headers,
    )
    assert published.status_code == 200, published.text
    return {
        "id": session_id,
        "lanes": lanes,
        "ta_ids": ta_ids,
        "slots": published.json()["slots"],
    }


def _free_slot_ids(client, student_headers, session_id: int) -> list[int]:
    detail = client.get(
        f"/api/v1/sessions/{session_id}", headers=student_headers
    )
    assert detail.status_code == 200, detail.text
    return [slot["id"] for slot in detail.json()["slots"]]


def test_student_browses_open_sessions_with_free_slots_and_lane_ta_identity(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        ta_suffixes=("one", "two"),
    )
    _, student_headers = _register_and_login_student(client, "browse")

    listed = client.get("/api/v1/sessions", headers=student_headers)
    assert listed.status_code == 200, listed.text
    assert [item["id"] for item in listed.json()] == [session["id"]]
    body = listed.json()[0]
    assert body["status"] == "open"
    assert body["lanes"] == [
        {
            "id": session["lanes"][0]["id"],
            "lane_order": 1,
            "ta_id": session["ta_ids"][0],
            "ta_full_name": "TA one",
        },
        {
            "id": session["lanes"][1]["id"],
            "lane_order": 2,
            "ta_id": session["ta_ids"][1],
            "ta_full_name": "TA two",
        },
    ]
    assert len(body["slots"]) == len(session["slots"]) == 24
    assert {
        slot["lane_id"] for slot in body["slots"]
    } == {lane["id"] for lane in session["lanes"]}
    assert all(slot["status"] == "open" for slot in body["slots"])
    lane_one_starts = sorted(
        slot["scheduled_start"]
        for slot in body["slots"]
        if slot["lane_id"] == session["lanes"][0]["id"]
    )
    assert lane_one_starts[0] == "2026-01-20T09:00:00Z"
    assert lane_one_starts[-1] == "2026-01-20T11:45:00Z"

    detail = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json() == body


def test_student_books_one_free_slot_and_second_booking_in_session_is_rejected(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "book")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]

    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )

    assert booked.status_code == 200, booked.text
    body = booked.json()
    assert body["id"] == first_slot_id
    assert body["session_id"] == session["id"]
    assert body["student_id"] == student["id"]
    assert body["status"] == "waiting"
    assert body["requeue_count"] == 0
    assert body["check_in_time"] is None
    assert body["actual_start"] is None
    assert body["actual_end"] is None
    assert body["estimated_start"] == body["scheduled_start"]

    after_booking = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert after_booking.status_code == 200
    remaining_ids = [slot["id"] for slot in after_booking.json()["slots"]]
    assert first_slot_id not in remaining_ids
    assert second_slot_id in remaining_ids
    assert len(remaining_ids) == len(slot_ids) - 1
    assert all(
        slot["status"] == "open" for slot in after_booking.json()["slots"]
    )

    second = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/book",
        headers=student_headers,
    )
    assert_error_envelope(second, 409, "already_booked")

    repeat = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )
    assert_error_envelope(repeat, 409, "already_booked")

    final_browse = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert final_browse.status_code == 200
    final_ids = [slot["id"] for slot in final_browse.json()["slots"]]
    assert second_slot_id in final_ids
    assert len(final_ids) == len(slot_ids) - 1


def test_student_cancels_and_rebooks_before_session_is_active(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "cancel")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]

    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )
    assert booked.status_code == 200, booked.text
    scheduled_start = booked.json()["scheduled_start"]

    cancelled = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/booking",
        headers=student_headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["id"] == first_slot_id
    assert cancelled.json()["student_id"] is None
    assert cancelled.json()["status"] == "open"
    assert cancelled.json()["estimated_start"] == scheduled_start

    browse_after_cancel = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert browse_after_cancel.status_code == 200
    open_ids = [slot["id"] for slot in browse_after_cancel.json()["slots"]]
    assert first_slot_id in open_ids
    assert len(open_ids) == len(slot_ids)

    cancel_again = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/booking",
        headers=student_headers,
    )
    assert_error_envelope(cancel_again, 404, "slot_not_booked")

    rebooked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/book",
        headers=student_headers,
    )
    assert rebooked.status_code == 200, rebooked.text
    assert rebooked.json()["student_id"] == student["id"]
    assert rebooked.json()["status"] == "waiting"

    cancel_second = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/booking",
        headers=student_headers,
    )
    assert cancel_second.status_code == 200, cancel_second.text
    rebook_first = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )
    assert rebook_first.status_code == 200, rebook_first.text
    assert rebook_first.json()["student_id"] == student["id"]
    assert rebook_first.json()["status"] == "waiting"


def test_booking_and_cancel_are_rejected_once_session_is_active_or_completed(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "gate")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]

    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )
    assert booked.status_code == 200, booked.text

    started = client.post(
        f"/api/v1/sessions/{session['id']}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200, started.text

    cancel_active = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/booking",
        headers=student_headers,
    )
    assert_error_envelope(cancel_active, 409, "session_not_open")
    book_active = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/book",
        headers=student_headers,
    )
    assert_error_envelope(book_active, 409, "session_not_open")

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "waiting"
    assert slots_by_id[first_slot_id]["student_id"] == student["id"]
    assert slots_by_id[second_slot_id]["status"] == "open"
    assert slots_by_id[second_slot_id]["student_id"] is None

    completed_session = _create_open_session(
        client,
        clock,
        instructor_headers,
        start_time="2026-01-21T09:00:00Z",
        end_time="2026-01-21T10:00:00Z",
        slot_duration_mins=30,
    )
    completed_slot_id = _free_slot_ids(
        client, student_headers, completed_session["id"]
    )[0]
    assert client.post(
        f"/api/v1/sessions/{completed_session['id']}/start",
        headers=instructor_headers,
    ).status_code == 200
    assert client.post(
        f"/api/v1/sessions/{completed_session['id']}/complete",
        headers=instructor_headers,
    ).status_code == 200

    book_completed = client.post(
        f"/api/v1/sessions/{completed_session['id']}/slots/{completed_slot_id}/book",
        headers=student_headers,
    )
    assert_error_envelope(book_completed, 409, "session_not_open")
    cancel_completed = client.delete(
        f"/api/v1/sessions/{completed_session['id']}/slots/{completed_slot_id}/booking",
        headers=student_headers,
    )
    assert_error_envelope(cancel_completed, 409, "session_not_open")


def test_student_booking_boundaries_block_staff_and_other_students(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    ta_headers = _ta_headers(client, "one")
    student_a, student_a_headers = _register_and_login_student(client, "a")
    _, student_b_headers = _register_and_login_student(client, "b")
    slot_ids = _free_slot_ids(client, student_a_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]
    book_url = (
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book"
    )
    cancel_url = (
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/booking"
    )

    unauth_book = client.post(book_url)
    assert_error_envelope(unauth_book, 401, "not_authenticated")
    ta_book = client.post(book_url, headers=ta_headers)
    assert_error_envelope(ta_book, 403, "forbidden")
    instructor_book = client.post(book_url, headers=instructor_headers)
    assert_error_envelope(instructor_book, 403, "forbidden")

    booked = client.post(book_url, headers=student_a_headers)
    assert booked.status_code == 200, booked.text

    unauth_cancel = client.delete(cancel_url)
    assert_error_envelope(unauth_cancel, 401, "not_authenticated")
    ta_cancel = client.delete(cancel_url, headers=ta_headers)
    assert_error_envelope(ta_cancel, 403, "forbidden")
    instructor_cancel = client.delete(cancel_url, headers=instructor_headers)
    assert_error_envelope(instructor_cancel, 403, "forbidden")

    other_student_cancel = client.delete(
        cancel_url, headers=student_b_headers
    )
    assert_error_envelope(other_student_cancel, 404, "slot_not_booked")
    other_student_book_taken = client.post(
        book_url, headers=student_b_headers
    )
    assert_error_envelope(
        other_student_book_taken, 409, "slot_not_available"
    )
    cancel_free_slot = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/booking",
        headers=student_a_headers,
    )
    assert_error_envelope(cancel_free_slot, 404, "slot_not_booked")

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "waiting"
    assert slots_by_id[first_slot_id]["student_id"] == student_a["id"]

    missing_session = client.post(
        f"/api/v1/sessions/999999/slots/{first_slot_id}/book",
        headers=student_a_headers,
    )
    assert_error_envelope(missing_session, 404, "session_not_found")
    missing_slot = client.post(
        f"/api/v1/sessions/{session['id']}/slots/999999/book",
        headers=student_a_headers,
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")


def test_concurrent_attempts_for_last_free_slot_have_exactly_one_winner(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T09:15:00Z",
        slot_duration_mins=15,
    )
    slot_ids = _free_slot_ids(
        client, instructor_headers, session["id"]
    )
    assert len(slot_ids) == 1
    slot_id = slot_ids[0]

    contenders = []
    for index in range(6):
        user, headers = _register_and_login_student(client, f"race{index}")
        contenders.append((user, headers))

    barrier = threading.Barrier(len(contenders))
    url = f"/api/v1/sessions/{session['id']}/slots/{slot_id}/book"

    def attempt(headers: dict[str, str]):
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.post(url, headers=headers)

    with ThreadPoolExecutor(max_workers=len(contenders)) as pool:
        responses = list(
            pool.map(attempt, [headers for _, headers in contenders])
        )

    winners = [
        (index, response)
        for index, response in enumerate(responses)
        if response.status_code == 200
    ]
    losers = [
        (index, response)
        for index, response in enumerate(responses)
        if response.status_code != 200
    ]
    assert len(winners) == 1, [
        (response.status_code, response.text) for response in responses
    ]
    assert len(losers) == len(contenders) - 1
    for _, response in losers:
        assert_error_envelope(response, 409, "slot_not_available")

    winner_index, winner_response = winners[0]
    winner_user, winner_headers = contenders[winner_index]
    assert winner_response.json()["student_id"] == winner_user["id"]
    assert winner_response.json()["status"] == "waiting"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200
    slots = owner_view.json()["slots"]
    assert len(slots) == 1
    assert slots[0]["id"] == slot_id
    assert slots[0]["status"] == "waiting"
    assert slots[0]["student_id"] == winner_user["id"]

    winner_browse = client.get(
        f"/api/v1/sessions/{session['id']}", headers=winner_headers
    )
    assert winner_browse.status_code == 200
    assert winner_browse.json()["slots"] == []


def test_concurrent_same_student_bookings_of_two_slots_are_rejected_by_unique_rule(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "doublerace")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]

    barrier = threading.Barrier(2)
    urls = [
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/book",
    ]

    def attempt(url: str):
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.post(url, headers=student_headers)

    with ThreadPoolExecutor(max_workers=2) as pool:
        responses = list(pool.map(attempt, urls))

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409]
    success = next(response for response in responses if response.status_code == 200)
    conflict = next(response for response in responses if response.status_code == 409)
    assert_error_envelope(conflict, 409, "already_booked")
    assert success.json()["student_id"] == student["id"]
    assert success.json()["status"] == "waiting"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200
    booked_slots = [
        slot
        for slot in owner_view.json()["slots"]
        if slot["student_id"] == student["id"]
    ]
    assert len(booked_slots) == 1
    assert booked_slots[0]["id"] == success.json()["id"]
    assert booked_slots[0]["status"] == "waiting"
    remaining_open = [
        slot
        for slot in owner_view.json()["slots"]
        if slot["id"] in {first_slot_id, second_slot_id}
        and slot["status"] == "open"
    ]
    assert len(remaining_open) == 1


def test_owner_instructor_assigns_and_atomically_reassigns_student_to_free_slot(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "assign")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]
    assignment_url = (
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/assignment"
    )

    assigned = client.put(
        assignment_url,
        headers=instructor_headers,
        json={"student_id": student["id"]},
    )
    assert assigned.status_code == 200, assigned.text
    assert assigned.json()["id"] == first_slot_id
    assert assigned.json()["student_id"] == student["id"]
    assert assigned.json()["status"] == "waiting"
    assert assigned.json()["requeue_count"] == 0
    assert (
        assigned.json()["estimated_start"]
        == assigned.json()["scheduled_start"]
    )

    browse = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert browse.status_code == 200
    browse_ids = [slot["id"] for slot in browse.json()["slots"]]
    assert first_slot_id not in browse_ids
    assert second_slot_id in browse_ids

    reassigned = client.put(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/assignment",
        headers=instructor_headers,
        json={"student_id": student["id"]},
    )
    assert reassigned.status_code == 200, reassigned.text
    assert reassigned.json()["id"] == second_slot_id
    assert reassigned.json()["student_id"] == student["id"]
    assert reassigned.json()["status"] == "waiting"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "open"
    assert slots_by_id[first_slot_id]["student_id"] is None
    assert slots_by_id[second_slot_id]["status"] == "waiting"
    assert slots_by_id[second_slot_id]["student_id"] == student["id"]

    browse_after_move = client.get(
        f"/api/v1/sessions/{session['id']}", headers=student_headers
    )
    assert browse_after_move.status_code == 200
    moved_ids = [slot["id"] for slot in browse_after_move.json()["slots"]]
    assert first_slot_id in moved_ids
    assert second_slot_id not in moved_ids


def test_manual_assignment_respects_free_slot_and_student_rules(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student_a, _ = _register_and_login_student(client, "assigna")
    student_b, _ = _register_and_login_student(client, "assignb")
    ta_id = session["ta_ids"][0]
    all_slots = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    ).json()["slots"]
    slot_ids = [slot["id"] for slot in all_slots]
    first_slot_id, second_slot_id = slot_ids[0], slot_ids[1]
    assign_first_url = (
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/assignment"
    )

    assigned = client.put(
        assign_first_url,
        headers=instructor_headers,
        json={"student_id": student_a["id"]},
    )
    assert assigned.status_code == 200, assigned.text

    occupied = client.put(
        assign_first_url,
        headers=instructor_headers,
        json={"student_id": student_b["id"]},
    )
    assert_error_envelope(occupied, 409, "slot_not_available")

    missing_student = client.put(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/assignment",
        headers=instructor_headers,
        json={"student_id": 999999},
    )
    assert_error_envelope(missing_student, 404, "student_not_found")

    non_student = client.put(
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/assignment",
        headers=instructor_headers,
        json={"student_id": ta_id},
    )
    assert_error_envelope(non_student, 422, "invalid_student")

    missing_slot = client.put(
        f"/api/v1/sessions/{session['id']}/slots/999999/assignment",
        headers=instructor_headers,
        json={"student_id": student_b["id"]},
    )
    assert_error_envelope(missing_slot, 404, "slot_not_found")

    missing_session = client.put(
        f"/api/v1/sessions/999999/slots/{second_slot_id}/assignment",
        headers=instructor_headers,
        json={"student_id": student_b["id"]},
    )
    assert_error_envelope(missing_session, 404, "session_not_found")

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "waiting"
    assert slots_by_id[first_slot_id]["student_id"] == student_a["id"]
    assert slots_by_id[second_slot_id]["status"] == "open"
    assert slots_by_id[second_slot_id]["student_id"] is None

    assign_second_url = (
        f"/api/v1/sessions/{session['id']}/slots/{second_slot_id}/assignment"
    )
    assigned_b = client.put(
        assign_second_url,
        headers=instructor_headers,
        json={"student_id": student_b["id"]},
    )
    assert assigned_b.status_code == 200, assigned_b.text
    blocked_reassign = client.put(
        assign_second_url,
        headers=instructor_headers,
        json={"student_id": student_a["id"]},
    )
    assert_error_envelope(blocked_reassign, 409, "slot_not_available")
    unchanged = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    unchanged_by_id = {
        slot["id"]: slot for slot in unchanged.json()["slots"]
    }
    assert unchanged_by_id[first_slot_id]["student_id"] == student_a["id"]
    assert unchanged_by_id[first_slot_id]["status"] == "waiting"
    assert unchanged_by_id[second_slot_id]["student_id"] == student_b["id"]
    assert unchanged_by_id[second_slot_id]["status"] == "waiting"


def test_concurrent_manual_assignment_and_student_booking_have_exactly_one_winner(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(
        client,
        clock,
        instructor_headers,
        start_time="2026-01-20T09:00:00Z",
        end_time="2026-01-20T09:15:00Z",
        slot_duration_mins=15,
    )
    all_slots = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    ).json()["slots"]
    assert len(all_slots) == 1
    slot_id = all_slots[0]["id"]
    assigned_student, _ = _register_and_login_student(client, "assignracea")
    booking_student, booking_headers = _register_and_login_student(
        client, "assignraceb"
    )

    barrier = threading.Barrier(2)

    def instructor_assign():
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.put(
                f"/api/v1/sessions/{session['id']}/slots/{slot_id}/assignment",
                headers=instructor_headers,
                json={"student_id": assigned_student["id"]},
            )

    def student_book():
        with TestClient(app) as parallel_client:
            barrier.wait(timeout=10)
            return parallel_client.post(
                f"/api/v1/sessions/{session['id']}/slots/{slot_id}/book",
                headers=booking_headers,
            )

    with ThreadPoolExecutor(max_workers=2) as pool:
        assign_future = pool.submit(instructor_assign)
        book_future = pool.submit(student_book)
        responses = [assign_future.result(), book_future.result()]

    statuses = sorted(response.status_code for response in responses)
    assert statuses == [200, 409]
    conflict = next(
        response for response in responses if response.status_code == 409
    )
    assert_error_envelope(conflict, 409, "slot_not_available")

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    slots = owner_view.json()["slots"]
    assert len(slots) == 1
    assert slots[0]["status"] == "waiting"
    assert slots[0]["student_id"] in {
        assigned_student["id"],
        booking_student["id"],
    }


def test_manual_assignment_is_owner_only_and_open_only(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    other_instructor = _second_instructor_headers(client, clock)
    ta_headers = _ta_headers(client, "one")
    student, student_headers = _register_and_login_student(client, "assignperm")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id = slot_ids[0]
    assignment_url = (
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/assignment"
    )
    payload = {"student_id": student["id"]}

    unauth = client.put(assignment_url, json=payload)
    assert_error_envelope(unauth, 401, "not_authenticated")
    ta_attempt = client.put(
        assignment_url, headers=ta_headers, json=payload
    )
    assert_error_envelope(ta_attempt, 403, "forbidden")
    student_attempt = client.put(
        assignment_url, headers=student_headers, json=payload
    )
    assert_error_envelope(student_attempt, 403, "forbidden")
    other_instructor = client.put(
        assignment_url, headers=other_instructor, json=payload
    )
    assert_error_envelope(other_instructor, 404, "session_not_found")

    assert client.post(
        f"/api/v1/sessions/{session['id']}/start",
        headers=instructor_headers,
    ).status_code == 200
    active_attempt = client.put(
        assignment_url, headers=instructor_headers, json=payload
    )
    assert_error_envelope(active_attempt, 409, "session_not_open")

    assert client.post(
        f"/api/v1/sessions/{session['id']}/complete",
        headers=instructor_headers,
    ).status_code == 200
    completed_attempt = client.put(
        assignment_url, headers=instructor_headers, json=payload
    )
    assert_error_envelope(completed_attempt, 409, "session_not_open")

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "open"
    assert slots_by_id[first_slot_id]["student_id"] is None


def test_student_reads_own_booked_slot_while_open_and_can_cancel(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student_a, student_a_headers = _register_and_login_student(client, "own")
    student_b, student_b_headers = _register_and_login_student(client, "peer")
    slot_ids = _free_slot_ids(client, student_a_headers, session["id"])
    self_slot_id, assigned_slot_id = slot_ids[0], slot_ids[1]
    own_slot_url = f"/api/v1/sessions/{session['id']}/me/slot"

    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{self_slot_id}/book",
        headers=student_a_headers,
    )
    assert booked.status_code == 200, booked.text

    own = client.get(own_slot_url, headers=student_a_headers)
    assert own.status_code == 200, own.text
    body = own.json()
    assert body["id"] == self_slot_id
    assert body["session_id"] == session["id"]
    assert body["student_id"] == student_a["id"]
    assert body["status"] == "waiting"
    assert body["lane_id"] in {lane["id"] for lane in session["lanes"]}

    other = client.get(own_slot_url, headers=student_b_headers)
    assert_error_envelope(other, 404, "slot_not_booked")
    assert str(student_a["id"]) not in other.text.replace(
        str(student_b["id"]), ""
    )

    cancelled = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{self_slot_id}/booking",
        headers=student_a_headers,
    )
    assert cancelled.status_code == 200, cancelled.text

    assigned = client.put(
        f"/api/v1/sessions/{session['id']}/slots/{assigned_slot_id}/assignment",
        headers=instructor_headers,
        json={"student_id": student_a["id"]},
    )
    assert assigned.status_code == 200, assigned.text
    own_assigned = client.get(own_slot_url, headers=student_a_headers)
    assert own_assigned.status_code == 200, own_assigned.text
    assert own_assigned.json()["id"] == assigned_slot_id
    assert own_assigned.json()["student_id"] == student_a["id"]

    auto = client.post(
        f"/api/v1/sessions/{session['id']}/auto-assign",
        headers=instructor_headers,
        json={"entries": [student_b["registration_number"]]},
    )
    assert auto.status_code == 200, auto.text
    auto_entry = auto.json()["entries"][0]
    assert auto_entry["outcome"] == "assigned"
    auto_slot_id = auto_entry["slot_id"]
    own_auto = client.get(own_slot_url, headers=student_b_headers)
    assert own_auto.status_code == 200, own_auto.text
    assert own_auto.json()["id"] == auto_slot_id
    assert own_auto.json()["student_id"] == student_b["id"]
    cancel_auto = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{auto_slot_id}/booking",
        headers=student_b_headers,
    )
    assert cancel_auto.status_code == 200, cancel_auto.text


def test_student_own_slot_endpoint_is_read_only_across_lifecycle_and_scoped(
    client, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    student, student_headers = _register_and_login_student(client, "ownlife")
    _, peer_headers = _register_and_login_student(client, "ownpeer")

    draft = client.post(
        "/api/v1/sessions",
        headers=instructor_headers,
        json=session_payload(),
    )
    assert draft.status_code == 201, draft.text
    draft_url = f"/api/v1/sessions/{draft.json()['id']}/me/slot"
    draft_read = client.get(draft_url, headers=student_headers)
    assert_error_envelope(draft_read, 404, "session_not_found")

    session = _create_open_session(client, clock, instructor_headers)
    ta_headers = _ta_headers(client, "one")
    own_slot_url = f"/api/v1/sessions/{session['id']}/me/slot"
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    slot_id = slot_ids[0]
    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{slot_id}/book",
        headers=student_headers,
    )
    assert booked.status_code == 200, booked.text

    unauth = client.get(own_slot_url)
    assert_error_envelope(unauth, 401, "not_authenticated")
    for headers in (instructor_headers, ta_headers):
        forbidden = client.get(own_slot_url, headers=headers)
        assert_error_envelope(forbidden, 403, "forbidden")
    peer_read = client.get(own_slot_url, headers=peer_headers)
    assert_error_envelope(peer_read, 404, "slot_not_booked")
    missing_session = client.get(
        "/api/v1/sessions/999999/me/slot", headers=student_headers
    )
    assert_error_envelope(missing_session, 404, "session_not_found")

    started = client.post(
        f"/api/v1/sessions/{session['id']}/start",
        headers=instructor_headers,
    )
    assert started.status_code == 200, started.text
    active_read = client.get(own_slot_url, headers=student_headers)
    assert active_read.status_code == 200, active_read.text
    assert active_read.json()["id"] == slot_id
    assert active_read.json()["status"] == "waiting"

    no_show = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{slot_id}/no-show",
        headers=instructor_headers,
        json={"reason": "Absent"},
    )
    assert no_show.status_code == 200, no_show.text
    completed = client.post(
        f"/api/v1/sessions/{session['id']}/complete",
        headers=instructor_headers,
    )
    assert completed.status_code == 200, completed.text
    completed_read = client.get(own_slot_url, headers=student_headers)
    assert completed_read.status_code == 200, completed_read.text
    assert completed_read.json()["id"] == slot_id
    assert completed_read.json()["status"] == "no_show"
    assert completed_read.json()["student_id"] == student["id"]


@contextmanager
def _lock_slot_row(slot_id: int):
    connection = engine.connect()
    transaction = connection.begin()
    try:
        connection.execute(
            text("SELECT id FROM slots WHERE id = :slot_id FOR UPDATE"),
            {"slot_id": slot_id},
        )
        yield
    finally:
        transaction.rollback()
        connection.close()


def _wait_for_slot_lock_waiter(timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    with engine.connect() as connection:
        while time.monotonic() < deadline:
            waiting = connection.scalar(
                text(
                    "SELECT count(*) FROM pg_locks l "
                    "JOIN pg_stat_activity a ON a.pid = l.pid "
                    "WHERE NOT l.granted "
                    "AND l.locktype = 'transactionid' "
                    "AND a.datname = current_database()"
                )
            )
            if waiting:
                return
            time.sleep(0.01)
    raise AssertionError(
        "Timed out waiting for request to block on the slots row lock."
    )


def _parallel_request(app, method: str, url: str, **kwargs):
    with TestClient(app) as parallel_client:
        return parallel_client.request(method, url, **kwargs)


def _assert_still_blocked(future, message: str) -> None:
    try:
        future.result(timeout=0.5)
    except FutureTimeoutError:
        return
    raise AssertionError(message)


def test_activation_waits_for_inflight_booking_before_committing(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "actbook")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    target_slot_id = slot_ids[0]
    book_url = (
        f"/api/v1/sessions/{session['id']}/slots/{target_slot_id}/book"
    )
    start_url = f"/api/v1/sessions/{session['id']}/start"

    pool = ThreadPoolExecutor(max_workers=2)
    try:
        with _lock_slot_row(target_slot_id):
            booking_future = pool.submit(
                _parallel_request,
                app,
                "POST",
                book_url,
                headers=student_headers,
            )
            _wait_for_slot_lock_waiter()
            start_future = pool.submit(
                _parallel_request,
                app,
                "POST",
                start_url,
                headers=instructor_headers,
            )
            _assert_still_blocked(
                start_future,
                "Activation committed while a Slot booking was still in flight.",
            )
        booking_response = booking_future.result(timeout=10)
        start_response = start_future.result(timeout=10)
    finally:
        pool.shutdown(wait=True)

    assert booking_response.status_code == 200, booking_response.text
    assert start_response.status_code == 200, start_response.text
    assert booking_response.json()["status"] == "waiting"
    assert start_response.json()["status"] == "active"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[target_slot_id]["status"] == "waiting"
    assert slots_by_id[target_slot_id]["student_id"] == student["id"]

    late_book = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{slot_ids[1]}/book",
        headers=student_headers,
    )
    assert_error_envelope(late_book, 409, "session_not_open")
    late_cancel = client.delete(
        f"/api/v1/sessions/{session['id']}/slots/{target_slot_id}/booking",
        headers=student_headers,
    )
    assert_error_envelope(late_cancel, 409, "session_not_open")


def test_activation_waits_for_inflight_cancel_before_committing(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "actcancel")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    target_slot_id = slot_ids[0]
    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{target_slot_id}/book",
        headers=student_headers,
    )
    assert booked.status_code == 200, booked.text
    cancel_url = (
        f"/api/v1/sessions/{session['id']}/slots/{target_slot_id}/booking"
    )
    start_url = f"/api/v1/sessions/{session['id']}/start"

    pool = ThreadPoolExecutor(max_workers=2)
    try:
        with _lock_slot_row(target_slot_id):
            cancel_future = pool.submit(
                _parallel_request,
                app,
                "DELETE",
                cancel_url,
                headers=student_headers,
            )
            _wait_for_slot_lock_waiter()
            start_future = pool.submit(
                _parallel_request,
                app,
                "POST",
                start_url,
                headers=instructor_headers,
            )
            _assert_still_blocked(
                start_future,
                "Activation committed while a Slot cancel was still in flight.",
            )
        cancel_response = cancel_future.result(timeout=10)
        start_response = start_future.result(timeout=10)
    finally:
        pool.shutdown(wait=True)

    assert cancel_response.status_code == 200, cancel_response.text
    assert cancel_response.json()["status"] == "open"
    assert start_response.status_code == 200, start_response.text
    assert start_response.json()["status"] == "active"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[target_slot_id]["status"] == "open"
    assert slots_by_id[target_slot_id]["student_id"] is None

    late_cancel = client.delete(cancel_url, headers=student_headers)
    assert_error_envelope(late_cancel, 409, "session_not_open")


def test_activation_waits_for_inflight_reassignment_before_committing(
    client, app, clock
) -> None:
    instructor_headers = _setup_instructor(client, clock)
    session = _create_open_session(client, clock, instructor_headers)
    student, student_headers = _register_and_login_student(client, "actassign")
    slot_ids = _free_slot_ids(client, student_headers, session["id"])
    first_slot_id, target_slot_id = slot_ids[0], slot_ids[1]
    booked = client.post(
        f"/api/v1/sessions/{session['id']}/slots/{first_slot_id}/book",
        headers=student_headers,
    )
    assert booked.status_code == 200, booked.text
    assign_url = (
        f"/api/v1/sessions/{session['id']}/slots/{target_slot_id}/assignment"
    )
    start_url = f"/api/v1/sessions/{session['id']}/start"

    pool = ThreadPoolExecutor(max_workers=2)
    try:
        with _lock_slot_row(target_slot_id):
            assign_future = pool.submit(
                _parallel_request,
                app,
                "PUT",
                assign_url,
                headers=instructor_headers,
                json={"student_id": student["id"]},
            )
            _wait_for_slot_lock_waiter()
            start_future = pool.submit(
                _parallel_request,
                app,
                "POST",
                start_url,
                headers=instructor_headers,
            )
            _assert_still_blocked(
                start_future,
                "Activation committed while a manual assignment was still in flight.",
            )
        assign_response = assign_future.result(timeout=10)
        start_response = start_future.result(timeout=10)
    finally:
        pool.shutdown(wait=True)

    assert assign_response.status_code == 200, assign_response.text
    assert assign_response.json()["id"] == target_slot_id
    assert assign_response.json()["student_id"] == student["id"]
    assert start_response.status_code == 200, start_response.text
    assert start_response.json()["status"] == "active"

    owner_view = client.get(
        f"/api/v1/sessions/{session['id']}", headers=instructor_headers
    )
    assert owner_view.status_code == 200, owner_view.text
    slots_by_id = {slot["id"]: slot for slot in owner_view.json()["slots"]}
    assert slots_by_id[first_slot_id]["status"] == "open"
    assert slots_by_id[first_slot_id]["student_id"] is None
    assert slots_by_id[target_slot_id]["status"] == "waiting"
    assert slots_by_id[target_slot_id]["student_id"] == student["id"]

    late_assign = client.put(
        f"/api/v1/sessions/{session['id']}/slots/{slot_ids[2]}/assignment",
        headers=instructor_headers,
        json={"student_id": student["id"]},
    )
    assert_error_envelope(late_assign, 409, "session_not_open")
