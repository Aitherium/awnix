#!/usr/bin/python3.11
"""awnix-edition-upgrade -- seamless in-place OS edition upgrade & rollback helper.

Installed at /usr/libexec/awnix/awnix-edition-upgrade (symlinked to
/usr/bin/awnix-edition-upgrade, reachable both as `awnix-edition-upgrade` and
`awnix edition-upgrade`).

Reads canonical /etc/awnix/edition.json (schema v1) and transitions cleanly across
the 4-tier Aither OS ladder with zero reinstall and full user-data preservation:
  homeos   (HearthOS · Hearth)     -> ghcr.io/aitherium/awnix-homeos:stable  ($0 Free Forever)
  aitheros (AitherOS · Workstation)-> ghcr.io/aitherium/awnix:stable         (standard · $29/mo or $249 outright)
  uprizeos (UprizeOS · Hydra Ops)  -> ghcr.io/aitherium/awnix:stable         (professional · $99/mo or $999 outright)
  fairies  (FAIRIES  · AI Cluster) -> ghcr.io/aitherium/awnix-ai:stable      (sovereign · $499/mo or $2,999 outright)

Commercial OS upgrades (aitheros, uprizeos, fairies) fail closed unless a real
Ed25519-verified license entitles the requested tier. Returning to HearthOS is
always unlocked and never deletes user data. This program VERIFIES only: it holds
no private keys and has no signing code.

Usage:
  awnix-edition-upgrade --status [--json]
  awnix-edition-upgrade --target <hearthos|homeos|aitheros|uprizeos|fairies> [--dry-run] [--json]
  awnix-edition-upgrade --target <tier> [--channel stable|beta] [--shell-only] [--reboot] [--json]
  awnix-edition-upgrade --list-verbs
  awnix-edition-upgrade --self-test

Exit codes:
  0  succeeded / planned cleanly
  1  execution or image signature verification failed
  2  usage error, invalid target, untrusted image ref, or entitlement_required
"""

from __future__ import annotations

import argparse
import base64
import datetime as _dt
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

EDITION_SCHEMA = 1
TRUSTED_REGISTRY_PREFIX = "ghcr.io/aitherium/"
SHOP_BASE_URL = "https://aitherium.com/shop"
SIGNIN_CMD = "adk login"
AITHER1_PREFIX = "AITHER1"
MAX_ENVELOPE_BYTES = 16 * 1024
GRACE_PERIOD_DAYS = 30
GRACE_PERIOD_SECONDS = GRACE_PERIOD_DAYS * 86400

# Published Ed25519 public verification roots matching adk.licensing.TRUSTED_LICENSE_PUBLIC_KEYS_HEX.
# Verify-only public keys: no private material ships anywhere in awnix.
ADK_CURRENT_PUBKEY_HEX = (
    "71f4e4da93095b3f1d29a3f01d27358d1398de9f0d5c0d8e3e0cb35199ac6980"
)
ADK_LEGACY_PUBKEY_HEX = (
    "1a468a332d6cfc5378edf7083b6d845bcfdf141fbce28e6dbe521dd6b84e233f"
)
ADK_TRUSTED_PUBKEYS_HEX: Tuple[str, ...] = (
    ADK_CURRENT_PUBKEY_HEX,
    ADK_LEGACY_PUBKEY_HEX,
)
_ED25519_SPKI_PREFIX = b"\x30\x2a\x30\x05\x06\x03\x2b\x65\x70\x03\x21\x00"

CANONICAL_TIERS: Tuple[str, ...] = ("homeos", "aitheros", "uprizeos", "fairies")

TIER_ALIASES: Dict[str, str] = {
    "homeos": "homeos",
    "hearthos": "homeos",
    "hearth-os": "homeos",
    "hearth": "homeos",
    "home": "homeos",
    "family": "homeos",
    "seed": "homeos",
    "aither-hearth": "homeos",
    "aither-hearthos": "homeos",
    "1": "homeos",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "pro": "aitheros",
    "developer": "aitheros",
    "dev": "aitheros",
    "workstation": "aitheros",
    "2": "aitheros",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "uprize": "uprizeos",
    "business": "uprizeos",
    "enterprise": "uprizeos",
    "hydra": "uprizeos",
    "server": "uprizeos",
    "3": "uprizeos",
    "fairies": "fairies",
    "fairiesos": "fairies",
    "fairies.space": "fairies",
    "spatial": "fairies",
    "hpc": "fairies",
    "cluster": "fairies",
    "4": "fairies",
}

TIER_META: Dict[str, Dict[str, Any]] = {
    "homeos": {
        "edition": "homeos",
        "os_tier": "homeos",
        "ui_shell": "hearth",
        "label": "HearthOS",
        "variant": "awnix-homeos",
        "default_image": "ghcr.io/aitherium/awnix-homeos:stable",
        "summary": "Calm family & personal desktop with Hearth and local AitherSearch.",
    },
    "aitheros": {
        "edition": "aitheros",
        "os_tier": "aitheros",
        "ui_shell": "aitheros",
        "label": "AitherOS",
        "variant": "awnix",
        "default_image": "ghcr.io/aitherium/awnix:stable",
        "summary": "Personal AI workstation with OpenCopilot, awcode, and developer tools.",
    },
    "uprizeos": {
        "edition": "uprizeos",
        "os_tier": "uprizeos",
        "ui_shell": "uprizeos",
        "label": "UprizeOS",
        "variant": "awnix",
        "default_image": "ghcr.io/aitherium/awnix:stable",
        "summary": "Hydra business suite, Server Manager, and A2A operations.",
    },
    "fairies": {
        "edition": "fairies",
        "os_tier": "fairies",
        "ui_shell": "fairies",
        "label": "FAIRIES",
        "variant": "awnix-ai",
        "default_image": "ghcr.io/aitherium/awnix-ai:stable",
        "summary": "Full unlocked Neural & Spatial AI cluster suite.",
    },
}

# Canonical OS entitlement ladder: free (0) < standard (1) < professional (2) < sovereign (3)
TIER_REQUIRED_ENTITLEMENT: Dict[str, str] = {
    "homeos": "free",
    "aitheros": "standard",
    "uprizeos": "professional",
    "fairies": "sovereign",
}

ENTITLEMENT_RANK: Dict[str, int] = {
    "free": 0,
    "community": 0,
    "explorer": 0,
    "lite": 0,
    "homeos": 0,
    "hearthos": 0,
    "hearth": 0,
    "standard": 1,
    "developer": 1,
    "builder": 1,
    "starter": 1,
    "entry": 1,
    "aitheros": 1,
    "professional": 2,
    "pro": 2,
    "team": 2,
    "business": 2,
    "uprizeos": 2,
    "sovereign": 3,
    "enterprise": 3,
    "platform": 3,
    "full": 3,
    "pro-reasoning": 3,
    "internal": 3,
    "fairies": 3,
}

RANK_TO_APPLIANCE_TIER: Dict[int, str] = {
    0: "free",
    1: "standard",
    2: "professional",
    3: "sovereign",
}

PACK_ENTITLEMENT_RANK: Dict[str, int] = {
    "os-aitheros": 1,
    "os_aitheros": 1,
    "os_aitheros_monthly": 1,
    "os_aitheros_outright": 1,
    "aitheros": 1,
    "os-uprizeos": 2,
    "os_uprizeos": 2,
    "os_uprizeos_monthly": 2,
    "os_uprizeos_outright": 2,
    "uprizeos": 2,
    "uprizeos_enterprise": 2,
    "uprizeos_enterprise_monthly": 2,
    "os-fairies": 3,
    "os_fairies": 3,
    "os_fairies_monthly": 3,
    "os_fairies_outright": 3,
    "os_fairies_fleet_monthly": 3,
    "fairies": 3,
}

# Canonical owner-approved pricing ladder (monthly + outright + annual renewal)
TIER_PRICING: Dict[str, Dict[str, Any]] = {
    "homeos": {
        "monthly_usd": 0,
        "outright_usd": 0,
        "renewal_yr_usd": 0,
        "unit": "forever",
        "free_forever": True,
        "step_up_credit": True,
        "checkout_url": "https://github.com/Aitherium/awnix/releases/tag/awnix-iso-homeos-2027.01.01",
    },
    "aitheros": {
        "monthly_usd": 29,
        "outright_usd": 249,
        "renewal_yr_usd": 79,
        "unit": "per node",
        "free_forever": False,
        "step_up_credit": True,
        "monthly_sku": "os_aitheros_monthly",
        "outright_sku": "os_aitheros_outright",
        "checkout_url": f"{SHOP_BASE_URL}?sku=os_aitheros_monthly",
        "outright_checkout_url": f"{SHOP_BASE_URL}?sku=os_aitheros_outright",
    },
    "uprizeos": {
        "monthly_usd": 99,
        "outright_usd": 999,
        "renewal_yr_usd": 299,
        "unit": "per node · unlimited seats",
        "free_forever": False,
        "step_up_credit": True,
        "monthly_sku": "os_uprizeos_monthly",
        "outright_sku": "os_uprizeos_outright",
        "checkout_url": f"{SHOP_BASE_URL}?sku=os_uprizeos_monthly",
        "outright_checkout_url": f"{SHOP_BASE_URL}?sku=os_uprizeos_outright",
    },
    "fairies": {
        "monthly_usd": 499,
        "fleet_monthly_usd": 799,
        "outright_usd": 2999,
        "renewal_yr_usd": 799,
        "unit": "up to 4 GPU nodes · $2,999/node outright",
        "free_forever": False,
        "step_up_credit": True,
        "monthly_sku": "os_fairies_monthly",
        "outright_sku": "os_fairies_outright",
        "checkout_url": f"{SHOP_BASE_URL}?sku=os_fairies_monthly",
        "outright_checkout_url": f"{SHOP_BASE_URL}?sku=os_fairies_outright",
    },
}

