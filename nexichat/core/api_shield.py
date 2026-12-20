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

import random
import re
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from nexichat.core.cache_utils import BoundedDict
from nexichat.core.self_heal import register_bounded_cache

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
    _SHIELD_STATS["surplus_jobs_completed"] += 1
    if job_type == "offline_brain_enrich":
        _SHIELD_STATS["surplus_offline_enriched"] += 1
    elif job_type == "memory_digest_distill":
        _SHIELD_STATS["surplus_digests_built"] += 1


def get_quota_routing_policy(
    remaining_pct: Any = 100.0,
    *,
    combined_left_pct: Optional[float] = None,
) -> Dict[str, Any]:
    """Quality-first routing policy:
    - > 20% left: FULL QUALITY MODE (best accuracy, full prompt/context, no aggressive cutting).
    - <= 20% left: LAST-20% SMART CONSERVATION MODE (compact prompts on casual chat, zero-token trivial acks,
      pause background surplus jobs, alert Owner like /storage).
    - <= 5% left: CRITICAL FALLBACK PREP (strict conservation + seamless Smart Offline DB fallback).
    """
    raw_pct: Any = combined_left_pct if combined_left_pct is not None else remaining_pct
    if isinstance(raw_pct, dict):
        if "combined_left_pct" in raw_pct:
            raw_pct = raw_pct.get("combined_left_pct", 100.0)
        elif "gemini_left_pct" in raw_pct or "groq_left_pct" in raw_pct:
            vals = [
                float(raw_pct[k])
                for k in ("gemini_left_pct", "groq_left_pct")
                if raw_pct.get(k) is not None
            ]
            raw_pct = (sum(vals) / len(vals)) if vals else 100.0
        else:
            raw_pct = 100.0
    rem = max(0.0, min(100.0, float(raw_pct)))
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
            from nexichat.core.tg_compat import safe_send_message
            await safe_send_message(client, target_owner, text, silent_errors=True)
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
        return get_quota_routing_policy(
            _LAST_LIVE_QUOTA_SNAPSHOT,
            combined_left_pct=_LAST_LIVE_QUOTA_SNAPSHOT.get("combined_left_pct"),
        )
    try:
        from nexichat.database import chatbot as _cb
        usage = getattr(_cb, "_daily_api_usage", None) or {}
        if isinstance(usage, dict) and usage.get("total_calls"):
            gem_q = max(len(_cb._get_provider_keys("gemini")) * _cb.GEMINI_DAILY_QUOTA, _cb.GEMINI_DAILY_QUOTA)
            groq_q = max(len(_cb._get_provider_keys("groq")) * _cb.GROQ_DAILY_QUOTA, _cb.GROQ_DAILY_QUOTA)
            gem_rem = max(0, gem_q - int(usage.get("gemini_calls", 0) or 0))
            groq_rem = max(0, groq_q - int(usage.get("groq_calls", 0) or 0))
            tot_q = gem_q + groq_q
            if tot_q > 0:
                return get_quota_routing_policy(round(((gem_rem + groq_rem) / tot_q) * 100.0, 1))
    except Exception:
        pass
    return get_quota_routing_policy(100.0)


async def collect_live_api_quota_snapshot(*, live_ping: bool = False) -> Dict[str, Any]:
    """Fetch 100% fresh live API usage, remaining quota %, ready/cooling slots, and IST timestamp (no stale cache)."""
    from datetime import datetime, timedelta, timezone
    from nexichat.database.chatbot import check_live_ai_apis, get_api_usage_stats
    from nexichat.modules.helpers.ai import get_key_model_health_summary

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
    snap = {
        "has_quota_data": True,
        "combined_left_pct": combined_left_pct,
        "total_remaining": total_rem,
        "total_quota": total_q,
        "checked_at_ist": now_ist,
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
