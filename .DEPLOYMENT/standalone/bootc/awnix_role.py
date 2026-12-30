#!/usr/bin/python3
"""awnix role -- add, remove and configure OS role bundles on an awnix box.

    awnix role list
    awnix role status [<role>]
    awnix role add <role> [--set KEY=VALUE ...] [--runtime aitherd|legacy]
                          [--peer ROLE=URL ...] [--apply]
    awnix role remove <role> [--apply]
    awnix role configure <role> --set KEY=VALUE [...] [--apply]
    awnix role hook <role> backup|restore|replicate [--param NAME=VALUE ...] [--apply]
    awnix role migrate --to={aitherd,legacy} [--wave 1|2|3|4|all]
                       [--dry-run|--apply] [--peer ROLE=URL ...] [--skip-backup-for-test]
    awnix role solution list|plan|add|remove ...
    awnix role blueprint list|plan|apply ...
    awnix role exposure list|set ...
    awnix role join-code create|inspect|revoke ...
    awnix role patch status|verify|apply|rollback|export-awpack ...
    awnix role bricks [--json]

The Windows Server "Add Roles and Features" shape: a ROLE is a bundle of
platform services (identity, storage, inference, mail, web-portal, backup,
replication-partner) installed and removed as one thing, with its requirements
resolved, its licence checked and its health gated.

DRY-RUN IS THE DEFAULT. Without `--apply` every mutating step (file writes,
unit generation, systemctl, hook calls) is printed as `WOULD:` and nothing
changes; read-only probes still run so `status` is real. Every command goes
through ONE runner (`Runner.run`), which is how the tests assert the exact
command list with no side effects.

The catalog is JSON compiled from AitherOS/config/os_roles.yaml by
check_os_role_catalog.py --write-catalog; nothing on the box parses YAML.

Units come from the monorepo generator when the box has it
(/opt/aitheros/.../generate_os_roles.py), else from the unit TEMPLATES the image
ships (/usr/share/aither/roles/units/<role>, rendered by
check_os_role_catalog.py --write-templates). With neither, `add` refuses before
changing anything.

Hooks (backup/restore/replicate) call a member's HTTPS route with the fleet
internal key from a 0600 header file, run a shipped script, or podman-export the
role's named volumes. `remove` runs the backup hook first and REFUSES when it
fails; a hook declared `none` is a documented no-op.

This file is ALSO the licence gate. `/usr/libexec/aither/role-entitlement-check`
imports `entitlement_main` from here; the decision is `decide()`. See its
docstring for the fail-open / fail-closed rule.

stdlib only, Python 3.9 (CentOS Stream 9's /usr/bin/python3).
"""

from __future__ import annotations

import argparse
import base64
import copy
import datetime as _dt
import difflib
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

# ── paths (every one overridable, so tests never touch the real box) ────────

def _env_path(var: str, default: str) -> Path:
    return Path(os.environ.get(var, "").strip() or default)


def catalog_path() -> Path:
    env = os.environ.get("AWNIX_ROLE_CATALOG", "").strip()
    if env:
        return Path(env)
    installed = Path("/usr/share/aither/roles/catalog.json")
    if installed.is_file():
        return installed
    return Path(__file__).resolve().with_name("awnix-role-catalog.json")   # repo checkout


STATE_DEFAULT = "/etc/awnix/roles.json"
ENV_DIR_DEFAULT = "/etc/aither/roles"
QUADLET_DIR_DEFAULT = "/etc/containers/systemd"
UNIT_DIR_DEFAULT = "/etc/systemd/system"
STAGING_DEFAULT = "/var/lib/awnix/roles"
GENERATOR_DEFAULT = "/opt/aitheros/AitherOS/dev/tools/generate_os_roles.py"
BACKUP_DIR_DEFAULT = "/var/lib/awnix/backups"
SECRET_ENV_DIR_DEFAULT = "/etc/aither"
PODMAN = "/usr/bin/podman"
AITHERD_BIN_DEFAULT = "aitherd"
AITHERD_CONFIG_DEFAULT = "/etc/aither/aitherd-core.yaml"
AITHERD_RESOLVED_CONFIG_DEFAULT = "/run/aither/aitherd.resolved.json"
AITHERD_SECRETS_SOCK_DEFAULT = "/run/aither-secrets/vault.sock"
AITHERD_STATE_FILE_DEFAULT = "/run/aitherd-core/state.json"
AITHERD_CORE_IMAGE_DEFAULT = "ghcr.io/aitherium/aitherd-core:latest"
AITHERD_LOCK_PATH_DEFAULT = "/usr/share/aither/aitherd.lock.json"
AITHERD_CORE_ENV_FILE_DEFAULT = "/etc/aither/aitheros-secrets.env"
AITHERD_CORE_UNIT = "aitherd-core.service"
_LOCK_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
_LOCK_REPO_RE = re.compile(r"^ghcr\.io/aitherium/[a-z0-9][a-z0-9._-]*$")
_VERIFIED_LOCK_STATUSES = frozenset({"verified", "registry-verified", "cosign-verified"})


def _compute_aitherd_lock_sha256(doc: Dict[str, Any]) -> str:
    payload = {
        "schema_version": doc.get("schema_version"),
        "layer": doc.get("layer"),
        "install_path": doc.get("install_path"),
        "generator": doc.get("generator"),
        "verification": doc.get("verification"),
        "images": doc.get("images"),
    }
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(raw).hexdigest()


def aitherd_lock_path() -> Path:
    env = os.environ.get("AWNIX_AITHERD_LOCK_PATH", "").strip()
    if env:
        return Path(env)
    installed = Path(AITHERD_LOCK_PATH_DEFAULT)
    if installed.is_file():
        return installed
    return Path(__file__).resolve().with_name("aitherd.lock.json")


def resolve_locked_image(
    image_id: str,
    fallback: str,
    *,
    lock_path: Optional[Path] = None,
    warn_fn: Any = None,
) -> Tuple[str, Optional[str]]:
    """Resolve an OCI image from ``aitherd.lock.json``.

    Prefers the immutable ``<repo>@sha256:<digest>`` pin when ``digest_status``
    is ``"verified"`` or ``"registry-verified"`` and ``lock_sha256`` validates.
    Emits an explicit warning and falls back cleanly when ``"bootstrap-pinned"``,
    absent, or invalid.
    """
    path = lock_path or aitherd_lock_path()

    def _warn(msg: str) -> Tuple[str, str]:
        if warn_fn is not None:
            warn_fn(msg)
        else:
            print(f"WARNING: {msg}", file=sys.stderr)
        return fallback, msg

    if not path.is_file():
        return fallback, None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _warn(
            f"aitherd.lock.json ({path}) unreadable ({type(exc).__name__}); "
            f"falling back to {fallback}"
        )
    if not isinstance(doc, dict):
        return _warn(f"aitherd.lock.json ({path}) is not a JSON object; falling back to {fallback}")

    declared_sha = str(doc.get("lock_sha256") or "")
    expected_sha = _compute_aitherd_lock_sha256(doc)
    if declared_sha != expected_sha:
        return _warn(
            f"aitherd.lock.json ({path}) failed lock_sha256 integrity check; "
            f"falling back to {fallback}"
        )

    entry = (doc.get("images") or {}).get(image_id)
    if not isinstance(entry, dict):
        return _warn(
            f"aitherd.lock.json ({path}) missing image {image_id!r}; falling back to {fallback}"
        )

    status = str(entry.get("digest_status") or "").strip().lower()
    repo = str(entry.get("repository") or "").strip()
    digest = str(entry.get("digest") or "").strip()
    ref = str(entry.get("ref") or "").strip()

    if status == "bootstrap-pinned":
        return _warn(
            f"aitherd.lock.json ({path}) image {image_id!r} has digest_status="
            f"'bootstrap-pinned' (synthetic digest); falling back to {fallback}"
        )
    if status not in _VERIFIED_LOCK_STATUSES:
        return _warn(
            f"aitherd.lock.json ({path}) image {image_id!r} has unverified "
            f"digest_status={status!r}; falling back to {fallback}"
        )
    if (
        not _LOCK_REPO_RE.match(repo)
        or not _LOCK_DIGEST_RE.match(digest)
        or ref != f"{repo}@{digest}"
    ):
        return _warn(
            f"aitherd.lock.json ({path}) image {image_id!r} has invalid pinned ref "
            f"{ref!r}; falling back to {fallback}"
        )
    return ref, None
AITHER_PLATFORM_TARGET = "aither-platform.target"
AITHER_NETWORK_QUADLET = "aither-network.network"
COMMON_UNITS_SUBDIR = "common"
AITHER_NETWORK_AIRGAP_DROPIN = "10-airgap-dns.conf"
PROFILE_PATH_DEFAULT = "/usr/lib/awnix/profile"
AITHERD_ALIAS_DROPIN_NAME = "10-aliases.conf"
AITHERD_ENV_DROPIN_NAME = "20-role-env.conf"
AITHERD_LEGACY_ALIAS_DROPIN_NAME = "10-network-aliases.conf"


def templates_dir() -> Path:
    env = os.environ.get("AWNIX_ROLE_TEMPLATES", "").strip()
    if env:
        return Path(env)
    installed = Path("/usr/share/aither/roles/units")
    if installed.is_dir():
        return installed
    return Path(__file__).resolve().with_name("awnix-role-units")          # repo checkout
LICENCE_DEFAULT = "/etc/aither/appliance.lic"
LICENCE_STATUS_DEFAULT = "/var/lib/aither/license/status.json"

#: Licence states (APPLIANCE-LICENSING-SPEC.md / aitheros-cli.py) under which
#: an add-on may NOT start.
DENY_STATES = {"invalid", "revoked", "lapsed", "expired", "unlicensed"}
#: Classes that are the free floor. `entry`/`lite` are the retired spellings
#: appliance_entitlements.yaml legacy_entitlement_map maps to core.
OPEN_CLASSES = {"core", "internal", "entry", "lite"}


# ── the licence decision ──────────────────────────────────────────────────────

AITHER1_PREFIX = "AITHER1"
AITHER1_MAX_LEN = 16384
LICENCE_PUBKEY_DEFAULT = "/usr/share/aither/license-pubkey.pem"
_B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+={0,2}$")
TIER_TARGETS = (
    "aither-tier0.target",
    "aither-tier1.target",
    "aither-tier2.target",
    "aither-tier3.target",
)


