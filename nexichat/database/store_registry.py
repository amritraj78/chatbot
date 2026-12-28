"""Unified SQLite & Local Store Registry (D4-R1, D4-R2, D4-R7, D4-R11, D4-R12).

Centralizes:
- Standard WAL / busy_timeout / synchronous / cache_size / auto_vacuum PRAGMA setup
- Lightweight `schema_migrations` version tracking across local SQLite stores
- Unified health snapshot (`get_all_stores_health`)
- Clean shutdown (`close_all_stores`)
- Cross-store privacy/GDPR erasure (`forget_user_everywhere`)
"""

from __future__ import annotations

import logging
import sqlite3
import time
from typing import Any, Dict, List, Optional

logger = logging.getLogger("nexichat.database.store_registry")

STANDARD_PRAGMAS: tuple[str, ...] = (
    "PRAGMA busy_timeout=5000",
    "PRAGMA journal_mode=WAL",
    "PRAGMA synchronous=NORMAL",
    "PRAGMA temp_store=MEMORY",
    "PRAGMA cache_size=-4000",
    "PRAGMA auto_vacuum=INCREMENTAL",
    "PRAGMA foreign_keys=ON",
)


def apply_standard_sqlite_pragmas(conn: sqlite3.Connection) -> None:
    """Apply consistent Koyeb-safe WAL & concurrency PRAGMAs to any SQLite connection (D4-R1)."""
    for stmt in STANDARD_PRAGMAS:
        try:
            conn.execute(stmt)
        except Exception:
            pass


def ensure_schema_version(conn: sqlite3.Connection, store_name: str, version: int) -> int:
    """Ensure `schema_migrations` table exists and record the current store schema version (D4-R2)."""
    try:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "store_name TEXT PRIMARY KEY, "
            "version INTEGER NOT NULL, "
            "updated_at REAL NOT NULL)"
        )
        row = conn.execute(
            "SELECT version FROM schema_migrations WHERE store_name = ?",
            (str(store_name),),
        ).fetchone()
        current = int(row[0]) if row and row[0] is not None else 0
        if int(version) > current:
            conn.execute(
                "INSERT OR REPLACE INTO schema_migrations (store_name, version, updated_at) VALUES (?, ?, ?)",
                (str(store_name), int(version), time.time()),
            )
            conn.commit()
            return int(version)
        return current
    except Exception:
        return int(version)


def get_all_stores_health() -> Dict[str, Any]:
    """Return a lightweight health summary across all local SQLite and in-RAM stores (D4-R7)."""
    health: Dict[str, Any] = {"stores": {}, "ok": True}
    try:
        from nexichat.database import cold_store

        pragma_res = cold_store.run_sqlite_health_pragma("quick_check", checkpoint=False)
        health["stores"]["cold_store"] = {
            "path": cold_store.get_cold_db_path(),
            "quick_check": pragma_res,
            "ok": str(pragma_res).lower() == "ok",
        }
        if str(pragma_res).lower() != "ok":
            health["ok"] = False
    except Exception as exc:
        health["stores"]["cold_store"] = {"ok": False, "error": type(exc).__name__}
        health["ok"] = False

    try:
        from nexichat.database.annotation_store import annotation_store

        health["stores"]["annotation_store"] = {
            "path": getattr(annotation_store, "db_path", ""),
            "ok": True,
        }
    except Exception as exc:
        health["stores"]["annotation_store"] = {"ok": False, "error": type(exc).__name__}

    try:
        from nexichat.database.pending_message_store import pending_message_store

        health["stores"]["pending_message_store"] = {
            "path": getattr(pending_message_store, "db_path", ""),
            "ok": True,
        }
    except Exception as exc:
        health["stores"]["pending_message_store"] = {"ok": False, "error": type(exc).__name__}

    try:
        from nexichat.storage_engine.user_graph import user_graph_store

        health["stores"]["user_graph"] = user_graph_store.get_snapshot()
    except Exception as exc:
        health["stores"]["user_graph"] = {"ok": False, "error": type(exc).__name__}

    return health


