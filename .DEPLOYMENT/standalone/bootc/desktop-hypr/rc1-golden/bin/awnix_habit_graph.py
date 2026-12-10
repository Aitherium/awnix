#!/usr/bin/env python3
"""awnix_habit_graph.py — Shared Adaptive Habit Graph (SQLite WAL).

Shared across `awnix-mmo-hotbar`, `awnix-palette` (Launcher), and `awnix-radial` so
all three desktop surfaces learn and adapt together from one local-first SQLite WAL brain:
  ~/.local/state/awnix/habit-graph.sqlite

Auto-migrates legacy `~/.local/state/awnix/hotbar-usage.json` on first initialization.
"""

from __future__ import annotations

import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_DB_PATH = Path.home() / ".local/state/awnix/habit-graph.sqlite"
LEGACY_HOTBAR_JSON = Path.home() / ".local/state/awnix/hotbar-usage.json"
HALF_LIFE_SEC = 72.0 * 3600.0  # 3-day half-life


def _hour_bucket(ts: float) -> int:
    """Group wall-clock hour into 6 coarse 4-hour daily rhythm buckets (0..5)."""
    try:
        return int(time.localtime(ts).tm_hour // 4)
    except Exception:
        return 0


def _norm_ctx(active_app: Optional[str]) -> str:
    s = str(active_app or "").strip().lower()
    if not s:
        return ""
    return "".join(ch if ch.isalnum() or ch in ("-", "_", ".") else "_" for ch in s)[:48]


def _connect(db_path: Optional[Path] = None, legacy_json: Optional[Path] = None) -> sqlite3.Connection:
    path = Path(db_path) if db_path is not None else DEFAULT_DB_PATH
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=2.0)
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA synchronous=NORMAL;")
    conn.execute("PRAGMA busy_timeout=2000;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS habits (
            slot_id TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'app',
            label TEXT NOT NULL DEFAULT '',
            hour_bucket INTEGER NOT NULL DEFAULT -1,
            active_app_ctx TEXT NOT NULL DEFAULT '',
            count REAL NOT NULL DEFAULT 0.0,
            last_ts REAL NOT NULL DEFAULT 0.0,
            pinned INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (slot_id, hour_bucket, active_app_ctx)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.commit()
    _maybe_migrate_legacy_json(conn, legacy_json=legacy_json if legacy_json is not None else (LEGACY_HOTBAR_JSON if db_path is None else None))
    return conn


def _maybe_migrate_legacy_json(conn: sqlite3.Connection, legacy_json: Optional[Path]) -> int:
    if legacy_json is None or not Path(legacy_json).is_file():
        return 0
    row = conn.execute("SELECT value FROM meta WHERE key = 'migrated_hotbar_json'").fetchone()
    if row is not None:
        return 0
    migrated = 0
    try:
        raw = json.loads(Path(legacy_json).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            for sid, v in raw.items():
                if not isinstance(v, dict):
                    continue
                cnt = float(v.get("count") or 0.0)
                lts = float(v.get("last_ts") or 0.0)
                lbl = str(v.get("label") or sid)
                if cnt <= 0.0:
                    continue
                conn.execute(
                    """
                    INSERT INTO habits (slot_id, kind, label, hour_bucket, active_app_ctx, count, last_ts, pinned)
                    VALUES (?, 'hotbar', ?, -1, '', ?, ?, 0)
                    ON CONFLICT(slot_id, hour_bucket, active_app_ctx) DO UPDATE SET
                        count = MAX(habits.count, excluded.count),
                        last_ts = MAX(habits.last_ts, excluded.last_ts),
                        label = CASE WHEN excluded.label != '' THEN excluded.label ELSE habits.label END
                    """,
                    (str(sid).strip().lower(), lbl, cnt, lts),
                )
                migrated += 1
        conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('migrated_hotbar_json', '1')")
        conn.commit()
    except Exception:
        pass
    return migrated


def _decayed(count: float, last_ts: float, now: float) -> float:
    if count <= 0.0:
        return 0.0
    age = max(0.0, now - last_ts) if last_ts > 0.0 else HALF_LIFE_SEC * 2.0
    decay = 0.5 ** (age / HALF_LIFE_SEC)
    recency = 1.8 if age < 3600.0 else (1.25 if age < 86400.0 else 1.0)
    return count * decay * recency


def record_event(
    slot_id: str,
    *,
    kind: str = "app",
    label: str = "",
    active_app: str = "",
    weight: float = 1.0,
    now: Optional[float] = None,
    db_path: Optional[Path] = None,
    legacy_json: Optional[Path] = None,
) -> float:
    """Record a slot/app/skill/radial activation into both global and context buckets."""
    sid = str(slot_id or "").strip().lower()
    if not sid:
        return 0.0
    ts_now = time.time() if now is None else float(now)
    k = str(kind or "app").strip().lower() or "app"
    lbl = str(label or sid).strip()
    hb = _hour_bucket(ts_now)
    ctx = _norm_ctx(active_app)

    conn = _connect(db_path=db_path, legacy_json=legacy_json)
    try:
        buckets = [(-1, "")]
        if ctx:
            buckets.append((hb, ctx))
        else:
            buckets.append((hb, ""))
        global_new_count = float(weight)
        for b_hr, b_ctx in buckets:
            row = conn.execute(
                "SELECT count, last_ts, pinned FROM habits WHERE slot_id=? AND hour_bucket=? AND active_app_ctx=?",
                (sid, b_hr, b_ctx),
            ).fetchone()
            prev_cnt = 0.0
            pinned = 0
            if row is not None:
                p_cnt, p_ts, pinned = float(row[0] or 0.0), float(row[1] or 0.0), int(row[2] or 0)
                if p_ts > 0.0 and p_cnt > 0.0:
                    prev_cnt = p_cnt * (0.5 ** (max(0.0, ts_now - p_ts) / HALF_LIFE_SEC))
            new_cnt = round(prev_cnt + float(weight), 4)
            if b_hr == -1 and b_ctx == "":
                global_new_count = new_cnt
            conn.execute(
                """
                INSERT INTO habits (slot_id, kind, label, hour_bucket, active_app_ctx, count, last_ts, pinned)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slot_id, hour_bucket, active_app_ctx) DO UPDATE SET
                    kind = excluded.kind,
                    label = CASE WHEN excluded.label != '' THEN excluded.label ELSE habits.label END,
                    count = excluded.count,
                    last_ts = excluded.last_ts
                """,
                (sid, k, lbl, b_hr, b_ctx, new_cnt, ts_now, pinned),
            )
        conn.commit()
        return global_new_count
    finally:
        conn.close()


def set_pinned(
    slot_id: str,
    pinned: bool = True,
    *,
    db_path: Optional[Path] = None,
) -> None:
    sid = str(slot_id or "").strip().lower()
    if not sid:
        return
    conn = _connect(db_path=db_path)
    try:
        conn.execute(
            """
            INSERT INTO habits (slot_id, kind, label, hour_bucket, active_app_ctx, count, last_ts, pinned)
            VALUES (?, 'app', ?, -1, '', 0.0, ?, ?)
            ON CONFLICT(slot_id, hour_bucket, active_app_ctx) DO UPDATE SET pinned = excluded.pinned
            """,
            (sid, sid, time.time(), 1 if pinned else 0),
        )
        conn.commit()
    finally:
        conn.close()


def reset(db_path: Optional[Path] = None) -> None:
    conn = _connect(db_path=db_path)
    try:
        conn.execute("DELETE FROM habits")
        conn.commit()
    finally:
        conn.close()


def top_ranked(
    kind: Optional[str] = None,
    active_app: Optional[str] = None,
    limit: int = 10,
    *,
    now: Optional[float] = None,
    db_path: Optional[Path] = None,
    legacy_json: Optional[Path] = None,
) -> List[Dict[str, Any]]:
    """Return top-ranked items with time-decayed frequency + active-app & hour-bucket context boost."""
    ts_now = time.time() if now is None else float(now)
    cur_hb = _hour_bucket(ts_now)
    cur_ctx = _norm_ctx(active_app)
    want_kind = str(kind).strip().lower() if kind else None

    conn = _connect(db_path=db_path, legacy_json=legacy_json)
    try:
        if want_kind:
            rows = conn.execute(
                "SELECT slot_id, kind, label, hour_bucket, active_app_ctx, count, last_ts, pinned "
                "FROM habits WHERE kind = ?",
                (want_kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT slot_id, kind, label, hour_bucket, active_app_ctx, count, last_ts, pinned FROM habits"
            ).fetchall()
    finally:
        conn.close()

    by_id: Dict[str, Dict[str, Any]] = {}
    for sid, k, lbl, hb, ctx, cnt, lts, pinned in rows:
        item = by_id.setdefault(
            sid,
            {
                "slot_id": sid,
                "kind": k,
                "label": lbl or sid,
                "score": 0.0,
                "count": 0.0,
                "last_ts": 0.0,
                "pinned": False,
            },
        )
        if lbl:
            item["label"] = lbl
        if pinned:
            item["pinned"] = True
        if float(lts or 0.0) > item["last_ts"]:
            item["last_ts"] = float(lts or 0.0)

        sc = _decayed(float(cnt or 0.0), float(lts or 0.0), ts_now)
        if hb == -1 and ctx == "":
            item["score"] += sc
            item["count"] = max(item["count"], float(cnt or 0.0))
        else:
            boost = 0.0
            if cur_ctx and ctx == cur_ctx:
                boost += 0.45
            if hb == cur_hb:
                boost += 0.25
            if boost > 0.0:
                item["score"] += sc * boost

    ranked = [v for v in by_id.values() if v["score"] > 0.0 or v["pinned"]]
    for v in ranked:
        v["score"] = round(float(v["score"]), 4)
        v["count"] = round(float(v["count"]), 4)
    ranked.sort(key=lambda x: (-x["score"], -x["last_ts"], x["slot_id"]))
    return ranked[: max(1, int(limit))]


def export_flat_usage(
    active_app: Optional[str] = None,
    *,
    now: Optional[float] = None,
    db_path: Optional[Path] = None,
    legacy_json: Optional[Path] = None,
) -> Dict[str, Dict[str, Any]]:
    """Export `{slot_id: {count, last_ts, label, score, pinned}}` for hotbar/launcher consumers."""
    items = top_ranked(active_app=active_app, limit=250, now=now, db_path=db_path, legacy_json=legacy_json)
    return {
        it["slot_id"]: {
            "count": it["count"],
            "last_ts": it["last_ts"],
            "label": it["label"],
            "score": it["score"],
            "pinned": it["pinned"],
        }
        for it in items
    }
