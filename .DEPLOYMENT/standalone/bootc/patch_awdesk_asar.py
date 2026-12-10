#!/usr/bin/env python3.11
"""Deterministic Electron app.asar patcher for awdesk v0.1.44 on awnix-hypr.

Applies and verifies runtime patches across:
  - F49: Damped rotary momentum + magnetic snap-to-detent on wheel handlers
         (electron/quick-menu.html radial ring & electron/orb.html swarm ring)
  - F50: Non-overlapping 400x400 radial bounds (electron/quick-menu.cjs),
         movable fairy/bubble + unpinned drag preservation + Linux
         setIgnoreMouseEvents guard (electron/orb-window.cjs), visible
         #dragbar (electron/orb.html), global sender-aware drag IPC
         including WebContentsView children (electron/main.cjs), and
         sandbox-safe left-mouse header-bar drag across all *preload*.cjs
  - F51: Local awnix port mapping (:10000-:10003, :9448 w/ X-Aw-Hub-Token &
         self-signed TLS) + awrise installed/jobs_initialized handling across
         connections/wakes-feed/sessions/system/vision/voice/connect/browser
         clients and dist/assets/main-*.js
  - F57: Suppress broken 6-icon vertical <Beads /> rail and Linux 320x480
         avatarWindow unless explicitly opted in (command-registry.cjs,
         dist/assets/main-*.js, main.cjs — including tenant mode)
  - F58: Linux fairy voice bridge via awnix-voice / :9448 / :10001 +
         $XDG_RUNTIME_DIR/awnix-voice/state mirroring (main.cjs, orb.html)
  - GAP-10-4 / Iter 9: Fail-closed bridge-server.cjs JSON error mapping
         (/chrome/result, /browser/open, /console/open, /roster/capture,
         /speak -> 400 INVALID_JSON, 413 BODY_TOO_LARGE)

Usage:
  python3.11 patch_awdesk_asar.py [--verify-only] [path/to/app.asar]
  python3.11 patch_awdesk_asar.py --self-test
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

ASAR_BLOCK_SIZE = 4 * 1024 * 1024
DEFAULT_ASAR_PATH = Path("/opt/awdesk/resources/app.asar")
PATCH_MARKER = "awnix-v0144-patched"


# ---------------------------------------------------------------------------
# ASAR reader / verifier / atomic repacker
# ---------------------------------------------------------------------------


def _sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _compute_integrity(data: bytes) -> dict[str, Any]:
    blocks = [
        _sha256_hex(data[i : i + ASAR_BLOCK_SIZE])
        for i in range(0, len(data), ASAR_BLOCK_SIZE)
    ] or [_sha256_hex(b"")]
    return {
        "algorithm": "SHA256",
        "hash": _sha256_hex(data),
        "blockSize": ASAR_BLOCK_SIZE,
        "blocks": blocks,
    }


def read_asar(asar_path: Path) -> tuple[dict[str, Any], bytes, int]:
    """Parse an ASAR archive into (header_dict, data_region_bytes, data_offset)."""
    raw = asar_path.read_bytes()
    if len(raw) < 16:
        raise ValueError(f"ASAR too small ({len(raw)} bytes): {asar_path}")
    header_size_tag, pickle_size, _inner_size, json_len = struct.unpack(
        "<IIII", raw[:16]
    )
    if header_size_tag != 4:
        raise ValueError(f"Unexpected ASAR header tag {header_size_tag}")
    data_offset = 8 + pickle_size
    if data_offset > len(raw) or 16 + json_len > data_offset:
        raise ValueError("Corrupt ASAR header lengths")
    header = json.loads(raw[16 : 16 + json_len].decode("utf-8"))
    return header, raw[data_offset:], data_offset


def _iter_packed_files(
    node: dict[str, Any], prefix: str = ""
) -> list[tuple[str, dict[str, Any]]]:
    out: list[tuple[str, dict[str, Any]]] = []
    files = node.get("files")
    if not isinstance(files, dict):
        return out
    for name, child in files.items():
        rel = f"{prefix}/{name}" if prefix else name
        if "files" in child:
            out.extend(_iter_packed_files(child, rel))
        elif not child.get("unpacked", False):
            out.append((rel, child))
    return out


def verify_asar(asar_path: Path) -> int:
    """Verify every packed ASAR entry's offset, size, and SHA-256 integrity."""
    header, data, _ = read_asar(asar_path)
    entries = _iter_packed_files(header)
    for rel, meta in entries:
        size = int(meta["size"])
        offset = int(meta["offset"])
        if offset < 0 or offset + size > len(data):
            raise ValueError(
                f"Out-of-bounds ASAR entry {rel}: off={offset} size={size}"
            )
        blob = data[offset : offset + size]
        integ = meta.get("integrity")
        if isinstance(integ, dict):
            expected = integ.get("hash")
            actual = _sha256_hex(blob)
            if expected and actual != expected:
                raise ValueError(
                    f"SHA-256 mismatch on {rel}: {actual} != {expected}"
                )
            bsize = int(integ.get("blockSize") or ASAR_BLOCK_SIZE)
            blocks = integ.get("blocks") or []
            if blocks:
                calc_blocks = [
                    _sha256_hex(blob[i : i + bsize])
                    for i in range(0, len(blob), bsize)
                ] or [_sha256_hex(b"")]
                if calc_blocks != blocks:
                    raise ValueError(f"Block hash mismatch on {rel}")
    return len(entries)


