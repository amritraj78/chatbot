"""Canonical SQLite connection PRAGMA, checkpoint, and legacy-backup compatibility helpers."""

from nexichat.database.sql.backup_compat import (
    LEGACY_CORE_TABLES,
    inspect_sqlite_backup_compatibility,
    list_sqlite_tables,
)
from nexichat.database.sql.pragmas import (
    apply_koyeb_sqlite_pragmas,
    build_standard_pragmas,
    checkpoint_and_optimize_sqlite,
)

__all__ = [
    "LEGACY_CORE_TABLES",
    "apply_koyeb_sqlite_pragmas",
    "build_standard_pragmas",
    "checkpoint_and_optimize_sqlite",
    "inspect_sqlite_backup_compatibility",
    "list_sqlite_tables",
]
