# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Zero-RAM ephemeral SQLite Cold Index on Koyeb disk (~2.5 GB free) for 1ms offline lookups."""

import os
import re
import sys
import math
import time
import atexit
import difflib
import random
import sqlite3
import threading
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Sequence, Set, Tuple

TIMELINE_RETENTION_DAYS = 14
TIMELINE_RETENTION_SEC = TIMELINE_RETENTION_DAYS * 86400
_IST_TZ = timezone(timedelta(hours=5, minutes=30))
_TL_WRITE_COUNTER = 0
_TL_STOPWORDS = frozenset({
    "hai", "ho", "hu", "hoon", "kya", "ko", "ka", "ki", "ke", "me", "mein",
    "se", "na", "toh", "aur", "bhi", "yeh", "ye", "wo", "woh", "ap", "aap",
    "mai", "main", "tum", "kar", "karo", "raha", "rahi", "tha", "thi",
    "the", "and", "for", "you", "with", "this", "that", "from", "have",
    "are", "was", "nhi", "nahi", "haan", "hmm", "ok", "okay", "acha",
})

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DEFAULT_DB_PATH = os.path.join(_BASE_DIR, "cache", "cold_memory.sqlite")

_lock = threading.RLock()
_db_path_override: Optional[str] = None
_mem_conn: Optional[sqlite3.Connection] = None
_disk_conn: Optional[sqlite3.Connection] = None
_disk_conn_path: Optional[str] = None
_fts5_enabled: bool = False


def is_fts5_enabled() -> bool:
    """Return True when SQLite FTS5 virtual full-text indexes are active."""
    return bool(_fts5_enabled)


def _build_fts_or_query(tokens: Set[str], *, max_terms: int = 8) -> str:
    """Build a safe SQLite FTS5 OR match expression from normalized tokens."""
    clean_toks: List[str] = []
    for raw in sorted((tokens or set()), key=len, reverse=True):
        for piece in re.findall(r"[a-zA-Z0-9\u0900-\u097F\u0C00-\u0C7F]{2,}", str(raw).lower()):
            if piece not in _TL_STOPWORDS and piece not in clean_toks:
                clean_toks.append(piece)
                if len(clean_toks) >= max_terms:
                    break
        if len(clean_toks) >= max_terms:
            break
    if not clean_toks:
        return ""
    return " OR ".join(f'"{tok}"' for tok in clean_toks)


def _is_test_env() -> bool:
    from nexichat.utils.env_bool import is_env_true
    return ("unittest" in sys.modules) or is_env_true("TESTING")


def reset_cold_store_for_tests() -> None:
    """Close and reset the shared :memory: SQLite singleton for clean per-test isolation (U5-27)."""
    global _mem_conn, _disk_conn, _disk_conn_path, _db_path_override, _fts5_enabled
    with _lock:
        for conn in (_mem_conn, _disk_conn):
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
        _mem_conn = None
        _disk_conn = None
        _disk_conn_path = None
        _db_path_override = None
        _fts5_enabled = False


def get_cold_db_path() -> str:
    if _db_path_override is not None:
        return _db_path_override
    # U4-11: Test environment always wins over COLD_STORE_PATH unless explicit set_cold_db_path() override is used
    if _is_test_env():
        return ":memory:"
    env_override = (os.getenv("COLD_STORE_PATH") or os.getenv("COLD_DB_PATH") or "").strip()
    if not env_override:
        data_dir = (os.getenv("DATA_DIR") or "").strip()
        if data_dir:
            if not os.path.isabs(data_dir):
                raise ValueError(f"Invalid DATA_DIR={data_dir!r}: must be an absolute directory path in production")
            env_override = os.path.join(data_dir, "cold_memory.sqlite")
    if env_override:
        if env_override == ":memory:" or os.path.isdir(env_override) or not os.path.isabs(env_override):
            raise ValueError(f"Invalid COLD_STORE_PATH={env_override!r}: must be an absolute file path in production")
        parent = os.path.dirname(env_override)
        if parent:
            os.makedirs(parent, mode=0o700, exist_ok=True)
            try:
                os.chmod(parent, 0o700)
            except OSError:
                pass
        if not globals().get("_PERSISTENT_PATH_LOGGED"):
            globals()["_PERSISTENT_PATH_LOGGED"] = True
            logger.info("Cold SQLite using persistent path %s (env-configured).", env_override)
        return env_override
    if not globals().get("_EPHEMERAL_PATH_WARNED"):
        globals()["_EPHEMERAL_PATH_WARNED"] = True
        logger.warning(
            "COLD_STORE_PATH is not set; using ephemeral local SQLite %s (will be wiped on redeploy — "
            "set COLD_STORE_PATH to a persistent volume path or rely on Telegram manifest/spill durability).",
            _DEFAULT_DB_PATH,
        )
    os.makedirs(os.path.dirname(_DEFAULT_DB_PATH), exist_ok=True)
    return _DEFAULT_DB_PATH


def close_cold_store() -> None:
    """Safely commit, WAL-checkpoint, and close cached SQLite connections (N4-7)."""
    global _mem_conn, _disk_conn, _disk_conn_path
    with _lock:
        for c in (_mem_conn, _disk_conn):
            if c is not None:
                try:
                    c.commit()
                except Exception:
                    try:
                        c.rollback()
                    except Exception:
                        pass
                if c is _disk_conn:
                    try:
                        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    except Exception:
                        pass
                try:
                    c.close()
                except Exception:
                    pass
        _mem_conn = None
        _disk_conn = None
        _disk_conn_path = None


atexit.register(close_cold_store)


def set_cold_db_path(path: Optional[str]) -> None:
    """Override SQLite cold store path (used for isolated testing)."""
    global _db_path_override
    with _lock:
        clear_dm_forget_cache()
        close_cold_store()
        _db_path_override = path


def _connect() -> sqlite3.Connection:
    global _mem_conn, _disk_conn, _disk_conn_path
    path = get_cold_db_path()
    if path == ":memory:":
        with _lock:
            if _mem_conn is None:
                _tmp_mem = sqlite3.connect(":memory:", check_same_thread=False)
                try:
                    _init_schema(_tmp_mem)
                except Exception:
                    try:
                        _tmp_mem.close()
                    except Exception:
                        pass
                    raise
                _mem_conn = _tmp_mem
            return _mem_conn
    with _lock:
        if _disk_conn is not None and _disk_conn_path == path:
            return _disk_conn
        if _disk_conn is not None:
            try:
                _disk_conn.close()
            except Exception:
                pass
            _disk_conn = None
            _disk_conn_path = None
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        conn = None
        try:
            conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA cache_size=-4000")
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
            chk = conn.execute("PRAGMA quick_check").fetchone()
            if not chk or str(chk[0]).lower() != "ok":
                raise sqlite3.DatabaseError(f"PROVEN_CORRUPTION: quick_check failed: {chk}")
            _init_schema(conn)
        except sqlite3.DatabaseError as exc:
            err_msg = str(exc or "").lower()
            is_proven_corrupt = (
                "proven_corruption" in err_msg
                or "malformed" in err_msg
                or "not a database" in err_msg
                or "file is encrypted" in err_msg
            )
            if not is_proven_corrupt:
                # S4-12 / N4-7: Never destroy DB on transient OperationalError AND never cache a half-init connection
                if conn is not None:
                    try:
                        conn.rollback()
                    except Exception:
                        pass
                    try:
                        conn.close()
                    except Exception:
                        pass
                raise
            try:
                if conn is not None:
                    conn.close()
            except Exception:
                pass
            ts_tag = int(time.time())
            corrupt_path = f"{path}.corrupt" if not os.path.exists(f"{path}.corrupt") else f"{path}.corrupt.{ts_tag}"
            try:
                if os.path.exists(path):
                    os.replace(path, corrupt_path)
                for suffix in ("-wal", "-shm"):
                    if os.path.exists(path + suffix):
                        os.replace(path + suffix, f"{corrupt_path}{suffix}")
            except Exception:
                pass
            conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute("PRAGMA cache_size=-4000")
            conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
            _init_schema(conn)
        try:
            os.chmod(path, 0o600)
            for _sfx in ("-wal", "-shm"):
                if os.path.exists(path + _sfx):
                    os.chmod(path + _sfx, 0o600)
        except OSError:
            pass
        _disk_conn = conn
        _disk_conn_path = path
        return conn


def checkpoint_and_verify_cold_store() -> bool:
    """Run WAL checkpoint, incremental vacuum, PRAGMA optimize & FTS5 sync verification."""
    with _lock:
        try:
            conn = _disk_conn or _mem_conn
            if conn is not None:
                conn.execute("PRAGMA optimize")
                if _disk_conn is not None:
                    _disk_conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                    _disk_conn.execute("PRAGMA incremental_vacuum(200)")
                if _fts5_enabled:
                    try:
                        tl_n = conn.execute("SELECT COUNT(*) FROM cold_timeline").fetchone()[0]
                        fts_n = conn.execute("SELECT COUNT(*) FROM cold_timeline_fts").fetchone()[0]
                        if int(tl_n) != int(fts_n):
                            conn.execute("INSERT INTO cold_timeline_fts(cold_timeline_fts) VALUES ('rebuild')")
                            conn.commit()
                    except sqlite3.Error:
                        pass
            return True
        except Exception:
            return False


def consonant_skeleton(text: str) -> str:
    """Reduce Hinglish text to collapsed consonant skeleton for extreme typo fallback."""
    clean = re.sub(r"[^\w\s]", " ", (text or "").lower())
    out: List[str] = []
    for w in clean.split():
        collapsed = re.sub(r"(.)\1+", r"\1", w)
        if len(collapsed) <= 2:
            skel = collapsed
        else:
            c_only = re.sub(r"[aeiou]", "", collapsed)
            skel = c_only if len(c_only) >= 2 else collapsed
        out.append(skel)
    return " ".join(out).strip()[:180]


def _init_schema(conn: sqlite3.Connection) -> None:
    from nexichat.database.cold_schema_ddl import COLD_INDEX_DDL, COLD_TABLE_DDL

    for ddl in COLD_TABLE_DDL:
        conn.execute(ddl)
    try:
        conn.execute("ALTER TABLE cold_replies ADD COLUMN word_skel TEXT NOT NULL DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    try:
        _tg_cols = {r[1] for r in conn.execute("PRAGMA table_info(tg_retry_queue)").fetchall()}
        if "next_retry_ts" not in _tg_cols:
            conn.execute("ALTER TABLE tg_retry_queue ADD COLUMN next_retry_ts REAL NOT NULL DEFAULT 0")
    except Exception:
        pass
    try:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS userbot_contact_memory_scoped (
                bot_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                msg_count INTEGER NOT NULL DEFAULT 0,
                stage TEXT NOT NULL DEFAULT 'new',
                topics_json TEXT NOT NULL DEFAULT '[]',
                script_pref TEXT NOT NULL DEFAULT 'hinglish',
                emoji_pref TEXT NOT NULL DEFAULT 'light',
                last_event TEXT NOT NULL DEFAULT '',
                last_event_ts REAL NOT NULL DEFAULT 0,
                updated_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (bot_id, user_id)
            )
            """
        )
        _cm_cols = {r[1] for r in conn.execute("PRAGMA table_info(userbot_contact_memory)").fetchall()}
        if _cm_cols:
            if "script_pref" not in _cm_cols:
                conn.execute("ALTER TABLE userbot_contact_memory ADD COLUMN script_pref TEXT NOT NULL DEFAULT 'hinglish'")
            if "emoji_pref" not in _cm_cols:
                conn.execute("ALTER TABLE userbot_contact_memory ADD COLUMN emoji_pref TEXT NOT NULL DEFAULT 'light'")
            if "last_event" not in _cm_cols:
                conn.execute("ALTER TABLE userbot_contact_memory ADD COLUMN last_event TEXT NOT NULL DEFAULT ''")
            if "last_event_ts" not in _cm_cols:
                conn.execute("ALTER TABLE userbot_contact_memory ADD COLUMN last_event_ts REAL NOT NULL DEFAULT 0")
    except Exception:
        pass
    for _tbl in ("cold_replies", "cold_qa"):
        for _col in ("owner_user_id", "bot_id"):
            try:
                conn.execute(f"ALTER TABLE {_tbl} ADD COLUMN {_col} INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
    for idx_ddl in COLD_INDEX_DDL:
        conn.execute(idx_ddl)
    _init_fts5(conn)
    conn.commit()


    try:
        from nexichat.database.store_registry import ensure_schema_version
        ensure_schema_version(conn, "cold_store", 111)
    except Exception:
        pass

def _init_fts5(conn: sqlite3.Connection) -> bool:
    """Create & auto-sync external-content FTS5 full-text indexes with safe fallback."""
    global _fts5_enabled
    try:
        had_tl_fts = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cold_timeline_fts'").fetchone())
        had_rep_fts = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cold_replies_fts'").fetchone())
        had_qa_fts = bool(conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cold_qa_fts'").fetchone())

        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS cold_timeline_fts USING fts5(text, norm_text, content='cold_timeline', content_rowid='id')"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_tl_ai AFTER INSERT ON cold_timeline BEGIN "
            "INSERT INTO cold_timeline_fts(rowid, text, norm_text) VALUES (new.id, new.text, new.norm_text); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_tl_ad AFTER DELETE ON cold_timeline BEGIN "
            "INSERT INTO cold_timeline_fts(cold_timeline_fts, rowid, text, norm_text) VALUES ('delete', old.id, old.text, old.norm_text); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_tl_au AFTER UPDATE ON cold_timeline BEGIN "
            "INSERT INTO cold_timeline_fts(cold_timeline_fts, rowid, text, norm_text) VALUES ('delete', old.id, old.text, old.norm_text); "
            "INSERT INTO cold_timeline_fts(rowid, text, norm_text) VALUES (new.id, new.text, new.norm_text); END"
        )

        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS cold_replies_fts USING fts5(word, word_norm, content='cold_replies', content_rowid='rowid')"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_rep_ai AFTER INSERT ON cold_replies BEGIN "
            "INSERT INTO cold_replies_fts(rowid, word, word_norm) VALUES (new.rowid, new.word, new.word_norm); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_rep_ad AFTER DELETE ON cold_replies BEGIN "
            "INSERT INTO cold_replies_fts(cold_replies_fts, rowid, word, word_norm) VALUES ('delete', old.rowid, old.word, old.word_norm); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_rep_au AFTER UPDATE ON cold_replies BEGIN "
            "INSERT INTO cold_replies_fts(cold_replies_fts, rowid, word, word_norm) VALUES ('delete', old.rowid, old.word, old.word_norm); "
            "INSERT INTO cold_replies_fts(rowid, word, word_norm) VALUES (new.rowid, new.word, new.word_norm); END"
        )

        conn.execute(
            "CREATE VIRTUAL TABLE IF NOT EXISTS cold_qa_fts USING fts5(q_norm, q_raw, content='cold_qa', content_rowid='rowid')"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_qa_ai AFTER INSERT ON cold_qa BEGIN "
            "INSERT INTO cold_qa_fts(rowid, q_norm, q_raw) VALUES (new.rowid, new.q_norm, new.q_raw); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_qa_ad AFTER DELETE ON cold_qa BEGIN "
            "INSERT INTO cold_qa_fts(cold_qa_fts, rowid, q_norm, q_raw) VALUES ('delete', old.rowid, old.q_norm, old.q_raw); END"
        )
        conn.execute(
            "CREATE TRIGGER IF NOT EXISTS trg_cold_qa_au AFTER UPDATE ON cold_qa BEGIN "
            "INSERT INTO cold_qa_fts(cold_qa_fts, rowid, q_norm, q_raw) VALUES ('delete', old.rowid, old.q_norm, old.q_raw); "
            "INSERT INTO cold_qa_fts(rowid, q_norm, q_raw) VALUES (new.rowid, new.q_norm, new.q_raw); END"
        )

        if not had_tl_fts and conn.execute("SELECT 1 FROM cold_timeline LIMIT 1").fetchone():
            conn.execute("INSERT INTO cold_timeline_fts(cold_timeline_fts) VALUES ('rebuild')")
        if not had_rep_fts and conn.execute("SELECT 1 FROM cold_replies LIMIT 1").fetchone():
            conn.execute("INSERT INTO cold_replies_fts(cold_replies_fts) VALUES ('rebuild')")
        if not had_qa_fts and conn.execute("SELECT 1 FROM cold_qa LIMIT 1").fetchone():
            conn.execute("INSERT INTO cold_qa_fts(cold_qa_fts) VALUES ('rebuild')")

        _fts5_enabled = True
        return True
    except sqlite3.OperationalError:
        _fts5_enabled = False
        return False


def _invalidate_conn(conn: Optional[sqlite3.Connection]) -> None:
    """Reset cached SQLite handle if an error leaves it closed or invalid."""
    global _mem_conn, _disk_conn, _disk_conn_path
    if conn is None:
        return
    try:
        conn.close()
    except Exception:
        pass
    if conn is _mem_conn:
        _mem_conn = None
    if conn is _disk_conn:
        _disk_conn = None
        _disk_conn_path = None


def _maybe_close(conn: Optional[sqlite3.Connection]) -> None:
    if conn is not None and conn is not _mem_conn and conn is not _disk_conn:
        try:
            conn.close()
        except Exception:
            pass


def _escape_like(term: str) -> str:
    return str(term).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def upsert_cold_reply(
    word: str,
    word_norm: str,
    content: str,
    source: str = "group",
    priority: int = 1,
    score: int = 0,
    word_skel: Optional[str] = None,
) -> None:
    """Persist one validated reply into disk SQLite cold index."""
    if not word or not content:
        return
    wn = (word_norm or word).strip().lower()[:180]
    wskel = (word_skel if word_skel is not None else consonant_skeleton(wn or word))[:180]
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_replies (word, word_norm, word_skel, content, source, priority, score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(word, content) DO UPDATE SET
                    word_norm=excluded.word_norm,
                    word_skel=CASE WHEN excluded.word_skel != '' THEN excluded.word_skel ELSE cold_replies.word_skel END,
                    source=CASE WHEN excluded.priority > cold_replies.priority THEN excluded.source ELSE cold_replies.source END,
                    priority=MAX(cold_replies.priority, excluded.priority),
                    score=CASE WHEN excluded.score != 0 THEN excluded.score ELSE cold_replies.score END
                """,
                (word.strip().lower()[:180], wn, wskel, content.strip()[:400], source, int(priority), int(score)),
            )
            conn.commit()
        except sqlite3.Error as e:
            _invalidate_conn(conn)
            logger.debug(f"Cold store reply upsert notice: {e}")
        except Exception as e:
            logger.debug(f"Cold store reply upsert notice: {e}")
        finally:
            _maybe_close(conn)


def record_quarantine_reply(
    word: str,
    word_norm: str,
    content: str,
    source: str = "group",
    promote_hits: int = 2,
) -> int:
    """Track borderline group replies in quarantine SQLite until hits >= promote_hits."""
    wn = (word_norm or word or "").strip().lower()[:180]
    w = (word or wn).strip().lower()[:180]
    c = (content or "").strip()[:400]
    if not wn or not c:
        return 0
    now = time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO quarantine_replies (word_norm, content, word, source, hits, updated_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(word_norm, content) DO UPDATE SET
                    hits=quarantine_replies.hits + 1,
                    updated_at=excluded.updated_at
                """,
                (wn, c, w, source, now),
            )
            row = conn.execute(
                "SELECT hits FROM quarantine_replies WHERE word_norm = ? AND content = ?",
                (wn, c),
            ).fetchone()
            hits = int(row[0]) if row else 1
            if hits >= promote_hits:
                conn.execute(
                    "DELETE FROM quarantine_replies WHERE word_norm = ? AND content = ?",
                    (wn, c),
                )
            conn.commit()
            return hits
        except sqlite3.Error as e:
            _invalidate_conn(conn)
            logger.debug(f"Cold store quarantine notice: {e}")
            return 0
        except Exception as e:
            logger.debug(f"Cold store quarantine notice: {e}")
            return 0
        finally:
            _maybe_close(conn)


def upsert_cold_qa(q_norm: str, q_raw: str, answer: str, priority: int = 1) -> None:
    """Persist one Q&A entry into disk SQLite cold index."""
    if not q_norm or not answer:
        return
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_qa (q_norm, q_raw, a, priority)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(q_norm) DO UPDATE SET
                    a=CASE WHEN excluded.priority >= cold_qa.priority THEN excluded.a ELSE cold_qa.a END,
                    priority=MAX(cold_qa.priority, excluded.priority)
                """,
                (q_norm.strip().lower()[:180], (q_raw or q_norm).strip().lower()[:180], answer.strip()[:600], int(priority)),
            )
            conn.commit()
        except sqlite3.Error as e:
            _invalidate_conn(conn)
            logger.debug(f"Cold store Q&A upsert notice: {e}")
        except Exception as e:
            logger.debug(f"Cold store Q&A upsert notice: {e}")
        finally:
            _maybe_close(conn)


def flush_to_cold_store(
    replies_list: List[Dict[str, Any]],
    qa_dict: Dict[str, str],
    qa_prio_dict: Optional[Dict[str, int]] = None,
) -> int:
    """Batch-save in-memory caches to disk SQLite before shrinking Koyeb RAM."""
    saved = 0
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            pending_saved = 0
            r_rows = []
            for r in replies_list:
                w = str(r.get("word") or "").strip().lower()
                wn = str(r.get("word_norm") or w).strip().lower()
                c = str(r.get("content") or "").strip()
                wskel = str(r.get("word_skel") or consonant_skeleton(wn or w)).strip().lower()[:180]
                if w and c:
                    r_rows.append((w[:180], wn[:180], wskel, c[:400], r.get("source", "group"), int(r.get("priority", 1)), int(r.get("score", 0))))
            if r_rows:
                conn.executemany(
                    """
                    INSERT INTO cold_replies (word, word_norm, word_skel, content, source, priority, score)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(word, content) DO UPDATE SET
                        word_skel=CASE WHEN excluded.word_skel != '' THEN excluded.word_skel ELSE cold_replies.word_skel END,
                        priority=MAX(cold_replies.priority, excluded.priority),
                        score=CASE WHEN excluded.score != 0 THEN excluded.score ELSE cold_replies.score END
                    """,
                    r_rows,
                )
                pending_saved += len(r_rows)

            q_rows = []
            for qk, ans in qa_dict.items():
                qn = re.sub(r"[^\w\s]", "", str(qk or "").lower()).strip() or str(qk or "").strip().lower()
                if qn and ans:
                    p = int((qa_prio_dict or {}).get(qk, 1))
                    q_rows.append((qn[:180], str(qk).strip().lower()[:180], str(ans).strip()[:600], p))
            if q_rows:
                conn.executemany(
                    """
                    INSERT INTO cold_qa (q_norm, q_raw, a, priority)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(q_norm) DO UPDATE SET
                        a=CASE WHEN excluded.priority >= cold_qa.priority THEN excluded.a ELSE cold_qa.a END,
                        priority=MAX(cold_qa.priority, excluded.priority)
                    """,
                    q_rows,
                )
                pending_saved += len(q_rows)
            conn.commit()
            saved = pending_saved
        except sqlite3.Error as e:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            _invalidate_conn(conn)
            saved = 0
            logger.debug(f"Cold store flush notice: {e}")
        except Exception as e:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            saved = 0
            logger.debug(f"Cold store flush notice: {e}")
        finally:
            _maybe_close(conn)
    return saved


