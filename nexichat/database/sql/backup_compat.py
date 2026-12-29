"""Read-only compatibility inspector for existing SQLite databases and legacy backups.

Never mutates or deletes real user data; verifies legacy schema readability across upgrades.
"""

from __future__ import annotations

import sqlite3
from typing import Any, Dict, List, Set

LEGACY_CORE_TABLES: tuple[str, ...] = (
    "cold_timeline",
    "cold_qa",
    "cold_replies",
    "cold_evolution_meta",
    "user_stop_cooldowns",
    "abuse_boundary_state",
)


def list_sqlite_tables(conn: sqlite3.Connection) -> Set[str]:
    """Return set of existing table names without modifying the database."""
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' LIMIT 500"
        ).fetchall()
        return {str(r[0]) for r in rows if r and r[0]}
    except Exception:
        return set()


def inspect_sqlite_backup_compatibility(conn: sqlite3.Connection) -> Dict[str, Any]:
    """Verify a live or backup SQLite DB is readable and report legacy table presence."""
    tables = list_sqlite_tables(conn)
    present: List[str] = sorted(t for t in LEGACY_CORE_TABLES if t in tables)
    missing: List[str] = sorted(t for t in LEGACY_CORE_TABLES if t not in tables)
    quick_ok = False
    quick_msg = ""
    try:
        row = conn.execute("PRAGMA quick_check").fetchone()
        quick_msg = str(row[0]) if row else ""
        quick_ok = quick_msg.lower() == "ok"
    except Exception as exc:
        quick_msg = type(exc).__name__
    schema_version = 0
    if "schema_migrations" in tables:
        try:
            row = conn.execute(
                "SELECT MAX(version) FROM schema_migrations"
            ).fetchone()
            schema_version = int(row[0] or 0) if row else 0
        except Exception:
            schema_version = 0
    return {
        "ok": quick_ok,
        "quick_check": quick_msg,
        "table_count": len(tables),
        "schema_version": schema_version,
        "legacy_tables_present": present,
        "legacy_tables_missing": missing,
    }
