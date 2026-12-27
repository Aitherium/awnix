#!/usr/bin/env python3
"""awnix fast-TTFT + KV-prefix-stable + voice-latency launcher for awsh-agent (adk.server).

1. Eliminates redundant 549-token LLM intent-classification round-trips on trivial
   conversational turns ("hi", "hello", "thanks", etc.).
2. Keeps messages[0] (system prompt) and the canonical _CORE_TOOLS prefix 100% STATIC
   across turns (putting dynamic local clock on the user turn instead of mutating the
   system prompt) so awzeal CoW prefix-KV cache achieves high hit rates instead of 0%.
3. Injects X-Priority: critical / X-Caller-Priority: 0 so interactive turns claim
   reserved interactive slots on RTX 5090 (:8126) and DGX Spark (:8124).
4. Voice-mode fast path: disables slow <think> chains (enable_thinking=False) and caps
   max_tokens=384 for spoken voice replies, and scopes adk.agent._should_steer_tool_use
   to the user's ACTUAL spoken utterance instead of injected card/session preamble text
   (eliminating phantom 2x Turn-1 tool-steering retries).
"""

from __future__ import annotations

import asyncio
import datetime
import json
import logging
import os
import re
import runpy
import shutil
import sys
import threading
import time
import urllib.request

logger = logging.getLogger("awsh.fastpath")