def _b64url_decode(segment: str) -> bytes:
    """Decode unpadded or padded URL-safe base64 strictly (stdlib-only, Python 3.9+)."""
    s = segment.strip()
    if not s or not _B64URL_RE.match(s):
        raise ValueError("invalid base64url segment")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _verify_ed25519_sig(
    pubkey_pem: bytes, payload_bytes: bytes, sig_bytes: bytes
) -> bool | None:
    """Verify an Ed25519 signature using cryptography if present, else openssl 3."""
    try:
        from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
        from cryptography.hazmat.primitives.serialization import load_pem_public_key
    except ImportError:
        # Optional dependency absent on minimal images; fall back to openssl CLI.
        has_crypto = False
    else:
        has_crypto = True
        try:
            pub = load_pem_public_key(pubkey_pem)
            if not isinstance(pub, Ed25519PublicKey):
                return False
            pub.verify(sig_bytes, payload_bytes)
            return True
        except (InvalidSignature, UnsupportedAlgorithm, ValueError, TypeError):
            return False

    if has_crypto or not shutil.which("openssl"):
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="awnix-role-verify-") as d:
            pub_p = os.path.join(d, "pub.pem")
            data_p = os.path.join(d, "data.bin")
            sig_p = os.path.join(d, "sig.bin")
            Path(pub_p).write_bytes(pubkey_pem)
            Path(data_p).write_bytes(payload_bytes)
            Path(sig_p).write_bytes(sig_bytes)
            proc = subprocess.run(
                [
                    "openssl", "pkeyutl", "-verify", "-pubin",
                    "-inkey", pub_p, "-rawin",
                    "-in", data_p, "-sigfile", sig_p,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
            return proc.returncode == 0 and "Verified Successfully" in (proc.stdout or "")
    except (OSError, subprocess.SubprocessError):
        return None


def decode_aither1_envelope(
    raw: str,
    pubkey_path: Path | None = None,
) -> tuple[dict[str, Any] | None, str]:
    """Decode an ``AITHER1.<b64url(payload_json)>.<b64url(ed25519_sig)>`` envelope.

    Validates envelope structure, strict base64url encoding, 64-byte Ed25519
    signature length, JSON object payload, and ``exp`` expiry. When a vendor
    Ed25519 public key is present (via ``pubkey_path``, ``AITHER_LICENSE_PUBKEY``,
    or ``/usr/share/aither/license-pubkey.pem``), verifies the signature offline
    and fails closed on mismatch.
    """
    text = (raw or "").strip()
    if len(text) > AITHER1_MAX_LEN:
        return None, "AITHER1 envelope exceeds maximum size"
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != AITHER1_PREFIX or not parts[1] or not parts[2]:
        return None, "malformed AITHER1 envelope"
    try:
        payload_bytes = _b64url_decode(parts[1])
        sig_bytes = _b64url_decode(parts[2])
    except (ValueError, TypeError) as e:
        return None, f"unreadable AITHER1 base64 ({type(e).__name__})"
    if len(sig_bytes) != 64:
        return None, "malformed AITHER1 signature (expected 64-byte Ed25519)"

    # Offline signature verification whenever a pubkey is configured or installed.
    explicit_env = os.environ.get("AITHER_LICENSE_PUBKEY", "").strip()
    key_file: Path | None = None
    explicit_required = False
    if pubkey_path is not None:
        key_file = Path(pubkey_path)
        explicit_required = True
    elif explicit_env:
        if explicit_env.lower() not in ("0", "none", "off"):
            key_file = Path(explicit_env)
            explicit_required = True
    else:
        default_key = Path(LICENCE_PUBKEY_DEFAULT)
        if default_key.is_file():
            key_file = default_key

    if key_file is not None:
        if not key_file.is_file():
            if explicit_required:
                return None, f"AITHER1 pubkey missing ({key_file})"
        else:
            try:
                pub_pem = key_file.read_bytes()
            except OSError as e:
                return None, f"AITHER1 pubkey unreadable ({type(e).__name__})"
            verdict = _verify_ed25519_sig(pub_pem, payload_bytes, sig_bytes)
            if verdict is False:
                return None, "invalid AITHER1 signature"
            if verdict is None and explicit_required:
                return None, "AITHER1 signature verification backend unavailable"

    try:
        data = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as e:
        return None, f"unreadable AITHER1 payload ({type(e).__name__})"
    if not isinstance(data, dict):
        return None, "AITHER1 payload is not a JSON object"
    raw_exp = data.get("exp")
    if isinstance(raw_exp, bool):
        return None, "invalid AITHER1 exp field"
    try:
        exp = int(raw_exp or 0)
    except (TypeError, ValueError):
        return None, "invalid AITHER1 exp field"
    if exp < 0:
        return None, "invalid AITHER1 exp field"
    if exp > 0 and time.time() > exp:
        return None, "expired"
    return data, ""


def read_licence(path: Path) -> tuple[dict[str, Any] | None, str]:
    """Read ``appliance.lic`` as either an ``AITHER1`` envelope or legacy JSON object."""
    if not path.is_file():
        return None, "absent"
    try:
        raw = path.read_text(encoding="utf-8").strip()
    except OSError as e:
        return None, f"unreadable ({type(e).__name__})"
    if not raw:
        return None, "empty"
    if raw.startswith(AITHER1_PREFIX + "."):
        return decode_aither1_envelope(raw)
    try:
        data = json.loads(raw)
    except ValueError as e:
        return None, f"unreadable ({type(e).__name__})"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, ""


def read_json(path: Path) -> Tuple[Optional[Dict[str, Any]], str]:
    """(mapping, '') or (None, why)."""
    if not path.is_file():
        return None, "absent"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return None, f"unreadable ({type(e).__name__})"
    if not isinstance(data, dict):
        return None, "not a JSON object"
    return data, ""


def granted_packs(licence: Dict[str, Any], policy: Dict[str, Any]) -> Tuple[set, str]:
    """Add-on packs a licence grants: its explicit lists + its tier's bundle.

    The tier may be spelled in any of the three live vocabularies: an appliance
    tier (free|standard|professional|sovereign), a SaaS plan (via saas_tier_map)
    or a factory tier (lite|entry|pro|pro-reasoning|full, via factory_tier_map).
    """
    packs = set()
    for key in ("addons", "entitlements", "packs", "features"):
        val = licence.get(key)
        items = val if isinstance(val, list) else (
            [k for k, v in val.items() if isinstance(v, bool) and v]
            if isinstance(val, dict) else [])
        for item in items:
            s = str(item).strip()
            packs.add(s[len("addon:"):] if s.startswith("addon:") else s)
    ent = licence.get("entitlements")
    tier = str(
        licence.get("tier")
        or (ent.get("appliance_tier") if isinstance(ent, dict) else "")
        or ""
    ).strip()
    tiers = policy.get("tiers") or {}
    note = ""
    if tier:
        resolved = tier if tier in tiers else (
            (policy.get("saas_tier_map") or {}).get(tier)
            or (policy.get("factory_tier_map") or {}).get(tier))
        if resolved in tiers:
            packs.update(str(a) for a in tiers[resolved])
            note = f"tier {tier}" + (f" -> {resolved}" if resolved != tier else "")
        else:
            note = f"tier {tier!r} is in no known vocabulary (grants no add-ons)"
    return packs, note


def decide(service: str, cls: str, policy: Dict[str, Any],
           licence_file: Path, status_file: Path) -> Tuple[bool, str]:
    """May `service` (licence class `cls`) start on this box?

    The rule, and why:

    * core / internal (and the retired `lite`/`entry`): ALLOW, licence or not.
      FAIL-OPEN on purpose. appliance_entitlements.yaml defines core as "present
      in every appliance including an unlicensed one", and the licensing spec
      says a platform outage must never brick an appliance -- a missing or
      unreadable licence file is exactly that outage. Gating identity or storage
      on a file would turn a lost licence into a box that cannot log anyone in
      to fix it.
    * addon:<pack>: ALLOW only when a licence file exists, parses, is not
      marked invalid/revoked/lapsed by the validator (status.json), and grants
      the pack. FAIL-CLOSED on purpose: an add-on is the paid thing, and "no
      licence" must never read as "licensed". The core floor stays up, so a
      denied add-on degrades the box instead of breaking it.
    * platform-only: allowed only when the licence names `platform-only`
      explicitly (the owner's own nodes); never for a customer tier.
    * anything else (unset, a retired paid class with no pack, a typo): DENY.
      An unknown class is not a free class.
    """
    cls = (cls or "unset").strip()
    if cls in OPEN_CLASSES:
        return True, f"{service}: class {cls} is the free core floor (runs unlicensed)"
    licence, why = read_licence(licence_file)
    if licence is None:
        return False, (f"{service}: class {cls} needs a licence and {licence_file} is {why} "
                       f"(add-ons fail closed; core roles keep running)")
    status, _ = read_json(status_file)
    # APPLIANCE-LICENSING-SPEC.md writes status.json["state"]; fall back to
    # legacy status.json["status"] for compatibility with older validators.
    raw_state = (status or {}).get("state")
    if raw_state is None or not str(raw_state).strip():
        raw_state = (status or {}).get("status")
    state = str(raw_state or "").strip().lower()
    if state in DENY_STATES:
        return False, f"{service}: licence status is {state!r} ({status_file})"
    packs, note = granted_packs(licence, policy)
    if cls == "platform-only":
        ok = "platform-only" in packs
        return ok, f"{service}: platform-only {'granted' if ok else 'not granted'} by the licence"
    if cls.startswith("addon:"):
        pack = cls.split(":", 1)[1]
        if pack in packs:
            return True, f"{service}: add-on {pack} granted ({note or 'explicit list'})"
        return False, (f"{service}: add-on {pack} NOT granted by the licence "
                       f"({note or 'no tier'}; grants: {', '.join(sorted(packs)) or 'none'})")
    return False, f"{service}: unknown licence class {cls!r} (fails closed)"


def load_catalog(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or catalog_path()
    data, why = read_json(p)
    if data is None:
        raise SystemExit(f"awnix role: catalog {p} is {why}")
    return data


def entitlement_main(argv: Sequence[str]) -> int:
    """`role-entitlement-check <Service> [<class>]` -- exit 0 allow, 1 deny.

    The class normally comes from the unit (generate_os_roles writes it), so the
    gate decides with no catalog on the box. A unit from an older generator
    passes only the name; the class is then looked up in the catalog, and a
    service found nowhere is `unset` -> denied.
    """
    if not argv or argv[0] in ("-h", "--help"):
        print("usage: role-entitlement-check <Service> [<class>]", file=sys.stderr)
        return 2
    service = argv[0]
    cls = argv[1] if len(argv) > 1 else ""
    cat, _ = read_json(catalog_path())
    if not cls:
        svc_entry = ((cat or {}).get("services") or {}).get(service, {})
        cls = str(svc_entry.get("entitlement") or "unset")
    ok, reason = decide(service, cls, (cat or {}).get("policy") or {},
                        _env_path("AITHER_APPLIANCE_LICENSE", LICENCE_DEFAULT),
                        _env_path("AITHER_LICENSE_STATUS", LICENCE_STATUS_DEFAULT))
    print(("role-entitlement-check: ALLOW " if ok else "role-entitlement-check: DENY ") + reason,
          file=sys.stderr)
    return 0 if ok else 1


# ── the one runner ────────────────────────────────────────────────────────────

class Runner:
    """Every side effect goes through here.

    `run(argv, mutating=True)` executes only under `apply`; otherwise it prints
    `WOULD: <argv>` and reports success. Read-only probes (`mutating=False`)
    always execute. `write_file` and `sleep` follow the same rule. Tests
    subclass this and record `calls`.
    """

    def __init__(self, apply: bool = False, out: Any = None, quiet: bool = False) -> None:
        self.apply = apply
        self.out = out or sys.stdout
        self.quiet = quiet

    def say(self, msg: str) -> None:
        if not getattr(self, "quiet", False):
            print(msg, file=self.out)

    def run(self, argv: List[str], mutating: bool = True, timeout: int = 600) -> Tuple[int, str]:
        if mutating and not self.apply:
            self.say("WOULD: " + " ".join(argv))
            return 0, ""
        try:
            r = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            return 127, f"{type(e).__name__}: {e}"
        return r.returncode, (r.stdout or "") + (r.stderr or "")

    def write_file(self, path: Path, content: str, mode: int = 0o644) -> None:
        if not self.apply:
            self.say(f"WOULD: write {path} ({len(content)} bytes)")
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(content, encoding="utf-8")
        os.chmod(tmp, mode)
        os.replace(tmp, path)

    def remove_file(self, path: Path) -> None:
        if not self.apply:
            self.say(f"WOULD: rm -f {path}")
            return
        path.unlink(missing_ok=True)

    def make_private_dir(self, path: Path) -> None:
        """mkdir -p `path` as 0700 (missing parents too). Backups carry key
        material and the DIT's password hashes, so no level is world-readable."""
        if not self.apply:
            self.say(f"WOULD: mkdir -m 0700 -p {path}")
            return
        missing = []
        cur = Path(path)
        while not cur.exists() and cur != cur.parent:
            missing.append(cur)
            cur = cur.parent
        for d in reversed(missing):
            d.mkdir(mode=0o700, exist_ok=True)
            os.chmod(d, 0o700)
        os.chmod(path, 0o700)

    def sleep(self, seconds: float) -> None:
        if self.apply:
            time.sleep(seconds)


# ── state ─────────────────────────────────────────────────────────────────────

class Box:
    """Paths + catalog + state for one invocation."""

    def __init__(self, catalog: Dict[str, Any], state_path: Path) -> None:
        self.catalog = catalog
        self.roles: Dict[str, Dict[str, Any]] = catalog.get("roles") or {}
        self.services: Dict[str, Dict[str, Any]] = catalog.get("services") or {}
        self.policy: Dict[str, Any] = catalog.get("policy") or {}
        self.state_path = state_path
        self.env_dir = _env_path("AWNIX_ROLE_ENV_DIR", ENV_DIR_DEFAULT)
        self.quadlet_dir = _env_path("AWNIX_QUADLET_DIR", QUADLET_DIR_DEFAULT)
        self.unit_dir = _env_path("AWNIX_UNIT_DIR", UNIT_DIR_DEFAULT)
        self.staging = _env_path("AWNIX_ROLE_STAGING", STAGING_DEFAULT)
        self.generator = _env_path("AWNIX_ROLE_GENERATOR", GENERATOR_DEFAULT)
        self.templates = templates_dir()
        self.backup_dir = _env_path("AWNIX_BACKUP_DIR", BACKUP_DIR_DEFAULT)
        self.secret_env_dir = _env_path("AWNIX_SECRET_ENV_DIR", SECRET_ENV_DIR_DEFAULT)
        self.python = os.environ.get("AWNIX_ROLE_PYTHON", "").strip() or sys.executable or "python3"
        self.licence = _env_path("AITHER_APPLIANCE_LICENSE", LICENCE_DEFAULT)
        self.licence_status = _env_path("AITHER_LICENSE_STATUS", LICENCE_STATUS_DEFAULT)
        self.ca_bundle = os.environ.get("AWNIX_CA_BUNDLE", "").strip()
        self.health_attempts = int(os.environ.get("AWNIX_HEALTH_ATTEMPTS", "12") or 12)
        self.aitherd_bin = os.environ.get("AWNIX_AITHERD_BIN", "").strip() or AITHERD_BIN_DEFAULT
        default_aitherd_cfg = (
            str(self.secret_env_dir / "aitherd-core.yaml")
            if os.environ.get("AWNIX_SECRET_ENV_DIR", "").strip()
            else AITHERD_CONFIG_DEFAULT
        )
        self.aitherd_config = _env_path("AWNIX_AITHERD_CONFIG", default_aitherd_cfg)
        default_resolved_cfg = (
            str(self.staging / "aitherd.resolved.json")
            if os.environ.get("AWNIX_ROLE_STAGING", "").strip()
            else AITHERD_RESOLVED_CONFIG_DEFAULT
        )
        self.aitherd_resolved_config = _env_path(
            "AWNIX_AITHERD_RESOLVED_CONFIG", default_resolved_cfg
        )
        self.aitherd_secrets_sock = (
            os.environ.get("AWNIX_AITHERD_SECRETS_SOCK", "").strip()
            or AITHERD_SECRETS_SOCK_DEFAULT
        )
        self.aitherd_state_file = _env_path(
            "AWNIX_AITHERD_STATE_FILE", AITHERD_STATE_FILE_DEFAULT
        )
        explicit_core_img = os.environ.get("AWNIX_AITHERD_CORE_IMAGE", "").strip()
        if explicit_core_img:
            self.aitherd_core_image = explicit_core_img
            self.aitherd_core_image_warning: Optional[str] = None
        else:
            img, warn = resolve_locked_image("aitherd-core", AITHERD_CORE_IMAGE_DEFAULT)
            self.aitherd_core_image = img
            self.aitherd_core_image_warning = warn
        data, _ = read_json(state_path)
        self.state: Dict[str, Any] = data if data is not None else {"version": 1, "roles": {}}
        self.state.setdefault("roles", {})

    # graph
    def closure(self, rid: str) -> List[str]:
        order: List[str] = []
        seen: Dict[str, int] = {}

        def visit(x: str, path: List[str]) -> None:
            if x not in self.roles:
                known = ", ".join(sorted(self.roles))
                raise SystemExit(f"awnix role: unknown role {x!r} (known: {known})")
            if seen.get(x) == 2:
                return
            if seen.get(x) == 1:
                raise SystemExit("awnix role: requires cycle " + " -> ".join(path + [x]))
            seen[x] = 1
            for d in self.roles[x].get("requires_roles") or []:
                visit(str(d), path + [x])
            seen[x] = 2
            order.append(x)

        visit(rid, [])
        return order

    def installed(self) -> Dict[str, Any]:
        return self.state["roles"]

    def installed_dependents(self, rid: str) -> List[str]:
        return sorted(r for r in self.installed()
                      if r != rid and r in self.roles and rid in self.closure(r)[:-1])

    def units(self, rid: str) -> List[str]:
        return [self.services.get(m, {}).get("unit", "aither-" + m.lower()) + ".service"
                for m in self.roles[rid].get("deploy") or []]

    def entitled(self, rid: str) -> Tuple[bool, List[str]]:
        reasons = []
        ok = True
        for cls in self.roles[rid].get("entitlement") or ["unset"]:
            allowed, why = decide(rid, cls, self.policy, self.licence, self.licence_status)
            ok = ok and allowed
            reasons.append(why)
        return ok, reasons

    def save_state(self, runner: Runner) -> None:
        runner.write_file(self.state_path, json.dumps(self.state, indent=2, sort_keys=True) + "\n")


# ── config ────────────────────────────────────────────────────────────────────

_KV = re.compile(r"^([A-Z][A-Z0-9_]{1,63})=(.*)$", re.S)


def parse_sets(pairs: Sequence[str]) -> Dict[str, str]:
    out = {}
    for p in pairs or []:
        m = _KV.match(p)
        if not m:
            raise SystemExit(f"awnix role: --set wants KEY=VALUE with an ENV_KEY, got {p!r}")
        out[m.group(1)] = m.group(2)
    return out


def resolve_config(rid: str, role: Dict[str, Any], prior: Dict[str, str],
                   sets: Dict[str, str]) -> Tuple[Dict[str, str], List[str]]:
    """(values to write, errors). Secrets are refused: they live in the vault."""
    schema = role.get("config") or {}
    errors: List[str] = []
    values = dict(prior)
    for k, v in sets.items():
        sch = schema.get(k)
        if not isinstance(sch, dict):
            errors.append(f"{rid}: {k} is not a config key of this role "
                          f"(keys: {', '.join(sorted(schema)) or 'none'})")
            continue
        typ = sch.get("type")
        if typ == "secret":
            errors.append(f"{rid}: {k} is a secret -- set vault key {sch.get('secret_ref')!r} "
                          f"through the secrets plane; awnix never writes secret values")
            continue
        if typ == "int" and not re.match(r"^-?\d+$", v):
            errors.append(f"{rid}: {k} must be an int, got {v!r}")
            continue
        if typ == "bool" and v.lower() not in ("true", "false", "1", "0", "yes", "no"):
            errors.append(f"{rid}: {k} must be a bool, got {v!r}")
            continue
        if typ == "enum" and v not in (sch.get("values") or []):
            errors.append(f"{rid}: {k} must be one of {sch.get('values')}, got {v!r}")
            continue
        if "\n" in v:
            errors.append(f"{rid}: {k} may not contain a newline")
            continue
        values[k] = v
    for k, sch in schema.items():
        if not isinstance(sch, dict) or sch.get("type") == "secret":
            continue
        if k not in values and "default" in sch:
            dflt = sch["default"]
            values[k] = str(dflt).lower() if isinstance(dflt, bool) else str(dflt)
        if sch.get("required") and not values.get(k):
            errors.append(f"{rid}: {k} is required (--set {k}=...)")
    return values, errors


#: The file aither-setup writes the box's own identity into (mode, domain).
BOX_ENV_FILE = "aitheros.env"
#: What a role unit must be told so it runs as THIS box. Unset, the services
#: run as the vendor's platform: OIDC redirect URIs, connector callbacks, session
#: cookies and login links on the vendor's hosts (lib.security.sovereign_idp).
BOX_MODE_ENV = "AITHER_DEPLOYMENT_MODE"
BOX_DOMAIN_ENV = "AITHER_SOVEREIGN_DOMAIN"


def box_identity(box: "Box") -> Dict[str, str]:
    """{env name: value} every role env file carries: whose stack this is.

    Read from the box's own /etc/aither/aitheros.env when aither-setup wrote
    one. A box with no monorepo generator installs from the shipped templates
    -- a product box -- and is `sovereign` unless it says otherwise; with no
    domain configured the identity plane then names no public host at all,
    never the vendor's.
    """
    found: Dict[str, str] = {}
    try:
        text = (box.secret_env_dir / BOX_ENV_FILE).read_text(encoding="utf-8")
    except OSError:
        text = ""
    for line in text.splitlines():
        name, sep, value = line.strip().partition("=")
        if sep and name in (BOX_MODE_ENV, BOX_DOMAIN_ENV, "AITHER_DOMAIN"):
            found[name] = value.strip().strip('"').strip("'")
    out: Dict[str, str] = {}
    mode = found.get(BOX_MODE_ENV) or ("" if box.generator.is_file() else "sovereign")
    if mode:
        out[BOX_MODE_ENV] = mode
    domain = found.get(BOX_DOMAIN_ENV) or found.get("AITHER_DOMAIN") or ""
    if domain and domain.lower() != "localhost":
        out[BOX_DOMAIN_ENV] = domain
    return out


def render_env(rid: str, role: Dict[str, Any], values: Dict[str, str],
               identity: Optional[Dict[str, str]] = None) -> str:
    lines = [f"# awnix role {rid} -- written by `awnix role`; edit with `awnix role configure`.",
             "# Secret values are NEVER written here; the services read them from the vault."]
    for k in sorted(values):
        lines.append(f"{k}={values[k]}")
    extra = {k: v for k, v in sorted((identity or {}).items()) if k not in values}
    if extra:
        lines.append("# whose stack this is (from this box, never from the shipped unit)")
        lines += [f"{k}={v}" for k, v in extra.items()]
    for k, sch in sorted((role.get("config") or {}).items()):
        if isinstance(sch, dict) and sch.get("type") == "secret":
            lines.append(f"# {k}: vault key {sch.get('secret_ref')}")
    return "\n".join(lines) + "\n"


# ── health + hooks ────────────────────────────────────────────────────────────

def _curl(box: Box, url: str, method: str = "GET") -> List[str]:
    argv = ["curl", "--fail", "--silent", "--show-error", "--max-time", "10"]
    if box.ca_bundle and url.lower().startswith("https://"):
        argv += ["--cacert", box.ca_bundle]
    if method != "GET":
        argv += ["-X", method]
    return argv + [url]


def _health_url(member: str, facts: dict[str, Any]) -> str:
    """Build the loopback health probe URL for a role member.

    Veil (Next.js on :3000) and any ``http_only`` service speak plain HTTP
    (TLS terminates at the edge/tunnel), never HTTPS.
    """
    is_http = (
        bool(facts.get("http_only"))
        or str(facts.get("scheme") or "").strip().lower() == "http"
        or member == "Veil"
    )
    scheme = "http" if is_http else "https"
    default_path = "/api/system" if member == "Veil" else "/health"
    path = str(facts.get("health") or default_path)
    if not path.startswith("/"):
        path = "/" + path
    return f"{scheme}://127.0.0.1:{facts['port']}{path}"


def health_gate(
    box: Box,
    rid: str,
    runner: Runner,
    skip_members: Optional[Set[str]] = None,
) -> List[str]:
    """Probe every member's health endpoint; return the members that never answered.

    Members listed in ``skip_members`` (e.g. mixed-fleet ``--peer`` delegated
    services) are skipped locally while non-peered members and isolated boundary
    containers (``Veil``, ``Tunnel``, ``Secrets``) are still probed.
    """
    skipped = set(skip_members or ())
    failed = []
    for m in box.roles[rid].get("services") or []:
        if m in skipped:
            runner.say(f"  health: {m} delegated via --peer -- local probe skipped")
            continue
        facts = box.services.get(m) or {}
        if not facts.get("port"):
            runner.say(f"  health: {m} has no port in the catalog -- not probed")
            continue
        url = _health_url(m, facts)
        ok = False
        for attempt in range(box.health_attempts):
            rc, _ = runner.run(_curl(box, url), mutating=True)
            if rc == 0:
                ok = True
                break
            if attempt + 1 < box.health_attempts:
                runner.sleep(5)
        runner.say(f"  health: {m} {url} -> {'ok' if ok else 'NO ANSWER'}")
        if not ok:
            failed.append(m)
    return failed


def run_hook(box: Box, rid: str, kind: str, runner: Runner,
             params: Optional[Dict[str, str]] = None) -> Tuple[bool, str]:
    """Run one role hook. (ok, what happened).

    `none` is a DECLARED no-op and succeeds; a leftover `todo` (an old catalog)
    FAILS -- an undeclared backup is not a backup, and `remove` refuses on it.
    """
    hook = (box.roles[rid].get("hooks") or {}).get(kind) or {}
    if hook.get("none"):
        return True, f"no {kind} for {rid} by design: {hook['none']}"
    if hook.get("todo"):
        return False, f"{rid}.{kind} is undeclared (TODO: {hook['todo']})"
    ctx = HookContext(box, rid, params or {})
    # Every file a hook writes (curl --output, podman volume export) is created
    # by a child that inherits this umask: 0600 files, 0700 dirs. Under the
    # default 022 a DIT snapshot (password/API-key hashes) was world-readable.
    old_umask = os.umask(0o077)
    try:
        if hook.get("volumes"):
            return _volumes_hook(box, rid, kind, str(hook["volumes"]), runner, ctx)
        steps = hook.get("steps") if isinstance(hook.get("steps"), list) else [hook]
        msgs = []
        for i, step in enumerate(steps):
            ok, msg = _run_action(box, rid, kind, step if isinstance(step, dict) else {},
                                  runner, ctx)
            msgs.append(msg if len(steps) == 1 else f"[{i + 1}/{len(steps)}] {msg}")
            if not ok:
                return False, "; ".join(msgs)
        return True, "; ".join(msgs)
    finally:
        os.umask(old_umask)


_PH = re.compile(r"\{([a-z_][a-z0-9_]*)\}")


class HookContext:
    """Placeholder values for one hook run: {ts} {role} {backup_dir} + --param."""

    def __init__(self, box: Box, rid: str, params: Dict[str, str]) -> None:
        self.values = dict(params)
        self.values.update(
            ts=_dt.datetime.now(_dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
            role=rid, backup_dir=str(box.backup_dir))

    def fill(self, text: str, url: bool = False) -> str:
        """Substitute placeholders. `url=True` percent-encodes EVERY value
        (safe=''), so `--param backup_id=../../x` stays one path segment and
        cannot walk the route or smuggle a query string."""
        missing = sorted({m for m in _PH.findall(text) if m not in self.values})
        if missing:
            raise KeyError(", ".join(missing))
        if url:
            return _PH.sub(lambda m: urllib.parse.quote(self.values[m.group(1)], safe=""), text)
        return _PH.sub(lambda m: self.values[m.group(1)], text)

    def fill_obj(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.fill(obj)
        if isinstance(obj, list):
            return [self.fill_obj(x) for x in obj]
        if isinstance(obj, dict):
            return {k: self.fill_obj(v) for k, v in obj.items()}
        return obj


def internal_key(box: Box) -> str:
    """The fleet internal secret the hook authenticates with ('' = none found).

    AITHER_INTERNAL_SECRET in the environment, else the first
    `AITHER_INTERNAL_SECRET=` line in the /etc/aither/*.env files the generated
    units already load (generate_os_roles moves every credential there). The
    value is never printed and never placed on a command line.
    """
    env = os.environ.get("AITHER_INTERNAL_SECRET", "").strip()
    if env:
        return env
    if not box.secret_env_dir.is_dir():
        return ""
    for f in sorted(box.secret_env_dir.glob("*.env")):
        try:
            for line in f.read_text(encoding="utf-8").splitlines():
                if line.startswith("AITHER_INTERNAL_SECRET="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except OSError:
            continue
    return ""


def _header_file(box: Box, auth: str, runner: Runner) -> Tuple[Optional[str], str]:
    """(path of a 0600 curl header file, '') or (None, why). Dry-run: a placeholder."""
    if not runner.apply:
        return "<internal-auth-headers>", ""
    key = internal_key(box)
    if not key:
        return None, (f"no internal key (AITHER_INTERNAL_SECRET unset and none in "
                      f"{box.secret_env_dir}/*.env) -- refusing an unauthenticated hook call")
    lines = [f"X-API-Key: {key}"] if auth == "api-key" else \
        [f"X-Internal-Key: {key}", "X-Caller-Type: platform"]
    fd, path = tempfile.mkstemp(prefix="awnix-hook-", suffix=".hdr")
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    os.chmod(path, 0o600)
    return path, ""


def _run_action(box: Box, rid: str, kind: str, a: Dict[str, Any], runner: Runner,
                ctx: HookContext) -> Tuple[bool, str]:
    try:
        if a.get("script"):
            argv = [ctx.fill(str(a["script"]))] + [ctx.fill(str(x)) for x in a.get("args") or []]
            rc, out = runner.run(argv)
            return rc == 0, f"{kind} script rc={rc} {out.strip()[:200]}"
        if not a.get("http"):
            return False, f"{rid}.{kind}: hook is malformed"
        method, path = str(a["http"]).split(" ", 1)
        path = ctx.fill(path, url=True)
        body = ctx.fill_obj(a.get("body", {} if method in ("POST", "PUT") else None))
        save_to = ctx.fill(str(a["save_to"])) if a.get("save_to") else ""
    except KeyError as e:
        return False, (f"{rid}.{kind} needs --param {e.args[0].replace(', ', ' --param ')}"
                       f" (value)")
    facts = box.services.get(str(a.get("service"))) or {}
    if not facts.get("port"):
        return False, f"{kind} hook service {a.get('service')} has no port"
    hdr, why = _header_file(box, str(a.get("auth") or "internal"), runner)
    if hdr is None:
        return False, f"{kind} {method} {path}: {why}"
    # --max-time 600: a backup is not a health probe. Headers come from a 0600
    # file (`-H @file`) so the key is never on a command line or in `ps`.
    # --globoff: a URL is taken literally; curl's own [] {} globbing never applies.
    argv = ["curl", "--fail", "--silent", "--show-error", "--globoff", "--max-time", "600"]
    if box.ca_bundle:
        argv += ["--cacert", box.ca_bundle]
    argv += ["-H", f"@{hdr}"]
    if body is not None:
        argv += ["-H", "Content-Type: application/json", "--data", json.dumps(body, sort_keys=True)]
    if save_to:
        runner.make_private_dir(Path(save_to).parent)
        argv += ["--output", save_to]
    if method != "GET":
        argv += ["-X", method]
    argv.append(f"https://127.0.0.1:{facts['port']}{path}")
    try:
        rc, out = runner.run(argv, timeout=660)
    finally:
        if runner.apply and hdr and os.path.isfile(hdr):
            os.unlink(hdr)
    msg = f"{kind} {method} {path} rc={rc}" + (f" -> {save_to}" if save_to else "")
    if rc != 0:
        return False, f"{msg} {out.strip()[:200]}"
    expect = a.get("expect") or {}
    if expect and runner.apply:
        try:
            reply = json.loads(out)
        except ValueError:
            return False, f"{msg}: reply is not JSON, cannot check {expect}"
        for k, want in expect.items():
            got = reply.get(k) if isinstance(reply, dict) else None
            if got not in (want if isinstance(want, list) else [want]):
                return False, f"{msg}: {k}={got!r}, expected {want!r}"
    return True, msg


def role_volumes(box: Box, rid: str) -> List[str]:
    """The named volumes that hold this role's state ON THIS BOX: the catalog's
    data_volumes, plus the state volumes the shipped template mounts in place of
    a writable monorepo bind (recorded at install; a generator box binds a host
    directory there instead and has no such volume)."""
    vols = [str(v) for v in box.roles[rid].get("data_volumes") or [] if "/" not in str(v)]
    for v in (box.installed().get(rid) or {}).get("state_volumes") or []:
        if str(v) not in vols and "/" not in str(v):
            vols.append(str(v))
    return vols


def _volumes_hook(box: Box, rid: str, kind: str, action: str, runner: Runner,
                  ctx: HookContext) -> Tuple[bool, str]:
    """podman volume export/import of the role's named volumes."""
    vols = role_volumes(box, rid)
    if not vols:
        return False, f"{rid}.{kind}: volumes hook but no named data_volumes"
    if action == "export":
        dest = Path(ctx.fill("{backup_dir}/{role}/{ts}"))
        try:
            runner.make_private_dir(dest)
        except OSError as e:
            return False, f"{kind}: mkdir {dest}: {e}"
        for v in vols:
            rc, out = runner.run([PODMAN, "volume", "export", v,
                                  "--output", str(dest / f"{v}.tar")])
            if rc != 0:
                return False, f"{kind}: podman volume export {v} rc={rc} {out.strip()[:200]}"
        return True, f"{kind}: exported {', '.join(vols)} -> {dest}"
    if action == "import":
        raw = ctx.values.get("from", "")
        if not raw:
            return False, (f"{rid}.{kind} needs --param from=<dir> (a {box.backup_dir}/{rid}/<ts> "
                           f"directory written by the backup hook)")
        # Only an archive this CLI wrote may be imported into a role's volume:
        # resolve symlinks and `..` first, then require it under backup_dir.
        root = Path(os.path.realpath(box.backup_dir))
        src = Path(os.path.realpath(raw))
        if src == root or root not in src.parents:
            return False, (f"{rid}.{kind}: --param from={raw} resolves to {src}, which is not "
                           f"under the backup dir {root} -- refusing")
        for v in vols:
            rc, out = runner.run([PODMAN, "volume", "create", "--ignore", v])
            if rc != 0:
                return False, f"{kind}: podman volume create {v} rc={rc} {out.strip()[:200]}"
            rc, out = runner.run([PODMAN, "volume", "import", v, str(Path(src) / f"{v}.tar")])
            if rc != 0:
                return False, f"{kind}: podman volume import {v} rc={rc} {out.strip()[:200]}"
        return True, f"{kind}: imported {', '.join(vols)} <- {src}"
    return False, f"{rid}.{kind}: unknown volumes action {action!r}"


# ── aitherd-core 4-wave rolling migration & opt-in runtime ────────────────────

#: Security/edge boundary services that MUST NEVER be absorbed into aitherd-core
#: or masked during rolling migration.
ISOLATED_BOUNDARY_SERVICES: Tuple[str, ...] = ("Secrets", "Tunnel", "Veil")
ISOLATED_BOUNDARY_UNITS: Tuple[str, ...] = (
    "aither-secrets.service",
    "aither-tunnel.service",
    "aither-veil.service",
)
ISOLATED_BOUNDARY_ALIASES: Tuple[str, ...] = (
    "secrets", "aither-secrets", "aitheros-secrets",
    "tunnel", "aither-tunnel", "aitheros-tunnel", "aitheros-tunnel-service",
    "veil", "aither-veil", "aitheros-veil",
)

#: Canonical 4-wave rolling cutover order (Wave 1 -> Wave 4 for --to=aitherd,
#: reversed Wave 4 -> Wave 1 for --to=legacy).
MIGRATION_WAVES: Tuple[Tuple[int, Tuple[str, ...]], ...] = (
    (1, ("replication-partner", "inference")),
    (2, ("web-portal", "mail")),
    (3, ("storage", "identity")),
    (4, ("platform",)),
)

#: Canonical DAG ordering of core roles inside ``aitherd-core`` (matches
#: AitherOS/lib/aitherd/dag.py and generate_os_roles.py).
AITHERD_ROLE_ORDER: Tuple[str, ...] = (
    "directory",
    "security_core",
    "strata",
    "genesis",
    "microscheduler",
    "portal_gateway",
    "mail_core",
    "strata_mesh_repl",
    "intel_feeds",
)

#: Catalog service name -> canonical aitherd-core role_id.
AITHERD_SERVICE_TO_ROLE: Dict[str, str] = {
    "SecurityCore": "security_core",
    "Identity": "security_core",
    "Recover": "security_core",
    "Inspector": "security_core",
    "Directory": "directory",
    "AitherDirectory": "directory",
    "Strata": "strata",
    "StrataData": "strata",
    "Genesis": "genesis",
    "MicroScheduler": "microscheduler",
    "PortalGateway": "portal_gateway",
    "MailCore": "mail_core",
    "Mail": "mail_core",
    "StrataMeshReplicationTrigger": "strata_mesh_repl",
    "IntelFeeds": "intel_feeds",
}

#: Friendly CLI aliases accepted by ``--peer <role>=<url>``.
AITHERD_PEER_ALIASES: Dict[str, str] = {
    "directory": "directory",
    "security_core": "security_core",
    "securitycore": "security_core",
    "identity": "security_core",
    "strata": "strata",
    "storage": "strata",
    "genesis": "genesis",
    "platform": "genesis",
    "microscheduler": "microscheduler",
    "inference": "microscheduler",
    "portal_gateway": "portal_gateway",
    "portalgateway": "portal_gateway",
    "web_portal": "portal_gateway",
    "mail_core": "mail_core",
    "mailcore": "mail_core",
    "mail": "mail_core",
    "strata_mesh_repl": "strata_mesh_repl",
    "replication_partner": "strata_mesh_repl",
    "intel_feeds": "intel_feeds",
    "intelfeeds": "intel_feeds",
}

#: Per-role ports, peer env vars, legacy DNS aliases, and persistent volume mounts.
AITHERD_ROLE_SPECS: Dict[str, Dict[str, Any]] = {
    "directory": {
        "port": 8214,
        "extra_ports": (8389,),
        "peer_env": ("AITHER_DIRECTORY_URL", "AITHERDIRECTORY_URL", "DIRECTORY_URL"),
        "aliases": ("directory", "aither-directory", "aitheros-directory"),
        "volumes": ("/var/lib/aitheros/data/aither-data:/data/aither-data:Z",),
    },
    "security_core": {
        "port": 8115,
        "extra_ports": (),
        "peer_env": (
            "AITHER_SECURITYCORE_URL",
            "AITHERIDENTITY_URL",
            "IDENTITY_URL",
            "SECURITY_CORE_URL",
        ),
        "aliases": (
            "security-core", "aither-securitycore", "aitheros-security-core",
            "identity", "aither-identity", "aitheros-identity",
            "recover", "aither-recover", "aitheros-recover",
            "inspector", "aither-inspector",
        ),
        "volumes": (
            "/var/lib/aitheros/AitherOS/Library/Data/identity:/data/identity:Z",
            "/var/lib/aitheros/data/backups:/data/backups:Z",
            "aither-webauthn:/data/webauthn",
        ),
    },
    "strata": {
        "port": 8136,
        "extra_ports": (),
        "peer_env": ("STRATA_URL", "AITHER_STRATA_URL", "AITHERSTRATA_URL"),
        "aliases": (
            "strata", "strata-data", "aither-strata", "aither-stratadata",
            "aitheros-strata", "aitheros-strata-data", "mint", "aither-mint",
        ),
        "volumes": (
            "aither-strata-data:/data/strata",
            "aither-strata-appdata:/app/AitherOS/data/strata",
        ),
    },
    "genesis": {
        "port": 8001,
        "extra_ports": (),
        "peer_env": ("GENESIS_URL", "AITHER_GENESIS_URL"),
        "aliases": ("genesis", "aither-genesis", "aitheros-genesis"),
        "volumes": (
            "aither-factory-workspace:/data/factory-repos",
            "aither-pack-data:/app/pack-data",
            "business-pilot-data:/app/AitherOS/data/business_pilot",
            "calibration-data:/app/AitherOS/data/calibration",
            "marketplace-data:/app/AitherOS/data/marketplace",
            "plans-db:/app/AitherOS/data/plans",
            "saga-data:/app/AitherOS/data/saga",
            "selfserve-shop-data:/app/AitherOS/data/shop",
        ),
    },
    "microscheduler": {
        "port": 8150,
        "extra_ports": (),
        "peer_env": ("AITHERMICROSCHEDULER_URL", "MICROSCHEDULER_URL"),
        "aliases": ("microscheduler", "aither-microscheduler", "aitheros-microscheduler"),
        "volumes": ("aither-llm-traces:/data/llm-traces",),
    },
    "portal_gateway": {
        "port": 8206,
        "extra_ports": (),
        "peer_env": ("AITHERACTA_URL", "PORTAL_GATEWAY_URL", "AITHER_PORTAL_GATEWAY_URL"),
        "aliases": (
            "portal-gateway", "aither-portalgateway", "aitheros-portal-gateway",
            "acta", "aither-acta", "onboard", "aither-onboard",
        ),
        "volumes": (
            "aitheros-acta-data:/app/data/acta",
            "marketplace-data:/app/AitherOS/data/marketplace",
        ),
    },
    "mail_core": {
        "port": 8202,
        "extra_ports": (),
        "peer_env": ("AITHER_MAIL_URL", "MAIL_CORE_URL", "AITHERMAIL_URL"),
        "aliases": (
            "mail-core", "aither-mailcore", "aitheros-mailcore",
            "aitheros-mail-core", "mail", "aither-mail", "aitheros-mail",
        ),
        "volumes": ("/var/lib/aitheros/AitherOS/Library/Data/mail:/data/mail:Z",),
    },
    "strata_mesh_repl": {
        "port": 9999,
        "extra_ports": (),
        "peer_env": ("STRATA_MESH_REPL_URL", "AITHER_STRATA_MESH_REPL_URL"),
        "aliases": (
            "strata-mesh-repl", "aither-strata-mesh-repl",
            "aither-stratameshreplicationtrigger", "aitheros-strata-mesh-repl",
        ),
        "volumes": ("aither-strata-mesh-repl-state:/data/replication",),
    },
    "intel_feeds": {
        "port": 8248,
        "extra_ports": (),
        "peer_env": ("AITHER_INTEL_FEEDS_URL", "INTEL_FEEDS_URL"),
        "aliases": (
            "intel-feeds", "aither-intel-feeds",
            "aither-intelfeeds", "aitheros-intel-feeds",
        ),
        "volumes": ("aither-intel-feeds-data:/data/intel-feeds",),
    },
}

_UNSAFE_PEER_CHARS = re.compile(r"[\x00-\x1f\x7f\s\"'`;|&$<>\\]")


def parse_peers(raw_peers: Sequence[str]) -> Dict[str, str]:
    """Parse and strictly validate ``--peer <role>=https://<host>:<port>`` overrides."""
    peers: Dict[str, str] = {}
    for item in raw_peers or []:
        text = str(item or "").strip()
        if not text:
            continue
        if _UNSAFE_PEER_CHARS.search(text):
            raise SystemExit(f"awnix role: --peer contains unsafe characters: {text!r}")
        if "=" not in text:
            raise SystemExit(
                f"awnix role: --peer wants <role>=https://<host>:<port>, got {text!r}"
            )
        raw_role, url = text.split("=", 1)
        key = raw_role.strip().lower().replace("-", "_")
        canonical = AITHERD_PEER_ALIASES.get(key)
        if not canonical:
            valid = ", ".join(sorted(AITHERD_ROLE_ORDER))
            raise SystemExit(
                f"awnix role: unknown --peer role {raw_role!r} (valid: {valid})"
            )
        url = url.strip().rstrip("/")
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            raise SystemExit(
                f"awnix role: --peer URL for {canonical} must be"
                f" http(s)://<host>[:<port>], got {url!r}"
            )
        if parsed.username or parsed.password:
            raise SystemExit(
                f"awnix role: --peer URL for {canonical} must not embed credentials"
            )
        if parsed.query or parsed.fragment:
            raise SystemExit(
                f"awnix role: --peer URL for {canonical} must not contain query/fragment"
            )
        try:
            port = parsed.port
        except ValueError as exc:
            raise SystemExit(
                f"awnix role: invalid --peer port for {canonical}: {exc}"
            ) from exc
        if port is not None and not (1 <= port <= 65535):
            raise SystemExit(f"awnix role: invalid --peer port {port} for {canonical}")
        peers[canonical] = url
    return peers


def order_core_roles(roles: Sequence[str]) -> List[str]:
    """Sort ``aitherd-core`` role IDs into canonical acyclic DAG stage order."""
    seen: Set[str] = set()
    ordered: List[str] = []
    for r in AITHERD_ROLE_ORDER:
        if r in roles and r not in seen:
            ordered.append(r)
            seen.add(r)
    for r in roles:
        if r in AITHERD_ROLE_SPECS and r not in seen:
            ordered.append(r)
            seen.add(r)
    return ordered


def partition_role_members(
    box: Box, rid: str
) -> Tuple[List[str], List[str], List[str], List[str]]:
    """Split a role bundle's deployed members into absorbed vs isolated boundary.

    Returns ``(absorbed_core_roles, absorbed_legacy_units, boundary_services, boundary_units)``.
    Guarantees ``Secrets``, ``Tunnel``, and ``Veil`` are NEVER absorbed or masked.
    """
    role = box.roles[rid]
    absorbed_roles: List[str] = []
    absorbed_units: List[str] = []
    boundary_services: List[str] = []
    boundary_units: List[str] = []
    isolated_set = set(ISOLATED_BOUNDARY_SERVICES)
    isolated_unit_set = set(ISOLATED_BOUNDARY_UNITS)

    for member in role.get("deploy") or []:
        m = str(member)
        unit = box.services.get(m, {}).get("unit", "aither-" + m.lower()) + ".service"
        if m in isolated_set or unit in isolated_unit_set:
            if m not in boundary_services:
                boundary_services.append(m)
            if unit not in boundary_units:
                boundary_units.append(unit)
            continue
        core_rid = AITHERD_SERVICE_TO_ROLE.get(m)
        if core_rid:
            if core_rid not in absorbed_roles:
                absorbed_roles.append(core_rid)
            if unit not in absorbed_units:
                absorbed_units.append(unit)
        else:
            # Unknown non-core service stays standalone rather than being blindly masked
            if m not in boundary_services:
                boundary_services.append(m)
            if unit not in boundary_units:
                boundary_units.append(unit)

    return order_core_roles(absorbed_roles), absorbed_units, boundary_services, boundary_units


def _active_boundary_units(box: Box) -> List[str]:
    """Return isolated boundary systemd units belonging to currently installed roles."""
    units: List[str] = []
    for rid in sorted(box.installed()):
        if rid not in box.roles:
            continue
        _cr, _au, _bs, b_units = partition_role_members(box, rid)
        for u in b_units:
            if u not in units:
                units.append(u)
    return units


def render_aitherd_resolved_config(
    box: Box,
    enabled_roles: Sequence[str],
    peers: Dict[str, str],
) -> Dict[str, Any]:
    """Build ``/run/aither/aitherd.resolved.json`` conforming to ``lib/aitherd/dag.py``."""
    ordered = order_core_roles([r for r in enabled_roles if r not in peers])
    ports: Dict[str, int] = {}
    for rid in ordered:
        ports[rid] = int(AITHERD_ROLE_SPECS[rid]["port"])
    env: Dict[str, str] = {}
    for peer_rid, url in sorted(peers.items()):
        spec = AITHERD_ROLE_SPECS.get(peer_rid)
        if not spec:
            continue
        for env_key in spec["peer_env"]:
            env[env_key] = url
    return {
        "schema": "aitherd-core-resolved/v1",
        "roles": ordered,
        "bind_host": "0.0.0.0",
        "secrets_sock": box.aitherd_secrets_sock,
        "ports": ports,
        "peers": dict(sorted(peers.items())),
        "env": env,
    }


def render_aitherd_core_yaml(
    box: Box,
    enabled_roles: Sequence[str],
    peers: Dict[str, str],
    waves_migrated: Sequence[int],
    boundary_units: Sequence[str],
) -> str:
    """Render persistent ``/etc/aither/aitherd-core.yaml`` (valid YAML 1.2 & JSON)."""
    ordered = order_core_roles([r for r in enabled_roles if r not in peers])
    doc = {
        "version": 1,
        "runtime": "aitherd" if ordered else "legacy",
        "roles": ordered,
        "waves_migrated": sorted({int(w) for w in waves_migrated}),
        "peers": dict(sorted(peers.items())),
        "ports": {rid: int(AITHERD_ROLE_SPECS[rid]["port"]) for rid in ordered},
        "isolated_boundary_units": list(boundary_units),
        "secrets_sock": box.aitherd_secrets_sock,
        "resolved_config": str(box.aitherd_resolved_config),
        "state_file": str(box.aitherd_state_file),
        "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def render_aitherd_core_alias_dropin(
    enabled_roles: Sequence[str],
    peers: Optional[Dict[str, str]] = None,
) -> str:
    """Render ``aitherd-core.container.d/10-aliases.conf`` preserving legacy DNS names.

    Only advertises aliases for roles hosted locally inside ``aitherd-core``;
    isolated boundary containers (``Secrets``, ``Tunnel``, ``Veil``) and remote
    ``--peer`` roles are NEVER claimed.
    """
    peer_set = set((peers or {}).keys())
    ordered = order_core_roles([r for r in enabled_roles if r not in peer_set])
    forbidden = set(ISOLATED_BOUNDARY_ALIASES)
    aliases: List[str] = ["aitherd-core"]
    for rid in ordered:
        for alias in AITHERD_ROLE_SPECS[rid]["aliases"]:
            if alias not in aliases and alias not in forbidden:
                aliases.append(alias)
    lines = [
        "# Managed by `awnix role migrate` -- dynamic legacy DNS aliases for mixed fleets.",
        "[Container]",
        *[f"NetworkAlias={a}" for a in aliases],
        "",
    ]
    return "\n".join(lines)


def render_aitherd_core_quadlet(
    box: Box,
    enabled_roles: Sequence[str],
    peers: Dict[str, str],
    *,
    include_secrets_dep: bool = True,
) -> str:
    """Render consolidated ``aitherd-core.container`` quadlet (1-container, 3-worker)."""
    ordered = order_core_roles([r for r in enabled_roles if r not in peers])
    roles_csv = ",".join(ordered)
    state_file = str(box.aitherd_state_file)
    state_dir = str(box.aitherd_state_file.parent)

    after_units = ["aither-network.service"]
    wants_units: List[str] = []
    if include_secrets_dep:
        after_units.append("aither-secrets.service")
        wants_units.append("aither-secrets.service")

    exec_parts = [
        "aitherd core",
        f"--roles={roles_csv}",
        f"--config={box.aitherd_resolved_config}",
        f"--secrets-sock={box.aitherd_secrets_sock}",
        "--bind-host=0.0.0.0",
        f"--state-file={state_file}",
    ]
    for peer_rid, url in sorted(peers.items()):
        exec_parts.append(f"--peer={peer_rid}={url}")

    lines = [
        "# Managed by `awnix role` -- aitherd-core consolidated platform container.",
        "[Unit]",
        "Description=AitherOS Core Platform (aitherd core 1-container, 3-worker supervisor)",
        "StartLimitIntervalSec=0",
        f"After={' '.join(after_units)}",
    ]
    if wants_units:
        lines.append(f"Wants={' '.join(wants_units)}")

    lines += [
        "",
        "[Container]",
        "ContainerName=aitherd-core",
        f"Image={box.aitherd_core_image}",
        f"Exec={' '.join(exec_parts)}",
        "Environment=MALLOC_ARENA_MAX=2",
        "Environment=AITHER_MULTI_APP=1",
        "Environment=AITHER_INTERSERVICE_TLS=true",
        "Environment=AITHER_CA_BUNDLE=/app/AitherOS/Library/Data/tls/ca-chain.pem",
        f"Environment=AITHER_SECRETS_SOCK={box.aitherd_secrets_sock}",
    ]
    if "mail_core" in ordered:
        lines.append("Environment=AITHER_MAIL_PORT=8202")
    if "intel_feeds" in ordered:
        lines.append("Environment=AITHER_FEEDS_DATA_DIR=/data/intel-feeds")
    lines.append(f"EnvironmentFile={box.secret_env_dir / 'aitheros-secrets.env'}")

    seen_ports: Set[int] = set()
    for rid in ordered:
        spec = AITHERD_ROLE_SPECS[rid]
        for p in (int(spec["port"]), *[int(ep) for ep in spec["extra_ports"]]):
            if p not in seen_ports:
                seen_ports.add(p)
                lines.append(f"PublishPort=127.0.0.1:{p}:{p}")

    # Vault socket (ro), resolved config (ro), writable state tmpfs, shared Library
    # & TLS (ro), and preserved role data volumes (NEVER /var/lib/aither-secrets or /data/secrets).
    volumes: List[str] = [
        "/run/aither-secrets:/run/aither-secrets:ro",
        f"{box.aitherd_resolved_config.parent}:{box.aitherd_resolved_config.parent}:ro",
        "/var/lib/aitheros/AitherOS/Library:/app/AitherOS/Library:Z",
        "/var/lib/aitheros/AitherOS/Library/Data/tls:/app/AitherOS/Library/Data/tls:ro,Z",
        "/var/lib/aitheros/data:/data:Z",
    ]
    for rid in ordered:
        for vol in AITHERD_ROLE_SPECS[rid]["volumes"]:
            if vol not in volumes and "/data/secrets" not in vol and "aither-secrets" not in vol:
                volumes.append(vol)
    for vol in volumes:
        lines.append(f"Volume={vol}")

    lines += [
        f"Tmpfs={state_dir}:mode=0755",
        "Network=aither-network.network",
        f"HealthCmd=aitherd core health --local-only --state-file={state_file}",
        "HealthInterval=30s",
        "HealthTimeout=10s",
        "HealthRetries=3",
        "HealthStartPeriod=60s",
        "",
        "[Service]",
        "Slice=aither-crit.slice",
        "MemoryHigh=6G",
        "MemoryMax=10G",
        "Restart=always",
        "RestartSec=5",
        "TimeoutStartSec=120",
        "",
        "[Install]",
        "WantedBy=aither-platform.target",
        "",
    ]
    return "\n".join(lines)


def render_aither_platform_target(
    boundary_units: Sequence[str],
    *,
    include_core: bool = True,
) -> str:
    """Render ``aither-platform.target`` coordinating ``aitherd-core`` + boundary units."""
    wants: List[str] = []
    for u in boundary_units:
        if u not in wants:
            wants.append(u)
    if include_core and AITHERD_CORE_UNIT not in wants:
        wants.append(AITHERD_CORE_UNIT)
    lines = [
        "# Managed by `awnix role` -- AitherOS platform target.",
        "[Unit]",
        "Description=AitherOS Platform Target (aitherd-core + isolated boundary containers)",
        "After=network-online.target",
        "Wants=network-online.target",
    ]
    if wants:
        lines.append(f"Wants={' '.join(wants)}")
        lines.append(f"After={' '.join(wants)}")
    lines += [
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ]
    return "\n".join(lines)


def _peered_members(box: Box, rid: str, peers: Dict[str, str]) -> Set[str]:
    """Return service members in ``rid`` delegated to a remote ``--peer``."""
    if not peers:
        return set()
    isolated = set(ISOLATED_BOUNDARY_SERVICES)
    out: Set[str] = set()
    for m in box.roles[rid].get("services") or []:
        ms = str(m)
        if ms in isolated:
            continue
        core_rid = AITHERD_SERVICE_TO_ROLE.get(ms)
        if core_rid and core_rid in peers:
            out.add(ms)
    return out


def render_aitherd_core_env_dropin(
    box: Box,
    role_bundles: Sequence[str],
) -> str:
    """Render ``aitherd-core.container.d/20-role-env.conf`` loading active role env files."""
    lines = [
        "# Managed by `awnix role` -- role EnvironmentFile drop-in for aitherd-core.",
        "[Container]",
        f"EnvironmentFile=-{box.secret_env_dir / BOX_ENV_FILE}",
    ]
    seen: Set[str] = set()
    for rid in sorted(role_bundles):
        if rid and rid not in seen:
            seen.add(rid)
            lines.append(f"EnvironmentFile=-{box.env_dir / (rid + '.env')}")
    lines.append("")
    return "\n".join(lines)


def is_airgap_box(box: Optional[Box] = None) -> bool:
    """True when this host runs the awnix airgap profile (no external DNS/egress)."""
    if os.environ.get("AWNIX_PROFILE", "").strip().lower() == "airgap":
        return True
    if os.environ.get(BOX_MODE_ENV, "").strip().lower() == "airgap":
        return True
    profile_path = _env_path("AWNIX_PROFILE_FILE", PROFILE_PATH_DEFAULT)
    try:
        profile_text = profile_path.read_text(encoding="utf-8") if profile_path.is_file() else ""
    except OSError:
        profile_text = ""
    if profile_text.strip().lower() == "airgap":
        return True
    if box is not None:
        try:
            text = (box.secret_env_dir / BOX_ENV_FILE).read_text(encoding="utf-8")
        except OSError:
            text = ""
        for line in text.splitlines():
            name, sep, value = line.strip().partition("=")
            if sep and name in (BOX_MODE_ENV, "AWNIX_PROFILE"):
                if value.strip().strip('"').strip("'").lower() == "airgap":
                    return True
    return False


def common_network_template(box: Box) -> Path:
    """Canonical shared ``aither-network.network`` template under ``common/``."""
    return box.templates / COMMON_UNITS_SUBDIR / "containers" / AITHER_NETWORK_QUADLET


def common_platform_target_template(box: Box) -> Path:
    """Canonical ``aither-platform.target`` template under ``common/``."""
    return box.templates / COMMON_UNITS_SUBDIR / "system" / AITHER_PLATFORM_TARGET


def render_aither_network_unit(*, airgap: bool = False, disable_dns: bool = False) -> str:
    """Render shared ``aither-network.network`` quadlet (with optional airgap DNS override)."""
    net_lines: List[str] = ["NetworkName=aither-network"]
    if airgap:
        net_lines.append("Internal=true")
        if disable_dns:
            net_lines.append("DisableDNS=true")
    elif disable_dns:
        net_lines.append("DisableDNS=true")
    else:
        net_lines.append("DNS=1.1.1.1")
    return "\n".join([
        "# Managed by `awnix role` -- shared AitherOS Podman network.",
        "[Unit]",
        "Description=AitherOS network: aither-network",
        "",
        "[Network]",
        *net_lines,
        "",
        "[Install]",
        "WantedBy=multi-user.target",
        "",
    ])


def _network_disable_dns_env() -> bool:
    """True when operator explicitly requests Podman ``DisableDNS=true`` via env."""
    return (
        os.environ.get("AWNIX_NETWORK_DISABLE_DNS", "").strip().lower()
        in ("1", "true", "yes")
    )


def render_aither_network_airgap_dropin(
    *, airgap: bool = True, disable_dns: bool = False
) -> str:
    """Render ``aither-network.network.d/10-airgap-dns.conf`` overriding DNS/airgap."""
    lines = [
        "# Managed by `awnix role` -- network DNS/airgap override.",
        "[Network]",
        "DNS=",
    ]
    if airgap:
        lines.append("Internal=true")
    if disable_dns:
        lines.append("DisableDNS=true")
    lines.append("")
    return "\n".join(lines)


def _install_common_network_unit(box: Box, runner: Runner) -> None:
    """Ensure canonical ``aither-network.network`` (and airgap override if active) is installed."""
    airgap = is_airgap_box(box)
    disable_dns = _network_disable_dns_env()
    net_dest = box.quadlet_dir / AITHER_NETWORK_QUADLET
    dropin_dest = box.quadlet_dir / f"{AITHER_NETWORK_QUADLET}.d" / AITHER_NETWORK_AIRGAP_DROPIN
    if airgap or disable_dns:
        runner.write_file(
            net_dest,
            render_aither_network_unit(airgap=airgap, disable_dns=disable_dns),
            mode=0o644,
        )
        runner.write_file(
            dropin_dest,
            render_aither_network_airgap_dropin(airgap=airgap, disable_dns=disable_dns),
            mode=0o644,
        )
        return
    if not net_dest.is_file():
        tpl = common_network_template(box)
        if tpl.is_file():
            text = tpl.read_text(encoding="utf-8").replace("\r\n", "\n")
        else:
            text = render_aither_network_unit()
        runner.write_file(net_dest, text, mode=0o644)


def _aitherd_required_host_dirs(box: Box, local_roles: Sequence[str]) -> List[str]:
    """Return writable/bind-mounted host directories required by ``aitherd-core.container``."""
    dirs: List[str] = [
        str(box.aitherd_resolved_config.parent),
        "/var/lib/aitheros/AitherOS/Library/Data/tls",
        "/var/lib/aitheros/data",
    ]
    for rid in order_core_roles(local_roles):
        for vol in AITHERD_ROLE_SPECS[rid]["volumes"]:
            src = vol.split(":", 1)[0]
            if (
                src.startswith("/")
                and src not in dirs
                and "aither-secrets" not in src
                and "/data/secrets" not in src
            ):
                dirs.append(src)
    return dirs


def _active_aitherd_role_bundles(
    box: Box,
    *,
    include: Sequence[str] = (),
    exclude: Sequence[str] = (),
) -> List[str]:
    """Return sorted role bundle IDs managed by ``aitherd-core``."""
    ex = set(exclude)
    bundles: Set[str] = set()
    for rid, info in box.installed().items():
        if rid in ex or rid not in box.roles:
            continue
        if str((info or {}).get("runtime") or "legacy").strip().lower() == "aitherd":
            bundles.add(rid)
    for rid in include:
        if rid not in ex and rid in box.roles:
            bundles.add(rid)
    return sorted(bundles)


def _aitherd_managed_paths(box: Box) -> Dict[str, Path]:
    dropin_dir = box.quadlet_dir / "aitherd-core.container.d"
    return {
        "yaml": box.aitherd_config,
        "resolved": box.aitherd_resolved_config,
        "quadlet": box.quadlet_dir / "aitherd-core.container",
        "aliases": dropin_dir / AITHERD_ALIAS_DROPIN_NAME,
        "env_dropin": dropin_dir / AITHERD_ENV_DROPIN_NAME,
        "legacy_aliases": dropin_dir / AITHERD_LEGACY_ALIAS_DROPIN_NAME,
        "target": box.unit_dir / AITHER_PLATFORM_TARGET,
    }


def _snapshot_files(paths: Dict[str, Path]) -> Dict[str, Tuple[Path, bool, Optional[str]]]:
    snap: Dict[str, Tuple[Path, bool, Optional[str]]] = {}
    for key, p in paths.items():
        if p.is_file():
            try:
                snap[key] = (p, True, p.read_text(encoding="utf-8"))
            except OSError:
                snap[key] = (p, False, None)
        else:
            snap[key] = (p, False, None)
    return snap


def _restore_file_snapshot(
    snap: Dict[str, Tuple[Path, bool, Optional[str]]], runner: Runner
) -> None:
    for key, (p, existed, content) in snap.items():
        if existed and content is not None:
            mode = 0o640 if key in ("yaml", "resolved") else 0o644
            runner.write_file(p, content, mode=mode)
        else:
            runner.remove_file(p)


def _write_aitherd_artifacts(
    box: Box,
    runner: Runner,
    enabled_roles: Sequence[str],
    peers: Dict[str, str],
    waves_migrated: Sequence[int],
    boundary_units: Sequence[str],
    role_bundles: Optional[Sequence[str]] = None,
) -> None:
    """Write aitherd-core config, resolved JSON, quadlet, drop-ins, network, and target."""
    paths = _aitherd_managed_paths(box)
    local_roles = order_core_roles([r for r in enabled_roles if r not in peers])
    active_bundles = (
        list(role_bundles)
        if role_bundles is not None
        else _active_aitherd_role_bundles(box)
    )
    resolved_doc = render_aitherd_resolved_config(box, local_roles, peers)
    yaml_txt = render_aitherd_core_yaml(
        box, local_roles, peers, waves_migrated, boundary_units
    )
    runner.write_file(paths["yaml"], yaml_txt, mode=0o640)
    runner.write_file(
        paths["resolved"],
        json.dumps(resolved_doc, indent=2, sort_keys=True) + "\n",
        mode=0o640,
    )
    if local_roles:
        host_dirs = _aitherd_required_host_dirs(box, local_roles)
        if host_dirs:
            runner.run(["mkdir", "-p"] + host_dirs)
        _install_common_network_unit(box, runner)
        quadlet_txt = render_aitherd_core_quadlet(
            box,
            local_roles,
            peers,
            include_secrets_dep=(
                "aither-secrets.service" in boundary_units or "identity" in box.installed()
            ),
        )
        aliases_txt = render_aitherd_core_alias_dropin(local_roles, peers=peers)
        env_dropin_txt = render_aitherd_core_env_dropin(box, active_bundles)
        target_txt = render_aither_platform_target(boundary_units, include_core=True)
        runner.write_file(paths["quadlet"], quadlet_txt, mode=0o644)
        runner.write_file(paths["aliases"], aliases_txt, mode=0o644)
        runner.write_file(paths["env_dropin"], env_dropin_txt, mode=0o644)
        if paths["legacy_aliases"].is_file():
            runner.remove_file(paths["legacy_aliases"])
        runner.write_file(paths["target"], target_txt, mode=0o644)
    else:
        runner.remove_file(paths["aliases"])
        runner.remove_file(paths["env_dropin"])
        if paths["legacy_aliases"].is_file():
            runner.remove_file(paths["legacy_aliases"])
        runner.write_file(
            paths["target"],
            render_aither_platform_target(boundary_units, include_core=False),
            mode=0o644,
        )


def _aitherd_health_gate(
    box: Box, enabled_roles: Sequence[str], runner: Runner
) -> Tuple[bool, str]:
    """Run ``aitherd core health --local-only`` with retries."""
    ordered = order_core_roles(enabled_roles)
    if not ordered:
        return True, "no local aitherd-core roles"
    argv = [
        box.aitherd_bin,
        "core",
        "health",
        "--local-only",
        "--state-file",
        str(box.aitherd_state_file),
        "--roles",
        ",".join(ordered),
    ]
    last_out = ""
    for attempt in range(box.health_attempts):
        rc, out = runner.run(argv, mutating=True)
        if rc == 0:
            runner.say(f"  health: aitherd-core ({','.join(ordered)}) -> ok")
            return True, "ok"
        last_out = out.strip()[:300]
        if attempt + 1 < box.health_attempts:
            runner.sleep(5)
    runner.say(f"  health: aitherd-core ({','.join(ordered)}) -> FAILED ({last_out or 'non-zero'})")
    return False, last_out or "aitherd core health --local-only failed"


def _select_waves(wave_arg: str, target: str) -> List[Tuple[int, Tuple[str, ...]]]:
    """Return ordered list of ``(wave_num, role_ids)`` for the requested ``--wave`` & ``--to``."""
    w = str(wave_arg or "all").strip().lower()
    if w == "all":
        selected = list(MIGRATION_WAVES)
        if target == "legacy":
            selected.reverse()
        return selected
    if w in ("1", "2", "3", "4"):
        num = int(w)
        return [item for item in MIGRATION_WAVES if item[0] == num]
    raise SystemExit(f"awnix role migrate: --wave must be 1|2|3|4|all, got {wave_arg!r}")


def _wave_roles_for_target(
    box: Box,
    wave_roles: Sequence[str],
    target: str,
) -> List[str]:
    """Return roles in ``wave_roles`` that are installed and need cutover to ``target``."""
    installed = box.installed()
    out: List[str] = []
    for rid in wave_roles:
        if rid not in box.roles or rid not in installed:
            continue
        cur_rt = str((installed.get(rid) or {}).get("runtime") or "legacy").strip().lower()
        if target == "aitherd" and cur_rt != "aitherd":
            out.append(rid)
        elif target == "legacy" and cur_rt == "aitherd":
            out.append(rid)
    return out


def _rollback_wave_to_legacy(
    box: Box,
    runner: Runner,
    wave_num: int,
    wave_roles: Sequence[str],
    absorbed_units: Sequence[str],
    boundary_units: Sequence[str],
    prev_core_roles: Sequence[str],
    prev_state: Dict[str, Any],
    file_snap: Dict[str, Tuple[Path, bool, Optional[str]]],
    reason: str,
) -> int:
    """Automatic instant rollback when a migration wave fails health or start."""
    runner.say(f"ROLLBACK wave {wave_num}: {reason}")
    _restore_file_snapshot(file_snap, runner)

    if prev_core_roles:
        runner.run(["systemctl", "daemon-reload"])
        runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
    else:
        runner.run(["systemctl", "stop", AITHERD_CORE_UNIT])
        runner.run(["systemctl", "mask", AITHERD_CORE_UNIT])
        runner.run(["systemctl", "disable", AITHER_PLATFORM_TARGET])

    # Unmask & restart ONLY the wave's absorbed legacy quadlets (boundary units
    # were never masked; ensure they remain active too).
    safe_unmask = [u for u in absorbed_units if u not in ISOLATED_BOUNDARY_UNITS]
    if safe_unmask:
        runner.run(["systemctl", "unmask"] + safe_unmask)
        runner.run(["systemctl", "daemon-reload"])
        runner.run(["systemctl", "start"] + safe_unmask)
    if boundary_units:
        runner.run(["systemctl", "start"] + list(boundary_units))

    legacy_failed: List[str] = []
    for rid in wave_roles:
        legacy_failed.extend(health_gate(box, rid, runner))

    # Restore previous state cleanly and record rollback audit metadata
    box.state = copy.deepcopy(prev_state)
    box.state.setdefault("roles", {})
    box.state["migration"] = {
        "runtime": "aitherd" if prev_core_roles else "legacy",
        "status": "rolled_back",
        "last_rollback": {
            "at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "wave": wave_num,
            "roles": list(wave_roles),
            "reason": reason,
            "restored_core_roles": list(prev_core_roles),
            "legacy_health_ok": len(legacy_failed) == 0,
            "legacy_health_failed": legacy_failed,
        },
    }
    box.save_state(runner)
    runner.say(
        f"ROLLBACK wave {wave_num} complete: restored legacy units "
        f"{', '.join(safe_unmask) or 'none'} "
        f"(legacy health: {'ok' if not legacy_failed else 'FAILED: ' + ', '.join(legacy_failed)})"
    )
    return 1


def cmd_migrate(
    box: Box,
    runner: Runner,
    target: str,
    wave: str = "all",
    peers: Optional[Dict[str, str]] = None,
    skip_backup_for_test: bool = False,
) -> int:
    """Rolling 4-wave cutover between legacy quadlets and ``aitherd-core`` with instant rollback."""
    if target not in ("aitherd", "legacy"):
        raise SystemExit(f"awnix role migrate: --to must be aitherd|legacy, got {target!r}")
    peer_map = dict(peers or {})
    selected_waves = _select_waves(wave, target)

    if not box.installed():
        runner.say(
            f"REFUSED: no installed roles recorded in {box.state_path}; "
            "install roles with `awnix role add` first"
        )
        return 1

    # Merge any previously saved peer overrides with explicit CLI --peer args
    aitherd_state = dict(box.state.get("aitherd") or {})
    merged_peers: Dict[str, str] = dict(aitherd_state.get("peers") or {})
    merged_peers.update(peer_map)

    if target == "aitherd":
        return _migrate_to_aitherd(
            box, runner, selected_waves, merged_peers, skip_backup_for_test
        )
    return _migrate_to_legacy(
        box, runner, selected_waves, merged_peers, skip_backup_for_test
    )


def _migrate_to_aitherd(
    box: Box,
    runner: Runner,
    selected_waves: Sequence[Tuple[int, Tuple[str, ...]]],
    peers: Dict[str, str],
    skip_backup_for_test: bool,
) -> int:
    any_work = False
    for wave_num, canonical_roles in selected_waves:
        wave_roles = _wave_roles_for_target(box, canonical_roles, "aitherd")
        if not wave_roles:
            runner.say(
                f"wave {wave_num}: no pending legacy roles"
                f" ({', '.join(canonical_roles)}) -- skipping"
            )
            continue
        any_work = True
        runner.say(f"wave {wave_num} (--to=aitherd): migrating {', '.join(wave_roles)}")

        # 1. Pre-migration backup gate for EVERY role in the wave BEFORE any mutation.
        if skip_backup_for_test:
            runner.say(f"  wave {wave_num}: backup skipped (--skip-backup-for-test)")
        else:
            for rid in wave_roles:
                ok, msg = run_hook(box, rid, "backup", runner)
                runner.say(f"  backup[{rid}]: {msg}")
                if not ok:
                    runner.say(
                        f"REFUSED: pre-migration backup failed for {rid} in wave {wave_num} "
                        "-- aborting with zero unit mutations"
                    )
                    return 1

        # Snapshot pre-wave state and managed files for atomic rollback
        prev_state = copy.deepcopy(box.state)
        managed_paths = _aitherd_managed_paths(box)
        file_snap = _snapshot_files(managed_paths)

        aitherd_state = dict(box.state.get("aitherd") or {})
        prev_core_roles = order_core_roles(list(aitherd_state.get("enabled_roles") or []))
        prev_waves = sorted({int(w) for w in (aitherd_state.get("waves") or [])})

        wave_core_roles: List[str] = []
        wave_absorbed_units: List[str] = []
        wave_boundary_units: List[str] = []
        for rid in wave_roles:
            c_roles, a_units, _b_svcs, b_units = partition_role_members(box, rid)
            for cr in c_roles:
                if cr not in wave_core_roles:
                    wave_core_roles.append(cr)
            for u in a_units:
                if u not in wave_absorbed_units and u not in ISOLATED_BOUNDARY_UNITS:
                    wave_absorbed_units.append(u)
            for bu in b_units:
                if bu not in wave_boundary_units:
                    wave_boundary_units.append(bu)

        next_core_roles = order_core_roles(prev_core_roles + wave_core_roles)
        local_core_roles = order_core_roles([r for r in next_core_roles if r not in peers])
        all_boundary_units = _active_boundary_units(box)
        for bu in wave_boundary_units:
            if bu not in all_boundary_units:
                all_boundary_units.append(bu)
        next_waves = sorted(set(prev_waves + [wave_num]))

        # 2. Write aitherd-core config, resolved JSON, quadlet, env & alias drop-ins, and network
        next_bundles = _active_aitherd_role_bundles(box, include=wave_roles)
        _write_aitherd_artifacts(
            box,
            runner,
            local_core_roles,
            peers,
            next_waves,
            all_boundary_units,
            role_bundles=next_bundles,
        )

        # 3. Stop & mask ONLY absorbed legacy quadlets (volumes & boundary units untouched)
        if wave_absorbed_units:
            rc_stop, out_stop = runner.run(["systemctl", "stop"] + wave_absorbed_units)
            if rc_stop != 0:
                return _rollback_wave_to_legacy(
                    box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                    prev_core_roles, prev_state, file_snap,
                    f"systemctl stop legacy units failed (rc={rc_stop}: {out_stop.strip()[:200]})",
                )
            rc_mask, out_mask = runner.run(["systemctl", "mask"] + wave_absorbed_units)
            if rc_mask != 0:
                return _rollback_wave_to_legacy(
                    box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                    prev_core_roles, prev_state, file_snap,
                    f"systemctl mask legacy units failed (rc={rc_mask}: {out_mask.strip()[:200]})",
                )

        # Ensure isolated boundary containers (secrets, tunnel, veil) stay active
        if wave_boundary_units:
            runner.run(["systemctl", "unmask"] + wave_boundary_units)
            rc_b, out_b = runner.run(["systemctl", "start"] + wave_boundary_units)
            if rc_b != 0:
                return _rollback_wave_to_legacy(
                    box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                    prev_core_roles, prev_state, file_snap,
                    f"isolated boundary start failed (rc={rc_b}: {out_b.strip()[:200]})",
                )

        # 4. Reload systemd, enable aither-platform.target, start aitherd-core, health_gate()
        runner.run(["systemctl", "daemon-reload"])
        if local_core_roles:
            runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
            runner.run(["systemctl", "unmask", AITHERD_CORE_UNIT])
            rc_core, out_core = runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
            if rc_core != 0:
                return _rollback_wave_to_legacy(
                    box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                    prev_core_roles, prev_state, file_snap,
                    f"start {AITHERD_CORE_UNIT} failed (rc={rc_core}: {out_core.strip()[:200]})",
                )
            ok_core, core_why = _aitherd_health_gate(box, local_core_roles, runner)
            if not ok_core:
                return _rollback_wave_to_legacy(
                    box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                    prev_core_roles, prev_state, file_snap,
                    f"aitherd core health gate failed: {core_why}",
                )

        # Per-role endpoint health checks (Veil plain HTTP :3000, MailCore :8202, etc.),
        # skipping only individual members delegated via --peer while still probing
        # local boundary containers and non-peered members.
        failed_members: List[str] = []
        for rid in wave_roles:
            peered = _peered_members(box, rid, peers)
            failed_members.extend(health_gate(box, rid, runner, skip_members=peered))
        if failed_members:
            return _rollback_wave_to_legacy(
                box, runner, wave_num, wave_roles, wave_absorbed_units, wave_boundary_units,
                prev_core_roles, prev_state, file_snap,
                f"role health_gate failed for {', '.join(failed_members)}",
            )

        # 5. Commit wave state atomically
        now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        for rid in wave_roles:
            entry = box.installed().setdefault(rid, {})
            entry["runtime"] = "aitherd"
            entry["migrated_at"] = now_iso
            entry["migrated_wave"] = wave_num
        # Carried-only `backup` (Recover) lives inside SecurityCore (Wave 3 identity)
        if "identity" in wave_roles and "backup" in box.installed():
            box.installed()["backup"]["runtime"] = "aitherd"
            box.installed()["backup"]["migrated_at"] = now_iso
            box.installed()["backup"]["migrated_wave"] = wave_num
        box.state["aitherd"] = {
            "enabled_roles": local_core_roles,
            "peers": dict(sorted(peers.items())),
            "waves": next_waves,
            "isolated_boundary_units": all_boundary_units,
            "updated_at": now_iso,
        }
        box.state["migration"] = {
            "runtime": "aitherd",
            "status": "ok",
            "last_wave": wave_num,
            "updated_at": now_iso,
        }
        box.save_state(runner)
        runner.say(f"  wave {wave_num}: cutover to aitherd-core succeeded")

    if not any_work:
        runner.say(
            "migrate --to=aitherd: nothing to migrate"
            " (selected wave roles already on aitherd or not installed)"
        )
    elif not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0


def _restore_aitherd_on_legacy_fail(
    box: Box,
    runner: Runner,
    wave_num: int,
    wave_absorbed_units: Sequence[str],
    file_snap: Dict[str, Tuple[Path, bool, Optional[str]]],
    prev_state: Dict[str, Any],
    reason: str,
) -> int:
    runner.say(f"ROLLBACK (--to=legacy wave {wave_num}): {reason} -- restoring aitherd-core")
    if wave_absorbed_units:
        runner.run(["systemctl", "stop"] + list(wave_absorbed_units))
        runner.run(["systemctl", "mask"] + list(wave_absorbed_units))
    _restore_file_snapshot(file_snap, runner)
    runner.run(["systemctl", "daemon-reload"])
    runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
    runner.run(["systemctl", "unmask", AITHERD_CORE_UNIT])
    runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
    box.state = copy.deepcopy(prev_state)
    box.save_state(runner)
    return 1


def _ensure_legacy_units_for_role(
    box: Box, rid: str, runner: Runner
) -> Tuple[bool, str]:
    """Materialize missing legacy `.container` quadlets and env drop-in for ``rid``."""
    role = box.roles[rid]
    deploy = [str(m) for m in role.get("deploy") or []]
    if not deploy:
        return True, "no units to deploy"
    env_file = box.env_dir / f"{rid}.env"
    if not env_file.is_file():
        cfg = dict((box.installed().get(rid) or {}).get("config") or {})
        runner.write_file(
            env_file, render_env(rid, role, cfg, box_identity(box)), mode=0o640
        )
    missing: List[Tuple[str, str]] = []
    for m in deploy:
        unit_base = box.services.get(m, {}).get("unit", "aither-" + m.lower())
        if not (box.quadlet_dir / f"{unit_base}.container").is_file():
            missing.append((m, unit_base))
    use_generator = box.generator.is_file()
    if missing:
        if use_generator:
            stage = box.staging / rid
            gen_argv = [
                box.python,
                str(box.generator),
                "--runtime",
                "legacy",
                "--for",
                ",".join(deploy),
                "--out",
                str(stage),
                "--entitle",
            ]
            if is_airgap_box(box):
                gen_argv.append("--airgap")
            rc, out = runner.run(gen_argv)
            if rc != 0:
                return False, f"legacy unit generation for {rid} rc={rc} {out[-400:]}"
            runner.run(["cp", "-rf", f"{stage}/containers/.", f"{box.quadlet_dir}/"])
            if (stage / "system").is_dir():
                runner.run(["cp", "-rf", f"{stage}/system/.", f"{box.unit_dir}/"])
        else:
            stage = box.templates / rid
            manifest, why = read_json(stage / "manifest.json")
            if manifest is None:
                return False, f"no legacy template for {rid} ({stage / 'manifest.json'} is {why})"
            dirs = [str(d) for d in manifest.get("host_dirs") or []]
            if dirs:
                runner.run(["mkdir", "-p"] + dirs)
            for _m, unit_base in missing:
                src = stage / "containers" / f"{unit_base}.container"
                if not src.is_file():
                    return False, f"missing legacy quadlet template {src}"
                runner.write_file(
                    box.quadlet_dir / f"{unit_base}.container",
                    src.read_text(encoding="utf-8").replace("\r\n", "\n"),
                    mode=0o644,
                )
    for m in deploy:
        unit_base = box.services.get(m, {}).get("unit", "aither-" + m.lower())
        dropin = box.quadlet_dir / f"{unit_base}.container.d" / "50-awnix-role.conf"
        if not dropin.is_file():
            runner.write_file(
                dropin, f"[Container]\nEnvironmentFile={env_file}\n", mode=0o644
            )
    _install_common_network_unit(box, runner)
    return True, "ok"


def _migrate_to_legacy(
    box: Box,
    runner: Runner,
    selected_waves: Sequence[Tuple[int, Tuple[str, ...]]],
    peers: Dict[str, str],
    skip_backup_for_test: bool,
) -> int:
    any_work = False
    for wave_num, canonical_roles in selected_waves:
        wave_roles = _wave_roles_for_target(box, canonical_roles, "legacy")
        if not wave_roles:
            runner.say(
                f"wave {wave_num}: no aitherd-managed roles"
                f" ({', '.join(canonical_roles)}) -- skipping"
            )
            continue
        any_work = True
        runner.say(f"wave {wave_num} (--to=legacy): rolling back {', '.join(wave_roles)}")

        if skip_backup_for_test:
            runner.say(f"  wave {wave_num}: backup skipped (--skip-backup-for-test)")
        else:
            for rid in wave_roles:
                ok, msg = run_hook(box, rid, "backup", runner)
                runner.say(f"  backup[{rid}]: {msg}")
                if not ok:
                    runner.say(
                        f"REFUSED: pre-rollback backup failed for {rid} in wave {wave_num} "
                        "-- aborting with zero unit mutations"
                    )
                    return 1

        prev_state = copy.deepcopy(box.state)
        managed_paths = _aitherd_managed_paths(box)
        file_snap = _snapshot_files(managed_paths)

        aitherd_state = dict(box.state.get("aitherd") or {})
        current_core_roles = order_core_roles(list(aitherd_state.get("enabled_roles") or []))
        current_waves = sorted({int(w) for w in (aitherd_state.get("waves") or [])})

        wave_core_roles: List[str] = []
        wave_absorbed_units: List[str] = []
        wave_boundary_units: List[str] = []
        for rid in wave_roles:
            c_roles, a_units, _b_svcs, b_units = partition_role_members(box, rid)
            wave_core_roles.extend(cr for cr in c_roles if cr not in wave_core_roles)
            wave_absorbed_units.extend(
                u
                for u in a_units
                if u not in wave_absorbed_units and u not in ISOLATED_BOUNDARY_UNITS
            )
            wave_boundary_units.extend(bu for bu in b_units if bu not in wave_boundary_units)

        remaining_core_roles = order_core_roles(
            [r for r in current_core_roles if r not in set(wave_core_roles)]
        )
        remaining_waves = [w for w in current_waves if w != wave_num]
        all_boundary_units = _active_boundary_units(box)

        # Materialize missing legacy quadlets + env drop-ins BEFORE stopping aitherd-core
        # (fresh Phase 3 runtime=aitherd boxes never wrote absorbed legacy `.container` files).
        if wave_absorbed_units:
            for rid in wave_roles:
                ok_u, why_u = _ensure_legacy_units_for_role(box, rid, runner)
                if not ok_u:
                    runner.say(
                        f"REFUSED: cannot prepare legacy units for {rid} in wave {wave_num}: "
                        f"{why_u} -- aborting with aitherd-core untouched"
                    )
                    return 1

        # Update or stop/mask aitherd-core FIRST so it releases the wave's ports & aliases
        remaining_bundles = _active_aitherd_role_bundles(box, exclude=wave_roles)
        _write_aitherd_artifacts(
            box,
            runner,
            remaining_core_roles,
            peers,
            remaining_waves,
            all_boundary_units,
            role_bundles=remaining_bundles,
        )
        runner.run(["systemctl", "daemon-reload"])
        if remaining_core_roles:
            rc_core, out_core = runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
            if rc_core != 0:
                return _restore_aitherd_on_legacy_fail(
                    box, runner, wave_num, wave_absorbed_units, file_snap, prev_state,
                    f"restart {AITHERD_CORE_UNIT} rc={rc_core} {out_core.strip()[:200]}",
                )
        else:
            runner.run(["systemctl", "stop", AITHERD_CORE_UNIT])
            runner.run(["systemctl", "mask", AITHERD_CORE_UNIT])
            runner.run(["systemctl", "disable", AITHER_PLATFORM_TARGET])

        # Unmask and restart the wave's legacy quadlets (volumes preserved!)
        if wave_absorbed_units:
            runner.run(["systemctl", "unmask"] + wave_absorbed_units)
            runner.run(["systemctl", "daemon-reload"])
            existing_tiers = [t for t in TIER_TARGETS if (box.unit_dir / t).is_file()]
            if existing_tiers:
                runner.run(["systemctl", "enable"] + existing_tiers)
            else:
                plat_dest = box.unit_dir / AITHER_PLATFORM_TARGET
                if not plat_dest.is_file():
                    plat_tpl = common_platform_target_template(box)
                    if plat_tpl.is_file():
                        runner.write_file(
                            plat_dest,
                            plat_tpl.read_text(encoding="utf-8").replace("\r\n", "\n"),
                            mode=0o644,
                        )
                if plat_dest.is_file():
                    runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
            rc_start, out_start = runner.run(["systemctl", "start"] + wave_absorbed_units)
            if rc_start != 0:
                return _restore_aitherd_on_legacy_fail(
                    box, runner, wave_num, wave_absorbed_units, file_snap, prev_state,
                    f"start legacy units in wave {wave_num}"
                    f" rc={rc_start} {out_start.strip()[:200]}",
                )
        if wave_boundary_units:
            runner.run(["systemctl", "start"] + wave_boundary_units)

        failed_members: List[str] = []
        for rid in wave_roles:
            failed_members.extend(health_gate(box, rid, runner))
        if failed_members:
            return _restore_aitherd_on_legacy_fail(
                box, runner, wave_num, wave_absorbed_units, file_snap, prev_state,
                f"legacy health_gate failed for {', '.join(failed_members)} in wave {wave_num}",
            )

        now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        for rid in wave_roles:
            entry = box.installed().setdefault(rid, {})
            entry["runtime"] = "legacy"
            entry.pop("migrated_wave", None)
        if "identity" in wave_roles and "backup" in box.installed():
            box.installed()["backup"]["runtime"] = "legacy"
            box.installed()["backup"].pop("migrated_wave", None)
        box.state["aitherd"] = {
            "enabled_roles": remaining_core_roles,
            "peers": dict(sorted(peers.items())),
            "waves": remaining_waves,
            "isolated_boundary_units": all_boundary_units,
            "updated_at": now_iso,
        }
        box.state["migration"] = {
            "runtime": "aitherd" if remaining_core_roles else "legacy",
            "status": "ok",
            "last_wave": wave_num,
            "updated_at": now_iso,
        }
        box.save_state(runner)
        runner.say(f"  wave {wave_num}: restored to legacy quadlets")

    if not any_work:
        runner.say(
            "migrate --to=legacy: nothing to roll back (selected wave roles already on legacy)"
        )
    elif not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0


# ── verbs ─────────────────────────────────────────────────────────────────────

def cmd_list(box: Box, runner: Runner) -> int:
    hdr = f"{'ROLE':<20} {'RING':<9} {'STATE':<10} {'LICENCE':<8} {'ENTITLEMENT':<30} SERVICES"
    runner.say(hdr)
    for rid in sorted(box.roles):
        r = box.roles[rid]
        ok, _ = box.entitled(rid)
        state = "installed" if rid in box.installed() else "available"
        ents = ",".join(r.get("entitlement") or [])
        svcs_s = ", ".join(r.get("services") or [])
        runner.say(
            f"{rid:<20} {r.get('ring', ''):<9} {state:<10} "
            f"{'ok' if ok else 'DENIED':<8} {ents:<30} {svcs_s}"
        )
    return 0


def cmd_status(box: Box, runner: Runner, rid: Optional[str]) -> int:
    ids = [rid] if rid else sorted(box.roles)
    worst = 0
    for x in ids:
        if x not in box.roles:
            raise SystemExit(f"awnix role: unknown role {x!r}")
        inst = box.installed().get(x)
        rt = str((inst or {}).get("runtime") or "legacy")
        rt_tag = f" runtime={rt}" if inst and rt != "legacy" else ""
        summary = f"installed {inst.get('installed_at')}{rt_tag}" if inst else "not installed"
        runner.say(f"{x}: {summary}")
        if inst and rt == "aitherd":
            c_roles, _a_units, _b_svcs, b_units = partition_role_members(box, x)
            check_units = ([AITHERD_CORE_UNIT] if c_roles else []) + list(b_units)
        else:
            check_units = box.units(x)
        for u in check_units:
            rc, out = runner.run(["systemctl", "is-active", u], mutating=False)
            active = (out.strip().splitlines() or ["unknown"])[0]
            runner.say(f"  {u:<44} {active}")
            if inst and rc != 0:
                worst = 1
        ok, why = box.entitled(x)
        runner.say("  licence: " + ("ok" if ok else "DENIED") + " -- " + "; ".join(why))
    return worst


def cmd_add(
    box: Box,
    runner: Runner,
    rid: str,
    sets: Dict[str, str],
    runtime: str = "aitherd",
    peers: Optional[Dict[str, str]] = None,
) -> int:
    if runtime not in ("legacy", "aitherd"):
        raise SystemExit(f"awnix role add: --runtime must be aitherd|legacy, got {runtime!r}")
    peer_map = dict(peers or {})
    plan = box.closure(rid)
    todo = [x for x in plan if x not in box.installed()]
    if not todo:
        runner.say(f"{rid} is already installed")
        return 0
    runner.say(f"add {rid}: install order {' -> '.join(todo)}"
               + (f" (already installed: {', '.join(x for x in plan if x not in todo)})"
                  if len(todo) < len(plan) else ""))
    # Refuse BEFORE touching anything: licence for every role in the closure,
    # config for the requested role.
    errors: List[str] = []
    configs: Dict[str, Dict[str, str]] = {}
    for x in todo:
        ok, why = box.entitled(x)
        if not ok:
            errors += why
        prior = (box.installed().get(x) or {}).get("config") or {}
        vals, errs = resolve_config(x, box.roles[x], prior, sets if x == rid else {})
        configs[x] = vals
        errors += errs
    use_generator = box.generator.is_file()
    for x in todo:
        if runtime == "legacy":
            needs_units = bool(box.roles[x].get("deploy"))
        else:
            _cr, _au, b_svcs, _bu = partition_role_members(box, x)
            needs_units = bool(b_svcs)
        if needs_units and not use_generator \
                and not (box.templates / x / "manifest.json").is_file():
            errors.append(f"{x}: no unit source -- neither the generator ({box.generator}) nor "
                          f"shipped templates ({box.templates / x}) exist on this box")
    if errors:
        for e in errors:
            runner.say("REFUSED: " + e)
        return 1
    for x in todo:
        role = box.roles[x]
        deploy = [str(m) for m in role.get("deploy") or []]
        state_volumes: List[str] = []
        env_file = box.env_dir / f"{x}.env"
        runner.write_file(env_file, render_env(x, role, configs[x], box_identity(box)), mode=0o640)
        if runtime == "aitherd" and deploy:
            c_roles, _a_units, b_svcs, b_units = partition_role_members(box, x)
            _install_common_network_unit(box, runner)
            if b_svcs:
                if use_generator:
                    stage = box.staging / x
                    gen_argv = [
                        box.python, str(box.generator), "--for", ",".join(b_svcs),
                        "--out", str(stage), "--entitle",
                    ]
                    if is_airgap_box(box):
                        gen_argv.append("--airgap")
                    rc, out = runner.run(gen_argv)
                    if rc != 0:
                        runner.say(
                            f"FAILED: unit generation for {x} boundary rc={rc}\n{out[-2000:]}"
                        )
                        return 1
                else:
                    stage = box.templates / x
                    manifest, why = read_json(stage / "manifest.json")
                    if manifest is None:
                        runner.say(f"FAILED: {stage / 'manifest.json'} is {why}")
                        return 1
                    state_volumes = [str(v) for v in manifest.get("state_volumes") or []]
                    dirs = [str(d) for d in manifest.get("host_dirs") or []]
                    if dirs:
                        runner.run(["mkdir", "-p"] + dirs)
                for m in b_svcs:
                    unit_base = box.services.get(m, {}).get("unit", "aither-" + m.lower())
                    runner.run(
                        [
                            "cp",
                            "-f",
                            f"{stage}/containers/{unit_base}.container",
                            f"{box.quadlet_dir}/",
                        ]
                    )
                    runner.write_file(
                        box.quadlet_dir / f"{unit_base}.container.d" / "50-awnix-role.conf",
                                      f"[Container]\nEnvironmentFile={env_file}\n")
                runner.run(["systemctl", "unmask"] + b_units)
                runner.run(["systemctl", "daemon-reload"])
                rc_b, out_b = runner.run(["systemctl", "start"] + b_units)
                if rc_b != 0:
                    runner.say(f"FAILED: start {x} boundary rc={rc_b} {out_b.strip()[:400]}")
                    return 1
            aitherd_state = dict(box.state.get("aitherd") or {})
            merged_peers = dict(aitherd_state.get("peers") or {})
            merged_peers.update(peer_map)
            prev_core = order_core_roles(list(aitherd_state.get("enabled_roles") or []))
            next_core = order_core_roles(
                [r for r in (prev_core + c_roles) if r not in merged_peers]
            )
            all_boundary = _active_boundary_units(box)
            for bu in b_units:
                if bu not in all_boundary:
                    all_boundary.append(bu)
            existing_waves = sorted({int(w) for w in (aitherd_state.get("waves") or [])})
            next_bundles = _active_aitherd_role_bundles(box, include=[x])
            if next_core:
                _write_aitherd_artifacts(
                    box,
                    runner,
                    next_core,
                    merged_peers,
                    existing_waves,
                    all_boundary,
                    role_bundles=next_bundles,
                )
                runner.run(["systemctl", "daemon-reload"])
                runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
                runner.run(["systemctl", "unmask", AITHERD_CORE_UNIT])
                rc_c, out_c = runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
                if rc_c != 0:
                    runner.say(
                        f"FAILED: start {AITHERD_CORE_UNIT} for {x} rc={rc_c} {out_c.strip()[:400]}"
                    )
                    return 1
                ok_c, why_c = _aitherd_health_gate(box, next_core, runner)
                if not ok_c:
                    runner.say(f"FAILED: {AITHERD_CORE_UNIT} unhealthy for {x}: {why_c}")
                    return 1
            elif all_boundary:
                runner.write_file(
                    box.unit_dir / AITHER_PLATFORM_TARGET,
                    render_aither_platform_target(all_boundary, include_core=False),
                    mode=0o644,
                )
                runner.run(["systemctl", "daemon-reload"])
                runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
            bad = health_gate(box, x, runner, skip_members=_peered_members(box, x, merged_peers))
            if bad:
                runner.say(f"FAILED: {x} members never became healthy: {', '.join(bad)}")
                return 1
            now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
            box.installed()[x] = {
                "installed_at": now_iso,
                "requested": x == rid,
                "config": configs[x],
                "runtime": "aitherd",
                "units": ([AITHERD_CORE_UNIT] if c_roles else []) + list(b_units),
                "state_volumes": state_volumes,
            }
            box.state["aitherd"] = {
                "enabled_roles": next_core,
                "peers": dict(sorted(merged_peers.items())),
                "waves": existing_waves,
                "isolated_boundary_units": all_boundary,
                "updated_at": now_iso,
            }
            box.save_state(runner)
            runner.say(f"  {x}: installed (runtime=aitherd)")
            continue
        if deploy:
            if use_generator:
                stage = box.staging / x
                gen_argv = [
                    box.python, str(box.generator), "--runtime", "legacy",
                    "--for", ",".join(deploy), "--out", str(stage), "--entitle",
                ]
                if is_airgap_box(box):
                    gen_argv.append("--airgap")
                rc, out = runner.run(gen_argv)
                if rc != 0:
                    runner.say(f"FAILED: unit generation for {x} rc={rc}\n{out[-2000:]}")
                    return 1
            else:
                stage = box.templates / x
                manifest, why = read_json(stage / "manifest.json")
                if manifest is None:
                    runner.say(f"FAILED: {stage / 'manifest.json'} is {why}")
                    return 1
                runner.say(f"  {x}: units from shipped templates {stage} "
                           f"(no generator on this box)")
                state_volumes = [str(v) for v in manifest.get("state_volumes") or []]
                dirs = [str(d) for d in manifest.get("host_dirs") or []]
                if dirs:
                    # the data binds the units mount; podman refuses a missing source
                    runner.run(["mkdir", "-p"] + dirs)
            runner.run(["cp", "-rf", f"{stage}/containers/.", f"{box.quadlet_dir}/"])
            if not use_generator or is_airgap_box(box) or _network_disable_dns_env():
                _install_common_network_unit(box, runner)
            has_stage_system = use_generator or (stage / "system").is_dir()
            if has_stage_system:
                runner.run(["cp", "-rf", f"{stage}/system/.", f"{box.unit_dir}/"])
            else:
                plat_tpl = common_platform_target_template(box)
                if plat_tpl.is_file() and not (box.unit_dir / AITHER_PLATFORM_TARGET).is_file():
                    runner.write_file(
                        box.unit_dir / AITHER_PLATFORM_TARGET,
                        plat_tpl.read_text(encoding="utf-8").replace("\r\n", "\n"),
                        mode=0o644,
                    )
            for m in deploy:
                unit = box.services.get(m, {}).get("unit", "aither-" + m.lower())
                runner.write_file(box.quadlet_dir / f"{unit}.container.d" / "50-awnix-role.conf",
                                  f"[Container]\nEnvironmentFile={env_file}\n")
            units = box.units(x)
            runner.run(["systemctl", "unmask"] + units)
            runner.run(["systemctl", "daemon-reload"])
            if has_stage_system:
                runner.run(["systemctl", "enable"] + list(TIER_TARGETS))
            else:
                runner.run(["systemctl", "enable", AITHER_PLATFORM_TARGET])
            rc, out = runner.run(["systemctl", "start"] + units)
            if rc != 0:
                runner.say(f"FAILED: start {x} rc={rc} {out.strip()[:400]}")
                return 1
        else:
            runner.say(f"  {x}: every member is carried by a required role's process -- "
                       f"no units to start, health-gating only")
        bad = health_gate(box, x, runner)
        if bad:
            runner.say(f"FAILED: {x} members never became healthy: {', '.join(bad)} "
                       f"(units left running for diagnosis; `awnix role status {x}`)")
            return 1
        box.installed()[x] = {
            "installed_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "requested": x == rid,
            "config": configs[x],
            "units": box.units(x),
            # backed up and restored with the role's data_volumes (role_volumes)
            "state_volumes": state_volumes,
        }
        box.save_state(runner)
        runner.say(f"  {x}: installed")
    if not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0


def cmd_remove(box: Box, runner: Runner, rid: str) -> int:
    if rid not in box.roles:
        raise SystemExit(f"awnix role: unknown role {rid!r}")
    role = box.roles[rid]
    if not role.get("removable", False):
        runner.say(f"REFUSED: {rid} is ring {role.get('ring')} -- not removable")
        return 1
    if rid not in box.installed():
        runner.say(f"{rid} is not installed")
        return 0
    deps = box.installed_dependents(rid)
    if deps:
        runner.say(f"REFUSED: installed role(s) {', '.join(deps)} require {rid}; remove them first")
        return 1
    ok, msg = run_hook(box, rid, "backup", runner)
    runner.say("  backup: " + msg)
    if not ok:
        runner.say(f"REFUSED: the backup hook failed -- {rid} left running")
        return 1
    inst = box.installed().get(rid) or {}
    if str(inst.get("runtime") or "legacy").strip().lower() == "aitherd":
        c_roles, _a_units, _b_svcs, b_units = partition_role_members(box, rid)
        aitherd_state = dict(box.state.get("aitherd") or {})
        current_core = order_core_roles(list(aitherd_state.get("enabled_roles") or []))
        peers = dict(aitherd_state.get("peers") or {})
        current_waves = sorted({int(w) for w in (aitherd_state.get("waves") or [])})
        remaining_core = order_core_roles([r for r in current_core if r not in set(c_roles)])
        remaining_bundles = _active_aitherd_role_bundles(box, exclude=[rid])
        # Compute boundary units still owned by other installed roles
        other_boundary: Set[str] = set()
        for other_rid in box.installed():
            if other_rid == rid or other_rid not in box.roles:
                continue
            _oc, _oa, _obs, ob_units = partition_role_members(box, other_rid)
            other_boundary.update(ob_units)
        exclusive_boundary = [u for u in b_units if u not in other_boundary]
        if exclusive_boundary:
            runner.run(["systemctl", "stop"] + exclusive_boundary)
            runner.run(["systemctl", "mask"] + exclusive_boundary)
        remaining_boundary = sorted(other_boundary)
        _write_aitherd_artifacts(
            box,
            runner,
            remaining_core,
            peers,
            current_waves,
            remaining_boundary,
            role_bundles=remaining_bundles,
        )
        runner.run(["systemctl", "daemon-reload"])
        if remaining_core:
            runner.run(["systemctl", "restart", AITHERD_CORE_UNIT])
        else:
            runner.run(["systemctl", "stop", AITHERD_CORE_UNIT])
            runner.run(["systemctl", "mask", AITHERD_CORE_UNIT])
            runner.run(["systemctl", "disable", AITHER_PLATFORM_TARGET])
        box.installed().pop(rid, None)
        now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
        box.state["aitherd"] = {
            "enabled_roles": remaining_core,
            "peers": dict(sorted(peers.items())),
            "waves": current_waves if remaining_core else [],
            "isolated_boundary_units": remaining_boundary,
            "updated_at": now_iso,
        }
        box.save_state(runner)
    else:
        units = box.units(rid)
        if units:
            runner.run(["systemctl", "stop"] + units)
            # Persistent: a mask survives reboot and daemon-reload, and beats the
            # quadlet generator's output. `disable` alone does not stop a Wants= pull.
            runner.run(["systemctl", "mask"] + units)
            runner.run(["systemctl", "daemon-reload"])
        box.installed().pop(rid, None)
        box.save_state(runner)
    kept_vols = ", ".join(role.get("data_volumes") or []) or "none"
    env_file = box.env_dir / (rid + ".env")
    runner.say(f"  {rid}: removed (config kept in {env_file}, data volumes kept: {kept_vols})")
    if not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0


def cmd_configure(box: Box, runner: Runner, rid: str, sets: Dict[str, str]) -> int:
    if rid not in box.roles:
        raise SystemExit(f"awnix role: unknown role {rid!r}")
    if not sets:
        runner.say("nothing to configure: pass --set KEY=VALUE")
        return 1
    inst = box.installed().get(rid)
    prior = (inst or {}).get("config") or {}
    values, errors = resolve_config(rid, box.roles[rid], prior, sets)
    if errors:
        for e in errors:
            runner.say("REFUSED: " + e)
        return 1
    runner.write_file(box.env_dir / f"{rid}.env",
                      render_env(rid, box.roles[rid], values, box_identity(box)), mode=0o640)
    if inst:
        inst["config"] = values
        box.save_state(runner)
        if str(inst.get("runtime") or "legacy") == "aitherd":
            c_roles, _au, _bs, b_units = partition_role_members(box, rid)
            units = ([AITHERD_CORE_UNIT] if c_roles else []) + list(b_units)
        else:
            units = box.units(rid)
        if units:
            runner.run(["systemctl", "restart"] + units)
    else:
        runner.say(f"  {rid} is not installed; the values apply on `awnix role add {rid}`")
    if not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0


def cmd_hook(box: Box, runner: Runner, rid: str, kind: str, params: Dict[str, str]) -> int:
    """Run one declared hook on demand (restore/replicate take --param)."""
    if rid not in box.roles:
        raise SystemExit(f"awnix role: unknown role {rid!r}")
    if kind not in ("backup", "restore", "replicate"):
        runner.say(f"awnix role hook: kind must be backup|restore|replicate, got {kind!r}")
        return 2
    hook = (box.roles[rid].get("hooks") or {}).get(kind) or {}
    if hook.get("note"):
        runner.say(f"  note: {hook['note']}")
    if rid not in box.installed():
        runner.say(f"  {rid} is not recorded as installed by `awnix role`; running anyway")
    ok, msg = run_hook(box, rid, kind, runner, params)
    runner.say(("  " if ok else "FAILED: ") + msg)
    if ok and not runner.apply:
        runner.say("dry run -- nothing changed. Re-run with --apply to act.")
    return 0 if ok else 1


def parse_params(pairs: Sequence[str]) -> Dict[str, str]:
    out = {}
    for p in pairs or []:
        k, sep, v = p.partition("=")
        if not sep or not re.match(r"^[a-z_][a-z0-9_]*$", k):
            raise SystemExit(f"awnix role: --param wants name=value (lower_snake name), got {p!r}")
        out[k] = v
    return out


# ── UprizeOS Server OS (Roles, Business Solutions, Blueprints, Exposure, Join) ──

UPRIZE_CATALOG_INSTALLED = "/usr/share/aither/roles/uprize-server-catalog.json"
UPRIZE_STATE_DEFAULT = "/etc/awnix/uprize-server.json"
UPRIZE_CADDYFILE_DEFAULT = "/etc/caddy/Caddyfile"
UPRIZE_JOIN_KEY_DEFAULT = "/etc/aither/uprize-join.key"
UPRIZE_AUDIT_LOG_DEFAULT = "/var/log/aither/audit/uprize-server.jsonl"
UPRIZE_EXPOSURE_MODES: Tuple[str, ...] = ("private", "public-acme", "public-tunnel")
UPRIZE_JOIN_PREFIX = "UPRIZE1"
UPRIZE_JOIN_MAX_LEN = 16384
UPRIZE_VERBS: Tuple[str, ...] = (
    "solution",
    "blueprint",
    "exposure",
    "join-code",
    "patch",
    "bricks",
)

_UPRIZE_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_UPRIZE_ORG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,30}$")
_UPRIZE_DOMAIN_RE = re.compile(
    r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


def uprize_catalog_path() -> Path:
    """Resolve compiled UprizeOS Server catalog JSON (stdlib-readable, zero YAML)."""
    env = os.environ.get("AWNIX_UPRIZE_CATALOG", "").strip()
    if env:
        return Path(env)
    installed = Path(UPRIZE_CATALOG_INSTALLED)
    if installed.is_file():
        return installed
    return Path(__file__).resolve().with_name("uprize-server-catalog.json")


def load_uprize_catalog(path: Optional[Path] = None) -> Dict[str, Any]:
    p = path or uprize_catalog_path()
    data, why = read_json(p)
    if data is None:
        raise SystemExit(f"awnix role: UprizeOS catalog {p} is {why}")
    return data


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _validate_org_slug(raw: str) -> str:
    slug = (raw or "").strip().lower()
    if not _UPRIZE_ORG_RE.match(slug):
        raise SystemExit(
            f"awnix role: invalid --org {raw!r} (want lowercase alphanumeric/hyphen slug)"
        )
    return slug


def _validate_domain(raw: str, flag: str = "--domain") -> str:
    dom = (raw or "").strip().lower().rstrip(".")
    if not _UPRIZE_DOMAIN_RE.match(dom):
        raise SystemExit(f"awnix role: invalid {flag} {raw!r} (want dotted DNS domain)")
    return dom


def _validate_server_url(raw: str) -> str:
    url = (raw or "").strip().rstrip("/")
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise SystemExit(f"awnix role: invalid --server-url {raw!r} (want http(s)://<host>[:port])")
    if parsed.username or parsed.password:
        raise SystemExit("awnix role: --server-url must not embed credentials")
    return url


def _uprize_caddyfile_path() -> Path:
    explicit = os.environ.get("AWNIX_UPRIZE_CADDYFILE", "").strip()
    if explicit:
        return Path(explicit)
    env_dir = os.environ.get("AWNIX_ROLE_ENV_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "Caddyfile"
    return Path(UPRIZE_CADDYFILE_DEFAULT)


def _uprize_join_key_path() -> Path:
    explicit = os.environ.get("AWNIX_UPRIZE_JOIN_KEY", "").strip()
    if explicit:
        return Path(explicit)
    sec_dir = os.environ.get("AWNIX_SECRET_ENV_DIR", "").strip()
    if sec_dir:
        return Path(sec_dir) / "uprize-join.key"
    return Path(UPRIZE_JOIN_KEY_DEFAULT)


def _uprize_audit_log_path() -> Path:
    explicit = os.environ.get("AWNIX_UPRIZE_AUDIT_LOG", "").strip()
    if explicit:
        return Path(explicit)
    env_dir = os.environ.get("AWNIX_ROLE_ENV_DIR", "").strip()
    if env_dir:
        return Path(env_dir) / "uprize-awdit.jsonl"
    return Path(UPRIZE_AUDIT_LOG_DEFAULT)


class UprizeBox:
    """Paths, compiled UprizeOS Server catalog, and persisted state."""

    def __init__(self, catalog: Dict[str, Any], state_path: Path) -> None:
        self.catalog = catalog
        self.core_roles: Dict[str, Dict[str, Any]] = catalog.get("core_roles") or {}
        self.solutions: Dict[str, Dict[str, Any]] = catalog.get("solutions") or {}
        self.blueprints: Dict[str, Dict[str, Any]] = catalog.get("blueprints") or {}
        self.policy: Dict[str, Any] = catalog.get("policy") or {}
        self.defaults: Dict[str, Any] = catalog.get("defaults") or {}
        self.state_path = state_path
        self.caddyfile_path = _uprize_caddyfile_path()
        self.join_key_path = _uprize_join_key_path()
        self.audit_log_path = _uprize_audit_log_path()
        self.licence = _env_path("AITHER_APPLIANCE_LICENSE", LICENCE_DEFAULT)
        self.licence_status = _env_path("AITHER_LICENSE_STATUS", LICENCE_STATUS_DEFAULT)
        default_org = str(self.defaults.get("org") or "acme")
        default_suffix = str(self.defaults.get("internal_domain_suffix") or "internal")
        data, _ = read_json(state_path)
        self.state: Dict[str, Any] = data if data is not None else {
            "version": 1,
            "schema": "uprize-server-state/v1",
            "org": default_org,
            "domain": f"{default_org}.{default_suffix}",
            "public_domain": "",
            "installed_roles": {},
            "installed_solutions": {},
            "active_blueprints": {},
            "exposures": {},
            "join_codes": {},
        }
        self.state.setdefault("org", default_org)
        self.state.setdefault("domain", f"{self.state['org']}.{default_suffix}")
        self.state.setdefault("public_domain", "")
        self.state.setdefault("installed_roles", {})
        self.state.setdefault("installed_solutions", {})
        self.state.setdefault("active_blueprints", {})
        self.state.setdefault("exposures", {})
        self.state.setdefault("join_codes", {})

    def resolve_org_domain(
        self,
        org: Optional[str] = None,
        domain: Optional[str] = None,
        public_domain: Optional[str] = None,
    ) -> Tuple[str, str, str]:
        suffix = str(self.defaults.get("internal_domain_suffix") or "internal")
        eff_org = _validate_org_slug(org) if org else _validate_org_slug(str(self.state["org"]))
        if domain:
            eff_domain = _validate_domain(domain, "--domain")
        elif org:
            eff_domain = f"{eff_org}.{suffix}"
        else:
            eff_domain = _validate_domain(str(self.state.get("domain") or f"{eff_org}.{suffix}"))
        raw_pub = (
            public_domain
            if public_domain is not None
            else str(self.state.get("public_domain") or "")
        )
        eff_pub = _validate_domain(raw_pub, "--public-domain") if raw_pub.strip() else ""
        return eff_org, eff_domain, eff_pub

    def get_item(self, item_id: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        if item_id in self.core_roles:
            return "role", self.core_roles[item_id]
        if item_id in self.solutions:
            return "solution", self.solutions[item_id]
        return None, None

    def entitled(self, item_id: str, item: Dict[str, Any]) -> Tuple[bool, str]:
        cls = str(item.get("license") or "unset").strip()
        return decide(item_id, cls, self.policy, self.licence, self.licence_status)

    def role_closure(self, seed_roles: Sequence[str]) -> List[str]:
        order: List[str] = []
        seen: Dict[str, int] = {}

        def visit(rid: str, trail: List[str]) -> None:
            if rid not in self.core_roles:
                known = ", ".join(sorted(self.core_roles))
                raise SystemExit(
                    f"awnix role: unknown core role {rid!r} (known: {known})"
                )
            st = seen.get(rid, 0)
            if st == 2:
                return
            if st == 1:
                raise SystemExit("awnix role: requires_roles cycle " + " -> ".join(trail + [rid]))
            seen[rid] = 1
            for dep in self.core_roles[rid].get("requires_roles") or []:
                visit(str(dep), trail + [rid])
            seen[rid] = 2
            order.append(rid)

        for r in seed_roles:
            visit(str(r), [])
        return order

    def save_state(self, runner: Runner) -> None:
        runner.write_file(
            self.state_path,
            json.dumps(self.state, indent=2, sort_keys=True) + "\n",
            mode=0o600,
        )

    def append_audit(self, runner: Runner, action: str, details: Dict[str, Any]) -> Dict[str, Any]:
        prev_hash = "0" * 64
        existing_lines: List[str] = []
        if self.audit_log_path.is_file():
            try:
                existing_lines = [
                    ln for ln in self.audit_log_path.read_text(encoding="utf-8").splitlines()
                    if ln.strip()
                ]
                if existing_lines:
                    last = json.loads(existing_lines[-1])
                    if isinstance(last, dict) and isinstance(last.get("sha256"), str):
                        prev_hash = last["sha256"]
            except (OSError, ValueError):
                existing_lines = []
        entry_body = {
            "ts": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
            "actor": "awnix-role",
            "action": action,
            "prev_sha256": prev_hash,
            "details": details,
        }
        digest = hashlib.sha256(
            json.dumps(entry_body, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()
        entry = dict(entry_body, sha256=digest)
        new_content = "\n".join(existing_lines + [json.dumps(entry, sort_keys=True)]) + "\n"
        runner.write_file(self.audit_log_path, new_content, mode=0o600)
        return entry


def _caddy_upstream(item: Dict[str, Any]) -> str:
    port = int(item["port"])
    scheme = str(item.get("scheme") or "http").strip().lower()
    if scheme == "https":
        return (
            f"reverse_proxy https://127.0.0.1:{port} {{\n"
            f"        transport http {{\n"
            f"            tls_insecure_skip_verify\n"
            f"        }}\n"
            f"    }}"
        )
    return f"reverse_proxy 127.0.0.1:{port}"


def render_uprize_caddyfile(
    ubox: UprizeBox,
    org: str,
    domain: str,
    public_domain: str,
    active_roles: Sequence[str],
    active_solutions: Sequence[str],
    exposures: Dict[str, Dict[str, Any]],
) -> str:
    """Render split-horizon Caddyfile (private `tls internal` default; opt-in ACME/tunnel)."""
    lines: List[str] = [
        "# Managed by `awnix role` (UprizeOS Server OS Split-Horizon Ingress)",
        f"# Organization: {org} | Internal Domain: {domain}"
        + (f" | Public Domain: {public_domain}" if public_domain else ""),
        "# Default exposure is `private` (org internal CA via `tls internal`).",
        "",
    ]

    ordered_items: List[Tuple[str, Dict[str, Any]]] = []
    seen_ids: Set[str] = set()
    for rid in active_roles:
        if rid in ubox.core_roles and rid not in seen_ids:
            ordered_items.append((rid, ubox.core_roles[rid]))
            seen_ids.add(rid)
    for sid in active_solutions:
        if sid in ubox.solutions and sid not in seen_ids:
            ordered_items.append((sid, ubox.solutions[sid]))
            seen_ids.add(sid)

    for item_id, item in ordered_items:
        sub = str(item.get("subdomain") or "").strip()
        port = item.get("port")
        if not sub or not port:
            continue
        exp_rec = exposures.get(item_id) or {}
        mode = str(exp_rec.get("mode") or "private").strip()
        item_pub = str(exp_rec.get("public_domain") or public_domain or "").strip()
        internal_fqdn = f"{sub}.{domain}"
        upstream = _caddy_upstream(item)

        lines += [
            f"# [{item_id}] {item.get('name', item_id)} (exposure={mode})",
            f"{internal_fqdn} {{",
            "    tls internal",
            "    encode zstd gzip",
            f"    {upstream}",
            "}",
            "",
        ]

        if mode == "public-acme" and item_pub:
            public_fqdn = f"{sub}.{item_pub}"
            lines += [
                f"# [{item_id}] public-acme (direct Caddy ACME Let's Encrypt)",
                f"{public_fqdn} {{",
                "    encode zstd gzip",
                '    header Strict-Transport-Security "max-age=31536000; includeSubDomains"',
                f"    {upstream}",
                "}",
                "",
            ]
        elif mode == "public-tunnel" and item_pub:
            public_fqdn = f"{sub}.{item_pub}"
            origin_port = 10000 + int(port)
            lines += [
                f"# [{item_id}] public-tunnel (authenticated tunnel origin for {public_fqdn})",
                f"http://127.0.0.1:{origin_port} {{",
                "    bind 127.0.0.1",
                f"    @tunnel_host host {public_fqdn}",
                "    handle @tunnel_host {",
                "        encode zstd gzip",
                '        header X-Uprize-Exposure "public-tunnel"',
                f"        {upstream}",
                "    }",
                "    handle {",
                '        respond "Tunnel origin host mismatch" 403',
                "    }",
                "}",
                "",
            ]

    return "\n".join(lines)


def build_uprize_plan(
    ubox: UprizeBox,
    *,
    org: str,
    domain: str,
    public_domain: str,
    seed_roles: Sequence[str],
    solution_ids: Sequence[str],
    blueprint_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Compute a dry-run UprizeOS deployment plan (closure, licences, footprints, Caddyfile)."""
    requested_solutions: List[str] = []
    for sid in solution_ids:
        if sid not in ubox.solutions:
            known = ", ".join(sorted(ubox.solutions))
            raise SystemExit(f"awnix role: unknown solution {sid!r} (known: {known})")
        if sid not in requested_solutions:
            requested_solutions.append(sid)

    role_seeds: List[str] = []
    for rid in seed_roles:
        if rid not in ubox.core_roles:
            known = ", ".join(sorted(ubox.core_roles))
            raise SystemExit(f"awnix role: unknown core role {rid!r} (known: {known})")
        if rid not in role_seeds:
            role_seeds.append(rid)
    for sid in requested_solutions:
        for req_r in ubox.solutions[sid].get("requires_roles") or []:
            rs = str(req_r)
            if rs not in role_seeds:
                role_seeds.append(rs)

    resolved_roles = ubox.role_closure(role_seeds)

    entitlements: List[Dict[str, Any]] = []
    blocked: List[Dict[str, Any]] = []
    for rid in resolved_roles:
        item = ubox.core_roles[rid]
        ok, reason = ubox.entitled(rid, item)
        rec = {
            "id": rid,
            "kind": "role",
            "license": str(item.get("license") or "unset"),
            "allowed": ok,
            "reason": reason,
        }
        entitlements.append(rec)
        if not ok:
            blocked.append(rec)
    for sid in requested_solutions:
        item = ubox.solutions[sid]
        ok, reason = ubox.entitled(sid, item)
        rec = {
            "id": sid,
            "kind": "solution",
            "license": str(item.get("license") or "unset"),
            "allowed": ok,
            "reason": reason,
        }
        entitlements.append(rec)
        if not ok:
            blocked.append(rec)

    total_ram_mb = sum(int(ubox.core_roles[r].get("ram_mb") or 0) for r in resolved_roles) + sum(
        int(ubox.solutions[s].get("ram_mb") or 0) for s in requested_solutions
    )
    total_disk_gb = sum(int(ubox.core_roles[r].get("disk_gb") or 0) for r in resolved_roles) + sum(
        int(ubox.solutions[s].get("disk_gb") or 0) for s in requested_solutions
    )

    ports: List[Dict[str, Any]] = []
    subdomains: List[Dict[str, Any]] = []
    bricks_set: Set[str] = set()
    exposures = dict(ubox.state.get("exposures") or {})

    for kind, item_id, item in (
        [("role", r, ubox.core_roles[r]) for r in resolved_roles]
        + [("solution", s, ubox.solutions[s]) for s in requested_solutions]
    ):
        bricks_set.update(str(b) for b in (item.get("aw_bricks") or []))
        port = int(item.get("port") or 0)
        scheme = str(item.get("scheme") or "http")
        sub = str(item.get("subdomain") or "")
        exp_rec = exposures.get(item_id) or {}
        mode = str(exp_rec.get("mode") or "private")
        if port:
            ports.append({
                "id": item_id,
                "kind": kind,
                "port": port,
                "scheme": scheme,
                "health_path": str(item.get("health_path") or "/health"),
            })
        if sub:
            fqdn = f"{sub}.{domain}"
            entry: Dict[str, Any] = {
                "id": item_id,
                "kind": kind,
                "subdomain": sub,
                "fqdn": fqdn,
                "url": f"https://{fqdn}",
                "exposure": mode,
                "port": port,
                "scheme": scheme,
            }
            item_pub = str(exp_rec.get("public_domain") or public_domain or "").strip()
            if mode in ("public-acme", "public-tunnel") and item_pub:
                entry["public_fqdn"] = f"{sub}.{item_pub}"
                entry["public_url"] = f"https://{sub}.{item_pub}"
            subdomains.append(entry)

    # Preview Caddyfile includes already-installed items + planned items
    merged_roles: List[str] = list(ubox.state.get("installed_roles") or {})
    for r in resolved_roles:
        if r not in merged_roles:
            merged_roles.append(r)
    merged_solutions: List[str] = list(ubox.state.get("installed_solutions") or {})
    for s in requested_solutions:
        if s not in merged_solutions:
            merged_solutions.append(s)

    caddy_preview = render_uprize_caddyfile(
        ubox, org, domain, public_domain, merged_roles, merged_solutions, exposures
    )
    prev_caddy = (
        ubox.caddyfile_path.read_text(encoding="utf-8")
        if ubox.caddyfile_path.is_file()
        else ""
    )
    caddy_diff = "".join(
        difflib.unified_diff(
            prev_caddy.splitlines(keepends=True),
            caddy_preview.splitlines(keepends=True),
            fromfile=f"{ubox.caddyfile_path} (current)",
            tofile=f"{ubox.caddyfile_path} (planned)",
        )
    )

    units_to_enable: List[str] = []
    for rid in resolved_roles:
        u = str(ubox.core_roles[rid].get("unit") or f"uprize-{rid}.service")
        if u not in units_to_enable:
            units_to_enable.append(u)
    for sid in requested_solutions:
        u = str(ubox.solutions[sid].get("unit") or f"uprize-{sid}.service")
        if u not in units_to_enable:
            units_to_enable.append(u)

    would_actions = [
        f"write {ubox.caddyfile_path} ({len(caddy_preview)} bytes)",
        "systemctl daemon-reload",
    ]
    if units_to_enable:
        would_actions.append("systemctl enable --now " + " ".join(units_to_enable))
    if "ingress-caddy" in merged_roles:
        would_actions.append("systemctl reload-or-restart caddy.service")
    would_actions.append(f"write {ubox.state_path}")

    return {
        "schema": "uprize-deployment-plan/v1",
        "blueprint_id": blueprint_id,
        "org": org,
        "domain": domain,
        "public_domain": public_domain,
        "resolved_roles": resolved_roles,
        "resolved_solutions": requested_solutions,
        "install_order": resolved_roles + requested_solutions,
        "units": units_to_enable,
        "entitlements": entitlements,
        "blocked": blocked,
        "all_entitled": len(blocked) == 0,
        "total_ram_mb": total_ram_mb,
        "total_disk_gb": total_disk_gb,
        "ports": ports,
        "subdomains": subdomains,
        "aw_bricks": sorted(bricks_set),
        "caddyfile_path": str(ubox.caddyfile_path),
        "caddyfile_preview": caddy_preview,
        "caddyfile_diff": caddy_diff,
        "would_actions": would_actions,
    }


def _apply_uprize_plan(
    ubox: UprizeBox,
    runner: Runner,
    plan: Dict[str, Any],
    *,
    audit_action: str,
    blueprint_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Execute a validated UprizeOS plan through `Runner` (dry-run safe when runner.apply=False)."""
    runner.write_file(ubox.caddyfile_path, plan["caddyfile_preview"], mode=0o644)
    runner.run(["systemctl", "daemon-reload"])
    if plan["units"]:
        runner.run(["systemctl", "enable", "--now"] + list(plan["units"]))
    has_caddy = (
        "ingress-caddy" in plan["resolved_roles"]
        or "ingress-caddy" in ubox.state["installed_roles"]
    )
    if has_caddy:
        runner.run(["systemctl", "reload-or-restart", "caddy.service"])

    now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    ubox.state["org"] = plan["org"]
    ubox.state["domain"] = plan["domain"]
    if plan["public_domain"]:
        ubox.state["public_domain"] = plan["public_domain"]
    for rid in plan["resolved_roles"]:
        ubox.state["installed_roles"].setdefault(
            rid,
            {
                "installed_at": now_iso,
                "license": ubox.core_roles[rid].get("license"),
                "unit": ubox.core_roles[rid].get("unit"),
            },
        )
        ubox.state["exposures"].setdefault(rid, {"mode": "private", "public_domain": ""})
    for sid in plan["resolved_solutions"]:
        ubox.state["installed_solutions"][sid] = {
            "installed_at": now_iso,
            "license": ubox.solutions[sid].get("license"),
            "unit": ubox.solutions[sid].get("unit"),
            "occupysaas_id": ubox.solutions[sid].get("occupysaas_id"),
        }
        ubox.state["exposures"].setdefault(sid, {"mode": "private", "public_domain": ""})
    if blueprint_id:
        ubox.state["active_blueprints"][blueprint_id] = {
            "applied_at": now_iso,
            "roles": list(plan["resolved_roles"]),
            "solutions": list(plan["resolved_solutions"]),
        }
    ubox.save_state(runner)
    audit = ubox.append_audit(
        runner,
        audit_action,
        {
            "org": plan["org"],
            "domain": plan["domain"],
            "blueprint_id": blueprint_id,
            "roles": plan["resolved_roles"],
            "solutions": plan["resolved_solutions"],
            "dry_run": not runner.apply,
        },
    )
    return {
        "ok": True,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply),
        "plan": plan,
        "state_path": str(ubox.state_path),
        "caddyfile_path": str(ubox.caddyfile_path),
        "audit_sha256": audit["sha256"],
    }


def _emit_uprize(
    runner: Runner,
    as_json: bool,
    payload: Dict[str, Any],
    lines: Sequence[str],
) -> None:
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True), file=runner.out)
    else:
        for ln in lines:
            runner.say(ln)


# ── Join Code (HMAC-SHA256 signed envelope, mode-0600 secret, zero leak) ──────

def _load_or_create_join_key(
    ubox: UprizeBox,
    runner: Runner,
    *,
    create_if_missing: bool,
) -> Tuple[Optional[bytes], str, bool]:
    """Return (raw_key_bytes_or_None, key_id_fingerprint, ephemeral_preview).

    The raw key is NEVER returned in CLI output, JSON payloads, audit logs, or state.
    """
    kp = ubox.join_key_path
    if kp.is_file():
        try:
            raw_txt = kp.read_text(encoding="utf-8").strip()
            if re.match(r"^[0-9a-fA-F]{64,}$", raw_txt):
                key_bytes = bytes.fromhex(raw_txt)
            else:
                key_bytes = raw_txt.encode("utf-8")
        except (OSError, ValueError):
            return None, "", False
        if not key_bytes:
            return None, "", False
        kid = "kid-" + hashlib.sha256(key_bytes).hexdigest()[:12]
        return key_bytes, kid, False

    if not create_if_missing:
        return None, "", False

    key_bytes = secrets.token_bytes(32)
    kid = "kid-" + hashlib.sha256(key_bytes).hexdigest()[:12]
    if runner.apply:
        if not kp.parent.exists():
            runner.make_private_dir(kp.parent)
        runner.write_file(kp, key_bytes.hex() + "\n", mode=0o600)
        return key_bytes, kid, False
    # Dry-run: never write key to disk and never pass raw key material to logs
    runner.write_file(kp, "<generated-0600-hmac-sha256-signing-key>\n", mode=0o600)
    return key_bytes, kid, True


def _random_join_segment(length: int = 4) -> str:
    return "".join(secrets.choice(_UPRIZE_CODE_ALPHABET) for _ in range(length))


def sign_uprize_join_bundle(payload: Dict[str, Any], key_bytes: bytes) -> str:
    """Create a canonical ``UPRIZE1.<b64url(payload)>.<b64url(hmac_sha256)>`` bundle."""
    payload_bytes = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    sig_bytes = hmac.new(key_bytes, payload_bytes, hashlib.sha256).digest()
    return f"{UPRIZE_JOIN_PREFIX}.{_b64url_encode(payload_bytes)}.{_b64url_encode(sig_bytes)}"


def verify_uprize_join_bundle(
    bundle: str,
    key_bytes: Optional[bytes],
    *,
    now: Optional[float] = None,
) -> Tuple[bool, Optional[Dict[str, Any]], str]:
    """Decode and cryptographically verify a ``UPRIZE1`` workstation join bundle."""
    text = (bundle or "").strip()
    if len(text) > UPRIZE_JOIN_MAX_LEN:
        return False, None, "join bundle exceeds maximum length"
    parts = text.split(".")
    if len(parts) != 3 or parts[0] != UPRIZE_JOIN_PREFIX or not parts[1] or not parts[2]:
        return False, None, "malformed UPRIZE1 join bundle"
    try:
        payload_bytes = _b64url_decode(parts[1])
        sig_bytes = _b64url_decode(parts[2])
    except (ValueError, TypeError) as exc:
        return False, None, f"invalid base64url encoding ({type(exc).__name__})"
    if len(sig_bytes) != 32:
        return False, None, "malformed HMAC-SHA256 signature length"
    try:
        payload = json.loads(payload_bytes.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        return False, None, f"invalid JSON payload ({type(exc).__name__})"
    if not isinstance(payload, dict) or payload.get("schema") != "uprize-join-bundle/v1":
        return False, None, "unsupported join bundle schema"
    if key_bytes is None:
        return False, payload, "signing key absent on server (cannot verify signature)"
    expected = hmac.new(key_bytes, payload_bytes, hashlib.sha256).digest()
    if not hmac.compare_digest(expected, sig_bytes):
        return False, payload, "invalid signature (tampered bundle or wrong signing key)"
    now_ts = time.time() if now is None else now
    exp = payload.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, (int, float)) or exp <= 0:
        return False, payload, "invalid exp claim"
    if now_ts > exp:
        return False, payload, "join code expired"
    return True, payload, "signature verified"


# ── UprizeOS CLI command handlers ─────────────────────────────────────────────

def _cmd_solution_list(ubox: UprizeBox, runner: Runner, as_json: bool) -> int:
    rows: List[Dict[str, Any]] = []
    lines = [
        f"{'SOLUTION':<22} {'REPLACES':<20} {'PORT':<6} {'LICENSE':<20} {'STATUS':<10} {'ENTITLED'}"
    ]
    for sid in sorted(ubox.solutions):
        sol = ubox.solutions[sid]
        ok, reason = ubox.entitled(sid, sol)
        installed = sid in ubox.state["installed_solutions"]
        row = {
            "id": sid,
            "name": sol.get("name"),
            "replaces": sol.get("replaces"),
            "category": sol.get("category"),
            "subdomain": sol.get("subdomain"),
            "port": sol.get("port"),
            "scheme": sol.get("scheme"),
            "health_path": sol.get("health_path"),
            "requires_roles": sol.get("requires_roles") or [],
            "license": sol.get("license"),
            "ram_mb": sol.get("ram_mb"),
            "disk_gb": sol.get("disk_gb"),
            "aw_bricks": sol.get("aw_bricks") or [],
            "occupysaas_id": sol.get("occupysaas_id"),
            "summary": sol.get("summary"),
            "installed": installed,
            "entitled": ok,
            "entitlement_reason": reason,
        }
        rows.append(row)
        lines.append(
            f"{sid:<22} {str(sol.get('replaces') or ''):<20} {str(sol.get('port') or ''):<6} "
            f"{str(sol.get('license') or ''):<20} {'installed' if installed else 'available':<10} "
            f"{'ok' if ok else 'DENIED'}"
        )
    _emit_uprize(
        runner,
        as_json,
        {"schema": ubox.catalog.get("schema"), "count": len(rows), "solutions": rows},
        lines,
    )
    return 0


def _format_plan_lines(plan: Dict[str, Any], header: str) -> List[str]:
    lines = [
        f"{header} (org={plan['org']} domain={plan['domain']})",
        f"  roles:     {', '.join(plan['resolved_roles']) or 'none'}",
        f"  solutions: {', '.join(plan['resolved_solutions']) or 'none'}",
        f"  footprint: {plan['total_ram_mb']} MiB RAM, {plan['total_disk_gb']} GiB disk",
        f"  aw_bricks: {', '.join(plan['aw_bricks'])}",
    ]
    for sub in plan["subdomains"]:
        lines.append(
            f"  route:     {sub['url']} -> 127.0.0.1:{sub['port']} ({sub['exposure']})"
        )
    for b in plan["blocked"]:
        lines.append(f"  BLOCKED:   {b['id']} ({b['license']}) -- {b['reason']}")
    lines.append("  caddyfile preview:")
    for cl in plan["caddyfile_preview"].splitlines():
        lines.append("    " + cl)
    return lines


def _cmd_solution_plan(
    ubox: UprizeBox,
    runner: Runner,
    ids: Sequence[str],
    org: Optional[str],
    domain: Optional[str],
    public_domain: Optional[str],
    as_json: bool,
) -> int:
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain, public_domain)
    plan = build_uprize_plan(
        ubox,
        org=eff_org,
        domain=eff_domain,
        public_domain=eff_pub,
        seed_roles=[],
        solution_ids=ids,
    )
    _emit_uprize(runner, as_json, plan, _format_plan_lines(plan, "solution plan"))
    return 0


def _cmd_solution_add(
    ubox: UprizeBox,
    runner: Runner,
    ids: Sequence[str],
    org: Optional[str],
    domain: Optional[str],
    public_domain: Optional[str],
    as_json: bool,
) -> int:
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain, public_domain)
    plan = build_uprize_plan(
        ubox,
        org=eff_org,
        domain=eff_domain,
        public_domain=eff_pub,
        seed_roles=[],
        solution_ids=ids,
    )
    if plan["blocked"]:
        lines = [f"REFUSED: {b['reason']}" for b in plan["blocked"]]
        _emit_uprize(
            runner,
            as_json,
            {"ok": False, "refused": True, "blocked": plan["blocked"], "plan": plan},
            lines,
        )
        return 1
    result = _apply_uprize_plan(ubox, runner, plan, audit_action="solution.add")
    lines = _format_plan_lines(plan, "solution add")
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, result, lines)
    return 0


def _cmd_solution_remove(
    ubox: UprizeBox,
    runner: Runner,
    sid: str,
    as_json: bool,
) -> int:
    if sid not in ubox.solutions:
        known = ", ".join(sorted(ubox.solutions))
        raise SystemExit(f"awnix role: unknown solution {sid!r} (known: {known})")
    sol = ubox.solutions[sid]
    if sid not in ubox.state["installed_solutions"]:
        _emit_uprize(
            runner,
            as_json,
            {"ok": True, "removed": False, "id": sid, "message": f"{sid} is not installed"},
            [f"{sid} is not installed"],
        )
        return 0
    unit = str(sol.get("unit") or f"uprize-{sid}.service")
    runner.run(["systemctl", "stop", unit])
    runner.run(["systemctl", "mask", unit])
    runner.run(["systemctl", "daemon-reload"])

    remaining_sols = [s for s in ubox.state["installed_solutions"] if s != sid]
    remaining_roles = list(ubox.state["installed_roles"])
    exposures = {k: v for k, v in (ubox.state.get("exposures") or {}).items() if k != sid}
    org, domain, pub = ubox.resolve_org_domain()
    new_caddy = render_uprize_caddyfile(
        ubox, org, domain, pub, remaining_roles, remaining_sols, exposures
    )
    runner.write_file(ubox.caddyfile_path, new_caddy, mode=0o644)
    if "ingress-caddy" in remaining_roles:
        runner.run(["systemctl", "reload-or-restart", "caddy.service"])

    ubox.state["installed_solutions"].pop(sid, None)
    ubox.state["exposures"] = exposures
    ubox.save_state(runner)
    audit = ubox.append_audit(
        runner, "solution.remove", {"id": sid, "unit": unit, "dry_run": not runner.apply}
    )
    lines = [f"{sid}: removed (unit {unit} stopped and masked; Caddyfile updated)"]
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(
        runner,
        as_json,
        {
            "ok": True,
            "removed": True,
            "dry_run": not runner.apply,
            "applied": bool(runner.apply),
            "id": sid,
            "unit": unit,
            "audit_sha256": audit["sha256"],
        },
        lines,
    )
    return 0


def _cmd_blueprint_list(ubox: UprizeBox, runner: Runner, as_json: bool) -> int:
    rows: List[Dict[str, Any]] = []
    lines = [f"{'BLUEPRINT':<20} {'LABEL':<26} {'VCPU':<5} {'CORE ONLY':<10} {'SOLUTIONS'}"]
    for bpid in sorted(ubox.blueprints):
        bp = ubox.blueprints[bpid]
        plan = build_uprize_plan(
            ubox,
            org=str(ubox.state["org"]),
            domain=str(ubox.state["domain"]),
            public_domain=str(ubox.state.get("public_domain") or ""),
            seed_roles=list(bp.get("roles") or []),
            solution_ids=list(bp.get("solutions") or []),
            blueprint_id=bpid,
        )
        row = {
            "id": bpid,
            "label": bp.get("label"),
            "roles": bp.get("roles") or [],
            "solutions": bp.get("solutions") or [],
            "min_vcpu": bp.get("min_vcpu"),
            "recommended_ram_gb": bp.get("recommended_ram_gb"),
            "total_ram_mb": plan["total_ram_mb"],
            "total_disk_gb": plan["total_disk_gb"],
            "audience": bp.get("audience"),
            "description": bp.get("description"),
            "free_core_only": bool(bp.get("free_core_only")),
            "all_entitled": plan["all_entitled"],
            "blocked": plan["blocked"],
        }
        rows.append(row)
        sol_list_s = ", ".join(bp.get("solutions") or [])
        lines.append(
            f"{bpid:<20} {str(bp.get('label') or ''):<26} {str(bp.get('min_vcpu') or ''):<5} "
            f"{'yes' if bp.get('free_core_only') else 'no':<10} {sol_list_s}"
        )
    _emit_uprize(runner, as_json, {"count": len(rows), "blueprints": rows}, lines)
    return 0


def _cmd_blueprint_plan(
    ubox: UprizeBox,
    runner: Runner,
    bpid: str,
    org: Optional[str],
    domain: Optional[str],
    public_domain: Optional[str],
    as_json: bool,
) -> int:
    if bpid not in ubox.blueprints:
        known = ", ".join(sorted(ubox.blueprints))
        raise SystemExit(f"awnix role: unknown blueprint {bpid!r} (known: {known})")
    bp = ubox.blueprints[bpid]
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain, public_domain)
    plan = build_uprize_plan(
        ubox,
        org=eff_org,
        domain=eff_domain,
        public_domain=eff_pub,
        seed_roles=list(bp.get("roles") or []),
        solution_ids=list(bp.get("solutions") or []),
        blueprint_id=bpid,
    )
    plan["blueprint"] = {
        "id": bpid,
        "label": bp.get("label"),
        "min_vcpu": bp.get("min_vcpu"),
        "free_core_only": bool(bp.get("free_core_only")),
        "audience": bp.get("audience"),
        "description": bp.get("description"),
    }
    _emit_uprize(
        runner, as_json, plan, _format_plan_lines(plan, f"blueprint plan {bpid}")
    )
    return 0


def _cmd_blueprint_apply(
    ubox: UprizeBox,
    runner: Runner,
    bpid: str,
    org: Optional[str],
    domain: Optional[str],
    public_domain: Optional[str],
    core_only: bool,
    as_json: bool,
) -> int:
    if bpid not in ubox.blueprints:
        known = ", ".join(sorted(ubox.blueprints))
        raise SystemExit(f"awnix role: unknown blueprint {bpid!r} (known: {known})")
    bp = ubox.blueprints[bpid]
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain, public_domain)
    bp_roles = list(bp.get("roles") or [])
    bp_sols = list(bp.get("solutions") or [])
    plan = build_uprize_plan(
        ubox,
        org=eff_org,
        domain=eff_domain,
        public_domain=eff_pub,
        seed_roles=bp_roles,
        solution_ids=bp_sols,
        blueprint_id=bpid,
    )
    skipped_unentitled: List[Dict[str, Any]] = []
    if plan["blocked"]:
        if not core_only:
            lines = [f"REFUSED: {b['reason']}" for b in plan["blocked"]]
            _emit_uprize(
                runner,
                as_json,
                {"ok": False, "refused": True, "blocked": plan["blocked"], "plan": plan},
                lines,
            )
            return 1
        blocked_ids = {b["id"] for b in plan["blocked"]}
        skipped_unentitled = list(plan["blocked"])
        plan = build_uprize_plan(
            ubox,
            org=eff_org,
            domain=eff_domain,
            public_domain=eff_pub,
            seed_roles=[r for r in bp_roles if r not in blocked_ids],
            solution_ids=[s for s in bp_sols if s not in blocked_ids],
            blueprint_id=bpid,
        )
    result = _apply_uprize_plan(
        ubox, runner, plan, audit_action="blueprint.apply", blueprint_id=bpid
    )
    if skipped_unentitled:
        result["skipped_unentitled"] = skipped_unentitled
    lines = _format_plan_lines(plan, f"blueprint apply {bpid}")
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, result, lines)
    return 0


def _cmd_exposure_list(
    ubox: UprizeBox,
    runner: Runner,
    org: Optional[str],
    domain: Optional[str],
    as_json: bool,
) -> int:
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain)
    exposures = dict(ubox.state.get("exposures") or {})
    installed_roles = list(ubox.state.get("installed_roles") or {})
    installed_sols = list(ubox.state.get("installed_solutions") or {})
    has_inst = bool(installed_roles or installed_sols)
    active_roles = installed_roles if has_inst else sorted(ubox.core_roles)
    active_sols = installed_sols if has_inst else sorted(ubox.solutions)

    items: List[Dict[str, Any]] = []
    lines = [f"{'ID':<22} {'EXPOSURE':<15} {'INTERNAL FQDN':<30} {'PUBLIC FQDN'}"]
    for kind, item_id, item in (
        [("role", r, ubox.core_roles[r]) for r in active_roles if r in ubox.core_roles]
        + [("solution", s, ubox.solutions[s]) for s in active_sols if s in ubox.solutions]
    ):
        sub = str(item.get("subdomain") or "")
        if not sub:
            continue
        rec = exposures.get(item_id) or {}
        mode = str(rec.get("mode") or "private")
        item_pub = str(rec.get("public_domain") or eff_pub or "")
        int_fqdn = f"{sub}.{eff_domain}"
        pub_fqdn = f"{sub}.{item_pub}" if (mode != "private" and item_pub) else ""
        items.append({
            "id": item_id,
            "kind": kind,
            "exposure": mode,
            "subdomain": sub,
            "internal_fqdn": int_fqdn,
            "public_fqdn": pub_fqdn,
            "port": item.get("port"),
            "scheme": item.get("scheme"),
            "installed": item_id in installed_roles or item_id in installed_sols,
        })
        lines.append(f"{item_id:<22} {mode:<15} {int_fqdn:<30} {pub_fqdn or '-'}")

    caddy_preview = render_uprize_caddyfile(
        ubox, eff_org, eff_domain, eff_pub, active_roles, active_sols, exposures
    )
    _emit_uprize(
        runner,
        as_json,
        {
            "org": eff_org,
            "domain": eff_domain,
            "public_domain": eff_pub,
            "items": items,
            "caddyfile_preview": caddy_preview,
        },
        lines,
    )
    return 0


def _cmd_exposure_set(
    ubox: UprizeBox,
    runner: Runner,
    item_id: str,
    mode: str,
    org: Optional[str],
    domain: Optional[str],
    public_domain: Optional[str],
    as_json: bool,
) -> int:
    kind, item = ubox.get_item(item_id)
    if kind is None or item is None:
        raise SystemExit(f"awnix role: unknown role or solution {item_id!r}")
    if mode not in UPRIZE_EXPOSURE_MODES:
        modes_s = ", ".join(UPRIZE_EXPOSURE_MODES)
        raise SystemExit(
            f"awnix role: exposure mode must be one of {modes_s}, got {mode!r}"
        )
    eff_org, eff_domain, eff_pub = ubox.resolve_org_domain(org, domain, public_domain)
    if mode in ("public-acme", "public-tunnel") and not eff_pub:
        msg = f"REFUSED: --public-domain is required to expose {item_id} as {mode}"
        _emit_uprize(runner, as_json, {"ok": False, "error": msg}, [msg])
        return 1

    prev_exposures = copy.deepcopy(ubox.state.get("exposures") or {})
    prev_mode = str((prev_exposures.get(item_id) or {}).get("mode") or "private")
    new_exposures = copy.deepcopy(prev_exposures)
    new_exposures[item_id] = {
        "mode": mode,
        "public_domain": eff_pub if mode != "private" else "",
        "updated_at": _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds"),
    }

    active_roles = list(ubox.state.get("installed_roles") or {})
    active_sols = list(ubox.state.get("installed_solutions") or {})
    if kind == "role" and item_id not in active_roles:
        active_roles.append(item_id)
    if kind == "solution" and item_id not in active_sols:
        active_sols.append(item_id)
    if "zeroauthy-dc" not in active_roles and "zeroauthy-dc" in ubox.core_roles:
        active_roles.insert(0, "zeroauthy-dc")

    before_caddy = render_uprize_caddyfile(
        ubox, eff_org, eff_domain, eff_pub, active_roles, active_sols, prev_exposures
    )
    after_caddy = render_uprize_caddyfile(
        ubox, eff_org, eff_domain, eff_pub, active_roles, active_sols, new_exposures
    )
    diff_txt = "".join(
        difflib.unified_diff(
            before_caddy.splitlines(keepends=True),
            after_caddy.splitlines(keepends=True),
            fromfile=f"{ubox.caddyfile_path} (before)",
            tofile=f"{ubox.caddyfile_path} (after)",
        )
    )

    runner.write_file(ubox.caddyfile_path, after_caddy, mode=0o644)
    runner.run(["systemctl", "reload-or-restart", "caddy.service"])

    ubox.state["org"] = eff_org
    ubox.state["domain"] = eff_domain
    if eff_pub:
        ubox.state["public_domain"] = eff_pub
    ubox.state["exposures"] = new_exposures
    ubox.save_state(runner)
    audit = ubox.append_audit(
        runner,
        "exposure.set",
        {
            "id": item_id,
            "previous_mode": prev_mode,
            "mode": mode,
            "domain": eff_domain,
            "public_domain": eff_pub if mode != "private" else "",
            "dry_run": not runner.apply,
        },
    )

    sub = str(item.get("subdomain") or "")
    payload = {
        "ok": True,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply),
        "id": item_id,
        "previous_mode": prev_mode,
        "mode": mode,
        "internal_fqdn": f"{sub}.{eff_domain}",
        "public_fqdn": f"{sub}.{eff_pub}" if (mode != "private" and eff_pub) else "",
        "caddyfile_path": str(ubox.caddyfile_path),
        "caddyfile_preview": after_caddy,
        "caddyfile_diff": diff_txt,
        "audit_sha256": audit["sha256"],
    }
    lines = [
        f"exposure {item_id}: {prev_mode} -> {mode}",
        f"  internal: https://{sub}.{eff_domain}",
    ]
    if payload["public_fqdn"]:
        lines.append(f"  public:   https://{payload['public_fqdn']}")
    if diff_txt:
        lines.append(diff_txt.rstrip())
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, payload, lines)
    return 0


