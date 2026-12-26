"""API Quota Survival Shield, Surplus Quota Worker, Last-20% Quality Policy & Owner Low-API Alerts.

Features:
1. Per-key/slot smooth pacing & least-recently-used slot picker (prevents 429 burst storms).
2. Per-user sliding-window API budget (stops 1 spammer from draining all keys for everyone).
3. Quality-First Policy:
   - > 20% left: FULL QUALITY MODE (best accuracy, full prompt/context, surplus enrichment when >= 35%).
   - <= 20% left: LAST-20% SMART CONSERVATION MODE (compact prompts on casual chat, zero-token trivial acks,
     pause background surplus jobs, notify Owner like /storage).
   - <= 5% left: CRITICAL FALLBACK PREP (strict conservation + seamless Smart Offline DB fallback + Critical Owner DM).
4. Surplus Quota Worker: puts unused daily quota (>=35% left, zero live burst) to work on
   Offline Hinglish Brain Enrichment and 14-day Memory Digest Distillation.
"""

import asyncio
import random
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from nexichat.utils.cache_utils import BoundedDict
from nexichat.healing.watchdog import register_bounded_cache

_SLOT_LAST_USED: Dict[Tuple[str, str], float] = register_bounded_cache(BoundedDict(max_size=1000))
_USER_CALL_TIMESTAMPS: Dict[Any, List[float]] = register_bounded_cache(BoundedDict(max_size=2000))
_SHIELD_STATS: Dict[str, int] = {
    "zero_token_saves": 0,
    "budget_throttles": 0,
    "compact_prompts_used": 0,
    "slots_paced": 0,
    "surplus_jobs_completed": 0,
    "surplus_offline_enriched": 0,
    "surplus_digests_built": 0,
}
_SURPLUS_JOB_TIMESTAMPS: List[float] = []
_LOW_API_ALERT_LAST_TS: Dict[str, float] = {"warning_20": 0.0, "critical_5": 0.0}

_TRIVIAL_ACK_RE = re.compile(
    r"^(ok+|okk+|okay|k+|hm+|hmm+|hmmm+|acha+|achha+|theek\s*h(ai)?|thik\s*h(ai)?|sahi\s*h(ai)?|👍+|👌+)$",
    re.I,
)
_TRIVIAL_LAUGH_RE = re.compile(r"^(ha(ha)+|he(he)+|lol+|lmao+|😂+|🤣+|😆+)$", re.I)

_ACK_REPLIES = [
    "hmm aur batao kya chal raha",
    "achha ji theek hai",
    "haan sahi hai fir",
    "okiee aur sunao",
]
_LAUGH_REPLIES = [
    "zyada haso mat ab 😂",
    "hehe itna bhi funny nhi tha",
    "arey bas karo kitna hasoge 😂",
    "haha sahi hai 😂",
]


def pick_best_api_slot(
    candidates: Sequence[Tuple[str, str]],
    *,
    min_gap_s: float = 1.8,
    now_ts: Optional[float] = None,
) -> Optional[Tuple[str, str]]:
    """Pick the least-recently-used (key, model) slot that respects min_gap_s pacing."""
    if not candidates:
        return None
    now = time.time() if now_ts is None else float(now_ts)
    scored: List[Tuple[float, Tuple[str, str]]] = []
    for slot in candidates:
        last_t = float(_SLOT_LAST_USED.get(slot, 0.0))
        scored.append((last_t, slot))
    scored.sort(key=lambda item: item[0])

    for last_t, slot in scored:
        if (now - last_t) >= min_gap_s:
            _SLOT_LAST_USED[slot] = now
            return slot

    _SHIELD_STATS["slots_paced"] += 1
    chosen = scored[0][1]
    _SLOT_LAST_USED[chosen] = now
    return chosen


def check_user_api_budget(
    user_id: Any,
    *,
    max_per_5min: int = 18,
    max_per_hour: int = 90,
    now_ts: Optional[float] = None,
) -> bool:
    """Return True if user is within safe AI API budget; False means serve Smart Offline Mode."""
    if user_id is None:
        return True
    now = time.time() if now_ts is None else float(now_ts)
    stamps = [t for t in _USER_CALL_TIMESTAMPS.get(user_id, []) if (now - t) < 3600.0]
    recent_5m = sum(1 for t in stamps if (now - t) < 300.0)
    if recent_5m >= max_per_5min or len(stamps) >= max_per_hour:
        _USER_CALL_TIMESTAMPS[user_id] = stamps
        _SHIELD_STATS["budget_throttles"] += 1
        return False
    stamps.append(now)
    _USER_CALL_TIMESTAMPS[user_id] = stamps
    return True


