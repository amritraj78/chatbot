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
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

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
    return ("unittest" in sys.modules) or bool(os.getenv("TESTING"))


def get_cold_db_path() -> str:
    if _db_path_override is not None:
        return _db_path_override
    if _is_test_env():
        return ":memory:"
    os.makedirs(os.path.dirname(_DEFAULT_DB_PATH), exist_ok=True)
    return _DEFAULT_DB_PATH


def close_cold_store() -> None:
    """Safely close cached SQLite connections (called on shutdown or path change)."""
    global _mem_conn, _disk_conn, _disk_conn_path
    with _lock:
        for c in (_mem_conn, _disk_conn):
            if c is not None:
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
        close_cold_store()
        _db_path_override = path


def _connect() -> sqlite3.Connection:
    global _mem_conn, _disk_conn, _disk_conn_path
    path = get_cold_db_path()
    if path == ":memory:":
        if _mem_conn is None:
            _mem_conn = sqlite3.connect(":memory:", check_same_thread=False)
            _init_schema(_mem_conn)
        return _mem_conn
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
        conn.execute("PRAGMA cache_size=-8000")
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        chk = conn.execute("PRAGMA quick_check").fetchone()
        if not chk or str(chk[0]).lower() != "ok":
            raise sqlite3.DatabaseError(f"quick_check failed: {chk}")
        _init_schema(conn)
    except sqlite3.DatabaseError:
        try:
            if conn is not None:
                conn.close()
        except Exception:
            pass
        corrupt_path = f"{path}.corrupt"
        try:
            if os.path.exists(path):
                os.replace(path, corrupt_path)
            for suffix in ("-wal", "-shm"):
                if os.path.exists(path + suffix):
                    os.remove(path + suffix)
        except Exception:
            pass
        conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
        conn.execute("PRAGMA busy_timeout=5000")
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.execute("PRAGMA temp_store=MEMORY")
        conn.execute("PRAGMA cache_size=-8000")
        conn.execute("PRAGMA auto_vacuum=INCREMENTAL")
        _init_schema(conn)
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
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_replies (
            word TEXT NOT NULL,
            word_norm TEXT NOT NULL,
            word_skel TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'group',
            priority INTEGER NOT NULL DEFAULT 1,
            score INTEGER NOT NULL DEFAULT 0,
            PRIMARY KEY (word, content)
        )
        """
    )
    try:
        conn.execute("ALTER TABLE cold_replies ADD COLUMN word_skel TEXT NOT NULL DEFAULT ''")
    except sqlite3.OperationalError:
        pass
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_replies_norm ON cold_replies(word_norm)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_replies_skel ON cold_replies(word_skel)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_qa (
            q_norm TEXT PRIMARY KEY,
            q_raw TEXT NOT NULL,
            a TEXT NOT NULL,
            priority INTEGER NOT NULL DEFAULT 1
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_qa_raw ON cold_qa(q_raw)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS quarantine_replies (
            word_norm TEXT NOT NULL,
            content TEXT NOT NULL,
            word TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL DEFAULT 'group',
            hits INTEGER NOT NULL DEFAULT 1,
            updated_at REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (word_norm, content)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_timeline (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scope TEXT NOT NULL,
            user_id INTEGER NOT NULL DEFAULT 0,
            chat_id INTEGER NOT NULL DEFAULT 0,
            bot_id TEXT NOT NULL DEFAULT 'main',
            role TEXT NOT NULL,
            sender_name TEXT NOT NULL DEFAULT '',
            chat_title TEXT NOT NULL DEFAULT '',
            text TEXT NOT NULL,
            norm_text TEXT NOT NULL DEFAULT '',
            ts REAL NOT NULL,
            day_key TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_tl_user_scope_ts ON cold_timeline(scope, user_id, bot_id, ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_tl_chat_ts ON cold_timeline(scope, chat_id, bot_id, ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_tl_ts ON cold_timeline(ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_tl_norm ON cold_timeline(norm_text)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_tl_dedup ON cold_timeline(scope, user_id, chat_id, bot_id, ts)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_quarantine_updated ON quarantine_replies(updated_at)")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_digests (
            scope TEXT NOT NULL,
            entity_id INTEGER NOT NULL,
            bot_id TEXT NOT NULL DEFAULT 'main',
            day_key TEXT NOT NULL,
            title TEXT NOT NULL DEFAULT '',
            highlights TEXT NOT NULL DEFAULT '',
            keywords TEXT NOT NULL DEFAULT '',
            msg_count INTEGER NOT NULL DEFAULT 0,
            updated_ts REAL NOT NULL DEFAULT 0,
            PRIMARY KEY (scope, entity_id, bot_id, day_key)
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cold_digests_updated ON cold_digests(updated_ts)")
    _init_fts5(conn)
    conn.commit()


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
                saved += len(r_rows)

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
                saved += len(q_rows)
            conn.commit()
        except sqlite3.Error as e:
            _invalidate_conn(conn)
            logger.debug(f"Cold store flush notice: {e}")
        except Exception as e:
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
        cb_mod = sys.modules.get("nexichat.database.chatbot")
        norm_fn = getattr(cb_mod, "normalize_hinglish", None) if cb_mod is not None else None
        if norm_fn is None and cb_mod is None:
            from nexichat.database.chatbot import normalize_hinglish as norm_fn
        if norm_fn is not None:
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

    now_ts = float(ts if ts is not None else time.time())
    cutoff = time.time() - TIMELINE_RETENTION_SEC
    if now_ts < cutoff:
        return False

    bkey = _tl_bot_key(bot_id)
    dkey = _ist_day_key(now_ts)
    ntext = _tl_norm(clean_text)
    sname = " ".join(str(sender_name or "").split())[:32]
    ctitle = " ".join(str(chat_title or "").split())[:42]

    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            # Dedup consecutive identical turns within 45s (anti-spam & anti-double-write shield)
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
                INSERT INTO cold_timeline (scope, user_id, chat_id, bot_id, role, sender_name, chat_title, text, norm_text, ts, day_key)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (sc, uid, cid, bkey, role, sname, ctitle, clean_text, ntext, now_ts, dkey),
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
                if not chat_id:
                    return []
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
        if any(t in kws or any(kw in t or t in kw for kw in kws if len(kw) >= 4) for t in tokens):
            found.add(concept)
        elif any(f" {kw} " in f" {joined} " for kw in kws):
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
            saw_bot_reply = False

            for idx_r, (role, txt, ntxt, r_ts, dkey, sc) in enumerate(rows):
                if dkey:
                    days_set.add(str(dkey))
                if role != "user":
                    saw_bot_reply = True
                if role == "user":
                    user_msgs += 1
                    clean_t = str(txt or "").strip()
                    if len(clean_t.split()) >= 4 and (not include_dm or sc == "dm" or not user_id):
                        oldest_user_highlight = clean_t[:85]
                    if (
                        not saw_bot_reply
                        and idx_r <= 5
                        and not pending_question
                        and (
                            "?" in clean_t
                            or re.search(r"\b(kya|kaise|kahan|kab|kyun|batao|bata\s+na|yaad\s+hai)\b", str(ntxt or ""))
                        )
                        and len(clean_t.split()) >= 3
                    ):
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

            for idx_r, (role, txt, r_ts, dkey) in enumerate(rows):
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
                if sc == "dm" and forget_ts_map:
                    f_ts = float(forget_ts_map.get((uid, bkey)) or forget_ts_map.get((uid, "*")) or 0.0)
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


def clear_user_cold_timeline(user_id: int, bot_id: Optional[Any] = None) -> int:
    """Erase a user's private DM 14-day timeline & DM digests cleanly on /forget."""
    if not user_id:
        return 0
    bkey = _tl_bot_key(bot_id)
    uid = int(user_id)
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            cur = conn.execute(
                "DELETE FROM cold_timeline WHERE scope='dm' AND user_id=? AND bot_id=?",
                (uid, bkey),
            )
            conn.execute(
                "DELETE FROM cold_digests WHERE scope='dm' AND entity_id=? AND bot_id=?",
                (uid, bkey),
            )
            conn.commit()
            return int(cur.rowcount or 0)
        except sqlite3.Error:
            _invalidate_conn(conn)
            return 0
        except Exception:
            return 0
        finally:
            _maybe_close(conn)