def _cmd_join_code_create(
    ubox: UprizeBox,
    runner: Runner,
    org: Optional[str],
    domain: Optional[str],
    server_url: Optional[str],
    ttl_minutes: int,
    max_uses: int,
    gpo_profile: str,
    label: str,
    as_json: bool,
) -> int:
    if ttl_minutes < 1 or ttl_minutes > 43200:
        raise SystemExit("awnix role: --ttl-minutes must be between 1 and 43200")
    if max_uses < 1 or max_uses > 1000:
        raise SystemExit("awnix role: --max-uses must be between 1 and 1000")
    eff_org, eff_domain, _ = ubox.resolve_org_domain(org, domain)
    eff_url = (
        _validate_server_url(server_url)
        if server_url
        else f"https://server.{eff_domain}"
    )

    key_bytes, kid, ephemeral = _load_or_create_join_key(
        ubox, runner, create_if_missing=True
    )
    if key_bytes is None:
        raise SystemExit("awnix role: failed to load or create join signing key")

    now_s = int(time.time())
    exp_s = now_s + int(ttl_minutes) * 60
    code_id = "jc_" + secrets.token_hex(6)
    org_tag = re.sub(r"[^A-Z0-9]", "", eff_org.upper())[:8] or "ORG"
    human_code = f"UPRIZE-{org_tag}-{_random_join_segment(4)}-{_random_join_segment(4)}"

    bundle_payload = {
        "schema": "uprize-join-bundle/v1",
        "alg": "HS256",
        "kid": kid,
        "code_id": code_id,
        "code": human_code,
        "org": eff_org,
        "domain": eff_domain,
        "server_url": eff_url,
        "oidc_issuer": f"https://auth.{eff_domain}",
        "ca_cert_path": str(ubox.defaults.get("internal_ca_path") or "/etc/aither/tls/org-ca.crt"),
        "gpo_profile": (gpo_profile or "default").strip(),
        "iat": now_s,
        "exp": exp_s,
        "max_uses": int(max_uses),
    }
    bundle = sign_uprize_join_bundle(bundle_payload, key_bytes)
    expires_iso = _dt.datetime.fromtimestamp(
        exp_s, tz=_dt.timezone.utc
    ).isoformat(timespec="seconds")

    record = {
        "code_id": code_id,
        "code": human_code,
        "label": label,
        "org": eff_org,
        "domain": eff_domain,
        "server_url": eff_url,
        "oidc_issuer": bundle_payload["oidc_issuer"],
        "gpo_profile": bundle_payload["gpo_profile"],
        "kid": kid,
        "iat": now_s,
        "exp": exp_s,
        "expires_at": expires_iso,
        "max_uses": int(max_uses),
        "uses": 0,
        "revoked": False,
        "bundle": bundle,
    }
    ubox.state["org"] = eff_org
    ubox.state["domain"] = eff_domain
    ubox.state["join_codes"][code_id] = record
    ubox.save_state(runner)
    audit = ubox.append_audit(
        runner,
        "join_code.create",
        {
            "code_id": code_id,
            "org": eff_org,
            "domain": eff_domain,
            "kid": kid,
            "exp": exp_s,
            "max_uses": int(max_uses),
            "dry_run": not runner.apply,
        },
    )

    out_payload = {
        "ok": True,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply),
        "ephemeral_preview": ephemeral,
        "code_id": code_id,
        "code": human_code,
        "bundle": bundle,
        "org": eff_org,
        "domain": eff_domain,
        "server_url": eff_url,
        "oidc_issuer": bundle_payload["oidc_issuer"],
        "ca_cert_path": bundle_payload["ca_cert_path"],
        "gpo_profile": bundle_payload["gpo_profile"],
        "key_id": kid,
        "key_file": str(ubox.join_key_path),
        "iat": now_s,
        "exp": exp_s,
        "expires_at": expires_iso,
        "max_uses": int(max_uses),
        "audit_sha256": audit["sha256"],
    }
    lines = [
        f"join-code {code_id}: {human_code}",
        f"  org/domain:  {eff_org} ({eff_domain})",
        f"  server_url:  {eff_url}",
        f"  oidc_issuer: {bundle_payload['oidc_issuer']}",
        f"  expires_at:  {expires_iso} (max_uses={max_uses})",
        f"  signing_kid: {kid} (key file: {ubox.join_key_path}, mode 0600)",
        f"  bundle:      {bundle}",
    ]
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to persist.")
    _emit_uprize(runner, as_json, out_payload, lines)
    return 0


