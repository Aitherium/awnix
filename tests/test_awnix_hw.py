"""Tests for .DEPLOYMENT/standalone/bootc/awnix-hw.py (OEM hardware driver packager)."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest

def _find_repo_root() -> Path:
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".DEPLOYMENT" / "standalone" / "bootc" / "awnix-hw.py").is_file():
            return parent
    return here.parents[3]


REPO_ROOT = _find_repo_root()
BOOTC_DIR = REPO_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"
AWNIX_HW = BOOTC_DIR / "awnix-hw.py"


def _run_hw(args: list[str], *, env_extra: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    import os

    env = dict(os.environ)
    env["AWNIX_HW_PROFILES_DIR"] = str(BOOTC_DIR / "hw-profiles")
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, str(AWNIX_HW), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        check=False,
    )


def _seed_asus_sysroot(root: Path, *, with_asusd: bool = False) -> None:
    dmi = root / "sys/class/dmi/id"
    dmi.mkdir(parents=True, exist_ok=True)
    (dmi / "sys_vendor").write_text("ASUSTeK COMPUTER INC.\n", encoding="utf-8")
    (dmi / "product_name").write_text("ROG Zephyrus G14 GA403UI\n", encoding="utf-8")
    (dmi / "product_family").write_text("ROG Zephyrus\n", encoding="utf-8")
    (dmi / "board_name").write_text("GA403UI\n", encoding="utf-8")

    led = root / "sys/class/leds/asus::kbd_backlight"
    led.mkdir(parents=True, exist_ok=True)
    (led / "brightness").write_text("0\n", encoding="utf-8")
    (led / "max_brightness").write_text("3\n", encoding="utf-8")

    for bus_id, vid, pid, name in (
        ("1-3", "0b05", "19b6", "N-KEY Device"),
        ("1-5", "04f3", "2f11", "ELAN Touchscreen"),
    ):
        u = root / "sys/bus/usb/devices" / bus_id
        (u / "power").mkdir(parents=True, exist_ok=True)
        (u / "idVendor").write_text(vid + "\n", encoding="utf-8")
        (u / "idProduct").write_text(pid + "\n", encoding="utf-8")
        (u / "product").write_text(name + "\n", encoding="utf-8")
        (u / "bDeviceClass").write_text("00\n", encoding="utf-8")
        (u / "power/control").write_text("auto\n", encoding="utf-8")

    i2c = root / "sys/bus/i2c/devices/i2c-ELAN9008:00"
    i2c.mkdir(parents=True, exist_ok=True)
    (i2c / "name").write_text("ELAN9008:00\n", encoding="utf-8")
    (i2c / "modalias").write_text("acpi:ELAN9008:PNP0C50:\n", encoding="utf-8")

    (root / "proc/bus/input").mkdir(parents=True, exist_ok=True)
    (root / "proc/modules").write_text("asus_wmi 65536 0 - Live 0x0\n", encoding="utf-8")
    (root / "proc/bus/input/devices").write_text(
        'I: Bus=0018 Vendor=04f3 Product=2f11 Version=0100\n'
        'N: Name="ELAN9008:00 04F3:2F11 Touchscreen"\n'
        'H: Handlers=event6\n'
        'B: PROP=2\n'
        'B: ABS=260800000000003\n',
        encoding="utf-8",
    )
    if with_asusd:
        unit_dir = root / "usr/lib/systemd/system"
        unit_dir.mkdir(parents=True, exist_ok=True)
        (unit_dir / "asusd.service").write_text("[Unit]\nDescription=ASUS daemon\n", encoding="utf-8")


def _seed_framework_sysroot(root: Path) -> None:
    dmi = root / "sys/class/dmi/id"
    dmi.mkdir(parents=True, exist_ok=True)
    (dmi / "sys_vendor").write_text("Framework\n", encoding="utf-8")
    (dmi / "product_name").write_text("Laptop 16 (AMD Ryzen 7040 Series)\n", encoding="utf-8")


def test_list_verbs_and_self_test() -> None:
    cp_verbs = _run_hw(["--list-verbs"])
    assert cp_verbs.returncode == 0, cp_verbs.stderr
    assert cp_verbs.stdout.strip().splitlines() == ["list", "probe", "apply", "package", "doctor", "kbd"]

    cp_self = _run_hw(["--self-test"])
    assert cp_self.returncode == 0, cp_self.stderr
    assert "PASS" in cp_self.stdout


def test_list_profiles_and_local_override(tmp_path: Path) -> None:
    cp = _run_hw(["list", "--json"])
    assert cp.returncode == 0, cp.stderr
    data = json.loads(cp.stdout)
    ids = {p["id"] for p in data["profiles"]}
    assert {"asus-laptop", "framework-16", "generic-touch-laptop"}.issubset(ids)

    # Local override under /etc/awnix/hw-profiles wins precedence when AWNIX_HW_PROFILES_DIR unset
    (tmp_path / "usr/share/awnix/hw-profiles").mkdir(parents=True)
    (tmp_path / "etc/awnix/hw-profiles").mkdir(parents=True)
    for src in (BOOTC_DIR / "hw-profiles").glob("*.json"):
        (tmp_path / "usr/share/awnix/hw-profiles" / src.name).write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    override = json.loads((BOOTC_DIR / "hw-profiles/asus-laptop.json").read_text(encoding="utf-8"))
    override["name"] = "Custom ASUS Zenbook Override"
    (tmp_path / "etc/awnix/hw-profiles/asus-laptop.json").write_text(json.dumps(override), encoding="utf-8")

    cp2 = _run_hw(["list", "--sysroot", str(tmp_path), "--json"], env_extra={"AWNIX_HW_PROFILES_DIR": ""})
    assert cp2.returncode == 0, cp2.stderr
    by_id = {p["id"]: p for p in json.loads(cp2.stdout)["profiles"]}
    assert by_id["asus-laptop"]["name"] == "Custom ASUS Zenbook Override"


def test_probe_matches_asus_and_framework(tmp_path: Path) -> None:
    asus_root = tmp_path / "asus"
    _seed_asus_sysroot(asus_root)
    cp = _run_hw(["probe", "--sysroot", str(asus_root), "--json"])
    assert cp.returncode == 0, cp.stderr
    facts = json.loads(cp.stdout)
    assert facts["recommended_profile"] == "asus-laptop"
    assert len(facts["autosuspend_suspects"]) == 2
    assert len(facts["inputs"]["touchscreens"]) == 1
    assert facts["kbd_leds"][0]["small_range_step_bug_risk"] is True

    fw_root = tmp_path / "fw"
    _seed_framework_sysroot(fw_root)
    cp_fw = _run_hw(["probe", "--sysroot", str(fw_root), "--json"])
    assert cp_fw.returncode == 0, cp_fw.stderr
    assert json.loads(cp_fw.stdout)["recommended_profile"] == "framework-16"


def test_apply_dry_run_and_live_sysroot(tmp_path: Path) -> None:
    _seed_asus_sysroot(tmp_path)
    cp_dry = _run_hw(["apply", "--auto", "--dry-run", "--sysroot", str(tmp_path), "--json"])
    assert cp_dry.returncode == 0, cp_dry.stderr
    assert not (tmp_path / "etc/udev/rules.d/91-awnix-hw-asus-laptop.rules").exists()

    cp = _run_hw(["apply", "--auto", "--no-reload", "--sysroot", str(tmp_path), "--json"])
    assert cp.returncode == 0, cp.stderr
    res = json.loads(cp.stdout)
    assert res["profile"] == "asus-laptop"
    rules = (tmp_path / "etc/udev/rules.d/91-awnix-hw-asus-laptop.rules").read_text(encoding="utf-8")
    assert 'ATTR{idVendor}=="0b05"' in rules
    assert 'ATTR{idVendor}=="04f3"' in rules
    assert 'ID_INPUT_TOUCHSCREEN' in rules
    assert (tmp_path / "sys/bus/usb/devices/1-3/power/control").read_text(encoding="utf-8").strip() == "on"
    assert (tmp_path / "sys/bus/usb/devices/1-5/power/control").read_text(encoding="utf-8").strip() == "on"
    assert (tmp_path / "sys/class/leds/asus::kbd_backlight/brightness").read_text(encoding="utf-8").strip() == "1"
    assert (tmp_path / "etc/awnix/hw/applied.json").is_file()


def test_kbd_steps_small_and_large_max_brightness(tmp_path: Path) -> None:
    _seed_asus_sysroot(tmp_path)
    # max_brightness=3: exact +1 / -1 steps, never truncating 10% to 0
    for action, want in (("up", 1), ("up", 2), ("up", 3), ("up", 3), ("down", 2)):
        cp = _run_hw(["kbd", action, "--sysroot", str(tmp_path), "--json"])
        assert cp.returncode == 0, cp.stderr
        assert json.loads(cp.stdout)["after"] == want

    cp_set = _run_hw(["kbd", "set", "1", "--sysroot", str(tmp_path), "--json"])
    assert cp_set.returncode == 0, cp_set.stderr
    assert json.loads(cp_set.stdout)["after"] == 1

    # High-resolution LED (max_brightness=255): ~10% ceil step = 26
    hi = tmp_path / "hi"
    led = hi / "sys/class/leds/platform::kbd_backlight"
    led.mkdir(parents=True)
    (led / "brightness").write_text("0\n", encoding="utf-8")
    (led / "max_brightness").write_text("255\n", encoding="utf-8")
    cp_hi = _run_hw(["kbd", "up", "--sysroot", str(hi), "--json"])
    assert cp_hi.returncode == 0, cp_hi.stderr
    assert json.loads(cp_hi.stdout)["after"] == 26


def test_package_emits_verified_bootc_layer_and_rejects_bad_tokens(tmp_path: Path) -> None:
    out_dir = tmp_path / "pack"
    cp = _run_hw(
        [
            "package",
            "asus-laptop",
            "--base",
            "localhost/awnix-hypr-gpu:latest",
            "--out",
            str(out_dir),
            "--tag",
            "localhost/awnix-hypr-asus:v1",
            "--extra-rpm",
            "powertop",
            "--extra-module",
            "hid_sensor_hub",
            "--json",
        ]
    )
    assert cp.returncode == 0, cp.stderr
    cf = (out_dir / "Containerfile").read_text(encoding="utf-8")
    assert "FROM localhost/awnix-hypr-gpu:latest" in cf
    assert "dnf -y copr enable lukenukem/asus-linux" in cf
    assert "asusctl" in cf
    assert "powertop" in cf
    assert "dracut --no-hostonly" in cf
    assert "bootc container lint" in cf

    dracut_conf = (out_dir / "etc/dracut.conf.d/90-awnix-hw-asus-laptop.conf").read_text(encoding="utf-8")
    assert "hid_sensor_hub" in dracut_conf
    assert "intel_thc" in dracut_conf

    manifest = json.loads((out_dir / "manifest.json").read_text(encoding="utf-8"))
    for rel, expected_sha in manifest["files"].items():
        actual_sha = hashlib.sha256((out_dir / rel).read_bytes()).hexdigest()
        assert actual_sha == expected_sha, f"checksum mismatch on {rel}"

    # Shell injection rejected cleanly
    cp_bad = _run_hw(["package", "asus-laptop", "--base", "foo;rm -rf /", "--out", str(tmp_path / "bad")])
    assert cp_bad.returncode == 1


def test_doctor_transitions_from_action_needed_to_ok(tmp_path: Path) -> None:
    _seed_asus_sysroot(tmp_path, with_asusd=True)
    cp1 = _run_hw(["doctor", "--sysroot", str(tmp_path), "--json"])
    assert cp1.returncode == 1
    rep1 = json.loads(cp1.stdout)
    assert rep1["verdict"] == "action-needed"
    failed_ids = {c["id"] for c in rep1["checks"] if not c["ok"]}
    assert {"HWD001", "HWD004", "HWD006"}.issubset(failed_ids)

    cp_apply = _run_hw(["apply", "--auto", "--no-reload", "--sysroot", str(tmp_path), "--json"])
    assert cp_apply.returncode == 0

    cp2 = _run_hw(["doctor", "--sysroot", str(tmp_path), "--json"])
    assert cp2.returncode == 0, cp2.stdout
    rep2 = json.loads(cp2.stdout)
    assert rep2["verdict"] == "ok"


def test_dispatcher_discovers_and_execs_awnix_hw(tmp_path: Path) -> None:
    import os
    import shutil

    disp = BOOTC_DIR / "awnix-dispatch.sh"
    if not disp.is_file():
        pytest.skip("awnix-dispatch.sh not present in checkout")
    libexec = tmp_path / "libexec"
    bindir = tmp_path / "bin"
    libexec.mkdir()
    bindir.mkdir()
    target = libexec / "awnix-hw"
    src_text = AWNIX_HW.read_text(encoding="utf-8")
    if src_text.startswith("#!") and not Path(src_text.splitlines()[0][2:].strip().split()[0]).is_file():
        _, _, rest = src_text.partition("\n")
        src_text = f"#!{sys.executable}\n{rest}"
    target.write_text(src_text, encoding="utf-8")
    target.chmod(0o755)
    env = dict(
        os.environ,
        AWNIX_LIBEXEC=str(libexec),
        AWNIX_BINDIR=str(bindir),
        AWNIX_HW_PROFILES_DIR=str(BOOTC_DIR / "hw-profiles"),
    )
    cp_verbs = subprocess.run(["sh", str(disp), "--list-verbs"], capture_output=True, text=True, env=env, check=False)
    assert cp_verbs.returncode == 0, cp_verbs.stderr
    assert cp_verbs.stdout.strip().splitlines() == ["hw"]

    cp_list = subprocess.run(["sh", str(disp), "hw", "list", "--json"], capture_output=True, text=True, env=env, check=False)
    assert cp_list.returncode == 0, cp_list.stderr
    ids = {p["id"] for p in json.loads(cp_list.stdout)["profiles"]}
    assert "asus-laptop" in ids
    assert "asus-zenbook-duo" in ids


def test_zenbook_duo_profile_hidraw_and_intel_lpss_wake(tmp_path: Path) -> None:
    dmi = tmp_path / "sys/class/dmi/id"
    dmi.mkdir(parents=True, exist_ok=True)
    (dmi / "sys_vendor").write_text("ASUSTeK COMPUTER INC.\n", encoding="utf-8")
    (dmi / "product_name").write_text("ASUS Zenbook Duo UX8406CA\n", encoding="utf-8")
    (dmi / "product_family").write_text("Zenbook Duo\n", encoding="utf-8")

    # Magnetic keyboard 0b05:1bf2 with 0xFF31/0x5A hidraw feature descriptor
    hid = tmp_path / "sys/class/hidraw/hidraw4/device"
    hid.mkdir(parents=True, exist_ok=True)
    (hid / "uevent").write_text(
        "DRIVER=hid-generic\nHID_ID=0003:00000B05:00001BF2\nHID_NAME=ASUSTeK Computer Inc. ASUS Zenbook Duo Keyboard\n",
        encoding="utf-8",
    )
    (hid / "report_descriptor").write_bytes(b"\x06\x31\xff\x09\x76\xa1\x01\x85\x5a\x15\x00\x26\xff\x00\x75\x08\x95\x0f\xb1\x02\xc0")

    # Suspended Intel LPSS I2C PCI controller for ELAN9008/ELAN9009 touchscreens
    lpss = tmp_path / "sys/bus/pci/drivers/intel-lpss/0000:00:15.0/power"
    lpss.mkdir(parents=True, exist_ok=True)
    (lpss / "control").write_text("auto\n", encoding="utf-8")

    cp_probe = _run_hw(["probe", "--sysroot", str(tmp_path), "--json"])
    assert cp_probe.returncode == 0, cp_probe.stderr
    probe = json.loads(cp_probe.stdout)
    assert probe["recommended_profile"] == "asus-zenbook-duo"

    cp_apply = _run_hw(["apply", "--auto", "--no-reload", "--sysroot", str(tmp_path), "--json"])
    assert cp_apply.returncode == 0, cp_apply.stderr
    applied = json.loads(cp_apply.stdout)
    assert applied["profile"] == "asus-zenbook-duo"
    assert (lpss / "control").read_text(encoding="utf-8").strip() == "on"
    assert len(applied["pci_woken"]) == 1

    cp_kbd = _run_hw(["kbd", "status", "--sysroot", str(tmp_path), "--json"])
    assert cp_kbd.returncode == 0, cp_kbd.stderr
    kbd = json.loads(cp_kbd.stdout)
    assert len(kbd["hidraw"]) == 1
    assert kbd["hidraw"][0]["usb_id"] == "0b05:1bf2"

    cp_pkg = _run_hw(["package", "asus-zenbook-duo", "--out", str(tmp_path / "pack"), "--json"])
    assert cp_pkg.returncode == 0, cp_pkg.stderr
    pkg = json.loads(cp_pkg.stdout)
    assert "alsa-sof-firmware" in pkg["manifest"]["rpms"]
