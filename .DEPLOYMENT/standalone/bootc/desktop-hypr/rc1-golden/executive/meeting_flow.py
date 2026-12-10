"""Deterministic, local-first Executive Assistant Meeting-to-Deck pipeline.

Provides pure-Python primitives for:
- Parsing meeting invites from email subject/body and/or RFC 5545 ``.ics`` payloads.
- Checking calendar conflicts and computing suggested open alternative slots.
- Building structured ``awdesk`` / Fairy Decision Card payloads with full
  ``card_ctx`` for conversational follow-up.
- Generating self-contained Aitherium Obsidian HTML slide decks (``#07080B`` /
  ``#0C0E13``, ``1px`` hairlines, ``Inter`` + ``JetBrains Mono``, keyboard
  ``←/→/Space`` navigation, slide counter, ``@media print`` PDF export, zero
  external CDN dependencies).
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import html
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


DEFAULT_BRIEFINGS_DIR = Path.home() / "Briefings"

_MEETING_LINK_RE = re.compile(
    r"https?://(?:[\w.-]*\.)?"
    r"(?:meet\.google\.com|zoom\.us|teams\.microsoft\.com|webex\.com|"
    r"meet\.jit\.si|whereby\.com|cal\.com|aitherium\.com/meet)"
    r"/[^\s<>\"')]+",
    re.IGNORECASE,
)
_GENERIC_URL_RE = re.compile(r"https?://[^\s<>\"')]+", re.IGNORECASE)
_ISO_DT_RE = re.compile(
    r"(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?(Z|[+-]\d{2}:?\d{2})?"
)
_TIME_RANGE_RE = re.compile(
    r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\s*(?:-|to|–)\s*(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b",
    re.IGNORECASE,
)
_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")
_SUBJECT_PREFIX_RE = re.compile(
    r"^(?:(?:re|fwd?|invitation|invite|updated invitation|accepted|tentative)\s*:\s*)+",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class MeetingInvite:
    """Structured meeting invite extracted from email and/or ICS."""

    title: str
    sender: str
    start_iso: str
    end_iso: str
    attendees: List[str] = field(default_factory=list)
    agenda: str = ""
    topic: str = ""
    meeting_link: Optional[str] = None
    location: Optional[str] = None
    organizer: Optional[str] = None
    uid: Optional[str] = None
    message_id: Optional[str] = None
    source: str = "email"

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class CalendarEvent:
    """Existing calendar commitment used for conflict detection."""

    title: str
    start_iso: str
    end_iso: str
    event_id: Optional[str] = None
    busy: bool = True

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


@dataclass(frozen=True)
class ConflictReport:
    """Overlap assessment and open alternative slot suggestions."""

    has_conflict: bool
    status: str  # "open" | "conflict"
    overlapping_events: List[CalendarEvent] = field(default_factory=list)
    suggested_slots: List[Dict[str, str]] = field(default_factory=list)
    summary: str = "Open"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "has_conflict": self.has_conflict,
            "status": self.status,
            "overlapping_events": [e.to_dict() for e in self.overlapping_events],
            "suggested_slots": list(self.suggested_slots),
            "summary": self.summary,
        }


# ── Date/Time & RFC 5545 ICS Parsing Helpers ──────────────────────────────────


def _parse_iso_dt(value: str) -> datetime:
    text = (value or "").strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _parse_ics_datetime(raw_value: str) -> Optional[datetime]:
    val = (raw_value or "").strip()
    if not val:
        return None
    # Basic UTC format: 20261207T150000Z
    m_utc = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z$", val)
    if m_utc:
        y, mo, d, h, mi, s = (int(x) for x in m_utc.groups())
        return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)
    # Local/floating format: 20261207T150000
    m_loc = re.match(r"^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})$", val)
    if m_loc:
        y, mo, d, h, mi, s = (int(x) for x in m_loc.groups())
        return datetime(y, mo, d, h, mi, s, tzinfo=timezone.utc)
    # Date-only format: 20261207
    m_date = re.match(r"^(\d{4})(\d{2})(\d{2})$", val)
    if m_date:
        y, mo, d = (int(x) for x in m_date.groups())
        return datetime(y, mo, d, 9, 0, 0, tzinfo=timezone.utc)
    try:
        return _parse_iso_dt(val)
    except ValueError:
        return None


def _unfold_ics(ics_text: str) -> List[str]:
    """Unfold RFC 5545 folded lines (CRLF/LF followed by space or tab)."""
    normalized = ics_text.replace("\r\n", "\n").replace("\r", "\n")
    lines: List[str] = []
    for raw in normalized.split("\n"):
        if raw.startswith((" ", "\t")) and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines


def _unescape_ics_text(text: str) -> str:
    return (
        text.replace("\\n", "\n")
        .replace("\\N", "\n")
        .replace("\\,", ",")
        .replace("\\;", ";")
        .replace("\\\\", "\\")
        .strip()
    )


def _extract_ics_fields(ics_text: str) -> Dict[str, Any]:
    """Extract VEVENT fields from an ICS string without external libraries."""
    result: Dict[str, Any] = {"attendees": []}
    in_vevent = False
    for line in _unfold_ics(ics_text):
        stripped = line.strip()
        if not stripped:
            continue
        upper = stripped.upper()
        if upper == "BEGIN:VEVENT":
            in_vevent = True
            continue
        if upper == "END:VEVENT":
            in_vevent = False
            continue
        if not in_vevent and ":" in stripped:
            # Allow partial VEVENT snippets without BEGIN/END wrapper
            pass
        if ":" not in stripped:
            continue
        prop_part, value = stripped.split(":", 1)
        prop_name = prop_part.split(";", 1)[0].strip().upper()
        value = value.strip()

        if prop_name == "SUMMARY" and "summary" not in result:
            result["summary"] = _unescape_ics_text(value)
        elif prop_name == "DESCRIPTION" and "description" not in result:
            result["description"] = _unescape_ics_text(value)
        elif prop_name == "LOCATION" and "location" not in result:
            result["location"] = _unescape_ics_text(value)
        elif prop_name == "UID" and "uid" not in result:
            result["uid"] = value
        elif prop_name == "DTSTART" and "dtstart" not in result:
            result["dtstart"] = _parse_ics_datetime(value)
        elif prop_name == "DTEND" and "dtend" not in result:
            result["dtend"] = _parse_ics_datetime(value)
        elif prop_name == "ORGANIZER" and "organizer" not in result:
            email = re.sub(r"^mailto:", "", value, flags=re.IGNORECASE).strip()
            cn_match = re.search(r"CN=([^;:]+)", prop_part, re.IGNORECASE)
            if cn_match:
                cn = cn_match.group(1).strip().strip('"')
                result["organizer"] = f"{cn} <{email}>" if email else cn
            else:
                result["organizer"] = email
        elif prop_name == "ATTENDEE":
            email = re.sub(r"^mailto:", "", value, flags=re.IGNORECASE).strip()
            if email and email not in result["attendees"]:
                result["attendees"].append(email)
    return result


def _infer_times_from_body(body: str) -> Tuple[datetime, datetime]:
    """Best-effort ISO or clock-range extraction from email body."""
    iso_matches = list(_ISO_DT_RE.finditer(body or ""))
    if iso_matches:
        start = _parse_iso_dt(iso_matches[0].group(0))
        if len(iso_matches) >= 2:
            end = _parse_iso_dt(iso_matches[1].group(0))
            if end > start:
                return start, end
        return start, start + timedelta(minutes=30)

    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    m_range = _TIME_RANGE_RE.search(body or "")
    if m_range:
        sh, sm, sap, eh, em, eap = m_range.groups()
        s_hour = int(sh)
        s_min = int(sm or 0)
        e_hour = int(eh)
        e_min = int(em or 0)
        end_ap = (eap or "").lower()
        start_ap = (sap or end_ap).lower()
        if start_ap == "pm" and s_hour != 12:
            s_hour += 12
        elif start_ap == "am" and s_hour == 12:
            s_hour = 0
        if end_ap == "pm" and e_hour != 12:
            e_hour += 12
        elif end_ap == "am" and e_hour == 12:
            e_hour = 0
        base = now + timedelta(days=1)
        start = base.replace(hour=s_hour % 24, minute=s_min)
        end = base.replace(hour=e_hour % 24, minute=e_min)
        if end <= start:
            end = start + timedelta(minutes=30)
        return start, end

    start = now + timedelta(hours=1)
    return start, start + timedelta(minutes=30)


def _extract_agenda_and_topic(subject: str, body: str, ics_desc: str = "") -> Tuple[str, str]:
    source_text = (ics_desc or "").strip() or (body or "").strip()
    agenda_lines: List[str] = []
    for raw_line in source_text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.lower().startswith(("agenda:", "topics:", "notes:", "purpose:")):
            remainder = line.split(":", 1)[1].strip()
            if remainder:
                agenda_lines.append(remainder)
        elif line.startswith(("-", "*", "•", "1.", "2.", "3.")):
            agenda_lines.append(line.lstrip("-*•0123456789. ").strip())

    agenda = "\n".join(agenda_lines) if agenda_lines else source_text[:400].strip()
    clean_subj = _SUBJECT_PREFIX_RE.sub("", (subject or "").strip()).strip()
    topic = clean_subj or (agenda_lines[0] if agenda_lines else "Executive Briefing")
    return agenda, topic


# ── Public Pipeline Functions ──────────────────────────────────────────────────


def parse_meeting_invite(
    subject: str,
    body: str,
    sender: str,
    ics_text: Optional[str] = None,
    *,
    message_id: Optional[str] = None,
) -> MeetingInvite:
    """Parse a meeting invite from email fields and optional RFC 5545 ICS text."""
    ics_data = _extract_ics_fields(ics_text) if ics_text else {}

    raw_title = ics_data.get("summary") or _SUBJECT_PREFIX_RE.sub("", (subject or "").strip()).strip()
    title = raw_title or "Untitled Meeting"

    dtstart: Optional[datetime] = ics_data.get("dtstart")
    dtend: Optional[datetime] = ics_data.get("dtend")
    if dtstart is None:
        dtstart, inferred_end = _infer_times_from_body(body)
        if dtend is None:
            dtend = inferred_end
    elif dtend is None or dtend <= dtstart:
        dtend = dtstart + timedelta(minutes=30)

    attendees: List[str] = list(ics_data.get("attendees") or [])
    for addr in _EMAIL_RE.findall(body or ""):
        if addr not in attendees:
            attendees.append(addr)
    sender_emails = _EMAIL_RE.findall(sender or "")
    for addr in sender_emails:
        if addr not in attendees:
            attendees.append(addr)

    combined_text = "\n".join(
        part
        for part in (ics_data.get("location") or "", ics_data.get("description") or "", body or "")
        if part
    )
    link_match = _MEETING_LINK_RE.search(combined_text)
    meeting_link = link_match.group(0) if link_match else None
    if meeting_link is None and ics_data.get("location"):
        loc_url = _GENERIC_URL_RE.search(ics_data["location"])
        if loc_url:
            meeting_link = loc_url.group(0)

    agenda, topic = _extract_agenda_and_topic(
        title,
        body,
        ics_desc=ics_data.get("description") or "",
    )

    return MeetingInvite(
        title=title,
        sender=(sender or "").strip() or (ics_data.get("organizer") or "Unknown Sender"),
        start_iso=dtstart.isoformat(),
        end_iso=dtend.isoformat(),
        attendees=attendees,
        agenda=agenda,
        topic=topic,
        meeting_link=meeting_link,
        location=ics_data.get("location"),
        organizer=ics_data.get("organizer") or (sender or "").strip() or None,
        uid=ics_data.get("uid"),
        message_id=message_id or ics_data.get("uid"),
        source="ics+email" if ics_text else "email",
    )


def _coerce_calendar_event(item: Any) -> CalendarEvent:
    if isinstance(item, CalendarEvent):
        return item
    if isinstance(item, dict):
        return CalendarEvent(
            title=str(item.get("title") or item.get("summary") or "Busy"),
            start_iso=str(item.get("start_iso") or item.get("start")),
            end_iso=str(item.get("end_iso") or item.get("end")),
            event_id=item.get("event_id") or item.get("id"),
            busy=bool(item.get("busy", True)),
        )
    raise TypeError(f"Unsupported calendar event entry: {type(item)!r}")


def check_calendar_conflicts(
    invite: MeetingInvite,
    existing_events: Sequence[Any],
    *,
    max_suggestions: int = 3,
) -> ConflictReport:
    """Detect overlapping calendar events and suggest open alternative slots."""
    inv_start = _parse_iso_dt(invite.start_iso)
    inv_end = _parse_iso_dt(invite.end_iso)
    duration = inv_end - inv_start
    if duration <= timedelta(0):
        duration = timedelta(minutes=30)
        inv_end = inv_start + duration

    normalized_events: List[Tuple[CalendarEvent, datetime, datetime]] = []
    overlaps: List[CalendarEvent] = []
    for raw in existing_events or []:
        ev = _coerce_calendar_event(raw)
        if not ev.busy:
            continue
        ev_start = _parse_iso_dt(ev.start_iso)
        ev_end = _parse_iso_dt(ev.end_iso)
        normalized_events.append((ev, ev_start, ev_end))
        if ev_start < inv_end and inv_start < ev_end:
            overlaps.append(ev)

    if not overlaps:
        return ConflictReport(
            has_conflict=False,
            status="open",
            overlapping_events=[],
            suggested_slots=[],
            summary="open",
        )

    # Search forward in 30-minute increments for open slots of equal duration
    suggestions: List[Dict[str, str]] = []
    cursor = inv_start + timedelta(minutes=30)
    limit = inv_start + timedelta(hours=12)
    while len(suggestions) < max_suggestions and cursor <= limit:
        cand_end = cursor + duration
        collides = any(
            ev_start < cand_end and cursor < ev_end
            for _, ev_start, ev_end in normalized_events
        )
        if not collides:
            suggestions.append(
                {
                    "start_iso": cursor.isoformat(),
                    "end_iso": cand_end.isoformat(),
                    "label": cursor.strftime("%H:%M UTC"),
                }
            )
            cursor = cand_end
        else:
            cursor += timedelta(minutes=30)

    conflict_titles = ", ".join(ev.title for ev in overlaps[:2])
    return ConflictReport(
        has_conflict=True,
        status="conflict",
        overlapping_events=overlaps,
        suggested_slots=suggestions,
        summary=f"conflict with {conflict_titles}",
    )


def _format_human_time(start_iso: str) -> str:
    try:
        dt = _parse_iso_dt(start_iso)
        return dt.strftime("%a %b %d %H:%M UTC")
    except ValueError:
        return start_iso


def build_proactive_card_payload(
    invite: MeetingInvite,
    conflicts: ConflictReport,
    sender_memory: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Build a structured awdesk / Fairy Decision Card payload for a meeting invite."""
    human_time = _format_human_time(invite.start_iso)
    status_label = conflicts.summary if conflicts.has_conflict else "open"
    prompt = (
        f"New invite from {invite.sender} — {invite.title} "
        f"at {human_time} ({status_label}). Accept?"
    )
    memories = [str(m).strip() for m in (sender_memory or []) if str(m).strip()]

    options = [
        {"id": "accept", "label": "Accept", "spec": "accept|Accept"},
        {
            "id": "accept_prep",
            "label": "Accept + Research & Prep Slides",
            "spec": "accept_prep|Accept + Research & Prep Slides",
            "recommended": True,
        },
        {"id": "decline", "label": "Decline", "spec": "decline|Decline"},
        {
            "id": "reschedule",
            "label": "Propose New Time",
            "spec": "reschedule|Propose New Time",
        },
    ]

    return {
        "kind": "executive.meeting_invite",
        "title": f"Meeting Invite: {invite.title}",
        "prompt": prompt,
        "urgency": "normal",
        "options": options,
        "option_specs": [o["spec"] for o in options],
        "card_ctx": {
            "flow": "executive.meeting_to_deck",
            "message_id": invite.message_id,
            "invite": invite.to_dict(),
            "conflicts": conflicts.to_dict(),
            "sender_memory": memories,
            "conversational": True,
        },
    }