def _resolve_join_bundle_input(ubox: UprizeBox, raw_input: str) -> Tuple[Optional[str], str]:
    token = (raw_input or "").strip()
    if not token:
        return None, "empty join-code input"
    if token.startswith(UPRIZE_JOIN_PREFIX + "."):
        return token, ""
    p = Path(token)
    if p.is_file():
        try:
            content = p.read_text(encoding="utf-8").strip()
        except OSError as exc:
            return None, f"cannot read {p}: {exc}"
        if content.startswith("{"):
            try:
                obj = json.loads(content)
            except ValueError as exc:
                return None, f"invalid join-code JSON file {p}: {exc}"
            if isinstance(obj, dict) and isinstance(obj.get("bundle"), str):
                return obj["bundle"].strip(), ""
            return None, f"join-code JSON file {p} lacks string 'bundle' field"
        return content, ""
    codes = ubox.state.get("join_codes") or {}
    if token in codes and isinstance(codes[token], dict):
        return str(codes[token].get("bundle") or ""), ""
    for rec in codes.values():
        if isinstance(rec, dict) and str(rec.get("code") or "").upper() == token.upper():
            return str(rec.get("bundle") or ""), ""
    return token, ""


def _cmd_join_code_inspect(
    ubox: UprizeBox,
    runner: Runner,
    code_or_file: str,
    as_json: bool,
) -> int:
    bundle, err = _resolve_join_bundle_input(ubox, code_or_file)
    if not bundle:
        _emit_uprize(runner, as_json, {"valid": False, "error": err}, [f"INVALID: {err}"])
        return 1
    key_bytes, kid, _ = _load_or_create_join_key(ubox, runner, create_if_missing=False)
    sig_ok, payload, reason = verify_uprize_join_bundle(bundle, key_bytes)

    revoked = False
    exhausted = False
    uses = 0
    if isinstance(payload, dict):
        cid = str(payload.get("code_id") or "")
        stored = (ubox.state.get("join_codes") or {}).get(cid)
        if isinstance(stored, dict):
            revoked = bool(stored.get("revoked"))
            uses = int(stored.get("uses") or 0)
            max_uses = int(stored.get("max_uses") or payload.get("max_uses") or 1)
            exhausted = uses >= max_uses

    valid = bool(sig_ok and not revoked and not exhausted)
    if revoked:
        reason = "join code revoked"
    elif exhausted:
        reason = "join code max uses exhausted"

    result = {
        "valid": valid,
        "signature_valid": bool(sig_ok),
        "revoked": revoked,
        "exhausted": exhausted,
        "uses": uses,
        "reason": reason,
        "server_key_id": kid or None,
        "payload": payload,
    }
    lines = [
        f"join-code inspect: {'VALID' if valid else 'INVALID'} ({reason})",
    ]
    if isinstance(payload, dict):
        lines += [
            f"  code_id:     {payload.get('code_id')}",
            f"  code:        {payload.get('code')}",
            f"  org/domain:  {payload.get('org')} ({payload.get('domain')})",
            f"  server_url:  {payload.get('server_url')}",
            f"  oidc_issuer: {payload.get('oidc_issuer')}",
            f"  revoked:     {revoked}",
        ]
    _emit_uprize(runner, as_json, result, lines)
    return 0 if valid else 1