def lookup_cold_reply(
    word_clean: str,
    word_norm: str,
    *,
    exclude_set: Optional[Set[str]] = None,
    candidates_list: Optional[List[str]] = None,
    word_skel: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """Fast indexed disk lookup (<1ms) with consonant-skeleton typo fallback."""
    if not word_clean and not word_norm and not candidates_list and not word_skel:
        return None
    excl = exclude_set or set()
    probes = [p for p in [word_clean, word_norm, *(candidates_list or [])] if p]
    skel = (word_skel if word_skel is not None else consonant_skeleton(word_norm or word_clean)).strip()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = []
            if probes:
                placeholders = ",".join("?" for _ in probes)
                cur = conn.execute(
                    f"""
                    SELECT word, word_norm, content, source, priority, score
                    FROM cold_replies
                    WHERE (word IN ({placeholders}) OR word_norm IN ({placeholders}))
                      AND (source = 'manual' OR score > -2)
                    ORDER BY priority DESC, score DESC
                    LIMIT 12
                    """,
                    (*probes, *probes),
                )
                rows = cur.fetchall()
            if not rows and len(skel.replace(" ", "")) >= 4:
                cur = conn.execute(
                    """
                    SELECT word, word_norm, content, source, priority, score
                    FROM cold_replies
                    WHERE word_skel = ?
                      AND (source = 'manual' OR score > -2)
                    ORDER BY priority DESC, score DESC
                    LIMIT 10
                    """,
                    (skel,),
                )
                rows = cur.fetchall()
            if not rows and len(skel.replace(" ", "")) >= 5:
                min_len = max(4, len(skel) - 3)
                max_len = len(skel) + 3
                cur = conn.execute(
                    """
                    SELECT word, word_norm, content, source, priority, score, word_skel
                    FROM cold_replies
                    WHERE word_skel != '' AND LENGTH(word_skel) BETWEEN ? AND ?
                      AND (source = 'manual' OR score > -2)
                    ORDER BY priority DESC, score DESC
                    LIMIT 50
                    """,
                    (min_len, max_len),
                )
                fuzzy_rows = []
                for r in cur.fetchall():
                    if difflib.SequenceMatcher(None, skel, r[6]).ratio() >= 0.84:
                        fuzzy_rows.append(r[:6])
                rows = fuzzy_rows[:8]
            if not rows:
                return None
            objs = [
                {
                    "word": r[0],
                    "word_norm": r[1],
                    "type": "text",
                    "content": r[2],
                    "source": r[3],
                    "priority": r[4],
                    "score": r[5],
                }
                for r in rows
            ]
            fresh = [
                o for o in objs
                if re.sub(r"[^\w\s]", "", o["content"].lower()) not in excl
            ]
            pool = fresh or objs
            best_rank = max((o["priority"], o["score"]) for o in pool)
            top = [o for o in pool if (o["priority"], o["score"]) == best_rank]
            return random.choice(top)
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        except Exception:
            return None
        finally:
            _maybe_close(conn)


def lookup_cold_semantic(
    q_kw: Set[str],
    *,
    stopwords: Optional[Set[str]] = None,
    exclude_set: Optional[Set[str]] = None,
) -> Optional[Dict[str, Any]]:
    """Keyword-overlap semantic search across SQLite Cold Index when RAM cache was shrunk."""
    if not q_kw:
        return None
    excl = exclude_set or set()
    stops = stopwords or set()
    probes = [w for w in q_kw if len(w) >= 3][:4]
    if not probes:
        return None
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows: List[Tuple[Any, ...]] = []
            fts_query = _build_fts_or_query(q_kw, max_terms=6)
            if _fts5_enabled and fts_query:
                try:
                    cur = conn.execute(
                        """
                        SELECT r.word, r.word_norm, r.content, r.source, r.priority, r.score
                        FROM cold_replies_fts
                        JOIN cold_replies r ON r.rowid = cold_replies_fts.rowid
                        WHERE cold_replies_fts MATCH ?
                          AND (r.source = 'manual' OR r.score > -2)
                        ORDER BY r.priority DESC, r.score DESC, cold_replies_fts.rank
                        LIMIT 40
                        """,
                        (fts_query,),
                    )
                    rows = cur.fetchall()
                except sqlite3.OperationalError:
                    rows = []
            if not rows:
                like_clauses = " OR ".join("word_norm LIKE ? ESCAPE '\\'" for _ in probes)
                params = [f"%{_escape_like(p)}%" for p in probes]
                cur = conn.execute(
                    f"""
                    SELECT word, word_norm, content, source, priority, score
                    FROM cold_replies
                    WHERE ({like_clauses})
                      AND (source = 'manual' OR score > -2)
                    ORDER BY priority DESC, score DESC
                    LIMIT 40
                    """,
                    params,
                )
                rows = cur.fetchall()
            if not rows:
                return None
            best_score = 0.0
            best_candidates: List[Dict[str, Any]] = []
            for w, wn, content, src, prio, sc in rows:
                cand_kw = {tok for tok in str(wn or w).split() if len(tok) >= 3 and tok not in stops}
                if not cand_kw:
                    continue
                shared = q_kw & cand_kw
                if not shared:
                    continue
                union_len = len(q_kw | cand_kw)
                ratio = len(shared) / float(max(1, union_len))
                strong_single = len(shared) == 1 and max(len(x) for x in shared) >= 4 and len(q_kw) <= 2 and ratio >= 0.45
                if len(shared) < 2 and not strong_single:
                    continue
                score = ratio + int(prio or 1) * 0.12
                obj = {
                    "word": w,
                    "word_norm": wn,
                    "type": "text",
                    "content": content,
                    "source": src,
                    "priority": int(prio or 1),
                    "score": int(sc or 0),
                }
                if score > best_score + 0.01:
                    best_score = score
                    best_candidates = [obj]
                elif abs(score - best_score) <= 0.01:
                    best_candidates.append(obj)
            if not best_candidates:
                return None
            fresh = [
                o for o in best_candidates
                if re.sub(r"[^\w\s]", "", str(o.get("content", "")).lower()) not in excl
            ]
            pool = fresh or best_candidates
            best_rank = max((o["priority"], o["score"]) for o in pool)
            top = [o for o in pool if (o["priority"], o["score"]) == best_rank]
            return random.choice(top)
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        except Exception:
            return None
        finally:
            _maybe_close(conn)


def lookup_cold_qa(
    q_norm: str,
    q_hinglish: str,
    *,
    exclude_set: Optional[Set[str]] = None,
    is_valid_fn: Optional[Callable[[str], bool]] = None,
) -> Optional[str]:
    """Fast indexed Q&A lookup from local cold SQLite when RAM cache was shrunk."""
    probes = [p for p in (q_norm, q_hinglish) if p]
    if not probes:
        return None
    excl = exclude_set or set()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            placeholders = ",".join("?" for _ in probes)
            cur = conn.execute(
                f"""
                SELECT a FROM cold_qa
                WHERE q_norm IN ({placeholders}) OR q_raw IN ({placeholders})
                ORDER BY priority DESC
                LIMIT 5
                """,
                (*probes, *probes),
            )
            for (ans,) in cur.fetchall():
                if not ans:
                    continue
                if re.sub(r"[^\w\s]", "", ans.strip().lower()) in excl:
                    continue
                if is_valid_fn and not is_valid_fn(ans):
                    continue
                return ans
            if _fts5_enabled:
                q_toks = {t for t in re.findall(r"[a-zA-Z0-9\u0900-\u097F\u0C00-\u0C7F]{3,}", " ".join(probes).lower()) if t not in _TL_STOPWORDS}
                fts_q = _build_fts_or_query(q_toks, max_terms=6)
                if len(q_toks) >= 2 and fts_q:
                    try:
                        fts_rows = conn.execute(
                            """
                            SELECT q.q_norm, q.q_raw, q.a
                            FROM cold_qa_fts
                            JOIN cold_qa q ON q.rowid = cold_qa_fts.rowid
                            WHERE cold_qa_fts MATCH ?
                            ORDER BY q.priority DESC, cold_qa_fts.rank
                            LIMIT 10
                            """,
                            (fts_q,),
                        ).fetchall()
                        for cand_qn, cand_qr, ans in fts_rows:
                            if not ans or re.sub(r"[^\w\s]", "", ans.strip().lower()) in excl:
                                continue
                            if is_valid_fn and not is_valid_fn(ans):
                                continue
                            cand_toks = {t for t in re.findall(r"[a-zA-Z0-9\u0900-\u097F\u0C00-\u0C7F]{3,}", str(cand_qn or cand_qr).lower()) if t not in _TL_STOPWORDS}
                            if cand_toks and (len(q_toks & cand_toks) / float(len(q_toks | cand_toks))) >= 0.68:
                                return ans
                    except sqlite3.OperationalError:
                        pass
            return None
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        except Exception:
            return None
        finally:
            _maybe_close(conn)


def count_cold_entries() -> Tuple[int, int]:
    """Return (replies_count, qa_count) stored in SQLite cold index."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            r_cnt = conn.execute("SELECT COUNT(*) FROM cold_replies").fetchone()[0]
            q_cnt = conn.execute("SELECT COUNT(*) FROM cold_qa").fetchone()[0]
            return int(r_cnt), int(q_cnt)
        except sqlite3.Error:
            _invalidate_conn(conn)
            return (0, 0)
        except Exception:
            return (0, 0)
        finally:
            _maybe_close(conn)


def _tl_bot_key(bot_id: Optional[Any]) -> str:
    return "main" if bot_id is None else str(bot_id)


def _tl_norm(text: str) -> str:
    raw = str(text or "")
    try:
        from nexichat.database import chatbot as _cb
        norm_fn = getattr(_cb, "normalize_hinglish", None)
        if callable(norm_fn):
            normed = norm_fn(raw)
            if normed:
                return " ".join(normed.split())[:260]
    except Exception:
        pass
    clean = re.sub(r"[^\w\s]", " ", raw.lower())
    return " ".join(clean.split())[:260]


def _ist_day_key(ts: float) -> str:
    return datetime.fromtimestamp(float(ts), _IST_TZ).strftime("%Y-%m-%d")


def _format_age_label(ts: float, now_ts: Optional[float] = None) -> str:
    ref = float(now_ts if now_ts is not None else time.time())
    diff = max(0.0, ref - float(ts))
    if diff < 3600:
        mins = max(1, int(diff // 60))
        return f"{mins}m ago" if mins > 2 else "abhi"
    if diff < 86400:
        hrs = max(1, int(diff // 3600))
        return f"{hrs}h ago"
    days = max(1, int(diff // 86400))
    return "kal" if days == 1 else f"{days}d ago"


def timeline_bucket_id(scope: str, user_id: int = 0, chat_id: int = 0) -> int:
    """Compute consistent 0..9 shard bucket ID for 14-day Telegram timeline sync."""
    if scope == "dm" or not chat_id:
        entity = abs(int(user_id or 0))
    else:
        entity = abs(int(chat_id or 0))
    return entity % 10


def _update_digest_row(
    conn: sqlite3.Connection,
    *,
    scope: str,
    entity_id: int,
    bot_key: str,
    day_key: str,
    title: str,
    text: str,
    role: str,
    ts: float,
) -> None:
    if not entity_id or not day_key:
        return
    norm = _tl_norm(text)
    toks = [w for w in norm.split() if len(w) >= 4 and w not in _TL_STOPWORDS and not w.isdigit()]
    is_meaningful = (role == "user" and len(norm.split()) >= 3)
    snip = " ".join(text.split())[:72] if is_meaningful else ""

    row = conn.execute(
        "SELECT title, highlights, keywords, msg_count FROM cold_digests WHERE scope=? AND entity_id=? AND bot_id=? AND day_key=?",
        (scope, entity_id, bot_key, day_key),
    ).fetchone()

    if row:
        old_title, old_hl, old_kw, old_cnt = row
        cur_title = old_title or title
        kw_list = [k for k in str(old_kw or "").split(",") if k]
        for t in toks:
            if t not in kw_list:
                kw_list.append(t)
        kw_list = kw_list[-8:]
        hl_list = [h for h in str(old_hl or "").split(" | ") if h]
        if snip and snip not in hl_list:
            hl_list.append(snip)
        hl_list = hl_list[-3:]
        new_cnt = int(old_cnt or 0) + 1
    else:
        cur_title = title
        kw_list = list(dict.fromkeys(toks))[:8]
        hl_list = [snip] if snip else []
        new_cnt = 1

    conn.execute(
        """
        INSERT INTO cold_digests (scope, entity_id, bot_id, day_key, title, highlights, keywords, msg_count, updated_ts)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(scope, entity_id, bot_id, day_key) DO UPDATE SET
            title = CASE WHEN excluded.title != '' THEN excluded.title ELSE cold_digests.title END,
            highlights = excluded.highlights,
            keywords = excluded.keywords,
            msg_count = excluded.msg_count,
            updated_ts = excluded.updated_ts
        """,
        (scope, entity_id, bot_key, day_key, cur_title[:60], " | ".join(hl_list)[:210], ",".join(kw_list)[:120], new_cnt, float(ts)),
    )


def append_cold_timeline_turn(
    scope: str,
    *,
    user_id: int = 0,
    chat_id: int = 0,
    bot_id: Optional[Any] = None,
    role: str = "user",
    sender_name: str = "",
    chat_title: str = "",
    text: str = "",
    ts: Optional[float] = None,
    source_msg_id: Optional[int] = None,
) -> bool:
    """Append a DM or Group turn into the 14-day SQLite timeline index + rolling daily digest."""
    global _TL_WRITE_COUNTER
    clean_text = " ".join(str(text or "").split())[:260]
    if not clean_text:
        return False
    sc = "group" if scope == "group" else "dm"
    uid = int(user_id or 0)
    cid = int(chat_id or 0)
    if sc == "dm" and uid <= 0:
        return False
    if sc == "group" and cid == 0 and uid <= 0:
        return False

    wall_now = time.time()
    now_ts = float(ts if ts is not None else wall_now)
    # T4-26: clamp far-future timestamps so they don't poison sort order or retention
    if now_ts > wall_now + 60.0:
        now_ts = wall_now
    cutoff = wall_now - TIMELINE_RETENTION_SEC
    if now_ts < cutoff:
        return False

    bkey = _tl_bot_key(bot_id)
    dkey = _ist_day_key(now_ts)
    ntext = _tl_norm(clean_text)
    sname = " ".join(str(sender_name or "").split())[:32]
    ctitle = " ".join(str(chat_title or "").split())[:42]
    try:
        smsg_id = int(source_msg_id) if source_msg_id is not None and int(source_msg_id) > 0 else 0
    except (TypeError, ValueError):
        smsg_id = 0

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            # Ensure optional source_msg_id column exists for distinct-message dedup (T4-26)
            try:
                cols = {r[1] for r in conn.execute("PRAGMA table_info(cold_timeline)").fetchall()}
                if "source_msg_id" not in cols:
                    conn.execute("ALTER TABLE cold_timeline ADD COLUMN source_msg_id INTEGER DEFAULT 0")
            except Exception:
                pass
            # T4-26: when distinct positive source_msg_id is provided, dedup by source_msg_id instead of 45s text match
            if smsg_id > 0:
                dup = conn.execute(
                    """
                    SELECT 1 FROM cold_timeline
                    WHERE scope=? AND user_id=? AND chat_id=? AND bot_id=? AND role=? AND source_msg_id=?
                    LIMIT 1
                    """,
                    (sc, uid, cid, bkey, role, smsg_id),
                ).fetchone()
            else:
                dup = conn.execute(
                    """
                    SELECT 1 FROM cold_timeline
                    WHERE scope=? AND user_id=? AND chat_id=? AND bot_id=? AND role=? AND text=? AND ABS(ts - ?) < 45
                    LIMIT 1
                    """,
                    (sc, uid, cid, bkey, role, clean_text, now_ts),
                ).fetchone()
            if dup:
                return False

            conn.execute(
                """
                INSERT INTO cold_timeline (scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, norm_text, ts, day_key, source_msg_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sc, uid, cid, bkey, role, sname, ctitle, clean_text, ntext, now_ts, dkey, smsg_id),
            )

            entity_id = uid if sc == "dm" else cid
            _update_digest_row(
                conn,
                scope=sc,
                entity_id=entity_id,
                bot_key=bkey,
                day_key=dkey,
                title=ctitle if sc == "group" else sname,
                text=clean_text,
                role=role,
                ts=now_ts,
            )

            _TL_WRITE_COUNTER += 1
            if (_TL_WRITE_COUNTER % 20) == 0:
                conn.execute("DELETE FROM cold_timeline WHERE ts < ?", (cutoff,))
                conn.execute("DELETE FROM cold_digests WHERE updated_ts < ?", (cutoff,))
                # Per-entity cap (600 turns over 14d keeps disk compact against noisy flooders)
                if sc == "dm":
                    conn.execute(
                        """
                        DELETE FROM cold_timeline
                        WHERE scope='dm' AND user_id=? AND bot_id=? AND id NOT IN (
                            SELECT id FROM cold_timeline WHERE scope='dm' AND user_id=? AND bot_id=?
                            ORDER BY ts DESC, id DESC LIMIT 1200
                        )
                        """,
                        (uid, bkey, uid, bkey),
                    )
                else:
                    conn.execute(
                        """
                        DELETE FROM cold_timeline
                        WHERE scope='group' AND chat_id=? AND bot_id=? AND id NOT IN (
                            SELECT id FROM cold_timeline WHERE scope='group' AND chat_id=? AND bot_id=?
                            ORDER BY ts DESC, id DESC LIMIT 1200
                        )
                        """,
                        (cid, bkey, cid, bkey),
                    )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def query_cold_timeline(
    scope: str,
    *,
    user_id: int = 0,
    chat_id: int = 0,
    bot_id: Optional[Any] = None,
    limit: int = 120,
    days: int = TIMELINE_RETENTION_DAYS,
    now_ts: Optional[float] = None,
    min_ts: float = 0.0,
) -> List[Dict[str, Any]]:
    """Retrieve chronologically ordered turns within the last N days (up to 14d) for DM or Group."""
    sc = "group" if scope == "group" else "dm"
    bkey = _tl_bot_key(bot_id)
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - (max(1, int(days)) * 86400)
    lim = max(1, min(1200, int(limit)))
    dm_min_ts = float(min_ts or 0.0)

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if sc == "dm":
                if not user_id:
                    return []
                if dm_min_ts > 0.0:
                    cur = conn.execute(
                        """
                        SELECT role, text, ts, sender_name, chat_title, day_key
                        FROM cold_timeline
                        WHERE scope='dm' AND user_id=? AND bot_id=? AND ts >= ? AND ts > ?
                        ORDER BY ts DESC, id DESC
                        LIMIT ?
                        """,
                        (int(user_id), bkey, cutoff, dm_min_ts, lim),
                    )
                else:
                    cur = conn.execute(
                        """
                        SELECT role, text, ts, sender_name, chat_title, day_key
                        FROM cold_timeline
                        WHERE scope='dm' AND user_id=? AND bot_id=? AND ts >= ?
                        ORDER BY ts DESC, id DESC
                        LIMIT ?
                        """,
                        (int(user_id), bkey, cutoff, lim),
                    )
            else:
                if chat_id:
                    cur = conn.execute(
                        """
                        SELECT role, text, ts, sender_name, chat_title, day_key
                        FROM cold_timeline
                        WHERE scope='group' AND chat_id=? AND bot_id=? AND ts >= ?
                        ORDER BY ts DESC, id DESC
                        LIMIT ?
                        """,
                        (int(chat_id), bkey, cutoff, lim),
                    )
                elif user_id:
                    cur = conn.execute(
                        """
                        SELECT role, text, ts, sender_name, chat_title, day_key
                        FROM cold_timeline
                        WHERE scope='group' AND user_id=? AND bot_id=? AND ts >= ?
                        ORDER BY ts DESC, id DESC
                        LIMIT ?
                        """,
                        (int(user_id), bkey, cutoff, lim),
                    )
                else:
                    return []
            rows = cur.fetchall()
            out = [
                {
                    "role": r[0],
                    "text": r[1],
                    "time": float(r[2]),
                    "sender_name": r[3],
                    "chat_title": r[4],
                    "day_key": r[5],
                }
                for r in reversed(rows)
            ]
            return out
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def get_cold_14d_digests(
    *,
    user_id: int = 0,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    max_days: int = TIMELINE_RETENTION_DAYS,
    now_ts: Optional[float] = None,
    min_ts: float = 0.0,
) -> List[Dict[str, Any]]:
    """Fetch day-by-day 14-day digest cards (enforcing private DM isolation when include_dm=False)."""
    bkey = _tl_bot_key(bot_id)
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    lim = max(1, min(14, int(max_days)))
    dm_min_ts = float(min_ts or 0.0)

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            clauses: List[str] = []
            params: List[Any] = []
            if include_dm and user_id:
                if dm_min_ts > 0.0:
                    clauses.append("(scope='dm' AND entity_id=? AND bot_id=? AND updated_ts >= ? AND updated_ts > ?)")
                    params.extend([int(user_id), bkey, cutoff, dm_min_ts])
                else:
                    clauses.append("(scope='dm' AND entity_id=? AND bot_id=? AND updated_ts >= ?)")
                    params.extend([int(user_id), bkey, cutoff])
            if chat_id:
                clauses.append("(scope='group' AND entity_id=? AND bot_id=? AND updated_ts >= ?)")
                params.extend([int(chat_id), bkey, cutoff])
            if not clauses:
                return []

            sql = f"""
                SELECT scope, entity_id, day_key, title, highlights, keywords, msg_count, updated_ts
                FROM cold_digests
                WHERE {' OR '.join(clauses)}
                ORDER BY day_key DESC, updated_ts DESC
                LIMIT ?
            """
            params.append(lim)
            rows = conn.execute(sql, params).fetchall()
            return [
                {
                    "scope": r[0],
                    "entity_id": int(r[1]),
                    "day_key": r[2],
                    "title": r[3],
                    "highlights": r[4],
                    "keywords": r[5],
                    "msg_count": int(r[6] or 0),
                    "updated_ts": float(r[7] or 0.0),
                }
                for r in rows
            ]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


