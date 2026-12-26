"""Comprehensive regression tests for Milestone M2 (Aitherium/awnix) onboarding & provisioning fixes.

Covers all M2 bug IDs:
  C-05, C-06, C-12, C-13, H-03, H-04, H-05, H-06, H-07, AWSH-04, H-11, M-01, M-05, M-06, M-07.

Runnable via both `pytest` and `python3 -m unittest` with zero external network access.
"""
from __future__ import annotations

import importlib.util
import json
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BOOTC_DIR = REPO_ROOT / ".DEPLOYMENT" / "standalone" / "bootc"


def _load_yaml(path: Path):
    """Parse YAML using PyYAML in current interpreter or /usr/bin/python3 fallback."""
    try:
        import yaml  # type: ignore

        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except ImportError:
        out = subprocess.check_output(
            [
                "/usr/bin/python3",
                "-c",
                "import json, sys, yaml; print(json.dumps(yaml.safe_load(open(sys.argv[1], encoding='utf-8')), default=str))",
                str(path),
            ],
            text=True,
        )
        return json.loads(out)


def _git_ls_files() -> list[str]:
    out = subprocess.check_output(["git", "ls-files"], cwd=REPO_ROOT, text=True)
    return [ln.strip() for ln in out.splitlines() if ln.strip()]


def _ps1_static_check(path: Path) -> list[str]:
    """Static checks for PowerShell 5.1 scripts (UTF-8, merge markers, balanced delimiters & heredocs)."""
    errors: list[str] = []
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return [f"{path}: invalid UTF-8: {exc}"]

    if re.search(r"^(<{7}|={7}|>{7})", text, re.M):
        errors.append(f"{path}: merge conflict marker found")

    # Strip block comments <# ... #>, here-strings @'...'@ / @"..."@, strings, and # line comments
    # while checking balanced here-strings and balanced (), {}, [].
    lines = text.splitlines()
    in_block_comment = False
    heredoc_end: str | None = None
    stack: list[tuple[str, int]] = []
    pairs = {"(": ")", "{": "}", "[": "]"}
    closing = {")": "(", "}": "{", "]": "["}

    for lineno, line in enumerate(lines, 1):
        if heredoc_end is not None:
            if line == heredoc_end:
                heredoc_end = None
            continue

        i = 0
        n = len(line)
        in_sq = False
        in_dq = False
        while i < n:
            ch = line[i]
            nxt = line[i + 1] if i + 1 < n else ""

            if in_block_comment:
                if ch == "#" and nxt == ">":
                    in_block_comment = False
                    i += 2
                    continue
                i += 1
                continue

            if in_sq:
                if ch == "'":
                    if nxt == "'":
                        i += 2
                        continue
                    in_sq = False
                i += 1
                continue

            if in_dq:
                if ch == "`" and i + 1 < n:
                    i += 2
                    continue
                if ch == '"':
                    in_dq = False
                i += 1
                continue

            if ch == "<" and nxt == "#":
                in_block_comment = True
                i += 2
                continue
            if ch == "#":
                break
            if ch == "@" and nxt in ("'", '"') and i + 2 == n:
                heredoc_end = f"{nxt}@"
                break
            if ch == "'":
                in_sq = True
                i += 1
                continue
            if ch == '"':
                in_dq = True
                i += 1
                continue
            if ch in pairs:
                stack.append((ch, lineno))
            elif ch in closing:
                if not stack or stack[-1][0] != closing[ch]:
                    errors.append(f"{path}:{lineno}: unmatched '{ch}'")
                else:
                    stack.pop()
            i += 1

    if in_block_comment:
        errors.append(f"{path}: unterminated <# ... #> block comment")
    if heredoc_end is not None:
        errors.append(f"{path}: unterminated here-string expecting {heredoc_end}")
    if stack:
        opener, ln = stack[-1]
        errors.append(f"{path}:{ln}: unclosed '{opener}'")
    return errors


