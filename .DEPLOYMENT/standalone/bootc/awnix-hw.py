#!/usr/bin/python3.11
"""awnix-hw -- OEM hardware driver profiler, live applier, and bootc packager.

Installed at /usr/libexec/awnix/awnix-hw and invoked via `awnix hw <verb>`.

Solves recurring laptop hardware bring-up gaps on immutable bootc desktops
(starting with ASUS keyboard backlights, N-Key RGB USB HID controllers, and
I2C/SPI/Intel-THC/USB touchscreens) using declarative OEM profiles:

  awnix hw list [--json]
  awnix hw probe [--sysroot DIR] [--json]
  awnix hw apply [PROFILE | --auto] [--dry-run] [--no-reload] [--sysroot DIR] [--json]
  awnix hw package [PROFILE | --auto] [--base IMAGE] [--out DIR] [--json]
  awnix hw doctor [--sysroot DIR] [--json]
  awnix hw kbd [status | up | down | set LEVEL] [--device NAME] [--sysroot DIR] [--json]
  awnix hw --list-verbs | --self-test

Exit codes (awnix dispatcher contract):
  0  ok
  1  action needed, failure, or refused input
  2  could not judge (missing sysfs/input or unknown usage)

Stdlib only (Python 3.11). Zero network calls during probe, apply, doctor, kbd,
or --self-test.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import io
import json
import math
import os
import platform
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    import fcntl as _fcntl
except ImportError:  # pragma: no cover - non-POSIX hosts
    _fcntl = None

ASUS_HID_VENDOR_IDS = frozenset({"00000b05"})
ASUS_HID_KBD_PIDS = frozenset({"00001bf2", "00001b4c", "00001b2c", "00001866", "000019b6"})
ASUS_HID_KBD_MAX_LEVEL = 3
ASUS_HID_KBD_STATE_FILE = ".cache/awnix-hw-kbd-level"

VERBS = ("list", "probe", "apply", "package", "doctor", "kbd")

SYSTEM_PROFILES_DIR = "/usr/share/awnix/hw-profiles"
LOCAL_PROFILES_DIR = "/etc/awnix/hw-profiles"
APPLIED_STATE_PATH = "/etc/awnix/hw/applied.json"
DEFAULT_PACKS_DIR = "/var/lib/awnix/hw-packs"
MODULES_LOAD_DIR = "/etc/modules-load.d"
MODPROBE_DIR = "/etc/modprobe.d"
UDEV_RULES_DIR = "/etc/udev/rules.d"
HYPR_HW_DIR = "/etc/awnix/hw"
DEFAULT_BASE_IMAGE = "localhost/awnix-hypr-gpu:latest"

_SAFE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_./:@+-]{1,192}$")
_SAFE_MOD_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

# Well-known HID touchscreen / keyboard controller USB vendor IDs
TOUCH_OR_OEM_USB_VENDORS = {
    "0b05": "ASUSTeK",
    "04f3": "ELAN Microelectronics",
    "27c6": "Goodix",
    "056a": "Wacom",
    "2808": "FocalTech",
    "2386": "Raydium",
    "06cb": "Synaptics",
    "32ac": "Framework",
}


class HwError(RuntimeError):
    """Recoverable command failure (exit 1)."""


class JudgeError(RuntimeError):
    """Could not judge hardware state (exit 2)."""


def _sysroot_path(sysroot: Path, abs_path: str) -> Path:
    rel = abs_path.lstrip("/")
    return sysroot / rel


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace").strip()
    except OSError:
        return ""


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _atomic_write(path: Path, content: str, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    raw = content.replace("\r\n", "\n").encode("utf-8")
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_bytes(raw)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def _validate_profile(data: dict[str, Any], source: Path) -> dict[str, Any]:
    pid = str(data.get("id") or "").strip()
    if not _SAFE_ID_RE.fullmatch(pid):
        raise HwError(f"profile {source}: invalid id {pid!r}")
    if data.get("schema_version") != 1:
        raise HwError(f"profile {source}: unsupported schema_version {data.get('schema_version')!r}")
    for key in ("copr_repos", "rpms", "systemd_enable"):
        for item in data.get(key) or []:
            if not isinstance(item, str) or not _SAFE_TOKEN_RE.fullmatch(item):
                raise HwError(f"profile {pid}: invalid token {item!r} in {key}")
    for key in ("kernel_modules", "dracut_add_drivers"):
        for item in data.get(key) or []:
            if not isinstance(item, str) or not _SAFE_MOD_RE.fullmatch(item):
                raise HwError(f"profile {pid}: invalid kernel module {item!r} in {key}")
    out = dict(data)
    out["_source"] = str(source)
    return out


def _profile_search_dirs(sysroot: Path) -> list[Path]:
    dirs: list[Path] = []
    env_dir = os.environ.get("AWNIX_HW_PROFILES_DIR", "").strip()
    if env_dir:
        for chunk in env_dir.split(os.pathsep):
            if chunk.strip():
                dirs.append(Path(chunk.strip()))
        return dirs
    sys_baked = _sysroot_path(sysroot, SYSTEM_PROFILES_DIR)
    host_baked = Path(SYSTEM_PROFILES_DIR)
    repo_local = Path(__file__).resolve().parent / "hw-profiles"
    if sys_baked.is_dir():
        dirs.append(sys_baked)
    elif host_baked.is_dir():
        dirs.append(host_baked)
    elif repo_local.is_dir():
        dirs.append(repo_local)
    local_override = _sysroot_path(sysroot, LOCAL_PROFILES_DIR)
    if local_override.is_dir() and local_override not in dirs:
        dirs.append(local_override)
    return dirs


def load_profiles(sysroot: Path) -> dict[str, dict[str, Any]]:
    profiles: dict[str, dict[str, Any]] = {}
    for d in _profile_search_dirs(sysroot):
        for p in sorted(d.glob("*.json")):
            if not p.is_file():
                continue
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                raise HwError(f"cannot parse hardware profile {p}: {exc}") from exc
            if not isinstance(raw, dict):
                raise HwError(f"hardware profile {p} must be a JSON object")
            prof = _validate_profile(raw, p)
            profiles[prof["id"]] = prof
    return profiles


# ── hardware probing ───────────────────────────────────────────────────────────────


def _probe_dmi(sysroot: Path) -> dict[str, str]:
    base = _sysroot_path(sysroot, "/sys/class/dmi/id")
    fields = ("sys_vendor", "product_name", "product_family", "board_name", "bios_version")
    return {f: _read_text(base / f) for f in fields if (base / f).is_file()}


def _probe_loaded_modules(sysroot: Path) -> set[str]:
    proc_mods = _sysroot_path(sysroot, "/proc/modules")
    if not proc_mods.is_file():
        return set()
    mods: set[str] = set()
    for line in _read_text(proc_mods).splitlines():
        parts = line.split()
        if parts:
            mods.add(parts[0].replace("-", "_"))
    return mods


def _probe_kbd_leds(sysroot: Path) -> list[dict[str, Any]]:
    leds_dir = _sysroot_path(sysroot, "/sys/class/leds")
    out: list[dict[str, Any]] = []
    if not leds_dir.is_dir():
        return out
    for entry in sorted(leds_dir.iterdir()):
        name = entry.name
        if "kbd" not in name.lower():
            continue
        bfile = entry / "brightness"
        mfile = entry / "max_brightness"
        cur_s = _read_text(bfile)
        max_s = _read_text(mfile)
        cur = int(cur_s) if cur_s.isdigit() else None
        mx = int(max_s) if max_s.isdigit() else None
        mode_oct = ""
        writable = False
        try:
            st = bfile.stat()
            mode_oct = oct(stat.S_IMODE(st.st_mode))
            writable = os.access(bfile, os.W_OK)
        except OSError:
            pass
        out.append(
            {
                "name": name,
                "path": f"/sys/class/leds/{name}",
                "brightness": cur,
                "max_brightness": mx,
                "mode": mode_oct,
                "writable": writable,
                "small_range_step_bug_risk": mx is not None and 0 < mx <= 10,
            }
        )
    return out


def _probe_usb_devices(sysroot: Path) -> list[dict[str, Any]]:
    usb_dir = _sysroot_path(sysroot, "/sys/bus/usb/devices")
    out: list[dict[str, Any]] = []
    if not usb_dir.is_dir():
        return out
    for entry in sorted(usb_dir.iterdir()):
        vid = _read_text(entry / "idVendor").lower()
        pid = _read_text(entry / "idProduct").lower()
        if not vid or not pid:
            continue
        out.append(
            {
                "bus_id": entry.name,
                "vendor": vid,
                "product": pid,
                "id": f"{vid}:{pid}",
                "manufacturer": _read_text(entry / "manufacturer"),
                "product_name": _read_text(entry / "product"),
                "device_class": _read_text(entry / "bDeviceClass").lower(),
                "power_control": _read_text(entry / "power/control"),
                "known_vendor": TOUCH_OR_OEM_USB_VENDORS.get(vid, ""),
            }
        )
    return out


def _probe_i2c_spi_devices(sysroot: Path) -> list[dict[str, str]]:
    found: list[dict[str, str]] = []
    for bus in ("i2c", "spi"):
        bus_dir = _sysroot_path(sysroot, f"/sys/bus/{bus}/devices")
        if not bus_dir.is_dir():
            continue
        for entry in sorted(bus_dir.iterdir()):
            name = _read_text(entry / "name")
            modalias = _read_text(entry / "modalias")
            driver = ""
            drv_link = entry / "driver"
            if drv_link.is_symlink():
                try:
                    driver = os.path.basename(os.readlink(drv_link))
                except OSError:
                    driver = ""
            elif drv_link.exists():
                driver = drv_link.name
            found.append(
                {
                    "bus": bus,
                    "device": entry.name,
                    "name": name,
                    "modalias": modalias,
                    "driver": driver,
                }
            )
    return found


def _probe_input_devices(sysroot: Path) -> dict[str, list[dict[str, Any]]]:
    path = _sysroot_path(sysroot, "/proc/bus/input/devices")
    categorized: dict[str, list[dict[str, Any]]] = {
        "touchscreens": [],
        "touchpads": [],
        "tablets": [],
        "keyboards": [],
    }
    if not path.is_file():
        return categorized
    raw = path.read_text(encoding="utf-8", errors="replace")
    for block in re.split(r"\n\s*\n", raw.strip()):
        if not block.strip():
            continue
        name = ""
        handlers: list[str] = []
        bus_info = ""
        prop_val = 0
        abs_hex = ""
        key_hex = ""
        for line in block.splitlines():
            if line.startswith("I:"):
                bus_info = line[2:].strip()
            elif line.startswith("N: Name="):
                name = line.split("=", 1)[1].strip().strip('"')
            elif line.startswith("H: Handlers="):
                handlers = line.split("=", 1)[1].strip().split()
            elif line.startswith("B: PROP="):
                try:
                    prop_val = int(line.split("=", 1)[1].strip().split()[-1], 16)
                except ValueError:
                    prop_val = 0
            elif line.startswith("B: ABS="):
                abs_hex = line.split("=", 1)[1].strip()
            elif line.startswith("B: KEY="):
                key_hex = line.split("=", 1)[1].strip()
        if not name:
            continue
        rec = {
            "name": name,
            "handlers": handlers,
            "bus": bus_info,
            "prop": hex(prop_val),
        }
        lname = name.lower()
        is_direct = bool(prop_val & 0x02)  # INPUT_PROP_DIRECT
        is_pointer = bool(prop_val & 0x01)  # INPUT_PROP_POINTER
        if (
            is_direct
            or "touchscreen" in lname
            or ("touch" in lname and "touchpad" not in lname and "mouse" not in lname and abs_hex)
        ):
            categorized["touchscreens"].append(rec)
        elif "stylus" in lname or "pen" in lname or "wacom" in lname:
            categorized["tablets"].append(rec)
        elif is_pointer or "touchpad" in lname or "trackpad" in lname:
            categorized["touchpads"].append(rec)
        elif "kbd" in handlers or "keyboard" in lname or (key_hex and "asus" in lname):
            categorized["keyboards"].append(rec)
    return categorized


def _match_profile(profile: dict[str, Any], facts: dict[str, Any]) -> list[str]:
    match = profile.get("match") or {}
    reasons: list[str] = []
    dmi = facts.get("dmi") or {}
    vendor = dmi.get("sys_vendor", "")
    product = " ".join(
        filter(None, [dmi.get("product_name", ""), dmi.get("product_family", ""), dmi.get("board_name", "")])
    )

    ven_rx = str(match.get("dmi_vendor_regex") or "")
    prod_rx = str(match.get("dmi_product_regex") or "")
    ven_ok = bool(ven_rx and re.search(ven_rx, vendor))
    prod_ok = bool(prod_rx and re.search(prod_rx, product))

    if ven_rx and prod_rx and not match.get("require_any", True):
        if ven_ok and prod_ok:
            reasons.append(f"dmi={vendor} / {dmi.get('product_name', '')}")
        else:
            return []
    else:
        if ven_ok:
            reasons.append(f"dmi_vendor={vendor}")
        if prod_ok:
            reasons.append(f"dmi_product={dmi.get('product_name', '')}")

    usb_ids_want = {x.lower() for x in (match.get("usb_ids") or [])}
    usb_ven_want = {x.lower() for x in (match.get("usb_vendors") or [])}
    for dev in facts.get("usb_devices") or []:
        if dev["id"] in usb_ids_want:
            reasons.append(f"usb_id={dev['id']}")
        elif dev["vendor"] in usb_ven_want:
            reasons.append(f"usb_vendor={dev['vendor']}")

    i2c_prefixes = tuple(str(x).upper() for x in (match.get("i2c_prefixes") or []))
    if i2c_prefixes:
        for dev in facts.get("bus_devices") or []:
            hay = f"{dev.get('device', '')} {dev.get('name', '')} {dev.get('modalias', '')}".upper()
            for pref in i2c_prefixes:
                if pref in hay:
                    reasons.append(f"{dev['bus']}={dev['device']}")
                    break

    # Deduplicate while preserving order
    dedup: list[str] = []
    for r in reasons:
        if r not in dedup:
            dedup.append(r)
    return dedup


def probe_hardware(sysroot: Path) -> dict[str, Any]:
    profiles = load_profiles(sysroot)
    dmi = _probe_dmi(sysroot)
    loaded_mods = _probe_loaded_modules(sysroot)
    kbd_leds = _probe_kbd_leds(sysroot)
    usb_devices = _probe_usb_devices(sysroot)
    bus_devices = _probe_i2c_spi_devices(sysroot)
    inputs = _probe_input_devices(sysroot)

    facts: dict[str, Any] = {
        "kernel": platform.release(),
        "sysroot": str(sysroot),
        "dmi": dmi,
        "kbd_leds": kbd_leds,
        "inputs": inputs,
        "usb_devices": usb_devices,
        "bus_devices": bus_devices,
        "loaded_module_count": len(loaded_mods),
        "tools": {
            "asusctl": bool(shutil.which("asusctl")),
            "asusd": _unit_installed(sysroot, "asusd.service"),
            "supergfxctl": bool(shutil.which("supergfxctl")),
            "brightnessctl": bool(shutil.which("brightnessctl")),
            "iio_sensor_proxy": _unit_installed(sysroot, "iio-sensor-proxy.service"),
        },
        "applied": _load_applied_state(sysroot),
    }

    matched: list[dict[str, Any]] = []
    for pid, prof in sorted(
        profiles.items(), key=lambda kv: (-int(kv[1].get("priority", 0)), kv[0])
    ):
        reasons = _match_profile(prof, facts)
        if reasons:
            missing_mods = [
                m for m in (prof.get("kernel_modules") or []) if m.replace("-", "_") not in loaded_mods
            ]
            matched.append(
                {
                    "id": pid,
                    "name": prof.get("name", pid),
                    "priority": int(prof.get("priority", 0)),
                    "reasons": reasons,
                    "missing_modules": missing_mods,
                    "requires_copr": list(prof.get("copr_repos") or []),
                    "recommended_rpms": list(prof.get("rpms") or []),
                }
            )

    # If a specific OEM profile (priority >= 50) matched, keep generic as secondary
    facts["matched_profiles"] = matched
    facts["recommended_profile"] = matched[0]["id"] if matched else None
    facts["autosuspend_suspects"] = [
        d
        for d in usb_devices
        if d.get("power_control") == "auto"
        and (d.get("vendor") in TOUCH_OR_OEM_USB_VENDORS or d.get("device_class") in ("00", "03"))
    ]
    return facts


def _unit_installed(sysroot: Path, unit: str) -> bool:
    for base in ("/usr/lib/systemd/system", "/etc/systemd/system", "/lib/systemd/system"):
        if (_sysroot_path(sysroot, base) / unit).is_file():
            return True
    return False


def _load_applied_state(sysroot: Path) -> dict[str, Any]:
    p = _sysroot_path(sysroot, APPLIED_STATE_PATH)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ── rendering artifacts ────────────────────────────────────────────────────────────


def render_profile_files(profile: dict[str, Any]) -> dict[str, str]:
    """Return {absolute_dest_path: file_text} for a hardware profile."""
    pid = profile["id"]
    files: dict[str, str] = {}

    mods = [str(m).strip() for m in (profile.get("kernel_modules") or []) if str(m).strip()]
    if mods:
        lines = [f"# Managed by awnix hw (profile: {pid})", *mods, ""]
        files[f"{MODULES_LOAD_DIR}/90-awnix-hw-{pid}.conf"] = "\n".join(lines)

    mp_opts = [str(x).rstrip() for x in (profile.get("modprobe_options") or []) if str(x).strip()]
    if mp_opts:
        files[f"{MODPROBE_DIR}/90-awnix-hw-{pid}.conf"] = "\n".join(mp_opts) + "\n"

    udev = [str(x).rstrip() for x in (profile.get("udev_rules") or []) if str(x).strip()]
    if udev:
        files[f"{UDEV_RULES_DIR}/91-awnix-hw-{pid}.rules"] = "\n".join(udev) + "\n"

    dracut_mods = [
        str(m).strip() for m in (profile.get("dracut_add_drivers") or []) if str(m).strip()
    ]
    if dracut_mods:
        files[f"/etc/dracut.conf.d/90-awnix-hw-{pid}.conf"] = (
            f"# Managed by awnix hw (profile: {pid})\n"
            f'add_drivers+=" {" ".join(dracut_mods)} "\n'
        )

    hypr = [str(x).rstrip() for x in (profile.get("hyprland_conf") or [])]
    if hypr:
        files[f"{HYPR_HW_DIR}/{pid}-hyprland.conf"] = "\n".join(hypr) + "\n"

    return files


def render_containerfile(profile: dict[str, Any], base_image: str, files: dict[str, str]) -> str:
    if not _SAFE_TOKEN_RE.fullmatch(base_image):
        raise HwError(f"invalid base image reference: {base_image!r}")
    pid = profile["id"]
    coprs = list(profile.get("copr_repos") or [])
    rpms = list(profile.get("rpms") or [])
    units = list(profile.get("systemd_enable") or [])

    lines: list[str] = [
        "# ==============================================================================",
        f"# awnix hardware driver pack: {pid} ({profile.get('name', pid)})",
        f"# Generated by: awnix hw package {pid} --base {base_image}",
        "# ==============================================================================",
        f"FROM {base_image}",
        "",
    ]

    if coprs or rpms:
        install_cmds: list[str] = ["set -eu"]
        if coprs:
            install_cmds.append("dnf -y install --setopt=install_weak_deps=False dnf-plugins-core")
            for repo in coprs:
                install_cmds.append(f"dnf -y copr enable {shlex.quote(repo)}")
        if rpms:
            quoted_rpms = " ".join(shlex.quote(r) for r in rpms)
            install_cmds.append(f"dnf -y install --setopt=install_weak_deps=False {quoted_rpms}")
        install_cmds.append("dnf clean all")
        lines.append("RUN " + " && \\\n    ".join(install_cmds))
        lines.append("")

    for abs_dest in sorted(files):
        rel_src = abs_dest.lstrip("/")
        lines.append(f"COPY {rel_src} {abs_dest}")
    lines.append(f"COPY manifest.json /usr/share/awnix/hw-packs/{pid}.manifest.json")
    lines.append("")

    post_cmds: list[str] = ["set -eu"]
    if units:
        for unit in units:
            q = shlex.quote(unit)
            post_cmds.append(
                f"if [ -f /usr/lib/systemd/system/{q} ] || [ -f /etc/systemd/system/{q} ]; then "
                f"systemctl enable {q}; fi"
            )
    if any(p.startswith("/etc/dracut.conf.d/") for p in files):
        post_cmds.append(
            'KVER="$(ls -1 /usr/lib/modules | sort -V | tail -n 1)"; '
            'if [ -n "$KVER" ] && command -v dracut >/dev/null 2>&1; then '
            'dracut --no-hostonly --kver "$KVER" --reproducible --zstd -v --add ostree -f '
            '"/usr/lib/modules/$KVER/initramfs.img"; fi'
        )
    post_cmds.append("bootc container lint")
    lines.append("RUN " + " && \\\n    ".join(post_cmds))
    lines.append("")
    lines.append(
        f'LABEL com.aitherium.awnix.hw-profile="{pid}" \\\n'
        f'      com.aitherium.awnix.hw-base="{base_image}"'
    )
    return "\n".join(lines) + "\n"


# ── verbs ──────────────────────────────────────────────────────────────────────────


def _resolve_profile(
    sysroot: Path, profile_id: str | None, auto: bool
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    profiles = load_profiles(sysroot)
    if not profiles:
        raise JudgeError("no hardware profiles found")
    if profile_id and profile_id != "auto":
        if profile_id not in profiles:
            raise HwError(
                f"unknown profile {profile_id!r}; available: {', '.join(sorted(profiles))}"
            )
        return profiles[profile_id], None
    if auto or profile_id == "auto" or profile_id is None:
        facts = probe_hardware(sysroot)
        rec = facts.get("recommended_profile")
        if not rec or rec not in profiles:
            raise HwError(
                "no hardware profile matched this machine; specify one explicitly "
                f"({', '.join(sorted(profiles))})"
            )
        return profiles[rec], facts
    raise HwError("specify a profile name or --auto")


def cmd_list(args: argparse.Namespace) -> int:
    sysroot = Path(args.sysroot)
    profiles = load_profiles(sysroot)
    rows = []
    for pid, prof in sorted(profiles.items(), key=lambda kv: (-int(kv[1].get("priority", 0)), kv[0])):
        rows.append(
            {
                "id": pid,
                "name": prof.get("name", pid),
                "description": prof.get("description", ""),
                "priority": int(prof.get("priority", 0)),
                "copr_repos": list(prof.get("copr_repos") or []),
                "rpms": list(prof.get("rpms") or []),
                "kernel_modules": list(prof.get("kernel_modules") or []),
                "udev_rule_count": len(
                    [r for r in (prof.get("udev_rules") or []) if r.strip() and not r.strip().startswith("#")]
                ),
                "source": prof.get("_source", ""),
            }
        )
    if args.json:
        print(json.dumps({"profiles": rows}, indent=2))
        return 0
    for r in rows:
        copr = f" copr={','.join(r['copr_repos'])}" if r["copr_repos"] else ""
        print(
            f"{r['id']:22s}  {r['name']} "
            f"(rpms={len(r['rpms'])}, modules={len(r['kernel_modules'])}, udev={r['udev_rule_count']}{copr})"
        )
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    facts = probe_hardware(Path(args.sysroot))
    if args.json:
        print(json.dumps(facts, indent=2))
        return 0
    dmi = facts["dmi"]
    print(
        f"Hardware: {dmi.get('sys_vendor', 'unknown')} / "
        f"{dmi.get('product_name', 'unknown')} (kernel {facts['kernel']})"
    )
    if facts["matched_profiles"]:
        print("Matched profiles:")
        for m in facts["matched_profiles"]:
            print(f"  - {m['id']} ({m['name']}) via {', '.join(m['reasons'])}")
    else:
        print("Matched profiles: none")
    print(f"Keyboard backlight LEDs: {len(facts['kbd_leds'])}")
    for led in facts["kbd_leds"]:
        print(
            f"  - {led['name']}: brightness={led['brightness']}/{led['max_brightness']} "
            f"mode={led['mode']} writable={led['writable']}"
        )
    print(
        f"Inputs: touchscreens={len(facts['inputs']['touchscreens'])} "
        f"touchpads={len(facts['inputs']['touchpads'])} "
        f"tablets={len(facts['inputs']['tablets'])} "
        f"keyboards={len(facts['inputs']['keyboards'])}"
    )
    if facts["autosuspend_suspects"]:
        print(f"USB autosuspend suspects ({len(facts['autosuspend_suspects'])}):")
        for dev in facts["autosuspend_suspects"]:
            print(
                f"  - {dev['id']} ({dev['product_name'] or dev['known_vendor'] or dev['bus_id']}): "
                f"power/control={dev['power_control']}"
            )
    if facts["recommended_profile"]:
        rec = facts["recommended_profile"]
        print(f"Next: awnix hw apply {rec}  (live)  |  awnix hw package {rec}  (bootc image)")
    return 0


def _wake_usb_autosuspend(sysroot: Path, vendors: list[str], dry_run: bool) -> list[dict[str, str]]:
    wanted = {v.lower() for v in vendors}
    changed: list[dict[str, str]] = []
    usb_dir = _sysroot_path(sysroot, "/sys/bus/usb/devices")
    if not usb_dir.is_dir():
        return changed
    for entry in sorted(usb_dir.iterdir()):
        vid = _read_text(entry / "idVendor").lower()
        pid = _read_text(entry / "idProduct").lower()
        if not vid or vid not in wanted:
            continue
        pctrl = entry / "power" / "control"
        if not pctrl.is_file():
            continue
        before = _read_text(pctrl)
        if before == "on":
            continue
        status = "would-set-on"
        if not dry_run:
            try:
                pctrl.write_text("on\n", encoding="utf-8")
                status = "set-on"
            except OSError as exc:
                status = f"error:{exc}"
        changed.append({"usb_id": f"{vid}:{pid}", "bus_id": entry.name, "before": before, "status": status})
    return changed


def _hidiocsfeature(length: int) -> int:
    """Compute Linux HIDIOCSFEATURE(len) ioctl number (_IOWR('H', 0x06, len))."""
    return (3 << 30) | (length << 16) | (ord("H") << 8) | 0x06


def _descriptor_has_asus_vendor_feature(desc: bytes) -> bool:
    """Detect ASUS 0xFF31 vendor usage page + 0x5A report ID in a HID report descriptor."""
    # Usage Page (0xFF31): 0x06 0x31 0xFF ; Report ID (0x5A): 0x85 0x5A
    return b"\x06\x31\xff" in desc and b"\x85\x5a" in desc


def _probe_asus_hidraw_kbd(sysroot: Path) -> list[dict[str, Any]]:
    """Locate ASUS magnetic/N-Key USB HIDRAW interfaces exposing 0xFF31/0x5A backlight control."""
    hidraw_root = _sysroot_path(sysroot, "/sys/class/hidraw")
    found: list[dict[str, Any]] = []
    if not hidraw_root.is_dir():
        return found
    for entry in sorted(hidraw_root.iterdir(), key=lambda p: p.name):
        dev_dir = entry / "device"
        uevent = _read_text(dev_dir / "uevent")
        if not uevent:
            continue
        hid_id = ""
        hid_name = ""
        for line in uevent.splitlines():
            if line.startswith("HID_ID="):
                hid_id = line.split("=", 1)[1].strip().lower()
            elif line.startswith("HID_NAME="):
                hid_name = line.split("=", 1)[1].strip()
        parts = hid_id.split(":")
        if len(parts) != 3 or parts[1] not in ASUS_HID_VENDOR_IDS:
            continue
        rdesc_path = dev_dir / "report_descriptor"
        try:
            rdesc = rdesc_path.read_bytes()
        except OSError:
            continue
        if not _descriptor_has_asus_vendor_feature(rdesc):
            continue
        dev_node = f"/dev/{entry.name}"
        real_dev = _sysroot_path(sysroot, dev_node)
        found.append(
            {
                "name": entry.name,
                "dev": dev_node,
                "hid_id": hid_id,
                "usb_id": f"{parts[1][-4:]}:{parts[2][-4:]}",
                "product": hid_name or f"ASUS HID {parts[2][-4:]}",
                "max_brightness": ASUS_HID_KBD_MAX_LEVEL,
                "writable": os.access(real_dev, os.W_OK) if real_dev.exists() else False,
            }
        )
    return found


def _read_hid_kbd_level() -> int:
    try:
        p = Path.home() / ASUS_HID_KBD_STATE_FILE
        if p.is_file():
            val = int(p.read_text(encoding="utf-8").strip())
            return max(0, min(ASUS_HID_KBD_MAX_LEVEL, val))
    except Exception:
        pass
    return 0


def _write_hid_kbd_level(level: int) -> None:
    try:
        p = Path.home() / ASUS_HID_KBD_STATE_FILE
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"{level}\n", encoding="utf-8")
    except OSError:
        pass


def _set_asus_hidraw_kbd(dev_path: str, level: int) -> None:
    if _fcntl is None:
        raise HwError("fcntl unavailable on this platform")
    lvl = max(0, min(ASUS_HID_KBD_MAX_LEVEL, int(level)))
    pkt = bytearray(16)
    pkt[0] = 0x5A
    pkt[1] = 0xBA
    pkt[2] = 0xC5
    pkt[3] = 0xC4
    pkt[4] = lvl
    try:
        fd = os.open(dev_path, os.O_RDWR)
    except PermissionError as exc:
        raise HwError(f"permission denied opening {dev_path}; run `sudo awnix hw apply --auto`") from exc
    except OSError as exc:
        raise HwError(f"failed opening {dev_path}: {exc}") from exc
    try:
        _fcntl.ioctl(fd, _hidiocsfeature(len(pkt)), pkt)
    except OSError as exc:
        raise HwError(f"HIDIOCSFEATURE failed on {dev_path}: {exc}") from exc
    finally:
        os.close(fd)
    _write_hid_kbd_level(lvl)


def _wake_pci_drivers(sysroot: Path, drivers: list[str], dry_run: bool) -> list[dict[str, str]]:
    changed: list[dict[str, str]] = []
    for drv in drivers:
        drv_dir = _sysroot_path(sysroot, f"/sys/bus/pci/drivers/{drv}")
        if not drv_dir.is_dir():
            continue
        for entry in sorted(drv_dir.iterdir(), key=lambda p: p.name):
            pctrl = entry / "power" / "control"
            if not pctrl.is_file():
                continue
            before = _read_text(pctrl)
            if before == "on":
                continue
            status = "would-set-on"
            if not dry_run:
                try:
                    pctrl.write_text("on\n", encoding="utf-8")
                    status = "set-on"
                except OSError as exc:
                    status = f"error:{exc}"
            changed.append({"driver": drv, "pci_addr": entry.name, "before": before, "status": status})
    return changed


def _wake_kbd_leds(sysroot: Path, wake_level: int, dry_run: bool) -> list[dict[str, Any]]:
    actions: list[dict[str, Any]] = []
    for led in _probe_kbd_leds(sysroot):
        if led["brightness"] == 0 and (led["max_brightness"] or 0) > 0:
            target = min(max(1, wake_level), int(led["max_brightness"]))
            bpath = _sysroot_path(sysroot, led["path"]) / "brightness"
            status = "would-wake"
            if not dry_run:
                try:
                    bpath.write_text(f"{target}\n", encoding="utf-8")
                    status = "woke"
                except OSError as exc:
                    status = f"error:{exc}"
            actions.append({"led": led["name"], "target": target, "status": status})
    return actions


def cmd_apply(args: argparse.Namespace) -> int:
    sysroot = Path(args.sysroot)
    is_real_root = sysroot.resolve() == Path("/")
    profile, _ = _resolve_profile(sysroot, args.profile, args.auto)
    pid = profile["id"]
    rendered = render_profile_files(profile)

    written: list[dict[str, str]] = []
    for abs_dest, content in sorted(rendered.items()):
        # dracut.conf.d is only needed inside bootc packaging or root with dracut
        dest = _sysroot_path(sysroot, abs_dest)
        digest = _sha256_bytes(content.encode("utf-8"))
        if not args.dry_run:
            _atomic_write(dest, content, mode=0o644)
        written.append({"path": abs_dest, "sha256": digest})

    mod_results: list[dict[str, str]] = []
    udev_reloaded = False
    unit_results: list[dict[str, str]] = []

    if not args.dry_run and not args.no_reload and is_real_root:
        modprobe = shutil.which("modprobe")
        for mod in profile.get("kernel_modules") or []:
            if not modprobe:
                mod_results.append({"module": mod, "status": "modprobe-missing"})
                continue
            cp = subprocess.run([modprobe, mod], capture_output=True, text=True, check=False)
            mod_results.append(
                {
                    "module": mod,
                    "status": "loaded" if cp.returncode == 0 else f"skipped:{cp.stderr.strip()[:120]}",
                }
            )
        udevadm = shutil.which("udevadm")
        if udevadm:
            subprocess.run([udevadm, "control", "--reload-rules"], capture_output=True, check=False)
            for subsys in ("leds", "hidraw", "usb", "input", "i2c"):
                subprocess.run(
                    [udevadm, "trigger", f"--subsystem-match={subsys}"],
                    capture_output=True,
                    check=False,
                )
            udev_reloaded = True
        systemctl = shutil.which("systemctl")
        for unit in profile.get("systemd_enable") or []:
            if not _unit_installed(sysroot, unit):
                unit_results.append({"unit": unit, "status": "not-installed-use-package"})
                continue
            if systemctl:
                cp = subprocess.run(
                    [systemctl, "enable", "--now", unit],
                    capture_output=True,
                    text=True,
                    check=False,
                )
                unit_results.append(
                    {
                        "unit": unit,
                        "status": "active" if cp.returncode == 0 else f"error:{cp.stderr.strip()[:120]}",
                    }
                )

    usb_woken = _wake_usb_autosuspend(
        sysroot, list(profile.get("usb_no_autosuspend_vendors") or []), dry_run=args.dry_run
    )
    pci_woken = _wake_pci_drivers(
        sysroot, list(profile.get("pci_no_autosuspend_drivers") or []), dry_run=args.dry_run
    )
    wake_lvl = int((profile.get("kbd_backlight") or {}).get("default_wake_level", 1))
    leds_woken = _wake_kbd_leds(sysroot, wake_lvl, dry_run=args.dry_run)
    if not leds_woken and (profile.get("kbd_backlight") or {}).get("hid_asus_vendor_feature"):
        for hdev in _probe_asus_hidraw_kbd(sysroot):
            status = "would-wake-hid"
            if not args.dry_run and is_real_root:
                try:
                    _set_asus_hidraw_kbd(hdev["dev"], wake_lvl)
                    status = "woke-hid"
                except HwError as exc:
                    status = f"error:{exc}"
            leds_woken.append({"led": hdev["dev"], "target": wake_lvl, "status": status})

    missing_units = [u for u in (profile.get("systemd_enable") or []) if not _unit_installed(sysroot, u)]

    state = {
        "schema_version": 1,
        "profile_id": pid,
        "profile_name": profile.get("name", pid),
        "files": written,
        "missing_units": missing_units,
    }
    if not args.dry_run:
        _atomic_write(
            _sysroot_path(sysroot, APPLIED_STATE_PATH),
            json.dumps(state, indent=2) + "\n",
            mode=0o644,
        )

    result = {
        "profile": pid,
        "dry_run": bool(args.dry_run),
        "files": written,
        "modules": mod_results,
        "udev_reloaded": udev_reloaded,
        "units": unit_results,
        "usb_woken": usb_woken,
        "pci_woken": pci_woken,
        "leds_woken": leds_woken,
        "missing_units": missing_units,
        "package_recommended": bool(missing_units or profile.get("copr_repos")),
    }
    if args.json:
        print(json.dumps(result, indent=2))
        return 0

    verb_word = "Would write" if args.dry_run else "Applied"
    print(f"{verb_word} hardware profile '{pid}' ({len(written)} files).")
    for f in written:
        print(f"  - {f['path']}")
    if usb_woken:
        print(f"USB autosuspend disabled on {len(usb_woken)} device(s).")
    if leds_woken:
        print(f"Keyboard backlight woken on {len(leds_woken)} LED(s).")
    if missing_units:
        print(
            f"Note: {', '.join(missing_units)} not installed in base image. "
            f"Run `awnix hw package {pid}` to build a bootc driver layer with those RPMs."
        )
    return 0


def cmd_package(args: argparse.Namespace) -> int:
    sysroot = Path(args.sysroot)
    profile, _ = _resolve_profile(sysroot, args.profile, args.auto)
    profile = dict(profile)
    if args.extra_rpm:
        rpms = list(profile.get("rpms") or [])
        for r in args.extra_rpm:
            if not _SAFE_TOKEN_RE.fullmatch(r):
                raise HwError(f"invalid --extra-rpm {r!r}")
            if r not in rpms:
                rpms.append(r)
        profile["rpms"] = rpms
    if args.extra_module:
        mods = list(profile.get("kernel_modules") or [])
        dracut = list(profile.get("dracut_add_drivers") or [])
        for m in args.extra_module:
            if not _SAFE_MOD_RE.fullmatch(m):
                raise HwError(f"invalid --extra-module {m!r}")
            if m not in mods:
                mods.append(m)
            if m not in dracut:
                dracut.append(m)
        profile["kernel_modules"] = mods
        profile["dracut_add_drivers"] = dracut

    pid = profile["id"]
    base_image = args.base or DEFAULT_BASE_IMAGE
    out_dir = Path(args.out) if args.out else (_sysroot_path(sysroot, DEFAULT_PACKS_DIR) / pid)
    files = render_profile_files(profile)
    containerfile = render_containerfile(profile, base_image, files)

    out_dir.mkdir(parents=True, exist_ok=True)
    checksums: dict[str, str] = {}
    for abs_dest, content in sorted(files.items()):
        rel = abs_dest.lstrip("/")
        target = out_dir / rel
        _atomic_write(target, content, mode=0o644)
        checksums[rel] = _sha256_bytes(content.encode("utf-8"))

    cf_path = out_dir / "Containerfile"
    _atomic_write(cf_path, containerfile, mode=0o644)
    checksums["Containerfile"] = _sha256_bytes(containerfile.encode("utf-8"))

    image_tag = args.tag or f"localhost/awnix-hypr-{pid}:latest"
    if not _SAFE_TOKEN_RE.fullmatch(image_tag):
        raise HwError(f"invalid image tag {image_tag!r}")

    build_cmd = f"podman build -f {cf_path} -t {image_tag} {out_dir}"
    manifest = {
        "schema_version": 1,
        "profile_id": pid,
        "profile_name": profile.get("name", pid),
        "base_image": base_image,
        "target_image": image_tag,
        "copr_repos": list(profile.get("copr_repos") or []),
        "rpms": list(profile.get("rpms") or []),
        "kernel_modules": list(profile.get("kernel_modules") or []),
        "dracut_add_drivers": list(profile.get("dracut_add_drivers") or []),
        "systemd_enable": list(profile.get("systemd_enable") or []),
        "files": checksums,
        "build_command": build_cmd,
    }
    manifest_text = json.dumps(manifest, indent=2) + "\n"
    _atomic_write(out_dir / "manifest.json", manifest_text, mode=0o644)

    if args.json:
        print(json.dumps({"out_dir": str(out_dir), "manifest": manifest}, indent=2))
        return 0
    print(f"Packaged bootc driver layer '{pid}' -> {out_dir}")
    print(f"  Containerfile : {cf_path}")
    print(f"  Manifest      : {out_dir / 'manifest.json'} ({len(checksums)} SHA-256 verified files)")
    print(f"  Build command : {build_cmd}")
    print("  Rollout       : sign with sign-awnix-image.sh and stage via `awnix update`.")
    return 0


def cmd_kbd(args: argparse.Namespace) -> int:
    sysroot = Path(args.sysroot)
    is_real_root = sysroot.resolve() == Path("/")
    leds = _probe_kbd_leds(sysroot)
    hid_kbds = _probe_asus_hidraw_kbd(sysroot)
    if args.device:
        leds = [x for x in leds if x["name"] == args.device]
        hid_kbds = [x for x in hid_kbds if x["name"] == args.device or x["dev"] == args.device]

    action = args.action or "status"
    if action == "status":
        payload = {
            "leds": leds,
            "hidraw": hid_kbds,
            "hid_level": _read_hid_kbd_level() if hid_kbds else None,
            "asusctl": bool(shutil.which("asusctl")),
        }
        if args.json:
            print(json.dumps(payload, indent=2))
            return 0
        if not leds and not hid_kbds:
            print("No keyboard backlight LEDs or ASUS HIDRAW controllers found.")
            return 1
        for led in leds:
            print(
                f"{led['name']}: {led['brightness']}/{led['max_brightness']} "
                f"(writable={led['writable']})"
            )
        for h in hid_kbds:
            print(
                f"{h['dev']} ({h['usb_id']} {h['product']}): {_read_hid_kbd_level()}/{h['max_brightness']} "
                f"(hidraw writable={h['writable']})"
            )
        return 0

    if not leds and hid_kbds:
        hdev = hid_kbds[0]
        cur = _read_hid_kbd_level()
        mx = int(hdev["max_brightness"])
        if action == "up":
            target = min(mx, cur + 1)
        elif action == "down":
            target = max(0, cur - 1)
        elif action == "cycle":
            target = (cur + 1) % (mx + 1)
        elif action == "set":
            if args.level is None:
                raise HwError("`kbd set` requires an integer LEVEL (0..3)")
            target = max(0, min(mx, int(args.level)))
        else:
            raise HwError(f"unknown kbd action {action!r}")
        if is_real_root:
            _set_asus_hidraw_kbd(hdev["dev"], target)
        else:
            _write_hid_kbd_level(target)
        out = {
            "device": hdev["dev"],
            "usb_id": hdev["usb_id"],
            "backend": "hidraw-0xff31",
            "before": cur,
            "after": target,
            "max_brightness": mx,
            "step": 1,
        }
        if args.json:
            print(json.dumps(out, indent=2))
        else:
            print(f"{hdev['dev']}: {cur} -> {target} / {mx} (hidraw-0xff31)")
        return 0

    if not leds:
        # Try asusctl directly on real ASUS hardware when no sysfs LED is exposed yet
        if is_real_root and shutil.which("asusctl") and action in ("up", "down"):
            flag = "-n" if action == "up" else "-p"
            cp = subprocess.run(["asusctl", flag], capture_output=True, text=True, check=False)
            if cp.returncode == 0:
                if args.json:
                    print(json.dumps({"backend": "asusctl", "action": action, "ok": True}))
                else:
                    print(f"asusctl {flag}: ok")
                return 0
        raise HwError("no keyboard backlight LED found under /sys/class/leds/*kbd*")

    led = leds[0]
    cur = led["brightness"]
    mx = led["max_brightness"]
    if cur is None or mx is None or mx <= 0:
        raise JudgeError(f"cannot read brightness/max_brightness for {led['name']}")

    # Step safely: when max_brightness <= 10 (e.g. ASUS max=3), step by exact +/-1
    # so 10% percentage math never truncates to 0!
    step = 1 if mx <= 10 else max(1, math.ceil(mx * 0.10))
    if action == "up":
        target = min(mx, cur + step)
    elif action == "down":
        target = max(0, cur - step)
    elif action == "cycle":
        target = 0 if cur >= mx else min(mx, cur + step)
    elif action == "set":
        if args.level is None:
            raise HwError("`kbd set` requires an integer LEVEL (0..max_brightness)")
        target = max(0, min(mx, int(args.level)))
    else:
        raise HwError(f"unknown kbd action {action!r}")

    backend = "sysfs"
    bpath = _sysroot_path(sysroot, led["path"]) / "brightness"
    try:
        bpath.write_text(f"{target}\n", encoding="utf-8")
    except PermissionError:
        # Fallback to asusctl or brightnessctl on real host
        if is_real_root and "asus" in led["name"].lower() and shutil.which("asusctl") and action in ("up", "down"):
            flag = "-n" if action == "up" else "-p"
            cp = subprocess.run(["asusctl", flag], capture_output=True, text=True, check=False)
            if cp.returncode == 0:
                backend = "asusctl"
            else:
                raise HwError(
                    f"permission denied writing {led['path']}/brightness and asusctl failed; "
                    "run `sudo awnix hw apply --auto`"
                ) from None
        elif is_real_root and shutil.which("brightnessctl"):
            cp = subprocess.run(
                ["brightnessctl", "--device", led["name"], "set", str(target)],
                capture_output=True,
                text=True,
                check=False,
            )
            if cp.returncode == 0:
                backend = "brightnessctl"
            else:
                raise HwError(
                    f"permission denied writing {led['path']}/brightness; "
                    "run `sudo awnix hw apply --auto`"
                ) from None
        else:
            raise HwError(
                f"permission denied writing {led['path']}/brightness; "
                "run `sudo awnix hw apply --auto`"
            ) from None

    out = {
        "device": led["name"],
        "backend": backend,
        "before": cur,
        "after": target,
        "max_brightness": mx,
        "step": step,
    }
    if args.json:
        print(json.dumps(out, indent=2))
    else:
        print(f"{led['name']}: {cur} -> {target} / {mx} ({backend})")
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    sysroot = Path(args.sysroot)
    facts = probe_hardware(sysroot)
    checks: list[dict[str, Any]] = []
    rec_id = facts.get("recommended_profile")
    applied = facts.get("applied") or {}
    loaded_mods = _probe_loaded_modules(sysroot)

    # HWD001: profile match and applied state
    if rec_id:
        is_applied = applied.get("profile_id") == rec_id
        checks.append(
            {
                "id": "HWD001",
                "ok": is_applied,
                "detail": (
                    f"profile {rec_id} applied"
                    if is_applied
                    else f"matched profile {rec_id} is not applied yet"
                ),
                "next": "" if is_applied else f"sudo awnix hw apply {rec_id}",
            }
        )
    else:
        checks.append(
            {
                "id": "HWD001",
                "ok": True,
                "detail": "no OEM-specific profile required for detected hardware",
                "next": "",
            }
        )

    # HWD002: keyboard backlight sysfs & ASUS asusd
    leds = facts["kbd_leds"]
    is_asus = rec_id == "asus-laptop" or "asus" in (facts["dmi"].get("sys_vendor", "").lower())
    if leds:
        all_writable = all(x["writable"] for x in leds)
        checks.append(
            {
                "id": "HWD002",
                "ok": all_writable,
                "detail": (
                    f"{len(leds)} keyboard backlight LED(s) writable"
                    if all_writable
                    else "keyboard backlight LED exists but is not writable by desktop user"
                ),
                "next": "" if all_writable else "sudo awnix hw apply --auto",
            }
        )
    elif is_asus:
        checks.append(
            {
                "id": "HWD002",
                "ok": False,
                "detail": "ASUS laptop detected with no /sys/class/leds/*kbd* exposed (needs hid_asus/asus_wmi + asusd)",
                "next": "awnix hw package asus-laptop",
            }
        )
    else:
        checks.append(
            {
                "id": "HWD002",
                "ok": True,
                "detail": "no keyboard backlight LED detected",
                "next": "",
            }
        )

    # HWD003: touchscreen driver readiness
    touch_inputs = facts["inputs"]["touchscreens"]
    touch_bus = [
        b
        for b in facts["bus_devices"]
        if any(
            p in f"{b.get('device', '')} {b.get('name', '')}".upper()
            for p in ("ELAN", "GDIX", "WCOM", "FTS", "SYNA", "ATML", "MSSL")
        )
    ]
    touch_mods = {"hid_multitouch", "i2c_hid_acpi", "elants_i2c", "goodix_ts", "intel_thc", "wacom"}
    if touch_inputs:
        checks.append(
            {
                "id": "HWD003",
                "ok": True,
                "detail": f"{len(touch_inputs)} touchscreen input device(s) active ({touch_inputs[0]['name']})",
                "next": "",
            }
        )
    elif touch_bus:
        loaded_touch = sorted(touch_mods & loaded_mods)
        checks.append(
            {
                "id": "HWD003",
                "ok": False,
                "detail": (
                    f"touch bus device {touch_bus[0]['device']} found but no touchscreen input handler "
                    f"(loaded touch modules: {', '.join(loaded_touch) or 'none'})"
                ),
                "next": f"sudo awnix hw apply {rec_id or 'generic-touch-laptop'}",
            }
        )
    else:
        checks.append(
            {
                "id": "HWD003",
                "ok": True,
                "detail": "no unbound touchscreen controller detected",
                "next": "",
            }
        )

    # HWD004: USB autosuspend audit
    suspects = facts["autosuspend_suspects"]
    checks.append(
        {
            "id": "HWD004",
            "ok": not suspects,
            "detail": (
                "no OEM/HID/touchscreen USB device in power/control=auto"
                if not suspects
                else f"{len(suspects)} USB HID/OEM device(s) have power/control=auto: "
                + ", ".join(s["id"] for s in suspects[:4])
            ),
            "next": "" if not suspects else f"sudo awnix hw apply {rec_id or 'generic-touch-laptop'}",
        }
    )

    # HWD005: ASUS daemon package check
    if is_asus:
        has_asusd = facts["tools"]["asusd"]
        checks.append(
            {
                "id": "HWD005",
                "ok": has_asusd,
                "detail": (
                    "asusd.service installed for ASUS N-Key RGB/backlight control"
                    if has_asusd
                    else "asusd.service not installed in base image (COPR lukenukem/asus-linux)"
                ),
                "next": "" if has_asusd else "awnix hw package asus-laptop",
            }
        )

    # HWD006: Hyprland touchdevice configuration
    hypr_candidates = [
        _sysroot_path(sysroot, "/usr/share/awnix/desktop/hyprland.conf"),
        _sysroot_path(sysroot, f"{HYPR_HW_DIR}/{rec_id}-hyprland.conf") if rec_id else Path("/nonexistent"),
    ]
    touch_cfg = any("touchdevice" in _read_text(p) for p in hypr_candidates if p.is_file())
    checks.append(
        {
            "id": "HWD006",
            "ok": touch_cfg or not (touch_inputs or touch_bus),
            "detail": (
                "Hyprland touchdevice block configured"
                if touch_cfg
                else "Hyprland touchdevice block not configured"
            ),
            "next": "" if touch_cfg else f"sudo awnix hw apply {rec_id or 'generic-touch-laptop'}",
        }
    )

    failed = [c for c in checks if not c["ok"]]
    verdict = "ok" if not failed else "action-needed"
    next_action = next((c["next"] for c in failed if c["next"]), "")
    report = {
        "verdict": verdict,
        "recommended_profile": rec_id,
        "next_action": next_action,
        "checks": checks,
    }
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print(f"awnix hw doctor: {verdict}")
        for c in checks:
            mark = "OK  " if c["ok"] else "WARN"
            print(f"  [{mark}] {c['id']}: {c['detail']}")
        if next_action:
            print(f"Next action: {next_action}")
    return 0 if not failed else 1


# ── offline self-test ──────────────────────────────────────────────────────────────


def _write_mock_asus_sysroot(root: Path) -> None:
    dmi = root / "sys/class/dmi/id"
    dmi.mkdir(parents=True, exist_ok=True)
    (dmi / "sys_vendor").write_text("ASUSTeK COMPUTER INC.\n", encoding="utf-8")
    (dmi / "product_name").write_text("Zenbook 14 OLED UX3405MA\n", encoding="utf-8")
    (dmi / "product_family").write_text("Zenbook\n", encoding="utf-8")
    (dmi / "board_name").write_text("UX3405MA\n", encoding="utf-8")

    # ASUS keyboard backlight LED with max_brightness=3 (the 10% truncation trap)
    led = root / "sys/class/leds/asus::kbd_backlight"
    led.mkdir(parents=True, exist_ok=True)
    (led / "brightness").write_text("0\n", encoding="utf-8")
    (led / "max_brightness").write_text("3\n", encoding="utf-8")

    # USB devices: ASUS N-Key keyboard + ELAN touchscreen, both stuck in power/control=auto
    for bus_id, vid, pid, name, cls in (
        ("1-3", "0b05", "19b6", "N-KEY Device", "00"),
        ("1-4", "04f3", "2f11", "ELAN Touchscreen", "00"),
    ):
        u = root / "sys/bus/usb/devices" / bus_id
        (u / "power").mkdir(parents=True, exist_ok=True)
        (u / "idVendor").write_text(vid + "\n", encoding="utf-8")
        (u / "idProduct").write_text(pid + "\n", encoding="utf-8")
        (u / "product").write_text(name + "\n", encoding="utf-8")
        (u / "bDeviceClass").write_text(cls + "\n", encoding="utf-8")
        (u / "power/control").write_text("auto\n", encoding="utf-8")

    # I2C touchscreen controller
    i2c = root / "sys/bus/i2c/devices/i2c-ELAN9008:00"
    i2c.mkdir(parents=True, exist_ok=True)
    (i2c / "name").write_text("ELAN9008:00\n", encoding="utf-8")
    (i2c / "modalias").write_text("acpi:ELAN9008:PNP0C50:\n", encoding="utf-8")

    # /proc/modules + /proc/bus/input/devices
    proc = root / "proc"
    (proc / "bus/input").mkdir(parents=True, exist_ok=True)
    (proc / "modules").write_text("asus_wmi 65536 1 asus_nb_wmi, Live 0x0\n", encoding="utf-8")
    (proc / "bus/input/devices").write_text(
        'I: Bus=0018 Vendor=04f3 Product=2f11 Version=0100\n'
        'N: Name="ELAN9008:00 04F3:2F11 Touchscreen"\n'
        'H: Handlers=event7\n'
        'B: PROP=2\n'
        'B: ABS=260800000000003\n',
        encoding="utf-8",
    )


def run_self_test() -> int:
    with tempfile.TemporaryDirectory(prefix="awnix-hw-selftest-") as td:
        root = Path(td)
        _write_mock_asus_sysroot(root)
        # Ensure profiles load even when run from build or installed location
        profiles = load_profiles(root)
        assert "asus-laptop" in profiles, f"asus-laptop profile missing (found {sorted(profiles)})"
        assert "framework-16" in profiles, "framework-16 profile missing"
        assert "generic-touch-laptop" in profiles, "generic-touch-laptop profile missing"

        facts = probe_hardware(root)
        assert facts["recommended_profile"] == "asus-laptop", facts["recommended_profile"]
        assert len(facts["autosuspend_suspects"]) == 2, facts["autosuspend_suspects"]
        assert len(facts["inputs"]["touchscreens"]) == 1, facts["inputs"]

        # Doctor before apply must report action-needed (exit 1)
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_doc_before = cmd_doctor(argparse.Namespace(sysroot=str(root), json=True))
        assert rc_doc_before == 1, f"expected doctor exit 1 before apply, got {rc_doc_before}"
        doc_before = json.loads(buf.getvalue())
        assert doc_before["verdict"] == "action-needed"

        # Apply auto onto temp sysroot
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_apply = cmd_apply(
                argparse.Namespace(
                    profile=None, auto=True, dry_run=False, no_reload=True, sysroot=str(root), json=True
                )
            )
        assert rc_apply == 0
        assert json.loads(buf.getvalue())["profile"] == "asus-laptop"
        assert (root / "etc/udev/rules.d/91-awnix-hw-asus-laptop.rules").is_file()
        assert (root / "etc/modules-load.d/90-awnix-hw-asus-laptop.conf").is_file()
        assert (root / "etc/awnix/hw/asus-laptop-hyprland.conf").is_file()
        assert (root / "sys/bus/usb/devices/1-3/power/control").read_text(encoding="utf-8").strip() == "on"
        assert (root / "sys/bus/usb/devices/1-4/power/control").read_text(encoding="utf-8").strip() == "on"
        assert (root / "sys/class/leds/asus::kbd_backlight/brightness").read_text(encoding="utf-8").strip() == "1"

        # Keyboard backlight stepping on max_brightness=3 (1 -> 2 -> 3 -> 2)
        for act, want in (("up", "2"), ("up", "3"), ("down", "2")):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc_k = cmd_kbd(
                    argparse.Namespace(action=act, level=None, device=None, sysroot=str(root), json=True)
                )
            assert rc_k == 0
            got = (root / "sys/class/leds/asus::kbd_backlight/brightness").read_text(encoding="utf-8").strip()
            assert got == want, f"kbd {act}: got {got}, want {want}"

        # Package bootc Containerfile + verified SHA-256 manifest
        pack_dir = root / "pack-out"
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            rc_pkg = cmd_package(
                argparse.Namespace(
                    profile="asus-laptop",
                    auto=False,
                    base=DEFAULT_BASE_IMAGE,
                    out=str(pack_dir),
                    tag="localhost/awnix-hypr-asus-laptop:test",
                    extra_rpm=["powertop"],
                    extra_module=[],
                    sysroot=str(root),
                    json=True,
                )
            )
        assert rc_pkg == 0
        cf = (pack_dir / "Containerfile").read_text(encoding="utf-8")
        assert "lukenukem/asus-linux" in cf
        assert "asusctl" in cf
        assert "powertop" in cf
        assert "dracut --no-hostonly" in cf
        assert "91-awnix-hw-asus-laptop.rules" in cf
        manifest = json.loads((pack_dir / "manifest.json").read_text(encoding="utf-8"))
        for rel, want_sha in manifest["files"].items():
            got_sha = _sha256_bytes((pack_dir / rel).read_bytes())
            assert got_sha == want_sha, f"sha mismatch for {rel}"

    print("awnix-hw self-test: PASS")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="awnix hw",
        description="OEM hardware driver profiler, live applier, and bootc layer packager.",
    )
    p.add_argument("--list-verbs", action="store_true", help="Print supported subcommands and exit.")
    p.add_argument("--self-test", action="store_true", help="Run offline self-test suite and exit.")
    sub = p.add_subparsers(dest="verb")

    default_sysroot = os.environ.get("AWNIX_HW_SYSROOT", "/")

    p_list = sub.add_parser("list", help="List available OEM hardware driver profiles.")
    p_list.add_argument("--sysroot", default=default_sysroot, help=argparse.SUPPRESS)
    p_list.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_probe = sub.add_parser("probe", help="Inspect DMI, USB/I2C/SPI buses, LEDs, and touch inputs.")
    p_probe.add_argument("--sysroot", default=default_sysroot, help="Inspect an alternate sysroot.")
    p_probe.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_apply = sub.add_parser("apply", help="Apply an OEM hardware profile live on this machine.")
    p_apply.add_argument("profile", nargs="?", default=None, help="Profile ID (or omit with --auto).")
    p_apply.add_argument("--auto", action="store_true", help="Auto-select best matching profile.")
    p_apply.add_argument("--dry-run", action="store_true", help="Preview files and changes only.")
    p_apply.add_argument("--no-reload", action="store_true", help="Write files without reloading udev/modules.")
    p_apply.add_argument("--sysroot", default=default_sysroot, help="Target an alternate sysroot.")
    p_apply.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_pkg = sub.add_parser("package", help="Package a reproducible bootc Containerfile + SHA-256 driver pack.")
    p_pkg.add_argument("profile", nargs="?", default=None, help="Profile ID (or omit with --auto).")
    p_pkg.add_argument("--auto", action="store_true", help="Auto-select best matching profile.")
    p_pkg.add_argument("--base", default=DEFAULT_BASE_IMAGE, help="Base bootc image reference.")
    p_pkg.add_argument("--out", default="", help="Output directory for Containerfile and driver pack.")
    p_pkg.add_argument("--tag", default="", help="Target image tag for generated build command.")
    p_pkg.add_argument("--extra-rpm", action="append", default=[], help="Extra RPM package to include.")
    p_pkg.add_argument("--extra-module", action="append", default=[], help="Extra kernel module to load/initramfs.")
    p_pkg.add_argument("--sysroot", default=default_sysroot, help="Inspect an alternate sysroot.")
    p_pkg.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_doc = sub.add_parser("doctor", help="Audit keyboard backlight, touchscreen, and USB autosuspend health.")
    p_doc.add_argument("--sysroot", default=default_sysroot, help="Inspect an alternate sysroot.")
    p_doc.add_argument("--json", action="store_true", help="Emit JSON output.")

    p_kbd = sub.add_parser("kbd", help="Inspect or step keyboard backlight safely (including max_brightness=3 & ASUS HIDRAW).")
    p_kbd.add_argument("action", nargs="?", default="status", choices=("status", "up", "down", "cycle", "set"))
    p_kbd.add_argument("level", nargs="?", type=int, default=None, help="Numeric level for `set`.")
    p_kbd.add_argument("--device", default="", help="Specific LED sysfs name.")
    p_kbd.add_argument("--sysroot", default=default_sysroot, help="Inspect an alternate sysroot.")
    p_kbd.add_argument("--json", action="store_true", help="Emit JSON output.")

    return p


def main(argv: list[str] | None = None) -> int:
    args_in = sys.argv[1:] if argv is None else list(argv)
    if "--list-verbs" in args_in:
        for v in VERBS:
            print(v)
        return 0
    if "--self-test" in args_in:
        return run_self_test()

    parser = build_parser()
    args = parser.parse_args(args_in)
    if not args.verb:
        parser.print_help()
        return 2

    dispatch = {
        "list": cmd_list,
        "probe": cmd_probe,
        "apply": cmd_apply,
        "package": cmd_package,
        "doctor": cmd_doctor,
        "kbd": cmd_kbd,
    }
    try:
        return dispatch[args.verb](args)
    except HwError as exc:
        print(f"awnix hw: {exc}", file=sys.stderr)
        return 1
    except JudgeError as exc:
        print(f"awnix hw: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
