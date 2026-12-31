#!/usr/bin/python3.11
"""awnix-enroll -- zero-touch workspace enrollment for a generic awnix box.

Installed as /usr/libexec/awnix/awnix-enroll, so `awnix enroll ...` runs it through the
dispatcher.  Stdlib only and Python 3.10 compatible, like every awnix CLI.

    awnix enroll [run] [--portal URL] [--no-login] [--dry-run] [--apply-bootc] [--json]
    awnix enroll reconcile [--dry-run] [--apply-bootc] [--quiet] [--json]
    awnix enroll status [--json]
    awnix-enroll --self-test | --list-verbs

What it does, in order -- and what it reuses instead of re-inventing:

  1. SIGN IN.  The bearer is /etc/awnix/link.token, which `awnix-setup --link` already writes
     (RFC 8628 against AitherIdentity /auth/device/code + /auth/device/token).  With no token
     this runs that SAME flow through awnix_setup.core -- prints the code, URL and a QR when
     `qrencode` exists -- and stores the result with core.write_link_token().  Nothing secret
     is baked into the image.
  2. ASK THE CONTROL PLANE.  POST {portal}/v1/device-enroll/manifest with this box's hardware
     report.  The control plane resolves the bearer to the account's workspace (tenant),
     checks the licence, and returns the enrollment manifest.  The tenant is NEVER sent by
     this client.  When an Ed25519 public key is present (/usr/share/awnix/enroll-pubkey.pem,
     /etc/awnix/enroll-pubkey.pem, AITHER_ENROLL_PUBKEY_FILE, or AITHER_ENROLL_PUBKEY) or
     AITHER_ENROLL_VERIFY_SIG=1 is set, `manifest_signature` + `manifest_key_id` MUST verify
     offline against that key (fail-closed).
  3. JOIN THE WORKSPACE'S MESH.  `awnix mesh join -` with the one-time enroll token on stdin
     (never argv, never disk); optionally `tailscale up --auth-key=file:` for headscale.
  4. PICK AND PERSIST THE LANE.  Hardware -> tier (RTX 5090 -> 256E, RTX 5070 -> 128E, CPU-only
     or small -> AitherBits-4B), written to /etc/awnix/awzeal-lane.env as DEFAULT_LANE.  The
     box chooses from its OWN probe; the server's pick is advisory.
  5. BRAND & STAGE-ONLY OS SWITCH.  /etc/awnix/brand.json.  A bootc image switch is STAGED only
     (`bootc switch --apply=false`, never `--apply` or `--soft-reboot`, never a surprise reboot)
     and only when the workspace asks for it AND this box opted in (--apply-bootc or
     apply_bootc=1 in /etc/awnix/enroll.conf).
  6. LAN PRESENCE BEACON.  Best-effort non-fatal `adk awconnect beacon enable --tenant <id>`
     as the last step of enrollment; a missing `adk` or Avahi error logs a warning and never
     fails enrollment.
  7. DAY 2.  `reconcile` (awnix-reconcile.timer) polls /v1/device-enroll/desired-state, checks
     digest + optional Ed25519 signature, applies a CLOSED schema (lane, awsettings keys, a
     staged bootc image), runs a health check, and puts config back if it fails.

This program VERIFIES signatures only; it holds no signing key and has no signing code.

Offline first: no network exits 2 and changes nothing; the timer tries again.

Exit: 0 ok / nothing to do, 1 refused or invalid, 2 offline / could not judge, 3 not entitled.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import ctypes
import ctypes.util
import hashlib
import json
import os
import re
import shutil
import ssl  # noqa: F401 -- ensures OpenSSL libcrypto is loaded in-process for ctypes verify
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable

VERSION = 1
SCHEMA = 1
UA = "awnix-enroll"

# Installed: /usr/lib/awnix-setup/awnix_setup.  Dev/self-test: next to this file.
for _cand in ("/usr/lib/awnix-setup", str(Path(__file__).resolve().parent)):
    if (Path(_cand) / "awnix_setup" / "__init__.py").exists() and _cand not in sys.path:
        sys.path.insert(0, _cand)
        break

EXIT_OK, EXIT_FAIL, EXIT_PENDING, EXIT_NOT_ENTITLED = 0, 1, 2, 3

TENANT_ID_RE = re.compile(r"^tnt_[a-z0-9][a-z0-9_]{0,47}$")
KEY_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_IMAGE_RE = re.compile(r"^[a-z0-9][a-z0-9./_-]{0,127}(?::[A-Za-z0-9._-]{1,64}|@sha256:[0-9a-f]{64})$")
_LOOPBACK_URL_RE = re.compile(r"^http://(127\.0\.0\.1|localhost|\[::1\]):[0-9]{2,5}(/[A-Za-z0-9._/-]{0,64})?$")
BOOTC_IMAGE_PREFIXES = ("ghcr.io/aitherium/", "registry.aitherium.com/")
DESIRED_STATE_KEYS = frozenset(
    {"schema", "revision", "interval_min", "bootc", "lane", "awsettings", "healthcheck", "note"})
#: awsettings domains a workspace may drive.  Not `claude` (that file carries credentials'
#: neighbours) and nothing opaque: a fleet manifest tunes the desk, not the vault.
AWSETTINGS_DOMAINS = frozenset(
    {"desk", "network", "privacy", "browser", "hygiene", "mods", "companions", "world_model"}
)

#: Envelope fields excluded when computing the canonical payload digest or signature message.
UNSIGNED_MANIFEST_KEYS = frozenset({"digest", "manifest_signature", "manifest_key_id"})
SIGNING_DOMAIN = b"aither-enroll-manifest-v1:"
_ED25519_SPKI_PREFIX = bytes.fromhex("302a300506032b6570032100")
_NID_ED25519 = 1087
_LIBCRYPTO: Any = None
_TRUTHY = frozenset({"1", "true", "yes", "on", "enabled"})

#: What a box falls back to when the manifest's tier table is missing or malformed: the
#: smallest model.  Failing to a BIGGER one could OOM a laptop on first boot.
LAST_RESORT_TIER = {"id": "4b", "lane": "aitherbits-4b-v2", "model": "aitherbits-4b-v2",
                    "label": "AitherBits-4B v2", "min_vram_gb": 0, "min_ram_gb": 0}


class Refused(RuntimeError):
    """A refusal with an exit code; the message is safe to print (never a secret)."""

    def __init__(self, msg: str, code: int = EXIT_FAIL) -> None:
        super().__init__(msg)
        self.code = code


# ── paths ───────────────────────────────────────────────────────────────────────────────
class Paths:
    """Every file this verb touches, under one root so tests never touch the real tree.

    ``etc`` honours AWNIX_STATE_DIR exactly as awnix_setup.core does, so the link token the
    setup wrote and the one this reads are the same file.

    On a box: /etc/awnix/link.token (the bearer, 0600), /etc/awnix/workspace.json (written
    last), /etc/awnix/brand.json, /etc/awnix/awzeal-lane.env, /etc/awnix/reconcile.json,
    /etc/awnix/enroll.conf (the admin's switches), /etc/awnix/enroll-pubkey.pem (optional
    admin Ed25519 verifier key), /usr/share/awnix/enroll-pubkey.pem (optional baked vendor
    Ed25519 verifier key), /var/lib/awnix/enroll/applied.json.
    """

    def __init__(self, root: str = "") -> None:
        self.root = root.rstrip("/")
        etc = os.environ.get("AWNIX_STATE_DIR", "/etc/awnix")
        self.etc = self._r(etc)
        self.link_token = f"{self.etc}/link.token"
        self.workspace = f"{self.etc}/workspace.json"
        self.brand = f"{self.etc}/brand.json"
        self.lane_env = f"{self.etc}/awzeal-lane.env"
        self.conf = f"{self.etc}/enroll.conf"
        self.admin_pubkey = f"{self.etc}/enroll-pubkey.pem"
        self.vendor_pubkey = self._r("/usr/share/awnix/enroll-pubkey.pem")
        self.reconcile = f"{self.etc}/reconcile.json"
        self.applied = self._r("/var/lib/awnix/enroll/applied.json")
        self.run = self._r(os.environ.get("AWNIX_RUN_DIR", "/run/awnix"))
        self.code_file = f"{self.run}/enroll-code.json"
        self.profile = self._r(os.environ.get("AWNIX_PROFILE_FILE", "/usr/lib/awnix/profile"))

    def _r(self, p: str) -> str:
        return self.root + p if self.root else p


# ── small io helpers ────────────────────────────────────────────────────────────────────
def write_atomic(path: str, text: str, mode: int = 0o600) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=p.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def read_json(path: str) -> dict:
    try:
        d = json.loads(Path(path).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def read_token(paths: Paths) -> str:
    try:
        return Path(paths.link_token).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def parse_env_text(text: str) -> dict:
    out = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line and not line.startswith("#") and "=" in line:
            k, _, v = line.partition("=")
            out[k.strip()] = v.strip().strip("\"'")
    return out


def read_conf(paths: Paths) -> dict:
    try:
        return parse_env_text(Path(paths.conf).read_text(encoding="utf-8"))
    except OSError:
        return {}


def now_iso() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ── hardware ────────────────────────────────────────────────────────────────────────────
def parse_meminfo(text: str) -> float:
    """MemTotal in GiB, 0.0 when unreadable."""
    m = re.search(r"^MemTotal:\s+(\d+)\s*kB", text or "", re.M)
    return round(int(m.group(1)) / (1024 * 1024), 2) if m else 0.0


def parse_nvidia_smi(text: str, ram_gb: float = 0.0) -> tuple:
    """(vram_gb, gpu_name) of the LARGEST single GPU from
    ``nvidia-smi --query-gpu=name,memory.total --format=csv,noheader,nounits``.

    A unified-memory part (DGX Spark's GB10 reports ``[N/A]``) is sized by system RAM, which
    is what its GPU can actually address.  Unparseable output is (0, ''): no GPU is a valid
    answer and picks the smallest model, it is never a crash.
    """
    best = (0.0, "")
    for line in (text or "").splitlines():
        name, _, mem = line.rpartition(",")
        name, mem = name.strip(), mem.strip()
        if not name:
            continue
        if re.fullmatch(r"\d+(\.\d+)?", mem):
            vram = round(float(mem) / 1024.0, 2)  # nounits => MiB
        elif "N/A" in mem.upper() and re.search(r"GB10|SPARK", name, re.I):
            vram = float(ram_gb)
        else:
            continue
        if vram > best[0]:
            best = (vram, name)
    return best


def probe_hardware(env: dict, run: Callable) -> dict:
    """What this box can run.  Every probe is best effort and never raises."""
    meminfo = env.get("AWNIX_ENROLL_MEMINFO", "/proc/meminfo")
    try:
        ram = parse_meminfo(Path(meminfo).read_text(encoding="utf-8"))
    except OSError:
        ram = 0.0
    smi = env.get("AWNIX_ENROLL_NVIDIA_SMI") or shutil.which("nvidia-smi") or ""
    vram, name = 0.0, ""
    if smi:
        rc, out = run([smi, "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"], timeout=15)
        if rc == 0:
            vram, name = parse_nvidia_smi(out, ram)
    arch = env.get("AWNIX_ENROLL_ARCH") or os.uname().machine
    return {"vram_gb": vram, "ram_gb": ram, "gpu_name": name, "arch": arch}


def tier_table_ok(tiers: Any) -> bool:
    if not isinstance(tiers, list) or not 1 <= len(tiers) <= 16:
        return False
    for t in tiers:
        if not isinstance(t, dict) or not all(isinstance(t.get(k), str) and t[k] for k in ("id", "lane", "model")):
            return False
        for k in ("min_vram_gb", "min_ram_gb"):
            if isinstance(t.get(k), bool) or not isinstance(t.get(k), (int, float)) or t[k] < 0:
                return False
        if not all(re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,63}", t[k]) for k in ("id", "lane", "model")):
            return False
    return tiers[-1]["min_vram_gb"] == 0 and tiers[-1]["min_ram_gb"] == 0


def select_tier(vram_gb: float, ram_gb: float, tiers: Any) -> dict:
    """First tier this box meets.  VRAM is compared as a nominal whole-GB size (a card sold as
    8 GB reports 7.96 GiB); RAM as reported.  A bad table gives the smallest model."""
    if not tier_table_ok(tiers):
        return dict(LAST_RESORT_TIER)
    nominal = int(round(float(vram_gb)))
    for t in tiers:
        if nominal >= t["min_vram_gb"] and float(ram_gb) >= t["min_ram_gb"]:
            return dict(t)
    return dict(LAST_RESORT_TIER)


# ── manifest integrity, Ed25519 verification (verify ONLY), and desired-state schema ───
def canonical_payload_bytes(manifest: dict) -> bytes:
    body = {k: v for k, v in manifest.items() if k not in UNSIGNED_MANIFEST_KEYS}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def canonical_digest(manifest: dict) -> str:
    return "sha256:" + hashlib.sha256(canonical_payload_bytes(manifest)).hexdigest()


def signing_message(manifest: dict, key_id: str) -> bytes:
    if not isinstance(key_id, str) or not KEY_ID_RE.match(key_id):
        raise ValueError(f"invalid manifest_key_id {key_id!r}")
    return SIGNING_DOMAIN + key_id.encode("ascii") + b"\n" + canonical_payload_bytes(manifest)


def _b64url_decode_sig(text: str) -> bytes:
    s = (text or "").strip().removeprefix("ed25519:")
    if not s or not re.fullmatch(r"[A-Za-z0-9+/_=-]+", s):
        raise ValueError("invalid base64 signature")
    s = s.replace("+", "-").replace("/", "_").rstrip("=")
    raw = base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))
    if len(raw) != 64:
        raise ValueError("Ed25519 signature must be 64 bytes")
    return raw


def parse_public_key_bytes(material: str | bytes) -> bytes:
    """Extract the 32-byte raw Ed25519 public key from SubjectPublicKeyInfo PEM or 64-hex."""
    text = material.decode("utf-8", errors="strict") if isinstance(material, bytes) else (material or "")
    text = text.strip()
    if not text:
        raise ValueError("empty Ed25519 public key")
    if "-----BEGIN" in text:
        if "PUBLIC KEY-----" not in text:
            raise ValueError("PEM block is not a PUBLIC KEY")
        b64 = "".join(ln.strip() for ln in text.splitlines() if ln and not ln.strip().startswith("-----"))
        try:
            der = base64.b64decode(b64, validate=True)
        except ValueError as exc:
            raise ValueError(f"malformed PEM public key: {exc}") from None
        if len(der) == 44 and der.startswith(_ED25519_SPKI_PREFIX):
            return der[12:44]
        raise ValueError("PEM public key is not an Ed25519 SubjectPublicKeyInfo key")
    if re.fullmatch(r"[0-9a-fA-F]{64}", text):
        return bytes.fromhex(text)
    raise ValueError("Ed25519 public key must be a SubjectPublicKeyInfo PEM block or 64-hex key")


def _public_key_pem(raw_pub: bytes) -> str:
    b64 = base64.b64encode(_ED25519_SPKI_PREFIX + raw_pub).decode("ascii")
    return "-----BEGIN PUBLIC KEY-----\n" + b64 + "\n-----END PUBLIC KEY-----\n"


def _libcrypto_verify() -> Any:
    global _LIBCRYPTO
    if _LIBCRYPTO is not None:
        return _LIBCRYPTO
    for name in (ctypes.util.find_library("crypto"), "libcrypto.so.3", "libcrypto.so.1.1",
                 "libcrypto-3-x64.dll", "libcrypto-3.dll", "libcrypto.3.dylib"):
        if not name:
            continue
        try:
            lib = ctypes.CDLL(name)
            lib.EVP_PKEY_new_raw_public_key.argtypes = [
                ctypes.c_int, ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t
            ]
            lib.EVP_PKEY_new_raw_public_key.restype = ctypes.c_void_p
            lib.EVP_PKEY_free.argtypes = [ctypes.c_void_p]
            lib.EVP_MD_CTX_new.argtypes = []
            lib.EVP_MD_CTX_new.restype = ctypes.c_void_p
            lib.EVP_MD_CTX_free.argtypes = [ctypes.c_void_p]
            lib.EVP_DigestVerifyInit.argtypes = [
                ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p
            ]
            lib.EVP_DigestVerifyInit.restype = ctypes.c_int
            lib.EVP_DigestVerify.argtypes = [
                ctypes.c_void_p, ctypes.c_char_p, ctypes.c_size_t, ctypes.c_char_p, ctypes.c_size_t
            ]
            lib.EVP_DigestVerify.restype = ctypes.c_int
            _LIBCRYPTO = lib
            return lib
        except (OSError, AttributeError):
            continue
    return None


def verify_ed25519_raw(raw_pub: bytes, data: bytes, sig: bytes) -> bool | None:
    """Return True/False when judged, or None if no Ed25519 backend is available."""
    if len(raw_pub) != 32 or len(sig) != 64:
        return False
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        try:
            Ed25519PublicKey.from_public_bytes(raw_pub).verify(sig, data)
            return True
        except InvalidSignature:
            return False
    except ImportError:
        pass
    lib = _libcrypto_verify()
    if lib is not None:
        pkey = lib.EVP_PKEY_new_raw_public_key(_NID_ED25519, None, raw_pub, 32)
        if not pkey:
            return False
        ctx = None
        try:
            ctx = lib.EVP_MD_CTX_new()
            if not ctx or lib.EVP_DigestVerifyInit(ctx, None, None, None, pkey) != 1:
                return False
            buf = data if data else b"\x00"
            return lib.EVP_DigestVerify(ctx, sig, 64, buf, len(data)) == 1
        finally:
            if ctx:
                lib.EVP_MD_CTX_free(ctx)
            lib.EVP_PKEY_free(pkey)
    openssl = shutil.which("openssl")
    if openssl:
        with tempfile.TemporaryDirectory(prefix="awnix-enroll-verify-") as td:
            pub_p = os.path.join(td, "pub.pem")
            msg_p = os.path.join(td, "msg.bin")
            sig_p = os.path.join(td, "sig.bin")
            Path(pub_p).write_text(_public_key_pem(raw_pub), encoding="utf-8")
            Path(msg_p).write_bytes(data)
            Path(sig_p).write_bytes(sig)
            proc = subprocess.run(
                [openssl, "pkeyutl", "-verify", "-pubin", "-inkey", pub_p,
                 "-rawin", "-in", msg_p, "-sigfile", sig_p],
                capture_output=True, text=True, timeout=15, check=False,
            )
            return proc.returncode == 0 and "Verified Successfully" in (proc.stdout or "")
    return None


def verify_manifest_signature(doc: dict, public_key: str | bytes, expected_key_id: str = "") -> bool:
    """Verify ``digest``, ``manifest_key_id`` and ``manifest_signature`` against ``public_key``."""
    if not isinstance(doc, dict) or doc.get("digest") != canonical_digest(doc):
        return False
    kid = doc.get("manifest_key_id")
    sig_str = doc.get("manifest_signature")
    if not isinstance(kid, str) or not KEY_ID_RE.match(kid) or not isinstance(sig_str, str):
        return False
    if expected_key_id and kid != expected_key_id:
        return False
    try:
        raw_pub = parse_public_key_bytes(public_key)
        sig = _b64url_decode_sig(sig_str)
        msg = signing_message(doc, kid)
    except ValueError:
        return False
    verdict = verify_ed25519_raw(raw_pub, msg, sig)
    if verdict is None:
        raise Refused("cannot verify manifest signature: no Ed25519 verifier backend available", EXIT_FAIL)
    return verdict


def _resolve_pubkey_policy(paths: Paths | None, deps: Deps | None) -> tuple[bool, bytes | None, str]:
    """Return ``(require_sig, raw_pub_or_None, expected_key_id)``; fails closed on bad config."""
    env = deps.env if deps is not None else os.environ
    conf = read_conf(paths) if paths is not None else {}
    flag_raw = (env.get("AITHER_ENROLL_VERIFY_SIG") or conf.get("verify_sig") or "").strip().lower()
    flag_on = flag_raw in _TRUTHY
    expected_kid = (env.get("AITHER_ENROLL_KEY_ID") or conf.get("key_id") or "").strip()
    if expected_kid and not KEY_ID_RE.match(expected_kid):
        raise Refused(f"configured manifest key_id {expected_kid!r} is invalid", EXIT_FAIL)

    inline = (env.get("AITHER_ENROLL_PUBKEY") or "").strip()
    if inline:
        try:
            return True, parse_public_key_bytes(inline), expected_kid
        except ValueError as exc:
            raise Refused(f"invalid AITHER_ENROLL_PUBKEY ({exc})", EXIT_FAIL) from None

    explicit_file = (env.get("AITHER_ENROLL_PUBKEY_FILE") or conf.get("pubkey_file") or "").strip()
    if explicit_file:
        cands = [Path(explicit_file)]
        if paths is not None and paths.root and not explicit_file.startswith(paths.root):
            cands.append(Path(paths._r(explicit_file)))
        target = next((p for p in cands if p.is_file()), None)
        if target is None:
            raise Refused(f"configured Ed25519 public key file {explicit_file!r} does not exist", EXIT_FAIL)
        try:
            return True, parse_public_key_bytes(target.read_text(encoding="utf-8")), expected_kid
        except (OSError, ValueError) as exc:
            raise Refused(f"unusable Ed25519 public key file {explicit_file!r} ({exc})", EXIT_FAIL) from None

    if paths is not None:
        for default_path in (paths.admin_pubkey, paths.vendor_pubkey):
            p = Path(default_path)
            if p.is_file():
                try:
                    return True, parse_public_key_bytes(p.read_text(encoding="utf-8")), expected_kid
                except (OSError, ValueError) as exc:
                    raise Refused(f"unusable Ed25519 public key {default_path} ({exc})", EXIT_FAIL) from None

    if flag_on:
        raise Refused(
            "AITHER_ENROLL_VERIFY_SIG=1 requires an Ed25519 public key "
            "(AITHER_ENROLL_PUBKEY_FILE, /etc/awnix/enroll-pubkey.pem, or /usr/share/awnix/enroll-pubkey.pem)",
            EXIT_FAIL,
        )
    return False, None, expected_kid


def verify_document_authenticity(doc: dict, paths: Paths | None = None,
                                 deps: Deps | None = None, label: str = "manifest") -> bool:
    """Verify ``digest`` AND (when armed or key present) Ed25519 ``manifest_signature``.

    Returns True when an Ed25519 signature was cryptographically verified, False when unsigned
    and signature verification is not armed.  Raises ``Refused`` (fail-closed) on any mismatch.
    """
    if doc.get("digest") != canonical_digest(doc):
        raise Refused(f"{label} digest mismatch; refusing to apply it", EXIT_FAIL)
    require_sig, raw_pub, expected_kid = _resolve_pubkey_policy(paths, deps)
    has_sig_meta = ("manifest_signature" in doc and doc.get("manifest_signature") is not None) or (
        "manifest_key_id" in doc and doc.get("manifest_key_id") is not None
    )
    if has_sig_meta:
        kid = doc.get("manifest_key_id")
        sig_str = doc.get("manifest_signature")
        if not isinstance(kid, str) or not KEY_ID_RE.match(kid) or not isinstance(sig_str, str):
            raise Refused(f"{label} carries malformed signature metadata", EXIT_FAIL)
        try:
            sig = _b64url_decode_sig(sig_str)
            msg = signing_message(doc, kid)
        except ValueError as exc:
            raise Refused(f"{label} carries invalid signature ({exc})", EXIT_FAIL) from None
        if expected_kid and kid != expected_kid:
            raise Refused(f"{label} key_id {kid!r} does not match expected {expected_kid!r}", EXIT_FAIL)
        if raw_pub is not None:
            verdict = verify_ed25519_raw(raw_pub, msg, sig)
            if verdict is None:
                raise Refused(f"cannot verify {label} signature: no Ed25519 backend available", EXIT_FAIL)
            if not verdict:
                raise Refused(f"{label} Ed25519 signature verification failed; refusing to apply it", EXIT_FAIL)
            return True
    elif require_sig:
        raise Refused(f"{label} is unsigned, and Ed25519 signature verification is required", EXIT_FAIL)
    return False


def validate_desired_state(doc: Any, tiers: Any) -> tuple:
    """(clean, errors).  The closed schema: this is what stands between a merged PR and root
    on the box, so it is enforced HERE as well as on the server.  No field carries a command."""
    errors: list = []
    if not isinstance(doc, dict):
        return {}, ["desired state must be an object"]
    for key in sorted(set(doc) - DESIRED_STATE_KEYS):
        errors.append(f"unknown key {key!r}")
    clean: dict = {"schema": SCHEMA}
    if doc.get("schema", SCHEMA) != SCHEMA:
        errors.append(f"schema must be {SCHEMA}")
    rev = doc.get("revision")
    if not isinstance(rev, str) or not _REV_RE.match(rev):
        errors.append("revision is required")
    else:
        clean["revision"] = rev
    interval = doc.get("interval_min", 30)
    if isinstance(interval, bool) or not isinstance(interval, int) or not 5 <= interval <= 1440:
        errors.append("interval_min must be an integer 5..1440")
    else:
        clean["interval_min"] = interval
    bootc = doc.get("bootc")
    if bootc is not None:
        image = bootc.get("image", "") if isinstance(bootc, dict) else ""
        if (not isinstance(bootc, dict) or set(bootc) - {"image", "apply"}
                or not (isinstance(image, str) and _IMAGE_RE.match(image)
                        and image.startswith(BOOTC_IMAGE_PREFIXES))
                or not isinstance(bootc.get("apply", False), bool)):
            errors.append("bootc must be {image, apply} with a pinned vendor-registry image")
        else:
            clean["bootc"] = {"image": image, "apply": bool(bootc.get("apply", False))}
    if "lane" in doc:
        known = ({t["id"] for t in tiers} | {t["lane"] for t in tiers}) if tier_table_ok(tiers) else set()
        if doc["lane"] in known:
            clean["lane"] = doc["lane"]
        else:
            errors.append("lane is not a known lane")
    settings = doc.get("awsettings")
    if settings is not None:
        if not isinstance(settings, dict) or len(settings) > 64:
            errors.append("awsettings must be an object of at most 64 keys")
        else:
            flat = {}
            for key, val in settings.items():
                if not isinstance(key, str) or not _KEY_RE.match(key) or "." not in key:
                    errors.append(f"awsettings key {key!r} must be <domain>.<path>")
                elif key.split(".", 1)[0] not in AWSETTINGS_DOMAINS:
                    errors.append(f"awsettings domain {key.split('.', 1)[0]!r} is not drivable by a workspace")
                elif isinstance(val, bool) or isinstance(val, int) or (
                        isinstance(val, str) and len(val) <= 256 and "\n" not in val and "\x00" not in val):
                    flat[key] = val
                else:
                    errors.append(f"awsettings.{key} must be a short string, integer or boolean")
            clean["awsettings"] = flat
    health = doc.get("healthcheck")
    if health is not None:
        if not isinstance(health, dict) or set(health) - {"url", "timeout_s", "doctor"}:
            errors.append("healthcheck must be {url, timeout_s, doctor}")
        else:
            h: dict = {}
            if "url" in health:
                if isinstance(health["url"], str) and _LOOPBACK_URL_RE.match(health["url"]):
                    h["url"] = health["url"]
                else:
                    errors.append("healthcheck.url must be a loopback http URL")
            timeout = health.get("timeout_s", 20)
            if isinstance(timeout, bool) or not isinstance(timeout, int) or not 1 <= timeout <= 120:
                errors.append("healthcheck.timeout_s must be an integer 1..120")
            else:
                h["timeout_s"] = timeout
            h["doctor"] = bool(health.get("doctor", False))
            clean["healthcheck"] = h
    if "note" in doc:
        clean["note"] = str(doc["note"])[:200]
    return clean, errors


# ── io seams ────────────────────────────────────────────────────────────────────────────
def http_json(method: str, url: str, payload: dict | None = None, token: str = "",
              timeout: float = 25.0) -> tuple:
    """(status, body).  https only, except loopback (tests, a local conductor): a bearer is
    never sent in the clear.  Network failure raises OSError."""
    u = urllib.parse.urlparse(url)
    host = u.hostname or ""
    if u.scheme != "https" and not (u.scheme == "http" and host in ("127.0.0.1", "localhost", "::1")):
        raise Refused(f"refusing {url!r}: a bearer is only sent over https", EXIT_FAIL)
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"User-Agent": UA, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = "Bearer " + token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 -- scheme checked above
            raw = r.read().decode("utf-8", "replace")
            return r.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read().decode("utf-8", "replace") or "{}")
        except ValueError:
            return e.code, {}


def real_run(argv: list, input_text: str | None = None, timeout: float = 120) -> tuple:
    try:
        p = subprocess.run(argv, input=input_text, capture_output=True, text=True, timeout=timeout)  # noqa: S603
        return p.returncode, (p.stdout or "") + (p.stderr or "")
    except FileNotFoundError:
        return 127, f"{argv[0]}: not found"
    except subprocess.TimeoutExpired:
        return 124, f"{argv[0]}: timed out after {timeout}s"


class Deps:
    """The seams a test replaces.  Production wiring is the defaults."""

    def __init__(self, http: Callable | None = None, run: Callable | None = None,
                 login: Callable | None = None, env: dict | None = None,
                 out: Callable | None = None) -> None:
        self.http = http or http_json
        self.env = dict(os.environ) if env is None else env
        self._run = run or real_run
        self.login = login or device_login
        self.out = out or print

    def run(self, argv: list, input_text: str | None = None, timeout: float = 120) -> tuple:
        return self._run(argv, input_text=input_text, timeout=timeout)

    def say(self, msg: str = "") -> None:
        self.out(msg)

    def which(self, name: str) -> str | None:
        return shutil.which(name)


def portal_url(args: Any, deps: Deps) -> str:
    if getattr(args, "portal", None):
        return args.portal.rstrip("/")
    if deps.env.get("AWNIX_ENROLL_PORTAL"):
        return deps.env["AWNIX_ENROLL_PORTAL"].rstrip("/")
    ws = read_json(Paths(getattr(args, "root", "")).workspace)
    if ws.get("portal_url"):
        return str(ws["portal_url"]).rstrip("/")
    try:  # the endpoint chain every awnix CLI shares (process env > /etc > /usr/lib > literal)
        from awnix_setup import core

        return core.endpoint("AWNIX_LINK_HOST").rstrip("/")
    except Exception:  # noqa: BLE001
        return os.environ.get("AWNIX_LINK_HOST", "https://mcp.aitherium.com").rstrip("/")


# ── step 1: sign in ─────────────────────────────────────────────────────────────────────
def device_login(paths: Paths, deps: Deps) -> str:
    """RFC 8628 through awnix_setup.core -- the SAME flow `awnix-setup --link` runs."""
    try:
        from awnix_setup import core
    except ImportError as exc:
        raise Refused(f"cannot sign in: the awnix_setup package is missing ({exc})", EXIT_PENDING) from None
    try:
        ch = core.start_device_flow()
    except (OSError, urllib.error.URLError) as exc:
        raise Refused(f"cannot start sign-in (offline?): {exc}", EXIT_PENDING) from None
    code, uri = ch.get("user_code", ""), ch.get("verification_uri", "")
    full = ch.get("verification_uri_complete") or uri
    if not (ch.get("device_code") and code and uri):
        raise Refused("the identity service returned no device code", EXIT_PENDING)
    deps.say("")
    deps.say(f"  To enroll this box in your workspace, open:  {uri}")
    deps.say(f"  and enter code:                              {code}")
    qr = deps.which("qrencode")
    if qr and full:
        rc, art = deps.run([qr, "-t", "ANSIUTF8", "-m", "1", full], timeout=10)
        if rc == 0:
            deps.say(art)
    deps.say("  Waiting for approval...")
    # The console banner reads this; it holds the USER code only, never the device code.
    with contextlib.suppress(OSError):
        write_atomic(paths.code_file, json.dumps({"user_code": code, "verification_uri": uri,
                                                  "at": now_iso()}) + "\n", 0o644)
    ok, val = core.poll_device_flow(ch["device_code"], int(ch.get("interval") or 5),
                                    int(ch.get("expires_in") or 900))
    with contextlib.suppress(OSError):
        os.unlink(paths.code_file)
    if not ok:
        raise Refused(f"sign-in did not complete: {val}", EXIT_FAIL if "declined" in val else EXIT_PENDING)
    core.write_link_token(val)
    return val


def ensure_token(paths: Paths, deps: Deps, allow_login: bool, force_login: bool = False) -> str:
    tok = "" if force_login else read_token(paths)
    if tok:
        return tok
    if not allow_login:
        raise Refused("not signed in: run `sudo awnix enroll` (or `awnix setup --link`)", EXIT_FAIL)
    tok = deps.login(paths, deps)
    return tok if isinstance(tok, str) and tok else read_token(paths)


# ── step 2: manifest ────────────────────────────────────────────────────────────────────
def fetch_manifest(paths: Paths, deps: Deps, portal: str, allow_login: bool) -> dict:
    # Fail fast if signature verification was requested with a missing/bad local public key.
    _resolve_pubkey_policy(paths, deps)
    hw = probe_hardware(deps.env, deps.run)
    host = (deps.env.get("AWNIX_ENROLL_HOSTNAME") or os.uname().nodename or "awnix").split(".")[0][:63]
    body = {"hostname": host, "hardware": hw}
    token = ensure_token(paths, deps, allow_login)
    relogged = False
    while True:
        try:
            status, doc = deps.http("POST", f"{portal}/v1/device-enroll/manifest", body, token)
        except (OSError, urllib.error.URLError) as exc:
            raise Refused(f"cannot reach {portal} ({exc}); will retry", EXIT_PENDING) from None
        if status == 401 and allow_login and not relogged:
            relogged = True  # an expired bearer is the commonest cause: sign in once more
            token = ensure_token(paths, deps, True, force_login=True)
            continue
        break
    if status == 200 and isinstance(doc, dict):
        return validate_manifest(doc, paths=paths, deps=deps)
    detail = doc.get("detail") if isinstance(doc, dict) else None
    reason = (detail.get("error") or detail.get("message") if isinstance(detail, dict) else detail) or ""
    if status == 401:
        raise Refused("the bearer was refused: sign in again with `sudo awnix enroll`", EXIT_FAIL)
    if status == 402:
        raise Refused(f"this workspace is not entitled to enroll devices ({reason or 'license'})",
                      EXIT_NOT_ENTITLED)
    if status == 403:
        raise Refused(f"enrollment refused ({reason or 'no workspace for this account'})", EXIT_FAIL)
    if status == 501:
        raise Refused("zero-touch enrollment is not enabled on this control plane yet", EXIT_PENDING)
    if status in (422, 400):
        raise Refused(f"the control plane rejected this box's report ({reason})", EXIT_FAIL)
    raise Refused(f"control plane answered HTTP {status}; will retry", EXIT_PENDING)


def validate_manifest(doc: dict, paths: Paths | None = None, deps: Deps | None = None) -> dict:
    """Refuse a manifest that is not exactly what the control plane signed/sent."""
    if doc.get("schema") != SCHEMA:
        raise Refused(f"unsupported manifest schema {doc.get('schema')!r}", EXIT_FAIL)
    verify_document_authenticity(doc, paths=paths, deps=deps, label="manifest")
    if not TENANT_ID_RE.match(str(doc.get("tenant_id", ""))):
        raise Refused("manifest carries no valid tenant id", EXIT_FAIL)
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", str(doc.get("node_id", ""))):
        raise Refused("manifest carries no valid node id", EXIT_FAIL)
    mesh = doc.get("mesh")
    if not isinstance(mesh, dict) or not mesh.get("enroll_token"):
        raise Refused("manifest carries no mesh credential", EXIT_FAIL)
    return doc


# ── steps 3-6: apply ────────────────────────────────────────────────────────────────────
class Steps(list):
    def add(self, step: str, ok: bool | None, note: str) -> None:
        self.append({"step": step, "ok": ok, "note": note})


def opted_into_bootc(paths: Paths, args: Any) -> bool:
    if getattr(args, "apply_bootc", False):
        return True
    return read_conf(paths).get("apply_bootc") == "1"


def join_mesh(manifest: dict, portal: str, deps: Deps, dry: bool) -> list:
    out = []
    mesh = manifest["mesh"]
    node = manifest["node_id"]
    mesh_bin = deps.env.get("AWNIX_ENROLL_MESH_BIN", "/usr/libexec/awnix/awnix-mesh")
    if dry:
        out.append(("mesh join", None, f"dry-run: would join namespace {mesh.get('namespace', '')} as {node}"))
    else:
        rc, text = deps.run([mesh_bin, "join", "-", "--portal", manifest.get("portal_url") or portal,
                             "--node-name", node, "--role", "worker"], input_text=mesh["enroll_token"] + "\n")
        text = text.replace(mesh["enroll_token"], "***")
        if rc == 0:
            out.append(("mesh join", True, f"joined {mesh.get('namespace', '')} as {node}"))
        elif rc == 2:
            out.append(("mesh join", None, "network is down; awnix-mesh recorded the join and will finish it"))
        else:
            out.append(("mesh join", False, f"awnix-mesh exit {rc}: {text.strip()[-160:]}"))
    hs = mesh.get("headscale")
    if isinstance(hs, dict) and hs.get("auth_key") and hs.get("login_server"):
        ts = deps.which("tailscale")
        if dry or not ts:
            out.append(("headscale", None, "dry-run" if dry else "tailscale is not installed on this image"))
        else:
            keyfile = f"{deps.env.get('AWNIX_RUN_DIR', '/run/awnix')}/hs-authkey"
            try:
                write_atomic(keyfile, hs["auth_key"] + "\n", 0o600)
                rc, text = deps.run([ts, "up", f"--login-server={hs['login_server']}",
                                     f"--auth-key=file:{keyfile}", f"--hostname={node}", "--accept-dns=false"])
            finally:
                with contextlib.suppress(OSError):
                    Path(keyfile).write_bytes(b"\0" * 64)
                    os.unlink(keyfile)
            out.append(("headscale", rc == 0, "joined" if rc == 0 else f"tailscale exit {rc}: {text.strip()[-120:]}"))
    return out


def write_lane(paths: Paths, tier: dict, source: str) -> str:
    text = (
        "# Managed by awnix-enroll. Re-run `sudo awnix enroll` to re-pick from this box's hardware;\n"
        "# a workspace can pin another lane in its desired state, never a heavier one than fits.\n"
        f"DEFAULT_LANE={tier['lane']}\n"
        f"AWZEAL_MODEL_TIER={tier['id']}\n"
        f"AWZEAL_MODEL_CATALOGUE_ID={tier['model']}\n"
        f"AWZEAL_LANE_SOURCE={source}\n"
    )
    write_atomic(paths.lane_env, text, 0o644)
    return text


def bootc_stage_argv(bootc: str, image: str) -> list:
    """Explicit non-rebooting `bootc switch` argv (`--apply=false`)."""
    argv = [bootc, "switch", "--apply=false", image]
    assert_stage_only_bootc_argv(argv)
    return argv


def assert_stage_only_bootc_argv(argv: list) -> None:
    """Hard guard: Day-2 OS staging must NEVER pass `--apply` or `--soft-reboot`."""
    for tok in argv:
        if tok in ("--apply", "--apply=true", "--apply=1") or tok.startswith("--soft-reboot"):
            raise Refused(f"refusing reboot-triggering bootc flag {tok!r}; OS switches are stage-only", EXIT_FAIL)


def stage_bootc(image: str, deps: Deps, dry: bool) -> tuple:
    """Stage (never apply, never reboot) a bootc switch.  Idempotent: a box already on or
    staged to the image does nothing.

    Passes `--apply=false` explicitly so a wrapper or future bootc release whose `--apply`
    defaults on can never surprise-reboot an active desktop session; if a clap-v4 `bootc`
    binary treats `--apply` as a 0-arg flag (`unexpected value 'false' for '--apply'`), falls
    back to `[bootc, 'switch', '--quiet', image]` under the same `assert_stage_only_bootc_argv`
    guard.
    """
    if not deps.which("bootc") and not deps.env.get("AWNIX_ENROLL_BOOTC"):
        return None, "bootc is not installed on this box"
    bootc = deps.env.get("AWNIX_ENROLL_BOOTC", "bootc")
    rc, text = deps.run([bootc, "status", "--json"], timeout=60)
    if rc == 0:
        with contextlib.suppress(ValueError):
            st = json.loads(text).get("status", {})
            for slot in ("staged", "booted"):
                ref = (((st.get(slot) or {}).get("image") or {}).get("image") or {}).get("image")
                if ref == image:
                    return True, f"already {slot} on {image}"
    argv = bootc_stage_argv(bootc, image)
    if dry:
        return None, f"dry-run: would `bootc switch --apply=false {image}` (staged; a reboot applies it)"
    rc, text = deps.run(argv, timeout=1800)
    if rc != 0 and "unexpected value 'false' for '--apply'" in (text or ""):
        fallback = [bootc, "switch", "--quiet", image]
        assert_stage_only_bootc_argv(fallback)
        rc, text = deps.run(fallback, timeout=1800)
    if rc == 0:
        return True, f"staged {image}; it takes effect at the next reboot (greenboot rolls back a bad one)"
    return False, f"bootc switch exit {rc}: {text.strip()[-160:]}"


def enable_lan_beacon(tenant: str, deps: Deps, dry: bool) -> tuple:
    """Best-effort non-fatal `adk awconnect beacon enable --tenant <tenant>` hook.

    Always returns `ok=True` or `ok=None` (never `False`), so an absent `adk` binary or an
    inactive `avahi-daemon` logs a warning and NEVER fails enrollment.
    """
    if dry:
        return None, f"dry-run: would run `adk awconnect beacon enable --tenant {tenant}`"
    adk_bin = deps.env.get("AWNIX_ENROLL_ADK_BIN") or deps.which("adk")
    if not adk_bin:
        return None, "warning: adk is not installed; skipping _aither._tcp LAN beacon"
    try:
        rc, text = deps.run([adk_bin, "awconnect", "beacon", "enable", "--tenant", tenant], timeout=15)
    except Exception as exc:  # noqa: BLE001 -- beacon is strictly best-effort
        return None, f"warning: adk awconnect beacon enable failed ({exc}); enrollment succeeded"
    if rc == 0:
        return True, f"enabled _aither._tcp LAN beacon for {tenant}"
    detail = (text or "").strip()[-120:] or "non-zero exit"
    return None, f"warning: adk awconnect beacon enable exited {rc} ({detail}); enrollment succeeded"


def apply_enrollment(paths: Paths, deps: Deps, args: Any, manifest: dict, portal: str, dry: bool) -> Steps:
    steps = Steps()
    tenant = manifest["tenant_id"]
    brand = manifest.get("brand") if isinstance(manifest.get("brand"), dict) else {}
    tiers = manifest.get("model_tiers")
    hw = probe_hardware(deps.env, deps.run)
    tier = select_tier(hw["vram_gb"], hw["ram_gb"], tiers)
    advised = (manifest.get("lane") or {}).get("selected")
    note = f"{tier['label'] if 'label' in tier else tier['id']} from {hw['vram_gb']:g} GB VRAM / {hw['ram_gb']:g} GiB RAM"
    if advised and advised != tier["lane"]:
        note += f" (server advised {advised}; this box's own probe wins)"
    steps.add("lane", None if dry else True, ("dry-run: " if dry else "") + f"DEFAULT_LANE={tier['lane']} <- {note}")
    steps.add("workspace", None if dry else True,
              f"{tenant} ({brand.get('company_name') or brand.get('app_name') or 'unbranded'})")

    steps_mesh = join_mesh(manifest, portal, deps, dry)
    for s in steps_mesh:
        steps.add(*s)

    ds = manifest.get("desired_state")
    clean: dict = {}
    if ds is not None:
        clean, errs = validate_desired_state(ds, tiers)
        if errs:
            steps.add("desired state", False, "refused: " + "; ".join(errs[:3]))
            clean = {}
    bootc_note = None
    if clean.get("bootc"):
        want = clean["bootc"]
        if want["apply"] and opted_into_bootc(paths, args):
            ok, msg = stage_bootc(want["image"], deps, dry)
            steps.add("bootc", ok, msg)
        else:
            why = "workspace has not asked to apply it" if not want["apply"] else \
                "this box has not opted in (--apply-bootc or apply_bootc=1 in enroll.conf)"
            bootc_note = f"pending {want['image']}: {why}"
            steps.add("bootc", None, bootc_note)

    if dry:
        steps.add("beacon", *enable_lan_beacon(tenant, deps, True))
        return steps

    write_lane(paths, tier, "hardware")
    write_atomic(paths.brand, json.dumps({"tenant_id": tenant, "app_name": brand.get("app_name", ""),
                                          "company_name": brand.get("company_name", ""),
                                          "domain": brand.get("domain", "")}, indent=2) + "\n", 0o644)
    interval = int(clean.get("interval_min", 30)) if clean else 30
    write_atomic(paths.reconcile, json.dumps({
        "schema": SCHEMA, "portal_url": portal, "interval_min": interval,
        "desired_state_path": manifest.get("desired_state_path", "/v1/device-enroll/desired-state"),
        "bootc_pending": bootc_note,
    }, indent=2) + "\n", 0o644)
    # The workspace marker is written before the non-fatal beacon hook so a missing adk/avahi
    # never causes enrollment to re-run, while any fatal earlier crash leaves it absent.
    write_atomic(paths.workspace, json.dumps({
        "schema": SCHEMA, "enrolled_at": now_iso(), "tenant_id": tenant, "node_id": manifest["node_id"],
        "user_id": manifest.get("user_id", ""), "portal_url": portal, "brand": brand,
        "entitlements": manifest.get("entitlements", {}), "namespace": manifest["mesh"].get("namespace", ""),
        "model_tiers": tiers if tier_table_ok(tiers) else [LAST_RESORT_TIER],
        "lane": {"selected": tier["lane"], "tier": tier["id"], "hardware": hw},
        "manifest_digest": manifest.get("digest", ""),
        "manifest_key_id": manifest.get("manifest_key_id", ""),
    }, indent=2) + "\n", 0o644)
    if clean.get("revision"):
        write_atomic(paths.applied, json.dumps({"revision": clean["revision"], "at": now_iso(),
                                                "result": "enrolled-with-manifest"}) + "\n", 0o600)
    steps.add("beacon", *enable_lan_beacon(tenant, deps, False))
    return steps


# ── run ─────────────────────────────────────────────────────────────────────────────────
def report(deps: Deps, steps: list, as_json: bool, header: dict) -> None:
    if as_json:
        deps.say(json.dumps({**header, "steps": list(steps)}, indent=2))
        return
    for s in steps:
        mark = {True: "ok ", False: "ERR", None: "-- "}[s["ok"]]
        deps.say(f"  [{mark}] {s['step']:<14} {s['note']}")


def airgapped(paths: Paths) -> bool:
    """True on an image built with the airgap profile: no enrollment, ever (it would put a
    sign-in and a mesh keepalive on a box whose point is that nothing leaves it)."""
    try:
        return Path(paths.profile).read_text(encoding="utf-8").strip() == "airgap"
    except OSError:
        return False


def auto_opt_out(paths: Paths) -> bool:
    return read_conf(paths).get("auto") == "0"


def cmd_run(args: Any, deps: Deps) -> int:
    paths = Paths(getattr(args, "root", ""))
    dry = bool(getattr(args, "dry_run", False))
    if airgapped(paths):
        if getattr(args, "auto", False):
            return EXIT_OK
        raise Refused("refused under the air-gap profile: enrollment needs the public control plane")
    if getattr(args, "auto", False) and auto_opt_out(paths):
        return EXIT_OK  # `auto=0` in /etc/awnix/enroll.conf: the admin chose to enroll by hand
    portal = portal_url(args, deps)
    # A dry run changes nothing on the box, so it never starts a sign-in (which stores a token).
    allow_login = not getattr(args, "no_login", False) and not dry
    manifest = fetch_manifest(paths, deps, portal, allow_login=allow_login)
    steps = apply_enrollment(paths, deps, args, manifest, portal, dry)
    report(deps, steps, bool(getattr(args, "json", False)),
           {"tenant_id": manifest["tenant_id"], "node_id": manifest["node_id"], "dry_run": dry})
    return EXIT_FAIL if any(s["ok"] is False for s in steps) else EXIT_OK


# ── day 2 ───────────────────────────────────────────────────────────────────────────────
def awsettings_run(deps: Deps, user: str | None, argv: list) -> tuple:
    """awsettings is per-user: run it as the admin account, not root."""
    if not deps.which("awsettings") and not deps.env.get("AWNIX_ENROLL_AWSETTINGS"):
        return 127, "awsettings is not installed"
    tool = deps.env.get("AWNIX_ENROLL_AWSETTINGS", "awsettings")
    cmd = [tool, "--quiet"] + argv
    if user and os.geteuid() == 0 and not deps.env.get("AWNIX_ENROLL_AWSETTINGS"):
        cmd = ["runuser", "-u", user, "--"] + cmd
    return deps.run(cmd, timeout=60)


def admin_user(deps: Deps) -> str | None:
    try:
        from awnix_setup import core

        return core.detect_admin()
    except Exception:  # noqa: BLE001
        return None


def healthcheck(health: dict, deps: Deps) -> tuple:
    """(ok, why).  Only two fixed probes exist: `awnix doctor` (a failed PLANE fails it; could-
    not-judge does not) and a loopback GET.  A workspace cannot name another command."""
    if health.get("doctor"):
        rc, _ = deps.run([deps.env.get("AWNIX_ENROLL_AWNIX", "/usr/bin/awnix"), "doctor", "--json"],
                         timeout=health.get("timeout_s", 20) + 40)
        if rc == 1:
            return False, "awnix doctor reports a failed plane"
    url = health.get("url")
    if url:
        try:
            status, _ = deps.http("GET", url, None, "", health.get("timeout_s", 20))
        except (OSError, urllib.error.URLError) as exc:
            return False, f"{url} unreachable ({exc})"
        if status != 200:
            return False, f"{url} answered HTTP {status}"
    return True, "healthy"


def cmd_reconcile(args: Any, deps: Deps) -> int:
    paths = Paths(getattr(args, "root", ""))
    dry = bool(getattr(args, "dry_run", False))
    quiet = bool(getattr(args, "quiet", False))
    say = (lambda m="": None) if quiet else deps.say
    if airgapped(paths):
        return EXIT_OK
    ws = read_json(paths.workspace)
    if not ws:
        if read_token(paths):  # linked at setup but never enrolled (offline then): finish it now
            args.no_login = True
            return cmd_run(args, deps)
        say("not enrolled and not signed in: nothing to reconcile")
        return EXIT_OK
    token = read_token(paths)
    if not token:
        say("no link token; sign in with `sudo awnix enroll` to resume Day-2 reconciliation")
        return EXIT_PENDING
    try:
        _resolve_pubkey_policy(paths, deps)
    except Refused as exc:
        say(str(exc))
        return EXIT_FAIL
    portal = portal_url(args, deps)
    try:
        status, doc = deps.http("GET", f"{portal}{read_json(paths.reconcile).get('desired_state_path', '/v1/device-enroll/desired-state')}",
                                None, token)
    except (OSError, urllib.error.URLError) as exc:
        say(f"offline ({exc}); local state kept")
        return EXIT_PENDING
    if status in (401, 403):
        say("the control plane refused the link token; local state kept (sign in again to resume)")
        return EXIT_PENDING
    if status != 200 or not isinstance(doc, dict):
        say(f"control plane answered HTTP {status}; local state kept")
        return EXIT_PENDING
    try:
        verify_document_authenticity(doc, paths=paths, deps=deps, label="desired state")
    except Refused as exc:
        say(f"{exc}; applying nothing")
        return EXIT_FAIL
    if doc.get("tenant_id") != ws.get("tenant_id"):
        say("desired state failed its integrity/tenant check; applying nothing")
        return EXIT_FAIL
    ds = doc.get("desired_state")
    if ds is None:
        say("workspace has no desired state")
        return EXIT_OK
    tiers = ws.get("model_tiers")
    clean, errs = validate_desired_state(ds, tiers)
    if errs:
        say("desired state refused: " + "; ".join(errs[:3]))
        record_applied(paths, ds.get("revision") if isinstance(ds, dict) else "", "refused", errs)
        return EXIT_FAIL
    applied = read_json(paths.applied)
    if applied.get("revision") == clean["revision"] and applied.get("result") in ("ok", "enrolled-with-manifest"):
        say(f"up to date at revision {clean['revision']}")
        return EXIT_OK

    steps = Steps()
    hw = probe_hardware(deps.env, deps.run)
    local = select_tier(hw["vram_gb"], hw["ram_gb"], tiers)
    snapshot: dict = {"lane_env": None, "awsettings": {}}
    with contextlib.suppress(OSError):
        snapshot["lane_env"] = Path(paths.lane_env).read_text(encoding="utf-8")
    user = admin_user(deps)

    changed = False
    if "lane" in clean:
        want = next((t for t in (tiers or []) if clean["lane"] in (t["id"], t["lane"])), None)
        order = [t["id"] for t in (tiers or [])]
        if want is None:
            steps.add("lane", False, "unknown lane")
        elif order.index(want["id"]) < order.index(local["id"]):
            steps.add("lane", False, f"refused: {want['lane']} needs more than this box has "
                                     f"(hardware fits {local['lane']})")
        else:
            steps.add("lane", None if dry else True, ("dry-run: " if dry else "") + f"DEFAULT_LANE={want['lane']}")
            if not dry:
                write_lane(paths, want, f"workspace:{clean['revision']}")
                changed = True
    for key, val in sorted((clean.get("awsettings") or {}).items()):
        dom, _, path = key.partition(".")
        if dry:
            steps.add(f"awsettings {key}", None, "dry-run")
            continue
        rc, prev = awsettings_run(deps, user, ["--domain", dom, "get", path])
        snapshot["awsettings"][key] = prev.strip() if rc == 0 and prev.strip() else "null"
        rc, text = awsettings_run(deps, user, ["--domain", dom, "set", path, json.dumps(val)])
        steps.add(f"awsettings {key}", rc == 0, "set" if rc == 0 else f"exit {rc}: {text.strip()[-100:]}")
        changed = changed or rc == 0

    ok = not any(s["ok"] is False for s in steps)
    if ok and not dry and clean.get("healthcheck") and changed:
        ok, why = healthcheck(clean["healthcheck"], deps)
        steps.add("healthcheck", ok, why)
    if not ok and not dry:
        rolled = rollback(paths, deps, user, snapshot)
        steps.add("rollback", True, rolled)
        record_applied(paths, clean["revision"], "rolled-back", [s["note"] for s in steps if s["ok"] is False])
        if not quiet:
            report(deps, steps, bool(getattr(args, "json", False)), {"revision": clean["revision"]})
        return EXIT_FAIL

    if clean.get("bootc") and clean["bootc"]["apply"]:
        if opted_into_bootc(paths, args):
            b_ok, msg = stage_bootc(clean["bootc"]["image"], deps, dry)
            steps.add("bootc", b_ok, msg)
            ok = ok and b_ok is not False
        else:
            steps.add("bootc", None, "pending: this box has not opted in (--apply-bootc or apply_bootc=1)")
    if not dry:
        record_applied(paths, clean["revision"], "ok" if ok else "partial", [])
    if not quiet:
        report(deps, steps, bool(getattr(args, "json", False)), {"revision": clean["revision"], "dry_run": dry})
    return EXIT_OK if ok else EXIT_FAIL


def rollback(paths: Paths, deps: Deps, user: str | None, snapshot: dict) -> str:
    parts = []
    if snapshot.get("lane_env") is not None:
        write_atomic(paths.lane_env, snapshot["lane_env"], 0o644)
        parts.append("lane restored")
    for key, prev in sorted(snapshot.get("awsettings", {}).items()):
        dom, _, path = key.partition(".")
        awsettings_run(deps, user, ["--domain", dom, "set", path, prev])
    if snapshot.get("awsettings"):
        parts.append(f"{len(snapshot['awsettings'])} awsettings key(s) restored")
    return ", ".join(parts) or "nothing had changed"


def record_applied(paths: Paths, revision: str, result: str, notes: list) -> None:
    with contextlib.suppress(OSError):
        write_atomic(paths.applied, json.dumps({"revision": revision, "at": now_iso(), "result": result,
                                                "notes": [str(n)[:160] for n in notes]}) + "\n", 0o600)


# ── status ──────────────────────────────────────────────────────────────────────────────
def cmd_status(args: Any, deps: Deps) -> int:
    paths = Paths(getattr(args, "root", ""))
    ws = read_json(paths.workspace)
    st = {"enrolled": bool(ws), "signed_in": bool(read_token(paths)),
          "tenant_id": ws.get("tenant_id", ""), "node_id": ws.get("node_id", ""),
          "brand": (ws.get("brand") or {}).get("company_name", ""),
          "lane": (ws.get("lane") or {}).get("selected", ""),
          "default_lane_env": parse_env_text(Path(paths.lane_env).read_text(encoding="utf-8")).get("DEFAULT_LANE", "")
          if Path(paths.lane_env).exists() else "",
          "applied": read_json(paths.applied)}
    if getattr(args, "json", False):
        deps.say(json.dumps(st, indent=2))
    else:
        deps.say(("enrolled in " + st["tenant_id"]) if st["enrolled"] else "not enrolled")
        for k in ("node_id", "brand", "lane"):
            if st[k]:
                deps.say(f"  {k:<8} {st[k]}")
        if st["applied"]:
            deps.say(f"  applied  revision {st['applied'].get('revision', '?')} ({st['applied'].get('result', '?')})")
    return EXIT_OK if st["enrolled"] else EXIT_PENDING


# ── self-test ───────────────────────────────────────────────────────────────────────────
# Pre-signed throwaway Ed25519 test vector (private half discarded at generation time).
_SELFTEST_PUB_HEX = "fc40073e5d51d7e0e551257957cab240098c4502f2fbd9a590b9d3c0b64279b2"
_SELFTEST_KEY_ID = "ed25519-2fa722e349a7"
_SELFTEST_SIG = "oOVUsi0nCMUnxRC9LvgCx5DFhh44SHUO12LMaTtjWVlUPwkOM0fa0g4rRmt0AC3ewBlzv2g-kWmir-4HAStlAg"


def self_test() -> int:
    ok = True

    def check(label: str, cond: bool) -> None:
        nonlocal ok
        print(f"  {'PASS' if cond else 'FAIL'}  {label}")
        ok = ok and cond

    tiers = [
        {"id": "256e", "lane": "aitherzeal-35b-v2-256e", "model": "aitherzeal-35b-v2", "min_vram_gb": 24, "min_ram_gb": 24},
        {"id": "128e", "lane": "aitherzeal-35b-v2-128e", "model": "aitherzeal-35b-v2-128e", "min_vram_gb": 8, "min_ram_gb": 24},
        dict(LAST_RESORT_TIER),
    ]
    check("RTX 5090 (32 GB / 64 GiB) -> 256E", select_tier(31.8, 64, tiers)["id"] == "256e")
    check("RTX 5070 laptop (12 GB / 30 GiB) -> 128E", select_tier(12, 30, tiers)["id"] == "128e")
    check("8 GB card reporting 7.96 GiB stays 128E", select_tier(7.96, 30, tiers)["id"] == "128e")
    check("no GPU (Zenbook, 30 GiB) -> 4B", select_tier(0, 30, tiers)["id"] == "4b")
    check("5090 with 16 GiB RAM -> 4B", select_tier(32, 16, tiers)["id"] == "4b")
    check("a broken tier table -> smallest model", select_tier(32, 64, [{"id": "x"}])["id"] == "4b")
    check("nvidia-smi MiB -> GiB", parse_nvidia_smi("NVIDIA GeForce RTX 5090, 32607\n")[0] > 31)
    check("GB10 unified memory sized by RAM", parse_nvidia_smi("NVIDIA GB10, [N/A]\n", 121.7)[0] == 121.7)
    m = {"schema": 1, "tenant_id": "tnt_selftest"}
    m["digest"] = canonical_digest(m)
    check("digest round-trips and detects tampering",
          m["digest"] == canonical_digest(m) and canonical_digest({**m, "tenant_id": "tnt_other"}) != m["digest"])
    signed = {**m, "manifest_key_id": _SELFTEST_KEY_ID, "manifest_signature": _SELFTEST_SIG}
    check("Ed25519 signature verifies against public key",
          verify_manifest_signature(signed, _SELFTEST_PUB_HEX, expected_key_id=_SELFTEST_KEY_ID))
    forged = {**signed, "tenant_id": "tnt_forged"}
    forged["digest"] = canonical_digest(forged)
    check("Ed25519 rejects forged tenant even when digest is recomputed",
          not verify_manifest_signature(forged, _SELFTEST_PUB_HEX))
    check("bootc stage argv enforces --apply=false",
          bootc_stage_argv("bootc", "ghcr.io/aitherium/awnix:1") == ["bootc", "switch", "--apply=false", "ghcr.io/aitherium/awnix:1"])
    try:
        assert_stage_only_bootc_argv(["bootc", "switch", "--apply", "ghcr.io/aitherium/awnix:1"])
        rejected_apply = False
    except Refused:
        rejected_apply = True
    check("reboot-triggering --apply is refused", rejected_apply)
    _, e = validate_desired_state({"revision": "r1", "run": "rm -rf /"}, tiers)
    check("an unknown key (a command) is refused", any("unknown key" in x for x in e))
    _, e = validate_desired_state({"revision": "r1", "bootc": {"image": "evil.example/x:1", "apply": True}}, tiers)
    check("a non-vendor bootc image is refused", bool(e))
    _, e = validate_desired_state(
        {"revision": "r1", "awsettings": {"world_model.wm_pretool_mode": "warn"}}, tiers
    )
    check("non-secret world_model awsettings domain is accepted", not e)
    _, e = validate_desired_state({"revision": "r1", "awsettings": {"claude.api_key": "x"}}, tiers)
    check("credential-adjacent claude awsettings domain stays refused", bool(e))
    print("SELF-TEST: OK" if ok else "SELF-TEST: FAILED")
    return EXIT_OK if ok else EXIT_FAIL


# ── cli ─────────────────────────────────────────────────────────────────────────────────
VERBS = ["run", "reconcile", "status"]


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="awnix enroll", description=__doc__.splitlines()[0])
    ap.add_argument("--self-test", action="store_true")
    ap.add_argument("--list-verbs", action="store_true")
    ap.add_argument("--root", default="", help=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="verb")
    for name in VERBS:
        p = sub.add_parser(name)
        p.add_argument("--root", default="", help=argparse.SUPPRESS)
        p.add_argument("--portal")
        p.add_argument("--json", action="store_true")
        p.add_argument("--dry-run", action="store_true")
        p.add_argument("--apply-bootc", action="store_true")
        p.add_argument("--no-login", action="store_true")
        p.add_argument("--quiet", action="store_true")
        p.add_argument("--auto", action="store_true", help="boot-time invocation: honours auto=0 and the air gap")
    return ap


def main(argv: list | None = None, deps: Deps | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # Bare `awnix enroll [--portal URL ...]` means `run`: the verb is optional.
    if not any(a in VERBS or a in ("--self-test", "--list-verbs", "-h", "--help") for a in argv[:1]):
        argv = ["run"] + argv
    args = build_parser().parse_args(argv)
    if args.self_test:
        return self_test()
    if args.list_verbs:
        print("\n".join(VERBS))
        return EXIT_OK
    deps = deps or Deps()
    try:
        if args.verb == "reconcile":
            return cmd_reconcile(args, deps)
        if args.verb == "status":
            return cmd_status(args, deps)
        return cmd_run(args, deps)
    except Refused as exc:
        print(f"awnix-enroll: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    sys.exit(main())
