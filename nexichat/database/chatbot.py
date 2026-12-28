# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Student Friendly Guide)
================================================================================
Is file ka kya kaam hai?
  Ye file Chatbot ka Local RAM Memory & MongoDB Database Manager hai!
  
Isme kya-kya save hota hai?
  1. _qa_cache: AI dwara sikhe gaye Questions & Answers (Instant recall).
  2. _replies_cache: Group me users ki aapsi baatein jo bot ne learn ki hain.
  3. _stickers_cache: Group me aane wale stickers jo bot save karke wapas bhejti hai.
  4. _nicknames_cache: Users ke custom nicknames jo wo /setname se batate hain.
  5. Har save function Telegram Database me bhi log karta hai taaki data kabhi loss na ho.
================================================================================
"""

from nexichat.utils.cache_utils import BoundedDict
import os
import re
import gc
import sys
import time
import json
import hashlib
import difflib
import urllib.error
import urllib.request
import random
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Optional, Dict, Any, List, Set, Union, Tuple
from nexichat import db
from nexichat.utils.tg_compat import track_task, safe_send_message
from nexichat.database.cold_store import (
    consonant_skeleton,
    record_quarantine_reply,
    upsert_cold_reply,
    upsert_cold_qa,
    append_cold_timeline_turn,
    query_cold_timeline,
    search_cold_timeline_flashbacks,
    get_cold_14d_digests,
    get_cold_timeline_user_summary,
    get_deep_chat_history_brief,
    clear_user_cold_timeline,
    timeline_bucket_id,
    curate_cold_store,
    update_cold_reply_score,
)

logger = logging.getLogger(__name__)

from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, LoopLockRegistry as _LoopLockRegistry
from nexichat.healing.watchdog import register_bounded_cache as _reg_cache

_LOOP_LOCKS = _LoopLockRegistry(max_per_loop=1000)


def _get_async_lock(name: str) -> asyncio.Lock:
    return _LOOP_LOCKS.get_lock(name)

from nexichat.database.telegram_db import (
    log_qa_to_telegram,
    log_reply_to_telegram,
    log_sticker_to_telegram
)

chatbot_status_db = db.chatbot_status
chatai_db = db.chatai
qa_cache_db = db.qa_cache
stickers_db = db.stickers
user_nicknames_db = db.user_nicknames
afk_db = db.afk
user_vivid_memory_db = db.user_vivid_memory
api_usage_db = db.api_usage
dm_history_db = db.dm_history
tg_archive_db = db.tg_archive


def _get_user_shard_col(coll_name: str, default_col: Any, user_id: Any, *, is_write: bool = True) -> Any:
    """Return user_id % N async MongoDB shard collection when multi-cluster routing is active."""
    if not user_id or getattr(db, "is_in_memory", None) is True:
        return default_col
    try:
        target_ref = db[coll_name]
        if default_col is not target_ref:
            same_name = getattr(default_col, "name", None) == coll_name
            col_db = getattr(default_col, "database", None)
            same_db = (col_db is db) or (col_db is not None and col_db == db)
            if not (same_name and same_db) and (default_col != target_ref):
                return default_col
    except Exception:
        return default_col
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        uid_int = int(user_id)
        if is_write and mongo_shard_router._total_shards() > 1:
            _sidx, shard_db = mongo_shard_router.get_async_db_with_index(uid_int, for_write=True)
            if shard_db is None:
                return None
            mongo_shard_router.record_shard_io(uid_int, is_write=True, ok=None, shard_idx=_sidx)
            return shard_db[coll_name]
        from nexichat import get_async_mongo_shard_db
        shard_db = get_async_mongo_shard_db(uid_int)
        if shard_db is not None:
            mongo_shard_router.record_shard_io(uid_int, is_write=is_write, ok=None)
            return shard_db[coll_name]
    except Exception:
        pass
    return default_col


def _iter_user_shard_read_cols(coll_name: str, default_col: Any, user_id: Any) -> List[Any]:
    """Return [consistent_hash_col, legacy_mod_col, primary_col] (deduped) for zero-loss multi-cluster reads/deletes (N4-11)."""
    primary = _get_user_shard_col(coll_name, default_col, user_id, is_write=False)
    cols: List[Any] = [primary]
    if primary is not default_col and user_id:
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            leg_db = mongo_shard_router.get_legacy_async_db_for_user(int(user_id))
            if leg_db is not None:
                leg_col = leg_db[coll_name]
                if leg_col is not primary and leg_col is not default_col:
                    cols.append(leg_col)
        except Exception:
            pass
        cols.append(default_col)
    return cols

# In-memory caches for ultra-fast performance
_replies_cache: List[Dict[str, Any]] = []
_qa_cache: Dict[str, str] = _reg_cache(_BoundedDict(max_size=5000))
_stickers_cache: List[str] = []
_nicknames_cache: Dict[Any, str] = _reg_cache(_BoundedDict(max_size=5000))
_afk_cache: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=5000))
_afk_miss_cache: Dict[Any, float] = _reg_cache(_BoundedDict(max_size=5000))
_user_vivid_memory: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=400))
_dm_history_cache: Dict[Any, List[Dict[str, Any]]] = _reg_cache(_BoundedDict(max_size=200))
from nexichat.utils.cache_utils import BoundedDict as _HydrationBoundedDict
_dm_history_hydrated: Dict[Any, bool] = _reg_cache(_HydrationBoundedDict(max_size=2000))
_dm_tg_refs: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=2000))
_DM_FORGET_TIMESTAMPS: Dict[Any, float] = _reg_cache(
    _BoundedDict(max_size=5000), "dm_forget_timestamps", trim_exempt=True
)
_HYDRATED_TL_BUCKETS: Set[int] = set()
_group_user_last_write: Dict[Any, float] = _reg_cache(BoundedDict(max_size=2000))
_last_group_turn: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=2000))
_group_culture_memory: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=1000))
_group_recent_msgs: Dict[Any, List[str]] = _reg_cache(_BoundedDict(max_size=1000))
_conv_chains_cache: Dict[str, List[str]] = _reg_cache(_BoundedDict(max_size=3000))
DATABASE_PRIORITY_ORDER: Tuple[str, ...] = ("telegram", "mongodb", "koyeb")
_HOT_RAM_CAP = 350
_BUCKET_FETCH_COOLDOWN: Dict[Any, float] = _reg_cache(_BoundedDict(max_size=500))
_TG_VIVID_RECALL_ATTEMPTED: Dict[Any, float] = _reg_cache(_BoundedDict(max_size=1000))
_business_connections: Dict[str, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=500))
_secretary_modes: Dict[Any, Dict[str, Any]] = _reg_cache(_BoundedDict(max_size=1000))
_daily_api_usage: Dict[str, Any] = _reg_cache(_BoundedDict(max_size=120))
_last_usage_load_fail: float = 0.0
_chatbot_mode: str = "auto"
_chatbot_mode_cached_ts: float = 0.0
_last_persisted_mode: Optional[str] = None
_chat_status_cache: Dict[Any, Tuple[Dict[str, Any], float]] = _reg_cache(_BoundedDict(max_size=1000))
_RE_QA_DEDUP = re.compile(r"[^\w\s]")
_TOXIC_LEARN_RE = re.compile(r"\b(?:tameez|bakwas|block\s+kar|gandi|gaali|badtameez|madarchod|behenchod|bsdk|chutiya|ghatiya)\b", re.IGNORECASE)
_notified_milestones: set = set()
_notified_key_alerts: set = set()
_last_switch_alert_time: Dict[str, float] = _reg_cache(_BoundedDict(max_size=500))
_cache_loaded = False
_tg_hydrated_once = False
_mongo_backfilled = False


def _scoped_key(item_id: Any, bot_id: Optional[Union[int, str]] = None) -> Any:
    from nexichat.storage_engine.mongo_concurrency import CANONICAL_MAIN_BOT_ID, normalize_bot_id
    nbid = normalize_bot_id(bot_id)
    return item_id if nbid == CANONICAL_MAIN_BOT_ID else (nbid, item_id)


def _scoped_filter(field: str, item_id: Any, bot_id: Optional[Union[int, str]] = None) -> Dict[str, Any]:
    from nexichat.storage_engine.mongo_concurrency import normalize_bot_id
    return {field: item_id, "bot_id": normalize_bot_id(bot_id)}


MODE_PERSIST_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "cache", "chatbot_mode.txt")

def _read_persistent_mode() -> Optional[str]:
    try:
        if os.path.exists(MODE_PERSIST_FILE):
            with open(MODE_PERSIST_FILE, "r", encoding="utf-8") as f:
                val = f.read().strip().lower()
                if val in ["auto", "database", "api"]:
                    return val
    except Exception:
        pass
    return None

_DEFAULT_MODE_PERSIST_FILE = MODE_PERSIST_FILE

def _normalize_chatbot_mode(raw: Any) -> str:
    val = str(raw or "").strip().lower() if isinstance(raw, str) else ""
    return val if val in ("auto", "database", "api") else "auto"

def _write_persistent_mode(mode: str) -> None:
    global _last_persisted_mode
    clean_m = _normalize_chatbot_mode(mode)
    from nexichat.utils.env_bool import is_env_true as _is_env_true
    if (MODE_PERSIST_FILE == _DEFAULT_MODE_PERSIST_FILE) and (_is_env_true("TESTING") or "unittest" in sys.modules):
        return
    if _last_persisted_mode == clean_m and os.path.exists(MODE_PERSIST_FILE):
        return
    try:
        parent = os.path.dirname(MODE_PERSIST_FILE) or "."
        os.makedirs(parent, exist_ok=True)
        tmp_path = f"{MODE_PERSIST_FILE}.tmp.{os.getpid()}"
        with open(tmp_path, "w", encoding="utf-8") as f:
            f.write(clean_m)
        os.replace(tmp_path, MODE_PERSIST_FILE)
        _last_persisted_mode = clean_m
    except Exception:
        pass

async def get_chatbot_mode() -> str:
    """
    Get current chatbot reply mode:
    - 'auto': Use Live APIs (Groq -> Gemini -> NVIDIA NIM -> Free Waterfall); auto fallback to DB on exhaustion.
    - 'database': Strictly bypass all external APIs; reply only from Telegram Cloud Channel and MongoDB database.
    - 'api': Strictly use live APIs; never use database fallback.
    Default: 'auto'
    """
    global _chatbot_mode, _chatbot_mode_cached_ts
    now_m = time.monotonic()
    if "unittest" not in sys.modules and _chatbot_mode_cached_ts > 0.0 and (now_m - _chatbot_mode_cached_ts) < 20.0:
        return _normalize_chatbot_mode(_chatbot_mode)
    try:
        doc = await asyncio.wait_for(chatbot_status_db.find_one({"setting": "chatbot_mode"}), timeout=6.0)
        if doc and "mode" in doc:
            _chatbot_mode = _normalize_chatbot_mode(doc["mode"])
            _chatbot_mode_cached_ts = now_m
            _write_persistent_mode(_chatbot_mode)
            return _chatbot_mode
    except Exception:
        pass

    persisted = _read_persistent_mode()
    if persisted:
        _chatbot_mode = persisted
    _chatbot_mode = _normalize_chatbot_mode(_chatbot_mode)
    _chatbot_mode_cached_ts = now_m
    return _chatbot_mode


async def set_chatbot_mode(mode: str) -> bool:
    """Set chatbot reply mode ('auto', 'database', or 'api'). Persists DB-first so failed writes never diverge RAM/disk (T4-7)."""
    global _chatbot_mode, _chatbot_mode_cached_ts
    mode = _normalize_chatbot_mode(mode)
    try:
        await asyncio.wait_for(chatbot_status_db.update_one(
            {"setting": "chatbot_mode"},
            {"$set": {"mode": mode}},
            upsert=True
        ), timeout=6.0)
        await asyncio.wait_for(chatbot_status_db.update_one(
            {"setting": "db_fallback_mode"},
            {"$set": {"enabled": (mode in ["auto", "database"])}},
            upsert=True
        ), timeout=6.0)
    except Exception as exc:
        logger.warning("Failed to persist chatbot mode=%s to DB: %s", mode, exc)
        return False
    _chatbot_mode = mode
    _chatbot_mode_cached_ts = time.monotonic()
    _write_persistent_mode(mode)
    return True


async def _get_cached_chat_status(chat_id: int, bot_id: Optional[int] = None) -> Dict[str, Any]:
    skey = _scoped_key(chat_id, bot_id)
    now_m = time.monotonic()
    use_ttl = ("unittest" not in sys.modules)
    if use_ttl:
        cached = _chat_status_cache.get(skey)
        if cached and (now_m - cached[1]) < 20.0:
            return cached[0]
    status_doc = await asyncio.wait_for(chatbot_status_db.find_one(_scoped_filter("chat_id", chat_id, bot_id)), timeout=6.0) or {}
    if use_ttl:
        if len(_chat_status_cache) > 4000:
            _chat_status_cache.clear()
        _chat_status_cache[skey] = (dict(status_doc), now_m)
    return status_doc


async def is_chatbot_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if chatbot is enabled for a given chat (defaults to True; DB timeout/error fails open with log, GROUP-TAG-2)."""
    from nexichat.utils.env_bool import parse_stored_bool
    try:
        status_doc = await _get_cached_chat_status(chat_id, bot_id)
    except Exception as exc:
        logger.warning(
            "is_chatbot_enabled DB error/timeout chat_id=%s bot_id=%s err=%s; failing open",
            chat_id,
            bot_id,
            type(exc).__name__,
        )
        return True
    if not status_doc:
        return True
    return parse_stored_bool(status_doc.get("enabled", True), default=True)


async def set_chatbot_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable chatbot for a given chat (OCC versioned)."""
    from nexichat.storage_engine.mongo_concurrency import normalize_bot_id, occ_update_doc_async
    skey = _scoped_key(chat_id, bot_id)
    _chat_status_cache.pop(skey, None)
    nbid = normalize_bot_id(bot_id)
    await occ_update_doc_async(
        chatbot_status_db,
        _scoped_filter("chat_id", chat_id, bot_id),
        build_merged_fn=lambda rem: {**(rem or {}), "chat_id": int(chat_id), "bot_id": nbid, "enabled": enabled},
        enqueue_on_fail=False,
    )


async def is_voicemode_enabled(chat_id: int, bot_id: Optional[int] = None) -> bool:
    """Check if voice note mode is enabled for a given chat (defaults to False)."""
    from nexichat.utils.env_bool import parse_stored_bool
    status_doc = await _get_cached_chat_status(chat_id, bot_id)
    if not status_doc:
        return False
    return parse_stored_bool(status_doc.get("voicemode", False), default=False)


async def set_voicemode_enabled(chat_id: int, enabled: bool, bot_id: Optional[int] = None):
    """Enable or disable voice note mode for a given chat (OCC versioned)."""
    from nexichat.storage_engine.mongo_concurrency import normalize_bot_id, occ_update_doc_async
    skey = _scoped_key(chat_id, bot_id)
    _chat_status_cache.pop(skey, None)
    nbid = normalize_bot_id(bot_id)
    await occ_update_doc_async(
        chatbot_status_db,
        _scoped_filter("chat_id", chat_id, bot_id),
        build_merged_fn=lambda rem: {**(rem or {}), "chat_id": int(chat_id), "bot_id": nbid, "voicemode": enabled},
        enqueue_on_fail=False,
    )


async def is_db_fallback_enabled() -> bool:
    """Check if database fallback is allowed. Defaults to True in 'auto' and 'database' modes."""
    mode = await get_chatbot_mode()
    return mode in ["auto", "database"]


async def set_db_fallback_enabled(enabled: bool) -> bool:
    """Enable or disable database fallback. True maps to 'auto', False maps to 'api'."""
    new_mode = "auto" if enabled else "api"
    return await set_chatbot_mode(new_mode)


from nexichat.database.hibiscus_lexicon import (
    is_girl_persona_appropriate,
    is_quality_db_reply,
    is_toxic_or_canned_reply,
)
from nexichat.database.hinglish_normalizer import (
    _SOURCE_PRIORITY,
    expand_prompt_aliases,
    normalize_hinglish,
)

_qa_priority: Dict[str, int] = BoundedDict(max_size=5000)


_DEDUPE_QUARANTINE_REPORT: list[dict] = []
_FAILED_UNIQUE_INDEXES: list[str] = []


async def ensure_database_indexes(*, enforce_leader_guard: Optional[bool] = None):
    """Create essential MongoDB indexes asynchronously to guarantee ultra-fast, lag-free queries."""
    _FAILED_UNIQUE_INDEXES.clear()
    try:
        from nexichat.database.reactions import reactionsdb, welcome_db, security_db
        from nexichat.database.chats import chatsdb
        from nexichat.database.users import usersdb
        from nexichat.database.mongo_concurrency_core import (
            _invoke_create_index,
            create_index_with_conflict_recovery,
            is_mongo_duplicate_key_error as _is_duplicate_key_error,
        )

        def _safe_ts_val(val) -> float:
            if val is None:
                return 0.0
            if isinstance(val, (int, float)) and not isinstance(val, bool):
                return float(val)
            if hasattr(val, "timestamp"):
                try:
                    return float(val.timestamp())
                except Exception:
                    return 0.0
            try:
                return float(val)
            except Exception:
                return 0.0

        async def _dedupe_before_unique(
            col,
            key_spec,
            *,
            max_scan: int = 5000,
            partial_filter: Optional[dict] = None,
        ) -> int:
            """Lossless merge+quarantine deduplication before retrying unique index creation (T4-25/D4-R5/R4-Reg4)."""
            fields = [key_spec] if isinstance(key_spec, str) else [k for k, _ in key_spec]
            if not fields or not hasattr(col, "find"):
                return 0
            try:
                cur = col.find({})
                docs = await asyncio.wait_for(cur.to_list(length=max_scan + 1), timeout=10.0) if hasattr(cur, "to_list") else list(cur)[: max_scan + 1]
            except Exception:
                return 0
            scan_truncated = len(docs) > max_scan
            if scan_truncated:
                docs = docs[:max_scan]
            seen: dict = {}
            losers_by_winner: dict = {}
            merged_winners: dict = {}
            partial_required = [k for k, v in (partial_filter or {}).items() if isinstance(v, dict) and v.get("$exists") is True]
            for doc in docs:
                if not isinstance(doc, dict) or "_id" not in doc:
                    continue
                if partial_required and any(pf not in doc or doc.get(pf) is None for pf in partial_required):
                    continue
                if len(fields) == 1:
                    if fields[0] not in doc or doc.get(fields[0]) is None:
                        continue
                elif all(f not in doc or doc.get(f) is None for f in fields):
                    continue
                kval = tuple(
                    (type(v).__name__, v) if isinstance(v, (str, int, float, bool)) else ("json", json.dumps(v, sort_keys=True, default=str))
                    for v in (doc.get(f) for f in fields)
                )
                if kval in seen:
                    prev = seen[kval]
                    _doc_ts = _safe_ts_val(doc.get("updated_at") or doc.get("ts"))
                    _prev_ts = _safe_ts_val(prev.get("updated_at") or prev.get("ts"))
                    if (_doc_ts, str(doc.get("_id"))) > (_prev_ts, str(prev.get("_id"))):
                        winner, loser = doc, prev
                        # Move any earlier losers/patches attached to prev over to new winner
                        prev_losers = losers_by_winner.pop(prev["_id"], [])
                        losers_by_winner.setdefault(winner["_id"], []).extend(prev_losers)
                        prev_patch = merged_winners.pop(prev["_id"], {})
                        for pk, pv in prev_patch.items():
                            if pk != "_id" and pv not in (None, "", [], {}) and winner.get(pk) in (None, "", [], {}):
                                winner[pk] = pv
                                merged_winners.setdefault(winner["_id"], {})[pk] = pv
                    else:
                        winner, loser = prev, doc
                    # Merge ALL non-empty missing fields from loser into winner (accumulate, never overwrite)
                    for lk, lv in loser.items():
                        if lk == "_id" or lv in (None, "", [], {}):
                            continue
                        if winner.get(lk) in (None, "", [], {}):
                            winner[lk] = lv
                            merged_winners.setdefault(winner["_id"], {})[lk] = lv
                    seen[kval] = winner
                    losers_by_winner.setdefault(winner["_id"], []).append(loser)
                else:
                    seen[kval] = doc
            all_losers = [ld for ls in losers_by_winner.values() for ld in ls]
            col_name = str(getattr(col, "name", col))
            if not all_losers:
                if scan_truncated:
                    logger.warning("Dedupe scan for %s (%s) hit cap %d; duplicates beyond cap not inspected.", col_name, key_spec, max_scan)
                    _DEDUPE_QUARANTINE_REPORT.append({
                        "collection": col_name,
                        "key_spec": str(key_spec),
                        "quarantined_count": 0,
                        "retained_count": 0,
                        "scan_truncated": True,
                        "loser_ids": [],
                        "ts": time.time(),
                    })
                    if len(_DEDUPE_QUARANTINE_REPORT) > 100:
                        del _DEDUPE_QUARANTINE_REPORT[:-100]
                return 0
            # Persist merged fields onto winners first; abort deletion for any winner whose merge fails
            failed_winners: set = set()
            if merged_winners and hasattr(col, "update_one"):
                for wid, wpatch in merged_winners.items():
                    try:
                        await asyncio.wait_for(col.update_one({"_id": wid}, {"$set": wpatch}), timeout=4.0)
                    except Exception:
                        failed_winners.add(wid)
                        logger.warning("Failed merging loser fields into winner %s in %s; retaining its losers", wid, col_name)
            eligible_losers = [
                ld
                for wid, ls in losers_by_winner.items()
                if wid not in failed_winners
                for ld in ls
            ]
            if not eligible_losers:
                return 0
            # Quarantine EVERY eligible loser before deleting; if quarantine fails for a loser, retain it (never delete unquarantined)
            quarantined_losers: list = []
            _q_db = getattr(col, "database", None)
            _q_col = _q_db["_dedupe_quarantine"] if (_q_db is not None and hasattr(_q_db, "__getitem__")) else None
            if _q_col is not None and hasattr(_q_col, "insert_one"):
                for _ld in eligible_losers:
                    _q_doc = {k: v for k, v in _ld.items() if k != "_id"}
                    _q_doc["_orig_id"] = str(_ld.get("_id"))
                    _q_doc["_orig_collection"] = col_name
                    _q_doc["_quarantined_at"] = time.time()
                    try:
                        await asyncio.wait_for(_q_col.insert_one(_q_doc), timeout=2.0)
                        quarantined_losers.append(_ld)
                    except Exception:
                        logger.warning("Dedupe quarantine failed for loser %s in %s; aborting delete of this loser", _ld.get("_id"), col_name)
            else:
                logger.warning("Dedupe quarantine collection unavailable for %s; retaining all %d loser(s) without deleting.", col_name, len(eligible_losers))
                quarantined_losers = []
            _DEDUPE_QUARANTINE_REPORT.append({
                "collection": col_name,
                "key_spec": str(key_spec),
                "quarantined_count": len(quarantined_losers),
                "retained_count": len(all_losers) - len(quarantined_losers),
                "scan_truncated": scan_truncated,
                "loser_ids": [str(d.get("_id")) for d in quarantined_losers[:50]],
                "ts": time.time(),
            })
            if len(_DEDUPE_QUARANTINE_REPORT) > 100:
                del _DEDUPE_QUARANTINE_REPORT[:-100]
            if not quarantined_losers:
                return 0
            dup_ids = [d["_id"] for d in quarantined_losers]
            try:
                del_res = await asyncio.wait_for(col.delete_many({"_id": {"$in": dup_ids}}), timeout=6.0)
                del_cnt = getattr(del_res, "deleted_count", None)
                return int(del_cnt) if isinstance(del_cnt, int) else len(dup_ids)
            except Exception:
                return 0

        _idx_sem = asyncio.Semaphore(4)

        async def _safe_index(col, key_spec, *, unique: bool = False, partial_filter: Optional[dict] = None):
            async with _idx_sem:
                ok_idx, first_exc = await create_index_with_conflict_recovery(
                    col,
                    key_spec,
                    unique=unique,
                    partial_expr=partial_filter,
                    timeout=10.0,
                )
                if ok_idx:
                    return
                if unique and first_exc is not None:
                    last_exc = first_exc
                    col_name = str(getattr(col, "name", col))
                    deduped = (
                        await _dedupe_before_unique(col, key_spec, partial_filter=partial_filter)
                        if _is_duplicate_key_error(first_exc)
                        else 0
                    )
                    if deduped > 0:
                        logger.warning(
                            "Deduplicated %d conflicting doc(s) in %s (%s); retrying unique index (T4-25/D4-R5).",
                            deduped, col_name, key_spec,
                        )
                        ok_retry, exc2 = await create_index_with_conflict_recovery(
                            col,
                            key_spec,
                            unique=True,
                            partial_expr=partial_filter,
                            timeout=10.0,
                        )
                        if ok_retry:
                            return
                        if exc2 is not None:
                            last_exc = exc2
                    _FAILED_UNIQUE_INDEXES.append(f"{col_name}:{key_spec}")
                    logger.error(
                        "UNIQUE INDEX FAILED on %s (%s): %s. Deduplicate conflicting keys in %s and re-run ensure_database_indexes() (T4-25).",
                        col_name, key_spec, last_exc, col_name,
                    )
                    try:
                        await _invoke_create_index(col, key_spec, unique=False, timeout=10.0)
                    except Exception:
                        pass

        index_tasks = [
            _safe_index(dm_history_db, [("user_id", 1), ("bot_id", 1)], unique=True),
            _safe_index(tg_archive_db, [("user_id", 1), ("bot_id", 1)], unique=True, partial_filter={"user_id": {"$exists": True}}),
            _safe_index(user_vivid_memory_db, [("user_id", 1), ("bot_id", 1)], unique=True),
            _safe_index(db["user_graph"], [("user_id", 1), ("bot_id", 1)], unique=True),
            _safe_index(user_nicknames_db, [("user_id", 1), ("bot_id", 1)], unique=True),
            _safe_index(qa_cache_db, "q", unique=True),
            _safe_index(qa_cache_db, "q_norm"),
            _safe_index(chatai_db, "word"),
            _safe_index(chatai_db, "word_norm"),
            _safe_index(chatai_db, [("word", 1), ("content", 1)]),
            _safe_index(chatai_db, [("priority", -1), ("score", -1)]),
            _safe_index(chatbot_status_db, [("chat_id", 1), ("bot_id", 1)]),
            _safe_index(afk_db, [("user_id", 1), ("bot_id", 1)]),
            _safe_index(stickers_db, "bot_id"),
            _safe_index(api_usage_db, "date", unique=True),
            _safe_index(reactionsdb, [("bot_id", 1), ("chat_id", 1)], unique=True),
            _safe_index(welcome_db, [("bot_id", 1), ("chat_id", 1)], unique=True),
            _safe_index(security_db, [("bot_id", 1), ("chat_id", 1)], unique=True),
            _safe_index(chatsdb, "chat_id", unique=True),
            _safe_index(usersdb, "user_id", unique=True),
            _safe_index(db.clone_owners, [("bot_id", 1), ("clone_id", 1)], unique=True),
            _safe_index(db.clonebotdb, "bot_id", unique=True),
            _safe_index(db.cloneuserdb, "user_id", unique=True),
            _safe_index(db.sudoers, "sudo", unique=True),
        ]
        await asyncio.wait_for(asyncio.gather(*index_tasks, return_exceptions=True), timeout=45.0)
        if _FAILED_UNIQUE_INDEXES:
            logger.warning(
                "MongoDB indexes completed with %d failed unique index(es): %s",
                len(_FAILED_UNIQUE_INDEXES),
                ", ".join(_FAILED_UNIQUE_INDEXES),
            )
            try:
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                from nexichat.utils.env_bool import is_env_true as _ie_guard
                _should_guard = (not _ie_guard("TESTING")) if enforce_leader_guard is None else bool(enforce_leader_guard)
                if _should_guard and getattr(db, "is_in_memory", None) is not True:
                    instance_leader_lease.set_index_guard_failed(True, ",".join(_FAILED_UNIQUE_INDEXES[:4]))
            except Exception:
                pass
        else:
            try:
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                if enforce_leader_guard is True:
                    instance_leader_lease.set_index_guard_failed(False)
            except Exception:
                pass
            logger.info("MongoDB high-performance indexes verified.")
    except Exception as e:
        logger.debug(f"MongoDB indexing notice: {e}")

    from nexichat.utils.env_bool import is_env_true as _is_env_true
    if getattr(db, "is_in_memory", None) is not True and not _is_env_true("TESTING"):
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            warm_res = await mongo_shard_router.warmup_all_shards(ensure_indexes=False)
            idx_stat = await mongo_shard_router.ensure_all_cluster_unique_indexes()
            failed_clusters = [f"c{k}:{v.get('failed')}" for k, v in idx_stat.items() if isinstance(v, dict) and not v.get("ok", True)]
            logger.info("MongoDB multi-shard warmup=%s per_cluster_index_status=%s", warm_res, idx_stat)
            if failed_clusters:
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                instance_leader_lease.set_index_guard_failed(True, ";".join(failed_clusters[:4]))
        except Exception as we:
            logger.warning(f"MongoDB multi-shard warmup notice: {we}")


_bot_stickers_cache: Dict[int, List[str]] = BoundedDict(max_size=500)
_sticker_mood_map: Dict[str, str] = BoundedDict(max_size=2000)
_last_db_reply_used: Dict[tuple, tuple] = BoundedDict(max_size=2000)


def detect_sticker_mood(text: str) -> str:
    """Infer coarse mood bucket from surrounding text for wholesome sticker replies."""
    low = (text or "").lower()
    if re.search(r"\b(haha+|hehe+|lol+|lmao|funny|joke|mazak|hasi)\b|😂|🤣", low):
        return "laugh"
    if re.search(r"\b(sad|udaas|miss|sorry|hurt|rona|cry|akele)\b|🥺|😭|😔", low):
        return "sad"
    if re.search(r"\b(aww+|cute|pyari|sweet|hug|bestie)\b|🌸|🥹", low):
        return "cute"
    if re.search(r"\b(bye|good\s*night|gn|tata|sone|sleep)\b", low):
        return "bye"
    if re.search(r"\b(hi+|hey+|hello|good\s*morning|gm|namaste)\b", low):
        return "hi"
    return "general"


async def load_replies_cache(client: Optional[Any] = None):
    """
    Hydrate chatbot memory strictly following Priority #1 Telegram Cloud -> #2 MongoDB -> #3 Koyeb Micro-Cache.
    """
    global _replies_cache, _qa_cache, _qa_priority, _stickers_cache, _nicknames_cache, _cache_loaded, _tg_hydrated_once, _mongo_backfilled
    async with _LOOP_LOCKS.acquire("cache_load"):
        has_tg_client = client is not None and getattr(client, "is_connected", False)
        if _cache_loaded and _mongo_backfilled and (_tg_hydrated_once or not has_tg_client):
            return
        try:
            # 1st Priority: Telegram Cloud (>1000GB) Master Index + Shards
            if has_tg_client and (not _tg_hydrated_once or not _cache_loaded):
                try:
                    from nexichat.database.telegram_db import restore_from_telegram_master_index
                    await asyncio.wait_for(restore_from_telegram_master_index(client), timeout=10.0)
                    _tg_hydrated_once = True
                except Exception as tg_err:
                    logger.debug(f"Telegram Cloud startup hydrate notice: {tg_err}")

            if _cache_loaded and _mongo_backfilled:
                return

            # 2nd Priority: MongoDB Atlas backfill (bounded strictly for #3 Koyeb low RAM)
            # PERF-5: ensure_database_indexes() runs once in boot Phase B (avoid duplicate shard warmup).

            cursor = chatai_db.find().sort([("priority", -1), ("score", -1), ("_id", -1)]).limit(1200)
            loaded_replies = await asyncio.wait_for(cursor.to_list(length=1200), timeout=12.0)
            existing_pairs = {(r.get("word"), r.get("content")) for r in _replies_cache}
            for r in loaded_replies:
                if not _is_valid_cached_reply(r):
                    continue
                pair = (r.get("word"), r.get("content"))
                if pair in existing_pairs:
                    continue
                if len(_replies_cache) < _HOT_RAM_CAP:
                    _replies_cache.append(r)
                    existing_pairs.add(pair)
                elif r.get("word") and r.get("content"):
                    try:
                        upsert_cold_reply(
                            r["word"],
                            r.get("word_norm") or r["word"],
                            r["content"],
                            source=r.get("source", "group"),
                            priority=int(r.get("priority", 1)),
                            score=int(r.get("score", 0)),
                            word_skel=r.get("word_skel"),
                        )
                    except Exception:
                        pass

            # Load Q&A cache (capped at _HOT_RAM_CAP in RAM, overflow spilled to Tier 3 Koyeb SQLite)
            qa_cursor = qa_cache_db.find().sort([("priority", -1), ("_id", -1)]).limit(1200)
            qa_list = await asyncio.wait_for(qa_cursor.to_list(length=1200), timeout=12.0)
            for doc in reversed(qa_list[:1200]):
                if "q" in doc and "a" in doc:
                    q_txt = str(doc["q"]).strip()
                    ans = str(doc["a"]).strip()
                    if is_quality_db_reply(q_txt, ans, "text"):
                        q_norm = re.sub(r"[^\w\s]", "", q_txt.lower()).strip()
                        key = q_norm or q_txt.lower()
                        prio_q = int(doc.get("priority", 1))
                        if key:
                            if len(_qa_cache) < _HOT_RAM_CAP or key in _qa_cache:
                                _qa_cache[key] = ans
                                _qa_priority[key] = prio_q
                            else:
                                try:
                                    upsert_cold_qa(key, q_txt, ans, prio_q)
                                except Exception:
                                    pass

            # Load verified-safe learned stickers only (skip legacy scraped 18+/unverified pool)
            from nexichat.ai.safety_guards import is_safe_sticker, is_safe_sticker_mood
            stk_cursor = stickers_db.find()
            stk_list = await asyncio.wait_for(stk_cursor.to_list(length=350), timeout=10.0)
            for doc in stk_list[-350:]:
                if doc.get("verified_safe") is not True:
                    continue
                fid = doc.get("file_id")
                bid = doc.get("bot_id")
                mood = doc.get("mood")
                if not fid or not is_safe_sticker_mood(str(mood or "")):
                    continue
                if not is_safe_sticker(
                    emoji=str(doc.get("emoji") or ""),
                    set_name=str(doc.get("set_name") or ""),
                    mood=str(mood or ""),
                ):
                    continue
                if mood:
                    _sticker_mood_map[fid] = str(mood)
                if bid is not None:
                    lst = _bot_stickers_cache.setdefault(bid, [])
                    if fid not in lst:
                        lst.append(fid)
                        if len(lst) > 350:
                            lst.pop(0)
                else:
                    if fid not in _stickers_cache:
                        _stickers_cache.append(fid)
                        if len(_stickers_cache) > 350:
                            _stickers_cache.pop(0)

            # Load nicknames (capped at 500 in Koyeb RAM)
            nick_cursor = user_nicknames_db.find()
            nick_list = await asyncio.wait_for(nick_cursor.to_list(length=500), timeout=10.0)
            for doc in nick_list[-500:]:
                uid = doc.get("user_id")
                nick = doc.get("nickname")
                bid = doc.get("bot_id")
                if uid and nick:
                    _nicknames_cache[_scoped_key(uid, bid)] = nick

            _mongo_backfilled = True
            _cache_loaded = True
        except Exception:
            pass


_FILLER_WORDS_DEDUP = {"mai", "mein", "me", "toh", "to", "bas", "ji", "na", "yrr", "yr", "yaar"}


def _is_near_duplicate_reply(a: str, b: str) -> bool:
    """Return True if two replies for the same trigger say nearly the exact same thing."""
    if not a or not b:
        return False
    na = re.sub(r"[^\w\s]", "", normalize_hinglish(a.lower())).strip()
    nb = re.sub(r"[^\w\s]", "", normalize_hinglish(b.lower())).strip()
    if not na or not nb:
        return False
    if re.findall(r"\d+", na) != re.findall(r"\d+", nb):
        return False
    if na == nb:
        return True
    toks_a = [w for w in na.split() if w not in _FILLER_WORDS_DEDUP]
    toks_b = [w for w in nb.split() if w not in _FILLER_WORDS_DEDUP]
    if toks_a and toks_a == toks_b:
        return True
    return len(na) >= 8 and len(nb) >= 8 and difflib.SequenceMatcher(None, na, nb).ratio() >= 0.88


async def save_chat_reply(
    word: str,
    reply_type: str,
    content: str,
    client: Optional[Any] = None,
    *,
    source: str = "group",
    score: int = 0,
):
    """
    Save quality-validated learned reply data into chatai collection AND Telegram Database.
    Priority tiers: 'manual' (3) > 'ai' (2) > 'group' (1).
    Passive 'group' learning rejects masculine slang/verbs and near-duplicate replies.
    """
    global _replies_cache
    if not word or not content:
        return

    src_key = source if source in _SOURCE_PRIORITY else "group"
    if not is_quality_db_reply(
        word,
        content,
        reply_type=reply_type,
        require_girl_persona=(src_key != "manual"),
    ):
        return

    word_clean = word.strip().lower()
    word_norm = normalize_hinglish(word_clean) or word_clean
    content_clean = str(content).strip()
    if not word_clean or not content_clean:
        return

    prio = _SOURCE_PRIORITY[src_key]
    word_skel = consonant_skeleton(word_norm)

    same_word_variants = [r for r in _replies_cache if r.get("word") == word_clean]
    for r in list(same_word_variants):
        existing_c = str(r.get("content") or "")
        if existing_c == content_clean:
            continue
        if _is_near_duplicate_reply(existing_c, content_clean):
            if prio <= int(r.get("priority", 1)):
                return
            try:
                _replies_cache.remove(r)
                same_word_variants.remove(r)
            except ValueError:
                pass

    if len(same_word_variants) >= 3 and all(r.get("content") != content_clean for r in same_word_variants):
        lowest = min(same_word_variants, key=lambda r: (int(r.get("priority", 1)), int(r.get("score", 0))))
        if prio <= int(lowest.get("priority", 1)):
            return
        try:
            _replies_cache.remove(lowest)
        except ValueError:
            pass

    doc = {
        "word": word_clean,
        "word_norm": word_norm,
        "word_skel": word_skel,
        "type": reply_type,
        "content": content_clean,
        "source": src_key,
        "priority": prio,
        "score": int(score or 0),
    }

    # Skip learning angry/abusive fight lines as reusable #REPLY_LEARNED triggers
    if _TOXIC_LEARN_RE.search(word_clean) or _TOXIC_LEARN_RE.search(content_clean):
        return

    # 1st Priority: Persist to Telegram Cloud Database FIRST
    if client:
        try:
            await log_reply_to_telegram(client, word_clean, reply_type, content_clean)
        except Exception:
            pass

    # 2nd Priority: Sync to MongoDB Atlas + 3rd Priority: Tier 3 Koyeb Bounded Cache/SQLite
    try:
        existing = await asyncio.wait_for(chatai_db.find_one({"word": word_clean, "content": content_clean}), timeout=6.0)
        if not existing:
            await asyncio.wait_for(chatai_db.insert_one(doc), timeout=6.0)
            _replies_cache.append(doc)
            # Priority-aware Micro-RAM LRU: spill lowest-priority/lowest-score/oldest entry to SQLite cold store
            while len(_replies_cache) > _HOT_RAM_CAP:
                evict_idx = min(
                    range(len(_replies_cache)),
                    key=lambda i: (
                        int(_replies_cache[i].get("priority", 1)),
                        int(_replies_cache[i].get("score", 0)),
                        i,
                    ),
                )
                evicted = _replies_cache.pop(evict_idx)
                if evicted and evicted.get("word") and evicted.get("content"):
                    try:
                        upsert_cold_reply(
                            evicted["word"],
                            evicted.get("word_norm") or evicted["word"],
                            evicted["content"],
                            source=evicted.get("source", "group"),
                            priority=int(evicted.get("priority", 1)),
                            score=int(evicted.get("score", 0)),
                            word_skel=evicted.get("word_skel"),
                        )
                    except Exception:
                        pass
        elif prio > int(existing.get("priority", 1)):
            await asyncio.wait_for(chatai_db.update_one(
                {"word": word_clean, "content": content_clean},
                {"$set": {"priority": prio, "source": src_key, "word_norm": word_norm}},
            ), timeout=6.0)
            for item in _replies_cache:
                if item.get("word") == word_clean and item.get("content") == content_clean:
                    item["priority"] = prio
                    item["source"] = src_key
                    item["word_norm"] = word_norm
                    item["word_skel"] = word_skel
    except Exception:
        pass


def _is_valid_cached_reply(r: Dict[str, Any]) -> bool:
    rtype = r.get("type", "text")
    content = r.get("content", "")
    word = r.get("word", "")
    if not content:
        return False
    src = r.get("source", "group")
    if src != "manual" and int(r.get("score", 0)) <= -2:
        return False
    if rtype == "text":
        return is_quality_db_reply(
            word or "chat",
            content,
            "text",
            require_girl_persona=(src != "manual"),
        )
    return True


def _pick_highest_priority_unseen(
    candidates: List[Dict[str, Any]],
    exclude_set: Optional[set] = None,
    *,
    user_text: str = "",
) -> Optional[Dict[str, Any]]:
    if not candidates:
        return None
    try:
        from nexichat.ai.human_realism import is_reply_time_appropriate
        time_ok = [
            r for r in candidates
            if is_reply_time_appropriate(str(r.get("content", "")), user_text)
        ]
    except Exception:
        time_ok = candidates
    if not time_ok:
        return None
    excl = exclude_set or set()
    fresh = [
        r for r in time_ok
        if re.sub(r"[^\w\s]", "", str(r.get("content", "")).strip().lower()) not in excl
    ]
    pool = fresh or time_ok
    best_rank = max((int(r.get("priority", 1)), int(r.get("score", 0))) for r in pool)
    top_tier = [r for r in pool if (int(r.get("priority", 1)), int(r.get("score", 0))) == best_rank]
    return random.choice(top_tier)


def mark_db_reply_used(user_id: Optional[int], bot_id: Optional[Any], word: str, content: str) -> None:
    """Remember which DB learned reply was just served to user so next turn can adjust feedback score."""
    if not user_id or not content:
        return
    if len(_last_db_reply_used) > 500:
        try:
            _last_db_reply_used.pop(next(iter(_last_db_reply_used)), None)
        except Exception:
            pass
    _last_db_reply_used[(bot_id, int(user_id))] = (word, content.strip(), time.time())


async def record_reply_feedback(word: str, content: str, delta: int) -> None:
    """Increment/decrement usefulness score of a learned chatai entry in RAM, MongoDB, and Cold SQLite."""
    if not content or not delta:
        return
    c_clean = content.strip()
    for item in _replies_cache:
        if item.get("content") == c_clean and (not word or item.get("word") == word):
            item["score"] = max(-10, min(50, int(item.get("score", 0)) + delta))
    try:
        filt: Dict[str, Any] = {"content": c_clean}
        if word:
            filt["word"] = word
        await asyncio.wait_for(chatai_db.update_one(filt, {"$inc": {"score": delta}}), timeout=6.0)
    except Exception:
        pass
    try:
        update_cold_reply_score(word, c_clean, delta)
    except Exception:
        pass


_NEG_FEEDBACK_RE = re.compile(
    r"^(?:what\??|kya\??|hain\??|huh\??)$|"
    r"\b(kya\s+bol\s+rahi|bakwas|pagal\s+hai|galat|sense\s+nhi|samajh\s+nhi|kuch\s+bhi|bot\s+jaisa)\b",
    re.IGNORECASE,
)


async def evaluate_pending_db_feedback(
    user_id: Optional[int],
    bot_id: Optional[Any],
    user_reply_text: str,
) -> None:
    """Automatically score the last served DB reply based on user's immediate follow-up."""
    if not user_id or not user_reply_text:
        return
    entry = _last_db_reply_used.pop((bot_id, int(user_id)), None)
    if not entry:
        return
    word, content, ts = entry
    if (time.time() - ts) > 300:
        return
    t = user_reply_text.strip()
    if _NEG_FEEDBACK_RE.search(t):
        await record_reply_feedback(word, content, -2)
    elif len(t.split()) >= 2:
        await record_reply_feedback(word, content, 1)


