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
import hashlib
import json
import os
import re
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

    def __init__(self, apply: bool = False, out: Any = None) -> None:
        self.apply = apply
        self.out = out or sys.stdout

    def say(self, msg: str) -> None:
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


def role_main(argv: Sequence[str], runner: Optional[Runner] = None) -> int:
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