_SEMANTIC_CONCEPT_GROUPS: Dict[str, Tuple[str, ...]] = {
    "love_relationship": (
        "love", "breakup", "pyar", "pyaar", "crush", "gf", "bf", "girlfriend",
        "boyfriend", "ex", "relationship", "dil", "heart", "heartbroken", "cheat", "dhokha", "shadi",
    ),
    "health_wellness": (
        "health", "fever", "bukhar", "bimar", "beemar", "sick", "headache", "dard",
        "doctor", "dawai", "medicine", "hospital", "tabiyat", "khansi", "cold",
    ),
    "study_exam": (
        "study", "padhai", "exam", "test", "paper", "result", "marks", "college",
        "school", "class", "olympiad", "jee", "neet", "notes", "assignment", "revision",
    ),
    "work_career": (
        "work", "job", "office", "career", "interview", "coding", "python", "project",
        "salary", "company", "internship", "resume", "client", "business",
    ),
    "food_craving": (
        "khana", "food", "hungry", "bhook", "momos", "maggi", "biryani", "pizza",
        "golgappe", "paratha", "samosa", "coffee", "chai", "dinner", "lunch",
    ),
    "travel_trip": (
        "trip", "travel", "ghoomne", "manali", "shimla", "pahad", "train", "flight",
        "bus", "vacation", "tour", "hostel", "safar",
    ),
    "mood_stress": (
        "sad", "udaas", "tension", "stress", "depressed", "akela", "lonely", "rona",
        "crying", "pareshan", "problem", "upset", "hurt", "anxious",
    ),
}


def _extract_semantic_concepts(tokens: Set[str]) -> Set[str]:
    """Map surface words/substrings to shared Hinglish/English meaning concepts."""
    found: Set[str] = set()
    if not tokens:
        return found
    joined = " ".join(sorted(tokens))
    for concept, kws in _SEMANTIC_CONCEPT_GROUPS.items():
        if (
            any(t in kws or any(kw in t or t in kw for kw in kws if len(kw) >= 4) for t in tokens)
            or any(f" {kw} " in f" {joined} " for kw in kws)
        ):
            found.add(concept)
    return found


def _build_trigram_vec(text: str) -> Dict[str, float]:
    """Build normalized character 3-gram frequency map for fuzz-tolerant semantic matching."""
    clean = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", (text or "").lower())).strip()
    if len(clean) < 3:
        return {}
    vec: Dict[str, float] = {}
    for i in range(len(clean) - 2):
        tri = clean[i : i + 3]
        if "  " not in tri:
            vec[tri] = vec.get(tri, 0.0) + 1.0
    norm = math.sqrt(sum(v * v for v in vec.values()))
    if norm <= 0.0:
        return {}
    return {k: v / norm for k, v in vec.items()}


def _trigram_cosine_similarity(vec_a: Dict[str, float], vec_b: Dict[str, float]) -> float:
    if not vec_a or not vec_b:
        return 0.0
    if len(vec_a) > len(vec_b):
        vec_a, vec_b = vec_b, vec_a
    return sum(val * vec_b.get(k, 0.0) for k, val in vec_a.items())