def _cmd_join_code_revoke(
    ubox: UprizeBox,
    runner: Runner,
    code_id_or_code: str,
    as_json: bool,
) -> int:
    codes = ubox.state.get("join_codes") or {}
    target_id: Optional[str] = None
    if code_id_or_code in codes:
        target_id = code_id_or_code
    else:
        for cid, rec in codes.items():
            if not isinstance(rec, dict):
                continue
            if str(rec.get("code") or "").upper() == code_id_or_code.upper():
                target_id = cid
                break
    if not target_id:
        msg = f"join-code {code_id_or_code!r} not found"
        _emit_uprize(runner, as_json, {"ok": False, "error": msg}, [f"REFUSED: {msg}"])
        return 1

    now_iso = _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")
    codes[target_id]["revoked"] = True
    codes[target_id]["revoked_at"] = now_iso
    ubox.save_state(runner)
    audit = ubox.append_audit(
        runner,
        "join_code.revoke",
        {"code_id": target_id, "revoked_at": now_iso, "dry_run": not runner.apply},
    )
    lines = [f"join-code {target_id}: revoked ({now_iso})"]
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to persist.")
    _emit_uprize(
        runner,
        as_json,
        {
            "ok": True,
            "dry_run": not runner.apply,
            "applied": bool(runner.apply),
            "code_id": target_id,
            "revoked": True,
            "revoked_at": now_iso,
            "audit_sha256": audit["sha256"],
        },
        lines,
    )
    return 0


