"""SQLite-Backed Tagging, Turn Annotations & Reaction History Store (Master V2 Part 8)."""

from __future__ import annotations

import json
import logging
import time
from typing import Any, Dict, List, Optional

from nexichat.database import cold_store
from nexichat.database.cold_store import _lock

logger = logging.getLogger(__name__)

_SCHEMA_VERSION = 1

_ANNOTATION_DDL = (
    """
    CREATE TABLE IF NOT EXISTS message_annotations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        ts REAL NOT NULL,
        tags_json TEXT NOT NULL,
        schema_version INTEGER NOT NULL DEFAULT 1,
        UNIQUE(chat_id, message_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ma_user_ts ON message_annotations(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS conversation_turn_annotations (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        target_message_id INTEGER NOT NULL,
        ts REAL NOT NULL,
        turn_json TEXT NOT NULL,
        schema_version INTEGER NOT NULL DEFAULT 1
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_cta_user_ts ON conversation_turn_annotations(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS reaction_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL,
        emoji TEXT NOT NULL,
        ts REAL NOT NULL,
        UNIQUE(chat_id, message_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rh_user_ts ON reaction_history(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS user_reaction_preferences (
        user_id INTEGER PRIMARY KEY,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS conversation_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        chat_id INTEGER NOT NULL,
        message_id INTEGER NOT NULL DEFAULT 0,
        event_type TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        ts REAL NOT NULL,
        schema_version INTEGER NOT NULL DEFAULT 1
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ce_user_ts ON conversation_events(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS user_conversation_prefs (
        user_id INTEGER NOT NULL,
        pref_key TEXT NOT NULL,
        pref_value TEXT NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (user_id, pref_key)
    )
    """,
)


