"""Standalone & monorepo verification suite for Pure HearthOS bootc image,
edition.json schema v1, awnix-edition-upgrade CLI (verify-only Ed25519
commercial licensing), and ISO/GHCR workflows.

Works identically both inside standalone `Aitherium/awnix` (`tests/`) and inside
the `Aitherium/AitherOS` monorepo (`awnix/tests/`). Contains ZERO private keys
and ZERO signing code (LIP001/LIP002 compliant).
"""
from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

AWNIX_ROOT = Path(__file__).resolve().parents[1]
MONOREPO_ROOT = AWNIX_ROOT.parent

BOOTC = (
    AWNIX_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"
    if (AWNIX_ROOT / ".DEPLOYMENT" / "standalone" / "bootc").is_dir()
    else MONOREPO_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"
)
DEV = (
    AWNIX_ROOT / "dev"
    if (AWNIX_ROOT / "dev" / "build_awnix_images.py").is_file()
    else MONOREPO_ROOT / "AitherOS" / "dev" / "tools"
)
WORKFLOWS = (
    AWNIX_ROOT / ".github" / "workflows"
    if (AWNIX_ROOT / ".github" / "workflows" / "build-iso.yml").is_file()
    else MONOREPO_ROOT / ".DEPLOYMENT" / "standalone" / "awnix-public"
)


