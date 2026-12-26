"""Helper functions for applying UserGraphRecord updates & async cache-miss merges (REG-110-2, T4-8)."""

from __future__ import annotations

import asyncio
import inspect
import time
from typing import Any, Callable, Dict, List, Optional

from nexichat.brain.compression import compress_chat_blob, decompress_chat_blob
from nexichat.brain.memory.pyramid import rebuild_master_profile
from nexichat.storage_engine.graph_models import UserGraphRecord, compute_stage_from_trust
from nexichat.storage_engine.graph_snapshots import prepare_flush_doc

_BG_TASKS: set = set()
_USER_ASYNC_LOCKS: Dict[tuple, Any] = {}
_FIELD_MAP = (
    ("name", "name"), ("family_updates", "family_graph"), ("group_title", "seen_groups"),
    ("dm_summary", "dm_summary"), ("mood", "last_mood"), ("new_facts", "distilled_facts"),
    ("archive_messages", "archived_blob"),
)


def apply_user_upsert_fields(
    rec: UserGraphRecord, *, name: Optional[str] = None, trust_delta: int = 0,
    family_updates: Optional[Dict[str, str]] = None, group_title: Optional[str] = None,
    dm_summary: Optional[str] = None, mood: Optional[str] = None,
    new_facts: Optional[List[str]] = None, archive_messages: Optional[List[Dict[str, Any]]] = None,
) -> UserGraphRecord:
    """Apply explicit field mutations to a UserGraphRecord (distinguishing None vs empty clear; T4-8)."""
    if name is not None:
        rec.name = str(name).strip()[:64]
    if trust_delta:
        rec.trust_score = max(0, min(100, rec.trust_score + int(trust_delta)))
        rec.rel_stage = compute_stage_from_trust(rec.trust_score)
    if family_updates is not None:
        if not family_updates:
            rec.family_graph = {}
        else:
            for k, v in family_updates.items():
                if k and v:
                    rec.family_graph[str(k).strip().lower()[:24]] = str(v).strip()[:80]
    if group_title is not None:
        gt = str(group_title).strip()[:60]
        if gt and gt not in rec.seen_groups:
            rec.seen_groups = [*rec.seen_groups, gt][-20:]
    if dm_summary is not None:
        rec.dm_summary = str(dm_summary).strip()[:320]
    if mood is not None:
        rec.last_mood = str(mood).strip()[:32]
    if new_facts is not None:
        if not new_facts:
            rec.distilled_facts = []
        else:
            cleaned = [str(f).strip()[:160] for f in new_facts if str(f).strip()]
            rec.distilled_facts = list(dict.fromkeys([*rec.distilled_facts, *cleaned]))[-25:]
    if archive_messages is not None:
        if not archive_messages:
            rec.archived_blob = ""
        else:
            prev = decompress_chat_blob(rec.archived_blob) if rec.archived_blob else []
            merged_msgs = [*(prev if isinstance(prev, list) else []), *archive_messages][-200:]
            rec.archived_blob = compress_chat_blob(merged_msgs)
    rec.master_profile = rebuild_master_profile(rec)
    rec.updated_at = time.time()
    return rec


def _get_uid_async_lock(uid: int) -> asyncio.Lock:
    try:
        loop_id = id(asyncio.get_running_loop())
    except RuntimeError:
        loop_id = 0
    key = (loop_id, int(uid))
    if key not in _USER_ASYNC_LOCKS:
        if len(_USER_ASYNC_LOCKS) > 4096:
            _USER_ASYNC_LOCKS.clear()
        _USER_ASYNC_LOCKS[key] = asyncio.Lock()
    return _USER_ASYNC_LOCKS[key]


def _make_write_done_cb(store: Any, mongo_shard_router: Any, uid: int, shard_idx: int) -> Callable[[bool], None]:
    def _on_done(ok_flag: bool) -> None:
        mongo_shard_router.record_shard_io(uid, is_write=True, ok=ok_flag, shard_idx=shard_idx)
        if ok_flag:
            with store._lock:
                store._dirty_ids.discard(uid)
                store._dirty_pin.pop(uid, None)
    return _on_done


