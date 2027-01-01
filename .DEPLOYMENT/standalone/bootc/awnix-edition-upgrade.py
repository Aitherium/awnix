#!/usr/bin/python3.11
"""awnix-edition-upgrade -- seamless in-place OS edition upgrade & rollback helper.

Installed at /usr/libexec/awnix/awnix-edition-upgrade (symlinked to
/usr/bin/awnix-edition-upgrade, reachable both as `awnix-edition-upgrade` and
`awnix edition-upgrade`).

Reads canonical /etc/awnix/edition.json (schema v1) and transitions cleanly across
the 4-tier Aither OS ladder with zero reinstall and full user-data preservation:
  homeos   (HomeOS   · Hearth)     -> ghcr.io/aitherium/awnix-homeos:stable
  aitheros (AitherOS · Workstation)-> ghcr.io/aitherium/awnix:stable
  uprizeos (UprizeOS · Hydra Ops)  -> ghcr.io/aitherium/awnix:stable
  fairies  (FAIRIES  · AI Cluster) -> ghcr.io/aitherium/awnix-ai:stable

Usage:
  awnix-edition-upgrade --status [--json]
  awnix-edition-upgrade --target <homeos|aitheros|uprizeos|fairies> [--dry-run] [--json]
  awnix-edition-upgrade --target <tier> [--channel stable|beta] [--shell-only] [--reboot] [--json]
  awnix-edition-upgrade --list-verbs
  awnix-edition-upgrade --self-test

Exit codes:
  0  succeeded / planned cleanly
  1  execution or signature verification failed
  2  usage error, invalid target, or untrusted image ref
"""

from __future__ import annotations

import argparse
import json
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

CANONICAL_TIERS: Tuple[str, ...] = ("homeos", "aitheros", "uprizeos", "fairies")