def build_delivery_card_payload(
    invite: MeetingInvite,
    deck_path: Path,
    slide_count: int,
) -> Dict[str, Any]:
    """Build the Fairy delivery Decision Card after a slide deck is generated."""
    prompt = f"Your slides for {invite.title} are ready — open now?"
    options = [
        {"id": "open_now", "label": "Open Slides", "spec": "open_now|Open Slides", "recommended": True},
        {"id": "dismiss", "label": "Later", "spec": "dismiss|Later"},
    ]
    return {
        "kind": "executive.artifact_ready",
        "title": f"Briefing Ready: {invite.title}",
        "prompt": prompt,
        "urgency": "normal",
        "options": options,
        "option_specs": [o["spec"] for o in options],
        "card_ctx": {
            "flow": "executive.meeting_to_deck",
            "message_id": invite.message_id,
            "artifact_path": str(deck_path),
            "slide_count": slide_count,
            "invite_title": invite.title,
        },
    }


# ── Offline Aitherium Obsidian HTML Slide Deck Generator ───────────────────────


def _slugify(text: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", (text or "briefing").strip().lower()).strip("-")
    return slug[:64] or "briefing"


def _normalize_research_notes(research_notes: Any) -> Dict[str, List[str]]:
    """Coerce string / list / dict research inputs into structured slide sections."""
    if isinstance(research_notes, dict):
        return {
            "executive_summary": [str(x) for x in research_notes.get("executive_summary", []) if str(x).strip()],
            "findings": [str(x) for x in research_notes.get("findings", []) if str(x).strip()],
            "talking_points": [str(x) for x in research_notes.get("talking_points", []) if str(x).strip()],
            "next_actions": [str(x) for x in research_notes.get("next_actions", []) if str(x).strip()],
        }
    if isinstance(research_notes, str):
        lines = [ln.lstrip("-*• ").strip() for ln in research_notes.splitlines() if ln.strip()]
    elif isinstance(research_notes, Iterable):
        lines = [str(x).strip() for x in research_notes if str(x).strip()]
    else:
        lines = []

    return {
        "executive_summary": lines[:3] or ["Prepared locally by Aither Executive Assistant."],
        "findings": lines or ["No external research required; local context attached."],
        "talking_points": lines[:4] or ["Confirm objectives, timeline, and decision owners."],
        "next_actions": ["Capture meeting decisions and follow-up owners in AitherMemory."],
    }


def _render_bullets(items: Sequence[str]) -> str:
    if not items:
        return "<li>No items recorded.</li>"
    return "\n".join(f"<li>{html.escape(str(item))}</li>" for item in items)


def generate_obsidian_slide_deck(
    title: str,
    invite: MeetingInvite,
    research_notes: Any,
    output_dir: Path = DEFAULT_BRIEFINGS_DIR,
) -> Path:
    """Generate a self-contained Aitherium Obsidian HTML slide deck (zero external CDN).

    Palette: ``#07080B`` canvas, ``#0C0E13`` elevated surfaces, ``1px`` monochrome
    hairlines, ``Inter`` + ``JetBrains Mono`` font stacks, keyboard ``←/→/Space``
    navigation, live slide counter, and ``@media print`` PDF support.
    """
    out_root = Path(output_dir)
    out_root.mkdir(parents=True, exist_ok=True)

    sections = _normalize_research_notes(research_notes)
    agenda_items = [
        ln.lstrip("-*• ").strip()
        for ln in (invite.agenda or "").splitlines()
        if ln.strip()
    ] or [f"Discuss {invite.topic or title}", "Align on key risks & next steps"]

    human_time = _format_human_time(invite.start_iso)
    attendee_str = ", ".join(invite.attendees[:8]) if invite.attendees else invite.sender
    safe_title = html.escape(title or invite.title)
    safe_sender = html.escape(invite.sender)
    safe_time = html.escape(human_time)
    safe_attendees = html.escape(attendee_str)
    safe_link = html.escape(invite.meeting_link) if invite.meeting_link else ""

    slides_html = [
        f"""
        <section class="slide active" data-slide="1">
          <div class="eyebrow">AITHERIUM EXECUTIVE BRIEFING</div>
          <h1>{safe_title}</h1>
          <div class="meta-grid">
            <div class="meta-card"><span class="label">ORGANIZER</span><span class="value">{safe_sender}</span></div>
            <div class="meta-card"><span class="label">SCHEDULED</span><span class="value mono">{safe_time}</span></div>
            <div class="meta-card"><span class="label">ATTENDEES</span><span class="value">{safe_attendees}</span></div>
            {f'<div class="meta-card"><span class="label">MEETING LINK</span><span class="value mono">{safe_link}</span></div>' if safe_link else ''}
          </div>
        </section>
        """,
        f"""
        <section class="slide" data-slide="2">
          <div class="eyebrow">02 / AGENDA</div>
          <h2>Session Agenda</h2>
          <ul class="bullet-list">{_render_bullets(agenda_items)}</ul>
        </section>
        """,
        f"""
        <section class="slide" data-slide="3">
          <div class="eyebrow">03 / EXECUTIVE SUMMARY</div>
          <h2>Executive Summary</h2>
          <ul class="bullet-list">{_render_bullets(sections["executive_summary"])}</ul>
        </section>
        """,
        f"""
        <section class="slide" data-slide="4">
          <div class="eyebrow">04 / RESEARCH FINDINGS</div>
          <h2>Research &amp; Context</h2>
          <ul class="bullet-list">{_render_bullets(sections["findings"])}</ul>
        </section>
        """,
        f"""
        <section class="slide" data-slide="5">
          <div class="eyebrow">05 / TALKING POINTS</div>
          <h2>Key Talking Points</h2>
          <ul class="bullet-list">{_render_bullets(sections["talking_points"])}</ul>
        </section>
        """,
        f"""
        <section class="slide" data-slide="6">
          <div class="eyebrow">06 / NEXT ACTIONS</div>
          <h2>Decisions &amp; Next Actions</h2>
          <ul class="bullet-list">{_render_bullets(sections["next_actions"])}</ul>
        </section>
        """,
    ]

    document = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{safe_title} — Aitherium Obsidian Briefing</title>
  <style>
    :root {{
      --bg: #07080B;
      --surface: #0C0E13;
      --border: rgba(255, 255, 255, 0.10);
      --text: #F3F4F6;
      --muted: #9CA3AF;
      --accent: #00E5FF;
      --font-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
      --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      width: 100%;
      height: 100%;
      background: var(--bg);
      color: var(--text);
      font-family: var(--font-sans);
      -webkit-font-smoothing: antialiased;
    }}
    .deck {{
      display: flex;
      flex-direction: column;
      min-height: 100vh;
      padding: 40px 56px 28px;
    }}
    .slide {{
      display: none;
      flex: 1;
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 48px 56px;
      flex-direction: column;
      justify-content: center;
    }}
    .slide.active {{ display: flex; }}
    .eyebrow {{
      font-family: var(--font-mono);
      font-size: 12px;
      letter-spacing: 0.14em;
      color: var(--accent);
      margin-bottom: 16px;
    }}
    h1 {{
      font-size: 44px;
      line-height: 1.15;
      margin: 0 0 32px;
      font-weight: 600;
    }}
    h2 {{
      font-size: 32px;
      line-height: 1.2;
      margin: 0 0 24px;
      font-weight: 600;
    }}
    .meta-grid {{
      display: grid;
      grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
      gap: 16px;
    }}
    .meta-card {{
      background: var(--bg);
      border: 1px solid var(--border);
      border-radius: 8px;
      padding: 16px 18px;
      display: flex;
      flex-direction: column;
      gap: 6px;
    }}
    .label {{
      font-family: var(--font-mono);
      font-size: 11px;
      letter-spacing: 0.1em;
      color: var(--muted);
    }}
    .value {{
      font-size: 15px;
      color: var(--text);
      word-break: break-word;
    }}
    .mono {{ font-family: var(--font-mono); }}
    .bullet-list {{
      margin: 0;
      padding-left: 24px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      font-size: 20px;
      line-height: 1.5;
    }}
    .bullet-list li::marker {{ color: var(--accent); }}
    .hud {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      margin-top: 18px;
      font-family: var(--font-mono);
      font-size: 12px;
      color: var(--muted);
    }}
    .hud-controls {{ display: flex; gap: 10px; align-items: center; }}
    .hud button {{
      background: var(--surface);
      color: var(--text);
      border: 1px solid var(--border);
      border-radius: 6px;
      padding: 6px 12px;
      font-family: var(--font-mono);
      font-size: 12px;
      cursor: pointer;
    }}
    .hud button:hover {{ border-color: var(--accent); }}
    @media print {{
      body {{ background: #07080B; }}
      .deck {{ padding: 0; display: block; }}
      .slide {{
        display: flex !important;
        page-break-after: always;
        break-after: page;
        min-height: 92vh;
        margin-bottom: 16px;
      }}
      .hud {{ display: none !important; }}
    }}
  </style>
</head>
<body>
  <main class="deck" id="deck">
    {"".join(slides_html)}
    <footer class="hud">
      <span>AITHERIUM OBSIDIAN // LOCAL BRIEFING</span>
      <div class="hud-controls">
        <button type="button" id="btn-prev" aria-label="Previous slide">&larr; Prev</button>
        <span id="slide-counter">1 / {len(slides_html)}</span>
        <button type="button" id="btn-next" aria-label="Next slide">Next &rarr;</button>
      </div>
    </footer>
  </main>
  <script>
    (function () {{
      const slides = Array.from(document.querySelectorAll('.slide'));
      const counter = document.getElementById('slide-counter');
      let index = 0;
      function show(next) {{
        index = Math.max(0, Math.min(slides.length - 1, next));
        slides.forEach((el, i) => el.classList.toggle('active', i === index));
        if (counter) counter.textContent = (index + 1) + ' / ' + slides.length;
      }}
      document.getElementById('btn-prev')?.addEventListener('click', () => show(index - 1));
      document.getElementById('btn-next')?.addEventListener('click', () => show(index + 1));
      window.addEventListener('keydown', (e) => {{
        if (e.key === 'ArrowRight' || e.key === ' ' || e.key === 'PageDown') {{
          e.preventDefault();
          show(index + 1);
        }} else if (e.key === 'ArrowLeft' || e.key === 'PageUp') {{
          e.preventDefault();
          show(index - 1);
        }} else if (e.key === 'Home') {{
          show(0);
        }} else if (e.key === 'End') {{
          show(slides.length - 1);
        }}
      }});
      show(0);
    }})();
  </script>
</body>
</html>
"""

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    dest = out_root / f"{stamp}-{_slugify(title or invite.title)}.html"
    fd, tmp_name = tempfile.mkstemp(prefix=".obsidian-deck-", dir=str(out_root))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(document)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_path, dest)
    except Exception:
        if tmp_path.exists():
            tmp_path.unlink()
        raise
    return dest