_sent_reply_track: Dict[Tuple[int, int], Tuple[str, str, float]] = BoundedDict(max_size=1000)
_POS_REACTION_EMOJIS = frozenset({"❤️", "❤", "👍", "🔥", "😂", "🥰", "👏", "🤩", "💯", "🎉", "🫶"})
_NEG_REACTION_EMOJIS = frozenset({"👎", "💔", "🤮", "💩", "🤬", "😡"})


def track_sent_bot_reply(chat_id: int, msg_id: int, word: str, content: str) -> None:
    """Remember recently sent bot/clone message IDs so live Telegram emoji reactions adjust DB scores."""
    if not chat_id or not msg_id or not content:
        return
    if len(_sent_reply_track) > 600:
        try:
            _sent_reply_track.pop(next(iter(_sent_reply_track)), None)
        except Exception:
            pass
    _sent_reply_track[(int(chat_id), int(msg_id))] = (
        str(word or "").strip().lower()[:120],
        str(content).strip(),
        time.time(),
    )


async def handle_telegram_reaction_feedback(
    chat_id: int,
    msg_id: int,
    emojis: List[str],
) -> Optional[int]:
    """Boost (+1) or downrank (-2) a learned DB reply when a user reacts with ❤️/👍/👎 in Telegram."""
    if not chat_id or not msg_id or not emojis:
        return None
    entry = _sent_reply_track.get((int(chat_id), int(msg_id)))
    if not entry:
        return None
    word, content, ts = entry
    if (time.time() - ts) > 3600.0:
        _sent_reply_track.pop((int(chat_id), int(msg_id)), None)
        return None
    delta = 0
    for em in emojis:
        e_str = str(em or "").strip()
        if e_str in _POS_REACTION_EMOJIS:
            delta = 1
            break
        if e_str in _NEG_REACTION_EMOJIS:
            delta = -2
            break
    if not delta:
        return None
    _sent_reply_track.pop((int(chat_id), int(msg_id)), None)
    await record_reply_feedback(word, content, delta)
    return delta


async def get_chat_reply(
    word: str = "",
    clean_text: Optional[str] = None,
    *,
    exclude_replies: Optional[List[str]] = None,
    client: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """Search for a quality-validated, priority-ranked Hinglish-normalized reply (with Telegram Shard fallback)."""
    global _replies_cache, _cache_loaded
    if not _cache_loaded:
        await load_replies_cache(client=client)

    target_text = clean_text or word
    if not target_text:
        return None

    word_clean = target_text.strip().lower()
    word_punct = re.sub(r"[^\w\s]", "", word_clean).strip()
    word_norm = normalize_hinglish(word_clean)
    word_skel = consonant_skeleton(word_norm or word_clean)
    exclude_set = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }

    exact_matches = [
        r for r in _replies_cache
        if _is_valid_cached_reply(r) and (
            r.get("word") == word_clean
            or (word_punct and re.sub(r"[^\w\s]", "", r.get("word", "")).strip() == word_punct)
            or (word_norm and (r.get("word_norm") or normalize_hinglish(r.get("word", ""))) == word_norm)
        )
    ]
    if exact_matches:
        return _pick_highest_priority_unseen(exact_matches, exclude_set, user_text=target_text)

    # Synonym alias expansion check in RAM (e.g. 'coffee peeli' -> matches 'chai peeli')
    alias_variants = expand_prompt_aliases(word_norm) if word_norm else []
    if alias_variants:
        alias_matches = [
            r for r in _replies_cache
            if _is_valid_cached_reply(r)
            and (r.get("word_norm") or normalize_hinglish(r.get("word", ""))) in alias_variants
        ]
        if alias_matches:
            return _pick_highest_priority_unseen(alias_matches, exclude_set, user_text=target_text)

    # High-precision normalized similarity match (avoids false 1-word hits like 'kya')
    q_tokens = set(word_norm.split())
    if len(q_tokens) >= 2:
        best_score = (0, 0.0)
        best_candidates: List[Dict[str, Any]] = []
        for r in _replies_cache:
            if not _is_valid_cached_reply(r):
                continue
            cand_w = r.get("word", "")
            cand_norm = r.get("word_norm") or normalize_hinglish(cand_w)
            cand_tokens = set(cand_norm.split())
            if len(cand_tokens) < 2 or len(q_tokens & cand_tokens) < 2:
                continue
            sim = _jaccard_token_similarity(word_norm, cand_norm)
            if sim >= 0.62:
                prio = int(r.get("priority", 1))
                score = (prio, round(sim, 2))
                if score > best_score:
                    best_score = score
                    best_candidates = [r]
                elif score == best_score:
                    best_candidates.append(r)
        if best_candidates:
            return _pick_highest_priority_unseen(best_candidates, exclude_set, user_text=target_text)

    # Consonant-skeleton + difflib typo fallback in RAM (catches extreme typos like 'kkrhh aj', 'khaana khya')
    if len(word_skel.replace(" ", "")) >= 4:
        skel_exact: List[Dict[str, Any]] = []
        skel_fuzzy: List[Dict[str, Any]] = []
        q_wcount = len(word_skel.split())
        for r in _replies_cache:
            if not _is_valid_cached_reply(r):
                continue
            cand_skel = r.get("word_skel") or consonant_skeleton(r.get("word_norm") or r.get("word", ""))
            if not cand_skel or len(cand_skel.replace(" ", "")) < 4:
                continue
            if cand_skel == word_skel:
                skel_exact.append(r)
            elif len(word_skel.replace(" ", "")) >= 5 and abs(q_wcount - len(cand_skel.split())) <= 1:
                if difflib.SequenceMatcher(None, word_skel, cand_skel).ratio() >= 0.84:
                    skel_fuzzy.append(r)
        if skel_exact:
            return _pick_highest_priority_unseen(skel_exact, exclude_set, user_text=target_text)
        if skel_fuzzy:
            return _pick_highest_priority_unseen(skel_fuzzy, exclude_set, user_text=target_text)

    # 1st Priority: On-demand Telegram DB Topic Shard recall
    try:
        hydrated_n = await _maybe_fetch_topic_shard(word_norm or word_clean, client=client)
        if hydrated_n > 0:
            re_matches = [
                r for r in _replies_cache
                if _is_valid_cached_reply(r) and (
                    r.get("word") == word_clean
                    or (word_norm and (r.get("word_norm") or normalize_hinglish(r.get("word", ""))) == word_norm)
                )
            ]
            if re_matches:
                return _pick_highest_priority_unseen(re_matches, exclude_set, user_text=target_text)
    except Exception:
        pass

    # 2nd Priority: MongoDB chatai collection fallback
    try:
        for query_filt in (
            {"word": word_clean},
            {"word_norm": word_norm} if word_norm else None,
            {"word": word_punct} if word_punct and word_punct != word_clean else None,
        ):
            if not query_filt:
                continue
            db_rows = await asyncio.wait_for(chatai_db.find(query_filt).sort([("priority", -1)]).limit(5).to_list(length=5), timeout=4.0)
            valid_rows = [r for r in db_rows if _is_valid_cached_reply(r)]
            if valid_rows:
                picked_row = _pick_highest_priority_unseen(valid_rows, exclude_set, user_text=target_text)
                if picked_row:
                    return picked_row
    except Exception:
        pass

    # 3rd Priority: Koyeb Local Disk SQLite Cold Index (<1ms overflow cache)
    try:
        from nexichat.ai.human_realism import is_reply_time_appropriate
        from nexichat.database.cold_store import lookup_cold_reply
        cold_hit = lookup_cold_reply(
            word_clean,
            word_norm,
            exclude_set=exclude_set,
            candidates_list=alias_variants,
            word_skel=word_skel,
        )
        if cold_hit and _is_valid_cached_reply(cold_hit) and is_reply_time_appropriate(str(cold_hit.get("content") or ""), target_text):
            return cold_hit
    except Exception:
        pass

    return None


_OFFLINE_STOPWORDS = frozenset({
    "hai", "h", "ho", "hu", "hoon", "kya", "ko", "ka", "ki", "ke",
    "me", "mein", "se", "na", "toh", "aur", "bhi", "yeh", "ye",
    "wo", "woh", "ap", "aap", "apko", "aapko", "mai", "main", "tum",
    "kar", "kr", "karo", "kro", "raha", "rha", "rahi", "rhi", "tha", "thi",
    "is", "the", "a", "an", "to", "for", "of", "in", "on", "and", "you",
})


async def get_semantic_chat_reply(
    query_text: str,
    *,
    exclude_replies: Optional[List[str]] = None,
    client: Optional[Any] = None,
) -> Optional[Dict[str, Any]]:
    """
    Offline semantic keyword-overlap fallback across RAM, SQLite Cold Store, and Telegram Shards
    when exact/alias DB lookups miss (matches meaningful topics even after RAM shrinkage).
    """
    if not _cache_loaded:
        await load_replies_cache(client=client)
    q_norm = normalize_hinglish((query_text or "").strip().lower())
    if not q_norm:
        return None
    q_kw = {w for w in q_norm.split() if len(w) >= 3 and w not in _OFFLINE_STOPWORDS}
    if not q_kw:
        return None
    exclude_set = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }

    def _scan_ram_semantic() -> Optional[Dict[str, Any]]:
        best_score = 0.0
        best_candidates: List[Dict[str, Any]] = []
        for r in _replies_cache:
            if not _is_valid_cached_reply(r):
                continue
            cand_norm = r.get("word_norm") or normalize_hinglish(r.get("word", ""))
            cand_kw = {w for w in cand_norm.split() if len(w) >= 3 and w not in _OFFLINE_STOPWORDS}
            if not cand_kw:
                continue
            shared = q_kw & cand_kw
            if not shared:
                continue
            union_len = len(q_kw | cand_kw)
            ratio = len(shared) / float(max(1, union_len))
            strong_single = len(shared) == 1 and max(len(w) for w in shared) >= 4 and len(q_kw) <= 2 and ratio >= 0.45
            if len(shared) < 2 and not strong_single:
                continue
            score = ratio + int(r.get("priority", 1)) * 0.12
            if score > best_score + 0.01:
                best_score = score
                best_candidates = [r]
            elif abs(score - best_score) <= 0.01:
                best_candidates.append(r)
        if best_candidates:
            return _pick_highest_priority_unseen(best_candidates, exclude_set, user_text=query_text)
        return None

    ram_hit = _scan_ram_semantic()
    if ram_hit:
        return ram_hit

    # 1st Priority: Telegram DB Topic Shard recall
    try:
        hydrated_n = await _maybe_fetch_topic_shard(q_norm, client=client)
        if hydrated_n > 0:
            shard_hit = _scan_ram_semantic()
            if shard_hit:
                return shard_hit
    except Exception:
        pass

    # 3rd Priority: Koyeb SQLite Cold Store (FTS5)
    try:
        from nexichat.ai.human_realism import is_reply_time_appropriate
        from nexichat.database.cold_store import lookup_cold_semantic
        cold_hit = lookup_cold_semantic(q_kw, stopwords=_OFFLINE_STOPWORDS, exclude_set=exclude_set)
        if cold_hit and _is_valid_cached_reply(cold_hit) and is_reply_time_appropriate(str(cold_hit.get("content") or ""), query_text):
            return cold_hit
    except Exception:
        pass

    return None


async def save_qa_pair(
    question: str,
    answer: str,
    client: Optional[Any] = None,
    *,
    source: str = "ai",
):
    """Save a quality-validated answered question to memory, MongoDB, and Telegram Database."""
    global _qa_cache, _qa_priority
    if not is_quality_db_reply(question, answer, "text"):
        return

    q_raw = question.strip().lower()
    q_norm_punct = re.sub(r"[^\w\s]", "", q_raw).strip()
    q_hinglish = normalize_hinglish(q_raw)
    q_key = q_norm_punct or q_raw
    if not q_key:
        return

    src_key = source if source in _SOURCE_PRIORITY else "ai"
    prio = _SOURCE_PRIORITY[src_key]
    ans_clean = answer.strip()
    old_prio = _qa_priority.get(q_key, 0)
    try:
        existing_db_qa = await asyncio.wait_for(qa_cache_db.find_one({"q": q_key}), timeout=6.0)
        if isinstance(existing_db_qa, dict):
            old_prio = max(old_prio, int(existing_db_qa.get("priority", 0)))
    except Exception:
        existing_db_qa = None

    should_overwrite = (prio >= old_prio) or (q_key not in _qa_cache and not existing_db_qa)
    if should_overwrite:
        _qa_cache.pop(q_key, None)
        _qa_cache[q_key] = ans_clean
        _qa_priority[q_key] = max(prio, old_prio)

    # Reactive Micro-RAM LRU: spill oldest Q&A out to disk SQLite cold store cleanly
    while len(_qa_cache) > _HOT_RAM_CAP:
        try:
            oldest_k = next(iter(_qa_cache))
            oldest_a = _qa_cache.pop(oldest_k, "")
            oldest_p = int(_qa_priority.pop(oldest_k, 1))
            if oldest_k and oldest_a:
                upsert_cold_qa(re.sub(r"[^\w\s]", "", oldest_k.lower()) or oldest_k, oldest_k, oldest_a, priority=oldest_p)
        except Exception:
            break

    if should_overwrite:
        try:
            await asyncio.wait_for(qa_cache_db.update_one(
                {"q": q_key},
                {"$set": {
                    "a": ans_clean,
                    "raw_q": q_raw,
                    "q_norm": q_hinglish or q_key,
                    "source": src_key,
                    "priority": max(prio, old_prio),
                }},
                upsert=True,
            ), timeout=6.0)
        except Exception:
            pass

    if client:
        try:
            await log_qa_to_telegram(client, question, ans_clean)
        except Exception:
            pass


def _jaccard_token_similarity(text1: str, text2: str) -> float:
    """Calculate normalized Hinglish token-level Jaccard similarity between two strings."""
    w1 = set(normalize_hinglish(text1).split())
    w2 = set(normalize_hinglish(text2).split())
    if not w1 or not w2:
        return 0.0
    common = w1 & w2
    union = w1 | w2
    return len(common) / len(union) if union else 0.0


async def get_qa_answer(
    question: str,
    *,
    exclude_replies: Optional[List[str]] = None,
    client: Optional[Any] = None,
) -> Optional[str]:
    """Retrieve a validated answer from Q&A memory, MongoDB, or Telegram Topic Shard with anti-repeat."""
    global _qa_cache, _cache_loaded
    if not _cache_loaded:
        await load_replies_cache(client=client)

    if not question:
        return None

    q_raw = question.strip().lower()
    q_norm = re.sub(r"[^\w\s]", "", q_raw).strip()
    q_hinglish = normalize_hinglish(q_raw)
    if not q_norm and not q_hinglish:
        return None

    exclude_set = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }

    def _is_fresh_ok(ans: str) -> bool:
        if not ans or is_toxic_or_canned_reply(ans):
            return False
        norm_a = re.sub(r"[^\w\s]", "", ans.strip().lower())
        return norm_a not in exclude_set

    # 1. Exact & Hinglish-normalized match in memory
    for k in (q_norm, q_raw):
        if k and k in _qa_cache and _is_fresh_ok(_qa_cache[k]):
            return _qa_cache[k]
    if q_hinglish:
        for saved_q, saved_a in _qa_cache.items():
            if normalize_hinglish(saved_q) == q_hinglish and _is_fresh_ok(saved_a):
                return saved_a

    # 2. High-precision Hinglish token overlap similarity match (Jaccard >= 0.68, min 2 tokens)
    q_words = set((q_hinglish or q_norm).split())
    if len(q_words) >= 2:
        best_score = (0, 0.0)
        best_ans = None
        for saved_q, saved_a in _qa_cache.items():
            if _is_fresh_ok(saved_a):
                sim = _jaccard_token_similarity(q_raw, saved_q)
                if sim >= 0.68:
                    prio = _qa_priority.get(saved_q, 1)
                    score = (prio, round(sim, 2))
                    if score > best_score:
                        best_score = score
                        best_ans = saved_a
        if best_ans:
            return best_ans

    # 1st Priority: On-demand Telegram DB Topic Shard recall
    try:
        hydrated_n = await _maybe_fetch_topic_shard(q_hinglish or q_raw, client=client)
        if hydrated_n > 0:
            for k in (q_norm, q_raw):
                if k and k in _qa_cache and _is_fresh_ok(_qa_cache[k]):
                    return _qa_cache[k]
            if q_hinglish:
                for saved_q, saved_a in _qa_cache.items():
                    if normalize_hinglish(saved_q) == q_hinglish and _is_fresh_ok(saved_a):
                        return saved_a
    except Exception:
        pass

    # 2nd Priority: Direct MongoDB qa_cache_db lookup
    try:
        for filt in (
            {"q": q_norm},
            {"q_norm": q_hinglish} if q_hinglish else None,
            {"q": {"$regex": f"^{re.escape(q_norm)}$", "$options": "i"}} if len(q_norm) >= 4 else None,
        ):
            if not filt:
                continue
            docs = await asyncio.wait_for(qa_cache_db.find(filt).sort([("priority", -1)]).limit(5).to_list(length=5), timeout=4.0)
            for db_doc in docs:
                ans_db = db_doc.get("a") if isinstance(db_doc, dict) else None
                if ans_db and _is_fresh_ok(str(ans_db)):
                    return str(ans_db)
    except Exception:
        pass

    # 3rd Priority: Koyeb Local Ephemeral Disk SQLite Cold Index (<1ms fallback)
    try:
        from nexichat.database.cold_store import lookup_cold_qa
        cold_ans = lookup_cold_qa(q_norm, q_hinglish, exclude_set=exclude_set, is_valid_fn=_is_fresh_ok)
        if cold_ans:
            return cold_ans
    except Exception:
        pass

    return None


_SHARD_FETCH_COOLDOWN: Dict[str, float] = BoundedDict(max_size=500)


async def _maybe_fetch_topic_shard(text: str, client: Optional[Any] = None) -> int:
    """Pull one topic shard from Telegram DB on cold RAM miss (rate-limited to 180s per topic)."""
    if not text:
        return 0
    from nexichat.database.telegram_db import classify_reply_topic, fetch_topic_shard_from_telegram
    topic = classify_reply_topic(text)
    now = time.time()
    if (now - _SHARD_FETCH_COOLDOWN.get(topic, 0.0)) < 180.0:
        return 0
    if len(_SHARD_FETCH_COOLDOWN) >= 512 and topic not in _SHARD_FETCH_COOLDOWN:
        _SHARD_FETCH_COOLDOWN.pop(next(iter(_SHARD_FETCH_COOLDOWN)), None)
    _SHARD_FETCH_COOLDOWN[topic] = now
    return await fetch_topic_shard_from_telegram(topic, client=client)


def get_learned_fragments_for_topic(
    topic: str,
    *,
    exclude_replies: Optional[List[str]] = None,
    limit: int = 8,
) -> List[str]:
    """Return high-scoring learned girl-appropriate phrases matching a conversation topic/intent."""
    from nexichat.database.telegram_db import classify_reply_topic
    excl = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }
    scored: List[tuple] = []
    for item in _replies_cache:
        if not _is_valid_cached_reply(item):
            continue
        content = str(item.get("content") or "").strip()
        if not content or len(content.split()) < 3 or len(content.split()) > 13:
            continue
        if re.sub(r"[^\w\s]", "", content.lower()) in excl:
            continue
        if classify_reply_topic(f"{item.get('word', '')} {content}") == topic:
            scored.append(((int(item.get("priority", 1)), int(item.get("score", 0))), content))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored[:limit]]


