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
        bot_id INTEGER NOT NULL DEFAULT 0,
        schema_version INTEGER NOT NULL DEFAULT 1,
        UNIQUE(bot_id, chat_id, message_id)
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
        bot_id INTEGER NOT NULL DEFAULT 0,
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
        bot_id INTEGER NOT NULL DEFAULT 0,
        UNIQUE(bot_id, chat_id, message_id)
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_rh_user_ts ON reaction_history(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS user_reaction_preferences (
        bot_id INTEGER NOT NULL DEFAULT 0,
        user_id INTEGER NOT NULL,
        enabled INTEGER NOT NULL DEFAULT 1,
        updated_at REAL NOT NULL,
        PRIMARY KEY (bot_id, user_id)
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
        bot_id INTEGER NOT NULL DEFAULT 0,
        schema_version INTEGER NOT NULL DEFAULT 1
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_ce_user_ts ON conversation_events(user_id, ts DESC)",
    """
    CREATE TABLE IF NOT EXISTS user_conversation_prefs (
        bot_id INTEGER NOT NULL DEFAULT 0,
        user_id INTEGER NOT NULL,
        pref_key TEXT NOT NULL,
        pref_value TEXT NOT NULL,
        updated_at REAL NOT NULL,
        PRIMARY KEY (bot_id, user_id, pref_key)
    )
    """,
)


_MAX_ANNOTATION_JSON_BYTES = 4096


def _bounded_json_dumps(obj: Any, max_bytes: int = _MAX_ANNOTATION_JSON_BYTES) -> str:
    """Serialize annotation payload capped at max_bytes UTF-8 (S4-15)."""
    raw = json.dumps(obj, ensure_ascii=False, default=str)
    if len(raw.encode("utf-8")) <= max_bytes:
        return raw

    def _trim(val: Any, str_cap: int) -> Any:
        if isinstance(val, str):
            return val[:str_cap]
        if isinstance(val, dict):
            return {str(k)[:64]: _trim(v, str_cap) for k, v in list(val.items())[:24]}
        if isinstance(val, (list, tuple)):
            return [_trim(x, str_cap) for x in list(val)[:16]]
        return val

    for cap in (256, 96, 32):
        compact = json.dumps(_trim(obj, cap), ensure_ascii=False, default=str)
        if len(compact.encode("utf-8")) <= max_bytes:
            return compact
    return json.dumps({"_truncated": True, "summary": raw[: max(64, max_bytes - 64)]}, ensure_ascii=False, default=str)


class AnnotationStore:
    """Persists message/turn tags, reaction history & opt-out preferences on cold_store's locked SQLite WAL."""

    def __init__(self) -> None:
        self._last_migrated_conn: Any = None

    @staticmethod
    def _has_bot_scoped_unique(conn: Any, table: str, expected_cols: list[str]) -> bool:
        try:
            for idx_row in conn.execute(f"PRAGMA index_list({table})").fetchall():
                if not idx_row[2]:
                    continue
                idx_name = idx_row[1]
                cols = [r[2] for r in sorted(conn.execute(f"PRAGMA index_info('{idx_name}')").fetchall(), key=lambda x: x[0])]
                if cols == expected_cols:
                    return True
        except Exception:
            return False
        return False

    def _ensure_tables(self, conn: Any) -> None:
        # W4-3: Run schema/migration atomically once per live SQLite connection
        if conn is self._last_migrated_conn:
            return
        for stmt in _ANNOTATION_DDL:
            conn.execute(stmt)
        for tbl in ("message_annotations", "conversation_turn_annotations", "reaction_history", "user_reaction_preferences", "conversation_events", "user_conversation_prefs"):
            cols = {r[1] for r in conn.execute(f"PRAGMA table_info({tbl})").fetchall()}
            if "bot_id" not in cols:
                try:
                    conn.execute(f"ALTER TABLE {tbl} ADD COLUMN bot_id INTEGER NOT NULL DEFAULT 0")
                except Exception:
                    pass
        # V4-2 / U4-8 / W4-3: Transactional SAVEPOINT-guarded rebuilds for legacy tables whose UNIQUE/PK lacks bot_id
        _all_ok = True

        def _run_rebuild(sp_name: str, fn) -> None:
            nonlocal _all_ok
            try:
                conn.execute(f"SAVEPOINT {sp_name}")
                fn()
                conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            except Exception:
                _all_ok = False
                try:
                    conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                    conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                except Exception:
                    pass
                logger.debug("%s rebuild rolled back cleanly", sp_name, exc_info=True)

        if not self._has_bot_scoped_unique(conn, "message_annotations", ["bot_id", "chat_id", "message_id"]):
            def _rb_ma():
                conn.execute("DROP TABLE IF EXISTS message_annotations_v2")
                conn.execute(
                    """CREATE TABLE message_annotations_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                        chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                        ts REAL NOT NULL, tags_json TEXT NOT NULL,
                        bot_id INTEGER NOT NULL DEFAULT 0, schema_version INTEGER NOT NULL DEFAULT 1,
                        UNIQUE(bot_id, chat_id, message_id)
                    )"""
                )
                conn.execute(
                    "INSERT OR REPLACE INTO message_annotations_v2 (user_id, chat_id, message_id, ts, tags_json, bot_id, schema_version) "
                    "SELECT user_id, chat_id, message_id, ts, tags_json, COALESCE(bot_id, 0), COALESCE(schema_version, 1) FROM message_annotations"
                )
                conn.execute("DROP TABLE message_annotations")
                conn.execute("ALTER TABLE message_annotations_v2 RENAME TO message_annotations")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_ma_user_ts ON message_annotations(user_id, ts DESC)")
            _run_rebuild("sp_ma_rebuild", _rb_ma)

        if not self._has_bot_scoped_unique(conn, "reaction_history", ["bot_id", "chat_id", "message_id"]):
            def _rb_rh():
                conn.execute("DROP TABLE IF EXISTS reaction_history_v2")
                conn.execute(
                    """CREATE TABLE reaction_history_v2 (
                        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
                        chat_id INTEGER NOT NULL, message_id INTEGER NOT NULL,
                        emoji TEXT NOT NULL, ts REAL NOT NULL,
                        bot_id INTEGER NOT NULL DEFAULT 0,
                        UNIQUE(bot_id, chat_id, message_id)
                    )"""
                )
                conn.execute(
                    "INSERT OR REPLACE INTO reaction_history_v2 (user_id, chat_id, message_id, emoji, ts, bot_id) "
                    "SELECT user_id, chat_id, message_id, emoji, ts, COALESCE(bot_id, 0) FROM reaction_history"
                )
                conn.execute("DROP TABLE reaction_history")
                conn.execute("ALTER TABLE reaction_history_v2 RENAME TO reaction_history")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_rh_user_ts ON reaction_history(user_id, ts DESC)")
            _run_rebuild("sp_rh_rebuild", _rb_rh)

        urp_info = conn.execute("PRAGMA table_info(user_reaction_preferences)").fetchall()
        pk_cols = [r[1] for r in sorted(urp_info, key=lambda x: x[5]) if r[5] > 0]
        if pk_cols != ["bot_id", "user_id"]:
            def _rb_urp():
                conn.execute("DROP TABLE IF EXISTS user_reaction_preferences_v2")
                conn.execute(
                    """CREATE TABLE user_reaction_preferences_v2 (
                        bot_id INTEGER NOT NULL DEFAULT 0, user_id INTEGER NOT NULL,
                        enabled INTEGER NOT NULL DEFAULT 1, updated_at REAL NOT NULL,
                        PRIMARY KEY (bot_id, user_id)
                    )"""
                )
                conn.execute(
                    "INSERT OR REPLACE INTO user_reaction_preferences_v2 (bot_id, user_id, enabled, updated_at) "
                    "SELECT COALESCE(bot_id, 0), user_id, enabled, updated_at FROM user_reaction_preferences"
                )
                conn.execute("DROP TABLE user_reaction_preferences")
                conn.execute("ALTER TABLE user_reaction_preferences_v2 RENAME TO user_reaction_preferences")
            _run_rebuild("sp_urp_rebuild", _rb_urp)

        ucp_info = conn.execute("PRAGMA table_info(user_conversation_prefs)").fetchall()
        ucp_pk = [r[1] for r in sorted(ucp_info, key=lambda x: x[5]) if r[5] > 0]
        if ucp_pk != ["bot_id", "user_id", "pref_key"]:
            def _rb_ucp():
                conn.execute("DROP TABLE IF EXISTS user_conversation_prefs_v2")
                conn.execute(
                    """CREATE TABLE user_conversation_prefs_v2 (
                        bot_id INTEGER NOT NULL DEFAULT 0, user_id INTEGER NOT NULL,
                        pref_key TEXT NOT NULL, pref_value TEXT NOT NULL, updated_at REAL NOT NULL,
                        PRIMARY KEY (bot_id, user_id, pref_key)
                    )"""
                )
                conn.execute(
                    "INSERT OR REPLACE INTO user_conversation_prefs_v2 (bot_id, user_id, pref_key, pref_value, updated_at) "
                    "SELECT COALESCE(bot_id, 0), user_id, pref_key, pref_value, updated_at FROM user_conversation_prefs"
                )
                conn.execute("DROP TABLE user_conversation_prefs")
                conn.execute("ALTER TABLE user_conversation_prefs_v2 RENAME TO user_conversation_prefs")
            _run_rebuild("sp_ucp_rebuild", _rb_ucp)

        conn.commit()
        if _all_ok:
            self._last_migrated_conn = conn

    def close(self) -> None:
        """Clear cached connection reference on shutdown (underlying SQLite connection is owned by cold_store)."""
        self._last_migrated_conn = None
        return None

    def save_turn_analysis(
        self,
        *,
        user_id: int,
        chat_id: int,
        analysis: Dict[str, Any],
        ts: Optional[float] = None,
        bot_id: int = 0,
    ) -> bool:
        now = min(float(ts if ts is not None else time.time()), time.time() + 60.0)
        uid = int(user_id or 0)
        cid = int(chat_id or 0)
        bid = int(bot_id or 0)
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                for mt in (analysis.get("message_tags") or ()):
                    mid = int(mt.get("message_id") or 0)
                    if mid > 0:
                        conn.execute(
                            """
                            INSERT OR REPLACE INTO message_annotations
                            (bot_id, user_id, chat_id, message_id, ts, tags_json, schema_version)
                            VALUES (?, ?, ?, ?, ?, ?, ?)
                            """,
                            (bid, uid, cid, mid, now, _bounded_json_dumps(mt), _SCHEMA_VERSION),
                        )
                turn_tag = analysis.get("turn_tag") or {}
                t_mid = int(analysis.get("reaction_target_message_id") or turn_tag.get("message_id") or 0)
                conn.execute(
                    """
                    INSERT INTO conversation_turn_annotations
                    (bot_id, user_id, chat_id, target_message_id, ts, turn_json, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (bid, uid, cid, t_mid, now, _bounded_json_dumps(turn_tag), _SCHEMA_VERSION),
                )
                # 14-day retention prune (T4-18: anchor cutoff strictly to wall-clock)
                wall_now = time.time()
                cutoff = wall_now - (14 * 86400)
                conn.execute("DELETE FROM message_annotations WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM conversation_turn_annotations WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM conversation_events WHERE ts < ?", (cutoff,))
                conn.commit()
                return True
            except Exception as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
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
        bot_id: int = 0,
    ) -> bool:
        now = min(float(ts if ts is not None else time.time()), time.time() + 60.0)
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO reaction_history (user_id, chat_id, message_id, emoji, ts, bot_id)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (int(user_id or 0), int(chat_id or 0), int(message_id or 0), str(emoji or "")[:16], now, int(bot_id or 0)),
                )
                # 14-day retention prune on reaction_history (A35)
                conn.execute("DELETE FROM reaction_history WHERE ts < ?", (min(now, time.time()) - 14 * 86400,))
                conn.commit()
                return True
            except Exception:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                return False

    def get_recent_user_annotations(self, user_id: int, *, limit: int = 20, bot_id: Optional[int] = None) -> List[Dict[str, Any]]:
        cap = max(1, min(100, int(limit)))
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if bot_id is None:
                    rows = conn.execute(
                        "SELECT turn_json FROM conversation_turn_annotations WHERE user_id = ? ORDER BY ts DESC LIMIT ?",
                        (int(user_id or 0), cap),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        "SELECT turn_json FROM conversation_turn_annotations WHERE bot_id = ? AND user_id = ? ORDER BY ts DESC LIMIT ?",
                        (int(bot_id), int(user_id or 0), cap),
                    ).fetchall()
                out: List[Dict[str, Any]] = []
                for r in rows:
                    if not r or not r[0]:
                        continue
                    try:
                        parsed = json.loads(r[0])
                        if isinstance(parsed, dict):
                            out.append(parsed)
                    except (ValueError, TypeError):
                        continue
                return out
            except Exception:
                return []

    def set_reaction_preference(self, user_id: int, enabled: bool, *, bot_id: int = 0) -> bool:
        bid = int(bot_id or 0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    "INSERT OR REPLACE INTO user_reaction_preferences (bot_id, user_id, enabled, updated_at) VALUES (?, ?, ?, ?)",
                    (bid, int(user_id or 0), 1 if enabled else 0, time.time()),
                )
                conn.commit()
                return True
            except Exception:
                return False

    def get_reaction_preference(self, user_id: int, *, bot_id: int = 0) -> Optional[bool]:
        bid = int(bot_id or 0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT enabled FROM user_reaction_preferences WHERE bot_id = ? AND user_id = ?",
                    (bid, int(user_id or 0)),
                ).fetchone()
                return None if row is None else bool(row[0])
            except Exception:
                return None

    def delete_user_annotations(self, user_id: int, *, bot_id: Optional[int] = None) -> int:
        """Delete stored message tags, turn annotations, prefs & reaction history for a user (scoped by bot_id when provided)."""
        uid = int(user_id or 0)
        total = 0
        with _lock:
            conn = None
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                for tbl in ("message_annotations", "conversation_turn_annotations", "reaction_history", "user_reaction_preferences", "conversation_events", "user_conversation_prefs"):
                    if bot_id is None:
                        cur = conn.execute(f"DELETE FROM {tbl} WHERE user_id = ?", (uid,))
                    else:
                        cur = conn.execute(f"DELETE FROM {tbl} WHERE bot_id = ? AND user_id = ?", (int(bot_id), uid))
                    total += int(cur.rowcount or 0)
                conn.commit()
            except Exception as exc:
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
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
        bot_id: int = 0,
    ) -> bool:
        """Update stored tags for an earlier message when later messages add context (never alters original text)."""
        now = min(float(ts if ts is not None else time.time()), time.time() + 60.0)
        bid = int(bot_id or 0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO message_annotations
                    (bot_id, user_id, chat_id, message_id, ts, tags_json, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (bid, int(user_id or 0), int(chat_id or 0), int(message_id or 0), now, _bounded_json_dumps(updated_tags), _SCHEMA_VERSION),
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
        bot_id: int = 0,
    ) -> bool:
        """Record a sanitized diagnostic/conversation event (e.g. reply validation, preference update)."""
        now = min(float(ts if ts is not None else time.time()), time.time() + 60.0)
        bid = int(bot_id or 0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                conn.execute(
                    """
                    INSERT INTO conversation_events
                    (bot_id, user_id, chat_id, message_id, event_type, payload_json, ts, schema_version)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        bid,
                        int(user_id or 0),
                        int(chat_id or 0),
                        int(message_id or 0),
                        str(event_type or "event")[:64],
                        _bounded_json_dumps(payload or {}),
                        now,
                        _SCHEMA_VERSION,
                    ),
                )
                conn.commit()
                return True
            except Exception:
                return False


    def set_user_pref(self, user_id: int, pref_key: str, pref_value: str, *, ts: Optional[float] = None, bot_id: int = 0) -> bool:
        """Persist a per-(bot, user) conversation preference across restarts (cleared on /forget_memory, U4-8)."""
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        key = str(pref_key or "").strip()[:48]
        if uid <= 0 or not key:
            return False
        now = min(float(ts if ts is not None else time.time()), time.time() + 60.0)
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                if not pref_value:
                    conn.execute(
                        "DELETE FROM user_conversation_prefs WHERE bot_id = ? AND user_id = ? AND pref_key = ?",
                        (bid, uid, key),
                    )
                else:
                    conn.execute(
                        """
                        INSERT OR REPLACE INTO user_conversation_prefs
                        (bot_id, user_id, pref_key, pref_value, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (bid, uid, key, str(pref_value)[:160], now),
                    )
                conn.commit()
                return True
            except Exception:
                return False

    def get_user_pref(self, user_id: int, pref_key: str, *, bot_id: int = 0) -> Optional[str]:
        """Read a persisted per-(bot, user) conversation preference (returns None if unset, U4-8)."""
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        key = str(pref_key or "").strip()[:48]
        if uid <= 0 or not key:
            return None
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT pref_value FROM user_conversation_prefs WHERE bot_id = ? AND user_id = ? AND pref_key = ?",
                    (bid, uid, key),
                ).fetchone()
                return None if row is None else str(row[0])
            except Exception:
                return None

    def get_user_pref_with_ts(self, user_id: int, pref_key: str, *, bot_id: int = 0, max_age_seconds: Optional[float] = None) -> tuple[Optional[str], float]:
        """Return (pref_value, updated_at) strictly scoped by (bot_id, user_id, pref_key) (U4-8)."""
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        key = str(pref_key or "").strip()[:48]
        with _lock:
            try:
                conn = cold_store._connect()
                self._ensure_tables(conn)
                row = conn.execute(
                    "SELECT pref_value, updated_at FROM user_conversation_prefs WHERE bot_id = ? AND user_id = ? AND pref_key = ?",
                    (bid, uid, key),
                ).fetchone()

                if not row:
                    return None, 0.0
                val, upd = str(row[0]), float(row[1] or 0.0)
                if max_age_seconds is not None and upd > 0 and (time.time() - upd) > float(max_age_seconds):
                    return None, upd
                return val, upd
            except Exception:
                return None, 0.0

annotation_store = AnnotationStore()
