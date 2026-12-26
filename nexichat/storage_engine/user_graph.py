"""NexiCore v4.0 Storage Engine — Slim Unified UserGraph Store & 12s Async Write-Behind Flusher."""

from __future__ import annotations

import asyncio
import inspect
import threading
import time
from typing import Any, Dict, Iterable, List, Optional

from nexichat.brain.memory.pyramid import rebuild_master_profile
from nexichat.storage_engine.graph_cooldowns import get_active_locked_topics, is_candidate_repeating_locked_topic, lock_reply_topics
from nexichat.storage_engine.graph_merge import clear_user_everywhere, fetch_user_sync, flush_dirty_batch_sync, run_upsert_user
from nexichat.storage_engine.graph_models import OrderedIdSet, UserGraphRecord, compute_stage_from_trust as compute_stage_from_trust
from nexichat.storage_engine.graph_recall import build_user_context_hint, pick_trusted_followup, recall_pyramid_reply
from nexichat.storage_engine.graph_signals import apply_interaction_signals, detect_mood_and_family
from nexichat.storage_engine.graph_snapshots import export_recent_users, export_user_bucket, import_user_docs
from nexichat.storage_engine.shard_router import mongo_shard_router
from nexichat.utils.cache_utils import BoundedDict, close_if_awaitable, dispatch_sync_or_async_db_write


