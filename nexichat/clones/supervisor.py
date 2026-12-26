"""NexiClones v2.0 — Fleet Lifecycle Supervisor, Anti-Ban Shield Bridge & /cloneframework Dashboard."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict

from nexichat.clones.models import CloneKind, default_fleet_policy
from nexichat.clones.registry import clone_fleet_registry

logger = logging.getLogger("nexichat.clones.supervisor")


class CloneFleetSupervisor:
    """Unified orchestrator bridging CloneFleetRegistry, CloneBrain, UserbotShield & UserbotEvolution."""

    VERSION: str = "2.0.0"

    def __init__(self) -> None:
        self.policy = default_fleet_policy
        self.registry = clone_fleet_registry
        self._heals_run: int = 0
        self._last_heal_ts: float = 0.0

    def run_fleet_health_audit(self) -> Dict[str, Any]:
        """Collect lightweight unified health across Bot Clones, ID Userbots, and Anti-Ban Shields."""
        fleet = self.registry.get_fleet_snapshot()
        paused_shields = 0
        brain_tracked = 0
        try:
            from nexichat.healing.userbot_shield import userbot_shield

            st = userbot_shield.get_stats() or {}
            paused_shields = len(st.get("paused_clones") or {})
        except Exception as ex:
            logger.debug("Userbot shield audit notice: %s", ex)

        try:
            from nexichat.healing.clone_brain import clone_brain

            if hasattr(clone_brain, "get_fleet_report"):
                rep = clone_brain.get_fleet_report() or {}
                brain_tracked = int(rep.get("tracked_clones", 0) or 0)
            elif hasattr(clone_brain, "get_stats"):
                brain_stats = clone_brain.get_stats() or {}
                brain_tracked = len(brain_stats) if isinstance(brain_stats, dict) else 0
        except Exception as ex:
            logger.debug("CloneBrain audit notice: %s", ex)

        isolated = int(fleet.get("isolated", 0))
        grade = "A+" if isolated == 0 and paused_shields == 0 else ("A" if isolated == 0 else "B")
        return {
            "name": "NexiClones Fleet Framework",
            "version": self.VERSION,
            "fleet": fleet,
            "paused_shields": paused_shields,
            "clone_brain_tracked": brain_tracked,
            "heals_run": self._heals_run,
            "grade": grade,
        }

    def run_fleet_self_heal(self) -> Dict[str, Any]:
        """Run safe synchronous fleet self-heal: sync live dicts + auto-resume expired userbot shields."""
        fleet_sync = self.registry.sync_from_live_dicts()
        userbot_heal: Dict[str, Any] = {"resumed_shields": 0}
        try:
            from nexichat.healing.watchdog import heal_userbots_fleet

            userbot_heal = heal_userbots_fleet()
        except Exception as ex:
            logger.debug("Fleet self-heal userbot notice: %s", ex)

        clone_brain_heal: Dict[str, Any] = {"skipped": True}
        try:
            from nexichat.healing.clone_brain import clone_brain

            if clone_brain.is_auto_evolve_enabled():
                clone_brain_heal = clone_brain.run_fleet_autonomous_self_heal() or {}
        except Exception as ex:
            logger.debug("Fleet self-heal clone_brain notice: %s", ex)

        self._heals_run += 1
        self._last_heal_ts = time.time()
        return {
            "heals_run": self._heals_run,
            "fleet_sync": fleet_sync,
            "userbot_heal": userbot_heal,
            "clone_brain_heal": clone_brain_heal,
            "timestamp": self._last_heal_ts,
        }

    def can_attach_reply_markup(self, kind: CloneKind) -> bool:
        return self.policy.can_attach_reply_markup(kind)


clone_supervisor = CloneFleetSupervisor()


def get_clone_framework_snapshot() -> Dict[str, Any]:
    return clone_supervisor.run_fleet_health_audit()


def format_clone_framework_report() -> str:
    """Format a clean Telegram Markdown dashboard for /cloneframework."""
    snap = clone_supervisor.run_fleet_health_audit()
    fl = snap["fleet"]
    wb = fl["worker_budget"]
    return (
        f"🤖 **NEXICLONES v{snap['version']} — CLONE & USERBOT FLEET FRAMEWORK** 🤖\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✦ **Bot Clones:** `{fl['bot_clones_live']} Live` / `{fl['bot_clones_tracked']} Tracked` "
        f"(Workers: `{wb['bot']}`)\n"
        f"✦ **ID Userbots:** `{fl['userbots_live']} Live` / `{fl['userbots_tracked']} Tracked` "
        f"(Workers: `{wb['userbot']}`)\n"
        f"✦ **Isolated / Revoked:** `{fl['isolated']}` | **Paused Anti-Ban Shields:** `{snap['paused_shields']}`\n"
        f"✦ **Userbot Markup Guard:** `{'SAFE (None)' if not fl['userbot_reply_markup_allowed'] else 'UNSAFE'}`\n"
        f"✦ **Fleet Heals Run:** `{snap['heals_run']}` | Grade: **`{snap['grade']}`**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 _Unified Bot + Userbot Fleet Registry, Anti-Ban Shield Bridge & Koyeb 0.1 vCPU Worker Policy._"
    )
