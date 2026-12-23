"""SQLite-Backed Persistent Pending Message Batch & Processed Update Store (Part 6.7 & Part 14)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Sequence

from nexichat.database import cold_store
from nexichat.database.cold_store import _lock

logger = logging.getLogger(__name__)

_SCHEMA_SQL = (
    """
    CREATE TABLE IF NOT EXISTS pending_message_batches (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conv_key TEXT NOT NULL,
        bot_id TEXT NOT NULL,
        chat_id TEXT NOT NULL,
        sender_id TEXT NOT NULL DEFAULT '',
        message_id INTEGER NOT NULL,
        text TEXT NOT NULL DEFAULT '',
        caption TEXT NOT NULL DEFAULT '',
        reply_to_id INTEGER NOT NULL DEFAULT 0,
        media_type TEXT NOT NULL DEFAULT 'text',
        ts REAL NOT NULL,
        seq_order INTEGER NOT NULL DEFAULT 0,
        UNIQUE(conv_key, message_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_pmb_conv_seq ON pending_message_batches(conv_key, seq_order, id)",
    """
    CREATE TABLE IF NOT EXISTS processed_message_ids (
        conv_key TEXT NOT NULL,
        message_id INTEGER NOT NULL,
        processed_at REAL NOT NULL,
        PRIMARY KEY (conv_key, message_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_pmid_ts ON processed_message_ids(processed_at)",
)


class PendingMessageStore:
    """Crash-safe SQLite store sharing cold_store's single WAL connection for Koyeb 512 MB efficiency."""

    def __init__(self, db_path: Optional[str] = None) -> None:
        self._schema_conn_id: int = 0
        if db_path is not None:
            cold_store.set_cold_db_path(db_path)

    def _ensure_tables(self, conn: Any) -> None:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='pending_message_batches'"
        ).fetchone()
        if row is not None:
            return
        for stmt in _SCHEMA_SQL:
            conn.execute(stmt)
        conn.commit()

    def close(self) -> None:
        self._schema_conn_id = 0
        cold_store.close_cold_store()

    def set_path(self, db_path: Optional[str]) -> None:
        self._schema_conn_id = 0
        cold_store.set_cold_db_path(db_path)

    def is_processed(self, conv_key: str, message_id: int) -> bool:
        if not message_id:
            return False
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT 1 FROM processed_message_ids WHERE conv_key = ? AND message_id = ?",
                    (str(conv_key), int(message_id)),
                ).fetchone()
                return row is not None
            except Exception:
                return False

    def enqueue(
        self,
        *,
        conv_key: str,
        bot_id: Any,
        chat_id: Any,
        sender_id: Any = "",
        message_id: int,
        text: str = "",
        caption: str = "",
        reply_to_id: int = 0,
        media_type: str = "text",
        ts: Optional[float] = None,
        seq_order: int = 0,
    ) -> bool:
        """Persist a pending incoming message; returns False if duplicate or already processed."""
        mid = int(message_id or 0)
        ck = str(conv_key)
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if mid > 0:
                    seen = conn.execute(
                        "SELECT 1 FROM processed_message_ids WHERE conv_key = ? AND message_id = ?",
                        (ck, mid),
                    ).fetchone()
                    if seen is not None:
                        return False
                cur = conn.execute(
                    """
                    INSERT OR IGNORE INTO pending_message_batches
                    (conv_key, bot_id, chat_id, sender_id, message_id, text, caption, reply_to_id, media_type, ts, seq_order)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        ck,
                        str(bot_id or "0"),
                        str(chat_id),
                        str(sender_id or ""),
                        mid,
                        str(text or "")[:2000],
                        str(caption or "")[:1000],
                        int(reply_to_id or 0),
                        str(media_type or "text")[:32],
                        now,
                        int(seq_order),
                    ),
                )
                conn.commit()
                return cur.rowcount > 0 or mid == 0
            except Exception as exc:
                logger.debug("pending_message_store enqueue notice: %s", exc)
                return True

    def update_text(self, conv_key: str, message_id: int, new_text: str) -> bool:
        if not message_id:
            return False
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                cur = conn.execute(
                    "UPDATE pending_message_batches SET text = ? WHERE conv_key = ? AND message_id = ?",
                    (str(new_text or "")[:2000], str(conv_key), int(message_id)),
                )
                conn.commit()
                return cur.rowcount > 0
            except Exception:
                return False

    def remove_messages(self, conv_key: str, message_ids: Optional[Sequence[int]] = None) -> int:
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if not message_ids:
                    cur = conn.execute("DELETE FROM pending_message_batches WHERE conv_key = ?", (str(conv_key),))
                else:
                    mids = [int(m) for m in message_ids if isinstance(m, int)]
                    if not mids:
                        return 0
                    ph = ",".join("?" for _ in mids)
                    cur = conn.execute(
                        f"DELETE FROM pending_message_batches WHERE conv_key = ? AND message_id IN ({ph})",
                        (str(conv_key), *mids),
                    )
                conn.commit()
                return int(cur.rowcount or 0)
            except Exception:
                return 0

    def mark_processed(self, conv_key: str, message_ids: Sequence[int]) -> int:
        """Atomically record processed IDs and delete them from the pending table."""
        mids = [int(m) for m in message_ids if isinstance(m, int) and m > 0]
        if not mids:
            return 0
        ck = str(conv_key)
        now = time.time()
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.executemany(
                    "INSERT OR REPLACE INTO processed_message_ids (conv_key, message_id, processed_at) VALUES (?, ?, ?)",
                    [(ck, m, now) for m in mids],
                )
                ph = ",".join("?" for _ in mids)
                conn.execute(
                    f"DELETE FROM pending_message_batches WHERE conv_key = ? AND message_id IN ({ph})",
                    (ck, *mids),
                )
                conn.execute("DELETE FROM processed_message_ids WHERE processed_at < ?", (now - 7 * 86400,))
                conn.commit()
                return len(mids)
            except Exception as exc:
                logger.debug("pending_message_store mark_processed notice: %s", exc)
                return 0

    def prune_stale(self, *, max_age_seconds: float = 300.0, now: Optional[float] = None) -> int:
        """Delete stale pending rows older than max_age_seconds and already-processed duplicates."""
        cutoff = float(now if now is not None else time.time()) - max(5.0, float(max_age_seconds))
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                c1 = conn.execute("DELETE FROM pending_message_batches WHERE ts < ?", (cutoff,))
                c2 = conn.execute(
                    """
                    DELETE FROM pending_message_batches
                    WHERE EXISTS (
                        SELECT 1 FROM processed_message_ids p
                        WHERE p.conv_key = pending_message_batches.conv_key
                          AND p.message_id = pending_message_batches.message_id
                    )
                    """
                )
                conn.commit()
                return int(c1.rowcount or 0) + int(c2.rowcount or 0)
            except Exception as exc:
                logger.debug("pending_message_store prune_stale notice: %s", exc)
                return 0

    def recover_unprocessed_batches(
        self,
        *,
        limit: int = 500,
        max_age_seconds: Optional[float] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Load bounded, deduplicated, non-stale unprocessed pending bursts grouped by conv_key."""
        out: Dict[str, List[Dict[str, Any]]] = {}
        cap = max(1, min(2000, int(limit)))
        now = time.time()
        age_cap = float(max_age_seconds) if max_age_seconds is not None else 300.0
        cutoff = now - max(5.0, age_cap)
        seen_keys: set = set()
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                # TTL prune stale rows & already-processed duplicates first
                conn.execute("DELETE FROM pending_message_batches WHERE ts < ?", (cutoff,))
                conn.execute(
                    """
                    DELETE FROM pending_message_batches
                    WHERE EXISTS (
                        SELECT 1 FROM processed_message_ids p
                        WHERE p.conv_key = pending_message_batches.conv_key
                          AND p.message_id = pending_message_batches.message_id
                    )
                    """
                )
                conn.commit()
                rows = conn.execute(
                    """
                    SELECT conv_key, bot_id, chat_id, sender_id, message_id, text, caption, reply_to_id, media_type, ts, seq_order
                    FROM pending_message_batches
                    WHERE ts >= ?
                    ORDER BY conv_key ASC, seq_order ASC, id ASC
                    LIMIT ?
                    """,
                    (cutoff, cap),
                ).fetchall()
                for r in rows:
                    dedup_key = (str(r[0]), int(r[4]))
                    if int(r[4]) > 0 and dedup_key in seen_keys:
                        continue
                    seen_keys.add(dedup_key)
                    out.setdefault(r[0], []).append({
                        "conv_key": r[0],
                        "bot_id": r[1],
                        "chat_id": r[2],
                        "sender_id": r[3],
                        "message_id": int(r[4]),
                        "text": r[5],
                        "caption": r[6],
                        "reply_to_id": int(r[7]),
                        "media_type": r[8],
                        "ts": float(r[9]),
                        "seq_order": int(r[10]),
                    })
            except Exception as exc:
                logger.debug("pending_message_store recover notice: %s", exc)
        return out


pending_message_store = PendingMessageStore()
