# ruff: noqa: E701, E702
"""NexiCore v4.0 Storage Engine — Slim Unified UserGraph Store & 12s Async Write-Behind Flusher."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Iterable, List, Optional

from nexichat.brain.compression import compress_chat_blob, decompress_chat_blob
from nexichat.brain.config.env_tuning import _env_int
from nexichat.brain.memory.pyramid import rebuild_master_profile
from nexichat.storage_engine.graph_cooldowns import get_active_locked_topics, is_candidate_repeating_locked_topic, lock_reply_topics
from nexichat.storage_engine.graph_models import UserGraphRecord, compute_stage_from_trust
from nexichat.storage_engine.graph_recall import (
    build_user_context_hint,
    pick_trusted_followup,
    recall_pyramid_reply,
)
from nexichat.storage_engine.graph_signals import apply_interaction_signals, detect_mood_and_family
from nexichat.storage_engine.graph_snapshots import export_recent_users, export_user_bucket, import_user_docs
from nexichat.storage_engine.shard_router import mongo_shard_router
from nexichat.utils.cache_utils import close_if_awaitable, dispatch_sync_or_async_db_write


class UnifiedUserGraphStore:
    """Single-read unified User Graph across Main Bot, Userbot & Clones with 12s async write-behind."""

    def __init__(self, *, max_ram_entries: int = 1000) -> None:
        from nexichat.utils.cache_utils import BoundedDict
        self._cache: Dict[int, UserGraphRecord] = BoundedDict(max_size=max(100, int(max_ram_entries)))
        self._dirty_ids: set[int] = set(); self._dirty_pin: Dict[int, UserGraphRecord] = {}
        self._dirty_buckets: set[int] = set()
        self._tg_changes_since_sync: int = 0
        self._flushes_total: int = 0
        self._docs_flushed_total: int = 0

    def _mark_dirty(self, uid: int) -> None:
        u = int(uid); self._dirty_ids.add(u)
        cap = max(200, len(self._cache) + 100)
        if u in self._cache: self._dirty_pin[u] = self._cache[u]
        if len(self._dirty_ids) > cap:
            for d in list(self._dirty_ids - set(self._cache.keys()))[:len(self._dirty_ids) - cap]: self._dirty_ids.discard(d); self._dirty_pin.pop(d, None)
        self._dirty_buckets.add(abs(u) % 16); self._tg_changes_since_sync += 1

    def upsert_user(
        self, user_id: int, *, name: Optional[str] = None, trust_delta: int = 0,
        family_updates: Optional[Dict[str, str]] = None, group_title: Optional[str] = None,
        dm_summary: Optional[str] = None, mood: Optional[str] = None, new_facts: Optional[List[str]] = None,
        archive_messages: Optional[List[Dict[str, Any]]] = None, mongo_db: Any = None, immediate_write: bool = False,
    ) -> UserGraphRecord:
        uid = int(user_id)
        target_db = mongo_db if mongo_db is not None else mongo_shard_router.get_db_for_user(uid)
        rec = self.get_user(uid, mongo_db=mongo_db) or UserGraphRecord(user_id=uid)
        if name:
            rec.name = str(name).strip()[:64]
        if trust_delta:
            rec.trust_score = max(0, min(100, rec.trust_score + int(trust_delta)))
            rec.rel_stage = compute_stage_from_trust(rec.trust_score)
        if family_updates:
            for k, v in family_updates.items():
                if k and v:
                    rec.family_graph[str(k).strip().lower()[:24]] = str(v).strip()[:80]
        if group_title:
            gt = str(group_title).strip()[:60]
            if gt and gt not in rec.seen_groups:
                rec.seen_groups = [*rec.seen_groups, gt][-20:]
        if dm_summary:
            rec.dm_summary = str(dm_summary).strip()[:320]
        if mood:
            rec.last_mood = str(mood).strip()[:32]
        if new_facts:
            merged = list(dict.fromkeys([*rec.distilled_facts, *[str(f).strip()[:160] for f in new_facts if str(f).strip()]]))
            rec.distilled_facts = merged[-25:]
        if archive_messages:
            prev = decompress_chat_blob(rec.archived_blob) if rec.archived_blob else []
            rec.archived_blob = compress_chat_blob([*(prev if isinstance(prev, list) else []), *archive_messages][-200:])

        rec.master_profile = rebuild_master_profile(rec)
        rec.updated_at = time.time()
        self._cache[uid] = rec
        if (mongo_db is not None or immediate_write) and target_db is not None:
            try:
                ok_w = dispatch_sync_or_async_db_write(target_db["user_graph"].update_one({"user_id": uid}, {"$set": rec.to_doc()}, upsert=True))
                mongo_shard_router.record_shard_io(uid, is_write=True)
                self._dirty_ids.discard(uid) if ok_w else self._mark_dirty(uid)
            except Exception:
                self._mark_dirty(uid)
        elif mongo_db is None and not immediate_write:
            self._mark_dirty(uid)
        return rec

    def flush_dirty_sync(self, *, max_batch: int = 100) -> int:
        if not self._dirty_ids:
            return 0
        flushed = 0
        for uid in list(self._dirty_ids)[: max(1, int(max_batch))]:
            rec = self._cache.get(uid) or self._dirty_pin.get(uid)
            target_db = mongo_shard_router.get_db_for_user(uid) if rec is not None else None
            if rec is None or target_db is None:
                if rec is None: self._dirty_ids.discard(uid); self._dirty_pin.pop(uid, None)
                continue
            try:
                if dispatch_sync_or_async_db_write(target_db["user_graph"].update_one({"user_id": uid}, {"$set": rec.to_doc()}, upsert=True)):
                    self._dirty_ids.discard(uid); self._dirty_pin.pop(uid, None); mongo_shard_router.record_shard_io(uid, is_write=True); flushed += 1
            except Exception:
                pass
        if flushed > 0:
            self._flushes_total += 1
            self._docs_flushed_total += flushed
        return flushed

    async def flush_dirty_async(self, *, max_batch: int = 100, timeout_s: float = 20.0) -> int:
        if not self._dirty_ids: return 0
        try: return int(await asyncio.wait_for(asyncio.to_thread(self.flush_dirty_sync, max_batch=max_batch), timeout=timeout_s))
        except Exception: return 0

    def consume_dirty_buckets(self, *, max_buckets: int = 4) -> List[int]:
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

    def import_compact_snapshot(self, docs: List[Dict[str, Any]]) -> int:
        return import_user_docs(self._cache, docs)

    def get_snapshot(self) -> Dict[str, Any]:
        return {
            "cached_users": len(self._cache),
            "pending_dirty_writes": len(self._dirty_ids),
            "flushes_total": self._flushes_total,
            "docs_flushed_total": self._docs_flushed_total,
            "mode": "async_write_behind_12s",
        }

    def get_user(self, user_id: int, *, mongo_db: Any = None) -> Optional[UserGraphRecord]:
        uid = int(user_id)
        if uid in self._cache:
            return self._cache[uid]
        target_db = mongo_db if mongo_db is not None else mongo_shard_router.get_db_for_user(uid)
        fallback_db = mongo_shard_router.get_primary_fallback_db() if mongo_db is None else None
        for db, should_migrate in ((target_db, False), (fallback_db, True)):
            if db is None or (should_migrate and db is target_db):
                continue
            try:
                doc = close_if_awaitable(db["user_graph"].find_one({"user_id": uid}))
                if isinstance(doc, dict):
                    rec = UserGraphRecord.from_doc(doc)
                    self._cache[uid] = rec
                    if should_migrate and target_db is not None:
                        try:
                            dispatch_sync_or_async_db_write(target_db["user_graph"].update_one({"user_id": uid}, {"$set": rec.to_doc()}, upsert=True))
                        except Exception:
                            pass
                    return rec
            except Exception:
                pass
        return None

    def record_interaction_signal(
        self, user_id: int, *, user_text: str, user_name: Optional[str] = None,
        group_title: Optional[str] = None, is_group: bool = False, mongo_db: Any = None, now_ts: Optional[float] = None,
    ) -> Optional[UserGraphRecord]:
        if not user_id:
            return None
        txt = str(user_text or "").strip()
        if not txt:
            return self.get_user(user_id, mongo_db=mongo_db)
        detected_mood, family_hits = detect_mood_and_family(txt)
        rec = self.upsert_user(
            user_id,
            name=user_name if user_name and user_name.lower() not in {"user", "friend"} else None,
            trust_delta=1 if len(txt.split()) >= 3 else 0,
            family_updates=family_hits or None,
            group_title=group_title if is_group else None,
            mood=detected_mood,
            mongo_db=mongo_db,
        )
        if apply_interaction_signals(rec, txt, time.time() if now_ts is None else float(now_ts)):
            self._mark_dirty(int(user_id))
        return rec

    def add_daily_summary_to_profile(
        self, user_id: int, facts: List[str], *, date_str: str = "", mongo_db: Any = None,
    ) -> Optional[UserGraphRecord]:
        if not user_id or not facts:
            return None
        rec = self.upsert_user(user_id, new_facts=facts, mongo_db=mongo_db)
        summary_line = "; ".join(str(f).strip()[:90] for f in facts[:3] if str(f).strip())[:200]
        if summary_line:
            ep = {"date": date_str or time.strftime("%Y-%m-%d"), "topics": ["daily_digest"], "summary": summary_line}
            rec.episode_summaries = [*rec.episode_summaries, ep][-12:]
        rec.master_profile = rebuild_master_profile(rec)
        rec.updated_at = time.time()
        self._mark_dirty(int(user_id))
        return rec

    def pick_natural_trusted_followup_question(self, user_id: int, *, rel_stage: str = "new", now_ts: Optional[float] = None) -> Optional[str]:
        rec = self._cache.get(int(user_id)) if user_id else None
        q, mutated = pick_trusted_followup(rec, rel_stage=rel_stage, now_ts=now_ts)
        if mutated and user_id:
            self._mark_dirty(int(user_id))
        return q

    def recall_pyramid_offline_reply(
        self, user_id: int, query: str, *, rel_stage: str = "new",
        exclude_replies: Optional[Iterable[str]] = None, now_ts: Optional[float] = None,
    ) -> Optional[str]:
        rec = self._cache.get(int(user_id)) if user_id else None
        reply, mutated = recall_pyramid_reply(rec, query, rel_stage=rel_stage, exclude_replies=exclude_replies, now_ts=now_ts)
        if mutated and user_id:
            self._mark_dirty(int(user_id))
        return reply

    def record_bot_reply_topics(self, user_id: int, bot_reply: str, *, now_ts: Optional[float] = None) -> List[str]:
        if not user_id or not bot_reply:
            return []
        rec = self._cache.get(int(user_id)) or UserGraphRecord(user_id=int(user_id))
        self._cache[int(user_id)] = rec
        locked = lock_reply_topics(rec, bot_reply, now_ts=now_ts)
        if locked:
            self._mark_dirty(int(user_id))
        return locked

    def get_locked_topics(self, user_id: int, *, now_ts: Optional[float] = None) -> List[str]:
        return get_active_locked_topics(self._cache.get(int(user_id)) if user_id else None, now_ts=now_ts)

    def is_reply_repeating_locked_topic(self, user_id: int, candidate_reply: str, *, now_ts: Optional[float] = None) -> bool:
        return is_candidate_repeating_locked_topic(self._cache.get(int(user_id)) if user_id else None, candidate_reply, now_ts=now_ts)

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id)
        self._cache.pop(uid, None); self._dirty_ids.discard(uid); self._dirty_pin.pop(uid, None)
        db = mongo_shard_router.get_db_for_user(uid)
        if db is not None:
            try:
                dispatch_sync_or_async_db_write(db["user_graph"].delete_one({"user_id": uid}))
            except Exception:
                pass

    def build_compact_context_hint(self, user_id: int, *, is_group: bool = False, now_ts: Optional[float] = None) -> str:
        return build_user_context_hint(self._cache.get(int(user_id)) if user_id else None, is_group=is_group, now_ts=now_ts)


user_graph_store = UnifiedUserGraphStore()


async def user_graph_flush_loop(*, interval_seconds: int = 12) -> None:
    """Zero-lag background write-behind flusher: coalesces burst messages into bulk shard writes every ~12s."""
    sleep_s = _env_int("NEXI_FLUSH_INTERVAL_SECONDS", max(5, int(interval_seconds)), low=5, high=120)
    while True:
        try:
            await asyncio.sleep(sleep_s)
            await user_graph_store.flush_dirty_async(max_batch=150)
        except asyncio.CancelledError:
            try: await asyncio.wait_for(asyncio.to_thread(user_graph_store.flush_dirty_sync, max_batch=500), timeout=4.0)
            except Exception: pass
            raise
        except Exception:
            pass