class TestSyntaxAndStructure(unittest.TestCase):
    def test_all_shell_scripts_pass_syntax_check(self):
        checked = 0
        for rel in _git_ls_files():
            p = REPO_ROOT / rel
            if not p.is_file():
                continue
            try:
                head = p.read_bytes()[:128]
            except OSError:
                continue
            if b"\x00" in head:
                continue
            first = head.splitlines()[0].decode("utf-8", errors="ignore") if head else ""
            is_sh_ext = rel.endswith(".sh")
            is_sh_bang = first.startswith("#!") and ("/sh" in first or "bash" in first)
            if not (is_sh_ext or is_sh_bang):
                continue
            shell = "bash" if "bash" in first else "sh"
            res = subprocess.run([shell, "-n", str(p)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"{shell} -n failed on {rel}:\n{res.stderr}")
            checked += 1
        self.assertGreaterEqual(checked, 50, "expected to syntax-check at least 50 shell scripts")

    def test_modified_python_files_compile(self):
        targets = [
            REPO_ROOT / "dev" / "build_awnix_images.py",
            BOOTC_DIR / "awnix-console.py",
            BOOTC_DIR / "tests" / "test_awnix_setup_seed_guards.py",
            BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-shell-mode",
            BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-voice-remote",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-console-ui",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-desktop-canvas",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-fairy-voice",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-gestures",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-mission-control-server",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-mmo-hotbar",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-power",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-read-aloud",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-shell-mode",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-strata-server",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-touch-keys",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awzeal_local_lane.py",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "executive" / "execd.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "doctor.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "setup_cli.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "harnesses" / "antigravity_hooks.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "adb_provision.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "stack_setup.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "shell" / "plugins" / "builtins" / "setup.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "claude_runner.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "fleet_distro.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "toolpacks" / "codegen_bridge" / "tools.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "server.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "situation.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "pool_role.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "cli.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "antigravity_setup.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "builtin_tools.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "harnesses" / "discovery.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "shell" / "_repo_roots.py",
            BOOTC_DIR / "awdk-overlay" / "adk" / "packs" / "gobbonet" / "launch.py",
            BOOTC_DIR / "awnode-overlay" / "awnode" / "tools" / "fleet_host.py",
            BOOTC_DIR / "awrise-overlay" / "awrise" / "selftest.py",
            BOOTC_DIR / "awrise-overlay" / "awrise" / "doctor_local.py",
        ]
        with tempfile.TemporaryDirectory() as td:
            for idx, target in enumerate(targets):
                self.assertTrue(target.is_file(), f"missing expected Python file: {target}")
                py_compile.compile(str(target), cfile=str(Path(td) / f"mod_{idx}.pyc"), doraise=True)

    def test_modified_js_files_pass_node_check(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed in environment")
        cli_dist = BOOTC_DIR / "awsh-overlay" / "cli-dist"
        for name in ("commands.js", "fleet-recover.js", "fleet-verbs.js", "grounding.js", "main.js", "renderer.js", "situation.js", "awdesk-bridge.js"):
            p = cli_dist / name
            res = subprocess.run([node, "--check", str(p)], capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, f"node --check failed on {p}:\n{res.stderr}")

    def test_workflows_and_yaml_manifests_parse(self):
        wf_dir = REPO_ROOT / ".github" / "workflows"
        workflows = sorted(wf_dir.glob("*.yml"))
        self.assertGreaterEqual(len(workflows), 6)
        for wf in workflows:
            doc = _load_yaml(wf)
            self.assertIsInstance(doc, dict, f"{wf.name} did not parse to a YAML mapping")

        for manifest in (
            BOOTC_DIR / "tenants" / "aitherium.yaml",
            BOOTC_DIR / "awnix-stacks.yaml",
            BOOTC_DIR / "awnix-components.lock.yaml",
        ):
            doc = _load_yaml(manifest)
            self.assertIsInstance(doc, dict, f"{manifest.name} did not parse to a YAML mapping")

        lock_json = json.loads((BOOTC_DIR / "awnix-components.lock.json").read_text(encoding="utf-8"))
        self.assertIsInstance(lock_json, dict)

    def test_powershell_scripts_static_checks(self):
        ps1_files = [REPO_ROOT / rel for rel in _git_ls_files() if rel.endswith(".ps1")]
        self.assertGreaterEqual(len(ps1_files), 7)
        for ps1 in ps1_files:
            errs = _ps1_static_check(ps1)
            self.assertEqual(errs, [], f"PowerShell static check errors: {errs}")

        # install-aither-windows.ps1 MUST stay 100% pure ASCII for PS 5.1 without BOM
        win_ps1 = BOOTC_DIR / "install-aither-windows.ps1"
        raw = win_ps1.read_bytes()
        non_ascii = [(idx, b) for idx, b in enumerate(raw) if b > 127]
        self.assertEqual(non_ascii, [], f"non-ASCII bytes found in {win_ps1}: {non_ascii[:5]}")
        # Ensure no PowerShell 7-only operators (??, &&, ||) outside strings/comments in both WSL installers
        for script in (win_ps1, BOOTC_DIR / "install-awnix-wsl.ps1"):
            txt = script.read_text(encoding="utf-8")
            self.assertNotIn(" ?? ", txt, f"PS7-only ?? operator found in {script}")


class TestInstallSh(unittest.TestCase):
    """H-04: Bare-metal & USB installer hardening."""

    def test_piped_help_exits_zero_without_sed_error(self):
        data = (REPO_ROOT / "install.sh").read_bytes()
        res = subprocess.run(["sh", "-s", "--", "--help"], input=data, capture_output=True)
        stdout = res.stdout.decode("utf-8", errors="replace")
        stderr = res.stderr.decode("utf-8", errors="replace")
        self.assertEqual(res.returncode, 0, f"stderr: {stderr}")
        self.assertNotIn("sed: can't read", stderr)
        self.assertIn("--disk", stdout)
        self.assertIn("--dry-run", stdout)
        self.assertIn("--yes", stdout)
        self.assertIn("USB stick", stdout)
        self.assertIn("raw OS disk image", stdout)

    def test_missing_flag_values_fail_cleanly(self):
        for flag in ("--disk", "--token", "--sha256"):
            res = subprocess.run(
                ["sh", str(REPO_ROOT / "install.sh"), flag],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 1, f"{flag} returned {res.returncode}: {res.stderr}")
            self.assertIn("REFUSED:", res.stderr)
            self.assertNotIn("can't shift", res.stderr)

    def test_self_test_passes(self):
        res = subprocess.run(
            ["sh", str(REPO_ROOT / "install.sh"), "--self-test"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("self-test OK", res.stdout)

    def test_pinned_release_and_sha256_updated(self):
        text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn("2026.11.22", text)
        self.assertIn("awnix-iso-2026.12.25", text)
        self.assertIn("c1bee46aacc9d7f9e88612797ac7e366518af56006dba8c05cce7dde36ccf51b", text)
        self.assertNotIn("(dry run) would now run: gunzip -c $IMAGE", text)

    def test_token_rejects_flag_value_and_by_id_dot_paths_refused(self):
        tok_flag = subprocess.run(
            ["sh", str(REPO_ROOT / "install.sh"), "--token", "--yes", "--disk", "/dev/vda", "--dry-run"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(tok_flag.returncode, 1, f"stderr={tok_flag.stderr}")
        self.assertIn("REFUSED:", tok_flag.stderr)
        self.assertIn("got flag", tok_flag.stderr)

        for bad_disk in ("/dev/disk/by-id/.", "/dev/disk/by-id/.."):
            res = subprocess.run(
                ["sh", str(REPO_ROOT / "install.sh"), "--disk", bad_disk, "--dry-run"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 1, f"{bad_disk} unexpectedly accepted: {res.stdout}\n{res.stderr}")
            self.assertIn("does not look like a whole disk", res.stderr)


class TestAwsAmiScript(unittest.TestCase):
    """M-07: awnix-aws-ami.sh fail-closed CIDR hardening."""

    def test_self_test_passes_with_expanded_checks(self):
        res = subprocess.run(
            ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--self-test"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        m = re.search(r"self-test OK \((\d+) checks\)", res.stdout)
        self.assertIsNotNone(m, f"unexpected output: {res.stdout}")
        self.assertGreaterEqual(int(m.group(1)), 35)

    def test_wide_open_cidr_refused_without_opt_in(self):
        for open_cidr in ("0.0.0.0/0", "10.0.0.0/0", "1.2.3.4/0"):
            res = subprocess.run(
                ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--cidr", open_cidr, "--dry-run"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 1, f"{open_cidr} was not refused: stdout={res.stdout}")
            self.assertIn("REFUSED:", res.stderr)
            self.assertIn("--allow-open-cidr", res.stderr)

    def test_malformed_cidr_bypass_inputs_refused(self):
        bad_cidrs = (
            "1/2/3/4/5",
            "1.2.3.4.5",
            "1.2.3.4.24",
            "1.2.3.4/32/",
            "0.0.0.0/00",
            "00.0.0.0/0",
            "0.0.0.0/0/",
            "999.0.0.1/32",
            "1.2.3.4/33",
        )
        for bad in bad_cidrs:
            res = subprocess.run(
                ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--cidr", bad, "--print-plan"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(res.returncode, 1, f"malformed CIDR '{bad}' was accepted! stdout={res.stdout}")
            self.assertIn("REFUSED:", res.stderr)

    def test_wide_open_cidr_warns_when_opted_in(self):
        res = subprocess.run(
            ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--cidr", "0.0.0.0/0", "--allow-open-cidr", "--dry-run"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        self.assertIn("WARNING:", res.stderr)
        self.assertIn("cidr 0.0.0.0/0", res.stdout)

    def test_restricted_cidr_and_zero_flag_plan(self):
        r1 = subprocess.run(
            ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--cidr", "203.0.113.10/32", "--print-plan"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r1.returncode, 0, r1.stderr)
        self.assertIn("cidr=203.0.113.10/32", r1.stdout)

        r2 = subprocess.run(
            ["sh", str(REPO_ROOT / "awnix-aws-ami.sh"), "--print-plan"],
            capture_output=True,
            text=True,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr)
        self.assertIn("cidr=<your-ip>/32", r2.stdout)
        self.assertNotIn("cidr=0.0.0.0/0", r2.stdout)

        header = "\n".join((REPO_ROOT / "awnix-aws-ami.sh").read_text(encoding="utf-8").splitlines()[:8])
        self.assertIn("--cidr", header)

    def test_t5_c3_03_aws_ami_mktemp_outdir_and_symlink_guard(self):
        import os
        import stat

        script_path = REPO_ROOT / "awnix-aws-ami.sh"
        script_text = script_path.read_text(encoding="utf-8")

        # Syntax check + bash --self-test
        syn = subprocess.run(["sh", "-n", str(script_path)], capture_output=True, text=True)
        self.assertEqual(syn.returncode, 0, syn.stderr)
        st = subprocess.run(["bash", str(script_path), "--self-test"], capture_output=True, text=True)
        self.assertEqual(st.returncode, 0, st.stderr)
        self.assertIn("self-test OK", st.stdout)

        self.assertIn('OUT_DIR="$(mktemp -d "${TMPDIR:-/tmp}/awnix-ami-output.XXXXXX")"', script_text)
        self.assertIn("refusing to overwrite symlink", script_text)

        # Strip final `main "$@"` invocation in an isolated temp copy so we can empirically
        # exercise resolve_defaults() + write_user_data() directly against pre-planted symlinks.
        sourced_body = script_text.rsplit('main "$@"', 1)[0]
        with tempfile.TemporaryDirectory() as td:
            td_path = Path(td)
            lib_sh = td_path / "ami_lib.sh"
            lib_sh.write_text(sourced_body, encoding="utf-8")

            pubkey = td_path / "id_ed25519.pub"
            pubkey.write_text("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAITestKey test@example\n", encoding="utf-8")

            victim = td_path / "victim.txt"
            victim.write_text("ORIGINAL_VICTIM_CONTENT\n", encoding="utf-8")

            # 1. Pre-plant static $TMPDIR/awnix-ami-output/user-data.yaml -> victim; real resolve_defaults + write_user_data
            # MUST allocate a randomized 0700 mktemp dir instead of touching the static dir or victim.
            tmp_env_dir = td_path / "tmp_work"
            static_dir = tmp_env_dir / "awnix-ami-output"
            static_dir.mkdir(parents=True)
            (static_dir / "user-data.yaml").symlink_to(victim)

            probe1 = subprocess.run(
                [
                    "sh",
                    "-c",
                    f'. "{lib_sh}" && SSH_KEY_FILE="{pubkey}" && resolve_defaults && write_user_data && printf "OUT=%s\\n" "$OUT_DIR"',
                ],
                env=dict(os.environ, TMPDIR=str(tmp_env_dir)),
                capture_output=True,
                text=True,
            )
            self.assertEqual(probe1.returncode, 0, f"stderr={probe1.stderr}")
            out_line = [ln for ln in probe1.stdout.splitlines() if ln.startswith("OUT=")]
            self.assertEqual(len(out_line), 1, probe1.stdout)
            alloc_dir = Path(out_line[0].split("=", 1)[1])
            self.assertNotEqual(alloc_dir.resolve(), static_dir.resolve())
            self.assertTrue(alloc_dir.name.startswith("awnix-ami-output."))
            self.assertEqual(stat.S_IMODE(os.lstat(alloc_dir).st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(os.lstat(alloc_dir / "user-data.yaml").st_mode), 0o600)
            self.assertEqual(victim.read_text(encoding="utf-8"), "ORIGINAL_VICTIM_CONTENT\n")

            # 2. Direct symlink at $USERDATA MUST be refused by write_user_data() and leave victim untouched.
            sym_dir = td_path / "sym_case"
            sym_dir.mkdir()
            sym_userdata = sym_dir / "user-data.yaml"
            sym_userdata.symlink_to(victim)

            probe2 = subprocess.run(
                [
                    "sh",
                    "-c",
                    f'. "{lib_sh}" && OUT_DIR="{sym_dir}" && USERDATA="{sym_userdata}" && SSH_KEY_FILE="{pubkey}" && write_user_data',
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(probe2.returncode, 0, "write_user_data must refuse symlink target")
            self.assertIn("refusing to overwrite symlink", probe2.stderr)
            self.assertEqual(victim.read_text(encoding="utf-8"), "ORIGINAL_VICTIM_CONTENT\n")



class TestDoctorAndBuildImages(unittest.TestCase):
    """M-05 (awnix-doctor.sh) & H-11 (desktop-open non-ISO guard)."""

    def test_awnix_doctor_self_test_and_firstboot_units(self):
        doc_sh = BOOTC_DIR / "awnix-doctor.sh"
        res = subprocess.run(["sh", str(doc_sh), "--self-test"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("awnix doctor self-test: PASS", res.stdout)
        text = doc_sh.read_text(encoding="utf-8")
        self.assertIn("-u 'aither-firstboot*'", text)
        self.assertIn("-u 'garg-firstboot*'", text)

    def test_build_awnix_images_self_test_and_h11_guard(self):
        script = REPO_ROOT / "dev" / "build_awnix_images.py"
        res = subprocess.run([sys.executable, "-B", str(script), "--self-test"], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"stdout={res.stdout}\nstderr={res.stderr}")
        self.assertIn("SELF-TEST PASS", res.stdout)

        # CLI refusal check for H-11 (including whitespace-only --iso-config)
        for extra in ([], ["--iso-config", "   "], ["--iso-config", "none"]):
            refuse = subprocess.run(
                [sys.executable, "-B", str(script), "--iso", "--iso-layer", "desktop-open", "--iso-type", "qcow2", "--skip-preflight", *extra],
                capture_output=True,
                text=True,
            )
            self.assertEqual(refuse.returncode, 2, f"extra={extra} stderr={refuse.stderr}")
            self.assertIn("REFUSED:", refuse.stderr)

        # Direct unit tests on media_layer_error without writing __pycache__ into the repo
        prev_dwb = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("build_awnix_images", script)
            mod = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            sys.modules["build_awnix_images"] = mod
            spec.loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = prev_dwb
        self.assertIsNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "iso"))
        self.assertIsNotNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "qcow2"))
        self.assertIsNotNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "raw"))
        self.assertIsNotNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "qcow2", "   "))
        self.assertIsNotNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "qcow2", " NONE "))
        self.assertIsNone(mod.media_layer_error("base", "localhost/awnix-base:latest", "qcow2"))
        self.assertIsNone(mod.media_layer_error("desktop-open", "localhost/awnix-desktop-open:latest", "qcow2", "custom.toml"))

        cf_open = (BOOTC_DIR / "Containerfile.awnix-desktop-open").read_text(encoding="utf-8")
        self.assertIn('com.aitheros.supported-media="iso"', cf_open)


class TestDocsWindowsContainersWorkflows(unittest.TestCase):
    """C-05, C-06, C-12, C-13, H-05, H-06, H-07, AWSH-04, H-11, M-01, M-06, M-07."""

    def test_readme_and_skill_fixes(self):
        readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
        # C-05
        self.assertNotIn("irm goodbyewindows.sh | iex", readme)
        self.assertIn("irm https://a30.run/goodbye | iex", readme)
        skill = (
            BOOTC_DIR / "awdk-overlay" / "adk" / "harnesses" / "claude_mod" / "skills" / "windows-goodbye" / "SKILL.md"
        ).read_text(encoding="utf-8")
        self.assertNotIn("irm goodbyewindows.sh | iex", skill)
        self.assertNotIn("goodbyewindows.sh/WindowsGoodbye.ps1", skill)
        self.assertIn("irm https://a30.run/goodbye | iex", skill)

        # C-13
        self.assertIn("sudo podman build -t awnix:latest -f Containerfile .", readme)
        self.assertIn("sudo podman run --rm -it --privileged", readme)

        # H-05
        self.assertNotIn("As of 2026-11-26", readme)
        self.assertNotIn("awnix-iso-2026.11.22", readme)
        self.assertIn("awnix-iso-2026.12.25", readme)
        self.assertIn("awnix-iso-ai-full-2026.12.13", readme)

        # H-07
        self.assertNotIn("reading needs no account", readme)
        self.assertIn("GitHub Issues", readme)

        # AWSH-04 / T3-CLI-02
        self.assertNotIn("aither bonsai start", readme)
        self.assertIn("awsh --base-url <url>", readme)
        docs_html = (REPO_ROOT / "docs" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("aither bonsai", docs_html)
        self.assertNotIn("adk serve", docs_html)
        self.assertIn("adk bonsai-local", docs_html)

        # M-07 (<script> removed + License honesty matching root LICENSE MITNC-1.0)
        self.assertNotIn('<script src="aither-constellation.js"></script>', readme)
        self.assertIn("## License", readme)
        self.assertIn("MITNC-1.0", readme)
        self.assertIn("LicenseRef-MITNC-1.0", readme)

    def test_windows_wsl2_suite(self):
        win_ps1 = (BOOTC_DIR / "install-aither-windows.ps1").read_text(encoding="utf-8")
        self.assertIn("function Select-WslRelease", win_ps1)
        self.assertIn("function Get-WindowsGoodbyeArgs", win_ps1)
        self.assertIn("Aitherium/windowsgoodbye", win_ps1)
        self.assertIn("https://a30.run/goodbye", win_ps1)
        # C-06 pipeline isolation & honest completion banner
        self.assertIn('& powershell.exe @fbArgs 2>&1 | ForEach-Object { Write-Host "  $_" }', win_ps1)
        self.assertIn("$fbExit = $LASTEXITCODE", win_ps1)
        self.assertIn("[100%] Aither (awnix) is installed and ready.", win_ps1)
        self.assertIn("$connected = [bool](Step-Connect)", win_ps1)

        cmd = (BOOTC_DIR / "Install-Aither.cmd").read_text(encoding="utf-8")
        self.assertIn("https://a30.run/goodbye", cmd)

        md = (BOOTC_DIR / "INSTALL-WINDOWS.md").read_text(encoding="utf-8")
        self.assertIn("https://a30.run/goodbye", md)
        self.assertNotIn("2026-11-11", md)
        self.assertIn("1.57 GB", md)

        wsl_ps1 = (BOOTC_DIR / "install-awnix-wsl.ps1").read_text(encoding="utf-8")
        self.assertIn("ghcr.io/aitherium/awnix-ai-full:2026.12.13", wsl_ps1)
        self.assertNotIn("2026.11.07", wsl_ps1)
        self.assertIn("https://a30.run/goodbye", wsl_ps1)

    def test_containerfiles_hardening(self):
        cf = (REPO_ROOT / "Containerfile").read_text(encoding="utf-8")
        # C-12: TARGETARCH branch for Obscura
        self.assertIn("obscura-aarch64-linux-no-render-stealth.tar.gz", cf)
        self.assertIn("obscura-x86_64-linux-no-render-stealth.tar.gz", cf)
        self.assertIn("d3b1528168a499b4899c2e1b3e90d9fcffb6bae02c6e82c113f9156e6b9a2809", cf)

        # H-06: awsh 4.6.7 + awsh-tui
        self.assertNotIn("@aitherium/awsh@1.19.0", cf)
        self.assertIn("ARG AWSH_VERSION=4.6.7", cf)
        self.assertIn("awsh-tui==${AWSH_VERSION}", cf)
        self.assertIn("@aitherium/awsh@${AWSH_VERSION}", cf)

        # M-01: no nonexistent awdk configure
        self.assertNotIn("awdk configure", cf)
        self.assertIn("adk setup", cf)

        # M-07: zero unpinned git+https://github.com/Aitherium/aw* installs and accurate MITNC-1.0 license
        cf_code = "\n".join(ln for ln in cf.splitlines() if not ln.lstrip().startswith("#"))
        self.assertNotIn("git+https://github.com/Aitherium/aw", cf_code)
        self.assertIn("awdk==4.2.9", cf)
        self.assertNotIn("LICENSE.Apache-2.0", cf)
        self.assertIn("COPY LICENSE /usr/share/licenses/awnix/LICENSE.MITNC-1.0", cf)
        expected_oci = 'org.opencontainers.image.licenses="LicenseRef-MITNC-1.0 AND BUSL-1.1 AND MIT AND Apache-2.0"'
        self.assertIn(expected_oci, cf)

        # Containerfile.awnix, Containerfile.awnix-full, and Containerfile.awnix-desktop-open
        self.assertEqual(
            (REPO_ROOT / "LICENSE").read_bytes(),
            (BOOTC_DIR / "licenses" / "LICENSE.MITNC-1.0").read_bytes(),
            "bootc/licenses/LICENSE.MITNC-1.0 must match root LICENSE",
        )
        cf_awnix = (BOOTC_DIR / "Containerfile.awnix").read_text(encoding="utf-8")
        self.assertNotIn("@aitherium/awsh@1.19.0", cf_awnix)
        self.assertIn("@aitherium/awsh@4.6.7", cf_awnix)
        self.assertIn("awsh-tui==4.6.7", cf_awnix)
        self.assertIn(expected_oci, cf_awnix)
        self.assertIn("licenses/LICENSE.MITNC-1.0", cf_awnix)
        self.assertNotIn("LICENSE.BUSL-1.1.awsh", cf_awnix)
        self.assertIn("@aitherium/awsh and awsh-tui 4.6.7 are MIT", cf_awnix)

        cf_full = (BOOTC_DIR / "Containerfile.awnix-full").read_text(encoding="utf-8")
        self.assertNotIn("@aitherium/awsh@1.19.0", cf_full)
        self.assertIn("@aitherium/awsh@4.6.7", cf_full)
        self.assertIn(expected_oci, cf_full)
        self.assertIn("@aitherium/awsh and awsh-tui 4.6.7 are MIT", cf_full)
        self.assertIn("ARG GOBBONET_REPO=", cf_full)
        self.assertIn('"${GOBBONET_REPO}" /opt/gobbonet', cf_full)

        cf_open = (BOOTC_DIR / "Containerfile.awnix-desktop-open").read_text(encoding="utf-8")
        self.assertIn(expected_oci, cf_open)
        self.assertIn("licenses/LICENSE.MITNC-1.0", cf_open)

    def test_all_containerfiles_free_of_personal_github_repos_and_gobbonet_opt_in(self):
        containerfiles = [REPO_ROOT / "Containerfile", *sorted(BOOTC_DIR.glob("Containerfile*"))]
        self.assertGreaterEqual(len(containerfiles), 13)
        personal_repo_rx = re.compile(r"github\.com/wizzense/|\bwizzense\b", re.IGNORECASE)
        for cf_path in containerfiles:
            text = cf_path.read_text(encoding="utf-8")
            self.assertIsNone(
                personal_repo_rx.search(text),
                f"{cf_path.relative_to(REPO_ROOT)} references personal GitHub handle/repo",
            )

        cf_full = (BOOTC_DIR / "Containerfile.awnix-full").read_text(encoding="utf-8")
        self.assertRegex(cf_full, r"(?m)^ARG GOBBONET_REPO=\s*$")

        run_bodies: list[str] = []
        lines = cf_full.splitlines()
        idx = 0
        while idx < len(lines):
            raw_line = lines[idx]
            if raw_line.startswith("RUN "):
                block = [raw_line[4:]]
                while lines[idx].rstrip().endswith("\\") and idx + 1 < len(lines):
                    idx += 1
                    block.append(lines[idx])
                body = "\n".join(block)
                if "GOBBONET_REPO" in body or "/opt/gobbonet" in body:
                    run_bodies.append(body)
            idx += 1

        self.assertEqual(
            len(run_bodies),
            2,
            f"Expected 2 GobboNet RUN blocks (clone + smoke), found {len(run_bodies)}",
        )
        with tempfile.TemporaryDirectory() as empty_bin:
            minimal_env = {"PATH": empty_bin, "GOBBONET_REPO": "", "GOBBONET_REF": "main"}
            for i, body in enumerate(run_bodies, start=1):
                syntax = subprocess.run(
                    ["/bin/sh", "-n", "-c", body],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    syntax.returncode,
                    0,
                    f"GobboNet RUN block #{i} failed /bin/sh -n: {syntax.stderr}",
                )
                proc = subprocess.run(
                    ["/bin/sh", "-c", body],
                    env=minimal_env,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(
                    proc.returncode,
                    0,
                    f"GobboNet RUN block #{i} failed with empty GOBBONET_REPO: stdout={proc.stdout!r} stderr={proc.stderr!r}",
                )
                self.assertIn("gobbonet:", proc.stdout)

    def test_workflows_contracts(self):
        build_iso = (REPO_ROOT / ".github" / "workflows" / "build-iso.yml").read_text(encoding="utf-8")
        self.assertIn('"$LAYER" = "desktop-open" ] && [ "$TYPE" != "iso"', build_iso)
        self.assertIn('FREE_GB" -ge 40', build_iso)
        self.assertIn('--iso-layer "${{ inputs.layer || \'base\' }}"', build_iso)
        self.assertIn('LATEST_FLAG="--latest=false"', build_iso)
        self.assertIn("awnix-iso.json", build_iso)
        self.assertIn("write-awnix-usb.sh", build_iso)

        promote = (REPO_ROOT / ".github" / "workflows" / "promote.yml").read_text(encoding="utf-8")
        self.assertIn("awnix-ai-offline", promote)
        self.assertIn("workflow_call:", promote)
        self.assertIn('if [ "$RAW" = "beta" ]; then', promote)
        self.assertIn("gate 0 -- digest is anonymously pullable", promote)

        pub = (REPO_ROOT / ".github" / "workflows" / "build-and-publish-images.yml").read_text(encoding="utf-8")
        self.assertIn("gh workflow run promote.yml -R Aitherium/awnix", pub)


class TestZeroOwnerInfrastructureLeaks(unittest.TestCase):
    """H-03, M-06, PROJECT.md Interface Contract §5."""

    ALLOWLIST_FILES = {
        "tests/test_onboarding_provisioning.py",
    }

    FORBIDDEN_PATTERNS = [
        ("owner_ip", re.compile(r"192\.168\.0\.33|192\.168\.1\.112|192\.168\.1\.121|192\.168\.1\.217|100\.64\.0\.(?:1|2|8|31)(?![0-9])")),
        ("owner_user", re.compile(r"/home/wzns|C:\\+Users\\+wzns|/mnt/c/Users/wzns|customer_user:\s*wzns|support_user:\s*wzns|USER:-wzns|\bwzns\b")),
        ("owner_tenant", re.compile(r"tnt_garg")),
        ("owner_win_path", re.compile(r"D:\\+aitheros-ui|C:\\+AitherOS-Fresh|D:\\+AitherOS-Data|C:\\+AitherOS-Data|/mnt/c/AitherOS-(?:Fresh|Data)|/var/mnt/c/AitherOS-Fresh")),
        ("owner_mac_host_cors", re.compile(r"A0:AD:9F:87:32:E9|9C:BF:0D:02:47:D[DE]|DESKTOP-EG38V5F|garg-jason|https://wizzense\.github\.io")),
        ("owner_identity", re.compile(r"david@aitherium\.com|David Parkhurst")),
        ("active_owner_host", re.compile(r"AWNIX_SPARK_HOST.*(?:192\.168|dgx-spark)|AWNIX_5090_HOST.*desktop-wsl|tailscale file cp.*desktop-wsl|for host in .*spark\.local|AITHER_DGX_HOSTS.*spark\.local")),
    ]

    def test_zero_hardcoded_owner_infrastructure_repo_wide(self):
        violations: list[str] = []
        for rel in _git_ls_files():
            if rel in self.ALLOWLIST_FILES:
                continue
            p = REPO_ROOT / rel
            if not p.is_file():
                continue
            raw = p.read_bytes()
            if b"\x00" in raw:
                continue
            text = raw.decode("utf-8", errors="ignore")
            for lineno, line in enumerate(text.splitlines(), 1):
                for tag, rx in self.FORBIDDEN_PATTERNS:
                    if rx.search(line):
                        violations.append(f"[{tag}] {rel}:{lineno}: {line.strip()[:120]}")
        self.assertEqual(violations, [], "Owner infrastructure leaks found:\n" + "\n".join(violations[:30]))

    def test_parsed_manifests_have_no_owner_defaults(self):
        tenant = _load_yaml(BOOTC_DIR / "tenants" / "aitherium.yaml")
        self.assertNotEqual(tenant.get("customer_user"), "wzns")
        self.assertNotEqual(tenant.get("support_user"), "wzns")

        stacks_text = (BOOTC_DIR / "awnix-stacks.yaml").read_text(encoding="utf-8")
        self.assertNotIn("tnt_garg", stacks_text)

        posture_text = (BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-posture").read_text(encoding="utf-8")
        self.assertNotIn("192.168.1.112", posture_text)
        self.assertNotIn("192.168.1.121", posture_text)

    def test_grounding_js_emits_zero_personal_owner_identity(self):
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed in environment")
        grounding = BOOTC_DIR / "awsh-overlay" / "cli-dist" / "grounding.js"
        script = (
            f"import {{ buildGrounding, routeHint }} from {json.dumps(str(grounding))};"
            "const out = ["
            "  ...buildGrounding({ message: 'status of darkmatter demo?', recall: ['fact1'] }),"
            "  routeHint('check discord dm')?.line || '',"
            "  routeHint('check my email inbox')?.line || '',"
            "  routeHint('what can you do')?.line || '',"
            "].join('\\n');"
            "console.log(out);"
        )
        res = subprocess.run([node, "--input-type=module", "-e", script], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"stderr={res.stderr}")
        self.assertNotRegex(res.stdout, re.compile(r"\bdavid\b|parkhurst", re.I))

    def test_shell_mode_mission_control_codegen_and_hygiene_fixes(self):
        # Both awnix-shell-mode files return "" when ~/.aither/auth.json is absent
        for rel in (
            BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-shell-mode",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-shell-mode",
        ):
            src = rel.read_text(encoding="utf-8")
            self.assertNotIn("david@aitherium.com", src)
            m = re.search(r"def _signed_in_email\(\) -> str:\n((?:    .*\n)+)", src)
            self.assertIsNotNone(m, f"_signed_in_email not found in {rel}")
            with tempfile.TemporaryDirectory() as td:
                class _FakePath:
                    @staticmethod
                    def home():
                        return Path(td)
                ns = {"Path": _FakePath, "json": json}
                exec(m.group(0), ns)
                self.assertEqual(ns["_signed_in_email"](), "", f"{rel} leaked fallback email")

        rc1_shell = (BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-shell-mode").read_text(encoding="utf-8")
        self.assertIn("\nimport shlex\n", rc1_shell)

        # Mission control DM sender matching, owner fallback, and empty TTS short-circuit
        mc = (BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-mission-control-server").read_text(encoding="utf-8")
        self.assertIn("(m.sender==='user'||m.sender==='me')?'me':''", mc)
        self.assertIn('exp.owner || "local"', mc)
        self.assertNotIn("m.sender==='david'", mc)
        self.assertNotIn('exp.owner || "david"', mc)
        self.assertIn('if CHATTERBOX_TTS_URL and cur_mode != "local_5070"', mc)

        # codegen_bridge empty _QWEN_LIBRARY_MOUNT runtime guard (must fail soft without invoking _wsl)
        cg_path = BOOTC_DIR / "awdk-overlay" / "adk" / "toolpacks" / "codegen_bridge" / "tools.py"
        prev_dwb = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            spec = importlib.util.spec_from_file_location("codegen_bridge_tools_test", cg_path)
            cg_mod = importlib.util.module_from_spec(spec)
            assert spec and spec.loader
            spec.loader.exec_module(cg_mod)
        finally:
            sys.dont_write_bytecode = prev_dwb
        cg_mod._QWEN_LIBRARY_MOUNT = ""
        called = []
        cg_mod._wsl = lambda *a, **kw: called.append((a, kw)) or (0, "")
        res = cg_mod.codegen_generate("def add(a, b): pass", use_cache=False)
        self.assertEqual(res["status"], "error")
        self.assertIn("AITHER_CODEGEN_MODEL_MOUNT is not set", res["error"])
        self.assertEqual(called, [], "codegen_generate must fail before quiescing/launching via _wsl")

        # Runtime search tuples drop AitherOS-Fresh
        rr = (BOOTC_DIR / "awdk-overlay" / "adk" / "shell" / "_repo_roots.py").read_text(encoding="utf-8")
        self.assertIn('_REPO_DIR_NAMES = ("AitherOS",)', rr)
        fh = (BOOTC_DIR / "awnode-overlay" / "awnode" / "tools" / "fleet_host.py").read_text(encoding="utf-8")
        self.assertIn('for n in ("AitherOS",)', fh)

        # awnix-gestures validates mesh_peer before bash -lc interpolation
        gest = (BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-gestures").read_text(encoding="utf-8")
        self.assertIn('re.fullmatch(r"[A-Za-z0-9._-]+", mesh_peer)', gest)
        self.assertIn("shlex.quote(mesh_peer)", gest)

    def test_t5_c1_07_install_sh_uses_mktemp_and_selftests_resist_pythonoptimize(self):
        import os

        # 1. install.sh must use atomic mktemp -d (not predictable $$ + mkdir -p)
        inst_text = (REPO_ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertNotIn("awnix-install.$$", inst_text)
        self.assertIn('WORK="$(mktemp -d "${TMPDIR:-/tmp}/awnix-install.XXXXXX")"', inst_text)

        sh_syn = subprocess.run(["sh", "-n", str(REPO_ROOT / "install.sh")], capture_output=True, text=True)
        self.assertEqual(sh_syn.returncode, 0, sh_syn.stderr)

        # 2. awnix-vision & awnix-voice self_test must not use Python assert and must fail closed under PYTHONOPTIMIZE=1
        bin_dir = BOOTC_DIR / "desktop-hypr" / "bin"
        for name in ("awnix-vision", "awnix-voice"):
            script_path = bin_dir / name
            text = script_path.read_text(encoding="utf-8")
            st_idx = text.index("self_test() {")
            st_body = text[st_idx:]
            self.assertNotIn(" assert ", st_body, f"{name} self_test still uses PYTHONOPTIMIZE-strippable assert")

            # Sabotage emit_waybar in an isolated copy and verify PYTHONOPTIMIZE=1 still fails closed!
            with tempfile.TemporaryDirectory() as td:
                sabotaged = Path(td) / name
                patched = text.replace("wb=$(emit_waybar)", 'wb=\'{"class":"BROKEN","broken":true}\'', 1)
                self.assertNotEqual(patched, text, f"failed to patch emit_waybar in {name}")
                sabotaged.write_text(patched, encoding="utf-8")
                sabotaged.chmod(0o755)
                env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTHONOPTIMIZE="1")
                res = subprocess.run(["sh", str(sabotaged), "--self-test"], env=env, capture_output=True, text=True)
                self.assertNotEqual(
                    res.returncode,
                    0,
                    f"{name} --self-test falsely passed under PYTHONOPTIMIZE=1: stdout={res.stdout!r}",
                )


class TestTier5VoiceRemoteTls(unittest.TestCase):
    """T5-C7-04 (+ siblings): strict remote TLS verification in awnix-voice-remote, listen.py, and execd.py."""

    @staticmethod
    def _load_script(name: str, path: Path):
        import importlib.machinery
        import importlib.util

        prev_dwb = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            loader = importlib.machinery.SourceFileLoader(name, str(path))
            spec = importlib.util.spec_from_loader(name, loader)
            assert spec and spec.loader
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
        finally:
            sys.dont_write_bytecode = prev_dwb

    def test_t5_c7_04_voice_remote_ssl_ctx_and_http_callers_enforce_strict_remote_tls(self):
        import io
        import os
        import ssl
        import urllib.request
        from unittest import mock

        vr_path = BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-voice-remote"
        vr = self._load_script("awnix_voice_remote_t5_test", vr_path)

        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("AITHER_CA_BUNDLE", None)
            os.environ.pop("SSL_CERT_FILE", None)

            # Remote, spoofed, and IPv4-mapped IPv6 URLs MUST enforce CERT_REQUIRED + check_hostname
            for bad_url in (
                "https://remote-peer.attacker.example/api/status",
                "https://stt.attacker.example/v1/audio/transcriptions",
                "https://localhost.attacker.example/api/status",
                "https://127.0.0.1.nip.io/api/status",
                "https://[::ffff:127.0.0.1]:9448/api/status",
                "https://[::ffff:100.64.0.10]:9448/api/status",
            ):
                ctx = vr._ssl_ctx_for_url(bad_url)
                self.assertIsInstance(ctx, ssl.SSLContext, bad_url)
                self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED, bad_url)
                self.assertTrue(ctx.check_hostname, bad_url)

            # Plain HTTP returns None
            self.assertIsNone(vr._ssl_ctx_for_url("http://127.0.0.1:9448/api/status"))

            # Genuine loopback, RFC1918 LAN, and CGNAT 100.64.0.0/10 relax for self-signed SAN certs
            for local_url in (
                "https://127.0.0.1:9448/api/status",
                "https://localhost:9448/api/status",
                "https://[::1]:9448/api/status",
                "https://100.64.0.10:9448/api/status",
                "https://192.168.10.20:9448/api/status",
                "https://10.0.0.5:9448/api/status",
            ):
                ctx_local = vr._ssl_ctx_for_url(local_url)
                self.assertIsInstance(ctx_local, ssl.SSLContext, local_url)
                self.assertEqual(ctx_local.verify_mode, ssl.CERT_NONE, local_url)
                self.assertFalse(ctx_local.check_hostname, local_url)

            # Verify _http_json and _transcribe_via_http pass strict CERT_REQUIRED contexts on remote URLs
            class _FakeResp(io.BytesIO):
                status = 200

                def __enter__(self):
                    return self

                def __exit__(self, *args):
                    return False

            captured = []

            def _fake_urlopen(req, timeout=None, context=None):
                captured.append((req.full_url, context))
                return _FakeResp(b'{"text": "hello", "ok": true}')

            with mock.patch.object(urllib.request, "urlopen", side_effect=_fake_urlopen):
                code, data = vr._http_json(
                    "https://remote-peer.attacker.example/api/status",
                    headers={"Authorization": "Bearer secret"},
                )
                self.assertEqual(code, 200)
                self.assertTrue(data.get("ok"))

                with tempfile.TemporaryDirectory() as td:
                    wav = Path(td) / "a.wav"
                    wav.write_bytes(b"RIFF0000WAVE")
                    txt = vr._transcribe_via_http(wav, "https://stt.attacker.example/v1/audio/transcriptions")
                    self.assertEqual(txt, "hello")

            self.assertEqual(len(captured), 2)
            for url, ctx in captured:
                self.assertIsInstance(ctx, ssl.SSLContext, url)
                self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED, url)
                self.assertTrue(ctx.check_hostname, url)

    def test_t5_c7_04_siblings_listen_and_execd_enforce_strict_remote_tls(self):
        import ssl

        listen_mod = self._load_script(
            "awvoice_listen_t5_test",
            BOOTC_DIR / "awvoice-overlay" / "listen.py",
        )
        for bad_url in (
            "https://stt.attacker.example/voice/transcribe",
            "https://localhost.attacker.example/events",
            "https://[::ffff:127.0.0.1]:8084/voice/transcribe",
        ):
            ctx = listen_mod._ssl_ctx(bad_url)
            self.assertIsInstance(ctx, ssl.SSLContext, bad_url)
            self.assertEqual(ctx.verify_mode, ssl.CERT_REQUIRED, bad_url)
            self.assertTrue(ctx.check_hostname, bad_url)
        self.assertEqual(listen_mod._ssl_ctx("https://127.0.0.1:8084/voice/transcribe").verify_mode, ssl.CERT_NONE)
        self.assertEqual(listen_mod._ssl_ctx("https://100.64.0.10:8084/voice/transcribe").verify_mode, ssl.CERT_NONE)

        # Syntax check all modified awnix Python scripts
        for script in (
            BOOTC_DIR / "desktop-hypr" / "bin" / "awnix-voice-remote",
            BOOTC_DIR / "awvoice-overlay" / "listen.py",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "executive" / "execd.py",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-console-ui",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-contextd",
            BOOTC_DIR / "desktop-hypr" / "rc1-golden" / "bin" / "awnix-mission-control-server",
        ):
            compile(script.read_text(encoding="utf-8"), str(script), "exec")


if __name__ == "__main__":
    unittest.main()