async def purge_low_quality_db_entries() -> Dict[str, int]:
    """
    Scan MongoDB chatai/qa_cache and RAM caches to delete toxic, spammy, link-filled,
    or low-quality legacy entries so offline DB fallback stays crisp and human-like.
    """
    global _replies_cache, _qa_cache, _qa_priority
    stats = {"chatai_removed": 0, "qa_removed": 0, "chatai_kept": 0, "qa_kept": 0}

    # 1. Clean RAM caches immediately
    clean_ram_replies: List[Dict[str, Any]] = []
    seen_pairs = set()
    for r in _replies_cache:
        w = str(r.get("word") or "").strip().lower()
        c = str(r.get("content") or "").strip()
        if _is_valid_cached_reply(r) and (w, c) not in seen_pairs:
            seen_pairs.add((w, c))
            clean_ram_replies.append(r)
        else:
            stats["chatai_removed"] += 1
    _replies_cache = clean_ram_replies

    for k in list(_qa_cache.keys()):
        if not is_quality_db_reply(k, _qa_cache[k], "text"):
            _qa_cache.pop(k, None)
            _qa_priority.pop(k, None)
            stats["qa_removed"] += 1

    # 2. Clean MongoDB collections safely: collect IDs first (no mutation during cursor iteration) and exempt manual entries (N4-38)
    try:
        # V4-12 + U4-19: Stream cursor without materializing 50k full docs in RAM; manual & higher-score win dedupe.
        best_by_pair: Dict[tuple, tuple] = {}
        chatai_ids_to_delete: List[Any] = []
        chatai_fallback_filters: List[Dict[str, Any]] = []
        _chatai_scanned = 0
        try:
            _purge_cap = max(500, int(os.getenv("DB_PURGE_MAX_SCAN", "5000") or 5000))
        except (TypeError, ValueError):
            _purge_cap = 5000

        def _safe_score(d: Dict[str, Any]) -> int:
            try:
                return int(d.get("score", 0) or 0)
            except (TypeError, ValueError):
                return 0

        async for doc in chatai_db.find():
            _chatai_scanned += 1
            if _chatai_scanned > _purge_cap:
                break
            if _chatai_scanned > 50000:
                break
            if _chatai_scanned % 250 == 0:
                await asyncio.sleep(0)
            if not isinstance(doc, dict):
                continue
            try:
                w = str(doc.get("word") or "").strip().lower()
                c = str(doc.get("content") or "").strip()
                rtype = doc.get("type", "text")
                src = doc.get("source", "group")
                is_manual = (src == "manual")
                sc = _safe_score(doc)
                rank = (1 if is_manual else 0, sc)
                doc_id = doc.get("_id") if "_id" in doc else None
                fb_flt = None if doc_id is not None else {"word": doc.get("word"), "content": doc.get("content")}
                is_bad = (
                    not is_manual
                    and (
                        sc <= -2
                        or not is_quality_db_reply(w, c, reply_type=rtype, require_girl_persona=True)
                    )
                )
                if is_bad:
                    if doc_id is not None:
                        chatai_ids_to_delete.append(doc_id)
                    else:
                        chatai_fallback_filters.append(fb_flt)
                    stats["chatai_removed"] += 1
                    continue
                pair = (w, c)
                prev = best_by_pair.get(pair)
                if prev is None:
                    best_by_pair[pair] = (rank, doc_id, fb_flt)
                elif rank > prev[0]:
                    # Incoming doc outranks previous winner (e.g. manual or higher score): delete old winner
                    if prev[1] is not None:
                        chatai_ids_to_delete.append(prev[1])
                    elif prev[2] is not None:
                        chatai_fallback_filters.append(prev[2])
                    best_by_pair[pair] = (rank, doc_id, fb_flt)
                    stats["chatai_removed"] += 1
                else:
                    if doc_id is not None:
                        chatai_ids_to_delete.append(doc_id)
                    else:
                        chatai_fallback_filters.append(fb_flt)
                    stats["chatai_removed"] += 1
            except Exception as doc_exc:
                logger.debug("Skipping malformed chatai doc during purge: %s", doc_exc)
        stats["chatai_scanned"] = _chatai_scanned
        stats["chatai_kept"] += len(best_by_pair)

        for i in range(0, len(chatai_ids_to_delete), 200):
            batch = chatai_ids_to_delete[i:i + 200]
            await asyncio.wait_for(chatai_db.delete_many({"_id": {"$in": batch}}), timeout=6.0)
        for flt in chatai_fallback_filters:
            await asyncio.wait_for(chatai_db.delete_one(flt), timeout=6.0)

        seen_qa_keys: Dict[str, tuple] = {}
        qa_ids_to_delete: List[Any] = []
        qa_fallback_filters: List[Dict[str, Any]] = []
        _qa_scanned = 0
        async for doc in qa_cache_db.find().sort([("priority", -1), ("_id", -1)]):
            _qa_scanned += 1
            if _qa_scanned > 25000:
                break
            q = str(doc.get("q") or "").strip().lower()
            a = str(doc.get("a") or "").strip()
            is_manual_qa = (doc.get("source") == "manual")
            q_dedup_key = _RE_QA_DEDUP.sub("", q).strip() or q
            if q_dedup_key in seen_qa_keys or (not is_manual_qa and not is_quality_db_reply(q, a, "text")):
                if "_id" in doc:
                    qa_ids_to_delete.append(doc["_id"])
                else:
                    qa_fallback_filters.append({"q": doc.get("q")})
                stats["qa_removed"] += 1
            else:
                seen_qa_keys[q_dedup_key] = (int(doc.get("priority", 1)), a)
                stats["qa_kept"] += 1

        for i in range(0, len(qa_ids_to_delete), 200):
            batch = qa_ids_to_delete[i:i + 200]
            await asyncio.wait_for(qa_cache_db.delete_many({"_id": {"$in": batch}}), timeout=6.0)
        for flt in qa_fallback_filters:
            await asyncio.wait_for(qa_cache_db.delete_one(flt), timeout=6.0)
    except Exception as e:
        logger.debug(f"DB quality purge notice: {e}")

    # Purge legacy unverified/18+ scraped stickers from MongoDB & RAM caches
    try:
        from nexichat.ai.safety_guards import _UNSAFE_STICKER_MOODS, is_safe_sticker_mood
        unverified_fids = {
            fid for fid, m in list(_sticker_mood_map.items())
            if not is_safe_sticker_mood(str(m or ""))
        }
        if unverified_fids:
            _stickers_cache[:] = [fid for fid in _stickers_cache if fid not in unverified_fids]
            for _bid, _lst in list(_bot_stickers_cache.items()):
                _bot_stickers_cache[_bid] = [fid for fid in _lst if fid not in unverified_fids]
            for fid in unverified_fids:
                _sticker_mood_map.pop(fid, None)
        res_stk = await asyncio.wait_for(stickers_db.delete_many({
            "$or": [
                {"verified_safe": {"$ne": True}},
                {"mood": {"$in": list(_UNSAFE_STICKER_MOODS)}},
            ]
        }), timeout=6.0)
        stats["stickers_removed"] = int(getattr(res_stk, "deleted_count", 0) or 0) + len(unverified_fids)
    except Exception:
        stats["stickers_removed"] = 0

    # 3. Curate disk SQLite Cold Store & expire >14d timeline rows / >7d quarantine
    try:
        def _cold_reply_ok(w: str, c: str, src: str) -> bool:
            return is_quality_db_reply(w, c, reply_type="text", require_girl_persona=(src != "manual"))

        def _cold_qa_ok(q: str, a: str) -> bool:
            return is_quality_db_reply(q, a, reply_type="text")

        c_res = await asyncio.wait_for(asyncio.to_thread(curate_cold_store, _cold_reply_ok, _cold_qa_ok), timeout=15.0)
        stats["cold_replies_removed"] = c_res.get("replies_removed", 0)
        stats["cold_qa_removed"] = c_res.get("qa_removed", 0)
        stats["timeline_expired"] = c_res.get("timeline_removed", 0)
    except Exception:
        pass

    try:
        from nexichat.ai.offline_evolution import purge_bad_offline_vault_entries
        stats["offline_vault_removed"] = purge_bad_offline_vault_entries()
    except Exception:
        pass

    return stats