def search_cold_timeline_flashbacks(
    query_tokens: Set[str],
    *,
    user_id: int = 0,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    min_age_sec: float = 0.0,
    limit: int = 4,
    now_ts: Optional[float] = None,
    min_ts: float = 0.0,
) -> List[Dict[str, Any]]:
    """
    Search up to 14 days of DM + Group timeline history in SQLite (<2ms).
    Strictly isolates DM secrets when include_dm=False (groups only see scope='group').
    """
    bkey = _tl_bot_key(bot_id)
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    max_ts = ref_now - max(0.0, float(min_age_sec))
    dm_min_ts = float(min_ts or 0.0)
    toks = {t for t in (query_tokens or set()) if len(t) >= 3 and t not in _TL_STOPWORDS}

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            # Strict privacy gate: include_dm=False NEVER queries scope='dm'
            if not include_dm:
                if chat_id and user_id:
                    scope_sql = "scope='group' AND bot_id=? AND (chat_id=? OR user_id=?)"
                    scope_params: List[Any] = [bkey, int(chat_id), int(user_id)]
                elif chat_id:
                    scope_sql = "scope='group' AND bot_id=? AND chat_id=?"
                    scope_params = [bkey, int(chat_id)]
                elif user_id:
                    scope_sql = "scope='group' AND bot_id=? AND user_id=?"
                    scope_params = [bkey, int(user_id)]
                else:
                    return []
            else:
                if user_id and chat_id:
                    scope_sql = "bot_id=? AND ((scope='dm' AND user_id=?) OR (scope='group' AND (user_id=? OR chat_id=?)))"
                    scope_params = [bkey, int(user_id), int(user_id), int(chat_id)]
                elif user_id:
                    scope_sql = "bot_id=? AND ((scope='dm' AND user_id=?) OR (scope='group' AND user_id=?))"
                    scope_params = [bkey, int(user_id), int(user_id)]
                elif chat_id:
                    scope_sql = "scope='group' AND bot_id=? AND chat_id=?"
                    scope_params = [bkey, int(chat_id)]
                else:
                    return []

            if dm_min_ts > 0.0 and include_dm:
                scope_sql = f"({scope_sql}) AND (scope != 'dm' OR ts > ?)"
                scope_params.append(dm_min_ts)

            probes = sorted(toks, key=len, reverse=True)[:5]
            if probes:
                rows: List[Tuple[Any, ...]] = []
                fts_query = _build_fts_or_query(toks, max_terms=8)
                if _fts5_enabled and fts_query:
                    try:
                        fts_scope_sql = (
                            scope_sql
                            .replace("scope=", "t.scope=")
                            .replace("user_id=", "t.user_id=")
                            .replace("chat_id=", "t.chat_id=")
                            .replace("bot_id=", "t.bot_id=")
                            .replace("ts >", "t.ts >")
                        )
                        fts_sql = f"""
                            SELECT t.scope, t.user_id, t.chat_id, t.role, t.sender_name, t.chat_title, t.text, t.norm_text, t.ts, t.day_key
                            FROM cold_timeline_fts
                            JOIN cold_timeline t ON t.id = cold_timeline_fts.rowid
                            WHERE cold_timeline_fts MATCH ? AND ({fts_scope_sql}) AND t.ts >= ? AND t.ts <= ?
                            ORDER BY t.ts DESC
                            LIMIT 80
                        """
                        rows = conn.execute(fts_sql, [fts_query, *scope_params, cutoff, max_ts]).fetchall()
                    except sqlite3.OperationalError:
                        rows = []
                if not rows:
                    like_sql = " OR ".join("norm_text LIKE ? ESCAPE '\\'" for _ in probes)
                    like_params = [f"%{_escape_like(p)}%" for p in probes]
                    sql = f"""
                        SELECT scope, user_id, chat_id, role, sender_name, chat_title, text, norm_text, ts, day_key
                        FROM cold_timeline
                        WHERE ({scope_sql}) AND ts >= ? AND ts <= ? AND ({like_sql})
                        ORDER BY ts DESC
                        LIMIT 80
                    """
                    rows = conn.execute(sql, [*scope_params, cutoff, max_ts, *like_params]).fetchall()
                if not rows:
                    sem_sql = f"""
                        SELECT scope, user_id, chat_id, role, sender_name, chat_title, text, norm_text, ts, day_key
                        FROM cold_timeline
                        WHERE ({scope_sql}) AND ts >= ? AND ts <= ? AND role='user' AND LENGTH(text) >= 8
                        ORDER BY ts DESC
                        LIMIT 100
                    """
                    rows = conn.execute(sem_sql, [*scope_params, cutoff, max_ts]).fetchall()
            else:
                sql = f"""
                    SELECT scope, user_id, chat_id, role, sender_name, chat_title, text, norm_text, ts, day_key
                    FROM cold_timeline
                    WHERE ({scope_sql}) AND ts >= ? AND ts <= ? AND role='user' AND LENGTH(text) >= 12
                    ORDER BY ts DESC
                    LIMIT 30
                """
                rows = conn.execute(sql, [*scope_params, cutoff, max_ts]).fetchall()

            if not rows and not probes:
                return []

            q_concepts = _extract_semantic_concepts(toks) if toks else set()
            q_trivec = _build_trigram_vec(" ".join(sorted(toks))) if toks else {}
            scored: List[Tuple[float, Dict[str, Any]]] = []
            seen_txt: Set[str] = set()
            for sc, r_uid, r_cid, role, sname, ctitle, txt, ntxt, r_ts, dkey in rows:
                low_key = txt.strip().lower()[:60]
                if low_key in seen_txt:
                    continue
                row_toks = set(str(ntxt or "").split()) - _TL_STOPWORDS
                shared = toks & row_toks if toks else set()
                r_concepts = _extract_semantic_concepts(row_toks) if (q_concepts and not shared) else set()
                shared_concepts = q_concepts & r_concepts
                tri_sim = _trigram_cosine_similarity(q_trivec, _build_trigram_vec(str(ntxt or txt))) if (q_trivec and not shared and not shared_concepts) else 0.0
                if probes and not shared and not shared_concepts and tri_sim < 0.24:
                    continue
                seen_txt.add(low_key)
                age_days = max(0.0, (ref_now - float(r_ts)) / 86400.0)
                recency_w = max(0.15, 1.0 - (age_days / 16.0))
                overlap_w = (len(shared) / float(max(1, len(toks)))) if toks else 0.4
                concept_w = (len(shared_concepts) / float(max(1, len(q_concepts)))) if shared_concepts else 0.0
                role_w = 0.15 if role == "user" else 0.0
                score = overlap_w * 2.0 + concept_w * 1.4 + tri_sim * 1.1 + recency_w * 0.5 + role_w
                scored.append((
                    score,
                    {
                        "scope": sc,
                        "user_id": int(r_uid),
                        "chat_id": int(r_cid),
                        "role": role,
                        "sender_name": sname,
                        "chat_title": ctitle,
                        "text": txt,
                        "ts": float(r_ts),
                        "day_key": dkey,
                        "age_label": _format_age_label(float(r_ts), ref_now),
                    },
                ))

            scored.sort(key=lambda pair: (pair[0], pair[1]["ts"]), reverse=True)
            return [item for _, item in scored[:max(1, int(limit))]]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def get_cold_timeline_user_summary(
    *,
    user_id: int = 0,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    min_ts: float = 0.0,
    scan_limit: int = 800,
) -> Dict[str, Any]:
    """
    Analyze up to 14 days of full user chat history in SQLite (<3ms) to extract:
    - total_msgs, user_msgs, active_days
    - top recurring interest keywords across the whole chat
    - open / unanswered recent user question (if Anshika didn't answer it clearly yet)
    - earliest notable user statement & respect/conflict count
    Strictly isolates private DM rows when include_dm=False.
    """
    bkey = _tl_bot_key(bot_id)
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    dm_min_ts = float(min_ts or 0.0)

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if not include_dm:
                if chat_id and user_id:
                    scope_sql = "scope='group' AND chat_id=? AND user_id=? AND bot_id=? AND ts >= ?"
                    params: List[Any] = [int(chat_id), int(user_id), bkey, cutoff]
                elif chat_id:
                    scope_sql = "scope='group' AND chat_id=? AND bot_id=? AND ts >= ?"
                    params = [int(chat_id), bkey, cutoff]
                elif user_id:
                    scope_sql = "scope='group' AND user_id=? AND bot_id=? AND ts >= ?"
                    params = [int(user_id), bkey, cutoff]
                else:
                    return {}
            else:
                if user_id and chat_id:
                    scope_sql = "bot_id=? AND ts >= ? AND ((scope='dm' AND user_id=?) OR (scope='group' AND chat_id=?))"
                    params = [bkey, cutoff, int(user_id), int(chat_id)]
                elif user_id:
                    scope_sql = "scope='dm' AND user_id=? AND bot_id=? AND ts >= ?"
                    params = [int(user_id), bkey, cutoff]
                elif chat_id:
                    scope_sql = "scope='group' AND chat_id=? AND bot_id=? AND ts >= ?"
                    params = [int(chat_id), bkey, cutoff]
                else:
                    return {}
            if dm_min_ts > 0.0 and include_dm:
                scope_sql = f"({scope_sql}) AND (scope != 'dm' OR ts > ?)"
                params.append(dm_min_ts)

            rows = conn.execute(
                f"""
                SELECT role, text, norm_text, ts, day_key, scope
                FROM cold_timeline
                WHERE {scope_sql}
                ORDER BY ts DESC, id DESC
                LIMIT ?
                """,
                [*params, max(50, int(scan_limit))],
            ).fetchall()
            if not rows:
                return {}

            days_set: Set[str] = set()
            kw_freq: Dict[str, int] = {}
            user_msgs = 0
            pending_question = ""
            pending_topic = ""
            oldest_user_highlight = ""

            for idx_r, (role, txt, ntxt, _r_ts, dkey, sc) in enumerate(rows):
                if dkey:
                    days_set.add(str(dkey))
                if role == "user":
                    user_msgs += 1
                    clean_t = str(txt or "").strip()
                    if len(clean_t.split()) >= 4 and (not include_dm or sc == "dm" or not user_id):
                        oldest_user_highlight = clean_t[:85]
                    if idx_r <= 5 and not pending_question and (
                        "?" in clean_t
                        or re.search(r"\b(kya|kaise|kahan|kab|kyun|batao|bata\s+na|yaad\s+hai)\b", str(ntxt or ""))
                    ) and len(clean_t.split()) >= 3:
                        pending_question = clean_t[:95]
                    for w in str(ntxt or "").split():
                        if len(w) >= 4 and w not in _TL_STOPWORDS and not w.isdigit():
                            kw_freq[w] = kw_freq.get(w, 0) + 1

            top_keywords = [k for k, _ in sorted(kw_freq.items(), key=lambda kv: (-kv[1], kv[0]))[:8]]
            if top_keywords:
                pending_topic = ", ".join(top_keywords[:4])
            return {
                "total_msgs": len(rows),
                "user_msgs": user_msgs,
                "active_days": len(days_set),
                "top_keywords": top_keywords,
                "pending_topic": pending_topic,
                "pending_question": pending_question,
                "oldest_user_highlight": oldest_user_highlight,
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {}
        except Exception:
            return {}
        finally:
            _maybe_close(conn)


_DEEP_FACT_RE = re.compile(
    r"\b(mera naam|my name|main .* hu|mai .* hu|rehta hu|rehti hu|from |college|school|exam|job|office|birthday|bday|pasand|favorite|favourite|hostel|ghar|bhai|behen|sister|brother)\b",
    re.IGNORECASE,
)


def get_deep_chat_history_brief(
    *,
    user_id: int = 0,
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    now_ts: Optional[float] = None,
    min_ts: float = 0.0,
    scan_limit: int = 800,
) -> Dict[str, Any]:
    """Deep full-history scan (<3ms) extracting recurring user facts, early milestones & unanswered questions."""
    bkey = _tl_bot_key(bot_id)
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    dm_min_ts = float(min_ts or 0.0)

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if not include_dm:
                if chat_id and user_id:
                    scope_sql = "scope='group' AND chat_id=? AND user_id=? AND bot_id=? AND ts >= ?"
                    params: List[Any] = [int(chat_id), int(user_id), bkey, cutoff]
                elif chat_id:
                    scope_sql = "scope='group' AND chat_id=? AND bot_id=? AND ts >= ?"
                    params = [int(chat_id), bkey, cutoff]
                elif user_id:
                    scope_sql = "scope='group' AND user_id=? AND bot_id=? AND ts >= ?"
                    params = [int(user_id), bkey, cutoff]
                else:
                    return {}
            else:
                if user_id and chat_id:
                    scope_sql = "bot_id=? AND ts >= ? AND ((scope='dm' AND user_id=?) OR (scope='group' AND chat_id=?))"
                    params = [bkey, cutoff, int(user_id), int(chat_id)]
                elif user_id:
                    scope_sql = "scope='dm' AND user_id=? AND bot_id=? AND ts >= ?"
                    params = [int(user_id), bkey, cutoff]
                elif chat_id:
                    scope_sql = "scope='group' AND chat_id=? AND bot_id=? AND ts >= ?"
                    params = [int(chat_id), bkey, cutoff]
                else:
                    return {}
            if dm_min_ts > 0.0 and include_dm:
                scope_sql = f"({scope_sql}) AND (scope != 'dm' OR ts > ?)"
                params.append(dm_min_ts)

            rows = conn.execute(
                f"""
                SELECT role, text, ts, day_key
                FROM cold_timeline
                WHERE {scope_sql}
                ORDER BY ts DESC, id DESC
                LIMIT ?
                """,
                [*params, max(50, min(1200, int(scan_limit)))],
            ).fetchall()
            if not rows:
                return {}

            facts: List[str] = []
            seen_facts: Set[str] = set()
            unanswered: List[str] = []
            days_set: Set[str] = set()
            oldest_user_msgs: List[str] = []
            saw_bot_reply = False

            for idx_r, (role, txt, _r_ts, dkey) in enumerate(rows):
                if dkey:
                    days_set.add(str(dkey))
                if role != "user":
                    saw_bot_reply = True
                    continue
                clean_t = str(txt or "").strip()
                if len(clean_t.split()) < 3:
                    continue
                low_k = clean_t.lower()[:55]
                if _DEEP_FACT_RE.search(clean_t) and low_k not in seen_facts and len(facts) < 8:
                    seen_facts.add(low_k)
                    facts.append(clean_t[:95])
                if not saw_bot_reply and idx_r <= 8 and ("?" in clean_t) and len(unanswered) < 2:
                    unanswered.append(clean_t[:95])
                if idx_r >= max(10, len(rows) - 12) and len(oldest_user_msgs) < 3:
                    oldest_user_msgs.append(clean_t[:85])

            return {
                "total_turns_analyzed": len(rows),
                "active_days": len(days_set),
                "extracted_facts": facts,
                "unanswered_questions": unanswered,
                "early_milestones": list(reversed(oldest_user_msgs)),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {}
        except Exception:
            return {}
        finally:
            _maybe_close(conn)


def export_14d_timeline_bucket_rows(
    bucket_id: int,
    *,
    now_ts: Optional[float] = None,
    max_rows: int = 4500,
) -> List[Dict[str, Any]]:
    """Export compact non-expired (<=14d) timeline rows fairly across every user & group in bucket_id (0..9)."""
    b_int = abs(int(bucket_id)) % 10
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    budget = max(100, int(max_rows))

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            entities = conn.execute(
                """
                SELECT scope,
                       CASE WHEN scope = 'dm' OR chat_id = 0 THEN user_id ELSE chat_id END AS eid,
                       bot_id,
                       MAX(ts) AS last_ts
                FROM cold_timeline
                WHERE ts >= ?
                  AND (CASE WHEN scope = 'dm' OR chat_id = 0 THEN ABS(user_id) ELSE ABS(chat_id) END) % 10 = ?
                GROUP BY scope, eid, bot_id
                ORDER BY last_ts DESC
                LIMIT 300
                """,
                (cutoff, b_int),
            ).fetchall()

            rows: List[Tuple[Any, ...]] = []
            if len(entities) <= 1:
                rows = conn.execute(
                    """
                    SELECT scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, ts, id
                    FROM cold_timeline
                    WHERE ts >= ?
                      AND (CASE WHEN scope = 'dm' OR chat_id = 0 THEN ABS(user_id) ELSE ABS(chat_id) END) % 10 = ?
                    ORDER BY ts DESC, id DESC
                    LIMIT ?
                    """,
                    (cutoff, b_int, budget),
                ).fetchall()
            else:
                per_cap = max(24, min(500, budget // len(entities)))
                for e_sc, eid, e_bid, _last_ts in entities:
                    if e_sc == "dm":
                        sub = conn.execute(
                            """
                            SELECT scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, ts, id
                            FROM cold_timeline
                            WHERE scope='dm' AND user_id=? AND bot_id=? AND ts >= ?
                            ORDER BY ts DESC, id DESC
                            LIMIT ?
                            """,
                            (int(eid), str(e_bid), cutoff, per_cap),
                        ).fetchall()
                    else:
                        sub = conn.execute(
                            """
                            SELECT scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, ts, id
                            FROM cold_timeline
                            WHERE scope='group' AND chat_id=? AND bot_id=? AND ts >= ?
                            ORDER BY ts DESC, id DESC
                            LIMIT ?
                            """,
                            (int(eid), str(e_bid), cutoff, per_cap),
                        ).fetchall()
                    rows.extend(sub)
                rows.sort(key=lambda r: (float(r[8]), int(r[9])), reverse=True)
                rows = rows[:budget]

            out: List[Dict[str, Any]] = []
            for r in reversed(rows):
                sc, uid, cid, bid, role, sname, ctitle, txt, r_ts = r[:9]
                rec: Dict[str, Any] = {
                    "s": "g" if sc == "group" else "d",
                    "u": int(uid),
                    "r": "u" if role == "user" else "a",
                    "tx": str(txt)[:240],
                    "ts": int(round(float(r_ts))),
                }
                if cid:
                    rec["c"] = int(cid)
                if bid and bid != "main":
                    rec["b"] = str(bid)
                if sname:
                    rec["n"] = str(sname)[:28]
                if ctitle:
                    rec["ti"] = str(ctitle)[:36]
                out.append(rec)
            return out
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def import_14d_timeline_bucket_rows(
    rows: List[Dict[str, Any]],
    *,
    now_ts: Optional[float] = None,
    forget_ts_map: Optional[Dict[Tuple[int, str], float]] = None,
) -> int:
    """Import compact gzip bucket rows restored from Telegram #TIMELINE_BUCKET into SQLite without duplicates."""
    if not rows:
        return 0
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    inserted = 0

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            for rec in rows:
                if not isinstance(rec, dict):
                    continue
                txt = str(rec.get("tx") or rec.get("text") or "").strip()[:260]
                if not txt:
                    continue
                r_ts = float(rec.get("ts") or 0.0)
                if r_ts < cutoff:
                    continue
                sc = "group" if str(rec.get("s") or "").lower().startswith("g") else "dm"
                uid = int(rec.get("u") or 0)
                cid = int(rec.get("c") or 0)
                if sc == "dm" and uid <= 0:
                    continue
                if sc == "group" and cid == 0 and uid <= 0:
                    continue
                bkey = str(rec.get("b") or "main")
                if sc == "dm":
                    f_ts = 0.0
                    if forget_ts_map:
                        f_ts = max(
                            f_ts,
                            float(forget_ts_map.get((uid, bkey)) or 0.0),
                            float(forget_ts_map.get((uid, "*")) or 0.0),
                        )
                    f_ts = max(f_ts, get_dm_forget_ts_cold(uid, bot_id=bkey))
                    if f_ts > 0.0 and r_ts <= f_ts:
                        continue
                role = "user" if str(rec.get("r") or "u").lower().startswith("u") else "anshika"
                sname = str(rec.get("n") or "")[:32]
                ctitle = str(rec.get("ti") or "")[:42]
                dkey = _ist_day_key(r_ts)
                ntext = _tl_norm(txt)

                exists = conn.execute(
                    """
                    SELECT 1 FROM cold_timeline
                    WHERE scope=? AND user_id=? AND chat_id=? AND bot_id=? AND role=? AND text=? AND ABS(ts - ?) <= 5
                    LIMIT 1
                    """,
                    (sc, uid, cid, bkey, role, txt, r_ts),
                ).fetchone()
                if exists:
                    continue

                conn.execute(
                    """
                    INSERT INTO cold_timeline (scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, norm_text, ts, day_key)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (sc, uid, cid, bkey, role, sname, ctitle, txt, ntext, r_ts, dkey),
                )
                entity_id = uid if sc == "dm" else cid
                _update_digest_row(
                    conn,
                    scope=sc,
                    entity_id=entity_id,
                    bot_key=bkey,
                    day_key=dkey,
                    title=ctitle if sc == "group" else sname,
                    text=txt,
                    role=role,
                    ts=r_ts,
                )
                inserted += 1
            if inserted:
                conn.commit()
            return inserted
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        except Exception:
            return 0
        finally:
            _maybe_close(conn)


# Explicit policy (Issue 9e): DM /forget erases all private DM & user-keyed rows for (user_id, bot_id)
# and retains shared group-scope rows (scope='group' in cold_timeline/cold_digests/cold_lifetime_summaries/
# cold_rolling_archive) because group chat history is shared multi-user context.
GROUP_COLD_ROW_POLICY = "retain_shared_group_context"

# Durable SQLite DM forget tombstone cache (unlimited entries; survives >5000 forgets & restarts) (Issue 9g)
_DM_FORGET_COLD_CACHE: Dict[str, float] = {}
_DM_FORGET_COLD_CACHE_PATH: Optional[str] = None


def clear_dm_forget_cache() -> None:
    global _DM_FORGET_COLD_CACHE_PATH
    _DM_FORGET_COLD_CACHE.clear()
    _DM_FORGET_COLD_CACHE_PATH = None


def _ensure_dm_forget_cold_loaded() -> Dict[str, float]:
    global _DM_FORGET_COLD_CACHE_PATH
    cur_path = str(get_cold_db_path())
    if _DM_FORGET_COLD_CACHE_PATH == cur_path:
        return _DM_FORGET_COLD_CACHE
    _DM_FORGET_COLD_CACHE.clear()
    saved = load_evolution_meta("dm_forget_timestamps")
    if isinstance(saved, dict):
        for k, v in saved.items():
            try:
                _DM_FORGET_COLD_CACHE[str(k)] = float(v or 0.0)
            except (TypeError, ValueError):
                continue
    _DM_FORGET_COLD_CACHE_PATH = cur_path
    return _DM_FORGET_COLD_CACHE


def _ensure_cold_dm_forgets_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_dm_forgets (
            scope_key TEXT PRIMARY KEY,
            bot_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            forgotten_at REAL NOT NULL
        )
        """
    )


def _norm_forget_bot_key(bot_id: Optional[Any]) -> str:
    if bot_id in (None, "", 0, "0", "main"):
        return "main"
    return _tl_bot_key(bot_id)


def record_dm_forget_ts_cold(user_id: int, ts: float, *, bot_id: Optional[Any] = None) -> bool:
    """O(1) durable /forget timestamp write in indexed SQLite table cold_dm_forgets with no eviction cap (9r(8)/9r2(a))."""
    if not user_id:
        return False
    uid = int(user_id)
    bkey = _norm_forget_bot_key(bot_id)
    ts_val = float(ts or time.time())
    scoped_k = f"{bkey}:{uid}"
    cache = _ensure_dm_forget_cold_loaded()
    cache[scoped_k] = max(float(cache.get(scoped_k, 0.0) or 0.0), ts_val)
    if bkey == "main":
        cache[str(uid)] = max(float(cache.get(str(uid), 0.0) or 0.0), ts_val)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_cold_dm_forgets_table(conn)
            conn.execute(
                "INSERT INTO cold_dm_forgets (scope_key, bot_id, user_id, forgotten_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(scope_key) DO UPDATE SET forgotten_at = MAX(cold_dm_forgets.forgotten_at, excluded.forgotten_at)",
                (scoped_k, bkey, uid, ts_val),
            )
            if bkey == "main":
                conn.execute(
                    "INSERT INTO cold_dm_forgets (scope_key, bot_id, user_id, forgotten_at) VALUES (?, ?, ?, ?) "
                    "ON CONFLICT(scope_key) DO UPDATE SET forgotten_at = MAX(cold_dm_forgets.forgotten_at, excluded.forgotten_at)",
                    (str(uid), "main", uid, ts_val),
                )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def get_dm_forget_ts_cold(user_id: int, *, bot_id: Optional[Any] = None) -> float:
    """O(1) lookup of durable SQLite /forget timestamp for (user_id, bot_id), 0.0 if never forgotten (9r(8)/9r2(a))."""
    if not user_id:
        return 0.0
    uid = int(user_id)
    bkey = _norm_forget_bot_key(bot_id)
    cache = _ensure_dm_forget_cold_loaded()
    best = float(cache.get(f"{bkey}:{uid}", 0.0) or 0.0)
    if bkey == "main":
        best = max(best, float(cache.get(str(uid), 0.0) or 0.0))
    if best > 0.0:
        return best
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_cold_dm_forgets_table(conn)
            keys = (f"{bkey}:{uid}", str(uid)) if bkey == "main" else (f"{bkey}:{uid}",)
            ph = ",".join("?" for _ in keys)
            row = conn.execute(
                f"SELECT MAX(forgotten_at) FROM cold_dm_forgets WHERE scope_key IN ({ph})",
                keys,
            ).fetchone()
            val = float(row[0] or 0.0) if row and row[0] is not None else 0.0
            if val > 0.0:
                cache[f"{bkey}:{uid}"] = val
            return val
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0.0
        finally:
            _maybe_close(conn)


def get_dm_forget_ts_sync(user_id: int, *, bot_id: Optional[Any] = None) -> float:
    """Sync /forget tombstone lookup consulting RAM, SQLite cold_dm_forgets, and real tg_archive_db (9r3(g))."""
    if not user_id:
        return 0.0
    uid = int(user_id)
    bkey = _norm_forget_bot_key(bot_id)
    best = get_dm_forget_ts_cold(uid, bot_id=bkey)
    keys = {f"{bkey}:{uid}"}
    if bkey == "main":
        keys.update({f"0:{uid}", f"None:{uid}"})
    try:
        import inspect as _inspect
        from nexichat.database import chatbot as _cb_mod
        # 1. Consult RAM _DM_FORGET_TIMESTAMPS
        _ram_ts = getattr(_cb_mod, "_DM_FORGET_TIMESTAMPS", None)
        if isinstance(_ram_ts, dict):
            _ck = _cb_mod._scoped_key(uid, None if bkey == "main" else bkey)
            best = max(best, float(_ram_ts.get(_ck, 0.0) or 0.0))
        # 2. Consult real tg_archive_db + shard collections synchronously (InMemoryCollection._docs or sync pymongo)
        _tg_cols = []
        if hasattr(_cb_mod, "_iter_user_shard_read_cols") and hasattr(_cb_mod, "tg_archive_db"):
            _tg_cols = list(_cb_mod._iter_user_shard_read_cols("tg_archive", _cb_mod.tg_archive_db, uid))
        elif hasattr(_cb_mod, "tg_archive_db") and _cb_mod.tg_archive_db is not None:
            _tg_cols = [_cb_mod.tg_archive_db]
        for tg_col in _tg_cols:
            if tg_col is None:
                continue
            _docs = getattr(tg_col, "_data", None)
            if not isinstance(_docs, list):
                _docs = getattr(tg_col, "_docs", None)
            if isinstance(_docs, list):
                for _d in list(_docs):
                    if isinstance(_d, dict) and _d.get("_meta") == "dm_forget" and _d.get("scope_key") in keys:
                        best = max(best, float(_d.get("ts") or 0.0))
            elif hasattr(tg_col, "find_one") and not _inspect.iscoroutinefunction(tg_col.find_one):
                _mod_name = type(tg_col).__module__.lower()
                if "motor" not in _mod_name:
                    for sk in keys:
                        doc = tg_col.find_one({"_meta": "dm_forget", "scope_key": sk})
                        if isinstance(doc, dict):
                            best = max(best, float(doc.get("ts") or 0.0))
    except Exception:
        pass
    return best


def delete_user_tg_retry_queue(user_id: int, *, bot_id: Optional[Any] = None) -> int:
    """Delete queued dm_chat_upload retry rows for a forgotten user (bot-scoped when bot_id given) (9r(5))."""
    if not user_id:
        return 0
    import json as _json
    uid = int(user_id)
    is_global = bot_id is None or bot_id == "all"
    def _norm_retry_bkey(v: Optional[Any]) -> str:
        return "main" if v in (None, "", 0, "0", "main") else str(v).strip()
    req_bkey = _norm_retry_bkey(bot_id) if not is_global else None
    deleted_ids: List[int] = []
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute(
                "SELECT id, payload_json FROM tg_retry_queue WHERE op_type = 'dm_chat_upload' LIMIT 500"
            ).fetchall()
            for r in rows:
                try:
                    pl = _json.loads(r[1] or "{}")
                except Exception:
                    continue
                if int(pl.get("user_id") or 0) != uid:
                    continue
                if req_bkey is not None and _norm_retry_bkey(pl.get("bot_id")) != req_bkey:
                    continue
                deleted_ids.append(int(r[0]))
            if deleted_ids:
                ph = ",".join("?" for _ in deleted_ids)
                conn.execute(f"DELETE FROM tg_retry_queue WHERE id IN ({ph})", deleted_ids)
                conn.commit()
            return len(deleted_ids)
        except sqlite3.Error:
            _invalidate_conn(conn)
            raise
        finally:
            _maybe_close(conn)


# Tuple format: (table_name, sql, param_mode)
# param_mode:
#   "bot_str"    -> (uid, bkey_str)        for tables with TEXT bot_id ('main' or str(bot_id))
#   "bot_int"    -> (uid, bot_id_int)      for tables with INTEGER bot_id (0 for main)
#   "scope_key"  -> (f"user:{uid}", f"dm:{uid}", f"{bkey}:{uid}") for cold_personality_prefs
#   "entity_key" -> (str(uid), f"%:{uid}", f"{uid}:%") for cold_sync_outbox
#   "global_uid" -> (uid,)                 tables without bot_id column; erased ONLY on main/global forget (never wiped by clone forget)
USER_KEYED_COLD_TABLES = (
    ("cold_timeline", "DELETE FROM cold_timeline WHERE scope='dm' AND user_id=? AND bot_id=?", "bot_str"),
    ("cold_digests", "DELETE FROM cold_digests WHERE scope='dm' AND entity_id=? AND bot_id=?", "bot_str"),
    ("cold_lifetime_summaries", "DELETE FROM cold_lifetime_summaries WHERE scope='dm' AND entity_id=? AND bot_id=?", "bot_str"),
    ("cold_rolling_archive", "DELETE FROM cold_rolling_archive WHERE scope='dm' AND entity_id=? AND bot_id=?", "bot_str"),
    ("cold_expired_archive", "DELETE FROM cold_expired_archive WHERE bot_id=? AND ((scope='dm' AND entity_id=?) OR (scope='group' AND (payload_json LIKE '%\"user_id\":' || ? || ',%' OR payload_json LIKE '%\"user_id\":' || ? || '}%')))", "exp_arc"),
    ("cold_comfort_boundaries", "DELETE FROM cold_comfort_boundaries WHERE user_id=? AND bot_id=?", "bot_str"),
    ("cold_relationship_profiles", "DELETE FROM cold_relationship_profiles WHERE user_id=? AND bot_id=?", "bot_str"),
    ("cold_emotional_context", "DELETE FROM cold_emotional_context WHERE user_id=? AND bot_id=?", "bot_str"),
    ("cold_proactive_checkins", "DELETE FROM cold_proactive_checkins WHERE user_id=? AND bot_id=?", "bot_str"),
    ("userbot_acl", "DELETE FROM userbot_acl WHERE user_id=? AND bot_id=?", "bot_int"),
    ("userbot_contact_memory_scoped", "DELETE FROM userbot_contact_memory_scoped WHERE user_id=? AND bot_id=?", "bot_str"),
    ("cold_personality_prefs", "DELETE FROM cold_personality_prefs WHERE scope_key IN (?, ?, ?)", "scope_key"),
    ("cold_sync_outbox", "DELETE FROM cold_sync_outbox WHERE entity_key=? OR entity_key LIKE ? OR entity_key LIKE ?", "entity_key"),
    ("cold_semantic_memories", "DELETE FROM cold_semantic_memories WHERE user_id=? AND scope='dm' AND bot_id=?", "bot_str"),
    ("cold_relationship_state", "DELETE FROM cold_relationship_state WHERE user_id=? AND bot_id=?", "bot_str_zero"),
    ("cold_self_learning", "DELETE FROM cold_self_learning WHERE user_id=?", "global_uid"),
    ("cold_self_learning_scoped", "DELETE FROM cold_self_learning_scoped WHERE user_id=? AND bot_id=?", "bot_str"),
    ("cold_checkin_prefs", "DELETE FROM cold_checkin_prefs WHERE user_id=? AND bot_id=?", "bot_int"),
    ("userbot_contact_memory", "DELETE FROM userbot_contact_memory WHERE user_id=?", "global_uid"),
)

# Explicit registry of non-user-keyed / system / separate-store SQLite tables for audit coverage (Issue 9e)
NON_USER_KEYED_COLD_TABLES = (
    "cold_replies",
    "cold_qa",
    "quarantine_replies",
    "cold_learning_metrics",
    "tg_retry_queue",
    "cold_evolution_meta",
    "schema_version",
    "schema_migrations",
    "cold_dm_forgets",
)

SEPARATE_STORE_USER_TABLES = (
    "cold_offline_vault",
    "message_annotations",
    "conversation_turn_annotations",
    "reaction_history",
    "user_reaction_preferences",
    "user_reaction_preferences_v2",
    "conversation_events",
    "user_conversation_prefs",
    "pending_message_batches",
    "processed_message_ids",
)


def clear_user_cold_timeline(user_id: int, bot_id: Optional[Any] = None) -> int:
    """Erase a user's private DM timeline, derived archives, and user-keyed cold tables scoped by bot_id (U4-2/Issue 9e-f)."""
    if not user_id:
        return 0
    bkey = _tl_bot_key(bot_id)
    is_main_forget = bkey == "main"
    bid_int = 0 if is_main_forget else (int(bot_id) if str(bot_id).lstrip("-").isdigit() else 0)
    uid = int(user_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_semantic_bot_id_column(conn)
            try:
                _ensure_rel_state_bot_scope(conn)
            except Exception:
                pass
            total_deleted = 0
            _rel_bkey = "0" if is_main_forget else str(bid_int if bid_int else bkey)
            for _tbl, sql, mode in USER_KEYED_COLD_TABLES:
                if mode == "global_uid" and not is_main_forget:
                    # Issue 9f: Clone forget must NOT wipe main/global rows in tables without a bot_id column
                    continue
                try:
                    if mode == "exp_arc":
                        params = (bkey, uid, str(uid), str(uid))
                    elif mode == "bot_str":
                        params = (uid, bkey)
                    elif mode == "bot_str_zero":
                        params = (uid, _rel_bkey)
                    elif mode == "bot_int":
                        params = (uid, bid_int)
                    elif mode == "scope_key":
                        params = (f"user:{uid}", f"dm:{uid}", f"{bkey}:{uid}") if is_main_forget else (f"{bkey}:{uid}", f"{bkey}:{uid}", f"{bkey}:{uid}")
                    elif mode == "entity_key":
                        params = (str(uid), f"%:{uid}", f"{uid}:%")
                    else:
                        params = (uid,)
                    c = conn.execute(sql, params)
                    if _tbl == "cold_timeline":
                        total_deleted = int(c.rowcount or 0)
                except sqlite3.OperationalError:
                    pass
            conn.commit()
            return total_deleted
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        except Exception:
            return 0
        finally:
            _maybe_close(conn)




def _ensure_full_fidelity_archive_table(conn: sqlite3.Connection) -> None:
    """Ensure full-fidelity archive table exists so expired rows are never lossy-truncated (R4-Reg3/R5-Reg4/U4-3/D4-R3)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_expired_archive (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source_table TEXT NOT NULL,
            orig_id INTEGER NOT NULL DEFAULT 0,
            scope TEXT NOT NULL DEFAULT 'dm',
            entity_id INTEGER NOT NULL DEFAULT 0,
            bot_id TEXT NOT NULL DEFAULT 'main',
            day_key TEXT NOT NULL DEFAULT '',
            payload_json TEXT NOT NULL,
            archived_ts REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_exp_arc_entity ON cold_expired_archive(entity_id, bot_id, source_table)")
    try:
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_cold_exp_arc_uniq "
            "ON cold_expired_archive(source_table, orig_id, scope, entity_id, bot_id)"
        )
    except sqlite3.IntegrityError:
        conn.execute(
            "DELETE FROM cold_expired_archive WHERE id NOT IN ("
            "SELECT MIN(id) FROM cold_expired_archive GROUP BY source_table, orig_id, scope, entity_id, bot_id)"
        )
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_cold_exp_arc_uniq "
            "ON cold_expired_archive(source_table, orig_id, scope, entity_id, bot_id)"
        )


def archive_expired_timeline_rows(rows: List[Dict[str, Any]]) -> bool:
    """Persist ALL expired timeline/digest rows with full fidelity into cold_expired_archive + rolling summary (U4-3/D4-R3)."""
    if not rows:
        return True
    import json as _json
    with _lock:
        try:
            conn = _connect()
            _ensure_full_fidelity_archive_table(conn)
            now = time.time()
            full_rows: List[Tuple[str, int, str, int, str, str, str, float]] = []
            grouped: Dict[Tuple[str, int, str, str], Tuple[List[str], int]] = {}
            for r in rows:
                is_digest = r.get("table") == "cold_digests"
                src_tbl = "cold_digests" if is_digest else "cold_timeline"
                orig_id = int(r.get("rowid") or r.get("id") or 0)
                scope = str(r.get("scope") or "dm")
                if is_digest:
                    entity_id = int(r.get("entity_id") or 0)
                    bot_id = str(r.get("bot_id") or "main")
                    day_key = str(r.get("day_key") or time.strftime("%Y-%m-%d", time.gmtime(now)))
                    snippet = (
                        str(r.get("title") or "") + " " + str(r.get("highlights") or "") + " " + str(r.get("keywords") or "")
                    ).strip()[:240]
                    cnt = max(1, int(r.get("msg_count") or 1))
                else:
                    entity_id = (
                        int(r.get("chat_id") or r.get("user_id") or 0)
                        if scope == "group"
                        else int(r.get("user_id") or r.get("chat_id") or 0)
                    )
                    bot_id = str(r.get("bot_id") or "main")
                    ts = float(r.get("ts") or now)
                    day_key = str(r.get("day_key") or time.strftime("%Y-%m-%d", time.gmtime(ts)))
                    snippet = str(r.get("text") or "").strip()[:240]
                    cnt = 1
                p_json = _json.dumps(r, ensure_ascii=False, separators=(",", ":"), default=str)
                full_rows.append((src_tbl, orig_id, scope, entity_id, bot_id, day_key, p_json, now))
                if snippet:
                    key = (scope, entity_id, bot_id, day_key)
                    if key not in grouped:
                        grouped[key] = ([], 0)
                    parts, prev_cnt = grouped[key]
                    if len(parts) < 18:
                        parts.append(snippet)
                    grouped[key] = (parts, prev_cnt + cnt)
            if full_rows:
                conn.executemany(
                    "INSERT OR IGNORE INTO cold_expired_archive "
                    "(source_table, orig_id, scope, entity_id, bot_id, day_key, payload_json, archived_ts) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    full_rows,
                )
            if grouped:
                to_upsert = [
                    (scope, entity_id, bot_id, day_key, " | ".join(parts)[:1800], cnt, now)
                    for (scope, entity_id, bot_id, day_key), (parts, cnt) in grouped.items()
                ]
                conn.executemany(
                    "INSERT INTO cold_rolling_archive (scope, entity_id, bot_id, day_key, summary_text, msg_count, archived_ts) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT(scope, entity_id, bot_id, day_key) DO UPDATE SET "
                    "summary_text=substr(summary_text || ' | ' || excluded.summary_text, 1, 1800), "
                    "msg_count=msg_count+excluded.msg_count, archived_ts=excluded.archived_ts",
                    to_upsert,
                )
            conn.commit()
            return True
        except Exception as _ex:
            logger.warning("archive_expired_timeline_rows failed: %s", _ex)
            return False


def prune_expired_timeline(
    *,
    now_ts: Optional[float] = None,
    archive_fn: Optional[Callable[[List[Dict[str, Any]]], Any]] = None,
) -> int:
    """Archive-then-delete rows strictly older than 14 days (U4-3/V4-9/D4-R3).

    When ``archive_fn`` is supplied, expired rows are exported first; if archiving
    raises or returns falsy, the DELETE is aborted and 0 is returned.
    """
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    eff_archive_fn = archive_fn if callable(archive_fn) else archive_expired_timeline_rows
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if callable(eff_archive_fn):
                deleted_total = 0
                # Loop in bounded batches so >5000 expired rows are ALL archived before deletion (never deleting unarchived overflow)
                while True:
                    rows = conn.execute(
                        "SELECT id, scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, norm_text, day_key, ts, source_msg_id "
                        "FROM cold_timeline WHERE ts < ? ORDER BY ts ASC LIMIT 5000",
                        (cutoff,),
                    ).fetchall()
                    if not rows:
                        break
                    expired_payload = [
                        {
                            "id": r[0],
                            "scope": r[1],
                            "user_id": r[2],
                            "chat_id": r[3],
                            "bot_id": r[4],
                            "role": r[5],
                            "sender_name": r[6],
                            "chat_title": r[7],
                            "text": r[8],
                            "norm_text": r[9],
                            "day_key": r[10],
                            "ts": r[11],
                            "source_msg_id": r[12],
                        }
                        for r in rows
                    ]
                    try:
                        archived_ok = bool(eff_archive_fn(expired_payload))
                    except Exception as _ae:
                        logger.warning("prune_expired_timeline archive_fn raised (%s); aborting delete (U4-3/D4-R3).", _ae)
                        conn.commit()
                        return deleted_total
                    if not archived_ok:
                        logger.warning("prune_expired_timeline archive_fn returned False; aborting delete (U4-3/D4-R3).")
                        conn.commit()
                        return deleted_total
                    archived_ids = [r[0] for r in rows]
                    for i in range(0, len(archived_ids), 500):
                        batch = archived_ids[i : i + 500]
                        placeholders = ",".join("?" for _ in batch)
                        cur = conn.execute(f"DELETE FROM cold_timeline WHERE id IN ({placeholders})", batch)
                        deleted_total += int(cur.rowcount or 0)
                    conn.commit()
                    if len(rows) < 5000:
                        break
                # Archive expired cold_digests before deleting them (never delete unarchived digests!)
                while True:
                    d_rows = conn.execute(
                        "SELECT rowid, scope, entity_id, bot_id, day_key, title, highlights, keywords, msg_count, updated_ts FROM cold_digests WHERE updated_ts < ? ORDER BY updated_ts ASC LIMIT 5000",
                        (cutoff,),
                    ).fetchall()
                    if not d_rows:
                        break
                    d_payload = [
                        {
                            "table": "cold_digests",
                            "rowid": r[0],
                            "scope": r[1],
                            "entity_id": r[2],
                            "bot_id": r[3],
                            "day_key": r[4],
                            "title": r[5],
                            "highlights": r[6],
                            "keywords": r[7],
                            "msg_count": r[8],
                            "updated_ts": r[9],
                        }
                        for r in d_rows
                    ]
                    try:
                        d_ok = bool(eff_archive_fn(d_payload))
                    except Exception as _dae:
                        logger.warning("prune_expired_timeline digest archive_fn raised (%s); retaining expired digests.", _dae)
                        break
                    if not d_ok:
                        logger.warning("prune_expired_timeline digest archive_fn returned False; retaining expired digests.")
                        break
                    d_ids = [r[0] for r in d_rows]
                    for i in range(0, len(d_ids), 500):
                        batch = d_ids[i : i + 500]
                        placeholders = ",".join("?" for _ in batch)
                        conn.execute(f"DELETE FROM cold_digests WHERE rowid IN ({placeholders})", batch)
                    conn.commit()
                    if len(d_rows) < 5000:
                        break
                return deleted_total
            # Without archive_fn, delegate to archive-preserving curation first rather than raw unarchived deletion
            cur = conn.execute("DELETE FROM cold_timeline WHERE ts < ?", (cutoff,))
            conn.execute("DELETE FROM cold_digests WHERE updated_ts < ?", (cutoff,))
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        except Exception:
            return 0
        finally:
            _maybe_close(conn)


def count_cold_timeline() -> Tuple[int, int, int]:
    """Return (dm_turns_14d, group_turns_14d, digest_days) stored locally."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            dm_cnt = conn.execute("SELECT COUNT(*) FROM cold_timeline WHERE scope='dm'").fetchone()[0]
            grp_cnt = conn.execute("SELECT COUNT(*) FROM cold_timeline WHERE scope='group'").fetchone()[0]
            dig_cnt = conn.execute("SELECT COUNT(*) FROM cold_digests").fetchone()[0]
            return (int(dm_cnt), int(grp_cnt), int(dig_cnt))
        except sqlite3.Error:
            _invalidate_conn(conn)
            return (0, 0, 0)
        except Exception:
            return (0, 0, 0)
        finally:
            _maybe_close(conn)


def curate_cold_store(
    reply_valid_fn: Optional[Callable[[str, str, str], bool]] = None,
    qa_valid_fn: Optional[Callable[[str, str], bool]] = None,
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, int]:
    """
    Nightly / periodic SQLite Cold Store self-curation:
    - Prunes downvoted (score <= -2) or invalid learned replies and Q&A rows.
    - Expires stale quarantine rows older than 7 days and timeline rows older than 14 days.
    """
    ref_now = float(now_ts if now_ts is not None else time.time())
    tl_cutoff = ref_now - TIMELINE_RETENTION_SEC
    q_cutoff = ref_now - (7 * 86400)
    stats = {"replies_removed": 0, "qa_removed": 0, "quarantine_removed": 0, "timeline_removed": 0}

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            cur_bad = conn.execute(
                "DELETE FROM cold_replies WHERE source != 'manual' AND score <= -2"
            )
            stats["replies_removed"] += int(cur_bad.rowcount or 0)

            if reply_valid_fn is not None:
                bad_keys: List[Tuple[str, str]] = []
                for w, c, src in conn.execute("SELECT word, content, source FROM cold_replies LIMIT 50000"):
                    if not reply_valid_fn(str(w or ""), str(c or ""), str(src or "group")):
                        bad_keys.append((w, c))
                if bad_keys:
                    conn.executemany("DELETE FROM cold_replies WHERE word=? AND content=?", bad_keys)
                    stats["replies_removed"] += len(bad_keys)

            if qa_valid_fn is not None:
                bad_qa: List[str] = []
                for qn, qr, ans in conn.execute("SELECT q_norm, q_raw, a FROM cold_qa LIMIT 50000"):
                    if not qa_valid_fn(str(qr or qn or ""), str(ans or "")):
                        bad_qa.append(qn)
                if bad_qa:
                    conn.executemany("DELETE FROM cold_qa WHERE q_norm=?", [(q,) for q in bad_qa])
                    stats["qa_removed"] += len(bad_qa)

            cur_q = conn.execute("DELETE FROM quarantine_replies WHERE updated_at > 0 AND updated_at < ?", (q_cutoff,))
            stats["quarantine_removed"] = int(cur_q.rowcount or 0)

            # U4-3 / R5-Reg4: Archive-then-delete with FULL FIDELITY into cold_expired_archive BEFORE deleting any row
            _ensure_full_fidelity_archive_table(conn)
            import json as _cjson
            archived_digest_rowids: List[Tuple[int]] = []
            try:
                expiring = conn.execute(
                    "SELECT rowid, scope, entity_id, bot_id, day_key, title, highlights, keywords, msg_count, updated_ts "
                    "FROM cold_digests WHERE updated_ts < ? ORDER BY day_key ASC LIMIT 5000",
                    (tl_cutoff,),
                ).fetchall()
                for rid, sc, eid, bid, dkey, title, hl, kw, mcnt, uts in expiring:
                    d_obj = {
                        "table": "cold_digests", "rowid": int(rid), "scope": str(sc or "dm"),
                        "entity_id": int(eid or 0), "bot_id": str(bid or "main"), "day_key": str(dkey or ""),
                        "title": title, "highlights": hl, "keywords": kw, "msg_count": int(mcnt or 0), "updated_ts": uts,
                    }
                    conn.execute(
                        "INSERT OR IGNORE INTO cold_expired_archive "
                        "(source_table, orig_id, scope, entity_id, bot_id, day_key, payload_json, archived_ts) "
                        "VALUES ('cold_digests', ?, ?, ?, ?, ?, ?, ?)",
                        (int(rid), str(sc or "dm"), int(eid or 0), str(bid or "main"), str(dkey or ""),
                         _cjson.dumps(d_obj, ensure_ascii=False, separators=(",", ":"), default=str), ref_now),
                    )
                    piece = (str(hl or "").strip() or str(kw or "").strip())[:160]
                    if piece:
                        chunk = f"[{dkey}] {piece}"
                        prev = conn.execute(
                            "SELECT summary_text, total_days FROM cold_lifetime_summaries WHERE scope=? AND entity_id=? AND bot_id=?",
                            (sc, int(eid), str(bid or "main")),
                        ).fetchone()
                        if prev:
                            old_txt = str(prev[0] or "")
                            old_days = int(prev[1] or 0)
                            if f"[{dkey}]" not in old_txt:
                                merged_txt = (f"{old_txt} | {chunk}" if old_txt else chunk)[-1800:]
                                conn.execute(
                                    "UPDATE cold_lifetime_summaries SET summary_text=?, total_days=?, updated_ts=? WHERE scope=? AND entity_id=? AND bot_id=?",
                                    (merged_txt, old_days + 1, ref_now, sc, int(eid), str(bid or "main")),
                                )
                        else:
                            conn.execute(
                                "INSERT OR REPLACE INTO cold_lifetime_summaries (scope, entity_id, bot_id, summary_text, total_days, updated_ts) VALUES (?, ?, ?, ?, 1, ?)",
                                (sc, int(eid), str(bid or "main"), chunk[:1800], ref_now),
                            )
                    archived_digest_rowids.append((int(rid),))
            except Exception as _ru_ex:
                archived_digest_rowids = []
                logger.warning("Lifetime digest roll-up failed; skipping digest deletion: %s", _ru_ex)

            archived_days = 0
            archived_tl_rowids: List[Tuple[int]] = []
            try:
                exp_tl = conn.execute(
                    """
                    SELECT rowid, id, scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, norm_text, day_key, ts, source_msg_id
                    FROM cold_timeline
                    WHERE ts < ?
                    ORDER BY ts ASC
                    LIMIT 10000
                    """,
                    (tl_cutoff,),
                ).fetchall()
                day_buckets: Dict[Tuple[str, int, str, str], List[str]] = {}
                batch_rowids: List[Tuple[int]] = []
                full_tl_rows = []
                for rid, tid, sc, uid, cid, bid, role, sname, ctitle, txt, ntxt, dk, ts_val, smid in exp_tl:
                    scope_s = str(sc or "dm")
                    entity_id = int(cid or uid or 0) if scope_s == "group" else int(uid or cid or 0)
                    dkey = str(dk or datetime.fromtimestamp(float(ts_val or 0.0), tz=_IST_TZ).strftime("%Y-%m-%d"))
                    bkey = (scope_s, entity_id, str(bid or "main"), dkey)
                    t_obj = {
                        "id": int(tid or rid), "scope": scope_s, "user_id": uid, "chat_id": cid,
                        "bot_id": str(bid or "main"), "role": role, "sender_name": sname, "chat_title": ctitle,
                        "text": txt, "norm_text": ntxt, "day_key": dkey, "ts": ts_val, "source_msg_id": smid,
                    }
                    full_tl_rows.append((
                        "cold_timeline", int(tid or rid), scope_s, entity_id, str(bid or "main"), dkey,
                        _cjson.dumps(t_obj, ensure_ascii=False, separators=(",", ":"), default=str), ref_now,
                    ))
                    clean_line = f"{str(sname or role or 'user')[:20]}: {str(txt or '').strip()[:120]}"
                    if clean_line.strip():
                        day_buckets.setdefault(bkey, []).append(clean_line)
                    batch_rowids.append((int(rid),))
                if full_tl_rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO cold_expired_archive "
                        "(source_table, orig_id, scope, entity_id, bot_id, day_key, payload_json, archived_ts) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        full_tl_rows,
                    )
                for (sc, eid, bid, dkey), lines in day_buckets.items():
                    snippet = " | ".join(lines[:18])[:1600]
                    conn.execute(
                        """
                        INSERT INTO cold_rolling_archive (scope, entity_id, bot_id, day_key, summary_text, msg_count, archived_ts)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(scope, entity_id, bot_id, day_key) DO UPDATE SET
                            summary_text = CASE
                                WHEN length(cold_rolling_archive.summary_text) < 1600
                                THEN substr(cold_rolling_archive.summary_text || ' | ' || excluded.summary_text, 1, 1800)
                                ELSE cold_rolling_archive.summary_text
                            END,
                            msg_count = cold_rolling_archive.msg_count + excluded.msg_count,
                            archived_ts = excluded.archived_ts
                        """,
                        (sc, eid, bid, dkey, snippet, len(lines), ref_now),
                    )
                    archived_days += 1
                archived_tl_rowids = batch_rowids
            except Exception as _arc_ex:
                archived_tl_rowids = []
                logger.warning("Rolling 14-day archive failed; skipping timeline deletion: %s", _arc_ex)
            stats["archived_days"] = archived_days

            if archived_tl_rowids:
                conn.executemany("DELETE FROM cold_timeline WHERE rowid = ?", archived_tl_rowids)
            if archived_digest_rowids:
                conn.executemany("DELETE FROM cold_digests WHERE rowid = ?", archived_digest_rowids)
            stats["timeline_removed"] = len(archived_tl_rowids)

            # Lifetime Koyeb disk guard: cap global cold_semantic_memories at 25,000 newest rows
            try:
                cur_sm = conn.execute(
                    """
                    DELETE FROM cold_semantic_memories
                    WHERE id NOT IN (
                        SELECT id FROM cold_semantic_memories
                        ORDER BY ts DESC
                        LIMIT 25000
                    )
                    """
                )
                stats["semantic_pruned"] = int(cur_sm.rowcount or 0)
            except Exception:
                stats["semantic_pruned"] = 0

            conn.commit()
            # Truncate SQLite WAL file during curation so disk never bloats over lifetime hosting
            try:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            except Exception:
                pass
            return stats
        except sqlite3.Error:
            _invalidate_conn(conn)
            return stats
        except Exception:
            return stats
        finally:
            _maybe_close(conn)


def update_cold_reply_score(word: str, content: str, delta: int) -> None:
    """Sync usefulness feedback score changes down to SQLite cold store."""
    if not content or not delta:
        return
    c_clean = content.strip()[:400]
    w_clean = word.strip().lower()[:180] if word else ""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if w_clean:
                conn.execute(
                    "UPDATE cold_replies SET score = MAX(-10, MIN(50, score + ?)) WHERE word = ? AND content = ?",
                    (int(delta), w_clean, c_clean),
                )
            else:
                conn.execute(
                    "UPDATE cold_replies SET score = MAX(-10, MIN(50, score + ?)) WHERE content = ?",
                    (int(delta), c_clean),
                )
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        except Exception:
            pass
        finally:
            _maybe_close(conn)


_PRESERVED_EVOLUTION_META_KEYS = (
    "master_index_spill_users",
    "nextgen_bucket_manifest",
    "master_index_forgotten_users",
    "dm_forget_timestamps",
)

# V4-5: Explicit registry of cold_store-owned tables eligible for operator/test reset.
# Excludes schema_version, schema_migrations, annotation_store tables, pending_message_store tables,
# and cold_offline_vault (separate owner-scoped store).
CLEARABLE_COLD_STORE_TABLES: Tuple[str, ...] = (
    "cold_replies",
    "cold_qa",
    "quarantine_replies",
    "cold_timeline",
    "cold_digests",
    "cold_self_learning",
    "cold_self_learning_scoped",
    "cold_learning_metrics",
    "tg_retry_queue",
    "userbot_acl",
    "userbot_contact_memory",
    "userbot_contact_memory_scoped",
    "cold_semantic_memories",
    "cold_relationship_state",
    "cold_proactive_checkins",
    "cold_evolution_meta",
    "cold_lifetime_summaries",
    "cold_rolling_archive",
    "cold_expired_archive",
    "cold_checkin_prefs",
    "cold_relationship_profiles",
    "cold_comfort_boundaries",
    "cold_emotional_context",
    "cold_personality_prefs",
    "cold_sync_outbox",
)

_COLD_STORE_FTS_TABLES: Tuple[str, ...] = (
    "cold_timeline_fts",
    "cold_replies_fts",
    "cold_qa_fts",
)
_COLD_STORE_EPOCH: int = 0


def get_cold_store_epoch() -> int:
    """Monotonic generation counter bumped on every clear_cold_store() to fence RAM mirrors (11r2)."""
    return int(_COLD_STORE_EPOCH)


def clear_cold_store(*, preserve_tg_index_meta: bool = True, confirm: str = "") -> None:
    """
    Operator/test maintenance helper (zero production live callers) that resets ONLY
    CLEARABLE_COLD_STORE_TABLES and rebuilds FTS5 shadow tables immediately (U4-26, V4-5, 11r).
    Preserves schema_version, schema_migrations, cold_dm_forgets (when preserve_tg_index_meta=True),
    separate stores (annotation_store, pending_message_store, cold_offline_vault), and by default
    durable Telegram index spill/manifest/forget metadata in cold_evolution_meta.
    Guards (11r):
    - Production calls require TESTING=1, NEXI_ALLOW_COLD_CLEAR=1, or confirm='CONFIRM_CLEAR_COLD_STORE'.
    - preserve_tg_index_meta=False ALWAYS requires confirm='CONFIRM_DESTROY_TG_INDEX_META' or NEXI_ALLOW_DESTROY_TG_META=1.
    - Clears local cold_store RAM mirrors (_DM_FORGET_COLD_CACHE when not preserving meta, FTS circuit timer);
      external RAM caches (chatbot._replies_cache, vector_index) are NOT owned by cold_store.
    """
    _in_test = os.environ.get("TESTING") == "1"
    _allow_env = os.environ.get("NEXI_ALLOW_COLD_CLEAR") == "1"
    if not (_in_test or _allow_env or confirm in ("CONFIRM_CLEAR_COLD_STORE", "CONFIRM_DESTROY_TG_INDEX_META")):
        raise PermissionError(
            "clear_cold_store blocked: requires TESTING=1, NEXI_ALLOW_COLD_CLEAR=1, or confirm='CONFIRM_CLEAR_COLD_STORE' (11r)."
        )
    if not preserve_tg_index_meta and confirm != "CONFIRM_DESTROY_TG_INDEX_META" and os.environ.get("NEXI_ALLOW_DESTROY_TG_META") != "1":
        raise PermissionError(
            "clear_cold_store(preserve_tg_index_meta=False) blocked: requires confirm='CONFIRM_DESTROY_TG_INDEX_META' (11r)."
        )
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            existing = {
                str(r[0])
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' LIMIT 200"
                ).fetchall()
                if r and r[0]
            }
            for tbl in CLEARABLE_COLD_STORE_TABLES:
                if tbl not in existing:
                    continue
                try:
                    if preserve_tg_index_meta and tbl == "cold_evolution_meta":
                        placeholders = ",".join("?" for _ in _PRESERVED_EVOLUTION_META_KEYS)
                        conn.execute(
                            f"DELETE FROM cold_evolution_meta WHERE k NOT IN ({placeholders})",
                            _PRESERVED_EVOLUTION_META_KEYS,
                        )
                    else:
                        del_sql = 'DELETE FROM "' + tbl.replace('"', '""') + '"'
                        conn.execute(del_sql)
                except sqlite3.OperationalError:
                    pass
            # V4-5: Immediately rebuild FTS5 shadow indexes so cleared text returns zero FTS hits
            _fts_rebuild_sql = (
                ("cold_replies_fts", "INSERT INTO cold_replies_fts(cold_replies_fts) VALUES ('rebuild')"),
                ("cold_qa_fts", "INSERT INTO cold_qa_fts(cold_qa_fts) VALUES ('rebuild')"),
                ("cold_timeline_fts", "INSERT INTO cold_timeline_fts(cold_timeline_fts) VALUES ('rebuild')"),
                ("cold_knowledge_fts", "INSERT INTO cold_knowledge_fts(cold_knowledge_fts) VALUES ('rebuild')"),
                ("cold_entities_fts", "INSERT INTO cold_entities_fts(cold_entities_fts) VALUES ('rebuild')"),
            )
            for fts_tbl, rebuild_sql in _fts_rebuild_sql:
                if fts_tbl in existing:
                    try:
                        conn.execute(rebuild_sql)
                    except sqlite3.OperationalError:
                        pass
            conn.commit()
            if not preserve_tg_index_meta:
                if "cold_dm_forgets" in existing:
                    try:
                        conn.execute("DELETE FROM cold_dm_forgets")
                        conn.commit()
                    except sqlite3.OperationalError:
                        pass
                clear_dm_forget_cache()
            globals()["_FTS_CIRCUIT_OPEN_UNTIL"] = 0.0
            globals()["_TL_WRITE_COUNTER"] = 0
            globals()["_COLD_STORE_EPOCH"] = int(globals().get("_COLD_STORE_EPOCH", 0)) + 1
            # 11r2/11r3: Clear in-process RAM mirrors (semantic/vivid/dm-history/self-learning/vector) so cleared rows cannot leak
            _sm_mod = sys.modules.get("nexichat.ai.semantic_memory")
            if _sm_mod is not None:
                _sm_cache = getattr(_sm_mod, "_USER_SEMANTIC_CACHE", None)
                if hasattr(_sm_cache, "clear"):
                    _sm_cache.clear()
            _cb_mod = sys.modules.get("nexichat.database.chatbot")
            if _cb_mod is not None:
                for _attr in (
                    "_replies_cache",
                    "_qa_cache",
                    "_qa_priority",
                    "_dm_history_cache",
                    "_dm_history_hydrated",
                    "_user_vivid_memory",
                    "_conversation_context",
                ):
                    _obj = getattr(_cb_mod, _attr, None)
                    if hasattr(_obj, "clear"):
                        try:
                            _obj.clear()
                        except Exception:
                            pass
            _sl_mod = sys.modules.get("nexichat.ai.self_learning")
            if _sl_mod is not None:
                for _attr in ("_USER_LEARN_PROFILE", "_LAST_SERVED_EXCHANGE"):
                    _obj = getattr(_sl_mod, _attr, None)
                    if hasattr(_obj, "clear"):
                        try:
                            _obj.clear()
                        except Exception:
                            pass
            _vi_mod = sys.modules.get("nexichat.brain.memory.vector_index")
            if _vi_mod is not None:
                _svi = getattr(_vi_mod, "semantic_vector_index", None)
                if _svi is not None:
                    for _attr in ("_store", "_qa_pairs"):
                        _obj = getattr(_svi, _attr, None)
                        if hasattr(_obj, "clear"):
                            try:
                                _obj.clear()
                            except Exception:
                                pass
        except sqlite3.Error:
            _invalidate_conn(conn)
        except Exception:
            pass
        finally:
            _maybe_close(conn)


def _ensure_self_learning_scoped_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_self_learning_scoped (
            user_id INTEGER NOT NULL,
            bot_id TEXT NOT NULL DEFAULT 'main',
            pos_count INTEGER NOT NULL DEFAULT 0,
            neg_count INTEGER NOT NULL DEFAULT 0,
            prefer_length TEXT NOT NULL DEFAULT 'auto',
            preferred_tone TEXT NOT NULL DEFAULT 'auto',
            last_issue TEXT NOT NULL DEFAULT '',
            issue_until REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (user_id, bot_id)
        )
        """
    )


def load_user_learning_profile(user_id: int, *, bot_id: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Load persisted per-user self-improvement calibration profile from SQLite (<1ms, bot-scoped when bot_id given) (9r2(f))."""
    if not user_id:
        return None
    bkey = _norm_forget_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if bkey != "main":
                _ensure_self_learning_scoped_table(conn)
                row = conn.execute(
                    """
                    SELECT pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at
                    FROM cold_self_learning_scoped WHERE user_id = ? AND bot_id = ?
                    """,
                    (int(user_id), bkey),
                ).fetchone()
            else:
                row = conn.execute(
                    """
                    SELECT pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at
                    FROM cold_self_learning WHERE user_id = ?
                    """,
                    (int(user_id),),
                ).fetchone()
            if not row:
                return None
            return {
                "pos_count": int(row[0] or 0),
                "neg_count": int(row[1] or 0),
                "prefer_length": str(row[2] or "auto"),
                "preferred_tone": str(row[3] or "auto"),
                "last_issue": str(row[4] or ""),
                "issue_until": float(row[5] or 0.0),
                "updated_at": float(row[6] or 0.0),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        finally:
            _maybe_close(conn)


def save_user_learning_profile(user_id: int, profile: Dict[str, Any], *, bot_id: Optional[Any] = None) -> bool:
    """Persist per-user self-improvement profile to SQLite (bot-scoped when bot_id given) (9r2(f))."""
    if not user_id or not isinstance(profile, dict):
        return False
    bkey = _norm_forget_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if bkey != "main":
                _ensure_self_learning_scoped_table(conn)
                conn.execute(
                    """
                    INSERT INTO cold_self_learning_scoped
                        (user_id, bot_id, pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id, bot_id) DO UPDATE SET
                        pos_count=excluded.pos_count,
                        neg_count=excluded.neg_count,
                        prefer_length=excluded.prefer_length,
                        preferred_tone=excluded.preferred_tone,
                        last_issue=excluded.last_issue,
                        issue_until=excluded.issue_until,
                        updated_at=excluded.updated_at
                    """,
                    (
                        int(user_id),
                        bkey,
                        int(profile.get("pos_count", 0) or 0),
                        int(profile.get("neg_count", 0) or 0),
                        str(profile.get("prefer_length", "auto") or "auto")[:24],
                        str(profile.get("preferred_tone", "auto") or "auto")[:24],
                        str(profile.get("last_issue", "") or "")[:80],
                        float(profile.get("issue_until", 0.0) or 0.0),
                        float(profile.get("updated_at", time.time()) or time.time()),
                    ),
                )
                conn.commit()
                return True
            conn.execute(
                """
                INSERT INTO cold_self_learning
                    (user_id, pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    pos_count=excluded.pos_count,
                    neg_count=excluded.neg_count,
                    prefer_length=excluded.prefer_length,
                    preferred_tone=excluded.preferred_tone,
                    last_issue=excluded.last_issue,
                    issue_until=excluded.issue_until,
                    updated_at=excluded.updated_at
                """,
                (
                    int(user_id),
                    int(profile.get("pos_count", 0) or 0),
                    int(profile.get("neg_count", 0) or 0),
                    str(profile.get("prefer_length", "auto") or "auto")[:24],
                    str(profile.get("preferred_tone", "auto") or "auto")[:24],
                    str(profile.get("last_issue", "") or "")[:80],
                    float(profile.get("issue_until", 0.0) or 0.0),
                    float(profile.get("updated_at", time.time()) or time.time()),
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def incr_learning_metric(metric_key: str, delta: int = 1) -> int:
    """Atomically increment a persistent self-learning/self-heal counter in SQLite."""
    if not metric_key:
        return 0
    now = time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_learning_metrics (metric_key, metric_val, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(metric_key) DO UPDATE SET
                    metric_val=cold_learning_metrics.metric_val + excluded.metric_val,
                    updated_at=excluded.updated_at
                """,
                (str(metric_key)[:64], int(delta), now),
            )
            row = conn.execute(
                "SELECT metric_val FROM cold_learning_metrics WHERE metric_key = ?",
                (str(metric_key)[:64],),
            ).fetchone()
            conn.commit()
            return int(row[0]) if row else 0
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        finally:
            _maybe_close(conn)


def get_all_learning_metrics() -> Dict[str, int]:
    """Return all persistent self-learning/self-heal counters from SQLite."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute("SELECT metric_key, metric_val FROM cold_learning_metrics LIMIT 2000").fetchall()
            return {str(k): int(v or 0) for k, v in rows}
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {}
        finally:
            _maybe_close(conn)


def promote_verified_quarantine_replies(
    *,
    min_hits: int = 2,
    quality_checker: Optional[Callable[[str], bool]] = None,
    max_promote: int = 50,
) -> Dict[str, int]:
    """Auto-promote clean repeated quarantine candidates into cold_replies and drop bad/stale ones."""
    promoted = 0
    dropped = 0
    cutoff = time.time() - TIMELINE_RETENTION_SEC
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            cur_stale = conn.execute(
                "DELETE FROM quarantine_replies WHERE updated_at > 0 AND updated_at < ?",
                (cutoff,),
            )
            dropped += max(0, int(cur_stale.rowcount or 0))
            rows = conn.execute(
                """
                SELECT word_norm, content, word, hits
                FROM quarantine_replies
                WHERE hits >= ?
                ORDER BY hits DESC, updated_at DESC
                LIMIT ?
                """,
                (int(min_hits), int(max_promote)),
            ).fetchall()
            for w_norm, content, word, _hits in rows:
                c_str = str(content or "").strip()
                w_str = str(word or w_norm or "").strip()
                is_ok = bool(c_str and len(c_str) >= 3)
                if is_ok and quality_checker is not None:
                    try:
                        is_ok = bool(quality_checker(c_str))
                    except Exception:
                        is_ok = False
                if is_ok:
                    skel = consonant_skeleton(w_norm or w_str)
                    conn.execute(
                        """
                        INSERT INTO cold_replies (word, word_norm, word_skel, content, source, priority, score)
                        VALUES (?, ?, ?, ?, 'self_promoted', 2, 2)
                        ON CONFLICT(word, content) DO UPDATE SET
                            priority=MAX(cold_replies.priority, 2),
                            score=MAX(cold_replies.score, 2)
                        """,
                        (w_str.lower(), str(w_norm).lower(), skel, c_str),
                    )
                    promoted += 1
                else:
                    dropped += 1
                conn.execute(
                    "DELETE FROM quarantine_replies WHERE word_norm = ? AND content = ?",
                    (w_norm, content),
                )
            if promoted or dropped:
                conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        finally:
            _maybe_close(conn)
    return {"promoted": promoted, "dropped": dropped}


def export_self_learning_state(max_users: int = 250) -> Dict[str, Any]:
    """Export persistent self-learning profiles & metrics from SQLite for Telegram Cloud DB backup."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_contact_memory_scoped(conn)
            u_rows = conn.execute(
                """
                SELECT user_id, pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at
                FROM cold_self_learning
                ORDER BY updated_at DESC
                LIMIT ?
                """,
                (max(1, int(max_users)),),
            ).fetchall()
            m_rows = conn.execute("SELECT metric_key, metric_val FROM cold_learning_metrics").fetchall()
            return {
                "v": 2,
                "users": [
                    {
                        "u": int(r[0]),
                        "p": int(r[1] or 0),
                        "n": int(r[2] or 0),
                        "l": str(r[3] or "auto"),
                        "t": str(r[4] or "auto"),
                        "i": str(r[5] or ""),
                        "iu": float(r[6] or 0.0),
                        "ts": float(r[7] or 0.0),
                    }
                    for r in u_rows
                ],
                "metrics": {str(k): int(v or 0) for k, v in m_rows},
                "contacts": [
                    {
                        "b": str(r[0] or "0"), "u": int(r[1]), "c": int(r[2] or 0), "s": str(r[3] or "new"),
                        "t": str(r[4] or "[]"), "sc": str(r[5] or "hinglish"),
                        "em": str(r[6] or "light"), "ev": str(r[7] or ""),
                        "evt": round(float(r[8] or 0.0), 1), "ts": round(float(r[9] or 0.0), 1),
                    }
                    for r in conn.execute(
                        "SELECT bot_id, user_id, msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at FROM userbot_contact_memory_scoped ORDER BY updated_at DESC LIMIT ?",
                        (max(10, int(max_users)),),
                    ).fetchall()
                ],
                "top_replies": [
                    {
                        "w": str(r[0])[:120], "wn": str(r[1])[:120],
                        "c": str(r[2])[:220], "src": str(r[3] or "self_learned_ai")[:24],
                        "pr": int(r[4] or 2), "sc": int(r[5] or 0),
                    }
                    for r in conn.execute(
                        """
                        SELECT word, word_norm, content, source, priority, score
                        FROM cold_replies
                        WHERE source IN ('owner_manual_style', 'self_learned_ai') AND score >= 0
                        ORDER BY priority DESC, score DESC, rowid DESC
                        LIMIT 150
                        """
                    ).fetchall()
                ],
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {"v": 1, "users": [], "metrics": {}}
        finally:
            _maybe_close(conn)


def import_self_learning_state(
    payload: Dict[str, Any],
    *,
    forget_ts_map: Optional[Dict[Any, float]] = None,
) -> Dict[str, int]:
    """Hydrate SQLite cold_self_learning (main) / cold_self_learning_scoped (clone) & metrics from Telegram Cloud DB backup (9r3(g))."""
    if not isinstance(payload, dict):
        return {"users": 0, "metrics": 0}
    u_imported = 0
    m_imported = 0
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_self_learning_scoped_table(conn)
            for item in (payload.get("users") or []):
                if not isinstance(item, dict) or not item.get("u"):
                    continue
                # Issue 9c / 9r3(g): Never resurrect a forgotten user from #SELF_LEARNING_VAULT
                _sl_uid = int(item["u"])
                _sl_bid = item.get("b")
                _sl_bkey = _norm_forget_bot_key(_sl_bid)
                _sl_f_ts = get_dm_forget_ts_sync(_sl_uid, bot_id=_sl_bid)
                if forget_ts_map:
                    _sl_f_ts = max(
                        _sl_f_ts,
                        float(forget_ts_map.get((_sl_uid, _sl_bkey)) or 0.0),
                        float(forget_ts_map.get((_sl_uid, "*")) or 0.0),
                    )
                if _sl_f_ts > 0.0 and float(item.get("ts", 0.0) or 0.0) <= _sl_f_ts:
                    continue
                if _sl_bkey != "main":
                    # 9r3(g): Clone SL items go ONLY into cold_self_learning_scoped, never global cold_self_learning
                    conn.execute(
                        """
                        INSERT INTO cold_self_learning_scoped
                            (user_id, bot_id, pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id, bot_id) DO UPDATE SET
                            pos_count=MAX(cold_self_learning_scoped.pos_count, excluded.pos_count),
                            neg_count=MAX(cold_self_learning_scoped.neg_count, excluded.neg_count),
                            prefer_length=CASE WHEN excluded.updated_at >= cold_self_learning_scoped.updated_at THEN excluded.prefer_length ELSE cold_self_learning_scoped.prefer_length END,
                            preferred_tone=CASE WHEN excluded.updated_at >= cold_self_learning_scoped.updated_at THEN excluded.preferred_tone ELSE cold_self_learning_scoped.preferred_tone END,
                            last_issue=CASE WHEN excluded.updated_at >= cold_self_learning_scoped.updated_at THEN excluded.last_issue ELSE cold_self_learning_scoped.last_issue END,
                            issue_until=MAX(cold_self_learning_scoped.issue_until, excluded.issue_until),
                            updated_at=MAX(cold_self_learning_scoped.updated_at, excluded.updated_at)
                        """,
                        (
                            _sl_uid,
                            _sl_bkey[:64],
                            int(item.get("p", 0) or 0),
                            int(item.get("n", 0) or 0),
                            str(item.get("l", "auto") or "auto")[:24],
                            str(item.get("t", "auto") or "auto")[:24],
                            str(item.get("i", "") or "")[:80],
                            float(item.get("iu", 0.0) or 0.0),
                            float(item.get("ts", 0.0) or 0.0),
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO cold_self_learning
                            (user_id, pos_count, neg_count, prefer_length, preferred_tone, last_issue, issue_until, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            pos_count=MAX(cold_self_learning.pos_count, excluded.pos_count),
                            neg_count=MAX(cold_self_learning.neg_count, excluded.neg_count),
                            prefer_length=CASE WHEN excluded.updated_at >= cold_self_learning.updated_at THEN excluded.prefer_length ELSE cold_self_learning.prefer_length END,
                            preferred_tone=CASE WHEN excluded.updated_at >= cold_self_learning.updated_at THEN excluded.preferred_tone ELSE cold_self_learning.preferred_tone END,
                            last_issue=CASE WHEN excluded.updated_at >= cold_self_learning.updated_at THEN excluded.last_issue ELSE cold_self_learning.last_issue END,
                            issue_until=MAX(cold_self_learning.issue_until, excluded.issue_until),
                            updated_at=MAX(cold_self_learning.updated_at, excluded.updated_at)
                        """,
                        (
                            _sl_uid,
                            int(item.get("p", 0) or 0),
                            int(item.get("n", 0) or 0),
                            str(item.get("l", "auto") or "auto")[:24],
                            str(item.get("t", "auto") or "auto")[:24],
                            str(item.get("i", "") or "")[:80],
                            float(item.get("iu", 0.0) or 0.0),
                            float(item.get("ts", 0.0) or 0.0),
                        ),
                    )
                u_imported += 1
            now = time.time()
            for k, v in (payload.get("metrics") or {}).items():
                if not k:
                    continue
                conn.execute(
                    """
                    INSERT INTO cold_learning_metrics (metric_key, metric_val, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(metric_key) DO UPDATE SET
                        metric_val=MAX(cold_learning_metrics.metric_val, excluded.metric_val),
                        updated_at=excluded.updated_at
                    """,
                    (str(k)[:64], int(v or 0), now),
                )
                m_imported += 1
            _ensure_contact_memory_scoped(conn)
            c_imported = 0
            for c in (payload.get("contacts") or []):
                if not isinstance(c, dict) or not c.get("u"):
                    continue
                c_bot = str(c.get("b") if c.get("b") is not None else "0")[:64]
                # 9r(4): Never resurrect a forgotten user's contact memory from #SELF_LEARNING_VAULT
                _c_bkey = _norm_forget_bot_key(None if c_bot in ("0", "main", "") else c_bot)
                c_fgt = get_dm_forget_ts_sync(int(c["u"]), bot_id=(None if _c_bkey == "main" else _c_bkey))
                if forget_ts_map:
                    c_fgt = max(
                        c_fgt,
                        float(forget_ts_map.get((int(c["u"]), _c_bkey)) or 0.0),
                        float(forget_ts_map.get((int(c["u"]), "*")) or 0.0),
                    )
                if c_fgt > 0.0 and float(c.get("ts") or 0.0) <= c_fgt:
                    continue
                conn.execute(
                    """
                    INSERT INTO userbot_contact_memory_scoped
                        (bot_id, user_id, msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(bot_id, user_id) DO UPDATE SET
                        msg_count=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.msg_count ELSE userbot_contact_memory_scoped.msg_count END,
                        stage=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.stage ELSE userbot_contact_memory_scoped.stage END,
                        topics_json=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.topics_json ELSE userbot_contact_memory_scoped.topics_json END,
                        script_pref=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.script_pref ELSE userbot_contact_memory_scoped.script_pref END,
                        emoji_pref=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.emoji_pref ELSE userbot_contact_memory_scoped.emoji_pref END,
                        last_event=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.last_event ELSE userbot_contact_memory_scoped.last_event END,
                        last_event_ts=CASE WHEN excluded.updated_at >= userbot_contact_memory_scoped.updated_at THEN excluded.last_event_ts ELSE userbot_contact_memory_scoped.last_event_ts END,
                        updated_at=MAX(userbot_contact_memory_scoped.updated_at, excluded.updated_at)
                    """,
                    (
                        c_bot, int(c["u"]), int(c.get("c") or 0), str(c.get("s") or "new")[:16],
                        str(c.get("t") or "[]")[:240], str(c.get("sc") or "hinglish")[:16],
                        str(c.get("em") or "light")[:16], str(c.get("ev") or "")[:64],
                        float(c.get("evt") or 0.0), float(c.get("ts") or now),
                    ),
                )
                c_imported += 1
            r_imported = 0
            for tr in (payload.get("top_replies") or []):
                if not isinstance(tr, dict) or not tr.get("w") or not tr.get("c"):
                    continue
                conn.execute(
                    """
                    INSERT INTO cold_replies (word, word_norm, word_skel, content, source, priority, score)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(word, content) DO UPDATE SET
                        priority=MAX(cold_replies.priority, excluded.priority),
                        score=MAX(cold_replies.score, excluded.score)
                    """,
                    (
                        str(tr["w"])[:180], str(tr.get("wn") or tr["w"])[:180], "",
                        str(tr["c"])[:400], str(tr.get("src") or "self_learned_ai")[:24],
                        int(tr.get("pr") or 2), int(tr.get("sc") or 0),
                    ),
                )
                r_imported += 1
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
            c_imported = 0
            r_imported = 0
        finally:
            _maybe_close(conn)
    return {"users": u_imported, "metrics": m_imported, "contacts": c_imported, "top_replies": r_imported}


MAX_TG_RETRY_PAYLOAD_BYTES: int = 512 * 1024


def enqueue_tg_retry(
    op_type: str,
    payload: Dict[str, Any],
    *,
    max_queue: int = 200,
    max_total_bytes: int = 2 * 1024 * 1024,
    idempotency_key: Optional[str] = None,
) -> bool:
    """Persist failed/FloodWait Telegram DB writes into SQLite retry queue with explicit byte cap (U4-12, R3-P0#6)."""
    if not op_type:
        return False
    import json as _json
    now = time.time()
    payload_obj = dict(payload or {})
    if idempotency_key:
        payload_obj.setdefault("_idem_key", str(idempotency_key)[:80])
    p_json = _json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":"), default=str)
    incoming_bytes = len(p_json.encode("utf-8"))
    if incoming_bytes > MAX_TG_RETRY_PAYLOAD_BYTES:
        logger.warning("enqueue_tg_retry rejected oversized payload for %s (%d bytes > %d)", op_type, incoming_bytes, MAX_TG_RETRY_PAYLOAD_BYTES)
        return False
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            op_clean = str(op_type)[:40]
            _budget = max(1024, int(max_total_bytes))
            _idem_needle = f'"_idem_key":"{str(idempotency_key)[:80]}"' if idempotency_key else ""
            # Calculate projected queue byte usage (excluding rows that will be replaced by singleton/idempotency key)
            if op_clean in ("sl_vault_sync", "master_index_flush"):
                _existing_b = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(CAST(payload_json AS BLOB))), 0) FROM tg_retry_queue WHERE op_type != ?",
                    (op_clean,),
                ).fetchone()[0]
            elif _idem_needle:
                _existing_b = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(CAST(payload_json AS BLOB))), 0) FROM tg_retry_queue "
                    "WHERE NOT (op_type = ? AND instr(payload_json, ?) > 0)",
                    (op_clean, _idem_needle),
                ).fetchone()[0]
            else:
                _existing_b = conn.execute(
                    "SELECT COALESCE(SUM(LENGTH(CAST(payload_json AS BLOB))), 0) FROM tg_retry_queue"
                ).fetchone()[0]
            # R5-Reg6: Enforce row cap BEFORE any DELETE, and rollback on any rejection so nothing is ever left uncommitted
            _total_rows = int(conn.execute("SELECT COUNT(*) FROM tg_retry_queue").fetchone()[0] or 0)
            if op_clean in ("sl_vault_sync", "master_index_flush"):
                _replace_cnt = int(
                    conn.execute("SELECT COUNT(*) FROM tg_retry_queue WHERE op_type = ?", (op_clean,)).fetchone()[0] or 0
                )
            elif _idem_needle:
                _replace_cnt = int(
                    conn.execute(
                        "SELECT COUNT(*) FROM tg_retry_queue WHERE op_type = ? AND instr(payload_json, ?) > 0",
                        (op_clean, _idem_needle),
                    ).fetchone()[0] or 0
                )
            else:
                _replace_cnt = 0
            if (_total_rows - _replace_cnt) >= max(10, int(max_queue)):
                logger.warning("enqueue_tg_retry rejected op %s: row cap %d reached; existing queue preserved.", op_clean, max_queue)
                return False

            # R5-Reg6: For idempotent DM ops, preserve distinct prior payload instead of silently discarding it
            if _idem_needle and op_clean not in ("sl_vault_sync", "master_index_flush"):
                _prior_rows = conn.execute(
                    "SELECT payload_json FROM tg_retry_queue WHERE op_type = ? AND instr(payload_json, ?) > 0 LIMIT 50",
                    (op_clean, _idem_needle),
                ).fetchall()
                _merged_texts: List[str] = []
                _merged_turns: List[Any] = []
                _merged_topics: List[Any] = []
                _merged_facts: List[Any] = []
                for (_pj,) in _prior_rows:
                    try:
                        _po = _json.loads(_pj)
                        if isinstance(_po, dict):
                            _pt = str(_po.get("text") or "").strip()
                            if _pt and _pt not in _merged_texts:
                                _merged_texts.append(_pt)
                            for _t_item in (_po.get("turns") or []):
                                if _t_item not in _merged_turns:
                                    _merged_turns.append(_t_item)
                            for _tp_item in (_po.get("topics") or []):
                                if _tp_item not in _merged_topics:
                                    _merged_topics.append(_tp_item)
                            for _fc_item in (_po.get("facts") or []):
                                if _fc_item not in _merged_facts:
                                    _merged_facts.append(_fc_item)
                    except Exception:
                        pass
                _changed_merge = False
                _cur_t = str(payload_obj.get("text") or "").strip()
                if _merged_texts:
                    if _cur_t and _cur_t not in _merged_texts:
                        _merged_texts.append(_cur_t)
                    payload_obj["text"] = "\n".join(_merged_texts)
                    _changed_merge = True
                if _merged_turns or isinstance(payload_obj.get("turns"), list):
                    for _t_item in (payload_obj.get("turns") or []):
                        if _t_item not in _merged_turns:
                            _merged_turns.append(_t_item)
                    if _merged_turns:
                        payload_obj["turns"] = _merged_turns[-80:]
                        _changed_merge = True
                if _merged_topics or isinstance(payload_obj.get("topics"), list):
                    for _tp_item in (payload_obj.get("topics") or []):
                        if _tp_item not in _merged_topics:
                            _merged_topics.append(_tp_item)
                    if _merged_topics:
                        payload_obj["topics"] = _merged_topics[-40:]
                        _changed_merge = True
                if _merged_facts or isinstance(payload_obj.get("facts"), list):
                    for _fc_item in (payload_obj.get("facts") or []):
                        if _fc_item not in _merged_facts:
                            _merged_facts.append(_fc_item)
                    if _merged_facts:
                        payload_obj["facts"] = _merged_facts[-40:]
                        _changed_merge = True
                if _changed_merge:
                    p_json = _json.dumps(payload_obj, ensure_ascii=False, separators=(",", ":"), default=str)
                    incoming_bytes = len(p_json.encode("utf-8"))
                    if incoming_bytes > MAX_TG_RETRY_PAYLOAD_BYTES:
                        logger.warning("enqueue_tg_retry rejected merged payload > %d bytes", MAX_TG_RETRY_PAYLOAD_BYTES)
                        return False

            if int(_existing_b or 0) + incoming_bytes > _budget:
                logger.warning(
                    "enqueue_tg_retry rejected op %s: total queue byte budget exceeded (%d + %d > %d); existing queue preserved (U4-12).",
                    op_clean,
                    int(_existing_b or 0),
                    incoming_bytes,
                    _budget,
                )
                return False

            try:
                if op_clean in ("sl_vault_sync", "master_index_flush"):
                    conn.execute("DELETE FROM tg_retry_queue WHERE op_type = ?", (op_clean,))
                elif _idem_needle:
                    conn.execute("DELETE FROM tg_retry_queue WHERE op_type = ? AND instr(payload_json, ?) > 0", (op_clean, _idem_needle))
                conn.execute(
                    "INSERT INTO tg_retry_queue (op_type, payload_json, attempts, created_ts, next_retry_ts) VALUES (?, ?, 0, ?, 0)",
                    (op_clean, p_json, now),
                )
                conn.commit()
                return True
            except Exception:
                try:
                    conn.rollback()
                except Exception:
                    pass
                raise
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def fetch_tg_retry_batch(limit: int = 10) -> List[Dict[str, Any]]:
    """Fetch oldest pending Telegram DB retry items from SQLite."""
    import json as _json
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            now = time.time()
            rows = conn.execute(
                "SELECT id, op_type, payload_json, attempts, created_ts FROM tg_retry_queue WHERE next_retry_ts <= ? ORDER BY id ASC LIMIT ?",
                (now, max(1, int(limit))),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            corrupt_ids: List[int] = []
            for rid, op, p_json, att, cts in rows:
                try:
                    parsed = _json.loads(p_json) if p_json else {}
                    if not isinstance(parsed, dict):
                        raise ValueError("non-dict retry payload")
                except Exception:
                    corrupt_ids.append(int(rid))
                    logger.warning("Quarantining unparseable tg_retry_queue row id=%s op=%s", rid, op)
                    continue
                out.append({"id": int(rid), "op_type": str(op), "payload": parsed, "attempts": int(att or 0), "created_ts": float(cts or 0.0)})
            if corrupt_ids:
                ph = ",".join("?" for _ in corrupt_ids)
                conn.execute(f"DELETE FROM tg_retry_queue WHERE id IN ({ph})", corrupt_ids)
                conn.commit()
            return out
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        finally:
            _maybe_close(conn)


def ack_tg_retry(row_id: int) -> None:
    """Remove a successfully replayed Telegram DB retry item."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute("DELETE FROM tg_retry_queue WHERE id = ?", (int(row_id),))
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        finally:
            _maybe_close(conn)


def bump_tg_retry_attempt(row_id: int, *, max_attempts: int = 5) -> None:
    """Increment retry attempts or drop item permanently once max_attempts is exceeded."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute("SELECT attempts FROM tg_retry_queue WHERE id = ?", (int(row_id),)).fetchone()
            if not row:
                return
            next_att = int(row[0] or 0) + 1
            if next_att >= int(max_attempts):
                conn.execute("DELETE FROM tg_retry_queue WHERE id = ?", (int(row_id),))
            else:
                backoff_s = min(600.0, 30.0 * (2 ** (next_att - 1)))
                conn.execute(
                    "UPDATE tg_retry_queue SET attempts = ?, next_retry_ts = ? WHERE id = ?",
                    (next_att, time.time() + backoff_s, int(row_id)),
                )
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        finally:
            _maybe_close(conn)


def count_tg_retry_queue() -> int:
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute("SELECT COUNT(*) FROM tg_retry_queue").fetchone()
            return int(row[0] or 0) if row else 0
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        finally:
            _maybe_close(conn)


def set_userbot_acl(bot_id: Any, user_id: int, role: str) -> bool:
    """Persist ignore/vip user ACL entry for a Telegram or Instagram userbot."""
    role_c = str(role or "").strip().lower()
    if role_c not in ("ignore", "vip") or not user_id:
        return False
    bid = str(bot_id if bot_id is not None else "main")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                "INSERT OR REPLACE INTO userbot_acl (bot_id, user_id, role, updated_at) VALUES (?, ?, ?, ?)",
                (bid, int(user_id), role_c, time.time()),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def remove_userbot_acl(bot_id: Any, user_id: int, role: str) -> bool:
    role_c = str(role or "").strip().lower()
    if role_c not in ("ignore", "vip") or not user_id:
        return False
    bid = str(bot_id if bot_id is not None else "main")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            cur = conn.execute(
                "DELETE FROM userbot_acl WHERE bot_id = ? AND user_id = ? AND role = ?",
                (bid, int(user_id), role_c),
            )
            conn.commit()
            return int(cur.rowcount or 0) > 0
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def has_userbot_acl(bot_id: Any, user_id: int, role: str) -> bool:
    role_c = str(role or "").strip().lower()
    if role_c not in ("ignore", "vip") or not user_id:
        return False
    bid = str(bot_id if bot_id is not None else "main")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute(
                "SELECT 1 FROM userbot_acl WHERE bot_id = ? AND user_id = ? AND role = ? LIMIT 1",
                (bid, int(user_id), role_c),
            ).fetchone()
            return row is not None
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def list_userbot_acl(bot_id: Any, role: str) -> List[int]:
    role_c = str(role or "").strip().lower()
    if role_c not in ("ignore", "vip"):
        return []
    bid = str(bot_id if bot_id is not None else "main")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute(
                "SELECT user_id FROM userbot_acl WHERE bot_id = ? AND role = ? ORDER BY updated_at DESC LIMIT 200",
                (bid, role_c),
            ).fetchall()
            return [int(r[0]) for r in rows]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        finally:
            _maybe_close(conn)


def _ensure_contact_memory_scoped(conn: sqlite3.Connection) -> None:
    """Ensure bot-scoped contact memory table exists and migrate legacy main-bot rows (T4-20)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS userbot_contact_memory_scoped (
            bot_id TEXT NOT NULL DEFAULT '0',
            user_id INTEGER NOT NULL,
            msg_count INTEGER DEFAULT 0,
            stage TEXT DEFAULT 'new',
            topics_json TEXT DEFAULT '[]',
            script_pref TEXT DEFAULT 'hinglish',
            emoji_pref TEXT DEFAULT 'light',
            last_event TEXT DEFAULT '',
            last_event_ts REAL DEFAULT 0,
            updated_at REAL DEFAULT 0,
            PRIMARY KEY (bot_id, user_id)
        )
        """
    )
    try:
        has_legacy = conn.execute("SELECT 1 FROM userbot_contact_memory LIMIT 1").fetchone()
        if has_legacy is not None:
            conn.execute(
                """
                INSERT OR IGNORE INTO userbot_contact_memory_scoped
                    (bot_id, user_id, msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at)
                SELECT '0', user_id, msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at
                FROM userbot_contact_memory
                """
            )
            # U4-25: Clear migrated legacy rows once so later deletions on scoped table never resurrect
            conn.execute("DELETE FROM userbot_contact_memory")
    except sqlite3.OperationalError:
        pass