VERBS: Tuple[str, ...] = (
    "--status",
    "--target",
    "--dry-run",
    "--plan",
    "--channel",
    "--image",
    "--shell-only",
    "--reboot",
    "--no-verify",
    "--json",
    "--self-test",
    "--list-verbs",
)

_SAFE_CHANNEL_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

# Pre-signed throwaway self-test vectors (private half discarded at creation time).
_ST_PUBKEY_HEX = "a4ae81608acb3713807e0722a2ff269b965019fe110187b7288cd28d3375301d"
_ST_PUBKEY_PEM = (
    "-----BEGIN PUBLIC KEY-----\n"
    "MCowBQYDK2VwAyEApK6BYIrLNxOAfgciov8mm5ZQGf4RAYe3KIzSjTN1MB0=\n"
    "-----END PUBLIC KEY-----\n"
)
_ST_TV_ADK_AITHEROS = (
    '{"payload":"eyJleHBpcmVzX2F0IjowLCJpc3N1ZWRfYXQiOjE3MDAwMDAwMDAsInBhY2tzIjpbIm9zLWFpdGhlcm9zIl0sInNrdSI6Im9zX2FpdGhlcm9zX291dHJpZ2h0IiwidGllciI6ImRldmVsb3BlciJ9",'
    '"signature":"51714a6527c04f72c5b9abe92493f4bd5c4c07140222af6b8bf5ade07f468a42f89ac678ce6b3f29c8db71cf298fc5eb83bceacceca23625c1bf2455e44d4b0c"}'
)
_ST_TV_AITHER1_FAIRIES = (
    "AITHER1."
    "eyJlbnRpdGxlbWVudHMiOnsiYXBwbGlhbmNlX3RpZXIiOiJzb3ZlcmVpZ24iLCJpbWFnZXMiOlsiZ2hjci5pby9haXRoZXJpdW0vYXduaXgtYWkiXX0sImV4cCI6IjIwOTktMDEtMDFUMDA6MDA6MDBaIiwibGljX2lkIjoibGljX3NlbGZ0ZXN0X2ZhaXJpZXNfMDEiLCJwYWNrcyI6WyJvcy1mYWlyaWVzIl0sInNrdSI6Im9zX2ZhaXJpZXNfb3V0cmlnaHQiLCJ0aWVyIjoic292ZXJlaWduIn0."
    "00PN6bNzHTZUcjZwfAAyWMYI2BMsFLndoLC0yo8vJ0-72s5Rh5uo8DjGItdmtdQAoRzB3hQo-uHxKtK5ba12Bg"
)
_ST_TV_ADK_EXPIRED = (
    '{"payload":"eyJleHBpcmVzX2F0Ijo5NDY2ODQ4MDAsImlzc3VlZF9hdCI6OTAwMDAwMDAwLCJwYWNrcyI6WyJvcy1mYWlyaWVzIl0sInNrdSI6Im9zX2ZhaXJpZXNfbW9udGhseSIsInRpZXIiOiJzb3ZlcmVpZ24ifQ==",'
    '"signature":"436514ab12390ff94e603692d6c7824fa3036e476990b6f5eb0e37c8a968a51dd5d96474cc77afdfcbb9ed86447acd386b606e526b681f08d245b530534fde0c"}'
)


def normalize_tier(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    key = str(raw).strip().lower()
    return TIER_ALIASES.get(key)


# ── Ed25519 verify-only license plane (ZERO signing code) ────────────────────


def _root_path(rel: str) -> Path:
    root = os.environ.get("AITHEROS_ROOT", "/") or "/"
    return Path(root) / rel.lstrip("/")


def _hex_pubkey_to_pem(pub_hex: str) -> Optional[bytes]:
    cleaned = pub_hex.strip().lower()
    if not _HEX64_RE.match(cleaned) or set(cleaned) <= {"0"}:
        return None
    raw = bytes.fromhex(cleaned)
    spki = _ED25519_SPKI_PREFIX + raw
    b64 = base64.b64encode(spki).decode("ascii")
    return f"-----BEGIN PUBLIC KEY-----\n{b64}\n-----END PUBLIC KEY-----\n".encode("ascii")


def _trusted_pubkey_pems() -> List[bytes]:
    """Return trusted Ed25519 SPKI PEM public keys for offline verification.

    - If ``AITHER_LICENSE_PUBLIC_KEY`` is set, ONLY those key(s) (hex or PEM path/text)
      are trusted (sovereign/self-hosted roots and hermetic tests).
    - If ``AITHEROS_ROOT`` is set to a non-root tree containing
      ``/usr/share/aither/license-pubkey.pem``, ONLY that root PEM is trusted.
    - Otherwise (production host): ``/usr/share/aither/license-pubkey.pem`` plus the
      published ``adk.licensing`` account signing roots (current + legacy).
    """
    pems: List[bytes] = []

    def _add(blob: Optional[bytes]) -> None:
        if not blob:
            return
        norm = blob.strip() + b"\n"
        if b"BEGIN PUBLIC KEY" in norm and norm not in pems:
            pems.append(norm)

    env_keys = (os.environ.get("AITHER_LICENSE_PUBLIC_KEY") or "").strip()
    if env_keys:
        if "BEGIN PUBLIC KEY" in env_keys:
            _add(env_keys.encode("utf-8"))
            return pems
        for token in env_keys.replace(",", " ").split():
            tok = token.strip()
            if not tok:
                continue
            cand = Path(tok).expanduser()
            if _HEX64_RE.match(tok.lower()):
                _add(_hex_pubkey_to_pem(tok))
            elif cand.is_file():
                try:
                    _add(cand.read_bytes())
                except OSError:
                    pass
        return pems

    root_env = (os.environ.get("AITHEROS_ROOT") or "").strip()
    pem_path = _root_path("/usr/share/aither/license-pubkey.pem")
    if pem_path.is_file():
        try:
            _add(pem_path.read_bytes())
        except OSError:
            pass
    if root_env and root_env != "/" and pems:
        return pems

    for pub_hex in ADK_TRUSTED_PUBKEYS_HEX:
        _add(_hex_pubkey_to_pem(pub_hex))
    return pems


def _verify_ed25519_cryptography(pubkey_pem: bytes, data: bytes, sig: bytes) -> Optional[bool]:
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
    except Exception:  # noqa: BLE001
        return None
    try:
        pub = load_pem_public_key(pubkey_pem)
    except Exception:  # noqa: BLE001
        return False
    if not isinstance(pub, Ed25519PublicKey):
        return False
    try:
        pub.verify(sig, data)
        return True
    except InvalidSignature:
        return False


def _verify_ed25519_openssl(pubkey_pem: bytes, data: bytes, sig: bytes) -> Optional[bool]:
    openssl = shutil.which("openssl")
    if not openssl:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="awnix-ed-verify-") as td:
            tdir = Path(td)
            pub_p = tdir / "pub.pem"
            msg_p = tdir / "msg.bin"
            sig_p = tdir / "sig.bin"
            pub_p.write_bytes(pubkey_pem)
            msg_p.write_bytes(data)
            sig_p.write_bytes(sig)
            proc = subprocess.run(
                [
                    openssl,
                    "pkeyutl",
                    "-verify",
                    "-pubin",
                    "-inkey",
                    str(pub_p),
                    "-rawin",
                    "-in",
                    str(msg_p),
                    "-sigfile",
                    str(sig_p),
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
                check=False,
            )
            return proc.returncode == 0 and "Verified Successfully" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return None


def verify_ed25519_signature(
    data: bytes,
    sig: bytes,
    pubkey_pems: Optional[List[bytes]] = None,
) -> bool:
    """Verify a 64-byte Ed25519 signature offline against trusted public keys (fail-closed)."""
    if not data or len(sig) != 64:
        return False
    keys = pubkey_pems if pubkey_pems is not None else _trusted_pubkey_pems()
    if not keys:
        return False
    for pem in keys:
        verdict = _verify_ed25519_cryptography(pem, data, sig)
        if verdict is None:
            verdict = _verify_ed25519_openssl(pem, data, sig)
        if verdict is True:
            return True
    return False


def _verify_hybrid_mldsa_if_required(envelope: Dict[str, Any], payload_bytes: bytes) -> bool:
    """If an envelope declares ML-DSA-65, require the PQ signature to verify too (fail-closed)."""
    alg = str(envelope.get("alg") or "ed25519").strip().lower()
    sig_mldsa = envelope.get("signature_mldsa")
    if not sig_mldsa and "mldsa" not in alg:
        return True
    if not isinstance(sig_mldsa, str) or not sig_mldsa.strip():
        return False
    try:
        from adk import licensing as _adk_lic  # type: ignore

        return bool(_adk_lic._verify_mldsa65_signature(payload_bytes, sig_mldsa))
    except Exception:  # noqa: BLE001
        return False


def _b64url_decode(raw: str) -> bytes:
    return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))


def _parse_expiry_epoch(raw: Any) -> Optional[float]:
    """Parse ISO-8601 string or numeric timestamp into UTC unix epoch; None means no expiry."""
    if raw is None or raw == "" or raw == 0 or raw == 0.0:
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return val if val > 0 else None
    text = str(raw).strip()
    if not text:
        return None
    try:
        num = float(text)
        return num if num > 0 else None
    except ValueError:
        pass
    try:
        iso = text[:-1] + "+00:00" if text.endswith("Z") else text
        dt = _dt.datetime.fromisoformat(iso)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=_dt.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return -1.0  # unparseable non-empty expiry -> fail-closed as expired