def close_all_stores() -> List[str]:
    """Gracefully checkpoint and close all registered SQLite stores on shutdown/test teardown (D4-R11)."""
    closed: List[str] = []
    try:
        from nexichat.database import cold_store

        cold_store.close_cold_store()
        closed.append("cold_store")
    except Exception:
        pass
    try:
        from nexichat.database.annotation_store import annotation_store

        if hasattr(annotation_store, "close"):
            annotation_store.close()
            closed.append("annotation_store")
    except Exception:
        pass
    try:
        from nexichat.database.pending_message_store import pending_message_store

        if hasattr(pending_message_store, "close"):
            pending_message_store.close()
            closed.append("pending_message_store")
    except Exception:
        pass
    return closed


def _build_forget_retained_policy(bot_id: Optional[Any] = None) -> Dict[str, str]:
    policy: Dict[str, str] = {
        "group_cold_rows": "retained_shared_group_context",
        "ephemeral_style_caches": "cleared_globally_by_user_id",
    }
    if bot_id not in (None, "", 0, "0", "main"):
        policy["main_global_cold_tables"] = "retained_clone_scoped_forget"
    return policy


async def forget_user_everywhere_async(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
) -> Dict[str, Any]:
    """Single unified async /forget entry point across every memory tier returning a structured forget receipt (Issue 9h/C1r)."""
    import asyncio

    uid = int(user_id)
    now_ts = time.time()
    failed: List[str] = []
    deleted: Dict[str, Any] = {}
    # 9r(6): Main forget (None/'main'/0/'0') explicitly passes bot_id=0 so clone data is NEVER wiped!
    # Only explicit bot_id='all' performs a global multi-bot wipe (bid_int=None).
    if bot_id == "all":
        bid_int: Optional[int] = None
        scoped_bot_arg: Optional[Any] = None
        dm_bot_arg: Optional[Any] = None
    elif bot_id in (None, "", 0, "0", "main"):
        bid_int = 0
        scoped_bot_arg = 0
        dm_bot_arg = None
    else:
        try:
            _parsed_bid = int(str(bot_id).strip(), 10)
        except (TypeError, ValueError):
            logger.warning("Refusing main-bot fallback for unrecognized non-numeric bot_id=%r in forget flow", bot_id)
            return {"error": f"invalid_bot_id:{bot_id}"}
        bid_int = _parsed_bid
        scoped_bot_arg = _parsed_bid
        dm_bot_arg = _parsed_bid

    try:
        from nexichat.ai.chat_flow import chat_turn_coordinator

        if hasattr(chat_turn_coordinator, "cancel_user_pending_bursts"):
            _pb_cnt = chat_turn_coordinator.cancel_user_pending_bursts(uid, bot_id=bid_int)
        elif hasattr(chat_turn_coordinator, "cancel_chat_pending_burst"):
            _pb_cnt = chat_turn_coordinator.cancel_chat_pending_burst(uid, bot_id=bid_int or 0)
        else:
            _pb_cnt = 0
        deleted["pending_bursts"] = int(_pb_cnt or 0)
    except Exception as exc:
        failed.append(f"pending:{type(exc).__name__}")

    from nexichat.ai.memory_manager import memory_manager
    from nexichat.database.chatbot import clear_dm_history, clear_vivid_user_memory
    from nexichat.storage_engine.user_graph import user_graph_store

    for sname, coro in (
        ("dm_history", clear_dm_history(uid, bot_id=dm_bot_arg)),
        ("vivid_memory", clear_vivid_user_memory(uid, bot_id=dm_bot_arg)),
        (
            "local_memory",
            asyncio.wait_for(asyncio.to_thread(memory_manager.delete_user_local_memory, uid, bot_id=dm_bot_arg), timeout=10.0),
        ),
    ):
        try:
            res = await coro
            deleted[sname] = int(res) if isinstance(res, int) else 0
        except Exception as exc:
            failed.append(f"{sname}:{type(exc).__name__}")

    try:
        _ug_cnt = user_graph_store.clear_user(uid, bot_id=scoped_bot_arg)
        if hasattr(user_graph_store, "mark_bucket_dirty"):
            user_graph_store.mark_bucket_dirty(abs(uid) % 16)
        deleted["user_graph"] = int(_ug_cnt or 0)
    except Exception as exc:
        failed.append(f"user_graph:{type(exc).__name__}")

    if bot_id in (None, "", 0, "0", "main", "all"):
        try:
            from nexichat.database.telegram_db import remove_user_pointer_from_master_index_async

            ptr_ok = await remove_user_pointer_from_master_index_async(uid, client=client)
            deleted["tg_master_index"] = 1 if ptr_ok else 0
            if not ptr_ok:
                failed.append("tg_master_index:persist_failed")
        except Exception as exc:
            deleted["tg_master_index"] = 0
            failed.append(f"tg_master_index:{type(exc).__name__}")

    try:
        from nexichat.database.annotation_store import annotation_store
        from nexichat.ai.telegram_reaction_engine import contextual_reaction_engine
        from nexichat.ai.natural_expression_engine import natural_expression_engine
        from nexichat.ai.shared_reference_engine import shared_reference_engine
        from nexichat.ai.epistemic_temporal_v4 import conversation_focus_manager, user_format_preferences
        from nexichat.ai.conversational_polish_v5 import reply_structure_tracker
        from nexichat.ai.social_intelligence_v4 import user_formality_memory
        from nexichat.brain.memory.vector_index import semantic_vector_index
        from nexichat.ai.offline_evolution import clear_user_offline_state
        from nexichat.database.cold_store import delete_user_proactive_checkins, delete_user_tg_retry_queue
        from nexichat.database.pending_message_store import pending_message_store

        for sname, fn in (
            ("reactions", lambda: contextual_reaction_engine.clear_user_state(uid, bot_id=bid_int)),
            ("expression", lambda: natural_expression_engine.clear_user(uid)),
            ("shared_ref", lambda: shared_reference_engine.clear_user(uid)),
            ("focus", lambda: conversation_focus_manager.clear_user(uid, bot_id=bid_int)),
            ("format_pref", lambda: user_format_preferences.clear_user(uid, bot_id=bid_int)),
            ("reply_struct", lambda: reply_structure_tracker.clear_user(uid)),
            ("formality", lambda: user_formality_memory.clear_user(uid, bot_id=bid_int)),
            ("annotations", lambda: annotation_store.delete_user_annotations(uid, bot_id=bid_int)),
            ("vector_index", lambda: semantic_vector_index.forget_user(uid, bot_id=scoped_bot_arg) if hasattr(semantic_vector_index, "forget_user") else semantic_vector_index.clear_user(uid)),
            ("offline_vault", lambda: clear_user_offline_state(uid, bot_id=bid_int)),
            ("tg_retry_queue", lambda: delete_user_tg_retry_queue(uid, bot_id=scoped_bot_arg)),
            ("pending_batches", lambda: pending_message_store.delete_user_pending_batches(uid, bot_id=bid_int)),
            ("self_learning", lambda: __import__("nexichat.ai.self_learning", fromlist=["clear_user_self_learning"]).clear_user_self_learning(uid, bot_id=bid_int)),
        ):
            try:
                val = fn()
                deleted[sname] = int(val) if isinstance(val, (int, bool)) else 0
            except Exception as exc:
                failed.append(f"{sname}:{type(exc).__name__}")
        try:
            chk_n = await asyncio.wait_for(
                asyncio.to_thread(delete_user_proactive_checkins, uid, bot_id=scoped_bot_arg),
                timeout=6.0,
            )
            deleted["proactive_checkins"] = int(chk_n or 0)
        except Exception as exc:
            failed.append(f"proactive_checkins:{type(exc).__name__}")
    except Exception as exc:
        failed.append(f"extended:{type(exc).__name__}")

    return {
        "ok": len(failed) == 0,
        "user_id": uid,
        "bot_id": bot_id,
        "deleted": deleted,
        "failed": failed,
        "retained_by_policy": _build_forget_retained_policy(bot_id),
        "forgotten_at": now_ts,
    }
