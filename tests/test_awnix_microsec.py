"""Unit and image-contract tests for Awzeal MicroSec baked into awnix."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import pytest

AWNIX_ROOT = Path(__file__).resolve().parents[1]
CONTAINERFILE = AWNIX_ROOT / "Containerfile"
MICROSEC_C = AWNIX_ROOT / "files/usr/share/awzeal-microsec/awzeal_microsec.c"
AARCH64_ENTRY_C = AWNIX_ROOT / "files/usr/share/awzeal-microsec/awzeal_microsec_aarch64_entry.c"
WHEELS_TXT = AWNIX_ROOT / "files/usr/share/awnix/microsec-wheels.txt"
VERIFY_SCRIPT = AWNIX_ROOT / "files/usr/libexec/awnix/awnix-microsec-verify"
SERVICE_UNIT = AWNIX_ROOT / "files/usr/lib/systemd/system/awnix-microsec-verify.service"
MAN_PAGE = AWNIX_ROOT / "files/usr/share/man/man8/awnix-microsec.8"
DOC_MD = AWNIX_ROOT / "docs/microsec.md"

EXPECTED_MICROSEC_C_SHA256 = (
    "0db70ee08a8e4d7dd14f8cfc8bd79f34e18df020d08d1712ef2de7ec88fb2c4a"
)


def _is_zero_libc_elf64(path: Path) -> bool:
    raw = path.read_bytes()
    if len(raw) < 64 or raw[:4] != b"\x7fELF" or raw[4] != 2:
        return False
    e_phoff = struct.unpack_from("<Q", raw, 32)[0]
    e_phentsize = struct.unpack_from("<H", raw, 54)[0]
    e_phnum = struct.unpack_from("<H", raw, 56)[0]
    types = [
        struct.unpack_from("<I", raw, e_phoff + i * e_phentsize)[0]
        for i in range(e_phnum)
    ]
    return 2 not in types and 3 not in types


def test_microsec_source_exact_canonical_copy() -> None:
    assert MICROSEC_C.is_file()
    raw = MICROSEC_C.read_bytes()
    assert len(raw) == 29202
    assert hashlib.sha256(raw).hexdigest() == EXPECTED_MICROSEC_C_SHA256
    assert AARCH64_ENTRY_C.is_file()
    assert "svc #0" in AARCH64_ENTRY_C.read_text(encoding="utf-8")

    # When run inside the monorepo, verify exact byte equality with the canonical source.
    monorepo_src = (
        AWNIX_ROOT.parent
        / "AitherOS/lib/threat_intel_feed/microsec/awzeal_microsec.c"
    )
    if monorepo_src.is_file():
        assert raw == monorepo_src.read_bytes()


def test_containerfile_bakes_microsec_awpatch_and_unit() -> None:
    text = CONTAINERFILE.read_text(encoding="utf-8")
    assert "files/usr/share/awzeal-microsec/awzeal_microsec.c" in text
    assert "/usr/local/bin/awzeal-microsec" in text
    assert "amd64|x86_64)" in text
    assert "arm64|aarch64)" in text
    assert "-ffreestanding" in text and "-nostdlib" in text and "-static" in text
    assert "files/usr/share/awnix/microsec-wheels.txt" in text
    assert "--require-hashes" in text
    assert 'python3 -c "import awpatch"' in text
    assert "files/usr/libexec/awnix/awnix-microsec-verify" in text
    assert "files/usr/lib/systemd/system/awnix-microsec-verify.service" in text
    assert "files/usr/share/man/man8/awnix-microsec.8" in text
    assert "mkdir -p /etc/aither/microsec-rules" in text
    assert "systemctl enable awnix-microsec-verify.service" in text
    assert "systemctl is-enabled awnix-microsec-verify.service" in text
    assert "/usr/libexec/awnix/awnix-microsec-verify --self-test" in text


def test_microsec_wheels_pinned_with_sha256() -> None:
    text = WHEELS_TXT.read_text(encoding="utf-8")
    lines = [
        ln.strip()
        for ln in text.splitlines()
        if ln.strip() and not ln.strip().startswith("#")
    ]
    assert len(lines) == 1
    assert lines[0].startswith("awpatch @ https://")
    assert "--hash=sha256:" in lines[0]


def test_systemd_unit_ordering_and_boot_safety() -> None:
    unit = SERVICE_UNIT.read_text(encoding="utf-8")
    assert "\r" not in unit
    assert "After=local-fs.target" in unit
    assert "Before=network-online.target" in unit
    assert "Type=oneshot" in unit
    assert "RemainAfterExit=yes" in unit
    assert "RuntimeDirectory=awnix-microsec" in unit
    assert "ExecStart=/usr/libexec/awnix/awnix-microsec-verify" in unit
    assert "WantedBy=multi-user.target" in unit
    # Must obey ALP005/ALP007 boot deadlock rules: keep default dependencies.
    assert "DefaultDependencies=no" not in unit
    assert "Before=sysinit.target" not in unit


def test_man_page_and_docs_present_and_clean() -> None:
    man_text = MAN_PAGE.read_text(encoding="utf-8")
    assert "\r" not in man_text
    assert man_text.startswith(".TH AWNIX-MICROSEC 8")
    for sec in (".SH NAME", ".SH SYNOPSIS", ".SH DESCRIPTION", ".SH FILES", ".SH SEE ALSO"):
        assert sec in man_text

    doc_text = DOC_MD.read_text(encoding="utf-8")
    assert "\r" not in doc_text
    assert "/usr/local/bin/awzeal-microsec" in doc_text
    assert "awnix-microsec-verify.service" in doc_text
    # Must stay LIP004-clean in public awnix markdown.
    assert "/etc/aither/" not in doc_text
    assert "ghcr.io/aitherium" not in doc_text


def test_compile_zero_libc_and_verify_all_boot_states(tmp_path: Path) -> None:
    gcc = shutil.which("gcc")
    if not gcc:
        pytest.skip("gcc not available in test environment")

    compiled = tmp_path / "awzeal-microsec"
    arch = platform.machine().lower()
    if arch in ("x86_64", "amd64"):
        src_to_compile = MICROSEC_C
    elif arch in ("aarch64", "arm64"):
        combined = tmp_path / "awzeal_microsec_arm64.c"
        core_lines = []
        for line in MICROSEC_C.read_text(encoding="utf-8").splitlines(keepends=True):
            if line.startswith("#ifdef __wasm__"):
                break
            core_lines.append(line)
        combined.write_text(
            "".join(core_lines) + AARCH64_ENTRY_C.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
        src_to_compile = combined
    else:
        pytest.skip(f"unsupported arch: {arch}")

    cp = subprocess.run(
        [
            gcc,
            "-Os",
            "-ffreestanding",
            "-fno-builtin",
            "-nostdlib",
            "-static",
            "-ffunction-sections",
            "-fdata-sections",
            "-Wl,--gc-sections",
            "-Wl,--strip-all",
            "-Wl,--build-id=none",
            str(src_to_compile),
            "-o",
            str(compiled),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert cp.returncode == 0, cp.stderr
    os.chmod(compiled, 0o755)
    assert _is_zero_libc_elf64(compiled)

    # Probe binary directly
    probe = subprocess.run(
        [str(compiled)],
        input=(
            '{"id":"PYTEST-1","type":"advisory","cve":"CVE-2026-63305",'
            '"mitre":"T1059","ioc_ip":"203.0.113.77",'
            '"title":"Remote code execution /bin/sh curl bash reverse shell"}\n'
        ),
        capture_output=True,
        text=True,
        check=True,
    )
    verdict = json.loads(probe.stdout)
    assert verdict["severity"] == "CRITICAL"
    assert len(verdict["proof_sha256"]) == 64

    # Run verifier --self-test against freshly compiled zero-libc binary
    if shutil.which("awseal") is None:
        pytest.skip("awseal CLI not available in test environment")

    st = subprocess.run(
        [sys.executable, str(VERIFY_SCRIPT), "--binary", str(compiled), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert st.returncode == 0, st.stdout + st.stderr
    assert "SELF-TEST PASS" in st.stdout

    # Verify missing binary fails closed (exit 1, state=binary_missing)
    status_out = tmp_path / "missing-bin-status.json"
    mb = subprocess.run(
        [
            sys.executable,
            str(VERIFY_SCRIPT),
            "--binary",
            str(tmp_path / "does-not-exist"),
            "--rules-dir",
            str(tmp_path / "empty-rules"),
            "--status-file",
            str(status_out),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert mb.returncode == 1
    doc = json.loads(status_out.read_text(encoding="utf-8"))
    assert doc["ok"] is False
    assert doc["state"] == "binary_missing"
    assert doc["awseal_verified"] is False