def try_zero_token_fast_reply(
    user_text: str,
    *,
    naraz_level: int = 0,
) -> Optional[str]:
    """Handle ultra-trivial 1-2 word acks/laughs locally (0 API tokens) when conserving quota."""
    if not isinstance(user_text, str):
        return None
    clean = user_text.strip()
    if not clean or len(clean) > 20 or "?" in clean:
        return None
    if naraz_level > 0:
        return None
    if _TRIVIAL_ACK_RE.match(clean):
        _SHIELD_STATS["zero_token_saves"] += 1
        return random.choice(_ACK_REPLIES)
    if _TRIVIAL_LAUGH_RE.match(clean):
        _SHIELD_STATS["zero_token_saves"] += 1
        return random.choice(_LAUGH_REPLIES)
    return None


def build_compact_system_prompt(
    *,
    rel_stage: str = "new",
    mood: str = "normal",
    naraz_level: int = 0,
    pronoun: str = "ap",
    vivid_context: str = "",
) -> str:
    """Ultra-lean (~220 tokens vs ~1200 tokens) Indian girl prompt for casual short turns in Last-20% mode."""
    _SHIELD_STATS["compact_prompts_used"] += 1
    guard = (
        "Unknown person: stay polite & guarded, don't share town/school/pics/calls."
        if rel_stage in ("new", "acquaintance")
        else f"Known friend ({rel_stage}): warm, playful Indian girl tone."
    )
    mood_line = (
        f"CURRENTLY NARAZ (level {naraz_level}/3): stay short & cold until they genuinely apologize."
        if naraz_level > 0
        else f"Current mood: {mood}. Mirror pronoun '{pronoun}'."
    )
    base = (
        "You are Anshika, a real Indian girl texting in natural casual lowercase Hinglish "
        "(e.g. 'arey yaar', 'sachii?', 'hadd hai', 'kuch bhi'). "
        "Keep casual replies SHORT (3-10 words, or 2 tiny bubbles with ' || '), skip ending periods, "
        "never act like an AI/bot, never offer voice notes/pics/calls, never spam chai/padhai. "
        f"{guard} {mood_line}"
    )
    if vivid_context:
        return f"{base}\nContext: {vivid_context[:450]}"
    return base


