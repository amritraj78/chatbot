"""Pillar 10: Autonomous Memory, Engagement & Proactive Self-Evolution Engine.

Automatically maintains and evolves long-term SQLite memory & relationship tables:
- Prunes old completed (sent=1) proactive check-ins (>14d) to prevent 24/7 table bloat.
- Enforces per-user semantic memory relevance caps (keeps newest 120 memories per user).
- Tracks live memory, relationship, and proactive engagement telemetry & health grade.
- Persists AUTO mode and generation counters in SQLite `cold_evolution_meta`.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

LOGGER = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))
_META_KEY = "memory_auto_evolution_v1"
_LOCK = threading.RLock()

_STATE: Dict[str, Any] = {
    "auto_enabled": True,
    "generation": 1,
    "self_heals": 0,
    "pruned_checkins": 0,
    "pruned_memories": 0,
    "grade": "A+",
    "last_heal_ist": "",
    "last_heal_ts": 0.0,
}
_LOADED = False


def _now_ist_str() -> str:
    return datetime.now(_IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _load_state() -> None:
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            from nexichat.database.cold_store import _connect, _lock as _cs_lock

            with _cs_lock:
                conn = _connect()
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS cold_evolution_meta "
                    "(k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
                )
                row = conn.execute(
                    "SELECT v FROM cold_evolution_meta WHERE k = ?", (_META_KEY,)
                ).fetchone()
            if row and row[0]:
                saved = json.loads(row[0])
                if isinstance(saved, dict):
                    _STATE.update(saved)
        except Exception as exc:
            LOGGER.debug("[MemEvo] meta load notice: %s", exc)
        _LOADED = True


def _persist_state() -> None:
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _LOCK:
            payload = json.dumps(_STATE, ensure_ascii=False, default=str)
        with _cs_lock:
            conn = _connect()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cold_evolution_meta "
                "(k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO cold_evolution_meta (k, v, updated_at) VALUES (?, ?, ?)",
                (_META_KEY, payload, time.time()),
            )
            conn.commit()
    except Exception as exc:
        LOGGER.debug("[MemEvo] meta persist notice: %s", exc)


def is_memory_auto_evolve_enabled() -> bool:
    _load_state()
    with _LOCK:
        return bool(_STATE.get("auto_enabled", True))


def set_memory_auto_evolve_enabled(enabled: bool) -> bool:
    _load_state()
    with _LOCK:
        _STATE["auto_enabled"] = bool(enabled)
    _persist_state()
    return bool(enabled)


def _collect_memory_table_counts() -> Dict[str, int]:
    counts = {
        "semantic_memories": 0,
        "relationships": 0,
        "pending_checkins": 0,
        "sent_checkins": 0,
        "contact_memories": 0,
    }
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _cs_lock:
            conn = _connect()
            for key, sql in (
                ("semantic_memories", "SELECT COUNT(*) FROM cold_semantic_memories"),
                ("relationships", "SELECT COUNT(*) FROM cold_relationship_state"),
                ("pending_checkins", "SELECT COUNT(*) FROM cold_proactive_checkins WHERE sent = 0"),
                ("sent_checkins", "SELECT COUNT(*) FROM cold_proactive_checkins WHERE sent = 1"),
                ("contact_memories", "SELECT COUNT(*) FROM userbot_contact_memory"),
            ):
                try:
                    row = conn.execute(sql).fetchone()
                    counts[key] = int(row[0] or 0) if row else 0
                except Exception:
                    counts[key] = 0
    except Exception as exc:
        LOGGER.debug("[MemEvo] count notice: %s", exc)
    return counts


def get_memory_evolution_stats() -> Dict[str, Any]:
    _load_state()
    with _LOCK:
        snap = dict(_STATE)
    snap["counts"] = _collect_memory_table_counts()
    return snap


def run_memory_autonomous_self_heal(
    *,
    checkin_retention_days: float = 14.0,
    max_memories_per_user: int = 120,
    force: bool = False,
) -> Dict[str, Any]:
    """Prune expired completed check-ins and cap per-user semantic memory bloat (respects auto_enabled unless force=True — T1-6)."""
    _load_state()
    with _LOCK:
        auto_on = bool(_STATE.get("auto_enabled", True))
        snap_disabled = dict(_STATE)
    if not force and not auto_on:
        snap_disabled["skipped"] = True
        snap_disabled["reason"] = "auto_disabled"
        snap_disabled["elapsed_ms"] = 0.0
        snap_disabled["just_pruned_checkins"] = 0
        snap_disabled["just_pruned_memories"] = 0
        snap_disabled["counts"] = _collect_memory_table_counts()
        return snap_disabled
    t0 = time.perf_counter()
    pruned_checkins = 0
    pruned_memories = 0
    cutoff_ts = time.time() - max(1.0, float(checkin_retention_days)) * 86400.0
    cap = max(20, int(max_memories_per_user))

    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _cs_lock:
            conn = _connect()
            try:
                cur = conn.execute(
                    "DELETE FROM cold_proactive_checkins WHERE sent = 1 AND due_ts < ?",
                    (cutoff_ts,),
                )
                pruned_checkins = max(0, int(cur.rowcount or 0))
            except Exception as exc:
                LOGGER.debug("[MemEvo] checkin prune notice: %s", exc)

            try:
                over_users = conn.execute(
                    "SELECT user_id FROM cold_semantic_memories GROUP BY user_id HAVING COUNT(*) > ?",
                    (cap,),
                ).fetchall()
                for (uid,) in over_users:
                    cur = conn.execute(
                        "DELETE FROM cold_semantic_memories WHERE user_id = ? AND id NOT IN ("
                        "SELECT id FROM cold_semantic_memories WHERE user_id = ? ORDER BY ts DESC LIMIT ?)",
                        (uid, uid, cap),
                    )
                    pruned_memories += max(0, int(cur.rowcount or 0))
            except Exception as exc:
                LOGGER.debug("[MemEvo] semantic cap notice: %s", exc)

            if pruned_checkins > 0 or pruned_memories > 0:
                conn.commit()
    except Exception as exc:
        LOGGER.debug("[MemEvo] self-heal error: %s", exc)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    with _LOCK:
        _STATE["self_heals"] = int(_STATE.get("self_heals", 0)) + 1
        _STATE["generation"] = int(_STATE.get("generation", 1)) + 1
        _STATE["pruned_checkins"] = int(_STATE.get("pruned_checkins", 0)) + pruned_checkins
        _STATE["pruned_memories"] = int(_STATE.get("pruned_memories", 0)) + pruned_memories
        _STATE["grade"] = "A+" if elapsed_ms < 200.0 else ("A" if elapsed_ms < 500.0 else "B+")
        _STATE["last_heal_ist"] = _now_ist_str()
        _STATE["last_heal_ts"] = time.time()
        snap = dict(_STATE)
    _persist_state()
    snap["elapsed_ms"] = elapsed_ms
    snap["just_pruned_checkins"] = pruned_checkins
    snap["just_pruned_memories"] = pruned_memories
    snap["counts"] = _collect_memory_table_counts()
    return snap


def format_memory_evolve_report(notice: str = "") -> str:
    st = get_memory_evolution_stats()
    c = st.get("counts") or {}
    mode_lbl = "🟢 AUTO (ON)" if st.get("auto_enabled") else "🔴 MANUAL (OFF)"
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        "🧠 **PILLAR 10: MEMORY & ENGAGEMENT AUTO SELF-EVOLUTION**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"• **AUTO Mode:** {mode_lbl} | `Gen {st.get('generation', 1)}` • Grade `{st.get('grade', 'A+')}`\n"
        f"• **Semantic Memories:** `{c.get('semantic_memories', 0)}` | **Relationships:** `{c.get('relationships', 0)}`\n"
        f"• **Contact Memories:** `{c.get('contact_memories', 0)}` | **Pending Check-ins:** `{c.get('pending_checkins', 0)}`\n"
        f"• **Self-Heals Run:** `{st.get('self_heals', 0)}` | **Pruned Check-ins:** `{st.get('pruned_checkins', 0)}` | **Pruned Old Mem:** `{st.get('pruned_memories', 0)}`\n"
        f"• **Last Self-Heal:** `{st.get('last_heal_ist') or 'Ready'}`"
        f"{note_line}"
    )
