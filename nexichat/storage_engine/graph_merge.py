"""Helper functions for applying UserGraphRecord updates & OCC versioned merges (REG-110-2, T4-8, Mongo Override Wave)."""
from __future__ import annotations
import asyncio
import inspect
import time
from typing import Any, Callable, Dict, List, Optional
from nexichat.brain.compression import compress_chat_blob, decompress_chat_blob
from nexichat.brain.memory.pyramid import rebuild_master_profile
from nexichat.storage_engine.graph_models import UserGraphRecord, compute_stage_from_trust
from nexichat.storage_engine.graph_snapshots import prepare_flush_doc
from nexichat.storage_engine.mongo_concurrency import (
    CANONICAL_MAIN_BOT_ID, build_graph_delta_doc, build_legacy_main_bot_or, build_user_scope_filter,
    get_forget_tombstone_ts_sync, merge_user_graph_docs, normalize_bot_id,
    occ_update_doc_async, occ_update_doc_sync, shard_write_queue,
    user_write_lock, write_forget_tombstone_sync,
)
_BG_TASKS: set = set()
_USER_ASYNC_LOCKS: Dict[tuple, Any] = {}
def apply_user_upsert_fields(
    rec: UserGraphRecord, *, name: Optional[str] = None, trust_delta: int = 0,
    family_updates: Optional[Dict[str, str]] = None, group_title: Optional[str] = None,
    dm_summary: Optional[str] = None, mood: Optional[str] = None,
    new_facts: Optional[List[str]] = None, archive_messages: Optional[List[Dict[str, Any]]] = None,
) -> UserGraphRecord:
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
        rec.distilled_facts = [] if not new_facts else list(dict.fromkeys([*rec.distilled_facts, *(str(f).strip()[:160] for f in new_facts if str(f).strip())]))[-25:]
    if archive_messages is not None:
        if not archive_messages:
            rec.archived_blob = ""
        else:
            prev = decompress_chat_blob(rec.archived_blob) if rec.archived_blob else []
            rec.archived_blob = compress_chat_blob([*(prev if isinstance(prev, list) else []), *archive_messages][-200:])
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
        with store._lock:
            if ok_flag:
                store._dirty_ids.discard(uid)
                store._dirty_pin.pop(uid, None)
            elif hasattr(store._dirty_ids, "rotate_back"):
                store._dirty_ids.rotate_back(uid)
    return _on_done