def evaluate_surplus_quota(
    remaining_pct: float,
    *,
    active_burst_users: int = 0,
    max_per_hour: int = 8,
    min_remaining_pct: float = 35.0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Decide whether spare daily AI quota can safely run background brain-enrichment jobs."""
    now = time.time() if now_ts is None else float(now_ts)
    recent_jobs = [t for t in _SURPLUS_JOB_TIMESTAMPS if (now - t) < 3600.0]
    _SURPLUS_JOB_TIMESTAMPS[:] = recent_jobs
    hourly_left = max(0, int(max_per_hour) - len(recent_jobs))
    rem = float(remaining_pct)

    if active_burst_users > 0:
        return {"allowed": False, "reason": "live_burst_active", "budget_jobs": 0, "remaining_pct": round(rem, 1)}
    if rem < min_remaining_pct:
        return {"allowed": False, "reason": "quota_below_reserve", "budget_jobs": 0, "remaining_pct": round(rem, 1)}
    if hourly_left <= 0:
        return {"allowed": False, "reason": "hourly_cap_reached", "budget_jobs": 0, "remaining_pct": round(rem, 1)}

    batch = min(hourly_left, 5 if rem >= 65.0 else 3)
    return {"allowed": True, "reason": "surplus_available", "budget_jobs": batch, "remaining_pct": round(rem, 1)}


def build_surplus_enrichment_jobs(
    unanswered_queries: Sequence[str] = (),
    active_user_ids: Sequence[Any] = (),
    *,
    max_jobs: int = 5,
) -> List[Dict[str, Any]]:
    """Build prioritized productive jobs for spare daily quota."""
    jobs: List[Dict[str, Any]] = []
    cap = max(0, int(max_jobs))
    for q in unanswered_queries:
        if len(jobs) >= cap:
            break
        if isinstance(q, str) and len(q.strip()) >= 3:
            jobs.append({"type": "offline_brain_enrich", "query": q.strip()[:160]})
    for uid in active_user_ids:
        if len(jobs) >= cap:
            break
        jobs.append({"type": "memory_digest_distill", "user_id": uid})
    return jobs


def record_surplus_job_completed(job_type: str, *, now_ts: Optional[float] = None) -> None:
    """Record a completed surplus-quota background enrichment job."""
    now = time.time() if now_ts is None else float(now_ts)
    _SURPLUS_JOB_TIMESTAMPS.append(now)
    if len(_SURPLUS_JOB_TIMESTAMPS) > 200:
        _SURPLUS_JOB_TIMESTAMPS[:] = [t for t in _SURPLUS_JOB_TIMESTAMPS if (now - t) < 3600.0][-100:]
    _SHIELD_STATS["surplus_jobs_completed"] += 1
    if job_type == "offline_brain_enrich":
        _SHIELD_STATS["surplus_offline_enriched"] += 1
    elif job_type == "memory_digest_distill":
        _SHIELD_STATS["surplus_digests_built"] += 1


def get_quota_routing_policy(remaining_pct: Any = None) -> Dict[str, Any]:
    """Quality-first routing policy:
    - > 20% left: FULL QUALITY MODE (best accuracy, full prompt/context, no aggressive cutting).
    - <= 20% left: LAST-20% SMART CONSERVATION MODE (compact prompts on casual chat, zero-token trivial acks,
      pause background surplus jobs, alert Owner like /storage).
    - <= 5% left: CRITICAL FALLBACK PREP (strict conservation + seamless Smart Offline DB fallback).
    """
    if isinstance(remaining_pct, dict):
        remaining_pct = remaining_pct.get("combined_left_pct", remaining_pct.get("remaining_pct"))
    if remaining_pct is None:
        remaining_pct = float(_LAST_LIVE_QUOTA_SNAPSHOT.get('combined_left_pct', 100.0)) if _LAST_LIVE_QUOTA_SNAPSHOT else 100.0
    rem = max(0.0, min(100.0, float(remaining_pct)))
    if rem > 20.0:
        return {
            "mode": "quality_first",
            "use_full_prompt": True,
            "enable_zero_token_trivial": False,
            "allow_surplus_jobs": rem >= 35.0,
            "alert_level": None,
            "remaining_pct": round(rem, 1),
        }
    if rem > 5.0:
        return {
            "mode": "last_20_conservation",
            "use_full_prompt": False,
            "enable_zero_token_trivial": True,
            "allow_surplus_jobs": False,
            "alert_level": "warning_20",
            "remaining_pct": round(rem, 1),
        }
    return {
        "mode": "critical_5_fallback",
        "use_full_prompt": False,
        "enable_zero_token_trivial": True,
        "allow_surplus_jobs": False,
        "alert_level": "critical_5",
        "remaining_pct": round(rem, 1),
    }


def format_low_api_alert_message(
    remaining_pct: float,
    *,
    alert_level: str = "warning_20",
    provider_summary: str = "",
) -> str:
    """Build Sentinel-style low API quota alert message for the Bot Owner."""
    rem = round(max(0.0, float(remaining_pct)), 1)
    if alert_level == "critical_5":
        header = f"🔴 **ᴄʀɪᴛɪᴄᴀʟ ᴀᴘɪ ǫᴜᴏᴛᴀ ᴀʟᴇʀᴛ ({rem}% ʟᴇғᴛ)**"
        action = (
            "• Almost saara daily API quota khatam hone wala hai.\n"
            "• **Auto-Action:** Strict Conservation + Smart Offline DB Fallback active hai.\n"
            "• **Next Step:** Naye API keys add karo (`/api` check karo) taaki full quality replies chalti rahein."
        )
    else:
        header = f"🟡 **ʟᴏᴡ ᴀᴘɪ ǫᴜᴏᴛᴀ ᴀʟᴇʀᴛ ({rem}% ʟᴇғᴛ)**"
        action = (
            "• Combined daily API quota **20% se niche** aa gaya hai.\n"
            "• **Auto-Action:** Last-20% Smart Conservation Mode ON (background surplus paused, trivial acks 0-token, compact prompts on casual texts).\n"
            "• **Next Step:** Abhi aur API keys add kar sakte ho ya `/api` se live usage dekh lo."
        )
    prov_block = f"\n\n📊 **ᴘʀᴏᴠɪᴅᴇʀ sɴᴀᴘsʜᴏᴛ:**\n{provider_summary}" if provider_summary else ""
    return f"{header}\n\n{action}{prov_block}"


async def maybe_send_low_api_quota_alert(
    client: Any,
    remaining_pct: float,
    *,
    owner_id: Optional[int] = None,
    provider_summary: str = "",
    cooldown_s: float = 3600.0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Send Sentinel-style owner DM alert when combined API quota drops to <=20% or <=5% (with anti-spam cooldown)."""
    now = time.time() if now_ts is None else float(now_ts)
    rem = float(remaining_pct)

    if rem > 25.0:
        _LOW_API_ALERT_LAST_TS["warning_20"] = 0.0
        _LOW_API_ALERT_LAST_TS["critical_5"] = 0.0
        return {"sent": False, "reason": "healthy_above_25", "alert_level": None}

    policy = get_quota_routing_policy(rem)
    level = policy["alert_level"]
    if not level:
        return {"sent": False, "reason": "no_alert_needed", "alert_level": None}

    last_sent = float(_LOW_API_ALERT_LAST_TS.get(level, 0.0))
    if last_sent > 0.0 and (now - last_sent) < cooldown_s:
        return {"sent": False, "reason": "cooldown_active", "alert_level": level}

    target_owner = owner_id
    if not target_owner:
        try:
            import config
            target_owner = int(getattr(config, "OWNER_ID", 0) or 0)
        except Exception:
            target_owner = 0

    text = format_low_api_alert_message(rem, alert_level=level, provider_summary=provider_summary)
    if client is not None and target_owner and hasattr(client, "send_message"):
        try:
            from nexichat.utils.tg_compat import safe_send_message
            sent_res = await asyncio.wait_for(
                safe_send_message(client, target_owner, text, silent_errors=True),
                timeout=8.0,
            )
            if not sent_res:
                return {"sent": False, "reason": "send_failed", "alert_level": level}
            _LOW_API_ALERT_LAST_TS[level] = now
            return {"sent": True, "reason": "alert_sent", "alert_level": level, "text": text}
        except Exception:
            return {"sent": False, "reason": "send_failed", "alert_level": level}

    return {"sent": False, "reason": "no_client_or_owner", "alert_level": level, "text": text}


def get_api_shield_stats() -> Dict[str, Any]:
    """Return live API quota savings & surplus-utilization telemetry."""
    return {
        **dict(_SHIELD_STATS),
        "tracked_slots": len(_SLOT_LAST_USED),
        "tracked_users": len(_USER_CALL_TIMESTAMPS),
    }


_LAST_LIVE_QUOTA_SNAPSHOT: Dict[str, Any] = {}


def get_cached_or_live_quota_policy_sync() -> Dict[str, Any]:
    """Synchronous live policy reader (zero unawaited coroutine) using latest snapshot or live RAM counters."""
    if _LAST_LIVE_QUOTA_SNAPSHOT:
        pct = _LAST_LIVE_QUOTA_SNAPSHOT.get("combined_left_pct")
        if pct is not None:
            return get_quota_routing_policy(float(pct))
    try:
        from nexichat.database import chatbot as _cb
        stats = getattr(_cb, "_daily_api_usage", None) or {}
        if isinstance(stats, dict):
            pct = stats.get("combined_left_pct") or stats.get("remaining_pct")
            if pct is not None:
                return get_quota_routing_policy(float(pct))
    except Exception:
        pass
    return get_quota_routing_policy(100.0)


async def collect_live_api_quota_snapshot(*, live_ping: bool = False) -> Dict[str, Any]:
    """Fetch 100% fresh live API usage, remaining quota %, ready/cooling slots, and IST timestamp (no stale cache)."""
    from datetime import datetime, timedelta, timezone
    from nexichat.database.chatbot import check_live_ai_apis, get_api_usage_stats
    from nexichat.ai.engine import get_key_model_health_summary

    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist).strftime("%I:%M:%S %p IST")

    stats = await get_api_usage_stats()
    slot_health = get_key_model_health_summary()
    live_info = await check_live_ai_apis() if live_ping else {}

    gem_q = int(stats.get("gemini_quota", 0) or 0)
    gem_u = int(stats.get("gemini_calls", 0) or 0)
    gem_rem = max(0, gem_q - gem_u)

    groq_q = int(stats.get("groq_quota", 0) or 0)
    groq_u = int(stats.get("groq_calls", 0) or 0)
    groq_rem = max(0, groq_q - groq_u)

    total_q = gem_q + groq_q
    total_rem = gem_rem + groq_rem
    if total_q <= 0:
        return {
            "has_quota_data": False,
            "combined_left_pct": 100.0,
            "checked_at_ist": now_ist,
            "summary_text": f"• Checked Live: `{now_ist}`\n• No paid/tracked Gemini or Groq keys configured.",
        }

    combined_left_pct = round((total_rem / total_q) * 100.0, 1)
    gem_slots = f"{slot_health.get('gemini_ready_slots', 0)}/{slot_health.get('gemini_total_slots', 0)}"
    groq_slots = f"{slot_health.get('groq_ready_slots', 0)}/{slot_health.get('groq_total_slots', 0)}"
    groq_min_hdr = slot_health.get("groq_min_req_rem")
    hdr_note = f" | Live Header Rem: `{int(groq_min_hdr)}`" if groq_min_hdr is not None else ""
    gem_st = (live_info.get("gemini") or {}).get("status", "")
    groq_st = (live_info.get("groq") or {}).get("status", "")

    summary_lines = [
        f"• **Checked Live:** `{now_ist}`",
        f"• **Gemini:** `{gem_rem}/{gem_q}` left (`{stats.get('gemini_left_pct', 0)}%`) | Slots Ready: `{gem_slots}` {gem_st}".strip(),
        f"• **Groq:** `{groq_rem}/{groq_q}` left (`{stats.get('groq_left_pct', 0)}%`) | Slots Ready: `{groq_slots}`{hdr_note} {groq_st}".strip(),
        f"• **Combined Live Remaining:** `{total_rem}/{total_q}` (`{combined_left_pct}%`)",
    ]
    cf_accts = int(stats.get("cloudflare_accounts", 0) or 0)
    if cf_accts or int(stats.get("cloudflare_calls", 0) or 0):
        cf_st = (live_info.get("cloudflare") or {}).get("status", "")
        summary_lines.append(
            f"• **Cloudflare Workers AI:** `{cf_accts}` acct(s) | `{stats.get('cloudflare_calls', 0)}` ok / `{stats.get('cloudflare_failed_calls', 0)}` err {cf_st}".strip()
        )
    snap = {
        "has_quota_data": True,
        "combined_left_pct": combined_left_pct,
        "total_remaining": total_rem,
        "total_quota": total_q,
        "checked_at_ist": now_ist,
        "fetched_at": time.time(),
        "summary_text": "\n".join(summary_lines),
    }
    _LAST_LIVE_QUOTA_SNAPSHOT.clear()
    _LAST_LIVE_QUOTA_SNAPSHOT.update(snap)
    return snap