class UnifiedUserGraphStore:
    """Single-read unified User Graph across Main Bot, Userbot & Clones with 12s async write-behind."""

    def __init__(self, *, max_ram_entries: int = 1000) -> None:
        self._max_ram = max(100, int(max_ram_entries))
        self._cache: Dict[int, UserGraphRecord] = BoundedDict(max_size=self._max_ram)
        self._bot_cache: Dict[tuple, UserGraphRecord] = BoundedDict(max_size=self._max_ram)
        self._ephemeral_topic_locks: Dict[int, UserGraphRecord] = BoundedDict(max_size=256)
        self._lock = threading.RLock()
        self._dirty_ids: OrderedIdSet = OrderedIdSet()
        self._dirty_pin: Dict[int, UserGraphRecord] = {}
        self._dirty_buckets: set[int] = set()
        self._pending_degraded_deletes: set[int] = set()
        self._tg_changes_since_sync: int = 0
        self._flushes_total: int = 0
        self._docs_flushed_total: int = 0

    def _mark_dirty(self, uid: int) -> None:
        try:
            from nexichat.utils.tg_compat import is_instance_leader_for_reply
            if not is_instance_leader_for_reply():
                return
        except Exception:
            pass
        u = int(uid)
        with self._lock:
            self._dirty_ids.add(u)
            if u in self._cache:
                self._dirty_pin[u] = self._cache[u]
            if len(self._dirty_ids) > self._max_ram:
                evict_u = next(iter(self._dirty_ids))
                self._dirty_ids.discard(evict_u)
                self._dirty_pin.pop(evict_u, None)
            self._dirty_buckets.add(abs(u) % 16)
            self._tg_changes_since_sync += 1

    def upsert_user(
        self, user_id: int, *, name: Optional[str] = None, trust_delta: int = 0,
        family_updates: Optional[Dict[str, str]] = None, group_title: Optional[str] = None,
        dm_summary: Optional[str] = None, mood: Optional[str] = None,
        new_facts: Optional[List[str]] = None, archive_messages: Optional[List[Dict[str, Any]]] = None,
        mongo_db: Any = None, immediate_write: bool = False, bot_id: Any = 0,
    ) -> UserGraphRecord:
        fields = {
            "name": name, "trust_delta": trust_delta, "family_updates": family_updates,
            "group_title": group_title, "dm_summary": dm_summary, "mood": mood,
            "new_facts": new_facts, "archive_messages": archive_messages,
        }
        bid = int(bot_id or 0)
        if bid != 0:
            # U3-6: Isolate clone/bot-scoped user graph records from main bot RAM cache
            with self._lock:
                bkey = (bid, int(user_id))
                rec = self._bot_cache.get(bkey)
                if rec is None:
                    rec = UserGraphRecord(user_id=int(user_id))
                    self._bot_cache[bkey] = rec
                from nexichat.storage_engine.graph_merge import apply_user_upsert_fields
                apply_user_upsert_fields(rec, **fields)
                return rec
        with self._lock:
            self._pending_degraded_deletes.discard(int(user_id))
        return run_upsert_user(self, user_id, fields, mongo_shard_router, dispatch_sync_or_async_db_write, mongo_db=mongo_db, immediate_write=immediate_write)

    def drain_pending_deletes(self) -> int:
        if mongo_shard_router.is_degraded() or not self._pending_degraded_deletes:
            return 0
        with self._lock:
            pending = list(self._pending_degraded_deletes)
        for uid in pending:
            clear_user_everywhere(self, uid, mongo_shard_router, dispatch_sync_or_async_db_write)
        with self._lock:
            return sum(1 for uid in pending if uid not in self._pending_degraded_deletes)

    def flush_dirty_sync(self, *, max_batch: int = 100) -> int:
        self.drain_pending_deletes()
        return flush_dirty_batch_sync(self, mongo_shard_router, dispatch_sync_or_async_db_write, max_batch=max_batch)

    async def flush_dirty_async(self, *, max_batch: int = 100, timeout_s: float = 20.0) -> int:
        if not self._dirty_ids and not self._pending_degraded_deletes:
            return 0
        try:
            return int(await asyncio.wait_for(asyncio.to_thread(self.flush_dirty_sync, max_batch=max_batch), timeout=timeout_s))
        except Exception:
            return 0

    def peek_dirty_buckets(self, *, max_buckets: int = 4) -> List[int]:
        with self._lock:
            return sorted(self._dirty_buckets)[: max(1, int(max_buckets))]

    def mark_bucket_clean(self, bucket_id: int) -> None:
        with self._lock:
            self._dirty_buckets.discard(int(bucket_id))
            if not self._dirty_buckets:
                self._tg_changes_since_sync = 0

    def mark_bucket_dirty(self, bucket_id: int) -> None:
        with self._lock:
            self._dirty_buckets.add(int(bucket_id))

    def consume_dirty_buckets(self, *, max_buckets: int = 4) -> List[int]:
        with self._lock:
            if not self._dirty_buckets:
                return []
            picked = sorted(self._dirty_buckets)[: max(1, int(max_buckets))]
            for b in picked:
                self._dirty_buckets.discard(b)
            if not self._dirty_buckets:
                self._tg_changes_since_sync = 0
            return picked

    def export_bucket_snapshot(self, bucket_id: int, *, total_buckets: int = 16, max_users: int = 200) -> List[Dict[str, Any]]:
        return export_user_bucket(self._cache, bucket_id, total_buckets=total_buckets, max_users=max_users)

    def export_compact_snapshot(self, *, max_users: int = 250) -> List[Dict[str, Any]]:
        return export_recent_users(self._cache, max_users=max_users)

    def import_compact_snapshot(self, docs: List[Dict[str, Any]], *, forget_ts_map: Optional[Dict[Any, float]] = None) -> int:
        """Import compact docs into RAM without triggering full-$set overwrite of fuller Mongo docs (S4-6, 9r4(g))."""
        with self._lock:
            return import_user_docs(self._cache, docs, forget_ts_map=forget_ts_map)

    def get_snapshot(self) -> Dict[str, Any]:
        return {"cached_users": len(self._cache), "pending_dirty_writes": len(self._dirty_ids), "flushes_total": self._flushes_total, "docs_flushed_total": self._docs_flushed_total, "mode": "async_write_behind_12s"}

    def get_user(self, user_id: int, *, mongo_db: Any = None, bot_id: Any = 0) -> Optional[UserGraphRecord]:
        bid = int(bot_id or 0)
        if bid != 0:
            with self._lock:
                return self._bot_cache.get((bid, int(user_id)))
        return fetch_user_sync(self, int(user_id), mongo_shard_router, close_if_awaitable, dispatch_sync_or_async_db_write, mongo_db=mongo_db)

    def record_interaction_signal(self, user_id: int, *, user_text: str, user_name: Optional[str] = None, group_title: Optional[str] = None, is_group: bool = False, mongo_db: Any = None, now_ts: Optional[float] = None, bot_id: Any = 0) -> Optional[UserGraphRecord]:
        if not user_id:
            return None
        txt = str(user_text or "").strip()
        if not txt:
            return self.get_user(user_id, mongo_db=mongo_db, bot_id=bot_id)
        detected_mood, family_hits = detect_mood_and_family(txt)
        rec = self.upsert_user(user_id, name=user_name if user_name and user_name.lower() not in {"user", "friend"} else None, trust_delta=1 if len(txt.split()) >= 3 else 0, family_updates=family_hits or None, group_title=group_title if is_group else None, mood=detected_mood, mongo_db=mongo_db, bot_id=bot_id)
        if apply_interaction_signals(rec, txt, time.time() if now_ts is None else float(now_ts)):
            self._mark_dirty(int(user_id))
        return rec

    def add_daily_summary_to_profile(self, user_id: int, facts: List[str], *, date_str: str = "", mongo_db: Any = None) -> Optional[UserGraphRecord]:
        if not user_id or not facts:
            return None
        rec = self.upsert_user(user_id, new_facts=facts, mongo_db=mongo_db)
        summary_line = "; ".join(str(f).strip()[:90] for f in facts[:3] if str(f).strip())[:200]
        if summary_line:
            rec.episode_summaries = [*rec.episode_summaries, {"date": date_str or time.strftime("%Y-%m-%d"), "topics": ["daily_digest"], "summary": summary_line}][-12:]
        rec.master_profile = rebuild_master_profile(rec)
        rec.updated_at = time.time()
        self._mark_dirty(int(user_id))
        return rec

    def pick_natural_trusted_followup_question(self, user_id: int, *, rel_stage: str = "new", now_ts: Optional[float] = None) -> Optional[str]:
        q, mutated = pick_trusted_followup(self._cache.get(int(user_id)) if user_id else None, rel_stage=rel_stage, now_ts=now_ts)
        if mutated and user_id:
            self._mark_dirty(int(user_id))
        return q

    def recall_pyramid_offline_reply(self, user_id: int, query: str, *, rel_stage: str = "new", exclude_replies: Optional[Iterable[str]] = None, now_ts: Optional[float] = None, bot_id: Any = 0) -> Optional[str]:
        rec = (self._bot_cache.get((int(bot_id), int(user_id))) if int(bot_id or 0) else self._cache.get(int(user_id))) if user_id else None
        reply, mutated = recall_pyramid_reply(rec, query, rel_stage=rel_stage, exclude_replies=exclude_replies, now_ts=now_ts)
        if mutated and user_id:
            self._mark_dirty(int(user_id))
        return reply

    def record_bot_reply_topics(self, user_id: int, bot_reply: str, *, now_ts: Optional[float] = None, bot_id: Any = 0) -> List[str]:
        if not user_id or not bot_reply:
            return []
        uid = int(user_id)
        rec = self._cache.get(uid)
        ephemeral = False
        if rec is None:
            _, tdb = mongo_shard_router.get_db_with_index(uid)
            is_async = tdb is not None and not getattr(tdb, "is_in_memory", False) and (
                inspect.iscoroutinefunction(getattr(tdb["user_graph"], "find_one", None))
                or "motor" in type(tdb["user_graph"]).__module__.lower()
            )
            if is_async:
                rec, ephemeral = self._ephemeral_topic_locks.setdefault(uid, UserGraphRecord(user_id=uid)), True
            else:
                rec = self.get_user(uid) or UserGraphRecord(user_id=uid)
                self._cache[uid] = rec
        locked = lock_reply_topics(rec, bot_reply, now_ts=now_ts)
        if locked and not ephemeral:
            self._mark_dirty(uid)
        return locked

    def get_locked_topics(self, user_id: int, *, now_ts: Optional[float] = None, bot_id: Any = 0) -> List[str]:
        rec = (self._cache.get(int(user_id)) or self._ephemeral_topic_locks.get(int(user_id))) if user_id else None
        return get_active_locked_topics(rec, now_ts=now_ts)

    def is_reply_repeating_locked_topic(self, user_id: int, candidate_reply: str, *, now_ts: Optional[float] = None) -> bool:
        rec = (self._cache.get(int(user_id)) or self._ephemeral_topic_locks.get(int(user_id))) if user_id else None
        return is_candidate_repeating_locked_topic(rec, candidate_reply, now_ts=now_ts)

    async def get_user_async(self, user_id: int, *, mongo_db: Any = None, bot_id: Any = 0) -> Optional[UserGraphRecord]:
        bid = int(bot_id or 0)
        if bid != 0:
            with self._lock:
                return self._bot_cache.get((bid, int(user_id)))
        uid = int(user_id)
        with self._lock:
            if uid in self._cache:
                return self._cache[uid]
        target_db = mongo_db if mongo_db is not None else mongo_shard_router.get_async_db_for_user(uid)
        if target_db is None:
            return None
        try:
            res = target_db["user_graph"].find_one({"user_id": uid})
            doc = await asyncio.wait_for(res, timeout=5.0) if inspect.isawaitable(res) else res
            if isinstance(doc, dict):
                rec = UserGraphRecord.from_doc(doc)
                with self._lock:
                    self._cache[uid] = rec
                return rec
        except Exception:
            return None
        return None

    def clear_user(self, user_id: int, *, bot_id: Any = 0) -> int:
        uid, _bstr = int(user_id), ("" if bot_id is None else str(bot_id).strip().lower())
        _is_clone = bot_id is not None and _bstr not in ("", "0", "main")
        _norm_bid = (int(bot_id) if _bstr.lstrip("-").isdigit() else str(bot_id).strip()) if _is_clone else 0
        with self._lock:
            if _is_clone:
                removed = int(self._bot_cache.pop((_norm_bid, uid), None) is not None)
            else:
                self._ephemeral_topic_locks.pop(uid, None)
                removed = int(uid in self._cache) + (sum(1 for bk in list(self._bot_cache) if isinstance(bk, tuple) and len(bk) == 2 and bk[1] == uid and self._bot_cache.pop(bk, None) is not None) if bot_id is None else 0)
        db_del = int(clear_user_everywhere(self, uid, mongo_shard_router, dispatch_sync_or_async_db_write, bot_id=bot_id) or 0)
        return max(removed, db_del) if (removed > 0 and db_del > 0) else (removed + db_del)

    def build_compact_context_hint(self, user_id: int, *, is_group: bool = False, now_ts: Optional[float] = None, bot_id: Any = 0) -> str:
        rec = (self._bot_cache.get((int(bot_id), int(user_id))) if int(bot_id or 0) else self._cache.get(int(user_id))) if user_id else None
        return build_user_context_hint(rec, is_group=is_group, now_ts=now_ts)


user_graph_store = UnifiedUserGraphStore()


async def user_graph_flush_loop(*, interval_seconds: int = 12) -> None:
    """Idle-aware background write-behind flusher (implementation in graph_snapshots to preserve <=270 line ceiling)."""
    from nexichat.storage_engine.graph_snapshots import _run_user_graph_flush_loop
    await _run_user_graph_flush_loop(user_graph_store, interval_seconds=interval_seconds)
