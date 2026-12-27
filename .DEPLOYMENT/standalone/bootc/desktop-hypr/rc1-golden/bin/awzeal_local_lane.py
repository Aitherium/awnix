#!/usr/bin/env python3
"""Unified local LLM lane dispatcher & switcher for the local awnix host (:10000).

Reads ~/.config/awnix/model-lane.json and execs the selected engine
(awzeal-qwen4-v2 for AitherZeal-35B, or awzeal_serve.py for Bonsai 2.5 / 4B)
on the exact same loopback port (AWNIX_MODEL_PORT, default 10000) with
compatible OpenAI aliases so awsh, awdesk, and agents keep working across swaps.
"""
from __future__ import annotations

import json
import os
import pathlib
import subprocess
import sys
from typing import Any, Dict

HOME = pathlib.Path.home()
MODELS_DIR = HOME / ".local/share/awnix/models"
STATE_FILE = HOME / ".config/awnix/model-lane.json"
OMNI_DIR = HOME / "awzeal-omni"
WARM_PREFIX = HOME / ".local/state/awnix/awzeal/warm_prefixes.json"
EDITS_DIR = HOME / ".local/state/awnix/awzeal/edits"
WORLD_DIR = HOME / ".local/state/awnix/awzeal/worldmodel"
MMPROJ = MODELS_DIR / "current-mmproj.gguf"

LANES: Dict[str, Dict[str, Any]] = {
    "aitherzeal-35b": {
        "id": "aitherzeal-35b",
        "label": "AitherZeal-35B (awzeal v2)",
        "detail": "Qwen4-35B-A3B PTQ1 MoTE · 8.8 GiB VRAM · 32K ctx · TQ2 KV",
        "engine": "awzeal-qwen4-v2",
        "gguf": "Qwen4-35B-A3B-PTQ1_0-MoTE.gguf",
        "vision": False,
        "vram_gib": 8.8,
    },
    "bonsai2.5-ptq1": {
        "id": "bonsai2.5-ptq1",
        "label": "Bonsai 2.5 27B (PTQ1 + Vision)",
        "detail": "Ternary-Bonsai-2.5-27B PTQ1 · 8.1 GiB VRAM · Vision mmproj",
        "engine": "awzeal-bonsai",
        "gguf": "Ternary-Bonsai-2.5-27B-PTQ1_0.gguf",
        "vision": True,
        "vram_gib": 8.1,
    },
    "bonsai2.5-pq2": {
        "id": "bonsai2.5-pq2",
        "label": "Bonsai 2.5 27B (PQ2 + Vision)",
        "detail": "Ternary-Bonsai-2.5-27B PQ2 · 9.6 GiB VRAM · Higher precision + Vision",
        "engine": "awzeal-bonsai",
        "gguf": "Ternary-Bonsai-2.5-27B-PQ2_0.gguf",
        "vision": True,
        "vram_gib": 9.6,
    },
    "bonsai2-4b": {
        "id": "bonsai2-4b",
        "label": "Bonsai 2 4B (Ultra-Fast / Low VRAM)",
        "detail": "Ternary-Bonsai-2-4B PTQ1 · ~1.4 GiB VRAM · Max GPU headroom",
        "engine": "awzeal-bonsai",
        "gguf": "Ternary-Bonsai-2-4B-PTQ1_0.gguf",
        "vision": False,
        "vram_gib": 1.4,
    },
}

DEFAULT_LANE = "bonsai2.5-ptq1"


def read_active_lane() -> str:
    try:
        if STATE_FILE.is_file():
            d = json.loads(STATE_FILE.read_text(encoding="utf-8"))
            lane = str(d.get("lane") or "").strip()
            if lane in LANES:
                return lane
    except Exception:
        pass
    return DEFAULT_LANE


def status_dict() -> Dict[str, Any]:
    active = read_active_lane()
    items = []
    for lid, meta in LANES.items():
        gguf_path = MODELS_DIR / meta["gguf"]
        part_path = MODELS_DIR / (meta["gguf"] + ".part")
        ready = gguf_path.is_file() and gguf_path.stat().st_size > 100_000_000
        downloading = part_path.is_file()
        size_gb = round(gguf_path.stat().st_size / (1024**3), 2) if ready else (
            round(part_path.stat().st_size / (1024**3), 2) if downloading else 0.0
        )
        items.append({
            **meta,
            "active": lid == active,
            "ready": ready,
            "downloading": downloading,
            "size_gib": size_gb,
        })
    return {"active": active, "lanes": items}