async def async_load_merge_and_write(target_db: Any, uid: int, *, cache: Dict[int, UserGraphRecord], lock: Any, kwargs: Dict[str, Any], on_done: Callable[[bool], None], shard_idx: Optional[int] = None) -> UserGraphRecord:
    async with _get_uid_async_lock(uid):
        async with user_write_lock(CANONICAL_MAIN_BOT_ID, uid):
            try:
                now_ts, scope_f, col = time.time(), build_user_scope_filter(uid, CANONICAL_MAIN_BOT_ID), (target_db["user_graph"] if target_db is not None else None)
                def _build(remote: Optional[Dict[str, Any]]) -> Dict[str, Any]:
                    base = UserGraphRecord.from_doc(remote) if isinstance(remote, dict) else UserGraphRecord(user_id=uid)
                    apply_user_upsert_fields(base, **kwargs)
                    ld = {**base.to_doc(), "bot_id": CANONICAL_MAIN_BOT_ID}
                    return build_graph_delta_doc(remote, merge_user_graph_docs(remote, ld, trust_delta=0), kwargs)
                ok, updated = await occ_update_doc_async(col, scope_f, build_merged_fn=_build, user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, write_ts=now_ts, shard_idx=shard_idx, coll_name="user_graph")
                if ok and isinstance(updated, dict):
                    rec = UserGraphRecord.from_doc(updated)
                    with lock:
                        cache[uid] = rec
                    on_done(True)
                    return rec
                on_done(False)
                with lock:
                    return cache.get(uid) or apply_user_upsert_fields(UserGraphRecord(user_id=uid), **kwargs)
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
        if rec is None:
            with store._lock:
                store._dirty_ids.discard(uid)
                store._dirty_pin.pop(uid, None)
            continue
        fts = get_forget_tombstone_ts_sync(uid, bot_id=CANONICAL_MAIN_BOT_ID)
        if fts > 0.0 and float(rec.updated_at or 0.0) <= fts:
            with store._lock:
                store._cache.pop(uid, None)
                store._dirty_ids.discard(uid)
                store._dirty_pin.pop(uid, None)
            continue
        shard_idx, target_db = mongo_shard_router.get_db_with_index(uid, for_write=True)
        local_doc = {**prepare_flush_doc(rec), "bot_id": CANONICAL_MAIN_BOT_ID}
        scope_f = build_user_scope_filter(uid, CANONICAL_MAIN_BOT_ID)
        if target_db is None:
            shard_write_queue.enqueue(shard_idx, coll_name="user_graph", scope_filter=scope_f, user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, merge_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld), write_ts=float(rec.updated_at or time.time()))
            continue
        try:
            col = target_db["user_graph"]
            is_async_col = bool(not getattr(target_db, "is_in_memory", False) and (inspect.iscoroutinefunction(getattr(col, "find_one", None)) or "motor" in type(col).__module__.lower()))
            if not hasattr(col, "find_one"):
                dispatch_fn(col.update_one(scope_f, {"$set": local_doc, "$inc": {"_v": 1}}, upsert=True), on_complete=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx))
                flushed += 1
            elif is_async_col:
                _coro = occ_update_doc_async(col, scope_f, build_merged_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld), user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, write_ts=float(rec.updated_at or time.time()), shard_idx=shard_idx, coll_name="user_graph")
                dispatch_fn(_coro, on_complete=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx))
                flushed += 1
            else:
                ok, _ = occ_update_doc_sync(col, scope_f, build_merged_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld), user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, write_ts=float(rec.updated_at or time.time()), shard_idx=shard_idx, coll_name="user_graph")
                mongo_shard_router.record_shard_io(uid, is_write=True, ok=ok, shard_idx=shard_idx)
                with store._lock:
                    if ok:
                        store._dirty_ids.discard(uid)
                        store._dirty_pin.pop(uid, None)
                        flushed += 1
                    elif hasattr(store._dirty_ids, "rotate_back"):
                        store._dirty_ids.rotate_back(uid)
        except Exception:
            pass
    if flushed > 0:
        store._flushes_total += 1
        store._docs_flushed_total += flushed
    return flushed
def fetch_user_sync(store: Any, uid: int, mongo_shard_router: Any, close_fn: Any, dispatch_fn: Any, *, mongo_db: Any = None) -> Optional[UserGraphRecord]:
    if uid in store._cache:
        return store._cache[uid]
    fts = get_forget_tombstone_ts_sync(uid, bot_id=CANONICAL_MAIN_BOT_ID)
    target_db = mongo_db if mongo_db is not None else mongo_shard_router.get_db_for_user(uid)
    legacy_db = mongo_shard_router.get_legacy_db_for_user(uid) if mongo_db is None else None
    fallback_db = mongo_shard_router.get_primary_fallback_db() if mongo_db is None else None
    seen_dbs, read_filter = set(), {"user_id": uid, "$or": build_legacy_main_bot_or()}
    for db, should_migrate in ((target_db, False), (legacy_db, True), (fallback_db, True)):
        if db is None or id(db) in seen_dbs:
            continue
        seen_dbs.add(id(db))
        try:
            doc = close_fn(db["user_graph"].find_one(read_filter))
            if not isinstance(doc, dict):
                doc = close_fn(db["user_graph"].find_one({"user_id": uid}))
            if isinstance(doc, dict):
                if fts > 0.0 and doc.get("updated_at") is not None and float(doc.get("updated_at") or 0.0) <= fts:
                    return None
                rec = UserGraphRecord.from_doc(doc)
                store._cache[uid] = rec
                if should_migrate and target_db is not None:
                    try:
                        local_doc = {**rec.to_doc(), "bot_id": CANONICAL_MAIN_BOT_ID}
                        occ_update_doc_sync(target_db["user_graph"], build_user_scope_filter(uid, CANONICAL_MAIN_BOT_ID), build_merged_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld), user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, enqueue_on_fail=False)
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
def clear_user_everywhere(store: Any, uid: int, mongo_shard_router: Any, dispatch_fn: Any, *, bot_id: Any = 0, write_tombstone: bool = False) -> int:
    nbid, now_forget = normalize_bot_id(bot_id), time.time()
    _is_clone = nbid != CANONICAL_MAIN_BOT_ID
    with store._lock:
        if not _is_clone:
            store._cache.pop(uid, None)
            store._dirty_ids.discard(uid)
            store._dirty_pin.pop(uid, None)
        elif hasattr(store, "_bot_cache"):
            store._bot_cache.pop((nbid, uid), None)
    _, shard_db = mongo_shard_router.get_db_with_index(uid)
    seen_dbs, failed, deleted_total = [], False, 0
    _del_filter = {"user_id": uid, "bot_id": nbid} if _is_clone else ({"user_id": uid} if bot_id is None else {"user_id": uid, "$or": build_legacy_main_bot_or()})
    for target_db in (shard_db, mongo_shard_router.get_legacy_db_for_user(uid), mongo_shard_router.get_primary_fallback_db()):
        if target_db is None or any(target_db is prev for prev in seen_dbs):
            continue
        seen_dbs.append(target_db)
        try:
            col = target_db["user_graph"]
            _attr = "_data" if isinstance(getattr(col, "_data", None), list) else ("_docs" if isinstance(getattr(col, "_docs", None), list) else None)
            if _attr:
                _rows = getattr(col, _attr)
                _kept = [d for d in _rows if not (isinstance(d, dict) and int(d.get("user_id") or 0) == uid and ((str(d.get("bot_id") or "") == str(nbid)) if _is_clone else (True if bot_id is None else d.get("bot_id") in (None, "", 0, "0", "main"))))]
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
    if write_tombstone:
        write_forget_tombstone_sync(uid, bot_id=nbid, forget_ts=now_forget, dbs=seen_dbs or None)
    if not _is_clone and isinstance(getattr(store, "_pending_degraded_deletes", None), set):
        with store._lock:
            (store._pending_degraded_deletes.add(uid) if (not seen_dbs or failed) else store._pending_degraded_deletes.discard(uid))
    return deleted_total
