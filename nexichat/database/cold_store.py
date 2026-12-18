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
import time
import atexit
import difflib
import random
import sqlite3
import threading
import logging
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

logger = logging.getLogger(__name__)

_BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_DEFAULT_DB_PATH = os.path.join(_BASE_DIR, "cache", "cold_memory.sqlite")

_lock = threading.RLock()
_db_path_override: Optional[str] = None
_mem_conn: Optional[sqlite3.Connection] = None
_disk_conn: Optional[sqlite3.Connection] = None
_disk_conn_path: Optional[str] = None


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
    conn = sqlite3.connect(path, timeout=5.0, check_same_thread=False)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA temp_store=MEMORY")
    _init_schema(conn)
    _disk_conn = conn
    _disk_conn_path = path
    return conn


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
    conn.commit()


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


def _maybe_close(conn: sqlite3.Connection) -> None:
    if conn is not _mem_conn and conn is not _disk_conn:
        try:
            conn.close()
        except Exception:
            pass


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
        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO cold_replies (word, word_norm, word_skel, content, source, priority, score)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(word, content) DO UPDATE SET
                    word_norm=excluded.word_norm,
                    word_skel=CASE WHEN excluded.word_skel != '' THEN excluded.word_skel ELSE cold_replies.word_skel END,
                    source=CASE WHEN excluded.priority > cold_replies.priority THEN excluded.source ELSE cold_replies.source END,
                    priority=MAX(cold_replies.priority, excluded.priority),
                    score=excluded.score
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
        conn = _connect()
        try:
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
        conn = _connect()
        try:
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
        conn = _connect()
        try:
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
                        score=excluded.score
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
        conn = _connect()
        try:
            rows = []
            if probes:
                placeholders = ",".join("?" for _ in probes)
                cur = conn.execute(
                    f"""
                    SELECT word, word_norm, content, source, priority, score
                    FROM cold_replies
                    WHERE (word IN ({placeholders}) OR word_norm IN ({placeholders}))
                      AND (source = 'manual' OR score > -3)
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
                      AND (source = 'manual' OR score > -3)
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
                      AND (source = 'manual' OR score > -3)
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
        conn = _connect()
        try:
            like_clauses = " OR ".join("word_norm LIKE ?" for _ in probes)
            params = [f"%{p}%" for p in probes]
            cur = conn.execute(
                f"""
                SELECT word, word_norm, content, source, priority, score
                FROM cold_replies
                WHERE ({like_clauses})
                  AND (source = 'manual' OR score > -3)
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
        conn = _connect()
        try:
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
        conn = _connect()
        try:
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


def clear_cold_store() -> None:
    """Reset cold SQLite tables cleanly."""
    with _lock:
        conn = _connect()
        try:
            conn.execute("DELETE FROM cold_replies")
            conn.execute("DELETE FROM cold_qa")
            conn.execute("DELETE FROM quarantine_replies")
            conn.commit()
        except sqlite3.Error:
            _invalidate_conn(conn)
        except Exception:
            pass
        finally:
            _maybe_close(conn)
