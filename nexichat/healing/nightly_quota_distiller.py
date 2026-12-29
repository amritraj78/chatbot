"""NexiCore v3.0 — Pre-Reset Nightly AI Quota Harvester & MongoDB Memory Distiller.

30-60 minutes BEFORE free daily AI API quotas reset:
- UTC midnight window (23:00-23:50 UTC / 04:30-05:20 AM IST): Groq, OpenRouter, Cloudflare Workers AI
- Pacific midnight window (06:00-07:50 UTC / 11:30 AM-01:20 PM IST): Google Gemini AI Studio

Instead of letting unused daily API quota expire:
1. Scans MongoDB (and local SQLite memory) across users with strict Koyeb 0.1 vCPU / 512 MB RAM pacing.
2. Uses remaining unused API quota (with safety reserve for live chats) to distill permanent MAIN POINTS
   (user identity, family/bhai-behen/mummy-papa, city, studies/work, mood, promises, Group<->DM links).
3. Saves distilled main points permanently into MongoDB user profiles / semantic memory.
4. Deletes/prunes old extra junk/filler cache messages ('hmm', 'ok', 'acha', 'bye', etc.) beyond the
   recent active window so free 512 MB MongoDB M0 clusters stay slim and fast forever.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

logger = logging.getLogger("nexichat.healing.nightly_distiller")

_JUNK_FILLER_RE = re.compile(
    r"^(?:h+m+|o+k+a*y*|k+|ach+a+|haa+n*|h[an]+|bye+|b+y+e+|g[mn]|good\s*(?:morning|night|evening)|"
    r"h+i+|h+e+l+o+|hlo+|hey+|thk|theek(?:\s+hai)?|nice|cool|lol|lmao|haha+|hehe+|sahi|yes|no|nahi|nhi|ji|ok\s*ji|tc|take\s*care)[\s!?.~]*$",
    re.IGNORECASE,
)
_IMPORTANT_FACT_RE = re.compile(
    r"\b(?:naam|name|mera\s+naam|my\s+name|se\s+hu|from|rehta|rehti|city|shehar|class|college|school|"
    r"exam|jee|neet|job|work|kaam|mummy|papa|mom|dad|bhai|behen|sister|brother|family|ghar\s+me|"
    r"birthday|bday|pasand|favourite|favorite|love|sad|depressed|tension|breakup|promise|group|dm)\b",
    re.IGNORECASE,
)


def is_low_value_junk_message(text: str) -> bool:
    """Return True if a raw chat message is pure low-value filler safe to prune after distillation."""
    cleaned = str(text or "").strip()
    if not cleaned:
        return True
    if _IMPORTANT_FACT_RE.search(cleaned):
        return False
    # U1-10: Never prune Unicode/Devanagari meaningful text or crisis messages
    if any("\u0900" <= ch <= "\u097f" for ch in cleaned):
        return len(cleaned) <= 3
    try:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(cleaned):
            return False
    except Exception:
        pass
    # Strip basic punctuation/emojis while preserving Unicode word characters
    alpha_only = re.sub(r"[^\w\s]", "", cleaned, flags=re.UNICODE).strip()
    if not alpha_only:
        return True
    if _JUNK_FILLER_RE.match(alpha_only):
        return True
    words = alpha_only.split()
    return len(words) <= 2 and len(alpha_only) <= 8


def extract_deterministic_main_points(messages: List[str], *, max_points: int = 12) -> List[str]:
    """Fast zero-cost fallback extractor for key user facts when AI API is offline or cooling down."""
    points: List[str] = []
    seen = set()
    for raw in messages:
        txt = str(raw or "").strip()
        if not txt or is_low_value_junk_message(txt):
            continue
        if _IMPORTANT_FACT_RE.search(txt) or len(txt.split()) >= 6:
            compact = " ".join(txt.split())[:160]
            sig = compact.lower()
            if sig not in seen:
                seen.add(sig)
                points.append(compact)
            if len(points) >= max_points:
                break
    return points


def detect_pre_reset_window(now_utc: Optional[datetime] = None) -> Optional[str]:
    """Detect whether current time is 10-60 min before a major free AI daily quota reset (N4-33: DST-accurate PT)."""
    dt = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
    hh, mm = dt.hour, dt.minute
    # 1. UTC midnight reset (Groq, OpenRouter, Cloudflare Workers AI): 23:00 - 23:50 UTC (04:30 - 05:20 AM IST)
    if hh == 23 and 0 <= mm <= 50:
        return "utc_midnight"
    # 2. Pacific midnight reset (Google Gemini AI Studio): 23:00 - 23:50 America/Los_Angeles (handles PST & PDT)
    try:
        from zoneinfo import ZoneInfo
        pt_dt = dt.astimezone(ZoneInfo("America/Los_Angeles"))
        if pt_dt.hour == 23 and 0 <= pt_dt.minute <= 50:
            return "pt_midnight"
    except Exception:
        if (hh == 6 and mm >= 15) or (hh == 7 and mm <= 50):
            return "pt_midnight"
    return None


@dataclass
class DistillerStats:
    runs_completed: int = 0
    last_run_window: str = ""
    last_run_date: str = ""
    last_run_ts: float = 0.0
    users_scanned_total: int = 0
    facts_distilled_total: int = 0
    junk_deleted_total: int = 0
    ai_calls_used_total: int = 0


class NightlyQuotaDistiller:
    """Harvests unused daily free API quota before reset to distill MongoDB memory & prune junk."""

    def __init__(
        self,
        *,
        max_users_per_run: int = 25,
        keep_recent_raw: int = 15,
        pace_sleep_s: float = 2.0,
    ) -> None:
        self.max_users_per_run = max(1, int(max_users_per_run))
        self.keep_recent_raw = max(5, int(keep_recent_raw))
        self.pace_sleep_s = max(0.0, float(pace_sleep_s))
        self._completed_keys: set[Tuple[str, str]] = set()
        self._scan_cursor: int = 0
        self.stats = DistillerStats()

    def should_run_now(self, now_utc: Optional[datetime] = None) -> Optional[str]:
        dt = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
        window = detect_pre_reset_window(dt)
        if not window:
            return None
        key = (dt.strftime("%Y-%m-%d"), window)
        if key in self._completed_keys:
            return None
        return window

    def filter_and_partition_history(
        self,
        messages: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
        """Split a user's history into (kept_messages, junk_to_delete, candidate_fact_texts)."""
        if not messages:
            return [], [], []
        cutoff = max(0, len(messages) - self.keep_recent_raw)
        older = messages[:cutoff]
        recent = messages[cutoff:]

        kept_older: List[Dict[str, Any]] = []
        junk_to_delete: List[Dict[str, Any]] = []
        fact_candidates: List[str] = []

        for item in older:
            txt = str(item.get("text") or item.get("content") or item.get("message") or "").strip()
            if is_low_value_junk_message(txt):
                junk_to_delete.append(item)
            else:
                kept_older.append(item)
                fact_candidates.append(txt)

        for item in recent:
            txt = str(item.get("text") or item.get("content") or item.get("message") or "").strip()
            if txt and not is_low_value_junk_message(txt):
                fact_candidates.append(txt)

        return kept_older + recent, junk_to_delete, fact_candidates

    async def distill_user_texts(
        self,
        user_id: Any,
        texts: List[str],
        *,
        ai_summarizer: Optional[Callable[[str], Any]] = None,
    ) -> Tuple[List[str], bool]:
        """Distill key personal/family/relationship points using remaining AI quota (or deterministic fallback)."""
        if not texts:
            return [], False
        used_ai = False
        if ai_summarizer is not None:
            joined = "\n".join(f"- {t[:180]}" for t in texts[-30:])
            prompt = (
                "Extract ONLY permanent, useful facts about this Telegram user from their messages "
                "(name, city, class/job, family members like bhai-behen/mummy-papa, hobbies, mood/issues, promises). "
                "Ignore small talk ('hi', 'hmm', 'ok', 'bye'). Return 3-8 short bullet points in Hinglish:\n"
                f"{joined}"
            )
            try:
                res = ai_summarizer(prompt)
                if asyncio.iscoroutine(res):
                    res = await asyncio.wait_for(res, timeout=15.0)
                raw_out = str(res or "").strip()
                lines = [
                    re.sub(r"^[\-\*\d\.\)\s]+", "", ln).strip()
                    for ln in raw_out.splitlines()
                    if ln.strip() and len(ln.strip()) >= 6
                ]
                if lines:
                    used_ai = True
                    return lines[:10], used_ai
            except Exception as ex:
                logger.debug("Nightly AI distill fallback for user %s: %s", user_id, ex)

        return extract_deterministic_main_points(texts, max_points=10), used_ai

    async def run_cycle(
        self,
        *,
        window_name: str = "manual",
        now_utc: Optional[datetime] = None,
        ai_summarizer: Optional[Callable[[str], Any]] = None,
        mongo_db: Any = None,
    ) -> Dict[str, Any]:
        """Scan MongoDB user chat records, distill main points, and prune old low-value junk."""
        dt = datetime.now(timezone.utc) if now_utc is None else now_utc.astimezone(timezone.utc)
        date_str = dt.strftime("%Y-%m-%d")

        users_scanned = 0
        facts_distilled = 0
        junk_deleted = 0
        ai_calls_used = 0

        target_dbs: List[Any] = []
        if mongo_db is not None:
            target_dbs = [mongo_db]
        else:
            try:
                from nexichat.database.nextgen_storage import mongo_shard_router
                target_dbs = mongo_shard_router.iter_all_live_dbs()
            except Exception:
                target_dbs = []
            if not target_dbs:
                try:
                    from nexichat import mongodb as _live_mdb
                    if _live_mdb is not None:
                        target_dbs = [_live_mdb]
                except Exception:
                    target_dbs = []

        # 1. Scan MongoDB user_history / chat_history style collections across all live shards
        for target_db in target_dbs:
            if users_scanned >= self.max_users_per_run:
                break
            if target_db is not None and hasattr(target_db, "list_collection_names"):
                try:
                    col_names = await asyncio.wait_for(
                        asyncio.to_thread(target_db.list_collection_names),
                        timeout=8.0,
                    )
                except Exception:
                    col_names = []
                for cname in ("user_memory_profiles", "dm_chat_history", "chat_history"):
                    if cname not in col_names:
                        continue
                    col = target_db[cname]
                    try:
                        _default_lim = max(200, self.max_users_per_run * 4)

                        def _query_long_docs(c=col, k_idx=self.keep_recent_raw, lim=_default_lim):
                            try:
                                return list(c.find({f"messages.{k_idx}": {"$exists": True}}).limit(lim))
                            except Exception:
                                return list(c.find({"messages": {"$exists": True}}).limit(lim))
                        _all_docs = await asyncio.wait_for(
                            asyncio.to_thread(_query_long_docs),
                            timeout=8.0,
                        )
                        if _all_docs:
                            _start = self._scan_cursor % len(_all_docs)
                            _rotated = _all_docs[_start:] + _all_docs[:_start]
                            docs = _rotated[:self.max_users_per_run]
                            self._scan_cursor = (_start + len(docs)) % len(_all_docs)
                        else:
                            docs = []
                    except Exception:
                        docs = []
                    for doc in docs:
                        if users_scanned >= self.max_users_per_run:
                            break
                        raw_msgs = doc.get("messages")
                        if not isinstance(raw_msgs, list) or len(raw_msgs) <= self.keep_recent_raw:
                            continue
                        users_scanned += 1
                        uid = doc.get("user_id") or doc.get("_id")
                        kept, junk, candidates = self.filter_and_partition_history(raw_msgs)
                        if not junk and not candidates:
                            continue
                        points, used_ai = await self.distill_user_texts(uid, candidates, ai_summarizer=ai_summarizer)
                        if used_ai:
                            ai_calls_used += 1
                        existing_facts = doc.get("distilled_facts") if isinstance(doc.get("distilled_facts"), list) else []
                        merged_facts = list(dict.fromkeys([*existing_facts, *points]))[-25:]
                        try:
                            # T1-4: Conditional update so concurrent live messages appended during distillation are never clobbered
                            _upd_res = await asyncio.wait_for(
                                asyncio.to_thread(
                                    col.update_one,
                                    {"_id": doc["_id"], "messages": raw_msgs},
                                    {
                                        "$set": {
                                            "messages": kept,
                                            "distilled_facts": merged_facts,
                                            "last_distilled_at": time.time(),
                                        }
                                    },
                                ),
                                timeout=8.0,
                            )
                            if getattr(_upd_res, "matched_count", 1) == 0:
                                logger.debug("Nightly distill skipped overwrite for %s (document changed concurrently)", uid)
                                continue
                            facts_distilled += len(points)
                            junk_deleted += len(junk)
                            try:
                                from nexichat.database.nextgen_storage import semantic_vector_index, user_graph_store
                                _uid_int = int(uid) if str(uid).lstrip("-").isdigit() else 0
                                if _uid_int:
                                    _older_keep = kept[:-self.keep_recent_raw] if len(kept) > self.keep_recent_raw else []
                                    def _sync_graph_and_vec(
                                        _u: int,
                                        _facts: list,
                                        _older: list,
                                        _db,
                                        _pts: list,
                                        _dstr: str,
                                    ):
                                        user_graph_store.upsert_user(
                                            _u,
                                            new_facts=_facts,
                                            archive_messages=_older or None,
                                            mongo_db=_db,
                                        )
                                        user_graph_store.add_daily_summary_to_profile(
                                            _u,
                                            _pts,
                                            date_str=_dstr,
                                            mongo_db=_db,
                                        )
                                        for _pt in _pts:
                                            semantic_vector_index.add_memory(_u, _pt)
                                    await asyncio.wait_for(
                                        asyncio.to_thread(
                                            _sync_graph_and_vec,
                                            _uid_int,
                                            list(merged_facts),
                                            list(_older_keep),
                                            target_db,
                                            list(points),
                                            date_str,
                                        ),
                                        timeout=8.0,
                                    )
                            except Exception:
                                pass
                        except Exception as up_ex:
                            logger.debug("Nightly Mongo update skipped for %s: %s", uid, up_ex)
                        if self.pace_sleep_s > 0.0:
                            await asyncio.sleep(self.pace_sleep_s)

        # 2. Also refresh in-memory semantic cache cleanly when users were distilled
        if users_scanned > 0:
            try:
                from nexichat.ai.semantic_memory import invalidate_user_semantic_cache
                invalidate_user_semantic_cache(0)
            except Exception:
                pass

        if users_scanned > 0:
            self._completed_keys.add((date_str, window_name))
            if len(self._completed_keys) > 30:
                self._completed_keys = set(sorted(self._completed_keys)[-15:])

        self.stats.runs_completed += 1
        self.stats.last_run_window = window_name
        self.stats.last_run_date = date_str
        self.stats.last_run_ts = time.time()
        self.stats.users_scanned_total += users_scanned
        self.stats.facts_distilled_total += facts_distilled
        self.stats.junk_deleted_total += junk_deleted
        self.stats.ai_calls_used_total += ai_calls_used

        return {
            "window": window_name,
            "date": date_str,
            "users_scanned": users_scanned,
            "facts_distilled": facts_distilled,
            "junk_deleted": junk_deleted,
            "ai_calls_used": ai_calls_used,
        }

    def get_snapshot(self) -> Dict[str, Any]:
        return {
            "runs_completed": self.stats.runs_completed,
            "last_run_window": self.stats.last_run_window or "pending",
            "last_run_date": self.stats.last_run_date or "never",
            "users_scanned_total": self.stats.users_scanned_total,
            "facts_distilled_total": self.stats.facts_distilled_total,
            "junk_deleted_total": self.stats.junk_deleted_total,
            "ai_calls_used_total": self.stats.ai_calls_used_total,
            "max_users_per_run": self.max_users_per_run,
            "keep_recent_raw": self.keep_recent_raw,
        }