def load_contact_memory(user_id: int, *, bot_id: Any = 0) -> Dict[str, Any]:
    """Load persisted per-contact bond stage, topics, script/emoji preference & life-event follow-up (T4-20 bot-scoped)."""
    default = {
        "msg_count": 0, "stage": "new", "topics": [],
        "script_pref": "hinglish", "emoji_pref": "light",
        "last_event": "", "last_event_ts": 0.0, "updated_at": 0.0,
    }
    if not user_id:
        return dict(default)
    import json as _json
    bkey = str(bot_id or "0")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_contact_memory_scoped(conn)
            row = conn.execute(
                """
                SELECT msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at
                FROM userbot_contact_memory_scoped WHERE bot_id = ? AND user_id = ?
                """,
                (bkey, int(user_id)),
            ).fetchone()
            if not row:
                return dict(default)
            try:
                topics = _json.loads(row[2] or "[]")
            except Exception:
                topics = []
            return {
                "msg_count": int(row[0] or 0),
                "stage": str(row[1] or "new"),
                "topics": [str(t) for t in topics if t][:8],
                "script_pref": str(row[3] or "hinglish"),
                "emoji_pref": str(row[4] or "light"),
                "last_event": str(row[5] or ""),
                "last_event_ts": float(row[6] or 0.0),
                "updated_at": float(row[7] or 0.0),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return dict(default)
        finally:
            _maybe_close(conn)


def save_contact_memory(
    user_id: int,
    msg_count: int,
    stage: str,
    topics: List[str],
    *,
    script_pref: str = "hinglish",
    emoji_pref: str = "light",
    last_event: str = "",
    last_event_ts: float = 0.0,
    bot_id: Any = 0,
) -> bool:
    """Persist per-contact bond stage, topics, script/emoji preference & life-event follow-up (T4-20 bot-scoped)."""
    if not user_id:
        return False
    import json as _json
    bkey = str(bot_id or "0")
    t_json = _json.dumps([str(t)[:24] for t in (topics or [])[:8]], ensure_ascii=False, default=str)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_contact_memory_scoped(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO userbot_contact_memory_scoped
                    (bot_id, user_id, msg_count, stage, topics_json, script_pref, emoji_pref, last_event, last_event_ts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bkey,
                    int(user_id),
                    max(0, int(msg_count)),
                    str(stage or "new")[:16],
                    t_json,
                    str(script_pref or "hinglish")[:16],
                    str(emoji_pref or "light")[:16],
                    str(last_event or "")[:64],
                    float(last_event_ts or 0.0),
                    time.time(),
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def get_cold_store_stats() -> Dict[str, int]:
    """Return compact counts of SQLite cold_replies, cold_qa, cold_timeline, and tg_retry_queue for warm-boot & health checks."""
    try:
        replies, qa = count_cold_entries()
    except Exception:
        replies, qa = 0, 0
    try:
        tl_total, _tl_users, _tl_groups = count_cold_timeline()
    except Exception:
        tl_total = 0
    try:
        retries = count_tg_retry_queue()
    except Exception:
        retries = 0
    tl_backlog = 0
    dg_backlog = 0
    try:
        tl_cutoff = time.time() - TIMELINE_RETENTION_SEC
        dg_cutoff = tl_cutoff
        with _lock:
            conn = _connect()
            try:
                r1 = conn.execute("SELECT COUNT(*) FROM cold_timeline WHERE ts < ?", (tl_cutoff,)).fetchone()
                r2 = conn.execute("SELECT COUNT(*) FROM cold_digests WHERE updated_ts < ?", (dg_cutoff,)).fetchone()
                tl_backlog = int(r1[0] or 0) if r1 else 0
                dg_backlog = int(r2[0] or 0) if r2 else 0
            finally:
                _maybe_close(conn)
    except Exception:
        pass
    return {
        "replies": int(replies or 0),
        "qa": int(qa or 0),
        "timeline": int(tl_total or 0),
        "retry_queue": int(retries or 0),
        "timeline_expired_backlog": tl_backlog,
        "digests_expired_backlog": dg_backlog,
    }


def _ensure_semantic_bot_id_column(conn: sqlite3.Connection) -> None:
    try:
        cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(cold_semantic_memories)").fetchall()}
        if cols and "bot_id" not in cols:
            conn.execute("ALTER TABLE cold_semantic_memories ADD COLUMN bot_id TEXT NOT NULL DEFAULT 'main'")
    except sqlite3.OperationalError:
        pass


def store_semantic_memory_row(
    *,
    user_id: int,
    scope: str = "dm",
    chat_id: int = 0,
    bot_id: Optional[Any] = None,
    text: str = "",
    concepts: str = "",
    vec_json: str = "[]",
    importance: float = 1.0,
    ts: Optional[float] = None,
    max_per_user: int = 120,
) -> bool:
    """Persist a bot-scoped semantic vector memory row in SQLite and prune oldest rows per (user, bot) (9r2(f))."""
    if not user_id or not text:
        return False
    now_ts = float(ts) if ts is not None else time.time()
    bkey = _norm_forget_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_semantic_bot_id_column(conn)
            conn.execute(
                """
                INSERT INTO cold_semantic_memories
                    (user_id, scope, chat_id, bot_id, text, concepts, vec_json, importance, ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    "group" if scope == "group" else "dm",
                    int(chat_id or 0),
                    bkey,
                    str(text)[:280],
                    str(concepts or "")[:120],
                    str(vec_json or "[]"),
                    float(importance or 1.0),
                    now_ts,
                ),
            )
            conn.execute(
                """
                DELETE FROM cold_semantic_memories
                WHERE user_id = ? AND bot_id = ?
                  AND id NOT IN (
                      SELECT id FROM cold_semantic_memories
                      WHERE user_id = ? AND bot_id = ?
                      ORDER BY ts DESC
                      LIMIT ?
                  )
                """,
                (int(user_id), bkey, int(user_id), bkey, max(20, int(max_per_user))),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def fetch_semantic_memory_rows(user_id: int, limit: int = 120, *, bot_id: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Fetch recent bot-scoped semantic vector memory rows for a user (9r2(f))."""
    if not user_id:
        return []
    bkey = _norm_forget_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_semantic_bot_id_column(conn)
            rows = conn.execute(
                """
                SELECT scope, chat_id, text, concepts, vec_json, importance, ts
                FROM cold_semantic_memories
                WHERE user_id = ? AND bot_id = ?
                ORDER BY ts DESC
                LIMIT ?
                """,
                (int(user_id), bkey, max(1, int(limit))),
            ).fetchall()
            return [
                {
                    "scope": str(r[0] or "dm"),
                    "chat_id": int(r[1] or 0),
                    "text": str(r[2] or ""),
                    "concepts": str(r[3] or ""),
                    "vec_json": str(r[4] or "[]"),
                    "importance": float(r[5] or 1.0),
                    "ts": float(r[6] or 0.0),
                }
                for r in rows
            ]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        finally:
            _maybe_close(conn)


def _ensure_rel_state_bot_scope(conn: sqlite3.Connection) -> None:
    """Ensure cold_relationship_state has (bot_id, user_id) composite PK and recover crash-stranded _v2 atomically (W3-5/R5-Reg8)."""
    has_v2 = bool(
        conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='cold_relationship_state_v2'").fetchone()
    )
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cold_relationship_state)").fetchall()}
    if "bot_id" in cols and not has_v2:
        return
    conn.execute("SAVEPOINT sp_rel_state_mig")
    try:
        if has_v2 and "bot_id" in cols:
            _rec_sql = " ".join((
                "INSERT INTO cold_relationship_state",
                "(bot_id, user_id, score, dm_turns, group_turns, last_mood, top_concepts, updated_at)",
                "SELECT bot_id, user_id, score, dm_turns, group_turns, last_mood, top_concepts, updated_at",
                "FROM cold_relationship_state_v2 WHERE 1=1",
                "ON CONFLICT(bot_id, user_id) DO UPDATE SET",
                "score=CASE WHEN excluded.updated_at >= cold_relationship_state.updated_at OR cold_relationship_state.score=0 THEN excluded.score ELSE cold_relationship_state.score END,",
                "dm_turns=MAX(cold_relationship_state.dm_turns, excluded.dm_turns),",
                "group_turns=MAX(cold_relationship_state.group_turns, excluded.group_turns),",
                "last_mood=CASE WHEN excluded.updated_at >= cold_relationship_state.updated_at THEN excluded.last_mood ELSE cold_relationship_state.last_mood END,",
                "top_concepts=CASE WHEN excluded.updated_at >= cold_relationship_state.updated_at THEN excluded.top_concepts ELSE cold_relationship_state.top_concepts END,",
                "updated_at=MAX(cold_relationship_state.updated_at, excluded.updated_at)",
            ))
            conn.execute(_rec_sql)
            conn.execute("DROP TABLE cold_relationship_state_v2")
            conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_rel_updated ON cold_relationship_state(updated_at DESC)")
            conn.execute("RELEASE SAVEPOINT sp_rel_state_mig")
            return
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS cold_relationship_state_v2 (
                bot_id TEXT NOT NULL DEFAULT '0',
                user_id INTEGER NOT NULL,
                score INTEGER NOT NULL DEFAULT 0,
                dm_turns INTEGER NOT NULL DEFAULT 0,
                group_turns INTEGER NOT NULL DEFAULT 0,
                last_mood TEXT NOT NULL DEFAULT 'chill',
                top_concepts TEXT NOT NULL DEFAULT '',
                updated_at REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (bot_id, user_id)
            )
            """
        )
        if cols:
            _mig_sql = " ".join((
                "INSERT OR IGNORE INTO cold_relationship_state_v2",
                "(bot_id, user_id, score, dm_turns, group_turns, last_mood, top_concepts, updated_at)",
                "SELECT '0', user_id, score, dm_turns, group_turns, last_mood, top_concepts, updated_at",
                "FROM cold_relationship_state",
            ))
            conn.execute(_mig_sql)
            conn.execute("DROP TABLE cold_relationship_state")
        conn.execute("ALTER TABLE cold_relationship_state_v2 RENAME TO cold_relationship_state")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_rel_updated ON cold_relationship_state(updated_at DESC)")
        conn.execute("RELEASE SAVEPOINT sp_rel_state_mig")
    except Exception:
        conn.execute("ROLLBACK TO SAVEPOINT sp_rel_state_mig")
        conn.execute("RELEASE SAVEPOINT sp_rel_state_mig")
        raise


def load_relationship_evolution(user_id: int, *, bot_id: Any = 0) -> Dict[str, Any]:
    """Load persisted relationship bond score, turn counts, and last detected mood (bot-scoped, W3-5)."""
    if not user_id:
        return {"score": 0, "dm_turns": 0, "group_turns": 0, "last_mood": "chill", "top_concepts": ""}
    b_scope = str(bot_id if bot_id not in (None, "", "main") else "0")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_rel_state_bot_scope(conn)
            row = conn.execute(
                """
                SELECT score, dm_turns, group_turns, last_mood, top_concepts, updated_at
                FROM cold_relationship_state
                WHERE bot_id = ? AND user_id = ?
                """,
                (b_scope, int(user_id)),
            ).fetchone()
            if not row:
                return {"score": 0, "dm_turns": 0, "group_turns": 0, "last_mood": "chill", "top_concepts": ""}
            return {
                "score": int(row[0] or 0),
                "dm_turns": int(row[1] or 0),
                "group_turns": int(row[2] or 0),
                "last_mood": str(row[3] or "chill"),
                "top_concepts": str(row[4] or ""),
                "updated_at": float(row[5] or 0.0),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {"score": 0, "dm_turns": 0, "group_turns": 0, "last_mood": "chill", "top_concepts": ""}
        finally:
            _maybe_close(conn)


_REL_DAILY_PENALTY_USED: Dict[Tuple[str, int, str], int] = {}
_REL_MAX_DAILY_PENALTY: int = 12


def upsert_relationship_evolution(
    *,
    user_id: int,
    scope: str = "dm",
    mood: str = "chill",
    score_delta: int = 1,
    top_concepts: Optional[List[str]] = None,
    bot_id: Any = 0,
) -> Dict[str, Any]:
    """Update relationship bond score (supporting negative penalties capped per bot/day) and mood/concepts in SQLite (W3-5)."""
    if not user_id:
        return {"score": 0, "dm_turns": 0, "group_turns": 0, "last_mood": "chill", "top_concepts": ""}
    now_ts = time.time()
    is_group = scope == "group"
    b_scope = str(bot_id if bot_id not in (None, "", "main") else "0")
    raw_delta = int(score_delta)
    if raw_delta < 0:
        day_key = time.strftime("%Y-%m-%d", time.gmtime(now_ts))
        pkey = (b_scope, int(user_id), day_key)
        if len(_REL_DAILY_PENALTY_USED) > 4000:
            _REL_DAILY_PENALTY_USED.clear()
        used = _REL_DAILY_PENALTY_USED.get(pkey, 0)
        rem = max(0, _REL_MAX_DAILY_PENALTY - used)
        applied_delta = -min(abs(raw_delta), rem)
        _REL_DAILY_PENALTY_USED[pkey] = used + abs(applied_delta)
    else:
        applied_delta = raw_delta
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_rel_state_bot_scope(conn)
            row = conn.execute(
                "SELECT score, dm_turns, group_turns, last_mood, top_concepts FROM cold_relationship_state WHERE bot_id = ? AND user_id = ?",
                (b_scope, int(user_id)),
            ).fetchone()
            prev_score = int(row[0] or 0) if row else 0
            prev_dm = int(row[1] or 0) if row else 0
            prev_grp = int(row[2] or 0) if row else 0
            prev_mood = str(row[3] or "chill") if row else "chill"
            prev_concepts = [c for c in str(row[4] or "").split(",") if c] if row else []

            new_score = max(0, prev_score + applied_delta)
            new_dm = prev_dm + (0 if is_group else 1)
            new_grp = prev_grp + (1 if is_group else 0)
            new_mood = str(mood or prev_mood or "chill")[:16]
            merged_concepts = list(prev_concepts)
            for c in (top_concepts or []):
                if c and c not in merged_concepts:
                    merged_concepts.append(c)
            merged_concepts = merged_concepts[-8:]
            concepts_str = ",".join(merged_concepts)

            conn.execute(
                """
                INSERT OR REPLACE INTO cold_relationship_state
                    (bot_id, user_id, score, dm_turns, group_turns, last_mood, top_concepts, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    b_scope,
                    int(user_id),
                    new_score,
                    new_dm,
                    new_grp,
                    new_mood,
                    concepts_str,
                    now_ts,
                ),
            )
            conn.commit()
            return {
                "score": new_score,
                "dm_turns": new_dm,
                "group_turns": new_grp,
                "last_mood": new_mood,
                "top_concepts": concepts_str,
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {"score": 0, "dm_turns": 0, "group_turns": 0, "last_mood": "chill", "top_concepts": ""}
        finally:
            _maybe_close(conn)


def _ensure_checkin_prefs_bot_scope(conn: sqlite3.Connection) -> None:
    """Migrate legacy user_id-only cold_checkin_prefs table to (bot_id, user_id) composite PK (N2-35)."""
    cols = {r[1] for r in conn.execute("PRAGMA table_info(cold_checkin_prefs)").fetchall()}
    if "bot_id" in cols:
        return
    legacy_rows = conn.execute(
        "SELECT user_id, enabled, last_sent_ts, updated_at FROM cold_checkin_prefs"
    ).fetchall()
    conn.execute("DROP TABLE cold_checkin_prefs")
    conn.execute(
        """
        CREATE TABLE cold_checkin_prefs (
            bot_id INTEGER NOT NULL DEFAULT 0,
            user_id INTEGER NOT NULL,
            enabled INTEGER NOT NULL DEFAULT 1,
            last_sent_ts REAL NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (bot_id, user_id)
        )
        """
    )
    if legacy_rows:
        conn.executemany(
            "INSERT OR REPLACE INTO cold_checkin_prefs (bot_id, user_id, enabled, last_sent_ts, updated_at) VALUES (0, ?, ?, ?, ?)",
            legacy_rows,
        )
    conn.commit()


def get_checkin_pref(user_id: int, *, bot_id: int = 0) -> Dict[str, Any]:
    """Load proactive DM check-in preference and last-sent cooldown timestamp scoped by (bot_id, user_id)."""
    if not user_id:
        return {"enabled": True, "last_sent_ts": 0.0}
    bid = int(bot_id or 0)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_checkin_prefs_bot_scope(conn)
            row = conn.execute(
                "SELECT enabled, last_sent_ts FROM cold_checkin_prefs WHERE bot_id = ? AND user_id = ?",
                (bid, int(user_id)),
            ).fetchone()
            if not row:
                return {"enabled": True, "last_sent_ts": 0.0}
            return {"enabled": bool(row[0]), "last_sent_ts": float(row[1] or 0.0)}
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {"enabled": True, "last_sent_ts": 0.0}
        finally:
            _maybe_close(conn)


def set_checkin_enabled(user_id: int, enabled: bool, *, bot_id: int = 0) -> bool:
    """Enable or disable proactive DM check-ins for (bot_id, user_id) (N2-35)."""
    if not user_id:
        return False
    bid = int(bot_id or 0)
    now_ts = time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_checkin_prefs_bot_scope(conn)
            row = conn.execute(
                "SELECT last_sent_ts FROM cold_checkin_prefs WHERE bot_id = ? AND user_id = ?",
                (bid, int(user_id)),
            ).fetchone()
            last_sent = float(row[0] or 0.0) if row else 0.0
            conn.execute(
                """
                INSERT OR REPLACE INTO cold_checkin_prefs
                    (bot_id, user_id, enabled, last_sent_ts, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (bid, int(user_id), 1 if enabled else 0, last_sent, now_ts),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def schedule_proactive_checkin_row(
    *,
    user_id: int,
    bot_id: int = 0,
    user_name: str = "Friend",
    event_type: str = "event",
    event_text: str = "",
    due_ts: float = 0.0,
    created_ts: Optional[float] = None,
) -> bool:
    """Schedule a deduplicated proactive DM follow-up event in SQLite."""
    if not user_id or due_ts <= 0:
        return False
    now_ts = float(created_ts) if created_ts is not None else time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            existing = conn.execute(
                """
                SELECT id FROM cold_proactive_checkins
                WHERE user_id = ? AND event_type = ? AND sent = 0 AND created_ts >= ?
                LIMIT 1
                """,
                (int(user_id), str(event_type)[:32], now_ts - 43200.0),
            ).fetchone()
            if existing:
                return False
            conn.execute(
                """
                INSERT INTO cold_proactive_checkins
                    (user_id, bot_id, user_name, event_type, event_text, due_ts, sent, created_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(user_id),
                    int(bot_id or 0),
                    str(user_name or "Friend")[:40],
                    str(event_type)[:32],
                    str(event_text or "")[:180],
                    float(due_ts),
                    0,
                    now_ts,
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)


def fetch_due_proactive_checkins(
    *,
    now_ts: Optional[float] = None,
    bot_id: int = 0,
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Fetch unsent proactive check-ins whose due_ts has arrived."""
    now = float(now_ts) if now_ts is not None else time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if bot_id:
                rows = conn.execute(
                    """
                    SELECT id, user_id, bot_id, user_name, event_type, event_text, due_ts
                    FROM cold_proactive_checkins
                    WHERE sent = 0 AND due_ts <= ? AND (bot_id = ? OR bot_id = 0)
                    ORDER BY due_ts ASC
                    LIMIT ?
                    """,
                    (now, int(bot_id), max(1, int(limit))),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, user_id, bot_id, user_name, event_type, event_text, due_ts
                    FROM cold_proactive_checkins
                    WHERE sent = 0 AND due_ts <= ?
                    ORDER BY due_ts ASC
                    LIMIT ?
                    """,
                    (now, max(1, int(limit))),
                ).fetchall()
            return [
                {
                    "id": int(r[0]),
                    "user_id": int(r[1]),
                    "bot_id": int(r[2] or 0),
                    "user_name": str(r[3] or "Friend"),
                    "event_type": str(r[4] or ""),
                    "event_text": str(r[5] or ""),
                    "due_ts": float(r[6] or 0.0),
                }
                for r in rows
            ]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        finally:
            _maybe_close(conn)


def mark_proactive_checkin_sent(row_id: int, user_id: int, *, sent_ts: float = 0.0, bot_id: int = 0) -> bool:
    """Mark a proactive check-in as delivered and record 24h cooldown timestamp scoped by (bot_id, user_id)."""
    if not row_id:
        return False
    bid = int(bot_id or 0)
    now_ts = time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            _ensure_checkin_prefs_bot_scope(conn)
            conn.execute(
                "UPDATE cold_proactive_checkins SET sent = 1 WHERE id = ?",
                (int(row_id),),
            )
            if user_id and sent_ts > 0:
                row = conn.execute(
                    "SELECT enabled FROM cold_checkin_prefs WHERE bot_id = ? AND user_id = ?",
                    (bid, int(user_id)),
                ).fetchone()
                enabled_val = int(row[0]) if row else 1
                conn.execute(
                    """
                    INSERT OR REPLACE INTO cold_checkin_prefs
                        (bot_id, user_id, enabled, last_sent_ts, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (bid, int(user_id), enabled_val, float(sent_ts), now_ts),
                )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        finally:
            _maybe_close(conn)



def delete_user_proactive_checkins(user_id: int, *, bot_id: Optional[Any] = None) -> int:
    """Delete scheduled proactive check-ins for a user (bot-scoped when bot_id given) on /forget (Issue 9f)."""
    if not user_id:
        return 0
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if bot_id is not None:
                is_main_b = bot_id in ("", 0, "0", "main")
                bid_str = "main" if is_main_b else _tl_bot_key(bot_id)
                bid_int = 0 if is_main_b else (int(bot_id) if str(bot_id).lstrip("-").isdigit() else 0)
                cur = conn.execute(
                    "DELETE FROM cold_proactive_checkins WHERE user_id = ? AND bot_id IN (?, ?, ?)",
                    (int(user_id), bid_int, str(bid_int), bid_str),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM cold_proactive_checkins WHERE user_id = ?",
                    (int(user_id),),
                )
            deleted = int(cur.rowcount or 0)
            conn.commit()
            return deleted
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        finally:
            _maybe_close(conn)

def get_lifetime_summary(scope: str, entity_id: int, *, bot_id: Optional[Any] = None) -> str:
    """Return permanent compressed lifetime summary rolled up from expired 14-day digests."""
    if not entity_id:
        return ""
    b_norm = str(bot_id).strip() if bot_id not in (None, "", 0, "0") else "main"
    with _lock:
        try:
            conn = _connect()
            row = conn.execute(
                "SELECT summary_text, total_days FROM cold_lifetime_summaries WHERE scope=? AND entity_id=? AND bot_id=?",
                (str(scope or "dm"), int(entity_id), b_norm),
            ).fetchone()
            if row and row[0]:
                return f"[Permanent Lifetime Memory ({int(row[1] or 1)}d archived)]: {str(row[0])[-900:]}"
        except Exception:
            pass
    return ""
def save_evolution_meta(key: str, payload: Any) -> bool:
    """Thread-safe JSON persistence into cold_evolution_meta with automatic connection self-heal."""
    if not key:
        return False
    import json as _json

    try:
        serialized = payload if isinstance(payload, str) else _json.dumps(payload, ensure_ascii=False, default=str)
    except Exception:
        return False
    with _lock:
        conn = None
        try:
            conn = _connect()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cold_evolution_meta "
                "(k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO cold_evolution_meta (k, v, updated_at) VALUES (?, ?, ?)",
                (str(key), serialized, time.time()),
            )
            conn.commit()
            if str(key or "").strip() == "dm_forget_timestamps":
                clear_dm_forget_cache()
            return True
        except sqlite3.Error:
            if conn is not None:
                _invalidate_conn(conn)
            return False
        except Exception:
            return False


def load_evolution_meta(key: str, default: Any = None, *, raise_on_error: bool = False) -> Any:
    """Thread-safe JSON loader from cold_evolution_meta with automatic connection self-heal."""
    if not key:
        return default
    import json as _json

    with _lock:
        conn = None
        try:
            conn = _connect()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cold_evolution_meta "
                "(k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
            )
            row = conn.execute(
                "SELECT v FROM cold_evolution_meta WHERE k = ?",
                (str(key),),
            ).fetchone()
            if not row or not row[0]:
                return default
            return _json.loads(row[0])
        except sqlite3.Error:
            if conn is not None:
                _invalidate_conn(conn)
            if raise_on_error:
                raise
            return default
        except Exception:
            if raise_on_error:
                raise
            return default


def run_sqlite_health_pragma(check: str = "quick_check", *, checkpoint: bool = False) -> str:
    """Thread-safe SQLite PRAGMA health check (quick_check | integrity_check) + optional WAL checkpoint."""
    pragma_name = "integrity_check" if check == "integrity_check" else "quick_check"
    with _lock:
        conn = None
        try:
            conn = _connect()
            row = conn.execute(f"PRAGMA {pragma_name}").fetchone()
            status = str(row[0]) if row else "unknown"
            if checkpoint:
                try:
                    conn.execute("PRAGMA wal_checkpoint(PASSIVE)")
                except Exception:
                    pass
            return status
        except sqlite3.Error as exc:
            if conn is not None:
                _invalidate_conn(conn)
            return f"error: {exc}"
        except Exception as exc:
            return f"error: {exc}"


def retrieve_archived_memory(
    scope: str,
    entity_id: int,
    bot_id: Any = "main",
    *,
    query: str = "",
    limit: int = 5,
) -> List[Dict[str, Any]]:
    """Retrieve archived (>14-day) rolling daily memories on demand for a user or chat."""
    if not entity_id:
        return []
    lim = max(1, min(20, int(limit or 5)))
    q_low = str(query or "").strip().lower()
    b_str = str(bot_id or "main")
    sc_str = str(scope or "dm")
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute(
                """
                SELECT day_key, summary_text, msg_count, archived_ts
                FROM cold_rolling_archive
                WHERE scope=? AND entity_id=? AND bot_id=?
                ORDER BY day_key DESC
                LIMIT 60
                """,
                (sc_str, int(entity_id), b_str),
            ).fetchall()
            out: List[Dict[str, Any]] = []
            for dkey, stxt, mcnt, ats in rows:
                s_val = str(stxt or "")
                if q_low and q_low not in s_val.lower() and q_low not in str(dkey):
                    continue
                out.append({
                    "day_key": str(dkey),
                    "summary_text": s_val,
                    "msg_count": int(mcnt or 0),
                    "archived_ts": float(ats or 0.0),
                })
                if len(out) >= lim:
                    break
            return out
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def get_rolling_archive_stats() -> Dict[str, int]:
    """Return total archived daily records and total archived messages in cold_rolling_archive."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute(
                "SELECT COUNT(*), COALESCE(SUM(msg_count), 0) FROM cold_rolling_archive"
            ).fetchone()
            return {
                "archived_days": int(row[0] or 0) if row else 0,
                "archived_messages": int(row[1] or 0) if row else 0,
            }
        except Exception:
            return {"archived_days": 0, "archived_messages": 0}
        finally:
            _maybe_close(conn)


def query_timeline_turns_with_ids(
    scope: str,
    *,
    user_id: int = 0,
    chat_id: int = 0,
    bot_id: Optional[Any] = None,
    days: int = 14,
    limit: int = 200,
    now_ts: Optional[float] = None,
) -> List[Dict[str, Any]]:
    """Fetch chronological timeline turns including primary row IDs for source-verified memory lookup."""
    bkey = _tl_bot_key(bot_id)
    sc = "group" if scope == "group" else "dm"
    ref_ts = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_ts - (max(1, int(days)) * 86400.0)
    lim = max(1, min(1000, int(limit)))
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if sc == "dm":
                rows = conn.execute(
                    """
                    SELECT id, role, sender_name, text, ts, day_key
                    FROM cold_timeline
                    WHERE scope='dm' AND user_id=? AND bot_id=? AND ts >= ?
                    ORDER BY ts DESC, id DESC LIMIT ?
                    """,
                    (int(user_id or 0), bkey, cutoff, lim),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT id, role, sender_name, text, ts, day_key
                    FROM cold_timeline
                    WHERE scope='group' AND chat_id=? AND bot_id=? AND ts >= ?
                    ORDER BY ts DESC, id DESC LIMIT ?
                    """,
                    (int(chat_id or 0), bkey, cutoff, lim),
                ).fetchall()
            out = [
                {
                    "id": int(r[0]),
                    "role": str(r[1]),
                    "sender_name": str(r[2] or ""),
                    "text": str(r[3] or ""),
                    "ts": float(r[4] or 0.0),
                    "day_key": str(r[5] or ""),
                    "scope": sc,
                }
                for r in rows
            ]
            out.reverse()
            return out
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def upsert_relationship_profile_db(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
    level: str = "unknown",
    interaction_count: int = 0,
    quality_score: float = 0.0,
    mutual_familiarity: float = 0.0,
    consistency_days_json: str = "[]",
    explicit_preference: str = "",
    updated_ts: Optional[float] = None,
) -> bool:
    """Persist 5-level user relationship intelligence state in SQLite."""
    if not user_id:
        return False
    bkey = _tl_bot_key(bot_id)
    now = float(updated_ts if updated_ts is not None else time.time())
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_relationship_profiles
                    (user_id, bot_id, level, interaction_count, quality_score,
                     mutual_familiarity, consistency_days_json, explicit_preference, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, bot_id) DO UPDATE SET
                    level = excluded.level,
                    interaction_count = excluded.interaction_count,
                    quality_score = excluded.quality_score,
                    mutual_familiarity = excluded.mutual_familiarity,
                    consistency_days_json = excluded.consistency_days_json,
                    explicit_preference = excluded.explicit_preference,
                    updated_ts = excluded.updated_ts
                """,
                (
                    int(user_id),
                    bkey,
                    str(level),
                    int(interaction_count),
                    float(quality_score),
                    float(mutual_familiarity),
                    str(consistency_days_json),
                    str(explicit_preference),
                    now,
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def get_relationship_profile_db(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """Load persisted 5-level user relationship profile from SQLite."""
    if not user_id:
        return None
    bkey = _tl_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute(
                """
                SELECT level, interaction_count, quality_score, mutual_familiarity,
                       consistency_days_json, explicit_preference, updated_ts
                FROM cold_relationship_profiles
                WHERE user_id=? AND bot_id=?
                """,
                (int(user_id), bkey),
            ).fetchone()
            if not row:
                return None
            return {
                "user_id": int(user_id),
                "bot_id": bkey,
                "level": str(row[0]),
                "interaction_count": int(row[1] or 0),
                "quality_score": float(row[2] or 0.0),
                "mutual_familiarity": float(row[3] or 0.0),
                "consistency_days_json": str(row[4] or "[]"),
                "explicit_preference": str(row[5] or ""),
                "updated_ts": float(row[6] or 0.0),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        except Exception:
            return None
        finally:
            _maybe_close(conn)


def set_topic_comfort_boundary_db(
    user_id: int,
    topic: str,
    *,
    bot_id: Optional[Any] = None,
    comfort_state: str = "neutral",
    opt_out: bool = False,
    strikes: int = 0,
    reason: str = "",
    updated_ts: Optional[float] = None,
) -> bool:
    """Persist per-user, per-topic comfort boundary separately from relationship familiarity."""
    if not user_id or not topic:
        return False
    bkey = _tl_bot_key(bot_id)
    now = float(updated_ts if updated_ts is not None else time.time())
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_comfort_boundaries
                    (user_id, bot_id, topic, comfort_state, opt_out, strikes, reason, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, bot_id, topic) DO UPDATE SET
                    comfort_state = excluded.comfort_state,
                    opt_out = excluded.opt_out,
                    strikes = excluded.strikes,
                    reason = excluded.reason,
                    updated_ts = excluded.updated_ts
                """,
                (
                    int(user_id),
                    bkey,
                    str(topic).strip().lower()[:64],
                    str(comfort_state),
                    1 if opt_out else 0,
                    int(strikes),
                    str(reason)[:160],
                    now,
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def get_user_comfort_boundaries_db(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
) -> Dict[str, Dict[str, Any]]:
    """Return map of topic -> comfort boundary state for a user."""
    if not user_id:
        return {}
    bkey = _tl_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute(
                """
                SELECT topic, comfort_state, opt_out, strikes, reason, updated_ts
                FROM cold_comfort_boundaries
                WHERE user_id=? AND bot_id=?
                ORDER BY updated_ts DESC
                LIMIT 64
                """,
                (int(user_id), bkey),
            ).fetchall()
            return {
                str(r[0]): {
                    "comfort_state": str(r[1]),
                    "opt_out": bool(r[2]),
                    "strikes": int(r[3] or 0),
                    "reason": str(r[4] or ""),
                    "updated_ts": float(r[5] or 0.0),
                }
                for r in rows
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {}
        except Exception:
            return {}
        finally:
            _maybe_close(conn)


def save_emotional_context_db(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
    detected_emotion: str = "neutral",
    confidence: float = 0.5,
    evidence_type: str = "ambiguous_text",
    conversation_context: str = "casual",
    recommended_tone: str = "neutral",
    updated_ts: Optional[float] = None,
) -> bool:
    """Persist the user's latest confidence-scored emotional context snapshot."""
    if not user_id:
        return False
    bkey = _tl_bot_key(bot_id)
    now = float(updated_ts if updated_ts is not None else time.time())
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT INTO cold_emotional_context
                    (user_id, bot_id, detected_emotion, confidence, evidence_type,
                     conversation_context, recommended_tone, updated_ts)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id, bot_id) DO UPDATE SET
                    detected_emotion = excluded.detected_emotion,
                    confidence = excluded.confidence,
                    evidence_type = excluded.evidence_type,
                    conversation_context = excluded.conversation_context,
                    recommended_tone = excluded.recommended_tone,
                    updated_ts = excluded.updated_ts
                """,
                (
                    int(user_id),
                    bkey,
                    str(detected_emotion),
                    float(confidence),
                    str(evidence_type),
                    str(conversation_context),
                    str(recommended_tone),
                    now,
                ),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def get_emotional_context_db(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """Load the user's latest persisted emotional context snapshot."""
    if not user_id:
        return None
    bkey = _tl_bot_key(bot_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            row = conn.execute(
                """
                SELECT detected_emotion, confidence, evidence_type,
                       conversation_context, recommended_tone, updated_ts
                FROM cold_emotional_context
                WHERE user_id=? AND bot_id=?
                """,
                (int(user_id), bkey),
            ).fetchone()
            if not row:
                return None
            return {
                "detected_emotion": str(row[0]),
                "confidence": float(row[1] or 0.0),
                "evidence_type": str(row[2]),
                "conversation_context": str(row[3]),
                "recommended_tone": str(row[4]),
                "updated_ts": float(row[5] or 0.0),
            }
        except sqlite3.Error:
            _invalidate_conn(conn)
            return None
        except Exception:
            return None
        finally:
            _maybe_close(conn)


def enqueue_sync_outbox(
    collection_name: str,
    entity_key: str,
    payload_json: str,
    idempotency_key: str,
    *,
    created_ts: Optional[float] = None,
) -> bool:
    """Insert an idempotent Mongo/SQLite synchronization event into cold_sync_outbox."""
    now = float(created_ts if created_ts is not None else time.time())
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute(
                """
                INSERT OR IGNORE INTO cold_sync_outbox
                    (collection_name, entity_key, payload_json, idempotency_key, synced, attempts, created_ts)
                VALUES (?, ?, ?, ?, 0, 0, ?)
                """,
                (str(collection_name), str(entity_key), str(payload_json), str(idempotency_key), now),
            )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def get_pending_sync_outbox(limit: int = 50) -> List[Dict[str, Any]]:
    """Return pending unsynchronized outbox records ordered oldest-first."""
    lim = max(1, min(200, int(limit)))
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            rows = conn.execute(
                """
                SELECT id, collection_name, entity_key, payload_json, idempotency_key, attempts, created_ts
                FROM cold_sync_outbox
                WHERE synced=0 AND attempts < 10
                ORDER BY id ASC LIMIT ?
                """,
                (lim,),
            ).fetchall()
            return [
                {
                    "id": int(r[0]),
                    "collection_name": str(r[1]),
                    "entity_key": str(r[2]),
                    "payload_json": str(r[3]),
                    "idempotency_key": str(r[4]),
                    "attempts": int(r[5] or 0),
                    "created_ts": float(r[6] or 0.0),
                }
                for r in rows
            ]
        except sqlite3.Error:
            _invalidate_conn(conn)
            return []
        except Exception:
            return []
        finally:
            _maybe_close(conn)


def mark_sync_outbox_done(outbox_id: int, *, success: bool = True) -> bool:
    """Mark an outbox row as synced or increment failure retry count."""
    now = time.time()
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            if success:
                conn.execute(
                    "UPDATE cold_sync_outbox SET synced=1, synced_ts=? WHERE id=?",
                    (now, int(outbox_id)),
                )
            else:
                conn.execute(
                    "UPDATE cold_sync_outbox SET attempts=attempts+1 WHERE id=?",
                    (int(outbox_id),),
                )
            conn.commit()
            return True
        except sqlite3.Error:
            _invalidate_conn(conn)
            return False
        except Exception:
            return False
        finally:
            _maybe_close(conn)


def invalidate_cold_memory_by_source(
    user_id: int,
    *,
    source_msg_ids: Sequence[int] = (),
    text_snippet: str = "",
    bot_id: Optional[Any] = None,
) -> Dict[str, int]:
    """
    Invalidate stale derived timeline/semantic memories after a user edits or deletes
    source messages (V5 #22 Derived Memory Invalidation).
    """
    uid = int(user_id or 0)
    if uid <= 0:
        return {"timeline_removed": 0, "semantic_removed": 0}
    bkey = _tl_bot_key(bot_id)
    ids = [int(mid) for mid in (source_msg_ids or ()) if int(mid or 0) > 0][:50]
    snip = " ".join(str(text_snippet or "").split()).lower()[:80]
    if not ids and not snip:
        return {"timeline_removed": 0, "semantic_removed": 0}

    tl_removed = 0
    sem_removed = 0
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            try:
                conn.execute("ALTER TABLE cold_timeline ADD COLUMN source_msg_id INTEGER DEFAULT 0")
            except sqlite3.OperationalError:
                pass
            if ids:
                q_marks = ",".join("?" for _ in ids)
                cur = conn.execute(
                    f"DELETE FROM cold_timeline WHERE user_id=? AND bot_id=? AND source_msg_id IN ({q_marks})",
                    [uid, bkey, *ids],
                )
                tl_removed += int(cur.rowcount or 0)
            if snip:
                esc_snip = snip.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                like_pat = f"%{esc_snip}%"
                cur_tl = conn.execute(
                    "DELETE FROM cold_timeline WHERE id IN (SELECT id FROM cold_timeline WHERE user_id=? AND bot_id=? AND lower(text) LIKE ? ESCAPE '\\' LIMIT 50)",
                    (uid, bkey, like_pat),
                )
                tl_removed += int(cur_tl.rowcount or 0)
                cur_sem = conn.execute(
                    "DELETE FROM cold_semantic_memories WHERE id IN (SELECT id FROM cold_semantic_memories WHERE user_id=? AND lower(text) LIKE ? ESCAPE '\\' LIMIT 50)",
                    (uid, like_pat),
                )
                sem_removed += int(cur_sem.rowcount or 0)
            if tl_removed or sem_removed:
                conn.commit()
            return {"timeline_removed": tl_removed, "semantic_removed": sem_removed}
        except sqlite3.Error:
            _invalidate_conn(conn)
            return {"timeline_removed": 0, "semantic_removed": 0}
        except Exception:
            return {"timeline_removed": 0, "semantic_removed": 0}
        finally:
            _maybe_close(conn)
