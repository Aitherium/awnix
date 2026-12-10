"""Optional LLM rung — local llama.cpp restructuring of ``llm_assist`` fields only.

The v1 pipeline is deterministic and needs no model. A pack may flag free-text
fields ``llm_assist: true`` (e.g. a SOAP note squeezed into an 800-char box);
when the office OPTS IN, this rung rewrites only those fields' values with a
local model, and the fields stay in ``llm_assist_fields`` so the UI keeps them
in the "needs human review" group.

Hard rules (PHI never leaves the machine):
- off unless ``AITHER_FORMBRIDGE_LLM=llamacpp``;
- the llama-server endpoint (``AITHER_FORMBRIDGE_LLM_URL``, default
  ``http://127.0.0.1:8080``) must be a loopback host — anything else disables the
  rung rather than sending PHI over a network;
- only ``llm_assist`` fields that already resolved to a value are sent; every
  other field is never shown to the model;
- any model failure keeps the deterministic value (never blocks a fill), and the
  result is clamped to the entry's ``max_len``.

Instructions come from the pack's ``skills/note-restructure.md`` when present,
else a built-in conservative prompt. The BYO-Anthropic (BAA) rung is a separate,
customer-executed step and is not implemented here.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.request
from collections.abc import Callable
from urllib.parse import urlparse

from adk.formbridge.mapper import FillResolution, MappingPack

logger = logging.getLogger("adk.formbridge.llm_rung")

_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
_DEFAULT_URL = "http://127.0.0.1:8080"
_DEFAULT_MODEL = "default"  # llama-server answers for the one GGUF it serves

DEFAULT_INSTRUCTIONS = (
    "You restructure clinical free-text for a form field. Rewrite the text below "
    "as clear, concise prose that fits the field. Do NOT add facts, diagnoses, "
    "codes, dates or numbers that are not in the text. Do NOT drop any finding. "
    "Return only the rewritten text."
)

Generator = Callable[[str, str], str]  # (prompt, model) -> text


def llm_config() -> tuple[bool, str, str, str]:
    """(enabled, reason, url, model). Disabled with a reason when not opted in or
    when the endpoint is not loopback."""
    from adk.legacy_backend import migrate_backend_name, migrate_base_url

    mode = migrate_backend_name(
        os.getenv("AITHER_FORMBRIDGE_LLM", "").strip().lower(), "AITHER_FORMBRIDGE_LLM")
    url = os.getenv("AITHER_FORMBRIDGE_LLM_URL", _DEFAULT_URL).strip() or _DEFAULT_URL
    url = migrate_base_url(url).removesuffix("/v1")
    model = os.getenv("AITHER_FORMBRIDGE_LLM_MODEL", _DEFAULT_MODEL).strip() or _DEFAULT_MODEL
    if mode != "llamacpp":
        return False, "LLM rung off (set AITHER_FORMBRIDGE_LLM=llamacpp to opt in)", url, model
    host = (urlparse(url).hostname or "").lower()
    if host not in _LOOPBACK_HOSTS:
        why = f"LLM rung refused: {host or url!r} is not loopback (PHI stays local)"
        return False, why, url, model
    return True, "ok", url, model


def _llamacpp_generate(url: str) -> Generator:
    def gen(prompt: str, model: str) -> str:
        body = json.dumps({
            "model": model, "messages": [{"role": "user", "content": prompt}],
            "stream": False, "temperature": 0,
        }).encode("utf-8")
        req = urllib.request.Request(
            url.rstrip("/") + "/v1/chat/completions", data=body,
            headers={"Content-Type": "application/json"}, method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:  # noqa: S310 - loopback-pinned above
            data = json.loads(resp.read().decode("utf-8"))
            choices = data.get("choices") or [{}]
            return str((choices[0].get("message") or {}).get("content", ""))
    return gen


def _instructions(pack: MappingPack) -> str:
    skill = pack.root / "skills" / "note-restructure.md"
    try:
        if skill.is_file():
            text = skill.read_text(encoding="utf-8").strip()
            if text:
                return text
    except OSError as e:
        logger.warning("formbridge: unreadable pack skill, using built-in prompt: %s", e)
    return DEFAULT_INSTRUCTIONS


def restructure(
    resolution: FillResolution,
    pack: MappingPack,
    *,
    generate: Generator | None = None,
) -> list[str]:
    """Rewrite resolved ``llm_assist`` values in place; return the fields changed.

    No-op (returns []) unless the rung is enabled. ``generate`` is injectable for
    tests; by default it posts to the loopback llama-server endpoint.
    """
    if not resolution.llm_assist_fields:
        return []
    enabled, reason, url, model = llm_config()
    if not enabled:
        logger.debug("formbridge: %s", reason)
        return []
    gen = generate or _llamacpp_generate(url)
    entries = {e["pdf_field"]: e for e in pack.form(resolution.form_id).fill}
    instructions = _instructions(pack)
    changed: list[str] = []
    for name in resolution.llm_assist_fields:
        value = resolution.values.get(name, "")
        if not value.strip():
            continue
        entry = entries.get(name, {})
        max_len = entry.get("max_len")
        bounded = isinstance(max_len, int) and max_len > 0
        limit = f" Keep it under {max_len} characters." if bounded else ""
        prompt = f"{instructions}{limit}\n\nTEXT:\n{value}\n"
        try:
            out = (gen(prompt, model) or "").strip()
        except Exception as e:  # never block a fill on the optional rung
            logger.warning("formbridge: LLM rung failed for %s, keeping deterministic value: %s",
                           name, type(e).__name__)
            continue
        if not out:
            continue
        if isinstance(max_len, int) and max_len > 0:
            out = out[:max_len]
        resolution.values[name] = out
        changed.append(name)
    return changed