nightly_distiller = NightlyQuotaDistiller()


def get_nightly_distiller_snapshot() -> Dict[str, Any]:
    return nightly_distiller.get_snapshot()


async def nightly_quota_distiller_loop(*, interval_seconds: int = 900) -> None:
    """Low-CPU background loop that wakes up 30-60 min before daily API quota resets."""
    sleep_s = max(60, int(interval_seconds))
    while True:
        try:
            window = nightly_distiller.should_run_now()
            if window:
                try:
                    from nexichat.modules.admin.sentinel import get_cpu_stats
                    from nexichat.ai.chat_flow import chat_turn_coordinator
                    if len(getattr(chat_turn_coordinator, "_batches", None) or {}) > 0:
                        await asyncio.sleep(sleep_s)
                        continue
                    if float((get_cpu_stats() or {}).get("used_percent", 0.0) or 0.0) >= 75.0:
                        await asyncio.sleep(sleep_s)
                        continue
                except Exception:
                    pass
                async def _ai_summarize(prompt_text: str) -> str:
                    from nexichat.ai.engine import generate_conversational_response, has_abundant_api_capacity
                    if not has_abundant_api_capacity():
                        return ""
                    res_text = await generate_conversational_response(
                        prompt_text,
                        user_name="SystemDistiller",
                        user_id=0,
                        chat_id=0,
                        call_purpose="background",
                    )
                    return str(res_text or "")

                res = await nightly_distiller.run_cycle(window_name=window, ai_summarizer=_ai_summarize)
                logger.info(
                    "🌙 [Nightly-Quota-Distiller] Completed (%s): scanned=%d facts=%d junk_deleted=%d ai_calls=%d",
                    window,
                    res["users_scanned"],
                    res["facts_distilled"],
                    res["junk_deleted"],
                    res["ai_calls_used"],
                )
        except asyncio.CancelledError:
            raise
        except Exception as ex:
            logger.warning("Nightly quota distiller loop notice: %s", ex)
        await asyncio.sleep(sleep_s)
