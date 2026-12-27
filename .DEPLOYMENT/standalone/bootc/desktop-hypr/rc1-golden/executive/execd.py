"""Event-driven Executive Assistant daemon (`aither-execd`) for Meeting-to-Deck flow.

Subscribes to ``awnix-contextd`` (``http://127.0.0.1:9447/events``) or polls
``aither-mail`` (``https://127.0.0.1:8202``) for new meeting invites, deduplicates
by ``message_id`` in SQLite WAL (``~/.local/state/awnix/execd-state.sqlite``),
consults the Attention Governor (``GET /attention``) before surfacing a Fairy /
``awdesk`` Decision Card, and orchestrates the Meeting-to-Deck pipeline
(memory recall -> Lyra research -> Obsidian HTML slide deck -> ``exec.artifact_ready``
event -> open or Fairy delivery card).
"""
from __future__ import annotations

import argparse
from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence
import urllib.error
import urllib.parse
import urllib.request

try:
    from .autonomy import (
        AutonomyPolicy,
        DEFAULT_AUTONOMY_CONFIG,
        TIER_LABELS,
        VALID_TIERS,
    )
    from .meeting_flow import (
        CalendarEvent,
        DEFAULT_BRIEFINGS_DIR,
        MeetingInvite,
        build_delivery_card_payload,
        build_proactive_card_payload,
        check_calendar_conflicts,
        generate_obsidian_slide_deck,
        parse_meeting_invite,
    )
except ImportError:  # direct script execution: python3 AitherOS/lib/executive/execd.py
    _HERE = str(Path(__file__).resolve().parent)
    if _HERE not in sys.path:
        sys.path.insert(0, _HERE)
    from autonomy import (  # type: ignore[no-redef]
        AutonomyPolicy,
        DEFAULT_AUTONOMY_CONFIG,
        TIER_LABELS,
        VALID_TIERS,
    )
    from meeting_flow import (  # type: ignore[no-redef]
        CalendarEvent,
        DEFAULT_BRIEFINGS_DIR,
        MeetingInvite,
        build_delivery_card_payload,
        build_proactive_card_payload,
        check_calendar_conflicts,
        generate_obsidian_slide_deck,
        parse_meeting_invite,
    )

DEFAULT_STATE_DB = Path.home() / ".local" / "state" / "awnix" / "execd-state.sqlite"
DEFAULT_CONTEXTD_PORT = os.environ.get("AWNIX_CONTEXTD_PORT", "9447").strip() or "9447"
DEFAULT_CONTEXTD_URL = (
    os.environ.get("AWNIX_CONTEXTD_URL", "").strip()
    or f"http://127.0.0.1:{DEFAULT_CONTEXTD_PORT}"
)
DEFAULT_MAIL_URL = os.environ.get("AITHER_MAIL_URL", "https://127.0.0.1:8202").strip() or "https://127.0.0.1:8202"
DEFAULT_LYRA_URL = "http://127.0.0.1:8789"


def _local_daemon_token() -> str:
    explicit = os.environ.get("AITHER_LOCAL_TOKEN_FILE", "").strip()
    tok_path = Path(explicit) if explicit else (Path.home() / ".aither" / "daemon-token")
    try:
        return tok_path.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


@dataclass(frozen=True)
class AttentionState:
    """Snapshot from awnix-contextd GET /attention."""

    can_interrupt: bool = True
    reason: str = "available"
    budget_remaining: int = 3


