#!/usr/bin/python3.11
"""awnix wayland -- Switch between headless awnix and the Hyprland Wayland desktop.

Installed at /usr/libexec/awnix/awnix-wayland, so it runs as `awnix wayland ...`
through the dispatcher.

Verbs
  status [--json]                         report current variant, kernel, Wayland/greetd
                                          state, and recommended desktop target image
  enable [--tenant <slug>]                switch atomically via `bootc switch` to the
         [--channel beta|stable]          Fedora 42 Hyprland/Wayland + GPU image
         [--image <ref>] [--reboot]       (preserving /etc and /var with greenboot rollback)
         [--dry-run] [--json]
  disable [--tenant <slug>]               switch atomically via `bootc switch` back to the
          [--channel beta|stable]         headless image for this tenant
          [--image <ref>] [--reboot]
          [--dry-run] [--json]
  --self-test                             offline hermetic tests, no network or bootc calls
  --list-verbs                            one verb per line

Exit: 0 ok, 1 refused or command failed, 2 usage/argument error or not root.

Test seams
  AWNIX_WAYLAND_SYSROOT   path prefix for /usr, /etc and /var reads
  AWNIX_WAYLAND_FAKE      JSON file {"<argv prefix>": {"rc":0,"stdout":"","stderr":""}}
  AWNIX_WAYLAND_FAKE_LOG  JSONL file recording every faked command invocation
Python 3.10 compatible, stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCHEMA = 1
VERBS = ("status", "enable", "disable")
DEFAULT_REGISTRY = "ghcr.io/aitherium"
DEFAULT_CHANNEL = "beta"
RELEASE_ENV_PATH = "/usr/lib/awnix/release.env"
ENDPOINTS_VENDOR_PATH = "/usr/lib/awnix/endpoints.env"
ENDPOINTS_ADMIN_PATH = "/etc/awnix/endpoints.env"
TENANT_CONF_PATH = "/etc/awnix/tenant.conf"

# Strict OCI image reference guard: host/path[:tag|@sha256:...] with no whitespace or traversal.
IMAGE_REF_RE = re.compile(
    r"^[a-z0-9][a-z0-9._-]*(?:/[a-z0-9][a-z0-9._-]*)+(?::[A-Za-z0-9._-]+|@sha256:[0-9a-f]{64})?$"
)
CHANNEL_RE = re.compile(r"^(beta|stable)$")
TENANT_RE = re.compile(r"^[a-z][a-z0-9-]{0,23}$")
TENANT_VARIANT_RE = re.compile(r"^([a-z][a-z0-9-]{0,23})-(?:appliance|hypr-gpu)$")


def _sysroot() -> Path:
    return Path(os.environ.get("AWNIX_WAYLAND_SYSROOT", "/"))


def _p(abs_path: str) -> Path:
    return _sysroot() / abs_path.lstrip("/")


def _read_kv(path: Path) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not path.is_file():
        return out
    try:
        for raw in path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            k = k.strip()
            v = v.strip().strip('"').strip("'")
            if k:
                out[k] = v
    except OSError:
        return out
    return out


def _registry() -> str:
    env_reg = os.environ.get("AWNIX_REGISTRY", "").strip()
    if env_reg:
        return env_reg.rstrip("/")
    merged: Dict[str, str] = {}
    merged.update(_read_kv(_p(ENDPOINTS_VENDOR_PATH)))
    merged.update(_read_kv(_p(ENDPOINTS_ADMIN_PATH)))
    reg = merged.get("AWNIX_REGISTRY", "").strip()
    return reg.rstrip("/") if reg else DEFAULT_REGISTRY


def _detect_release() -> Dict[str, str]:
    return _read_kv(_p(RELEASE_ENV_PATH))


def _detect_tenant(explicit: Optional[str] = None) -> str:
    if explicit:
        return explicit.strip().lower()
    tenant_kv = _read_kv(_p(TENANT_CONF_PATH))
    t = tenant_kv.get("TENANT", "").strip().lower()
    if t and TENANT_RE.fullmatch(t):
        return t
    rel = _detect_release()
    variant = rel.get("AWNIX_VARIANT", "").strip().lower()
    m = TENANT_VARIANT_RE.fullmatch(variant)
    if m and m.group(1) != "awnix":
        return m.group(1)
    return "default"


def _validate_image(ref: str) -> Tuple[bool, str]:
    if not ref or ".." in ref or "//" in ref:
        return False, "invalid image reference"
    if not IMAGE_REF_RE.fullmatch(ref):
        return False, f"image reference failed validation: {ref!r}"
    return True, ""


def _resolve_target_image(
    mode: str,
    tenant: str,
    channel: str,
    explicit_image: Optional[str],
) -> Tuple[Optional[str], str]:
    if explicit_image:
        ok, err = _validate_image(explicit_image.strip())
        if not ok:
            return None, err
        return explicit_image.strip(), ""
    tenant_kv = _read_kv(_p(TENANT_CONF_PATH))
    reg = _registry()
    if mode == "enable":
        override = tenant_kv.get("WAYLAND_REPO", "").strip()
        repo = override if override else (f"{tenant}-hypr-gpu" if tenant != "default" else "awnix-hypr-gpu")
    else:
        override = tenant_kv.get("HEADLESS_REPO", "").strip()
        repo = override if override else (f"{tenant}-appliance" if tenant != "default" else "awnix")
    ref = f"{reg}/{repo}:{channel}"
    ok, err = _validate_image(ref)
    if not ok:
        return None, err
    return ref, ""


def _run_cmd(argv: List[str]) -> Tuple[int, str, str]:
    fake_path = os.environ.get("AWNIX_WAYLAND_FAKE", "").strip()
    if fake_path:
        data = json.loads(Path(fake_path).read_text(encoding="utf-8"))
        log_path = os.environ.get("AWNIX_WAYLAND_FAKE_LOG", "").strip()
        if log_path:
            with open(log_path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps({"argv": argv}) + "\n")
        cmd_str = " ".join(argv)
        for prefix, resp in data.items():
            if cmd_str == prefix or cmd_str.startswith(prefix + " "):
                return (
                    int(resp.get("rc", 0)),
                    str(resp.get("stdout", "")),
                    str(resp.get("stderr", "")),
                )
        return 127, "", f"fake command not found: {cmd_str}"
    exe = shutil.which(argv[0])
    if not exe:
        return 127, "", f"{argv[0]}: command not found"
    proc = subprocess.run(argv, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


def _booted_image() -> str:
    rc, out, _ = _run_cmd(["bootc", "status", "--json"])
    if rc == 0 and out.strip():
        try:
            doc = json.loads(out)
            booted = (doc.get("status") or {}).get("booted") or {}
            img = ((booted.get("image") or {}).get("image") or {}).get("image")
            if isinstance(img, str) and img:
                return img
        except Exception:
            pass
    return _detect_release().get("AWNIX_IMAGE_REPO", "")


def _is_wayland_installed() -> bool:
    if _p("/usr/bin/Hyprland").is_file() or _p("/usr/bin/hyprland").is_file():
        return True
    if _p("/usr/bin/sway").is_file():
        return True
    return False


def _greetd_enabled() -> bool:
    rc, out, _ = _run_cmd(["systemctl", "is-enabled", "greetd.service"])
    return rc == 0 and out.strip() == "enabled"


def _cmd_status(as_json: bool) -> int:
    rel = _detect_release()
    tenant = _detect_tenant(None)
    wayland_installed = _is_wayland_installed()
    greetd_on = _greetd_enabled()
    target_desktop, _ = _resolve_target_image("enable", tenant, DEFAULT_CHANNEL, None)
    target_headless, _ = _resolve_target_image("disable", tenant, DEFAULT_CHANNEL, None)
    payload: Dict[str, Any] = {
        "schema": SCHEMA,
        "variant": rel.get("AWNIX_VARIANT", "unknown"),
        "image_repo": rel.get("AWNIX_IMAGE_REPO", ""),
        "booted_image": _booted_image(),
        "kernel": platform.release(),
        "tenant": tenant,
        "wayland_installed": wayland_installed,
        "greetd_enabled": greetd_on,
        "mode": "wayland" if (wayland_installed and greetd_on) else "headless",
        "recommended_wayland_image": target_desktop,
        "recommended_headless_image": target_headless,
    }
    if as_json:
        print(json.dumps(payload, indent=2, sort_keys=True))
    else:
        print(f"mode:        {payload['mode']}")
        print(f"variant:     {payload['variant']}")
        print(f"tenant:      {payload['tenant']}")
        print(f"kernel:      {payload['kernel']}")
        print(f"booted:      {payload['booted_image'] or '(unknown)'}")
        print(f"wayland:     {'installed' if wayland_installed else 'absent'} (greetd: {'enabled' if greetd_on else 'inactive'})")
        if payload["mode"] == "headless":
            flag = f" --tenant {tenant}" if tenant != "default" else ""
            print(f"next:        sudo awnix wayland enable{flag}  (switches to {target_desktop})")
    return 0


def _cmd_switch(
    mode: str,
    tenant_arg: Optional[str],
    channel: str,
    image_arg: Optional[str],
    reboot: bool,
    dry_run: bool,
    as_json: bool,
) -> int:
    if tenant_arg and not TENANT_RE.fullmatch(tenant_arg.strip().lower()):
        print(f"awnix wayland: invalid tenant slug {tenant_arg!r}", file=sys.stderr)
        return 2
    if not CHANNEL_RE.fullmatch(channel):
        print(f"awnix wayland: unsupported channel {channel!r} (use beta or stable)", file=sys.stderr)
        return 2
    tenant = _detect_tenant(tenant_arg)
    target, err = _resolve_target_image(mode, tenant, channel, image_arg)
    if not target:
        print(f"awnix wayland: {err}", file=sys.stderr)
        return 2

    if not dry_run and os.environ.get("AWNIX_WAYLAND_FAKE", "") == "" and os.geteuid() != 0:
        print("awnix wayland: root required (run with sudo, or pass --dry-run)", file=sys.stderr)
        return 2

    argv = ["bootc", "switch"]
    if reboot:
        argv.append("--apply")
    argv.append(target)

    result: Dict[str, Any] = {
        "schema": SCHEMA,
        "action": mode,
        "tenant": tenant,
        "channel": channel,
        "target_image": target,
        "command": argv,
        "dry_run": dry_run,
        "preserves": ["/etc", "/var", "/home"],
        "applied": False,
    }
    if dry_run:
        if as_json:
            print(json.dumps(result, indent=2, sort_keys=True))
        else:
            print(f"dry-run: {' '.join(argv)}")
            print(f"tenant:  {tenant}")
            print("note:    /etc, /var and /home are preserved; previous deployment stays as greenboot rollback.")
        return 0

    rc, out, stderr_out = _run_cmd(argv)
    result["rc"] = rc
    result["applied"] = rc == 0
    if as_json:
        result["stdout"] = out.strip()
        result["stderr"] = stderr_out.strip()
        print(json.dumps(result, indent=2, sort_keys=True))
    else:
        if out.strip():
            print(out.strip())
        if rc != 0:
            if stderr_out.strip():
                print(stderr_out.strip(), file=sys.stderr)
            return 1
        if not reboot:
            print(f"staged {target}. Reboot to enter {'Wayland/Hyprland' if mode == 'enable' else 'headless'} mode: sudo reboot")
    return 0 if rc == 0 else 1


def _self_test() -> int:
    fails = 0

    def check(name: str, cond: bool, detail: str = "") -> None:
        nonlocal fails
        if cond:
            print(f"  ok   {name}")
        else:
            print(f"  FAIL {name}" + (f" ({detail})" if detail else ""))
            fails += 1

    with tempfile.TemporaryDirectory(prefix="awnix-wayland-test-") as td:
        root = Path(td)
        (root / "usr/lib/awnix").mkdir(parents=True)
        (root / "etc/awnix").mkdir(parents=True)
        (root / "usr/lib/awnix/release.env").write_text(
            "AWNIX_VARIANT=acme-appliance\nAWNIX_IMAGE_REPO=ghcr.io/aitherium/acme-appliance\n",
            encoding="utf-8",
        )
        fake = root / "fake.json"
        fake_log = root / "fake.jsonl"
        fake.write_text(
            json.dumps(
                {
                    "systemctl is-enabled greetd.service": {"rc": 1, "stdout": "disabled\n", "stderr": ""},
                    "bootc status --json": {
                        "rc": 0,
                        "stdout": json.dumps(
                            {
                                "status": {
                                    "booted": {
                                        "image": {
                                            "image": {"image": "ghcr.io/aitherium/acme-appliance:stable"}
                                        }
                                    }
                                }
                            }
                        ),
                        "stderr": "",
                    },
                    "bootc switch": {"rc": 0, "stdout": "Queued deployment\n", "stderr": ""},
                }
            ),
            encoding="utf-8",
        )
        old_env = {
            k: os.environ.get(k)
            for k in ("AWNIX_WAYLAND_SYSROOT", "AWNIX_WAYLAND_FAKE", "AWNIX_WAYLAND_FAKE_LOG", "AWNIX_REGISTRY")
        }
        try:
            os.environ["AWNIX_WAYLAND_SYSROOT"] = str(root)
            os.environ["AWNIX_WAYLAND_FAKE"] = str(fake)
            os.environ["AWNIX_WAYLAND_FAKE_LOG"] = str(fake_log)
            os.environ.pop("AWNIX_REGISTRY", None)

            check("auto-detects tenant from release.env", _detect_tenant(None) == "acme")
            ref_t, err1 = _resolve_target_image("enable", "acme", "beta", None)
            check("resolves tenant hypr-gpu target", ref_t == "ghcr.io/aitherium/acme-hypr-gpu:beta" and not err1, str(ref_t))
            ref_def, err2 = _resolve_target_image("enable", "default", "beta", None)
            check("resolves default awnix-hypr-gpu target", ref_def == "ghcr.io/aitherium/awnix-hypr-gpu:beta" and not err2, str(ref_def))
            ref_head, err3 = _resolve_target_image("disable", "acme", "stable", None)
            check("resolves tenant headless disable target", ref_head == "ghcr.io/aitherium/acme-appliance:stable" and not err3, str(ref_head))

            bad_ok, _ = _validate_image("ghcr.io/aitherium/awnix-hypr-gpu:beta; rm -rf /")
            check("rejects shell metacharacters in --image", not bad_ok)
            bad_trav, _ = _validate_image("ghcr.io/../evil:latest")
            check("rejects traversal in --image", not bad_trav)

            rc_dry = _cmd_switch("enable", None, "beta", None, False, True, True)
            check("dry-run enable exits 0", rc_dry == 0)
            rc_apply = _cmd_switch("enable", "acme", "beta", None, False, False, True)
            check("faked bootc switch enable exits 0", rc_apply == 0)
            calls = [json.loads(ln)["argv"] for ln in fake_log.read_text(encoding="utf-8").splitlines() if ln.strip()]
            check(
                "bootc switch invoked with tenant hypr-gpu",
                ["bootc", "switch", "ghcr.io/aitherium/acme-hypr-gpu:beta"] in calls,
                str(calls),
            )

            (root / "usr/bin").mkdir(parents=True)
            (root / "usr/bin/Hyprland").write_text("", encoding="utf-8")
            check("detects Hyprland binary in sysroot", _is_wayland_installed())
        finally:
            for k, v in old_env.items():
                if v is None:
                    os.environ.pop(k, None)
                else:
                    os.environ[k] = v

    if fails == 0:
        print("awnix-wayland self-test: PASS")
        return 0
    print(f"awnix-wayland self-test: FAIL ({fails})")
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="awnix wayland",
        description="Switch between headless awnix and the Hyprland Wayland desktop via bootc.",
    )
    parser.add_argument("--list-verbs", action="store_true", help="print subcommands, one per line")
    parser.add_argument("--self-test", action="store_true", help="run offline self-tests")
    sub = parser.add_subparsers(dest="verb")

    p_status = sub.add_parser("status", help="show current Wayland/headless mode and target image")
    p_status.add_argument("--json", action="store_true", help="output JSON")

    for verb_name, help_text in (
        ("enable", "switch to the Fedora 42 Hyprland/Wayland + GPU image"),
        ("disable", "switch back to the headless awnix image"),
    ):
        p = sub.add_parser(verb_name, help=help_text)
        p.add_argument("--tenant", default=None, help="tenant slug (auto-detected if omitted; default: default)")
        p.add_argument("--channel", choices=("beta", "stable"), default=DEFAULT_CHANNEL, help="image tag channel (default: beta)")
        p.add_argument("--image", default=None, help="explicit OCI image reference override")
        p.add_argument("--reboot", action="store_true", help="reboot immediately after staging (bootc switch --apply)")
        p.add_argument("--dry-run", action="store_true", help="print the bootc switch command without running it")
        p.add_argument("--json", action="store_true", help="output JSON")

    args = parser.parse_args(argv)
    if args.list_verbs:
        for v in VERBS:
            print(v)
        return 0
    if args.self_test:
        return _self_test()
    if args.verb == "status":
        return _cmd_status(args.json)
    if args.verb in ("enable", "disable"):
        return _cmd_switch(
            args.verb,
            args.tenant,
            args.channel,
            args.image,
            args.reboot,
            args.dry_run,
            args.json,
        )
    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