async def maybe_send_live_low_api_alert(
    client: Any,
    *,
    owner_id: Optional[int] = None,
    live_ping: bool = False,
    cooldown_s: float = 3600.0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Pull real-time live quota snapshot and send Owner DM alert ONLY when real combined quota <=20% or <=5%."""
    snap = await collect_live_api_quota_snapshot(live_ping=live_ping)
    if not snap.get("has_quota_data"):
        return {"sent": False, "reason": "no_tracked_keys", "snapshot": snap}
    res = await maybe_send_low_api_quota_alert(
        client,
        snap["combined_left_pct"],
        owner_id=owner_id,
        provider_summary=snap["summary_text"],
        cooldown_s=cooldown_s,
        now_ts=now_ts,
    )
    res["snapshot"] = snap
    return res


_LAST_SURPLUS_CYCLE_TS: float = 0.0
_SURPLUS_USER_CURSOR: int = 0


async def run_idle_surplus_cycle(
    client: Any = None,
    *,
    active_burst_users: Optional[int] = None,
    max_jobs: int = 3,
    min_interval_s: float = 900.0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Use spare daily AI quota (>=35%) during idle low-CPU traffic to build user memory digests cleanly."""
    global _LAST_SURPLUS_CYCLE_TS
    now = time.time() if now_ts is None else float(now_ts)
    if min_interval_s > 0.0 and _LAST_SURPLUS_CYCLE_TS > 0.0 and (now - _LAST_SURPLUS_CYCLE_TS) < min_interval_s:
        return {"ran": False, "reason": "cooldown", "jobs_run": 0}

    try:
        from nexichat.modules.admin.sentinel import get_cpu_stats
        cpu_pct = float((get_cpu_stats() or {}).get("used_percent", 0.0) or 0.0)
        if cpu_pct >= 75.0:
            return {"ran": False, "reason": "high_cpu", "jobs_run": 0, "cpu_pct": cpu_pct}
    except Exception:
        pass

    burst_n = active_burst_users
    if burst_n is None:
        try:
            from nexichat.ai.chat_flow import chat_turn_coordinator
            burst_n = len(getattr(chat_turn_coordinator, "_batches", None) or {})
        except Exception:
            burst_n = 0

    snap = _LAST_LIVE_QUOTA_SNAPSHOT or {}
    _snap_age = now - float(snap.get("fetched_at", 0.0) or 0.0) if snap else 1e9
    if (not snap) or _snap_age > 600.0 or _snap_age < 0.0:
        try:
            snap = await collect_live_api_quota_snapshot(live_ping=False)
        except Exception:
            snap = {}
    rem_pct = float(snap.get("combined_left_pct", 100.0) if snap else 100.0)
    ev = evaluate_surplus_quota(rem_pct, active_burst_users=int(burst_n or 0), max_per_hour=8)
    if not ev.get("allowed"):
        return {"ran": False, "reason": ev.get("reason", "not_allowed"), "jobs_run": 0, "remaining_pct": rem_pct}

    _LAST_SURPLUS_CYCLE_TS = now
    budget = min(max(1, int(max_jobs)), int(ev.get("budget_jobs", 1) or 1))
    global _SURPLUS_USER_CURSOR
    try:
        from nexichat.database.chatbot import _persist_vivid_memory, _user_vivid_memory
        from nexichat.healing.nightly_quota_distiller import extract_deterministic_main_points
        all_items = list(_user_vivid_memory.items())
        n_all = len(all_items)
        if n_all:
            start = _SURPLUS_USER_CURSOR % n_all
            rotated = all_items[start:] + all_items[:start]
            window = rotated[:25]
            _SURPLUS_USER_CURSOR = (start + min(25, n_all)) % n_all
        else:
            window = []
        cand_items = [
            (ck, mem) for ck, mem in window
            if isinstance(mem, dict) and mem.get("user_id") and len(mem.get("dialogue") or []) >= 6
        ]
        jobs = build_surplus_enrichment_jobs(active_user_ids=[m["user_id"] for _, m in cand_items], max_jobs=budget)
        by_uid = {m["user_id"]: (ck, m) for ck, m in cand_items}
        jobs_run = 0
        for job in jobs:
            if job.get("type") == "memory_digest_distill":
                uid = job.get("user_id")
                pair = by_uid.get(uid)
                if pair:
                    ckey, mem = pair
                    turns = [str(t.get("text") or "") for t in (mem.get("dialogue") or []) if t.get("role") == "user"]
                    pts = extract_deterministic_main_points(turns, max_points=6)
                    if pts:
                        existing = list(mem.get("facts") or [])
                        cap = max(20, len(existing))
                        merged = list(dict.fromkeys(existing + pts))[:cap]
                        if merged != existing:
                            updated_mem = dict(mem)
                            updated_mem["facts"] = merged
                            uid_key = int(uid) if str(uid).lstrip("-").isdigit() else str(uid)
                            await asyncio.wait_for(
                                _persist_vivid_memory(ckey, uid_key, mem.get("bot_id"), updated_mem, now),
                                timeout=6.0,
                            )
                            mem["facts"] = merged
                            record_surplus_job_completed("memory_digest_distill", now_ts=now)
                            jobs_run += 1
        return {"ran": True, "reason": "ok", "jobs_run": jobs_run, "remaining_pct": rem_pct}
    except Exception as ex:
        return {"ran": False, "reason": f"error:{ex}", "jobs_run": 0}