class ExecStateStore:
    """SQLite WAL state store for message deduplication, deferred cards, and artifacts."""

    def __init__(self, db_path: Path = DEFAULT_STATE_DB) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS seen_messages (
                    message_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS deferred_cards (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL,
                    card_json TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    flushed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS artifacts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    message_id TEXT NOT NULL,
                    title TEXT NOT NULL,
                    artifact_path TEXT NOT NULL,
                    decision TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    def has_seen(self, message_id: str) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM seen_messages WHERE message_id = ?",
                (message_id,),
            ).fetchone()
            return row is not None

    def mark_seen(self, message_id: str, title: str, sender: str, status: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO seen_messages (message_id, title, sender, status, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message_id, title, sender, status, now),
            )

    def enqueue_deferred_card(self, message_id: str, card: Dict[str, Any], reason: str) -> int:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO deferred_cards (message_id, card_json, reason, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (message_id, json.dumps(card), reason, now),
            )
            return int(cur.lastrowid)

    def pending_deferred_cards(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, message_id, card_json, reason, created_at
                FROM deferred_cards
                WHERE flushed_at IS NULL
                ORDER BY id ASC
                """
            ).fetchall()
        return [
            {
                "id": int(r[0]),
                "message_id": r[1],
                "card": json.loads(r[2]),
                "reason": r[3],
                "created_at": r[4],
            }
            for r in rows
        ]

    def mark_deferred_flushed(self, row_id: int) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                "UPDATE deferred_cards SET flushed_at = ? WHERE id = ?",
                (now, row_id),
            )

    def record_artifact(self, message_id: str, title: str, artifact_path: Path, decision: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO artifacts (message_id, title, artifact_path, decision, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (message_id, title, str(artifact_path), decision, now),
            )

    def list_artifacts(self) -> List[Dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT message_id, title, artifact_path, decision, created_at FROM artifacts ORDER BY id DESC"
            ).fetchall()
        return [
            {
                "message_id": r[0],
                "title": r[1],
                "artifact_path": r[2],
                "decision": r[3],
                "created_at": r[4],
            }
            for r in rows
        ]


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 2.5,
    insecure_local_tls: bool = True,
) -> Optional[Dict[str, Any]]:
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if url.startswith(("http://127.0.0.1:", "http://localhost:", "http://[::1]:")):
        tok = _local_daemon_token()
        if tok:
            headers["X-Aither-Local-Token"] = tok
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    ctx = None
    try:
        parsed = urllib.parse.urlparse(url)
    except ValueError:
        parsed = None
    if parsed and parsed.scheme.lower() == "https":
        host = (parsed.hostname or "").strip().lower().rstrip(".")
        if insecure_local_tls and host in ("127.0.0.1", "localhost", "::1"):
            ctx = ssl._create_unverified_context()
        else:
            ctx = ssl.create_default_context()
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
            raw = resp.read().decode("utf-8", errors="replace").strip()
            return json.loads(raw) if raw else {}
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
        return None


def _derive_message_id(event: Dict[str, Any], invite: MeetingInvite) -> str:
    explicit = event.get("message_id") or invite.message_id or invite.uid
    if explicit:
        return str(explicit)
    digest_input = f"{invite.sender}|{invite.title}|{invite.start_iso}".encode("utf-8")
    return "msg-" + hashlib.sha256(digest_input).hexdigest()[:16]


class AitherExecDaemon:
    """Local-first Executive Assistant daemon orchestrating Meeting-to-Deck."""

    def __init__(
        self,
        *,
        state_db: Path = DEFAULT_STATE_DB,
        briefings_dir: Path = DEFAULT_BRIEFINGS_DIR,
        contextd_url: str = DEFAULT_CONTEXTD_URL,
        mail_url: str = DEFAULT_MAIL_URL,
        lyra_url: str = DEFAULT_LYRA_URL,
        autonomy_policy: Optional[AutonomyPolicy] = None,
        autonomy_config: Optional[Path] = None,
        default_tier: Optional[str] = None,
        attention_fn: Optional[Callable[[], AttentionState]] = None,
        calendar_fn: Optional[Callable[[], Sequence[CalendarEvent]]] = None,
        memory_recall_fn: Optional[Callable[[str], List[str]]] = None,
        research_fn: Optional[Callable[[MeetingInvite, List[str]], Dict[str, List[str]]]] = None,
        card_emitter: Optional[Callable[[Dict[str, Any]], None]] = None,
        context_event_emitter: Optional[Callable[[str, Dict[str, Any]], None]] = None,
        opener_fn: Optional[Callable[[Path], bool]] = None,
    ) -> None:
        self.store = ExecStateStore(state_db)
        self.briefings_dir = Path(briefings_dir)
        self.contextd_url = contextd_url.rstrip("/")
        self.mail_url = mail_url.rstrip("/")
        self.lyra_url = lyra_url.rstrip("/")
        self.autonomy = (
            autonomy_policy
            if autonomy_policy is not None
            else AutonomyPolicy.load(autonomy_config, default_tier=default_tier)
        )

        self._attention_fn = attention_fn
        self._calendar_fn = calendar_fn
        self._memory_recall_fn = memory_recall_fn
        self._research_fn = research_fn
        self._card_emitter = card_emitter
        self._context_event_emitter = context_event_emitter
        self._opener_fn = opener_fn

        self.emitted_cards: List[Dict[str, Any]] = []
        self.emitted_context_events: List[Dict[str, Any]] = []

    # ── External Integrations (All Fail-Soft) ──────────────────────────────────

    def check_attention(self) -> AttentionState:
        if self._attention_fn is not None:
            return self._attention_fn()
        data = _http_json(f"{self.contextd_url}/attention", timeout=1.5)
        if not isinstance(data, dict):
            return AttentionState(can_interrupt=True, reason="contextd_offline", budget_remaining=3)
        return AttentionState(
            can_interrupt=bool(data.get("can_interrupt", True)),
            reason=str(data.get("reason") or "available"),
            budget_remaining=int(data.get("budget_remaining", 3)),
        )

    def emit_context_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        record = {"type": event_type, "payload": payload}
        self.emitted_context_events.append(record)
        if self._context_event_emitter is not None:
            self._context_event_emitter(event_type, payload)
            return
        _http_json(
            f"{self.contextd_url}/event",
            method="POST",
            payload=record,
            timeout=1.5,
        )

    def emit_card(self, card: Dict[str, Any]) -> None:
        self.emitted_cards.append(card)
        if self._card_emitter is not None:
            self._card_emitter(card)
            return
        # Surface via awnix-contextd event bus so Fairy / awdesk picks it up
        _http_json(
            f"{self.contextd_url}/event",
            method="POST",
            payload={"type": "exec.decision_card", "payload": card},
            timeout=1.5,
        )

    def recall_context(self, query: str) -> List[str]:
        if self._memory_recall_fn is not None:
            return list(self._memory_recall_fn(query))
        awm_bin = shutil.which("awm")
        if awm_bin:
            try:
                proc = subprocess.run(
                    [awm_bin, "recall", query, "--limit", "5"],
                    capture_output=True,
                    text=True,
                    timeout=4,
                    check=False,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    return [ln.strip() for ln in proc.stdout.splitlines() if ln.strip()][:5]
            except (OSError, subprocess.SubprocessError):
                pass
        return []

    def run_lyra_research(
        self,
        invite: MeetingInvite,
        recalled_memory: List[str],
    ) -> Dict[str, List[str]]:
        if self._research_fn is not None:
            return self._research_fn(invite, recalled_memory)

        # Attempt live Lyra research endpoint, fail-soft to deterministic local synthesis
        resp = _http_json(
            f"{self.lyra_url}/api/research/brief",
            method="POST",
            payload={
                "topic": invite.topic or invite.title,
                "sender": invite.sender,
                "agenda": invite.agenda,
                "context": recalled_memory,
            },
            timeout=4.0,
        )
        if isinstance(resp, dict) and any(
            k in resp for k in ("executive_summary", "findings", "talking_points", "next_actions")
        ):
            return {
                "executive_summary": list(resp.get("executive_summary") or []),
                "findings": list(resp.get("findings") or []),
                "talking_points": list(resp.get("talking_points") or []),
                "next_actions": list(resp.get("next_actions") or []),
            }

        # Deterministic offline local synthesis (always works offline)
        agenda_points = [
            ln.lstrip("-*• ").strip()
            for ln in (invite.agenda or "").splitlines()
            if ln.strip()
        ]
        findings = list(recalled_memory) or [
            f"Invite originated from {invite.sender} regarding '{invite.title}'.",
            f"Scheduled window: {invite.start_iso} to {invite.end_iso}.",
        ]
        if invite.meeting_link:
            findings.append(f"Join link detected: {invite.meeting_link}")

        return {
            "executive_summary": [
                f"Alignment briefing for {invite.title} with {invite.sender}.",
                f"Prepared locally offline with {len(recalled_memory)} recalled memory item(s).",
            ],
            "findings": findings,
            "talking_points": agenda_points[:4]
            or [
                f"Clarify primary deliverable for {invite.title}",
                "Confirm owners, dependencies, and target dates",
            ],
            "next_actions": [
                "Confirm attendance & share pre-read deck prior to meeting start.",
                "Log decisions and action items back to AitherMemory.",
            ],
        }

    def open_artifact(self, path: Path) -> bool:
        if self._opener_fn is not None:
            return bool(self._opener_fn(path))
        for binary in ("awnix-open-app", "xdg-open"):
            found = shutil.which(binary)
            if found:
                try:
                    subprocess.Popen(
                        [found, str(path)],
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    return True
                except OSError:
                    continue
        return False

    def poll_mail_invites(self) -> List[Dict[str, Any]]:
        """Poll aither-mail for unread meeting invites (fail-soft when offline)."""
        data = _http_json(f"{self.mail_url}/api/messages?unread=true&kind=invite", timeout=2.0)
        if isinstance(data, dict) and isinstance(data.get("messages"), list):
            return list(data["messages"])
        return []

    # ── Core Meeting-to-Deck Orchestration ─────────────────────────────────────

    def process_meeting_event(self, event: Dict[str, Any]) -> Dict[str, Any]:
        """Process an incoming meeting invite event with deduplication + Attention Governor."""
        invite = parse_meeting_invite(
            subject=str(event.get("subject") or event.get("title") or ""),
            body=str(event.get("body") or ""),
            sender=str(event.get("sender") or event.get("from") or ""),
            ics_text=event.get("ics_text") or event.get("ics"),
            message_id=event.get("message_id"),
        )
        msg_id = _derive_message_id(event, invite)
        if invite.message_id != msg_id:
            invite = MeetingInvite(
                title=invite.title,
                sender=invite.sender,
                start_iso=invite.start_iso,
                end_iso=invite.end_iso,
                attendees=invite.attendees,
                agenda=invite.agenda,
                topic=invite.topic,
                meeting_link=invite.meeting_link,
                location=invite.location,
                organizer=invite.organizer,
                uid=invite.uid,
                message_id=msg_id,
                source=invite.source,
            )

        if self.store.has_seen(msg_id):
            return {"status": "duplicate", "message_id": msg_id, "invite": invite.to_dict()}

        existing_events = self._calendar_fn() if self._calendar_fn is not None else []
        conflicts = check_calendar_conflicts(invite, existing_events)
        sender_memory = self.recall_context(f"{invite.sender} {invite.topic}")

        # Autonomy Policy gate: L0 (Observe) records only, never stages cards or mutates.
        stage_decision = self.autonomy.can_perform("meetings", "prompt_card", sender=invite.sender)
        if not stage_decision.allowed:
            self.store.mark_seen(msg_id, invite.title, invite.sender, "observed")
            return {
                "status": "observed",
                "message_id": msg_id,
                "autonomy": stage_decision.to_dict(),
                "invite": invite.to_dict(),
            }

        card = build_proactive_card_payload(invite, conflicts, sender_memory)
        card["card_ctx"]["autonomy_tier"] = self.autonomy.tier_for("meetings")

        # L2 (Act+Notify for known contacts) / L3 (Delegate): auto-accept + prep when open.
        auto_decision = self.autonomy.can_perform("meetings", "accept_prep", sender=invite.sender)
        if auto_decision.allowed and not conflicts.has_conflict:
            delivery = self.handle_response(
                card["card_ctx"],
                "accept_prep",
                confirmed=False,
                auto_open=False,
            )
            return {
                "status": "auto_prepped",
                "message_id": msg_id,
                "autonomy": auto_decision.to_dict(),
                "delivery": delivery,
                "card": card,
            }

        attention = self.check_attention()
        if not attention.can_interrupt:
            row_id = self.store.enqueue_deferred_card(msg_id, card, attention.reason)
            self.store.mark_seen(msg_id, invite.title, invite.sender, "deferred")
            return {
                "status": "deferred",
                "message_id": msg_id,
                "reason": attention.reason,
                "deferred_id": row_id,
                "card": card,
            }

        self.store.mark_seen(msg_id, invite.title, invite.sender, "prompted")
        self.emit_card(card)
        return {
            "status": "prompted",
            "message_id": msg_id,
            "card": card,
        }

    def flush_deferred_cards(self) -> List[Dict[str, Any]]:
        """Flush queued Decision Cards once the Attention Governor allows interruption."""
        attention = self.check_attention()
        if not attention.can_interrupt:
            return []

        flushed: List[Dict[str, Any]] = []
        for row in self.store.pending_deferred_cards():
            self.emit_card(row["card"])
            self.store.mark_deferred_flushed(row["id"])
            flushed.append(row["card"])
        return flushed

    def handle_response(
        self,
        card_ctx: Dict[str, Any],
        choice: str,
        *,
        note: str = "",
        auto_open: bool = False,
        confirmed: bool = True,
    ) -> Dict[str, Any]:
        """Handle owner or autonomous decision on a meeting card (enforcing AutonomyPolicy)."""
        raw_inv = card_ctx.get("invite") or {}
        invite = MeetingInvite(
            title=str(raw_inv.get("title") or "Executive Briefing"),
            sender=str(raw_inv.get("sender") or "Unknown Sender"),
            start_iso=str(raw_inv.get("start_iso") or datetime.now(timezone.utc).isoformat()),
            end_iso=str(raw_inv.get("end_iso") or datetime.now(timezone.utc).isoformat()),
            attendees=list(raw_inv.get("attendees") or []),
            agenda=str(raw_inv.get("agenda") or ""),
            topic=str(raw_inv.get("topic") or raw_inv.get("title") or ""),
            meeting_link=raw_inv.get("meeting_link"),
            location=raw_inv.get("location"),
            organizer=raw_inv.get("organizer"),
            uid=raw_inv.get("uid"),
            message_id=str(card_ctx.get("message_id") or raw_inv.get("message_id") or "manual"),
            source=str(raw_inv.get("source") or "card"),
        )
        msg_id = invite.message_id or "manual"
        choice_norm = (choice or "").strip().lower()
        wants_prep = choice_norm == "accept_prep" or any(
            kw in (note or "").lower() for kw in ("slide", "deck", "prep", "research", "brief")
        )

        # Enforce L0-L3 autonomy policy before external accept/send/decline/reschedule.
        action_name = (
            "decline"
            if choice_norm == "decline"
            else "reschedule"
            if choice_norm == "reschedule"
            else "send"
            if choice_norm == "send"
            else "accept_prep"
            if wants_prep
            else "accept"
        )
        decision = self.autonomy.can_perform(
            "meetings",
            action_name,
            sender=invite.sender,
            confirmed=confirmed,
        )
        if not decision.allowed:
            return {
                "status": "blocked_by_autonomy",
                "message_id": msg_id,
                "title": invite.title,
                "autonomy": decision.to_dict(),
            }

        if choice_norm == "decline":
            self.store.mark_seen(msg_id, invite.title, invite.sender, "declined")
            return {"status": "declined", "message_id": msg_id, "title": invite.title}

        if choice_norm == "reschedule":
            conflicts = card_ctx.get("conflicts") or {}
            slots = conflicts.get("suggested_slots") or []
            self.store.mark_seen(msg_id, invite.title, invite.sender, "reschedule_proposed")
            return {
                "status": "reschedule_proposed",
                "message_id": msg_id,
                "suggested_slots": slots,
                "note": note,
            }

        if not wants_prep:
            self.store.mark_seen(msg_id, invite.title, invite.sender, "accepted")
            return {"status": "accepted", "message_id": msg_id, "title": invite.title}

        # accept_prep / conversational slide-prep flow
        recalled = list(card_ctx.get("sender_memory") or [])
        extra_mem = self.recall_context(f"{invite.title} {invite.sender} {note}".strip())
        for item in extra_mem:
            if item not in recalled:
                recalled.append(item)

        research_notes = self.run_lyra_research(invite, recalled)
        if note.strip():
            research_notes.setdefault("talking_points", []).insert(0, f"Owner note: {note.strip()}")

        deck_path = generate_obsidian_slide_deck(
            title=invite.title,
            invite=invite,
            research_notes=research_notes,
            output_dir=self.briefings_dir,
        )
        self.store.record_artifact(msg_id, invite.title, deck_path, choice_norm or "accept_prep")
        self.store.mark_seen(msg_id, invite.title, invite.sender, "deck_ready")

        self.emit_context_event(
            "exec.artifact_ready",
            {
                "message_id": msg_id,
                "title": invite.title,
                "artifact_path": str(deck_path),
                "slide_count": 6,
            },
        )

        opened = False
        delivery_card = build_delivery_card_payload(invite, deck_path, slide_count=6)
        if auto_open:
            open_dec = self.autonomy.can_perform("briefings", "open_artifact", confirmed=confirmed)
            if open_dec.allowed:
                opened = self.open_artifact(deck_path)
        if not opened:
            self.emit_card(delivery_card)

        return {
            "status": "deck_ready",
            "message_id": msg_id,
            "artifact_path": str(deck_path),
            "opened": opened,
            "autonomy": decision.to_dict(),
            "delivery_card": delivery_card,
        }

    def serve_forever(
        self,
        *,
        poll_interval_s: float = 15.0,
        stop_event: Optional[threading.Event] = None,
    ) -> None:
        """Run the executive assistant loop (polls mail + flushes deferred cards)."""
        stopper = stop_event or threading.Event()
        while not stopper.is_set():
            try:
                for msg in self.poll_mail_invites():
                    self.process_meeting_event(msg)
                self.flush_deferred_cards()
            except Exception:
                pass
            stopper.wait(poll_interval_s)


# ── Offline Demo & CLI ─────────────────────────────────────────────────────────


def run_demo_meeting(
    *,
    output_dir: Path = DEFAULT_BRIEFINGS_DIR,
    state_db: Optional[Path] = None,
) -> Dict[str, Any]:
    """Run an offline end-to-end Meeting-to-Deck smoke test producing a real HTML slide deck."""
    db_path = state_db or (Path(output_dir) / ".execd-demo-state.sqlite")
    demo_ics = "\r\n".join(
        [
            "BEGIN:VCALENDAR",
            "VERSION:2.0",
            "BEGIN:VEVENT",
            "UID:demo-q4-fleet-review@aitherium.com",
            "DTSTART:20261208T170000Z",
            "DTEND:20261208T174500Z",
            "SUMMARY:Q4 Awnix Fleet & Executive Assistant Review",
            "ORGANIZER;CN=Alice Example:mailto:alice@example.com",
            "ATTENDEE:mailto:user@example.com",
            "ATTENDEE:mailto:alice@example.com",
            "LOCATION:https://meet.aitherium.com/fleet-q4",
            "DESCRIPTION:Agenda:\\n- Review node-alpha & node-beta ring convergence\\n- Demo Executive Assistant Meeting-to-Deck\\n- Confirm Q1 rollout milestones",
            "END:VEVENT",
            "END:VCALENDAR",
        ]
    )
    daemon = AitherExecDaemon(
        state_db=db_path,
        briefings_dir=output_dir,
        attention_fn=lambda: AttentionState(can_interrupt=True, reason="demo_available", budget_remaining=3),
        calendar_fn=lambda: [],
        memory_recall_fn=lambda _q: [
            "Bob runs node-beta (prod ring, 198.51.100.20) on AitherOS Linux.",
            "Last sync validated clipboard AI transforms and desktop scrubber on both laptops.",
        ],
        card_emitter=lambda _card: None,
        context_event_emitter=lambda _t, _p: None,
    )
    event_id = f"demo-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f')}"
    proactive = daemon.process_meeting_event(
        {
            "message_id": event_id,
            "subject": "Invitation: Q4 Awnix Fleet & Executive Assistant Review",
            "sender": "Jason Morse <jmorse@garg.example>",
            "body": "Looking forward to reviewing our Q4 fleet rollout.",
            "ics_text": demo_ics,
        }
    )
    delivery = daemon.handle_response(
        proactive["card"]["card_ctx"],
        "accept_prep",
        note="Highlight offline Obsidian slide deck + zero-CDN reliability",
        auto_open=False,
    )
    return {
        "proactive": proactive,
        "delivery": delivery,
        "artifact_path": delivery["artifact_path"],
        "emitted_events": daemon.emitted_context_events,
    }


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="aither-execd",
        description="AitherOS Executive Assistant daemon (Meeting-to-Deck awflow + L0-L3 autonomy).",
    )
    parser.add_argument(
        "--demo-meeting",
        action="store_true",
        help="Run an offline end-to-end Meeting-to-Deck smoke test and generate an Obsidian HTML deck",
    )
    parser.add_argument(
        "--serve",
        action="store_true",
        help="Run the Executive Assistant daemon loop",
    )
    parser.add_argument(
        "--show-autonomy",
        action="store_true",
        help="Display current L0-L3 autonomy tier configuration and exit",
    )
    parser.add_argument(
        "--tier",
        choices=VALID_TIERS,
        help="Set/override autonomy tier (L0 Observe, L1 Stage, L2 Act+Notify, L3 Delegate)",
    )
    parser.add_argument(
        "--autonomy-config",
        type=Path,
        default=DEFAULT_AUTONOMY_CONFIG,
        help="Path to exec-autonomy.json (default: ~/.config/awnix/exec-autonomy.json)",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_BRIEFINGS_DIR,
        help="Directory for generated Obsidian HTML briefings (default: ~/Briefings)",
    )
    parser.add_argument(
        "--state-db",
        type=Path,
        default=DEFAULT_STATE_DB,
        help="Path to SQLite WAL state DB (default: ~/.local/state/awnix/execd-state.sqlite)",
    )
    parser.add_argument("--contextd-url", default=DEFAULT_CONTEXTD_URL)
    parser.add_argument("--mail-url", default=DEFAULT_MAIL_URL)
    parser.add_argument("--poll-interval", type=float, default=15.0)
    parser.add_argument("--json", action="store_true", help="Print JSON output")

    args = parser.parse_args(argv)

    if not (args.demo_meeting or args.serve or args.show_autonomy or args.tier):
        parser.error("one of --demo-meeting, --serve, --show-autonomy, or --tier is required")

    policy = AutonomyPolicy.load(args.autonomy_config)
    if args.tier:
        policy.set_default_tier(args.tier, persist=True)

    if args.show_autonomy or (args.tier and not args.demo_meeting and not args.serve):
        info = policy.to_dict()
        if args.json:
            print(json.dumps(info, indent=2))
        else:
            print(f"[aither-execd] Autonomy tier: {info['default_tier']} ({info['default_label']})")
            print(f"[aither-execd] Config: {info['config_path']}")
            for dom, tier in sorted(info["domains"].items()):
                print(f"  - {dom}: {tier} ({TIER_LABELS.get(tier, tier)})")
        return 0

    if args.demo_meeting:
        result = run_demo_meeting(output_dir=args.output_dir, state_db=args.state_db)
        result["autonomy"] = policy.to_dict()
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"[aither-execd] Demo slide deck generated: {result['artifact_path']}")
            print(f"[aither-execd] Delivery prompt: {result['delivery']['delivery_card']['prompt']}")
        return 0

    daemon = AitherExecDaemon(
        state_db=args.state_db,
        briefings_dir=args.output_dir,
        contextd_url=args.contextd_url,
        mail_url=args.mail_url,
        autonomy_policy=policy,
    )
    try:
        daemon.serve_forever(poll_interval_s=args.poll_interval)
    except KeyboardInterrupt:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
