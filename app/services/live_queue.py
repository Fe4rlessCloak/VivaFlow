"""Public facade for the live queue service modules.

The queue domain is split by concern: transitions, projection/live views,
Live Breaks, lazy No-show sweeps/Re-queue, manual overrides, and Queue Events.
This module keeps stable imports for API routes and callers.
"""

from app.models.session import (
    TERMINAL_SLOT_STATUS_VALUES,
    UNRESOLVED_SLOT_STATUS_VALUES,
)
from app.services.access import (
    slot_not_booked,
    lane_not_found,
    resolve_staff_lane,
    resolve_staff_slot_context,
    session_not_active,
    session_not_found,
    slot_not_found,
)
from app.services.live_breaks import (
    cancel_live_break,
    end_live_break,
    expire_finished_live_breaks,
    get_active_live_break_end,
    lane_break_status,
    lane_break_view_state,
    lane_on_break,
    live_break_already_exists,
    live_break_closed,
    live_break_not_found,
    lock_lane,
    post_live_break,
    refresh_lane_breaks,
)
from app.services.no_show_sweep import (
    RequeuePlan,
    sweep_lane_no_shows,
)
from app.services.queue_errors import (
    slot_not_checked_in,
    slot_not_in_progress,
    slot_not_markable_no_show,
    slot_not_next,
    slot_not_waiting,
    slot_in_progress,
)
from app.services.queue_events import list_queue_events, record_queue_event
from app.services.queue_overrides import (
    manual_mark_no_show,
    manual_requeue_slot,
    manual_reinstate_slot,
)
from app.services.queue_projection import (
    LaneQueueSnapshot,
    StudentLiveSnapshot,
    get_lane_queue,
    get_student_live_view,
    lock_lane_slots,
    recalculate_lane,
)
from app.services.queue_transitions import (
    check_in_slot,
    complete_slot,
    start_slot,
)

UNRESOLVED_SLOT_STATUSES = UNRESOLVED_SLOT_STATUS_VALUES
TERMINAL_SLOT_STATUSES = TERMINAL_SLOT_STATUS_VALUES

__all__ = [
    "LaneQueueSnapshot",
    "RequeuePlan",
    "StudentLiveSnapshot",
    "TERMINAL_SLOT_STATUSES",
    "UNRESOLVED_SLOT_STATUSES",
        "cancel_live_break",
    "check_in_slot",
    "complete_slot",
    "end_live_break",
    "expire_finished_live_breaks",
    "get_active_live_break_end",
    "get_lane_queue",
    "get_student_live_view",
    "lane_break_status",
    "lane_break_view_state",
    "lane_not_found",
    "lane_on_break",
    "list_queue_events",
    "live_break_already_exists",
    "live_break_closed",
    "live_break_not_found",
    "lock_lane",
    "lock_lane_slots",
    "manual_mark_no_show",
    "manual_requeue_slot",
    "manual_reinstate_slot",
    "post_live_break",
    "recalculate_lane",
    "record_queue_event",
    "refresh_lane_breaks",
    "resolve_staff_lane",
    "resolve_staff_slot_context",
    "session_not_active",
    "session_not_found",
    "slot_not_checked_in",
    "slot_not_in_progress",
    "slot_not_markable_no_show",
    "slot_not_next",
    "slot_not_booked",
    "slot_not_waiting",
    "slot_not_found",
    "start_slot",
    "sweep_lane_no_shows",
    "slot_in_progress",
]