async def save_sticker(
    file_id: str,
    client: Optional[Any] = None,
    bot_id: Optional[int] = None,
    *,
    mood: Optional[str] = None,
    emoji: str = "",
    set_name: str = "",
    verified_safe: bool = True,
):
    """Learn and store a verified-safe sticker file ID (with optional mood tag) in RAM, MongoDB, and Telegram DB."""
    global _stickers_cache
    if not file_id or not verified_safe:
        return
    try:
        from nexichat.ai.safety_guards import is_safe_sticker, is_safe_sticker_mood
        if not is_safe_sticker_mood(str(mood or "")) or not is_safe_sticker(emoji=emoji, set_name=set_name, mood=str(mood or "")):
            return
    except Exception:
        pass
    clean_mood = (mood or _sticker_mood_map.get(file_id) or "general").strip().lower()
    _sticker_mood_map[file_id] = clean_mood
    if len(_sticker_mood_map) > 1000:
        try:
            _sticker_mood_map.pop(next(iter(_sticker_mood_map)), None)
        except Exception:
            pass

    if bot_id is not None:
        lst = _bot_stickers_cache.setdefault(bot_id, [])
        if file_id not in lst:
            lst.append(file_id)
            if len(lst) > 500:
                lst.pop(0)
    else:
        if file_id not in _stickers_cache:
            _stickers_cache.append(file_id)
            if len(_stickers_cache) > 500:
                _stickers_cache.pop(0)
    try:
        query = _scoped_filter("file_id", file_id, bot_id)
        update_fields: Dict[str, Any] = {"file_id": file_id, "verified_safe": True}
        if bot_id is not None:
            update_fields["bot_id"] = bot_id
        if clean_mood != "general":
            update_fields["mood"] = clean_mood
        await asyncio.wait_for(stickers_db.update_one(
            query,
            {"$set": update_fields},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass

    if client:
        try:
            await log_sticker_to_telegram(client, file_id, mood=clean_mood, bot_id=bot_id)
        except Exception:
            pass


def get_random_sticker(fallback: Optional[str] = None, bot_id: Optional[int] = None, exclude_file_id: Optional[str] = None) -> Optional[str]:
    """Get a random verified-safe sticker file_id from cache (excluding 'love'/NSFW), or fallback."""
    global _stickers_cache
    raw_pool = _bot_stickers_cache.get(bot_id, []) if bot_id is not None else _stickers_cache
    pool = [s for s in raw_pool if _sticker_mood_map.get(s) != "love"]
    if pool:
        if exclude_file_id and len(pool) > 1:
            choices = [s for s in pool if s != exclude_file_id]
            if choices:
                return random.choice(choices)
        return random.choice(pool)
    return fallback


def get_mood_sticker(
    hint_text: str = "",
    *,
    fallback: Optional[str] = None,
    bot_id: Optional[int] = None,
    exclude_file_id: Optional[str] = None,
) -> Optional[str]:
    """Prefer a verified-safe learned sticker matching the conversation's mood before falling back."""
    target_mood = detect_sticker_mood(hint_text)
    pool = [s for s in (_bot_stickers_cache.get(bot_id, []) if bot_id is not None else _stickers_cache) if _sticker_mood_map.get(s) != "love"]
    if pool and target_mood not in ("general", "love"):
        mood_hits = [
            s for s in pool
            if _sticker_mood_map.get(s) == target_mood and s != exclude_file_id
        ]
        if mood_hits:
            return random.choice(mood_hits)
    return get_random_sticker(fallback=fallback, bot_id=bot_id, exclude_file_id=exclude_file_id)


async def save_user_nickname(user_id: int, nickname: str, bot_id: Optional[Any] = None):
    """Save custom user nickname in RAM and DB."""
    global _nicknames_cache
    if not user_id or not nickname:
        return
    clean_name = str(nickname).strip()[:50]
    ckey = _scoped_key(user_id, bot_id)
    _nicknames_cache[ckey] = clean_name
    if len(_nicknames_cache) > 1000:
        try:
            oldest_k = next(iter(_nicknames_cache))
            _nicknames_cache.pop(oldest_k, None)
        except Exception:
            pass
    try:
        await asyncio.wait_for(user_nicknames_db.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": {"nickname": clean_name}},
            upsert=True
        ), timeout=6.0)
    except Exception:
        pass


async def get_user_nickname(user_id: int, bot_id: Optional[Any] = None) -> Optional[str]:
    """Retrieve saved nickname for a user."""
    global _nicknames_cache
    ckey = _scoped_key(user_id, bot_id)
    if ckey in _nicknames_cache:
        return _nicknames_cache[ckey]
    try:
        doc = await asyncio.wait_for(user_nicknames_db.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
        if doc and "nickname" in doc:
            _nicknames_cache[ckey] = doc["nickname"]
            return doc["nickname"]
    except Exception:
        pass
    return None


async def set_user_afk(user_id: int, reason: str = "", bot_id: Optional[Any] = None):
    """Store AFK state with timestamp and reason."""
    global _afk_cache
    ckey = _scoped_key(user_id, bot_id)
    data = {
        "afk": True,
        "reason": reason.strip(),
        "time": time.time()
    }
    _afk_miss_cache.pop(ckey, None)
    _afk_cache[ckey] = data
    if len(_afk_cache) > 2000:
        try:
            oldest_k = next(iter(_afk_cache))
            _afk_cache.pop(oldest_k, None)
        except Exception:
            pass
    try:
        await asyncio.wait_for(afk_db.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": data},
            upsert=True
        ), timeout=6.0)
    except Exception:
        pass


async def get_user_afk(user_id: int, bot_id: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Get AFK state if active."""
    global _afk_cache
    ckey = _scoped_key(user_id, bot_id)
    if ckey in _afk_cache:
        return _afk_cache[ckey]
    miss_ts = _afk_miss_cache.get(ckey)
    if miss_ts and (time.time() - miss_ts) < 60:
        return None
    try:
        doc = await asyncio.wait_for(afk_db.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
        if doc and doc.get("afk"):
            _afk_miss_cache.pop(ckey, None)
            _afk_cache[ckey] = doc
            return doc
        _afk_miss_cache[ckey] = time.time()
        if len(_afk_miss_cache) > 3000:
            _afk_miss_cache.pop(next(iter(_afk_miss_cache)), None)
    except Exception:
        pass
    return None


async def remove_user_afk(user_id: int, bot_id: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Remove AFK state and return previous data."""
    global _afk_cache
    ckey = _scoped_key(user_id, bot_id)
    old_data = await get_user_afk(user_id, bot_id=bot_id)
    _afk_cache.pop(ckey, None)
    _afk_miss_cache[ckey] = time.time()
    try:
        await asyncio.wait_for(afk_db.delete_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
    except Exception:
        pass
    return old_data


# ==============================================================================
# MULTI-TURN CONVERSATION CONTEXT (5-Minute Sliding Ring Buffer)
# ==============================================================================
_conversation_context: Dict[Any, List[Dict[str, Any]]] = {}


def append_user_context(user_id: int, role: str, text: str, bot_id: Optional[Any] = None):
    """Store recent dialogue turn in sliding conversation buffer."""
    global _conversation_context
    if not user_id or not text:
        return
    ckey = _scoped_key(user_id, bot_id)
    now = time.time()
    if ckey not in _conversation_context:
        _conversation_context[ckey] = []

    # Prune expired turns older than 300s (5 minutes)
    _conversation_context[ckey] = [
        m for m in _conversation_context[ckey] if (now - m.get("time", 0)) < 300
    ]

    _conversation_context[ckey].append({"role": role, "text": text.strip(), "time": now})

    # Keep at most 6 recent turns (3 user + 3 Anshika) to protect RAM
    if len(_conversation_context[ckey]) > 6:
        _conversation_context[ckey] = _conversation_context[ckey][-6:]

    if len(_conversation_context) > 500:
        try:
            oldest_k = next(iter(_conversation_context))
            _conversation_context.pop(oldest_k, None)
        except Exception:
            pass


def get_user_context(user_id: int, bot_id: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Fetch active dialogue history for user within last 5 minutes."""
    global _conversation_context
    if not user_id:
        return []
    ckey = _scoped_key(user_id, bot_id)
    now = time.time()
    history = _conversation_context.get(ckey)
    if not history:
        return []
    active = [m for m in history if (now - m.get("time", 0)) < 300]
    if active:
        _conversation_context[ckey] = active
    else:
        _conversation_context.pop(ckey, None)
    return active


def clear_user_context(user_id: int, bot_id: Optional[Any] = None):
    """Reset dialogue history when user requests to forget or on reset."""
    global _conversation_context
    _conversation_context.pop(_scoped_key(user_id, bot_id), None)


_CORRUPT_TL_REPLY_RE = re.compile(
    r"(rate\s+limit|http\s*429|quota\s+exceeded|as\s+an\s+ai|language\s+model|error\s+occurred|please\s+try\s+again\s+later|server\s+error)",
    re.IGNORECASE,
)


def _is_safe_timeline_turn(role: str, text: str) -> bool:
    """Reject empty or corrupted API-error lines before writing to 14-day timeline storage."""
    clean = " ".join(str(text or "").split())
    if not clean:
        return False
    if role != "user" and _CORRUPT_TL_REPLY_RE.search(clean):
        return False
    return True


def record_timeline_event(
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
    """Persist one DM or Group turn into the 14-day SQLite timeline and mark its Telegram bucket dirty."""
    if not _is_safe_timeline_turn(role, text):
        return False
    added = append_cold_timeline_turn(
        scope,
        user_id=user_id,
        chat_id=chat_id,
        bot_id=bot_id,
        role=role,
        sender_name=sender_name,
        chat_title=chat_title,
        text=text,
        ts=ts,
    )
    if added:
        try:
            from nexichat.database.telegram_db import mark_timeline_bucket_dirty
            mark_timeline_bucket_dirty(timeline_bucket_id(scope, user_id, chat_id))
        except Exception:
            pass
    return added


async def record_timeline_event_async(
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
    """Async non-blocking wrapper for record_timeline_event on the asyncio event loop."""
    return await asyncio.wait_for(asyncio.to_thread(
        record_timeline_event,
        scope,
        user_id=user_id,
        chat_id=chat_id,
        bot_id=bot_id,
        role=role,
        sender_name=sender_name,
        chat_title=chat_title,
        text=text,
        ts=ts,
    ), timeout=15.0)


async def ensure_14d_timeline_hydrated_from_telegram(
    *,
    user_id: int = 0,
    chat_id: Optional[int] = None,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
) -> int:
    """
    When SQLite cold_timeline is empty for a user/group (e.g. cold restart or offline mode),
    lazily hydrate the needed #TIMELINE_BUCKET_0..9 (.json.gz) directly from Telegram DB Channel.
    """
    buckets_needed: List[int] = []
    if include_dm and user_id:
        dm_b = timeline_bucket_id("dm", user_id=user_id, chat_id=0)
        dm_rows = query_cold_timeline("dm", user_id=user_id, bot_id=bot_id, limit=3)
        if not dm_rows or (dm_b not in _HYDRATED_TL_BUCKETS and len(dm_rows) < 3):
            buckets_needed.append(dm_b)
    if chat_id:
        gb = timeline_bucket_id("group", user_id=0, chat_id=chat_id)
        grp_rows = query_cold_timeline("group", chat_id=chat_id, bot_id=bot_id, limit=3)
        if not grp_rows or (gb not in _HYDRATED_TL_BUCKETS and len(grp_rows) < 3):
            if gb not in buckets_needed:
                buckets_needed.append(gb)
    if not buckets_needed:
        return 0
    total_restored = 0
    try:
        from nexichat.database.telegram_db import restore_timeline_bucket_from_telegram
        for b_id in buckets_needed:
            total_restored += await restore_timeline_bucket_from_telegram(b_id, client=client)
            _HYDRATED_TL_BUCKETS.add(b_id)
    except Exception:
        pass
    return total_restored


async def save_dm_message(
    user_id: int,
    role: str,
    text: str,
    user_name: str = "",
    bot_id: Optional[Any] = None,
    *,
    client: Optional[Any] = None,
    upload_to_channel: bool = True,
    message_id: Optional[int] = None,
):
    """
    Persistently save user and Anshika messages in 14-Day Timeline + MongoDB Atlas (append-only idempotent OCC) + Telegram DB channel queue.
    """
    global _dm_history_cache
    if not user_id or not text:
        return
    from nexichat.storage_engine.mongo_concurrency import (
        get_forget_tombstone_ts_async,
        make_dm_turn_id,
        merge_dm_history_docs,
        occ_update_doc_async,
        user_write_lock,
    )

    ckey = _scoped_key(user_id, bot_id)
    now = time.time()
    forget_ts = max(float(_DM_FORGET_TIMESTAMPS.get(ckey, 0.0) or 0.0), await get_forget_tombstone_ts_async(int(user_id), bot_id=bot_id))
    if forget_ts > 0 and now <= forget_ts:
        now = forget_ts + 0.001
    clean_msg = text.strip()
    turn_id = make_dm_turn_id(bot_id, int(user_id), role, clean_msg, now, message_id=message_id)
    turn = {"id": turn_id, "role": role, "text": clean_msg, "time": now}

    if _is_safe_timeline_turn(role, clean_msg):
        if ckey not in _dm_history_cache:
            _dm_history_cache[ckey] = []
        _dm_history_cache[ckey].append(turn)
        if len(_dm_history_cache[ckey]) > 80:
            _dm_history_cache[ckey] = _dm_history_cache[ckey][-80:]

        if len(_dm_history_cache) > 200:
            try:
                oldest_k = next(iter(_dm_history_cache))
                _dm_history_cache.pop(oldest_k, None)
            except Exception:
                pass

        record_timeline_event(
            "dm",
            user_id=user_id,
            bot_id=bot_id,
            role=role,
            sender_name=user_name or "Friend",
            text=clean_msg,
            ts=now,
        )

    # 1st Priority: Enqueue Telegram Cloud #DM_CHAT upload FIRST
    if upload_to_channel and client is not None and _is_safe_timeline_turn(role, clean_msg):
        try:
            from nexichat.database.telegram_db import queue_dm_chat_upload
            queue_dm_chat_upload(
                user_id,
                role,
                clean_msg,
                user_name=user_name,
                bot_id=bot_id,
                client=client,
            )
        except Exception:
            pass

    # 2nd Priority: MongoDB Atlas sync (N4-44: only persist safe timeline turns)
    if not _is_safe_timeline_turn(role, clean_msg):
        return
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        sidx = mongo_shard_router.shard_index_for_user(int(user_id))
        dm_col = _get_user_shard_col("dm_history", dm_history_db, user_id, is_write=True)
        async with user_write_lock(bot_id, int(user_id)):
            await occ_update_doc_async(
                dm_col,
                _scoped_filter("user_id", int(user_id), bot_id),
                build_merged_fn=lambda rem: merge_dm_history_docs(
                    rem,
                    [turn],
                    user_id=int(user_id),
                    bot_id=bot_id,
                    user_name=user_name,
                    forget_ts=forget_ts,
                ),
                user_id=int(user_id),
                bot_id=bot_id,
                write_ts=now,
                shard_idx=sidx,
                coll_name="dm_history",
            )
    except Exception as e:
        logger.debug(f"Failed to save DM message to MongoDB: {e}")


def seed_dm_telegram_ref(
    user_id: int,
    chat_target: Any,
    msg_ids: List[int],
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """Synchronously seed Telegram #DM_CHAT pointer into RAM (used when reading Master Index)."""
    if not user_id or not chat_target or not msg_ids:
        return
    clean_ids = [int(x) for x in msg_ids if isinstance(x, int) and x > 0][-48:]
    if not clean_ids:
        return
    ckey = _scoped_key(user_id, bot_id)
    cur = _dm_tg_refs.get(ckey) or {"chat_target": chat_target, "msg_ids": []}
    cur["chat_target"] = chat_target
    merged = list(dict.fromkeys([*cur.get("msg_ids", []), *clean_ids]))[-48:]
    cur["msg_ids"] = merged
    _dm_tg_refs[ckey] = cur


async def hydrate_from_telegram_snapshot(payload: Dict[str, Any], *, trusted_snapshot: bool = True) -> Dict[str, int]:
    """Merge restored Telegram .json.gz snapshot entries cleanly into bounded RAM caches & DB."""
    global _replies_cache, _qa_cache, _qa_priority, _user_vivid_memory, _cache_loaded
    r_added = 0
    qa_added = 0
    p_added = 0

    existing_rc = {(r.get("word"), r.get("content")) for r in _replies_cache}
    for r in (payload.get("replies") or [])[:2500]:
        if not isinstance(r, dict):
            continue
        w = str(r.get("word") or "").strip().lower()
        c = str(r.get("content") or "").strip()
        if not w or not c or (w, c) in existing_rc:
            continue
        src = r.get("source", "group")
        if is_quality_db_reply(w, c, "text", require_girl_persona=(src == "group")):
            entry = {
                "word": w,
                "word_norm": r.get("word_norm") or normalize_hinglish(w),
                "type": r.get("type", "text"),
                "content": c,
                "source": src,
                "priority": int(r.get("priority", _SOURCE_PRIORITY.get(src, 1))),
                "score": int(r.get("score", 0)),
            }
            _replies_cache.append(entry)
            existing_rc.add((w, c))
            r_added += 1
    if len(_replies_cache) > 2500:
        _replies_cache.sort(key=lambda x: (int(x.get("priority", 1)), int(x.get("score", 0))), reverse=True)
        _replies_cache = _replies_cache[:2500]

    for q, a in (payload.get("qa") or {}).items():
        q_s = str(q or "").strip().lower()
        a_s = str(a or "").strip()
        if q_s and a_s and q_s not in _qa_cache and is_quality_db_reply(q_s, a_s, "text"):
            _qa_cache[q_s] = a_s
            _qa_priority.setdefault(q_s, 2)
            qa_added += 1

    for prof in (payload.get("profiles") or [])[:300]:
        if not isinstance(prof, dict) or not prof.get("user_id"):
            continue
        uid = prof["user_id"]
        p_bid = prof.get("bot_id")
        # Issue 9b: Never resurrect a forgotten user profile from Telegram snapshot hydrate
        forget_ts = await get_dm_forget_ts(uid, bot_id=p_bid)
        if forget_ts > 0.0:
            prof_ts = max(float(prof.get("last_seen", 0.0) or 0.0), float(prof.get("created_at", 0.0) or 0.0))
            if prof_ts <= forget_ts:
                continue
        ckey = _scoped_key(uid, p_bid)
        if ckey not in _user_vivid_memory:
            _user_vivid_memory[ckey] = {
                "user_id": uid,
                "name": prof.get("name") or "Friend",
                "username": prof.get("username") or "",
                "interactions": int(prof.get("interactions", 1)),
                "created_at": float(prof.get("created_at", time.time())),
                "last_seen": float(prof.get("last_seen", 0.0)),
                "topics": list(prof.get("topics") or [])[:8],
                "facts": list(prof.get("facts") or [])[:8],
                "call_names": list(prof.get("call_names") or [])[:5],
                "mood": prof.get("mood") or "chill",
                "chat_vibe": prof.get("chat_vibe") or "warm/friendly",
                "engagement_score": int(prof.get("engagement_score", 0)),
                "relationship_stage": prof.get("relationship_stage") or "new",
                "group_notes": list(prof.get("group_notes") or [])[:3],
                "diary_card": prof.get("diary_card") or "",
                "last_summary": prof.get("last_summary") or "",
                "dialogue": [],
            }
            p_added += 1

    chains_in = payload.get("chains") or {}
    if isinstance(chains_in, dict):
        for ck, vals in list(chains_in.items())[:250]:
            if ck and isinstance(vals, list):
                # 9r(3): Skip user-scoped conversation chains belonging to a forgotten user
                ck_s = str(ck).strip()
                _ck_parts = ck_s.split(":")
                _ck_uid = int(_ck_parts[-1]) if _ck_parts and _ck_parts[-1].isdigit() else 0
                _ck_bid = _ck_parts[0] if len(_ck_parts) >= 2 and _ck_parts[0] not in ("dm", "user", "main", "0") else None
                if _ck_uid > 0 and (await get_dm_forget_ts(_ck_uid, bot_id=_ck_bid)) > 0.0:
                    continue
                cur_c = _conv_chains_cache.setdefault(ck_s, [])
                for v in vals:
                    s = str(v or "").strip()
                    if s and s not in cur_c:
                        cur_c.append(s)
                _conv_chains_cache[str(ck)] = cur_c[-4:]

    stickers_in = payload.get("stickers") or {}
    if payload.get("stickers_v") == 2 and isinstance(stickers_in, dict):
        for fid, m_tag in list(stickers_in.items())[:150]:
            m_clean = str(m_tag or "general").strip().lower()
            if fid and m_clean != "love":
                await save_sticker(str(fid), client=None, mood=m_clean)

    # N4-37: Only hydrate sensitive business connections & secretary modes from authenticated/trusted snapshots
    biz_in = (payload.get("biz_connections") or {}) if trusted_snapshot else {}
    if isinstance(biz_in, dict):
        now_hyd = time.time()
        for cid_k, bdoc in list(biz_in.items())[:200]:
            if cid_k and isinstance(bdoc, dict):
                _b_bot_id = bdoc.get("bot_id")
                _b_key = _scoped_key(str(cid_k), _b_bot_id)
                if _b_key in _business_connections:
                    continue
                _b_uid = int(bdoc.get("user_id") or 0)
                if _b_uid > 0 and (await get_dm_forget_ts(_b_uid, bot_id=_b_bot_id)) > 0.0:
                    continue
                _business_connections[_b_key] = {
                    "connection_id": str(bdoc.get("connection_id") or cid_k),
                    "user_id": _b_uid,
                    "is_enabled": bool(bdoc.get("is_enabled", True)),
                    "can_reply": bool(bdoc.get("can_reply", True)),
                    "bot_id": _b_bot_id,
                    "_cached_at": now_hyd,
                }
    sec_in = (payload.get("sec_modes") or {}) if trusted_snapshot else {}
    if isinstance(sec_in, dict):
        for ok, sdoc in list(sec_in.items())[:200]:
            if isinstance(sdoc, dict):
                _s_uid_raw = sdoc.get("user_id") or sdoc.get("owner_id") or (ok if str(ok).isdigit() else 0)
                try:
                    _s_uid = int(_s_uid_raw or 0)
                except (TypeError, ValueError):
                    _s_uid = 0
                if _s_uid > 0 and (await get_dm_forget_ts(_s_uid, bot_id=sdoc.get("bot_id"))) > 0.0:
                    continue
            if isinstance(sdoc, dict):
                uid_sec = int(sdoc.get("owner_user_id") or (int(ok) if str(ok).isdigit() else 0))
                if uid_sec and _scoped_key(uid_sec, sdoc.get("bot_id")) not in _secretary_modes:
                    _secretary_modes[_scoped_key(uid_sec, sdoc.get("bot_id"))] = {
                        "owner_user_id": uid_sec,
                        "mode": str(sdoc.get("mode") or "anshika"),
                        "custom_prompt": str(sdoc.get("custom_prompt") or "")[:400],
                        "bot_id": sdoc.get("bot_id"),
                        "_cached_at": time.time(),
                    }

    _cache_loaded = True
    return {"replies": r_added, "qa": qa_added, "profiles": p_added}


async def register_dm_telegram_ref(
    user_id: int,
    chat_target: Any,
    msg_id: int,
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """Save lightweight pointer to uploaded #DM_CHAT message_id segments (up to 48 segments) in Telegram DB."""
    if not user_id or not chat_target or not isinstance(msg_id, int) or msg_id <= 0:
        return
    ckey = _scoped_key(user_id, bot_id)
    entry = _dm_tg_refs.get(ckey) or {"chat_target": chat_target, "msg_ids": []}
    entry["chat_target"] = chat_target
    ids = [int(x) for x in entry.get("msg_ids", []) if isinstance(x, int)]
    if msg_id not in ids:
        ids.append(msg_id)
    ids = ids[-48:]
    entry["msg_ids"] = ids
    _dm_tg_refs[ckey] = entry
    if len(_dm_tg_refs) > 4000:
        try:
            _dm_tg_refs.pop(next(iter(_dm_tg_refs)), None)
        except Exception:
            pass
    try:
        from nexichat.storage_engine.mongo_concurrency import normalize_bot_id, occ_update_doc_async
        from nexichat.storage_engine.shard_router import mongo_shard_router
        sidx = mongo_shard_router.shard_index_for_user(int(user_id))
        tg_col = _get_user_shard_col("tg_archive", tg_archive_db, user_id, is_write=True)
        nbid = normalize_bot_id(bot_id)
        def _merge_tg_ref(rem):
            r_ids = [int(x) for x in ((rem or {}).get("msg_ids") or []) if isinstance(x, int)]
            merged_ids = list(dict.fromkeys([*r_ids, *ids]))[-48:]
            return {
                "user_id": int(user_id),
                "bot_id": nbid,
                "chat_target": str(chat_target),
                "msg_ids": merged_ids,
            }
        await occ_update_doc_async(
            tg_col,
            _scoped_filter("user_id", int(user_id), bot_id),
            build_merged_fn=_merge_tg_ref,
            user_id=int(user_id),
            bot_id=bot_id,
            shard_idx=sidx,
            coll_name="tg_archive",
        )
    except Exception:
        pass


def get_dm_forget_ts_sync(user_id: int, bot_id: Optional[Any] = None) -> float:
    """Sync helper returning durable /forget timestamp from RAM + SQLite cold_store (Issue 9g)."""
    if not user_id:
        return 0.0
    ckey = _scoped_key(user_id, bot_id)
    best = float(_DM_FORGET_TIMESTAMPS.get(ckey, 0.0) or 0.0)
    try:
        from nexichat.database.cold_store import get_dm_forget_ts_cold
        cold_ts = get_dm_forget_ts_cold(int(user_id), bot_id=bot_id)
        if cold_ts > best:
            best = cold_ts
            _DM_FORGET_TIMESTAMPS[ckey] = best
    except Exception:
        pass
    return best


async def get_dm_forget_ts(user_id: int, bot_id: Optional[Any] = None) -> float:
    """Return timestamp when this user's DM history was last wiped via /forget across RAM, SQLite & Mongo (0.0 if never) (Issue 9g)."""
    if not user_id:
        return 0.0
    ckey = _scoped_key(user_id, bot_id)
    best = get_dm_forget_ts_sync(user_id, bot_id=bot_id)
    if best > 0.0:
        return best
    _tb_bkey = "main" if bot_id in (None, "", 0, "0", "main") else str(bot_id).strip()
    _tb_keys = [f"main:{int(user_id)}", f"0:{int(user_id)}"] if _tb_bkey == "main" else [f"{_tb_bkey}:{int(user_id)}"]
    _best_mongo_ts = 0.0
    _mongo_lookup_err: Optional[Exception] = None
    for tg_col in _iter_user_shard_read_cols("tg_archive", tg_archive_db, user_id):
        for _sk in _tb_keys:
            try:
                doc = await asyncio.wait_for(tg_col.find_one({"_meta": "dm_forget", "scope_key": _sk}), timeout=6.0)
                if doc and doc.get("ts"):
                    _best_mongo_ts = max(_best_mongo_ts, float(doc["ts"]))
            except Exception as _ex:
                if _mongo_lookup_err is None:
                    _mongo_lookup_err = _ex
    if _best_mongo_ts > 0.0:
        _DM_FORGET_TIMESTAMPS[ckey] = _best_mongo_ts
        try:
            from nexichat.database.cold_store import record_dm_forget_ts_cold
            record_dm_forget_ts_cold(int(user_id), _best_mongo_ts, bot_id=bot_id)
        except Exception:
            pass
        return _best_mongo_ts
    if _mongo_lookup_err is not None:
        # 9r4(c)(d): Fail-CLOSED when Mongo tombstone lookup fails and no local tombstone confirms
        raise _mongo_lookup_err
    return 0.0


async def recall_dm_from_telegram_channel(
    user_id: int,
    *,
    limit: int = 25,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Pull archived 14-day #TIMELINE_BUCKET and #DM_CHAT segments directly from Telegram DB channel."""
    if not user_id:
        return []
    ckey = _scoped_key(user_id, bot_id)
    forget_ts = await get_dm_forget_ts(user_id, bot_id=bot_id)

    # First check compressed 14-day #TIMELINE_BUCKET_{uid%10} from Telegram Cloud
    try:
        await ensure_14d_timeline_hydrated_from_telegram(
            user_id=user_id, include_dm=True, bot_id=bot_id, client=client
        )
        tl_rows = query_cold_timeline("dm", user_id=user_id, bot_id=bot_id, limit=max(limit, 120))
        if forget_ts > 0:
            tl_rows = [r for r in tl_rows if float(r.get("time") or 0.0) > forget_ts]
        if tl_rows:
            _dm_history_cache[ckey] = tl_rows[-120:]
            return tl_rows[-limit:]
    except Exception:
        pass

    ref = _dm_tg_refs.get(ckey)
    if not ref:
        try:
            for tg_col in _iter_user_shard_read_cols("tg_archive", tg_archive_db, user_id):
                doc = await asyncio.wait_for(tg_col.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
                if doc and doc.get("msg_ids"):
                    ref = {"chat_target": doc.get("chat_target"), "msg_ids": list(doc["msg_ids"])[-48:]}
                    _dm_tg_refs[ckey] = ref
                    break
        except Exception:
            ref = None
    if not ref and forget_ts <= 0:
        try:
            from nexichat.database.telegram_db import (
                fetch_user_from_bucket_telegram,
                get_master_index_user_pointer,
                load_master_index_from_telegram,
            )
            await load_master_index_from_telegram(client)
            ref = _dm_tg_refs.get(ckey)
            if not ref:
                spill_ptr = get_master_index_user_pointer(user_id)
                if isinstance(spill_ptr, dict):
                    s_peer = spill_ptr.get("peer")
                    s_mids = [int(x) for x in (spill_ptr.get("msg_ids") or []) if isinstance(x, int) and x > 0]
                    if s_peer and s_mids:
                        ref = {"chat_target": s_peer, "msg_ids": s_mids[-48:]}
                        _dm_tg_refs[ckey] = ref
            if not ref:
                await fetch_user_from_bucket_telegram(user_id, client=client, bot_id=bot_id)
                ref = _dm_tg_refs.get(ckey)
        except Exception:
            pass
    if not ref or not ref.get("chat_target") or not ref.get("msg_ids"):
        return []

    try:
        from nexichat.database.telegram_db import (
            _is_trusted_db_message_sender,
            fetch_telegram_messages_by_ids,
            parse_dm_chat_block,
        )
        msgs = await fetch_telegram_messages_by_ids(ref["chat_target"], ref["msg_ids"][-48:], client=client)
        recalled_turns: List[Dict[str, Any]] = []
        seen = set()
        topics_all: List[str] = []
        facts_all: List[str] = []
        last_summary = ""
        user_name = "Friend"
        for m in msgs:
            if not _is_trusted_db_message_sender(m, bot_id=bot_id if isinstance(bot_id, int) else None, client=client):
                continue
            txt = getattr(m, "text", None) or getattr(m, "caption", None) or ""
            parsed = parse_dm_chat_block(txt)
            if not parsed or parsed["user_id"] != int(user_id):
                continue
            msg_ts = float(parsed.get("ts") or 0.0)
            if forget_ts > 0 and (msg_ts <= 0.0 or msg_ts <= forget_ts):
                continue
            if parsed.get("user_name"):
                user_name = parsed["user_name"]
            for t in parsed.get("topics") or []:
                if t not in topics_all:
                    topics_all.append(t)
            for f in parsed.get("facts") or []:
                if f not in facts_all:
                    facts_all.append(f)
            if parsed.get("summary"):
                last_summary = parsed["summary"]
            base_ts = float(parsed.get("ts") or time.time())
            for t_idx, turn in enumerate(parsed.get("turns") or []):
                pair = (turn.get("role"), turn.get("text"))
                if pair not in seen:
                    seen.add(pair)
                    recalled_turns.append({"role": pair[0], "text": pair[1], "time": base_ts + t_idx})
        if recalled_turns:
            _dm_history_cache[ckey] = recalled_turns[-120:]
            await restore_dm_chat_from_telegram(
                user_id,
                user_name,
                recalled_turns,
                topics=topics_all,
                facts=facts_all,
                summary=last_summary,
                bot_id=bot_id,
            )
            return _dm_history_cache[ckey][-limit:]
    except Exception as e:
        logger.debug(f"Telegram DM recall notice for {user_id}: {e}")
    return []


async def get_dm_history(
    user_id: int,
    limit: int = 20,
    bot_id: Optional[Any] = None,
    *,
    client: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """
    Fetch persistent DM conversation history across RAM -> 14d SQLite Timeline -> MongoDB -> Telegram DB Channel.
    Returns chronologically ordered list of conversation turns.
    """
    global _dm_history_cache
    if not user_id:
        return []

    ckey = _scoped_key(user_id, bot_id)
    req_limit = min(max(int(limit or 20), 1), 500)
    cached_turns = list(_dm_history_cache.get(ckey) or [])
    if cached_turns and len(cached_turns) >= req_limit:
        return cached_turns[-req_limit:]
    if cached_turns and _dm_history_hydrated.get(ckey):
        # Once hydrated, short-term turns (<=80) serve straight from RAM with zero I/O.
        # For deeper history requests (e.g. limit=500), pull cold SQLite rows without re-hitting Telegram/Mongo every turn.
        if req_limit <= 80:
            return cached_turns[-req_limit:]
        try:
            _ft_fast = float(_DM_FORGET_TIMESTAMPS.get(ckey, 0.0) or 0.0)
            _tl_deep = query_cold_timeline("dm", user_id=user_id, bot_id=bot_id, limit=req_limit)
            if _ft_fast > 0:
                _tl_deep = [r for r in _tl_deep if float(r.get("time") or 0.0) > _ft_fast]
            if _tl_deep:
                merged_fast: List[Dict[str, Any]] = []
                seen_fast = set()
                for m in list(_tl_deep) + cached_turns:
                    if not isinstance(m, dict):
                        continue
                    txt_f = str(m.get("text") or "").strip()
                    if not txt_f:
                        continue
                    ts_f = float(m.get("time") or 0.0)
                    sig_f = (str(m.get("role") or "user"), txt_f, int(ts_f // 10) if ts_f > 0 else 0)
                    if sig_f in seen_fast:
                        continue
                    seen_fast.add(sig_f)
                    merged_fast.append(m)
                merged_fast.sort(key=lambda x: float(x.get("time") or 0.0))
                return merged_fast[-req_limit:]
        except Exception:
            pass
        return cached_turns[-req_limit:]

    forget_ts = await get_dm_forget_ts(user_id, bot_id=bot_id)

    def _merge_turns(older: List[Dict[str, Any]], newer: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        merged: List[Dict[str, Any]] = []
        seen = set()
        for m in list(older) + list(newer):
            if not isinstance(m, dict):
                continue
            txt_m = str(m.get("text") or "").strip()
            if not txt_m:
                continue
            ts_m = float(m.get("time") or 0.0)
            if forget_ts > 0 and ts_m > 0 and ts_m <= forget_ts:
                continue
            sig = (str(m.get("role") or "user"), txt_m, int(ts_m // 10) if ts_m > 0 else 0)
            if sig in seen:
                continue
            seen.add(sig)
            merged.append(m)
        merged.sort(key=lambda x: float(x.get("time") or 0.0))
        return merged[-max(req_limit, 120):]

    # 1st Priority: Telegram Cloud (#TIMELINE_BUCKET / #DM_CHAT)
    tg_recalled: List[Dict[str, Any]] = []
    if client is not None:
        tg_recalled = await recall_dm_from_telegram_channel(user_id, limit=max(limit, 80), bot_id=bot_id, client=client)

    # 2nd Priority: MongoDB Atlas dm_history_db (also merged if Telegram recall returned partial/older history)
    mongo_turns: List[Dict[str, Any]] = []
    try:
        doc = None
        for dm_col in _iter_user_shard_read_cols("dm_history", dm_history_db, user_id):
            doc = await asyncio.wait_for(dm_col.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
            if doc and "messages" in doc and isinstance(doc["messages"], list) and doc["messages"]:
                break
        if doc and "messages" in doc and isinstance(doc["messages"], list) and doc["messages"]:
            msgs_filtered = [
                m for m in doc["messages"]
                if isinstance(m, dict) and (forget_ts <= 0 or float(m.get("time") or 0.0) > forget_ts)
            ]
            if msgs_filtered:
                mongo_turns = msgs_filtered
                if not tg_recalled:
                    uname = str(doc.get("user_name") or "Friend")
                    for m in msgs_filtered[-80:]:
                        if m.get("text"):
                            record_timeline_event(
                                "dm",
                                user_id=user_id,
                                bot_id=bot_id,
                                role=str(m.get("role") or "user"),
                                sender_name=uname,
                                text=str(m.get("text") or ""),
                                ts=float(m.get("time") or time.time()),
                            )
    except Exception as e:
        logger.debug(f"Failed to fetch DM history from MongoDB: {e}")

    if tg_recalled or mongo_turns:
        combined = _merge_turns(tg_recalled + mongo_turns, cached_turns)
        _dm_history_cache[ckey] = combined[-80:]
        _dm_history_hydrated[ckey] = True
        return combined[-req_limit:]

    # 3rd Priority: Koyeb Local Ephemeral 14-day SQLite Cold Timeline
    try:
        tl_rows = query_cold_timeline("dm", user_id=user_id, bot_id=bot_id, limit=max(limit, 120))
        if forget_ts > 0:
            tl_rows = [r for r in tl_rows if float(r.get("time") or 0.0) > forget_ts]
        if tl_rows:
            combined_tl = _merge_turns(tl_rows, cached_turns)
            _dm_history_cache[ckey] = combined_tl[-80:]
            _dm_history_hydrated[ckey] = True
            return combined_tl[-req_limit:]
    except Exception:
        pass

    if cached_turns:
        _dm_history_hydrated[ckey] = True
        return cached_turns[-req_limit:]

    mem = await get_vivid_user_memory(user_id, bot_id=bot_id)
    if mem and isinstance(mem.get("dialogue"), list) and mem["dialogue"]:
        return mem["dialogue"][-limit:]

    return get_user_context(user_id, bot_id=bot_id)[-limit:]


async def hydrate_telegram_dm_turns(
    user_id: int,
    bot_id: Optional[Any],
    turns: List[Dict[str, Any]],
    *,
    user_name: str = "Friend",
) -> int:
    """
    Merge historical Telegram DM turns (in chronological order) into hot cache,
    SQLite 14-day timeline, and sharded MongoDB without overwriting newer messages.
    """
    if not user_id or not turns:
        return 0
    ckey = _scoped_key(user_id, bot_id)
    forget_ts = await get_dm_forget_ts(user_id, bot_id=bot_id)
    existing = await get_dm_history(user_id, limit=120, bot_id=bot_id)
    seen = {
        (
            str(m.get("role") or "user"),
            " ".join(str(m.get("text") or "").strip().lower().split()),
            int(float(m.get("time") or 0.0) // 60) if float(m.get("time") or 0.0) > 0 else 0,
        )
        for m in (existing or [])
        if isinstance(m, dict) and m.get("text")
    }
    added_turns: List[Dict[str, Any]] = []
    for raw in turns:
        if not isinstance(raw, dict):
            continue
        role = str(raw.get("role") or "user")
        clean_txt = str(raw.get("text") or "").strip()
        if not clean_txt or not _is_safe_timeline_turn(role, clean_txt):
            continue
        t_ts = float(raw.get("time") or time.time())
        if forget_ts > 0 and t_ts <= forget_ts:
            continue
        sig_bucket = int(t_ts // 60) if t_ts > 0 else 0
        norm_txt = " ".join(clean_txt.lower().split())
        sig = (role, norm_txt, sig_bucket)
        # Also skip exact text duplicate in adjacent minute bucket
        if sig in seen or (role, norm_txt, sig_bucket - 1) in seen or (role, norm_txt, sig_bucket + 1) in seen:
            continue
        seen.add(sig)
        t_obj = {"role": role, "text": clean_txt, "time": t_ts}
        added_turns.append(t_obj)
        record_timeline_event(
            "dm",
            user_id=user_id,
            bot_id=bot_id,
            role="assistant" if role != "user" else "user",
            sender_name=user_name or "Friend",
            text=clean_txt,
            ts=t_ts,
        )

    if not added_turns:
        return 0

    merged = list(existing or []) + added_turns
    merged.sort(key=lambda x: float(x.get("time") or 0.0))
    merged = merged[-120:]
    _dm_history_cache[ckey] = merged[-80:]
    _dm_history_hydrated[ckey] = True
    try:
        from nexichat.storage_engine.mongo_concurrency import make_dm_turn_id, merge_dm_history_docs, occ_update_doc_async
        from nexichat.storage_engine.shard_router import mongo_shard_router
        for _t in added_turns:
            if not _t.get("id"):
                _t["id"] = make_dm_turn_id(bot_id, int(user_id), _t.get("role", "user"), _t.get("text", ""), float(_t.get("time") or 0.0))
        sidx = mongo_shard_router.shard_index_for_user(int(user_id))
        dm_col = _get_user_shard_col("dm_history", dm_history_db, user_id, is_write=True)
        await occ_update_doc_async(
            dm_col,
            _scoped_filter("user_id", int(user_id), bot_id),
            build_merged_fn=lambda rem: merge_dm_history_docs(
                rem,
                added_turns,
                user_id=int(user_id),
                bot_id=bot_id,
                user_name=user_name or "Friend",
                forget_ts=forget_ts,
            ),
            user_id=int(user_id),
            bot_id=bot_id,
            shard_idx=sidx,
            coll_name="dm_history",
        )
    except Exception:
        pass
    return len(added_turns)


async def restore_dm_chat_from_telegram(
    user_id: int,
    user_name: str,
    turns: List[Dict[str, Any]],
    *,
    topics: Optional[List[str]] = None,
    facts: Optional[List[str]] = None,
    summary: str = "",
    bot_id: Optional[Any] = None,
    base_ts: Optional[float] = None,
) -> None:
    """Restore historical DM chat & 14-day timeline analysis from Telegram DB channel without duplicates."""
    global _dm_history_cache, _user_vivid_memory
    if not user_id or not turns:
        return

    ckey = _scoped_key(user_id, bot_id)
    forget_ts = await get_dm_forget_ts(user_id, bot_id=bot_id)
    existing = await get_dm_history(user_id, limit=120, bot_id=bot_id)
    seen_pairs = {(m.get("role"), str(m.get("text") or "").strip()) for m in existing}
    now = time.time()
    ref_base = float(base_ts) if base_ts is not None else now
    if forget_ts > 0 and base_ts is None:
        # Unknown legacy timestamp after an explicit /forget: do not resurrect
        return
    merged = list(existing)
    added = False
    for idx_t, t in enumerate(turns):
        role = t.get("role", "user")
        txt = str(t.get("text") or "").strip()
        t_ts = float(t.get("time") or (ref_base + idx_t))
        if forget_ts > 0 and t_ts <= forget_ts:
            continue
        if txt:
            append_cold_timeline_turn(
                "dm",
                user_id=user_id,
                bot_id=bot_id,
                role=role,
                sender_name=user_name or "Friend",
                text=txt,
                ts=t_ts,
            )
            if (role, txt) not in seen_pairs:
                seen_pairs.add((role, txt))
                merged.append({"role": role, "text": txt, "time": t_ts})
                added = True
    if not merged and not added:
        return

    if merged:
        merged = merged[-120:]
        _dm_history_cache[ckey] = merged
        if added:
            try:
                from nexichat.storage_engine.mongo_concurrency import make_dm_turn_id, merge_dm_history_docs, occ_update_doc_async
                from nexichat.storage_engine.shard_router import mongo_shard_router
                for _m in merged:
                    if isinstance(_m, dict) and not _m.get("id"):
                        _m["id"] = make_dm_turn_id(bot_id, int(user_id), _m.get("role", "user"), _m.get("text", ""), float(_m.get("time") or now))
                sidx = mongo_shard_router.shard_index_for_user(int(user_id))
                dm_col = _get_user_shard_col("dm_history", dm_history_db, user_id, is_write=True)
                await occ_update_doc_async(
                    dm_col,
                    _scoped_filter("user_id", int(user_id), bot_id),
                    build_merged_fn=lambda rem: merge_dm_history_docs(
                        rem,
                        merged,
                        user_id=int(user_id),
                        bot_id=bot_id,
                        user_name=user_name or "Friend",
                        forget_ts=forget_ts,
                    ),
                    user_id=int(user_id),
                    bot_id=bot_id,
                    write_ts=now,
                    shard_idx=sidx,
                    coll_name="dm_history",
                )
            except Exception:
                pass

    mem = await get_vivid_user_memory(user_id, bot_id=bot_id)
    if not mem:
        mem = {
            "user_id": user_id,
            "name": user_name or "Friend",
            "username": "",
            "interactions": len(merged),
            "created_at": now,
            "last_seen": now,
            "topics": list(topics or [])[:8],
            "facts": list(facts or [])[:8],
            "mood": "chill",
            "last_summary": summary or "",
            "dialogue": merged[-10:],
        }
    else:
        if user_name and mem.get("name") in ("", "Friend", "None"):
            mem["name"] = user_name
        mem["topics"] = list(dict.fromkeys([*(mem.get("topics") or []), *(topics or [])]))[:8]
        mem["facts"] = list(dict.fromkeys([*(mem.get("facts") or []), *(facts or [])]))[:8]
        if summary and not mem.get("last_summary"):
            mem["last_summary"] = summary[:240]
        if merged and len(mem.get("dialogue") or []) < len(merged[-10:]):
            mem["dialogue"] = merged[-10:]

    _user_vivid_memory[ckey] = mem
    try:
        vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, user_id)
        await asyncio.wait_for(vm_col.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": {
                "name": mem.get("name"),
                "interactions": max(mem.get("interactions", 0), len(merged)),
                "topics": mem.get("topics", []),
                "facts": mem.get("facts", []),
                "last_summary": mem.get("last_summary", ""),
                "dialogue": mem.get("dialogue", []),
            }},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass


async def clear_dm_history(user_id: int, bot_id: Optional[Any] = None) -> int:
    """
    Clear all persistent DM history (RAM, 14-day SQLite timeline, Telegram refs/tombstone, MongoDB) on reset.
    Returns real count of deleted items across RAM, SQLite, and MongoDB (9r2(h)).
    """
    global _dm_history_cache
    ckey = _scoped_key(user_id, bot_id)
    now_forget = time.time()
    deleted_count = 0
    _popped_hist = _dm_history_cache.pop(ckey, None)
    if _popped_hist:
        deleted_count += len(_popped_hist) if isinstance(_popped_hist, list) else 1
    if bot_id in (None, "", 0, "0", "main", "all"):
        try:
            from nexichat.database import telegram_db as _tdb
            _idx_u = _tdb._MASTER_INDEX_CACHE.get("users")
            if isinstance(_idx_u, dict) and str(int(user_id)) in _idx_u:
                _idx_u.pop(str(int(user_id)), None)
                _tdb._MASTER_INDEX_DIRTY = True
        except Exception:
            pass
    _dm_tg_refs.pop(ckey, None)
    _DM_FORGET_TIMESTAMPS[ckey] = now_forget
    # Issue 9g: Persist forget timestamp durably in SQLite (no 2000-entry eviction cap!)
    try:
        from nexichat.database.cold_store import record_dm_forget_ts_cold
        record_dm_forget_ts_cold(int(user_id), now_forget, bot_id=bot_id)
    except Exception:
        pass
    clear_user_context(user_id, bot_id=bot_id)
    try:
        deleted_count += int(clear_user_cold_timeline(user_id, bot_id=bot_id) or 0)
        if not bot_id:
            deleted_count += int(clear_user_cold_timeline(user_id, bot_id=0) or 0)
        from nexichat.database.telegram_db import mark_timeline_bucket_dirty
        mark_timeline_bucket_dirty(timeline_bucket_id("dm", user_id=user_id, chat_id=0))
    except Exception:
        pass
    try:
        from nexichat.database.telegram_db import _USER_DM_EDIT_STATE, _DM_UPLOAD_BUFFERS, _DM_UPLOAD_TIMERS
        tg_keys = [(bot_id, int(user_id))]
        if not bot_id:
            tg_keys.extend([(None, int(user_id)), (0, int(user_id))])
        for tg_key in set(tg_keys):
            _USER_DM_EDIT_STATE.pop(tg_key, None)
            _DM_UPLOAD_BUFFERS.pop(tg_key, None)
            t_task = _DM_UPLOAD_TIMERS.pop(tg_key, None)
            if t_task and not t_task.done():
                t_task.cancel()
    except Exception:
        pass
    try:
        uid_int = int(user_id)
        if not bot_id:
            del_filter = {
                "user_id": uid_int,
                "$or": [{"bot_id": {"$exists": False}}, {"bot_id": None}, {"bot_id": 0}],
            }
        else:
            del_filter = _scoped_filter("user_id", uid_int, bot_id)
        for dm_col in _iter_user_shard_read_cols("dm_history", dm_history_db, user_id):
            _dres = await asyncio.wait_for(dm_col.delete_many(del_filter), timeout=6.0)
            deleted_count += int(getattr(_dres, "deleted_count", 0) or 0)
        for tg_col in _iter_user_shard_read_cols("tg_archive", tg_archive_db, user_id):
            _tres = await asyncio.wait_for(tg_col.delete_many(del_filter), timeout=6.0)
            deleted_count += int(getattr(_tres, "deleted_count", 0) or 0)
            _tb_wkey = "main" if bot_id in (None, "", 0, "0", "main") else str(bot_id).strip()
            await asyncio.wait_for(tg_col.update_one(
                {"_meta": "dm_forget", "scope_key": f"{_tb_wkey}:{uid_int}"},
                {"$set": {"ts": now_forget}},
                upsert=True,
            ), timeout=6.0)
        from nexichat.storage_engine.mongo_concurrency import write_forget_tombstone_async
        await write_forget_tombstone_async(uid_int, bot_id=bot_id, forget_ts=now_forget)
    except Exception as e:
        logger.debug(f"Failed to clear DM history from MongoDB: {e}")
    return deleted_count


# ==============================================================================
# VIVID PERSONALIZED USER MEMORY DATABASE
# ==============================================================================
TOPIC_KEYWORDS = {
    "studies": ["padhai", "study", "studies", "class", "12th", "school", "college", "exam", "marks", "books", "btech"],
    "coding": ["python", "code", "bot", "developer", "server", "github", "coding", "programming", "koyeb", "app"],
    "music": ["music", "song", "gana", "ganaa", "singer", "listen", "playlist", "gaana", "piano", "guitar"],
    "mountains": ["uttarakhand", "chamoli", "pahad", "nature", "mountains", "weather", "snow", "barish", "trip", "travel"],
    "emotions": ["udaas", "sad", "khush", "happy", "breakup", "love", "friend", "dost", "alone", "miss", "dil", "akela"],
    "food": ["khana", "dinner", "lunch", "food", "maggi", "chai", "coffee", "roti", "pizza", "momos", "ice cream", "pasta", "biryani"],
    "gaming": ["game", "bgmi", "pubg", "freefire", "valorant", "cricket", "gaming", "match", "kohli"],
    "sports": ["cricket", "football", "badminton", "volleyball", "chess", "tennis", "match", "ipl", "kohli", "rohit", "dhoni", "batting", "bowling", "gym", "workout", "running"],
    "movies": ["movie", "film", "series", "anime", "netflix", "show", "reels", "instagram", "youtube"],
    "work": ["office", "job", "kaam", "work", "busy", "meeting", "project"],
    "health": ["bukhar", "fever", "tabiyat", "tbyt", "bimar", "beemar", "sardi", "zukham", "khasi", "khansi", "headache", "dard", "hospital", "doctor", "dawai", "medicine", "khichdi", "soup", "chot"],
    "family": ["mummy", "papa", "maa", "bhai", "behen", "sister", "brother", "ghar", "family", "dost"],
    "hobbies": ["drawing", "sketch", "painting", "shopping", "outfit", "kapde", "ghoomna", "photography", "dream"],
}

_FACT_PATTERNS = [
    re.compile(r"\b(?:mera naam|mere name|my name is|log mujhe|naam hai)\s+([A-Za-z\u0900-\u097F]{2,20}(?:\s+[A-Za-z\u0900-\u097F]{2,18})?)\b", re.IGNORECASE),
    re.compile(r"\b(?:mai|main|me|i am from|im from|hum|mein)\s+([A-Za-z\u0900-\u097F\s]{2,24}?)\s+(?:se hu|se hoon|se hun|se h|me rehta|me rehti)\b", re.IGNORECASE),
    re.compile(r"\b([A-Za-z]{3,18})\s+se\s+(?:hu|hoon|hun|h)\b", re.IGNORECASE),
    re.compile(r"\b(?:i live in|rehta hu|rehti hu|shehar|city)\s+([A-Za-z\u0900-\u097F\s]{2,22})\b", re.IGNORECASE),
    re.compile(r"\b(?:my\s+(?:bd|bday|birthday)|mera\s+birthday)\s*(?:is|hai|:)?\s*(\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|june|jul|july|aug|sep|sept|oct|nov|dec)[a-z]*)\b", re.IGNORECASE),
    re.compile(r"\b(\d{1,2}\s*(?:jan|feb|mar|apr|may|jun|june|jul|july|aug|sep|sept|oct|nov|dec)[a-z]*)\b", re.IGNORECASE),
    re.compile(r"\b(?:meri age|my age|mai|main|i am)\s+(\d{2})\s*(?:saal|years?|yrs|ka|ki)\b", re.IGNORECASE),
    re.compile(r"\b(?:mai|main|i am)\s+(?:ek\s+)?(ladka|ladki|boy|girl)\s*(?:hu|hoon|hun)?\b", re.IGNORECASE),
    re.compile(r"\b(b\.?tech|mbbs|neet|jee|bca|mca|mba|b\.?sc|b\.?com|12th|11th|class\s*12|engineering)\b", re.IGNORECASE),
    re.compile(r"\b(?:mujhe|i like|i love|my fav(?:ourite)?|fav(?:ourite)?)\s+([A-Za-z\u0900-\u097F\s]{2,26}?)(?:\s+(?:pasand hai|bohot pasand|achha lagta|acchi lagti|hai|fan))?\b", re.IGNORECASE),
    re.compile(r"\b([A-Za-z]{3,18}(?:\s+[A-Za-z]{3,15})?)\s+(?:ke fan|ka fan|my fav|pasand hai)\b", re.IGNORECASE),
    re.compile(r"\b(?:kal mera|mera)\s+([A-Za-z0-9\s]{3,28}?\b(?:exam|paper|interview|birthday|trip))\b", re.IGNORECASE),
    re.compile(r"\b(?:mai|main|abhi|me)?\s*(cricket|football|badminton|volleyball|chess|tennis|bgmi|pubg|freefire|valorant|ludo|carrom|kabaddi)\s+(?:khel|dekh)\s*(?:rah[aei]|rha|rhi|ke\s+aaya|ke\s+aya)\b", re.IGNORECASE),
    re.compile(r"\b(?:playing|watching)\s+(cricket|football|badminton|volleyball|chess|tennis|bgmi|pubg|freefire|valorant|match|movie|anime|series)\b", re.IGNORECASE),
    re.compile(r"\b(?:gym|workout|running|coaching|tuition|office|duty|shop|dukan|school|college)\s+(?:ja|jaa|mein|me|se)\s*(?:rah[aei]|rha|rhi|hu|hoon|aaya|aya)\b", re.IGNORECASE),
    re.compile(r"\b(bukhar|fever|sardi|zukham|khasi|khansi|sir\s+dard|pet\s+dard|tabiyat\s+kharab)\s*(?:hai|ho\s+gaya|aa\s+gaya|lag\s+gaya)?\b", re.IGNORECASE),
]

_FACT_NOISE_RE = re.compile(
    r"\b(?:anything|nothing|kuch\s*bhi|chill|chil|timepass|wavefunction|hamiltonian|"
    r"probability|quantum|hermitian|eigen|tameez|bakwas|pagal|sorry|thanks|ok|hmm)\b",
    re.IGNORECASE,
)

_OPT_OUT_PAUSE_RE = re.compile(
    r"\b(baat\s+karne\s+ka\s+man\s+n[ahi]+|baat\s+n[ahi]+\s+karni|mat\s+karo\s+(?:msg|message)|"
    r"disturb\s+mat\s+karo|akela\s+chhod|leave\s+me\s+alone|stop\s+texting|bore\s+mat\s+karo)\b",
    re.IGNORECASE,
)

_PET_NAME_RE = re.compile(
    r"\b(?:anshika|cutie|bestie|pagli|jaan|sweetheart|madam|ji|dost)\b",
    re.IGNORECASE,
)


_EVENT_DAY_OFFSET_RE = re.compile(
    r"\b(?:(aaj|today)|(kal|tomorrow)|(parso|day\s+after\s+tomorrow))\b",
    re.IGNORECASE,
)
_EVENT_KIND_PATTERNS = (
    ("exam", re.compile(r"\b(?:exam|paper|test|viva|practical)\b", re.IGNORECASE)),
    ("interview", re.compile(r"\b(?:interview|placement)\b", re.IGNORECASE)),
    ("birthday", re.compile(r"\b(?:birthday|bday|b'day|janamdin)\b", re.IGNORECASE)),
    ("trip", re.compile(r"\b(?:trip|travel|train|flight|journey|tour|shimla|manali|goa|kedarnath)\b", re.IGNORECASE)),
)
_IST_TIMEZONE = timezone(timedelta(hours=5, minutes=30))


def _extract_scheduled_events(text: str, *, now_ts: Optional[float] = None) -> List[Dict[str, Any]]:
    """Extract dated upcoming personal events ('kal mera exam', 'parso birthday') in IST YYYY-MM-DD."""
    if not text or len(text.strip()) < 4:
        return []
    m_day = _EVENT_DAY_OFFSET_RE.search(text)
    if not m_day:
        return []
    # Ignore past-tense retrospectives like 'kal exam diya tha'
    if re.search(r"\b(?:tha|thi|the|hua\s+tha|diya\s+tha|gaya\s+tha|gayi\s+thi|was|went)\b", text.lower()):
        return []
    matched_kind = ""
    for kname, krx in _EVENT_KIND_PATTERNS:
        if krx.search(text):
            matched_kind = kname
            break
    if not matched_kind:
        return []
    offset_days = 2 if m_day.group(3) else (1 if m_day.group(2) else 0)
    ref_dt = datetime.fromtimestamp(float(now_ts if now_ts is not None else time.time()), _IST_TIMEZONE)
    target_date = (ref_dt + timedelta(days=offset_days)).strftime("%Y-%m-%d")
    snippet = " ".join(text.strip().split())[:72]
    return [{"type": matched_kind, "target_date": target_date, "snippet": snippet, "wished": False}]


def _extract_user_facts(text: str) -> List[str]:
    """Extract concise personal user facts from DM messages while filtering out filler/spam noise."""
    if not text or len(text.strip()) < 4 or len(text.strip()) > 260:
        return []
    if _FACT_NOISE_RE.search(text) and len(text.split()) >= 8:
        return []
    found: List[str] = []
    for rx in _FACT_PATTERNS:
        m = rx.search(text)
        if m:
            snippet = " ".join(m.group(0).split())[:52].strip(" ,.-:;")
            if not snippet or len(snippet.split()) > 6:
                continue
            if _FACT_NOISE_RE.search(snippet):
                continue
            if snippet.lower() not in {f.lower() for f in found}:
                found.append(snippet)
    return found[:3]


def _detect_user_mood(text: str) -> Optional[str]:
    low = (text or "").lower()
    if re.search(r"\b(dil\s+toot|breakup|dhokha|heartbroken|ro\s+raha|ro\s+rahi|rona\s+aa)\b", low):
        return "heartbroken/hurt"
    if re.search(r"\b(sad|udaas|depressed|mood\s+kharab|thak\s+gaya|thak\s+gayi|akela|hurt|low|haara|kuch\s+acha\s+nhi)\b", low):
        return "low/sad"
    if re.search(r"\b(tension|stress|dar|scared|nervous|pareshan|problem|anxious|mushkil)\b", low):
        return "stressed"
    if re.search(r"\b(gussa|angry|irritate|dimag\s+kharab|bakwas|fake|bakwaas|nikal|chal\s+bhag|ghatiya|nude|chut|bsdk|madarchod|randi)\b", low):
        return "annoyed"
    if re.search(r"\b(bore|boring|timepass|sust|neend)\b", low):
        return "bored/tired"
    if re.search(r"\b(sharma|cute|pyari|pyari|dil\s+se|aww+|crush|pasand\s+ho)\b", low):
        return "warm/shy"
    if re.search(r"\b(haha|hehe|lol|khush|happy|maza|excited|badiya|jeeta|select\s+ho|proud|party)\b", low):
        return "playful/happy"
    return None


def _detect_chat_vibe(text: str) -> Optional[str]:
    low = (text or "").lower()
    if re.search(r"\b(gussa|bakwas|nude|ghatiya|limit|tameez|bsdk|chutiya)\b", low):
        return "guarded/strict"
    if re.search(r"\b(sad|udaas|breakup|tension|depressed|rona|hurt|fail)\b", low):
        return "empathetic/caring"
    if re.search(r"\b(haha|hehe|lol|mazak|funny|pagal)\b|😂", low):
        return "playful/teasing"
    if re.search(r"\b(exam|interview|job|career|help|problem|tension)\b", low):
        return "serious/supportive"
    if re.search(r"\b(aww|sweet|cute|dost|bestie|yaar)\b", low):
        return "warm/friendly"
    return None


from nexichat.database.vivid_helpers import (
    _FILLER_LINE_RE,
    _default_vivid_memory,
    _has_due_scheduled_event,
    distill_user_diary_summary,
    get_relationship_stage,
    pick_caring_followup_message,
)


def _apply_vivid_turn_mutation(
    mem: Dict[str, Any],
    role: str,
    text: str,
    *,
    user_name: str = "",
    username: str = "",
    is_group: bool = False,
    now: float = 0.0,
) -> None:
    if user_name and mem.get("name") in ["", "Friend", "None"]:
        mem["name"] = user_name
    if username and not mem.get("username"):
        mem["username"] = username

    mem["interactions"] = mem.get("interactions", 0) + 1
    mem["last_seen"] = now

    if role == "user":
        text_lower = text.lower()
        current_topics = list(dict.fromkeys(mem.get("topics", [])))
        for topic, keywords in TOPIC_KEYWORDS.items():
            if any(re.search(rf"\b{re.escape(kw)}\b", text_lower) for kw in keywords):
                if topic not in current_topics:
                    current_topics.append(topic)
        mem["topics"] = current_topics[-12:]
        try:
            from nexichat.ai.human_realism import detect_user_gender
            _ug = detect_user_gender(text, user_name=user_name or mem.get("name") or "", existing_gender=mem.get("gender"))
            if _ug:
                mem["gender"] = _ug
        except Exception:
            pass
        new_facts = _extract_user_facts(text)
        if new_facts:
            existing_facts = list(dict.fromkeys([*(mem.get("facts") or []), *new_facts]))
            mem["facts"] = existing_facts[-16:]
        new_events = _extract_scheduled_events(text, now_ts=now)
        if new_events:
            cur_evts = list(mem.get("scheduled_events") or [])
            for ne in new_events:
                if not any(
                    isinstance(ce, dict)
                    and ce.get("type") == ne["type"]
                    and ce.get("target_date") == ne["target_date"]
                    for ce in cur_evts
                ):
                    cur_evts.append(ne)
            mem["scheduled_events"] = cur_evts[-5:]
        pet_hits = [p.lower() for p in _PET_NAME_RE.findall(text)]
        if pet_hits:
            mem["call_names"] = list(dict.fromkeys([*(mem.get("call_names") or []), *pet_hits]))[-5:]
        detected_mood = _detect_user_mood(text)
        if detected_mood:
            mem["mood"] = detected_mood
            arc = list(mem.get("mood_arc") or [])
            if not arc or arc[-1] != detected_mood:
                arc.append(detected_mood)
            mem["mood_arc"] = arc[-3:]
        vibe = _detect_chat_vibe(text)
        if vibe:
            mem["chat_vibe"] = vibe
        t_clean = text.strip()
        if _OPT_OUT_PAUSE_RE.search(t_clean):
            mem["paused_until"] = now + 172800.0
            mem["engagement_score"] = max(-5, int(mem.get("engagement_score", 0)) - 1)
        elif mem.get("paused_until") and float(mem.get("paused_until") or 0.0) > 0:
            if not _FILLER_LINE_RE.match(t_clean) and len(t_clean.split()) >= 2:
                mem["paused_until"] = 0.0
        cur_angry_until = float(mem.get("angry_until", 0.0) or 0.0)
        if cur_angry_until > 0.0 and now >= cur_angry_until:
            mem["angry_until"] = 0.0
            cur_angry_until = 0.0
            mem["anger_strikes"] = max(0, int(mem.get("anger_strikes", 0) or 0) - 1)
        if _NEG_FEEDBACK_RE.search(t_clean):
            mem["engagement_score"] = max(-10, int(mem.get("engagement_score", 0)) - 1)
        elif cur_angry_until <= now and not _FILLER_LINE_RE.match(t_clean) and len(t_clean.split()) >= 3:
            mem["engagement_score"] = min(50, int(mem.get("engagement_score", 0)) + 1)
        if len(t_clean.split()) >= 4 and not _FILLER_LINE_RE.match(t_clean):
            snippet_clean = " ".join(t_clean.split())[:140]
            mem["last_summary"] = snippet_clean
            if is_group:
                gn = list(mem.get("group_notes") or [])
                note = snippet_clean[:85]
                if note not in gn:
                    gn.append(note)
                mem["group_notes"] = gn[-3:]
        sp = mem.get("style_pref")
        if not isinstance(sp, dict):
            sp = {"lang": "hinglish", "len": "short", "eng_cnt": 0, "hi_cnt": 0, "hg_cnt": 0}
        if re.search(r"[\u0900-\u097F]", t_clean):
            sp["hi_cnt"] = int(sp.get("hi_cnt", 0)) + 1
        elif len(t_clean.split()) >= 2 and all(w.isascii() for w in t_clean.split()) and any(
            w.lower() in {"what", "how", "why", "the", "you", "are", "im", "bored", "just", "nm", "hey", "really", "actually"}
            for w in re.findall(r"\b[a-z]+\b", t_clean.lower())
        ) and not any(w.lower() in {"hai", "kya", "ho", "kar", "rhi", "raha", "nhi", "ap", "tum", "mera"} for w in re.findall(r"\b[a-z]+\b", t_clean.lower())):
            sp["eng_cnt"] = int(sp.get("eng_cnt", 0)) + 1
        else:
            sp["hg_cnt"] = int(sp.get("hg_cnt", 0)) + 1
        counts = {"english": sp["eng_cnt"], "hindi": sp["hi_cnt"], "hinglish": sp["hg_cnt"]}
        sp["lang"] = max(counts, key=lambda k: counts[k])
        sp["len"] = "short" if len(t_clean.split()) <= 7 else "expressive"
        mem["style_pref"] = sp

    dialogue = list(mem.get("dialogue", []))
    dialogue.append({"role": role, "text": text.strip()[:160], "time": now})
    mem["dialogue"] = dialogue[-12:]
    mem["relationship_stage"] = get_relationship_stage(mem)
    diary = distill_user_diary_summary(mem, mem["dialogue"])
    if diary:
        mem["diary_card"] = diary


async def _load_or_init_vivid_memory(user_id: int, user_name: str, username: str, bot_id: Optional[Any], now: float) -> Tuple[Any, Dict[str, Any]]:
    ckey = _scoped_key(user_id, bot_id)
    mem = _user_vivid_memory.get(ckey)
    db_read_failed = False
    if not mem:
        try:
            for vm_col in _iter_user_shard_read_cols("user_vivid_memory", user_vivid_memory_db, user_id):
                doc = await asyncio.wait_for(vm_col.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
                if doc:
                    mem = doc
                    break
        except Exception as e:
            db_read_failed = True
            logger.warning(f"Vivid memory DB read failed for user {user_id}; skipping overwrite: {e}")
    if not mem:
        mem = _default_vivid_memory(user_id, user_name, username, now)
        if db_read_failed:
            mem["_db_read_error"] = True
    return ckey, mem


async def _persist_vivid_memory(ckey: Any, user_id: int, bot_id: Optional[Any], mem: Dict[str, Any], now: float) -> None:
    if mem.get("_db_read_error"):
        # N4-10: Never overwrite persisted vivid memory with a blank default after a DB read error.
        return
    from nexichat.storage_engine.mongo_concurrency import (
        get_forget_tombstone_ts_async,
        merge_vivid_docs,
        normalize_bot_id,
        occ_update_doc_async,
        user_write_lock,
    )
    fts = await get_forget_tombstone_ts_async(int(user_id), bot_id=bot_id)
    if fts > 0.0 and float(now) <= fts:
        _user_vivid_memory.pop(ckey, None)
        return
    _user_vivid_memory[ckey] = mem
    if len(_user_vivid_memory) > 400:
        try:
            oldest_k = next(iter(_user_vivid_memory))
            _user_vivid_memory.pop(oldest_k, None)
        except Exception:
            pass
    try:
        from nexichat.database.telegram_db import mark_timeline_bucket_dirty
        mark_timeline_bucket_dirty(timeline_bucket_id("dm", user_id=int(user_id)))
    except Exception:
        pass
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        sidx = mongo_shard_router.shard_index_for_user(int(user_id))
        vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, user_id, is_write=True)
        nbid = normalize_bot_id(bot_id)
        local_payload = {
            "user_id": int(user_id),
            "bot_id": nbid,
            "name": mem.get("name"),
            "username": mem.get("username"),
            "created_at": mem.get("created_at") or now,
            "interactions": mem.get("interactions"),
            "last_seen": mem.get("last_seen"),
            "topics": mem.get("topics", []),
            "facts": mem.get("facts", []),
            "group_notes": mem.get("group_notes", []),
            "last_group_chat": mem.get("last_group_chat"),
            "call_names": mem.get("call_names", []),
            "mood": mem.get("mood", "normal"),
            "mood_arc": mem.get("mood_arc", ["normal"]),
            "chat_vibe": mem.get("chat_vibe", "warm/friendly"),
            "engagement_score": mem.get("engagement_score", 0),
            "paused_until": float(mem.get("paused_until", 0.0) or 0.0),
            "angry_until": float(mem.get("angry_until", 0.0) or 0.0),
            "anger_strikes": int(mem.get("anger_strikes", 0) or 0),
            "anger_reason": str(mem.get("anger_reason") or ""),
            "relationship_stage": mem.get("relationship_stage", "new"),
            "style_pref": mem.get("style_pref") or {"lang": "hinglish", "len": "short"},
            "ai_life_notes": mem.get("ai_life_notes", []),
            "last_distilled_turns": mem.get("last_distilled_turns", 0),
            "diary_card": mem.get("diary_card", ""),
            "last_summary": mem.get("last_summary", ""),
            "scheduled_events": mem.get("scheduled_events", []),
            "dialogue": mem.get("dialogue", []),
        }
        async with user_write_lock(bot_id, int(user_id)):
            ok, updated = await occ_update_doc_async(
                vm_col,
                _scoped_filter("user_id", int(user_id), bot_id),
                build_merged_fn=lambda rem: merge_vivid_docs(rem, local_payload, forget_ts=fts),
                user_id=int(user_id),
                bot_id=bot_id,
                write_ts=now,
                shard_idx=sidx,
                coll_name="user_vivid_memory",
            )
            if ok and isinstance(updated, dict):
                _user_vivid_memory[ckey] = updated
    except Exception:
        pass


async def update_vivid_user_memory(
    user_id: int,
    role: str,
    text: str,
    user_name: str = "",
    username: str = "",
    bot_id: Optional[Any] = None,
    *,
    is_group: bool = False,
) -> Dict[str, Any]:
    """
    Store vivid, personalized interaction context in RAM and MongoDB.
    Tracks relationship stage, cross-chat group notes, diary card, facts, mood, vibe, and call-names.
    """
    if not user_id or not text:
        return {}
    now = time.time()
    ckey, mem = await _load_or_init_vivid_memory(user_id, user_name, username, bot_id, now)
    _apply_vivid_turn_mutation(mem, role, text, user_name=user_name, username=username, is_group=is_group, now=now)
    await _persist_vivid_memory(ckey, user_id, bot_id, mem, now)
    return mem


async def record_user_anger_strike(
    user_id: int,
    bot_id: Optional[Any] = None,
    *,
    reason: str = "rude",
    severity: int = 1,
    user_name: str = "",
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Record disrespectful/abusive/creepy behavior so Anshika stays genuinely offended instead of
    forgetting on the very next message (30m -> 2h -> 6h cooldown + relationship drop).
    """
    if not user_id:
        return {}
    now = float(now_ts if now_ts is not None else time.time())
    ckey, mem = await _load_or_init_vivid_memory(user_id, user_name, "", bot_id, now)
    sev = max(1, min(3, int(severity)))
    strikes = min(10, int(mem.get("anger_strikes", 0) or 0) + sev)
    duration = 1800.0 if strikes <= 1 else (7200.0 if strikes <= 3 else 21600.0)
    mem["anger_strikes"] = strikes
    mem["angry_until"] = max(float(mem.get("angry_until", 0.0) or 0.0), now + duration)
    mem["anger_reason"] = str(reason or "rude")[:32]
    mem["engagement_score"] = max(-10, int(mem.get("engagement_score", 0) or 0) - (3 * sev))
    mem["mood"] = "angry"
    arc = list(mem.get("mood_arc") or [])
    if not arc or arc[-1] != "angry":
        arc.append("angry")
    mem["mood_arc"] = arc[-3:]
    mem["chat_vibe"] = "guarded/strict"
    mem["relationship_stage"] = get_relationship_stage(mem)
    mem["last_seen"] = now
    await _persist_vivid_memory(ckey, user_id, bot_id, mem, now)
    return mem


async def soften_user_anger_on_apology(
    user_id: int,
    bot_id: Optional[Any] = None,
    *,
    now_ts: Optional[float] = None,
) -> Tuple[bool, int]:
    """
    Handle sincere apology from an offended user:
    - Mild first offense: forgives cautiously with final warning (returns True, 0).
    - Heavy/repeated offense: reduces anger slowly instead of instantly melting (returns False, remaining).
    """
    if not user_id:
        return (True, 0)
    now = float(now_ts if now_ts is not None else time.time())
    ckey, mem = await _load_or_init_vivid_memory(user_id, "", "", bot_id, now)
    strikes = int(mem.get("anger_strikes", 0) or 0)
    if strikes <= 1:
        mem["angry_until"] = 0.0
        mem["anger_strikes"] = 0
        mem["anger_reason"] = ""
        mem["mood"] = "guarded"
        mem["chat_vibe"] = "guarded/strict"
        mem["engagement_score"] = max(-3, int(mem.get("engagement_score", 0) or 0) + 1)
        await _persist_vivid_memory(ckey, user_id, bot_id, mem, now)
        return (True, 0)
    remaining = max(1, strikes - 1)
    mem["anger_strikes"] = remaining
    mem["angry_until"] = max(float(mem.get("angry_until", 0.0) or 0.0), now + 900.0) if remaining >= 2 else (now + 600.0)
    mem["mood"] = "annoyed"
    await _persist_vivid_memory(ckey, user_id, bot_id, mem, now)
    return (False, remaining)


async def update_vivid_user_exchange(
    user_id: int,
    user_text: str,
    reply_text: str,
    user_name: str = "",
    username: str = "",
    bot_id: Optional[Any] = None,
    *,
    is_group: bool = False,
) -> Dict[str, Any]:
    """Update both user and bot turns into vivid memory with a single MongoDB write."""
    if not user_id or not user_text:
        return {}
    now = time.time()
    ckey, mem = await _load_or_init_vivid_memory(user_id, user_name, username, bot_id, now)
    _apply_vivid_turn_mutation(mem, "user", user_text, user_name=user_name, username=username, is_group=is_group, now=now)
    if reply_text:
        _apply_vivid_turn_mutation(mem, "anshika", reply_text, is_group=is_group, now=now + 0.001)
    await _persist_vivid_memory(ckey, user_id, bot_id, mem, now)
    return mem


async def save_ai_life_note(
    user_id: int,
    life_note: str,
    *,
    bot_id: Optional[Any] = None,
) -> None:
    """Persist an AI-distilled personal story / inside-joke note into user memory & Diary Card."""
    if not user_id or not life_note or len(life_note.strip()) < 4:
        return
    clean_n = " ".join(life_note.strip().split())[:120]
    ckey = _scoped_key(user_id, bot_id)
    mem = _user_vivid_memory.get(ckey) or await get_vivid_user_memory(user_id, bot_id=bot_id)
    if not mem:
        return
    notes = list(mem.get("ai_life_notes") or [])
    if clean_n not in notes:
        notes.append(clean_n)
    mem["ai_life_notes"] = notes[-5:]
    mem["last_distilled_turns"] = int(mem.get("interactions", 0))
    facts = list(dict.fromkeys([*(mem.get("facts") or []), clean_n]))[-8:]
    mem["facts"] = facts
    mem["diary_card"] = distill_user_diary_summary(mem)
    _user_vivid_memory[ckey] = mem
    try:
        vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, user_id)
        await asyncio.wait_for(vm_col.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": {
                "ai_life_notes": mem["ai_life_notes"],
                "facts": facts,
                "diary_card": mem["diary_card"],
                "last_distilled_turns": mem["last_distilled_turns"],
            }},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass


async def get_vivid_user_memory(
    user_id: int,
    bot_id: Optional[Any] = None,
    *,
    client: Optional[Any] = None,
) -> Dict[str, Any]:
    """Retrieve vivid personalized memory strictly: #3 Koyeb RAM miss -> #1 Telegram Hash Bucket -> #2 MongoDB."""
    global _user_vivid_memory
    if not user_id:
        return {}
    now = time.time()
    uid_int = int(user_id)
    ckey = _scoped_key(uid_int, bot_id)
    cd_key = _scoped_key(uid_int, bot_id)

    forget_ts = await get_dm_forget_ts(uid_int, bot_id=bot_id)

    def _is_suppressed_by_forget(rec: Dict[str, Any]) -> bool:
        if forget_ts <= 0.0:
            return False
        rec_ts = max(
            float(rec.get("last_seen", 0.0) or 0.0),
            float(rec.get("updated_at", 0.0) or 0.0),
            float(rec.get("created_at", 0.0) or 0.0),
            float(rec.get("ts", 0.0) or 0.0),
        )
        return rec_ts <= forget_ts

    if ckey in _user_vivid_memory:
        cached_vivid = _user_vivid_memory[ckey]
        if not _is_suppressed_by_forget(cached_vivid):
            return cached_vivid
        _user_vivid_memory.pop(ckey, None)

    # 1st Priority: Telegram Hash Bucket
    if client is not None and (now - _BUCKET_FETCH_COOLDOWN.get(cd_key, 0.0)) >= 60.0:
        _BUCKET_FETCH_COOLDOWN[cd_key] = now
        if len(_BUCKET_FETCH_COOLDOWN) > 1000:
            _BUCKET_FETCH_COOLDOWN.clear()
        try:
            from nexichat.database.telegram_db import fetch_user_from_bucket_telegram
            recalled_mem = await fetch_user_from_bucket_telegram(uid_int, client=client, bot_id=bot_id)
            if recalled_mem and not _is_suppressed_by_forget(recalled_mem):
                _user_vivid_memory[ckey] = recalled_mem
                return recalled_mem
        except Exception:
            pass

    # 2nd Priority: MongoDB Atlas fallback (sharded per user_id % N + primary fallback)
    try:
        for vm_col in _iter_user_shard_read_cols("user_vivid_memory", user_vivid_memory_db, user_id):
            doc = await asyncio.wait_for(vm_col.find_one(_scoped_filter("user_id", user_id, bot_id)), timeout=6.0)
            if doc and not _is_suppressed_by_forget(doc):
                _user_vivid_memory[ckey] = doc
                return doc
    except Exception:
        pass
    return {}


async def set_business_connection(
    connection_id: str,
    user_id: int,
    *,
    is_enabled: bool = True,
    can_reply: bool = True,
    bot_id: Optional[Any] = None,
) -> None:
    """Persist Telegram Business ('Chat Automation / Secretary Mode') connection state (N4-37: bot-scoped)."""
    if not connection_id:
        return
    now = time.time()
    cid = str(connection_id)
    rec = {
        "connection_id": cid,
        "user_id": int(user_id or 0),
        "is_enabled": bool(is_enabled),
        "can_reply": bool(can_reply),
        "bot_id": bot_id,
        "updated_at": now,
        "_cached_at": now,
    }
    bkey = _scoped_key(cid, bot_id)
    _business_connections[bkey] = rec
    # Invalidate any legacy unscoped entry for the same bot_id
    legacy = _business_connections.get(cid)
    if bot_id is not None and isinstance(legacy, dict) and legacy.get("bot_id") == bot_id:
        _business_connections.pop(cid, None)
    try:
        flt: Dict[str, Any] = {"setting": "business_connection", "connection_id": cid}
        if bot_id is not None:
            flt["bot_id"] = bot_id
        else:
            flt["bot_id"] = None
        await asyncio.wait_for(chatbot_status_db.update_one(
            flt,
            {"$set": {k: v for k, v in rec.items() if k != "_cached_at"}},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass


_BIZ_CACHE_TTL_SEC = 300.0


async def get_business_connection(connection_id: str, *, bot_id: Optional[Any] = None) -> Optional[Dict[str, Any]]:
    """Fetch stored Telegram Business connection permissions for incoming Secretary Mode messages (N4-37: bot-scoped TTL)."""
    if not connection_id:
        return None
    now = time.time()
    cid = str(connection_id)
    bkey = _scoped_key(cid, bot_id)
    cached = _business_connections.get(bkey)
    if cached is None and bot_id is not None:
        # Backward compatibility for legacy unscoped cache entries ONLY when bot_id strictly matches (never None)
        legacy = _business_connections.get(cid)
        if isinstance(legacy, dict) and legacy.get("bot_id") == bot_id:
            cached = legacy
    def _biz_scope_matches(doc_obj: Dict[str, Any]) -> bool:
        doc_bid = doc_obj.get("bot_id")
        if bot_id is None:
            return doc_bid in (None, 0, "0", "main", "")
        return doc_bid == bot_id

    if isinstance(cached, dict):
        if "_cached_at" not in cached and "updated_at" not in cached:
            cached["_cached_at"] = now
        if (now - float(cached.get("_cached_at", cached.get("updated_at", 0.0)) or 0.0)) < _BIZ_CACHE_TTL_SEC:
            if not _biz_scope_matches(cached):
                return None
            return cached
    try:
        flt: Dict[str, Any] = {"setting": "business_connection", "connection_id": cid}
        if bot_id is not None:
            flt["bot_id"] = bot_id
        else:
            flt["$or"] = [
                {"bot_id": {"$exists": False}},
                {"bot_id": None},
                {"bot_id": 0},
                {"bot_id": "0"},
                {"bot_id": "main"},
            ]
        doc = await asyncio.wait_for(chatbot_status_db.find_one(flt), timeout=6.0)
        if isinstance(doc, dict):
            if not _biz_scope_matches(doc):
                return None
            doc_copy = dict(doc)
            doc_copy["_cached_at"] = now
            _business_connections[bkey] = doc_copy
            return doc_copy
    except Exception:
        pass
    return None


async def set_secretary_mode(
    owner_user_id: int,
    mode: str = "anshika",
    custom_prompt: str = "",
    *,
    bot_id: Optional[Any] = None,
) -> Dict[str, Any]:
    """Configure Telegram Business Secretary Mode persona ('anshika', 'assistant', or 'custom')."""
    norm_mode = str(mode or "anshika").strip().lower()
    if norm_mode not in ("anshika", "assistant", "custom"):
        norm_mode = "anshika"
    clean_custom = " ".join(str(custom_prompt or "").split())[:280]
    if clean_custom and norm_mode == "anshika":
        norm_mode = "custom"
    rec = {
        "setting": "secretary_mode",
        "owner_user_id": int(owner_user_id or 0),
        "bot_id": bot_id,
        "mode": norm_mode,
        "custom_prompt": clean_custom,
        "updated_at": time.time(),
    }
    skey = _scoped_key(int(owner_user_id or 0), bot_id)
    _secretary_modes[skey] = rec
    try:
        await asyncio.wait_for(chatbot_status_db.update_one(
            {"setting": "secretary_mode", **_scoped_filter("owner_user_id", int(owner_user_id or 0), bot_id)},
            {"$set": rec},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass
    return rec


async def get_secretary_mode(owner_user_id: int, *, bot_id: Optional[Any] = None) -> Dict[str, Any]:
    """Fetch Secretary Mode configuration (RAM -> MongoDB -> default 'anshika')."""
    if not owner_user_id:
        return {"mode": "anshika", "custom_prompt": ""}
    now = time.time()
    skey = _scoped_key(int(owner_user_id), bot_id)
    cached = _secretary_modes.get(skey)
    if isinstance(cached, dict):
        if "_cached_at" not in cached and "updated_at" not in cached:
            cached["_cached_at"] = now
        if (now - float(cached.get("_cached_at", cached.get("updated_at", 0.0)) or 0.0)) < _BIZ_CACHE_TTL_SEC:
            return cached
    try:
        doc = await asyncio.wait_for(chatbot_status_db.find_one(
            {"setting": "secretary_mode", **_scoped_filter("owner_user_id", int(owner_user_id), bot_id)}
        ), timeout=6.0)
        if isinstance(doc, dict):
            doc_copy = dict(doc)
            doc_copy["_cached_at"] = now
            _secretary_modes[skey] = doc_copy
            return doc_copy
    except Exception:
        pass
    return {"mode": "anshika", "custom_prompt": ""}


def build_secretary_instruction(sec_cfg: Optional[Dict[str, Any]], owner_name: str = "") -> str:
    """Return compact system prompt override when replying inside Telegram Business Secretary Mode."""
    cfg = sec_cfg or {}
    mode = str(cfg.get("mode") or "anshika").strip().lower()
    custom = str(cfg.get("custom_prompt") or "").strip()
    owner_lbl = owner_name.strip() if owner_name and owner_name.strip().lower() != "friend" else "account owner"
    if mode == "custom" and custom:
        return (
            f"[Telegram Business Secretary Mode (CUSTOM): Replying in {owner_lbl}'s DMs. "
            f"Follow this instruction strictly while keeping replies short & natural: {custom}]"
        )
    if mode == "assistant":
        return (
            f"[Telegram Business Secretary Mode (ASSISTANT): Replying on behalf of {owner_lbl} who may be busy right now. "
            f"Be warm, polite, crisp (1-2 short Hinglish/English lines), take short messages/notes for {owner_lbl}, and don't flirt or overshare.]"
        )
    return ""


def get_due_event_followup_hint(
    mem: Optional[Dict[str, Any]],
    *,
    now_ts: Optional[float] = None,
    mark_asked: bool = False,
) -> Optional[str]:
    """Check if user had an exam/interview/birthday/trip today or yesterday and build one natural follow-up cue."""
    if not isinstance(mem, dict):
        return None
    now_val = float(now_ts if now_ts is not None else time.time())
    ref_dt = datetime.fromtimestamp(now_val, _IST_TIMEZONE)
    today_s = ref_dt.strftime("%Y-%m-%d")
    yesterday_s = (ref_dt - timedelta(days=1)).strftime("%Y-%m-%d")
    for evt in (mem.get("scheduled_events") or []):
        if not isinstance(evt, dict) or evt.get("asked_followup"):
            continue
        tdate = str(evt.get("target_date") or "")
        if tdate not in (today_s, yesterday_s):
            continue
        etype = str(evt.get("type") or "plan")
        when_lbl = "aaj" if tdate == today_s else "kal"
        if mark_asked:
            evt["asked_followup"] = True
        if etype == "birthday":
            return f"arey {when_lbl} birthday tha na apka || kaisa celebrate kiya"
        if etype == "interview":
            return f"arey {when_lbl} apka interview tha na || kaisa gaya"
        if etype == "trip":
            return f"arey {when_lbl} trip ka plan tha na apka || kahan tak pahuche"
        return f"arey {when_lbl} apka {etype} tha na || kaisa raha"
    return None


async def build_14d_memory_analysis(
    user_id: int = 0,
    current_query: str = "",
    *,
    chat_id: Optional[int] = None,
    include_dm_secrets: bool = True,
    bot_id: Optional[Any] = None,
    client: Optional[Any] = None,
    hydrate_if_empty: Optional[bool] = None,
) -> Dict[str, Any]:
    """
    Analyze 14 days of DM + Group history cleanly without token bloat:
    1. Hydrates #TIMELINE_BUCKET_0..9 from Telegram DB Channel on cold cache if requested or client supplied.
    2. Produces a compact 14-day Digest Line (<= 240 chars) & structured daily digests.
    3. Retrieves top matching historical flashbacks across the 14-day archive
       (strictly enforcing DM secret isolation when include_dm_secrets=False).
    """
    should_hydrate = bool(client) if hydrate_if_empty is None else bool(hydrate_if_empty)
    if should_hydrate and (user_id or chat_id):
        try:
            await ensure_14d_timeline_hydrated_from_telegram(
                user_id=user_id,
                chat_id=chat_id,
                include_dm=include_dm_secrets,
                bot_id=bot_id,
                client=client,
            )
        except Exception:
            pass

    cid_int = int(chat_id or 0)
    uid_int = int(user_id or 0)
    digests = get_cold_14d_digests(
        user_id=uid_int,
        chat_id=cid_int,
        include_dm=include_dm_secrets,
        bot_id=bot_id,
        max_days=14,
    )

    digest_parts: List[str] = []
    for d in digests[:14]:
        kw = str(d.get("keywords") or "").replace(",", ", ")
        hl = str(d.get("highlights") or "")
        tag = f"[{d['day_key'][5:]} {'GRP' if d['scope'] == 'group' else 'DM'}]"
        body = kw or hl[:45]
        if body:
            digest_parts.append(f"{tag} {body[:46]}")
    digest_line = "; ".join(digest_parts)[:560]

    full_summary = get_cold_timeline_user_summary(
        user_id=uid_int,
        chat_id=cid_int,
        include_dm=include_dm_secrets,
        bot_id=bot_id,
        scan_limit=800,
    )
    deep_brief = get_deep_chat_history_brief(
        user_id=uid_int,
        chat_id=cid_int,
        include_dm=include_dm_secrets,
        bot_id=bot_id,
        scan_limit=800,
    )

    _TIME_RECALL_NOISE = frozenset({
        "kal", "parso", "pichle", "hafte", "hafta", "last", "week", "two", "pehle",
        "baat", "hui", "huyi", "bataya", "tha", "thi", "yaad", "bhool", "gayi",
        "baare", "bare", "din", "days", "ago", "earlier", "kuch", "batao",
    })
    q_norm = normalize_hinglish((current_query or "").strip().lower())
    q_tokens = {
        w for w in q_norm.split()
        if (len(w) >= 3 or w in ("ex", "gf", "bf")) and w not in _OFFLINE_STOPWORDS and w not in _TIME_RECALL_NOISE
    }

    broad_past_q = bool(re.search(
        r"\b(kal|parso|pichle\s+hafte|last\s+week|two\s+week|2\s+week|do\s+hafte|pehle\s+kya|kya\s+baat\s+hui|kya\s+bataya\s+tha|yaad\s+hai|bhool\s+gayi)\b",
        q_norm,
    ))
    want_older_min_age = 43200.0 if re.search(r"\b(kal|parso|pichle\s+hafte|last\s+week|2\s+week|do\s+hafte)\b", q_norm) else 0.0
    flashbacks = (
        search_cold_timeline_flashbacks(
            q_tokens,
            user_id=uid_int,
            chat_id=cid_int,
            include_dm=include_dm_secrets,
            bot_id=bot_id,
            min_age_sec=0.0,
            limit=6,
        )
        if q_tokens
        else []
    )
    if not flashbacks and broad_past_q:
        flashbacks = search_cold_timeline_flashbacks(
            set(),
            user_id=uid_int,
            chat_id=cid_int,
            include_dm=include_dm_secrets,
            bot_id=bot_id,
            min_age_sec=want_older_min_age,
            limit=4,
        )
        if not flashbacks and want_older_min_age > 0.0:
            flashbacks = search_cold_timeline_flashbacks(
                set(),
                user_id=uid_int,
                chat_id=cid_int,
                include_dm=include_dm_secrets,
                bot_id=bot_id,
                min_age_sec=0.0,
                limit=4,
            )

    fb_snippets: List[str] = []
    for fb in flashbacks[:5]:
        loc = f"Grp '{fb['chat_title'][:16]}'" if fb.get("scope") == "group" and fb.get("chat_title") else ("Group" if fb.get("scope") == "group" else "DM")
        who = fb.get("sender_name") or ("User" if fb.get("role") == "user" else "Anshika")
        txt = str(fb.get("text") or "")[:95]
        fb_snippets.append(f"[{fb.get('age_label', 'earlier')} {loc} - {who}]: {txt}")

    return {
        "digests": digests,
        "digest_line": digest_line,
        "flashbacks": flashbacks,
        "flashback_line": " || ".join(fb_snippets)[:520],
        "full_summary": full_summary,
        "deep_brief": deep_brief,
    }


_PRIVATE_SECRET_LINE_RE = re.compile(
    r"(?i)\b(password|otp|pin\s+code|bank|upi|aadhaar|pan\s+card|address|ghar\s+ka\s+pata|phone\s+number|mobile\s+number|secret|kisi\s+ko\s+mat\s+batana|kisiko\s+mat\s+batana|private\s+baat|kiss|nude|sex)\b|\b\d{10,12}\b"
)


def _format_relative_ago(ts: float) -> str:
    if not ts or ts <= 0:
        return "recently"
    diff = max(1, int(time.time() - ts))
    if diff < 120:
        return "just now"
    if diff < 7200:
        return f"~{diff // 60}m ago"
    if diff < 172800:
        return f"~{diff // 3600}h ago"
    return f"~{diff // 86400}d ago"


def build_cross_chat_bridge_context(
    user_id: int,
    user_name: str = "Friend",
    *,
    include_dm_secrets: bool = True,
    bot_id: Optional[Any] = None,
    mem: Optional[Dict[str, Any]] = None,
    rel_stage: str = "new",
) -> str:
    """
    Bidirectional Group <-> DM Recognition & Continuity Bridge:
    - When in DM (include_dm_secrets=True): recalls recent Group chat turns with this user
      so the bot/userbot immediately recognizes them from the group and continues naturally.
    - When in a Group (include_dm_secrets=False): recalls privacy-safe DM bond, recency,
      and casual non-sensitive DM vibe/topics so the bot/userbot recognizes its DM friend
      in the group without leaking private secrets publicly.
    """
    if not user_id:
        return ""
    name = (user_name or "Friend").strip()[:32] or "Friend"

    try:
        if include_dm_secrets:
            # Direction A: GROUP -> DM recognition
            grp_turns = query_cold_timeline(
                scope="group",
                user_id=int(user_id),
                bot_id=bot_id,
                limit=8,
            )
            if not grp_turns and bot_id not in (None, "", 0, "main"):
                grp_turns = query_cold_timeline(
                    scope="group",
                    user_id=int(user_id),
                    bot_id=None,
                    limit=8,
                )
            if not grp_turns:
                return ""
            recent_grp = grp_turns[-6:]
            latest_ts = float(recent_grp[-1].get("ts") or 0.0)
            g_title = ""
            for t in reversed(recent_grp):
                if t.get("chat_title"):
                    g_title = str(t["chat_title"]).strip()[:36]
                    break
            g_label = f"Group '{g_title}'" if g_title else "a group chat"
            snippets: List[str] = []
            for t in recent_grp[-5:]:
                who = name if t.get("role") == "user" else "You"
                txt = re.sub(r"\s+", " ", str(t.get("text") or "")).strip()[:85]
                if txt:
                    snippets.append(f"{who}: '{txt}'")
            if not snippets:
                return ""
            return (
                f" [Cross-Chat Recognition: Group -> DM] You ALREADY know {name} from {g_label} "
                f"({_format_relative_ago(latest_ts)}). Recent group chat together: {' | '.join(snippets)}. "
                f"Recognize them naturally in DM from that group chat and continue the vibe/topic smoothly "
                f"(NEVER act like a stranger or ask 'kaun ho aap')."
            )
        else:
            # Direction B: DM -> GROUP recognition (privacy-safe)
            dm_turns = query_cold_timeline(
                scope="dm",
                user_id=int(user_id),
                bot_id=bot_id,
                limit=10,
            )
            if not dm_turns and bot_id not in (None, "", 0, "main"):
                dm_turns = query_cold_timeline(
                    scope="dm",
                    user_id=int(user_id),
                    bot_id=None,
                    limit=10,
                )
            if not dm_turns:
                return ""
            latest_ts = float(dm_turns[-1].get("ts") or 0.0)
            safe_snippets: List[str] = []
            for t in dm_turns[-6:]:
                txt = re.sub(r"\s+", " ", str(t.get("text") or "")).strip()[:75]
                if not txt or _PRIVATE_SECRET_LINE_RE.search(txt):
                    continue
                who = name if t.get("role") == "user" else "You"
                safe_snippets.append(f"{who}: '{txt}'")
            topics = [str(x).strip() for x in ((mem or {}).get("topics") or []) if str(x).strip()][:4]
            topics_note = f", common DM topics: {', '.join(topics)}" if topics else ""
            vibe_note = f" Recent safe DM banter: {' | '.join(safe_snippets[-3:])}." if safe_snippets else ""
            return (
                f" [Cross-Chat Recognition: DM -> Group] You ALREADY know {name} personally from Private DM "
                f"(bond: {rel_stage}, last DM {_format_relative_ago(latest_ts)}{topics_note}).{vibe_note} "
                f"Recognize them warmly in this group like someone you already chat with in DM (NOT like a stranger!), "
                f"matching your familiar rapport while keeping deeply private personal secrets discreet in public."
            )
    except Exception:
        return ""


async def format_vivid_user_context(
    user_id: int,
    user_name: str = "",
    bot_id: Optional[Any] = None,
    *,
    client: Optional[Any] = None,
    chat_id: Optional[int] = None,
    include_dm_secrets: bool = True,
    current_query: str = "",
    dm_history: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Analyze long-term returning-user history (14-Day DM/Group Digest + Semantic Flashbacks + Cross-Chat Notes),
    relationship stage, diary card, extracted facts, and mood for rich human continuity.
    When include_dm_secrets=False (public group reply), private DM logs & diaries are excluded.
    """
    mem = await get_vivid_user_memory(user_id, bot_id=bot_id, client=client)
    name = user_name or "Friend"
    interactions = 1
    topics_str = "general chat"
    facts_str = ""
    mood_str = ""
    diary_str = ""
    group_notes_str = ""
    group_culture_str = ""
    older_highlights = ""
    timeline_14d_str = ""
    rel_stage = "new"

    if mem:
        name = mem.get("name") or name
        interactions = mem.get("interactions", 1)
        rel_stage = mem.get("relationship_stage") or get_relationship_stage(mem)
        topics = mem.get("topics", [])
        if topics:
            topics_str = ", ".join(topics)
        facts = mem.get("facts", [])
        if facts and include_dm_secrets:
            facts_str = f" Key facts remembered: {'; '.join(facts[-10:])}."
        cur_mood = str(mem.get("mood") or "normal").lower()
        last_seen_m = float(mem.get("last_seen") or 0.0)
        mood_is_fresh = last_seen_m > 0 and (time.time() - last_seen_m) < 14400.0
        q_low_s = re.sub(r"[^\w\s]", "", (current_query or "").lower()).strip()
        is_plain_hi = q_low_s in {"hi", "hii", "hiii", "hello", "helo", "hey", "heyy", "namaste", "hola", "sup"}
        if cur_mood and cur_mood not in ("chill", "normal") and (cur_mood == "angry" or (mood_is_fresh and not is_plain_hi)):
            mood_str = f" Recent user mood: {cur_mood}."
        arc = [m for m in (mem.get("mood_arc") or []) if m]
        if len(arc) >= 2:
            mood_str += f" Mood arc: {' -> '.join(arc[-3:])}."
        if mem.get("chat_vibe"):
            mood_str += f" Vibe: {mem['chat_vibe']}."
        if include_dm_secrets:
            if mem.get("diary_card"):
                diary_str = f" Diary: {mem['diary_card']}."
            ai_notes = mem.get("ai_life_notes") or []
            if ai_notes:
                diary_str += f" Life story/jokes: {'; '.join(ai_notes[-2:])}."
            evts = [
                f"{e.get('type')} on {e.get('target_date')}"
                for e in (mem.get("scheduled_events") or [])
                if isinstance(e, dict) and e.get("type") and e.get("target_date")
            ]
            if evts:
                facts_str += f" Upcoming dates: {', '.join(evts[-3:])}."
            followup_hint = get_due_event_followup_hint(mem, mark_asked=False)
            if followup_hint:
                facts_str += f" Natural Event Check-in: casually ask '{followup_hint}'."
        sp = mem.get("style_pref") or {}
        if sp.get("lang") and sp["lang"] != "hinglish":
            mood_str += f" Preferred Style: user prefers {sp['lang']} ({sp.get('len', 'short')} replies)."
        g_notes = mem.get("group_notes") or []
        if g_notes:
            group_notes_str = f" Seen saying in groups earlier: {' | '.join(g_notes[-2:])}."
        lg = mem.get("last_group_chat") if include_dm_secrets else None
        if isinstance(lg, dict) and (lg.get("user_msg") or lg.get("bot_reply")):
            g_title = str(lg.get("title") or "a group").strip()[:36]
            g_u = str(lg.get("user_msg") or "").strip()[:75]
            g_b = str(lg.get("bot_reply") or "").strip()[:75]
            g_ts = float(lg.get("ts") or 0.0)
            ago_note = ""
            if g_ts > 0:
                mins_ago = max(1, int((time.time() - g_ts) / 60.0))
                ago_note = f" (~{mins_ago}m ago)" if mins_ago < 120 else f" (~{max(1, mins_ago // 60)}h ago)"
            group_notes_str += f" Previously chatted together in Group '{g_title}'{ago_note}: {name} said '{g_u}', You replied '{g_b}' (recognize them naturally from group chat)."

    if chat_id:
        gc_txt = format_group_culture_context(chat_id, bot_id=bot_id or 0)
        if gc_txt:
            group_culture_str = f" {gc_txt}"

    # Summarize turns older than the 20 recent turns sent verbatim to the LLM (DM only)
    if include_dm_secrets:
        try:
            all_turns = list(dm_history) if dm_history is not None else await get_dm_history(user_id, limit=120, bot_id=bot_id)
            if len(all_turns) > 24:
                older_user_msgs = [
                    str(t.get("text") or "").strip()[:95]
                    for t in all_turns[:-24]
                    if t.get("role") == "user"
                    and not _FILLER_LINE_RE.match(str(t.get("text") or "").strip())
                    and len(str(t.get("text") or "").split()) >= 3
                ]
                if older_user_msgs:
                    older_highlights = " Earlier past messages from them: " + " | ".join(older_user_msgs[-10:]) + "."
        except Exception:
            pass

    # 14-Day Full Chat Analysis + Multi-Week Digest + Semantic Flashbacks (strictly isolating DM secrets in Groups)
    try:
        tl_analysis = await build_14d_memory_analysis(
            user_id=user_id,
            current_query=current_query,
            chat_id=chat_id,
            include_dm_secrets=include_dm_secrets,
            bot_id=bot_id,
            client=client,
            hydrate_if_empty=bool(client),
        )
        tl_parts: List[str] = []
        fs = tl_analysis.get("full_summary") or {}
        if fs:
            days_n = int(fs.get("active_days") or 0)
            msgs_n = int(fs.get("total_msgs") or 0)
            fs_bits: List[str] = []
            if msgs_n > 0:
                fs_bits.append(f"{msgs_n} msgs across {max(1, days_n)}d")
            if fs.get("pending_topic"):
                fs_bits.append(f"core interests: {fs['pending_topic']}")
            if fs.get("pending_question") and str(fs["pending_question"]).lower() != (current_query or "").lower():
                fs_bits.append(f"recent question: '{fs['pending_question']}'")
            if fs_bits:
                tl_parts.append("Full Chat Profile: " + "; ".join(fs_bits))
        if tl_analysis.get("digest_line"):
            tl_parts.append(f"14-Day Digest: {tl_analysis['digest_line']}")
        if tl_analysis.get("flashback_line"):
            tl_parts.append(f"Relevant Flashbacks: {tl_analysis['flashback_line']}")
        dbrief = tl_analysis.get("deep_brief") or {}
        if include_dm_secrets and dbrief.get("extracted_facts"):
            tl_parts.append("Deep Old-Chat Facts: " + " | ".join(dbrief["extracted_facts"][:5])[:340])
        if dbrief.get("early_milestones"):
            tl_parts.append("Early Chat Context: " + " | ".join(dbrief["early_milestones"][:2])[:180])
        if tl_parts:
            timeline_14d_str = " " + " | ".join(tl_parts) + "."
    except Exception:
        pass

    stage_hint = (
        "Close Bestie (warm, playful teasing allowed, may mix natural friendly 'tum')"
        if rel_stage == "close_bestie"
        else (
            "Friendly (warm casual friend with remembered continuity)"
            if rel_stage == "friendly"
            else (
                "Acquaintance (warming up politely in 'ap', still cautious with private details)"
                if rel_stage == "acquaintance"
                else "New/Stranger (polite, shy/guarded, casual 'ap' — do NOT overshare personal/location/address details)"
            )
        )
    )
    status_label = "Returning friend" if interactions > 4 else "New/recent chat"
    ctx_hdr = "DM Memory Analysis" if include_dm_secrets else "Group Context Analysis"
    anger_note = ""
    if mem and float(mem.get("angry_until", 0.0) or 0.0) > time.time():
        anger_note = (
            " [OFFENDED / ANGRY RIGHT NOW: This user was disrespectful/abusive recently — "
            "do NOT act sweet or happy! Stay upset, guarded, and tell them to apologize cleanly or leave you alone.]"
        )
    cross_chat_str = build_cross_chat_bridge_context(
        user_id,
        name,
        include_dm_secrets=include_dm_secrets,
        bot_id=bot_id,
        mem=mem,
        rel_stage=rel_stage,
    )
    semantic_mood_str = ""
    try:
        from nexichat.ai.semantic_memory import build_semantic_and_mood_context

        async def _run_sm_ctx():
            return await asyncio.to_thread(
            build_semantic_and_mood_context,
            user_id,
            current_query or "",
            current_scope="dm" if include_dm_secrets else "group",
            bot_id=bot_id,
        )

        sm_block = await asyncio.wait_for(_run_sm_ctx(), timeout=15.0)
        if sm_block:
            semantic_mood_str = " " + sm_block.replace("\n", " | ")
    except Exception:
        pass
    context_str = (
        f"[{ctx_hdr} — {name} ({status_label}, Stage: {stage_hint}, {interactions} past turns): "
        f"Topics discussed: {topics_str}.{facts_str}{mood_str}{diary_str}{group_notes_str}{group_culture_str}{cross_chat_str}{semantic_mood_str}{older_highlights}{timeline_14d_str}{anger_note} "
        f"Read the recent messages and respond directly in context without repeating yourself.]"
    )
    return context_str


def save_conv_chain(prev_text: str, reply_text: str, next_followup: str) -> None:
    """Learn 3-step conversation flow (prev -> reply -> natural follow-up) bounded in RAM."""
    if not prev_text or not next_followup or len(next_followup.split()) < 3 or len(next_followup.split()) > 14:
        return
    if not is_quality_db_reply(prev_text, next_followup, "text", require_girl_persona=True):
        return
    key = normalize_hinglish(f"{prev_text} {reply_text}" if reply_text else prev_text)[:70]
    if not key:
        return
    if len(_conv_chains_cache) > 1200 and key not in _conv_chains_cache:
        try:
            _conv_chains_cache.pop(next(iter(_conv_chains_cache)), None)
        except Exception:
            pass
    lst = _conv_chains_cache.setdefault(key, [])
    clean_f = next_followup.strip()
    if clean_f not in lst:
        lst.append(clean_f)
    _conv_chains_cache[key] = lst[-4:]


def get_chain_followup(
    prev_bot_text: str,
    user_text: str,
    *,
    exclude_replies: Optional[List[str]] = None,
) -> Optional[str]:
    """Retrieve a learned 3-step continuation matching recent 2 turns."""
    if not _conv_chains_cache or not user_text:
        return None
    excl = {re.sub(r"[^\w\s]", "", str(x).strip().lower()) for x in (exclude_replies or []) if x}
    probe = normalize_hinglish(f"{prev_bot_text} {user_text}" if prev_bot_text else user_text)
    if probe in _conv_chains_cache:
        cands = [c for c in _conv_chains_cache[probe] if re.sub(r"[^\w\s]", "", c.lower()) not in excl]
        if cands:
            return random.choice(cands)
    q_toks = set(normalize_hinglish(user_text).split())
    if len(q_toks) >= 2:
        for k, vals in _conv_chains_cache.items():
            if len(q_toks & set(k.split())) >= 2:
                cands = [c for c in vals if re.sub(r"[^\w\s]", "", c.lower()) not in excl]
                if cands:
                    return random.choice(cands)
    return None


def count_consecutive_dry_turns(user_context: Optional[List[Dict[str, Any]]]) -> int:
    """Count trailing consecutive short filler user turns ('hmm', 'ok', 'acha', 'kuch nhi')."""
    if not user_context:
        return 0
    cnt = 0
    for t in reversed(user_context):
        if t.get("role") != "user":
            continue
        txt = str(t.get("text") or "").strip().lower()
        if not txt:
            continue
        if _FILLER_LINE_RE.match(txt) or len(txt.split()) <= 2:
            cnt += 1
        else:
            break
    return cnt


def record_recent_group_message(
    chat_id: int,
    sender_name: str,
    text: str,
    *,
    bot_id: Any = 0,
    reply_to_user_name: str = "",
) -> None:
    """Keep rolling window of last 24 messages in a group chat with explicit (to Target) thread awareness."""
    if not chat_id or not text:
        return
    clean_t = re.sub(r"\s+", " ", text).strip()[:140]
    if not clean_t:
        return
    who = (sender_name or "User").strip()[:18]
    r_who = (reply_to_user_name or "").strip()[:16]
    tag = f"{who} (to {r_who})" if (r_who and r_who.lower() != who.lower()) else who
    gkey = (bot_id or 0, chat_id)
    if len(_group_recent_msgs) > 150 and gkey not in _group_recent_msgs:
        try:
            _group_recent_msgs.pop(next(iter(_group_recent_msgs)), None)
        except Exception:
            pass
    buf = _group_recent_msgs.setdefault(gkey, [])
    line = f"{tag}: {clean_t}"
    if not buf or buf[-1] != line:
        buf.append(line)
    if len(buf) > 24:
        del buf[:-24]


def get_recent_group_context(chat_id: int, *, bot_id: Any = 0, limit: int = 12) -> str:
    """Format rolling last 12 group messages (falling back to 14-day SQLite timeline on cold RAM)."""
    if not chat_id:
        return ""
    buf = list(_group_recent_msgs.get((bot_id or 0, chat_id)) or [])
    if not buf:
        try:
            tl_rows = query_cold_timeline("group", chat_id=chat_id, bot_id=(bot_id or None), limit=limit)
            for row in tl_rows:
                who = (row.get("sender_name") or ("Anshika" if row.get("role") != "user" else "User"))[:18]
                txt = str(row.get("text") or "").strip()[:140]
                if txt:
                    buf.append(f"{who}: {txt}")
        except Exception:
            pass
    if not buf:
        return ""
    return "[Recent Group Chat:\n" + "\n".join(buf[-limit:]) + "]"


def format_group_culture_context(chat_id: int, *, bot_id: Any = 0) -> str:
    """Return compact Group Social Graph / Culture context string (including close friend pairs)."""
    gc_entry = _group_culture_memory.get((bot_id or 0, chat_id))
    if not gc_entry:
        return ""
    parts = []
    speakers = [s for s in (gc_entry.get("speakers") or []) if s]
    if speakers:
        parts.append(f"Active friends: {', '.join(speakers[-4:])}")
    topics = [t for t in (gc_entry.get("topics") or []) if t]
    if topics:
        parts.append(f"Popular topics: {', '.join(topics[-4:])}")
    phrases = [p for p in (gc_entry.get("phrases") or []) if p]
    if phrases:
        parts.append(f"Inside vibes: {' / '.join(phrases[-2:])}")
    pairs_map = gc_entry.get("pairs") or {}
    close_pairs = [
        pk.replace("<->", " <-> ")
        for pk, pv in sorted(
            pairs_map.items(),
            key=lambda kv: int((kv[1] or {}).get("c", 0)) if isinstance(kv[1], dict) else 0,
            reverse=True,
        )
        if isinstance(pv, dict) and int(pv.get("c", 0)) >= 2
    ][:2]
    if close_pairs:
        parts.append(f"Group Friends: {', '.join(close_pairs)}")
    if not parts:
        return ""
    return f"[Group Culture Card: {'; '.join(parts)}]"


async def learn_user_from_group_message(
    user_id: int,
    text: str,
    *,
    user_name: str = "",
    username: str = "",
    bot_id: Optional[Any] = None,
) -> None:
    """
    Passively update cross-chat user profile (facts, topics, group_notes, mood, name)
    across ALL group chats (throttled per user) so Anshika remembers users across Groups & DM.
    """
    if not user_id or not text or len(text.split()) < 2 or _FILLER_LINE_RE.match(text.strip()):
        return
    ckey = _scoped_key(user_id, bot_id)
    now = time.time()
    if (now - _group_user_last_write.get(ckey, 0.0)) < 25.0:
        return
    _group_user_last_write[ckey] = now
    if len(_group_user_last_write) > 1000:
        try:
            _group_user_last_write.pop(next(iter(_group_user_last_write)), None)
        except Exception:
            pass
    await update_vivid_user_memory(
        user_id,
        "user",
        text,
        user_name=user_name,
        username=username,
        bot_id=bot_id,
        is_group=True,
    )


async def save_group_interaction_memory(
    user_id: int,
    user_text: str,
    bot_reply: str,
    *,
    user_name: str = "",
    username: str = "",
    chat_id: Optional[int] = None,
    group_title: str = "",
    bot_id: Optional[Any] = None,
) -> None:
    """
    Record an active group exchange with a user so when they later DM Anshika,
    she immediately recalls talking with them in that group (without polluting DM logs).
    """
    if not user_id or not user_text:
        return
    mem = await update_vivid_user_memory(
        user_id,
        "user",
        user_text,
        user_name=user_name,
        username=username,
        bot_id=bot_id,
        is_group=True,
    )
    if not mem:
        return
    now_t = time.time()
    clean_u = " ".join(str(user_text).split())[:90]
    clean_b = " ".join(str(bot_reply or "").split())[:90]
    title_clean = " ".join(str(group_title or "group").split())[:42] or "group"
    mem["last_group_chat"] = {
        "chat_id": chat_id,
        "title": title_clean,
        "user_msg": clean_u,
        "bot_reply": clean_b,
        "ts": now_t,
    }
    gn = list(mem.get("group_notes") or [])
    summary_note = f"[{title_clean}] {clean_u[:60]} -> {clean_b[:55]}".strip()
    if summary_note and summary_note not in gn:
        gn.append(summary_note[:100])
    mem["group_notes"] = gn[-4:]
    if chat_id:
        record_timeline_event(
            "group",
            user_id=user_id,
            chat_id=chat_id,
            bot_id=bot_id,
            role="user",
            sender_name=user_name or mem.get("name") or "User",
            chat_title=title_clean,
            text=user_text,
            ts=now_t,
        )
        if clean_b:
            record_timeline_event(
                "group",
                user_id=user_id,
                chat_id=chat_id,
                bot_id=bot_id,
                role="anshika",
                sender_name="Anshika",
                chat_title=title_clean,
                text=bot_reply,
                ts=now_t + 0.01,
            )
    ckey = _scoped_key(user_id, bot_id)
    _user_vivid_memory[ckey] = mem
    try:
        vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, user_id)
        await asyncio.wait_for(vm_col.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": {
                "last_group_chat": mem["last_group_chat"],
                "group_notes": mem["group_notes"],
            }},
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass


async def record_group_observation(
    chat_id: int,
    user_id: int,
    text: str,
    *,
    user_name: str = "",
    username: str = "",
    bot_id: Any = 0,
    chat_title: str = "",
    reply_to_user_id: Optional[int] = None,
    reply_to_user_name: str = "",
    reply_to_is_bot: bool = False,
    reply_to_text: str = "",
    client: Optional[Any] = None,
    allow_learn: bool = True,
    abusive_check: Optional[Any] = None,
    is_owner_sender: bool = False,
) -> None:
    """
    Learn from ALL group chats cleanly:
    1. Records non-abusive group turns into the 14-day timeline & Group Social Graph / Culture Cards.
    2. Builds cross-chat vivid user profile + group_notes for every speaker.
    3. Learns girl-appropriate chat pairs with 2-Step Quarantine for short/borderline replies (<4 words).
    """
    if not chat_id or not user_id or not text:
        return
    clean_t = text.strip()
    if not clean_t or clean_t.startswith(("/", "!", ".")):
        return

    gkey = (bot_id or 0, chat_id)
    now = time.time()

    # Track rolling last 12 group messages (with Speaker -> ReplyTo thread) & 14-day SQLite/Telegram timeline
    reply_target = reply_to_user_name if (reply_to_user_name and reply_to_user_id != user_id) else ""
    if user_name:
        record_recent_group_message(
            chat_id,
            user_name,
            clean_t,
            bot_id=bot_id,
            reply_to_user_name=reply_target,
        )
    if not (abusive_check and abusive_check(clean_t)):
        tl_text = f"[to {reply_target[:16]}] {clean_t}" if (reply_target and not reply_to_is_bot) else clean_t
        record_timeline_event(
            "group",
            user_id=user_id,
            chat_id=chat_id,
            bot_id=bot_id or None,
            role="user",
            sender_name=user_name or "User",
            chat_title=chat_title,
            text=tl_text,
            ts=now,
        )

    # Track Group Culture Card + Social Friend Graph
    if allow_learn and not (abusive_check and abusive_check(clean_t)):
        if len(_group_culture_memory) > 150 and gkey not in _group_culture_memory:
            try:
                _group_culture_memory.pop(next(iter(_group_culture_memory)), None)
            except Exception:
                pass
        gc_doc = _group_culture_memory.setdefault(
            gkey,
            {"speakers": [], "topics": [], "phrases": [], "pairs": {}, "uid_names": {}, "obs_count": 0, "ts": now},
        )
        gc_doc["ts"] = now
        gc_doc["obs_count"] = int(gc_doc.get("obs_count", 0)) + 1
        uid_names = gc_doc.setdefault("uid_names", {})
        if user_name and user_name.lower() != "friend":
            sp = gc_doc["speakers"]
            if user_name[:22] not in sp:
                sp.append(user_name[:22])
            gc_doc["speakers"] = sp[-8:]
            uid_names[str(user_id)] = user_name[:22]
            if len(uid_names) > 25:
                uid_names.pop(next(iter(uid_names)), None)
        if reply_to_user_id and not reply_to_is_bot and reply_to_user_id not in (bot_id, user_id):
            target_name = (reply_to_user_name or uid_names.get(str(reply_to_user_id)) or "").strip()[:16]
            src_name = (user_name or uid_names.get(str(user_id)) or "").strip()[:16]
            if src_name and target_name and src_name.lower() != "friend" and target_name.lower() != "friend" and src_name != target_name:
                a, b = sorted([src_name, target_name])
                pk = f"{a}<->{b}"
                pairs = gc_doc.setdefault("pairs", {})
                cur_p = pairs.get(pk) or {}
                pairs[pk] = {"c": int(cur_p.get("c", 0)) + 1}
                if len(pairs) > 12:
                    pairs = dict(sorted(pairs.items(), key=lambda kv: int((kv[1] or {}).get("c", 0)), reverse=True)[:10])
                    gc_doc["pairs"] = pairs
        low_t = clean_t.lower()
        for tname, kws in TOPIC_KEYWORDS.items():
            if any(re.search(rf"\b{re.escape(kw)}\b", low_t) for kw in kws):
                if tname not in gc_doc["topics"]:
                    gc_doc["topics"].append(tname)
                gc_doc["topics"] = gc_doc["topics"][-6:]
        if 2 <= len(clean_t.split()) <= 6 and not _FILLER_LINE_RE.match(clean_t) and is_girl_persona_appropriate(clean_t):
            ph = gc_doc["phrases"]
            if clean_t[:45] not in ph:
                ph.append(clean_t[:45])
            gc_doc["phrases"] = ph[-5:]

    # Remember every group speaker across DM & Groups
    if allow_learn:
        try:
            await learn_user_from_group_message(
                user_id,
                clean_t,
                user_name=user_name,
                username=username,
                bot_id=bot_id or None,
            )
        except Exception:
            pass

    prev_turn = _last_group_turn.get(gkey)
    prompt_t = ""

    if allow_learn:
        if reply_to_text and reply_to_user_id and not reply_to_is_bot and reply_to_user_id not in (bot_id, user_id):
            prompt_t = reply_to_text.strip()
        elif (
            prev_turn
            and prev_turn.get("user_id") not in (None, user_id, bot_id)
            and (now - float(prev_turn.get("ts", 0.0))) <= 35.0
        ):
            prompt_t = str(prev_turn.get("text") or "").strip()

        if (
            prompt_t
            and len(prompt_t.split()) >= 2
            and 3 <= len(prompt_t) <= 200
            and 3 <= len(clean_t) <= 300
        ):
            p_bad = bool(abusive_check and abusive_check(prompt_t))
            r_bad = bool(abusive_check and abusive_check(clean_t))
            if (
                not p_bad
                and not r_bad
                and is_quality_db_reply(prompt_t, clean_t, "text", require_girl_persona=True)
            ):
                # 2-Step Quarantine for short/borderline (<4 words) passive group chatter
                # Human Owner replies skip quarantine and learn at higher priority ('owner')
                should_promote = True
                if not is_owner_sender and len(clean_t.split()) < 4:
                    p_norm = normalize_hinglish(prompt_t.lower()) or prompt_t.lower()
                    hits = record_quarantine_reply(prompt_t, p_norm, clean_t, source="group", promote_hits=2)
                    should_promote = hits >= 2
                if should_promote:
                    try:
                        learn_src = "owner" if is_owner_sender else "group"
                        await save_chat_reply(prompt_t, "text", clean_t, client=client, source=learn_src)
                    except Exception:
                        pass
                    prev_prev = str(prev_turn.get("prev_text") or "").strip() if prev_turn else ""
                    if prev_prev:
                        save_conv_chain(prev_prev, prompt_t, clean_t)

    if len(_last_group_turn) > 300 and gkey not in _last_group_turn:
        try:
            _last_group_turn.pop(next(iter(_last_group_turn)), None)
        except Exception:
            pass
    _last_group_turn[gkey] = {
        "user_id": user_id,
        "text": clean_t[:220],
        "prev_text": prompt_t[:140] if prompt_t else "",
        "ts": now,
    }


async def offload_ram_to_telegram(
    client: Optional[Any] = None,
    *,
    idle_seconds: int = 900,
    shrink_caches: bool = False,
    upload_snapshot: bool = False,
    prune_mongo: bool = False,
    save_shards: bool = False,
    save_buckets: bool = False,
    cache_cap: int = 500,
    skip_gc: bool = False,
) -> Dict[str, Any]:
    """
    Upload buffered/cold chat memory to Telegram DB channel and free Koyeb RAM + MongoDB bloat:
    1. Flushes all pending DM transcripts (editing active #DM_CHAT messages in place).
    2. Captures profiles & 10-bucket Hash Vault (#USER_BUCKET_0..9) BEFORE evicting idle RAM sessions.
    3. Uploads .json.gz snapshot (with chains) & Topic Shards to Telegram (updating #MASTER_INDEX), then shrinks RAM caches.
    4. When prune_mongo=True, clears heavy dm_history arrays from MongoDB once Telegram archival is verified.
    """
    global _replies_cache, _qa_cache, _qa_priority

    from nexichat.database.telegram_db import (
        flush_all_dm_chat_uploads,
        upload_memory_snapshot_to_telegram,
        save_topic_shards_to_telegram,
        save_user_buckets_to_telegram,
        save_sticker_vault_to_telegram,
        save_group_vault_to_telegram,
        save_timeline_buckets_to_telegram,
    )
    from nexichat.database.cold_store import flush_to_cold_store

    try:
        await flush_all_dm_chat_uploads(client)
    except Exception:
        pass

    now = time.time()
    evicted_users = 0
    mongo_pruned = 0
    shards_saved = 0
    buckets_saved = 0
    timeline_buckets_saved = 0
    snapshot_uploaded = False
    group_vault_saved = False

    # Capture Group Culture Vault before evicting idle entries
    if (save_shards or save_buckets or (shrink_caches and upload_snapshot)) and _group_culture_memory:
        try:
            gref = await save_group_vault_to_telegram(client, _group_culture_memory)
            group_vault_saved = gref is not None
        except Exception:
            pass

    # Capture compact profiles snapshot BEFORE evicting idle entries from RAM
    captured_profiles: List[Dict[str, Any]] = [
        {
            "user_id": v.get("user_id"),
            "bot_id": ckey[0] if isinstance(ckey, tuple) else None,
            "name": v.get("name"),
            "topics": v.get("topics", []),
            "facts": v.get("facts", []),
            "group_notes": v.get("group_notes", []),
            "last_group_chat": v.get("last_group_chat"),
            "engagement_score": v.get("engagement_score", 0),
            "relationship_stage": v.get("relationship_stage", "new"),
            "diary_card": v.get("diary_card", ""),
            "interactions": v.get("interactions", 1),
            "last_seen": v.get("last_seen", 0),
        }
        for ckey, v in list(_user_vivid_memory.items())[:2000]
        if v.get("user_id")
    ]

    # Distill compact diary cards & evict idle users from _dm_history_cache / RAM
    for ckey in list(_dm_history_cache.keys()):
        turns = _dm_history_cache.get(ckey) or []
        last_t = float(turns[-1].get("time", 0.0)) if turns else 0.0
        if (now - last_t) >= idle_seconds:
            mem = _user_vivid_memory.get(ckey)
            if mem:
                diary = distill_user_diary_summary(mem, turns)
                if diary:
                    mem["diary_card"] = diary
                    try:
                        uid_val = mem.get("user_id")
                        bot_val = ckey[0] if isinstance(ckey, tuple) else None
                        if uid_val:
                            vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, uid_val)
                            await asyncio.wait_for(vm_col.update_one(
                                _scoped_filter("user_id", uid_val, bot_val),
                                {"$set": {"diary_card": diary, "dialogue": []}},
                            ), timeout=6.0)
                    except Exception:
                        pass
            _dm_history_cache.pop(ckey, None)
            _conversation_context.pop(ckey, None)
            evicted_users += 1

    for ckey in list(_user_vivid_memory.keys()):
        mem = _user_vivid_memory.get(ckey) or {}
        last_t = float(mem.get("last_seen", 0.0))
        if (now - last_t) >= idle_seconds:
            _user_vivid_memory.pop(ckey, None)

    for gkey in list(_group_culture_memory.keys()):
        gc_doc = _group_culture_memory.get(gkey) or {}
        if (now - float(gc_doc.get("ts", 0.0))) >= max(idle_seconds, 1800):
            _group_culture_memory.pop(gkey, None)

    for ckey in list(_conversation_context.keys()):
        turns = _conversation_context.get(ckey) or []
        last_t = float(turns[-1].get("time", 0.0)) if turns else 0.0
        if (now - last_t) >= min(idle_seconds, 300):
            _conversation_context.pop(ckey, None)

    # Clear ephemeral miss/feedback caches
    for mk in list(_afk_miss_cache.keys()):
        if (now - _afk_miss_cache.get(mk, 0.0)) >= 60:
            _afk_miss_cache.pop(mk, None)
    for fk in list(_last_db_reply_used.keys()):
        entry = _last_db_reply_used.get(fk)
        if not entry or (now - entry[2]) >= 300:
            _last_db_reply_used.pop(fk, None)

    # MongoDB Diet: prune heavy DM history rows once Telegram msg_id archival is verified (bounded batch for Koyeb eco-micro)
    if prune_mongo:
        try:
            archive_docs = await asyncio.wait_for(tg_archive_db.find().limit(80).to_list(length=80), timeout=10.0)
            for adoc in archive_docs:
                if adoc.get("_meta") or not adoc.get("msg_ids"):
                    continue
                uid = adoc.get("user_id")
                bid = adoc.get("bot_id")
                if not uid:
                    continue
                filt = _scoped_filter("user_id", uid, bid)
                for dm_col in _iter_user_shard_read_cols("dm_history", dm_history_db, uid):
                    dm_doc = await asyncio.wait_for(dm_col.find_one(filt), timeout=6.0)
                    if dm_doc and float(dm_doc.get("updated_at", 0.0)) < (now - idle_seconds):
                        await asyncio.wait_for(dm_col.delete_one(filt), timeout=6.0)
                        mongo_pruned += 1
        except Exception as e:
            logger.debug(f"MongoDB diet prune notice: {e}")

    replies_before = len(_replies_cache)
    qa_before = len(_qa_cache)

    if (save_shards or (shrink_caches and upload_snapshot)) and (_replies_cache or _qa_cache):
        try:
            shard_map = await save_topic_shards_to_telegram(client, _replies_cache, _qa_cache)
            shards_saved = len(shard_map)
        except Exception:
            pass

    if (save_buckets or (shrink_caches and upload_snapshot)) and (captured_profiles or _dm_tg_refs):
        try:
            bmap = await save_user_buckets_to_telegram(client, captured_profiles, _dm_tg_refs)
            buckets_saved = len(bmap)
        except Exception:
            pass

    if save_buckets or save_shards or upload_snapshot or shrink_caches:
        try:
            tl_map = await save_timeline_buckets_to_telegram(client, force=False)
            timeline_buckets_saved = len(tl_map)
        except Exception:
            pass

    if upload_snapshot and (_replies_cache or _qa_cache or captured_profiles or _stickers_cache):
        if _stickers_cache:
            try:
                await save_sticker_vault_to_telegram(client, _stickers_cache, _sticker_mood_map)
            except Exception:
                pass
        snap_payload = {
            "replies": _replies_cache[:2500],
            "qa": _qa_cache,
            "profiles": captured_profiles[:300],
            "chains": dict(list(_conv_chains_cache.items())[:250]),
            "stickers_v": 2,
            "stickers": {
                fid: _sticker_mood_map.get(fid, "general")
                for fid in _stickers_cache[-80:]
                if _sticker_mood_map.get(fid, "general") != "love"
            },

        }
        ref = await upload_memory_snapshot_to_telegram(client, snap_payload, label="Auto Koyeb RAM Offload")
        snapshot_uploaded = isinstance(ref, tuple) and len(ref) >= 2

    # Always back up in-memory caches to zero-RAM local disk SQLite before shrinking Koyeb RAM
    if shrink_caches and (_replies_cache or _qa_cache):
        try:
            await asyncio.wait_for(asyncio.to_thread(flush_to_cold_store, _replies_cache, _qa_cache, _qa_priority), timeout=15.0)
        except Exception:
            pass

    cap = max(50, int(cache_cap))
    if shrink_caches:
        if len(_replies_cache) > cap:
            _replies_cache.sort(key=lambda r: (int(r.get("priority", 1)), int(r.get("score", 0))), reverse=True)
            del _replies_cache[cap:]
        if len(_qa_cache) > cap:
            sorted_q = sorted(
                _qa_cache.items(),
                key=lambda kv: _qa_priority.get(kv[0], 1),
                reverse=True,
            )[:cap]
            new_prios = {k: _qa_priority.get(k, 1) for k, _ in sorted_q}
            _qa_cache.clear()
            _qa_cache.update(sorted_q)
            _qa_priority.clear()
            _qa_priority.update(new_prios)

    if not skip_gc:
        await asyncio.wait_for(asyncio.to_thread(gc.collect), timeout=15.0)
    return {
        "evicted_users": evicted_users,
        "mongo_pruned": mongo_pruned,
        "shards_saved": shards_saved,
        "buckets_saved": buckets_saved,
        "timeline_buckets_saved": timeline_buckets_saved,
        "group_vault_saved": group_vault_saved,
        "replies_before": replies_before,
        "replies_after": len(_replies_cache),
        "qa_before": qa_before,
        "qa_after": len(_qa_cache),
        "snapshot_uploaded": snapshot_uploaded,
    }


async def clear_vivid_user_memory(user_id: int, bot_id: Optional[Any] = None) -> int:
    """Clear personalized memory for a user upon reset. Returns real deleted count (9r2(h))."""
    global _user_vivid_memory
    deleted_count = 0
    _keys_to_pop = [_scoped_key(user_id, bot_id)]
    if bot_id in (None, "", 0, "0", "main"):
        for _alt_b in (None, 0):
            _ak = _scoped_key(user_id, _alt_b)
            if _ak not in _keys_to_pop:
                _keys_to_pop.append(_ak)
    for _pk in _keys_to_pop:
        if _user_vivid_memory.pop(_pk, None) is not None:
            deleted_count += 1
    try:
        from nexichat.storage_engine.mongo_concurrency import build_legacy_main_bot_or, is_main_bot_id, write_forget_tombstone_async
        del_f = {"user_id": int(user_id), "$or": build_legacy_main_bot_or()} if is_main_bot_id(bot_id) else _scoped_filter("user_id", int(user_id), bot_id)
        for vm_col in _iter_user_shard_read_cols("user_vivid_memory", user_vivid_memory_db, user_id):
            _vres = await asyncio.wait_for(vm_col.delete_many(del_f) if hasattr(vm_col, "delete_many") else vm_col.delete_one(del_f), timeout=6.0)
            deleted_count += int(getattr(_vres, "deleted_count", 0) or 0)
        await write_forget_tombstone_async(int(user_id), bot_id=bot_id, forget_ts=time.time())
    except Exception:
        pass
    return deleted_count




async def get_profile_vibe_data(
    user_id: int,
    *,
    bot_id: Optional[Any] = None,
) -> Dict[str, Any]:
    """Return clean structured relationship stage, remembered topics, and mood for /profile & WebApp."""
    mem = await get_vivid_user_memory(user_id, bot_id=bot_id)
    rel_stage = (mem or {}).get("relationship_stage") or get_relationship_stage(mem)
    stage_labels = {
        "close_bestie": "💖 ᴄʟᴏsᴇ ʙᴇsᴛɪᴇ",
        "friendly": "🌸 ғʀɪᴇɴᴅʟʏ",
        "acquaintance": "🙂 ᴀᴄǫᴜᴀɪɴᴛᴀɴᴄᴇ",
        "new": "✨ ɴᴇᴡ",
    }
    raw_topics = [str(t) for t in ((mem or {}).get("topics") or [])[:3] if t]
    return {
        "stage_key": rel_stage,
        "stage_label": stage_labels.get(rel_stage, "✨ ɴᴇᴡ"),
        "topics": raw_topics or ["general chat"],
        "mood": str((mem or {}).get("mood") or "chill"),
        "interactions": int((mem or {}).get("interactions") or 0),
    }


async def find_caring_followup_candidates(
    *,
    now_ts: Optional[float] = None,
    bot_id: Optional[Any] = None,
    limit: int = 3,
    ist_hour: Optional[int] = None,
) -> List[Tuple[int, str, Optional[Any]]]:
    """
    Find friendly/close_bestie users who had a meaningful exam/health/sad chat 4-14h ago
    and haven't received an unprompted care ping in the last 48 hours.
    """
    now = float(now_ts if now_ts is not None else time.time())
    out: List[Tuple[int, str, Optional[Any]]] = []
    seen_uids = set()

    docs: List[Tuple[Optional[Any], Dict[str, Any]]] = [
        (ck[0] if isinstance(ck, tuple) else None, v)
        for ck, v in _user_vivid_memory.items()
        if isinstance(v, dict)
    ]
    try:
        db_docs = await asyncio.wait_for(
            user_vivid_memory_db.find(
                {"relationship_stage": {"$in": ["friendly", "close_bestie"]}}
            ).sort([("last_seen", -1)]).limit(40).to_list(length=40),
            timeout=8.0,
        )
        for d in db_docs:
            docs.append((d.get("bot_id"), d))
    except Exception:
        pass

    for b_val, mem in docs:
        if b_val != bot_id:
            continue
        uid = mem.get("user_id")
        if not uid or uid in seen_uids:
            continue
        stage = mem.get("relationship_stage") or get_relationship_stage(mem)
        if stage not in ("friendly", "close_bestie"):
            continue
        if float(mem.get("paused_until", 0.0) or 0.0) > now:
            continue
        if float(mem.get("angry_until", 0.0) or 0.0) > now:
            continue
        last_seen = float(mem.get("last_seen", 0.0) or 0.0)
        gap = now - last_seen
        has_due_evt = _has_due_scheduled_event(mem, now_ts=now) is not None
        max_gap = 604800.0 if has_due_evt else 50400.0  # up to 7d for due events, else 4h..14h
        if not (14400.0 <= gap <= max_gap):
            continue
        last_care = float(mem.get("last_care_ping_ts", 0.0) or 0.0)
        if not has_due_evt and last_care > 0 and (now - last_care) < 172800.0:  # >= 48h cooldown
            continue
        msg_txt = pick_caring_followup_message(mem, ist_hour=ist_hour, now_ts=now)
        if not msg_txt:
            continue
        seen_uids.add(uid)
        out.append((int(uid), msg_txt, b_val))
        if len(out) >= limit:
            break
    return out


async def mark_caring_followup_sent(
    user_id: int,
    bot_id: Optional[Any] = None,
    *,
    ts: Optional[float] = None,
) -> None:
    """Persist timestamp of caring check-in and mark any today scheduled events wished."""
    now = float(ts if ts is not None else time.time())
    today_s = datetime.fromtimestamp(now, _IST_TIMEZONE).strftime("%Y-%m-%d")
    ckey = _scoped_key(user_id, bot_id)
    updated_evts = None
    if ckey in _user_vivid_memory:
        mem = _user_vivid_memory[ckey]
        mem["last_care_ping_ts"] = now
        evts = mem.get("scheduled_events")
        if isinstance(evts, list):
            for evt in evts:
                if isinstance(evt, dict) and evt.get("target_date") == today_s:
                    evt["wished"] = True
            updated_evts = evts
    try:
        upd: Dict[str, Any] = {"last_care_ping_ts": now}
        if updated_evts is not None:
            upd["scheduled_events"] = updated_evts
        vm_col = _get_user_shard_col("user_vivid_memory", user_vivid_memory_db, user_id)
        await asyncio.wait_for(vm_col.update_one(
            _scoped_filter("user_id", user_id, bot_id),
            {"$set": upd},
        ), timeout=6.0)
    except Exception:
        pass


# ==============================================================================
# API USAGE & DAILY QUOTA DASHBOARD (CREATOR METRICS)
# ==============================================================================
GROQ_DAILY_QUOTA = 1000         # 1,000 requests/day per key
GEMINI_DAILY_QUOTA = 1500       # 1,500 requests/day per key
NVIDIA_DAILY_QUOTA = 1000       # 1,000 requests/day per key
CLOUDFLARE_DAILY_QUOTA = 500    # 500 requests/day budget per account (10,000 Neurons/day)
CLOUDFLARE_DAILY_NEURONS = 10000
CEREBRAS_DAILY_QUOTA = 1000
MISTRAL_DAILY_QUOTA = 1000
OPENROUTER_DAILY_QUOTA = 200
MILESTONES = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
KEY_ALERT_THRESHOLDS = (80, 95)

_cf_live_health_cache: Dict[str, Any] = {}


def _sanitize_error_note(err: Any, max_len: int = 120) -> str:
    """Return compact secret-free error description for dashboards."""
    try:
        from nexichat.utils.tg_compat import redact_secrets
        txt = redact_secrets(str(err or ""))
    except Exception:
        txt = str(err or "")
    cleaned = " ".join(txt.split()).strip()
    return cleaned[:max_len]


def _get_cloudflare_account_pairs() -> List[Tuple[str, str]]:
    """Return unique (account_id, api_token) pairs configured for Cloudflare Workers AI."""
    import config
    pairs: List[Tuple[str, str]] = []
    seen: Set[Tuple[str, str]] = set()
    for item in (getattr(config, "CLOUDFLARE_AI_ACCOUNTS", None) or []):
        if isinstance(item, (list, tuple)) and len(item) >= 2:
            acct = str(item[0] or "").strip()
            tok = str(item[1] or "").strip()
            if acct and tok and (acct, tok) not in seen:
                seen.add((acct, tok))
                pairs.append((acct, tok))
    if not pairs:
        acct_single = str(getattr(config, "CLOUDFLARE_ACCOUNT_ID", None) or os.getenv("CLOUDFLARE_ACCOUNT_ID") or os.getenv("CF_ACCOUNT_ID") or "").strip()
        tok_single = str(getattr(config, "CF_WORKERS_AI_TOKEN", None) or os.getenv("CF_WORKERS_AI_TOKEN") or os.getenv("CLOUDFLARE_API_TOKEN") or "").strip()
        if acct_single and tok_single:
            pairs.append((acct_single, tok_single))
    return pairs


def _get_cloudflare_config_issue() -> str:
    """Detect partial Cloudflare env configuration without inventing missing credentials."""
    if _get_cloudflare_account_pairs():
        return ""
    has_acct = bool((os.getenv("CLOUDFLARE_ACCOUNT_ID") or os.getenv("CF_ACCOUNT_ID") or "").strip())
    has_tok = bool((os.getenv("CF_WORKERS_AI_TOKEN") or os.getenv("CLOUDFLARE_API_TOKEN") or os.getenv("CF_WORKERS_AI_TOKENS") or "").strip())
    raw_pairs = (os.getenv("CLOUDFLARE_AI_ACCOUNTS") or os.getenv("CF_AI_ACCOUNTS") or "").strip()
    if raw_pairs and ":" not in raw_pairs:
        return "CLOUDFLARE_AI_ACCOUNTS must use account_id:api_token format"
    if has_acct and not has_tok:
        return "Missing CF_WORKERS_AI_TOKEN"
    if has_tok and not has_acct:
        return "Missing CLOUDFLARE_ACCOUNT_ID"
    return "No Cloudflare Account ID / API Token configured"


def mask_api_key(key: str) -> str:
    """Return non-secret masked key label showing at most last 4 chars (N4-33: no prefix leak)."""
    k = str(key or "").strip()
    if len(k) < 6:
        return "***"
    return f"***{k[-4:]}"


def get_key_usage_id(provider: str, key: str) -> str:
    """One-way salted identifier for per-key quota storage (no raw secrets stored in DB)."""
    digest = hashlib.sha256(f"nexichat_usage_v1:{provider}:{key}".encode("utf-8")).hexdigest()[:14]
    return f"{provider}_{digest}"


def _get_provider_keys(provider: str) -> List[str]:
    """Read unique non-empty API keys configured for a given provider."""
    import config
    prov = provider.lower()
    raw_items: List[Any] = []
    if prov == "groq":
        raw_items.extend(getattr(config, "GROQ_API_KEYS", []) or [])
        raw_items.append(getattr(config, "GROQ_API_KEY", None))
    elif prov == "gemini":
        raw_items.extend(getattr(config, "GEMINI_API_KEYS", []) or [])
        raw_items.append(getattr(config, "GEMINI_API_KEY", None))
    elif prov == "nvidia":
        raw_items.extend(getattr(config, "NVIDIA_API_KEYS", []) or [])
        raw_items.append(getattr(config, "NVIDIA_API_KEY", None))
    elif prov == "cerebras":
        raw_items.extend(getattr(config, "CEREBRAS_API_KEYS", []) or [])
        raw_items.append(getattr(config, "CEREBRAS_API_KEY", None))
    elif prov == "mistral":
        raw_items.extend(getattr(config, "MISTRAL_API_KEYS", []) or [])
        raw_items.append(getattr(config, "MISTRAL_API_KEY", None))
    elif prov == "openrouter":
        raw_items.extend(getattr(config, "OPENROUTER_API_KEYS", []) or [])
        raw_items.append(getattr(config, "OPENROUTER_API_KEY", None))
    elif prov in ("cloudflare", "cloudflare_ai"):
        raw_items.extend(tok for _, tok in _get_cloudflare_account_pairs())
    seen: List[str] = []
    for item in raw_items:
        s = str(item or "").strip()
        if s and s not in seen:
            seen.append(s)
    return seen


def _get_today_utc() -> str:
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


async def _ensure_daily_usage_loaded() -> str:
    """Load today's usage metrics from DB if RAM cache is empty or rolled over to a new UTC day."""
    global _daily_api_usage, _notified_milestones, _notified_key_alerts, _last_usage_load_fail
    today = _get_today_utc()
    if _daily_api_usage.get("date") == today and _daily_api_usage.get("_hydrated", True):
        return today

    async with _LOOP_LOCKS.acquire("daily_usage"):
        if _daily_api_usage.get("date") == today:
            return today

        default_usage = {
            "date": today,
            "groq_calls": 0,
            "gemini_calls": 0,
            "nvidia_calls": 0,
            "cloudflare_calls": 0,
            "cloudflare_failed_calls": 0,
            "cloudflare_tokens": 0,
            "cloudflare_neurons": 0.0,
            "cloudflare_has_token_data": False,
            "cloudflare_last_success_ts": 0.0,
            "cloudflare_last_error": "",
            "cloudflare_last_model": "",
            "cerebras_calls": 0,
            "mistral_calls": 0,
            "openrouter_calls": 0,
            "waterfall_calls": 0,
            "db_fallback_calls": 0,
            "total_calls": 0,
            "key_calls": {},
        }
        try:
            doc = await asyncio.wait_for(api_usage_db.find_one({"date": today}), timeout=6.0)
            if doc:
                prev_cf_fail = int(_daily_api_usage.get("cloudflare_failed_calls", 0) or 0) if not _daily_api_usage.get("_hydrated", True) else 0
                prev_cf_err = str(_daily_api_usage.get("cloudflare_last_error", "") or "") if not _daily_api_usage.get("_hydrated", True) else ""
                _daily_api_usage = {
                    "date": today,
                    "_hydrated": True,
                    "groq_calls": doc.get("groq_calls", 0),
                    "gemini_calls": doc.get("gemini_calls", 0),
                    "nvidia_calls": doc.get("nvidia_calls", 0),
                    "cloudflare_calls": doc.get("cloudflare_calls", 0),
                    "cloudflare_failed_calls": max(int(doc.get("cloudflare_failed_calls", 0) or 0), prev_cf_fail),
                    "cloudflare_tokens": doc.get("cloudflare_tokens", 0),
                    "cloudflare_neurons": float(doc.get("cloudflare_neurons", 0.0) or 0.0),
                    "cloudflare_has_token_data": bool(doc.get("cloudflare_has_token_data", False)),
                    "cloudflare_last_success_ts": float(doc.get("cloudflare_last_success_ts", 0.0) or 0.0),
                    "cloudflare_last_error": str(doc.get("cloudflare_last_error", "") or "") or prev_cf_err,
                    "cloudflare_last_model": str(doc.get("cloudflare_last_model", "") or ""),
                    "cerebras_calls": doc.get("cerebras_calls", 0),
                    "mistral_calls": doc.get("mistral_calls", 0),
                    "openrouter_calls": doc.get("openrouter_calls", 0),
                    "waterfall_calls": doc.get("waterfall_calls", doc.get("waterfall_free_calls", 0)),
                    "db_fallback_calls": doc.get("db_fallback_calls", 0),
                    "total_calls": doc.get("total_calls", 0),
                    "key_calls": dict(doc.get("key_calls") or {}),
                }
                _notified_milestones = set(doc.get("notified_milestones", []))
                _notified_key_alerts = set(doc.get("notified_key_alerts", []))
            else:
                _daily_api_usage = default_usage
                _notified_milestones = set()
                _notified_key_alerts = set()
            _last_usage_load_fail = 0.0
        except Exception:
            if not _daily_api_usage or _daily_api_usage.get("date") != today:
                _daily_api_usage = dict(default_usage)
                _notified_milestones = set()
                _notified_key_alerts = set()
            _last_usage_load_fail = time.time()
        return today


def record_cloudflare_failure(error: Any = "", model: str = "") -> None:
    """Record a failed Cloudflare Workers AI attempt safely in RAM without poisoning DB hydration (T4-14)."""
    global _daily_api_usage, _notified_milestones, _notified_key_alerts
    today = _get_today_utc()
    if _daily_api_usage.get("date") != today:
        _daily_api_usage.clear()
        _daily_api_usage.update({
            "date": today,
            "_hydrated": False,
            "groq_calls": 0,
            "gemini_calls": 0,
            "nvidia_calls": 0,
            "cloudflare_calls": 0,
            "cloudflare_failed_calls": 0,
            "cloudflare_tokens": 0,
            "cloudflare_neurons": 0.0,
            "cloudflare_has_token_data": False,
            "cloudflare_last_success_ts": 0.0,
            "cloudflare_last_error": "",
            "cloudflare_last_model": "",
            "cerebras_calls": 0,
            "mistral_calls": 0,
            "openrouter_calls": 0,
            "waterfall_calls": 0,
            "db_fallback_calls": 0,
            "total_calls": 0,
            "key_calls": {},
        })
        _notified_milestones = set()
        _notified_key_alerts = set()
    _daily_api_usage["cloudflare_failed_calls"] = int(_daily_api_usage.get("cloudflare_failed_calls", 0) or 0) + 1
    safe_err = _sanitize_error_note(error)
    if safe_err:
        _daily_api_usage["cloudflare_last_error"] = safe_err
    if model:
        _daily_api_usage["cloudflare_last_model"] = str(model).strip()


async def track_api_call(
    provider: str,
    success: bool = True,
    client: Optional[Any] = None,
    api_key: Optional[str] = None,
    *,
    tokens: Optional[int] = None,
    neurons: Optional[float] = None,
    model: Optional[str] = None,
    error: Optional[str] = None,
):
    """Record a provider & per-key API request in RAM and MongoDB and check 80% / milestone alerts."""
    global _daily_api_usage
    today = await _ensure_daily_usage_loaded()

    provider_lower = provider.lower()
    prov_norm = "waterfall"
    field = "waterfall_calls"
    if "groq" in provider_lower:
        field = "groq_calls"
        prov_norm = "groq"
    elif "gemini" in provider_lower:
        field = "gemini_calls"
        prov_norm = "gemini"
    elif "nvidia" in provider_lower:
        field = "nvidia_calls"
        prov_norm = "nvidia"
    elif "cloudflare" in provider_lower:
        prov_norm = "cloudflare"
        field = "cloudflare_calls" if success else "cloudflare_failed_calls"
    elif "cerebras" in provider_lower:
        field = "cerebras_calls"
        prov_norm = "cerebras"
    elif "mistral" in provider_lower:
        field = "mistral_calls"
        prov_norm = "mistral"
    elif "openrouter" in provider_lower:
        field = "openrouter_calls"
        prov_norm = "openrouter"
    elif "waterfall" in provider_lower:
        field = "waterfall_calls"
        prov_norm = "waterfall"

    if not success and prov_norm == "cloudflare":
        _daily_api_usage["cloudflare_failed_calls"] = int(_daily_api_usage.get("cloudflare_failed_calls", 0) or 0) + 1
        safe_err = _sanitize_error_note(error)
        if safe_err:
            _daily_api_usage["cloudflare_last_error"] = safe_err
        if model:
            _daily_api_usage["cloudflare_last_model"] = str(model).strip()
        try:
            await asyncio.wait_for(api_usage_db.update_one(
                {"date": today},
                {"$inc": {"cloudflare_failed_calls": 1}},
                upsert=True,
            ), timeout=6.0)
        except Exception:
            pass
        return

    _daily_api_usage[field] = _daily_api_usage.get(field, 0) + 1
    _daily_api_usage["total_calls"] = _daily_api_usage.get("total_calls", 0) + 1
    if prov_norm == "cloudflare":
        _daily_api_usage["cloudflare_last_success_ts"] = time.time()
        _daily_api_usage["cloudflare_last_error"] = ""
        if model:
            _daily_api_usage["cloudflare_last_model"] = str(model).strip()
        if isinstance(tokens, int) and tokens > 0:
            _daily_api_usage["cloudflare_tokens"] = int(_daily_api_usage.get("cloudflare_tokens", 0) or 0) + tokens
            _daily_api_usage["cloudflare_has_token_data"] = True
        if isinstance(neurons, (int, float)) and neurons > 0:
            _daily_api_usage["cloudflare_neurons"] = round(float(_daily_api_usage.get("cloudflare_neurons", 0.0) or 0.0) + float(neurons), 3)

    key_calls = _daily_api_usage.setdefault("key_calls", {})
    safe_k_uid = ""
    if api_key and prov_norm in ("groq", "gemini", "nvidia", "cloudflare", "cerebras", "mistral", "openrouter"):
        k_uid = get_key_usage_id(prov_norm, api_key)
        safe_k_uid = k_uid.replace(".", "_")
        key_calls[safe_k_uid] = int(key_calls.get(safe_k_uid, 0)) + 1

    try:
        inc_doc: Dict[str, Any] = {field: 1, "total_calls": 1}
        if safe_k_uid:
            inc_doc[f"key_calls.{safe_k_uid}"] = 1
        if prov_norm == "cloudflare" and isinstance(tokens, int) and tokens > 0:
            inc_doc["cloudflare_tokens"] = tokens
        if prov_norm == "cloudflare" and isinstance(neurons, (int, float)) and neurons > 0:
            inc_doc["cloudflare_neurons"] = float(neurons)
        update_doc: Dict[str, Any] = {"$inc": inc_doc}
        if prov_norm == "cloudflare":
            set_doc: Dict[str, Any] = {
                "cloudflare_last_success_ts": _daily_api_usage.get("cloudflare_last_success_ts", 0.0),
                "cloudflare_last_error": "",
            }
            if model:
                set_doc["cloudflare_last_model"] = str(model).strip()
            if _daily_api_usage.get("cloudflare_has_token_data"):
                set_doc["cloudflare_has_token_data"] = True
            update_doc["$set"] = set_doc
        await asyncio.wait_for(api_usage_db.update_one(
            {"date": today},
            update_doc,
            upsert=True,
        ), timeout=6.0)
    except Exception:
        pass

    # Check pool milestones & individual API key 80%/95% alerts
    await check_and_notify_api_milestones(client=client)


def get_per_key_usage_breakdown() -> Dict[str, List[Dict[str, Any]]]:
    """Return per-key daily used, quota, remaining, percentage, and live status for every configured key."""
    key_calls = _daily_api_usage.get("key_calls") or {}
    try:
        from nexichat.ai.engine import is_key_cooling_down
    except Exception:
        def is_key_cooling_down(_k):
            return False

    out: Dict[str, List[Dict[str, Any]]] = {}
    specs = (
        ("gemini", "Gemini", GEMINI_DAILY_QUOTA),
        ("groq", "Groq", GROQ_DAILY_QUOTA),
        ("nvidia", "NVIDIA", NVIDIA_DAILY_QUOTA),
    )
    for prov_key, label, daily_limit in specs:
        entries: List[Dict[str, Any]] = []
        for idx, raw_key in enumerate(_get_provider_keys(prov_key), start=1):
            k_uid = get_key_usage_id(prov_key, raw_key)
            used = int(key_calls.get(k_uid, 0) or 0)
            left = max(0, daily_limit - used)
            used_pct = round(min((used / float(daily_limit)) * 100.0, 100.0), 1)
            left_pct = round(max(100.0 - used_pct, 0.0), 1)
            entries.append({
                "index": idx,
                "provider": prov_key,
                "provider_label": label,
                "key_uid": k_uid,
                "mask": mask_api_key(raw_key),
                "used": used,
                "limit": daily_limit,
                "remaining": left,
                "used_pct": used_pct,
                "left_pct": left_pct,
                "cooling": bool(is_key_cooling_down(raw_key)),
            })
        out[prov_key] = entries

    cf_entries: List[Dict[str, Any]] = []
    for idx, (acct_id, raw_tok) in enumerate(_get_cloudflare_account_pairs(), start=1):
        k_uid = get_key_usage_id("cloudflare", raw_tok)
        used = int(key_calls.get(k_uid, 0) or 0)
        cf_left = max(0, CLOUDFLARE_DAILY_QUOTA - used)
        cf_used_pct = round(min((used / float(CLOUDFLARE_DAILY_QUOTA)) * 100.0, 100.0), 1)
        cf_left_pct = round(max(100.0 - cf_used_pct, 0.0), 1)
        cf_entries.append({
            "index": idx,
            "provider": "cloudflare",
            "provider_label": "Cloudflare Workers AI",
            "account_mask": mask_api_key(acct_id),
            "key_uid": k_uid,
            "mask": mask_api_key(raw_tok),
            "used": used,
            "limit": CLOUDFLARE_DAILY_QUOTA,
            "remaining": cf_left,
            "used_pct": cf_used_pct,
            "left_pct": cf_left_pct,
            "cooling": bool(is_key_cooling_down(raw_tok)),
        })
    out["cloudflare"] = cf_entries
    return out


async def notify_owner_key_threshold(
    key_info: Dict[str, Any],
    threshold: int,
    stats: Dict[str, Any],
    client: Optional[Any] = None,
):
    """Alert Owner immediately when any individual API key crosses 80% (or 95%) daily quota."""
    import config
    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id:
        return
    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from nexichat import nexichat

        bot_client = nexichat if (hasattr(nexichat, "is_connected") and nexichat.is_connected) else client
        if not bot_client:
            return

        mode = await get_chatbot_mode()
        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🤖 ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ)", callback_data="cb_mode_auto"),
                InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            ],
            [
                InlineKeyboardButton("🔄 ᴏᴘᴇɴ /ᴀᴘɪ sᴛᴀᴛs", callback_data="cb_refresh_api_usage"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ])
        msg = (
            f"🚨 **ᴀᴘɪ ᴋᴇʏ {threshold}% ᴅᴀɪʟʏ ᴜsᴀɢᴇ ᴀʟᴇʀᴛ!**\n\n"
            f"• **ᴘʀᴏᴠɪᴅᴇʀ:** {key_info['provider_label']} Key `#{key_info['index']}` (`{key_info['mask']}`)\n"
            f"• **ᴜsᴇᴅ ᴛᴏᴅᴀʏ:** `{key_info['used']}` / `{key_info['limit']}` (`{key_info['used_pct']}%`)\n"
            f"• **ʀᴇᴍᴀɪɴɪɴɢ:** `{key_info['remaining']}` requests (`{key_info['left_pct']}% left`)\n"
            f"• **ᴘᴏᴏʟ ɢᴇᴍɪɴɪ:** `{stats.get('gemini_calls', 0)}/{stats.get('gemini_quota', 0)}` | **ɢʀᴏǫ:** `{stats.get('groq_calls', 0)}/{stats.get('groq_quota', 0)}`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** `{mode.upper()}`\n\n"
            f"ℹ️ __Ye key apne daily quota ke {threshold}% par pahunch chuki hai!__"
        )
        await safe_send_message(bot_client, int(owner_id), msg, reply_markup=btn, silent_errors=True)
    except Exception:
        pass


async def check_and_notify_api_milestones(client: Optional[Any] = None):
    """Check pool 10% milestones AND per-key 80%/95% daily usage alerts."""
    global _notified_milestones, _notified_key_alerts
    today = _get_today_utc()
    stats = await get_api_usage_stats()
    groq_pct = stats.get("groq_used_pct", 0.0)
    gemini_pct = stats.get("gemini_used_pct", 0.0)
    peak_pct = max(groq_pct, gemini_pct)

    for m in MILESTONES:
        if peak_pct >= m and m not in _notified_milestones:
            _notified_milestones.add(m)
            try:
                await asyncio.wait_for(api_usage_db.update_one(
                    {"date": today},
                    {"$addToSet": {"notified_milestones": m}},
                    upsert=True,
                ), timeout=6.0)
            except Exception:
                pass
            track_task(notify_owner_milestone(m, stats, client), name=f"milestone_{m}")

    # Per-key 80% & 95% daily threshold alerts
    per_key = get_per_key_usage_breakdown()
    for prov_entries in per_key.values():
        for kinfo in prov_entries:
            u_pct = float(kinfo.get("used_pct") or 0.0)
            k_uid = kinfo.get("key_uid") or ""
            for thresh in KEY_ALERT_THRESHOLDS:
                alert_token = f"{k_uid}:{thresh}"
                if u_pct >= float(thresh) and alert_token not in _notified_key_alerts:
                    _notified_key_alerts.add(alert_token)
                    try:
                        await asyncio.wait_for(api_usage_db.update_one(
                            {"date": today},
                            {"$addToSet": {"notified_key_alerts": alert_token}},
                            upsert=True,
                        ), timeout=6.0)
                    except Exception:
                        pass
                    track_task(
                        notify_owner_key_threshold(kinfo, thresh, stats, client),
                        name=f"key_alert_{k_uid}_{thresh}",
                    )


async def notify_owner_milestone(milestone: int, stats: Dict[str, Any], client: Optional[Any] = None):
    """Send real-time milestone percentage alert to owner with live stats and mode toggle buttons."""
    import config
    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id:
        return

    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from nexichat import nexichat

        bot_client = nexichat if (hasattr(nexichat, "is_connected") and nexichat.is_connected) else client
        if not bot_client:
            return

        mode = await get_chatbot_mode()
        mode_labels = {
            "auto": "🤖 ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ ғᴀʟʟʙᴀᴄᴋ)",
            "database": "🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ (ᴛᴇʟᴇɢʀᴀᴍ + ᴍᴏɴɢᴏ)",
            "api": "⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ"
        }
        mode_display = mode_labels.get(mode, mode.upper())

        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🤖 ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ)", callback_data="cb_mode_auto"),
                InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            ],
            [
                InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ", callback_data="cb_mode_api"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
            ]
        ])

        msg = (
            f"📊 **ᴀᴘɪ ᴜsᴀɢᴇ ᴍɪʟᴇsᴛᴏɴᴇ ᴀʟᴇʀᴛ - {milestone}%**\n\n"
            f"ᴅᴀɪʟʏ ᴀɪ ᴀᴘɪ ǫᴜᴏᴛᴀ ᴜsᴀɢᴇ ʜᴀs ᴄʀᴏssᴇᴅ **{milestone}%**!\n\n"
            f"✦ **ʟɪᴠᴇ ǫᴜᴏᴛᴀ ᴍᴇᴛʀɪᴄs:**\n"
            f"  • **ɢʀᴏǫ ᴀɪ:** `{stats['groq_calls']}` / `{stats['groq_quota']}` requests (`{stats['groq_used_pct']}%`)\n"
            f"  • **ɢᴏᴏɢʟᴇ ɢᴇᴍɪɴɪ:** `{stats['gemini_calls']}` / `{stats['gemini_quota']}` requests (`{stats['gemini_used_pct']}%`)\n"
            f"  • **ᴛᴏᴛᴀʟ ᴀɪ ǫᴜᴇʀɪᴇs:** `{stats['total_calls']}` requests\n"
            f"  • **ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** {mode_display}\n\n"
            f"✦ **ᴏᴡɴᴇʀ ʀᴇᴘʟʏ sᴏᴜʀᴄᴇ ᴄᴏɴᴛʀᴏʟ:**\n"
            f"ᴀᴀᴘ ᴄʜᴀʜᴇɪɴ ᴛᴏʜ ɴᴇᴇᴄʜᴇ ʙᴜᴛᴛᴏɴ ᴄʟɪᴄᴋ ᴋᴀʀᴋᴇ ʀᴇᴘʟʏ sᴏᴜʀᴄᴇ ᴛᴜʀᴀɴᴛ sᴡɪᴛᴄʜ ᴋᴀʀ sᴀᴋᴛᴇ ʜᴀɪɴ:"
        )
        await safe_send_message(bot_client, int(owner_id), msg, reply_markup=btn, silent_errors=True)
    except Exception:
        pass


async def notify_owner_api_switch(from_api: str, to_api: str, reason: str = "Rate limit / Quota reached (HTTP 429)", client: Optional[Any] = None):
    """Notify owner whenever an API fails/exhausts and switches to another provider or database."""
    global _last_switch_alert_time
    import time
    import config

    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id:
        return

    trans_key = f"{from_api}->{to_api}"
    now = time.time()
    if now - _last_switch_alert_time.get(trans_key, 0) < 120:
        return
    _last_switch_alert_time[trans_key] = now

    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from nexichat import nexichat

        bot_client = nexichat if (hasattr(nexichat, "is_connected") and nexichat.is_connected) else client
        if not bot_client:
            return

        mode = await get_chatbot_mode()
        mode_labels = {
            "auto": "🤖 ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ ғᴀʟʟʙᴀᴄᴋ)",
            "database": "🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ (ᴛᴇʟᴇɢʀᴀᴍ + ᴍᴏɴɢᴏ)",
            "api": "⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ"
        }
        mode_display = mode_labels.get(mode, mode.upper())

        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🤖 ᴀᴜᴛᴏ (ᴀᴘɪ + ᴅʙ)", callback_data="cb_mode_auto"),
                InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            ],
            [
                InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ ᴏɴʟʏ", callback_data="cb_mode_api"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
            ]
        ])

        msg = (
            f"⚠️ **ᴀɪ ᴀᴘɪ sᴡɪᴛᴄʜ ᴀʟᴇʀᴛ**\n\n"
            f"ᴀɴ ᴀɪ ᴀᴘɪ ʟɪᴍɪᴛ ᴡᴀs ʀᴇᴀᴄʜᴇᴅ ᴀɴᴅ ᴛʜᴇ sʏsᴛᴇᴍ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ sᴡɪᴛᴄʜᴇᴅ!\n\n"
            f"✦ **ᴘʀᴇᴠɪᴏᴜs ᴀᴘɪ:** `{from_api}`\n"
            f"✦ **ʀᴇᴀsᴏɴ:** {reason}\n"
            f"🔄 **sᴡɪᴛᴄʜᴇᴅ ᴛᴏ:** `{to_api}`\n\n"
            f"✦ **ᴀᴄᴛɪᴠᴇ ᴍᴏᴅᴇ:** {mode_display}\n\n"
            f"ℹ️ **ᴀᴜᴛᴏ-ᴄᴏɴᴛɪɴᴜɪᴛʏ:** sʏsᴛᴇᴍ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ ᴀᴀᴘᴋᴇ sᴇᴛ ᴋɪʏᴇ ʜᴜʏᴇ **{mode_display}** ᴘᴀʀ ᴄᴏɴᴛɪɴᴜᴇ ᴋᴀʀ ʀᴀʜᴀ ʜᴀɪ. ᴀɢᴀʀ ᴀᴀᴘ ᴏғғʟɪɴᴇ ʏᴀ ʙᴜsʏ ʜᴀɪɴ ᴛᴏʜ ᴀᴀᴘᴋᴏ ᴋᴏɪ ʙᴜᴛᴛᴏɴ ᴄʟɪᴄᴋ ᴋᴀʀɴᴇ ᴋɪ ᴢᴀʀᴏᴏʀᴀᴛ ɴᴀʜɪ ʜᴀɪ.\n\n"
            f"✦ **ᴍᴀɴᴜᴀʟ ᴄᴏɴᴛʀᴏʟ (ᴏᴘᴛɪᴏɴᴀʟ):**\n"
            f"ᴀᴀᴘ ᴄʜᴀʜᴇɪɴ ᴛᴏʜ ɴᴇᴇᴄʜᴇ ᴅɪʏᴇ ɢᴀʏᴇ ʙᴜᴛᴛᴏɴs sᴇ ʀᴇᴘʟʏ ᴍᴏᴅᴇ ᴍᴀɴᴜᴀʟʟʏ ᴄʜᴀɴɢᴇ ᴋᴀʀ sᴀᴋᴛᴇ ʜᴀɪɴ:"
        )
        await safe_send_message(bot_client, int(owner_id), msg, reply_markup=btn, silent_errors=True)
    except Exception:
        pass


async def track_db_fallback_call():
    """Record a fallback to the offline learned database when APIs reach quota limit."""
    global _daily_api_usage
    today = await _ensure_daily_usage_loaded()

    _daily_api_usage["db_fallback_calls"] = _daily_api_usage.get("db_fallback_calls", 0) + 1

    try:
        await asyncio.wait_for(api_usage_db.update_one(
            {"date": today},
            {"$inc": {"db_fallback_calls": 1}},
            upsert=True
        ), timeout=6.0)
    except Exception:
        pass


AI_RUNTIME_STATE_DATE_KEY = "__ai_runtime_state__"


async def save_ai_runtime_state(state: Dict[str, Any]) -> bool:
    """Persist hashed AI key cooldowns/strikes, dead models, and EWMA latencies across restarts."""
    if not isinstance(state, dict):
        return False
    payload = {
        "date": AI_RUNTIME_STATE_DATE_KEY,
        "cooldowns": dict(state.get("cooldowns") or {}),
        "model_cooldowns": dict(state.get("model_cooldowns") or {}),
        "strikes": dict(state.get("strikes") or {}),
        "dead_models": dict(state.get("dead_models") or {}),
        "model_perf": dict(state.get("model_perf") or {}),
        "updated_at": float(state.get("updated_at") or time.time()),
    }
    try:
        await asyncio.wait_for(api_usage_db.update_one(
            {"date": AI_RUNTIME_STATE_DATE_KEY},
            {"$set": payload},
            upsert=True,
        ), timeout=6.0)
        return True
    except Exception as e:
        logger.debug(f"AI runtime state save notice: {e}")
        return False


async def load_ai_runtime_state() -> Dict[str, Any]:
    """Load persisted hashed AI key cooldowns/strikes, dead models, and EWMA latencies."""
    try:
        doc = await asyncio.wait_for(api_usage_db.find_one({"date": AI_RUNTIME_STATE_DATE_KEY}), timeout=6.0)
        if isinstance(doc, dict):
            return {
                "cooldowns": dict(doc.get("cooldowns") or {}),
                "model_cooldowns": dict(doc.get("model_cooldowns") or {}),
                "strikes": dict(doc.get("strikes") or {}),
                "dead_models": dict(doc.get("dead_models") or {}),
                "model_perf": dict(doc.get("model_perf") or {}),
                "updated_at": float(doc.get("updated_at") or 0.0),
            }
    except Exception as e:
        logger.debug(f"AI runtime state load notice: {e}")
    return {}


async def get_api_usage_stats() -> Dict[str, Any]:
    """Calculate live usage counts and remaining percentage for today."""
    today = await _ensure_daily_usage_loaded()

    groq_calls = _daily_api_usage.get("groq_calls", 0)
    gemini_calls = _daily_api_usage.get("gemini_calls", 0)
    nvidia_calls = _daily_api_usage.get("nvidia_calls", 0)
    cloudflare_calls = _daily_api_usage.get("cloudflare_calls", 0)
    cloudflare_failed_calls = _daily_api_usage.get("cloudflare_failed_calls", 0)
    cloudflare_tokens = _daily_api_usage.get("cloudflare_tokens", 0)
    cloudflare_neurons = round(float(_daily_api_usage.get("cloudflare_neurons", 0.0) or 0.0), 2)
    cloudflare_has_token_data = bool(_daily_api_usage.get("cloudflare_has_token_data", False))
    cloudflare_last_success_ts = float(_daily_api_usage.get("cloudflare_last_success_ts", 0.0) or 0.0)
    cloudflare_last_error = str(_daily_api_usage.get("cloudflare_last_error", "") or "")
    cerebras_calls = _daily_api_usage.get("cerebras_calls", 0)
    mistral_calls = _daily_api_usage.get("mistral_calls", 0)
    openrouter_calls = _daily_api_usage.get("openrouter_calls", 0)
    waterfall_calls = _daily_api_usage.get("waterfall_calls", 0)
    db_fallback_calls = _daily_api_usage.get("db_fallback_calls", 0)
    total_calls = _daily_api_usage.get("total_calls", 0)

    import config
    cf_pairs = _get_cloudflare_account_pairs()
    cf_model = str(_daily_api_usage.get("cloudflare_last_model") or getattr(config, "CLOUDFLARE_AI_MODEL", None) or "@cf/meta/llama-3.3-70b-instruct-fp8-fast").strip()
    groq_keys = [k for k in (getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])) if k]
    gemini_keys = [k for k in (getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])) if k]
    nvidia_keys = [k for k in _get_provider_keys("nvidia") if k]
    cerebras_keys = [k for k in _get_provider_keys("cerebras") if k]
    mistral_keys = [k for k in _get_provider_keys("mistral") if k]
    openrouter_keys = [k for k in _get_provider_keys("openrouter") if k]

    groq_quota = len(groq_keys) * GROQ_DAILY_QUOTA
    gemini_quota = len(gemini_keys) * GEMINI_DAILY_QUOTA
    nvidia_quota = len(nvidia_keys) * NVIDIA_DAILY_QUOTA
    cf_quota = len(cf_pairs) * CLOUDFLARE_DAILY_QUOTA
    cf_neurons_quota = len(cf_pairs) * CLOUDFLARE_DAILY_NEURONS

    groq_used_pct = round(min((groq_calls / groq_quota) * 100, 100.0), 1) if groq_quota > 0 else 0.0
    groq_left_pct = round(max(100.0 - groq_used_pct, 0.0), 1) if groq_quota > 0 else 0.0

    gemini_used_pct = round(min((gemini_calls / gemini_quota) * 100, 100.0), 1) if gemini_quota > 0 else 0.0
    gemini_left_pct = round(max(100.0 - gemini_used_pct, 0.0), 1) if gemini_quota > 0 else 0.0

    nvidia_used_pct = round(min((nvidia_calls / nvidia_quota) * 100, 100.0), 1) if nvidia_quota > 0 else 0.0
    nvidia_left_pct = round(max(100.0 - nvidia_used_pct, 0.0), 1) if nvidia_quota > 0 else 0.0

    cf_used_pct = round(min((cloudflare_calls / cf_quota) * 100, 100.0), 1) if cf_quota > 0 else 0.0
    cf_left_pct = round(max(100.0 - cf_used_pct, 0.0), 1) if cf_quota > 0 else 0.0

    total_daily_quota = (
        (len(gemini_keys) * GEMINI_DAILY_QUOTA)
        + (len(groq_keys) * GROQ_DAILY_QUOTA)
        + nvidia_quota
        + cf_quota
        + (len(cerebras_keys) * CEREBRAS_DAILY_QUOTA)
        + (len(mistral_keys) * MISTRAL_DAILY_QUOTA)
        + (len(openrouter_keys) * OPENROUTER_DAILY_QUOTA)
    )
    pool_calls_tracked = (
        gemini_calls + groq_calls + nvidia_calls + cloudflare_calls
        + cerebras_calls + mistral_calls + openrouter_calls
    )
    if total_daily_quota > 0:
        total_used_pct = round(min((pool_calls_tracked / total_daily_quota) * 100, 100.0), 1)
        total_left_pct = round(max(100.0 - total_used_pct, 0.0), 1)
        total_remaining_quota = max(0, total_daily_quota - pool_calls_tracked)
    else:
        total_used_pct, total_left_pct, total_remaining_quota = 0.0, 100.0, 0

    configured_exhausted = []
    if groq_keys:
        configured_exhausted.append(groq_used_pct >= 100.0)
    if gemini_keys:
        configured_exhausted.append(gemini_used_pct >= 100.0)
    if nvidia_keys:
        configured_exhausted.append(nvidia_used_pct >= 100.0)
    if cf_pairs:
        configured_exhausted.append(cf_used_pct >= 100.0)
    is_limit_reached = bool(configured_exhausted) and all(configured_exhausted)
    status_label = "🔴 ʟɪᴍɪᴛ ʀᴇᴀᴄʜᴇᴅ (ᴅʙ ғᴀʟʟʙᴀᴄᴋ ᴀᴄᴛɪᴠᴇ)" if is_limit_reached else "🟢 sᴛᴀɴᴅʙʏ (ʟɪᴠᴇ ᴀᴘɪs ᴏɴʟɪɴᴇ)"

    return {
        "date": today,
        "groq_calls": groq_calls,
        "groq_quota": groq_quota,
        "groq_used_pct": groq_used_pct,
        "groq_left_pct": groq_left_pct,
        "gemini_calls": gemini_calls,
        "gemini_quota": gemini_quota,
        "gemini_used_pct": gemini_used_pct,
        "gemini_left_pct": gemini_left_pct,
        "nvidia_calls": nvidia_calls,
        "nvidia_keys": len(nvidia_keys),
        "nvidia_quota": nvidia_quota,
        "nvidia_used_pct": nvidia_used_pct,
        "nvidia_left_pct": nvidia_left_pct,
        "cloudflare_calls": cloudflare_calls,
        "cloudflare_quota": cf_quota,
        "cloudflare_used_pct": cf_used_pct,
        "cloudflare_left_pct": cf_left_pct,
        "cloudflare_failed_calls": cloudflare_failed_calls,
        "cloudflare_tokens": cloudflare_tokens,
        "cloudflare_neurons": cloudflare_neurons,
        "cloudflare_neurons_quota": cf_neurons_quota,
        "cloudflare_has_token_data": cloudflare_has_token_data,
        "cloudflare_last_success_ts": cloudflare_last_success_ts,
        "cloudflare_last_error": cloudflare_last_error,
        "cloudflare_model": cf_model,
        "cloudflare_accounts": len(cf_pairs),
        "cerebras_calls": cerebras_calls,
        "mistral_calls": mistral_calls,
        "openrouter_calls": openrouter_calls,
        "waterfall_calls": waterfall_calls,
        "db_fallback_calls": db_fallback_calls,
        "total_calls": total_calls,
        "total_daily_quota": total_daily_quota,
        "total_remaining_quota": total_remaining_quota,
        "total_used_pct": total_used_pct,
        "total_left_pct": total_left_pct,
        "status": status_label
    }


def _ping_groq_key(key: str) -> tuple:
    """Test a Groq key with standard models endpoint."""
    t0 = time.perf_counter()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Authorization": f"Bearer {key}"
    }
    req = urllib.request.Request("https://api.groq.com/openai/v1/models", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            ms = round((time.perf_counter() - t0) * 1000)
            return resp.status == 200, ms
    except Exception:
        return False, 0


def _ping_gemini_key(key: str) -> tuple:
    """Test a Gemini key with models endpoint via header auth."""
    t0 = time.perf_counter()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "x-goog-api-key": key,
    }
    url = "https://generativelanguage.googleapis.com/v1beta/models"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            ms = round((time.perf_counter() - t0) * 1000)
            return resp.status == 200, ms
    except Exception:
        return False, 0


def _ping_cloudflare_account(account_id: str, token: str) -> tuple:
    """Safely check Cloudflare Workers AI account+token via model catalog (0 inference credits spent)."""
    t0 = time.perf_counter()
    if not account_id or not token:
        return "CONFIGURATION MISSING", 0
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Authorization": f"Bearer {token}",
    }
    url = f"https://api.cloudflare.com/client/v4/accounts/{urllib.parse.quote(str(account_id), safe='')}/ai/models/search?per_page=1"
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            ms = round((time.perf_counter() - t0) * 1000)
            if resp.status != 200:
                return "OFFLINE", 0
            raw = resp.read(65536).decode("utf-8", errors="ignore")
            try:
                data = json.loads(raw) if raw.strip().startswith("{") else {}
                if isinstance(data, dict) and data.get("success") is True:
                    return "ONLINE", ms
                return "OFFLINE", 0
            except Exception:
                compact = raw.replace(" ", "").lower()
                if raw.lstrip().startswith("{") and '"success":true' in compact:
                    return "ONLINE", ms
                return "OFFLINE", 0
    except urllib.error.HTTPError as e:
        code = int(getattr(e, "code", 0) or 0)
        if code in (401, 403):
            return "INVALID KEY", 0
        if code == 429:
            return "RATE LIMITED", 0
        if code == 400:
            try:
                err_raw = e.read(512).decode("utf-8", errors="ignore").lower()
                if any(tok in err_raw for tok in ("9106", "10000", "10001", "authentication error", "authentication failed")):
                    return "INVALID KEY", 0
            except Exception:
                pass
        return "OFFLINE", 0
    except Exception:
        return "OFFLINE", 0


def _ping_nvidia_key(key: str) -> tuple:
    """Test an NVIDIA NIM API key with models endpoint."""
    t0 = time.perf_counter()
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
        "Authorization": f"Bearer {key}",
    }
    req = urllib.request.Request("https://integrate.api.nvidia.com/v1/models", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3.5) as resp:
            ms = round((time.perf_counter() - t0) * 1000)
            return resp.status == 200, ms
    except Exception:
        return False, 0


def _ping_waterfall() -> tuple:
    """Ping live Pollinations /models API JSON endpoint (never HTML docs page)."""
    t0 = time.perf_counter()
    headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"}
    req = urllib.request.Request("https://text.pollinations.ai/models", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=3.0) as resp:
            if resp.status != 200:
                return False, 0
            raw = resp.read(2048).decode("utf-8", errors="ignore").strip()
            data = json.loads(raw) if raw.startswith("[") else None
            if not (isinstance(data, list) and len(data) > 0):
                return False, 0
            ms = round((time.perf_counter() - t0) * 1000)
            return True, ms
    except Exception:
        return False, 0


async def ping_mongodb_health() -> Tuple[Any, int]:
    """
    Truthful, resilient MongoDB Atlas health check:
    - Returns ('in_memory', 0) when using InMemoryDatabase (never fakes Atlas online).
    - Tries Motor async admin/db ping with 4.5s timeout first, then sync mongodb/mongo fallbacks.
    """
    try:
        from nexichat import db, mongodb
    except Exception:
        return False, 0

    try:
        import nexichat as _nx
        mongo_cli = getattr(_nx, "mongo", None)
    except Exception:
        mongo_cli = None

    if getattr(db, "is_in_memory", None) is True:
        return "in_memory", 0

    try:
        admin_db = getattr(getattr(db, "client", None), "admin", None)
        if admin_db is not None and hasattr(admin_db, "command"):
            t0 = time.perf_counter()
            await asyncio.wait_for(admin_db.command("ping"), timeout=4.5)
            return True, round((time.perf_counter() - t0) * 1000)
        if hasattr(db, "command"):
            t0 = time.perf_counter()
            res = db.command("ping")
            if hasattr(res, "__await__"):
                await asyncio.wait_for(res, timeout=4.5)
            return True, round((time.perf_counter() - t0) * 1000)
    except Exception as e:
        logger.debug(f"Async MongoDB ping failed cleanly, trying sync fallback: {e}")

    for sync_target in (mongo_cli.admin if getattr(mongo_cli, "admin", None) is not None else None, mongodb):
        if sync_target is not None and getattr(sync_target, "is_in_memory", None) is not True and hasattr(sync_target, "command"):
            try:
                t0 = time.perf_counter()
                await asyncio.wait_for(asyncio.to_thread(sync_target.command, "ping"), timeout=4.5)
                return True, round((time.perf_counter() - t0) * 1000)
            except Exception as e:
                logger.debug(f"Sync MongoDB ping notice: {e}")

    return False, 0


async def check_live_ai_apis() -> Dict[str, Any]:
    """
    Perform ultra-fast, concurrent real-time health and latency pings across all configured AI providers.
    Uses asyncio.to_thread and asyncio.gather for non-blocking execution.
    """
    global _cf_live_health_cache

    groq_keys = _get_provider_keys("groq")
    gemini_keys = _get_provider_keys("gemini")
    nvidia_keys = _get_provider_keys("nvidia")
    cf_pairs = _get_cloudflare_account_pairs()

    groq_tasks = [asyncio.to_thread(_ping_groq_key, k) for k in groq_keys]
    gemini_tasks = [asyncio.to_thread(_ping_gemini_key, k) for k in gemini_keys]
    nvidia_tasks = [asyncio.to_thread(_ping_nvidia_key, k) for k in nvidia_keys]
    cf_tasks = [asyncio.to_thread(_ping_cloudflare_account, acct, tok) for acct, tok in cf_pairs]
    waterfall_task = asyncio.to_thread(_ping_waterfall)

    # Honest MongoDB ping (never fake online when using In-Memory DB or unreachable)
    mongo_task = ping_mongodb_health()

    all_tasks = [
        asyncio.gather(*groq_tasks, return_exceptions=True) if groq_tasks else asyncio.sleep(0, result=[]),
        asyncio.gather(*gemini_tasks, return_exceptions=True) if gemini_tasks else asyncio.sleep(0, result=[]),
        waterfall_task,
        mongo_task,
        asyncio.gather(*nvidia_tasks, return_exceptions=True) if nvidia_tasks else asyncio.sleep(0, result=[]),
        asyncio.gather(*cf_tasks, return_exceptions=True) if cf_tasks else asyncio.sleep(0, result=[]),
    ]

    def _safe_pairs(items):
        if isinstance(items, BaseException) or not isinstance(items, (list, tuple)):
            return []
        return [x if isinstance(x, tuple) and len(x) == 2 else (False, 0) for x in items]

    try:
        res = await asyncio.gather(*all_tasks, return_exceptions=True)
        groq_res = _safe_pairs(res[0])
        gemini_res = _safe_pairs(res[1])
        waterfall_res = res[2] if isinstance(res[2], tuple) and len(res[2]) == 2 else (False, 0)
        mongo_ok, mongo_ms = res[3] if isinstance(res[3], tuple) and len(res[3]) == 2 else (False, 0)
        nvidia_res = _safe_pairs(res[4])
        cf_res = _safe_pairs(res[5])
    except Exception:
        groq_res, gemini_res, waterfall_res, (mongo_ok, mongo_ms), nvidia_res, cf_res = [], [], (False, 0), (False, 0), [], []

    groq_active = sum(1 for ok, _ in groq_res if ok)
    groq_latencies = [ms for ok, ms in groq_res if ok]
    groq_avg_ms = round(sum(groq_latencies) / len(groq_latencies)) if groq_latencies else 0

    gemini_active = sum(1 for ok, _ in gemini_res if ok)
    gemini_latencies = [ms for ok, ms in gemini_res if ok]
    gemini_avg_ms = round(sum(gemini_latencies) / len(gemini_latencies)) if gemini_latencies else 0

    nvidia_active = sum(1 for ok, _ in nvidia_res if ok)
    nvidia_latencies = [ms for ok, ms in nvidia_res if ok]
    nvidia_avg_ms = round(sum(nvidia_latencies) / len(nvidia_latencies)) if nvidia_latencies else 0

    cf_active = sum(1 for st, _ in cf_res if st == "ONLINE")
    cf_invalid = sum(1 for st, _ in cf_res if st == "INVALID KEY")
    cf_rl = sum(1 for st, _ in cf_res if st == "RATE LIMITED")
    cf_latencies = [ms for st, ms in cf_res if st == "ONLINE"]
    cf_avg_ms = round(sum(cf_latencies) / len(cf_latencies)) if cf_latencies else 0

    if not cf_pairs:
        cf_state = "CONFIGURATION MISSING"
        cf_status_text = "⚪ ᴄᴏɴғɪɢᴜʀᴀᴛɪᴏɴ ᴍɪssɪɴɢ"
    elif cf_active > 0:
        cf_state = "ONLINE"
        cf_status_text = f"🟢 ᴏɴʟɪɴᴇ ({cf_avg_ms}ms)"
    elif cf_rl > 0:
        cf_state = "RATE LIMITED"
        cf_status_text = "🟡 ʀᴀᴛᴇ ʟɪᴍɪᴛᴇᴅ"
    elif cf_invalid > 0 and cf_invalid == len(cf_pairs):
        cf_state = "INVALID KEY"
        cf_status_text = "🔴 ɪɴᴠᴀʟɪᴅ ᴋᴇʏ"
    else:
        cf_state = "OFFLINE"
        cf_status_text = "🔴 ᴏғғʟɪɴᴇ"

    cf_payload = {
        "total": len(cf_pairs),
        "active": cf_active,
        "invalid": cf_invalid,
        "rate_limited": cf_rl,
        "avg_ms": cf_avg_ms,
        "state": cf_state,
        "status": cf_status_text,
        "checked_ts": time.time(),
    }
    _cf_live_health_cache = dict(cf_payload)

    waterfall_ok, waterfall_ms = waterfall_res

    if mongo_ok == "in_memory":
        mongo_status = "🟡 ɪɴ-ᴍᴇᴍᴏʀʏ (ɴᴏ ᴍᴏɴɢᴏ)"
    elif mongo_ok is True:
        mongo_status = f"🟢 ᴄᴏɴɴᴇᴄᴛᴇᴅ ({mongo_ms}ms)"
    else:
        mongo_status = "🔴 ᴏғғʟɪɴᴇ"

    return {
        "groq": {
            "total": len(groq_keys),
            "active": groq_active,
            "avg_ms": groq_avg_ms,
            "status": f"🟢 ᴏɴʟɪɴᴇ ({groq_avg_ms}ms)" if groq_active > 0 else ("⚪ ɴᴏ ᴋᴇʏs" if not groq_keys else "🔴 ᴏғғʟɪɴᴇ")
        },
        "gemini": {
            "total": len(gemini_keys),
            "active": gemini_active,
            "avg_ms": gemini_avg_ms,
            "status": f"🟢 ᴏɴʟɪɴᴇ ({gemini_avg_ms}ms)" if gemini_active > 0 else ("⚪ ɴᴏ ᴋᴇʏs" if not gemini_keys else "🔴 ᴏғғʟɪɴᴇ")
        },
        "nvidia": {
            "total": len(nvidia_keys),
            "active": nvidia_active,
            "avg_ms": nvidia_avg_ms,
            "status": f"🟢 ᴏɴʟɪɴᴇ ({nvidia_avg_ms}ms)" if nvidia_active > 0 else ("⚪ sᴛᴀɴᴅʙʏ" if not nvidia_keys else "🔴 ᴏғғʟɪɴᴇ")
        },
        "cloudflare": cf_payload,
        "waterfall": {
            "status": f"🟢 ᴏɴʟɪɴᴇ ({waterfall_ms}ms)" if waterfall_ok else "🔴 ᴏғғʟɪɴᴇ"
        },
        "mongo": {
            "status": mongo_status,
            "ping_ms": mongo_ms if mongo_ok is True else 0
        }
    }

from nexichat.database.api_dashboards import (
    _build_live_shield_and_surplus_block as _build_live_shield_and_surplus_block,
    format_api_usage_dashboard as format_api_usage_dashboard,
    format_mode_dashboard as format_mode_dashboard,
)
from nexichat.database.hinglish_normalizer import (
    _RE_REPEAT2 as _RE_REPEAT2,
    _RE_REPEAT3 as _RE_REPEAT3,
    _RE_NON_WORD as _RE_NON_WORD,
    _canon_token as _canon_token,
)
