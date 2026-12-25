#!/usr/bin/env python3
"""awnix_activity_rings — Shared 11-Verb Telescoping Activity Ring Engine for AitherOS.

Powers the 3rd AitherOS UI Mode ("Activity Mode") across:
  - awnix-radial       : 3-ring telescoping concentric wheel (arbitrary depth N)
  - awnix-mmo-hotbar   : Context-locked F1–F10 deck with vertical flip (Suggestions / Tasks / Apps)
  - awnix-layout-mode  : Single-screen Activity mode lifecycle

Design invariants:
  - Single screen, zero mouse required (keyboard + voice first)
  - Offline-first: rich defaults + cached ShadowBroker/WorldModel + local RAG/habits + quick tasks
  - Telescoping N-ring depth: diving past Ring 2 slides the selected node into the center orb
    with a breadcrumb trail, capping visual geometry at 3 rings so nothing clips on one screen
  - Multi-tenant hygiene: customer tenants (e.g. tnt_garg / GargBot) automatically strip internal
    game/RPG items (Dark Matters, Saga)
  - Portable `~` paths only — zero hardcoded user home directories
"""

from __future__ import annotations

import json
import os
import shlex
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple


SCHEMA_VERSION = 1

_PLATFORM_TENANTS = frozenset(
    {"", "platform", "aither", "aitheros", "aitherium", "tnt_aitherium", "default", "local"}
)
_PLATFORM_BRANDS = frozenset({"", "aither", "aitheros", "aitherium"})

DECK_MODES: Tuple[str, ...] = ("suggestions", "tasks", "apps")
DECK_LABELS: Dict[str, str] = {
    "suggestions": "RING",
    "tasks": "TASKS",
    "apps": "APPS",
}


def runtime_dir() -> Path:
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}")


def activity_state_path(rt_dir: Optional[Path] = None) -> Path:
    return (rt_dir or runtime_dir()) / "awnix-activity.state.json"


def activity_config_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".config/awnix/activity-rings.json"


def activity_tasks_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".local/state/awnix/activity-tasks.json"


def activity_history_path(home: Optional[Path] = None) -> Path:
    return (home or Path.home()) / ".local/state/awnix/activity-history.json"


def is_uprize_host(home: Optional[Path] = None) -> bool:
    """True when this host is configured for Ring 1 (Upstream/Staging) UprizeOS."""
    h = home or Path.home()
    for rel in (".config/awnix/desktop.json", ".aither/desk-tenant.json", ".aither/workspace.json"):
        p = h / rel
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(data, dict):
                continue
            vals = [
                str(data.get(k) or "").strip().lower()
                for k in ("theme", "brand", "name", "slug", "tenant", "tenant_id")
            ]
            if any(v in ("uprize", "uprizeos", "tnt_uprize", "rizeros") or "uprize" in v for v in vals):
                return True
        except Exception:
            pass
    return False


def is_customer_tenant(home: Optional[Path] = None) -> bool:
    """True when host is configured for a non-platform customer tenant (e.g. tnt_garg)."""
    h = home or Path.home()
    for rel, brand_keys, tenant_keys in (
        (".config/awnix/desktop.json", ("brand",), ("tenant", "tenant_id")),
        (".aither/desk-tenant.json", ("name", "brand"), ("tenant_id", "tenant")),
        (".aither/workspace.json", ("brand", "name"), ("tenant_id", "tenant")),
    ):
        p = h / rel
        if not p.is_file():
            continue
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if not isinstance(data, dict):
                continue
            if str(data.get("theme") or "").strip().lower() == "gargbot":
                return True
            for tk in tenant_keys:
                tv = str(data.get(tk) or "").strip().lower()
                if tv and tv not in _PLATFORM_TENANTS:
                    return True
            for bk in brand_keys:
                bv = str(data.get(bk) or "").strip().lower()
                if bv and bv not in _PLATFORM_BRANDS:
                    return True
        except Exception:
            pass
    return False


def _is_internal_game_node(node: Dict[str, Any]) -> bool:
    hay = " ".join(
        str(node.get(k) or "").lower() for k in ("id", "label", "hint", "cmd", "app_id", "prompt")
    )
    return (
        "darkmatter" in hay
        or "dark-matter" in hay
        or "dark_matter" in hay
        or "saga.aitherium.com" in hay
        or str(node.get("id") or "").lower() in ("saga", "darkmatters", "dark-matters")
    )


def build_prompt_cmd(verb_id: str, prompt: str) -> str:
    """Route an Activity prompt to the native local Aither chat/agent surface."""
    clean_prompt = " ".join(prompt.strip().split())
    # Launch AitherChat / local Mission Control agent surface with prefilled context
    q = f"[{verb_id.upper()}] {clean_prompt}"
    return f"~/.local/bin/awnix-palette --ask {shlex.quote(q)}"