def switch_lane(lane_id: str, restart: bool = True) -> Dict[str, Any]:
    if lane_id not in LANES:
        return {"ok": False, "error": f"Unknown model lane: {lane_id}"}
    meta = LANES[lane_id]
    gguf_name = meta["gguf"]
    label = meta["label"]
    gguf_path = MODELS_DIR / gguf_name
    if not gguf_path.is_file() or gguf_path.stat().st_size < 100_000_000:
        return {"ok": False, "error": f"{gguf_name} is not ready on disk yet"}
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(json.dumps({"lane": lane_id, "gguf": str(gguf_path)}, indent=2) + "\n", encoding="utf-8")
    cur = MODELS_DIR / "current.gguf"
    try:
        if cur.is_symlink() or cur.exists():
            cur.unlink()
        cur.symlink_to(gguf_path)
    except Exception:
        pass
    if restart:
        subprocess.Popen(["systemctl", "--user", "restart", "awnix-model.service"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.Popen(
            ["notify-send", "-a", "AitherOS Model", "-t", "3500", f"Switching Local LLM -> {label}", meta["detail"]],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    return {"ok": True, "lane": lane_id, "label": label}


def serve() -> int:
    lane_id = read_active_lane()
    meta = LANES.get(lane_id, LANES[DEFAULT_LANE])
    gguf_path = MODELS_DIR / meta["gguf"]
    if not gguf_path.is_file():
        lane_id = DEFAULT_LANE
        meta = LANES[DEFAULT_LANE]
        gguf_path = MODELS_DIR / meta["gguf"]
    port = str(os.environ.get("AWNIX_MODEL_PORT") or "10000")

    if meta["engine"] == "awzeal-qwen4-v2":
        lib_path = OMNI_DIR / "out-bonsai/libawzeal_qwen4_v2.so"
        cmd = [
            "/usr/bin/python3", "-u", str(OMNI_DIR / "awzeal_qwen4_v2_serve.py"),
            "--gguf", str(gguf_path),
            "--lib", str(lib_path),
            "--model-id", "aitherzeal-35b-5070",
            "--extra-aliases", "aitherzeal-35b,qwen4-35b-a3b-ptq1-mote,aither-zeal-35b,bonsai-selfhost,bonsai2.5-27b,bonsai2-27b,Ternary-Bonsai-2.5-27B-PTQ1_0",
            "--host", "127.0.0.1",
            "--port", port,
            "--max-ctx", "32768",
            "--n-slots", "2",
            "--kv-quant", "tq2",
            "--vram-headroom-gib", "1.2",
        ]
        os.execv(cmd[0], cmd)

    alias = "Ternary-Bonsai-2-4B-PTQ1_0" if lane_id == "bonsai2-4b" else (
        "Ternary-Bonsai-2.5-27B-PQ2_0" if lane_id == "bonsai2.5-pq2" else "Ternary-Bonsai-2.5-27B-PTQ1_0"
    )
    cmd = [
        "/usr/bin/python3", str(OMNI_DIR / "awzeal_serve.py"),
        "--model", str(gguf_path),
        "--alias", alias,
        "--extra-aliases", "bonsai-selfhost,bonsai2.5-27b,bonsai2-27b,bonsai2-27b-5090,aitherzeal-35b",
        "--host", "127.0.0.1",
        "--port", port,
        "--ctx", "8192",
        "--slots", "4",
        "--prefix-cache-slots", "2",
        "--warm-prefix-file", str(WARM_PREFIX),
        "--interactive-slots", "1",
        "--interactive-preempt",
        "--busy-no-think",
        "--threads", "1",
        "--edits-dir", str(EDITS_DIR),
        "--world-model-dir", str(WORLD_DIR),
        "--cuda-lib", "/opt/awzeal/out-bonsai/libawzeal_cuda.so",
    ]
    if meta.get("vision") and MMPROJ.is_file():
        cmd.extend(["--mmproj", str(MMPROJ)])
    os.execv(cmd[0], cmd)
    return 0


def main() -> int:
    args = sys.argv[1:]
    if not args or args[0] == "serve":
        return serve()
    if args[0] == "status":
        print(json.dumps(status_dict(), indent=2))
        return 0
    if args[0] == "use" and len(args) >= 2:
        res = switch_lane(args[1], restart="--no-restart" not in args)
        print(json.dumps(res))
        return 0 if res.get("ok") else 1
    print("Usage: awzeal_local_lane.py [serve|status|use <lane_id>]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
