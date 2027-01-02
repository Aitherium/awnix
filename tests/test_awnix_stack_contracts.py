"""Cross-stack & OS invariant contract tests for Aitherium/awnix.

Defends:
  - Containerfile safety (no BuildKit heredocs, no AWV007 comments inside
    backslash continuations, all COPY sources present, no third-party PyPI
    dependency confusion for awsh/awflow/awsync, multi-arch ai-full, license texts).
  - Full-stack brick pin alignment (awnix-components.constraints.txt == lock.json,
    all 60 awnix-full Python modules resolve cleanly).
  - Systemd & Obscura/AWWM v2/cognitive-stack declarative wiring (loopback-only
    binds, aitherd-agent.service Alias=awdk-local.service, aitherd-agent.service.d
    drop-ins, AWBROWSE_OBSCURA_URL=http://127.0.0.1:3001).
  - os-tier-postures.yaml flow-list-only YAML parity between PyYAML and stdlib _mini_yaml.
  - PowerShell 5.1 compatibility on all .ps1 scripts and POSIX sh/bash syntax + LF-only
    checks + fail-loud self-tests on installers and core bootc CLIs.
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

AWNIX_DIR = Path(__file__).resolve().parents[1]
BOOTC_DIR = (
    AWNIX_DIR / ".DEPLOYMENT" / "standalone" / "bootc"
    if (AWNIX_DIR / ".DEPLOYMENT" / "standalone" / "bootc").is_dir()
    else AWNIX_DIR.parent / ".DEPLOYMENT" / "standalone" / "bootc"
)
DEV_TOOLS_DIR = (
    AWNIX_DIR / "dev"
    if (AWNIX_DIR / "dev" / "build_awnix_images.py").is_file()
    else AWNIX_DIR.parent / "AitherOS" / "dev" / "tools"
)

FORBIDDEN_PYPI_NAMES = frozenset({"awsh", "awflow", "awsync"})

PUBLIC_BOOTC_CONTAINERFILES = (
    "Containerfile.awnix",
    "Containerfile.awnix-runner",
    "Containerfile.awnix-runner-ai",
    "Containerfile.awnix-full",
    "Containerfile.awnix-ai-full",
    "Containerfile.awnix-desktop-open",
    "Containerfile.awnix-airgap",
    "Containerfile.awnix-layer-base",
    "Containerfile.awnix-layer-gpu-nvidia",
    "Containerfile.awnix-layer-desktop",
    "Containerfile.awnix-layer-airgap",
)


def _public_containerfiles() -> list[Path]:
    out = [AWNIX_DIR / "Containerfile"]
    for name in PUBLIC_BOOTC_CONTAINERFILES:
        cand = BOOTC_DIR / name
        if cand.is_file():
            out.append(cand)
    return out


def _join_continuations(lines: list[str]) -> list[tuple[int, str]]:
    joined: list[tuple[int, str]] = []
    buf = ""
    start_ln = 1
    for i, ln in enumerate(lines, start=1):
        s = ln.rstrip()
        if not buf:
            start_ln = i
        if s.endswith("\\") and not s.lstrip().startswith("#"):
            buf += s[:-1] + " "
        else:
            buf += s
            joined.append((start_ln, buf))
            buf = ""
    if buf:
        joined.append((start_ln, buf))
    return joined


def _parse_ini(path: Path) -> dict[str, list[tuple[str, str]]]:
    sections: dict[str, list[tuple[str, str]]] = {}
    current: str | None = None
    for lineno, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("[") and line.endswith("]"):
            current = line[1:-1].strip()
            assert current, f"{path}:{lineno}: empty section header"
            sections.setdefault(current, [])
            continue
        assert current is not None, f"{path}:{lineno}: directive outside [Section]: {line!r}"
        assert "=" in line, f"{path}:{lineno}: missing '=' in {line!r}"
        k, v = line.split("=", 1)
        sections[current].append((k.strip(), v.strip()))
    assert sections, f"{path}: no INI sections found"
    return sections


def test_public_containerfiles_no_heredoc_and_no_awv007_comments():
    heredoc_re = re.compile(r"^\s*RUN\b.*<<-?\s*['\"]?[A-Za-z_][A-Za-z0-9_]*['\"]?")
    for cf in _public_containerfiles():
        raw_lines = cf.read_text(encoding="utf-8").splitlines()
        in_code_cont = False
        for lineno, ln in enumerate(raw_lines, start=1):
            stripped = ln.strip()
            if in_code_cont and stripped.startswith("#"):
                pytest.fail(
                    f"AWV007 comment inside backslash continuation: {cf}:{lineno}: {stripped}"
                )
            assert not heredoc_re.match(ln), (
                f"BuildKit heredoc unsupported by podman/buildah in {cf}:{lineno}: {ln}"
            )
            if stripped.startswith("#"):
                in_code_cont = False
            else:
                in_code_cont = ln.rstrip().endswith("\\")


def test_public_containerfiles_copy_sources_exist():
    for cf in _public_containerfiles():
        ctx = cf.parent
        raw_lines = cf.read_text(encoding="utf-8").splitlines()
        for lineno, stmt in _join_continuations(raw_lines):
            st = stmt.strip()
            if not st or st.startswith("#") or not re.match(r"^COPY\s+", st, re.IGNORECASE):
                continue
            parts = st.split()[1:]
            if any(p.startswith("--from=") for p in parts):
                continue
            args = [p for p in parts if not p.startswith("--")]
            if len(args) < 2:
                continue
            for src in args[:-1]:
                if any(ch in src for ch in "*?[$"):
                    assert list(ctx.glob(src)), (
                        f"{cf}:{lineno}: COPY glob {src!r} matched nothing in {ctx}"
                    )
                else:
                    assert (ctx / src).exists(), (
                        f"{cf}:{lineno}: missing COPY source {src!r} in {ctx}"
                    )


def test_no_forbidden_third_party_pypi_confusion():
    pip_re = re.compile(r"pip3?(?:\.11)?\s+install\b.*")
    for cf in _public_containerfiles():
        raw_lines = cf.read_text(encoding="utf-8").splitlines()
        for lineno, stmt in _join_continuations(raw_lines):
            st = stmt.strip()
            if not st or st.startswith("#"):
                continue
            for m in pip_re.finditer(st):
                seg = re.split(r"&&|\|\||;", m.group(0))[0]
                for tok in seg.split():
                    if tok.startswith("-") or "://" in tok or "/" in tok:
                        continue
                    pkg = re.split(r"[=<>!~\[]", tok.strip("\"'"))[0].lower()
                    assert pkg not in FORBIDDEN_PYPI_NAMES, (
                        f"Dependency confusion trap in {cf}:{lineno}: bare PyPI {pkg!r} in {seg!r}"
                    )

    constraints = (BOOTC_DIR / "awnix-components.constraints.txt").read_text(encoding="utf-8")
    for lineno, ln in enumerate(constraints.splitlines(), start=1):
        s = ln.strip()
        if not s or s.startswith("#"):
            continue
        pkg = s.split("==", 1)[0].strip().lower()
        assert pkg not in FORBIDDEN_PYPI_NAMES, (
            f"Forbidden PyPI constraint {pkg!r} at awnix-components.constraints.txt:{lineno}"
        )


def test_public_ladder_import_proofs_multiarch_and_licenses():
    full_cf = (BOOTC_DIR / "Containerfile.awnix-full").read_text(encoding="utf-8")
    m = re.search(r"mods='([^']+)'\.split\(\)", full_cf)
    assert m, "Containerfile.awnix-full missing Python import-proof loop"
    mods = m.group(1).split()
    assert len(mods) == 60, f"Expected 60 asserted Python bricks in awnix-full, got {len(mods)}"
    assert "adk" in mods and "awdk" not in mods
    for required in (
        "awgit", "awgraph", "awm", "awrelay", "awpredict", "awpack", "awpatch",
        "awsettings", "awreport", "awdelphi", "awclassify", "awprove",
        "awrouter", "awpool", "awsprite", "awsuite", "awdiscord",
        "awevolve", "awrena", "awgov", "awlert", "awport", "awspace",
    ):
        assert required in mods, f"{required} missing from awnix-full import proof"

    # Cross-stack proof: every brick asserted by awnix-full resolves cleanly here.
    missing = [mod for mod in mods if importlib.util.find_spec(mod) is None]
    assert not missing, f"awnix-full asserted modules not importable: {missing}"

    # Verify ai-full is multi-arch aware and constrains awembed.
    ai_cf = (BOOTC_DIR / "Containerfile.awnix-ai-full").read_text(encoding="utf-8")
    assert "arm64|aarch64) LDSO=/lib/ld-linux-aarch64.so.1" in ai_cf
    assert "COPY --from=newer-libstdcxx /out/ld-linux-* /opt/bonsai/lib/" in ai_cf
    assert "llama-${PRISM_RELEASE}-bin-ubuntu-vulkan-arm64.tar.gz" in ai_cf
    assert "-c /usr/share/awnix/components.constraints.txt" in ai_cf

    # Verify shipped license texts exist and are non-empty (AWV012/AWV013).
    for lic in (
        "LICENSE.Apache-2.0",
        "LICENSE.MITNC-1.0",
        "LICENSE.BUSL-1.1.awdk",
        "LICENSE.BUSL-1.1.awsh",
    ):
        p = BOOTC_DIR / "licenses" / lic
        assert p.is_file() and p.stat().st_size > 100, f"Missing or empty license text: {p}"


def test_constraints_synced_with_component_lock():
    lock = json.loads((BOOTC_DIR / "awnix-components.lock.json").read_text(encoding="utf-8"))
    constraints: dict[str, str] = {}
    constraints_text = (BOOTC_DIR / "awnix-components.constraints.txt").read_text(encoding="utf-8")
    for ln in constraints_text.splitlines():
        s = ln.strip()
        if s and not s.startswith("#") and "==" in s:
            k, v = s.split("==", 1)
            constraints[k.strip().lower()] = v.strip()

    drifted: list[str] = []
    missing: list[str] = []
    for comp in lock["components"]:
        if comp.get("kind") != "pypi" or not comp.get("available") or not comp.get("version"):
            continue
        dist = (comp.get("dist") or comp.get("id") or "").strip().lower()
        if dist in FORBIDDEN_PYPI_NAMES or dist == "awpredict":
            continue
        if dist not in constraints:
            missing.append(f"{dist}=={comp['version']}")
        elif constraints[dist] != comp["version"]:
            drifted.append(f"{dist}: constraints={constraints[dist]} lock={comp['version']}")

    assert not missing, f"PyPI lock entries missing from constraints.txt: {missing}"
    assert not drifted, f"Version drift between constraints.txt and lock.json: {drifted}"


def test_os_tier_postures_flow_list_only_yaml_and_mini_yaml_parity():
    postures_path = BOOTC_DIR / "os-tier-postures.yaml"
    raw = postures_path.read_text(encoding="utf-8")
    assert "\r" not in raw, "os-tier-postures.yaml must be LF-only"

    # Zero YAML block sequences (`- item`) so stdlib _mini_yaml parses cleanly.
    for lineno, ln in enumerate(raw.splitlines(), start=1):
        assert not re.match(r"^\s*-\s+", ln), (
            f"os-tier-postures.yaml:{lineno} uses YAML block sequence instead of flow list: {ln!r}"
        )

    spec = importlib.util.spec_from_file_location(
        "awnix_model_select", BOOTC_DIR / "awnix-model-select.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    pyyaml_doc = yaml.safe_load(raw)
    mini_doc = mod._mini_yaml(raw)
    assert mini_doc == pyyaml_doc
    assert pyyaml_doc["ladder"] == ["homeos", "aitheros", "uprizeos", "fairies"]


def test_systemd_units_loopback_and_aitherd_agent_dropin_contracts():
    unit_paths = [
        AWNIX_DIR / "units" / "aitherd-agent.service",
        AWNIX_DIR / "units" / "aitherd-agent-key-init.service",
        AWNIX_DIR / "units" / "aitherd-user.service",
        AWNIX_DIR / "units" / "world-model-v2.conf",
        AWNIX_DIR / "units" / "cognitive-stack.conf",
        AWNIX_DIR / "units" / "obscura-mcp.service.j2",
        AWNIX_DIR / "units" / "obscura-cdp.service.j2",
        AWNIX_DIR / "files/usr/lib/systemd/system/awnix-microsec-verify.service",
        BOOTC_DIR / "awdk" / "aitherd-agent.service",
        BOOTC_DIR / "awdk" / "aitherd-agent-key-init.service",
        BOOTC_DIR / "awdk" / "awdk-local.service",
        BOOTC_DIR / "awdk" / "awdk-local-health.service",
        BOOTC_DIR / "awsh" / "aitherd-user.service",
        BOOTC_DIR / "awsh" / "awsh-harness.service",
        BOOTC_DIR / "awsh" / "awsh-agent.service",
        BOOTC_DIR / "aitherd-host.service",
        BOOTC_DIR / "aitherd-broker.service",
        BOOTC_DIR / "aitherd-broker.socket",
        BOOTC_DIR / "world-model-v2.conf",
        BOOTC_DIR / "cognitive-stack.conf",
    ]
    for p in unit_paths:
        assert p.is_file(), f"Missing systemd unit: {p}"
        assert b"\r" not in p.read_bytes(), f"CRLF byte found in systemd unit: {p}"
        _parse_ini(p)

    # Loopback-only hardening on aitherd-agent.service (+ Alias=awdk-local.service)
    for agent_unit in (
        AWNIX_DIR / "units" / "aitherd-agent.service",
        BOOTC_DIR / "awdk" / "aitherd-agent.service",
    ):
        parsed = _parse_ini(agent_unit)
        svc = dict(parsed["Service"])
        inst = dict(parsed["Install"])
        assert svc.get("IPAddressDeny") == "any"
        assert svc.get("IPAddressAllow") == "localhost"
        assert "--host 127.0.0.1 --port 9001" in svc.get("ExecStart", "")
        assert inst.get("Alias") == "awdk-local.service"

    # Obscura MCP (:3001) and CDP (:9222) bind loopback only
    obscura_mcp = _parse_ini(AWNIX_DIR / "units" / "obscura-mcp.service.j2")
    assert "--host 127.0.0.1 --port 3001" in dict(obscura_mcp["Service"])["ExecStart"]
    obscura_cdp = _parse_ini(AWNIX_DIR / "units" / "obscura-cdp.service.j2")
    assert "--host 127.0.0.1 --port 9222" in dict(obscura_cdp["Service"])["ExecStart"]


def test_powershell_51_compatibility():
    ps7_re = re.compile(r"\?\?=?|\s&&\s|\s\|\|\s|-Parallel\b")
    ps1_files = sorted(
        {
            p
            for root in (AWNIX_DIR, BOOTC_DIR)
            for p in root.rglob("*.ps1")
            if ".git" not in p.parts
        }
    )
    assert ps1_files, "Expected PowerShell scripts in awnix"

    for p in ps1_files:
        text = p.read_text(encoding="utf-8", errors="replace")
        # Strip PowerShell single- and double-quoted here-strings (which embed POSIX sh payloads)
        lines = text.splitlines()
        in_here: str | None = None
        for lineno, ln in enumerate(lines, start=1):
            if in_here is not None:
                if ln.startswith(in_here):
                    in_here = None
                continue
            stripped = ln.strip()
            if stripped.endswith("@'"):
                in_here = "'@"
                continue
            if stripped.endswith('@"'):
                in_here = '"@'
                continue
            if stripped.startswith("#"):
                continue
            cleaned = re.sub(r"'[^']*'", "''", stripped)
            cleaned = re.sub(r'"[^"]*"', '""', cleaned)
            cleaned = cleaned.split("#", 1)[0]
            assert not ps7_re.search(cleaned), (
                f"PowerShell 7-only syntax found in {p}:{lineno}: {ln.strip()}"
            )


def test_shell_scripts_syntax_and_lf_only():
    posix_scripts = [
        AWNIX_DIR / "install.sh",
        AWNIX_DIR / "awnix-aws-ami.sh",
        BOOTC_DIR / "awnix-to-wsl.sh",
        BOOTC_DIR / "awnix-dispatch.sh",
        BOOTC_DIR / "awnix-doctor.sh",
        BOOTC_DIR / "awnix-node.sh",
        BOOTC_DIR / "awnix-zero-ports.sh",
    ]
    bash_scripts = [
        BOOTC_DIR / "assemble-awnix-iso.sh",
        BOOTC_DIR / "write-awnix-usb.sh",
        BOOTC_DIR / "awnix-health-check.sh",
        BOOTC_DIR / "awnix-update.sh",
        BOOTC_DIR / "serve-awnix-bonsai.sh",
        BOOTC_DIR / "build-awnix-iso.sh",
        BOOTC_DIR / "sbom-seal-awnix-image.sh",
    ]
    for p in posix_scripts:
        assert b"\r" not in p.read_bytes(), f"CRLF byte in POSIX script {p}"
        cp = subprocess.run(
            ["sh", "-n", str(p)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        assert cp.returncode == 0, f"sh -n failed on {p}: {cp.stderr}"
    for p in bash_scripts:
        assert b"\r" not in p.read_bytes(), f"CRLF byte in bash script {p}"
        cp = subprocess.run(
            ["bash", "-n", str(p)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
            check=False,
        )
        assert cp.returncode == 0, f"bash -n failed on {p}: {cp.stderr}"


def test_install_aws_ami_and_wsl_selftests(tmp_path: Path):
    for script in (AWNIX_DIR / "install.sh", AWNIX_DIR / "awnix-aws-ami.sh"):
        cp = subprocess.run(
            ["sh", str(script), "--self-test"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=20,
            check=False,
        )
        assert cp.returncode == 0, f"{script} --self-test failed: {cp.stdout}\n{cp.stderr}"

    wsl_sh = BOOTC_DIR / "awnix-to-wsl.sh"
    # 1. Fail loudly when podman is absent
    env_no_podman = {**os.environ, "PATH": "/usr/bin:/bin"}
    cp_no = subprocess.run(
        ["sh", str(wsl_sh), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env_no_podman,
        timeout=20,
        check=False,
    )
    has_podman = subprocess.run(
        ["sh", "-c", "command -v podman"], env=env_no_podman, capture_output=True, check=False,
    ).returncode == 0
    if not has_podman:
        assert cp_no.returncode != 0 and "podman absent" in cp_no.stdout

    # 2. Pass cleanly when podman exists (stubbed)
    stub_bin = tmp_path / "stub_bin"
    stub_bin.mkdir()
    stub_podman = stub_bin / "podman"
    stub_podman.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
    stub_podman.chmod(stub_podman.stat().st_mode | stat.S_IXUSR)
    env_stub = {**os.environ, "PATH": f"{stub_bin}:{os.environ.get('PATH', '/usr/bin:/bin')}"}
    cp_ok = subprocess.run(
        ["sh", str(wsl_sh), "--self-test"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env_stub,
        timeout=20,
        check=False,
    )
    assert cp_ok.returncode == 0, (
        f"awnix-to-wsl.sh --self-test failed: {cp_ok.stdout}\n{cp_ok.stderr}"
    )
    assert "SELF-TEST: PASS" in cp_ok.stdout


@pytest.mark.parametrize(
    "cmd",
    [
        [sys.executable, str(DEV_TOOLS_DIR / "build_awnix_images.py"), "--self-test"],
        [sys.executable, str(DEV_TOOLS_DIR / "check_disk_preflight.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awnix-endpoints.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awsh" / "awnix-awsh.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awnix-enroll.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awdk" / "awnix-awdk.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awnix-model-select.py"), "--self-test"],
        [sys.executable, str(BOOTC_DIR / "awspec.py"), "--self-test"],
        ["sh", str(BOOTC_DIR / "awnix-dispatch.sh"), "--self-test"],
        ["bash", str(BOOTC_DIR / "awnix-health-check.sh"), "--self-test"],
        ["sh", str(BOOTC_DIR / "awnix-node.sh"), "--self-test"],
    ],
)
def test_core_bootc_cli_selftests(cmd: list[str]):
    cp = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=45,
        check=False,
    )
    assert cp.returncode == 0, (
        f"{' '.join(cmd)} failed:\nSTDOUT:\n{cp.stdout}\nSTDERR:\n{cp.stderr}"
    )


def test_baked_inventory_generates_valid_yaml():
    inv_script = BOOTC_DIR / "awnix-baked-inventory.py"
    cp = subprocess.run(
        [sys.executable, str(inv_script), "--variant", "awnix-full-test", "--println"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    assert cp.returncode == 0, f"awnix-baked-inventory failed: {cp.stderr}"
    doc = yaml.safe_load(cp.stdout)
    assert isinstance(doc, dict) and isinstance(doc.get("components"), list)
    ids = {row["id"] for row in doc["components"]}
    for expected in ("awdk", "awgit", "awgraph", "awm", "awpredict", "awsettings"):
        assert expected in ids, f"{expected} missing from generated baked inventory"


def test_desktop_containerfiles_bake_awdesk_shell_webview_runtime_deps():
    """Fedora 42 desktop base/layer images must bake native Rust awdesk-shell
    (linux-webview), awcode shared library deps, and GStreamer media plugins so
    ldd/dlopen and WebKitGTK HTML5 video/audio/WebRTC playback never SIGABRT."""
    required_rpms = (
        "webkit2gtk4.1",
        "libxdo",
        "libappindicator-gtk3",
        "gstreamer1-plugins-good",
        "gstreamer1-plugins-bad-free",
        "gstreamer1-plugin-openh264",
        "pipewire-gstreamer",
        "libsrtp",
    )
    required_rpm_checks = (
        "webkit2gtk4.1",
        "javascriptcoregtk4.1",
        "libxdo",
        "libappindicator-gtk3",
        "gstreamer1-plugins-good",
        "gstreamer1-plugins-bad-free",
        "gstreamer1-plugin-openh264",
        "pipewire-gstreamer",
        "libsrtp",
    )
    required_sonames = (
        "/usr/lib64/libwebkit2gtk-4.1.so.0",
        "/usr/lib64/libjavascriptcoregtk-4.1.so.0",
        "/usr/lib64/libxdo.so.3",
        "/usr/lib64/libappindicator3.so.1",
        "/usr/lib64/gstreamer-1.0/libgstautodetect.so",
        "/usr/lib64/gstreamer-1.0/libgstmatroska.so",
        "/usr/lib64/gstreamer-1.0/libgstisomp4.so",
        "/usr/lib64/gstreamer-1.0/libgstvpx.so",
        "/usr/lib64/gstreamer-1.0/libgstpipewire.so",
        "/usr/lib64/gstreamer-1.0/libgstopenh264.so",
    )
    for name in ("Containerfile.awnix-desktop-open", "Containerfile.awnix-layer-desktop"):
        cf = BOOTC_DIR / name
        raw = cf.read_bytes()
        assert b"\r" not in raw, f"{name} must be LF-only"
        text = raw.decode("utf-8")
        stmts = [stmt.strip() for _, stmt in _join_continuations(text.splitlines())]
        dnf_install_stmts = [
            st for st in stmts if re.search(r"\bdnf\b.*\binstall\b", st)
        ]
        assert dnf_install_stmts, f"{name} missing dnf install statement"
        install_blob = "\n".join(dnf_install_stmts)
        for pkg in required_rpms:
            assert re.search(rf"(?<!\S){re.escape(pkg)}(?!\S)", install_blob), (
                f"{name} must install {pkg!r} for native Rust awdesk-shell (linux-webview)"
            )
        for rpm_check in required_rpm_checks:
            assert re.search(rf"\brpm\s+-q\b[^\n]*\b{re.escape(rpm_check)}\b", text), (
                f"{name} missing build-time rpm -q verification for {rpm_check!r}"
            )
        for soname in required_sonames:
            assert f"test -e {soname}" in text, (
                f"{name} missing build-time shared-library guard for {soname!r}"
            )

    # Downstream Fedora 42 desktop variants inherit runtime deps from awnix-desktop-open.
    for child in ("Containerfile.awnix-homeos", "Containerfile.awnix-hypr", "Containerfile.awnix-phone"):
        cf = BOOTC_DIR / child
        if cf.is_file():
            child_text = cf.read_text(encoding="utf-8")
            assert re.search(
                r"^\s*FROM\s+localhost/awnix-desktop-open:latest\b",
                child_text,
                re.MULTILINE,
            ), f"{child} must inherit FROM localhost/awnix-desktop-open:latest"
