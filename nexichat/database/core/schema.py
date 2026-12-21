"""NexiDB v2.0 — Declarative Schema & Retention Catalog across all 3 Storage Tiers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from nexichat.database.core.tiers import StorageTier


@dataclass(frozen=True)
class EntitySchema:
    """Declarative specification for a database table, collection, or cloud vault entity."""

    name: str
    primary_tier: StorageTier
    backup_tiers: tuple[StorageTier, ...] = ()
    primary_key: str = "id"
    ttl_days: Optional[int] = None
    indexed_fields: tuple[str, ...] = field(default_factory=tuple)
    description: str = ""


class SchemaRegistry:
    """Central catalog of all database schemas, tier ownership, and retention policies."""

    SCHEMA_VERSION: str = "2.0.0"

    def __init__(self) -> None:
        self._schemas: Dict[str, EntitySchema] = {}
        self._register_defaults()

    def _register_defaults(self) -> None:
        defaults = (
            EntitySchema(
                name="users",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="user_id",
                indexed_fields=("user_id",),
                description="Served Telegram user IDs & basic metadata.",
            ),
            EntitySchema(
                name="chats",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="chat_id",
                indexed_fields=("chat_id",),
                description="Served Telegram groups/channels & chat settings.",
            ),
            EntitySchema(
                name="sudoers",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="user_id",
                indexed_fields=("user_id",),
                description="Authorized Sudo user IDs.",
            ),
            EntitySchema(
                name="reactions",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="chat_id",
                indexed_fields=("chat_id",),
                description="Per-chat custom reaction emoji lists & toggles.",
            ),
            EntitySchema(
                name="clonestats",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="bot_id",
                indexed_fields=("bot_id", "owner_id"),
                description="Cloned bot & ID userbot fleet telemetry.",
            ),
            EntitySchema(
                name="chatbot_replies",
                primary_tier=StorageTier.TIER2_SQLITE_COLD,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD, StorageTier.TIER3_MONGO_RAM_HOT),
                primary_key="word",
                indexed_fields=("word", "text"),
                description="FTS5-indexed learned conversational reply pairs.",
            ),
            EntitySchema(
                name="timeline_14d",
                primary_tier=StorageTier.TIER2_SQLITE_COLD,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="entity_id",
                ttl_days=14,
                indexed_fields=("scope", "entity_id", "ts"),
                description="Rolling 14-day conversational timeline memory.",
            ),
            EntitySchema(
                name="quarantine_replies",
                primary_tier=StorageTier.TIER2_SQLITE_COLD,
                primary_key="id",
                indexed_fields=("trigger_norm", "hits"),
                description="Unverified learned replies awaiting 2-hit quality promotion.",
            ),
            EntitySchema(
                name="telegram_master_index",
                primary_tier=StorageTier.TIER1_TELEGRAM_CLOUD,
                backup_tiers=(StorageTier.TIER2_SQLITE_COLD,),
                primary_key="msg_id",
                description="Pinned Telegram Cloud Master Index mapping pointers to vaults.",
            ),
            EntitySchema(
                name="self_learning_vault",
                primary_tier=StorageTier.TIER1_TELEGRAM_CLOUD,
                backup_tiers=(StorageTier.TIER2_SQLITE_COLD,),
                primary_key="checksum",
                description="Checksum-verified Telegram Cloud Self-Learning Vault.",
            ),
            EntitySchema(
                name="dm_history",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD, StorageTier.TIER2_SQLITE_COLD),
                primary_key="user_id",
                ttl_days=14,
                indexed_fields=("user_id", "bot_id"),
                description="Sharded (user_id % N) 14-day DM conversation history.",
            ),
            EntitySchema(
                name="user_vivid_memory",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD, StorageTier.TIER2_SQLITE_COLD),
                primary_key="user_id",
                ttl_days=14,
                indexed_fields=("user_id", "bot_id"),
                description="Sharded (user_id % N) 14-day relationship & mood profile.",
            ),
            EntitySchema(
                name="user_graph",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="user_id",
                indexed_fields=("user_id",),
                description="3-Level Pyramid Memory & UserGraph record (16 Telegram buckets).",
            ),
            EntitySchema(
                name="qa_cache",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER2_SQLITE_COLD, StorageTier.TIER1_TELEGRAM_CLOUD),
                primary_key="q",
                indexed_fields=("q", "q_norm"),
                description="High-accuracy learned Question->Answer collective memory.",
            ),
            EntitySchema(
                name="chatai",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER2_SQLITE_COLD, StorageTier.TIER1_TELEGRAM_CLOUD),
                primary_key="word",
                indexed_fields=("word", "word_norm"),
                description="Weighted conversational trigger->reply collective pool.",
            ),
            EntitySchema(
                name="tg_archive",
                primary_tier=StorageTier.TIER1_TELEGRAM_CLOUD,
                backup_tiers=(StorageTier.TIER3_MONGO_RAM_HOT,),
                primary_key="user_id",
                indexed_fields=("user_id", "bot_id"),
                description="Sharded Telegram archive message pointer cache.",
            ),
            EntitySchema(
                name="business_connections",
                primary_tier=StorageTier.TIER3_MONGO_RAM_HOT,
                backup_tiers=(StorageTier.TIER1_TELEGRAM_CLOUD,),
                primary_key="connection_id",
                indexed_fields=("connection_id", "user_id"),
                description="Telegram Business Secretary Mode connection & prompt settings.",
            ),
        )
        for item in defaults:
            self._schemas[item.name] = item

    def register(self, schema: EntitySchema) -> EntitySchema:
        self._schemas[schema.name] = schema
        return schema

    def get(self, name: str) -> Optional[EntitySchema]:
        return self._schemas.get(str(name).strip().lower())

    def list_schemas(self, *, tier: Optional[StorageTier] = None) -> List[EntitySchema]:
        items = list(self._schemas.values())
        if tier is not None:
            items = [s for s in items if s.primary_tier == tier]
        return sorted(items, key=lambda s: (s.primary_tier.value, s.name))

    def get_snapshot(self) -> Dict[str, Any]:
        by_tier: Dict[str, int] = {}
        for s in self._schemas.values():
            by_tier[s.primary_tier.value] = by_tier.get(s.primary_tier.value, 0) + 1
        return {
            "version": self.SCHEMA_VERSION,
            "total_schemas": len(self._schemas),
            "by_tier": by_tier,
            "names": sorted(self._schemas.keys()),
        }


schema_registry = SchemaRegistry()