def _awpatch_bin() -> str:
    explicit = os.environ.get("AWNIX_AWPATCH_BIN", "").strip()
    if explicit:
        return explicit
    found = shutil.which("awpatch")
    if found:
        return found
    local_bin = Path.home() / ".local" / "bin" / "awpatch"
    if local_bin.is_file() and os.access(local_bin, os.X_OK):
        return str(local_bin)
    return "awpatch"


def _parse_cli_json_output(raw: str) -> Optional[Any]:
    text = (raw or "").strip()
    if not text or not text.startswith(("{", "[")):
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def _cmd_patch_status(
    ubox: UprizeBox,
    runner: Runner,
    base_url: Optional[str],
    policy_dir: Optional[str],
    limit: Optional[int],
    as_json: bool,
) -> int:
    argv: List[str] = [_awpatch_bin()]
    if base_url:
        argv += ["--base-url", _validate_server_url(base_url)]
    argv.append("status")
    if policy_dir:
        argv += ["--policy-dir", policy_dir]
    if limit is not None:
        argv += ["--limit", str(limit)]
    rc, out = runner.run(argv, mutating=False)
    parsed = _parse_cli_json_output(out)
    available = rc != 127
    payload: Dict[str, Any] = {
        "ok": rc == 0,
        "available": available,
        "rc": rc,
        "command": argv,
        "status": parsed if parsed is not None else out.strip(),
    }
    lines = [out.strip() or f"awpatch status rc={rc}"]
    _emit_uprize(runner, as_json, payload, lines)
    return 0 if rc == 0 else 1