def run_upsert_user(store: Any, user_id: int, fields: Dict[str, Any], mongo_shard_router: Any, dispatch_fn: Any, *, mongo_db: Any = None, immediate_write: bool = False) -> UserGraphRecord:
    uid = int(user_id)
    shard_idx, target_db = (0, mongo_db) if mongo_db is not None else mongo_shard_router.get_db_with_index(uid, for_write=True)
    was_cached = uid in store._cache
    is_async_db = bool(target_db is not None and not getattr(target_db, "is_in_memory", False) and (inspect.iscoroutinefunction(getattr(target_db["user_graph"], "find_one", None)) or "motor" in type(target_db["user_graph"]).__module__.lower()))
    if is_async_db and not was_cached:
        coro = async_load_merge_and_write(target_db, uid, cache=store._cache, lock=store._lock, kwargs=fields, on_done=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx), shard_idx=shard_idx)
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
    if mongo_db is not None or immediate_write:
        store._mark_dirty(uid)
        local_doc, scope_f = {**rec.to_doc(), "bot_id": CANONICAL_MAIN_BOT_ID}, build_user_scope_filter(uid, CANONICAL_MAIN_BOT_ID)
        if target_db is None:
            shard_write_queue.enqueue(shard_idx, coll_name="user_graph", scope_filter=scope_f, user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, merge_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld, trust_delta=0), write_ts=float(rec.updated_at or time.time()))
            return rec
        try:
            if is_async_db:
                _coro = occ_update_doc_async(target_db["user_graph"], scope_f, build_merged_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld, trust_delta=0), user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, write_ts=float(rec.updated_at or time.time()), shard_idx=shard_idx, coll_name="user_graph")
                dispatch_fn(_coro, on_complete=_make_write_done_cb(store, mongo_shard_router, uid, shard_idx))
            else:
                ok, _ = occ_update_doc_sync(target_db["user_graph"], scope_f, build_merged_fn=lambda rem, _ld=local_doc: merge_user_graph_docs(rem, _ld, trust_delta=0), user_id=uid, bot_id=CANONICAL_MAIN_BOT_ID, write_ts=float(rec.updated_at or time.time()), shard_idx=shard_idx, coll_name="user_graph")
                _make_write_done_cb(store, mongo_shard_router, uid, shard_idx)(ok)
        except Exception:
            store._mark_dirty(uid)
    elif mongo_db is None:
        store._mark_dirty(uid)
    return rec
