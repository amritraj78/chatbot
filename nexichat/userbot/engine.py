"""NexiUserbot v2.0 — Unified Multi-Platform Userbot Framework Engine & /userbotframework Dashboard."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from nexichat.userbot.adapters import (
    BaseUserbotAdapter,
    InstagramUserbotAdapter,
    TelegramUserbotAdapter,
)
from nexichat.userbot.pipeline import userbot_pipeline
from nexichat.userbot.policy import default_userbot_policy


class UserbotFrameworkEngine:
    """Single clean façade uniting Telegram + Instagram userbots, 4-stage DM pipeline, and safety policies."""

    VERSION: str = "2.0.0"

    def __init__(self) -> None:
        self.policy = default_userbot_policy
        self.pipeline = userbot_pipeline
        self.telegram = TelegramUserbotAdapter()
        self.instagram = InstagramUserbotAdapter()
        self._adapters: List[BaseUserbotAdapter] = [self.telegram, self.instagram]
        self._heals_run: int = 0
        self._last_heal_ts: float = 0.0

    def get_unified_status(self) -> Dict[str, Any]:
        tg = self.telegram.probe_status()
        ig = self.instagram.probe_status()
        humanizer_stats: Dict[str, Any] = {}
        catchup_stats: Dict[str, Any] = {}
        try:
            from nexichat.ai.userbot_humanizer import get_userbot_humanizer_stats

            humanizer_stats = dict(get_userbot_humanizer_stats() or {})
        except Exception:
            pass
        try:
            from nexichat.mplugin.chat.chatbot import get_userbot_catchup_snapshot

            catchup_stats = dict(get_userbot_catchup_snapshot() or {})
        except Exception:
            pass

        healthy_platforms = sum(1 for st in (tg, ig) if st.get("healthy"))
        grade = "A+" if healthy_platforms == 2 else ("A" if healthy_platforms == 1 else "B")
        return {
            "name": "NexiUserbot Multi-Platform Framework",
            "version": self.VERSION,
            "platforms_total": 2,
            "platforms_healthy": healthy_platforms,
            "telegram": tg,
            "instagram": ig,
            "policy": self.policy.to_dict(),
            "pipeline": self.pipeline.get_stats(),
            "humanizer": humanizer_stats,
            "catchup": catchup_stats,
            "heals_run": self._heals_run,
            "grade": grade,
        }

    def run_userbot_self_heal(self) -> Dict[str, Any]:
        results = [adapter.self_heal() for adapter in self._adapters]
        self._heals_run += 1
        self._last_heal_ts = time.time()
        return {
            "heals_run": self._heals_run,
            "results": results,
            "timestamp": self._last_heal_ts,
        }


userbot_engine = UserbotFrameworkEngine()


def get_userbot_framework_snapshot() -> Dict[str, Any]:
    return userbot_engine.get_unified_status()


def format_userbot_framework_report() -> str:
    """Format a clean Telegram Markdown dashboard for /userbotframework."""
    snap = userbot_engine.get_unified_status()
    tg = snap["telegram"]
    ig = snap["instagram"]
    pol = snap["policy"]
    pipe = snap["pipeline"]
    cu = snap.get("catchup") or {}
    ig_state = "PAUSED (Challenge)" if ig.get("challenge_paused") else ("LIVE" if ig.get("running") else "IDLE")
    return (
        f"👤 **NEXIUSERBOT v{snap['version']} — MULTI-PLATFORM USERBOT FRAMEWORK** 👤\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✦ **Telegram Userbots:** `{tg.get('active_accounts', 0)} Live` | Stale: `{tg.get('stale_accounts', 0)}` | "
        f"Shield Paused: `{tg.get('paused_shields', 0)}`\n"
        f"✦ **Unread DM Catchup:** Pending `{cu.get('pending_remaining', 0)}` | Replied `{cu.get('total_replied', 0)}` | Resumed `{cu.get('owner_resumed_total', 0)}`\n"
        f"✦ **Instagram Userbot:** `{ig_state}` | Configured: `{'YES' if ig.get('configured') else 'NO'}`\n"
        f"✦ **4-Stage DM Pipeline:** `{pipe['processed_total']} processed` | `{pipe['quarantined_skips']} blocked`\n"
        f"✦ **Safety Invariants:** Markup=`{'SAFE (None)' if not pol['reply_markup_allowed'] else 'UNSAFE'}` | "
        f"Owner Continuity=`{'ON (No Mute)' if not pol['owner_manual_reply_mutes_userbot'] else 'MUTED'}`\n"
        f"✦ **Userbot Heals Run:** `{snap['heals_run']}` | Grade: **`{snap['grade']}`**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 _Unified Telegram + Instagram Userbot Adapters, 4-Stage Humanizer Pipeline & Anti-Ban Policy Guard._"
    )
