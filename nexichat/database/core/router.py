"""NexiDB v2.0 — 3-Tier Database Failover Router, Unified Health & Self-Heal Façade."""

from __future__ import annotations

import time
from typing import Any, Dict, List

from nexichat.database.core.repository import repositories
from nexichat.database.core.schema import schema_registry
from nexichat.database.core.tiers import (
    BaseTierAdapter,
    MongoRamHotTierAdapter,
    SqliteColdTierAdapter,
    TelegramCloudTierAdapter,
)


class DatabaseTierRouter:
    """Orchestrates health probes, self-healing, and unified telemetry across all 3 DB tiers."""

    VERSION: str = "2.0.0"

    def __init__(self) -> None:
        self.tier1 = TelegramCloudTierAdapter()
        self.tier2 = SqliteColdTierAdapter()
        self.tier3 = MongoRamHotTierAdapter()
        self._adapters: List[BaseTierAdapter] = [self.tier1, self.tier2, self.tier3]
        self._heals_run: int = 0
        self._last_heal_ts: float = 0.0

    def get_unified_health(self) -> Dict[str, Any]:
        """Collect lightweight health across Tier 1 (Telegram Cloud), Tier 2 (SQLite), Tier 3 (Mongo/RAM)."""
        probes = [adapter.probe_health() for adapter in self._adapters]
        healthy_count = sum(1 for p in probes if p.get("healthy"))
        db_evo_grade = "A+"
        try:
            from nexichat.healing.db_evolution import get_db_evolution_stats

            st = get_db_evolution_stats() or {}
            db_evo_grade = str(st.get("db_grade", "A+"))
        except Exception:
            pass

        shard_snap: Dict[str, Any] = {}
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router

            shard_snap = mongo_shard_router.get_snapshot() or {}
        except Exception:
            shard_snap = {}

        overall_grade = db_evo_grade if healthy_count == len(probes) else ("A" if healthy_count >= 2 else "B")
        return {
            "name": "NexiDB 3-Tier Framework",
            "version": self.VERSION,
            "tiers_total": len(probes),
            "tiers_healthy": healthy_count,
            "tiers": probes,
            "schemas": schema_registry.get_snapshot(),
            "repositories": repositories.get_snapshot(),
            "sharding": shard_snap,
            "heals_run": self._heals_run,
            "grade": overall_grade,
        }

    def run_full_db_heal(self) -> Dict[str, Any]:
        """Execute safe self-heal across all 3 tiers cleanly."""
        results = [adapter.self_heal() for adapter in self._adapters]
        self._heals_run += 1
        self._last_heal_ts = time.time()
        return {
            "heals_run": self._heals_run,
            "results": results,
            "timestamp": self._last_heal_ts,
        }


db_router = DatabaseTierRouter()


def get_database_framework_snapshot() -> Dict[str, Any]:
    return db_router.get_unified_health()


def format_db_framework_report() -> str:
    """Format a clean Telegram Markdown dashboard for /dbframework."""
    snap = db_router.get_unified_health()
    t1, t2, t3 = snap["tiers"][0], snap["tiers"][1], snap["tiers"][2]
    sc = snap["schemas"]
    rp = snap["repositories"]
    t1_icon = "✅" if t1.get("healthy") else "⚠️"
    t2_icon = "✅" if t2.get("healthy") else "⚠️"
    t3_icon = "✅" if t3.get("healthy") else "⚠️"
    sh = snap.get("sharding") or {}
    sh_line = (
        f"✦ **Mongo Shards:** `{sh.get('live_connected_shards', 1)}/{sh.get('total_shards', 1)}` active (`{sh.get('strategy', 'single')}`)\n"
        if sh
        else ""
    )
    return (
        f"🗄️ **NEXIDB v{snap['version']} — 3-TIER DATABASE FRAMEWORK** 🗄️\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"✦ **Tier 1 (Telegram Cloud):** {t1_icon} Retry Queue: `{t1.get('retry_queue', 0)}` | "
        f"FloodWait: `{'YES' if t1.get('floodwait_active') else 'NO'}`\n"
        f"✦ **Tier 2 (SQLite Cold):** {t2_icon} FTS5: `{'ON' if t2.get('fts5_enabled') else 'OFF'}`\n"
        f"✦ **Tier 3 (Hot Cache):** {t3_icon} Mode: `{str(t3.get('mode', 'in_memory')).upper()}`\n"
        f"{sh_line}"
        f"✦ **Schema Catalog:** `{sc['total_schemas']} entities` (`v{sc['version']}`)\n"
        f"✦ **Repositories:** `{rp['total_repositories']}` (`{', '.join(rp['repositories'])}`)\n"
        f"✦ **DB Heals Run:** `{snap['heals_run']}` | Grade: **`{snap['grade']}`**\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"💡 _3-Tier Persistence: Telegram Cloud Primary → SQLite FTS5 Cold → Sharded Mongo/RAM Hot Cache._"
    )
