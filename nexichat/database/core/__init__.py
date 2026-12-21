"""NexiDB v2.0 — 3-Tier Database Structure Framework (Tiers, Schema Catalog, Repositories, Router)."""

from nexichat.database.core.repository import (
    BaseRepository,
    ChatRepository,
    CloneStatsRepository,
    ReactionRepository,
    RepositoryRegistry,
    SudoerRepository,
    UserRepository,
    repositories,
)
from nexichat.database.core.router import (
    DatabaseTierRouter,
    db_router,
    format_db_framework_report,
    get_database_framework_snapshot,
)
from nexichat.database.core.schema import EntitySchema, SchemaRegistry, schema_registry
from nexichat.database.core.tiers import (
    BaseTierAdapter,
    MongoRamHotTierAdapter,
    SqliteColdTierAdapter,
    StorageTier,
    TelegramCloudTierAdapter,
)

__all__ = [
    "BaseRepository",
    "BaseTierAdapter",
    "ChatRepository",
    "CloneStatsRepository",
    "DatabaseTierRouter",
    "EntitySchema",
    "MongoRamHotTierAdapter",
    "ReactionRepository",
    "RepositoryRegistry",
    "SchemaRegistry",
    "SqliteColdTierAdapter",
    "StorageTier",
    "SudoerRepository",
    "TelegramCloudTierAdapter",
    "UserRepository",
    "db_router",
    "format_db_framework_report",
    "get_database_framework_snapshot",
    "repositories",
    "schema_registry",
]