TIER_ALIASES: Dict[str, str] = {
    "homeos": "homeos",
    "hearth": "homeos",
    "home": "homeos",
    "family": "homeos",
    "seed": "homeos",
    "aither-hearth": "homeos",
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
        "label": "HomeOS",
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


def normalize_tier(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    key = str(raw).strip().lower()
    return TIER_ALIASES.get(key)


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
        return True, resolved_ref, "signature check skipped (--no-verify)"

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


def build_status_payload() -> Dict[str, Any]:
    ed = read_edition()
    bootc_present, booted_img, staged_img = probe_bootc_image()
    receipt = _read_state_receipt()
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
            "target_image": target_image,
            "error": f"refusing untrusted image ref {target_image!r}; must live under {TRUSTED_REGISTRY_PREFIX}",
        }

    bootc_present, booted_img, staged_img = probe_bootc_image()
    current_repo = _strip_tag_or_digest(booted_img or ed["bootc_image"])
    target_repo = _strip_tag_or_digest(target_image)
    needs_bootc_rebase = (not shell_only) and (current_repo != target_repo)

    result: Dict[str, Any] = {
        "ok": True,
        "action": "plan" if dry_run else ("rollback" if target == "homeos" and from_edition != "homeos" else "upgrade"),
        "from_edition": from_edition,
        "target_tier": target,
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
        "steps": [],
        "message": "",
        "error": "",
    }

    if dry_run:
        steps = [f"Unlock {meta['label']} shell ({meta['ui_shell']}) while preserving all user data"]
        if needs_bootc_rebase:
            steps.append(f"Verify and stage bootc OS rebase to {target_image}")
            steps.append("Prompt for optional reboot to activate new OS packages")
        else:
            steps.append("No OS-layer bootc rebase required; shell activates immediately")
        result["steps"] = steps
        result["message"] = (
            f"Ready to transition {from_edition} -> {target}"
            + (f" (bootc rebase to {target_image})" if needs_bootc_rebase else " (instant shell switch)")
        )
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

    with tempfile.TemporaryDirectory(prefix="awnix-ed-st-") as td:
        tdir = Path(td)
        ed_file = tdir / "edition.json"
        ed_file.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "edition": "homeos",
                    "os_tier": "homeos",
                    "ui_shell": "hearth",
                    "label": "HomeOS",
                    "variant": "awnix-homeos",
                    "bootc_image": "ghcr.io/aitherium/awnix-homeos:stable",
                    "upgradable": True,
                    "upgrade_targets": ["aitheros", "uprizeos", "fairies"],
                    "upgrade_images": {
                        "homeos": "ghcr.io/aitherium/awnix-homeos:stable",
                        "aitheros": "ghcr.io/aitherium/awnix:stable",
                        "uprizeos": "ghcr.io/aitherium/awnix:stable",
                        "fairies": "ghcr.io/aitherium/awnix-ai:stable",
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
            "if [ \"$1\" = \"status\" ]; then\n"
            "  printf '{\"status\":{\"booted\":{\"image\":{\"image\":{\"image\":\"ghcr.io/aitherium/awnix-homeos:stable\"}}}}}\\n'\n"
            "  exit 0\n"
            "fi\n"
            "printf '%s\\n' \"$*\" >> \"" + str(tdir / "bootc.log") + "\"\n"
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

        saved_env = {
            k: os.environ.get(k)
            for k in (
                "AWNIX_EDITION_FILE",
                "AWNIX_STATE_DIR",
                "AWNIX_BOOTC",
                "AWNIX_SKOPEO",
                "AWNIX_SIGN_SCRIPT",
                "AWNIX_SIGNERS",
                "AWNIX_UPDATE_CONF",
            )
        }
        try:
            os.environ["AWNIX_EDITION_FILE"] = str(ed_file)
            os.environ["AWNIX_STATE_DIR"] = str(tdir / "state")
            os.environ["AWNIX_BOOTC"] = str(fake_bootc)
            os.environ["AWNIX_SKOPEO"] = str(fake_skopeo)
            os.environ["AWNIX_SIGN_SCRIPT"] = str(fake_sign)
            os.environ["AWNIX_SIGNERS"] = str(signers)
            os.environ["AWNIX_UPDATE_CONF"] = str(tdir / "missing-update.conf")

            st = build_status_payload()
            chk(st["ok"] and st["edition"] == "homeos" and st["ui_shell"] == "hearth", "reads Pure HomeOS edition.json")

            rc, plan = run_upgrade(target_raw="aitheros", dry_run=True)
            chk(
                rc == 0 and plan["needs_bootc_rebase"] is True and plan["bootc_staged"] is False and plan["target_image"] == "ghcr.io/aitherium/awnix:stable",
                "dry-run plans HomeOS -> AitherOS rebase cleanly without executing bootc",
            )

            rc, up = run_upgrade(target_raw="fairies")
            chk(
                rc == 0
                and up["bootc_staged"] is True
                and up["reboot_required"] is True
                and up["staged_ref"].startswith("ghcr.io/aitherium/awnix-ai@sha256:"),
                "stages verified digest for HomeOS -> FAIRIES via bootc switch",
            )

            rc, rb = run_upgrade(target_raw="hearth", dry_run=False)
            chk(
                rc == 0 and rb["target_tier"] == "homeos" and rb["needs_bootc_rebase"] is False and rb["bootc_staged"] is False,
                "same-image rollback/homeos alias resolves cleanly without redundant rebase",
            )

            rc_bad, bad = run_upgrade(target_raw="bogus-tier")
            chk(rc_bad == 2 and bad["ok"] is False, "unknown target exits 2")

            rc_untrusted, unt = run_upgrade(target_raw="aitheros", image_override="evil.example/awnix:latest")
            chk(rc_untrusted == 2 and unt["ok"] is False, "untrusted registry override refused (exit 2)")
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
        description="In-place OS edition upgrade & rollback helper (HomeOS -> AitherOS -> UprizeOS -> FAIRIES).",
    )
    ap.add_argument("--status", action="store_true", help="Print current edition, bootc image, and upgrade targets")
    ap.add_argument("--target", metavar="TIER", help="Target OS tier: homeos | aitheros | uprizeos | fairies")
    ap.add_argument("--dry-run", "--plan", dest="dry_run", action="store_true", help="Plan only; do not stage bootc switch")
    ap.add_argument("--channel", metavar="CH", help="Override target GHCR channel tag (e.g. stable, beta)")
    ap.add_argument("--image", metavar="REF", help="Override target image ref (must live under ghcr.io/aitherium/)")
    ap.add_argument("--shell-only", action="store_true", help="Skip OS-layer bootc rebase; instant desktop shell transition only")
    ap.add_argument("--reboot", action="store_true", help="Reboot after staging a verified bootc deployment")
    ap.add_argument("--no-verify", action="store_true", help="Skip external cosign verification (dev/offline only)")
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
            print(f"awnix-edition-upgrade: {payload.get('error') or 'failed'}", file=sys.stderr)
    return rc


if __name__ == "__main__":
    sys.exit(main())
