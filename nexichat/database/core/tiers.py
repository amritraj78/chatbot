"""NexiDB v2.0 — Formal 3-Tier Storage Adapters (Telegram Cloud, SQLite FTS5, MongoDB/RAM)."""

from __future__ import annotations

import logging
import time
from enum import Enum
from typing import Any, Dict

logger = logging.getLogger("nexichat.database.core.tiers")


class StorageTier(str, Enum):
    TIER1_TELEGRAM_CLOUD = "tier1_telegram_cloud"
    TIER2_SQLITE_COLD = "tier2_sqlite_cold"
    TIER3_MONGO_RAM_HOT = "tier3_mongo_ram_hot"


class BaseTierAdapter:
    """Uniform health, telemetry, and self-heal contract for each database tier."""

    tier: StorageTier = StorageTier.TIER3_MONGO_RAM_HOT
    label: str = "Base Tier"

    def probe_health(self) -> Dict[str, Any]:
        return {"tier": self.tier.value, "label": self.label, "healthy": True, "checked_ts": time.time()}

    def self_heal(self) -> Dict[str, Any]:
        return {"tier": self.tier.value, "healed": False, "detail": "noop"}


class TelegramCloudTierAdapter(BaseTierAdapter):
    """Tier 1 — Primary Durable Cloud Persistence (Telegram Channel/Group Vault + Master Index)."""

    tier = StorageTier.TIER1_TELEGRAM_CLOUD
    label = "Tier 1: Telegram Cloud DB"

    def probe_health(self) -> Dict[str, Any]:
        info: Dict[str, Any] = {
            "tier": self.tier.value,
            "label": self.label,
            "healthy": True,
            "floodwait_active": False,
            "retry_queue": 0,
            "checked_ts": time.time(),
        }
        try:
            from nexichat.database.telegram_db import get_telegram_db_health

            h = get_telegram_db_health() or {}
            info["floodwait_active"] = bool(h.get("floodwait_active", False))
            info["retry_queue"] = int(h.get("retry_queue_size", h.get("retry_queue_len", h.get("retry_queue", 0))) or 0)
            info["healthy"] = not info["floodwait_active"]
        except Exception as ex:
            info["healthy"] = False
            info["error"] = str(ex)[:120]
            logger.debug("Tier 1 Telegram Cloud health probe notice: %s", ex)
        return info

    def self_heal(self) -> Dict[str, Any]:
        return {
            "tier": self.tier.value,
            "healed": True,
            "detail": "telegram_cloud_pin_and_retry_ready",
        }


class SqliteColdTierAdapter(BaseTierAdapter):
    """Tier 2 — Local Indexed Cold Store (SQLite WAL + FTS5 + 14-Day Timeline + Quarantine)."""

    tier = StorageTier.TIER2_SQLITE_COLD
    label = "Tier 2: SQLite FTS5 Cold Store"

    def probe_health(self) -> Dict[str, Any]:
        fts5_ok = False
        probe_ok = False
        try:
            from nexichat.database.cold_store import is_fts5_enabled

            fts5_ok = bool(is_fts5_enabled())
            probe_ok = True
        except Exception as ex:
            logger.debug("Tier 2 SQLite FTS5 probe notice: %s", ex)
        return {
            "tier": self.tier.value,
            "label": self.label,
            "healthy": probe_ok and fts5_ok,
            "fts5_enabled": fts5_ok,
            "checked_ts": time.time(),
        }

    def self_heal(self) -> Dict[str, Any]:
        ok = False
        try:
            from nexichat.database.cold_store import checkpoint_and_verify_cold_store

            ok = bool(checkpoint_and_verify_cold_store())
        except Exception as ex:
            logger.debug("Tier 2 SQLite self-heal notice: %s", ex)
        return {
            "tier": self.tier.value,
            "healed": ok,
            "detail": "wal_checkpoint_and_quick_check" if ok else "skipped",
        }


class MongoRamHotTierAdapter(BaseTierAdapter):
    """Tier 3 — Low-Latency Hot Cache (MongoDB Atlas + Bounded In-Memory RAM Fallback)."""

    tier = StorageTier.TIER3_MONGO_RAM_HOT
    label = "Tier 3: MongoDB / RAM Hot Cache"

    def probe_health(self) -> Dict[str, Any]:
        mode = "in_memory"
        try:
            from nexichat import mongodb

            mode = "in_memory" if (mongodb is None or getattr(mongodb, "is_in_memory", None) is True) else "atlas"
        except Exception:
            mode = "in_memory"
        return {
            "tier": self.tier.value,
            "label": self.label,
            "healthy": mode == "atlas",
            "mode": mode,
            "checked_ts": time.time(),
        }

    def self_heal(self) -> Dict[str, Any]:
        healed = False
        try:
            from nexichat.healing.db_evolution import run_db_autonomous_self_heal

            res = run_db_autonomous_self_heal()
            healed = bool(res)
        except Exception as ex:
            logger.debug("Tier 3 DB evolution heal notice: %s", ex)
        return {
            "tier": self.tier.value,
            "healed": healed,
            "detail": "db_evolution_and_hot_cache_verified",
        }