async def async_load_merge_and_write(
    target_db: Any, uid: int, *, cache: Dict[int, UserGraphRecord],
    lock: Any, kwargs: Dict[str, Any], on_done: Callable[[bool], None],
) -> UserGraphRecord:
    """Load existing doc from async DB under per-user serialization before applying deltas (REG-110-2, T4-8)."""
    async with _get_uid_async_lock(uid):
        try:
            with lock:
                cached = cache.get(uid)
            if cached is not None:
                base = cached
            else:
                res = target_db["user_graph"].find_one({"user_id": uid})
                doc = await asyncio.wait_for(res, timeout=5.0) if inspect.isawaitable(res) else res
                base = UserGraphRecord.from_doc(doc) if isinstance(doc, dict) else UserGraphRecord(user_id=uid)
            apply_user_upsert_fields(base, **kwargs)
            with lock:
                cache[uid] = base
            full_doc = base.to_doc()
            set_doc: Dict[str, Any] = {"user_id": uid, "master_profile": full_doc["master_profile"], "updated_at": full_doc["updated_at"]}
            if kwargs.get("trust_delta"):
                set_doc["trust_score"], set_doc["rel_stage"] = full_doc["trust_score"], full_doc["rel_stage"]
            for kw_key, doc_key in _FIELD_MAP:
                if kwargs.get(kw_key) is not None:
                    set_doc[doc_key] = full_doc[doc_key]
            upd = target_db["user_graph"].update_one({"user_id": uid}, {"$set": set_doc}, upsert=True)
            if inspect.isawaitable(upd):
                await asyncio.wait_for(upd, timeout=5.0)
            on_done(True)
            return base
        except Exception:
            on_done(False)
            raise


def flush_dirty_batch_sync(store: Any, mongo_shard_router: Any, dispatch_fn: Any, *, max_batch: int = 100) -> int:
    with store._lock:
        batch = list(store._dirty_ids)[: max(1, int(max_batch))]
    if not batch:
        return 0
    flushed = 0
    for uid in batch:
        with store._lock:
            rec = store._cache.get(uid) or store._dirty_pin.get(uid)
        shard_idx, target_db = mongo_shard_router.get_db_with_index(uid) if rec is not None else (0, None)
        if rec is None or target_db is None:
            if rec is None:
                with store._lock:
                    store._dirty_ids.discard(uid)
                    store._dirty_pin.pop(uid, None)
            continue
        try:
            confirmed = [False]

            def _on_flush_done(ok_flag: bool, _u: int = uid, _s: int = shard_idx, _c=confirmed) -> None:
                mongo_shard_router.record_shard_io(_u, is_write=True, ok=ok_flag, shard_idx=_s)
                with store._lock:
                    if ok_flag:
                        _c[0] = True
                        store._dirty_ids.discard(_u)
                        store._dirty_pin.pop(_u, None)
                    elif hasattr(store._dirty_ids, "rotate_back"):
                        store._dirty_ids.rotate_back(_u)

            dispatch_fn(target_db["user_graph"].update_one({"user_id": uid}, {"$set": prepare_flush_doc(rec)}, upsert=True), on_complete=_on_flush_done)
            if confirmed[0]:
                flushed += 1
        except Exception:
            pass
    if flushed > 0:
        store._flushes_total += 1
        store._docs_flushed_total += flushed
    return flushed


def fetch_user_sync(store: Any, uid: int, mongo_shard_router: Any, close_fn: Any, dispatch_fn: Any, *, mongo_db: Any = None) -> Optional[UserGraphRecord]:
    if uid in store._cache:
        return store._cache[uid]
    target_db = mongo_db if mongo_db is not None else mongo_shard_router.get_db_for_user(uid)
    legacy_db = mongo_shard_router.get_legacy_db_for_user(uid) if mongo_db is None else None
    fallback_db = mongo_shard_router.get_primary_fallback_db() if mongo_db is None else None
    seen_dbs: set[int] = set()
    for db, should_migrate in ((target_db, False), (legacy_db, True), (fallback_db, True)):
        if db is None or id(db) in seen_dbs:
            continue
        seen_dbs.add(id(db))
        try:
            doc = close_fn(db["user_graph"].find_one({"user_id": uid}))
            if isinstance(doc, dict):
                rec = UserGraphRecord.from_doc(doc)
                store._cache[uid] = rec
                if should_migrate and target_db is not None:
                    try:
                        dispatch_fn(target_db["user_graph"].update_one({"user_id": uid}, {"$set": rec.to_doc()}, upsert=True))
                    except Exception:
                        pass
                return rec
        except Exception:
            pass
    return None


def _await_coro_for_count(coro: Any, timeout_s: float = 8.0) -> Any:
    try:
        asyncio.get_running_loop()
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            return pool.submit(asyncio.run, asyncio.wait_for(coro, timeout=timeout_s)).result(timeout=timeout_s + 2.0)
    except RuntimeError:
        return asyncio.run(asyncio.wait_for(coro, timeout=timeout_s))


