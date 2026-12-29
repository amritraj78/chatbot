"""Single canonical Koyeb-safe SQLite PRAGMA configurator & WAL optimizer."""

from __future__ import annotations

import sqlite3
from typing import Tuple

from nexichat.platform.koyeb_profile import get_active_profile


def build_standard_pragmas(*, foreign_keys: bool = True) -> Tuple[str, ...]:
    """Return consistent WAL/low-RAM SQLite PRAGMAs tuned for the active hosting profile."""
    prof = get_active_profile()
    stmts = [
        "PRAGMA busy_timeout=5000",
        "PRAGMA journal_mode=WAL",
        "PRAGMA synchronous=NORMAL",
        "PRAGMA temp_store=MEMORY",
        f"PRAGMA cache_size=-{int(prof.sqlite_cache_size_kb)}",
        f"PRAGMA mmap_size={int(prof.sqlite_mmap_size)}",
        "PRAGMA auto_vacuum=INCREMENTAL",
    ]
    if foreign_keys:
        stmts.append("PRAGMA foreign_keys=ON")
    return tuple(stmts)


def apply_koyeb_sqlite_pragmas(conn: sqlite3.Connection, *, foreign_keys: bool = True) -> None:
    """Apply consistent Koyeb-safe WAL, timeout, low-RAM cache, and mmap=0 PRAGMAs."""
    for stmt in build_standard_pragmas(foreign_keys=foreign_keys):
        try:
            conn.execute(stmt)
        except Exception:
            pass


def checkpoint_and_optimize_sqlite(
    conn: sqlite3.Connection,
    *,
    is_disk: bool = False,
    vacuum_pages: int = 200,
) -> bool:
    """Run PRAGMA optimize plus safe WAL truncate & incremental vacuum on disk DBs."""
    try:
        conn.execute("PRAGMA optimize")
        if is_disk:
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            if vacuum_pages > 0:
                conn.execute(f"PRAGMA incremental_vacuum({int(vacuum_pages)})")
        return True
    except Exception:
        return False