def _load_mod(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_homeos_edition_json_and_defaults() -> None:
    homeos = json.loads((BOOTC / "awnix-edition-homeos.json").read_text(encoding="utf-8"))
    assert homeos["schema"] == 1
    assert homeos["edition"] == "homeos"
    assert homeos["os_tier"] == "homeos"
    assert homeos["ui_shell"] == "hearth"
    assert homeos["label"] == "HearthOS"
    assert homeos["variant"] == "awnix-homeos"
    assert homeos["bootc_image"] == "ghcr.io/aitherium/awnix-homeos:stable"
    assert homeos["upgradable"] is True
    assert homeos["upgrade_targets"] == ["aitheros", "uprizeos", "fairies"]
    assert homeos["upgrade_images"] == {
        "homeos": "ghcr.io/aitherium/awnix-homeos:stable",
        "aitheros": "ghcr.io/aitherium/awnix-homeos:stable",
        "uprizeos": "ghcr.io/aitherium/awnix-homeos:stable",
        "fairies": "ghcr.io/aitherium/awnix-homeos:stable",
    }
    assert homeos["upgrade_helper"] == "awnix-edition-upgrade"

    defaults = json.loads((BOOTC / "awnix-homeos-defaults.json").read_text(encoding="utf-8"))
    assert defaults["edition"] == "homeos"
    assert defaults["ui_shell"] == "hearth"
    assert defaults["local_search"] == "aithersearch"


def test_edition_upgrade_cli_selftest_and_fail_closed_licensing_contract(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cli = BOOTC / "awnix-edition-upgrade.py"
    res = subprocess.run(
        [sys.executable, str(cli), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert res.returncode == 0, res.stdout + res.stderr
    assert "PASS" in res.stdout

    mod = _load_mod("awnix_public_edition_upgrade_test", cli)

    fake_root = tmp_path / "root"
    (fake_root / "usr" / "share" / "aither").mkdir(parents=True, exist_ok=True)
    (fake_root / "usr" / "share" / "aither" / "license-pubkey.pem").write_text(
        mod._ST_PUBKEY_PEM, encoding="utf-8"
    )
    ed_file = tmp_path / "edition.json"
    ed_file.write_text((BOOTC / "awnix-edition-homeos.json").read_text(encoding="utf-8"), encoding="utf-8")
    lic_file = tmp_path / "home" / ".aither" / "license.json"
    lic_dir = tmp_path / "home" / ".aither" / "licenses"
    lic_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("AWNIX_EDITION_FILE", str(ed_file))
    monkeypatch.setenv("AWNIX_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("AWNIX_UPDATE_CONF", str(tmp_path / "missing-update.conf"))
    monkeypatch.setenv("AITHEROS_ROOT", str(fake_root))
    monkeypatch.setenv("AITHER_LICENSE_PUBLIC_KEY", mod._ST_PUBKEY_HEX)
    monkeypatch.setenv("AITHER_LICENSE_FILE", str(lic_file))
    monkeypatch.setenv("AITHER_LICENSES_DIR", str(lic_dir))
    monkeypatch.delenv("AWNIX_LICENSE_STATUS_FILE", raising=False)

    # 1. --status --json reports canonical pricing & free-only entitlement when unlicensed
    status_res = subprocess.run(
        [sys.executable, str(cli), "--status", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert status_res.returncode == 0, status_res.stderr
    status = json.loads(status_res.stdout)
    assert status["ok"] is True
    assert status["edition"] == "homeos"
    assert status["license_state"] == "unlicensed"
    assert status["entitled_tiers"] == ["homeos"]
    assert status["pricing"]["aitheros"]["monthly_usd"] == 29
    assert status["pricing"]["aitheros"]["outright_usd"] == 249
    assert status["pricing"]["uprizeos"]["monthly_usd"] == 99
    assert status["pricing"]["uprizeos"]["outright_usd"] == 999
    assert status["pricing"]["fairies"]["monthly_usd"] == 499
    assert status["pricing"]["fairies"]["outright_usd"] == 2999
    assert status["signin_cmd"] == "adk login"

    # 2. --dry-run succeeds without license and clearly flags entitlement_required
    plan_res = subprocess.run(
        [sys.executable, str(cli), "--target", "aitheros", "--dry-run", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert plan_res.returncode == 0, plan_res.stderr
    payload = json.loads(plan_res.stdout)
    assert payload["ok"] is True
    assert payload["from_edition"] == "homeos"
    assert payload["target_tier"] == "aitheros"
    assert payload["target_image"] == "ghcr.io/aitherium/awnix-homeos:stable"
    assert payload["needs_bootc_rebase"] is False
    assert payload["dry_run"] is True
    assert payload["reversible"] is True
    assert payload["rollback_target"] == "homeos"
    assert payload["entitled"] is False
    assert payload["entitlement_required"] is True

    # 3. Real paid upgrade (including --shell-only and --no-verify) fails closed with exit 2
    lock_res = subprocess.run(
        [sys.executable, str(cli), "--target", "aitheros", "--shell-only", "--no-verify", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert lock_res.returncode == 2
    lock = json.loads(lock_res.stdout)
    assert lock["ok"] is False
    assert lock["error"] == "entitlement_required"
    assert lock["entitlement_required"] is True
    assert lock["required_tier"] == "standard"
    assert lock["checkout_url"].startswith("https://aitherium.com/shop?sku=os_aitheros_monthly")

    # 4. Returning to HearthOS always succeeds with zero license (both hearthos and legacy homeos)
    for target_name in ("hearthos", "homeos"):
        home_res = subprocess.run(
            [sys.executable, str(cli), "--target", target_name, "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert home_res.returncode == 0, home_res.stderr
        parsed = json.loads(home_res.stdout)
        assert parsed["target_tier"] == "homeos"
        assert parsed["entitled"] is True

    # 5. Unsigned or expired licenses still fail closed
    (lic_dir / "fake.json").write_text(json.dumps({"tier": "sovereign"}), encoding="utf-8")
    fake_res = subprocess.run(
        [sys.executable, str(cli), "--target", "aitheros", "--shell-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert fake_res.returncode == 2 and json.loads(fake_res.stdout)["license_state"] == "invalid"
    (lic_dir / "fake.json").unlink()

    (lic_dir / "expired.json").write_text(mod._ST_TV_ADK_EXPIRED, encoding="utf-8")
    # Inside 30-day calendar grace window (5 days past expires_at=946684800): entitled with warning
    grace_now = 946684800 + 5 * 86400
    st_grace = mod.build_status_payload(now=grace_now)
    assert st_grace["license_state"] == "grace"
    assert st_grace["grace_active"] is True
    assert st_grace["grace_warning"] is True
    assert st_grace["grace_days_remaining"] == 25
    assert st_grace["grace_until"] == "2000-01-31T00:00:00Z"
    assert "fairies" in st_grace["entitled_tiers"]
    rc_grace, up_grace = mod.run_upgrade(target_raw="fairies", shell_only=True, now=grace_now)
    assert rc_grace == 0 and up_grace["entitled"] is True and up_grace["grace_active"] is True
    # Past 30-day calendar grace (31 days past & current time): lapsed -> fail closed on paid tiers
    rc_lapsed, lapsed = mod.run_upgrade(target_raw="fairies", shell_only=True, now=946684800 + 31 * 86400)
    assert rc_lapsed == 2 and lapsed["license_state"] == "lapsed" and lapsed["grace_active"] is False
    exp_res = subprocess.run(
        [sys.executable, str(cli), "--target", "fairies", "--shell-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert exp_res.returncode == 2 and json.loads(exp_res.stdout)["license_state"] == "lapsed"
    (lic_dir / "expired.json").unlink()

    # 6. Pre-signed throwaway Ed25519 os-aitheros key unlocks AitherOS, still blocks UprizeOS
    (lic_dir / "dev.json").write_text(mod._ST_TV_ADK_AITHEROS, encoding="utf-8")
    ok_res = subprocess.run(
        [sys.executable, str(cli), "--target", "aitheros", "--shell-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert ok_res.returncode == 0, ok_res.stderr
    assert json.loads(ok_res.stdout)["entitled"] is True

    hi_res = subprocess.run(
        [sys.executable, str(cli), "--target", "uprizeos", "--shell-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert hi_res.returncode == 2 and json.loads(hi_res.stdout)["error"] == "entitlement_required"

    # 7. Pre-signed AITHER1 sovereign appliance license unlocks FAIRIES
    app_lic = fake_root / "etc" / "aither" / "appliance.lic"
    app_lic.parent.mkdir(parents=True, exist_ok=True)
    app_lic.write_text(mod._ST_TV_AITHER1_FAIRIES + "\n", encoding="utf-8")
    f_res = subprocess.run(
        [sys.executable, str(cli), "--target", "fairies", "--shell-only", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert f_res.returncode == 0, f_res.stderr
    assert json.loads(f_res.stdout)["entitled"] is True

    # 8. Regression: canonical payloads set entitlements.packs = True (bool capability flag)
    rank, packs = mod._extract_grant_rank_and_packs(
        {"tier": "sovereign", "entitlements": {"packs": True, "fleet": True}, "packs": ["os-fairies", True]}
    )
    assert rank == 3 and packs == ["os-fairies"]
    status_file = fake_root / "var" / "lib" / "aither" / "license" / "status.json"
    status_file.parent.mkdir(parents=True, exist_ok=True)
    status_file.write_text(
        json.dumps({"state": "valid", "tier": "sovereign", "entitlements": {"packs": True}, "packs": ["os-fairies"]}),
        encoding="utf-8",
    )
    bool_res = subprocess.run(
        [sys.executable, str(cli), "--status", "--json"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert bool_res.returncode == 0, bool_res.stderr
    bool_status = json.loads(bool_res.stdout)
    assert bool_status["license_state"] == "valid"
    assert bool_status["entitled_tiers"] == ["homeos", "aitheros", "uprizeos", "fairies"]


def test_containerfile_and_builder_homeos_layer() -> None:
    cf = BOOTC / "Containerfile.awnix-homeos"
    raw = cf.read_bytes()
    assert b"\r\n" not in raw
    text = raw.decode("utf-8")
    assert "FROM localhost/awnix-desktop-open:latest" in text
    assert "FROM localhost/awnix-base:latest" not in text
    for pkg in ("hyprland", "webkitgtk6.0", "gtk4-layer-shell", "chromium"):
        assert pkg in text
    assert "llama-server" in text and "aitheros-ui" in text
    assert "hearth-web" in text and "oobe-web" in text
    assert "greetd.service" in text and "graphical.target" in text
    assert "COPY awnix-edition-homeos.json /etc/awnix/edition.json" in text
    assert 'com.aitheros.edition="homeos"' in text
    assert not re.search(r"(?<![A-Za-z0-9._-])ID=(?!fedora)", text)

    builder = _load_mod("awnix_public_builder_test", DEV / "build_awnix_images.py")
    by_name = {layer.name: layer for layer in builder.LAYERS}
    assert "homeos" in by_name
    assert by_name["homeos"].tag == "localhost/awnix-homeos:latest"
    assert by_name["homeos"].containerfile == "Containerfile.awnix-homeos"
    assert [x.name for x in builder.chain_for(by_name["homeos"])] == ["desktop-open", "homeos"]

    st = subprocess.run(
        [sys.executable, str(DEV / "build_awnix_images.py"), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert st.returncode == 0, st.stdout + st.stderr
    assert "SELF-TEST PASS" in st.stdout


def test_installer_seedless_never_wipes_disks_by_default() -> None:
    ks_toml = (BOOTC / "iso" / "awnix-installer.toml").read_text(encoding="utf-8")
    m = re.search(r"def auto_disk_candidates\(.*?\ndef resolve_seedless_plan\(.*?\n(?=\ntry:)", ks_toml, re.DOTALL)
    assert m is not None
    ns: dict = {"re": re}
    exec(m.group(0), ns)
    fn = ns["resolve_seedless_plan"]
    sole = [{"name": "nvme0n1", "type": "disk", "rm": False, "ro": False, "tran": "nvme"}]
    dual = sole + [{"name": "sda", "type": "disk", "rm": False, "ro": False, "tran": "sata"}]
    assert fn(sole, "", "BOOT_IMAGE=/vmlinuz quiet") == ("", "", "interactive")
    assert fn(sole, "", "awnix.unattended=1 awnix.interactive=1") == ("", "", "interactive")
    assert fn(dual, "", "awnix.unattended=1") == ("", "rootpw --lock\n", "")
    part, pw, target = fn(sole, "", "awnix.unattended=1")
    assert target == "nvme0n1" and "clearpart --all --initlabel" in part and "rootpw --lock" in pw


def test_workflows_valid_yaml_and_homeos_release_gates() -> None:
    iso_raw = (WORKFLOWS / "build-iso.yml").read_text(encoding="utf-8")
    iso_doc = yaml.safe_load(iso_raw)
    iso_on = iso_doc.get("on", iso_doc.get(True))
    wd = iso_on["workflow_dispatch"]["inputs"]
    assert "homeos" in wd["layer"]["options"]
    assert "all-core" in wd["layer"]["options"]
    assert wd["publish"]["default"] is True
    assert "workflow_call" in iso_on
    assert "tags" not in iso_on["push"]
    assert 'homeos)    SLUG="homeos" ;;' in iso_raw
    assert 'LATEST_FLAG="--latest=false"' in iso_raw
    assert 'if [ "$LAYER" = "base" ] && [ "$TYPE" = "iso" ]' in iso_raw
    assert 'HAS_SUMS=' in iso_raw

    img_wf_path = WORKFLOWS / "build-and-publish-images.yml"
    prom_wf_path = WORKFLOWS / "promote.yml"
    if img_wf_path.is_file() and prom_wf_path.is_file():
        img_raw = img_wf_path.read_text(encoding="utf-8")
        prom_raw = prom_wf_path.read_text(encoding="utf-8")
    else:
        sync_mod = _load_mod("awnix_sync_pub_fallback_test", DEV / "sync_awnix_public.py")
        img_raw = sync_mod.WORKFLOW
        prom_raw = sync_mod.PROMOTE_WORKFLOW

    img_doc = yaml.safe_load(img_raw)
    assert "build" in img_doc["jobs"]
    assert "Containerfile.awnix-homeos" in img_raw
    assert "awnix-homeos" in img_raw

    prom_doc = yaml.safe_load(prom_raw)
    prom_on = prom_doc.get("on", prom_doc.get(True))
    assert "awnix-homeos" in prom_on["workflow_dispatch"]["inputs"]["variant"]["options"]

    signers = (BOOTC / "awnix-signers.conf").read_text(encoding="utf-8")
    assert "ghcr.io/aitherium/awnix-homeos " in signers


def test_wave8b_no_localhost_update_ref_and_release_note_backup_warning() -> None:
    st_iso = subprocess.run(["bash", str(BOOTC / "build-awnix-iso.sh"), "--self-test"], capture_output=True, text=True, check=False)
    assert st_iso.returncode == 0, st_iso.stdout + st_iso.stderr
    assert "SELF-TEST PASS" in st_iso.stdout

    st_upd = subprocess.run(["bash", str(BOOTC / "awnix-update.sh"), "--self-test"], capture_output=True, text=True, check=False)
    assert st_upd.returncode == 0, st_upd.stdout + st_upd.stderr
    assert "self-test OK" in st_upd.stdout

    pub_sh = BOOTC / "publish-awnix-iso.sh"
    if pub_sh.is_file():
        st_pub = subprocess.run(["bash", str(pub_sh), "--self-test"], capture_output=True, text=True, check=False)
        assert st_pub.returncode == 0, st_pub.stdout + st_pub.stderr
        assert "Back up your data before installing" in pub_sh.read_text(encoding="utf-8")

    iso_wf = (WORKFLOWS / "build-iso.yml").read_text(encoding="utf-8")
    assert "Back up your data before installing" in iso_wf
    assert "interactively by default" in iso_wf
    assert "not baked into the ISO" in iso_wf

    ks_toml = (BOOTC / "iso" / "awnix-installer.toml").read_text(encoding="utf-8")
    assert "localhost/*" in ks_toml and ".origin" in ks_toml

    mod = _load_mod("awnix_public_edition_upgrade_wave8b_test", BOOTC / "awnix-edition-upgrade.py")
    assert mod.normalize_remote_image_ref("localhost/awnix-homeos:latest", "ghcr.io/aitherium/awnix-homeos:stable") == "ghcr.io/aitherium/awnix-homeos:stable"
    assert mod.normalize_remote_image_ref("localhost/awnix-base:latest") == "ghcr.io/aitherium/awnix:stable"


def test_nightly_image_and_draft_iso_schedule_crons_and_plan_resolution(tmp_path: Path) -> None:
    """Both build-and-publish-images.yml and build-iso.yml define daily crons with safe Draft/:beta invariants."""
    img_path = WORKFLOWS / "build-and-publish-images.yml"
    iso_path = WORKFLOWS / "build-iso.yml"
    if not (img_path.is_file() and iso_path.is_file()):
        return

    img_raw = img_path.read_text(encoding="utf-8")
    iso_raw = iso_path.read_text(encoding="utf-8")
    assert "\r\n" not in img_raw and "\r\n" not in iso_raw

    img_doc = yaml.safe_load(img_raw)
    img_on = img_doc.get("on", img_doc.get(True))
    img_sched = img_on.get("schedule") or []
    assert any(isinstance(s, dict) and s.get("cron") == "0 6 * * *" for s in img_sched), img_sched
    # Concurrency never cancels manual dispatches and separates dispatch from auto/schedule
    assert img_doc["concurrency"]["cancel-in-progress"] is False
    assert "workflow_dispatch" in str(img_doc["concurrency"]["group"])
    # Image workflow pushes :beta + date + sha only, NEVER auto-promotes :stable/:latest
    assert 'for t in beta "$DATE_TAG" "sha-${GITHUB_SHA:0:12}"; do' in img_raw
    assert 'github.event.inputs.variant) || \'all\'' in img_raw

    iso_doc = yaml.safe_load(iso_raw)
    iso_on = iso_doc.get("on", iso_doc.get(True))
    iso_sched = iso_on.get("schedule") or []
    assert any(isinstance(s, dict) and s.get("cron") == "0 8 * * *" for s in iso_sched), iso_sched
    assert iso_on["workflow_dispatch"]["inputs"]["draft"]["type"] == "boolean"
    assert iso_on["workflow_dispatch"]["inputs"]["draft"]["default"] is True
    assert iso_on["workflow_call"]["inputs"]["draft"]["type"] == "boolean"
    assert iso_on["workflow_call"]["inputs"]["draft"]["default"] is True
    assert "schedule" in str(iso_doc["concurrency"]["group"])
    assert iso_doc["concurrency"]["cancel-in-progress"] == "${{ github.event_name == 'push' }}"
    assert "DRAFT_ARGS=(--draft)" in iso_raw
    assert '"${DRAFT_ARGS[@]}"' in iso_raw
    assert "IS_DRAFT=" in iso_raw

    # Execute the actual plan.resolve shell logic across schedule, workflow_dispatch, and push events
    plan_script = iso_doc["jobs"]["plan"]["steps"][0]["run"]

    def _run_plan(event_name: str, inputs: dict[str, str]) -> dict[str, str]:
        rendered = plan_script
        repls = {
            "${{ github.event_name }}": event_name,
            "${{ github.ref }}": "refs/heads/main",
            "${{ inputs.layer }}": inputs.get("layer", ""),
            "${{ inputs.iso_type }}": inputs.get("iso_type", ""),
            "${{ inputs.publish }}": inputs.get("publish", ""),
            "${{ inputs.release_date }}": inputs.get("release_date", ""),
            "${{ inputs.tag_suffix }}": inputs.get("tag_suffix", ""),
            "${{ inputs.prerelease }}": inputs.get("prerelease", ""),
            "${{ inputs.draft }}": inputs.get("draft", ""),
        }
        for k, v in repls.items():
            rendered = rendered.replace(k, v)
        assert "${{" not in rendered, f"Unreplaced GHA expression in plan script: {rendered}"
        out_file = tmp_path / f"gh_out_{event_name}_{len(inputs)}.txt"
        out_file.write_text("", encoding="utf-8")
        proc = subprocess.run(
            ["bash", "-c", rendered],
            env={**os.environ, "GITHUB_OUTPUT": str(out_file)},
            capture_output=True,
            text=True,
            check=False,
        )
        assert proc.returncode == 0, f"plan script failed for {event_name}:\n{proc.stdout}\n{proc.stderr}"
        res: dict[str, str] = {}
        for ln in out_file.read_text(encoding="utf-8").splitlines():
            if "=" in ln:
                k, v = ln.split("=", 1)
                res[k] = v
        return res

    # 1. Scheduled cron run (all inputs empty!): all-core, iso, publish=true, -nightly, prerelease=true, draft=true
    out_sched = _run_plan("schedule", {})
    assert json.loads(out_sched["layers"]) == ["base", "homeos"]
    assert out_sched["iso_type"] == "iso"
    assert out_sched["should_publish"] == "true"
    assert out_sched["tag_suffix"] == "-nightly"
    assert out_sched["prerelease"] == "true"
    assert out_sched["draft"] == "true"
    assert re.fullmatch(r"\d{4}\.\d{2}\.\d{2}", out_sched["release_date"])

    # 2. Scheduled cron run MUST remain draft=true even if inputs were somehow populated
    out_sched_forced = _run_plan("schedule", {"draft": "false", "layer": "base"})
    assert out_sched_forced["draft"] == "true"
    assert json.loads(out_sched_forced["layers"]) == ["base", "homeos"]

    # 3. Manual dispatch for HearthOS Draft ISO (legacy homeos + hearthos alias)
    for req_layer in ("homeos", "hearthos"):
        out_disp = _run_plan(
            "workflow_dispatch",
            {"layer": req_layer, "iso_type": "iso", "publish": "true", "draft": "true", "release_date": "2027.01.02"},
        )
        assert json.loads(out_disp["layers"]) == ["homeos"]
        assert out_disp["should_publish"] == "true"
        assert out_disp["draft"] == "true"
        assert out_disp["prerelease"] == "false"
        assert out_disp["release_date"] == "2027.01.02"

    # 4. Branch push to main validates only (never publishes)
    out_push = _run_plan("push", {})
    assert json.loads(out_push["layers"]) == ["base"]
    assert out_push["should_publish"] == "false"
    assert out_push["draft"] == "true"


def test_hearthos_rebrand_and_backward_compat_contract() -> None:
    """User-facing brand is HearthOS everywhere while internal slugs/OCI repos stay backward-compatible."""
    legacy_display = "Home" + "OS"

    # 1. Edition metadata & YAML manifests expose HearthOS display brand, keeping internal homeos slugs
    edition = json.loads((BOOTC / "awnix-edition-homeos.json").read_text(encoding="utf-8"))
    assert edition["label"] == "HearthOS"
    assert edition["edition"] == "homeos"
    assert edition["variant"] == "awnix-homeos"
    assert edition["bootc_image"] == "ghcr.io/aitherium/awnix-homeos:stable"

    surfaces = yaml.safe_load((BOOTC / "awnix-surfaces.yaml").read_text(encoding="utf-8"))
    assert surfaces["variants"]["awnix-homeos"]["console"]["brand"] == "HearthOS"

    postures = yaml.safe_load((BOOTC / "os-tier-postures.yaml").read_text(encoding="utf-8"))
    assert postures["tiers"]["homeos"]["display_name"] == "HearthOS"
    assert "hearthos" in postures["tiers"]["homeos"]["aliases"]
    assert postures["ladder"][0] == "homeos"

    fairies_posture = yaml.safe_load((BOOTC / "fairies-server-posture.yaml").read_text(encoding="utf-8"))
    assert fairies_posture["editions"]["homeos"]["name"] == "HearthOS"

    # 2. Containerfiles & ISO branding scripts emit HearthOS display strings and keep OCI/slug compat
    cf_home = (BOOTC / "Containerfile.awnix-homeos").read_text(encoding="utf-8")
    assert 'PRETTY_NAME="Aither HearthOS (awnix)"' in cf_home
    assert 'VARIANT="HearthOS"' in cf_home
    assert 'VARIANT_ID="homeos"' in cf_home
    assert "Name=Aither HearthOS (Hearth)" in cf_home
    assert "Aither HearthOS | Calm, local-first desktop" in cf_home
    assert "AWNIX_IMAGE_REPO=ghcr.io/aitherium/awnix-homeos" in cf_home
    assert legacy_display not in cf_home

    cf_srv = (BOOTC / "Containerfile.awnix-server").read_text(encoding="utf-8")
    assert "HearthOS" in cf_srv and legacy_display not in cf_srv

    iso_sh = (BOOTC / "build-awnix-iso.sh").read_text(encoding="utf-8")
    assert "Aither HearthOS (awnix)" in iso_sh and legacy_display not in iso_sh

    # 3. Standalone docs, workflows, and install.sh rebrand cleanly and pass install.sh --self-test
    check_files = [
        BOOTC / "awnix-edition-homeos.json",
        BOOTC / "awnix-edition-upgrade.py",
        BOOTC / "awnix-surfaces.yaml",
        BOOTC / "fairies-server-posture.yaml",
        BOOTC / "os-tier-postures.yaml",
        BOOTC / "docs" / "man" / "awnix.8.md",
        DEV / "build_awnix_images.py",
    ]
    for rel in ("README.md", "llms.txt", "install.sh"):
        p = AWNIX_ROOT / rel
        if p.is_file():
            check_files.append(p)
    for wf in ("build-iso.yml", "build-and-publish-images.yml"):
        p = WORKFLOWS / wf
        if p.is_file():
            check_files.append(p)

    for path in check_files:
        text = path.read_text(encoding="utf-8")
        assert legacy_display not in text, f"Stale display brand found in {path}"

    install_sh = AWNIX_ROOT / "install.sh"
    if install_sh.is_file():
        st = subprocess.run(
            ["sh", str(install_sh), "--self-test"],
            capture_output=True,
            text=True,
            check=False,
        )
        assert st.returncode == 0, st.stdout + st.stderr
        assert "self-test OK" in st.stdout
        readme_text = (AWNIX_ROOT / "README.md").read_text(encoding="utf-8")
        assert "Aither HearthOS" in readme_text
        assert "Closed Beta" in readme_text
        assert "awnix-homeos-x86_64.iso" in readme_text
        llms_text = (AWNIX_ROOT / "llms.txt").read_text(encoding="utf-8")
        assert "Aither HearthOS" in llms_text
        assert "Closed Beta" in llms_text
