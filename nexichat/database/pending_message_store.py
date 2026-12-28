"""SQLite-Backed Persistent Pending Message Batch & Processed Update Store (Part 6.7 & Part 14)."""

from __future__ import annotations

import logging
import time
from typing import Any, Dict, List, Optional, Sequence

from nexichat.database import cold_store
from nexichat.database.cold_store import _lock

logger = logging.getLogger(__name__)
_SYNTHETIC_MID_SEQ: int = 0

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
        self._schema_conn_ref: Any = None
        if db_path is not None:
            cold_store.set_cold_db_path(db_path)

    def _ensure_tables(self, conn: Any) -> None:
        import weakref
        cur_ref = self._schema_conn_ref
        if cur_ref is not None and cur_ref() is conn:
            return
        for stmt in _SCHEMA_SQL:
            conn.execute(stmt)
        conn.commit()
        try:
            self._schema_conn_ref = weakref.ref(conn)
        except TypeError:
            self._schema_conn_ref = None

    def delete_user_pending_batches(self, user_id: int, *, bot_id: Optional[Any] = None) -> int:
        """Delete queued DM pending_message_batches for a forgotten user (bot-scoped when bot_id given) (9r(5,6))."""
        uid = int(user_id or 0)
        if not uid:
            return 0
        # Build matching conv_key patterns: main uses 'dm:{uid}' / '0:{uid}' / 'main:{uid}', clone uses '{bid}:{uid}' / 'dm:{bid}:{uid}'
        is_global = bot_id is None or bot_id == "all"
        bid_str = "" if is_global else ("0" if bot_id in ("", 0, "0", "main") else str(bot_id))
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if is_global:
                    cur = conn.execute(
                        "DELETE FROM pending_message_batches WHERE conv_key = ? OR conv_key LIKE ? OR conv_key LIKE ?",
                        (str(uid), f"%:{uid}", f"dm:{uid}:%"),
                    )
                elif bid_str == "0":
                    cur = conn.execute(
                        "DELETE FROM pending_message_batches WHERE conv_key IN (?, ?, ?, ?)",
                        (str(uid), f"dm:{uid}", f"0:{uid}", f"main:{uid}"),
                    )
                else:
                    cur = conn.execute(
                        "DELETE FROM pending_message_batches WHERE conv_key IN (?, ?, ?)",
                        (f"{bid_str}:{uid}", f"dm:{bid_str}:{uid}", f"clone:{bid_str}:{uid}"),
                    )
                conn.commit()
                return int(cur.rowcount or 0)
            except Exception as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                logger.debug("pending_message_store delete_user_pending_batches notice: %s", exc)
                return 0

    def close(self) -> None:
        self._schema_conn_ref = None
        cold_store.close_cold_store()

    def set_path(self, db_path: Optional[str]) -> None:
        self._schema_conn_ref = None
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
        global _SYNTHETIC_MID_SEQ
        mid = int(message_id or 0)
        ck = str(conv_key)
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if mid <= 0:
                    _SYNTHETIC_MID_SEQ += 1
                    mid = -(int(now * 1000) * 10000 + (_SYNTHETIC_MID_SEQ % 10000))
                else:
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
                return cur.rowcount > 0
            except Exception as exc:
                conn_obj = locals().get("conn")
                if conn_obj is not None:
                    try:
                        conn_obj.rollback()
                    except Exception:
                        pass
                logger.debug("pending_message_store enqueue notice: %s", exc)
                return False

    def update_text(self, conv_key: str, message_id: int, new_text: str) -> bool:
        if not message_id:
            return False
        with _lock:
            conn = None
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
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                return False

    def remove_messages(self, conv_key: str, message_ids: Optional[Sequence[int]] = None) -> int:
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if not message_ids:
                    cur = conn.execute("DELETE FROM pending_message_batches WHERE conv_key = ?", (str(conv_key),))
                    deleted = int(cur.rowcount or 0)
                else:
                    mids = [int(m) for m in message_ids if isinstance(m, int)]
                    if not mids:
                        return 0
                    deleted = 0
                    for i in range(0, len(mids), 500):
                        chunk = mids[i : i + 500]
                        ph = ",".join("?" for _ in chunk)
                        cur = conn.execute(
                            f"DELETE FROM pending_message_batches WHERE conv_key = ? AND message_id IN ({ph})",
                            (str(conv_key), *chunk),
                        )
                        deleted += int(cur.rowcount or 0)
                conn.commit()
                return deleted
            except Exception:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                return 0

    def mark_processed(self, conv_key: str, message_ids: Sequence[int]) -> int:
        """Atomically record real processed IDs and delete all (including synthetic negative) IDs from pending (T4-1)."""
        all_mids = [int(m) for m in message_ids if isinstance(m, int) and m != 0]
        if not all_mids:
            return 0
        pos_mids = [m for m in all_mids if m > 0]
        ck = str(conv_key)
        now = time.time()
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if pos_mids:
                    conn.executemany(
                        "INSERT OR REPLACE INTO processed_message_ids (conv_key, message_id, processed_at) VALUES (?, ?, ?)",
                        [(ck, m, now) for m in pos_mids],
                    )
                for i in range(0, len(all_mids), 500):
                    chunk = all_mids[i : i + 500]
                    ph = ",".join("?" for _ in chunk)
                    conn.execute(
                        f"DELETE FROM pending_message_batches WHERE conv_key = ? AND message_id IN ({ph})",
                        (ck, *chunk),
                    )
                conn.execute("DELETE FROM processed_message_ids WHERE processed_at < ?", (now - 7 * 86400,))
                conn.commit()
                return len(all_mids)
            except Exception as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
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
                # U4-6: Single SQLite window-function fair-share query hard-bounded to <= cap rows (prevents cap*cap OOM)
                rows = conn.execute(
                    """
                    SELECT conv_key, bot_id, chat_id, sender_id, message_id, text, caption, reply_to_id, media_type, ts, seq_order
                    FROM (
                        SELECT
                            conv_key, bot_id, chat_id, sender_id, message_id, text, caption, reply_to_id, media_type, ts, seq_order, id,
                            ROW_NUMBER() OVER (PARTITION BY conv_key ORDER BY ts ASC, seq_order ASC, id ASC) AS rn
                        FROM pending_message_batches
                        WHERE ts >= ?
                    )
                    ORDER BY rn ASC, ts ASC, id ASC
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
