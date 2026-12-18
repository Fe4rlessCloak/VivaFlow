"""Idempotent local-demo seed for VivaFlow.

Creates the default demo instructor, three TAs, 25 student accounts, and one
published (``open``) Evaluation Session with rubric criteria, scheduled
Breaks, generated Slots, sample bookings, and a sample Submission Import.
Re-running the seed converges on existing natural keys (normalized account
emails/registration numbers and the instructor-owned demo session) without
duplicating rows.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import to_utc
from app.models.session import (
    BreakType,
    EvaluationSession,
    Lane,
    LaneBreak,
    RubricCriterion,
    SessionStatus,
    Slot,
    SlotStatus,
)
from app.models.submission_import import SubmissionImport
from app.models.user import Role, User
from app.services.accounts import (
    DEFAULT_SEED_ACCOUNTS,
    ProvisionResult,
    SeedAccount,
    provision_account,
)
from app.services.bookings import mark_slot_booked
from app.services.scheduling import BreakSpec, generate_lane_slots
from app.services.submission_imports import create_submission_import

DEMO_SESSION_TITLE = "CSC336 Demo Lab Viva"
DEMO_COURSE_CODE = "CSC336"
DEMO_TIMEZONE = "Asia/Karachi"
DEMO_SLOT_DURATION_MINS = 15

DEMO_INSTRUCTOR: SeedAccount = DEFAULT_SEED_ACCOUNTS[0]
DEMO_TAS: tuple[SeedAccount, ...] = (
    DEFAULT_SEED_ACCOUNTS[1],
    SeedAccount(
        role=Role.TA,
        full_name="Demo TA 2",
        registration_number="STAFF-TA-002",
        email="ta2@vivaflow.dev",
        password="ta123456",
    ),
    SeedAccount(
        role=Role.TA,
        full_name="Demo TA 3",
        registration_number="STAFF-TA-003",
        email="ta3@vivaflow.dev",
        password="ta123456",
    ),
)

DEMO_STUDENTS: tuple[SeedAccount, ...] = tuple(
    [DEFAULT_SEED_ACCOUNTS[2]]
    + [
        SeedAccount(
            role=Role.STUDENT,
            full_name=f"Demo Student {index:02d}",
            registration_number=f"FA23-BCS-1{index:02d}",
            email=f"student{index}@vivaflow.dev",
            password="student123",
        )
        for index in range(2, 26)
    ]
)

DEMO_BOOKED_STUDENT_COUNT = 20

DEMO_RUBRIC_CRITERIA: tuple[tuple[str, Decimal, Decimal, int], ...] = (
    ("Code Quality", Decimal("10.00"), Decimal("40.00"), 1),
    ("Viva Defense", Decimal("10.00"), Decimal("40.00"), 2),
    ("Documentation", Decimal("10.00"), Decimal("20.00"), 3),
)

DEMO_PENALTY_TIERS: list[dict[str, int]] = [
    {"min_late_minutes": 1, "penalty_percent": 10},
    {"min_late_minutes": 1440, "penalty_percent": 20},
]


@dataclass
class DemoSeedResult:
    accounts_created: int
    accounts_existing: int
    session_created: bool
    session_id: int
    slot_count: int
    booked_slot_count: int
    submission_import_id: int | None


def _demo_accounts() -> list[SeedAccount]:
    return [DEMO_INSTRUCTOR, *DEMO_TAS, *DEMO_STUDENTS]


def _seed_demo_accounts(
    session: Session, *, now: datetime
) -> list[ProvisionResult]:
    return [
        provision_account(
            session,
            role=account.role,
            full_name=account.full_name,
            registration_number=account.registration_number,
            email=account.email,
            password=account.password,
            now=now,
        )
        for account in _demo_accounts()
    ]


def _local_window(now: datetime) -> tuple[datetime, datetime, datetime, ZoneInfo]:
    """Return UTC start/end/deadline for tomorrow 09:00–12:00 local time.

    The demo Evaluation Session is scheduled for the next local day so an
    instructor can immediately start it and run the live queue flow.
    """
    tz = ZoneInfo(DEMO_TIMEZONE)
    local_today = to_utc(now).astimezone(tz).date()
    session_day = local_today + timedelta(days=1)
    start_local = datetime.combine(session_day, time(9, 0), tzinfo=tz)
    end_local = datetime.combine(session_day, time(12, 0), tzinfo=tz)
    deadline_local = datetime.combine(
        session_day - timedelta(days=2), time(9, 0), tzinfo=tz
    )
    start_time = start_local.astimezone(timezone.utc)
    end_time = end_local.astimezone(timezone.utc)
    deadline = deadline_local.astimezone(timezone.utc)
    return start_time, end_time, deadline, tz


def _build_demo_csv(
    *, deadline: datetime, tz: ZoneInfo
) -> str:
    """Build a small ``reg_no,submitted_at`` CSV covering every outcome.

    Rows 1–6 are on time, 7–9 are 30 minutes late (10% tier), 10–12 are 25
    hours late (20% tier). The remaining rows exercise ``not_booked``,
    ``unknown_reg_no`` and ``invalid`` outcomes.
    """
    deadline_local = deadline.astimezone(tz)

    def _local_naive(delta: timedelta) -> str:
        return (deadline_local + delta).replace(tzinfo=None).strftime(
            "%Y-%m-%dT%H:%M:%S"
        )

    on_time = _local_naive(timedelta(hours=-2))
    late_10 = _local_naive(timedelta(minutes=30))
    late_20 = _local_naive(timedelta(minutes=1500))

    lines = ["reg_no,submitted_at"]
    for student in DEMO_STUDENTS[:6]:
        lines.append(f"{student.registration_number},{on_time}")
    for student in DEMO_STUDENTS[6:9]:
        lines.append(f"{student.registration_number},{late_10}")
    for student in DEMO_STUDENTS[9:12]:
        lines.append(f"{student.registration_number},{late_20}")
    # Registered student who is not booked in this Evaluation Session.
    lines.append(f"{DEMO_STUDENTS[20].registration_number},{on_time}")
    # Unknown registration number.
    lines.append("FA23-BCS-999,2026-01-01T09:00:00")
    # Invalid timestamp for a booked student with no applied row.
    lines.append(f"{DEMO_STUDENTS[12].registration_number},not-a-timestamp")
    return "\n".join(lines) + "\n"


def _get_existing_session(
    db: Session, *, instructor_id: int
) -> EvaluationSession | None:
    return db.scalar(
        select(EvaluationSession)
        .where(
            EvaluationSession.instructor_id == instructor_id,
            EvaluationSession.title == DEMO_SESSION_TITLE,
            EvaluationSession.course_code == DEMO_COURSE_CODE,
        )
        .order_by(EvaluationSession.id)
        .limit(1)
    )


def _session_summary(
    db: Session, *, session_id: int
) -> tuple[int, int, int | None]:
    slot_count = (
        db.scalar(
            select(func.count(Slot.id)).where(Slot.session_id == session_id)
        )
        or 0
    )
    booked_count = (
        db.scalar(
            select(func.count(Slot.id)).where(
                Slot.session_id == session_id,
                Slot.status == SlotStatus.WAITING.value,
            )
        )
        or 0
    )
    import_id = db.scalar(
        select(SubmissionImport.id)
        .where(SubmissionImport.session_id == session_id)
        .order_by(SubmissionImport.id)
        .limit(1)
    )
    return slot_count, booked_count, import_id


def seed_demo(
    session: Session,
    *,
    now: datetime,
) -> DemoSeedResult:
    """Idempotently create the full local demo dataset in one transaction.

    The Evaluation Session is owned by the demo instructor and identified by
    ``(instructor_id, title, course_code)`` so a second run is a no-op for the
    Evaluation Session and its children while still converging demo accounts.
    """
    now = to_utc(now)
    results = _seed_demo_accounts(session, now=now)
    created = sum(1 for result in results if result.created)
    existing = len(results) - created
    accounts_by_email = {
        account.email: result.user
        for account, result in zip(_demo_accounts(), results)
    }

    instructor = accounts_by_email[DEMO_INSTRUCTOR.email]
    existing_session = _get_existing_session(
        session, instructor_id=instructor.id
    )
    if existing_session is not None:
        slot_count, booked_count, import_id = _session_summary(
            session, session_id=existing_session.id
        )
        return DemoSeedResult(
            accounts_created=created,
            accounts_existing=existing,
            session_created=False,
            session_id=existing_session.id,
            slot_count=slot_count,
            booked_slot_count=booked_count,
            submission_import_id=import_id,
        )

    start_time, end_time, deadline, tz = _local_window(now)
    evaluation_session = EvaluationSession(
        instructor_id=instructor.id,
        title=DEMO_SESSION_TITLE,
        course_code=DEMO_COURSE_CODE,
        start_time=start_time,
        end_time=end_time,
        slot_duration_mins=DEMO_SLOT_DURATION_MINS,
        grace_minutes=5,
        requeue_window=3,
        submission_deadline=deadline,
        penalty_tiers=DEMO_PENALTY_TIERS,
        status=SessionStatus.OPEN.value,
        timezone=DEMO_TIMEZONE,
        created_at=now,
        updated_at=now,
    )
    session.add(evaluation_session)
    session.flush()

    for title, max_score, weight_percent, display_order in DEMO_RUBRIC_CRITERIA:
        session.add(
            RubricCriterion(
                session_id=evaluation_session.id,
                title=title,
                max_score=max_score,
                weight_percent=weight_percent,
                display_order=display_order,
                created_at=now,
                updated_at=now,
            )
        )

    ta_users = [
        accounts_by_email[ta.email] for ta in DEMO_TAS
    ]
    lanes: list[Lane] = []
    for lane_order, ta_user in enumerate(ta_users, start=1):
        lane = Lane(
            session_id=evaluation_session.id,
            ta_id=ta_user.id,
            lane_order=lane_order,
            created_at=now,
            updated_at=now,
        )
        session.add(lane)
        lanes.append(lane)
    session.flush()

    # Four scheduled Breaks across the three Lanes, each within the two-per-
    # Lane limit and exercising both valid shapes (after-slot and clock window).
    lane_breaks = [
        LaneBreak(
            lane_id=lanes[0].id,
            break_type=BreakType.SCHEDULED.value,
            after_slot_number=4,
            duration_mins=10,
            created_at=now,
            updated_at=now,
        ),
        LaneBreak(
            lane_id=lanes[1].id,
            break_type=BreakType.SCHEDULED.value,
            starts_at=start_time + timedelta(minutes=90),
            ends_at=start_time + timedelta(minutes=100),
            created_at=now,
            updated_at=now,
        ),
        LaneBreak(
            lane_id=lanes[2].id,
            break_type=BreakType.SCHEDULED.value,
            after_slot_number=4,
            duration_mins=5,
            created_at=now,
            updated_at=now,
        ),
        LaneBreak(
            lane_id=lanes[2].id,
            break_type=BreakType.SCHEDULED.value,
            starts_at=start_time + timedelta(minutes=120),
            ends_at=start_time + timedelta(minutes=125),
            created_at=now,
            updated_at=now,
        ),
    ]
    session.add_all(lane_breaks)

    breaks_by_lane: dict[int, list[BreakSpec]] = {lane.id: [] for lane in lanes}
    for lane_break in lane_breaks:
        breaks_by_lane[lane_break.lane_id].append(
            BreakSpec(
                after_slot_number=lane_break.after_slot_number,
                duration_mins=lane_break.duration_mins,
                starts_at=lane_break.starts_at,
                ends_at=lane_break.ends_at,
            )
        )

    slots_by_lane_and_number: dict[tuple[int, int], Slot] = {}
    all_slots: list[Slot] = []
    for lane in lanes:
        lane_slots = generate_lane_slots(
            window_start=start_time,
            window_end=end_time,
            slot_duration_mins=DEMO_SLOT_DURATION_MINS,
            breaks=breaks_by_lane[lane.id],
        )
        for slot_number, scheduled_start in lane_slots:
            slot = Slot(
                session_id=evaluation_session.id,
                lane_id=lane.id,
                student_id=None,
                slot_number=slot_number,
                queue_position=slot_number,
                scheduled_start=scheduled_start,
                booked_floor_start=scheduled_start,
                estimated_start=scheduled_start,
                status=SlotStatus.OPEN.value,
                requeue_count=0,
                created_at=now,
                updated_at=now,
            )
            session.add(slot)
            slots_by_lane_and_number[(lane.id, slot_number)] = slot
            all_slots.append(slot)
    session.flush()

    # Deterministically spread the first 20 demo students across Lanes,
    # respecting one Slot per student per session.
    booked_count = 0
    for index, account in enumerate(DEMO_STUDENTS[:DEMO_BOOKED_STUDENT_COUNT]):
        student = accounts_by_email[account.email]
        lane = lanes[index % len(lanes)]
        slot_number = index // len(lanes) + 1
        slot = slots_by_lane_and_number[(lane.id, slot_number)]
        mark_slot_booked(slot, student.id, now)
        booked_count += 1
    session.flush()

    csv_text = _build_demo_csv(deadline=deadline, tz=tz)
    import_record = create_submission_import(
        session,
        session_id=evaluation_session.id,
        actor=instructor,
        csv_text=csv_text,
        original_filename="demo-submission-import.csv",
        now=now,
        commit=False,
    )
    session.commit()

    return DemoSeedResult(
        accounts_created=created,
        accounts_existing=existing,
        session_created=True,
        session_id=evaluation_session.id,
        slot_count=len(all_slots),
        booked_slot_count=booked_count,
        submission_import_id=import_record.id,
    )
