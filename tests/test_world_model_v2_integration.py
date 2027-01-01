"""Validation suite for World Models v2 ("AWWM" v2 + awpredict==0.3.0) awnix integration.

Validates:
  1. awnix/aither-manifest.json schema, awpredict inclusion, and world_model_v2 block.
  2. awnix/Containerfile & bootc/Containerfile.awnix-full awpredict==0.3.0 pin, import
     proof assertion, AWWM v2 & cognitive-stack drop-ins on aitherd-agent.service.d,
     and Obscura MCP loopback defaults (zero hand-rolled wrapper scripts).
  3. tmpfiles.d rules (awnix + bootc, plus monorepo aither-deploy.conf & CI gate when
     run inside the AitherOS monorepo).
  4. awnix/files/world-model-v2.env, cognitive-stack.env, and declarative unit drop-ins.
  5. Monorepo quadlets (aither-awzeal-35b, aither-awzeal-plane1, aither-cns,
     aither-microscheduler) when run inside the AitherOS monorepo.
  6. Lazy-import hygiene: importing awsettings world_model domain, adk.wm_runtime,
     awpredict (and wm_hooks / wm_fast_client when present) never eagerly imports torch.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

AWNIX_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = AWNIX_DIR.parent
BOOTC_DIR = (
    AWNIX_DIR / ".DEPLOYMENT" / "standalone" / "bootc"
    if (AWNIX_DIR / ".DEPLOYMENT" / "standalone" / "bootc").is_dir()
    else REPO_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"
)
QUADLETS_DIR = REPO_ROOT / ".DEPLOYMENT" / "quadlets"
PODMAN_DIR = REPO_ROOT / ".DEPLOYMENT" / "podman"

EXPECTED_ENV_DEFAULTS: dict[str, str] = {
    "AITHER_WM_FAST_URL": "http://127.0.0.1:8126",
    "AITHER_WM_FAST_FALLBACK_URL": "http://127.0.0.1:8098",
    "AITHER_AGENT_WM_ENABLED": "observe",
    "AITHER_WM_PRETOOL_MODE": "warn",
    "AITHER_WM_CARTRIDGE_REFRESH_ENABLED": "1",
}


def _parse_systemd_unit(path: Path) -> dict[str, list[tuple[str, str]]]:
    """Strict systemd / Podman Quadlet INI parser allowing repeated keys."""
    assert path.is_file(), f"Missing unit file: {path}"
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
        assert current is not None, f"{path}:{lineno}: key=value outside [Section]: {line!r}"
        assert "=" in line, f"{path}:{lineno}: invalid directive (missing '='): {line!r}"
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip()
        assert key, f"{path}:{lineno}: empty key in {line!r}"
        sections[current].append((key, val))
    assert sections, f"{path}: parsed zero sections"
    return sections


def _unit_envs(sections: dict[str, list[tuple[str, str]]], section: str) -> dict[str, str]:
    envs: dict[str, str] = {}
    for key, val in sections.get(section, []):
        if key == "Environment" and "=" in val:
            ek, ev = val.split("=", 1)
            envs[ek.strip()] = ev.strip()
    return envs


def _unit_volumes(sections: dict[str, list[tuple[str, str]]]) -> list[str]:
    return [val for key, val in sections.get("Container", []) if key == "Volume"]


def test_awnix_manifest_schema_and_wm_v2_defaults():
    manifest_path = AWNIX_DIR / "aither-manifest.json"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))

    assert data["schemaVersion"] == "1"
    assert data["name"] == "awnix"
    assert "awpredict" in data["includes"]

    wm = data["world_model_v2"]
    assert wm["package"] == "awpredict==0.3.0"
    assert wm["awwm_version"] == 2
    assert wm["endpoints"]["rollout"] == "/v1/worldmodel/rollout"
    assert wm["endpoints"]["reload"] == "/v1/worldmodel/reload"
    assert wm["endpoints"]["status"] == "/v1/worldmodel/status"
    assert any("/opt/awzeal/out-bonsai" in d for d in wm["cartridge_dirs"])
    assert any("/srv/aither-models/worldmodel" in d for d in wm["cartridge_dirs"])
    for key, expected in EXPECTED_ENV_DEFAULTS.items():
        assert wm["env_defaults"][key] == expected


def test_awnix_containerfile_pins_awpredict_and_awwm_v2_env():
    text = (AWNIX_DIR / "Containerfile").read_text(encoding="utf-8")
    assert "awpredict==0.3.0" in text
    assert "awpredict adk" in text or "awpredict" in text.split("for m in", 1)[1].split(";", 1)[0]
    assert "COPY files/world-model-v2.env /etc/awnix/world-model-v2.env" in text
    assert "COPY files/cognitive-stack.env /etc/awnix/cognitive-stack.env" in text
    assert (
        "COPY files/awnix-world-model.tmpfiles.conf "
        "/usr/lib/tmpfiles.d/awnix-world-model.conf"
    ) in text
    assert (
        "COPY units/world-model-v2.conf "
        "/etc/systemd/system/aitherd-agent.service.d/10-world-model-v2.conf"
    ) in text
    assert (
        "COPY units/cognitive-stack.conf "
        "/etc/systemd/system/aitherd-agent.service.d/15-cognitive-stack.conf"
    ) in text
    for key, expected in EXPECTED_ENV_DEFAULTS.items():
        assert f"{key}={expected}" in text
    assert "AWBROWSE_OBSCURA_URL=http://127.0.0.1:3001" in text

    full_cf = (BOOTC_DIR / "Containerfile.awnix-full").read_text(encoding="utf-8")
    assert "awpredict==0.3.0" in full_cf
    assert "git+https://github.com/Aitherium/awpredict.git@main" not in full_cf
    assert "COPY world-model-v2.env /etc/awnix/world-model-v2.env" in full_cf
    assert "COPY cognitive-stack.env /etc/awnix/cognitive-stack.env" in full_cf
    assert (
        "COPY awnix-world-model.tmpfiles.conf "
        "/usr/lib/tmpfiles.d/awnix-world-model.conf"
    ) in full_cf
    assert (
        "COPY world-model-v2.conf "
        "/etc/systemd/system/aitherd-agent.service.d/10-world-model-v2.conf"
    ) in full_cf
    assert (
        "COPY cognitive-stack.conf "
        "/etc/systemd/system/aitherd-agent.service.d/15-cognitive-stack.conf"
    ) in full_cf
    assert "awdk-daemon.service.d" not in full_cf
    for key, expected in EXPECTED_ENV_DEFAULTS.items():
        assert f"{key}={expected}" in full_cf
    assert "AWBROWSE_OBSCURA_URL=http://127.0.0.1:3001" in full_cf


def test_tmpfiles_and_permanent_ci_gate_selftest():
    required_tmpfiles = [
        AWNIX_DIR / "files" / "awnix-world-model.tmpfiles.conf",
        BOOTC_DIR / "awnix-world-model.tmpfiles.conf",
    ]
    monorepo_deploy_tf = REPO_ROOT / ".DEPLOYMENT" / "systemd" / "tmpfiles.d" / "aither-deploy.conf"
    if (REPO_ROOT / "AitherOS").is_dir():
        required_tmpfiles.append(monorepo_deploy_tf)

    for tf_path in required_tmpfiles:
        assert tf_path.is_file(), f"Missing tmpfiles.d rule: {tf_path}"
        assert "d /srv/aither-models/worldmodel" in tf_path.read_text(encoding="utf-8")

    gate_script = REPO_ROOT / "AitherOS" / "dev" / "tools" / "check_world_model_v2.py"
    if gate_script.is_file():
        proc = subprocess.run(
            [sys.executable, str(gate_script), "--self-test"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=60,
        )
        assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
        assert "PASS" in proc.stdout


def test_awnix_declarative_env_and_unit_dropin():
    for env_file in (
        AWNIX_DIR / "files" / "world-model-v2.env",
        BOOTC_DIR / "world-model-v2.env",
    ):
        parsed_env: dict[str, str] = {}
        for line in env_file.read_text(encoding="utf-8").splitlines():
            s = line.strip()
            if not s or s.startswith("#"):
                continue
            assert "=" in s, f"Invalid env line in {env_file}: {s!r}"
            k, v = s.split("=", 1)
            parsed_env[k.strip()] = v.strip()

        for key, expected in EXPECTED_ENV_DEFAULTS.items():
            assert parsed_env[key] == expected
        assert parsed_env["AWZEAL_WM_VERSION"] == "2"
        assert parsed_env["AWZEAL_WM_ROLLOUT_PATH"] == "/v1/worldmodel/rollout"
        assert parsed_env["AWZEAL_WM_RELOAD_PATH"] == "/v1/worldmodel/reload"

    for dropin_path in (
        AWNIX_DIR / "units" / "world-model-v2.conf",
        BOOTC_DIR / "world-model-v2.conf",
    ):
        unit = _parse_systemd_unit(dropin_path)
        assert "Service" in unit
        service_entries = dict(unit["Service"])
        assert service_entries.get("EnvironmentFile") == "-/etc/awnix/world-model-v2.env"
        unit_envs = _unit_envs(unit, "Service")
        for key, expected in EXPECTED_ENV_DEFAULTS.items():
            assert unit_envs[key] == expected

    for cog_env in (
        AWNIX_DIR / "files" / "cognitive-stack.env",
        BOOTC_DIR / "cognitive-stack.env",
    ):
        text = cog_env.read_text(encoding="utf-8")
        assert "AITHER_COGNITIVE_STACK_ENABLED=1" in text
        assert "AWBROWSE_OBSCURA_URL=http://127.0.0.1:3001" in text

    for cog_dropin in (
        AWNIX_DIR / "units" / "cognitive-stack.conf",
        BOOTC_DIR / "cognitive-stack.conf",
    ):
        unit = _parse_systemd_unit(cog_dropin)
        assert "Service" in unit
        service_entries = dict(unit["Service"])
        assert service_entries.get("EnvironmentFile") == "-/etc/awnix/cognitive-stack.env"
        unit_envs = _unit_envs(unit, "Service")
        assert unit_envs["AITHER_COGNITIVE_STACK_ENABLED"] == "1"
        assert unit_envs["AWBROWSE_OBSCURA_URL"] == "http://127.0.0.1:3001"


@pytest.mark.skipif(
    not QUADLETS_DIR.is_dir(),
    reason="monorepo .DEPLOYMENT/quadlets not present in standalone awnix checkout",
)
def test_deployment_quadlets_valid_syntax_and_awwm_v2_wired():
    awzeal_35b = _parse_systemd_unit(QUADLETS_DIR / "aither-awzeal-35b.container")
    assert {"Unit", "Container", "Service"}.issubset(awzeal_35b.keys())
    vols_35b = _unit_volumes(awzeal_35b)
    assert any("/opt/awzeal:/opt/awzeal" in v for v in vols_35b)
    assert any("/srv/aither-models/worldmodel" in v for v in vols_35b)
    env_35b = _unit_envs(awzeal_35b, "Container")
    assert env_35b["AWZEAL_WM_VERSION"] == "2"
    assert env_35b["AWZEAL_WM_LIB"].endswith("libawzeal_worldmodel_v2.so")
    assert env_35b["AWZEAL_WM_ROLLOUT_PATH"] == "/v1/worldmodel/rollout"
    assert env_35b["AWZEAL_WM_RELOAD_PATH"] == "/v1/worldmodel/reload"

    plane1 = _parse_systemd_unit(QUADLETS_DIR / "aither-awzeal-plane1.container")
    assert {"Unit", "Container", "Service", "Install"}.issubset(plane1.keys())
    vols_p1 = _unit_volumes(plane1)
    assert any("/opt/awzeal:/opt/awzeal" in v for v in vols_p1)
    assert any("/srv/aither-models/worldmodel" in v for v in vols_p1)
    env_p1 = _unit_envs(plane1, "Container")
    assert env_p1["AWZEAL_WM_VERSION"] == "2"
    assert env_p1["AWZEAL_WM_ROLLOUT_PATH"] == "/v1/worldmodel/rollout"
    assert env_p1["AWZEAL_WM_RELOAD_PATH"] == "/v1/worldmodel/reload"

    cns = _parse_systemd_unit(PODMAN_DIR / "aither-cns.container")
    assert {"Unit", "Container", "Service", "Install"}.issubset(cns.keys())
    env_cns = _unit_envs(cns, "Container")
    assert env_cns["AITHER_WM_FAST_URL"].endswith(":8126")
    assert env_cns["AITHER_WM_FAST_FALLBACK_URL"].endswith(":8098")
    assert env_cns["AITHER_AGENT_WM_ENABLED"] == "observe"
    assert env_cns["AITHER_WM_PRETOOL_MODE"] == "warn"
    assert env_cns["AITHER_WM_CARTRIDGE_REFRESH_ENABLED"] == "1"

    micro_dropin = _parse_systemd_unit(
        QUADLETS_DIR / "aither-microscheduler.container.d" / "90-awwm-v2.conf"
    )
    assert "Container" in micro_dropin
    assert any("/srv/aither-models/worldmodel" in v for v in _unit_volumes(micro_dropin))
    env_ms = _unit_envs(micro_dropin, "Container")
    assert env_ms["AITHER_WM_FAST_URL"].endswith(":8126")
    assert env_ms["AITHER_WM_FAST_FALLBACK_URL"].endswith(":8098")
    assert env_ms["AWZEAL_WM_ROLLOUT_PATH"] == "/v1/worldmodel/rollout"
    assert env_ms["AWZEAL_WM_RELOAD_PATH"] == "/v1/worldmodel/reload"


def test_awsettings_world_model_domain_and_lazy_torch_hygiene():
    extra_paths = [
        p
        for p in (
            REPO_ROOT / "AitherOS" / "packages" / "awsettings",
            REPO_ROOT / "AitherOS" / "packages" / "awpredict",
            REPO_ROOT / "AitherOS",
            REPO_ROOT / "awsettings",
            REPO_ROOT / "awdk",
            REPO_ROOT / "awpredict",
        )
        if p.is_dir()
    ]
    wm_hooks_file = REPO_ROOT / "awdk" / "adk" / "harnesses" / "wm_hooks.py"
    has_monorepo_client = (
        REPO_ROOT / "AitherOS" / "services" / "cognition" / "wm_fast_client.py"
    ).is_file()

    probe_lines = [
        "import importlib.util, sys",
        *[f"sys.path.insert(0, {str(p)!r})" for p in extra_paths],
        "from awsettings.domains import get_domain",
        "wm = get_domain('world_model')",
        "assert wm.name == 'world_model' and 'wm_pretool_mode' in wm.synced_keys",
        "import awpredict",
        "import adk.wm_runtime",
    ]
    if wm_hooks_file.is_file():
        probe_lines += [
            (
                "spec = importlib.util.spec_from_file_location("
                f"'wm_hooks_lazy_probe', {str(wm_hooks_file)!r})"
            ),
            "mod = importlib.util.module_from_spec(spec)",
            "sys.modules['wm_hooks_lazy_probe'] = mod",
            "spec.loader.exec_module(mod)",
        ]
    if has_monorepo_client:
        probe_lines.append("import services.cognition.wm_fast_client")
    probe_lines += [
        "assert 'torch' not in sys.modules, 'torch eagerly imported!'",
        "print('LAZY_OK')",
    ]

    proc = subprocess.run(
        [sys.executable, "-c", "; ".join(probe_lines)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
        timeout=30,
    )
    assert proc.returncode == 0, f"stderr={proc.stderr}\nstdout={proc.stdout}"
    assert "LAZY_OK" in proc.stdout
