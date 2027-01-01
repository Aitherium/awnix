"""Contract & smoke tests for the awnix PowerShell 7 + AitherZero + Sovereign SRE layer."""

from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

AWNIX_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = AWNIX_ROOT.parent
BOOTC_DIR = REPO_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"
BOOTC_SRE_DIR = BOOTC_DIR / "sre"
LAYER_SRE_CF = BOOTC_DIR / "Containerfile.awnix-layer-sre"
BASE_AWNIX_CF = BOOTC_DIR / "Containerfile.awnix"

PARITY_FILES = (
    ("awnix/files/usr/share/awnix/sre-wheels.txt", "sre-wheels.txt"),
    ("awnix/files/usr/share/awnix/sre-manifest.json", "sre-manifest.json"),
    ("awnix/files/usr/share/awnix/sre-awrise-maintenance.json", "sre-awrise-maintenance.json"),
    ("awnix/files/usr/libexec/awnix/awnix-sre-verify", "awnix-sre-verify"),
    ("awnix/files/usr/lib/systemd/system/awnix-sre-observe.service", "awnix-sre-observe.service"),
)


def test_awnix_files_and_bootc_sre_exact_byte_parity() -> None:
    for awnix_rel, bootc_name in PARITY_FILES:
        src = REPO_ROOT / awnix_rel
        dst = BOOTC_SRE_DIR / bootc_name
        assert src.is_file(), f"missing {src}"
        assert dst.is_file(), f"missing {dst}"
        assert src.read_bytes() == dst.read_bytes(), f"byte drift between {src} and {dst}"
        assert b"\r" not in src.read_bytes(), f"CRLF detected in {src}"


def test_containerfile_layer_sre_contracts() -> None:
    text = LAYER_SRE_CF.read_text(encoding="utf-8")
    assert "\r" not in text
    assert not re.search(r"^\s*RUN\b.*<<-?\s*['\"]?[A-Za-z_]", text, re.M)
    # Multi-arch PowerShell 7.4.6 SHA-256 verification
    assert "PWSH_VERSION=7.4.6" in text
    assert "6f6015203c47806c5cc444c19d8ed019695e610fbd948154264bf9ca8e157561" in text
    assert "c0159b03e85f44ae1e7697818a011558da6c813d0aae848bf5ac13bf435d8624" in text
    # AitherZero 2.3.5 SHA-256 verification + import proof
    assert "AITHERZERO_VERSION=2.3.5" in text
    assert "3247a6fe923d15f38ec3720ee5eaac6daffdccc05ab1648bed1e1e27c7ae1d82" in text
    assert "Import-Module AitherZero -ErrorAction Stop" in text
    # Hash-pinned wheels + bootc lint + smoke tests
    assert "--require-hashes" in text
    assert "pwsh --version" in text
    assert "awpatch --help" in text
    assert "systemctl enable awnix-sre-observe.service" in text
    assert "/usr/libexec/awnix/awnix-sre-verify --self-test" in text
    assert "bootc container lint" in text
    assert 'com.aitheros.layer="awnix-layer-sre"' in text
    # All COPY sources exist in BOOTC_DIR
    for line in text.splitlines():
        if line.strip().startswith("COPY "):
            parts = [p for p in line.split()[1:] if not p.startswith("--")]
            for src in parts[:-1]:
                assert (BOOTC_DIR / src).is_file(), f"missing COPY source: {src}"


def test_base_containerfile_awnix_has_sha256_pins_and_sre_unit() -> None:
    text = BASE_AWNIX_CF.read_text(encoding="utf-8")
    assert "bf5ebf66702561b42005295b1d00685cc90d98706ce23c53f10a3bd8ad550682" in text
    assert "c0159b03e85f44ae1e7697818a011558da6c813d0aae848bf5ac13bf435d8624" in text
    assert "3247a6fe923d15f38ec3720ee5eaac6daffdccc05ab1648bed1e1e27c7ae1d82" in text
    assert "COPY sre/awnix-sre-observe.service /usr/lib/systemd/system/awnix-sre-observe.service" in text
    assert "systemctl enable awnix-sre-observe.service" in text
    assert "/usr/libexec/awnix/awnix-sre-verify --self-test" in text


def test_sre_wheels_manifest_unit_and_awrise_policy() -> None:
    wheels = (BOOTC_SRE_DIR / "sre-wheels.txt").read_text(encoding="utf-8")
    for pkg in ("awpatch==0.2.0", "awstorage==0.10.7", "awrecover==0.3.2", "awrise==0.6.5"):
        assert pkg in wheels
    assert wheels.count("--hash=sha256:") == 4

    manifest = json.loads((BOOTC_SRE_DIR / "sre-manifest.json").read_text(encoding="utf-8"))
    brick_names = {b["name"] for b in manifest["sre_bricks"]}
    assert {
        "awpatch",
        "awstorage",
        "awrecover",
        "awrise",
        "awlog",
        "awsvc",
        "awnetdiag",
        "awcert",
        "awdrift",
    }.issubset(brick_names)

    unit = (BOOTC_SRE_DIR / "awnix-sre-observe.service").read_text(encoding="utf-8")
    assert "After=local-fs.target" in unit
    assert "Before=network-online.target" in unit
    assert "Type=oneshot" in unit
    assert "DefaultDependencies=no" not in unit
    assert "Before=sysinit.target" not in unit
    assert "ExecStart=/usr/libexec/awnix/awnix-sre-verify" in unit

    cfg = json.loads((BOOTC_SRE_DIR / "sre-awrise-maintenance.json").read_text(encoding="utf-8"))
    assert cfg["loopback_only"] is True
    assert cfg["policy"]["apply"] is False
    assert cfg["policy"]["dry_run_default"] is True
    assert cfg["policy"]["require_prod_approval_card"] is True
    for url in cfg["endpoints"].values():
        assert url.startswith("http://127.0.0.1:")


def test_awnix_sre_verify_self_test() -> None:
    verifier = BOOTC_SRE_DIR / "awnix-sre-verify"
    proc = subprocess.run(
        [sys.executable, str(verifier), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "SELF-TEST PASS" in proc.stdout