class AnnotationStore:
    """Persists message/turn tags, reaction history & opt-out preferences on cold_store's locked SQLite WAL."""

    def __init__(self) -> None:
        pass

    def _ensure_tables(self, conn: Any) -> None:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='user_conversation_prefs'"
        ).fetchone()
        if row is not None:
            return
        for stmt in _ANNOTATION_DDL:
            conn.execute(stmt)
        conn.commit()

    def save_turn_analysis(
        self,
        *,
        user_id: int,
        chat_id: int,
        analysis: Dict[str, Any],
        ts: Optional[float] = None,
    ) -> bool:
        now = float(ts if ts is not None else time.time())
        uid = int(user_id or 0)
        cid = int(chat_id or 0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                for mt in (analysis.get("message_tags") or ()):
                    mid = int(mt.get("message_id") or 0)
                    if mid > 0:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO message_annotations
                            (user_id, chat_id, message_id, ts, tags_json, schema_version)
                            VALUES (?, ?, ?, ?, ?, ?)
                            """,
                            (uid, cid, mid, now, json.dumps(mt, ensure_ascii=False, default=str), _SCHEMA_VERSION),
                        )
                turn_tag = analysis.get("turn_tag") or {}
                t_mid = int(analysis.get("reaction_target_message_id") or turn_tag.get("message_id") or 0)
                conn.execute(
                    """
                    INSERT INTO conversation_turn_annotations
                    (user_id, chat_id, target_message_id, ts, turn_json, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (uid, cid, t_mid, now, json.dumps(turn_tag, ensure_ascii=False, default=str), _SCHEMA_VERSION),
                )
                # 14-day retention prune
                cutoff = now - (14 * 86400)
                conn.execute("DELETE FROM message_annotations WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM conversation_turn_annotations WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM conversation_events WHERE ts < ?", (cutoff,))
                conn.commit()
                return True
            except Exception as exc:
                logger.debug("annotation_store save notice: %s", exc)
                return False

    def record_reaction(
        self,
        *,
        user_id: int,
        chat_id: int,
        message_id: int,
        emoji: str,
        ts: Optional[float] = None,
    ) -> bool:
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO reaction_history (user_id, chat_id, message_id, emoji, ts)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (int(user_id or 0), int(chat_id or 0), int(message_id or 0), str(emoji or "")[:16], now),
                )
                conn.commit()
                return True
            except Exception:
                return False

    def get_recent_user_annotations(self, user_id: int, *, limit: int = 20) -> List[Dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                rows = conn.execute(
                    "SELECT turn_json FROM conversation_turn_annotations WHERE user_id = ? ORDER BY ts DESC LIMIT ?",
                    (int(user_id or 0), cap),
                ).fetchall()
                return [json.loads(r[0]) for r in rows if r and r[0]]
            except Exception:
                return []

    def set_reaction_preference(self, user_id: int, enabled: bool) -> bool:
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO user_reaction_preferences (user_id, enabled, updated_at) VALUES (?, ?, ?)",
                    (int(user_id or 0), 1 if enabled else 0, time.time()),
                )
                conn.commit()
                return True
            except Exception:
                return False

    def get_reaction_preference(self, user_id: int) -> Optional[bool]:
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT enabled FROM user_reaction_preferences WHERE user_id = ?",
                    (int(user_id or 0),),
                ).fetchone()
                return None if row is None else bool(row[0])
            except Exception:
                return None

    def delete_user_annotations(self, user_id: int) -> int:
        """Delete all stored message tags, turn annotations, and reaction history for a user (/forget_memory)."""
        uid = int(user_id or 0)
        total = 0
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                for tbl in ("message_annotations", "conversation_turn_annotations", "reaction_history", "user_reaction_preferences", "conversation_events", "user_conversation_prefs"):
                    cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
                    total += int(cur.rowcount or 0)
                conn.commit()
            except Exception as exc:
                logger.debug("annotation_store delete notice: %s", exc)
        return total


    def update_message_tags(
        self,
        *,
        user_id: int,
        chat_id: int,
        message_id: int,
        updated_tags: Dict[str, Any],
        ts: Optional[float] = None,
    ) -> bool:
        """Update stored tags for an earlier message when later messages add context (never alters original text)."""
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO message_annotations
                    (user_id, chat_id, message_id, ts, tags_json, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (int(user_id or 0), int(chat_id or 0), int(message_id or 0), now, json.dumps(updated_tags, ensure_ascii=False, default=str), _SCHEMA_VERSION),
                )
                conn.commit()
                return True
            except Exception:
                return False

    def record_conversation_event(
        self,
        *,
        user_id: int,
        chat_id: int,
        event_type: str,
        payload: Dict[str, Any],
        message_id: int = 0,
        ts: Optional[float] = None,
    ) -> bool:
        """Record a sanitized diagnostic/conversation event (e.g. reply validation, preference update)."""
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT INTO conversation_events
                    (user_id, chat_id, message_id, event_type, payload_json, ts, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        int(user_id or 0),
                        int(chat_id or 0),
                        int(message_id or 0),
                        str(event_type or "event")[:64],
                        json.dumps(payload or {}, ensure_ascii=False, default=str),
                        now,
                        _SCHEMA_VERSION,
                    ),
                )
                conn.commit()
                return True
            except Exception:
                return False


    def set_user_pref(self, user_id: int, pref_key: str, pref_value: str, *, ts: Optional[float] = None) -> bool:
        """Persist a per-user conversation preference across restarts (cleared on /forget_memory)."""
        uid = int(user_id or 0)
        key = str(pref_key or "").strip()[:48]
        if uid <= 0 or not key:
            return False
        now = float(ts if ts is not None else time.time())
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if not pref_value:
                    conn.execute(
                        "DELETE FROM user_conversation_prefs WHERE user_id = ? AND pref_key = ?",
                        (uid, key),
                    )
                else:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO user_conversation_prefs
                        (user_id, pref_key, pref_value, updated_at)
                        VALUES (?, ?, ?, ?)
                        """,
                        (uid, key, str(pref_value)[:160], now),
                    )
                conn.commit()
                return True
            except Exception:
                return False

    def get_user_pref(self, user_id: int, pref_key: str) -> Optional[str]:
        """Read a persisted per-user conversation preference (returns None if unset)."""
        uid = int(user_id or 0)
        key = str(pref_key or "").strip()[:48]
        if uid <= 0 or not key:
            return None
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT pref_value FROM user_conversation_prefs WHERE user_id = ? AND pref_key = ?",
                    (uid, key),
                ).fetchone()
                return None if row is None else str(row[0])
            except Exception:
                return None


annotation_store = AnnotationStore()