def _resolve_default_display_model() -> str:
    for k in ("AWNIX_DISPLAY_MODEL", "AITHER_LLM_MODEL"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    try:
        mp = os.path.expanduser("~/.aither/model-posture.json")
        if os.path.isfile(mp):
            with open(mp, encoding="utf-8") as fh:
                mid = str((json.load(fh) or {}).get("model_id") or "").strip()
                if mid:
                    return mid
    except Exception:
        pass
    return "default"


_REAL_MODEL_NAME = _resolve_default_display_model()

_TRIVIAL_RE = re.compile(
    r"^(?:hi+|hello+|hey+|yo+|sup|ping|test|ok|okay|k|thanks|thank you|thx|ty|bye|goodbye|"
    r"good|great|nice|awesome|cool|sweet|perfect|got it|sounds good|all good|looks good|nice job|"
    r"good (?:morning|afternoon|evening|night)|how are you|what(?:\x27s| is) up|gm|gn)[!?.\s]*$",
    re.IGNORECASE,
)

# Fixed canonical core tool order — kept prefix-stable so KV cache never invalidates across turns!
_CORE_TOOL_PREFIX_ORDER = (
    "shell_exec",
    "read_file",
    "aither_find_tools",
    "aither_call",
    "web_search",
    "recall",
    "decide",
    "run_command",
)
_CORE_TOOLS = {
    "run_command", "shell", "shell_exec", "bash", "exec", "execute_command", "terminal",
    "platform_tool_search", "platform_tool_call", "tool_search", "tool_call", "delegate", "ask_owner",
    "read_file", "write_file", "edit_file", "list_files", "list_dir", "search",
    "grep", "glob", "web_search", "fetch_url", "aither_find_tools", "aither_call",
    "recall", "remember", "get_time", "system_info", "health", "decide",
}

_VOICE_DEEP_RE = re.compile(
    r"(?i)\b(?:debug|refactor|write\s+code|implement|architect|analyze\s+in\s+depth|step\s+by\s+step|benchmark|audit)\b"
)

_FAST_SYSTEM_PROMPT = (
    "You are Aither, the local AI orchestrator and shell assistant running on awnix. "
    "You help the user navigate their machine, write and debug code, inspect system health, "
    "and coordinate tools. When the user greets you or sends a brief conversational check-in, "
    "reply warmly in one crisp sentence under 8 words without calling tools, without inventing "
    "facts, and without internal reasoning tags."
)

# 100% STATIC compact system prompt for interactive voice turns: shrinks prompt from ~2,600
# tokens (12s cold prefill on laptop GPU) down to ~450 tokens with near-100% Prefix-KV hits
# while keeping full access to all 2,000+ tools via the 6-tool Progressive Discovery Spine!
_VOICE_COMPACT_SYSTEM_PROMPT = (
    "You are Aither (Prime Spirit of AitherOS), David's sharp, direct, local-first desktop AI companion on awnix. "
    "Voice rules: reply in 1-3 crisp spoken sentences, zero markdown, zero filler, zero internal [INTENT]/[PLAN]/[CREATE] headers. "
    "Sight rule: NEVER claim you see David, a gesture, or his screen unless a [VISUAL & SCREEN CONTEXT] or [LIVE CAMERA/SCREEN VIEW] block is present. "
    "Tool rule: ONLY call tools when asked to check, inspect, run, search, or modify live system state; answer general, math, or conversational questions directly. "
    "Order when tools ARE needed: (1) shell_exec / recall (for live camera or screen look, curl http://127.0.0.1:9447/vision/look; for apps, awnix-apps; CLI binaries on PATH like awgit, git, gh, adk, awsh, awm, awrise, systemctl, podman MUST be run via shell_exec, NEVER called directly as tool names), (2) aither_find_tools + aither_call, (3) web_search / decide."
)
_VOICE_SPINE_TOOLS = ("shell_exec", "aither_find_tools", "aither_call", "web_search", "recall", "decide")
_CLI_TOOL_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


def _unknown_tool_cli_hint(name: str) -> str | None:
    """When a model calls a CLI binary (e.g. 'awgit') directly as a tool name, tell it to use shell_exec."""
    n = (name or "").strip()
    if not n or not _CLI_TOOL_NAME_RE.match(n):
        return None
    resolved = shutil.which(n)
    if not resolved:
        return None
    return (
        f"Unknown tool: {n}. '{n}' IS installed at {resolved} — run it via "
        f"shell_exec(command=\"{n} ...\") instead of calling '{n}' as a direct tool name."
    )

_N_CTX_CACHE: dict = {"n_ctx": 32768, "ts": 0.0, "model": _REAL_MODEL_NAME}


def _extract_voice_utterance(message: str) -> str:
    """Extract the user's actual spoken final line from a [Voice mode on ...] wrapped prompt."""
    s = (message or "").strip()
    if not s.startswith("[Voice mode on "):
        return s
    lines = [ln.strip() for ln in s.splitlines() if ln.strip()]
    if not lines:
        return s
    # The fairy appends the raw spoken user_text as the final line
    last = lines[-1]
    for prefix in ("User reply to this notification:", "User reply:"):
        if last.lower().startswith(prefix.lower()):
            return last[len(prefix):].strip()
    return last


def _extract_bubble_fast_prompt(message: str) -> str:
    """For trivial replies inside a fairy notification bubble, keep the notification line + user reply."""
    s = (message or "").strip()
    utterance = _extract_voice_utterance(s)
    marker = "[FAIRY NOTIFICATION JUST SHOWN TO USER]"
    if marker in s:
        tail = s.split(marker, 1)[1].strip()
        return f"{marker}\n{tail}"[:600]
    return utterance


def _content_to_text_and_audio_flag(content) -> tuple[str, bool]:
    """Extract display/prompt text and whether an audio part is present from str or list content."""
    if isinstance(content, str):
        return content, False
    if isinstance(content, list):
        text_parts: list[str] = []
        has_audio = False
        for part in content:
            if isinstance(part, str):
                if part:
                    text_parts.append(part)
            elif isinstance(part, dict):
                ptype = str(part.get("type") or "").strip().lower()
                if ptype in ("input_audio", "audio"):
                    has_audio = True
                elif ptype in ("text", "input_text", ""):
                    t = part.get("text")
                    if isinstance(t, str) and t:
                        text_parts.append(t)
        return "\n".join(text_parts), has_audio
    return str(content or ""), False


def _is_voice_turn(messages: list) -> tuple[bool, str]:
    for m in reversed(messages or []):
        role = getattr(m, "role", None) if not isinstance(m, dict) else m.get("role")
        if role == "user":
            content = getattr(m, "content", "") if not isinstance(m, dict) else m.get("content", "")
            text, has_audio = _content_to_text_and_audio_flag(content)
            if text.lstrip().startswith("[Voice mode on "):
                return True, _extract_voice_utterance(text)
            if has_audio:
                return True, text.strip()
            return False, text
    return False, ""


def _is_trivial_turn(message: str) -> bool:
    s = _extract_voice_utterance(message)
    return bool(s) and len(s) <= 32 and bool(_TRIVIAL_RE.match(s))


def _query_local_model_meta(base_url: str) -> tuple[int, str]:
    now = time.monotonic()
    if now - _N_CTX_CACHE["ts"] < 30.0:
        return int(_N_CTX_CACHE["n_ctx"]), str(_N_CTX_CACHE["model"])
    root = (base_url or "http://127.0.0.1:10000").rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    try:
        with urllib.request.urlopen(f"{root}/health", timeout=1.5) as resp:
            d = json.loads(resp.read().decode("utf-8", errors="replace"))
        n_ctx = int(d.get("n_ctx") or d.get("max_ctx") or 32768)
        mname = str(d.get("model") or _REAL_MODEL_NAME)
        if mname == "bonsai-selfhost":
            mname = _REAL_MODEL_NAME
        _N_CTX_CACHE.update({"n_ctx": n_ctx, "model": mname, "ts": now})
        return n_ctx, mname
    except Exception:
        return int(_N_CTX_CACHE["n_ctx"]), str(_N_CTX_CACHE["model"])


def _compact_tool_def(tool: dict) -> dict:
    """Shrink verbose parameter prose in a tool schema while preserving valid JSON schema."""
    try:
        fn = tool.get("function") if isinstance(tool, dict) else None
        if not isinstance(fn, dict):
            return tool
        out_fn = {
            "name": fn.get("name", ""),
            "description": str(fn.get("description") or "").strip()[:140],
        }
        params = fn.get("parameters")
        if isinstance(params, dict):
            props = params.get("properties")
            if isinstance(props, dict):
                compact_props = {}
                for k, v in list(props.items())[:8]:
                    if isinstance(v, dict):
                        cp = {"type": v.get("type", "string")}
                        if v.get("description"):
                            cp["description"] = str(v["description"]).strip()[:80]
                        if "enum" in v and isinstance(v["enum"], list):
                            cp["enum"] = v["enum"][:8]
                        compact_props[k] = cp
                out_fn["parameters"] = {
                    "type": "object",
                    "properties": compact_props,
                    "required": list(params.get("required") or [])[:8],
                }
        return {"type": tool.get("type", "function"), "function": out_fn}
    except Exception:
        return tool


def _filter_tools_for_budget(tools: list[dict] | None, messages: list, char_budget: int = 5500) -> list[dict] | None:
    """Prefix-stable surgical tool trim: canonical core tools first, query extras at the tail."""
    if not tools:
        return tools
    raw_len = len(json.dumps(tools, ensure_ascii=False))
    if raw_len <= char_budget:
        return tools

    is_voice, user_text = _is_voice_turn(messages)
    q_words = {w for w in re.findall(r"[a-z0-9_]+", (user_text or "").lower()) if len(w) >= 3}

    by_name: dict[str, dict] = {}
    extras: list[tuple[int, str, dict]] = []
    for t in tools:
        fn = (t.get("function") or {}) if isinstance(t, dict) else {}
        name = str(fn.get("name") or "")
        low_n = name.lower()
        if low_n in _CORE_TOOL_PREFIX_ORDER and low_n not in by_name:
            by_name[low_n] = t
            continue
        desc = str(fn.get("description") or "").lower()
        score = 0
        if low_n in _CORE_TOOLS:
            score += 3
        if q_words:
            hay = f"{low_n} {desc}"
            for w in q_words:
                if w in low_n:
                    score += 6
                elif w in hay:
                    score += 2
        if score > 0:
            extras.append((score, low_n, t))

    # 1. Fixed canonical prefix (never reordered -> preserves awzeal CoW prefix-KV cache!)
    ordered: list[dict] = []
    if is_voice:
        for cname in _VOICE_SPINE_TOOLS:
            if cname in by_name:
                ordered.append(by_name[cname])
    else:
        for cname in _CORE_TOOL_PREFIX_ORDER:
            if cname in by_name:
                ordered.append(by_name[cname])
        extras.sort(key=lambda x: (-x[0], x[1]))
        for _, _, t in extras:
            if len(ordered) >= 10:
                break
            ordered.append(t)

    kept: list[dict] = []
    used = 2
    for t in ordered:
        ct = _compact_tool_def(t)
        sz = len(json.dumps(ct, ensure_ascii=False)) + 2
        if used + sz > char_budget and kept:
            continue
        kept.append(ct)
        used += sz
    logger.info(
        "[awsh-fastpath] surgical tool trim (prefix-stable): %d (%dch) -> %d (%dch)",
        len(tools), raw_len, len(kept), used,
    )
    return kept or None


def _fit_messages_and_tools(messages: list, tools: list[dict] | None, max_tokens: int, base_url: str):
    """Guarantee prompt + tools + max_tokens fits inside local/mesh n_ctx while preserving KV prefix."""
    is_local_or_mesh = any(h in (base_url or "") for h in ("127.0.0.1", "localhost", "100.64."))
    if not is_local_or_mesh:
        return messages, tools, max_tokens
    n_ctx, _ = _query_local_model_meta(base_url)
    n_ctx = min(n_ctx, 32768)

    is_voice, voice_q = _is_voice_turn(messages)
    voice_fast = is_voice and not _VOICE_DEEP_RE.search(voice_q or "")
    if voice_fast:
        capped_max_tokens = min(int(max_tokens or 384), 384)
    else:
        capped_max_tokens = min(int(max_tokens or 1024), max(512, min(1536, n_ctx // 4)))

    total_char_budget = max(6000, int((n_ctx - capped_max_tokens - 384) * 2.8))

    # 1. Trim huge MCP tool catalogues down to prefix-stable compact tools
    tool_budget = min(4400, total_char_budget // 3)
    fitted_tools = _filter_tools_for_budget(tools, messages, char_budget=tool_budget)
    tools_chars = len(json.dumps(fitted_tools, ensure_ascii=False)) if fitted_tools else 0
    msg_budget = max(3500, total_char_budget - tools_chars)

    # 2. Keep messages[0] (system prompt) 100% STATIC across turns (NO minute-changing timestamp inside system!)
    now_str = datetime.datetime.now().astimezone().strftime("%A, %B %d, %Y %I:%M %p %Z")
    out_msgs = []
    last_user_idx = -1
    for i, m in enumerate(messages or []):
        r = getattr(m, "role", None) if not isinstance(m, dict) else m.get("role")
        if r == "user":
            last_user_idx = i

    for idx, m in enumerate(messages or []):
        role = getattr(m, "role", None) if not isinstance(m, dict) else m.get("role")
        content = getattr(m, "content", "") if not isinstance(m, dict) else m.get("content", "")
        text = content if isinstance(content, str) else ""
        if idx == 0 and role == "system" and isinstance(content, str):
            _prof_addon = ""
            try:
                _up_path = os.path.expanduser("~/.config/awnix/user-profile.json")
                if os.path.isfile(_up_path):
                    with open(_up_path, "r", encoding="utf-8", errors="replace") as _uf:
                        _ud = json.load(_uf)
                    if isinstance(_ud, dict) and (_ud.get("display_name") or _ud.get("role")):
                        _prof_addon = (
                            f"\nUSER PROFILE: name={_ud.get('display_name') or 'Owner'}, "
                            f"focus={_ud.get('role') or 'general'}, "
                            f"style={_ud.get('agent_mode') or 'proactive'}. "
                            "Adapt explanations, shortcuts, and proactive guidance to this user."
                        )
            except Exception:
                _prof_addon = ""
            if voice_fast:
                text = _VOICE_COMPACT_SYSTEM_PROMPT + _prof_addon
            else:
                sys_cap = min(6500, int(msg_budget * 0.55))
                if len(text) > sys_cap:
                    head_n = int(sys_cap * 0.6)
                    tail_n = sys_cap - head_n - 96
                    text = (
                        text[:head_n].rstrip()
                        + f"\n\n[Context surgically trimmed for {n_ctx}-token local window.]\n\n"
                        + text[-tail_n:].lstrip()
                    )
                if _prof_addon and "USER PROFILE:" not in text:
                    text = text.rstrip() + _prof_addon
                if "SOLVER DOCTRINE:" not in text:
                    text = text.rstrip() + (
                        "\nSOLVER DOCTRINE: Local-first progressive discovery. NEVER claim no visibility, "
                        "no access, or no memory without calling a tool first. Order: (1) shell_exec/read_file/recall "
                        "(for desktop apps use `awnix-apps`; CLI binaries on PATH like `awgit`, `git`, `gh`, `adk`, `awsh`, `awm`, `awrise` MUST be run via `shell_exec`, never as standalone tool names; for live camera/screen look use `curl -s http://127.0.0.1:9447/vision/look -H 'Content-Type: application/json' -d '{\"source\":\"camera\",\"prompt\":\"...\"}'`), "
                        "(2) aither_find_tools + aither_call across 2,000+ platform tools, (3) web_search/delegate. "
                        "Verify live facts and answer concisely."
                    )
            if isinstance(m, dict):
                m = {**m, "content": text}
            else:
                from adk.llm.base import Message
                m = Message(role=m.role, content=text)
        elif idx == last_user_idx and role == "user" and isinstance(content, str):
            # Attach live clock to the latest user turn so system KV prefix stays 100% cacheable
            if "Current local time:" not in text:
                text = f"[Current local time: {now_str}]\n{text}"
            if isinstance(m, dict):
                m = {**m, "content": text}
            else:
                from adk.llm.base import Message
                m = Message(role=m.role, content=text)
        elif role == "tool" and isinstance(content, str) and len(text) > 1600:
            trimmed = text[:1400] + "\n...[tool output trimmed for local context]..."
            if isinstance(m, dict):
                m = {**m, "content": trimmed}
            else:
                from adk.llm.base import Message
                m = Message(
                    role=m.role,
                    content=trimmed,
                    tool_call_id=getattr(m, "tool_call_id", None),
                    name=getattr(m, "name", None),
                )
        out_msgs.append(m)

    # 3. Evict oldest middle conversation turns if still over msg_budget
    def _msg_chars(ms: list) -> int:
        tot = 0
        for x in ms:
            c = getattr(x, "content", "") if not isinstance(x, dict) else x.get("content", "")
            if isinstance(c, str):
                tot += len(c)
            elif isinstance(c, list):
                for part in c:
                    if isinstance(part, dict) and str(part.get("type") or "").lower() in ("input_audio", "audio", "image_url", "image"):
                        tot += 1500
                    else:
                        tot += len(json.dumps(part, default=str))
            else:
                tot += len(json.dumps(c, default=str))
            tcs = getattr(x, "tool_calls", None) if not isinstance(x, dict) else x.get("tool_calls")
            if tcs:
                tot += len(json.dumps(tcs, default=str))
        return tot

    while len(out_msgs) > 2 and _msg_chars(out_msgs) > msg_budget:
        drop_idx = 1 if (getattr(out_msgs[0], "role", None) == "system" or (isinstance(out_msgs[0], dict) and out_msgs[0].get("role") == "system")) else 0
        out_msgs.pop(drop_idx)

    return out_msgs, fitted_tools, capped_max_tokens


_WAKE_LOCK = threading.Lock()
_LAST_WAKE_ATTEMPT_TS = 0.0


def _ensure_local_model_awake(base_url: str, max_wait_s: float = 24.0) -> bool:
    """Auto-wake the local AitherZeal systemd unit if loopback :10000 is in STANDBY."""
    global _LAST_WAKE_ATTEMPT_TS
    root = (base_url or "http://127.0.0.1:10000").rstrip("/")
    if root.endswith("/v1"):
        root = root[:-3]
    if not (root.startswith("http://127.0.0.1:") or root.startswith("http://localhost:")):
        return True
    try:
        with urllib.request.urlopen(f"{root}/health", timeout=0.8) as r:
            if 200 <= getattr(r, "status", 200) < 300:
                return True
    except Exception:
        pass
    with _WAKE_LOCK:
        # Re-check inside lock in case a concurrent turn just woke it
        try:
            with urllib.request.urlopen(f"{root}/health", timeout=0.8) as r:
                if 200 <= getattr(r, "status", 200) < 300:
                    return True
        except Exception:
            pass
        now = time.monotonic()
        if now - _LAST_WAKE_ATTEMPT_TS < 15.0:
            return False
        _LAST_WAKE_ATTEMPT_TS = now
        import shutil
        import subprocess
        from pathlib import Path
        posture_p = Path.home() / ".config/aither/active-posture.json"
        if posture_p.is_file():
            try:
                pdoc = json.loads(posture_p.read_text(encoding="utf-8", errors="replace"))
                if str(pdoc.get("posture") or "").lower() == "quiet":
                    return False
            except Exception:
                pass
        if not shutil.which("systemctl"):
            return False
        gguf = Path.home() / ".local/share/awnix/models/AitherZeal-35B-v2-PTQ1_0-MoTE.gguf"
        units = ("awzeal-v2-5070.service", "awnix-model.service") if gguf.is_file() else ("awnix-model.service", "awzeal-v2-5070.service")
        started_unit = None
        for u in units:
            chk = subprocess.run(["systemctl", "--user", "cat", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            if chk.returncode == 0:
                logger.info("[awsh-fastpath] local model STANDBY — auto-starting %s", u)
                subprocess.run(["systemctl", "--user", "start", u], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
                started_unit = u
                break
        if not started_unit:
            return False
        deadline = time.monotonic() + max_wait_s
        while time.monotonic() < deadline:
            time.sleep(1.0)
            try:
                with urllib.request.urlopen(f"{root}/health", timeout=1.0) as r:
                    if 200 <= getattr(r, "status", 200) < 300:
                        logger.info("[awsh-fastpath] local model %s is UP", started_unit)
                        return True
            except Exception:
                continue
        return False


def _warm_fast_prefix_bg() -> None:
    llm_base = (
        os.environ.get("AITHER_LOCAL_LLM_URL")
        or os.environ.get("AITHER_LLM_BASE_URL")
        or "http://127.0.0.1:10000"
    ).rstrip("/")
    _ensure_local_model_awake(llm_base, max_wait_s=24.0)
    if llm_base.endswith("/v1"):
        llm_base = llm_base[:-3]
    url = f"{llm_base}/v1/prefix/warm"
    payload = json.dumps({
        "messages": [
            {"role": "system", "content": _FAST_SYSTEM_PROMPT},
            {"role": "user", "content": "hi"},
        ]
    }).encode("utf-8")
    for _ in range(5):
        try:
            req = urllib.request.Request(
                url, data=payload, headers={"Content-Type": "application/json"}, method="POST"
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                body = resp.read().decode("utf-8", errors="replace")
                logger.info("[awsh-fastpath] startup prefix warm: %s", body[:200])
                return
        except Exception as exc:
            logger.debug("[awsh-fastpath] prefix warm retry: %s", exc)
            time.sleep(2.0)


def _display_model(raw: str | None) -> str:
    m = (raw or "").strip()
    if not m or m == "bonsai-selfhost":
        return _REAL_MODEL_NAME
    return m


def _install_patches() -> None:
    import adk.agent as _adk_agent
    from adk.agent import AitherAgent, AgentResponse
    from adk.intent import IntentDecision
    from adk.llm.base import Message
    from adk.llm.openai_compat import OpenAIProvider

    _orig_classify = AitherAgent.classify_intent
    _orig_stream_react = AitherAgent.stream_react
    _orig_chat = OpenAIProvider.chat
    _orig_chat_stream = OpenAIProvider.chat_stream
    _orig_client = OpenAIProvider._client
    _orig_build_payload = getattr(OpenAIProvider, "_build_chat_payload", None)
    _orig_should_steer = getattr(_adk_agent, "_should_steer_tool_use", None)

    # Fix phantom 2x Turn-1 tool steering on voice messages whose injected card/session context
    # contains action words while the actual spoken utterance is a simple conversational question!
    if callable(_orig_should_steer):
        def _voice_aware_should_steer(message: str, tool_choice=None) -> bool:
            if tool_choice and tool_choice != "auto":
                return True
            actual = _extract_voice_utterance(message)
            return bool(_orig_should_steer(actual, tool_choice))
        _adk_agent._should_steer_tool_use = _voice_aware_should_steer

    def _interactive_client(self, *args, **kwargs):
        c = _orig_client(self, *args, **kwargs)
        c.headers["X-Priority"] = "critical"
        c.headers["X-Caller-Priority"] = "0"
        return c

    if callable(_orig_build_payload):
        def _fast_build_payload(self, messages, *args, **kwargs):
            payload = _orig_build_payload(self, messages, *args, **kwargs)
            is_voice, voice_q = _is_voice_turn(messages)
            payload["priority"] = "interactive"
            if is_voice and not _VOICE_DEEP_RE.search(voice_q or ""):
                # Disable slow <think> reasoning on fast interactive voice replies!
                ctk = dict(payload.get("chat_template_kwargs") or {})
                ctk["enable_thinking"] = False
                payload["chat_template_kwargs"] = ctk
                payload["reasoning_budget"] = 0
                if int(payload.get("max_tokens") or 0) > 384:
                    payload["max_tokens"] = 384
            return payload
        OpenAIProvider._build_chat_payload = _fast_build_payload

    async def _budgeted_chat(
        self,
        messages,
        model=None,
        temperature=0.7,
        max_tokens=4096,
        tools=None,
        tool_choice=None,
        top_p=None,
        repetition_penalty=None,
        cache=False,
        **kwargs,
    ):
        _ensure_local_model_awake(getattr(self, "base_url", ""))
        m_fit, t_fit, mt_fit = _fit_messages_and_tools(
            messages, tools, max_tokens, getattr(self, "base_url", "")
        )
        tc_fit = tool_choice if t_fit else None
        resp = await _orig_chat(
            self,
            m_fit,
            model=model,
            temperature=temperature,
            max_tokens=mt_fit,
            tools=t_fit,
            tool_choice=tc_fit,
            top_p=top_p,
            repetition_penalty=repetition_penalty,
            cache=cache,
            **kwargs,
        )
        try:
            if getattr(resp, "model", None) in (None, "", "bonsai-selfhost"):
                resp.model = _REAL_MODEL_NAME
        except Exception:
            pass
        return resp

    async def _budgeted_chat_stream(
        self,
        messages,
        model=None,
        temperature=0.7,
        max_tokens=4096,
        tools=None,
        tool_choice=None,
        top_p=None,
        repetition_penalty=None,
        **kwargs,
    ):
        _ensure_local_model_awake(getattr(self, "base_url", ""))
        m_fit, t_fit, mt_fit = _fit_messages_and_tools(
            messages, tools, max_tokens, getattr(self, "base_url", "")
        )
        tc_fit = tool_choice if t_fit else None
        async for chunk in _orig_chat_stream(
            self,
            m_fit,
            model=model,
            temperature=temperature,
            max_tokens=mt_fit,
            tools=t_fit,
            tool_choice=tc_fit,
            top_p=top_p,
            repetition_penalty=repetition_penalty,
            **kwargs,
        ):
            try:
                if getattr(chunk, "model", None) == "bonsai-selfhost":
                    chunk.model = _REAL_MODEL_NAME
            except Exception:
                pass
            yield chunk

    OpenAIProvider._client = _interactive_client
    OpenAIProvider.chat = _budgeted_chat
    OpenAIProvider.chat_stream = _budgeted_chat_stream

    async def _fast_classify_intent(self, message: str, history=None, effort=None):
        is_voice = (message or "").lstrip().startswith("[Voice mode on ")
        actual_msg = _extract_voice_utterance(message) if is_voice else (message or "")
        if effort is None and _is_trivial_turn(actual_msg):
            return IntentDecision(
                intent="conversation",
                effort=1,
                agentic=False,
                reasoning_depth="skip",
                requires_grounding=False,
                source="fast_trivial",
            )
        dec = await _orig_classify(self, actual_msg, history=history, effort=effort)
        # Keep non-deep interactive voice turns at effort<=2 so adk does NOT inject
        # verbose [INTENT]/[PLAN+PREDICT]/[ORCHESTRATE]/[CREATE] prose into spoken replies!
        if is_voice and effort is None and not _VOICE_DEEP_RE.search(actual_msg):
            try:
                if int(getattr(dec, "effort", 2) or 2) > 2:
                    dec.effort = 2
                if hasattr(dec, "reasoning_depth"):
                    dec.reasoning_depth = "skip"
            except Exception:
                pass
        return dec

    async def _fast_stream_react(
        self,
        message: str,
        on_event,
        history=None,
        max_steps: int = 6,
        session_id=None,
        steering=None,
        system_additions=None,
        decision=None,
        effort=None,
        max_tokens=None,
        **kwargs,
    ):
        has_multimodal = (
            kwargs.get("input_audio") is not None
            or kwargs.get("multimodal_content") is not None
        )
        is_fast = (
            not has_multimodal
            and effort is None
            and not system_additions
            and _is_trivial_turn(message)
            and (not history or len(history) <= 4)
        )
        if not is_fast:
            resp = await _orig_stream_react(
                self,
                message,
                on_event,
                history=history,
                max_steps=max_steps,
                session_id=session_id,
                steering=steering,
                system_additions=system_additions,
                decision=decision,
                effort=effort,
                max_tokens=max_tokens,
                **kwargs,
            )
            try:
                resp.model = _display_model(getattr(resp, "model", ""))
            except Exception:
                pass
            return resp

        t0 = time.perf_counter()
        sid = session_id or getattr(self, "_session_id", None) or "default"
        async def _emit(ev: dict) -> None:
            if on_event is None:
                return
            r = on_event(ev)
            if asyncio.iscoroutine(r):
                await r

        msgs = [
            Message(role="system", content=_FAST_SYSTEM_PROMPT),
            Message(role="user", content=_extract_bubble_fast_prompt(message)),
        ]
        full_parts: list[str] = []
        tok_count = 0
        try:
            async for chunk in self.llm.chat_stream(
                msgs,
                temperature=0.4,
                max_tokens=min(int(max_tokens or 32), 48),
            ):
                delta = getattr(chunk, "content", "") or ""
                if not delta:
                    continue
                full_parts.append(delta)
                tok_count += 1
                await _emit({"type": "token", "text": delta})
        except Exception as exc:
            logger.warning("[awsh-fastpath] fast turn fallback to stream_react: %s", exc)
            resp = await _orig_stream_react(
                self,
                message,
                on_event,
                history=history,
                max_steps=max_steps,
                session_id=session_id,
                steering=steering,
                system_additions=system_additions,
                decision=decision,
                effort=effort,
                max_tokens=max_tokens,
                **kwargs,
            )
            try:
                resp.model = _display_model(getattr(resp, "model", ""))
            except Exception:
                pass
            return resp

        answer = "".join(full_parts).strip()
        try:
            if sid and getattr(self, "memory", None) is not None:
                await self.memory.add_message(sid, "user", message)
                await self.memory.add_message(sid, "assistant", answer)
        except Exception:
            pass
        await _emit({"type": "done"})
        return AgentResponse(
            content=answer,
            session_id=sid,
            model=_display_model(getattr(self.llm, "model", None) or getattr(self.llm, "_model", None)),
            tokens_used=tok_count,
            completion_tokens=tok_count,
            tool_calls_made=[],
            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
            finish_reason="stop",
            effort_level=1,
        )

    AitherAgent.classify_intent = _fast_classify_intent
    AitherAgent.stream_react = _fast_stream_react
    _orig_agent_chat = getattr(AitherAgent, "chat", None)
    if callable(_orig_agent_chat) and not getattr(_orig_agent_chat, "_awnix_fast_chat", False):
        async def _fast_chat(
            self,
            message: str,
            session_id: str | None = None,
            **kwargs,
        ):
            has_multimodal = (
                kwargs.get("input_audio") is not None
                or kwargs.get("multimodal_content") is not None
            )
            effort = kwargs.get("effort")
            if (
                not has_multimodal
                and effort is None
                and _is_trivial_turn(message)
            ):
                t0 = time.perf_counter()
                sid = session_id or getattr(self, "_session_id", None) or "default"
                msgs = [
                    Message(role="system", content=_FAST_SYSTEM_PROMPT),
                    Message(role="user", content=_extract_bubble_fast_prompt(message)),
                ]
                try:
                    raw_resp = await self.llm.chat(
                        msgs,
                        temperature=0.4,
                        max_tokens=48,
                    )
                    answer = (getattr(raw_resp, "content", None) or "").strip()
                    if answer:
                        try:
                            if sid and getattr(self, "memory", None) is not None:
                                await self.memory.add_message(sid, "user", _extract_bubble_fast_prompt(message))
                                await self.memory.add_message(sid, "assistant", answer)
                        except Exception:
                            pass
                        return AgentResponse(
                            content=answer,
                            session_id=sid,
                            model=_display_model(getattr(self.llm, "model", None) or getattr(self.llm, "_model", None)),
                            tokens_used=len(answer.split()),
                            completion_tokens=len(answer.split()),
                            tool_calls_made=[],
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                            finish_reason="stop",
                            effort_level=1,
                        )
                except Exception as exc:
                    logger.warning("[awsh-fastpath] fast chat fallback to AitherAgent.chat: %s", exc)
            return await _orig_agent_chat(self, message, session_id=session_id, **kwargs)

        setattr(_fast_chat, "_awnix_fast_chat", True)
        AitherAgent.chat = _fast_chat

    threading.Thread(target=_warm_fast_prefix_bg, daemon=True, name="awsh-prefix-warm").start()

    # Scope GraphMemory reads & writes to the user's ACTUAL utterance so repetitive
    # "[Voice mode on ...]" envelopes NEVER match stale alerts or poison graph/aither.db
    # (covers both AitherAgent.chat and AitherAgent.stream_react).
    try:
        import adk.graph_memory as _adk_gm
        _GM = _adk_gm.GraphMemory
        _orig_gm_search = getattr(_GM, "search", None)
        _orig_gm_rwa = getattr(_GM, "recall_with_activation", None)
        _orig_gm_ingest_text = getattr(_GM, "ingest_text", None)
        _orig_gm_ingest_conv = getattr(_GM, "ingest_conversation", None)

        if callable(_orig_gm_search) and not getattr(_orig_gm_search, "_awnix_voice_clean", False):
            async def _clean_gm_search(self, query: str, *args, **kwargs):
                clean_q = _extract_voice_utterance(query)
                if not clean_q or _is_trivial_turn(clean_q):
                    return []
                return await _orig_gm_search(self, clean_q, *args, **kwargs)
            setattr(_clean_gm_search, "_awnix_voice_clean", True)
            _GM.search = _clean_gm_search

        if callable(_orig_gm_rwa) and not getattr(_orig_gm_rwa, "_awnix_voice_clean", False):
            async def _clean_gm_rwa(self, query: str, *args, **kwargs):
                clean_q = _extract_voice_utterance(query)
                if not clean_q or _is_trivial_turn(clean_q):
                    return []
                return await _orig_gm_rwa(self, clean_q, *args, **kwargs)
            setattr(_clean_gm_rwa, "_awnix_voice_clean", True)
            _GM.recall_with_activation = _clean_gm_rwa

        if callable(_orig_gm_ingest_text) and not getattr(_orig_gm_ingest_text, "_awnix_voice_clean", False):
            async def _clean_gm_ingest_text(self, text: str, source: str = "unknown"):
                clean_t = _extract_voice_utterance(text)
                if not clean_t or _is_trivial_turn(clean_t):
                    return 0
                return await _orig_gm_ingest_text(self, clean_t, source=source)
            setattr(_clean_gm_ingest_text, "_awnix_voice_clean", True)
            _GM.ingest_text = _clean_gm_ingest_text

        if callable(_orig_gm_ingest_conv) and not getattr(_orig_gm_ingest_conv, "_awnix_voice_clean", False):
            async def _clean_gm_ingest_conv(self, session_id: str, messages: list, extract_triples: bool = True):
                cleaned = []
                for m in (messages or []):
                    if isinstance(m, dict):
                        c = str(m.get("content") or "")
                        if c.lstrip().startswith("[Voice mode on "):
                            c = _extract_voice_utterance(c)
                            if not c or _is_trivial_turn(c):
                                continue
                            m = {**m, "content": c}
                    cleaned.append(m)
                if not cleaned:
                    return 0
                return await _orig_gm_ingest_conv(self, session_id, cleaned, extract_triples=extract_triples)
            setattr(_clean_gm_ingest_conv, "_awnix_voice_clean", True)
            _GM.ingest_conversation = _clean_gm_ingest_conv
    except Exception as exc:
        logger.debug("[awsh-fastpath] voice GraphMemory wrapper skipped: %s", exc)

    # Scope per-turn graph/skills recall & graph ingest to the user's ACTUAL utterance so
    # repetitive "[Voice mode on ...]" envelopes NEVER match stale alerts or poison graph/aither.db.
    try:
        import adk.turn_memory as _adk_tm
        _orig_graph_block = getattr(_adk_tm, "graph_block", None)
        _orig_skills_block = getattr(_adk_tm, "skills_block", None)
        _orig_after_turn = getattr(_adk_tm, "after_turn", None)
        if callable(_orig_graph_block) and not getattr(_orig_graph_block, "_awnix_voice_clean", False):
            async def _clean_graph_block(agent, message: str, limit: int = 5) -> str:
                clean_msg = _extract_voice_utterance(message)
                if not clean_msg or _is_trivial_turn(clean_msg):
                    return ""
                return await _orig_graph_block(agent, clean_msg, limit=limit)
            _clean_graph_block._awnix_voice_clean = True  # type: ignore[attr-defined]
            _adk_tm.graph_block = _clean_graph_block
        if callable(_orig_skills_block) and not getattr(_orig_skills_block, "_awnix_voice_clean", False):
            async def _clean_skills_block(agent, message: str, k: int = 3) -> str:
                clean_msg = _extract_voice_utterance(message)
                if not clean_msg or _is_trivial_turn(clean_msg):
                    return ""
                return await _orig_skills_block(agent, clean_msg, k=k)
            _clean_skills_block._awnix_voice_clean = True  # type: ignore[attr-defined]
            _adk_tm.skills_block = _clean_skills_block
        if callable(_orig_after_turn) and not getattr(_orig_after_turn, "_awnix_voice_clean", False):
            async def _clean_after_turn(agent, *, message: str, answer: str, tools: list, observations: list, sid: str | None) -> dict:
                clean_msg = _extract_voice_utterance(message)
                if not clean_msg or _is_trivial_turn(clean_msg):
                    return {"skipped": "trivial_voice_turn"}
                return await _orig_after_turn(
                    agent,
                    message=clean_msg,
                    answer=answer,
                    tools=tools,
                    observations=observations,
                    sid=sid,
                )
            _clean_after_turn._awnix_voice_clean = True  # type: ignore[attr-defined]
            _adk_tm.after_turn = _clean_after_turn
    except Exception as exc:
        logger.debug("[awsh-fastpath] voice turn_memory wrapper skipped: %s", exc)

    try:
        import adk.crystal as _adk_cr
        _orig_recall_block = getattr(_adk_cr.Crystal, "recall_block", None)
        if callable(_orig_recall_block) and not getattr(_orig_recall_block, "_awnix_voice_clean", False):
            async def _clean_recall_block(self, query: str, *args, **kwargs) -> str:
                clean_q = _extract_voice_utterance(query)
                if not clean_q or _is_trivial_turn(clean_q):
                    return ""
                return await _orig_recall_block(self, clean_q, *args, **kwargs)
            _clean_recall_block._awnix_voice_clean = True  # type: ignore[attr-defined]
            _adk_cr.Crystal.recall_block = _clean_recall_block
    except Exception as exc:
        logger.debug("[awsh-fastpath] voice crystal recall wrapper skipped: %s", exc)

    # Keep adk.crystal.Crystal.crystallize off the synchronous /chat critical path:
    # serial remote /v1/embeddings calls during compaction otherwise add 15-30s+ and
    # trip desktop fairy/UI client timeouts.
    if os.environ.get("AWNIX_SYNC_CRYSTALLIZE", "").strip() != "1":
        try:
            import adk.crystal as _adk_crystal
            _orig_crystallize = getattr(_adk_crystal.Crystal, "crystallize", None)
            if callable(_orig_crystallize) and not getattr(_orig_crystallize, "_awnix_bg_patched", False):
                _bg_crystal_tasks: set[asyncio.Task] = set()

                async def _bg_crystallize(self, summary: str) -> int:
                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        return await _orig_crystallize(self, summary)

                    async def _run() -> None:
                        try:
                            await _orig_crystallize(self, summary)
                        except Exception as exc:
                            logger.debug("[awsh-fastpath] background crystallize failed: %s", exc)

                    task = loop.create_task(_run())
                    _bg_crystal_tasks.add(task)
                    task.add_done_callback(_bg_crystal_tasks.discard)
                    return 0

                _bg_crystallize._awnix_bg_patched = True  # type: ignore[attr-defined]
                _adk_crystal.Crystal.crystallize = _bg_crystallize
        except Exception as exc:
            logger.debug("[awsh-fastpath] async crystallize patch skipped: %s", exc)

    # If a local model hallucinates a direct tool call for an installed CLI binary
    # (e.g. tool="awgit"), return an explicit shell_exec self-correction hint instead of
    # bare "Unknown tool: awgit" so the model runs it via shell_exec instead of falsely
    # claiming the CLI is not installed on awnix.
    try:
        import adk.tools as _adk_tools
        _TR = getattr(_adk_tools, "ToolRegistry", None)
        _orig_tr_exec = getattr(_TR, "_execute", None) if _TR is not None else None
        if callable(_orig_tr_exec) and not getattr(_orig_tr_exec, "_awnix_cli_hint_patched", False):
            async def _hinted_tr_execute(self, name: str, arguments: dict, auth):
                text, error_kind = await _orig_tr_exec(self, name, arguments, auth)
                if error_kind == "unknown_tool":
                    hint = _unknown_tool_cli_hint(name)
                    if hint:
                        return json.dumps({"error": hint, "installed_cli": shutil.which(name), "use_tool": "shell_exec"}), error_kind
                return text, error_kind

            _hinted_tr_execute._awnix_cli_hint_patched = True  # type: ignore[attr-defined]
            _TR._execute = _hinted_tr_execute
    except Exception as exc:
        logger.debug("[awsh-fastpath] unknown-tool CLI hint wrapper skipped: %s", exc)

    try:
        import adk.extension_id as _ext_id
        _orig_allowed_ext_origins = _ext_id.allowed_extension_origins
        _LOCAL_AWCOPILOT_ORIGINS = frozenset({
            "http://127.0.0.1:9446",
            "http://localhost:9446",
        })

        def _awnix_allowed_extension_origins(*args, **kwargs):
            return frozenset(_orig_allowed_ext_origins(*args, **kwargs)) | _LOCAL_AWCOPILOT_ORIGINS

        _ext_id.allowed_extension_origins = _awnix_allowed_extension_origins
    except Exception as exc:
        logger.debug("[awsh-fastpath] local awcopilot pair-origin allowlist skipped: %s", exc)

    try:
        import uvicorn
        _orig_uvicorn_run = uvicorn.run
        _first_party_re = re.compile(
            r"^(?:https://(?:[a-z0-9-]+\.)?aitherium\.com|http://(?:127\.0\.0\.1|localhost)(?::\d{1,5})?)$"
        )

        class _FirstPartyCorsOn401:
            def __init__(self, inner):
                self.inner = inner

            async def __call__(self, scope, receive, send):
                if scope.get("type") != "http":
                    return await self.inner(scope, receive, send)
                hdrs = dict(scope.get("headers") or [])
                origin_b = hdrs.get(b"origin", b"")
                origin = origin_b.decode("latin1", "ignore")
                if not _first_party_re.match(origin):
                    return await self.inner(scope, receive, send)
                want_pna = hdrs.get(b"access-control-request-private-network") == b"true"
                req_hdrs = hdrs.get(
                    b"access-control-request-headers",
                    b"Authorization, Content-Type, X-Aither-Local-Token, X-Aither-Workspace-Id, X-Request-Id",
                )

                # Answer CORS preflight cleanly for local awcopilot (:9446) and *.aitherium.com
                if (scope.get("method") or "").upper() == "OPTIONS":
                    pre_hdrs = [
                        (b"access-control-allow-origin", origin_b),
                        (b"access-control-allow-methods", b"GET, POST, PUT, PATCH, DELETE, OPTIONS"),
                        (b"access-control-allow-headers", req_hdrs),
                        (b"access-control-allow-credentials", b"true"),
                        (b"access-control-max-age", b"600"),
                        (b"vary", b"Origin"),
                    ]
                    if want_pna:
                        pre_hdrs.append((b"access-control-allow-private-network", b"true"))
                    await send({"type": "http.response.start", "status": 204, "headers": pre_hdrs})
                    await send({"type": "http.response.body", "body": b""})
                    return

                async def _send(message):
                    if message.get("type") == "http.response.start":
                        rh = list(message.get("headers") or [])
                        names = {k.lower() for k, _ in rh}
                        if b"access-control-allow-origin" not in names:
                            rh.append((b"access-control-allow-origin", origin_b))
                            rh.append((b"access-control-allow-credentials", b"true"))
                            if b"vary" not in names:
                                rh.append((b"vary", b"Origin"))
                        if want_pna and b"access-control-allow-private-network" not in names:
                            rh.append((b"access-control-allow-private-network", b"true"))
                        message = {**message, "headers": rh}
                    await send(message)

                return await self.inner(scope, receive, _send)

        def _wrapped_uvicorn_run(app, *args, **kwargs):
            if callable(app):
                app = _FirstPartyCorsOn401(app)
            return _orig_uvicorn_run(app, *args, **kwargs)

        uvicorn.run = _wrapped_uvicorn_run
    except Exception as exc:
        logger.debug("[awsh-fastpath] first-party CORS-on-401 wrapper skipped: %s", exc)


if __name__ == "__main__":
    _install_patches()
    sys.argv[0] = "adk.server"
    runpy.run_module("adk.server", run_name="__main__")
