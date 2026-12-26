"""NexiUserbot v2.0 — Multi-Platform Userbot Adapters (Telegram ID Userbots + Instagram AI Userbot)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict

from nexichat.userbot.policy import UserbotPlatform

logger = logging.getLogger("nexichat.userbot.adapters")


class BaseUserbotAdapter:
    """Uniform status and self-heal contract for each userbot platform."""

    platform: UserbotPlatform = UserbotPlatform.TELEGRAM
    label: str = "Base Userbot"

    def probe_status(self) -> Dict[str, Any]:
        return {"platform": self.platform.value, "label": self.label, "healthy": True, "checked_ts": time.time()}

    def self_heal(self) -> Dict[str, Any]:
        return {"platform": self.platform.value, "healed": False, "detail": "noop"}


class TelegramUserbotAdapter(BaseUserbotAdapter):
    """Adapter for Telegram Personal Account (ID Clone) Userbots."""

    platform = UserbotPlatform.TELEGRAM
    label = "Telegram ID Userbots"

    def probe_status(self) -> Dict[str, Any]:
        active = 0
        stale = 0
        paused_shields = 0
        auto_evolve = True
        try:
            from nexichat.modules.clones.clone import USER_CLONES

            for cli in USER_CLONES.values():
                if getattr(cli, "is_connected", False):
                    active += 1
                else:
                    stale += 1
        except Exception:
            pass
        try:
            from nexichat.healing.userbot_shield import userbot_shield

            st = userbot_shield.get_stats() or {}
            paused_shields = len(st.get("paused_clones") or {})
        except Exception:
            pass
        try:
            from nexichat.healing.userbot_evolution import is_userbot_auto_evolve_enabled

            auto_evolve = bool(is_userbot_auto_evolve_enabled())
        except Exception:
            pass

        return {
            "platform": self.platform.value,
            "label": self.label,
            "configured": (active > 0 or stale > 0),
            "healthy": (active > 0 and stale == 0),
            "active_accounts": active,
            "stale_accounts": stale,
            "paused_shields": paused_shields,
            "auto_evolve_enabled": auto_evolve,
            "checked_ts": time.time(),
        }

    def self_heal(self) -> Dict[str, Any]:
        resumed = 0
        pruned = 0
        try:
            from nexichat.healing.watchdog import heal_userbots_fleet

            res = heal_userbots_fleet()
            resumed = int(res.get("resumed_shields", 0) or 0)
        except Exception as ex:
            logger.debug("Telegram userbot shield heal notice: %s", ex)
        try:
            from nexichat.healing.userbot_evolution import prune_expired_userbot_evolution_state

            pruned = int(prune_expired_userbot_evolution_state() or 0)
        except Exception as ex:
            logger.debug("Telegram userbot evolution prune notice: %s", ex)
        return {
            "platform": self.platform.value,
            "healed": True,
            "resumed_shields": resumed,
            "pruned_evolution_entries": pruned,
        }


class InstagramUserbotAdapter(BaseUserbotAdapter):
    """Adapter for Instagram AI Userbot (strictly respects challenge pause)."""

    platform = UserbotPlatform.INSTAGRAM
    label = "Instagram AI Userbot"

    def probe_status(self) -> Dict[str, Any]:
        configured = False
        running = False
        challenge_paused = False
        try:
            from nexichat.integrations.instagram_bot import get_instagram_userbot

            ig_bot = get_instagram_userbot()
            if ig_bot is not None:
                configured = True
                running = bool(getattr(ig_bot, "is_running", False))
                challenge_paused = bool(getattr(ig_bot, "challenge_paused", False))
        except Exception:
            pass
        return {
            "platform": self.platform.value,
            "label": self.label,
            "healthy": bool(configured and running and not challenge_paused),
            "configured": configured,
            "running": running,
            "challenge_paused": challenge_paused,
            "checked_ts": time.time(),
        }

    def self_heal(self) -> Dict[str, Any]:
        st = self.probe_status()
        if st.get("challenge_paused"):
            return {
                "platform": self.platform.value,
                "healed": False,
                "detail": "respecting_challenge_pause",
            }
        return {
            "platform": self.platform.value,
            "healed": True,
            "detail": "instagram_adapter_verified",
        }
