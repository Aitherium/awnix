"""Persistent L0–L3 Autonomy Tiers for AitherOS Executive Assistant (`aither-execd`).

Tiers:
- ``L0`` (Observe): Read/parse/conflict-check only. Blocks staging, Decision Cards,
  deck prep, and all external actions.
- ``L1`` (Stage, default): Allows observing, staging Decision Cards, and local
  briefing prep, while blocking external accept/send/open without explicit owner
  confirmation.
- ``L2`` (Act+Notify): Allows known-contact accept + deck prep + local open &
  notification automatically; still requires confirmation for unknown-contact
  external send/accept.
- ``L3`` (Delegate): Allows full delegated external accept/send/decline/reschedule
  and artifact opening without blocking for confirmation.

Persisted as JSON in ``~/.config/awnix/exec-autonomy.json`` using portable
``Path.home()`` paths and atomic temp-file replacement.
"""
from __future__ import annotations

import dataclasses
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import tempfile
from typing import Any, Dict, Iterable, List, Optional, Sequence

DEFAULT_AUTONOMY_CONFIG = Path.home() / ".config" / "awnix" / "exec-autonomy.json"

VALID_TIERS = ("L0", "L1", "L2", "L3")
TIER_LABELS: Dict[str, str] = {
    "L0": "Observe",
    "L1": "Stage",
    "L2": "Act+Notify",
    "L3": "Delegate",
}
TIER_RANK: Dict[str, int] = {"L0": 0, "L1": 1, "L2": 2, "L3": 3}

OBSERVE_ACTIONS = frozenset({"observe", "read", "parse", "check_conflicts", "recall"})
STAGE_ACTIONS = frozenset({"stage", "prompt_card", "defer", "prep_deck", "notify"})
ACT_NOTIFY_ACTIONS = frozenset({"accept", "accept_prep", "open_artifact", "open"})
EXTERNAL_DELEGATE_ACTIONS = frozenset({"send", "decline", "reschedule"})

DEFAULT_DOMAINS: Dict[str, str] = {
    "meetings": "L1",
    "mail": "L1",
    "calendar": "L1",
    "briefings": "L1",
}

_EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}")


def normalize_tier(tier: Optional[str], *, default: str = "L1") -> str:
    val = (tier or default).strip().upper()
    if val not in VALID_TIERS:
        raise ValueError(f"Invalid autonomy tier {tier!r}; expected one of {VALID_TIERS}")
    return val


@dataclass(frozen=True)
class AutonomyDecision:
    """Result of evaluating an action against an autonomy tier."""

    allowed: bool
    tier: str
    domain: str
    action: str
    requires_confirmation: bool = False
    reason: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return dataclasses.asdict(self)


def can_perform(
    domain: str,
    action: str,
    tier: str,
    *,
    known_contact: bool = False,
    confirmed: bool = False,
) -> AutonomyDecision:
    """Evaluate whether *action* in *domain* is permitted at *tier*.

    Rules:
    - ``L0`` (Observe): only observe/read actions are allowed; staging and external
      actions are blocked even if unconfirmed (explicit owner confirmation still
      cannot turn L0 into autonomous staging).
    - ``L1`` (Stage): observe + staging/cards/prep_deck allowed; external actions
      (accept/send/decline/reschedule/open) require ``confirmed=True``.
    - ``L2`` (Act+Notify): observe + staging + local open/notify allowed; known-contact
      ``accept`` / ``accept_prep`` allowed automatically; unknown-contact or external
      ``send``/``decline``/``reschedule`` require ``confirmed=True``.
    - ``L3`` (Delegate): full delegated execution allowed across all actions.
    """
    t = normalize_tier(tier)
    dom = (domain or "meetings").strip().lower()
    act = (action or "").strip().lower()

    if act in OBSERVE_ACTIONS:
        return AutonomyDecision(
            allowed=True,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=False,
            reason=f"{t} ({TIER_LABELS[t]}) permits observation",
        )

    if t == "L0":
        return AutonomyDecision(
            allowed=False,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=True,
            reason="L0 (Observe) blocks staging and external actions",
        )

    if act in STAGE_ACTIONS:
        return AutonomyDecision(
            allowed=True,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=False,
            reason=f"{t} ({TIER_LABELS[t]}) permits staging/cards",
        )

    if t == "L3":
        return AutonomyDecision(
            allowed=True,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=False,
            reason="L3 (Delegate) permits full delegated execution",
        )

    if confirmed:
        return AutonomyDecision(
            allowed=True,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=False,
            reason=f"{t} ({TIER_LABELS[t]}) permitted via explicit owner confirmation",
        )

    if t == "L2":
        if act in ("open_artifact", "open"):
            return AutonomyDecision(
                allowed=True,
                tier=t,
                domain=dom,
                action=act,
                requires_confirmation=False,
                reason="L2 (Act+Notify) permits opening local artifacts",
            )
        if act in ("accept", "accept_prep") and known_contact:
            return AutonomyDecision(
                allowed=True,
                tier=t,
                domain=dom,
                action=act,
                requires_confirmation=False,
                reason="L2 (Act+Notify) permits known-contact accept & deck prep",
            )
        return AutonomyDecision(
            allowed=False,
            tier=t,
            domain=dom,
            action=act,
            requires_confirmation=True,
            reason=(
                "L2 (Act+Notify) requires confirmation for unknown-contact or external send actions"
            ),
        )

    # L1 (Stage) without confirmation
    return AutonomyDecision(
        allowed=False,
        tier=t,
        domain=dom,
        action=act,
        requires_confirmation=True,
        reason="L1 (Stage) requires explicit owner confirmation for external actions",
    )


