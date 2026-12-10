"""AitherOS Executive Assistant — local-first Meeting-to-Deck flow, autonomy tiers, and daemon."""
from __future__ import annotations

from .autonomy import (
    AutonomyDecision,
    AutonomyPolicy,
    DEFAULT_AUTONOMY_CONFIG,
    TIER_LABELS,
    VALID_TIERS,
    can_perform,
    normalize_tier,
)
from .meeting_flow import (
    CalendarEvent,
    ConflictReport,
    MeetingInvite,
    build_delivery_card_payload,
    build_proactive_card_payload,
    check_calendar_conflicts,
    generate_obsidian_slide_deck,
    parse_meeting_invite,
)
from .execd import (
    AitherExecDaemon,
    AttentionState,
    ExecStateStore,
    run_demo_meeting,
)

__all__ = [
    "AitherExecDaemon",
    "AttentionState",
    "AutonomyDecision",
    "AutonomyPolicy",
    "CalendarEvent",
    "ConflictReport",
    "DEFAULT_AUTONOMY_CONFIG",
    "ExecStateStore",
    "MeetingInvite",
    "TIER_LABELS",
    "VALID_TIERS",
    "build_delivery_card_payload",
    "build_proactive_card_payload",
    "can_perform",
    "check_calendar_conflicts",
    "generate_obsidian_slide_deck",
    "normalize_tier",
    "parse_meeting_invite",
    "run_demo_meeting",
]
