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
        return [x.strip() for x in v[1:-1].split(",") if x.strip()]
    if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
        return v[1:-1]
    if v in ("true", "false"):
        return v == "true"
    if re.fullmatch(r"-?\d+", v):
        return int(v)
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


def detect_budget_mb() -> int:
    """VRAM if there is a GPU, else RAM. 0 when neither can be read."""
    import subprocess
    try:
        r = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True, timeout=15, encoding="utf-8", errors="replace")
        if r.returncode == 0:
            first = (r.stdout or "").strip().splitlines()
            if first and first[0].strip().isdigit():
                return int(first[0].strip())
    except Exception:
        pass
    try:
        for line in Path("/proc/meminfo").read_text(encoding="utf-8").splitlines():
            if line.startswith("MemTotal:"):
                return int(line.split()[1]) // 1024
    except Exception:
        pass
    return 0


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
        "parts": parts,
        "join": parts > 1,
        "urls": urls,
        "fallback_urls": fallback_urls,
        "opt_in": bool(m.get("opt_in", False)),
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



def _engine_build(tag):
    """prism-b12128-d7b2896 -> 12128; None for a missing or unreadable tag."""
    m = re.match(r"prism-b(\d+)", str(tag or ""))
    return int(m.group(1)) if m else None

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
    chk(sorted(optin) == ["aitherbits-4b-v2", "aitherzeal-35b-v2", "aitherzeal-35b-v2-128e", "deepseek-v4-flash", "gemma4-12b", "orchestrator", "qwen38-27b"],
        "the seven fleet/sovereign models are present and marked opt-in")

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

    print("SELF-TEST PASS" if not fails else "SELF-TEST FAILED")
    return 0 if not fails else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--budget-mb", type=int, default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--voice-plan", action="store_true",
                    help="emit download plan for default local STT + TTS voice companions")
    ap.add_argument("--companions-plan", action="store_true",
                    help="emit download plan for all default companions (voice STT/TTS + Sana image)")
    ap.add_argument("--vision-plan", action="store_true",
                    help="emit download plan for the multimodal vision projector (--mmproj)")
    ap.add_argument("--list", action="store_true")
    ap.add_argument("--self-test", action="store_true")
    a = ap.parse_args()
    if a.self_test:
        return self_test()
    try:
        cfg = _load()
        if a.voice_plan:
            print(json.dumps(voice_plan(cfg), indent=2))
            return 0
        if a.companions_plan:
            print(json.dumps(companions_plan(cfg), indent=2))
            return 0
        if a.vision_plan:
            print(json.dumps(vision_plan(cfg), indent=2))
            return 0
        if a.list:
            for mid, m in (cfg.get("models") or {}).items():
                tag = " [opt-in]" if m.get("opt_in") else ""
                print(f"{mid:<20} {m['size_mb']:>6} MB  {m.get('quant', '?'):<10}"
                      f"{m['source']}{tag}")
            return 0
        mid = a.model
        if not mid:
            budget = a.budget_mb if a.budget_mb is not None else detect_budget_mb()
            mid = select(cfg, budget)
            if not mid:
                print(f"no model fits {budget}MB", file=sys.stderr)
                return 1
            if not a.plan:
                print(mid)
                return 0
        print(json.dumps(plan(cfg, mid), indent=2) if a.plan else mid)
        return 0
    except Dead as e:
        print(f"awnix-model-select: {e} — NOT VERIFIED", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