@dataclass
class AutonomyPolicy:
    """Persistent per-domain L0–L3 autonomy configuration."""

    config_path: Path = field(default_factory=lambda: DEFAULT_AUTONOMY_CONFIG)
    default_tier: str = "L1"
    domains: Dict[str, str] = field(default_factory=lambda: dict(DEFAULT_DOMAINS))
    known_contacts: List[str] = field(default_factory=list)

    @classmethod
    def load(
        cls,
        config_path: Optional[Path] = None,
        *,
        default_tier: Optional[str] = None,
    ) -> "AutonomyPolicy":
        path = Path(config_path) if config_path is not None else DEFAULT_AUTONOMY_CONFIG
        policy = cls(config_path=path)
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    policy.default_tier = normalize_tier(raw.get("default_tier"), default="L1")
                    raw_domains = raw.get("domains") or {}
                    if isinstance(raw_domains, dict):
                        merged = dict(DEFAULT_DOMAINS)
                        for k, v in raw_domains.items():
                            merged[str(k).strip().lower()] = normalize_tier(str(v), default=policy.default_tier)
                        policy.domains = merged
                    contacts = raw.get("known_contacts") or []
                    if isinstance(contacts, list):
                        policy.known_contacts = [str(c).strip().lower() for c in contacts if str(c).strip()]
            except (OSError, ValueError, json.JSONDecodeError):
                pass
        if default_tier is not None:
            policy.set_default_tier(default_tier, persist=False)
        return policy

    def save(self) -> Path:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = self.to_dict()
        fd, tmp_name = tempfile.mkstemp(prefix=".exec-autonomy-", dir=str(self.config_path.parent))
        tmp_path = Path(tmp_name)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_path, self.config_path)
        except Exception:
            if tmp_path.exists():
                tmp_path.unlink()
            raise
        return self.config_path

    def tier_for(self, domain: str) -> str:
        dom = (domain or "meetings").strip().lower()
        return self.domains.get(dom, self.default_tier)

    def set_domain_tier(self, domain: str, tier: str, *, persist: bool = True) -> str:
        norm = normalize_tier(tier)
        self.domains[(domain or "meetings").strip().lower()] = norm
        if persist:
            self.save()
        return norm

    def set_default_tier(self, tier: str, *, persist: bool = True) -> str:
        norm = normalize_tier(tier)
        self.default_tier = norm
        for dom in list(self.domains.keys()):
            self.domains[dom] = norm
        if persist:
            self.save()
        return norm

    def is_known_contact(self, sender: str) -> bool:
        s = (sender or "").strip().lower()
        if not s:
            return False
        if s in self.known_contacts:
            return True
        for email in _EMAIL_RE.findall(s):
            if email.lower() in self.known_contacts:
                return True
        return False

    def can_perform(
        self,
        domain: str,
        action: str,
        tier: Optional[str] = None,
        *,
        known_contact: bool = False,
        sender: Optional[str] = None,
        confirmed: bool = False,
    ) -> AutonomyDecision:
        effective_tier = normalize_tier(tier) if tier is not None else self.tier_for(domain)
        is_known = known_contact or (bool(sender) and self.is_known_contact(sender or ""))
        return can_perform(
            domain,
            action,
            effective_tier,
            known_contact=is_known,
            confirmed=confirmed,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "config_path": str(self.config_path),
            "default_tier": self.default_tier,
            "default_label": TIER_LABELS[self.default_tier],
            "domains": dict(self.domains),
            "known_contacts": list(self.known_contacts),
        }