def write_asar(
    asar_path: Path, header: dict[str, Any], blobs: dict[str, bytes]
) -> None:
    """Repack header + file blobs atomically with exact offsets and SHA-256."""
    data_chunks: list[bytes] = []
    cursor = 0

    def rebuild(node: dict[str, Any], prefix: str = "") -> None:
        nonlocal cursor
        files = node.get("files")
        if not isinstance(files, dict):
            return
        for name, child in files.items():
            rel = f"{prefix}/{name}" if prefix else name
            if "files" in child:
                rebuild(child, rel)
            elif not child.get("unpacked", False):
                blob = blobs[rel]
                child["size"] = len(blob)
                child["offset"] = str(cursor)
                child["integrity"] = _compute_integrity(blob)
                data_chunks.append(blob)
                cursor += len(blob)

    rebuild(header)
    json_bytes = json.dumps(
        header, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    pad_len = (4 - (len(json_bytes) % 4)) % 4
    padded_json = json_bytes + (b"\x00" * pad_len)
    pickle_size = 8 + len(padded_json)
    prefix = struct.pack(
        "<IIII", 4, pickle_size, pickle_size - 4, len(json_bytes)
    )
    tmp_path = asar_path.with_name(f".{asar_path.name}.{os.getpid()}.tmp")
    with tmp_path.open("wb") as fh:
        fh.write(prefix)
        fh.write(padded_json)
        for chunk in data_chunks:
            fh.write(chunk)
    os.replace(tmp_path, asar_path)


# ---------------------------------------------------------------------------
# Patch helpers
# ---------------------------------------------------------------------------


def _replace_once(
    text: str, old: str, new: str, *, marker: str, label: str
) -> str:
    if marker in text:
        return text
    count = text.count(old)
    if count != 1:
        raise ValueError(
            f"Patch '{label}' expected 1 match, found {count} for: {old[:80]!r}"
        )
    return text.replace(old, new, 1)


def _replace_any(
    text: str, olds: list[str], new: str, *, marker: str, label: str
) -> str:
    if marker in text:
        return text
    for old in olds:
        if old in text:
            if text.count(old) != 1:
                raise ValueError(
                    f"Patch '{label}' matched {text.count(old)} times"
                )
            return text.replace(old, new, 1)
    raise ValueError(f"Patch '{label}' matched none of {len(olds)} patterns")


def _extract_inline_scripts(html_text: str) -> list[str]:
    scripts = re.findall(
        r"<script(?![^>]*\bsrc=)[^>]*>([\s\S]*?)</script>",
        html_text,
        flags=re.IGNORECASE,
    )
    return [s for s in scripts if s.strip()]


# ---------------------------------------------------------------------------
# F49: Damped rotary momentum + magnetic snap-to-detent
# ---------------------------------------------------------------------------

QUICK_MENU_WHEEL_OLD = (
    '  // Scroll wheel flips Tools / Fairy / More ring pages smoothly while holding'
    ' Alt+Space.\n'
    '  document.addEventListener("wheel", (event) => {\n'
    '    if (mode !== "radial" || pages.length <= 1) return;\n'
    '    event.preventDefault();\n'
    '    const step = event.deltaY > 0 ? 1 : -1;\n'
    '    const next = (currentPage + step + pages.length) % pages.length;\n'
    '    void choose(`radial:page:${next}`);\n'
    '  }, { passive: false });'
)

QUICK_MENU_WHEEL_NEW = (
    '  // /* awnix-f49-momentum */ Damped rotary momentum + magnetic snap-to-detent'
    '.\n'
    '  const ringEl = document.getElementById("ring");\n'
    '  let wheelVel = 0;\n'
    '  let wheelPhase = 0;\n'
    '  let wheelRaf = 0;\n'
    '  let wheelLastTs = 0;\n'
    '  function renderWheelTilt() {\n'
    '    if (!ringEl) return;\n'
    '    const deg = Math.max(-18, Math.min(18, wheelPhase * 28));\n'
    '    ringEl.style.transform = Math.abs(deg) < 0.08 ? "" : `rotate(${deg.toFixed'
    '(2)}deg)`;\n'
    '  }\n'
    '  function stepRadialPage(dir) {\n'
    '    if (pages.length <= 1) return;\n'
    '    const next = (currentPage + dir + pages.length) % pages.length;\n'
    '    void choose(`radial:page:${next}`);\n'
    '  }\n'
    '  function tickWheelMomentum(ts) {\n'
    '    wheelRaf = 0;\n'
    '    if (mode !== "radial" || pages.length <= 1) {\n'
    '      wheelVel = 0;\n'
    '      wheelPhase = 0;\n'
    '      wheelLastTs = 0;\n'
    '      renderWheelTilt();\n'
    '      return;\n'
    '    }\n'
    '    const dt = wheelLastTs ? Math.min(48, Math.max(4, ts - wheelLastTs)) : 16.'
    '6667;\n'
    '    wheelLastTs = ts;\n'
    '    const frames = dt / 16.6667;\n'
    '    wheelVel *= Math.pow(0.86, frames);\n'
    '    wheelPhase += wheelVel * frames;\n'
    '    while (wheelPhase >= 0.5) {\n'
    '      wheelPhase -= 1;\n'
    '      stepRadialPage(1);\n'
    '    }\n'
    '    while (wheelPhase <= -0.5) {\n'
    '      wheelPhase += 1;\n'
    '      stepRadialPage(-1);\n'
    '    }\n'
    '    if (Math.abs(wheelVel) < 0.015) {\n'
    '      wheelVel = 0;\n'
    '      wheelPhase *= Math.pow(0.78, frames);\n'
    '    }\n'
    '    renderWheelTilt();\n'
    '    if (Math.abs(wheelVel) >= 0.004 || Math.abs(wheelPhase) >= 0.01) {\n'
    '      wheelRaf = window.requestAnimationFrame(tickWheelMomentum);\n'
    '    } else {\n'
    '      wheelPhase = 0;\n'
    '      wheelLastTs = 0;\n'
    '      renderWheelTilt();\n'
    '    }\n'
    '  }\n'
    '  document.addEventListener("wheel", (event) => {\n'
    '    if (mode !== "radial" || pages.length <= 1) return;\n'
    '    event.preventDefault();\n'
    '    if (event.deltaMode === 1) {\n'
    '      wheelVel = 0;\n'
    '      wheelPhase = 0;\n'
    '      renderWheelTilt();\n'
    '      const dir = (Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.de'
    'ltaY : event.deltaX) > 0 ? 1 : -1;\n'
    '      stepRadialPage(dir);\n'
    '      return;\n'
    '    }\n'
    '    const raw = Math.abs(event.deltaY) >= Math.abs(event.deltaX) ? event.delta'
    'Y : event.deltaX;\n'
    '    if (!Number.isFinite(raw) || Math.abs(raw) < 0.5) return;\n'
    '    wheelVel = Math.max(-0.32, Math.min(0.32, wheelVel + raw * 0.002));\n'
    '    if (!wheelRaf) {\n'
    '      wheelLastTs = 0;\n'
    '      wheelRaf = window.requestAnimationFrame(tickWheelMomentum);\n'
    '    }\n'
    '  }, { passive: false });'
)

ORB_SWARM_WHEEL_OLD = (
    '    let wheelTimer = 0;\n'
    '    window.addEventListener("wheel", (e) => {\n'
    '      if ((!hotMate && Date.now() >= wheelUntil) || dragging) return;\n'
    '      e.preventDefault();\n'
    '      wheelUntil = Date.now() + 1500;\n'
    '      if (wheelTimer) window.clearTimeout(wheelTimer);\n'
    '      wheelTimer = window.setTimeout(() => { wheelTimer = 0; if (!hotMate && !'
    'dragging) setInside(false); }, 1550);\n'
    '      api.swarmWheel(e.deltaY);\n'
    '    }, { passive: false });'
)

ORB_SWARM_WHEEL_NEW = (
    '    let wheelTimer = 0;\n'
    '    /* awnix-f49-swarm-momentum */\n'
    '    let swarmWheelVel = 0;\n'
    '    let swarmWheelPhase = 0;\n'
    '    let swarmWheelRaf = 0;\n'
    '    let swarmWheelLastTs = 0;\n'
    '    function tickSwarmWheel(ts) {\n'
    '      swarmWheelRaf = 0;\n'
    '      if (dragging) {\n'
    '        swarmWheelVel = 0;\n'
    '        swarmWheelPhase = 0;\n'
    '        swarmWheelLastTs = 0;\n'
    '        return;\n'
    '      }\n'
    '      const dt = swarmWheelLastTs ? Math.min(48, Math.max(4, ts - swarmWheelLa'
    'stTs)) : 16.6667;\n'
    '      swarmWheelLastTs = ts;\n'
    '      const frames = dt / 16.6667;\n'
    '      swarmWheelVel *= Math.pow(0.86, frames);\n'
    '      swarmWheelPhase += swarmWheelVel * frames;\n'
    '      while (swarmWheelPhase >= 16) {\n'
    '        swarmWheelPhase -= 32;\n'
    '        api.swarmWheel(120);\n'
    '      }\n'
    '      while (swarmWheelPhase <= -16) {\n'
    '        swarmWheelPhase += 32;\n'
    '        api.swarmWheel(-120);\n'
    '      }\n'
    '      if (Math.abs(swarmWheelVel) < 1.1) {\n'
    '        swarmWheelVel = 0;\n'
    '        swarmWheelPhase *= Math.pow(0.76, frames);\n'
    '      }\n'
    '      if (Math.abs(swarmWheelVel) >= 0.25 || Math.abs(swarmWheelPhase) >= 0.6)'
    ' {\n'
    '        swarmWheelRaf = window.requestAnimationFrame(tickSwarmWheel);\n'
    '      } else {\n'
    '        swarmWheelPhase = 0;\n'
    '        swarmWheelLastTs = 0;\n'
    '      }\n'
    '    }\n'
    '    window.addEventListener("wheel", (e) => {\n'
    '      if ((!hotMate && Date.now() >= wheelUntil) || dragging) return;\n'
    '      e.preventDefault();\n'
    '      wheelUntil = Date.now() + 1500;\n'
    '      if (wheelTimer) window.clearTimeout(wheelTimer);\n'
    '      wheelTimer = window.setTimeout(() => { wheelTimer = 0; if (!hotMate && !'
    'dragging) setInside(false); }, 1550);\n'
    '      if (e.deltaMode === 1) {\n'
    '        swarmWheelVel = 0;\n'
    '        swarmWheelPhase = 0;\n'
    '        api.swarmWheel(e.deltaY);\n'
    '        return;\n'
    '      }\n'
    '      const raw = Math.abs(e.deltaY) >= Math.abs(e.deltaX) ? e.deltaY : e.delt'
    'aX;\n'
    '      if (!Number.isFinite(raw) || Math.abs(raw) < 0.5) return;\n'
    '      swarmWheelVel = Math.max(-42, Math.min(42, swarmWheelVel + raw * 0.2));\n'
    '      if (!swarmWheelRaf) {\n'
    '        swarmWheelLastTs = 0;\n'
    '        swarmWheelRaf = window.requestAnimationFrame(tickSwarmWheel);\n'
    '      }\n'
    '    }, { passive: false });'
)


# ---------------------------------------------------------------------------
# F50: Non-overlapping wheel bounds + native drag across all Desk windows
# ---------------------------------------------------------------------------

RADIAL_BOUNDS_OLD = (
    'function radialBounds(cursor, workArea, size = RADIAL.size, margin = 8) {\n'
    '  const area = workArea && Number.isFinite(workArea.width) ? workArea : { x: 0'
    ', y: 0, width: 1920, height: 1080 };\n'
    '  const n = Math.max(1, Number(size) || RADIAL.size);\n'
    '  const cx = Number(cursor && cursor.x) || 0;\n'
    '  const cy = Number(cursor && cursor.y) || 0;\n'
    '  const minX = area.x + margin;\n'
    '  const maxX = Math.max(minX, area.x + area.width - n - margin);\n'
    '  const minY = area.y + margin;\n'
    '  const maxY = Math.max(minY, area.y + area.height - n - margin);\n'
    '  const x = Math.round(Math.min(Math.max(cx - n / 2, minX), maxX));\n'
    '  const y = Math.round(Math.min(Math.max(cy - n / 2, minY), maxY));\n'
    '  return { x, y, width: n, height: n, center: { x: x + n / 2, y: y + n / 2 } }'
    ';\n'
    '}'
)

RADIAL_BOUNDS_NEW = (
    '/* awnix-f50-radial-bounds */\n'
    'function rectOverlapArea(a, b) {\n'
    '  const ix = Math.max(0, Math.min(a.x + a.width, b.x + b.width) - Math.max(a.x'
    ', b.x));\n'
    '  const iy = Math.max(0, Math.min(a.y + a.height, b.y + b.height) - Math.max(a'
    '.y, b.y));\n'
    '  return ix * iy;\n'
    '}\n'
    'function radialBounds(cursor, workArea, size = RADIAL.size, margin = 8, avoidR'
    'ects = []) {\n'
    '  const area = workArea && Number.isFinite(workArea.width) ? workArea : { x: 0'
    ', y: 0, width: 1920, height: 1080 };\n'
    '  const n = Math.max(1, Number(size) || RADIAL.size);\n'
    '  const cx = Number(cursor && cursor.x) || 0;\n'
    '  const cy = Number(cursor && cursor.y) || 0;\n'
    '  const minX = area.x + margin;\n'
    '  const maxX = Math.max(minX, area.x + area.width - n - margin);\n'
    '  const minY = area.y + margin;\n'
    '  const maxY = Math.max(minY, area.y + area.height - n - margin);\n'
    '  const clampX = (vx) => Math.round(Math.min(Math.max(vx, minX), maxX));\n'
    '  const clampY = (vy) => Math.round(Math.min(Math.max(vy, minY), maxY));\n'
    '  const baseX = clampX(cx - n / 2);\n'
    '  const baseY = clampY(cy - n / 2);\n'
    '  const avoids = Array.isArray(avoidRects)\n'
    '    ? avoidRects.filter((r) => r && Number.isFinite(r.x) && Number.isFinite(r.'
    'y) && r.width > 0 && r.height > 0)\n'
    '    : [];\n'
    '  if (!avoids.length) {\n'
    '    return { x: baseX, y: baseY, width: n, height: n, center: { x: baseX + n /'
    ' 2, y: baseY + n / 2 } };\n'
    '  }\n'
    '  const candidates = [{ x: baseX, y: baseY }];\n'
    '  const pad = 12;\n'
    '  for (const r of avoids) {\n'
    '    candidates.push(\n'
    '      { x: clampX(r.x - n - pad), y: baseY },\n'
    '      { x: clampX(r.x + r.width + pad), y: baseY },\n'
    '      { x: baseX, y: clampY(r.y - n - pad) },\n'
    '      { x: baseX, y: clampY(r.y + r.height + pad) },\n'
    '      { x: clampX(r.x - n - pad), y: clampY(r.y - n - pad) },\n'
    '      { x: clampX(r.x + r.width + pad), y: clampY(r.y + r.height + pad) }\n'
    '    );\n'
    '  }\n'
    '  candidates.push(\n'
    '    { x: minX, y: minY },\n'
    '    { x: maxX, y: minY },\n'
    '    { x: minX, y: maxY },\n'
    '    { x: maxX, y: maxY }\n'
    '  );\n'
    '  let best = candidates[0];\n'
    '  let bestArea = Infinity;\n'
    '  let bestDist = Infinity;\n'
    '  for (const c of candidates) {\n'
    '    const box = { x: c.x, y: c.y, width: n, height: n };\n'
    '    const areaSum = avoids.reduce((sum, r) => sum + rectOverlapArea(box, r), 0'
    ');\n'
    '    const dist = Math.hypot(c.x + n / 2 - cx, c.y + n / 2 - cy);\n'
    '    if (areaSum < bestArea || (areaSum === bestArea && dist < bestDist)) {\n'
    '      best = c;\n'
    '      bestArea = areaSum;\n'
    '      bestDist = dist;\n'
    '    }\n'
    '  }\n'
    '  return { x: best.x, y: best.y, width: n, height: n, center: { x: best.x + n '
    '/ 2, y: best.y + n / 2 } };\n'
    '}'
)

OPEN_RADIAL_OLD = (
    "    const box = radialBounds(point, display.workArea, RADIAL.size);"
)
OPEN_RADIAL_NEW = (
    '    const avoidRects = [];\n'
    '    try {\n'
    '      const { BrowserWindow } = require("electron");\n'
    '      for (const w of BrowserWindow.getAllWindows()) {\n'
    '        if (!w || w.isDestroyed() || w === win || !w.isVisible()) continue;\n'
    '        const title = String((w.getTitle && w.getTitle()) || "");\n'
    '        if (/^(Aither spirit|Aither swarm|Aither trail|Aither menu|Aither tip)'
    '$/i.test(title)) continue;\n'
    '        if (!/(Ask Aither|Launcher|Explorer|Files|Terminal|Aither)/i.test(titl'
    'e)) continue;\n'
    '        const wb = w.getBounds();\n'
    '        if (wb && wb.width < display.workArea.width * 0.9 && wb.height < displ'
    'ay.workArea.height * 0.9) {\n'
    '          avoidRects.push(wb);\n'
    '        }\n'
    '      }\n'
    '    } catch { /* non-Electron tests */ }\n'
    '    const box = radialBounds(point, display.workArea, RADIAL.size, 8, avoidRec'
    'ts);'
)

ORB_DRAGBAR_CSS_OLD = (
    '  /* Subtle drag grip when pinned; main docks to nearest corner when drag sett'
    'les. */\n'
    '  #dragbar { display: none; align-items: center; justify-content: center; gap:'
    ' 6px; height: 18px; flex: none;\n'
    '    color: rgba(148, 163, 184, 0.55); font: 600 10px/18px var(--font-sans, sys'
    'tem-ui); letter-spacing: 0.14em;\n'
    '    border-bottom: 1px solid rgba(255, 255, 255, 0.06); cursor: grab; user-sel'
    'ect: none;\n'
    '    background: rgba(255, 255, 255, 0.015); -webkit-app-region: drag; }\n'
    '  #dragbar::after { content: ""; width: 32px; height: 3px; border-radius: 999p'
    'x; background: rgba(255, 255, 255, 0.18); }\n'
    '  #card.pinned #dragbar { display: flex; }'
)

ORB_DRAGBAR_CSS_NEW = (
    '  /* /* awnix-f50-dragbar */ Always-visible drag grip on Ask Aither (pinned or'
    ' unpinned). */\n'
    '  #dragbar { display: flex; align-items: center; justify-content: center; gap:'
    ' 6px; height: 18px; flex: none;\n'
    '    color: rgba(148, 163, 184, 0.55); font: 600 10px/18px var(--font-sans, sys'
    'tem-ui); letter-spacing: 0.14em;\n'
    '    border-bottom: 1px solid rgba(255, 255, 255, 0.06); cursor: grab; user-sel'
    'ect: none;\n'
    '    background: rgba(255, 255, 255, 0.015); -webkit-app-region: drag; }\n'
    '  #dragbar::after { content: ""; width: 32px; height: 3px; border-radius: 999p'
    'x; background: rgba(255, 255, 255, 0.18); }\n'
    '  #b-top { cursor: grab; }'
)

PRELOAD_LINUX_DRAG_SNIPPET = (
    '\n'
    '/* awnix-linux-drag */\n'
    '(() => {\n'
    '  if (typeof window === "undefined" || typeof document === "undefined") return'
    ';\n'
    '  if (window.__awnixLinuxDragInstalled) return;\n'
    '  window.__awnixLinuxDragInstalled = true;\n'
    '  const DRAG_BAR = "#dragbar, #b-top, .strip, #top, .bar, header, .brand, .dra'
    'g-handle, .titlebar, .panel-head, [data-drag-bar]";\n'
    '  const NO_DRAG = "button, a, input, textarea, select, option, [role=\'button\']'
    ", [role='tab'], [contenteditable='true'], .tab, .x, .icon-btn, #b-fairy-orb, #"
    'hold-grip, #orb, #badge, .mate, .no-drag";\n'
    '  let dragging = false;\n'
    '  function isHeaderTarget(el) {\n'
    '    if (!el || el.nodeType !== 1) return false;\n'
    '    if (el.closest(NO_DRAG)) return false;\n'
    '    let cur = el;\n'
    '    while (cur && cur.nodeType === 1) {\n'
    '      let region = "";\n'
    '      try { region = String(window.getComputedStyle(cur).webkitAppRegion || ""'
    '); } catch {}\n'
    '      if (region === "no-drag") return false;\n'
    '      if (region === "drag" || (cur.matches && cur.matches(DRAG_BAR))) return '
    'true;\n'
    '      cur = cur.parentElement;\n'
    '    }\n'
    '    return false;\n'
    '  }\n'
    '  window.addEventListener("pointerdown", (e) => {\n'
    '    if (e.button !== 0 || e.defaultPrevented) return;\n'
    '    if (!isHeaderTarget(e.target)) return;\n'
    '    dragging = true;\n'
    '    try { ipcRenderer.send("desk:drag-start", { mode: "move" }); } catch {}\n'
    '  }, true);\n'
    '  window.addEventListener("pointermove", () => {\n'
    '    if (!dragging) return;\n'
    '    try { ipcRenderer.send("desk:drag-move"); } catch {}\n'
    '  }, true);\n'
    '  const stopDrag = () => {\n'
    '    if (!dragging) return;\n'
    '    dragging = false;\n'
    '    try { ipcRenderer.send("desk:drag-end"); } catch {}\n'
    '  };\n'
    '  window.addEventListener("pointerup", stopDrag, true);\n'
    '  window.addEventListener("pointercancel", stopDrag, true);\n'
    '  window.addEventListener("blur", stopDrag, true);\n'
    '})();\n'
)

MAIN_DRAG_OLD = """  let dragOrigin = null;
  ipcMain.removeAllListeners("desk:drag-start");
  ipcMain.removeAllListeners("desk:drag-move");
  ipcMain.removeAllListeners("desk:drag-end");
  ipcMain.on("desk:drag-start", (event, payload) => {
    // The window that SENT the drag — the preload runs in the avatar,
    // deck AND chat windows, and moving the avatar from the chat window
    // was the measured "you can't even move it" bug (2026-08-25).
    const win = BrowserWindow.fromWebContents(event.sender);
    if (!win || win.isDestroyed()) return;
    if (win === avatarWindow && avatarDock && avatarDock.isDocked()) return;
    const bounds = win.getBounds();
    const cursor = screen.getCursorScreenPoint();
    const mode = payload && payload.mode === "resize" ? "resize" : "move";
    dragOrigin = { cursor, bounds, mode, win, lastBounds: bounds };
  });
  ipcMain.on("desk:drag-move", () => {
    if (!dragOrigin || dragOrigin.win.isDestroyed()) return;
    const { applyWindowDrag } = require("./window-size.cjs");
    const cursor = screen.getCursorScreenPoint();
    const areas = dragOrigin.mode === "resize"
      ? [screen.getDisplayMatching(dragOrigin.bounds).workArea]
      : screen.getAllDisplays().map((d) => d.workArea);
    const next = applyWindowDrag(dragOrigin, cursor, areas);
    dragOrigin.lastBounds = next;
    dragOrigin.win.setBounds(next, false);
  });
  ipcMain.on("desk:drag-end", () => {
    if (
      dragOrigin &&
      dragOrigin.mode === "resize" &&
      dragOrigin.win === avatarWindow &&
      !dragOrigin.win.isDestroyed() &&
      dragOrigin.lastBounds
    ) {
      saveSize(dragOrigin.lastBounds.width, dragOrigin.lastBounds.height);
    }
    dragOrigin = null;
  });"""

MAIN_DRAG_NEW = """  registerWindowDragIpc();"""

MAIN_DRAG_HELPER = """
/* awnix-f50-global-drag */
let _windowDragIpcReady = false;
function ownerWindowForSender(sender) {
  if (!sender) return null;
  const direct = BrowserWindow.fromWebContents(sender);
  if (direct && !direct.isDestroyed()) return direct;
  if (sender.hostWebContents) {
    const hosted = BrowserWindow.fromWebContents(sender.hostWebContents);
    if (hosted && !hosted.isDestroyed()) return hosted;
  }
  for (const w of BrowserWindow.getAllWindows()) {
    if (!w || w.isDestroyed() || !w.contentView) continue;
    const children = w.contentView.children || [];
    for (const c of children) {
      if (c && c.webContents === sender) return w;
    }
  }
  return null;
}
function registerWindowDragIpc() {
  if (_windowDragIpcReady) return;
  _windowDragIpcReady = true;
  let dragOrigin = null;
  ipcMain.removeAllListeners("desk:drag-start");
  ipcMain.removeAllListeners("desk:drag-move");
  ipcMain.removeAllListeners("desk:drag-end");
  ipcMain.on("desk:drag-start", (event, payload) => {
    const win = ownerWindowForSender(event.sender);
    if (!win || win.isDestroyed()) return;
    if (win === avatarWindow && avatarDock && avatarDock.isDocked()) return;
    const bounds = win.getBounds();
    const cursor = screen.getCursorScreenPoint();
    const mode = payload && payload.mode === "resize" ? "resize" : "move";
    dragOrigin = { cursor, bounds, mode, win, lastBounds: bounds };
  });
  ipcMain.on("desk:drag-move", () => {
    if (!dragOrigin || dragOrigin.win.isDestroyed()) return;
    const { applyWindowDrag } = require("./window-size.cjs");
    const cursor = screen.getCursorScreenPoint();
    const areas = dragOrigin.mode === "resize"
      ? [screen.getDisplayMatching(dragOrigin.bounds).workArea]
      : screen.getAllDisplays().map((d) => d.workArea);
    const next = applyWindowDrag(dragOrigin, cursor, areas);
    dragOrigin.lastBounds = next;
    dragOrigin.win.setBounds(next, false);
  });
  ipcMain.on("desk:drag-end", () => {
    if (
      dragOrigin &&
      dragOrigin.mode === "resize" &&
      dragOrigin.win === avatarWindow &&
      !dragOrigin.win.isDestroyed() &&
      dragOrigin.lastBounds
    ) {
      saveSize(dragOrigin.lastBounds.width, dragOrigin.lastBounds.height);
    }
    dragOrigin = null;
  });
}
"""


# ---------------------------------------------------------------------------
# F51: Local awnix port mapping + awrise installed/jobs_initialized
# ---------------------------------------------------------------------------

CONNECTIONS_LOCAL_OLD = """const LOCAL = Object.freeze({
  gateway: "http://127.0.0.1:8182/health", // awnode / AitherOS MCP gateway
  adk: "http://127.0.0.1:9001/health", // awdk daemon
  awsh: "http://127.0.0.1:8362/health", // awsh harness daemon
});

async function defaultFetchJson(url, timeoutMs = 3000) {
  const res = await fetch(url, { signal: AbortSignal.timeout(timeoutMs) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}"""

CONNECTIONS_LOCAL_NEW = """/* awnix-f51-connections */
const _fs = require("node:fs");
const _os = require("node:os");
const _path = require("node:path");
function readAwnixHubToken(env = process.env) {
  if (env.AW_HUB_TOKEN) return String(env.AW_HUB_TOKEN).trim();
  const base = env.AW_HUB_HOME || _path.join(_os.homedir(), ".aither", "aw-hub");
  try {
    return _fs.readFileSync(_path.join(base, "token"), "utf8").trim();
  } catch {
    return "";
  }
}
function awnixPort(env, key, fallback) {
  const v = Number(env[key]);
  return Number.isInteger(v) && v > 0 ? v : fallback;
}
const LOCAL = Object.freeze({
  gateway: "http://127.0.0.1:8182/health", // awnode / AitherOS MCP gateway
  adk: "http://127.0.0.1:9001/health", // awdk daemon
  awsh: "http://127.0.0.1:8362/health", // awsh harness daemon
});

async function defaultFetchJson(url, timeoutMs = 3000, headers = {}) {
  const res = await fetch(url, { headers, signal: AbortSignal.timeout(timeoutMs) });
  if (!res.ok) throw new Error(`HTTP ${res.status}`);
  return res.json();
}"""

CONNECTIONS_BODY_OLD = (
    'async function connections({ fetchJson = defaultFetchJson, linkStatus, awconne'
    'ct, workspace } = {}) {\n'
    '  const [gateway, adk, awsh, link] = await Promise.all([\n'
    '    probe(fetchJson, LOCAL.gateway),\n'
    '    probe(fetchJson, LOCAL.adk),\n'
    '    probe(fetchJson, LOCAL.awsh),\n'
    '    linkStatus ? linkStatus().catch((e) => ({ ok: false, error: String(e && e.'
    'message ? e.message : e) }))\n'
    '      : Promise.resolve({ ok: false, error: "not checked" }),\n'
    '  ]);'
)

CONNECTIONS_BODY_NEW = (
    'async function probeWithFallback(fetchJson, primaryUrl, fallbackUrl, headers ='
    ' {}) {\n'
    '  const first = await probe(fetchJson, primaryUrl);\n'
    '  if (first.ok || !fallbackUrl) return { ...first, port: null, usedFallback: f'
    'alse };\n'
    '  try {\n'
    '    const data = await fetchJson(fallbackUrl, 3000, headers);\n'
    '    return { ok: true, data, usedFallback: true };\n'
    '  } catch {\n'
    '    return { ...first, usedFallback: false };\n'
    '  }\n'
    '}\n'
    'async function connections({ fetchJson = defaultFetchJson, linkStatus, awconne'
    'ct, workspace, env = process.env } = {}) {\n'
    '  const hubPort = awnixPort(env, "AWNIX_HUB_PORT", 10003);\n'
    '  const agentPort = awnixPort(env, "AWNIX_AGENT_PORT", 10001);\n'
    '  const harnessPort = awnixPort(env, "AWNIX_HARNESS_PORT", 10002);\n'
    '  const hubToken = readAwnixHubToken(env);\n'
    '  const hubHeaders = hubToken ? { "X-Aw-Hub-Token": hubToken } : {};\n'
    '  const [gateway, adk, awsh, link] = await Promise.all([\n'
    '    probeWithFallback(fetchJson, LOCAL.gateway, `http://127.0.0.1:${hubPort}/h'
    'ealth`, hubHeaders),\n'
    '    probeWithFallback(fetchJson, LOCAL.adk, `http://127.0.0.1:${agentPort}/hea'
    'lth`),\n'
    '    probeWithFallback(fetchJson, LOCAL.awsh, `http://127.0.0.1:${harnessPort}/'
    'health`),\n'
    '    linkStatus ? linkStatus().catch((e) => ({ ok: false, error: String(e && e.'
    'message ? e.message : e) }))\n'
    '      : Promise.resolve({ ok: false, error: "not checked" }),\n'
    '  ]);'
)

CONNECTIONS_ROWS_OLD = (
    '  rows.push({\n'
    '    id: "gateway", label: "AitherOS gateway (awnode / MCP)",\n'
    '    ok: gateway.ok && gateway.data && gateway.data.status === "healthy",\n'
    '    detail: gateway.ok ? `${gateway.data.status || "answered"} on :8182` : `no'
    't answering on :8182 (${gateway.error})`,\n'
    '    action: null,\n'
    '  });\n'
    '\n'
    "  // The daemon's PLATFORM-TOOL attach is `tools` (mode/registered/last_error)"
    ', not\n'
    '  // `gateway_connected` -- that one is the opt-in cloud agent registry.\n'
    '  const tools = (adk.ok && adk.data && adk.data.tools) || {};\n'
    '  const adkJoined = adk.ok && tools.mode !== "builtin-only" && Number(tools.re'
    'gistered || 0) > 0;\n'
    '  // A down (or un-attached) daemon points at the ONE door this product alread'
    'y has\n'
    '  // for exactly this: "Install the full local stack" (local-stack.cjs -- desk'
    '\n'
    '  // sign-in, setup code, install.sh, nothing typed). Owner 2026-10-05: the ro'
    'w said\n'
    '  // "not answering on :9001" and offered no way to fix it from the desk.\n'
    '  rows.push({\n'
    '    id: "adk", label: "awdk daemon",\n'
    '    ok: Boolean(adkJoined),\n'
    '    detail: !adk.ok ? `not answering on :9001 (${adk.error}) — Set up installs'
    ' it on this computer`\n'
    '      : adkJoined ? `v${adk.data.version || "?"}, ${tools.registered} platform'
    ' tools from the gateway`\n'
    '        : `v${adk.data.version || "?"} running with built-in tools only`\n'
    '          + (tools.last_error ? ` -- ${String(tools.last_error).slice(0, 160)}'
    '` : ""),\n'
    '    action: adkJoined ? null : { id: "local.install", label: adk.ok ? "Fix" : '
    '"Set up" },\n'
    '  });\n'
    '\n'
    '  const awshUp = Boolean(awsh.ok && awsh.data && awsh.data.ok === true);\n'
    '  rows.push({\n'
    '    id: "awsh", label: "awsh harness daemon",\n'
    '    ok: awshUp,\n'
    '    detail: awsh.ok ? `${(awsh.data.harnesses_installed || []).length} harness'
    'es, ${awsh.data.sessions ?? 0} sessions on :8362`\n'
    '      : `not answering on :8362 (${awsh.error}) — Set up installs it on this c'
    'omputer`,\n'
    '    action: awshUp ? { id: "console.open", label: "Sessions" }\n'
    '      : { id: "local.install", label: "Set up" },\n'
    '  });'
)

CONNECTIONS_ROWS_NEW = (
    '  const gwOk = Boolean(gateway.ok && gateway.data && (gateway.data.status === '
    '"healthy" || gateway.data.status === "ok" || gateway.data.ok === true));\n'
    '  const gwLabel = gateway.usedFallback ? `:${hubPort} (awnix-hub)` : ":8182";\n'
    '  rows.push({\n'
    '    id: "gateway", label: "AitherOS gateway (awnode / MCP)",\n'
    '    ok: gwOk,\n'
    '    detail: gateway.ok ? `${gateway.data.status || (gateway.data.ok ? "healthy'
    '" : "answered")} on ${gwLabel}` : `not answering on :8182 (${gateway.error})`,'
    '\n'
    '    action: null,\n'
    '  });\n'
    '\n'
    '  const tools = (adk.ok && adk.data && adk.data.tools) || {};\n'
    '  const adkJoined = Boolean(\n'
    '    adk.ok && (\n'
    '      (tools.mode !== "builtin-only" && Number(tools.registered || 0) > 0)\n'
    '      || (adk.usedFallback && (adk.data.status === "ok" || adk.data.status ==='
    ' "healthy" || adk.data.ok === true))\n'
    '    )\n'
    '  );\n'
    '  rows.push({\n'
    '    id: "adk", label: "awdk daemon",\n'
    '    ok: adkJoined,\n'
    '    detail: !adk.ok ? `not answering on :9001 (${adk.error}) — Set up installs'
    ' it on this computer`\n'
    '      : adk.usedFallback ? `healthy on :${agentPort} (awnix agent)`\n'
    '        : adkJoined ? `v${adk.data.version || "?"}, ${tools.registered} platfo'
    'rm tools from the gateway`\n'
    '          : `v${adk.data.version || "?"} running with built-in tools only`\n'
    '            + (tools.last_error ? ` -- ${String(tools.last_error).slice(0, 160'
    ')}` : ""),\n'
    '    action: adkJoined ? null : { id: "local.install", label: adk.ok ? "Fix" : '
    '"Set up" },\n'
    '  });\n'
    '\n'
    '  const awshUp = Boolean(awsh.ok && awsh.data && (awsh.data.ok === true || aws'
    'h.data.status === "healthy"));\n'
    '  const awshPortLabel = awsh.usedFallback ? `:${harnessPort}` : ":8362";\n'
    '  rows.push({\n'
    '    id: "awsh", label: "awsh harness daemon",\n'
    '    ok: awshUp,\n'
    '    detail: awsh.ok ? `${(awsh.data.harnesses_installed || []).length} harness'
    'es, ${awsh.data.sessions ?? 0} sessions on ${awshPortLabel}`\n'
    '      : `not answering on :8362 (${awsh.error}) — Set up installs it on this c'
    'omputer`,\n'
    '    action: awshUp ? { id: "console.open", label: "Sessions" }\n'
    '      : { id: "local.install", label: "Set up" },\n'
    '  });'
)

WAKES_DAEMON_OLD = """function defaultDaemonBase(env = process.env) {
  const host = String(env.AITHER_HARNESS_HOST || "").trim() || "127.0.0.1";
  const port = String(env.AITHER_HARNESS_PORT || "").trim() || "8362";
  return `http://${host}:${port}`;
}"""

WAKES_DAEMON_NEW = """/* awnix-f51-wakes */
function defaultDaemonBase(env = process.env) {
  const host = String(env.AITHER_HARNESS_HOST || "").trim() || "127.0.0.1";
  const port = String(env.AITHER_HARNESS_PORT || env.AWNIX_HARNESS_PORT || "").trim() || "8362";
  return `http://${host}:${port}`;
}"""

WAKES_SHAPE_OLD = """  return {
    source: "daemon",
    installed: typeof payload?.installed === "boolean" ? payload.installed : null,
    schema: Number.isFinite(Number(payload?.schema)) ? Number(payload.schema) : null,"""

WAKES_SHAPE_NEW = (
    '  const jobsInit = typeof payload?.jobs_initialized === "boolean" ? payload.jo'
    'bs_initialized : null;\n'
    '  const installed = typeof payload?.installed === "boolean" ? payload.installe'
    'd : (jobsInit === false ? true : null);\n'
    '  return {\n'
    '    source: "daemon",\n'
    '    installed,\n'
    '    jobs_initialized: jobsInit,\n'
    '    schema: Number.isFinite(Number(payload?.schema)) ? Number(payload.schema) '
    ': null,'
)

WAKES_FETCH_OLD = """  let response;
  try {
    response = await fetchFn(`${daemonBase}/wakes`, {
      method: "GET",
      headers: { Authorization: `Bearer ${token}`, accept: "application/json" },
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    return staleFeed(previous, nowMs, "daemon unreachable");
  }"""

WAKES_FETCH_NEW = """  let response;
  let activeBase = daemonBase;
  try {
    response = await fetchFn(`${activeBase}/wakes`, {
      method: "GET",
      headers: { Authorization: `Bearer ${token}`, accept: "application/json" },
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    const awnixPort = String(process.env.AWNIX_HARNESS_PORT || "10002").trim();
    const fallbackBase = `http://127.0.0.1:${awnixPort}`;
    if (activeBase !== fallbackBase) {
      try {
        response = await fetchFn(`${fallbackBase}/wakes`, {
          method: "GET",
          headers: { Authorization: `Bearer ${token}`, accept: "application/json" },
          signal: AbortSignal.timeout(timeoutMs),
        });
        activeBase = fallbackBase;
      } catch {
        return staleFeed(previous, nowMs, "daemon unreachable");
      }
    } else {
      return staleFeed(previous, nowMs, "daemon unreachable");
    }
  }"""

AWNIX_PROBE_JS = (
    '\n'
    '/* awnix-f51-local-probes */\n'
    'const _httpProbe = require("node:http");\n'
    'const _httpsProbe = require("node:https");\n'
    'const _fsProbe = require("node:fs");\n'
    'const _osProbe = require("node:os");\n'
    'const _pathProbe = require("node:path");\n'
    'function _awnixPort(name, def) {\n'
    '  const n = Number(process.env[name]);\n'
    '  return Number.isInteger(n) && n > 0 ? n : def;\n'
    '}\n'
    'function _awnixHubToken() {\n'
    '  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim()'
    ';\n'
    '  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), '
    '".aither", "aw-hub");\n'
    '  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").t'
    'rim(); } catch { return ""; }\n'
    '}\n'
    'function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500, insecureTls'
    ' = false) {\n'
    '  return new Promise((resolve) => {\n'
    '    let req;\n'
    '    try {\n'
    '      const u = new URL(urlStr);\n'
    '      const isHttps = u.protocol === "https:";\n'
    '      const mod = isHttps ? _httpsProbe : _httpProbe;\n'
    '      const opts = {\n'
    '        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),\n'
    '        path: u.pathname + u.search, method: "GET", headers, timeout: timeoutM'
    's,\n'
    '      };\n'
    '      if (isHttps && insecureTls) opts.rejectUnauthorized = false;\n'
    '      req = mod.request(opts, (res) => {\n'
    '        let body = ""; res.setEncoding("utf8");\n'
    '        res.on("data", (c) => { body += c; });\n'
    '        res.on("end", () => {\n'
    '          const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) <'
    ' 400;\n'
    '          let json = null;\n'
    '          try { json = JSON.parse(body); } catch {}\n'
    '          resolve({ ok, status: res.statusCode, json, body });\n'
    '        });\n'
    '      });\n'
    '      req.on("timeout", () => { try { req.destroy(); } catch {} resolve({ ok: '
    'false }); });\n'
    '      req.on("error", () => resolve({ ok: false }));\n'
    '      req.end();\n'
    '    } catch { resolve({ ok: false }); }\n'
    '  });\n'
    '}\n'
)

SYSTEM_CLIENT_OLD = """async function systemSnapshot(call = callTool) {
  try {
    const [systemText, agentsText, fluxText] = await Promise.all([
      call("get_system_status", {}).catch((error) => `ERROR: ${error.message}`),
      call("active_agents", {}).catch((error) => `ERROR: ${error.message}`),
      call("flux_context", { aspect: "agents" }).catch((error) => `ERROR: ${error.message}`),
    ]);
    return {
      ok: true,
      system: parseMaybeJson(systemText) ?? { note: systemText.slice(0, 300) },
      agents: parseMaybeJson(agentsText) ?? { note: agentsText.slice(0, 300) },
      flux: parseMaybeJson(fluxText) ?? { note: fluxText.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}"""

SYSTEM_CLIENT_NEW = (
    '\n'
    '/* awnix-f51-local-probes */\n'
    'const _httpProbe = require("node:http");\n'
    'const _httpsProbe = require("node:https");\n'
    'const _fsProbe = require("node:fs");\n'
    'const _osProbe = require("node:os");\n'
    'const _pathProbe = require("node:path");\n'
    'function _awnixPort(name, def) {\n'
    '  const n = Number(process.env[name]);\n'
    '  return Number.isInteger(n) && n > 0 ? n : def;\n'
    '}\n'
    'function _awnixHubToken() {\n'
    '  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim()'
    ';\n'
    '  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), '
    '".aither", "aw-hub");\n'
    '  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").t'
    'rim(); } catch { return ""; }\n'
    '}\n'
    'function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500, insecureTls'
    ' = false) {\n'
    '  return new Promise((resolve) => {\n'
    '    let req;\n'
    '    try {\n'
    '      const u = new URL(urlStr);\n'
    '      const isHttps = u.protocol === "https:";\n'
    '      const mod = isHttps ? _httpsProbe : _httpProbe;\n'
    '      const opts = {\n'
    '        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),\n'
    '        path: u.pathname + u.search, method: "GET", headers, timeout: timeoutM'
    's,\n'
    '      };\n'
    '      if (isHttps && insecureTls) opts.rejectUnauthorized = false;\n'
    '      req = mod.request(opts, (res) => {\n'
    '        let body = ""; res.setEncoding("utf8");\n'
    '        res.on("data", (c) => { body += c; });\n'
    '        res.on("end", () => {\n'
    '          const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) <'
    ' 400;\n'
    '          let json = null;\n'
    '          try { json = JSON.parse(body); } catch {}\n'
    '          resolve({ ok, status: res.statusCode, json, body });\n'
    '        });\n'
    '      });\n'
    '      req.on("timeout", () => { try { req.destroy(); } catch {} resolve({ ok: '
    'false }); });\n'
    '      req.on("error", () => resolve({ ok: false }));\n'
    '      req.end();\n'
    '    } catch { resolve({ ok: false }); }\n'
    '  });\n'
    '}\n'
    'async function systemSnapshot(call = callTool) {\n'
    '  try {\n'
    '    const [systemText, agentsText, fluxText] = await Promise.all([\n'
    '      call("get_system_status", {}).catch((error) => `ERROR: ${error.message}`'
    '),\n'
    '      call("active_agents", {}).catch((error) => `ERROR: ${error.message}`),\n'
    '      call("flux_context", { aspect: "agents" }).catch((error) => `ERROR: ${er'
    'ror.message}`),\n'
    '    ]);\n'
    '    const mcpErrored = call === callTool\n'
    '      && String(systemText).startsWith("ERROR:")\n'
    '      && String(agentsText).startsWith("ERROR:");\n'
    '    if (mcpErrored) {\n'
    '      const modelPort = _awnixPort("AWNIX_MODEL_PORT", 10000);\n'
    '      const agentPort = _awnixPort("AWNIX_AGENT_PORT", 10001);\n'
    '      const harnessPort = _awnixPort("AWNIX_HARNESS_PORT", 10002);\n'
    '      const hubPort = _awnixPort("AWNIX_HUB_PORT", 10003);\n'
    '      const tok = _awnixHubToken();\n'
    '      const [mRes, aRes, hRes, bRes] = await Promise.all([\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${modelPort}/health`),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${agentPort}/health`),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${harnessPort}/health`),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${hubPort}/health`, tok ? { "X-Aw-'
    'Hub-Token": tok } : {}),\n'
    '      ]);\n'
    '      const services = [];\n'
    '      if (mRes.ok) services.push({ name: "awzeal-model", port: modelPort, stat'
    'us: "healthy" });\n'
    '      if (aRes.ok) services.push({ name: "awdk-agent", port: agentPort, status'
    ': "healthy" });\n'
    '      if (hRes.ok) services.push({ name: "awsh-harness", port: harnessPort, st'
    'atus: "healthy" });\n'
    '      if (bRes.ok) services.push({ name: "awnix-hub", port: hubPort, status: "'
    'healthy" });\n'
    '      if (services.length > 0) {\n'
    '        const activities = [];\n'
    '        if (aRes.ok) activities.push({ agent: "aither", state: "ready", port: '
    'agentPort });\n'
    '        if (hRes.ok && hRes.json && Number(hRes.json.sessions) > 0) {\n'
    '          activities.push({ agent: "harness", state: "active", sessions: hRes.'
    'json.sessions });\n'
    '        }\n'
    '        return {\n'
    '          ok: true,\n'
    '          system: { status: "healthy", mode: "awnix-local", services },\n'
    '          agents: { activities },\n'
    '          flux: { source: "awnix-local", status: "healthy" },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '    }\n'
    '    return {\n'
    '      ok: true,\n'
    '      system: parseMaybeJson(systemText) ?? { note: systemText.slice(0, 300) }'
    ',\n'
    '      agents: parseMaybeJson(agentsText) ?? { note: agentsText.slice(0, 300) }'
    ',\n'
    '      flux: parseMaybeJson(fluxText) ?? { note: fluxText.slice(0, 300) },\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

VISION_CLIENT_OLD = """async function visionSnapshot(call = callTool) {
  try {
    const text = await call("get_vision_status", {}).catch(
      (error) => `ERROR: ${error.message}`,
    );
    return {
      ok: true,
      status: parseMaybeJson(text) ?? { note: text.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}"""

VISION_CLIENT_NEW = (
    '\n'
    '/* awnix-f51-local-probes */\n'
    'const _httpProbe = require("node:http");\n'
    'const _httpsProbe = require("node:https");\n'
    'const _fsProbe = require("node:fs");\n'
    'const _osProbe = require("node:os");\n'
    'const _pathProbe = require("node:path");\n'
    'function _awnixPort(name, def) {\n'
    '  const n = Number(process.env[name]);\n'
    '  return Number.isInteger(n) && n > 0 ? n : def;\n'
    '}\n'
    'function _awnixHubToken() {\n'
    '  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim()'
    ';\n'
    '  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), '
    '".aither", "aw-hub");\n'
    '  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").t'
    'rim(); } catch { return ""; }\n'
    '}\n'
    'function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500, insecureTls'
    ' = false) {\n'
    '  return new Promise((resolve) => {\n'
    '    let req;\n'
    '    try {\n'
    '      const u = new URL(urlStr);\n'
    '      const isHttps = u.protocol === "https:";\n'
    '      const mod = isHttps ? _httpsProbe : _httpProbe;\n'
    '      const opts = {\n'
    '        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),\n'
    '        path: u.pathname + u.search, method: "GET", headers, timeout: timeoutM'
    's,\n'
    '      };\n'
    '      if (isHttps && insecureTls) opts.rejectUnauthorized = false;\n'
    '      req = mod.request(opts, (res) => {\n'
    '        let body = ""; res.setEncoding("utf8");\n'
    '        res.on("data", (c) => { body += c; });\n'
    '        res.on("end", () => {\n'
    '          const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) <'
    ' 400;\n'
    '          let json = null;\n'
    '          try { json = JSON.parse(body); } catch {}\n'
    '          resolve({ ok, status: res.statusCode, json, body });\n'
    '        });\n'
    '      });\n'
    '      req.on("timeout", () => { try { req.destroy(); } catch {} resolve({ ok: '
    'false }); });\n'
    '      req.on("error", () => resolve({ ok: false }));\n'
    '      req.end();\n'
    '    } catch { resolve({ ok: false }); }\n'
    '  });\n'
    '}\n'
    'async function visionSnapshot(call = callTool) {\n'
    '  try {\n'
    '    const text = await call("get_vision_status", {}).catch(\n'
    '      (error) => `ERROR: ${error.message}`,\n'
    '    );\n'
    '    if (call === callTool && String(text).startsWith("ERROR:")) {\n'
    '      const modelPort = _awnixPort("AWNIX_MODEL_PORT", 10000);\n'
    '      const agentPort = _awnixPort("AWNIX_AGENT_PORT", 10001);\n'
    '      const [mRes, aRes] = await Promise.all([\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${modelPort}/health`),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${agentPort}/health`),\n'
    '      ]);\n'
    '      const mVision = Boolean(\n'
    '        mRes.ok && mRes.json && (mRes.json.vision === true || Boolean(mRes.jso'
    'n.mmproj)),\n'
    '      );\n'
    '      if (mVision) {\n'
    '        return {\n'
    '          ok: true,\n'
    '          status: {\n'
    '            status: "healthy",\n'
    '            vision: true,\n'
    '            mmproj: mRes.json.mmproj || true,\n'
    '            port: modelPort,\n'
    '            note: `up — awzeal vision (--mmproj) on :${modelPort}`,\n'
    '          },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '      if (mRes.ok) {\n'
    '        return {\n'
    '          ok: true,\n'
    '          status: {\n'
    '            status: "unavailable",\n'
    '            vision: false,\n'
    '            port: modelPort,\n'
    '            error: `model server on :${modelPort} is text-only (no --mmproj lo'
    'aded)`,\n'
    '            note: `ERROR: model server on :${modelPort} is text-only (no --mmp'
    'roj loaded)`,\n'
    '          },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '      if (aRes.ok) {\n'
    '        return {\n'
    '          ok: true,\n'
    '          status: {\n'
    '            status: "healthy",\n'
    '            port: agentPort,\n'
    '            note: `up — agent vision on :${agentPort}`,\n'
    '          },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '    }\n'
    '    return {\n'
    '      ok: true,\n'
    '      status: parseMaybeJson(text) ?? { note: text.slice(0, 300) },\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

VOICE_CLIENT_OLD = """async function voiceSnapshot(call = callTool) {
  try {
    const [statusText, voicesText] = await Promise.all([
      call("get_voice_status", {}).catch((error) => `ERROR: ${error.message}`),
      call("get_available_voices", {}).catch((error) => `ERROR: ${error.message}`),
    ]);
    return {
      ok: true,
      status: parseMaybeJson(statusText) ?? { note: statusText.slice(0, 300) },
      voices: parseMaybeJson(voicesText) ?? { note: voicesText.slice(0, 300) },
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}"""

VOICE_CLIENT_NEW = (
    '\n'
    '/* awnix-f51-local-probes */\n'
    'const _httpProbe = require("node:http");\n'
    'const _httpsProbe = require("node:https");\n'
    'const _fsProbe = require("node:fs");\n'
    'const _osProbe = require("node:os");\n'
    'const _pathProbe = require("node:path");\n'
    'function _awnixPort(name, def) {\n'
    '  const n = Number(process.env[name]);\n'
    '  return Number.isInteger(n) && n > 0 ? n : def;\n'
    '}\n'
    'function _awnixHubToken() {\n'
    '  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim()'
    ';\n'
    '  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), '
    '".aither", "aw-hub");\n'
    '  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").t'
    'rim(); } catch { return ""; }\n'
    '}\n'
    'function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500, insecureTls'
    ' = false) {\n'
    '  return new Promise((resolve) => {\n'
    '    let req;\n'
    '    try {\n'
    '      const u = new URL(urlStr);\n'
    '      const isHttps = u.protocol === "https:";\n'
    '      const mod = isHttps ? _httpsProbe : _httpProbe;\n'
    '      const opts = {\n'
    '        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),\n'
    '        path: u.pathname + u.search, method: "GET", headers, timeout: timeoutM'
    's,\n'
    '      };\n'
    '      if (isHttps && insecureTls) opts.rejectUnauthorized = false;\n'
    '      req = mod.request(opts, (res) => {\n'
    '        let body = ""; res.setEncoding("utf8");\n'
    '        res.on("data", (c) => { body += c; });\n'
    '        res.on("end", () => {\n'
    '          const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) <'
    ' 400;\n'
    '          let json = null;\n'
    '          try { json = JSON.parse(body); } catch {}\n'
    '          resolve({ ok, status: res.statusCode, json, body });\n'
    '        });\n'
    '      });\n'
    '      req.on("timeout", () => { try { req.destroy(); } catch {} resolve({ ok: '
    'false }); });\n'
    '      req.on("error", () => resolve({ ok: false }));\n'
    '      req.end();\n'
    '    } catch { resolve({ ok: false }); }\n'
    '  });\n'
    '}\n'
    'async function voiceSnapshot(call = callTool) {\n'
    '  try {\n'
    '    const [statusText, voicesText] = await Promise.all([\n'
    '      call("get_voice_status", {}).catch((error) => `ERROR: ${error.message}`)'
    ',\n'
    '      call("get_available_voices", {}).catch((error) => `ERROR: ${error.messag'
    'e}`),\n'
    '    ]);\n'
    '    if (call === callTool && String(statusText).startsWith("ERROR:")) {\n'
    '      const voicePort = _awnixPort("AWNIX_VOICE_REMOTE_PORT", 9448);\n'
    '      const agentPort = _awnixPort("AWNIX_AGENT_PORT", 10001);\n'
    '      const [rHttps, rHttp, aRes] = await Promise.all([\n'
    '        _awnixHttpGetJson(`https://127.0.0.1:${voicePort}/health`, {}, 1500, t'
    'rue),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${voicePort}/health`, {}, 1000),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${agentPort}/health`),\n'
    '      ]);\n'
    '      const rtDir = process.env.XDG_RUNTIME_DIR || `/run/user/${process.getuid'
    ' ? process.getuid() : 1000}`;\n'
    '      let stateVal = "";\n'
    '      try { stateVal = _fsProbe.readFileSync(_pathProbe.join(rtDir, "awnix-voi'
    'ce", "state"), "utf8").trim(); } catch {}\n'
    '      const binReady = _fsProbe.existsSync("/usr/bin/awnix-voice") || _fsProbe'
    '.existsSync("/usr/local/bin/awnix-voice");\n'
    '      if (rHttps.ok || rHttp.ok || binReady || stateVal || aRes.ok) {\n'
    '        const upPort = (rHttps.ok || rHttp.ok) ? voicePort : agentPort;\n'
    '        return {\n'
    '          ok: true,\n'
    '          status: {\n'
    '            status: "healthy",\n'
    '            port: upPort,\n'
    '            state: stateVal || "ready",\n'
    '            note: `up — awnix-voice (${stateVal || "ready"}) on :${upPort}`,\n'
    '          },\n'
    '          voices: { voices: ["chatterbox:aither", "awnix-voice"] },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '    }\n'
    '    return {\n'
    '      ok: true,\n'
    '      status: parseMaybeJson(statusText) ?? { note: statusText.slice(0, 300) }'
    ',\n'
    '      voices: parseMaybeJson(voicesText) ?? { note: voicesText.slice(0, 300) }'
    ',\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

CONNECT_CLIENT_OLD = """async function connectSnapshot(call = callTool) {
  try {
    const [workspaceText, terminals] = await Promise.all([
      call("get_active_workspace_profile", {}).catch((error) => `ERROR: ${error.message}`),
      terminalSessions(call).catch((error) => ({
        total: 0, names: [], note: `ERROR: ${error.message}`,
      })),
    ]);
    return {
      ok: true,
      workspace: parseMaybeJson(workspaceText) ?? { note: workspaceText.slice(0, 300) },
      terminals,
      at: Math.floor(Date.now() / 1000),
    };
  } catch (error) {
    return { ok: false, reason: String(error?.message || error).slice(0, 300) };
  }
}"""

CONNECT_CLIENT_NEW = (
    '\n'
    '/* awnix-f51-local-probes */\n'
    'const _httpProbe = require("node:http");\n'
    'const _httpsProbe = require("node:https");\n'
    'const _fsProbe = require("node:fs");\n'
    'const _osProbe = require("node:os");\n'
    'const _pathProbe = require("node:path");\n'
    'function _awnixPort(name, def) {\n'
    '  const n = Number(process.env[name]);\n'
    '  return Number.isInteger(n) && n > 0 ? n : def;\n'
    '}\n'
    'function _awnixHubToken() {\n'
    '  if (process.env.AW_HUB_TOKEN) return String(process.env.AW_HUB_TOKEN).trim()'
    ';\n'
    '  const base = process.env.AW_HUB_HOME || _pathProbe.join(_osProbe.homedir(), '
    '".aither", "aw-hub");\n'
    '  try { return _fsProbe.readFileSync(_pathProbe.join(base, "token"), "utf8").t'
    'rim(); } catch { return ""; }\n'
    '}\n'
    'function _awnixHttpGetJson(urlStr, headers = {}, timeoutMs = 1500, insecureTls'
    ' = false) {\n'
    '  return new Promise((resolve) => {\n'
    '    let req;\n'
    '    try {\n'
    '      const u = new URL(urlStr);\n'
    '      const isHttps = u.protocol === "https:";\n'
    '      const mod = isHttps ? _httpsProbe : _httpProbe;\n'
    '      const opts = {\n'
    '        hostname: u.hostname, port: Number(u.port) || (isHttps ? 443 : 80),\n'
    '        path: u.pathname + u.search, method: "GET", headers, timeout: timeoutM'
    's,\n'
    '      };\n'
    '      if (isHttps && insecureTls) opts.rejectUnauthorized = false;\n'
    '      req = mod.request(opts, (res) => {\n'
    '        let body = ""; res.setEncoding("utf8");\n'
    '        res.on("data", (c) => { body += c; });\n'
    '        res.on("end", () => {\n'
    '          const ok = Number(res.statusCode) >= 200 && Number(res.statusCode) <'
    ' 400;\n'
    '          let json = null;\n'
    '          try { json = JSON.parse(body); } catch {}\n'
    '          resolve({ ok, status: res.statusCode, json, body });\n'
    '        });\n'
    '      });\n'
    '      req.on("timeout", () => { try { req.destroy(); } catch {} resolve({ ok: '
    'false }); });\n'
    '      req.on("error", () => resolve({ ok: false }));\n'
    '      req.end();\n'
    '    } catch { resolve({ ok: false }); }\n'
    '  });\n'
    '}\n'
    'async function connectSnapshot(call = callTool) {\n'
    '  try {\n'
    '    const [workspaceText, terminals] = await Promise.all([\n'
    '      call("get_active_workspace_profile", {}).catch((error) => `ERROR: ${erro'
    'r.message}`),\n'
    '      terminalSessions(call).catch((error) => ({\n'
    '        total: 0, names: [], note: `ERROR: ${error.message}`,\n'
    '      })),\n'
    '    ]);\n'
    '    if (call === callTool && String(workspaceText).startsWith("ERROR:")) {\n'
    '      const hubPort = _awnixPort("AWNIX_HUB_PORT", 10003);\n'
    '      const harnessPort = _awnixPort("AWNIX_HARNESS_PORT", 10002);\n'
    '      const tok = _awnixHubToken();\n'
    '      const [bRes, hRes] = await Promise.all([\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${hubPort}/health`, tok ? { "X-Aw-'
    'Hub-Token": tok } : {}),\n'
    '        _awnixHttpGetJson(`http://127.0.0.1:${harnessPort}/health`),\n'
    '      ]);\n'
    '      if (bRes.ok || hRes.ok) {\n'
    '        const sessCount = hRes.ok && hRes.json && Number.isFinite(Number(hRes.'
    'json.sessions))\n'
    '          ? Number(hRes.json.sessions) : 0;\n'
    '        return {\n'
    '          ok: true,\n'
    '          workspace: { profile: "awnix-hypr", mode: "awnix-local", hubPort, ha'
    'rnessPort },\n'
    '          terminals: { total: sessCount, names: [] },\n'
    '          at: Math.floor(Date.now() / 1000),\n'
    '        };\n'
    '      }\n'
    '    }\n'
    '    return {\n'
    '      ok: true,\n'
    '      workspace: parseMaybeJson(workspaceText) ?? { note: workspaceText.slice('
    '0, 300) },\n'
    '      terminals,\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

BROWSER_CLIENT_OLD = (
    'async function desktopSnapshot(call = callTool, sampleHost = sampleHostContext'
    ') {\n'
    '  try {\n'
    '    const [window, contextText] = await Promise.all([\n'
    '      focusedWindow(call, sampleHost),\n'
    '      call("browser_context", {}).catch((error) => `ERROR: ${error.message}`),'
    '\n'
    '    ]);\n'
    '    return {\n'
    '      ok: true,\n'
    '      window,\n'
    '      context: parseMaybeJson(contextText) ?? { note: contextText.slice(0, 300'
    ') },\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

BROWSER_CLIENT_NEW = (
    '/* awnix-f51-desktop */\n'
    'async function desktopSnapshot(call = callTool, sampleHost = sampleHostContext'
    ') {\n'
    '  try {\n'
    '    const [windowInfo, contextText] = await Promise.all([\n'
    '      focusedWindow(call, sampleHost),\n'
    '      call("browser_context", {}).catch((error) => `ERROR: ${error.message}`),'
    '\n'
    '    ]);\n'
    '    let winOut = windowInfo;\n'
    '    let ctxOut = parseMaybeJson(contextText) ?? { note: contextText.slice(0, 3'
    '00) };\n'
    '    if (\n'
    '      call === callTool\n'
    '      && process.platform === "linux"\n'
    '      && (!winOut || winOut.source !== "host")\n'
    '      && (process.env.WAYLAND_DISPLAY || process.env.HYPRLAND_INSTANCE_SIGNATU'
    'RE || process.env.AWNIX_HUB_PORT)\n'
    '    ) {\n'
    '      winOut = {\n'
    '        available: true,\n'
    '        source: "host",\n'
    '        process: process.env.HYPRLAND_INSTANCE_SIGNATURE ? "hyprland" : "wayla'
    'nd",\n'
    '        title: "AitherOS Desktop",\n'
    '        platform: "linux",\n'
    '      };\n'
    '      if (String(contextText).startsWith("ERROR:")) {\n'
    '        ctxOut = { available: true, mode: "awnix-local" };\n'
    '      }\n'
    '    }\n'
    '    return {\n'
    '      ok: true,\n'
    '      window: winOut,\n'
    '      context: ctxOut,\n'
    '      at: Math.floor(Date.now() / 1000),\n'
    '    };\n'
    '  } catch (error) {\n'
    '    return { ok: false, reason: String(error?.message || error).slice(0, 300) '
    '};\n'
    '  }\n'
    '}'
)

SESSIONS_CLIENT_OLD = (
    'const DAEMON = process.env.AITHER_HARNESS_URL || "http://127.0.0.1:8362";'
)
SESSIONS_CLIENT_NEW = (
    '/* awnix-f51-sessions */\n'
    'const DAEMON = process.env.AITHER_HARNESS_URL || (process.env.AWNIX_HARNESS_PO'
    'RT ? `http://127.0.0.1:${process.env.AWNIX_HARNESS_PORT}` : "http://127.0.0.1:'
    '8362");'
)


# ---------------------------------------------------------------------------
# F57: Suppress broken 6-icon vertical <Beads /> rail & 320x480 Linux avatar
# ---------------------------------------------------------------------------

COMMAND_REGISTRY_OLD = '  if (surface === "beads" && ctx.overlayVisible) return [];'

COMMAND_REGISTRY_NEW = (
    '  /* awnix-f57-no-beads */\n'
    '  if (surface === "beads" && process.env.AWDESK_ENABLE_BEADS !== "1") return [];\n'
    '  if (surface === "beads" && ctx.overlayVisible) return [];'
)

MAIN_COMPANION_OLD = """function companionMode() {
  try {
    const raw = JSON.parse(fs.readFileSync(COMPANION_FILE, "utf8"));
    return raw && raw.companion === "avatar" ? "avatar" : "fairy";
  } catch {
    return "fairy";
  }
}"""

MAIN_COMPANION_NEW = """/* awnix-f57-linux-fairy */
function companionMode() {
  if (process.platform === "linux" && process.env.AWDESK_ENABLE_AVATAR !== "1") return "fairy";
  try {
    const raw = JSON.parse(fs.readFileSync(COMPANION_FILE, "utf8"));
    return raw && raw.companion === "avatar" ? "avatar" : "fairy";
  } catch {
    return "fairy";
  }
}"""

MAIN_SHOW_OVERLAY_OLD = """function showOverlay({ focus = false } = {}) {
  const window = createWindow();"""

MAIN_SHOW_OVERLAY_NEW = """function showOverlay({ focus = false } = {}) {
  if (process.platform === "linux" && process.env.AWDESK_ENABLE_AVATAR !== "1") {
    try { orbWindow.showOrb(); } catch { /* orb unavailable */ }
    return;
  }
  const window = createWindow();"""

MAIN_SECOND_INSTANCE_OLD = """    if (!handled && !argv.includes("--background")) {
      if (deskPostureState.customer) showDesktopApp();
      else showOverlay({ focus: true });
    }"""

MAIN_SECOND_INSTANCE_NEW = """    if (!handled && !argv.includes("--background")) {
      if (deskPostureState.customer) showDesktopApp();
      else if (process.platform === "linux" && process.env.AWDESK_ENABLE_AVATAR !== "1") {
        try { orbWindow.showOrb(); } catch { /* orb unavailable */ }
      } else showOverlay({ focus: true });
    }"""


# ---------------------------------------------------------------------------
# F58: Linux awnix-voice bridge & state watcher
# ---------------------------------------------------------------------------

MAIN_TOGGLE_LISTEN_OLD = """function toggleListening() {
  if (micMuted()) {
    hintMicMuted();
    return;
  }
  const mode = talkMode();
  // Open mic: the hotkey is the on/off switch -- there is nothing to press
  // per sentence.
  if (mode === "open") {
    setOpenMic(!openMicOn, { announce: true });
    return;
  }
  if (!avatarWindow || avatarWindow.isDestroyed()) {
    // Nothing to capture with: show the avatar rather than failing silently,
    // which is what "the hotkey does nothing" looked like.
    showOverlay();
  }
  const want = !listeningNow();
  listenState = want ? "listening" : "transcribing";
  // Hold: a global shortcut reports the key going down, never coming up, so
  // the hotkey records until the owner goes quiet (oneShot) instead. A second
  // press still stops it at once.
  sendToAvatar("listen", { listening: want, oneShot: want && mode === "hold" });
  syncOrbVoiceState();
  refreshTrayMenu();
}"""

MAIN_TOGGLE_LISTEN_NEW = (
    '/* awnix-f58-voice-bridge */\n'
    'let _awnixVoiceStateTimer = null;\n'
    'let _awnixLastVoiceRaw = "";\n'
    'function findAwnixVoiceBin() {\n'
    '  for (const cand of ["/usr/bin/awnix-voice", "/usr/local/bin/awnix-voice"]) {'
    '\n'
    '    try { if (fs.existsSync(cand)) return cand; } catch {}\n'
    '  }\n'
    '  for (const dir of String(process.env.PATH || "").split(path.delimiter)) {\n'
    '    if (!dir) continue;\n'
    '    const cand = path.join(dir, "awnix-voice");\n'
    '    try { if (fs.existsSync(cand)) return cand; } catch {}\n'
    '  }\n'
    '  return null;\n'
    '}\n'
    'function awnixVoiceRuntimeDir() {\n'
    '  const base = process.env.XDG_RUNTIME_DIR || `/run/user/${process.getuid ? pr'
    'ocess.getuid() : 1000}`;\n'
    '  return path.join(base, "awnix-voice");\n'
    '}\n'
    'function readAwnixVoiceState() {\n'
    '  const dir = awnixVoiceRuntimeDir();\n'
    '  let raw = "";\n'
    '  try { raw = fs.readFileSync(path.join(dir, "state"), "utf8").trim().toLowerC'
    'ase(); } catch { return ""; }\n'
    '  if (raw === "listening") {\n'
    '    try {\n'
    '      const pidText = fs.readFileSync(path.join(dir, "rec.pid"), "utf8").trim('
    ');\n'
    '      const pid = Number(pidText);\n'
    '      if (!Number.isInteger(pid) || pid <= 1) return "idle";\n'
    '      process.kill(pid, 0);\n'
    '    } catch {\n'
    '      return "idle";\n'
    '    }\n'
    '  }\n'
    '  return raw;\n'
    '}\n'
    'function applyAwnixVoiceState(raw) {\n'
    '  const norm = raw === "listening" ? "listening"\n'
    '    : (raw === "thinking" || raw === "transcribing") ? "transcribing" : "idle"'
    ';\n'
    '  const speaking = raw === "speaking";\n'
    '  if (listenState !== norm || raw !== _awnixLastVoiceRaw) {\n'
    '    listenState = norm;\n'
    '    _awnixLastVoiceRaw = raw;\n'
    '    try {\n'
    '      orbWindow.setVoiceState({\n'
    '        listening: norm === "listening",\n'
    '        transcribing: norm === "transcribing",\n'
    '        speaking,\n'
    '        openMic: openMicOn,\n'
    '        micMuted: micMuted(),\n'
    '        voiceMuted: voiceAllMuted(),\n'
    '        talkMode: talkMode(),\n'
    '      });\n'
    '    } catch {}\n'
    '    refreshTrayMenu();\n'
    '  }\n'
    '}\n'
    'function startAwnixVoiceWatch() {\n'
    '  if (process.platform !== "linux" || _awnixVoiceStateTimer) return;\n'
    '  const poll = () => {\n'
    '    const raw = readAwnixVoiceState();\n'
    '    if (raw) applyAwnixVoiceState(raw);\n'
    '  };\n'
    '  poll();\n'
    '  _awnixVoiceStateTimer = setInterval(poll, 250);\n'
    '  if (_awnixVoiceStateTimer.unref) _awnixVoiceStateTimer.unref();\n'
    '}\n'
    'function postAwnixVoiceRemote(endpoint) {\n'
    '  const port = Number(process.env.AWNIX_VOICE_REMOTE_PORT) || 9448;\n'
    '  const agentPort = Number(process.env.AWNIX_AGENT_PORT) || 10001;\n'
    '  const sendReq = (isHttps, p, pathName) => new Promise((resolve) => {\n'
    '    const mod = require(isHttps ? "node:https" : "node:http");\n'
    '    const req = mod.request(\n'
    '      { host: "127.0.0.1", port: p, path: pathName, method: "POST", timeout: 2'
    '000, rejectUnauthorized: false },\n'
    '      (res) => { res.resume(); resolve(Number(res.statusCode) >= 200 && Number'
    '(res.statusCode) < 400); }\n'
    '    );\n'
    '    req.on("timeout", () => { try { req.destroy(); } catch {} resolve(false); '
    '});\n'
    '    req.on("error", () => resolve(false));\n'
    '    req.end();\n'
    '  });\n'
    '  return sendReq(true, port, endpoint).then((ok) => ok || sendReq(false, agent'
    'Port, "/voice/toggle"));\n'
    '}\n'
    'function toggleListening() {\n'
    '  if (micMuted()) {\n'
    '    hintMicMuted();\n'
    '    return;\n'
    '  }\n'
    '  const mode = talkMode();\n'
    '  if (mode === "open") {\n'
    '    setOpenMic(!openMicOn, { announce: true });\n'
    '    return;\n'
    '  }\n'
    '  if (process.platform === "linux" && process.env.AWDESK_USE_ELECTRON_MIC !== '
    '"1") {\n'
    '    startAwnixVoiceWatch();\n'
    '    const bin = findAwnixVoiceBin();\n'
    '    const nextRaw = listenState === "listening" ? "thinking" : "listening";\n'
    '    applyAwnixVoiceState(nextRaw);\n'
    '    if (bin) {\n'
    '      const { execFile } = require("node:child_process");\n'
    '      execFile(bin, ["toggle"], { timeout: 15000 }, () => {\n'
    '        const settled = readAwnixVoiceState();\n'
    '        if (settled) applyAwnixVoiceState(settled);\n'
    '      });\n'
    '    } else {\n'
    '      void postAwnixVoiceRemote("/toggle").then((ok) => {\n'
    '        if (!ok) applyAwnixVoiceState("idle");\n'
    '      });\n'
    '    }\n'
    '    return;\n'
    '  }\n'
    '  if (!avatarWindow || avatarWindow.isDestroyed()) {\n'
    '    showOverlay();\n'
    '  }\n'
    '  const want = !listeningNow();\n'
    '  listenState = want ? "listening" : "transcribing";\n'
    '  sendToAvatar("listen", { listening: want, oneShot: want && mode === "hold" }'
    ');\n'
    '  syncOrbVoiceState();\n'
    '  refreshTrayMenu();\n'
    '}'
)

MAIN_VOICETALK_OLD = """        voiceTalk: () => {
          if (micMuted()) {
            hintMicMuted();
            syncOrbVoiceState();
            return { ok: false, muted: true, error: "Microphone is muted" };
          }
          toggleListening();
          return { ok: true, listening: listeningNow(), openMic: openMicOn };
        },"""

MAIN_VOICETALK_NEW = """        voiceTalk: () => {
          if (micMuted()) {
            hintMicMuted();
            syncOrbVoiceState();
            return { ok: false, muted: true, error: "Microphone is muted" };
          }
          toggleListening();
          return {
            ok: true,
            listening: listeningNow(),
            openMic: openMicOn,
            voice: {
              listening: listenState === "listening",
              transcribing: listenState === "transcribing",
              speaking: _awnixLastVoiceRaw === "speaking",
              openMic: openMicOn,
              micMuted: micMuted(),
              voiceMuted: voiceAllMuted(),
              talkMode: talkMode(),
            },
          };
        },"""

MAIN_SPEAK_OLD = """  if (!tts.ok) {
    // A dead voice service takes the audio, not the words.
    const shown = captioned ? sendBubble(slotId, spoken, { muted: true }) : 0;
    return { ok: false, reason: tts.reason || "voice service unavailable", captioned: shown > 0 };
  }"""

MAIN_SPEAK_NEW = (
    '  if (!tts.ok) {\n'
    '    if (process.platform === "linux") {\n'
    '      const bin = typeof findAwnixVoiceBin === "function" ? findAwnixVoiceBin('
    ') : null;\n'
    '      if (bin) {\n'
    '        if (captioned) sendBubble(slotId, spoken, { durationMs: 3000 });\n'
    '        try {\n'
    '          require("node:child_process").execFile(bin, ["say", spoken], { timeo'
    'ut: 30000 }, () => {});\n'
    '          return { ok: true, chars: text.length, windows: 0, via: "awnix-voice'
    '" };\n'
    '        } catch {}\n'
    '      }\n'
    '    }\n'
    '    const shown = captioned ? sendBubble(slotId, spoken, { muted: true }) : 0;'
    '\n'
    '    return { ok: false, reason: tts.reason || "voice service unavailable", cap'
    'tioned: shown > 0 };\n'
    '  }'
)

MAIN_WHENREADY_OLD = (
    '    try { orbWindow.warmProbe(); } catch { /* the fairy is not up yet: it warm'
    's later */ }'
)
MAIN_WHENREADY_NEW = (
    "    registerWindowDragIpc();\n"
    "    if (typeof startAwnixVoiceWatch === \"function\") startAwnixVoiceWatch();\n"
    "    try { orbWindow.warmProbe(); } catch { /* the fairy is not up yet: it warms later */ }"
)

ORB_MICBTN_OLD = """    micBtn.addEventListener("click", () => {
      if (!api.voiceTalk) return;
      api.voiceTalk().then((r) => {
        if (r && r.muted) setHint("Microphone is muted — press Ctrl+Shift+M to unmute");
        else if (r && r.ok === false && r.error) setHint(r.error);
      });
    });"""

ORB_MICBTN_NEW = """    micBtn.addEventListener("click", () => {
      if (!api.voiceTalk) return;
      api.voiceTalk().then((r) => {
        if (r && r.voice) renderVoice(r.voice);
        if (r && r.muted) setHint("Microphone is muted — press Ctrl+Shift+M to unmute");
        else if (r && r.ok === false && r.error) setHint(r.error);
      });
    });"""

ORB_WIN_IGNORE_1_OLD = "  orbWindow.setIgnoreMouseEvents(true, { forward: true });"
ORB_WIN_IGNORE_1_NEW = (
    '  if (process.platform !== "linux") orbWindow.setIgnoreMouseEvents(true, { forward: true });'
)

ORB_WIN_IGNORE_2_OLD = (
    '    if (alive(win)) win.setIgnoreMouseEvents(Boolean(through), { forward: true'
    ' });'
)
ORB_WIN_IGNORE_2_NEW = (
    '    if (alive(win) && process.platform !== "linux") '
    "win.setIgnoreMouseEvents(Boolean(through), { forward: true });"
)

ORB_MOVABLE_1_OLD = (
    "    show: false, frame: false, transparent: true, resizable: false, movable: false,\n"
    "    minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,\n"
    '    alwaysOnTop: true, hasShadow: false, focusable: true, title: "Aither spirit",'
)
ORB_MOVABLE_1_NEW = (
    "    show: false, frame: false, transparent: true, resizable: false, movable: true,\n"
    "    minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,\n"
    '    alwaysOnTop: true, hasShadow: false, focusable: true, title: "Aither spirit",'
)

ORB_MOVABLE_2_OLD = (
    "    width: BUBBLE_SIZE.width, height: bubbleHeight,\n"
    "    show: false, frame: false, transparent: true, resizable: false, movable: false,\n"
    "    minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,\n"
    '    alwaysOnTop: true, hasShadow: true, title: "Ask Aither",'
)
ORB_MOVABLE_2_NEW = (
    "    width: BUBBLE_SIZE.width, height: bubbleHeight,\n"
    "    show: false, frame: false, transparent: true, resizable: false, movable: true,\n"
    "    minimizable: false, maximizable: false, fullscreenable: false, skipTaskbar: true,\n"
    '    alwaysOnTop: true, hasShadow: true, title: "Ask Aither",'
)

ORB_SETMOVABLE_1_OLD = (
    '    try { bubbleWindow.setMovable(cardStay.normalizeCard(state.card).pin); } c'
    'atch { /* no-op */ }'
)
ORB_SETMOVABLE_1_NEW = "    try { bubbleWindow.setMovable(true); } catch { /* no-op */ }"

ORB_SETMOVABLE_2_OLD = (
    '    try { bubbleWindow.setMovable(next.pin); } catch { /* Windows: no-op on a '
    'gone window */ }'
)
ORB_SETMOVABLE_2_NEW = (
    '    try { bubbleWindow.setMovable(true); } catch { /* Windows: no-op on a gone'
    ' window */ }'
)

ORB_PLACE_BUBBLE_OLD = """function placeBubble() {
  if (!alive(bubbleWindow) || !alive(orbWindow)) return;
  const size = { width: BUBBLE_SIZE.width, height: bubbleHeight };
  // A pinned card stands where the owner put it (card-stay.cjs), clamped onto the
  // display that spot belongs to. Everything else still opens beside the fairy.
  const card = cardStay.normalizeCard(state.card);
  if (card.pin && card.x != null && card.y != null) {
    const at = { x: card.x + size.width / 2, y: card.y + size.height / 2 };
    const area = workAreaAt(at) || fairyArea(displayForOrb().workArea);
    const pos = orbCore.clampToWorkArea({ x: card.x, y: card.y }, size, area);
    bubbleWindow.setBounds({ ...pos, ...size });
    return;
  }
  const [x, y] = orbWindow.getPosition();
  const area = fairyArea(displayForOrb().workArea);
  const pos = orbCore.bubblePosition(
    { x, y, width: ORB_SIZE.width, height: ORB_SIZE.height },
    size,
    area,
    10,
  );
  bubbleWindow.setBounds({ ...pos, ...size });
}"""

ORB_PLACE_BUBBLE_NEW = (
    '/* awnix-f50-bubble-drag */\n'
    'let bubbleUserMoved = false;\n'
    'let bubblePlacing = false;\n'
    'function placeBubble() {\n'
    '  if (!alive(bubbleWindow) || !alive(orbWindow)) return;\n'
    '  bubblePlacing = true;\n'
    '  try {\n'
    '    const size = { width: BUBBLE_SIZE.width, height: bubbleHeight };\n'
    '    const card = cardStay.normalizeCard(state.card);\n'
    '    if (card.pin && card.x != null && card.y != null) {\n'
    '      const at = { x: card.x + size.width / 2, y: card.y + size.height / 2 };\n'
    '      const area = workAreaAt(at) || fairyArea(displayForOrb().workArea);\n'
    '      const pos = orbCore.clampToWorkArea({ x: card.x, y: card.y }, size, area'
    ');\n'
    '      bubbleWindow.setBounds({ ...pos, ...size });\n'
    '      return;\n'
    '    }\n'
    '    if (!card.pin && bubbleUserMoved) {\n'
    '      const cur = bubbleWindow.getBounds();\n'
    '      const area = workAreaAt({ x: cur.x + size.width / 2, y: cur.y + size.hei'
    'ght / 2 }) || fairyArea(displayForOrb().workArea);\n'
    '      const pos = orbCore.clampToWorkArea({ x: cur.x, y: cur.y }, size, area);'
    '\n'
    '      bubbleWindow.setBounds({ ...pos, ...size });\n'
    '      return;\n'
    '    }\n'
    '    const [x, y] = orbWindow.getPosition();\n'
    '    const area = fairyArea(displayForOrb().workArea);\n'
    '    const pos = orbCore.bubblePosition(\n'
    '      { x, y, width: ORB_SIZE.width, height: ORB_SIZE.height },\n'
    '      size,\n'
    '      area,\n'
    '      10,\n'
    '    );\n'
    '    bubbleWindow.setBounds({ ...pos, ...size });\n'
    '  } finally {\n'
    '    bubblePlacing = false;\n'
    '  }\n'
    '}'
)

ORB_MOVED_OLD = """  bubbleWindow.on("moved", () => {
    if (!alive(bubbleWindow)) return;
    const card = cardStay.normalizeCard(state.card);
    if (!card.pin) return;"""

ORB_MOVED_NEW = """  bubbleWindow.on("moved", () => {
    if (!alive(bubbleWindow)) return;
    const card = cardStay.normalizeCard(state.card);
    if (!card.pin) {
      if (!bubblePlacing) bubbleUserMoved = true;
      return;
    }"""

ORB_OPEN_RESET_OLD = "  suppressed = false;\n  cardOpen = true;"
ORB_OPEN_RESET_NEW = "  bubbleUserMoved = false;\n  suppressed = false;\n  cardOpen = true;"

ORB_CLOSE_RESET_OLD = "function closeBubble() {\n  suppressed = true;\n  cardOpen = false;"
ORB_CLOSE_RESET_NEW = (
    'function closeBubble() {\n'
    '  bubbleUserMoved = false;\n'
    '  suppressed = true;\n'
    '  cardOpen = false;'
)

# ---------------------------------------------------------------------------
# GAP-10-4 & Iter 9: bridge-server.cjs JSON error status mapping
# ---------------------------------------------------------------------------

BRIDGE_CHROME_NEXT_OLD = (
    '        chromeBridge.next().then((next) => {\n'
    '          if (response.headersSent) return;\n'
    '          if (!next) {\n'
    '            response.writeHead(204);\n'
    '            response.end();\n'
    '            return;\n'
    '          }\n'
    '          response.writeHead(200, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(next));\n'
    '        });'
)

BRIDGE_CHROME_NEXT_NEW = (
    '        /* awnix-gap11-3-chrome-next */\n'
    '        Promise.resolve()\n'
    '          .then(() => chromeBridge.next())\n'
    '          .then((next) => {\n'
    '            if (response.headersSent) return;\n'
    '            if (!next) {\n'
    '              response.writeHead(204);\n'
    '              response.end();\n'
    '              return;\n'
    '            }\n'
    '            response.writeHead(200, { "content-type": "application/json" });\n'
    '            response.end(JSON.stringify(next));\n'
    '          })\n'
    '          .catch((error) => {\n'
    '            if (response.headersSent) return;\n'
    '            response.writeHead(500, { "content-type": "application/json" });\n'
    '            response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '          });'
)

BRIDGE_CHROME_RESULT_OLD = (
    '      readJsonBody(request)\n'
    '        .catch(() => ({}))\n'
    '        .then((body) => {\n'
    '          const accepted = chromeBridge.result(body?.id, body?.result);\n'
    '          response.writeHead(accepted ? 200 : 404, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: accepted }));\n'
    '        });'
)

BRIDGE_CHROME_RESULT_NEW = (
    '      /* awnix-gap10-4-chrome-result */\n'
    '      readJsonBody(request)\n'
    '        .then((body) => {\n'
    '          const accepted = chromeBridge.result(body?.id, body?.result);\n'
    '          response.writeHead(accepted ? 200 : 404, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: accepted }));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          const status = error?.code === "BODY_TOO_LARGE" ? 413'
    ' : error?.code === "INVALID_JSON" ? 400 : 500;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_BROWSER_OPEN_OLD = (
    '      readJsonBody(request)\n'
    '        .catch(() => ({}))\n'
    '        .then((body) => browserHandler('
    'typeof body?.url === "string" ? body.url.slice(0, 4096) : ""))\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          const ok = !result || result.ok !== false;\n'
    '          response.writeHead(ok ? 200 : 400, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result ?? { ok: true }));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(500, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_BROWSER_OPEN_NEW = (
    '      /* awnix-gap10-4-browser-open */\n'
    '      readJsonBody(request)\n'
    '        .then((body) => browserHandler('
    'typeof body?.url === "string" ? body.url.slice(0, 4096) : ""))\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          const ok = !result || result.ok !== false;\n'
    '          response.writeHead(ok ? 200 : 400, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result ?? { ok: true }));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          const status = error?.code === "BODY_TOO_LARGE" ? 413'
    ' : error?.code === "INVALID_JSON" ? 400 : 500;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_CONSOLE_OPEN_OLD = (
    '      readJsonBody(request)\n'
    '        .catch(() => ({}))\n'
    '        .then((body) => consoleHandler('
    'typeof body?.pane === "string" ? body.pane : "inbox",\n'
    '          typeof body?.card === "string" ? body.card : null))\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(200, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result ?? { ok: true }));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(500, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_CONSOLE_OPEN_NEW = (
    '      /* awnix-gap10-4-console-open */\n'
    '      readJsonBody(request)\n'
    '        .then((body) => consoleHandler('
    'typeof body?.pane === "string" ? body.pane : "inbox",\n'
    '          typeof body?.card === "string" ? body.card : null))\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(200, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result ?? { ok: true }));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          const status = error?.code === "BODY_TOO_LARGE" ? 413'
    ' : error?.code === "INVALID_JSON" ? 400 : 500;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_ROSTER_CAPTURE_OLD = (
    '            angles: Number(body?.angles) || 1,\n'
    '          });\n'
    '        })\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(result && result.ok === false ? 409 : 200,'
    ' { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(400, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false,'
    ' error: String((error && error.message) || error) }));\n'
    '        });'
)

BRIDGE_ROSTER_CAPTURE_NEW = (
    '            angles: Number(body?.angles) || 1,\n'
    '          });\n'
    '        })\n'
    '        .then((result) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(result && result.ok === false ? 409 : 200,'
    ' { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          /* awnix-gap10-4-roster-capture */\n'
    '          if (response.headersSent) return;\n'
    '          const status = error?.code === "BODY_TOO_LARGE" ? 413 : 400;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false,'
    ' error: String((error && error.message) || error) }));\n'
    '        });'
)

BRIDGE_SPEAK_OLD = (
    '          return speakHandler({ text: text.slice(0, 2000), voice, speed, slot });\n'
    '        })\n'
    '        .then((result) => {\n'
    '          if (result == null || response.headersSent) return;\n'
    '          // A POLICY refusal (the owner muted the voice in the Cast pane) is a\n'
    '          // decision, not an outage: 409 with the reason. 502 stays for a voice\n'
    '          // service that failed. Measured 2026-10-14: awask-fanout.log\'s "desk did not\n'
    '          // speak (HTTP 502)" lines traced to cast.json voice.muted, not to TTS.\n'
    '          const status = result.ok === false ? (result.refused === "policy" ? 409 : 502)'
    ' : 200;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          if (response.headersSent) return;\n'
    '          response.writeHead(500, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_SPEAK_NEW = (
    '          return speakHandler({ text: text.slice(0, 2000), voice, speed, slot });\n'
    '        })\n'
    '        .then((result) => {\n'
    '          if (result == null || response.headersSent) return;\n'
    '          // A POLICY refusal (the owner muted the voice in the Cast pane) is a\n'
    '          // decision, not an outage: 409 with the reason. 502 stays for a voice\n'
    '          // service that failed. Measured 2026-10-14: awask-fanout.log\'s "desk did not\n'
    '          // speak (HTTP 502)" lines traced to cast.json voice.muted, not to TTS.\n'
    '          const status = result.ok === false ? (result.refused === "policy" ? 409 : 502)'
    ' : 200;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify(result));\n'
    '        })\n'
    '        .catch((error) => {\n'
    '          /* awnix-iter9-speak-json */\n'
    '          if (response.headersSent) return;\n'
    '          const status = error?.code === "BODY_TOO_LARGE" ? 413'
    ' : error?.code === "INVALID_JSON" ? 400 : 500;\n'
    '          response.writeHead(status, { "content-type": "application/json" });\n'
    '          response.end(JSON.stringify({ ok: false, error:'
    ' error?.message || String(error) }));\n'
    '        });'
)

BRIDGE_REQUIRED_MARKERS = (
    "awnix-gap11-3-chrome-next",
    "awnix-gap10-4-chrome-result",
    "awnix-gap10-4-browser-open",
    "awnix-gap10-4-console-open",
    "awnix-gap10-4-roster-capture",
    "awnix-iter9-speak-json",
)


# ---------------------------------------------------------------------------
# Main patch pipeline
# ---------------------------------------------------------------------------


def _patch_renderer_bundle(blobs: dict[str, bytes]) -> list[str]:
    targets = [
        k for k in blobs if k.startswith("dist/assets/main-") and k.endswith(".js")
    ]
    if not targets:
        raise ValueError("Missing dist/assets/main-*.js in ASAR")
    patched: list[str] = []
    for rel in targets:
        text = blobs[rel].decode("utf-8")
        # F57: Prevent initial fallback to hardcoded 6-icon $7 array in Beads component.
        text = _replace_once(
            text,
            "useState($7)",
            "useState([])",
            marker="const[e,r]=y.useState(0),[s,o]=y.useState([])",
            label=f"{rel} beads useState",
        )
        # F51: Recognize awnix local service ports alongside legacy ports.
        old_os = (
            'const OS={8182:"the MCP gateway",8362:"the adk daemon",'
            '47931:"the desk bridge",8205:"the relay"};'
        )
        new_os = (
            'const OS={8182:"the MCP gateway",8362:"the adk daemon",'
            '47931:"the desk bridge",8205:"the relay",10000:"awzeal model",'
            '10001:"the agent daemon",10002:"the harness daemon",'
            '10003:"the awnix hub",9448:"awnix-voice"};'
        )
        text = _replace_once(
            text, old_os, new_os, marker='10003:"the awnix hub"', label=f"{rel} OS map"
        )
        # F51: Never show "awrise not installed" when installed!==false or jobs_initialized===false.
        text = _replace_once(
            text,
            'e.installed===!1?"awrise not installed"',
            'e.installed===!1&&e.jobs_initialized!==!1?"awrise not installed"',
            marker="e.installed===!1&&e.jobs_initialized!==!1",
            label=f"{rel} Xp awrise check",
        )
        text = _replace_once(
            text,
            'e.installed===!1?"awrise not installed — no scheduled jobs on this host."',
            (
                '(e.installed===!1&&e.jobs_initialized!==!1)?'
                '"awrise not installed — no scheduled jobs on this host."'
            ),
            marker='(e.installed===!1&&e.jobs_initialized!==!1)?"awrise not installed',
            label=f"{rel} d7 awrise check",
        )
        blobs[rel] = text.encode("utf-8")
        patched.append(rel)
    return patched


def _patch_preloads(blobs: dict[str, bytes]) -> list[str]:
    preload_keys = sorted(
        k
        for k in blobs
        if k.startswith("electron/") and k.endswith("preload.cjs")
    )
    patched: list[str] = []
    for rel in preload_keys:
        text = blobs[rel].decode("utf-8")
        if "ipcRenderer" not in text:
            continue
        if "awnix-linux-drag" not in text:
            text = text.rstrip() + "\n" + PRELOAD_LINUX_DRAG_SNIPPET
            blobs[rel] = text.encode("utf-8")
        patched.append(rel)
    return patched


def apply_patches_to_blobs(blobs: dict[str, bytes]) -> list[str]:
    """Apply all F49/F50/F51/F57/F58 edits in-memory and return touched paths."""
    touched: list[str] = []

    def edit(rel: str, fn: Any) -> None:
        if rel not in blobs:
            raise ValueError(f"Missing expected ASAR entry: {rel}")
        text = blobs[rel].decode("utf-8")
        updated = fn(text)
        blobs[rel] = updated.encode("utf-8")
        touched.append(rel)

    # 1. F49: quick-menu.html
    def patch_quick_menu_html(t: str) -> str:
        return _replace_once(
            t,
            QUICK_MENU_WHEEL_OLD,
            QUICK_MENU_WHEEL_NEW,
            marker="awnix-f49-momentum",
            label="quick-menu.html wheel",
        )

    edit("electron/quick-menu.html", patch_quick_menu_html)

    # 2. F50: quick-menu.cjs
    def patch_quick_menu_cjs(t: str) -> str:
        t = _replace_once(
            t,
            RADIAL_BOUNDS_OLD,
            RADIAL_BOUNDS_NEW,
            marker="awnix-f50-radial-bounds",
            label="quick-menu.cjs radialBounds",
        )
        t = _replace_once(
            t,
            OPEN_RADIAL_OLD,
            OPEN_RADIAL_NEW,
            marker="avoidRects.push(wb)",
            label="quick-menu.cjs openRadial",
        )
        return t

    edit("electron/quick-menu.cjs", patch_quick_menu_cjs)

    # 3. F49 + F50 + F58: orb.html
    def patch_orb_html(t: str) -> str:
        t = _replace_once(
            t,
            ORB_DRAGBAR_CSS_OLD,
            ORB_DRAGBAR_CSS_NEW,
            marker="awnix-f50-dragbar",
            label="orb.html dragbar CSS",
        )
        t = _replace_once(
            t,
            ORB_SWARM_WHEEL_OLD,
            ORB_SWARM_WHEEL_NEW,
            marker="awnix-f49-swarm-momentum",
            label="orb.html swarm wheel",
        )
        t = _replace_once(
            t,
            ORB_MICBTN_OLD,
            ORB_MICBTN_NEW,
            marker="if (r && r.voice) renderVoice(r.voice);",
            label="orb.html micBtn",
        )
        return t

    edit("electron/orb.html", patch_orb_html)

    # 4. F50: orb-window.cjs (preserves Containerfile Linux setIgnoreMouseEvents fix)
    def patch_orb_window_cjs(t: str) -> str:
        t = _replace_any(
            t,
            [ORB_WIN_IGNORE_1_OLD, ORB_WIN_IGNORE_1_NEW],
            ORB_WIN_IGNORE_1_NEW,
            marker="__never_skip_ignore1__",
            label="orb-window.cjs ensureOrb ignoreMouseEvents",
        )
        t = _replace_any(
            t,
            [ORB_WIN_IGNORE_2_OLD, ORB_WIN_IGNORE_2_NEW],
            ORB_WIN_IGNORE_2_NEW,
            marker="__never_skip_ignore2__",
            label="orb-window.cjs hoverGuard ignoreMouseEvents",
        )
        t = _replace_once(
            t,
            ORB_MOVABLE_1_OLD,
            ORB_MOVABLE_1_NEW,
            marker=(
                "movable: true,\n    minimizable: false, maximizable: false,"
                ' fullscreenable: false, skipTaskbar: true,\n    alwaysOnTop: true,'
                ' hasShadow: false, focusable: true, title: "Aither spirit"'
            ),
            label="orb-window.cjs ensureOrb movable",
        )
        t = _replace_once(
            t,
            ORB_MOVABLE_2_OLD,
            ORB_MOVABLE_2_NEW,
            marker=(
                "movable: true,\n    minimizable: false, maximizable: false,"
                ' fullscreenable: false, skipTaskbar: true,\n    alwaysOnTop: true,'
                ' hasShadow: true, title: "Ask Aither"'
            ),
            label="orb-window.cjs ensureBubble movable",
        )
        t = _replace_once(
            t,
            ORB_SETMOVABLE_1_OLD,
            ORB_SETMOVABLE_1_NEW,
            marker="try { bubbleWindow.setMovable(true); } catch { /* no-op */ }",
            label="orb-window.cjs ensureBubble setMovable",
        )
        t = _replace_once(
            t,
            ORB_SETMOVABLE_2_OLD,
            ORB_SETMOVABLE_2_NEW,
            marker=(
                "try { bubbleWindow.setMovable(true); } catch"
                " { /* Windows: no-op on a gone window */ }"
            ),
            label="orb-window.cjs setCardSettings setMovable",
        )
        t = _replace_once(
            t,
            ORB_PLACE_BUBBLE_OLD,
            ORB_PLACE_BUBBLE_NEW,
            marker="awnix-f50-bubble-drag",
            label="orb-window.cjs placeBubble",
        )
        t = _replace_once(
            t,
            ORB_MOVED_OLD,
            ORB_MOVED_NEW,
            marker="if (!bubblePlacing) bubbleUserMoved = true;",
            label="orb-window.cjs moved",
        )
        t = _replace_once(
            t,
            ORB_OPEN_RESET_OLD,
            ORB_OPEN_RESET_NEW,
            marker="bubbleUserMoved = false;\n  suppressed = false;",
            label="orb-window.cjs openBubble",
        )
        t = _replace_once(
            t,
            ORB_CLOSE_RESET_OLD,
            ORB_CLOSE_RESET_NEW,
            marker="bubbleUserMoved = false;\n  suppressed = true;",
            label="orb-window.cjs closeBubble",
        )
        return t

    edit("electron/orb-window.cjs", patch_orb_window_cjs)

    # 5. F50 + F57 + F58: main.cjs
    def patch_main_cjs(t: str) -> str:
        if "awnix-f50-global-drag" not in t:
            t = _replace_once(
                t,
                "  let dragOrigin = null;",
                "  let dragOrigin = null;",
                marker="awnix-f50-global-drag",
                label="main.cjs precheck",
            )
            t = _replace_once(
                t,
                MAIN_DRAG_OLD,
                MAIN_DRAG_NEW,
                marker="registerWindowDragIpc();",
                label="main.cjs createWindow drag",
            )
            t = _replace_once(
                t,
                "function createWindow(",
                MAIN_DRAG_HELPER + "\nfunction createWindow(",
                marker="awnix-f50-global-drag",
                label="main.cjs drag helper",
            )
        t = _replace_once(
            t,
            MAIN_COMPANION_OLD,
            MAIN_COMPANION_NEW,
            marker="awnix-f57-linux-fairy",
            label="main.cjs companionMode",
        )
        t = _replace_once(
            t,
            MAIN_SHOW_OVERLAY_OLD,
            MAIN_SHOW_OVERLAY_NEW,
            marker='process.env.AWDESK_ENABLE_AVATAR !== "1") {\n    try { orbWindow.showOrb();',
            label="main.cjs showOverlay",
        )
        t = _replace_once(
            t,
            MAIN_SECOND_INSTANCE_OLD,
            MAIN_SECOND_INSTANCE_NEW,
            marker=(
                'else if (process.platform === "linux" && '
                'process.env.AWDESK_ENABLE_AVATAR !== "1")'
            ),
            label="main.cjs second-instance",
        )
        t = _replace_once(
            t,
            MAIN_TOGGLE_LISTEN_OLD,
            MAIN_TOGGLE_LISTEN_NEW,
            marker="awnix-f58-voice-bridge",
            label="main.cjs toggleListening",
        )
        t = _replace_once(
            t,
            MAIN_VOICETALK_OLD,
            MAIN_VOICETALK_NEW,
            marker="talkMode: talkMode(),\n            },",
            label="main.cjs voiceTalk",
        )
        t = _replace_once(
            t,
            MAIN_SPEAK_OLD,
            MAIN_SPEAK_NEW,
            marker='via: "awnix-voice"',
            label="main.cjs speakAloudNow",
        )
        t = _replace_once(
            t,
            MAIN_WHENREADY_OLD,
            MAIN_WHENREADY_NEW,
            marker="startAwnixVoiceWatch",
            label="main.cjs whenReady",
        )
        return t

    edit("electron/main.cjs", patch_main_cjs)

    # 6. F57: command-registry.cjs
    edit(
        "electron/command-registry.cjs",
        lambda t: _replace_once(
            t,
            COMMAND_REGISTRY_OLD,
            COMMAND_REGISTRY_NEW,
            marker="awnix-f57-no-beads",
            label="command-registry.cjs beads",
        ),
    )

    # 7. F51: Port mapping & awrise status clients
    def patch_connections(t: str) -> str:
        t = _replace_once(
            t,
            CONNECTIONS_LOCAL_OLD,
            CONNECTIONS_LOCAL_NEW,
            marker="awnix-f51-connections",
            label="connections.cjs LOCAL",
        )
        t = _replace_once(
            t,
            CONNECTIONS_BODY_OLD,
            CONNECTIONS_BODY_NEW,
            marker="probeWithFallback",
            label="connections.cjs probes",
        )
        t = _replace_once(
            t,
            CONNECTIONS_ROWS_OLD,
            CONNECTIONS_ROWS_NEW,
            marker="awnix-hub",
            label="connections.cjs rows",
        )
        return t

    edit("electron/connections.cjs", patch_connections)

    def patch_wakes_feed(t: str) -> str:
        t = _replace_once(
            t,
            WAKES_DAEMON_OLD,
            WAKES_DAEMON_NEW,
            marker="awnix-f51-wakes",
            label="wakes-feed.cjs defaultDaemonBase",
        )
        t = _replace_once(
            t,
            WAKES_SHAPE_OLD,
            WAKES_SHAPE_NEW,
            marker="jobs_initialized:",
            label="wakes-feed.cjs shapeSnapshot",
        )
        t = _replace_once(
            t,
            WAKES_FETCH_OLD,
            WAKES_FETCH_NEW,
            marker="AWNIX_HARNESS_PORT",
            label="wakes-feed.cjs fetchWakes fallback",
        )
        return t

    edit("electron/wakes-feed.cjs", patch_wakes_feed)

    edit(
        "electron/system-client.cjs",
        lambda t: _replace_once(
            t,
            SYSTEM_CLIENT_OLD,
            SYSTEM_CLIENT_NEW,
            marker="awnix-f51-local-probes",
            label="system-client.cjs",
        ),
    )
    edit(
        "electron/vision-client.cjs",
        lambda t: _replace_once(
            t,
            VISION_CLIENT_OLD,
            VISION_CLIENT_NEW,
            marker="awnix-f51-local-probes",
            label="vision-client.cjs",
        ),
    )
    edit(
        "electron/voice-client.cjs",
        lambda t: _replace_once(
            t,
            VOICE_CLIENT_OLD,
            VOICE_CLIENT_NEW,
            marker="awnix-f51-local-probes",
            label="voice-client.cjs",
        ),
    )
    edit(
        "electron/connect-client.cjs",
        lambda t: _replace_once(
            t,
            CONNECT_CLIENT_OLD,
            CONNECT_CLIENT_NEW,
            marker="awnix-f51-local-probes",
            label="connect-client.cjs",
        ),
    )
    edit(
        "electron/browser-client.cjs",
        lambda t: _replace_once(
            t,
            BROWSER_CLIENT_OLD,
            BROWSER_CLIENT_NEW,
            marker="awnix-f51-desktop",
            label="browser-client.cjs",
        ),
    )
    edit(
        "electron/sessions-client.cjs",
        lambda t: _replace_once(
            t,
            SESSIONS_CLIENT_OLD,
            SESSIONS_CLIENT_NEW,
            marker="awnix-f51-sessions",
            label="sessions-client.cjs",
        ),
    )

    # 8. F57 + F51: Renderer bundle
    touched.extend(_patch_renderer_bundle(blobs))

    # 9. F50: Sandbox-safe left-mouse header drag in all preloads
    touched.extend(_patch_preloads(blobs))

    # 10. GAP-11-3 + GAP-10-4 + Iter 9: electron/bridge-server.cjs JSON error handlers
    def patch_bridge_server_cjs(t: str) -> str:
        t = _replace_once(
            t,
            BRIDGE_CHROME_NEXT_OLD,
            BRIDGE_CHROME_NEXT_NEW,
            marker="awnix-gap11-3-chrome-next",
            label="bridge-server.cjs /chrome/next",
        )
        t = _replace_once(
            t,
            BRIDGE_CHROME_RESULT_OLD,
            BRIDGE_CHROME_RESULT_NEW,
            marker="awnix-gap10-4-chrome-result",
            label="bridge-server.cjs /chrome/result",
        )
        t = _replace_once(
            t,
            BRIDGE_BROWSER_OPEN_OLD,
            BRIDGE_BROWSER_OPEN_NEW,
            marker="awnix-gap10-4-browser-open",
            label="bridge-server.cjs /browser/open",
        )
        t = _replace_once(
            t,
            BRIDGE_CONSOLE_OPEN_OLD,
            BRIDGE_CONSOLE_OPEN_NEW,
            marker="awnix-gap10-4-console-open",
            label="bridge-server.cjs /console/open",
        )
        t = _replace_once(
            t,
            BRIDGE_ROSTER_CAPTURE_OLD,
            BRIDGE_ROSTER_CAPTURE_NEW,
            marker="awnix-gap10-4-roster-capture",
            label="bridge-server.cjs /roster/capture",
        )
        t = _replace_once(
            t,
            BRIDGE_SPEAK_OLD,
            BRIDGE_SPEAK_NEW,
            marker="awnix-iter9-speak-json",
            label="bridge-server.cjs /speak",
        )
        return t

    edit("electron/bridge-server.cjs", patch_bridge_server_cjs)

    return sorted(set(touched))


def verify_patched_blobs(blobs: dict[str, bytes]) -> None:
    """Verify expected patched markers (including bridge-server.cjs) and JS syntax."""
    bs_key = "electron/bridge-server.cjs"
    if bs_key not in blobs:
        raise ValueError(f"Missing {bs_key} in ASAR during --verify-only")
    bs_text = blobs[bs_key].decode("utf-8")
    for marker in BRIDGE_REQUIRED_MARKERS:
        if marker not in bs_text:
            raise ValueError(f"Missing required patch marker {marker!r} in {bs_key}")
    for rel in (
        "electron/quick-menu.html",
        "electron/quick-menu.cjs",
        "electron/orb.html",
        "electron/orb-window.cjs",
        "electron/main.cjs",
        "electron/command-registry.cjs",
        "electron/connections.cjs",
        "electron/wakes-feed.cjs",
        "electron/system-client.cjs",
        "electron/vision-client.cjs",
        "electron/voice-client.cjs",
        "electron/connect-client.cjs",
        "electron/browser-client.cjs",
        "electron/sessions-client.cjs",
    ):
        if rel not in blobs:
            raise ValueError(f"Missing expected ASAR entry: {rel}")
    check_js_syntax(
        blobs,
        [
            "electron/quick-menu.html",
            "electron/quick-menu.cjs",
            "electron/orb.html",
            "electron/orb-window.cjs",
            "electron/main.cjs",
            "electron/command-registry.cjs",
            "electron/connections.cjs",
            "electron/wakes-feed.cjs",
            "electron/system-client.cjs",
            "electron/vision-client.cjs",
            "electron/voice-client.cjs",
            "electron/connect-client.cjs",
            "electron/browser-client.cjs",
            "electron/sessions-client.cjs",
            "electron/bridge-server.cjs",
        ],
    )


def patch_asar(asar_path: Path) -> list[str]:
    """Read, patch, repack, and verify an Electron app.asar archive."""
    header, data, _ = read_asar(asar_path)
    entries = _iter_packed_files(header)
    blobs: dict[str, bytes] = {}
    for rel, meta in entries:
        off = int(meta["offset"])
        sz = int(meta["size"])
        blobs[rel] = data[off : off + sz]
    touched = apply_patches_to_blobs(blobs)
    write_asar(asar_path, header, blobs)
    verify_asar(asar_path)
    return touched


def check_js_syntax(blobs: dict[str, bytes], paths: list[str]) -> None:
    """Syntax-check all patched .js/.cjs files and inline HTML <script> tags."""
    node = shutil.which("node")
    if not node:
        raise RuntimeError("node binary not found for syntax verification")
    with tempfile.TemporaryDirectory(prefix="awdesk_chk_") as tmpdir:
        tmp = Path(tmpdir)
        to_check: list[Path] = []
        for idx, rel in enumerate(paths):
            raw = blobs[rel].decode("utf-8")
            if rel.endswith((".js", ".cjs")):
                target = tmp / f"{idx}_{Path(rel).name}"
                target.write_text(raw, encoding="utf-8")
                to_check.append(target)
            elif rel.endswith(".html"):
                for s_idx, script in enumerate(_extract_inline_scripts(raw)):
                    target = tmp / f"{idx}_{s_idx}_{Path(rel).stem}.js"
                    target.write_text(script, encoding="utf-8")
                    to_check.append(target)
        for target in to_check:
            proc = subprocess.run(
                [node, "--check", str(target)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(
                    f"node --check failed on {target.name}: {proc.stderr}"
                )


def run_self_test() -> None:
    """Build synthetic v0.1.44 ASAR, patch twice (idempotency), verify hashes & JS."""
    synthetic: dict[str, bytes] = {
        "electron/quick-menu.html": (
            "<html><body><div id='ring'></div><script>\n"
            + QUICK_MENU_WHEEL_OLD
            + "\n</script></body></html>\n"
        ).encode("utf-8"),
        "electron/quick-menu.cjs": (
            '"use strict";\nconst RADIAL = { size: 400 };\n'
            + RADIAL_BOUNDS_OLD
            + "\nfunction openRadial() {\n  const point = {x:0,y:0};\n"
            + "  const display = {workArea:{x:0,y:0,width:1920,height:1080}};\n"
            + OPEN_RADIAL_OLD
            + "\n  return box;\n}\n"
        ).encode("utf-8"),
        "electron/orb.html": (
            "<html><style>\n"
            + ORB_DRAGBAR_CSS_OLD
            + "\n</style><body><script>\n"
            + ORB_SWARM_WHEEL_OLD
            + "\n"
            + ORB_MICBTN_OLD
            + "\n</script></body></html>\n"
        ).encode("utf-8"),
        "electron/orb-window.cjs": (
            '"use strict";\nfunction f() {\n'
            + ORB_WIN_IGNORE_1_OLD
            + "\n"
            + ORB_WIN_IGNORE_2_OLD
            + "\n  const o = {\n"
            + ORB_MOVABLE_1_OLD
            + "\n  };\n  const b = {\n"
            + ORB_MOVABLE_2_OLD
            + "\n  };\n"
            + ORB_SETMOVABLE_1_OLD
            + "\n"
            + ORB_SETMOVABLE_2_OLD
            + "\n}\n"
            + ORB_PLACE_BUBBLE_OLD
            + '\n  bubbleWindow.on("moved", () => {\n'
            + "    if (!alive(bubbleWindow)) return;\n"
            + "    const card = cardStay.normalizeCard(state.card);\n"
            + "    if (!card.pin) return;\n  });\n"
            + "function o(){\n"
            + ORB_OPEN_RESET_OLD
            + "\n}\n"
            + ORB_CLOSE_RESET_OLD
            + "\n}\n"
        ).encode("utf-8"),
        "electron/main.cjs": (
            '"use strict";\n'
            + MAIN_SHOW_OVERLAY_OLD
            + "\n}\nfunction createWindow() {\n"
            + MAIN_DRAG_OLD
            + "\n}\n"
            + MAIN_COMPANION_OLD
            + "\n"
            + MAIN_TOGGLE_LISTEN_OLD
            + "\nconst hooks = {\n"
            + MAIN_VOICETALK_OLD
            + "\n};\nfunction speakAloudNow() {\n"
            + MAIN_SPEAK_OLD
            + "\n}\nfunction secondInst() {\n"
            + MAIN_SECOND_INSTANCE_OLD
            + "\n}\napp.whenReady().then(() => {\n"
            + MAIN_WHENREADY_OLD
            + "\n});\n"
        ).encode("utf-8"),
        "electron/command-registry.cjs": (
            '"use strict";\nfunction rowsFor(surface, ctx = {}) {\n'
            + COMMAND_REGISTRY_OLD
            + "\n  return [];\n}\n"
        ).encode("utf-8"),
        "electron/connections.cjs": (
            '"use strict";\n'
            + CONNECTIONS_LOCAL_OLD
            + "\n"
            + CONNECTIONS_BODY_OLD
            + "\n  const rows = [];\n"
            + CONNECTIONS_ROWS_OLD
            + "\n  return rows;\n}\n"
        ).encode("utf-8"),
        "electron/wakes-feed.cjs": (
            '"use strict";\n'
            + WAKES_DAEMON_OLD
            + "\nfunction shapeSnapshot(payload, nowMs) {\n"
            + WAKES_SHAPE_OLD
            + "\n  };\n}\nasync function fetchWakes(daemonBase, token, timeoutMs) {\n"
            + WAKES_FETCH_OLD
            + "\n}\n"
        ).encode("utf-8"),
        "electron/system-client.cjs": (
            '"use strict";\nconst callTool = async () => "";\n'
            + SYSTEM_CLIENT_OLD
            + "\n"
        ).encode("utf-8"),
        "electron/vision-client.cjs": (
            '"use strict";\nconst callTool = async () => "";\n'
            + VISION_CLIENT_OLD
            + "\n"
        ).encode("utf-8"),
        "electron/voice-client.cjs": (
            '"use strict";\nconst callTool = async () => "";\n'
            + VOICE_CLIENT_OLD
            + "\n"
        ).encode("utf-8"),
        "electron/connect-client.cjs": (
            '"use strict";\nconst callTool = async () => "";\n'
            + CONNECT_CLIENT_OLD
            + "\n"
        ).encode("utf-8"),
        "electron/browser-client.cjs": (
            '"use strict";\nconst callTool = async () => "";\n'
            + BROWSER_CLIENT_OLD
            + "\n"
        ).encode("utf-8"),
        "electron/sessions-client.cjs": (
            '"use strict";\n' + SESSIONS_CLIENT_OLD + "\n"
        ).encode("utf-8"),
        "electron/orb-preload.cjs": (
            '"use strict";\nconst { ipcRenderer } = require("electron");\n'
        ).encode("utf-8"),
        "electron/terminal-preload.cjs": (
            '"use strict";\nconst { ipcRenderer } = require("electron");\n'
        ).encode("utf-8"),
        "electron/bridge-server.cjs": (
            '"use strict";\nfunction srv(request, response) {\n'
            '  if (request.url === "/chrome/next") {\n'
            + BRIDGE_CHROME_NEXT_OLD
            + '\n  }\n  if (request.url === "/chrome/result") {\n'
            + BRIDGE_CHROME_RESULT_OLD
            + '\n  }\n  if (request.url === "/browser/open") {\n'
            + BRIDGE_BROWSER_OPEN_OLD
            + '\n  }\n  if (request.url === "/console/open") {\n'
            + BRIDGE_CONSOLE_OPEN_OLD
            + '\n  }\n  if (request.url === "/roster/capture") {\n'
            + "    Promise.resolve({}).then((body) => {\n"
            + "      return rosterCaptureHandler({\n"
            + BRIDGE_ROSTER_CAPTURE_OLD
            + '\n  }\n  if (request.url === "/speak") {\n'
            + "    Promise.resolve({}).then((body) => {\n"
            + BRIDGE_SPEAK_OLD
            + "\n  }\n}\n"
        ).encode("utf-8"),
        "dist/assets/main-TEST.js": (
            'const OS={8182:"the MCP gateway",8362:"the adk daemon",'
            '47931:"the desk bridge",8205:"the relay"};'
            'const a=e.installed===!1?"awrise not installed":"ok";'
            'const b=e.installed===!1?'
            '"awrise not installed — no scheduled jobs on this host.":"ok";'
            "function ex(){const[e,r]=y.useState(0),[s,o]=y.useState($7);}"
        ).encode("utf-8"),
    }

    def tree_for(blobs: dict[str, bytes]) -> dict[str, Any]:
        root: dict[str, Any] = {"files": {}}
        for rel in sorted(blobs):
            cur = root
            parts = rel.split("/")
            for folder in parts[:-1]:
                cur = cur["files"].setdefault(folder, {"files": {}})
            cur["files"][parts[-1]] = {"size": 0, "offset": "0"}
        return root

    with tempfile.TemporaryDirectory(prefix="awdesk_selftest_") as tmpdir:
        asar_file = Path(tmpdir) / "app.asar"
        write_asar(asar_file, tree_for(synthetic), dict(synthetic))
        verify_asar(asar_file)
        touched_first = patch_asar(asar_file)
        bytes_after_first = asar_file.read_bytes()
        touched_second = patch_asar(asar_file)
        bytes_after_second = asar_file.read_bytes()
        if bytes_after_first != bytes_after_second:
            raise AssertionError("patch_asar is not idempotent")
        hdr, data, _ = read_asar(asar_file)
        out_blobs = {
            rel: data[int(meta["offset"]) : int(meta["offset"]) + int(meta["size"])]
            for rel, meta in _iter_packed_files(hdr)
        }
        check_js_syntax(out_blobs, touched_first)
        verify_patched_blobs(out_blobs)
        print(
            f"SELF-TEST OK: patched={len(touched_first)} "
            f"idempotent_second={len(touched_second)}"
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Patch awdesk v0.1.44 app.asar")
    parser.add_argument(
        "asar_path",
        nargs="?",
        default=str(DEFAULT_ASAR_PATH),
        help="Path to Electron app.asar (default: /opt/awdesk/resources/app.asar)",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        help="Run self-test against synthetic ASAR archive and verify node syntax",
    )
    parser.add_argument(
        "--verify-only",
        action="store_true",
        help="Verify ASAR offsets, SHA-256 integrity, and JS syntax without editing",
    )
    args = parser.parse_args(argv)

    if args.self_test:
        run_self_test()
        return 0

    target = Path(args.asar_path)
    if not target.is_file():
        print(f"ERROR: ASAR not found: {target}", file=sys.stderr)
        return 1

    if args.verify_only:
        count = verify_asar(target)
        hdr, data, _ = read_asar(target)
        blobs = {
            rel: data[int(meta["offset"]) : int(meta["offset"]) + int(meta["size"])]
            for rel, meta in _iter_packed_files(hdr)
        }
        verify_patched_blobs(blobs)
        print(f"ASAR VERIFY OK: {count} packed entries verified in {target}")
        return 0

    touched = patch_asar(target)
    hdr, data, _ = read_asar(target)
    blobs = {
        rel: data[int(meta["offset"]) : int(meta["offset"]) + int(meta["size"])]
        for rel, meta in _iter_packed_files(hdr)
    }
    check_js_syntax(blobs, touched)
    print(f"ASAR PATCH OK: {len(touched)} file(s) patched and verified in {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