def prune_expired_timeline(*, now_ts: Optional[float] = None) -> int:
    """Purge rows strictly older than 14 days."""
    ref_now = float(now_ts if now_ts is not None else time.time())
    cutoff = ref_now - TIMELINE_RETENTION_SEC
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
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
                for w, c, src in conn.execute("SELECT word, content, source FROM cold_replies").fetchall():
                    if not reply_valid_fn(str(w or ""), str(c or ""), str(src or "group")):
                        bad_keys.append((w, c))
                if bad_keys:
                    conn.executemany("DELETE FROM cold_replies WHERE word=? AND content=?", bad_keys)
                    stats["replies_removed"] += len(bad_keys)

            if qa_valid_fn is not None:
                bad_qa: List[str] = []
                for qn, qr, ans in conn.execute("SELECT q_norm, q_raw, a FROM cold_qa").fetchall():
                    if not qa_valid_fn(str(qr or qn or ""), str(ans or "")):
                        bad_qa.append(qn)
                if bad_qa:
                    conn.executemany("DELETE FROM cold_qa WHERE q_norm=?", [(q,) for q in bad_qa])
                    stats["qa_removed"] += len(bad_qa)

            cur_q = conn.execute("DELETE FROM quarantine_replies WHERE updated_at > 0 AND updated_at < ?", (q_cutoff,))
            stats["quarantine_removed"] = int(cur_q.rowcount or 0)

            cur_tl = conn.execute("DELETE FROM cold_timeline WHERE ts < ?", (tl_cutoff,))
            conn.execute("DELETE FROM cold_digests WHERE updated_ts < ?", (tl_cutoff,))
            stats["timeline_removed"] = int(cur_tl.rowcount or 0)

            conn.commit()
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


def clear_cold_store() -> None:
    """Reset cold SQLite tables cleanly."""
    with _lock:
        conn: Optional[sqlite3.Connection] = None
        try:
            conn = _connect()
            conn.execute("DELETE FROM cold_replies")
            conn.execute("DELETE FROM cold_qa")
            conn.execute("DELETE FROM quarantine_replies")
            conn.execute("DELETE FROM cold_timeline")
            conn.execute("DELETE FROM cold_digests")
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        except Exception:
            pass
        finally:
            _maybe_close(conn)