def _format_utc_iso(ts: float) -> str:
    return _dt.datetime.fromtimestamp(int(ts), tz=_dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _evaluate_expiry(
    payload: Dict[str, Any], now: Optional[float] = None
) -> Tuple[str, Optional[float]]:
    """Evaluate license expiry against the canonical 30-day calendar grace window.

    Returns ``(state, grace_until_ts)`` where ``state`` is one of:
      - ``"valid"``  : no expiry, or ``now <= exp``
      - ``"grace"``  : ``exp < now <= exp + 30*86400`` (entitled with renewal warning)
      - ``"lapsed"`` : ``now > exp + 30*86400`` or unparseable expiry (fail closed)
    """
    cur = time.time() if now is None else float(now)
    exp_timestamps: List[float] = []
    for key in ("exp", "expires_at"):
        if key not in payload:
            continue
        ts = _parse_expiry_epoch(payload.get(key))
        if ts is None:
            continue
        if ts < 0:
            return "lapsed", None
        exp_timestamps.append(ts)
    if not exp_timestamps:
        return "valid", None
    earliest_exp = min(exp_timestamps)
    if cur <= earliest_exp:
        return "valid", None
    grace_until = earliest_exp + GRACE_PERIOD_SECONDS
    if cur <= grace_until:
        return "grace", grace_until
    return "lapsed", None


def _payload_is_expired(payload: Dict[str, Any], now: Optional[float] = None) -> bool:
    return _evaluate_expiry(payload, now=now)[0] != "valid"


def _payload_is_revoked(payload: Dict[str, Any]) -> bool:
    if payload.get("revoked") is True:
        return True
    st = str(payload.get("state") or payload.get("status") or "").strip().lower()
    return st in ("revoked", "refused")


def verify_license_text(
    text: str,
    *,
    pubkey_pems: Optional[List[bytes]] = None,
    now: Optional[float] = None,
) -> Tuple[str, Optional[Dict[str, Any]]]:
    """Verify an ``AITHER1.*`` or ``adk.licensing`` JSON/base64 license offline.

    Returns ``(state, payload)`` where ``state`` is one of:
      ``"valid"`` | ``"grace"`` | ``"lapsed"`` | ``"revoked"`` | ``"invalid"``
    """
    raw = (text or "").strip().lstrip("\ufeff")
    if not raw or len(raw.encode("utf-8", errors="ignore")) > MAX_ENVELOPE_BYTES:
        return "invalid", None
    if raw.upper().startswith("AITHER_LICENSE_KEY="):
        raw = raw.split("=", 1)[1].strip()
    raw = raw.strip().strip('"').strip("'")

    # Unwrap JSON wrappers holding an AITHER1 string (e.g. {"envelope": "AITHER1..."}).
    envelope_obj: Optional[Dict[str, Any]] = None
    if raw.startswith("{"):
        try:
            parsed = json.loads(raw)
        except ValueError:
            return "invalid", None
        if not isinstance(parsed, dict):
            return "invalid", None
        for k in ("envelope", "license", "license_key"):
            inner = parsed.get(k)
            if isinstance(inner, str) and inner.strip().startswith(f"{AITHER1_PREFIX}."):
                raw = inner.strip()
                break
            if isinstance(inner, dict) and "payload" in inner and "signature" in inner:
                envelope_obj = inner
                break
        else:
            envelope_obj = parsed

    # Case A: AITHER1.<b64url(payload)>.<b64url(sig64)>
    if raw.startswith(f"{AITHER1_PREFIX}."):
        parts = raw.split(".")
        if len(parts) != 3 or parts[0] != AITHER1_PREFIX:
            return "invalid", None
        try:
            payload_bytes = _b64url_decode(parts[1])
            sig = _b64url_decode(parts[2])
        except (ValueError, TypeError):
            return "invalid", None
        if not verify_ed25519_signature(payload_bytes, sig, pubkey_pems):
            return "invalid", None
        try:
            payload = json.loads(payload_bytes.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return "invalid", None
        if not isinstance(payload, dict):
            return "invalid", None
        if _payload_is_revoked(payload):
            return "revoked", payload
        exp_state, _grace_until = _evaluate_expiry(payload, now=now)
        return exp_state, payload

    # Case B: base64-encoded outer adk envelope string
    if envelope_obj is None:
        try:
            decoded = base64.b64decode("".join(raw.split()), validate=True).decode("utf-8")
            parsed = json.loads(decoded)
        except Exception:  # noqa: BLE001
            return "invalid", None
        if isinstance(parsed, dict) and isinstance(parsed.get("license"), dict):
            parsed = parsed["license"]
        if not isinstance(parsed, dict):
            return "invalid", None
        envelope_obj = parsed

    # Case C: {"payload": <b64>, "signature": <hex>} (adk.licensing canonical format)
    p_b64 = envelope_obj.get("payload")
    sig_hex = envelope_obj.get("signature")
    if (
        not isinstance(p_b64, str)
        or not isinstance(sig_hex, str)
        or not p_b64.strip()
        or not sig_hex.strip()
    ):
        return "invalid", None
    try:
        payload_bytes = base64.b64decode(p_b64, validate=True)
        sig = bytes.fromhex(sig_hex.strip())
    except (ValueError, TypeError):
        return "invalid", None
    if not verify_ed25519_signature(payload_bytes, sig, pubkey_pems):
        return "invalid", None
    if not _verify_hybrid_mldsa_if_required(envelope_obj, payload_bytes):
        return "invalid", None
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return "invalid", None
    if not isinstance(payload, dict):
        return "invalid", None
    if _payload_is_revoked(payload):
        return "revoked", payload
    exp_state, _grace_until = _evaluate_expiry(payload, now=now)
    return exp_state, payload


def _extract_grant_rank_and_packs(payload: Dict[str, Any]) -> Tuple[int, List[str]]:
    rank = 0
    packs: List[str] = []

    def _note_tier(raw_t: Any) -> None:
        nonlocal rank
        if not raw_t or isinstance(raw_t, bool):
            return
        k = str(raw_t).strip().lower()
        if k in ENTITLEMENT_RANK:
            rank = max(rank, ENTITLEMENT_RANK[k])

    def _note_pack(raw_p: Any) -> None:
        nonlocal rank
        if not raw_p or isinstance(raw_p, bool):
            return
        p = str(raw_p).strip()
        if not p:
            return
        if p not in packs:
            packs.append(p)
        pl = p.lower()
        if pl in PACK_ENTITLEMENT_RANK:
            rank = max(rank, PACK_ENTITLEMENT_RANK[pl])

    def _note_pack_collection(raw_items: Any) -> None:
        if isinstance(raw_items, (list, tuple, set)):
            for item in raw_items:
                _note_pack(item)
        elif isinstance(raw_items, str):
            _note_pack(raw_items)

    _note_tier(payload.get("tier"))
    _note_pack(payload.get("sku"))
    ent = payload.get("entitlements")
    if isinstance(ent, dict):
        _note_tier(ent.get("appliance_tier"))
        _note_tier(ent.get("pack_tier"))
        # canonical.build_payload() sets entitlements.packs = True (bool capability flag),
        # while appliance status.json sets entitlements.packs = [pack_ids...]. Handle both safely.
        _note_pack_collection(ent.get("packs"))
    elif isinstance(ent, (list, tuple, set)):
        _note_pack_collection(ent)
    _note_pack_collection(payload.get("packs"))
    return rank, packs


def _account_license_file() -> Path:
    env_f = (os.environ.get("AITHER_LICENSE_FILE") or "").strip()
    if env_f:
        return Path(env_f).expanduser()
    return Path.home() / ".aither" / "license.json"


def _offline_licenses_dir() -> Path:
    env_d = (os.environ.get("AITHER_LICENSES_DIR") or "").strip()
    if env_d:
        return Path(env_d).expanduser()
    return _account_license_file().parent / "licenses"


def resolve_license_status(now: Optional[float] = None) -> Dict[str, Any]:
    """Resolve active OS entitlements offline across appliance + user license stores.

    Enforces the canonical 30-day calendar renewal grace window (GRACE_PERIOD_SECONDS):
      - ``now <= exp`` (or perpetual): ``license_state="valid"``, entitled, no warning
      - ``exp < now <= exp + 30d``: ``license_state="grace"``, entitled with renewal warning
      - ``now > exp + 30d``: ``license_state="lapsed"``, fail closed on paid tiers
      - ``revoked`` / ``refused``: immediate fail closed, NEVER receives grace

    Sources (unioned; highest verified entitlement rank wins; fail-closed on errors):
      1. ``/var/lib/aither/license/status.json`` (written by ``aitheros`` CLI)
      2. ``/etc/aither/appliance.lic`` (verified directly via Ed25519 unless status is revoked/refused)
      3. ``~/.aither/license.json`` (verified via Ed25519)
      4. ``~/.aither/licenses/*.json`` (verified via Ed25519)
    """
    cur = time.time() if now is None else float(now)
    pubkeys = _trusted_pubkey_pems()
    valid_best_rank = 0
    valid_best_source = "none"
    grace_best_rank = 0
    grace_best_source = "none"
    grace_best_until: Optional[float] = None
    all_packs: List[str] = []
    verified_sources: List[str] = []
    observed_states: List[str] = []
    appliance_revoked = False

    def _record_grant(
        source: str,
        payload: Dict[str, Any],
        grant_state: str,
        grace_until: Optional[float] = None,
    ) -> None:
        nonlocal valid_best_rank, valid_best_source
        nonlocal grace_best_rank, grace_best_source, grace_best_until
        r, pks = _extract_grant_rank_and_packs(payload)
        if source not in verified_sources:
            verified_sources.append(source)
        for pk in pks:
            if pk not in all_packs:
                all_packs.append(pk)
        if grant_state == "valid":
            if r > valid_best_rank or valid_best_source == "none":
                valid_best_rank = r
                valid_best_source = source
        else:
            if r > grace_best_rank or grace_best_source == "none":
                grace_best_rank = r
                grace_best_source = source
                grace_best_until = grace_until
            elif r == grace_best_rank and grace_until is not None:
                grace_best_until = max(grace_best_until or grace_until, grace_until)

    # 1. /var/lib/aither/license/status.json (catch PermissionError/OSError cleanly — dir is 0750 root:aitherd)
    status_env = (os.environ.get("AWNIX_LICENSE_STATUS_FILE") or "").strip()
    status_path = Path(status_env) if status_env else _root_path("/var/lib/aither/license/status.json")
    try:
        if status_path.is_file():
            doc = json.loads(status_path.read_text(encoding="utf-8", errors="replace"))
            if isinstance(doc, dict):
                st = str(doc.get("state") or "").strip().lower()
                if st in ("revoked", "refused"):
                    appliance_revoked = True
                    observed_states.append(st)
                elif st == "valid":
                    exp_state, grace_until = _evaluate_expiry(doc, now=cur)
                    if exp_state == "valid":
                        _record_grant("appliance-status", doc, "valid")
                    elif exp_state == "grace":
                        _record_grant("appliance-status", doc, "grace", grace_until)
                    else:
                        observed_states.append("lapsed")
                elif st == "grace":
                    g_ts = _parse_expiry_epoch(doc.get("grace_until_ts") or doc.get("grace_until"))
                    if g_ts is not None:
                        if g_ts >= 0 and cur <= g_ts:
                            _record_grant("appliance-status", doc, "grace", g_ts)
                        else:
                            observed_states.append("lapsed")
                    else:
                        exp_state, grace_until = _evaluate_expiry(doc, now=cur)
                        if exp_state == "grace":
                            _record_grant("appliance-status", doc, "grace", grace_until)
                        elif exp_state == "valid":
                            _record_grant("appliance-status", doc, "valid")
                        else:
                            observed_states.append("lapsed")
                elif st == "lapsed":
                    observed_states.append("lapsed")
                elif st == "expired":
                    if any(k in doc for k in ("exp", "expires_at")):
                        exp_state, grace_until = _evaluate_expiry(doc, now=cur)
                        if exp_state == "grace":
                            _record_grant("appliance-status", doc, "grace", grace_until)
                        else:
                            observed_states.append("lapsed")
                    else:
                        observed_states.append("lapsed")
                elif st in ("invalid", "offline"):
                    observed_states.append(st)
    except (OSError, ValueError):
        pass

    # 2. /etc/aither/appliance.lic (direct Ed25519 verify when not explicitly revoked/refused)
    if not appliance_revoked:
        lic_path = _root_path("/etc/aither/appliance.lic")
        try:
            if lic_path.is_file():
                state, payload = verify_license_text(
                    lic_path.read_text(encoding="utf-8", errors="replace"),
                    pubkey_pems=pubkeys,
                    now=cur,
                )
                if state == "valid" and payload is not None:
                    _record_grant("appliance-lic", payload, "valid")
                elif state == "grace" and payload is not None:
                    _exp_st, grace_until = _evaluate_expiry(payload, now=cur)
                    _record_grant("appliance-lic", payload, "grace", grace_until)
                else:
                    observed_states.append(state)
        except OSError:
            pass

    # 3. ~/.aither/license.json (Ed25519 verified)
    acct_path = _account_license_file()
    try:
        if acct_path.is_file():
            txt = acct_path.read_text(encoding="utf-8", errors="replace").strip()
            if txt:
                state, payload = verify_license_text(txt, pubkey_pems=pubkeys, now=cur)
                if state == "valid" and payload is not None:
                    _record_grant("account-license", payload, "valid")
                elif state == "grace" and payload is not None:
                    _exp_st, grace_until = _evaluate_expiry(payload, now=cur)
                    _record_grant("account-license", payload, "grace", grace_until)
                else:
                    observed_states.append(state)
    except OSError:
        pass

    # 4. ~/.aither/licenses/*.json (Ed25519 verified; one bad file never hides valid siblings)
    ldir = _offline_licenses_dir()
    try:
        candidates = sorted(ldir.glob("*.json")) if ldir.is_dir() else []
    except OSError:
        candidates = []
    for cand in candidates:
        try:
            txt = cand.read_text(encoding="utf-8", errors="replace").strip()
            if not txt:
                continue
            state, payload = verify_license_text(txt, pubkey_pems=pubkeys, now=cur)
            if state == "valid" and payload is not None:
                _record_grant("offline-license", payload, "valid")
            elif state == "grace" and payload is not None:
                _exp_st, grace_until = _evaluate_expiry(payload, now=cur)
                _record_grant("offline-license", payload, "grace", grace_until)
            else:
                observed_states.append(state)
        except OSError:
            continue

    grace_active = False
    grace_warning = False
    grace_until_str: Optional[str] = None
    grace_until_ts_int: Optional[int] = None
    grace_days_remaining = 0
    grace_message = ""

    if grace_best_source != "none" and (
        valid_best_source == "none" or grace_best_rank > valid_best_rank
    ):
        best_rank = grace_best_rank
        best_source = grace_best_source
        lic_state = "grace"
        grace_active = True
        grace_warning = True
        if grace_best_until is not None:
            grace_until_ts_int = int(grace_best_until)
            grace_until_str = _format_utc_iso(grace_until_ts_int)
            grace_days_remaining = max(
                1,
                min(GRACE_PERIOD_DAYS, int(math.ceil((grace_until_ts_int - cur) / 86400.0))),
            )
            day_word = "day" if grace_days_remaining == 1 else "days"
            tier_label = RANK_TO_APPLIANCE_TIER.get(best_rank, "commercial")
            grace_message = (
                f"Your {tier_label} license expired; {grace_days_remaining} {day_word} remaining "
                f"in the 30-day renewal grace period (until {grace_until_str}). "
                f"Renew at {SHOP_BASE_URL} or sign in with `{SIGNIN_CMD}`."
            )
    elif valid_best_source != "none":
        best_rank = valid_best_rank
        best_source = valid_best_source
        lic_state = "valid"
    else:
        best_rank = 0
        best_source = "none"
        lic_state = "unlicensed"
        for sev in ("revoked", "refused", "lapsed", "invalid", "offline"):
            if sev in observed_states:
                lic_state = sev
                break

    active_tier = RANK_TO_APPLIANCE_TIER.get(best_rank, "free")
    entitled_tiers = [
        t
        for t in CANONICAL_TIERS
        if t == "homeos" or best_rank >= ENTITLEMENT_RANK[TIER_REQUIRED_ENTITLEMENT[t]]
    ]
    return {
        "license_state": lic_state,
        "license_source": best_source,
        "verified_sources": verified_sources,
        "active_license_tier": active_tier,
        "rank": best_rank,
        "packs": sorted(all_packs),
        "entitled_tiers": entitled_tiers,
        "grace_active": grace_active,
        "grace_warning": grace_warning,
        "grace_until": grace_until_str,
        "grace_until_ts": grace_until_ts_int,
        "grace_days_remaining": grace_days_remaining,
        "grace_message": grace_message,
    }


def is_tier_entitled(target: str, license_info: Dict[str, Any]) -> bool:
    """HearthOS is always unlocked; paid tiers require a verified entitlement rank."""
    if target == "homeos":
        return True
    req = TIER_REQUIRED_ENTITLEMENT.get(target, "sovereign")
    req_rank = ENTITLEMENT_RANK.get(req, 3)
    return int(license_info.get("rank", 0)) >= req_rank


def _edition_paths() -> Tuple[Path, ...]:
    env_p = (os.environ.get("AWNIX_EDITION_FILE") or "").strip()
    if env_p:
        return (Path(env_p),)
    return (
        Path("/etc/awnix/edition.json"),
        Path("/usr/share/awnix/edition.json"),
    )


def _state_file_path() -> Path:
    env_dir = (os.environ.get("AWNIX_STATE_DIR") or "").strip()
    if env_dir:
        return Path(env_dir) / "edition-upgrade-state.json"
    sys_dir = Path("/var/lib/awnix")
    try:
        if os.geteuid() == 0:
            return sys_dir / "edition-upgrade-state.json"
    except AttributeError:
        pass
    xdg_state = Path(os.environ.get("XDG_STATE_HOME") or (Path.home() / ".local" / "state"))
    return xdg_state / "awnix" / "edition-upgrade-state.json"


def _read_kv(path: Path, key: str) -> str:
    if not path.is_file():
        return ""
    try:
        val = ""
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if not s or s.startswith("#") or "=" not in s:
                continue
            k, _, v = s.partition("=")
            if k.strip() == key:
                val = v.strip().strip('"').strip("'")
        return val
    except OSError:
        return ""


def _default_channel(edition_doc: Dict[str, Any]) -> str:
    conf = Path(os.environ.get("AWNIX_UPDATE_CONF") or "/etc/awnix/update.conf")
    ch = _read_kv(conf, "CHANNEL")
    if ch and _SAFE_CHANNEL_RE.match(ch):
        return ch
    doc_ch = str(edition_doc.get("default_channel") or "stable").strip()
    return doc_ch if _SAFE_CHANNEL_RE.match(doc_ch) else "stable"


def read_edition(edition_path: Optional[Path] = None) -> Dict[str, Any]:
    """Read /etc/awnix/edition.json (or vendor fallback) and normalize schema v1 fields."""
    candidates = (edition_path,) if edition_path is not None else _edition_paths()
    raw: Dict[str, Any] = {}
    source_path = ""
    for cand in candidates:
        if cand.is_file():
            try:
                loaded = json.loads(cand.read_text(encoding="utf-8", errors="replace"))
                if isinstance(loaded, dict):
                    raw = loaded
                    source_path = str(cand)
                    break
            except (OSError, ValueError):
                continue

    tier = (
        normalize_tier(raw.get("edition"))
        or normalize_tier(raw.get("os_tier"))
        or "aitheros"
    )
    meta = TIER_META[tier]

    upgrade_images: Dict[str, str] = {
        k: v["default_image"] for k, v in TIER_META.items()
    }
    raw_imgs = raw.get("upgrade_images")
    if isinstance(raw_imgs, dict):
        for k, v in raw_imgs.items():
            nk = normalize_tier(k)
            if nk and isinstance(v, str) and v.strip():
                upgrade_images[nk] = v.strip()

    raw_targets = raw.get("upgrade_targets")
    if isinstance(raw_targets, list) and raw_targets:
        targets = []
        for t in raw_targets:
            nt = normalize_tier(str(t))
            if nt and nt not in targets:
                targets.append(nt)
    else:
        targets = [t for t in CANONICAL_TIERS if t != tier] or list(CANONICAL_TIERS)

    bootc_image = str(raw.get("bootc_image") or upgrade_images[tier]).strip()
    return {
        "schema": int(raw.get("schema") or EDITION_SCHEMA),
        "edition": tier,
        "os_tier": normalize_tier(raw.get("os_tier")) or tier,
        "ui_shell": str(raw.get("ui_shell") or meta["ui_shell"]).strip(),
        "label": str(raw.get("label") or meta["label"]).strip(),
        "variant": str(raw.get("variant") or meta["variant"]).strip(),
        "bootc_image": bootc_image,
        "upgradable": bool(raw.get("upgradable", True)),
        "upgrade_targets": targets,
        "upgrade_images": upgrade_images,
        "upgrade_helper": str(raw.get("upgrade_helper") or "awnix-edition-upgrade").strip(),
        "default_channel": str(raw.get("default_channel") or "stable").strip(),
        "source_path": source_path,
    }


def _strip_tag_or_digest(image_ref: str) -> str:
    ref = image_ref.strip()
    if "@" in ref:
        return ref.split("@", 1)[0]
    last_slash = ref.rfind("/")
    last_colon = ref.rfind(":")
    if last_colon > last_slash:
        return ref[:last_colon]
    return ref


def apply_channel(image_ref: str, channel: Optional[str]) -> str:
    ref = image_ref.strip()
    if not channel or "@" in ref:
        return ref
    repo = _strip_tag_or_digest(ref)
    return f"{repo}:{channel}"


def is_trusted_image_ref(image_ref: str) -> bool:
    ref = image_ref.strip()
    if not ref or any(ch.isspace() for ch in ref):
        return False
    return ref.startswith(TRUSTED_REGISTRY_PREFIX)


def normalize_remote_image_ref(image_ref: str, fallback: str = "") -> str:
    """Normalize build-host ``localhost/<name>[:tag]`` refs to canonical ``ghcr.io/aitherium/*``."""
    ref = (image_ref or "").strip()
    if not ref:
        return fallback
    stripped = ref[len("docker://") :] if ref.startswith("docker://") else ref
    if stripped.startswith("localhost/"):
        if fallback and is_trusted_image_ref(fallback):
            return fallback
        local_name = stripped[len("localhost/") :].split("@", 1)[0].split(":", 1)[0]
        if local_name in ("awnix-base", "awnix"):
            local_name = "awnix"
        elif local_name == "awnix-runner-ai":
            local_name = "awnix-ai"
        return f"{TRUSTED_REGISTRY_PREFIX}{local_name}:stable"
    return ref


def _lookup_signer(repo: str) -> str:
    for env_key, default_path in (
        ("AWNIX_SIGNERS_EXTRA", "/etc/awnix/signers.conf"),
        ("AWNIX_SIGNERS", "/usr/share/awnix/signers.conf"),
    ):
        p = Path(os.environ.get(env_key) or default_path)
        if not p.is_file():
            continue
        try:
            for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[0] == repo:
                    return parts[1].strip()
        except OSError:
            continue
    return ""


def probe_bootc_image() -> Tuple[bool, str, str]:
    """Return (bootc_present, booted_image, staged_image)."""
    bootc_bin = os.environ.get("AWNIX_BOOTC") or shutil.which("bootc") or ""
    if not bootc_bin:
        return False, "", ""
    try:
        proc = subprocess.run(
            [bootc_bin, "status", "--json"],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode != 0 or not proc.stdout.strip():
            return True, "", ""
        doc = json.loads(proc.stdout)
        status = doc.get("status") if isinstance(doc, dict) else {}
        if not isinstance(status, dict):
            return True, "", ""

        def _extract_img(slot: Any) -> str:
            if not isinstance(slot, dict):
                return ""
            img = slot.get("image")
            if isinstance(img, dict):
                inner = img.get("image")
                if isinstance(inner, dict):
                    return str(inner.get("image") or "").strip()
                if isinstance(inner, str):
                    return inner.strip()
            return ""

        return True, _extract_img(status.get("booted")), _extract_img(status.get("staged"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return True, "", ""


def _resolve_and_verify_digest(
    image_ref: str, *, allow_unverified: bool
) -> Tuple[bool, str, str]:
    """Resolve image_ref to digest and verify keyless cosign signature if tooling is present.

    Returns (ok, ref_to_stage, note).
    """
    repo = _strip_tag_or_digest(image_ref)
    if "@" in image_ref:
        digest = image_ref.split("@", 1)[1].strip()
        if not _DIGEST_RE.match(digest):
            return False, image_ref, f"invalid digest format in {image_ref}"
        resolved_ref = image_ref
    else:
        skopeo_bin = os.environ.get("AWNIX_SKOPEO") or shutil.which("skopeo") or ""
        if not skopeo_bin:
            if allow_unverified:
                return True, image_ref, "skopeo absent; staging tag ref (--no-verify)"
            return True, image_ref, "skopeo absent; delegating verification to container policy"
        proc = subprocess.run(
            [skopeo_bin, "inspect", "--format", "{{.Digest}}", f"docker://{image_ref}"],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        digest = (proc.stdout or "").strip()
        if proc.returncode != 0 or not _DIGEST_RE.match(digest):
            if allow_unverified:
                return True, image_ref, "could not resolve digest; continuing (--no-verify)"
            err = (proc.stderr or proc.stdout or "skopeo inspect failed").strip()[:200]
            return False, image_ref, f"could not resolve digest for {image_ref}: {err}"
        resolved_ref = f"{repo}@{digest}"

    if allow_unverified:
        return True, resolved_ref, "image signature check skipped (--no-verify)"

    signer = _lookup_signer(repo)
    sign_script = Path(
        os.environ.get("AWNIX_SIGN_SCRIPT") or "/usr/libexec/awnix/sign-awnix-image.sh"
    )
    if signer and sign_script.is_file():
        vproc = subprocess.run(
            ["bash", str(sign_script), "verify", resolved_ref, signer],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if vproc.returncode != 0:
            err = (vproc.stderr or vproc.stdout or "cosign verify failed").strip()[:200]
            return False, resolved_ref, f"signature verification refused {resolved_ref}: {err}"
        return True, resolved_ref, f"verified signature for {resolved_ref}"

    return True, resolved_ref, "verified digest resolved (no external signer script configured)"


def _atomic_write_json(path: Path, payload: Dict[str, Any], mode: int = 0o644) -> Optional[str]:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.parent / f".{path.name}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        os.chmod(tmp, mode)
        os.replace(tmp, path)
        return None
    except OSError as exc:
        return str(exc)


def _read_state_receipt() -> Dict[str, Any]:
    p = _state_file_path()
    if not p.is_file():
        return {}
    try:
        d = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def build_status_payload(now: Optional[float] = None) -> Dict[str, Any]:
    ed = read_edition()
    bootc_present, raw_booted_img, raw_staged_img = probe_bootc_image()
    booted_img = normalize_remote_image_ref(raw_booted_img, ed["bootc_image"]) if raw_booted_img else ""
    staged_img = normalize_remote_image_ref(raw_staged_img, ed["bootc_image"]) if raw_staged_img else ""
    receipt = _read_state_receipt()
    lic = resolve_license_status(now=now)
    pricing_map = {t: dict(TIER_PRICING[t]) for t in CANONICAL_TIERS}
    tier_entitlements = {
        t: {
            "required_tier": TIER_REQUIRED_ENTITLEMENT[t],
            "entitled": is_tier_entitled(t, lic),
            "pricing": dict(TIER_PRICING[t]),
        }
        for t in CANONICAL_TIERS
    }
    return {
        "ok": True,
        "action": "status",
        "schema": EDITION_SCHEMA,
        "edition": ed["edition"],
        "os_tier": ed["os_tier"],
        "ui_shell": ed["ui_shell"],
        "label": ed["label"],
        "variant": ed["variant"],
        "bootc_image": ed["bootc_image"],
        "bootc_present": bootc_present,
        "booted_image": booted_img,
        "staged_image": staged_img,
        "upgradable": ed["upgradable"],
        "upgrade_targets": ed["upgrade_targets"],
        "upgrade_images": ed["upgrade_images"],
        "upgrade_helper": ed["upgrade_helper"],
        "default_channel": _default_channel(ed),
        "reversible": True,
        "rollback_target": "homeos",
        "last_transition": receipt or None,
        "license_state": lic["license_state"],
        "license_source": lic["license_source"],
        "active_license_tier": lic["active_license_tier"],
        "entitled_tiers": lic["entitled_tiers"],
        "packs": lic["packs"],
        "grace_active": lic["grace_active"],
        "grace_warning": lic["grace_warning"],
        "grace_until": lic["grace_until"],
        "grace_until_ts": lic["grace_until_ts"],
        "grace_days_remaining": lic["grace_days_remaining"],
        "grace_message": lic["grace_message"],
        "pricing": pricing_map,
        "tier_entitlements": tier_entitlements,
        "checkout_url": SHOP_BASE_URL,
        "signin_cmd": SIGNIN_CMD,
    }


def run_upgrade(
    *,
    target_raw: str,
    dry_run: bool = False,
    channel: Optional[str] = None,
    image_override: Optional[str] = None,
    shell_only: bool = False,
    reboot: bool = False,
    no_verify: bool = False,
    now: Optional[float] = None,
) -> Tuple[int, Dict[str, Any]]:
    target = normalize_tier(target_raw)
    if target is None:
        return 2, {
            "ok": False,
            "action": "upgrade",
            "error": f"invalid target tier {target_raw!r}; expected one of: {', '.join(CANONICAL_TIERS)}",
            "valid_targets": list(CANONICAL_TIERS),
        }

    if channel is not None and not _SAFE_CHANNEL_RE.match(channel):
        return 2, {
            "ok": False,
            "action": "upgrade",
            "error": f"invalid channel {channel!r}",
        }

    ed = read_edition()
    from_edition = ed["edition"]
    meta = TIER_META[target]
    raw_target_image = (image_override or ed["upgrade_images"].get(target) or meta["default_image"]).strip()
    eff_channel = channel or (None if image_override else _default_channel(ed))
    target_image = apply_channel(raw_target_image, eff_channel) if not image_override else raw_target_image

    if not is_trusted_image_ref(target_image):
        return 2, {
            "ok": False,
            "action": "upgrade",
            "from_edition": from_edition,
            "target_tier": target,
            "target_os_tier": target,
            "target_image": target_image,
            "error": f"refusing untrusted image ref {target_image!r}; must live under {TRUSTED_REGISTRY_PREFIX}",
        }

    lic = resolve_license_status(now=now)
    entitled = is_tier_entitled(target, lic)
    required_tier = TIER_REQUIRED_ENTITLEMENT[target]
    pricing = dict(TIER_PRICING[target])
    checkout_url = str(pricing.get("checkout_url") or SHOP_BASE_URL)

    bootc_present, raw_booted_img, _raw_staged_img = probe_bootc_image()
    booted_img = normalize_remote_image_ref(raw_booted_img, ed["bootc_image"]) if raw_booted_img else ""
    current_repo = _strip_tag_or_digest(booted_img or ed["bootc_image"])
    target_repo = _strip_tag_or_digest(target_image)
    needs_bootc_rebase = (not shell_only) and (current_repo != target_repo)

    # Commercial OS tiers fail closed on real execution (including --shell-only) without a verified license.
    if not dry_run and not entitled:
        price_summary = (
            f"${pricing['monthly_usd']}/mo or ${pricing['outright_usd']:,} outright"
            if not pricing.get("free_forever")
            else "$0 Free Forever"
        )
        if lic["license_state"] == "lapsed":
            lock_msg = (
                f"{meta['label']} license has lapsed past its 30-day renewal grace period ({price_summary}). "
                f"Renew at {checkout_url} or sign in with `{SIGNIN_CMD}`."
            )
        elif lic["license_state"] in ("revoked", "refused"):
            lock_msg = (
                f"{meta['label']} license is {lic['license_state']} (no grace period applies). "
                f"Purchase a valid license at {checkout_url} or sign in with `{SIGNIN_CMD}`."
            )
        else:
            lock_msg = (
                f"{meta['label']} requires a verified {required_tier} license ({price_summary}). "
                f"Purchase at {checkout_url} or sign in with `{SIGNIN_CMD}`."
            )
        return 2, {
            "ok": False,
            "action": "upgrade",
            "error": "entitlement_required",
            "entitlement_required": True,
            "entitled": False,
            "from_edition": from_edition,
            "target_tier": target,
            "target_os_tier": target,
            "target_shell": meta["ui_shell"],
            "target_label": meta["label"],
            "target_image": target_image,
            "required_tier": required_tier,
            "license_state": lic["license_state"],
            "license_source": lic["license_source"],
            "active_license_tier": lic["active_license_tier"],
            "grace_active": lic["grace_active"],
            "grace_warning": lic["grace_warning"],
            "grace_until": lic["grace_until"],
            "grace_until_ts": lic["grace_until_ts"],
            "grace_days_remaining": lic["grace_days_remaining"],
            "grace_message": lic["grace_message"],
            "pricing": pricing,
            "checkout_url": checkout_url,
            "shop_url": SHOP_BASE_URL,
            "signin_cmd": SIGNIN_CMD,
            "dry_run": False,
            "shell_only": shell_only,
            "bootc_staged": False,
            "reboot_required": False,
            "reversible": True,
            "rollback_target": "homeos",
            "message": lock_msg,
        }

    result: Dict[str, Any] = {
        "ok": True,
        "action": "plan" if dry_run else ("rollback" if target == "homeos" and from_edition != "homeos" else "upgrade"),
        "from_edition": from_edition,
        "target_tier": target,
        "target_os_tier": target,
        "target_shell": meta["ui_shell"],
        "target_label": meta["label"],
        "target_image": target_image,
        "current_image": booted_img or ed["bootc_image"],
        "bootc_present": bootc_present,
        "needs_bootc_rebase": needs_bootc_rebase,
        "bootc_staged": False,
        "reboot_required": False,
        "dry_run": dry_run,
        "shell_only": shell_only,
        "reversible": True,
        "rollback_target": "homeos",
        "staged_ref": "",
        "entitled": entitled,
        "entitlement_required": not entitled,
        "required_tier": required_tier,
        "license_state": lic["license_state"],
        "license_source": lic["license_source"],
        "active_license_tier": lic["active_license_tier"],
        "grace_active": lic["grace_active"],
        "grace_warning": lic["grace_warning"],
        "grace_until": lic["grace_until"],
        "grace_until_ts": lic["grace_until_ts"],
        "grace_days_remaining": lic["grace_days_remaining"],
        "grace_message": lic["grace_message"],
        "pricing": pricing,
        "checkout_url": checkout_url,
        "shop_url": SHOP_BASE_URL,
        "signin_cmd": SIGNIN_CMD,
        "steps": [],
        "message": "",
        "error": "",
    }

    if dry_run:
        steps: List[str] = []
        if not entitled:
            steps.append(
                f"License required: {meta['label']} ({required_tier} tier — "
                f"${pricing['monthly_usd']}/mo or ${pricing['outright_usd']:,} outright; "
                f"buy at {checkout_url} or run `{SIGNIN_CMD}`)"
            )
        elif lic["grace_warning"] and lic["grace_message"] and target != "homeos":
            steps.append(f"Renewal warning: {lic['grace_message']}")
        steps.append(f"Unlock {meta['label']} shell ({meta['ui_shell']}) while preserving all user data")
        if needs_bootc_rebase:
            steps.append(f"Verify and stage bootc OS rebase to {target_image}")
            steps.append("Prompt for optional reboot to activate new OS packages")
        else:
            steps.append("No OS-layer bootc rebase required; shell activates immediately")
        result["steps"] = steps
        suffix = (
            f" (bootc rebase to {target_image})" if needs_bootc_rebase else " (instant shell switch)"
        )
        if not entitled:
            result["message"] = (
                f"Plan {from_edition} -> {target}{suffix}; license required before applying "
                f"({required_tier} tier: {checkout_url})."
            )
        elif lic["grace_warning"] and target != "homeos":
            result["message"] = (
                f"Ready to transition {from_edition} -> {target}{suffix} "
                f"(30-day renewal grace active: {lic['grace_days_remaining']}d remaining until {lic['grace_until']})"
            )
        else:
            result["message"] = f"Ready to transition {from_edition} -> {target}{suffix}"
        return 0, result

    now_iso = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    if needs_bootc_rebase and bootc_present:
        bootc_bin = os.environ.get("AWNIX_BOOTC") or shutil.which("bootc") or "bootc"
        is_root = True
        try:
            is_root = os.geteuid() == 0 or bool(os.environ.get("AWNIX_BOOTC"))
        except AttributeError:
            is_root = True

        if not is_root:
            result["steps"] = [
                f"Shell unlocked for {meta['label']} ({meta['ui_shell']})",
                f"OS-layer rebase to {target_image} requires root privileges: run `sudo awnix-edition-upgrade --target {target}`",
            ]
            result["message"] = (
                f"Unlocked {meta['label']} shell immediately; run `sudo awnix-edition-upgrade --target {target}` to stage OS packages."
            )
        else:
            ok_v, stage_ref, note = _resolve_and_verify_digest(
                target_image, allow_unverified=no_verify
            )
            result["steps"].append(note)
            if not ok_v:
                result["ok"] = False
                result["error"] = note
                result["message"] = note
                return 1, result

            proc = subprocess.run(
                [bootc_bin, "switch", "--quiet", stage_ref],
                capture_output=True,
                text=True,
                timeout=600,
                check=False,
            )
            if proc.returncode != 0:
                err = (proc.stderr or proc.stdout or f"bootc switch exited {proc.returncode}").strip()[:300]
                result["ok"] = False
                result["error"] = err
                result["message"] = f"bootc switch failed: {err}"
                return 1, result

            result["bootc_staged"] = True
            result["staged_ref"] = stage_ref
            result["reboot_required"] = True
            result["steps"].append(f"Staged bootc deployment {stage_ref}")
            result["message"] = (
                f"Staged {meta['label']} OS image ({stage_ref}). Desktop shell unlocks now; reboot when ready to finish OS package rebase."
            )
    else:
        reason = "shell-only requested" if shell_only else (
            "bootc not present on host" if not bootc_present else "target uses current OS image"
        )
        result["steps"].append(f"No bootc rebase staged ({reason}); desktop shell unlocks immediately")
        result["message"] = f"Ready for {meta['label']} ({meta['ui_shell']}) without OS reboot."

    if lic["grace_warning"] and lic["grace_message"] and target != "homeos":
        result["steps"].append(f"Renewal warning: {lic['grace_message']}")

    receipt = {
        "schema": EDITION_SCHEMA,
        "updated_at": now_iso,
        "from_edition": from_edition,
        "target_tier": target,
        "target_shell": meta["ui_shell"],
        "target_image": target_image,
        "staged_ref": result["staged_ref"],
        "bootc_staged": result["bootc_staged"],
        "reboot_required": result["reboot_required"],
        "reversible": True,
        "rollback_target": "homeos",
        "license_state": lic["license_state"],
        "license_source": lic["license_source"],
        "grace_active": lic["grace_active"],
        "grace_until": lic["grace_until"],
        "grace_days_remaining": lic["grace_days_remaining"],
    }
    write_err = _atomic_write_json(_state_file_path(), receipt, mode=0o644)
    if write_err:
        result["steps"].append(f"warning: could not write state receipt: {write_err}")

    if reboot and result["bootc_staged"]:
        systemctl_bin = os.environ.get("AWNIX_SYSTEMCTL") or shutil.which("systemctl") or ""
        if systemctl_bin:
            subprocess.run([systemctl_bin, "reboot"], check=False, timeout=15)
            result["steps"].append("Triggered systemctl reboot")

    return 0, result


def self_test() -> int:
    fails = 0

    def chk(cond: bool, label: str) -> None:
        nonlocal fails
        print(f"  {'ok  ' if cond else 'FAIL'} {label}")
        if not cond:
            fails += 1

    # Verify throwaway test vectors NEVER verify against real production roots.
    prod_pems = [p for h in ADK_TRUSTED_PUBKEYS_HEX for p in [_hex_pubkey_to_pem(h)] if p]
    chk(
        verify_license_text(_ST_TV_ADK_AITHEROS, pubkey_pems=prod_pems)[0] == "invalid",
        "throwaway adk test vector does NOT verify against production roots",
    )
    chk(
        verify_license_text(_ST_TV_AITHER1_FAIRIES, pubkey_pems=prod_pems)[0] == "invalid",
        "throwaway AITHER1 test vector does NOT verify against production roots",
    )
    # Canonical adk/ACTA payloads carry entitlements.packs = True (bool capability flag).
    c_rank, c_packs = _extract_grant_rank_and_packs(
        {"tier": "sovereign", "entitlements": {"packs": True, "fleet": True}, "packs": ["os-fairies", True]}
    )
    chk(
        c_rank == 3 and c_packs == ["os-fairies"],
        "canonical entitlements.packs=True bool capability flag parses cleanly without TypeError",
    )

    with tempfile.TemporaryDirectory(prefix="awnix-ed-st-") as td:
        tdir = Path(td)
        fake_root = tdir / "root"
        (fake_root / "usr" / "share" / "aither").mkdir(parents=True, exist_ok=True)
        (fake_root / "usr" / "share" / "aither" / "license-pubkey.pem").write_text(
            _ST_PUBKEY_PEM, encoding="utf-8"
        )
        ed_file = tdir / "edition.json"
        ed_file.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "edition": "homeos",
                    "os_tier": "homeos",
                    "ui_shell": "hearth",
                    "label": "HearthOS",
                    "variant": "awnix-homeos",
                    "bootc_image": "ghcr.io/aitherium/awnix-homeos:stable",
                    "upgradable": True,
                    "upgrade_targets": ["aitheros", "uprizeos", "fairies"],
                    "upgrade_images": {
                        "homeos": "ghcr.io/aitherium/awnix-homeos:stable",
                        "aitheros": "ghcr.io/aitherium/awnix-homeos:stable",
                        "uprizeos": "ghcr.io/aitherium/awnix-homeos:stable",
                        "fairies": "ghcr.io/aitherium/awnix-homeos:stable",
                    },
                    "upgrade_helper": "awnix-edition-upgrade",
                    "default_channel": "stable",
                }
            ),
            encoding="utf-8",
        )
        signers = tdir / "signers.conf"
        signers.write_text(
            "ghcr.io/aitherium/awnix ^https://example$\n"
            "ghcr.io/aitherium/awnix-ai ^https://example$\n"
            "ghcr.io/aitherium/awnix-homeos ^https://example$\n",
            encoding="utf-8",
        )
        fake_bootc = tdir / "bootc"
        fake_bootc.write_text(
            "#!/bin/sh\n"
            'if [ "$1" = "status" ]; then\n'
            '  printf \'{"status":{"booted":{"image":{"image":{"image":"ghcr.io/aitherium/awnix-homeos:stable"}}}}}\\n\'\n'
            "  exit 0\n"
            "fi\n"
            'printf \'%s\\n\' "$*" >> "' + str(tdir / "bootc.log") + '"\n'
            "exit 0\n",
            encoding="utf-8",
        )
        fake_bootc.chmod(0o755)

        fake_skopeo = tdir / "skopeo"
        fake_skopeo.write_text(
            "#!/bin/sh\n"
            "echo 'sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'\n",
            encoding="utf-8",
        )
        fake_skopeo.chmod(0o755)

        fake_sign = tdir / "sign-awnix-image.sh"
        fake_sign.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        fake_sign.chmod(0o755)

        lic_file = tdir / "home" / ".aither" / "license.json"
        lic_dir = tdir / "home" / ".aither" / "licenses"
        lic_dir.mkdir(parents=True, exist_ok=True)

        env_keys = (
            "AWNIX_EDITION_FILE",
            "AWNIX_STATE_DIR",
            "AWNIX_BOOTC",
            "AWNIX_SKOPEO",
            "AWNIX_SIGN_SCRIPT",
            "AWNIX_SIGNERS",
            "AWNIX_UPDATE_CONF",
            "AITHEROS_ROOT",
            "AITHER_LICENSE_PUBLIC_KEY",
            "AITHER_LICENSE_FILE",
            "AITHER_LICENSES_DIR",
            "AWNIX_LICENSE_STATUS_FILE",
        )
        saved_env = {k: os.environ.get(k) for k in env_keys}
        try:
            os.environ["AWNIX_EDITION_FILE"] = str(ed_file)
            os.environ["AWNIX_STATE_DIR"] = str(tdir / "state")
            os.environ["AWNIX_BOOTC"] = str(fake_bootc)
            os.environ["AWNIX_SKOPEO"] = str(fake_skopeo)
            os.environ["AWNIX_SIGN_SCRIPT"] = str(fake_sign)
            os.environ["AWNIX_SIGNERS"] = str(signers)
            os.environ["AWNIX_UPDATE_CONF"] = str(tdir / "missing-update.conf")
            os.environ["AITHEROS_ROOT"] = str(fake_root)
            os.environ["AITHER_LICENSE_PUBLIC_KEY"] = _ST_PUBKEY_HEX
            os.environ["AITHER_LICENSE_FILE"] = str(lic_file)
            os.environ["AITHER_LICENSES_DIR"] = str(lic_dir)
            os.environ.pop("AWNIX_LICENSE_STATUS_FILE", None)

            # 1. Unlicensed machine: status shows HearthOS free + pricing, dry-run works, paid execute fails closed
            st = build_status_payload()
            chk(
                st["ok"]
                and st["edition"] == "homeos"
                and st["label"] == "HearthOS"
                and st["ui_shell"] == "hearth"
                and st["license_state"] == "unlicensed"
                and st["entitled_tiers"] == ["homeos"]
                and st["pricing"]["aitheros"]["monthly_usd"] == 29
                and st["pricing"]["aitheros"]["outright_usd"] == 249,
                "unlicensed status shows Pure HearthOS, canonical pricing, and only homeos entitled",
            )

            rc, plan = run_upgrade(target_raw="aitheros", dry_run=True)
            chk(
                rc == 0
                and plan["ok"] is True
                and plan["entitled"] is False
                and plan["entitlement_required"] is True
                and plan["needs_bootc_rebase"] is False
                and plan["bootc_staged"] is False
                and plan["target_image"] == "ghcr.io/aitherium/awnix-homeos:stable",
                "dry-run plans HearthOS -> AitherOS cleanly on Fedora 42 desktop image without rebasing onto headless EL9",
            )

            rc_locked, locked = run_upgrade(target_raw="aitheros", shell_only=True)
            chk(
                rc_locked == 2
                and locked["ok"] is False
                and locked["error"] == "entitlement_required"
                and locked["entitlement_required"] is True
                and locked["required_tier"] == "standard"
                and locked["checkout_url"].startswith(SHOP_BASE_URL),
                "unlicensed paid upgrade (--shell-only) fails closed with exit 2 and entitlement_required",
            )

            # HearthOS is ALWAYS free without any license (accepts hearthos, hearth, and legacy homeos)
            rc_home, rb_free = run_upgrade(target_raw="hearthos", dry_run=False)
            chk(
                rc_home == 0 and rb_free["target_tier"] == "homeos" and rb_free["entitled"] is True,
                "HearthOS target (hearthos alias) is always allowed with zero license",
            )
            rc_hearth, rb_hearth = run_upgrade(target_raw="hearth", dry_run=False)
            chk(
                rc_hearth == 0 and rb_hearth["target_tier"] == "homeos" and rb_hearth["entitled"] is True,
                "HearthOS target (hearth alias) is always allowed with zero license",
            )

            # 2. Tampered / unsigned licenses fail closed; expired licenses obey 30-day calendar grace then lapse
            tampered_path = lic_dir / "tampered.json"
            tampered_path.write_text(
                json.dumps({"tier": "sovereign", "packs": ["os-fairies"]}), encoding="utf-8"
            )
            rc_tamp, tamp = run_upgrade(target_raw="aitheros")
            chk(
                rc_tamp == 2 and tamp["error"] == "entitlement_required" and tamp["license_state"] == "invalid",
                "unsigned license JSON fails closed",
            )
            tampered_path.unlink()

            expired_path = lic_dir / "expired.json"
            expired_path.write_text(_ST_TV_ADK_EXPIRED, encoding="utf-8")
            # 5 days past expires_at (946684800 = 2000-01-01T00:00:00Z): inside 30-day calendar grace window
            grace_now = 946684800 + 5 * 86400
            st_grace = build_status_payload(now=grace_now)
            rc_grace, up_grace = run_upgrade(target_raw="fairies", shell_only=True, now=grace_now)
            chk(
                st_grace["license_state"] == "grace"
                and st_grace["grace_active"] is True
                and st_grace["grace_warning"] is True
                and st_grace["grace_days_remaining"] == 25
                and st_grace["grace_until"] == "2000-01-31T00:00:00Z"
                and st_grace["grace_until_ts"] == 946684800 + GRACE_PERIOD_SECONDS
                and bool(st_grace["grace_message"])
                and rc_grace == 0
                and up_grace["entitled"] is True
                and up_grace["grace_active"] is True,
                "signed license 5 days past expiry stays entitled inside 30-day calendar grace with 25d warning",
            )
            # 31 days past expires_at (and at current time): lapsed -> fail closed on paid tiers, homeos stays free
            lapsed_now = 946684800 + 31 * 86400
            rc_lapsed, lapsed = run_upgrade(target_raw="fairies", now=lapsed_now)
            rc_exp, exp = run_upgrade(target_raw="fairies")
            rc_lapsed_home, lapsed_home = run_upgrade(target_raw="homeos", now=lapsed_now)
            chk(
                rc_lapsed == 2
                and lapsed["error"] == "entitlement_required"
                and lapsed["license_state"] == "lapsed"
                and lapsed["grace_active"] is False
                and lapsed["grace_days_remaining"] == 0
                and rc_exp == 2
                and exp["license_state"] == "lapsed"
                and rc_lapsed_home == 0
                and lapsed_home["entitled"] is True,
                "signed license past 30-day grace lapses fail-closed on paid tiers while HearthOS stays free",
            )
            expired_path.unlink()

            # Revoked status.json NEVER receives a grace period even if expiry is recent
            status_path = fake_root / "var" / "lib" / "aither" / "license" / "status.json"
            status_path.parent.mkdir(parents=True, exist_ok=True)
            status_path.write_text(
                json.dumps({"state": "revoked", "tier": "sovereign", "expires_at": 946684800}),
                encoding="utf-8",
            )
            rc_rev, rev = run_upgrade(target_raw="fairies", shell_only=True, now=grace_now)
            chk(
                rc_rev == 2
                and rev["license_state"] == "revoked"
                and rev["grace_active"] is False
                and rev["grace_days_remaining"] == 0,
                "revoked license NEVER receives 30-day grace",
            )
            status_path.unlink()

            # 3. Valid Ed25519 developer/os-aitheros license unlocks aitheros but still blocks uprizeos/fairies
            dev_path = lic_dir / "aitheros.json"
            dev_path.write_text(_ST_TV_ADK_AITHEROS, encoding="utf-8")
            rc_dev, up_dev = run_upgrade(target_raw="aitheros", shell_only=True)
            chk(
                rc_dev == 0
                and up_dev["ok"] is True
                and up_dev["entitled"] is True
                and up_dev["license_source"] == "offline-license",
                "verified Ed25519 os-aitheros offline key unlocks AitherOS",
            )
            rc_hi, hi = run_upgrade(target_raw="uprizeos", shell_only=True)
            chk(
                rc_hi == 2
                and hi["error"] == "entitlement_required"
                and hi["active_license_tier"] == "standard"
                and hi["required_tier"] == "professional",
                "standard license unlocks AitherOS but still fails closed on UprizeOS",
            )
            dev_path.unlink()

            # 4. Valid AITHER1 sovereign appliance license unlocks FAIRIES (in-place on HearthOS + explicit --image rebase)
            app_lic = fake_root / "etc" / "aither" / "appliance.lic"
            app_lic.parent.mkdir(parents=True, exist_ok=True)
            app_lic.write_text(_ST_TV_AITHER1_FAIRIES + "\n", encoding="utf-8")
            rc_f_inplace, up_f_inplace = run_upgrade(target_raw="fairies")
            rc_f, up_f = run_upgrade(
                target_raw="fairies", image_override="ghcr.io/aitherium/awnix-ai:stable"
            )
            chk(
                rc_f_inplace == 0
                and up_f_inplace["needs_bootc_rebase"] is False
                and up_f_inplace["target_image"] == "ghcr.io/aitherium/awnix-homeos:stable"
                and rc_f == 0
                and up_f["bootc_staged"] is True
                and up_f["reboot_required"] is True
                and up_f["staged_ref"].startswith("ghcr.io/aitherium/awnix-ai@sha256:")
                and up_f["license_source"] == "appliance-lic",
                "verified AITHER1 sovereign license unlocks FAIRIES in-place on HearthOS and stages explicit bootc digest",
            )

            # 5. Input & trust validation
            rc_bad, bad = run_upgrade(target_raw="bogus-tier")
            chk(rc_bad == 2 and bad["ok"] is False, "unknown target exits 2")

            rc_untrusted, unt = run_upgrade(target_raw="aitheros", image_override="evil.example/awnix:latest")
            chk(rc_untrusted == 2 and unt["ok"] is False, "untrusted registry override refused (exit 2)")
            chk(
                normalize_remote_image_ref("localhost/awnix-homeos:latest", "ghcr.io/aitherium/awnix-homeos:stable")
                == "ghcr.io/aitherium/awnix-homeos:stable"
                and normalize_remote_image_ref("localhost/awnix-base:latest")
                == "ghcr.io/aitherium/awnix:stable",
                "localhost/* booted refs normalize to canonical ghcr.io/aitherium/*:stable",
            )
        finally:
            for k, v in saved_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    print("awnix-edition-upgrade self-test:", "PASS" if fails == 0 else f"FAIL ({fails})")
    return 0 if fails == 0 else 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="awnix-edition-upgrade",
        description="In-place OS edition upgrade & rollback helper (HearthOS -> AitherOS -> UprizeOS -> FAIRIES).",
    )
    ap.add_argument("--status", action="store_true", help="Print current edition, license entitlement, and pricing")
    ap.add_argument("--target", metavar="TIER", help="Target OS tier: hearthos (homeos) | aitheros | uprizeos | fairies")
    ap.add_argument("--dry-run", "--plan", dest="dry_run", action="store_true", help="Plan only; do not stage bootc switch")
    ap.add_argument("--channel", metavar="CH", help="Override target GHCR channel tag (e.g. stable, beta)")
    ap.add_argument("--image", metavar="REF", help="Override target image ref (must live under ghcr.io/aitherium/)")
    ap.add_argument("--shell-only", action="store_true", help="Skip OS-layer bootc rebase; instant desktop shell transition only")
    ap.add_argument("--reboot", action="store_true", help="Reboot after staging a verified bootc deployment")
    ap.add_argument("--no-verify", action="store_true", help="Skip external cosign image signature check (never skips OS licensing)")
    ap.add_argument("--json", dest="as_json", action="store_true", help="Emit structured JSON output")
    ap.add_argument("--list-verbs", action="store_true", help="List supported flags/verbs")
    ap.add_argument("--self-test", action="store_true", help="Run offline self-test suite")
    args = ap.parse_args(argv)

    if args.list_verbs:
        for v in VERBS:
            print(v)
        return 0
    if args.self_test:
        return self_test()

    if args.status or not args.target:
        payload = build_status_payload()
        if args.as_json:
            print(json.dumps(payload))
        else:
            print(f"Edition:  {payload['label']} ({payload['edition']})")
            print(f"Tier:     {payload['os_tier']} · Shell: {payload['ui_shell']}")
            print(f"License:  {payload['license_state']} ({payload['active_license_tier']}, source={payload['license_source']})")
            if payload.get("grace_warning"):
                print(f"Grace:    {payload['grace_days_remaining']}d remaining (until {payload['grace_until']}) — renew at {SHOP_BASE_URL}")
            print(f"Entitled: {', '.join(payload['entitled_tiers'])}")
            print(f"Image:    {payload['booted_image'] or payload['bootc_image']}")
            print(f"Targets:  {', '.join(payload['upgrade_targets'])}")
        return 0

    rc, payload = run_upgrade(
        target_raw=args.target,
        dry_run=args.dry_run,
        channel=args.channel,
        image_override=args.image,
        shell_only=args.shell_only,
        reboot=args.reboot,
        no_verify=args.no_verify,
    )
    if args.as_json:
        print(json.dumps(payload))
    else:
        if payload.get("ok"):
            print(payload.get("message") or f"Target {payload.get('target_tier')} ready.")
            for step in payload.get("steps") or []:
                print(f"  - {step}")
        else:
            print(f"awnix-edition-upgrade: {payload.get('message') or payload.get('error') or 'failed'}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