def _node(
    node_id: str,
    label: str,
    hint: str,
    icon: str,
    *,
    kind: str = "prompt",
    prompt: str = "",
    cmd: str = "",
    app_id: str = "",
    color: Optional[Tuple[float, float, float]] = None,
    children: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    out: Dict[str, Any] = {
        "id": node_id,
        "label": label,
        "hint": hint,
        "icon": icon,
        "kind": kind,
        "prompt": prompt,
        "cmd": cmd,
        "app_id": app_id,
    }
    if color is not None:
        out["color"] = list(color)
    if children:
        out["children"] = children
    return out


# Canonical 11 Human Verbs (Ring 1) — ELI5 front door that expands into N rings & real Rolodex apps
DEFAULT_ACTIVITY_VERBS: List[Dict[str, Any]] = [
    {
        "id": "shop",
        "index": 1,
        "label": "Shop",
        "sub": "Compare · Track",
        "icon": "◈",
        "color": (0.20, 0.83, 0.60),
        "rolodex_apps": [
            _node("app_shop_browser", "AitherBrowser", "Browse & compare", "🌐", kind="app", app_id="aitherbrowser", cmd="~/.local/bin/awnix-open-browser"),
            _node("app_shop_notes", "AitherOne", "Wishlists & budgets", "◫", kind="app", app_id="aitherone", cmd="~/.local/bin/awnix-aitherone"),
        ],
        "children": [
            _node(
                "shop_compare",
                "Compare Deals",
                "Price + spec matrix",
                "⇄",
                kind="branch",
                children=[
                    _node("shop_compare_tech", "Tech & Gear", "Best value right now", "⚙", prompt="Compare top-rated tech gear deals and specs for what I'm researching"),
                    _node("shop_compare_home", "Home & Desk", "Ergonomics & setup", "⌂", prompt="Compare reliable desk and home hardware options with pros and cons"),
                    _node("shop_compare_local", "Nearby Pickup", "In-stock today", "◎", prompt="Find local pickup options and prices near me"),
                ],
            ),
            _node("shop_track", "Track Orders", "Shipments & returns", "▤", prompt="Check my recent order tracking emails and delivery ETAs"),
            _node("shop_wishlist", "Saved List", "Price-drop watch", "★", prompt="Review my saved wishlist and flag any price drops"),
            _node("shop_receipts", "Receipts", "Warranty & totals", "◫", prompt="Pull my recent purchase receipts and summarize spend"),
        ],
    },
    {
        "id": "create",
        "index": 2,
        "label": "Create",
        "sub": "Make · Edit",
        "icon": "✦",
        "color": (0.93, 0.29, 0.60),
        "rolodex_apps": [
            _node("app_create_artcraft", "ArtCraft", "Edit images directly", "✎", kind="app", app_id="image-studio", cmd="~/.local/bin/artcraft"),
            _node("app_create_iris", "Iris Studio", "Media & video forge", "◈", kind="app", app_id="media", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/studio?mode=media'"),
            _node("app_create_aitherone", "AitherOne", "Docs, slides & canvas", "◫", kind="app", app_id="aitherone", cmd="~/.local/bin/awnix-aitherone"),
            _node("app_create_awsh", "Code Forge", "Build with agents", ">_", kind="app", app_id="terminal", cmd="~/.local/bin/aither-tui"),
        ],
        "children": [
            _node(
                "create_image",
                "Make Image",
                "Draft → ArtCraft",
                "◩",
                kind="branch",
                children=[
                    _node("create_img_concept", "Concept Art", "Generate + refine", "✦", prompt="Generate a high-craft concept image, then offer to open it in ArtCraft"),
                    _node("create_img_diagram", "Diagram / UI", "Clean visual spec", "▦", prompt="Create a clean architecture diagram or UI mockup"),
                    _node("create_img_edit", "Open ArtCraft", "Human pixel edits", "✎", kind="app", app_id="image-studio", cmd="~/.local/bin/artcraft"),
                ],
            ),
            _node(
                "create_code",
                "Build Software",
                "Spec → local agent",
                ">_",
                kind="branch",
                children=[
                    _node("create_code_proto", "Quick Prototype", "Single-file MVP", "⚡", prompt="Scaffold a clean runnable prototype from my description"),
                    _node("create_code_ship", "Open awsh", "Full agent terminal", ">_", kind="app", app_id="terminal", cmd="~/.local/bin/aither-tui"),
                ],
            ),
            _node("create_doc", "Write Doc", "Brief, blog or deck", "◫", prompt="Draft a clear structured document in AitherOne"),
            _node("create_video", "Make Video", "Iris + voiceover", "▶", prompt="Plan and produce a short narrated video in Iris Studio"),
            _node("create_music", "Make Audio", "Sound & score", "♪", prompt="Compose an ambient track or sound effect in Eusyra"),
        ],
    },
    {
        "id": "research",
        "index": 3,
        "label": "Research",
        "sub": "Deep Dive · Cite",
        "icon": "◎",
        "color": (0.22, 0.74, 0.97),
        "rolodex_apps": [
            _node("app_res_lyra", "Deep Research", "Lyra cited dossiers", "◎", kind="app", app_id="deep-research", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=agents&tab=talk&agent=lyra'"),
            _node("app_res_kb", "Knowledge Base", "Local RAG & wiki", "▤", kind="app", app_id="kb", cmd="~/.local/bin/awnix-aitherone"),
            _node("app_res_browser", "AitherBrowser", "Live web inspect", "🌐", kind="app", app_id="aitherbrowser", cmd="~/.local/bin/awnix-open-browser"),
        ],
        "children": [
            _node(
                "res_deep",
                "Cited Brief",
                "Multi-source dossier",
                "◎",
                kind="branch",
                children=[
                    _node("res_deep_tech", "Tech / Papers", "arXiv + benchmarks", "◫", prompt="Run a cited technical deep dive with primary sources and arXiv links"),
                    _node("res_deep_market", "Market / Competitor", "Live landscape", "▤", prompt="Build an evidence-backed competitor and product comparison brief"),
                    _node("res_deep_verify", "Fact-Check Claim", "Adversarial matrix", "✓", prompt="Verify this claim against primary sources with confidence scores"),
                ],
            ),
            _node("res_memory", "Search My Brain", "Local RAG recall", "✦", prompt="Search my local notes, past sessions, and memory for what I already decided"),
            _node("res_summarize", "Explain ELI5", "Plain-English guide", "◈", prompt="Explain this topic simply first, then let me drill into technical depth"),
        ],
    },
    {
        "id": "news",
        "index": 4,
        "label": "News",
        "sub": "World · Wire",
        "icon": "◉",
        "color": (0.98, 0.44, 0.52),
        "rolodex_apps": [
            _node("app_news_sb", "ShadowBroker", "Live OSINT pulse", "◉", kind="app", app_id="shadowbroker", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=shadowbroker'"),
            _node("app_news_brief", "Briefing", "Executive digest", "◫", kind="app", app_id="briefing", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=briefing'"),
            _node("app_news_hera", "Hera Wire", "Newsroom agent", "✦", kind="app", app_id="agents", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=agents&tab=talk&agent=hera'"),
        ],
        "children": [
            _node("news_brief", "Today's Brief", "5-bullet signal", "◫", prompt="Give me a crisp 5-bullet world and tech briefing with zero fluff"),
            _node("news_ai", "AI & Hardware", "Models & silicon", "⚡", prompt="What actually shipped in AI, local models, and hardware in the last 24 hours?"),
            _node("news_world", "World Pulse", "ShadowBroker live", "◉", kind="app", app_id="shadowbroker", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=shadowbroker'"),
            _node("news_markets", "Markets Wire", "Macro & movers", "▤", prompt="Summarize today's major market moves and macro headlines"),
        ],
    },
    {
        "id": "watch",
        "index": 5,
        "label": "Watch",
        "sub": "Streams · Video",
        "icon": "▶",
        "color": (0.00, 0.90, 1.00),
        "rolodex_apps": [
            _node("app_watch_browser", "AitherBrowser", "Full web player", "🌐", kind="app", app_id="aitherbrowser", cmd="~/.local/bin/awnix-open-browser"),
            _node("app_watch_media", "Media Deck", "Local & fleet video", "▶", kind="app", app_id="media", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=media'"),
        ],
        "children": [
            _node(
                "watch_live",
                "Live Streams",
                "Space · Tech · Twitch",
                "◉",
                kind="branch",
                children=[
                    _node("watch_nasa", "NASA Launch Live", "Spaceflight stream", "✦", prompt="Find and open any live NASA or rocket launch stream right now"),
                    _node("watch_twitch", "Twitch Live", "Followed channels", "▶", prompt="Show live Twitch streams matching my interests"),
                    _node("watch_news_live", "Live News TV", "Multi-network", "◉", prompt="Pull up live news broadcasts I can switch between"),
                ],
            ),
            _node(
                "watch_creators",
                "Creator Feeds",
                "Latest from subs",
                "★",
                kind="branch",
                children=[
                    _node("watch_yt_today", "Today's Uploads", "Personalized feed", "▶", prompt="Check today's latest YouTube uploads from creators I follow"),
                    _node("watch_tech_talks", "Tech & Demos", "Deep builds", "⚙", prompt="Find the best new engineering demos and hardware teardowns this week"),
                ],
            ),
            _node("watch_top10", "Trending Top 10", "Movies & shows", "▤", prompt="Show what's trending in movies and shows tonight based on my taste"),
            _node("watch_anime", "Sci-Fi & Anime", "Continue watching", "◈", prompt="Pick up my sci-fi or anime watchlist right where I left off"),
        ],
    },
    {
        "id": "listen",
        "index": 6,
        "label": "Listen",
        "sub": "Audio · Voice",
        "icon": "♪",
        "color": (0.72, 0.56, 0.98),
        "rolodex_apps": [
            _node("app_listen_voice", "Voice Room", "Talk with Aither", "◉", kind="app", app_id="comms", cmd="~/.local/bin/awnix-mission-control"),
            _node("app_listen_read", "Read Aloud", "TTS screen reader", "♪", kind="cmd", cmd="~/.local/bin/awnix-read-aloud toggle"),
            _node("app_listen_sound", "Eusyra Sound", "Music & mixes", "♫", kind="app", app_id="media", cmd="~/.local/bin/awnix-open-app https://eusyra.aitherium.com"),
        ],
        "children": [
            _node("listen_focus", "Focus Mix", "Deep-work sound", "♪", prompt="Start a low-distraction focus soundscape for deep work"),
            _node("listen_brief", "Audio Briefing", "Speak today's brief", "◉", prompt="Read today's executive briefing aloud via Chatterbox voice"),
            _node("listen_podcasts", "Podcasts", "New episodes", "▤", prompt="Find new podcast episodes on AI, engineering, and systems"),
            _node("listen_read_screen", "Read Screen", "OCR + voice", "◎", kind="cmd", cmd="~/.local/bin/awnix-read-aloud toggle"),
        ],
    },
    {
        "id": "read",
        "index": 7,
        "label": "Read",
        "sub": "Docs · Mail · KB",
        "icon": "◫",
        "color": (0.29, 0.87, 0.50),
        "rolodex_apps": [
            _node("app_read_aitherone", "AitherOne", "Docs & knowledge", "◫", kind="app", app_id="aitherone", cmd="~/.local/bin/awnix-aitherone"),
            _node("app_read_mail", "AitherMail", "Sovereign inbox", "✉", kind="app", app_id="comms", cmd="~/.local/bin/awnix-proton-mail"),
            _node("app_read_docs", "Docs", "Manuals & specs", "▤", kind="app", app_id="docs", cmd="~/.local/bin/awnix-manual"),
        ],
        "children": [
            _node("read_inbox", "Triage Inbox", "Urgent mail first", "✉", prompt="Summarize my unread AitherMail inbox and highlight anything needing a reply"),
            _node("read_saved", "Saved Queue", "Articles & papers", "★", prompt="Show my saved reading list and summarize the top item"),
            _node("read_notes", "Recent Notes", "Scratchpad & docs", "◫", prompt="Open my most recent AitherOne notes and action items"),
            _node("read_manual", "AitherOS Guide", "Shortcuts & modes", "◈", kind="cmd", cmd="~/.local/bin/awnix-manual"),
        ],
    },
    {
        "id": "fix",
        "index": 8,
        "label": "Fix",
        "sub": "Debug · Repair",
        "icon": "⚙",
        "color": (0.96, 0.62, 0.04),
        "rolodex_apps": [
            _node("app_fix_awsh", "awsh Terminal", "Agent debugger", ">_", kind="app", app_id="terminal", cmd="~/.local/bin/aither-tui"),
            _node("app_fix_doctor", "System Doctor", "Health & diagnostics", "✓", kind="app", app_id="services", cmd="~/.local/bin/awnix-doctor"),
            _node("app_fix_artcraft", "ArtCraft", "Fix an image", "✎", kind="app", app_id="image-studio", cmd="~/.local/bin/artcraft"),
            _node("app_fix_ctrl", "Control Center", "Wi-Fi · Mesh · GPU", "⚙", kind="app", app_id="control", cmd="~/.local/bin/awnix-control-center"),
        ],
        "children": [
            _node(
                "fix_system",
                "Fix This Box",
                "Audio · Net · GPU",
                "⚙",
                kind="branch",
                children=[
                    _node("fix_sys_doctor", "Run Doctor", "Full live checks", "✓", kind="cmd", cmd="~/.local/bin/awnix-doctor"),
                    _node("fix_sys_net", "Wi-Fi & Mesh", "Reconnect cleanly", "◉", kind="cmd", cmd="~/.local/bin/awnix-control-center"),
                    _node("fix_sys_gpu", "GPU & Models", "VRAM & local router", "⚡", prompt="Check local GPU memory, active models, and fix any stalled inference service"),
                ],
            ),
            _node("fix_code", "Debug Code", "Failing tests & diffs", ">_", prompt="Inspect the failing test or error in my active repo and propose a verified fix"),
            _node("fix_screen", "Fix What's On Screen", "Vision inspect", "◎", kind="cmd", cmd="~/.local/bin/awnix-agent-do"),
            _node("fix_picture", "Fix a Picture", "Open in ArtCraft", "✎", kind="app", app_id="image-studio", cmd="~/.local/bin/artcraft"),
        ],
    },
    {
        "id": "locate",
        "index": 9,
        "label": "Locate",
        "sub": "Files · Devices",
        "icon": "⌖",
        "color": (0.38, 0.72, 1.00),
        "rolodex_apps": [
            _node("app_loc_files", "Strata Files", "Local & mesh files", "▤", kind="app", app_id="my-files", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=my-files'"),
            _node("app_loc_palette", "Quick Search", "Files · Clips · Apps", "⌕", kind="cmd", cmd="~/.local/bin/awnix-palette"),
            _node("app_loc_mesh", "AitherMesh", "Fleet & laptops", "◉", kind="app", app_id="netmon", cmd="~/.local/bin/awnix-control-center"),
        ],
        "children": [
            _node("loc_files", "Find a File", "Local + Strata", "▤", kind="cmd", cmd="~/.local/bin/awnix-palette --files"),
            _node("loc_clip", "Clipboard History", "Recent copies", "◫", kind="cmd", cmd="~/.local/bin/awnix-clipboard"),
            _node("loc_mesh", "Fleet Nodes", "Spark · 5090 · Laptops", "◉", prompt="Show live status and latency for all my AitherMesh devices"),
            _node("loc_place", "Places & Maps", "Nearby & routes", "⌖", prompt="Help me locate a place, address, or route"),
        ],
    },
    {
        "id": "social",
        "index": 10,
        "label": "Social",
        "sub": "Chat · Crew",
        "icon": "◌",
        "color": (0.55, 0.45, 0.98),
        "rolodex_apps": [
            _node("app_soc_chat", "AitherChat", "DMs & rooms", "✦", kind="app", app_id="dm", cmd="~/.local/bin/awnix-open-app https://app.aitherium.com/workspace/chats"),
            _node("app_soc_relay", "Relay Commons", "Live channels", "◉", kind="app", app_id="relay", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=relay'"),
            _node("app_soc_comms", "Comms Hub", "Unified threads", "◌", kind="app", app_id="comms", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=comms'"),
        ],
        "children": [
            _node("soc_dms", "Unread Messages", "Catch up fast", "◌", prompt="Summarize my unread messages across AitherChat and Relay"),
            _node("soc_draft", "Draft a Post", "Clean plain text", "✎", prompt="Help me draft a sharp social post or reply with zero fluff"),
            _node("soc_decisions", "Decision Cards", "Pending approvals", "✓", kind="app", app_id="decisions", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=decisions'"),
            _node("soc_crew", "Ping Agent Crew", "Atlas · Demi · Lyra", "✦", prompt="Check what my agent crew is currently working on and summarize blockers"),
        ],
    },
    {
        "id": "finance",
        "index": 11,
        "label": "Finance",
        "sub": "Budget · Tax",
        "icon": "◇",
        "color": (0.98, 0.80, 0.18),
        "rolodex_apps": [
            _node("app_fin_tax", "Tax Desk", "1040 & deductions", "◫", kind="app", app_id="tax-desk", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=tax-desk'"),
            _node("app_fin_aitherone", "Sheets", "Budgets & models", "▦", kind="app", app_id="aitherone", cmd="~/.local/bin/awnix-aitherone"),
        ],
        "children": [
            _node("fin_spend", "Spend Snapshot", "This month's burn", "◇", prompt="Summarize my recent spending, subscriptions, and any anomalies"),
            _node("fin_bills", "Upcoming Bills", "Due this week", "▤", prompt="List upcoming bills, renewals, and invoices due soon"),
            _node("fin_tax", "Tax Prep", "Deductions & docs", "◫", kind="app", app_id="tax-desk", cmd="~/.local/bin/awnix-open-app 'https://app.aitherium.com/solo?app=tax-desk'"),
            _node("fin_compute", "Compute Spend", "$0 local vs cloud", "⚡", prompt="Show my local vs cloud AI spend and verify sovereign $0 routing is active"),
        ],
    },
]


def _deep_copy_nodes(nodes: Sequence[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return json.loads(json.dumps(list(nodes)))


def _filter_tree_for_tenant(nodes: List[Dict[str, Any]], customer_tenant: bool) -> List[Dict[str, Any]]:
    if not customer_tenant:
        return nodes
    out: List[Dict[str, Any]] = []
    for n in nodes:
        if _is_internal_game_node(n):
            continue
        item = dict(n)
        if isinstance(item.get("children"), list):
            item["children"] = _filter_tree_for_tenant(item["children"], True)
        if isinstance(item.get("rolodex_apps"), list):
            item["rolodex_apps"] = _filter_tree_for_tenant(item["rolodex_apps"], True)
        out.append(item)
    return out


def load_activity_tasks(home: Optional[Path] = None) -> List[Dict[str, Any]]:
    p = activity_tasks_path(home)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, list):
            return [t for t in data if isinstance(t, dict) and not t.get("done")]
        if isinstance(data, dict) and isinstance(data.get("tasks"), list):
            return [t for t in data["tasks"] if isinstance(t, dict) and not t.get("done")]
    except Exception:
        pass
    return []


def add_activity_task(
    title: str,
    verb_id: str = "fix",
    *,
    due: str = "",
    home: Optional[Path] = None,
) -> Dict[str, Any]:
    clean = " ".join(title.strip().split())
    if not clean:
        raise ValueError("Task title cannot be empty")
    p = activity_tasks_path(home)
    p.parent.mkdir(parents=True, exist_ok=True)
    existing: List[Dict[str, Any]] = []
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(raw, dict) and isinstance(raw.get("tasks"), list):
                existing = raw["tasks"]
            elif isinstance(raw, list):
                existing = raw
        except Exception:
            existing = []
    task = {
        "id": f"task_{int(time.time() * 1000)}",
        "title": clean,
        "verb": verb_id.strip().lower() or "fix",
        "due": due.strip(),
        "done": False,
        "created_at": time.time(),
    }
    existing.insert(0, task)
    p.write_text(json.dumps({"version": SCHEMA_VERSION, "tasks": existing[:100]}, indent=2), encoding="utf-8")
    return task


def complete_activity_task(task_id: str, *, home: Optional[Path] = None) -> bool:
    p = activity_tasks_path(home)
    if not p.is_file():
        return False
    try:
        raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        tasks = raw.get("tasks", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
        changed = False
        for t in tasks:
            if isinstance(t, dict) and str(t.get("id")) == task_id:
                t["done"] = True
                t["completed_at"] = time.time()
                changed = True
        if changed:
            p.write_text(json.dumps({"version": SCHEMA_VERSION, "tasks": tasks[:100]}, indent=2), encoding="utf-8")
        return changed
    except Exception:
        return False


def load_activity_history(home: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    p = activity_history_path(home)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def record_activity_use(node_id: str, label: str, verb_id: str = "", *, home: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    hist = load_activity_history(home)
    key = str(node_id or "").strip()
    if not key:
        return hist
    cur = hist.get(key) or {"count": 0, "score": 0.0}
    cur["count"] = int(cur.get("count") or 0) + 1
    cur["score"] = round(float(cur.get("score") or 0.0) * 0.88 + 1.0, 4)
    cur["label"] = label
    if verb_id:
        cur["verb"] = verb_id
    cur["last_used"] = time.time()
    hist[key] = cur
    p = activity_history_path(home)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(hist, indent=2), encoding="utf-8")
    except Exception:
        pass
    return hist


def load_activity_tree(
    *,
    home: Optional[Path] = None,
    customer_tenant: Optional[bool] = None,
    include_tasks: bool = True,
) -> List[Dict[str, Any]]:
    """Load canonical 11-verb tree merged with user overrides, local tasks, and habit ranking."""
    is_cust = is_customer_tenant(home) if customer_tenant is None else bool(customer_tenant)
    tree = _deep_copy_nodes(DEFAULT_ACTIVITY_VERBS)

    # Merge optional user override file (~/.config/awnix/activity-rings.json)
    cfg_p = activity_config_path(home)
    if cfg_p.is_file():
        try:
            override = json.loads(cfg_p.read_text(encoding="utf-8", errors="replace"))
            if isinstance(override, dict) and isinstance(override.get("verbs"), list) and override["verbs"]:
                tree = _deep_copy_nodes(override["verbs"])
            elif isinstance(override, dict) and isinstance(override.get("custom_children"), dict):
                by_id = {str(v.get("id")): v for v in tree}
                for vid, extra in override["custom_children"].items():
                    if vid in by_id and isinstance(extra, list):
                        by_id[vid].setdefault("children", [])
                        existing_ids = {str(c.get("id")) for c in by_id[vid]["children"]}
                        for item in extra:
                            if isinstance(item, dict) and str(item.get("id") or "") not in existing_ids:
                                by_id[vid]["children"].insert(0, item)
        except Exception:
            pass

    # Inject live user tasks into matching verbs so tasks orbit right beside suggestions
    if include_tasks:
        tasks = load_activity_tasks(home)
        by_id = {str(v.get("id")): v for v in tree}
        for t in tasks[:20]:
            vid = str(t.get("verb") or "fix").lower()
            target = by_id.get(vid) or by_id.get("fix")
            if target is None:
                continue
            target.setdefault("children", [])
            t_node = _node(
                str(t.get("id") or "task"),
                str(t.get("title") or "Task")[:28],
                f"Task · {t.get('due')}" if t.get("due") else "Pinned task",
                "✓",
                kind="task",
                prompt=f"Help me complete my task: {t.get('title')}",
            )
            target["children"].insert(0, t_node)

    # Rank children lightly by local habit score while preserving stable order on ties
    hist = load_activity_history(home)
    if hist:
        for verb in tree:
            kids = verb.get("children")
            if isinstance(kids, list) and len(kids) > 1:
                kids.sort(
                    key=lambda c: float((hist.get(str(c.get("id") or "")) or {}).get("score") or 0.0),
                    reverse=True,
                )

    return _filter_tree_for_tenant(tree, is_cust)


def resolve_node_command(node: Dict[str, Any], verb_id: str = "") -> str:
    """Resolve the executable shell command for any leaf/app/task/prompt node."""
    cmd = str(node.get("cmd") or "").strip()
    if cmd:
        return cmd
    prompt = str(node.get("prompt") or "").strip()
    if prompt:
        return build_prompt_cmd(verb_id or str(node.get("id") or "aither"), prompt)
    label = str(node.get("label") or "").strip()
    return build_prompt_cmd(verb_id or "aither", label)


def rgb_tuple_to_hex(col: Sequence[float]) -> str:
    try:
        r = max(0, min(255, int(round(float(col[0]) * 255))))
        g = max(0, min(255, int(round(float(col[1]) * 255))))
        b = max(0, min(255, int(round(float(col[2]) * 255))))
        return f"#{r:02X}{g:02X}{b:02X}"
    except Exception:
        return "#00E5FF"


@dataclass
class ActivityRingNavigator:
    """Telescoping N-ring state machine shared across radial, hotbar, and tests.

    At depth 0:
      - ring1_nodes = all 11 verbs
      - focused_index = active verb index (0..10)
      - ring2_nodes = focused verb's children + real-app drill-down petals
    When you dive() into a branch node (depth >= 1):
      - selected branch telescopes into center_node (breadcrumb updates: Watch › Live Streams)
      - ring1_nodes = center_node's children (arbitrary depth N!)
      - ring2_nodes = focused ring1 node's children (if any) or its parent verb's real-app handoffs
    """

    verbs: List[Dict[str, Any]] = field(default_factory=lambda: load_activity_tree())
    path: List[str] = field(default_factory=list)
    focused_index: int = 0
    deck_mode_index: int = 0  # 0=suggestions, 1=tasks, 2=apps
    home: Optional[Path] = None

    def _find_by_id(self, nodes: Sequence[Dict[str, Any]], node_id: str) -> Optional[Dict[str, Any]]:
        want = node_id.strip().lower()
        for n in nodes:
            if str(n.get("id") or "").lower() == want or str(n.get("label") or "").lower() == want:
                return n
        return None

    def active_verb(self) -> Optional[Dict[str, Any]]:
        if not self.verbs:
            return None
        if self.path:
            v = self._find_by_id(self.verbs, self.path[0])
            if v is not None:
                return v
        idx = max(0, min(len(self.verbs) - 1, self.focused_index))
        return self.verbs[idx]

    def breadcrumb_nodes(self) -> List[Dict[str, Any]]:
        """Walk self.path from root verbs down to the current telescoped center node."""
        trail: List[Dict[str, Any]] = []
        pool: Sequence[Dict[str, Any]] = self.verbs
        for seg in self.path:
            found = self._find_by_id(pool, seg)
            if found is None:
                break
            trail.append(found)
            pool = found.get("children") or []
        return trail

    def depth(self) -> int:
        return len(self.breadcrumb_nodes())

    def center_node(self) -> Optional[Dict[str, Any]]:
        trail = self.breadcrumb_nodes()
        return trail[-1] if trail else None

    def breadcrumb_text(self) -> str:
        trail = self.breadcrumb_nodes()
        if not trail:
            v = self.active_verb()
            return str(v.get("label") or "ACTIVITY") if v else "ACTIVITY"
        return " › ".join(str(n.get("label") or n.get("id")) for n in trail)

    def ring1_nodes(self) -> List[Dict[str, Any]]:
        center = self.center_node()
        if center is None:
            return list(self.verbs)
        kids = list(center.get("children") or [])
        # At depth 1 (inside a verb), also append its real-app Rolodex handoffs so they're reachable on the ring
        if self.depth() == 1:
            verb = self.active_verb() or {}
            existing_ids = {str(k.get("id")) for k in kids}
            for app in verb.get("rolodex_apps") or []:
                if str(app.get("id")) not in existing_ids:
                    kids.append(app)
        return kids

    def focused_node(self) -> Optional[Dict[str, Any]]:
        r1 = self.ring1_nodes()
        if not r1:
            return None
        self.focused_index = max(0, min(len(r1) - 1, self.focused_index))
        return r1[self.focused_index]

    def ring2_nodes(self) -> List[Dict[str, Any]]:
        """Outer bloom ring for the currently focused Ring-1 node."""
        foc = self.focused_node()
        if foc is None:
            return []
        kids = list(foc.get("children") or [])
        if self.depth() == 0:
            # Show verb's suggestions + up to 2 direct "Open in Real App" drill-down petals
            apps = list(foc.get("rolodex_apps") or [])[:2]
            return kids[:6] + apps
        if kids:
            return kids[:8]
        # Leaf focused at depth >= 1: bloom quick follow-up refinements + verb's real apps
        verb = self.active_verb() or {}
        apps = list(verb.get("rolodex_apps") or [])[:3]
        return apps

    def select_index(self, idx: int) -> Optional[Dict[str, Any]]:
        r1 = self.ring1_nodes()
        if not r1:
            return None
        self.focused_index = idx % len(r1)
        return r1[self.focused_index]

    def rotate(self, delta: int) -> Optional[Dict[str, Any]]:
        r1 = self.ring1_nodes()
        if not r1:
            return None
        self.focused_index = (self.focused_index + delta) % len(r1)
        return r1[self.focused_index]

    def focus_verb(self, verb_id: str) -> bool:
        self.path = []
        want = verb_id.strip().lower()
        for i, v in enumerate(self.verbs):
            if str(v.get("id") or "").lower() == want or str(v.get("label") or "").lower() == want:
                self.focused_index = i
                return True
        return False

    def dive(self, node_id: Optional[str] = None) -> Tuple[str, Optional[Dict[str, Any]]]:
        """Telescope deeper into a branch node, or return ('execute', node) for a leaf."""
        target = self._find_by_id(self.ring1_nodes(), node_id) if node_id else self.focused_node()
        if target is None:
            # Also check Ring 2 (direct click on an outer bloom petal!)
            if node_id:
                target = self._find_by_id(self.ring2_nodes(), node_id)
                if target is not None:
                    # First ensure the focused ring1 node is pushed if it owns target
                    foc = self.focused_node()
                    if foc is not None and foc.get("children"):
                        self.path.append(str(foc["id"]))
        if target is None:
            return ("noop", None)
        if target.get("children"):
            self.path.append(str(target["id"]))
            self.focused_index = 0
            return ("dived", target)
        return ("execute", target)

    def pop(self) -> bool:
        if not self.path:
            return False
        popped_id = self.path.pop()
        r1 = self.ring1_nodes()
        self.focused_index = 0
        for i, n in enumerate(r1):
            if str(n.get("id") or "") == popped_id:
                self.focused_index = i
                break
        return True

    def deck_mode(self) -> str:
        return DECK_MODES[self.deck_mode_index % len(DECK_MODES)]

    def flip_deck(self, delta: int = 1) -> str:
        self.deck_mode_index = (self.deck_mode_index + delta) % len(DECK_MODES)
        return self.deck_mode()

    def active_accent_hex(self) -> str:
        v = self.active_verb() or {}
        return rgb_tuple_to_hex(v.get("color") or (0.0, 0.90, 1.0))

    def build_deck_slots(self, deck_mode: Optional[str] = None) -> List[Dict[str, Any]]:
        """Build 10 adaptive F1–F10 slots for awnix-mmo-hotbar."""
        mode = (deck_mode or self.deck_mode()).lower()
        if mode not in DECK_MODES:
            mode = "suggestions"
        verb = self.active_verb() or {}
        verb_id = str(verb.get("id") or "watch")
        accent = self.active_accent_hex()

        items: List[Dict[str, Any]] = []
        if mode == "suggestions":
            # At depth 0, surface the focused verb's Ring-2 live suggestions directly on F1–F8!
            pool = self.ring2_nodes() if self.depth() == 0 else self.ring1_nodes()
            for n in pool[:8]:
                is_branch = bool(n.get("children"))
                items.append(
                    {
                        "action": "dive" if is_branch else "exec",
                        "node_id": str(n.get("id") or ""),
                        "icon": str(n.get("icon") or "✦"),
                        "label": str(n.get("label") or "")[:11],
                        "active": is_branch,
                        "color": rgb_tuple_to_hex(n["color"]) if n.get("color") else accent,
                        "desc": f"{n.get('label', '')} — {n.get('hint', '')}",
                        "cmd": "" if is_branch else resolve_node_command(n, verb_id),
                        "verb": verb_id,
                    }
                )
        elif mode == "tasks":
            all_tasks = load_activity_tasks(self.home)
            matching = [t for t in all_tasks if str(t.get("verb") or "").lower() == verb_id]
            others = [t for t in all_tasks if str(t.get("verb") or "").lower() != verb_id]
            for t in (matching + others)[:7]:
                items.append(
                    {
                        "action": "exec",
                        "node_id": str(t.get("id") or ""),
                        "icon": "✓",
                        "label": str(t.get("title") or "Task")[:11],
                        "active": str(t.get("verb") or "").lower() == verb_id,
                        "color": "#34D399" if str(t.get("verb") or "").lower() == verb_id else "#CBD5E1",
                        "desc": f"[{str(t.get('verb') or 'task').upper()}] {t.get('title', '')}",
                        "cmd": build_prompt_cmd(str(t.get("verb") or verb_id), f"Help me complete task: {t.get('title', '')}"),
                        "verb": str(t.get("verb") or verb_id),
                    }
                )
            items.append(
                {
                    "action": "exec",
                    "node_id": "add_task",
                    "icon": "+",
                    "label": "Add Task",
                    "active": False,
                    "color": "#00E5FF",
                    "desc": f"Capture a quick task under {verb.get('label', 'Activity')}",
                    "cmd": build_prompt_cmd(verb_id, f"Create a quick task under {verb.get('label', 'Activity')}"),
                    "verb": verb_id,
                }
            )
        else:  # apps — real Rolodex human-intervention handoffs
            apps = list(verb.get("rolodex_apps") or [])
            for a in apps[:8]:
                items.append(
                    {
                        "action": "exec",
                        "node_id": str(a.get("id") or ""),
                        "icon": str(a.get("icon") or "◈"),
                        "label": str(a.get("label") or "")[:11],
                        "active": True,
                        "color": accent,
                        "desc": f"Open real app: {a.get('label', '')} — {a.get('hint', '')}",
                        "cmd": resolve_node_command(a, verb_id),
                        "verb": verb_id,
                    }
                )

        # Pad up to 8 content slots cleanly
        while len(items) < 8:
            items.append(
                {
                    "action": "noop",
                    "node_id": "",
                    "icon": "·",
                    "label": "—",
                    "active": False,
                    "color": "#475569",
                    "desc": "Empty slot",
                    "cmd": "",
                    "verb": verb_id,
                }
            )

        # Slot 9 (F9): Pop Ring / Flip Deck
        if self.depth() > 0:
            items.append(
                {
                    "action": "pop",
                    "node_id": "_pop",
                    "icon": "↩",
                    "label": "Back Ring",
                    "active": False,
                    "color": "#FBBF24",
                    "desc": "Pop back one ring (Backspace)",
                    "cmd": "",
                    "verb": verb_id,
                }
            )
        else:
            next_deck = DECK_MODES[(self.deck_mode_index + 1) % len(DECK_MODES)]
            items.append(
                {
                    "action": "flip_deck",
                    "node_id": "_flip",
                    "icon": "⇅",
                    "label": f"→ {DECK_LABELS[next_deck]}",
                    "active": False,
                    "color": "#94A3B8",
                    "desc": f"Flip vertical Activity deck to {DECK_LABELS[next_deck]}",
                    "cmd": "",
                    "verb": verb_id,
                }
            )

        # Slot 10 (F10): Ask Aither Voice / Exit Activity
        items.append(
            {
                "action": "voice",
                "node_id": "_voice",
                "icon": "◉",
                "label": "Ask Voice",
                "active": True,
                "color": "#00E5FF",
                "desc": f"Speak to Aither in {verb.get('label', 'Activity')} context",
                "cmd": "~/.local/bin/awnix-dictate toggle",
                "verb": verb_id,
            }
        )
        return items[:10]

    def export_state(self, *, active: bool = True) -> Dict[str, Any]:
        verb = self.active_verb() or {}
        return {
            "active": bool(active),
            "verb": str(verb.get("id") or "watch"),
            "verb_label": str(verb.get("label") or "Watch"),
            "breadcrumb": self.breadcrumb_text(),
            "path": list(self.path),
            "depth": self.depth(),
            "focused_index": self.focused_index,
            "deck_mode": self.deck_mode(),
            "deck_index": self.deck_mode_index % len(DECK_MODES),
            "deck_count": len(DECK_MODES),
            "accent": self.active_accent_hex(),
            "slots": self.build_deck_slots(),
            "updated_at": time.time(),
        }


def write_activity_state(state: Dict[str, Any], *, rt_dir: Optional[Path] = None) -> Path:
    p = activity_state_path(rt_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2), encoding="utf-8")
    tmp.replace(p)
    return p


def read_activity_state(*, rt_dir: Optional[Path] = None) -> Dict[str, Any]:
    p = activity_state_path(rt_dir)
    if not p.is_file():
        return {"active": False}
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"active": False}


def notify_hotbar_activity(
    state: Dict[str, Any],
    *,
    sock_path: Optional[Path] = None,
    timeout: float = 0.25,
) -> bool:
    """Push live Activity ring state to awnix-mmo-hotbar over its Unix socket (<2ms)."""
    sp = sock_path or (runtime_dir() / "awnix-mmo-hotbar.sock")
    if not sp.exists():
        return False
    payload = {"action": "activity_update", **state}
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    try:
        sock.settimeout(timeout)
        sock.connect(str(sp))
        sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        resp = sock.recv(1024)
        return b'"ok": true' in resp or b'"ok":true' in resp
    except OSError:
        return False
    finally:
        try:
            sock.close()
        except OSError:
            pass