def clear_user_everywhere(store: Any, uid: int, mongo_shard_router: Any, dispatch_fn: Any, *, bot_id: Any = 0) -> int:
    _bstr = "" if bot_id is None else str(bot_id).strip().lower()
    _is_clone = bot_id is not None and _bstr not in ("", "0", "main")
    _norm_bid = (int(bot_id) if _bstr.lstrip("-").isdigit() else str(bot_id).strip()) if _is_clone else ("main" if bot_id is not None else None)
    with store._lock:
        if not _is_clone:
            store._cache.pop(uid, None)
            store._dirty_ids.discard(uid)
            store._dirty_pin.pop(uid, None)
        elif hasattr(store, "_bot_cache"):
            store._bot_cache.pop((_norm_bid, uid), None)
    _, shard_db = mongo_shard_router.get_db_with_index(uid)
    seen_dbs, failed, deleted_total = [], False, 0
    _main_or = [{"bot_id": {"$exists": False}}, {"bot_id": None}, {"bot_id": ""}, {"bot_id": 0}, {"bot_id": "0"}, {"bot_id": "main"}]
    _del_filter = {"user_id": uid, "bot_id": _norm_bid} if _is_clone else ({"user_id": uid} if bot_id is None else {"user_id": uid, "$or": _main_or})
    for target_db in (shard_db, mongo_shard_router.get_legacy_db_for_user(uid), mongo_shard_router.get_primary_fallback_db()):
        if target_db is None or any(target_db is prev for prev in seen_dbs):
            continue
        seen_dbs.append(target_db)
        try:
            col = target_db["user_graph"]
            _attr = "_data" if isinstance(getattr(col, "_data", None), list) else ("_docs" if isinstance(getattr(col, "_docs", None), list) else None)
            if _attr:
                _rows = getattr(col, _attr)
                _kept = [d for d in _rows if not (isinstance(d, dict) and int(d.get("user_id") or 0) == uid and ((str(d.get("bot_id") or "") == str(_norm_bid)) if _is_clone else (True if bot_id is None else d.get("bot_id") in (None, "", 0, "0", "main"))))]
                setattr(col, _attr, _kept)
                deleted_total += max(0, len(_rows) - len(_kept))
            else:
                res = col.delete_many(_del_filter)
                if inspect.isawaitable(res):
                    res = _await_coro_for_count(res)
                if hasattr(res, "deleted_count"):
                    deleted_total += int(getattr(res, "deleted_count", 0) or 0)
        except Exception:
            failed = True
    if not _is_clone and isinstance(getattr(store, "_pending_degraded_deletes", None), set):
        with store._lock:
            (store._pending_degraded_deletes.add(uid) if (not seen_dbs or failed) else store._pending_degraded_deletes.discard(uid))
    return deleted_total


def run_upsert_user(store: Any, user_id: int, fields: Dict[str, Any], mongo_shard_router: Any, dispatch_fn: Any, *, mongo_db: Any = None, immediate_write: bool = False) -> UserGraphRecord:
    uid = int(user_id)
    shard_idx, target_db = (0, mongo_db) if mongo_db is not None else mongo_shard_router.get_db_with_index(uid)
    was_cached = uid in store._cache
    is_async_db = bool(target_db is not None and getattr(target_db, "is_in_memory", None) is not True and (inspect.iscoroutinefunction(getattr(target_db["user_graph"], "find_one", None)) or "motor" in type(target_db["user_graph"]).__module__.lower()))
    if is_async_db and not was_cached:
        coro = async_load_merge_and_write(target_db, uid, cache=store._cache, lock=store._lock, kwargs=fields, on_done=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx))
        try:
            t = asyncio.get_running_loop().create_task(coro)
            _BG_TASKS.add(t)
            t.add_done_callback(_BG_TASKS.discard)
            return store._cache.get(uid) or apply_user_upsert_fields(UserGraphRecord(user_id=uid), **fields)
        except RuntimeError:
            return asyncio.run(coro)
    rec = (store._cache.get(uid) if is_async_db else store.get_user(uid, mongo_db=mongo_db)) or UserGraphRecord(user_id=uid)
    apply_user_upsert_fields(rec, **fields)
    store._cache[uid] = rec
    if (mongo_db is not None or immediate_write) and target_db is not None:
        store._mark_dirty(uid)
        try:
            dispatch_fn(target_db["user_graph"].update_one({"user_id": uid}, {"$set": rec.to_doc()}, upsert=True), on_complete=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx))
        except Exception:
            store._mark_dirty(uid)
    elif mongo_db is None:
        store._mark_dirty(uid)
    return rec