def _cmd_patch_verify(
    ubox: UprizeBox,
    runner: Runner,
    source: Optional[str],
    base_url: Optional[str],
    expect_key: Optional[str],
    expect_bundle_key: Optional[str],
    require_bundle_sig: bool,
    allow_no_proofs: bool,
    as_json: bool,
) -> int:
    argv: List[str] = [_awpatch_bin()]
    if base_url:
        argv += ["--base-url", _validate_server_url(base_url)]
    argv.append("verify")
    if source:
        argv.append(source)
    if expect_key:
        argv += ["--expect-key", expect_key]
    if expect_bundle_key:
        argv += ["--expect-bundle-key", expect_bundle_key]
    if require_bundle_sig:
        argv.append("--require-bundle-sig")
    if allow_no_proofs:
        argv.append("--allow-no-proofs")
    rc, out = runner.run(argv, mutating=False)
    parsed = _parse_cli_json_output(out)
    payload: Dict[str, Any] = {
        "ok": rc == 0,
        "available": rc != 127,
        "rc": rc,
        "command": argv,
        "result": parsed if parsed is not None else out.strip(),
    }
    lines = [out.strip() or f"awpatch verify rc={rc}"]
    _emit_uprize(runner, as_json, payload, lines)
    return 0 if rc == 0 else 1


def _targets_include_prod(targets: str) -> bool:
    parts = [p.strip().lower() for p in (targets or "").split(",") if p.strip()]
    return any(p == "prod" or p.startswith("prod-") or p.endswith("-prod") for p in parts)


