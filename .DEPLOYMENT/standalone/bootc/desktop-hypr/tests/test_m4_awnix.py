#!/usr/bin/python3.11
"""Unit and behavioral tests for Milestone M4 Awnix deliverables (F17-backend..F33-backend)."""
from __future__ import annotations

import http.server
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zlib
from pathlib import Path

HERE = Path(__file__).resolve().parent
HYPR = HERE.parent
BOOTC = HYPR.parent


def _no_bytecode_env(base: dict[str, str]) -> dict[str, str]:
    env = dict(base)
    if not env.get("PYTHONDONTWRITEBYTECODE"):
        env["PYTHONDONTWRITEBYTECODE"] = os.environ.get("PYTHONDONTWRITEBYTECODE") or "1"
    pycache_prefix = os.environ.get("PYTHONPYCACHEPREFIX")
    if pycache_prefix:
        env.setdefault("PYTHONPYCACHEPREFIX", pycache_prefix)
    return env


class TestM4Deliverables(unittest.TestCase):
    def test_01_lf_only_and_shebang_all_m4_files(self) -> None:
        exec_scripts = [
            HYPR / "bin" / "awnix-model-serve",
            HYPR / "bin" / "awnix-vision",
            HYPR / "bin" / "awnix-voice",
            HYPR / "bin" / "awnix-bio-auth",
            HYPR / "bin" / "awnix-posture",
            HYPR / "bin" / "awnix-rc",
            HYPR / "libexec" / "awnix-voice-ctl",
            HERE / "test_m4_awnix.py",
        ]
        other_files = [
            BOOTC / "awnix-models.yaml",
            HYPR / "wireplumber" / "51-awnix-mic-priority.conf",
            HYPR / "awnix-voice-remote.service",
            HYPR / "units" / "awnix-rc.service",
        ]
        for p in exec_scripts:
            raw = p.read_bytes()
            self.assertNotIn(b"\r", raw, f"CRLF found in {p}")
            self.assertTrue(raw.startswith(b"#!"), f"Missing shebang in {p}")
        for p in other_files:
            raw = p.read_bytes()
            self.assertNotIn(b"\r", raw, f"CRLF found in {p}")

    def test_02_awnix_models_yaml_mini_yaml_and_mmproj(self) -> None:
        sys.path.insert(0, str(BOOTC))
        try:
            import importlib
            ms = importlib.import_module("awnix-model-select") if False else None
            spec = importlib.util.spec_from_file_location("awnix_model_select", BOOTC / "awnix-model-select.py")
            assert spec and spec.loader
            ms = importlib.util.module_from_spec(spec)
            prev_dont_write = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec.loader.exec_module(ms)
            finally:
                sys.dont_write_bytecode = prev_dont_write
            cfg = ms._mini_yaml((BOOTC / "awnix-models.yaml").read_text(encoding="utf-8"))
            self.assertIn("bonsai2.5-27b", cfg["models"])
            self.assertIn("bonsai2.5-27b-pq2", cfg["models"])
            self.assertNotIn("opt_in", cfg["models"]["bonsai2.5-27b-pq2"])
            self.assertEqual(cfg["models"]["bonsai2.5-27b-pq2"]["quant"], "PQ2_0")
            self.assertIn("bonsai2.5-mmproj", cfg["vision"])
            self.assertEqual(
                cfg["vision"]["bonsai2.5-mmproj"]["file"],
                "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf",
            )
        finally:
            if str(BOOTC) in sys.path:
                sys.path.remove(str(BOOTC))

    def test_03_awnix_model_serve_awzeal_and_llama_fallback(self) -> None:
        serve = HYPR / "bin" / "awnix-model-serve"
        with tempfile.TemporaryDirectory(prefix="m4-serve-") as td:
            tp = Path(td)
            home = tp / "home"
            models = home / ".local" / "share" / "awnix" / "models"
            models.mkdir(parents=True)
            (models / "current.gguf").write_bytes(b"GGUF-DATA")
            mm = models / "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf"
            mm.write_bytes(b"MMPROJ-DATA")
            (models / "current-mmproj.gguf").symlink_to(mm)

            args_file = tp / "args.txt"
            stub_zeal = tp / "stub-awzeal"
            stub_zeal.write_text(f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {str(args_file)!r}\n", encoding="utf-8")
            stub_zeal.chmod(0o755)

            stub_llama = tp / "stub-llama"
            stub_llama.write_text(f"#!/bin/sh\nprintf 'LLAMA\\n%s\\n' \"$@\" > {str(args_file)!r}\n", encoding="utf-8")
            stub_llama.chmod(0o755)

            bindir = tp / "bin"
            bindir.mkdir()
            nvsmi = bindir / "nvidia-smi"
            nvsmi.write_text("#!/bin/sh\nif [ \"$1\" = \"-L\" ]; then echo GPU0; exit 0; fi\necho 8151\n", encoding="utf-8")
            nvsmi.chmod(0o755)

            r1 = subprocess.run(
                ["sh", str(serve)],
                env=_no_bytecode_env({
                    "HOME": str(home),
                    "PATH": f"{bindir}:/usr/bin:/bin",
                    "AWNIX_AWZEAL_BIN": str(stub_zeal),
                    "AWNIX_LLAMA_SERVER": str(stub_llama),
                    "AWNIX_MODEL_PORT": "10000",
                }),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            argv = args_file.read_text(encoding="utf-8").splitlines()
            self.assertNotIn("LLAMA", argv)
            self.assertIn("--mmproj", argv)
            self.assertIn("--ctx", argv)
            self.assertNotIn("--ctx-size", argv)
            self.assertNotIn("--reasoning-budget", argv)
            ctx_idx = argv.index("--ctx") + 1
            self.assertEqual(argv[ctx_idx], "8192")  # <=9000 MiB VRAM auto-scales to 8192

            # Fallback when NVIDIA absent
            nvsmi.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
            r2 = subprocess.run(
                ["sh", str(serve)],
                env=_no_bytecode_env({
                    "HOME": str(home),
                    "PATH": f"{bindir}:/usr/bin:/bin",
                    "AWNIX_AWZEAL_BIN": str(stub_zeal),
                    "AWNIX_LLAMA_SERVER": str(stub_llama),
                    "AWNIX_MODEL_PORT": "10000",
                }),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            argv2 = args_file.read_text(encoding="utf-8").splitlines()
            self.assertEqual(argv2[0], "LLAMA")
            self.assertIn("--ctx-size", argv2)
            self.assertIn("--reasoning-budget", argv2)
            self.assertIn("--mmproj", argv2)

    def test_04_awnix_voice_voices_offline_without_api_key(self) -> None:
        voice_sh = HYPR / "bin" / "awnix-voice"
        voice_ctl = HYPR / "libexec" / "awnix-voice-ctl"
        self.assertNotIn("firefox", voice_sh.read_text(encoding="utf-8").lower())

        env = _no_bytecode_env(dict(os.environ))
        env.pop("AITHER_API_KEY", None)
        with tempfile.TemporaryDirectory(prefix="m4-voice-") as td:
            env["HOME"] = td
            env["XDG_RUNTIME_DIR"] = td
            env["AWNIX_VOICE_SYSTEM_CONFIG"] = str(Path(td) / "sys.json")
            env["AWNIX_VOICE_USER_CONFIG"] = str(Path(td) / "usr.json")

            r_sh = subprocess.run(["sh", str(voice_sh), "voices", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_sh.returncode, 0, r_sh.stderr)
            data = json.loads(r_sh.stdout)
            ids = {v["id"] for v in data["voices"]}
            self.assertIn("local:aither", ids)
            self.assertIn("chatterbox:aither", ids)

            r_ctl = subprocess.run([sys.executable, "-B", str(voice_ctl), "--self-test"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_ctl.returncode, 0, r_ctl.stderr)
            self.assertIn("SELF-TEST PASS", r_ctl.stdout)

    def test_05_awnix_vision_ask_and_waybar(self) -> None:
        vision_sh = HYPR / "bin" / "awnix-vision"
        png = bytes([
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
            0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
            0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
            0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53,
            0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,
            0x54, 0x08, 0x99, 0x63, 0xF8, 0xFF, 0xFF, 0x3F,
            0x00, 0x00, 0x03, 0x00, 0x01, 0xDD, 0x4B, 0xFB,
            0x56, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E,
            0x44, 0xAE, 0x42, 0x60, 0x82,
        ])
        received: list[dict] = []

        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): return
            def do_POST(self):
                ln = int(self.headers.get("Content-Length", "0"))
                received.append(json.loads(self.rfile.read(ln).decode("utf-8")))
                body = json.dumps({"choices": [{"message": {"content": "A single test pixel"}}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        try:
            with tempfile.TemporaryDirectory(prefix="m4-vis-") as td:
                tp = Path(td)
                img = tp / "px.png"
                img.write_bytes(png)
                env = _no_bytecode_env({
                    "HOME": str(tp),
                    "XDG_RUNTIME_DIR": str(tp),
                    "XDG_STATE_HOME": str(tp),
                    "AWVISION_URL": f"http://127.0.0.1:{srv.server_address[1]}",
                    "AWNIX_VISION_NO_AWVISION": "1",
                    "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                })
                r_ask = subprocess.run(["sh", str(vision_sh), "ask", str(img), "What is here?"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ask.returncode, 0, r_ask.stderr)
                self.assertIn("A single test pixel", r_ask.stdout)
                self.assertTrue(received)
                self.assertIn("image_url", json.dumps(received[-1]))

                r_st = subprocess.run(["sh", str(vision_sh), "--self-test"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_st.returncode, 0, r_st.stderr)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_06_awnix_bio_auth_and_posture_and_rc(self) -> None:
        bio = HYPR / "bin" / "awnix-bio-auth"
        posture = HYPR / "bin" / "awnix-posture"
        rc_sh = HYPR / "bin" / "awnix-rc"
        env = _no_bytecode_env(dict(os.environ))
        r_bio = subprocess.run([sys.executable, "-B", str(bio), "--self-test"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r_bio.returncode, 0, r_bio.stderr)

        r_pos = subprocess.run(["sh", str(posture), "--self-test"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r_pos.returncode, 0, r_pos.stderr)

        r_rc = subprocess.run(["sh", str(rc_sh), "--help"], env=env, capture_output=True, text=True, check=False)
        self.assertEqual(r_rc.returncode, 0, r_rc.stderr)

    def test_07_bio_auth_no_pil_dark_jpg_png_filters_and_ordered_passphrase(self) -> None:
        bio = HYPR / "bin" / "awnix-bio-auth"

        def chunk(tag: bytes, data: bytes) -> bytes:
            return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

        def make_png(w: int, h: int, ctype: int, rows: list[bytes], plte: bytes = b"") -> bytes:
            parts = [b"\x89PNG\r\n\x1a\n", chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, ctype, 0, 0, 0))]
            if plte:
                parts.append(chunk(b"PLTE", plte))
            parts.append(chunk(b"IDAT", zlib.compress(b"".join(rows))))
            parts.append(chunk(b"IEND", b""))
            return b"".join(parts)

        with tempfile.TemporaryDirectory(prefix="m4-bio-adv-") as td:
            tp = Path(td)
            zero_jpg = tp / "zero.jpg"
            zero_jpg.write_bytes(b"\x00" * 520)

            # Sub-filtered bright 32x32 PNG with 1px black left border
            sub_row = b"\x01" + b"\x00\x00\x00" + b"\xd2\xd2\xd2" + (b"\x00\x00\x00" * 30)
            sub_png = tp / "sub_bright.png"
            sub_png.write_bytes(make_png(32, 32, 2, [sub_row] * 32))

            # Up-filtered bright 32x32 PNG with 1px black top border
            up_png = tp / "up_bright.png"
            up_png.write_bytes(make_png(
                32, 32, 2,
                [b"\x00" + (b"\x00\x00\x00" * 32), b"\x02" + (b"\xd2\xd2\xd2" * 32)]
                + [b"\x02" + (b"\x00\x00\x00" * 32)] * 30,
            ))

            # Avg (3) and Paeth (4) filtered bright 4x4 PNGs
            avg_png = tp / "avg_bright.png"
            avg_png.write_bytes(make_png(4, 4, 2, [b"\x03" + (b"\xd0\xd0\xd0" * 4)] + [b"\x03" + (b"\x68\x68\x68" * 4)] * 3))
            paeth_png = tp / "paeth_bright.png"
            paeth_png.write_bytes(make_png(4, 4, 2, [b"\x04" + b"\xd0\xd0\xd0" + (b"\x00\x00\x00" * 3)] * 4))

            # Indexed palette PNGs (dark & bright)
            pal_dark = tp / "pal_dark.png"
            pal_dark.write_bytes(make_png(4, 4, 3, [b"\x00" + (b"\x00" * 4)] * 4, plte=b"\x02\x02\x02\xd0\xd0\xd0"))
            pal_bright = tp / "pal_bright.png"
            pal_bright.write_bytes(make_png(4, 4, 3, [b"\x00" + (b"\x01" * 4)] * 4, plte=b"\x02\x02\x02\xd0\xd0\xd0"))

            # PPM P5/P6
            dark_ppm = tp / "dark.ppm"
            dark_ppm.write_bytes(b"P6\n4 4\n255\n" + (b"\x01\x01\x01" * 16))
            bright_ppm = tp / "bright.ppm"
            bright_ppm.write_bytes(b"P5\n4 4\n255\n" + (b"\xd0" * 16))

            # Real JPEGs if PIL is available in parent env
            real_black_jpg = tp / "real_black.jpg"
            real_bright_jpg = tp / "real_bright.jpg"
            have_real_jpg = False
            try:
                from PIL import Image
                Image.new("RGB", (64, 64), (0, 0, 0)).save(real_black_jpg, format="JPEG")
                Image.new("RGB", (64, 64), (210, 210, 210)).save(real_bright_jpg, format="JPEG")
                have_real_jpg = True
            except Exception:
                pass

            # Verify under `python3.11 -s` (NO PIL!) and clean PATH (NO ffmpeg!)
            probe_code = (
                "import importlib.machinery, importlib.util, pathlib, sys; "
                f"loader = importlib.machinery.SourceFileLoader('bio_mod', {str(bio)!r}); "
                "spec = importlib.util.spec_from_loader('bio_mod', loader); "
                "m = importlib.util.module_from_spec(spec); loader.exec_module(m); "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(zero_jpg)!r})) is True; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(sub_png)!r})) is False; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(up_png)!r})) is False; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(avg_png)!r})) is False; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(paeth_png)!r})) is False; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(pal_dark)!r})) is True; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(pal_bright)!r})) is False; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(dark_ppm)!r})) is True; "
                f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(bright_ppm)!r})) is False; "
            )
            if have_real_jpg:
                probe_code += (
                    f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(real_black_jpg)!r})) is True; "
                    f"assert m.frame_is_dark_or_invalid(pathlib.Path({str(real_bright_jpg)!r})) is False; "
                )
            r_nopil = subprocess.run(
                [sys.executable, "-B", "-s", "-c", probe_code],
                env=_no_bytecode_env({"HOME": str(tp), "PATH": "/usr/bin:/bin"}),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_nopil.returncode, 0, f"python3.11 -s probe failed: {r_nopil.stderr}")

            # Self-test must also pass under -s
            r_st = subprocess.run(
                [sys.executable, "-B", "-s", str(bio), "--self-test"],
                env=_no_bytecode_env(dict(os.environ)),
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(r_st.returncode, 0, r_st.stderr)

            # Ordered passphrase check (end-to-end CLI)
            class H(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): return
                def do_POST(self):
                    n = int(self.headers.get("Content-Length", "0"))
                    self.rfile.read(n)
                    body = json.dumps({"choices": [{"message": {"content": '{"same_person": true, "live_face": true, "confidence": 0.95}'}}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                env = _no_bytecode_env({
                    "HOME": str(tp),
                    "AWNIX_BIO_CONFIG": str(tp / "bio.json"),
                    "AWNIX_BIO_FACE_REF": str(tp / "face.png"),
                    "AWNIX_VISION_URL": f"http://127.0.0.1:{srv.server_address[1]}",
                })
                r_en = subprocess.run([sys.executable, "-B", "-s", str(bio), "enroll", "--passphrase", "open aither desktop", "--frame", str(sub_png), "--no-fprintd", "--json"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_en.returncode, 0, r_en.stderr)
                r_rev = subprocess.run([sys.executable, "-B", "-s", str(bio), "verify", "--passphrase", "desktop aither open", "--frame", str(sub_png), "--no-unlock", "--json"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_rev.returncode, 1, f"Reversed passphrase unexpectedly succeeded: {r_rev.stdout}")
                r_ok = subprocess.run([sys.executable, "-B", "-s", str(bio), "verify", "--passphrase", "open aither desktop", "--frame", str(up_png), "--no-unlock", "--json"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ok.returncode, 0, r_ok.stdout + r_ok.stderr)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_08_awnix_voice_usb_mic_dangling_flag_sparse_merge_and_custom_clip(self) -> None:
        voice_sh = HYPR / "bin" / "awnix-voice"
        voice_ctl = HYPR / "libexec" / "awnix-voice-ctl"

        with tempfile.TemporaryDirectory(prefix="m4-voice-adv-") as td:
            tp = Path(td)
            bindir = tp / "bin"
            bindir.mkdir()
            calls_log = tp / "calls.log"

            # Mock pw-dump & wpctl
            (bindir / "pw-dump").write_text(
                '#!/bin/sh\necho \'[{"id":63,"type":"PipeWire:Interface:Node","info":{"props":{"media.class":"Audio/Source","node.name":"alsa_input.pci-0000_c1_00.6.acp-pdm-mach"}}}]\'\n',
                encoding="utf-8",
            )
            (bindir / "pw-dump").chmod(0o755)
            wpctl_state = tp / "wpctl_cur.txt"
            wpctl_state.write_text("alsa_input.usb-Blue_Yeti-00.mono-fallback\n", encoding="utf-8")
            (bindir / "wpctl").write_text(
                f"#!/bin/sh\nif [ \"$1\" = \"inspect\" ]; then cat {str(wpctl_state)!r}; exit 0; fi\n"
                f"echo \"wpctl $*\" >> {str(calls_log)!r}\n",
                encoding="utf-8",
            )
            (bindir / "wpctl").chmod(0o755)

            env = _no_bytecode_env({
                "HOME": str(tp),
                "XDG_RUNTIME_DIR": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "AWNIX_VOICE_SYSTEM_CONFIG": str(tp / "etc" / "voice.json"),
                "AWNIX_VOICE_USER_CONFIG": str(tp / "usr" / "voice.json"),
                "AWNIX_VOICE_SYSTEM_CLIPS_DIR": str(tp / "sys_clips"),
                "AWNIX_VOICE_USER_CLIPS_DIR": str(tp / "usr_clips"),
            })

            # 1. USB mic must NOT be clobbered
            r_usb = subprocess.run(["sh", str(voice_sh), "ensure-mic"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_usb.returncode, 0)
            self.assertFalse(calls_log.exists(), f"USB mic was clobbered: {calls_log.read_text() if calls_log.exists() else ''}")

            # Analog stereo MUST switch to 63
            wpctl_state.write_text("alsa_input.pci-0000_c1_00.6.analog-stereo\n", encoding="utf-8")
            r_ana = subprocess.run(["sh", str(voice_sh), "ensure-mic"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_ana.returncode, 0)
            self.assertIn("wpctl set-default 63", calls_log.read_text(encoding="utf-8"))

            # 2. Dangling flags must exit 2 fast (never hang)
            for flag in ("--voice", "--speed", "--exaggeration", "--ref-clip"):
                r_bad = subprocess.run(["sh", str(voice_sh), "say", flag], env=env, capture_output=True, text=True, timeout=3, check=False)
                self.assertEqual(r_bad.returncode, 2, f"Expected exit 2 for dangling {flag}, got {r_bad.returncode}")

            # 3. Sparse --user config merge preserves --system engine & voice
            r_sys = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--engine", "chatterbox", "--voice", "chatterbox:lyra", "--system", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_sys.returncode, 0, r_sys.stderr)
            r_usr = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--speed", "1.25", "--user", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_usr.returncode, 0, r_usr.stderr)
            merged = json.loads(r_usr.stdout)["config"]
            self.assertEqual(merged["engine"], "chatterbox")
            self.assertEqual(merged["voice"], "chatterbox:lyra")
            self.assertEqual(merged["speed"], 1.25)

            # 4. upload-clip symlink emits clean JSON error (no traceback)
            wav_src = tp / "demo.wav"
            wav_src.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            (tp / "usr_clips").mkdir(parents=True, exist_ok=True)
            victim = tp / "victim.txt"
            victim.write_text("KEEP", encoding="utf-8")
            (tp / "usr_clips" / "sym.wav").symlink_to(victim)
            r_sym = subprocess.run([sys.executable, "-B", str(voice_ctl), "upload-clip", "--name", "sym.wav", "--file", str(wav_src), "--user", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_sym.returncode, 1)
            self.assertNotIn("Traceback", r_sym.stderr)
            self.assertFalse(json.loads(r_sym.stderr.strip().splitlines()[-1])["ok"])
            self.assertEqual(victim.read_text(encoding="utf-8"), "KEEP")

            # 5. custom:<stem> auto-resolves ref_clip, clears on local:aither, and forwards custom:<stem> in say
            self.assertEqual(subprocess.run([sys.executable, "-B", str(voice_ctl), "upload-clip", "--name", "hero.wav", "--file", str(wav_src), "--user", "--json"], env=env, capture_output=True, text=True, check=False).returncode, 0)
            r_cust = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--voice", "custom:hero", "--user", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_cust.returncode, 0, r_cust.stderr)
            cust_cfg = json.loads(r_cust.stdout)["config"]
            self.assertEqual(cust_cfg["engine"], "custom")
            self.assertTrue(cust_cfg["ref_clip"].endswith("hero.wav"))

            # VoiceCloner mock receives custom:hero + ref_clip
            cloner_reqs: list[dict] = []

            class ClonerH(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): return
                def do_POST(self):
                    ln = int(self.headers.get("Content-Length", "0"))
                    cloner_reqs.append(json.loads(self.rfile.read(ln).decode("utf-8")))
                    import base64
                    resp = json.dumps({"success": True, "audio_b64": base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt ").decode()}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ClonerH)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                env_cl = dict(env, AWVOICE_CLONER_URL=f"http://127.0.0.1:{srv.server_address[1]}")
                r_say_cl = subprocess.run(["sh", str(voice_sh), "say", "Cloned line"], env=env_cl, capture_output=True, text=True, check=False)
                self.assertEqual(r_say_cl.returncode, 0, r_say_cl.stderr)
                self.assertTrue(cloner_reqs)
                self.assertEqual(cloner_reqs[-1]["voice"], "custom:hero")
                self.assertTrue(cloner_reqs[-1]["ref_clip"].endswith("hero.wav"))
            finally:
                srv.shutdown()
                srv.server_close()

            # Offline fallback passes --voice custom:hero to awvoice
            awvoice_log = tp / "awvoice.log"
            (bindir / "awvoice").write_text(
                f"#!/bin/sh\necho \"$*\" > {str(awvoice_log)!r}\n"
                "while [ \"$#\" -gt 0 ]; do case \"$1\" in -o) printf 'RIFF\\x24\\x00\\x00\\x00WAVEfmt ' > \"$2\"; shift 2 ;; *) shift ;; esac; done\n",
                encoding="utf-8",
            )
            (bindir / "awvoice").chmod(0o755)
            env_off = dict(env, AWVOICE_CLONER_URL="http://127.0.0.1:1", AITHER_VOICE_URL="http://127.0.0.1:1")
            r_off = subprocess.run(["sh", str(voice_sh), "say", "Offline custom"], env=env_off, capture_output=True, text=True, check=False)
            self.assertEqual(r_off.returncode, 0, r_off.stderr)
            self.assertIn("--voice custom:hero", awvoice_log.read_text(encoding="utf-8"))

            # Switching back to local:aither clears ref_clip
            r_clr = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--voice", "local:aither", "--user", "--json"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_clr.returncode, 0)
            self.assertEqual(json.loads(r_clr.stdout)["config"]["ref_clip"], "")

    def test_09_awnix_vision_dangling_flags_every_validation_and_watch_error_state(self) -> None:
        vision_sh = HYPR / "bin" / "awnix-vision"
        png = bytes([
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
            0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
            0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
            0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53,
            0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,
            0x54, 0x08, 0x99, 0x63, 0xF8, 0xFF, 0xFF, 0x3F,
            0x00, 0x00, 0x03, 0x00, 0x01, 0xDD, 0x4B, 0xFB,
            0x56, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E,
            0x44, 0xAE, 0x42, 0x60, 0x82,
        ])
        with tempfile.TemporaryDirectory(prefix="m4-vis-adv-") as td:
            tp = Path(td)
            bindir = tp / "bin"
            bindir.mkdir()
            src_png = tp / "frame.png"
            src_png.write_bytes(png)
            (bindir / "grim").write_text(
                f"#!/bin/sh\ncp {str(src_png)!r} \"$1\"\n",
                encoding="utf-8",
            )
            (bindir / "grim").chmod(0o755)
            env = _no_bytecode_env({
                "HOME": str(tp),
                "XDG_RUNTIME_DIR": str(tp),
                "XDG_STATE_HOME": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "AWNIX_VISION_NO_AWVISION": "1",
                "AWVISION_URL": "http://127.0.0.1:1",
            })
            for flag in ("--source", "--every", "--prompt"):
                r_bad = subprocess.run(["sh", str(vision_sh), "watch-start", flag], env=env, capture_output=True, text=True, timeout=3, check=False)
                self.assertEqual(r_bad.returncode, 2, f"Expected exit 2 for {flag}")
            for bad_every in ("0", "-1", "abc"):
                r_ev = subprocess.run(["sh", str(vision_sh), "watch-start", "--every", bad_every], env=env, capture_output=True, text=True, timeout=3, check=False)
                self.assertEqual(r_ev.returncode, 2, f"Expected exit 2 for --every {bad_every}")

            # Watch with dead backend must surface error state (not watching)
            r_ws = subprocess.run(["sh", str(vision_sh), "watch-start", "--source", "screen", "--every", "0.2"], env=env, capture_output=True, text=True, check=False)
            self.assertEqual(r_ws.returncode, 0, r_ws.stderr)
            try:
                deadline = time.monotonic() + 3.0
                cls = ""
                while time.monotonic() < deadline:
                    wb = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=env, capture_output=True, text=True, check=False)
                    if wb.returncode == 0 and wb.stdout.strip():
                        cls = json.loads(wb.stdout).get("class", "")
                        if cls == "error":
                            break
                    time.sleep(0.1)
                self.assertEqual(cls, "error", f"Dead backend masked as class={cls!r}")
            finally:
                subprocess.run(["sh", str(vision_sh), "watch-stop"], env=env, capture_output=True, text=True, check=False)

    def test_10_awnix_posture_mesh_peers_llm_url_and_grep_flags(self) -> None:
        posture_sh = HYPR / "bin" / "awnix-posture"

        class ModelsH(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): return
            def do_GET(self):
                body = json.dumps({"data": [{"id": "deepseek-v4-flash"}]}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ModelsH)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        peer_port = srv.server_address[1]
        try:
            with tempfile.TemporaryDirectory(prefix="m4-pos-adv-") as td:
                tp = Path(td)
                mesh_json = tp / "mesh.json"
                mesh_json.write_text(json.dumps({"peers": [{"name": "spark-mesh", "host": "127.0.0.1", "port": peer_port, "role": "mesh-spark-deepseek"}]}), encoding="utf-8")
                sf = tp / "active-posture.json"
                rf = tp / "router-posture.env"
                env = _no_bytecode_env({
                    "HOME": str(tp),
                    "PATH": "/usr/bin:/bin",
                    "AWPOOL_STATE_FILE": str(sf),
                    "AWPOOL_ROUTER_ENV": str(rf),
                    "AWPOOL_POSTURES_FILE": str(tp / "none.json"),
                    "AWNIX_MESH_STATUS_FILE": str(mesh_json),
                    "AWNIX_POSTURE_NO_LAN": "1",
                })

                # 1. Dynamic mesh_peers must be probed and appear online in endpoints
                t0 = time.monotonic()
                r_dev = subprocess.run(["sh", str(posture_sh), "devices", "--json"], env=env, capture_output=True, text=True, check=False)
                dt = time.monotonic() - t0
                self.assertEqual(r_dev.returncode, 0, r_dev.stderr)
                self.assertLessEqual(dt, 2.5)
                devs = json.loads(r_dev.stdout)
                matched = [e for e in devs["endpoints"] if e["host"] == "127.0.0.1" and e["port"] == peer_port]
                self.assertTrue(matched and matched[0]["online"], f"Dynamic mesh peer not probed: {devs['endpoints']}")

                # 2. heavy-moe selects online deepseek peer URL (not hardcoded :10000)
                r_hm = subprocess.run(["sh", str(posture_sh), "apply", "heavy-moe", "--json"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_hm.returncode, 0, r_hm.stderr)
                router_txt = rf.read_text(encoding="utf-8")
                self.assertIn(f"AITHER_LLM_URL=http://127.0.0.1:{peer_port}/v1", router_txt)

                # 3. quiet parks local inference (empty AITHER_LLM_URL)
                r_q = subprocess.run(["sh", str(posture_sh), "apply", "quiet", "--json"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_q.returncode, 0, r_q.stderr)
                self.assertIn("AITHER_LLM_URL=\n", rf.read_text(encoding="utf-8"))

                # 4. awpool output preserved when awpool succeeds
                bindir = tp / "bin"
                bindir.mkdir()
                (bindir / "awpool").write_text(
                    "#!/bin/sh\n"
                    f"printf '{{\"posture\":\"heavy-moe\"}}\\n' > {str(sf)!r}\n"
                    f"printf 'AWPOOL_POSTURE=heavy-moe\\nAITHER_LLM_URL=http://10.77.0.5:8114/v1\\n' > {str(rf)!r}\n",
                    encoding="utf-8",
                )
                (bindir / "awpool").chmod(0o755)
                env_aw = dict(env, PATH=f"{bindir}:/usr/bin:/bin")
                r_aw = subprocess.run(["sh", str(posture_sh), "apply", "heavy-moe", "--json"], env=env_aw, capture_output=True, text=True, check=False)
                self.assertEqual(r_aw.returncode, 0, r_aw.stderr)
                self.assertIn("AITHER_LLM_URL=http://10.77.0.5:8114/v1", rf.read_text(encoding="utf-8"))
                self.assertIn("127.0.0.1:8092", json.loads(sf.read_text(encoding="utf-8"))["protected_endpoints"])

                # 5. Flag-like posture name '-v' fails cleanly without grep Usage
                r_flag = subprocess.run(["sh", str(posture_sh), "apply", "-v"], env=env, capture_output=True, text=True, check=False)
                self.assertEqual(r_flag.returncode, 2)
                self.assertNotIn("Usage: grep", r_flag.stderr)
        finally:
            srv.shutdown()
            srv.server_close()

    def test_11_m4_r3_error_toggle_voice_override_and_symlink_listing(self) -> None:
        vision_sh = HYPR / "bin" / "awnix-vision"
        voice_sh = HYPR / "bin" / "awnix-voice"
        voice_ctl = HYPR / "libexec" / "awnix-voice-ctl"
        png = bytes([
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
            0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
            0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
            0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53,
            0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,
            0x54, 0x08, 0x99, 0x63, 0xF8, 0xFF, 0xFF, 0x3F,
            0x00, 0x00, 0x03, 0x00, 0x01, 0xDD, 0x4B, 0xFB,
            0x56, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E,
            0x44, 0xAE, 0x42, 0x60, 0x82,
        ])

        with tempfile.TemporaryDirectory(prefix="m4-r3-") as td:
            tp = Path(td)
            bindir = tp / "bin"
            bindir.mkdir()

            # 1. awnix-vision watch-toggle stops a live watcher in "error" state
            src_png = tp / "frame.png"
            src_png.write_bytes(png)
            (bindir / "grim").write_text(f"#!/bin/sh\ncp {str(src_png)!r} \"$1\"\n", encoding="utf-8")
            (bindir / "grim").chmod(0o755)
            vis_env = _no_bytecode_env({
                "HOME": str(tp),
                "XDG_RUNTIME_DIR": str(tp),
                "XDG_STATE_HOME": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "AWNIX_VISION_NO_AWVISION": "1",
                "AWVISION_URL": "http://127.0.0.1:1",
            })
            r_ws = subprocess.run(["sh", str(vision_sh), "watch-start", "--source", "screen", "--every", "0.2"], env=vis_env, capture_output=True, text=True, check=False)
            self.assertEqual(r_ws.returncode, 0, r_ws.stderr)
            pid_file = tp / "awnix-vision" / "watch.pid"
            watch_pid = None
            try:
                deadline = time.monotonic() + 3.0
                cls = ""
                while time.monotonic() < deadline:
                    wb = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=vis_env, capture_output=True, text=True, check=False)
                    if wb.returncode == 0 and wb.stdout.strip():
                        cls = json.loads(wb.stdout).get("class", "")
                        if cls == "error":
                            break
                    time.sleep(0.1)
                self.assertEqual(cls, "error")
                self.assertTrue(pid_file.is_file())
                watch_pid = int(pid_file.read_text(encoding="utf-8").strip())
                os.kill(watch_pid, 0)  # Alive before toggle

                r_tog = subprocess.run(["sh", str(vision_sh), "watch-toggle", "--source", "screen", "--every", "0.2"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_tog.returncode, 0, r_tog.stderr)
                self.assertFalse(pid_file.exists(), "watch.pid remained after watch-toggle in error state")

                stop_deadline = time.monotonic() + 1.5
                alive = True
                while time.monotonic() < stop_deadline:
                    try:
                        os.kill(watch_pid, 0)
                        time.sleep(0.05)
                    except ProcessLookupError:
                        alive = False
                        break
                self.assertFalse(alive, f"Watcher PID {watch_pid} still alive after watch-toggle")
                wb_after = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(json.loads(wb_after.stdout)["class"], "ready")
            finally:
                subprocess.run(["sh", str(vision_sh), "watch-stop"], env=vis_env, capture_output=True, text=True, check=False)
                if watch_pid is not None:
                    try:
                        os.kill(watch_pid, 9)
                    except ProcessLookupError:
                        pass

            # 2. --voice override does not leak persisted custom:hero ref_clip in say or test-say
            wav_src = tp / "clip.wav"
            wav_src.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            awvoice_log = tp / "awvoice.log"
            (bindir / "awvoice").write_text(
                f"#!/bin/sh\necho \"$*\" >> {str(awvoice_log)!r}\n"
                "while [ \"$#\" -gt 0 ]; do case \"$1\" in -o) printf 'RIFF\\x24\\x00\\x00\\x00WAVEfmt ' > \"$2\"; shift 2 ;; *) shift ;; esac; done\n",
                encoding="utf-8",
            )
            (bindir / "awvoice").chmod(0o755)

            cloner_reqs: list[dict] = []

            class ClonerH(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): return
                def do_POST(self):
                    ln = int(self.headers.get("Content-Length", "0"))
                    cloner_reqs.append(json.loads(self.rfile.read(ln).decode("utf-8")))
                    import base64
                    resp = json.dumps({"success": True, "audio_b64": base64.b64encode(b"RIFF\x24\x00\x00\x00WAVEfmt ").decode()}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)

            srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), ClonerH)
            threading.Thread(target=srv.serve_forever, daemon=True).start()
            try:
                v_env = _no_bytecode_env({
                    "HOME": str(tp),
                    "XDG_RUNTIME_DIR": str(tp),
                    "PATH": f"{HYPR / 'bin'}:{bindir}:/usr/bin:/bin",
                    "AWNIX_VOICE_SYSTEM_CONFIG": str(tp / "etc" / "voice.json"),
                    "AWNIX_VOICE_USER_CONFIG": str(tp / "usr" / "voice.json"),
                    "AWNIX_VOICE_SYSTEM_CLIPS_DIR": str(tp / "sys_clips"),
                    "AWNIX_VOICE_USER_CLIPS_DIR": str(tp / "usr_clips"),
                    "AWVOICE_CLONER_URL": f"http://127.0.0.1:{srv.server_address[1]}",
                    "AITHER_VOICE_URL": "http://127.0.0.1:1",
                })
                for cname in ("hero.wav", "other.wav"):
                    r_up = subprocess.run([sys.executable, "-B", str(voice_ctl), "upload-clip", "--name", cname, "--file", str(wav_src), "--user", "--json"], env=v_env, capture_output=True, text=True, check=False)
                    self.assertEqual(r_up.returncode, 0, r_up.stderr)
                r_set = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--voice", "custom:hero", "--user", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_set.returncode, 0, r_set.stderr)

                r_say_local = subprocess.run(["sh", str(voice_sh), "say", "--voice", "local:aither", "Speak local override"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_say_local.returncode, 0, r_say_local.stderr)
                self.assertEqual(cloner_reqs, [], f"awnix-voice say --voice local:aither leaked ref_clip to VoiceCloner: {cloner_reqs}")
                self.assertIn("--voice local:aither", awvoice_log.read_text(encoding="utf-8"))

                r_ts_local = subprocess.run([sys.executable, "-B", str(voice_ctl), "test-say", "--voice", "local:aither", "--text", "Ctl local override", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ts_local.returncode, 0, r_ts_local.stderr)
                self.assertTrue(json.loads(r_ts_local.stdout)["ok"])
                self.assertEqual(cloner_reqs, [], f"awnix-voice-ctl test-say --voice local:aither leaked ref_clip to VoiceCloner: {cloner_reqs}")

                # Explicit --voice custom:other resolves other.wav without leaking hero.wav
                r_say_other = subprocess.run(["sh", str(voice_sh), "say", "--voice", "custom:other", "Speak other custom"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_say_other.returncode, 0, r_say_other.stderr)
                self.assertEqual(len(cloner_reqs), 1)
                self.assertEqual(cloner_reqs[-1]["voice"], "custom:other")
                self.assertTrue(cloner_reqs[-1].get("ref_clip", "").endswith("other.wav"))

                r_ts_other = subprocess.run([sys.executable, "-B", str(voice_ctl), "test-say", "--voice", "custom:other", "--text", "Ctl other custom", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ts_other.returncode, 0, r_ts_other.stderr)
                self.assertEqual(len(cloner_reqs), 2)
                self.assertEqual(cloner_reqs[-1]["voice"], "custom:other")
                self.assertTrue(cloner_reqs[-1].get("ref_clip", "").endswith("other.wav"))

                # Explicit --ref-clip "" overrides persisted cfg["ref_clip"]
                r_ts_empty_clip = subprocess.run([sys.executable, "-B", str(voice_ctl), "test-say", "--ref-clip", "", "--text", "No ref clip", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ts_empty_clip.returncode, 0, r_ts_empty_clip.stderr)
                self.assertEqual(len(cloner_reqs), 3)
                self.assertNotIn("ref_clip", cloner_reqs[-1])

                # 3. voices --json and status --json exclude symlinked clips consistent with set
                real_clip = tp / "usr_clips" / "real_clip.wav"
                real_clip.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
                (tp / "usr_clips" / "sym_real.wav").symlink_to(real_clip)

                r_vo = subprocess.run([sys.executable, "-B", str(voice_ctl), "voices", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_vo.returncode, 0, r_vo.stderr)
                vo_ids = {v["id"] for v in json.loads(r_vo.stdout)["voices"]}
                self.assertIn("custom:real_clip", vo_ids)
                self.assertNotIn("custom:sym_real", vo_ids)

                r_sym_set = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--voice", "custom:sym_real", "--user", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_sym_set.returncode, 1)

                r_st = subprocess.run([sys.executable, "-B", str(voice_ctl), "status", "--json"], env=v_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_st.returncode, 0, r_st.stderr)
                clip_names = {c["name"] for c in json.loads(r_st.stdout)["ref_clips"]}
                self.assertIn("real_clip.wav", clip_names)
                self.assertNotIn("sym_real.wav", clip_names)
            finally:
                srv.shutdown()
                srv.server_close()

    def test_12_m4_r4_stale_error_toggle_clip_precedence_and_refclip_symlink(self) -> None:
        vision_sh = HYPR / "bin" / "awnix-vision"
        voice_ctl = HYPR / "libexec" / "awnix-voice-ctl"
        png = bytes([
            0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A,
            0x00, 0x00, 0x00, 0x0D, 0x49, 0x48, 0x44, 0x52,
            0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01,
            0x08, 0x02, 0x00, 0x00, 0x00, 0x90, 0x77, 0x53,
            0xDE, 0x00, 0x00, 0x00, 0x0C, 0x49, 0x44, 0x41,
            0x54, 0x08, 0x99, 0x63, 0xF8, 0xFF, 0xFF, 0x3F,
            0x00, 0x00, 0x03, 0x00, 0x01, 0xDD, 0x4B, 0xFB,
            0x56, 0x00, 0x00, 0x00, 0x00, 0x49, 0x45, 0x4E,
            0x44, 0xAE, 0x42, 0x60, 0x82,
        ])

        with tempfile.TemporaryDirectory(prefix="m4-r4-") as td:
            tp = Path(td)
            bindir = tp / "bin"
            bindir.mkdir()
            src_png = tp / "frame.png"
            src_png.write_bytes(png)
            (bindir / "grim").write_text(f"#!/bin/sh\ncp {str(src_png)!r} \"$1\"\n", encoding="utf-8")
            (bindir / "grim").chmod(0o755)

            # Mock VLM server so watch-start reaches "watching"
            class MockVlm(http.server.BaseHTTPRequestHandler):
                def log_message(self, *a): return
                def do_POST(self):
                    ln = int(self.headers.get("Content-Length", "0"))
                    _ = self.rfile.read(ln)
                    resp = json.dumps({"choices": [{"message": {"content": "Screen ok"}}]}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(resp)))
                    self.end_headers()
                    self.wfile.write(resp)

            vlm_srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), MockVlm)
            threading.Thread(target=vlm_srv.serve_forever, daemon=True).start()
            vis_env = _no_bytecode_env({
                "HOME": str(tp),
                "XDG_RUNTIME_DIR": str(tp),
                "XDG_STATE_HOME": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "AWNIX_VISION_NO_AWVISION": "1",
                "AWVISION_URL": f"http://127.0.0.1:{vlm_srv.server_address[1]}/v1",
            })
            vdir = tp / "awnix-vision"
            vdir.mkdir(parents=True, exist_ok=True)
            pid_file = vdir / "watch.pid"
            state_file = vdir / "state"

            def _stop_watcher(expected_pid: int | None = None) -> None:
                subprocess.run(["sh", str(vision_sh), "watch-stop"], env=vis_env, capture_output=True, text=True, check=False)
                if expected_pid is not None:
                    deadline = time.monotonic() + 1.5
                    while time.monotonic() < deadline:
                        try:
                            os.kill(expected_pid, 0)
                            time.sleep(0.05)
                        except ProcessLookupError:
                            return
                    try:
                        os.kill(expected_pid, 9)
                    except ProcessLookupError:
                        pass

            try:
                # 1a. state="error" + stale dead watch.pid -> watch-toggle starts watcher
                state_file.write_text("error\n", encoding="utf-8")
                pid_file.write_text("999999\n", encoding="utf-8")
                r_stale = subprocess.run(["sh", str(vision_sh), "watch-toggle", "--source", "screen", "--every", "0.2"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_stale.returncode, 0, r_stale.stderr)
                self.assertTrue(pid_file.is_file(), "watch.pid missing after watch-toggle from stale dead error state")
                wpid_1 = int(pid_file.read_text(encoding="utf-8").strip())
                self.assertNotEqual(wpid_1, 999999)
                os.kill(wpid_1, 0)
                wb_1 = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(json.loads(wb_1.stdout)["class"], "watching")
                _stop_watcher(wpid_1)

                # 1b. Failed oneshot region (state="error", no watch.pid) -> watch-toggle starts watcher
                r_reg = subprocess.run(["sh", str(vision_sh), "region"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_reg.returncode, 1)
                self.assertFalse(pid_file.exists())
                wb_err = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(json.loads(wb_err.stdout)["class"], "error")

                r_one = subprocess.run(["sh", str(vision_sh), "watch-toggle", "--source", "screen", "--every", "0.2"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_one.returncode, 0, r_one.stderr)
                self.assertTrue(pid_file.is_file(), "watch.pid missing after watch-toggle from oneshot error state")
                wpid_2 = int(pid_file.read_text(encoding="utf-8").strip())
                os.kill(wpid_2, 0)
                wb_2 = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=vis_env, capture_output=True, text=True, check=False)
                self.assertEqual(json.loads(wb_2.stdout)["class"], "watching")
                _stop_watcher(wpid_2)

                # 1c. Live watcher in "error" -> watch-toggle still stops it cleanly -> "ready"
                err_env = dict(vis_env, AWVISION_URL="http://127.0.0.1:1")
                r_ws_err = subprocess.run(["sh", str(vision_sh), "watch-start", "--source", "screen", "--every", "0.2"], env=err_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_ws_err.returncode, 0, r_ws_err.stderr)
                wpid_3 = int(pid_file.read_text(encoding="utf-8").strip())
                deadline = time.monotonic() + 3.0
                cls = ""
                while time.monotonic() < deadline:
                    wb_c = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=err_env, capture_output=True, text=True, check=False)
                    if wb_c.returncode == 0 and wb_c.stdout.strip():
                        cls = json.loads(wb_c.stdout).get("class", "")
                        if cls == "error":
                            break
                    time.sleep(0.1)
                self.assertEqual(cls, "error")
                r_tog_live = subprocess.run(["sh", str(vision_sh), "watch-toggle", "--source", "screen", "--every", "0.2"], env=err_env, capture_output=True, text=True, check=False)
                self.assertEqual(r_tog_live.returncode, 0, r_tog_live.stderr)
                self.assertFalse(pid_file.exists())
                _stop_watcher(wpid_3)
                wb_live_after = subprocess.run(["sh", str(vision_sh), "status", "--waybar"], env=err_env, capture_output=True, text=True, check=False)
                self.assertEqual(json.loads(wb_live_after.stdout)["class"], "ready")
            finally:
                _stop_watcher()
                vlm_srv.shutdown()
                vlm_srv.server_close()

            # 2. usr_clips/shared.wav takes precedence over sys_clips/shared.wav in voices --json, status --json, and set
            sys_clips = tp / "sys_clips"
            usr_clips = tp / "usr_clips"
            sys_clips.mkdir(parents=True, exist_ok=True)
            usr_clips.mkdir(parents=True, exist_ok=True)
            sys_shared = sys_clips / "shared.wav"
            usr_shared = usr_clips / "shared.wav"
            sys_shared.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt sys")
            usr_shared.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt usr")

            v_env = _no_bytecode_env({
                "HOME": str(tp),
                "XDG_RUNTIME_DIR": str(tp),
                "PATH": f"{HYPR / 'bin'}:{bindir}:/usr/bin:/bin",
                "AWNIX_VOICE_SYSTEM_CONFIG": str(tp / "etc" / "voice.json"),
                "AWNIX_VOICE_USER_CONFIG": str(tp / "usr" / "voice.json"),
                "AWNIX_VOICE_SYSTEM_CLIPS_DIR": str(sys_clips),
                "AWNIX_VOICE_USER_CLIPS_DIR": str(usr_clips),
            })
            r_vo = subprocess.run([sys.executable, "-B", str(voice_ctl), "voices", "--json"], env=v_env, capture_output=True, text=True, check=False)
            self.assertEqual(r_vo.returncode, 0, r_vo.stderr)
            shared_entries = [v for v in json.loads(r_vo.stdout)["voices"] if v["id"] == "custom:shared"]
            self.assertEqual(len(shared_entries), 1)
            self.assertEqual(shared_entries[0]["ref_clip"], str(usr_shared))

            r_st = subprocess.run([sys.executable, "-B", str(voice_ctl), "status", "--json"], env=v_env, capture_output=True, text=True, check=False)
            self.assertEqual(r_st.returncode, 0, r_st.stderr)
            shared_clips = [c for c in json.loads(r_st.stdout)["ref_clips"] if c["name"] == "shared.wav"]
            self.assertEqual([c["scope"] for c in shared_clips], ["user", "system"])

            r_set = subprocess.run([sys.executable, "-B", str(voice_ctl), "set", "--voice", "custom:shared", "--user", "--json"], env=v_env, capture_output=True, text=True, check=False)
            self.assertEqual(r_set.returncode, 0, r_set.stderr)
            self.assertEqual(json.loads(r_set.stdout)["config"]["ref_clip"], str(usr_shared))

            # 3. set --ref-clip <symlink> fails with rc=1 and does not persist symlink
            real_clip = usr_clips / "real_clip.wav"
            real_clip.write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
            sym_real = usr_clips / "sym_real.wav"
            sym_real.symlink_to(real_clip)
            sym_dangling = usr_clips / "sym_dangling.wav"
            sym_dangling.symlink_to(usr_clips / "missing.wav")

            for sym_voice, sym_path in (("custom:sym_real", sym_real), ("custom:sym_dangling", sym_dangling)):
                r_sym = subprocess.run(
                    [sys.executable, "-B", str(voice_ctl), "set", "--voice", sym_voice, "--ref-clip", str(sym_path), "--user", "--json"],
                    env=v_env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(r_sym.returncode, 1, r_sym.stdout)
                self.assertFalse(json.loads(r_sym.stderr)["ok"])

            persisted = json.loads((tp / "usr" / "voice.json").read_text(encoding="utf-8"))
            self.assertEqual(persisted["voice"], "custom:shared")
            self.assertEqual(persisted["ref_clip"], str(usr_shared))


class TestM5DesktopUXF62F65(unittest.TestCase):
    def _load_script(self, path: Path, name: str):
        import importlib.machinery
        import importlib.util

        loader = importlib.machinery.SourceFileLoader(name, str(path))
        spec = importlib.util.spec_from_loader(name, loader)
        self.assertIsNotNone(spec)
        assert spec is not None
        mod = importlib.util.module_from_spec(spec)
        prev = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            loader.exec_module(mod)
        finally:
            sys.dont_write_bytecode = prev
        return mod

    def test_f62_chromium_session_policy_and_password_store_basic(self) -> None:
        sess_file = HYPR / "chromium" / "awnix-session.json"
        self.assertTrue(sess_file.is_file())
        raw = sess_file.read_bytes()
        self.assertNotIn(b"\r", raw)
        self.assertEqual(json.loads(raw.decode("utf-8")), {"RestoreOnStartup": 1})

        cf_txt = (BOOTC / "Containerfile.awnix-hypr").read_text(encoding="utf-8")
        self.assertIn(
            "COPY desktop-hypr/chromium/awnix-session.json "
            "/etc/chromium/policies/managed/awnix-session.json",
            cf_txt,
        )

        browser_sh = HYPR / "bin" / "awnix-browser"
        syn = subprocess.run(
            ["bash", "-n", str(browser_sh)],
            env=_no_bytecode_env(dict(os.environ)),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(syn.returncode, 0, syn.stderr)
        b_txt = browser_sh.read_text(encoding="utf-8")
        self.assertEqual(b_txt.count("--password-store=basic"), 2)
        self.assertIn("AWNIX_AWCONNECT_DIR", b_txt)
        self.assertLess(
            b_txt.index("/usr/share/awnix/awconnect"),
            b_txt.index(".local/share/awconnect"),
        )

        with tempfile.TemporaryDirectory(prefix="f62-browser-") as td:
            tp = Path(td)
            bindir = tp / "bin"
            bindir.mkdir()
            args_out = tp / "args.txt"
            chrom = bindir / "chromium"
            chrom.write_text(
                f"#!/bin/sh\nprintf '%s\\n' \"$@\" > {str(args_out)!r}\n",
                encoding="utf-8",
            )
            chrom.chmod(0o755)
            ext_dir = tp / ".local" / "share" / "awconnect"
            ext_dir.mkdir(parents=True)
            (ext_dir / "manifest.json").write_text('{"manifest_version":3}', encoding="utf-8")
            env = _no_bytecode_env({
                "HOME": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
                "AWNIX_AWCONNECT_DIR": str(ext_dir),
            })
            r1 = subprocess.run(
                ["sh", str(browser_sh), "https://example.org"],
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(r1.returncode, 0, r1.stderr)
            argv1 = args_out.read_text(encoding="utf-8").splitlines()
            self.assertIn("--password-store=basic", argv1)
            self.assertIn("--ozone-platform=wayland", argv1)
            self.assertIn("--force-dark-mode", argv1)
            self.assertIn(f"--load-extension={ext_dir}", argv1)

            (ext_dir / "manifest.json").unlink()
            env_no_override = _no_bytecode_env({
                "HOME": str(tp),
                "PATH": f"{bindir}:/usr/bin:/bin",
            })
            r2 = subprocess.run(
                ["sh", str(browser_sh), "https://example.org"],
                env=env_no_override,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            self.assertEqual(r2.returncode, 0, r2.stderr)
            argv2 = args_out.read_text(encoding="utf-8").splitlines()
            self.assertIn("--password-store=basic", argv2)
            self.assertNotIn(f"--load-extension={ext_dir}", argv2)

    def test_f63_palette_clipboard_watcher_signature_and_auto_paste(self) -> None:
        pal_path = HYPR / "bin" / "awnix-palette"
        clip_path = HYPR / "bin" / "awnix-clipboard"
        pal_txt = pal_path.read_text(encoding="utf-8")
        self.assertIn("GLib.timeout_add(700", pal_txt)
        self.assertIn("Gio.File.new_for_path", pal_txt)
        self.assertIn("--auto-paste", pal_txt)
        self.assertIn("close-request", pal_txt)

        pal_mod = self._load_script(pal_path, "awnix_palette_f63")
        clip_mod = self._load_script(clip_path, "awnix_clipboard_f63")

        self.assertEqual(
            pal_mod.clipboard_paste_shortcut('{"class": "foot"}'),
            "CTRL SHIFT, V, activewindow",
        )
        self.assertEqual(
            pal_mod.clipboard_paste_shortcut('{"class": "awnix-awsh"}'),
            "CTRL SHIFT, V, activewindow",
        )
        self.assertEqual(
            pal_mod.clipboard_paste_shortcut('{"class": "chromium"}'),
            "CTRL, V, activewindow",
        )

        sent: list[list[str]] = []
        self.assertTrue(
            pal_mod.paste_into_active_window(
                delay_s=0.0,
                active_window_json='{"class": "awnix-pwsh"}',
                dispatch_fn=lambda cmd: sent.append(cmd),
            )
        )
        self.assertEqual(sent, [["sendshortcut", "CTRL SHIFT, V, activewindow"]])

        with tempfile.TemporaryDirectory(prefix="f63-sig-") as td:
            dd = Path(td)
            clip_mod.store_text("first", data_dir=dd)
            s1 = pal_mod.clipboard_db_signature(clip_mod, data_dir=dd)
            time.sleep(0.01)
            clip_mod.store_text("second", data_dir=dd)
            s2 = pal_mod.clipboard_db_signature(clip_mod, data_dir=dd)
            self.assertNotEqual(s1, s2)
            self.assertEqual((s2[1], s2[3]), (2, 2))
            time.sleep(0.01)
            clip_mod.store_text("first", data_dir=dd)
            s3 = pal_mod.clipboard_db_signature(clip_mod, data_dir=dd)
            self.assertEqual((s3[1], s3[3]), (2, 2))
            self.assertGreater(s3[2], s2[2])

    def test_f65_palette_pangocairo_radial_icons_and_self_test(self) -> None:
        pal_path = HYPR / "bin" / "awnix-palette"
        pal_txt = pal_path.read_text(encoding="utf-8")
        self.assertIn("PangoCairo.create_layout", pal_txt)
        self.assertIn("draw_fallback_vector_icon", pal_txt)

        pal_mod = self._load_script(pal_path, "awnix_palette_f65")
        _pango, pango_cairo = pal_mod._load_pangocairo()
        if pango_cairo is not None:
            self.assertEqual(pal_mod.check_radial_glyphs_pango(["A", "B"]), [])
            if pal_mod.pango_has_font_family("Symbols Nerd Font Mono"):
                glyphs = [s["glyph"] for s in pal_mod.RADIAL_SLICES]
                self.assertEqual(pal_mod.check_radial_glyphs_pango(glyphs), [])

        res = subprocess.run(
            [sys.executable, "-B", str(pal_path), "--self-test"],
            env=_no_bytecode_env(dict(os.environ)),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("PASS", res.stdout)

    def test_f64_compact_cards_tts_pid_and_amd_dmic_vad(self) -> None:
        hconf = (HYPR / "hyprland.conf").read_text(encoding="utf-8")
        for line in hconf.splitlines():
            if "size 56% 60%" in line or "windowrulev2 = center," in line:
                self.assertNotIn("awnix\\.vision", line)
        self.assertIn(
            "windowrulev2 = float, "
            "class:^(com\\.aitherium\\.awnix\\.(vision|voice)|awnix-(vision|voice|voice-card))$",
            hconf,
        )
        self.assertIn(
            "windowrulev2 = size 440 280, class:^(com\\.aitherium\\.awnix\\.vision|awnix-vision)$",
            hconf,
        )
        self.assertIn(
            "windowrulev2 = size 440 240, "
            "class:^(com\\.aitherium\\.awnix\\.voice|awnix-voice|awnix-voice-card)$",
            hconf,
        )

        vision_sh = HYPR / "bin" / "awnix-vision"
        v_txt = vision_sh.read_text(encoding="utf-8")
        self.assertIn("TTS_PID_FILE=", v_txt)
        self.assertIn("win.set_default_size(440, 280)", v_txt)
        self.assertIn("Gtk.WindowHandle()", v_txt)
        self.assertIn("close-request", v_txt)
        self.assertIn("GLib.set_prgname(\"awnix-vision\")", v_txt)
        env = _no_bytecode_env(dict(os.environ))
        r_vis = subprocess.run(
            ["sh", str(vision_sh), "--self-test"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(r_vis.returncode, 0, r_vis.stderr)

        voice_sh = HYPR / "bin" / "awnix-voice"
        vo_txt = voice_sh.read_text(encoding="utf-8")
        self.assertIn("TTS_PID_FILE=", vo_txt)
        self.assertIn("win.set_default_size(440, 240)", vo_txt)
        self.assertIn("GLib.set_prgname(\"awnix-voice\")", vo_txt)
        self.assertIn("close-request", vo_txt)
        r_vo = subprocess.run(
            ["sh", str(voice_sh), "--self-test"],
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        self.assertEqual(r_vo.returncode, 0, r_vo.stderr)
        self.assertIn("PASS", r_vo.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
