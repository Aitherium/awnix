#!/usr/bin/python3.11
"""Choose a model this box can run, and print how to fetch it.

Config-driven: everything about WHICH models exist lives in awnix-models.yaml, so adding
one is an entry there and nothing here or in the launcher changes. The previous design
hardcoded a single model in a shell script, which made "run something smaller" or "run one
of our own models" an edit to the launcher.

Two jobs, kept apart so each can be tested:

    select   given a memory budget, pick the largest model in the default ladder that
             fits -- or say plainly that none does
    plan     given a model id, emit the URLs, the output filename, and whether the parts
             need concatenating

It prints a plan; it does not download. The shell script fetches, because curl with
resume and progress is better at that than urllib, and because a selector that also
downloads cannot be tested without downloading.

    awnix-model-select.py --budget-mb 4096          # what fits?
    awnix-model-select.py --model gemma4-12b --plan # how do I get it?
    awnix-model-select.py --list
    awnix-model-select.py --self-test
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CATALOG = Path(os.environ.get("AWNIX_MODELS_YAML", HERE / "awnix-models.yaml"))
POSTURES_YAML = Path(
    os.environ.get("AWNIX_OS_TIER_POSTURES_YAML", HERE / "os-tier-postures.yaml")
)

_OS_TIER_ALIASES = {
    "homeos": "homeos",
    "home": "homeos",
    "home-os": "homeos",
    "hearth": "homeos",
    "edge": "homeos",
    "tier1": "homeos",
    "aitheros": "aitheros",
    "aither": "aitheros",
    "aither-os": "aitheros",
    "workstation": "aitheros",
    "dev": "aitheros",
    "pro": "aitheros",
    "awdesk": "aitheros",
    "tier2": "aitheros",
    "uprizeos": "uprizeos",
    "upriseos": "uprizeos",
    "uprize": "uprizeos",
    "uprise": "uprizeos",
    "enterprise": "uprizeos",
    "corporate": "uprizeos",
    "tier3": "uprizeos",
    "fairies": "fairies",
    "fairies-os": "fairies",
    "fairies.space": "fairies",
    "hpc": "fairies",
    "awnix-hpc": "fairies",
    "cluster": "fairies",
    "autonomous-compute": "fairies",
    "tier4": "fairies",
}

#: Weights must fit within this FRACTION of the budget. llama.cpp needs room for the KV
#: cache and the context window on top of the weights; sizing to the weights alone yields
#: a model that loads and dies mid-generation, which reads as a broken install rather
#: than a too-big model.
HEADROOM_DIVISOR = 2


class Dead(RuntimeError):
    """Could not judge. Exit 2, never 0."""


def _load(path: Path = None) -> dict:
    """Parse the catalogue. Uses PyYAML when present, else a small reader.

    The fallback exists because awnix's base image installs no yaml module and this must
    work on a box that has just booted with no network. It handles exactly the shapes
    this file uses -- nested maps, scalars, and flow lists -- and raises rather than
    guessing on anything else, because a catalogue half-read is worse than none.
    """
    p = path or CATALOG
    if not p.is_file():
        raise Dead(f"catalogue not found: {p}")
    text = p.read_text(encoding="utf-8")
    try:
        import yaml
        return yaml.safe_load(text) or {}
    except ImportError:
        pass
    return _mini_yaml(text)


def _scalar(v: str):
    v = v.strip()
    # Strip a trailing inline comment ("  # ...") BEFORE deciding the value. The image
    # has no PyYAML (this mini reader is the only parser there), and an inline comment
    # left on a scalar once became part of a mirror_path, producing a malformed fallback
    # URL on exactly the box that could not use PyYAML. A quoted value keeps everything
    # through its closing quote; only the text after that is a comment.
    if v[:1] in ("'", '"'):
        end = v.find(v[0], 1)
        if end != -1:
            v = v[: end + 1]
    else:
        v = re.sub(r"\s+#.*$", "", v).strip()
    if v.startswith("[") and v.endswith("]"):
        items = []
        for item in v[1:-1].split(","):
            s = item.strip()
            if not s:
                continue
            if len(s) >= 2 and s[0] == s[-1] and s[0] in "\"'":
                s = s[1:-1]
            items.append(s)
        return items
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    if v in ("null", "~"):
        return None
    if v in ("true", "false"):
        return v == "true"
    if re.fullmatch(r"-?\d+", v):
        return int(v)
    if re.fullmatch(r"-?\d+\.\d+", v):
        return float(v)
    return v


def _mini_yaml(text: str) -> dict:
    """Indentation-based reader for the subset this catalogue uses."""
    root: dict = {}
    stack: list[tuple[int, dict]] = [(-1, root)]
    pending_block: str | None = None
    for raw in text.split("\n"):
        if not raw.strip() or raw.lstrip().startswith("#"):
            continue
        indent = len(raw) - len(raw.lstrip())
        line = raw.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        if not stack:
            raise Dead("catalogue indentation is inconsistent — refusing to guess")
        parent = stack[-1][1]
        if ":" not in line:
            # A folded/literal block's continuation line; attach to the last key.
            if pending_block:
                parent[pending_block] = (str(parent.get(pending_block, "")) + " " + line).strip()
            continue
        key, _, rest = line.partition(":")
        key = key.strip()
        rest = rest.strip()
        if rest in (">-", ">", "|", "|-"):
            parent[key] = ""
            pending_block = key
            stack.append((indent, parent))
            continue
        pending_block = None
        if rest == "":
            child: dict = {}
            parent[key] = child
            stack.append((indent, child))
        else:
            parent[key] = _scalar(rest)
    return root


def detect_hardware(models_dir: Path | None = None) -> dict:
    """Probe local GPU VRAM, unified-memory status, host RAM, and free NVMe disk."""
    import shutil
    import subprocess

    gpu_name = ""
    vram_mb = 0
    has_cuda = False
    unified = False
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, timeout=15, encoding="utf-8", errors="replace")
        if r.returncode == 0 and (r.stdout or "").strip():
            first = r.stdout.strip().splitlines()[0]
            parts = [x.strip() for x in first.split(",")]
            if parts:
                gpu_name = parts[0]
                has_cuda = True
                if len(parts) > 1 and parts[1].isdigit():
                    vram_mb = int(parts[1])
                elif "GB10" in gpu_name.upper() or "GRACE" in gpu_name.upper() or "ORIN" in gpu_name.upper():
                    unified = True
    except Exception:
        pass

    ram_mb = 0
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                ram_mb = int(line.split()[1]) // 1024
                break
    except Exception:
        pass

    if unified and vram_mb == 0 and ram_mb > 0:
        vram_mb = ram_mb

    target = models_dir or (Path.home() / ".local" / "share" / "awnix" / "models")
    probe_dir = target
    while not probe_dir.exists() and probe_dir.parent != probe_dir:
        probe_dir = probe_dir.parent
    free_disk_mb = 0
    try:
        free_disk_mb = int(shutil.disk_usage(probe_dir).free // (1024 * 1024))
    except Exception:
        pass

    return {
        "gpu_name": gpu_name or ("CPU only" if not has_cuda else "NVIDIA GPU"),
        "has_cuda": has_cuda,
        "unified": unified,
        "vram_mb": vram_mb,
        "ram_mb": ram_mb,
        "free_disk_mb": free_disk_mb,
        "budget_mb": vram_mb if vram_mb > 0 else ram_mb,
    }


def detect_budget_mb() -> int:
    """VRAM if there is a GPU, else RAM. 0 when neither can be read."""
    return int(detect_hardware()["budget_mb"])


def select(cfg: dict, budget_mb: int) -> str | None:
    """Largest ladder entry whose weights fit budget/headroom_divisor. None if none do.

    The divisor comes from the CATALOGUE (`defaults.headroom_divisor`), falling back to
    the module constant when a catalogue predates that key. Two consumers now read this
    file -- this selector and gen_aitheros_ladder.py -- and a sizing rule that lives in
    each consumer drifts while every test on the other copy stays green.
    """
    defaults = cfg.get("defaults") or {}
    ladder = defaults.get("ladder") or []
    models = cfg.get("models") or {}
    if not ladder:
        raise Dead("catalogue declares no default ladder — nothing to choose from")
    if budget_mb < int(defaults.get("min_budget_mb", 0) or 0):
        return None
    divisor = int(defaults.get("headroom_divisor", HEADROOM_DIVISOR) or HEADROOM_DIVISOR)
    allowed = budget_mb // divisor
    best = None
    for mid in ladder:
        m = models.get(mid)
        if not m:
            raise Dead(f"ladder names '{mid}', which the catalogue does not define")
        if int(m["size_mb"]) <= allowed:
            best = mid
    return best


def plan(cfg: dict, model_id: str) -> dict:
    """URLs + output filename + whether parts must be joined."""
    models = cfg.get("models") or {}
    m = models.get(model_id)
    if not m:
        raise Dead(f"no such model '{model_id}' (have: {', '.join(sorted(models))})")
    srcs = cfg.get("sources") or {}
    src = srcs.get(m["source"])
    if not src:
        raise Dead(f"model '{model_id}' names source '{m['source']}', which is not defined")

    base = str(src["base"])
    parts = int(m.get("parts", 0) or 0)
    # A bare filename under our own mirror (weights.aitherium.com).
    # First-party sovereign weights are PRIMARY; HuggingFace is demoted to fallback.
    part_pad = int(m.get("part_pad", 0) or 0)
    if m["source"] == "aitherkvcache" or src.get("kind") == "github-release":
        stem = f"{base}{m['release']}/{m['file']}"
        if parts:
            urls = [f"{stem}.part{i:0{part_pad}d}" if part_pad > 1 else f"{stem}.part{i}" for i in range(parts)]
        else:
            urls = [stem]
    else:
        urls = [f"{base}{m['path']}"]
        if parts:
            raise Dead(f"'{model_id}' declares parts on a direct source — unsupported")

    fallback_urls: list[str] = []
    mirror_path = m.get("mirror_path")
    if mirror_path:
        msrc = srcs.get("weights")
        if not msrc or not msrc.get("base"):
            raise Dead(f"'{model_id}' names a mirror_path but no 'weights' source is defined")
        first_party = [f"{str(msrc['base'])}{mirror_path}"]
        if m["source"] != "weights":
            fallback_urls = urls
            urls = first_party
        else:
            fallback_urls = []
    return {
        "id": model_id,
        "file": m["file"],
        "size_mb": int(m["size_mb"]),
        "size_bytes": int(m["size_bytes"]) if m.get("size_bytes") is not None else None,
        "sha256": str(m.get("sha256") or ""),
        "quant": str(m.get("quant") or ""),
        "runtime": str(m.get("runtime") or m.get("requires") or "llama-server"),
        "parts": parts,
        "join": parts > 1,
        "urls": urls,
        "fallback_urls": fallback_urls,
        "opt_in": bool(m.get("opt_in", False)),
    }


def attachment_plan(cfg: dict, att_id: str) -> dict:
    """Download plan for a cartridge attachment (vision mmproj, MTP drafter, PLE sidecar)."""
    atts = cfg.get("attachments") or {}
    a = atts.get(att_id)
    if not isinstance(a, dict):
        raise Dead(f"no such attachment '{att_id}'")
    srcs = cfg.get("sources") or {}
    src = srcs.get(a.get("source"))
    if not src or not src.get("base"):
        raise Dead(f"attachment '{att_id}' names unknown source '{a.get('source')}'")
    base = str(src["base"])
    parts = int(a.get("parts", 0) or 0)
    part_pad = int(a.get("part_pad", 0) or 0)
    if a.get("source") == "aitherkvcache" or src.get("kind") == "github-release":
        stem = f"{base}{a['release']}/{a['file']}"
        if parts:
            urls = [f"{stem}.part{i:0{part_pad}d}" if part_pad > 1 else f"{stem}.part{i}" for i in range(parts)]
        else:
            urls = [stem]
    else:
        urls = [f"{base}{a['path']}"]
    fb_urls: list[str] = []
    fb_key = a.get("fallback_source")
    if fb_key and srcs.get(fb_key, {}).get("base"):
        rel = a.get("release") or ""
        fb_urls = [f"{str(srcs[fb_key]['base'])}{rel}/{a['file']}"] if rel else []
    return {
        "id": att_id,
        "kind": str(a.get("kind") or "attachment"),
        "file": str(a["file"]),
        "size_mb": int(a.get("size_mb", 0)),
        "size_bytes": int(a["size_bytes"]) if a.get("size_bytes") is not None else None,
        "sha256": str(a.get("sha256") or ""),
        "quant": str(a.get("quant") or ""),
        "parts": parts,
        "join": parts > 1,
        "urls": urls,
        "fallback_urls": fb_urls,
    }


def cartridge_plan(
    cfg: dict,
    model_id: str,
    *,
    with_vision: bool = True,
    with_drafter: bool = True,
    with_ple: bool = True,
) -> dict:
    """Full atomic cartridge install + runtime manifest (body + attachments)."""
    base = plan(cfg, model_id)
    m = (cfg.get("models") or {})[model_id]
    attachments: dict[str, dict] = {}
    total_mb = int(base["size_mb"])
    for key, flag in (("ple_attachment", with_ple), ("vision_attachment", with_vision), ("drafter_attachment", with_drafter)):
        att_id = m.get(key)
        if flag and att_id and (cfg.get("attachments") or {}).get(att_id):
            ap = attachment_plan(cfg, str(att_id))
            attachments[ap["kind"]] = ap
            total_mb += int(ap["size_mb"])
    return {
        **base,
        "min_vram_mb": int(m.get("min_vram_mb") or (int(m["size_mb"]) * HEADROOM_DIVISOR)),
        "min_ram_mb": int(m.get("min_ram_mb") or (int(m["size_mb"]) + 1024)),
        "min_disk_mb": int(m.get("min_disk_mb") or total_mb),
        "roles": list(m.get("roles") or ["chat"]),
        "supports_tools": bool(m.get("supports_tools", True)),
        "supports_vision": bool(m.get("supports_vision", False)),
        "supports_thinking": bool(m.get("supports_thinking", True)),
        "note": str(m.get("note") or ""),
        "attachments": attachments,
        "total_mb": total_mb,
    }


def classify_model(cfg: dict, model_id: str, hw: dict) -> dict:
    """Classify one model against detected GPU VRAM, host RAM, unified memory, and disk."""
    m = (cfg.get("models") or {}).get(model_id)
    if not m:
        raise Dead(f"no such model '{model_id}'")
    divisor = int((cfg.get("defaults") or {}).get("headroom_divisor", HEADROOM_DIVISOR) or HEADROOM_DIVISOR)
    size_mb = int(m["size_mb"])
    min_vram_mb = int(m.get("min_vram_mb") or (size_mb * divisor))
    min_ram_mb = int(m.get("min_ram_mb") or (size_mb + 1024))
    min_disk_mb = int(m.get("min_disk_mb") or (size_mb + 256))
    runtime = str(m.get("runtime") or m.get("requires") or "llama-server")

    vram_mb = int(hw.get("vram_mb") or 0)
    ram_mb = int(hw.get("ram_mb") or 0)
    free_disk_mb = int(hw.get("free_disk_mb") or 0)
    unified = bool(hw.get("unified", False))
    disk_ok = (free_disk_mb == 0) or (free_disk_mb >= min_disk_mb)

    gpu_ok = vram_mb >= min_vram_mb and (unified or ram_mb == 0 or ram_mb >= min(min_ram_mb, 8192))
    cpu_ok = (ram_mb >= min_ram_mb) and (runtime != "awzeal-qwen4-v2")

    if not disk_ok:
        verdict = "too_large"
        mode = "none"
        reason = f"needs {min_disk_mb / 1024:.1f} GB disk, only {free_disk_mb / 1024:.1f} GB free"
    elif gpu_ok:
        verdict = "fits_gpu"
        mode = "unified" if unified else "cuda"
        margin_gb = (vram_mb - min_vram_mb) / 1024.0
        reason = f"fits {hw.get('gpu_name') or 'GPU'} ({min_vram_mb / 1024:.1f} GB needed, +{margin_gb:.1f} GB free)"
    elif cpu_ok:
        verdict = "fits_cpu"
        mode = "cpu"
        reason = f"GPU VRAM ({vram_mb / 1024:.1f} GB) < {min_vram_mb / 1024:.1f} GB; runs on CPU RAM ({ram_mb / 1024:.1f} GB)"
    else:
        verdict = "too_large"
        mode = "none"
        reason = f"needs {min_vram_mb / 1024:.1f} GB VRAM (have {vram_mb / 1024:.1f} GB)"

    return {
        "id": model_id,
        "file": str(m["file"]),
        "quant": str(m.get("quant") or ""),
        "runtime": runtime,
        "size_mb": size_mb,
        "min_vram_mb": min_vram_mb,
        "min_ram_mb": min_ram_mb,
        "min_disk_mb": min_disk_mb,
        "verdict": verdict,
        "mode": mode,
        "reason": reason,
        "roles": list(m.get("roles") or ["chat"]),
        "supports_tools": bool(m.get("supports_tools", True)),
        "supports_vision": bool(m.get("supports_vision", False)),
        "supports_thinking": bool(m.get("supports_thinking", True)),
        "opt_in": bool(m.get("opt_in", False)),
        "note": str(m.get("note") or ""),
    }


def select_preset(cfg: dict, hw: dict, preset: str = "flagship") -> str | None:
    """Pick the highest-ranked model in a setup preset that fits this hardware on GPU (else CPU)."""
    presets = cfg.get("presets") or {}
    p = presets.get(preset)
    if not isinstance(p, dict):
        raise Dead(f"unknown preset '{preset}' (have: {', '.join(sorted(presets))})")
    cands = [str(x) for x in (p.get("candidates") or []) if str(x) in (cfg.get("models") or {})]
    for mid in cands:
        c = classify_model(cfg, mid, hw)
        if c["verdict"] == "fits_gpu":
            return mid
    for mid in cands:
        c = classify_model(cfg, mid, hw)
        if c["verdict"] == "fits_cpu" and c["size_mb"] <= 2600:
            return mid
    return None


def fit_matrix(cfg: dict, hw: dict, preset: str = "flagship") -> dict:
    """Full hardware-aware fit matrix across every setup preset and catalogued cartridge."""
    presets_out: dict[str, dict] = {}
    for pname, pcfg in (cfg.get("presets") or {}).items():
        if not isinstance(pcfg, dict):
            continue
        pick = select_preset(cfg, hw, pname)
        presets_out[pname] = {
            "id": pname,
            "label": str(pcfg.get("label") or pname),
            "blurb": str(pcfg.get("blurb") or ""),
            "recommended": pick,
            "candidates": list(pcfg.get("candidates") or []),
        }
    active_pick = (presets_out.get(preset) or {}).get("recommended")
    rows = []
    for mid in (cfg.get("models") or {}):
        row = classify_model(cfg, mid, hw)
        row["recommended"] = (mid == active_pick)
        rows.append(row)
    order = {"fits_gpu": 0, "fits_cpu": 1, "too_large": 2}
    rows.sort(key=lambda r: (0 if r["recommended"] else 1, order.get(r["verdict"], 9), -r["min_vram_mb"]))
    return {
        "hardware": hw,
        "preset": preset,
        "recommended": active_pick,
        "presets": presets_out,
        "models": rows,
    }


def voice_plan(cfg: dict) -> dict:
    """Download plan for the default local voice companions (STT + TTS)."""
    voice = cfg.get("voice") or {}
    srcs = cfg.get("sources") or {}
    out: dict = {}
    total_mb = 0
    for role in ("stt", "tts"):
        entry = voice.get(role)
        if not isinstance(entry, dict):
            continue
        src = srcs.get(entry.get("source"))
        if not src or not src.get("base"):
            raise Dead(f"voice.{role} names unknown source '{entry.get('source')}'")
        base = str(src["base"])
        files = [{"file": entry["file"], "url": f"{base}{entry['path']}"}]
        if entry.get("config_path") and entry.get("config_file"):
            files.append({"file": entry["config_file"], "url": f"{base}{entry['config_path']}"})
        mb = int(entry.get("size_mb", 0))
        total_mb += mb
        out[role] = {
            "id": entry.get("id", role),
            "size_mb": mb,
            "files": files,
        }
    return {"total_mb": total_mb, "companions": out}


def companions_plan(cfg: dict) -> dict:
    """Download plan for default non-LLM companions: voice (STT + TTS) and image (Sana)."""
    vp = voice_plan(cfg)
    srcs = cfg.get("sources") or {}
    img_cfg = (cfg.get("image") or {}).get("sana")
    image_out: dict | None = None
    if isinstance(img_cfg, dict):
        src = srcs.get(img_cfg.get("source"))
        if not src or not src.get("base"):
            raise Dead(f"image.sana names unknown source '{img_cfg.get('source')}'")
        base = str(src["base"])
        files = [{"file": img_cfg["file"], "url": f"{base}{img_cfg['path']}"}]
        if img_cfg.get("vae_path") and img_cfg.get("vae_file"):
            files.append({"file": img_cfg["vae_file"], "url": f"{base}{img_cfg['vae_path']}"})
        image_out = {
            "id": img_cfg.get("id", "sana-sprint-0.6b"),
            "repo": img_cfg.get("repo", ""),
            "port": int(img_cfg.get("port", 8202)),
            "size_mb": int(img_cfg.get("size_mb", 0)),
            "files": files,
        }
    return {
        "voice": vp,
        "image": image_out,
        "total_mb": vp["total_mb"] + (image_out["size_mb"] if image_out else 0),
    }


def vision_plan(cfg: dict) -> dict:
    """Download plan for the multimodal vision projector (--mmproj)."""
    vis = cfg.get("vision") or {}
    srcs = cfg.get("sources") or {}
    entry = vis.get("bonsai2.5-mmproj")
    if not isinstance(entry, dict):
        return {"id": "", "file": "", "size_mb": 0, "size_bytes": 0, "sha256": "", "urls": [], "fallback_urls": []}
    src = srcs.get(entry.get("source"))
    if not src or not src.get("base"):
        raise Dead(f"vision.bonsai2.5-mmproj names unknown source '{entry.get('source')}'")
    urls = [f"{str(src['base'])}{entry['path']}"]
    fb_urls: list[str] = []
    fb_key = entry.get("fallback_source")
    if fb_key and srcs.get(fb_key, {}).get("base"):
        rel = entry.get("release") or "bonsai25-v1"
        fb_urls = [f"{str(srcs[fb_key]['base'])}/{rel}/{entry['file']}"]
    return {
        "id": entry.get("id", "bonsai2.5-27b-mmproj"),
        "file": entry["file"],
        "size_mb": int(entry.get("size_mb", 0)),
        "size_bytes": int(entry.get("size_bytes", 0)),
        "sha256": str(entry.get("sha256", "")),
        "quant": str(entry.get("quant", "Q8_0")),
        "urls": urls,
        "fallback_urls": fb_urls,
    }



def normalize_os_tier(raw: str) -> str:
    """Resolve a 4-tier OS identifier or alias (e.g. upriseos -> uprizeos)."""
    key = str(raw or "").strip().lower()
    canon = _OS_TIER_ALIASES.get(key)
    if canon is None:
        raise Dead(
            f"unknown OS tier {raw!r}; expected one of: homeos, aitheros, uprizeos, fairies"
        )
    return canon


def _find_postures_path(postures_path: Path | None = None) -> Path:
    candidates: list[Path] = []
    if postures_path is not None:
        candidates.append(Path(postures_path))
    else:
        candidates.extend(
            [
                POSTURES_YAML,
                HERE / "os-tier-postures.yaml",
                Path("/usr/local/sbin/os-tier-postures.yaml"),
                Path.home() / ".config" / "awnix" / "os-tier-postures.yaml",
            ]
        )
    for cand in candidates:
        if cand.is_file():
            return cand
    raise Dead(f"os-tier-postures.yaml not found (searched: {candidates[0]})")


def load_os_tier_postures(postures_path: Path | None = None) -> tuple[dict, Path]:
    """Load os-tier-postures.yaml using PyYAML when present, else stdlib _mini_yaml."""
    p = _find_postures_path(postures_path)
    doc = _load(p)
    if not isinstance(doc, dict) or not isinstance(doc.get("tiers"), dict):
        raise Dead(f"invalid os-tier-postures.yaml at {p}")
    return doc, p


def os_tier_posture(tier: str, *, postures_path: Path | None = None) -> dict:
    """Resolve the declarative bootc posture for a canonical OS tier or alias."""
    canon = normalize_os_tier(tier)
    doc, source_path = load_os_tier_postures(postures_path)
    raw_tiers = doc.get("tiers") or {}
    entry = raw_tiers.get(canon)
    if not isinstance(entry, dict) and canon == "uprizeos":
        entry = raw_tiers.get("upriseos")
    if not isinstance(entry, dict):
        raise Dead(f"tier {canon!r} missing from {source_path}")
    awseal_cfg = dict(entry.get("awseal") or {})
    awseal_cfg.setdefault("require_verified", True)
    awseal_cfg.setdefault("expected_pubkey", str(doc.get("awseal_pubkey") or ""))
    return {
        "schema_version": str(doc.get("schema_version") or "awnix.os_tier_postures.v1"),
        "source_path": str(source_path),
        "awsettings_key": str(doc.get("awsettings_key") or "os.tier"),
        "ladder": list(doc.get("ladder") or ["homeos", "aitheros", "uprizeos", "fairies"]),
        "id": canon,
        "rank": entry.get("rank"),
        "display_name": entry.get("display_name") or canon,
        "deployment_class": entry.get("deployment_class") or "",
        "hardware": dict(entry.get("hardware") or {}),
        "omni_bundle": dict(entry.get("omni_bundle") or {}),
        "default_lora_cartridges": list(entry.get("default_lora_cartridges") or []),
        "sealed_cartridges": dict(entry.get("sealed_cartridges") or {}),
        "awseal": awseal_cfg,
        "awzeal_d": dict(entry.get("awzeal_d") or {}),
        "aithermesh": dict(entry.get("aithermesh") or {}),
        "services": list(entry.get("services") or []),
    }


def _engine_build(tag):
    """prism-b12128-d7b2896 -> 12128; None for a missing or unreadable tag."""
    m = re.match(r"prism-b(\d+)", str(tag or ""))
    return int(m.group(1)) if m else None


def sampling_profile_for(cfg: dict, model_hint: str) -> dict:
    """Resolve per-model-family sampling parameters (temp, presence_penalty, top_p, top_k).

    Lookup order:
      1. Explicit `models[model_hint].sampling_profile` in awnix-models.yaml
      2. Family prefix/substring match against `sampling_profiles.<name>.families`
      3. `sampling_profiles.default` (Qwen/Bonsai safe defaults: temp=0.2, pp=1.0)
    """
    profiles = cfg.get("sampling_profiles") or {}
    models = cfg.get("models") or {}
    hint = str(model_hint or "").strip()
    low = hint.lower()

    profile_name = ""
    entry = models.get(hint) if isinstance(models, dict) else None
    if isinstance(entry, dict) and entry.get("sampling_profile"):
        profile_name = str(entry["sampling_profile"]).strip()
    if not profile_name and isinstance(profiles, dict):
        for pname, pspec in profiles.items():
            if not isinstance(pspec, dict):
                continue
            fams = pspec.get("families") or []
            if any(str(f).lower() in low for f in fams if f):
                profile_name = str(pname)
                break
    if not profile_name:
        if "deepseek" in low:
            profile_name = "deepseek"
        else:
            profile_name = "qwen_bonsai" if "qwen_bonsai" in profiles else "default"

    spec = profiles.get(profile_name) if isinstance(profiles, dict) else None
    if not isinstance(spec, dict):
        spec = profiles.get("default") if isinstance(profiles, dict) else None
    if not isinstance(spec, dict):
        spec = {"temp": 0.7, "presence_penalty": 0.0} if profile_name == "deepseek" else {"temp": 0.2, "presence_penalty": 1.0}

    return {
        "profile": profile_name,
        "temp": float(spec.get("temp", 0.2)),
        "presence_penalty": float(spec.get("presence_penalty", 1.0)),
        "top_p": float(spec.get("top_p", 0.95)),
        "top_k": int(spec.get("top_k", 40)),
    }

def self_test() -> int:
    fails = 0

    def chk(cond, label):
        nonlocal fails
        print(f"  {'ok  ' if cond else 'FAIL'} {label}")
        if not cond:
            fails += 1

    cfg = _load()
    chk(bool(cfg.get("models")), "the real catalogue parses and defines models")

    # Selection, against the measured ladder.
    for budget, want in ((1024, "bonsai2-2b"), (2048, "bonsai2-4b"), (4096, "bonsai2-9b"),
                         (8192, "bonsai2-9b"), (24576, "bonsai2-27b")):
        got = select(cfg, budget)
        chk(got == want, f"{budget}MB -> {want} (got {got})")
    chk(select(cfg, 512) is None, "below the floor, nothing is chosen rather than a guess")
    chk(select(cfg, 11264) == "bonsai2-9b",
        "11GB picks the 9B, not 27B — headroom is honoured, not just weight size")
    chk("bonsai-8b" not in (cfg.get("defaults") or {}).get("ladder", []),
        "Bonsai 8B is not a ladder rung: it scores below the 4B (AitherBench 0.43 vs 0.53)")
    chk(select(cfg, 12288) == "bonsai2-27b",
        "12GB reaches Bonsai 2 27B (5671 MB fits half the budget)")

    # The default ladder must be Bonsai ONLY. A fleet model reaching it would mean a
    # first boot pulls several GB of ours unasked, which is the thing the opt_in flag
    # exists to prevent.
    ladder = (cfg.get("defaults") or {}).get("ladder") or []
    chk(all(m.startswith(("bonsai-", "bonsai2-")) for m in ladder),
        "the default ladder is Bonsai only")
    # A rung that needs a newer engine than the images pin is a first boot that loads
    # nothing (2026-11-09: Bonsai 2 small sizes, Hadamard v2, refused by prism-b10687).
    pinned = _engine_build((cfg.get("defaults") or {}).get("engine"))
    chk(pinned is not None, "the catalogue names the engine the images pin (defaults.engine)")
    chk(not [m for m in ladder if (_engine_build(cfg["models"][m].get("min_engine")) or 0)
             > (pinned or 0)],
        "no default rung needs a newer engine than the images pin (min_engine)")
    chk(ladder and ladder[-1] == "bonsai2-27b",
        "the top rung is Bonsai 2, not the superseded Bonsai 1 27B")
    chk(all((cfg["models"][m].get("opt_in") is not True) for m in ladder),
        "nothing opt-in is reachable from the default ladder")
    optin = [k for k, v in cfg["models"].items() if v.get("opt_in")]
    expected_optin = [
        "aitherbits-4b-abliterated",
        "aitherbits-4b-v2",
        "aitherzeal-35b-engineer-mixed",
        "aitherzeal-35b-v2",
        "aitherzeal-35b-v2-128e",
        "aitherzeal-35b-v2-body",
        "deepseek-v4-flash",
        "gemma4-12b",
        "inkling-2-mini",
        "loyal-6gb",
        "orchestrator",
        "qwen38-27b",
        "superintelligence-1-f16",
        "superintelligence-1-q4",
        "superintelligence-1-q8",
    ]
    chk(
        sorted(optin) == expected_optin,
        "all 15 fleet/sovereign/cartridge models are present and marked opt-in "
        f"(got {sorted(optin)})",
    )

    # Plans.
    az = plan(cfg, "aitherzeal-35b-v2")
    chk(len(az["urls"]) == 13 and az["urls"][0].endswith(".part00") and az["urls"][-1].endswith(".part12")
        and az["urls"][0].startswith("https://github.com/Aitherium/aitherkvcache/releases/download/aitherzeal-35b-v2-ptq1-mote/")
        and az["opt_in"] is True,
        "aitherzeal-35b-v2 resolves 13 zero-padded parts from aitherkvcache")
    az128 = plan(cfg, "aitherzeal-35b-v2-128e")
    chk(len(az128["urls"]) == 11 and az128["urls"][0].endswith(".part00") and az128["urls"][-1].endswith(".part10")
        and az128["urls"][0].startswith("https://github.com/Aitherium/aitherkvcache/releases/download/aitherzeal-35b-v2-128e-ptq1-mote/")
        and az128["opt_in"] is True,
        "aitherzeal-35b-v2-128e resolves 11 zero-padded parts from aitherkvcache")
    ab = plan(cfg, "aitherbits-4b-v2")
    chk(len(ab["urls"]) == 2 and ab["urls"][0].endswith(".part00") and ab["urls"][1].endswith(".part01")
        and ab["urls"][0].startswith("https://github.com/Aitherium/aitherkvcache/releases/download/aitherbits-4b-v2-ptq1/")
        and ab["opt_in"] is True,
        "aitherbits-4b-v2 resolves 2 zero-padded parts from aitherkvcache")
    q38 = plan(cfg, "qwen38-27b")
    chk(len(q38["urls"]) == 9 and q38["urls"][0].startswith("https://github.com/Aitherium/aitherkvcache/releases/download/qwen38-27b-q4-v1/")
        and q38["size_mb"] == 15701 and q38["opt_in"] is True,
        "qwen38-27b resolves 9 parts from first-party aitherkvcache")
    p = plan(cfg, "bonsai-4b")
    chk(len(p["urls"]) == 1 and p["urls"][0].startswith("https://huggingface.co/"),
        "a direct model yields one huggingface URL")
    chk(p["join"] is False, "a single-file model needs no join")
    g = plan(cfg, "gemma4-12b")
    chk(len(g["urls"]) == 5 and all(".part" in u for u in g["urls"]),
        "a mirrored model yields its .partN URLs")
    chk(g["join"] is True and g["file"].endswith(".gguf"),
        "parts join back to the original filename")
    chk(all(u.startswith("https://github.com/Aitherium/aitherkvcache/releases/download/")
            for u in g["urls"]), "mirrored URLs point at aitherkvcache releases")
    chk(g["opt_in"] is True, "a fleet model is flagged opt-in in its plan")
    chk(g["fallback_urls"] == [], "a model with no mirror_path carries no fallback")

    # Every default-ladder Bonsai 2 tier MUST pull PRIMARY from first-party weights.aitherium.com
    # (so fresh installs never depend on HuggingFace) with HuggingFace demoted to fallback.
    for mid in ladder:
        fp = plan(cfg, mid)
        chk(fp["urls"] == [f"https://weights.aitherium.com/{fp['file']}"],
            f"{mid} primary is first-party weights.aitherium.com/{fp['file']}")
        chk(len(fp["fallback_urls"]) == 1 and fp["fallback_urls"][0].startswith("https://huggingface.co/"),
            f"{mid} keeps HuggingFace only as fallback")

    # The IMAGE runs with no PyYAML, so the mini reader is the only parser there; it
    # must agree with this plan. A trailing inline comment on `mirror_path` once stayed
    # inside the value and produced a malformed URL on exactly such a box.
    _mini = _mini_yaml(CATALOG.read_text(encoding="utf-8"))
    _pm = plan(_mini, "bonsai2-2b")
    chk(_pm["urls"] == ["https://weights.aitherium.com/Ternary-Bonsai-2-2B-PTQ1_0.gguf"],
        "the no-PyYAML reader strips an inline comment from mirror_path")
    chk(_pm["urls"] == plan(cfg, "bonsai2-2b")["urls"],
        "the mini reader yields the same primary URL as PyYAML")

    # Voice companions (STT + TTS) must parse identically under PyYAML and _mini_yaml.
    vp = voice_plan(cfg)
    vp_mini = voice_plan(_mini)
    chk(vp == vp_mini and set(vp["companions"]) == {"stt", "tts"},
        "voice_plan resolves default STT + TTS identically under PyYAML and _mini_yaml")
    chk(vp["total_mb"] == 139 and len(vp["companions"]["tts"]["files"]) == 2,
        "default voice pack is ~139 MB (Whisper base.en Q8_0 + Aither ONNX TTS + config)")
    cp = companions_plan(cfg)
    cp_mini = companions_plan(_mini)
    chk(cp == cp_mini and cp["image"] is not None and cp["image"]["id"] == "sana-sprint-0.6b",
        "companions_plan resolves voice + Sana Sprint 0.6B identically under PyYAML and _mini_yaml")
    chk(cp["image"]["port"] == 8202 and cp["image"]["size_mb"] == 2323,
        "Sana Sprint 0.6B uses default port 8202 and measured 2323 MB transformer+VAE")
    vis_p = vision_plan(cfg)
    vis_mini = vision_plan(_mini)
    chk(vis_p == vis_mini and vis_p["file"] == "Ternary-Bonsai-2.5-27B-mmproj-Q8_0.gguf",
        "vision_plan resolves Bonsai 2.5 mmproj identically under PyYAML and _mini_yaml")

    # Cartridge plans, hardware-aware presets, and mini-YAML parity.
    loyal_cp = cartridge_plan(cfg, "loyal-6gb")
    loyal_mini = cartridge_plan(_mini, "loyal-6gb")
    chk(loyal_cp == loyal_mini and loyal_cp["size_bytes"] == 6163839520
        and loyal_cp["runtime"] == "awzeal-bonsai" and loyal_cp["min_vram_mb"] == 6000,
        "loyal-6gb cartridge_plan matches under PyYAML and _mini_yaml")
    si_cp = cartridge_plan(cfg, "superintelligence-1-q8")
    si_mini = cartridge_plan(_mini, "superintelligence-1-q8")
    chk(si_cp == si_mini and si_cp["size_bytes"] == 78340896
        and si_cp["runtime"] == "awzeal-superintelligence" and si_cp["min_vram_mb"] == 256,
        "superintelligence-1-q8 cartridge_plan matches under PyYAML and _mini_yaml")
    az_body = cartridge_plan(cfg, "aitherzeal-35b-v2-body")
    chk(az_body["runtime"] == "awzeal-qwen4-v2"
        and set(az_body["attachments"]) == {"ple", "vision", "drafter"}
        and az_body["attachments"]["ple"]["parts"] == 12,
        "aitherzeal-35b-v2-body resolves PLE + vision + MTP drafter attachments")
    for label, hw, preset, want in (
        ("8GB laptop flagship", {"gpu_name": "RTX 4060", "vram_mb": 8192, "ram_mb": 16384, "free_disk_mb": 50000, "unified": False}, "flagship", "aitherzeal-35b-v2-128e"),
        ("8GB laptop assistant", {"gpu_name": "RTX 4060", "vram_mb": 8192, "ram_mb": 16384, "free_disk_mb": 50000, "unified": False}, "assistant", "loyal-6gb"),
        ("12GB Onyx Zero flagship", {"gpu_name": "RTX 5070", "vram_mb": 12231, "ram_mb": 30720, "free_disk_mb": 100000, "unified": False}, "flagship", "aitherzeal-35b-v2"),
        ("32GB RTX 5090 engineer", {"gpu_name": "RTX 5090", "vram_mb": 32607, "ram_mb": 65536, "free_disk_mb": 200000, "unified": False}, "engineer", "aitherzeal-35b-engineer-mixed"),
        ("CPU-only 16GB flagship", {"gpu_name": "CPU only", "vram_mb": 0, "ram_mb": 16384, "free_disk_mb": 50000, "unified": False}, "flagship", "aitherbits-4b-v2"),
    ):
        got = select_preset(cfg, hw, preset)
        chk(got == want, f"preset {label} -> {want} (got {got})")
    chk(fit_matrix(cfg, {"gpu_name": "RTX 5070", "vram_mb": 12231, "ram_mb": 30720, "free_disk_mb": 100000, "unified": False}) ==
        fit_matrix(_mini, {"gpu_name": "RTX 5070", "vram_mb": 12231, "ram_mb": 30720, "free_disk_mb": 100000, "unified": False}),
        "fit_matrix matches identically under PyYAML and _mini_yaml")

    # Per-model-family sampling profiles parity (Qwen/Bonsai vs DeepSeek).
    sp_qwen = sampling_profile_for(cfg, "aitherzeal-35b-v2")
    sp_qwen_mini = sampling_profile_for(_mini, "aitherzeal-35b-v2")
    sp_bonsai = sampling_profile_for(cfg, "Ternary-Bonsai-2.5-27B-PQ2_0.gguf")
    sp_ds = sampling_profile_for(cfg, "deepseek-v4-flash")
    sp_ds_mini = sampling_profile_for(_mini, "DeepSeek-V4-Flash.gguf")
    chk(
        sp_qwen == sp_qwen_mini and sp_qwen["temp"] == 0.2 and sp_qwen["presence_penalty"] == 1.0,
        "sampling_profile_for(aitherzeal-35b-v2) == temp=0.2 pp=1.0 under PyYAML and _mini_yaml",
    )
    chk(
        sp_bonsai["profile"] == "qwen_bonsai" and sp_bonsai["temp"] == 0.2 and sp_bonsai["presence_penalty"] == 1.0,
        "sampling_profile_for(Bonsai GGUF) == qwen_bonsai (temp=0.2 pp=1.0)",
    )
    chk(
        sp_ds == sp_ds_mini and sp_ds["profile"] == "deepseek" and sp_ds["temp"] == 0.7 and sp_ds["presence_penalty"] == 0.0,
        "sampling_profile_for(DeepSeek) == deepseek (temp=0.7 pp=0.0) under PyYAML and _mini_yaml",
    )

    try:
        plan(cfg, "nope")
        chk(False, "an unknown model is refused")
    except Dead:
        chk(True, "an unknown model is refused")

    # A catalogue that cannot be read is DEAD, never an empty-but-fine answer.
    try:
        _load(Path("/definitely/not/here.yaml"))
        chk(False, "a missing catalogue is DEAD")
    except Dead:
        chk(True, "a missing catalogue is DEAD")

    # Declarative 4-tier OS posture matrix (os-tier-postures.yaml) parity check.
    postures_file = HERE / "os-tier-postures.yaml"
    if postures_file.is_file():
        p_doc, _ = load_os_tier_postures(postures_file)
        p_mini = _mini_yaml(postures_file.read_text(encoding="utf-8"))
        chk(
            p_doc == p_mini,
            "os-tier-postures.yaml parses identically under PyYAML and _mini_yaml",
        )
        up = os_tier_posture("upriseos", postures_path=postures_file)
        chk(up["id"] == "uprizeos", "upriseos legacy alias normalizes to uprizeos")
        fp = os_tier_posture("fairies", postures_path=postures_file)
        chk(
            fp["omni_bundle"].get("base_model_id") == "AitherGale-422B",
            "fairies posture resolves AitherGale-422B",
        )
        try:
            os_tier_posture("not-a-tier", postures_path=postures_file)
            chk(False, "an unknown OS tier is refused")
        except Dead:
            chk(True, "an unknown OS tier is refused")

    print("SELF-TEST PASS" if not fails else "SELF-TEST FAILED")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget-mb", type=int, default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--cartridge-plan", action="store_true",
                    help="emit full cartridge manifest (body + PLE + vision + drafter attachments)")
    ap.add_argument("--fit", action="store_true",
                    help="probe hardware and rank all cartridges + setup presets for this machine")
    ap.add_argument("--preset", default="flagship",
                    help="setup preset for --fit (flagship | assistant | engineer | private)")
    ap.add_argument("--hardware", action="store_true",
                    help="emit detected hardware probe as JSON")
    ap.add_argument("--json", action="store_true",
                    help="machine-readable JSON output for --fit / --list")
    ap.add_argument("--voice-plan", action="store_true",
                    help="emit download plan for default local STT + TTS voice companions")
    ap.add_argument("--companions-plan", action="store_true",
                    help="emit download plan for all default companions (voice STT/TTS + Sana image)")
    ap.add_argument("--vision-plan", action="store_true",
                    help="emit download plan for the multimodal vision projector (--mmproj)")
    ap.add_argument("--sampling-profile", default=None,
                    help="emit per-model-family sampling profile (temp, presence_penalty) as JSON")
    ap.add_argument(
        "--os-tier",
        default=None,
        help="resolve declarative bootc posture for an OS tier (homeos|aitheros|uprizeos|fairies)",
    )
    ap.add_argument(
        "--postures-file",
        default=None,
        help="override path to os-tier-postures.yaml when using --os-tier",
    )
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    try:
        if a.os_tier:
            p_override = Path(a.postures_file) if a.postures_file else None
            posture = os_tier_posture(a.os_tier, postures_path=p_override)
            if a.json:
                print(json.dumps(posture, indent=2))
            else:
                bundle = posture.get("omni_bundle") or {}
                mesh = posture.get("aithermesh") or {}
                awd = posture.get("awzeal_d") or {}
                print(
                    f"{posture['id']} ({posture['display_name']}) | "
                    f"base={bundle.get('base_model_id', '?')} | "
                    f"loras={','.join(posture.get('default_lora_cartridges') or [])} | "
                    f"port={awd.get('port', '?')} | "
                    f"escalate->{mesh.get('escalation_target') or 'apex'}"
                )
            return 0
        cfg = _load()
        if a.hardware:
            print(json.dumps(detect_hardware(), indent=2))
            return 0
        if a.fit:
            hw = detect_hardware()
            if a.budget_mb is not None:
                hw["vram_mb"] = int(a.budget_mb)
                hw["budget_mb"] = int(a.budget_mb)
            fm = fit_matrix(cfg, hw, preset=a.preset)
            if a.json:
                print(json.dumps(fm, indent=2))
                return 0
            print(f"Hardware: {hw['gpu_name']} | VRAM={hw['vram_mb']} MiB | RAM={hw['ram_mb']} MiB | Free Disk={hw['free_disk_mb'] // 1024} GiB")
            print(f"Preset '{a.preset}' recommended: {fm['recommended'] or 'none'}")
            print("")
            print(f"{'MODEL':<30} {'FIT':<10} {'MODE':<8} {'VRAM':>7} {'DISK':>7} {'RUNTIME':<16} NOTE")
            for row in fm["models"]:
                star = "*" if row["recommended"] else " "
                print(f"{star}{row['id']:<29} {row['verdict']:<10} {row['mode']:<8} {row['min_vram_mb']/1024:>5.1f}G {row['size_mb']/1024:>5.1f}G {row['runtime']:<16} {row['reason']}")
            return 0
        if a.voice_plan:
            print(json.dumps(voice_plan(cfg), indent=2))
            return 0
        if a.companions_plan:
            print(json.dumps(companions_plan(cfg), indent=2))
            return 0
        if a.vision_plan:
            print(json.dumps(vision_plan(cfg), indent=2))
            return 0
        if a.sampling_profile:
            print(json.dumps(sampling_profile_for(cfg, a.sampling_profile), indent=2))
            return 0
        if a.list:
            if a.json:
                print(json.dumps({"models": cfg.get("models") or {}, "presets": cfg.get("presets") or {}, "attachments": cfg.get("attachments") or {}}, indent=2))
                return 0
            for mid, m in (cfg.get("models") or {}).items():
                tag = " [opt-in]" if m.get("opt_in") else ""
                rt = m.get("runtime") or m.get("requires") or "llama-server"
                print(f"{mid:<30} {m['size_mb']:>6} MB  {m.get('quant', '?'):<12}{rt:<16}{m['source']}{tag}")
            return 0
        mid = a.model
        if not mid:
            if a.cartridge_plan:
                hw = detect_hardware()
                mid = select_preset(cfg, hw, preset=a.preset)
            else:
                budget = a.budget_mb if a.budget_mb is not None else detect_budget_mb()
                mid = select(cfg, budget)
            if not mid:
                print(f"no model fits this machine", file=sys.stderr)
                return 1
            if not a.plan and not a.cartridge_plan:
                print(mid)
                return 0
        if a.cartridge_plan:
            print(json.dumps(cartridge_plan(cfg, mid), indent=2))
            return 0
        print(json.dumps(plan(cfg, mid), indent=2) if a.plan else mid)
        return 0
    except Dead as e:
        print(f"awnix-model-select: {e} — NOT VERIFIED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