def _cmd_patch_apply(
    ubox: UprizeBox,
    runner: Runner,
    *,
    mode: str,
    targets: str,
    bundle: Optional[str],
    expect_key: Optional[str],
    include_prod: bool,
    prod_approved: bool,
    approval_card_id: str,
    policy_dir: Optional[str],
    local_only: bool,
    base_url: Optional[str],
    as_json: bool,
) -> int:
    prod_requested = bool(include_prod) or _targets_include_prod(targets)
    if prod_requested and not (prod_approved and str(approval_card_id or "").strip()):
        msg = (
            "REFUSED: prod patch rollout fails closed without both "
            "--prod-approved and --approval-card-id"
        )
        _emit_uprize(
            runner,
            as_json,
            {
                "ok": False,
                "refused": True,
                "prod_gate_failed": True,
                "error": msg,
            },
            [msg],
        )
        return 1

    argv: List[str] = [_awpatch_bin()]
    if base_url:
        argv += ["--base-url", _validate_server_url(base_url)]
    argv += ["apply", "--mode", mode]
    if targets:
        argv += ["--targets", targets]
    if bundle:
        argv += ["--bundle", bundle]
    if expect_key:
        argv += ["--expect-key", expect_key]
    if include_prod:
        argv.append("--include-prod")
    if prod_approved:
        argv.append("--prod-approved")
    if approval_card_id:
        argv += ["--approval-card-id", approval_card_id]
    if policy_dir:
        argv += ["--policy-dir", policy_dir]
    if local_only:
        argv.append("--local-only")

    rc, out = runner.run(argv, mutating=True)
    parsed = _parse_cli_json_output(out)
    audit = ubox.append_audit(
        runner,
        "patch.apply",
        {
            "mode": mode,
            "targets": targets,
            "include_prod": prod_requested,
            "prod_approved": bool(prod_approved),
            "approval_card_id": approval_card_id,
            "dry_run": not runner.apply,
            "rc": rc,
        },
    )
    payload: Dict[str, Any] = {
        "ok": rc == 0,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply and rc == 0),
        "rc": rc,
        "command": argv,
        "result": parsed if parsed is not None else out.strip(),
        "audit_sha256": audit["sha256"],
    }
    lines = [
        f"patch apply (mode={mode} dry_run={not runner.apply}): rc={rc}",
    ]
    if out.strip():
        lines.append(out.strip())
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, payload, lines)
    return 0 if rc == 0 else 1


def _cmd_patch_rollback(
    ubox: UprizeBox,
    runner: Runner,
    *,
    snapshot_id: Optional[str],
    mode: Optional[str],
    expect_key: Optional[str],
    policy_dir: Optional[str],
    local_only: bool,
    base_url: Optional[str],
    as_json: bool,
) -> int:
    argv: List[str] = [_awpatch_bin()]
    if base_url:
        argv += ["--base-url", _validate_server_url(base_url)]
    argv.append("rollback")
    if snapshot_id:
        argv += ["--snapshot-id", snapshot_id]
    if mode:
        argv += ["--mode", mode]
    if expect_key:
        argv += ["--expect-key", expect_key]
    if policy_dir:
        argv += ["--policy-dir", policy_dir]
    if local_only:
        argv.append("--local-only")

    rc, out = runner.run(argv, mutating=True)
    parsed = _parse_cli_json_output(out)
    audit = ubox.append_audit(
        runner,
        "patch.rollback",
        {
            "snapshot_id": snapshot_id or "latest",
            "mode": mode or "",
            "dry_run": not runner.apply,
            "rc": rc,
        },
    )
    payload: Dict[str, Any] = {
        "ok": rc == 0,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply and rc == 0),
        "rc": rc,
        "command": argv,
        "result": parsed if parsed is not None else out.strip(),
        "audit_sha256": audit["sha256"],
    }
    lines = [
        f"patch rollback (snapshot={snapshot_id or 'latest'} dry_run={not runner.apply}): rc={rc}",
    ]
    if out.strip():
        lines.append(out.strip())
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, payload, lines)
    return 0 if rc == 0 else 1


def _cmd_patch_export_awpack(
    ubox: UprizeBox,
    runner: Runner,
    *,
    source: Optional[str],
    out_dir: str,
    pack_id: str,
    version: str,
    expect_key: Optional[str],
    signing_key: Optional[str],
    repo_index: Optional[str],
    repo_id: str,
    channel: str,
    base_url: Optional[str],
    as_json: bool,
) -> int:
    argv: List[str] = [_awpatch_bin()]
    if base_url:
        argv += ["--base-url", _validate_server_url(base_url)]
    argv.append("export-awpack")
    if source:
        argv.append(source)
    argv += [
        "--out",
        out_dir,
        "--pack-id",
        pack_id,
        "--version",
        version,
        "--repo-id",
        repo_id,
        "--channel",
        channel,
    ]
    if expect_key:
        argv += ["--expect-key", expect_key]
    if signing_key:
        argv += ["--signing-key", signing_key]
    if repo_index:
        argv += ["--repo-index", repo_index]

    rc, out = runner.run(argv, mutating=True)
    parsed = _parse_cli_json_output(out)
    audit = ubox.append_audit(
        runner,
        "patch.export_awpack",
        {
            "out_dir": out_dir,
            "pack_id": pack_id,
            "version": version,
            "channel": channel,
            "dry_run": not runner.apply,
            "rc": rc,
        },
    )
    payload: Dict[str, Any] = {
        "ok": rc == 0,
        "dry_run": not runner.apply,
        "applied": bool(runner.apply and rc == 0),
        "rc": rc,
        "command": argv,
        "result": parsed if parsed is not None else out.strip(),
        "audit_sha256": audit["sha256"],
    }
    lines = [
        f"patch export-awpack ({pack_id}=={version} -> {out_dir}): rc={rc}",
    ]
    if out.strip():
        lines.append(out.strip())
    if not runner.apply:
        lines.append("dry run -- nothing changed. Re-run with --apply to act.")
    _emit_uprize(runner, as_json, payload, lines)
    return 0 if rc == 0 else 1


def _probe_brick_binary(brick: str) -> Optional[str]:
    """Return resolved executable path for an ``aw*`` brick (``awdk`` also checks ``adk``)."""
    candidates = (brick, "adk") if brick == "awdk" else (brick,)
    for cand in candidates:
        found = shutil.which(cand)
        if found:
            return found
    return None


def _cmd_bricks_list(ubox: UprizeBox, runner: Runner, as_json: bool) -> int:
    roles_by_brick: Dict[str, List[str]] = {}
    sols_by_brick: Dict[str, List[str]] = {}
    for rid, role in sorted(ubox.core_roles.items()):
        for b in role.get("aw_bricks") or []:
            roles_by_brick.setdefault(str(b), []).append(rid)
    for sid, sol in sorted(ubox.solutions.items()):
        for b in sol.get("aw_bricks") or []:
            sols_by_brick.setdefault(str(b), []).append(sid)

    all_bricks = sorted(set(roles_by_brick) | set(sols_by_brick))
    rows: List[Dict[str, Any]] = []
    lines = [f"{'BRICK':<16} {'STATUS':<10} {'ROLES/SOLUTIONS':<42} BINARY"]
    installed_count = 0
    for brick in all_bricks:
        binary = _probe_brick_binary(brick)
        installed = binary is not None
        if installed:
            installed_count += 1
        r_list = sorted(roles_by_brick.get(brick) or [])
        s_list = sorted(sols_by_brick.get(brick) or [])
        rows.append({
            "brick": brick,
            "installed": installed,
            "binary": binary,
            "roles": r_list,
            "solutions": s_list,
        })
        used_by = ", ".join((r_list + s_list)[:3])
        extra = len(r_list) + len(s_list) - 3
        if extra > 0:
            used_by += f" (+{extra})"
        lines.append(
            f"{brick:<16} {'installed' if installed else 'missing':<10} "
            f"{used_by:<42} {binary or '-'}"
        )

    payload = {
        "schema": "uprize-bricks-inventory/v1",
        "total": len(rows),
        "installed_count": installed_count,
        "missing_count": len(rows) - installed_count,
        "bricks": rows,
    }
    _emit_uprize(runner, as_json, payload, lines)
    return 0


def _uprize_add_common_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--json", dest="as_json", action="store_true", help="Emit JSON output")
    p.add_argument("--state", default="", help=f"State JSON file (default {UPRIZE_STATE_DEFAULT})")
    p.add_argument("--uprize-catalog", default="", help="UprizeOS server catalog JSON override")
    p.add_argument("--catalog", default="", help="Alias for --uprize-catalog on UprizeOS verbs")


def _uprize_add_apply_flags(p: argparse.ArgumentParser) -> None:
    p.add_argument("--apply", action="store_true", help="Apply changes (default is dry run)")
    p.add_argument("--dry-run", action="store_true", help="Explicit dry run (default)")


def _uprize_role_main(argv: Sequence[str], runner: Optional[Runner] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="awnix role",
        description=(
            "UprizeOS Server OS roles, solutions, blueprints, ingress exposure, and domain join."
        ),
    )
    sub = ap.add_subparsers(dest="resource", required=True)

    # solution
    sol_p = sub.add_parser("solution", help="Manage UprizeOS Business Solutions")
    sol_sub = sol_p.add_subparsers(dest="action", required=True)

    sol_list = sol_sub.add_parser("list", help="List available Business Solutions")
    _uprize_add_common_flags(sol_list)

    sol_plan = sol_sub.add_parser("plan", help="Dry-run plan for Business Solutions")
    sol_plan.add_argument("ids", nargs="+", help="Solution IDs to plan")
    sol_plan.add_argument("--org", default=None)
    sol_plan.add_argument("--domain", default=None)
    sol_plan.add_argument("--public-domain", default=None)
    _uprize_add_common_flags(sol_plan)

    sol_add = sol_sub.add_parser("add", help="Add Business Solutions (dry-run unless --apply)")
    sol_add.add_argument("ids", nargs="+", help="Solution IDs to add")
    sol_add.add_argument("--org", default=None)
    sol_add.add_argument("--domain", default=None)
    sol_add.add_argument("--public-domain", default=None)
    _uprize_add_apply_flags(sol_add)
    _uprize_add_common_flags(sol_add)

    sol_rm = sol_sub.add_parser("remove", help="Remove a Business Solution")
    sol_rm.add_argument("id", help="Solution ID to remove")
    _uprize_add_apply_flags(sol_rm)
    _uprize_add_common_flags(sol_rm)

    # blueprint
    bp_p = sub.add_parser("blueprint", help="Manage 1-Click Company Blueprints")
    bp_sub = bp_p.add_subparsers(dest="action", required=True)

    bp_list = bp_sub.add_parser("list", help="List 1-Click Company Blueprints")
    _uprize_add_common_flags(bp_list)

    bp_plan = bp_sub.add_parser("plan", help="Dry-run plan for a Company Blueprint")
    bp_plan.add_argument("blueprint_id", help="Blueprint ID")
    bp_plan.add_argument("--org", default=None)
    bp_plan.add_argument("--domain", default=None)
    bp_plan.add_argument("--public-domain", default=None)
    _uprize_add_common_flags(bp_plan)

    bp_apply = bp_sub.add_parser(
        "apply", help="Deploy a Company Blueprint (dry-run unless --apply)"
    )
    bp_apply.add_argument("blueprint_id", help="Blueprint ID")
    bp_apply.add_argument("--org", default=None)
    bp_apply.add_argument("--domain", default=None)
    bp_apply.add_argument("--public-domain", default=None)
    bp_apply.add_argument(
        "--core-only",
        action="store_true",
        help="Deploy free core closure only if commercial add-ons in blueprint are unlicensed",
    )
    _uprize_add_apply_flags(bp_apply)
    _uprize_add_common_flags(bp_apply)

    # exposure
    exp_p = sub.add_parser("exposure", help="Manage split-horizon Caddy exposure per app")
    exp_sub = exp_p.add_subparsers(dest="action", required=True)

    exp_list = exp_sub.add_parser("list", help="List app exposure modes and subdomains")
    exp_list.add_argument("--org", default=None)
    exp_list.add_argument("--domain", default=None)
    _uprize_add_common_flags(exp_list)

    exp_set = exp_sub.add_parser("set", help="Set exposure mode for a role or solution")
    exp_set.add_argument("id", help="Role or solution ID")
    exp_set.add_argument("mode", choices=list(UPRIZE_EXPOSURE_MODES))
    exp_set.add_argument("--org", default=None)
    exp_set.add_argument("--domain", default=None)
    exp_set.add_argument("--public-domain", default=None)
    _uprize_add_apply_flags(exp_set)
    _uprize_add_common_flags(exp_set)

    # join-code
    jc_p = sub.add_parser("join-code", help="Manage signed Workstation Domain Join codes")
    jc_sub = jc_p.add_subparsers(dest="action", required=True)

    jc_create = jc_sub.add_parser("create", help="Mint a signed Workstation Join Code")
    jc_create.add_argument("--org", default=None)
    jc_create.add_argument("--domain", default=None)
    jc_create.add_argument("--server-url", default=None)
    jc_create.add_argument("--ttl-minutes", type=int, default=60)
    jc_create.add_argument("--max-uses", type=int, default=5)
    jc_create.add_argument("--gpo-profile", default="default")
    jc_create.add_argument("--label", default="")
    _uprize_add_apply_flags(jc_create)
    _uprize_add_common_flags(jc_create)

    jc_inspect = jc_sub.add_parser("inspect", help="Verify and inspect a signed Join Code")
    jc_inspect.add_argument("code_or_file", help="UPRIZE1 bundle, file path, code_id, or code")
    _uprize_add_common_flags(jc_inspect)

    jc_revoke = jc_sub.add_parser("revoke", help="Revoke an issued Join Code")
    jc_revoke.add_argument("code_id", help="code_id or UPRIZE-... code")
    _uprize_add_apply_flags(jc_revoke)
    _uprize_add_common_flags(jc_revoke)

    # patch (awpatch WSUS / cryptographic security-patch management)
    pt_p = sub.add_parser("patch", help="Cryptographic security-patch delivery (awpatch)")
    pt_sub = pt_p.add_subparsers(dest="action", required=True)

    pt_status = pt_sub.add_parser("status", help="Show active awpatch status (read-only)")
    pt_status.add_argument("--base-url", default=None)
    pt_status.add_argument("--policy-dir", default=None)
    pt_status.add_argument("--limit", type=int, default=None)
    _uprize_add_common_flags(pt_status)

    pt_verify = pt_sub.add_parser("verify", help="Verify awseal Ed25519 + RED->PATCH->GREEN")
    pt_verify.add_argument("source", nargs="?", default=None)
    pt_verify.add_argument("--base-url", default=None)
    pt_verify.add_argument("--expect-key", default=None)
    pt_verify.add_argument("--expect-bundle-key", default=None)
    pt_verify.add_argument("--require-bundle-sig", action="store_true")
    pt_verify.add_argument("--allow-no-proofs", action="store_true")
    _uprize_add_common_flags(pt_verify)

    pt_apply = pt_sub.add_parser("apply", help="Apply verified patches (dry-run unless --apply)")
    pt_apply.add_argument("--mode", choices=["audit", "enforce"], default="audit")
    pt_apply.add_argument("--targets", default="")
    pt_apply.add_argument("--bundle", default=None)
    pt_apply.add_argument("--expect-key", default=None)
    pt_apply.add_argument("--include-prod", action="store_true")
    pt_apply.add_argument("--prod-approved", action="store_true")
    pt_apply.add_argument("--approval-card-id", default="")
    pt_apply.add_argument("--policy-dir", default=None)
    pt_apply.add_argument("--local-only", action="store_true")
    pt_apply.add_argument("--base-url", default=None)
    _uprize_add_apply_flags(pt_apply)
    _uprize_add_common_flags(pt_apply)

    pt_rb = pt_sub.add_parser("rollback", help="Atomic snapshot rollback (dry-run unless --apply)")
    pt_rb.add_argument("--snapshot-id", default=None)
    pt_rb.add_argument("--mode", choices=["audit", "enforce"], default=None)
    pt_rb.add_argument("--expect-key", default=None)
    pt_rb.add_argument("--policy-dir", default=None)
    pt_rb.add_argument("--local-only", action="store_true")
    pt_rb.add_argument("--base-url", default=None)
    _uprize_add_apply_flags(pt_rb)
    _uprize_add_common_flags(pt_rb)

    pt_exp = pt_sub.add_parser(
        "export-awpack", help="Export verified patches as .awpack (dry-run unless --apply)"
    )
    pt_exp.add_argument("source", nargs="?", default=None)
    pt_exp.add_argument("--out", "-o", required=True)
    pt_exp.add_argument("--pack-id", default="awpatch.rules")
    pt_exp.add_argument("--version", default="0.1.0")
    pt_exp.add_argument("--expect-key", default=None)
    pt_exp.add_argument("--signing-key", default=None)
    pt_exp.add_argument("--repo-index", default=None)
    pt_exp.add_argument("--repo-id", default="aitherium-official")
    pt_exp.add_argument(
        "--channel", default="stable", choices=["stable", "beta", "canary", "pinned"]
    )
    pt_exp.add_argument("--base-url", default=None)
    _uprize_add_apply_flags(pt_exp)
    _uprize_add_common_flags(pt_exp)

    # bricks (live aw* substrate inventory)
    br_p = sub.add_parser("bricks", help="Report live installed status of catalog aw* bricks")
    _uprize_add_common_flags(br_p)

    args = ap.parse_args(list(argv))
    apply_req = bool(getattr(args, "apply", False))
    dry_req = bool(getattr(args, "dry_run", False))
    if apply_req and dry_req:
        ap.error("--apply and --dry-run are mutually exclusive")
    apply_flag = apply_req and not dry_req
    as_json = bool(getattr(args, "as_json", False))

    r = runner or Runner(apply=apply_flag, quiet=as_json)
    r.apply = apply_flag
    prev_quiet = getattr(r, "quiet", False)
    r.quiet = as_json

    cat_override = (getattr(args, "uprize_catalog", "") or getattr(args, "catalog", "")).strip()
    state_arg = (getattr(args, "state", "") or os.environ.get("AWNIX_UPRIZE_STATE", "")).strip()
    ubox = UprizeBox(
        load_uprize_catalog(Path(cat_override) if cat_override else None),
        Path(state_arg or UPRIZE_STATE_DEFAULT),
    )

    try:
        if args.resource == "solution":
            if args.action == "list":
                return _cmd_solution_list(ubox, r, as_json)
            if args.action == "plan":
                return _cmd_solution_plan(
                    ubox, r, args.ids, args.org, args.domain, args.public_domain, as_json
                )
            if args.action == "add":
                return _cmd_solution_add(
                    ubox, r, args.ids, args.org, args.domain, args.public_domain, as_json
                )
            return _cmd_solution_remove(ubox, r, args.id, as_json)

        if args.resource == "blueprint":
            if args.action == "list":
                return _cmd_blueprint_list(ubox, r, as_json)
            if args.action == "plan":
                return _cmd_blueprint_plan(
                    ubox, r, args.blueprint_id, args.org, args.domain, args.public_domain, as_json
                )
            return _cmd_blueprint_apply(
                ubox,
                r,
                args.blueprint_id,
                args.org,
                args.domain,
                args.public_domain,
                bool(args.core_only),
                as_json,
            )

        if args.resource == "exposure":
            if args.action == "list":
                return _cmd_exposure_list(ubox, r, args.org, args.domain, as_json)
            return _cmd_exposure_set(
                ubox,
                r,
                args.id,
                args.mode,
                args.org,
                args.domain,
                args.public_domain,
                as_json,
            )

        if args.resource == "bricks":
            return _cmd_bricks_list(ubox, r, as_json)

        if args.resource == "patch":
            if args.action == "status":
                return _cmd_patch_status(
                    ubox, r, args.base_url, args.policy_dir, args.limit, as_json
                )
            if args.action == "verify":
                return _cmd_patch_verify(
                    ubox,
                    r,
                    args.source,
                    args.base_url,
                    args.expect_key,
                    args.expect_bundle_key,
                    bool(args.require_bundle_sig),
                    bool(args.allow_no_proofs),
                    as_json,
                )
            if args.action == "apply":
                return _cmd_patch_apply(
                    ubox,
                    r,
                    mode=args.mode,
                    targets=args.targets,
                    bundle=args.bundle,
                    expect_key=args.expect_key,
                    include_prod=bool(args.include_prod),
                    prod_approved=bool(args.prod_approved),
                    approval_card_id=args.approval_card_id,
                    policy_dir=args.policy_dir,
                    local_only=bool(args.local_only),
                    base_url=args.base_url,
                    as_json=as_json,
                )
            if args.action == "rollback":
                return _cmd_patch_rollback(
                    ubox,
                    r,
                    snapshot_id=args.snapshot_id,
                    mode=args.mode,
                    expect_key=args.expect_key,
                    policy_dir=args.policy_dir,
                    local_only=bool(args.local_only),
                    base_url=args.base_url,
                    as_json=as_json,
                )
            return _cmd_patch_export_awpack(
                ubox,
                r,
                source=args.source,
                out_dir=args.out,
                pack_id=args.pack_id,
                version=args.version,
                expect_key=args.expect_key,
                signing_key=args.signing_key,
                repo_index=args.repo_index,
                repo_id=args.repo_id,
                channel=args.channel,
                base_url=args.base_url,
                as_json=as_json,
            )

        if args.action == "create":
            return _cmd_join_code_create(
                ubox,
                r,
                args.org,
                args.domain,
                args.server_url,
                args.ttl_minutes,
                args.max_uses,
                args.gpo_profile,
                args.label,
                as_json,
            )
        if args.action == "inspect":
            return _cmd_join_code_inspect(ubox, r, args.code_or_file, as_json)
        return _cmd_join_code_revoke(ubox, r, args.code_id, as_json)
    finally:
        r.quiet = prev_quiet


def role_main(argv: Sequence[str], runner: Optional[Runner] = None) -> int:
    argv_list = list(argv)
    if argv_list and argv_list[0] in UPRIZE_VERBS:
        return _uprize_role_main(argv_list, runner=runner)
    ap = argparse.ArgumentParser(prog="awnix role", description="Add and remove awnix OS roles.")
    ap.add_argument(
        "verb",
        choices=["list", "status", "add", "remove", "configure", "hook", "migrate"],
    )
    ap.add_argument("role", nargs="?")
    ap.add_argument("kind", nargs="?", help="hook: backup|restore|replicate")
    ap.add_argument("--param", dest="params", action="append", default=[], metavar="NAME=VALUE",
                    help="hook placeholder value (restore/replicate), e.g. backup_id=...")
    ap.add_argument("--set", dest="sets", action="append", default=[], metavar="KEY=VALUE")
    ap.add_argument("--apply", action="store_true", help="act (default is a dry run)")
    ap.add_argument(
        "--dry-run", action="store_true", help="explicit dry run (default when --apply is omitted)"
    )
    ap.add_argument("--runtime", choices=["aitherd", "legacy"], default="aitherd",
                    help="add: runtime mode (default: aitherd; opt-out: legacy)")
    ap.add_argument("--to", dest="migrate_to", choices=["aitherd", "legacy"], default="",
                    help="migrate: target runtime (aitherd|legacy)")
    ap.add_argument("--wave", default="all", choices=["1", "2", "3", "4", "all"],
                    help="migrate: rolling cutover wave (1|2|3|4|all; default: all)")
    ap.add_argument("--peer", dest="peers", action="append", default=[], metavar="ROLE=URL",
                    help="mixed-fleet remote peer override, e.g. genesis=https://peer:8001")
    ap.add_argument("--skip-backup-for-test", action="store_true",
                    help="migrate: skip pre-migration backup hooks (test harnesses only)")
    ap.add_argument("--state", default="", help=f"state file (default {STATE_DEFAULT})")
    ap.add_argument("--catalog", default="", help="catalog JSON (default: the installed one)")
    args = ap.parse_args(list(argv))
    if args.apply and args.dry_run:
        ap.error("--apply and --dry-run are mutually exclusive")
    apply_flag = bool(args.apply) and not bool(args.dry_run)
    r = runner or Runner(apply=apply_flag)
    r.apply = apply_flag
    box = Box(load_catalog(Path(args.catalog) if args.catalog else None),
              Path(args.state or os.environ.get("AWNIX_ROLES_STATE", "") or STATE_DEFAULT))
    if args.verb in ("add", "remove", "configure", "hook") and not args.role:
        ap.error(f"{args.verb} needs a role")
    if args.verb == "migrate":
        if args.role:
            ap.error("migrate takes --to/--wave, not a positional role")
        if not args.migrate_to:
            ap.error("migrate requires --to={aitherd,legacy}")
        return cmd_migrate(
            box,
            r,
            args.migrate_to,
            wave=args.wave,
            peers=parse_peers(args.peers),
            skip_backup_for_test=args.skip_backup_for_test,
        )
    if args.verb == "hook":
        if not args.kind:
            ap.error("hook needs a kind: backup|restore|replicate")
        return cmd_hook(box, r, args.role, args.kind, parse_params(args.params))
    if args.verb == "list":
        return cmd_list(box, r)
    if args.verb == "status":
        return cmd_status(box, r, args.role)
    if args.verb == "add":
        return cmd_add(
            box,
            r,
            args.role,
            parse_sets(args.sets),
            runtime=args.runtime,
            peers=parse_peers(args.peers),
        )
    if args.verb == "remove":
        return cmd_remove(box, r, args.role)
    return cmd_configure(box, r, args.role, parse_sets(args.sets))


def main(argv: Optional[Sequence[str]] = None) -> int:
    """`awnix role ...` (installed as /usr/bin/awnix)."""
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(__doc__.split("\n\n")[1] if __doc__ else "awnix role ...")
        return 0 if args else 2
    if args[0] != "role":
        print(
            f"awnix: unknown command {args[0]!r} (only `role` is implemented here)",
            file=sys.stderr,
        )
        return 2
    return role_main(args[1:])


if __name__ == "__main__":
    sys.exit(main())
