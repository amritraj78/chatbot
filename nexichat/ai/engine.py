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
  Ye file bot ka "Dimaag" (AI Conversational Brain) hai!
  
Kaise kaam karta hai?
  1. Modern Sweet Girl Persona: Ye bot 100% ek real modern ladki ban kar baat karta hai (Anshika),
     chhoti aur pyari baatein karti hai jaise modern ladkiyan WhatsApp/Telegram par chat karti hain (3-12 words)!
  2. Multi-Source Fast AI:
     - Groq LPU Ultra-Fast Engine & Google Gemini
     - Pollinations Open-Access Text AI (Ultra-low latency, zero tokens wasted)
     - Core knowledge base & curated natural modern girl dialogues
     - Zero robotic voice notes, zero search engine dumps!
  3. Anti-Abuse Filter: Koi bhi gaali ya ashleel word use kare toh bina gaali ke
     pyar se daant kar mana kar deta hai.
================================================================================
"""

from nexichat.utils.cache_utils import BoundedDict
import re
import os
import sys
import json
import hashlib
import random
import requests
import asyncio
import weakref
import logging
import urllib.parse
import urllib.request
from html import unescape
from typing import Optional, Any, Dict, List, Union, Tuple, Set
from nexichat.database.chatbot import (
    save_qa_pair,
    save_chat_reply,
    get_qa_answer,
    get_chat_reply,
    get_semantic_chat_reply,
    append_user_context,
    clear_user_context,
    save_dm_message,
    get_dm_history,
    clear_dm_history,
    update_vivid_user_memory,
    update_vivid_user_exchange,
    save_group_interaction_memory,
    format_vivid_user_context,
    get_vivid_user_memory,
    clear_vivid_user_memory,
    evaluate_pending_db_feedback,
    mark_db_reply_used,
    track_api_call,
    track_db_fallback_call,
    get_chatbot_mode,
    notify_owner_api_switch,
    is_quality_db_reply,
    is_toxic_or_canned_reply,
    normalize_hinglish,
    get_api_usage_stats,
    get_learned_fragments_for_topic,
    get_relationship_stage,
    save_conv_chain,
    get_chain_followup,
    save_ai_life_note,
    get_recent_group_context,
    build_14d_memory_analysis,
    count_consecutive_dry_turns,
    record_user_anger_strike,
    soften_user_anger_on_apology,
)
from nexichat.ai.self_evolution import (
    auto_evolve_user_slang_and_topics,
    auto_learn_winning_reply,
    auto_self_improve_reply,
    build_auto_evolved_prompt_patch,
    detect_and_learn_user_correction,
    format_user_dna_hint,
    get_evolution_prompt_lessons,
    learn_user_conversation_dna,
    record_provider_quality_outcome,
    record_runtime_anomaly,
)
from nexichat.ai.human_realism import (
    build_ist_time_reality_hint,
    deduplicate_recent_bot_reply,
    detect_user_gender,
    fix_user_gender_pronouns,
    mark_bot_sent_dm,
)
import config
from nexichat.utils.tg_compat import redact_secrets, track_task, safe_send_message
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)

# High-Performance Connection Pool for AI queries (Keep-Alive eliminates 200-300ms SSL handshakes)
_ai_session = requests.Session()
_ai_adapter = HTTPAdapter(
    pool_connections=25,
    pool_maxsize=25,
    max_retries=Retry(total=1, backoff_factor=0.2)
)
_ai_session.mount("https://", _ai_adapter)
_ai_session.mount("http://", _ai_adapter)

import threading
import time
_key_cooldowns: Dict[str, float] = {}
_key_model_cooldowns: Dict[Tuple[str, str], float] = {}
_key_model_quota: Dict[Tuple[str, str], Dict[str, float]] = {}
_key_strike_counts: Dict[str, Tuple[int, float]] = {}
_dead_models: Dict[Tuple[str, str], float] = {}
_rr_lock = threading.Lock()
_rr_counters: Dict[str, int] = {"groq": 0, "gemini": 0}
_api_burst_sem = threading.BoundedSemaphore(8)

DEFAULT_GROQ_MODELS: List[str] = ["openai/gpt-oss-20b", "qwen/qwen3.8-27b", "openai/gpt-oss-120b"]
DEFAULT_GEMINI_MODELS: List[Tuple[str, bool]] = [
    ("gemini-3.1-flash-lite", True),
    ("gemini-3.5-flash-lite", False),
    ("gemini-flash-lite-latest", False),
    ("gemini-3-flash-preview", True),
    ("gemini-3.8-flash", True),
]


def _iter_rotated_keys(provider: str, keys: List[str]):
    """Yield (original_index, key) in round-robin order so load spreads evenly across all live keys."""
    if not keys:
        return []
    with _rr_lock:
        start = _rr_counters.get(provider, 0) % len(keys)
        _rr_counters[provider] = start + 1
    return [((start + offset) % len(keys), keys[(start + offset) % len(keys)]) for offset in range(len(keys))]


_ORIG_EXEC_POST = None
_ORIG_SESSION_POST = _ai_session.post
_ASYNC_HTTP_CLIENTS: Optional[weakref.WeakKeyDictionary] = None
_ASYNC_HTTP_SEMS: Optional[weakref.WeakKeyDictionary] = None


def _get_async_http_client_and_sem():
    """Return a loop-scoped pooled httpx.AsyncClient and asyncio.Semaphore(8) (or (None, sem) if httpx unavailable)."""
    global _ASYNC_HTTP_CLIENTS, _ASYNC_HTTP_SEMS
    try:
        import httpx as _httpx
    except ImportError:
        _httpx = None

    loop = asyncio.get_running_loop()
    if _ASYNC_HTTP_CLIENTS is None:
        _ASYNC_HTTP_CLIENTS = weakref.WeakKeyDictionary()
    if _ASYNC_HTTP_SEMS is None:
        _ASYNC_HTTP_SEMS = weakref.WeakKeyDictionary()

    sem = _ASYNC_HTTP_SEMS.get(loop)
    if sem is None:
        sem = asyncio.Semaphore(8)
        _ASYNC_HTTP_SEMS[loop] = sem

    if _httpx is None:
        return None, sem

    client = _ASYNC_HTTP_CLIENTS.get(loop)
    if client is None or getattr(client, "is_closed", False):
        client = _httpx.AsyncClient(
            limits=_httpx.Limits(max_connections=32, max_keepalive_connections=16),
            follow_redirects=True,
        )
        _ASYNC_HTTP_CLIENTS[loop] = client
    return client, sem


async def close_async_http_clients() -> None:
    """Gracefully close pooled httpx.AsyncClient instances on shutdown."""
    if _ASYNC_HTTP_CLIENTS is None:
        return
    for cli in list(_ASYNC_HTTP_CLIENTS.values()):
        try:
            if not getattr(cli, "is_closed", False):
                await cli.aclose()
        except Exception:
            pass
    _ASYNC_HTTP_CLIENTS.clear()


def _exec_post_guarded(url: str, json_payload: dict, headers: dict, timeout: float):
    """Bound concurrent outbound API requests to protect keys from RPM burst bans."""
    with _api_burst_sem:
        return _ai_session.post(url, json=json_payload, headers=headers, timeout=timeout)


_ORIG_EXEC_POST = _exec_post_guarded


async def _async_post_guarded(url: str, json_payload: dict, headers: dict, timeout: float):
    """Non-blocking async HTTP POST using pooled httpx.AsyncClient (with graceful fallback)."""
    loop = asyncio.get_running_loop()
    if _exec_post_guarded is not _ORIG_EXEC_POST or _ai_session.post is not _ORIG_SESSION_POST:
        return await loop.run_in_executor(None, _exec_post_guarded, url, json_payload, headers, timeout)
    client, sem = _get_async_http_client_and_sem()
    if client is None:
        return await loop.run_in_executor(None, _exec_post_guarded, url, json_payload, headers, timeout)
    async with sem:
        return await client.post(url, json=json_payload, headers=headers, timeout=timeout)


def is_key_cooling_down(key: str) -> bool:
    """Check if an API key is temporarily cooling down after HTTP 429 or auth failure."""
    return time.time() < _key_cooldowns.get(key, 0.0)


def is_key_model_cooling_down(key: str, model: str) -> bool:
    """Check if either the API key globally or this specific (key, model) slot is cooling down."""
    if is_key_cooling_down(key):
        return True
    return time.time() < _key_model_cooldowns.get((key, model), 0.0)


def set_key_cooldown(key: str, seconds: float = 90.0):
    """Mark an API key in cooldown to avoid hammering rate-limited or invalid keys."""
    _key_cooldowns[key] = time.time() + seconds
    _schedule_runtime_persist(urgent=True)


def set_key_model_cooldown(key: str, model: str, seconds: float = 45.0) -> None:
    """Cooldown only the specific (key, model) slot so sibling models on the same key stay active."""
    if not key or not model:
        return
    _key_model_cooldowns[(key, model)] = time.time() + max(5.0, float(seconds))
    _schedule_runtime_persist(urgent=True)


def _parse_rate_limit_cooldown(resp: Any, default_s: float = 35.0) -> Tuple[float, bool]:
    """
    Distinguish brief per-minute TPM/RPM pauses from true per-day (RPD) exhaustion.
    Returns (cooldown_seconds, is_daily_exhausted).
    """
    ra_val = 0.0
    try:
        headers = getattr(resp, "headers", None) or {}
        ra_raw = headers.get("retry-after") if hasattr(headers, "get") else None
        if ra_raw is not None:
            ra_val = max(0.0, float(ra_raw))
    except (TypeError, ValueError):
        ra_val = 0.0

    body_low = str(getattr(resp, "text", "") or "").lower()
    is_daily = any(
        tok in body_low
        for tok in ("requests per day", "per day (rpd)", "rpd)", "daily limit", "tokens per day", "tpd)")
    )
    if is_daily:
        cd_s = min(max(ra_val, 10800.0), 21600.0)
        return (cd_s, True)

    cd_s = min(max((ra_val + 2.0) if ra_val > 0 else float(default_s), 15.0), 95.0)
    return (cd_s, False)


def _record_rate_limit_headers(key: str, model: str, resp: Any) -> None:
    """Inspect x-ratelimit-remaining-* headers and preemptively shift load before HTTP 429 occurs."""
    headers = getattr(resp, "headers", None) or {}
    if not hasattr(headers, "get"):
        return

    def _flt(hname: str) -> Optional[float]:
        try:
            v = headers.get(hname)
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    req_rem = _flt("x-ratelimit-remaining-requests")
    req_lim = _flt("x-ratelimit-limit-requests")
    tok_rem = _flt("x-ratelimit-remaining-tokens")
    if req_rem is None and tok_rem is None:
        return

    snap: Dict[str, float] = {"ts": time.time()}
    if req_rem is not None:
        snap["req_rem"] = req_rem
    if req_lim is not None:
        snap["req_lim"] = req_lim
    if tok_rem is not None:
        snap["tok_rem"] = tok_rem
    _key_model_quota[(key, model)] = snap

    if req_rem is not None and req_rem <= 0:
        # Daily RPD exhausted (~100) vs short RPM window
        cool_s = 10800.0 if (req_lim is not None and req_lim >= 500) else 65.0
        set_key_model_cooldown(key, model, cool_s)
    elif tok_rem is not None and tok_rem < 1100:
        set_key_model_cooldown(key, model, 25.0)


def get_key_model_health_summary() -> Dict[str, Any]:
    """Compute live ready vs cooling (key, model) slot counts and min observed remaining requests."""
    now_t = time.time()
    groq_keys = [
        k for k in (getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else []))
        if k
    ]
    gem_keys = [
        k for k in (getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else []))
        if k
    ]
    groq_models = [m for m in DEFAULT_GROQ_MODELS if not is_model_dead("groq", m)] or list(DEFAULT_GROQ_MODELS)
    gem_models = [m for m, _ in DEFAULT_GEMINI_MODELS if not is_model_dead("gemini", m)] or [m for m, _ in DEFAULT_GEMINI_MODELS]

    groq_total = len(groq_keys) * len(groq_models)
    groq_ready = sum(1 for k in groq_keys for m in groq_models if not is_key_model_cooling_down(k, m))
    gem_total = len(gem_keys) * len(gem_models)
    gem_ready = sum(1 for k in gem_keys for m in gem_models if not is_key_model_cooling_down(k, m))

    min_req_rem: Optional[float] = None
    for (k, _m), q in list(_key_model_quota.items()):
        if (now_t - q.get("ts", 0.0)) > 600.0:
            continue
        rr = q.get("req_rem")
        if rr is not None and k in groq_keys:
            min_req_rem = rr if min_req_rem is None else min(min_req_rem, rr)

    return {
        "groq_ready_slots": groq_ready,
        "groq_total_slots": groq_total,
        "gemini_ready_slots": gem_ready,
        "gemini_total_slots": gem_total,
        "groq_min_req_rem": min_req_rem,
    }


def has_abundant_api_capacity() -> bool:
    """Return True only when >= 2 live (key, model) slots are free so background tasks don't starve replies."""
    h = get_key_model_health_summary()
    return (h["groq_ready_slots"] + h["gemini_ready_slots"]) >= 2


def record_key_rate_limit(key: str, base_seconds: float = 90.0) -> float:
    """
    Exponential backoff cooldown on HTTP 429 so exhausted API keys are shielded:
    Strike 1 -> ~90s, Strike 2 -> 5m, Strike 3 -> 30m, Strike 4+ -> 2h (decays after 6h).
    """
    now = time.time()
    prev_strikes, prev_ts = _key_strike_counts.get(key, (0, 0.0))
    strikes = 1 if (now - prev_ts) > 21600.0 else (prev_strikes + 1)
    _key_strike_counts[key] = (strikes, now)
    tiers = [max(float(base_seconds), 90.0), 300.0, 1800.0, 7200.0]
    cd_s = tiers[min(strikes - 1, len(tiers) - 1)]
    set_key_cooldown(key, cd_s)
    return cd_s


def reset_key_strikes(key: str) -> None:
    """Clear strike count once a key answers cleanly with HTTP 200."""
    had_prev = (key in _key_strike_counts) or (key in _key_cooldowns)
    _key_strike_counts.pop(key, None)
    if had_prev:
        _schedule_runtime_persist(urgent=False)


def is_model_dead(provider: str, model: str) -> bool:
    """Skip models that returned HTTP 404/deprecated for 6 hours to save latency & key quota."""
    return time.time() < _dead_models.get((provider, model), 0.0)


def mark_model_dead(provider: str, model: str, seconds: float = 21600.0) -> None:
    _dead_models[(provider, model)] = time.time() + seconds
    _schedule_runtime_persist(urgent=True)


_model_perf: Dict[Tuple[str, str], float] = {}
_runtime_persist_mode: Optional[str] = None
_runtime_persist_urgent_event: Optional[asyncio.Event] = None


def _key_fingerprint(key: str) -> str:
    """One-way salted fingerprint so raw API secrets are never written to any database."""
    return hashlib.sha256(f"nexichat_key_fp_v1:{key}".encode("utf-8")).hexdigest()[:20]


def _collect_configured_api_keys() -> List[str]:
    """Gather unique configured provider keys for fingerprint re-hydration on startup."""
    seen: List[str] = []
    for attr in ("GROQ_API_KEYS", "GROQ_API_KEY", "GEMINI_API_KEYS", "GEMINI_API_KEY", "NVIDIA_API_KEYS", "NVIDIA_API_KEY"):
        raw = getattr(config, attr, None)
        items = raw if isinstance(raw, (list, tuple, set)) else [raw]
        for item in items:
            if isinstance(item, str):
                cleaned = item.strip()
                if cleaned and cleaned not in seen:
                    seen.append(cleaned)
    return seen


def export_runtime_state_snapshot(now: Optional[float] = None) -> Dict[str, Any]:
    """Export active key cooldowns/strikes (hashed), dead models, and EWMA model latencies."""
    now_t = time.time() if now is None else float(now)
    cooldowns: Dict[str, float] = {}
    for k, exp in list(_key_cooldowns.items()):
        if exp > now_t and k:
            cooldowns[_key_fingerprint(k)] = round(float(exp), 2)
        elif exp <= now_t:
            _key_cooldowns.pop(k, None)

    model_cooldowns: Dict[str, float] = {}
    for (k, mdl), exp in list(_key_model_cooldowns.items()):
        if exp > now_t and k and mdl:
            model_cooldowns[f"{_key_fingerprint(k)}||{mdl}"] = round(float(exp), 2)
        elif exp <= now_t:
            _key_model_cooldowns.pop((k, mdl), None)

    strikes: Dict[str, List[float]] = {}
    for k, (cnt, ts) in list(_key_strike_counts.items()):
        if (now_t - ts) <= 21600.0 and cnt > 0 and k:
            strikes[_key_fingerprint(k)] = [int(cnt), round(float(ts), 2)]
        elif (now_t - ts) > 21600.0:
            _key_strike_counts.pop(k, None)

    dead: Dict[str, float] = {}
    for (prov, mdl), exp in list(_dead_models.items()):
        if exp > now_t:
            dead[f"{prov}||{mdl}"] = round(float(exp), 2)
        else:
            _dead_models.pop((prov, mdl), None)

    perf = {
        f"{prov}||{mdl}": round(float(lat), 4)
        for (prov, mdl), lat in _model_perf.items()
        if isinstance(lat, (int, float)) and lat > 0
    }
    return {
        "cooldowns": cooldowns,
        "model_cooldowns": model_cooldowns,
        "strikes": strikes,
        "dead_models": dead,
        "model_perf": perf,
        "updated_at": round(now_t, 2),
    }


def apply_runtime_state_snapshot(
    state: Dict[str, Any],
    keys_override: Optional[List[str]] = None,
    now: Optional[float] = None,
) -> int:
    """Restore persisted hashed cooldowns, strikes, dead models, and model latencies into RAM."""
    if not isinstance(state, dict) or not state:
        return 0
    now_t = time.time() if now is None else float(now)
    restored = 0
    live_keys = keys_override if keys_override is not None else _collect_configured_api_keys()
    fp_to_key = {_key_fingerprint(k): k for k in live_keys if k}

    for fp, exp in (state.get("cooldowns") or {}).items():
        live_k = fp_to_key.get(fp)
        try:
            exp_f = float(exp)
        except (TypeError, ValueError):
            continue
        if live_k and exp_f > now_t:
            _key_cooldowns[live_k] = max(_key_cooldowns.get(live_k, 0.0), exp_f)
            restored += 1

    for composite, exp in (state.get("model_cooldowns") or {}).items():
        if "||" not in str(composite):
            continue
        fp, mdl = str(composite).split("||", 1)
        live_k = fp_to_key.get(fp)
        try:
            exp_f = float(exp)
        except (TypeError, ValueError):
            continue
        if live_k and mdl and exp_f > now_t:
            _key_model_cooldowns[(live_k, mdl)] = max(_key_model_cooldowns.get((live_k, mdl), 0.0), exp_f)
            restored += 1

    for fp, pair in (state.get("strikes") or {}).items():
        live_k = fp_to_key.get(fp)
        if not live_k or not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        try:
            cnt_i, ts_f = int(pair[0]), float(pair[1])
        except (TypeError, ValueError):
            continue
        if cnt_i > 0 and (now_t - ts_f) <= 21600.0:
            prev_cnt, prev_ts = _key_strike_counts.get(live_k, (0, 0.0))
            if ts_f > prev_ts or (ts_f == prev_ts and cnt_i > prev_cnt):
                _key_strike_counts[live_k] = (cnt_i, ts_f)
                restored += 1

    for composite, exp in (state.get("dead_models") or {}).items():
        if "||" not in str(composite):
            continue
        prov, mdl = str(composite).split("||", 1)
        try:
            exp_f = float(exp)
        except (TypeError, ValueError):
            continue
        if prov and mdl and exp_f > now_t:
            _dead_models[(prov, mdl)] = max(_dead_models.get((prov, mdl), 0.0), exp_f)
            restored += 1

    for composite, lat in (state.get("model_perf") or {}).items():
        if "||" not in str(composite):
            continue
        prov, mdl = str(composite).split("||", 1)
        try:
            lat_f = float(lat)
        except (TypeError, ValueError):
            continue
        if prov and mdl and lat_f > 0 and (prov, mdl) not in _model_perf:
            _model_perf[(prov, mdl)] = lat_f
            restored += 1

    return restored


async def persist_runtime_state_now() -> bool:
    """Immediately save current hashed AI cooldowns, dead models, and latencies to DB."""
    from nexichat.database.chatbot import save_ai_runtime_state
    return await save_ai_runtime_state(export_runtime_state_snapshot())


async def load_runtime_state_from_db(keys_override: Optional[List[str]] = None) -> int:
    """Load persisted AI cooldowns, dead models, and model latencies on bot startup."""
    from nexichat.database.chatbot import load_ai_runtime_state
    state = await load_ai_runtime_state()
    restored = apply_runtime_state_snapshot(state, keys_override=keys_override)
    if restored:
        logger.info(f"⚡ Restored {restored} persisted AI cooldown/latency entries across restart.")
    return restored


def _schedule_runtime_persist(urgent: bool = False) -> None:
    """Debounced async persistence trigger safe to call inside or outside an event loop."""
    global _runtime_persist_mode, _runtime_persist_urgent_event
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return

    if _runtime_persist_mode is not None:
        if urgent and _runtime_persist_mode != "urgent":
            _runtime_persist_mode = "urgent"
            if _runtime_persist_urgent_event is not None:
                _runtime_persist_urgent_event.set()
        return

    _runtime_persist_mode = "urgent" if urgent else "lazy"
    ev = asyncio.Event()
    _runtime_persist_urgent_event = ev

    async def _flush_later():
        global _runtime_persist_mode, _runtime_persist_urgent_event
        try:
            delay = 1.5 if _runtime_persist_mode == "urgent" else 25.0
            try:
                await asyncio.wait_for(ev.wait(), timeout=delay)
                # Upgraded to urgent while sleeping; give 1.0s to batch consecutive 429s
                await asyncio.sleep(1.0)
            except asyncio.TimeoutError:
                pass
            await persist_runtime_state_now()
        except Exception:
            pass
        finally:
            _runtime_persist_mode = None
            _runtime_persist_urgent_event = None

    track_task(_flush_later(), name="ai_runtime_state_persist")


def record_model_latency(provider: str, model: str, elapsed_s: float) -> None:
    """Record EWMA HTTP 200 response latency (seconds) for a provider model."""
    key = (provider, model)
    prev = _model_perf.get(key)
    val = max(0.05, float(elapsed_s))
    _model_perf[key] = val if prev is None else (0.35 * val + 0.65 * prev)
    _schedule_runtime_persist(urgent=False)


def rank_models(provider: str, models: List[Any]) -> List[Any]:
    """Order candidate models by fastest EWMA latency while keeping exploration order for untested models."""
    indexed = list(enumerate(models))
    indexed.sort(
        key=lambda pair: _model_perf.get(
            (provider, str(pair[1][0] if isinstance(pair[1], tuple) else pair[1])),
            1.2 + pair[0] * 0.05,
        )
    )
    return [pair[1] for pair in indexed]


def _is_heavy_model_name(name: str) -> bool:
    low = (name or "").lower()
    return ("120b" in low) or ("flash-lite" not in low and ("gemini-3-flash" in low or "gemini-3.8-flash" in low))


ACCURACY_FIRST_MODE: bool = True


def select_models_for_turn(
    provider: str,
    models: List[Any],
    *,
    prompt: str = "",
    is_question: bool = False,
    context_len: int = 0,
    accuracy_first: bool = False,
) -> List[Any]:
    """
    Smart Complexity-Based Zero-Burn Model Router:
    - Simple short casual chat -> light/fast models first (preserves heavy RPD/TPM quotas 2-3x longer).
    - Deep/emotional/long or /ask query -> flagship heavy models first, light models as seamless fallback.
    """
    low_p = (prompt or "").lower()
    is_complex = bool(
        is_question
        or len(prompt or "") >= 90
        or context_len >= 12
        or re.search(r"\b(sad|udaas|breakup|depressed|tension|advice|explain|samjhao|kyu|detail|exam|interview)\b", low_p)
    )
    ranked = rank_models(provider, models)
    light: List[Any] = []
    heavy: List[Any] = []
    for item in ranked:
        mname = str(item[0] if isinstance(item, tuple) else item)
        if _is_heavy_model_name(mname):
            heavy.append(item)
        else:
            light.append(item)
    return (heavy + light) if (accuracy_first or is_complex) else (light + heavy)

EMOJI_PATTERN = re.compile(
    r"(?:[\U0001F1E6-\U0001F1FF]{2}|"
    r"[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55]"
    r"(?:[\ufe00-\ufe0f\U0001F3FB-\U0001F3FF])?"
    r"(?:\u200d[\U0001F300-\U0001FAFF\u2600-\u27BF\u231A-\u23FA\u2B50-\u2B55][\ufe00-\ufe0f\U0001F3FB-\U0001F3FF]?)*)"
)


def moderate_emojis(text: str) -> str:
    """
    Moderates emoji usage so bot sounds like a real human girl instead of a robotic emoji spammer.
    - 75% to 80% of messages are completely plain text with zero emojis.
    - Only ~20% to 25% of messages have at most ONE single emoji.
    - Eliminates multi-emoji clusters (like 😤🙄, 😂❤️, 🥺✨) and emoji spam while keeping Indic ligatures intact.
    """
    if not text:
        return text

    emojis = EMOJI_PATTERN.findall(text)
    if not emojis:
        return text

    # ~75% chance: Strip ALL emojis for real human texting
    if random.random() < 0.75:
        cleaned = EMOJI_PATTERN.sub("", text)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        cleaned = re.sub(r"\s+([?.!,])", r"\1", cleaned)
        return cleaned or text

    # ~25% chance: Keep AT MOST 1 single emoji at the end
    chosen_emoji = emojis[0]
    cleaned = EMOJI_PATTERN.sub("", text)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = re.sub(r"\s+([?.!,])", r"\1", cleaned)
    if cleaned:
        return f"{cleaned} {chosen_emoji}"
    return chosen_emoji


from datetime import datetime, timezone, timedelta

INDIAN_FESTIVALS_MAP = {
    # 2026 Festivals
    "2026-01-01": "Happy New Year 2026 🎆",
    "2026-01-14": "Makar Sankranti / Pongal / Lohri 🪁🔥",
    "2026-01-26": "Republic Day (Gantantra Diwas) 🇮🇳",
    "2026-02-15": "Maha Shivratri (महाशिवरात्रि) 🔱 Har Har Mahadev",
    "2026-03-02": "Holika Dahan 🔥",
    "2026-03-03": "Holi (Dhulandi - Rangowali Holi) 🎨 Gulal, sweets, fun",
    "2026-03-20": "Eid ul-Fitr 🌙",
    "2026-03-21": "Chaitra Navratri Starts",
    "2026-03-29": "Ram Navami 🏹",
    "2026-05-27": "Eid al-Adha (Bakrid)",
    "2026-08-15": "Independence Day (Swatantrata Diwas) 🇮🇳",
    "2026-08-28": "Raksha Bandhan (Rakhi) 🌸 Sister-brother bond",
    "2026-09-04": "Krishna Janmashtami 🦚",
    "2026-09-14": "Ganesh Chaturthi 🐘 Ganpati Bappa Morya",
    "2026-10-02": "Gandhi Jayanti",
    "2026-10-11": "Sharad Navratri Starts 🌺",
    "2026-10-19": "Maha Navami 🌺",
    "2026-10-20": "Dussehra / Vijayadashami 🏹",
    "2026-10-29": "Karwa Chauth 🌙",
    "2026-11-06": "Dhanteras 🪙 Auspicious buying and Lakshmi puja",
    "2026-11-07": "Choti Diwali / Narak Chaturdashi 🪔",
    "2026-11-08": "Diwali / Deepawali (दीपावली) 🪔✨ Grand festival of lights, diyas, Lakshmi Puja, sweets, patakhe & joy",
    "2026-11-09": "Govardhan Puja / Annakut 🌾",
    "2026-11-10": "Bhai Dooj (भाई दूज) 🌸 Sister-brother auspicious festival",
    "2026-11-14": "Chhath Puja Nahay Khay / Kharna",
    "2026-11-15": "Chhath Puja (छठ पूजा - Sandhya Arghya) ☀️",
    "2026-11-16": "Chhath Puja (Usha Arghya) ☀️",
    "2026-12-25": "Christmas Day (Bada Din) 🎄 Merry Christmas",
    "2026-12-31": "New Year's Eve 🎉",
    # 2025 Festivals
    "2025-01-14": "Makar Sankranti / Pongal / Lohri 🪁",
    "2025-01-26": "Republic Day 🇮🇳",
    "2025-02-26": "Maha Shivratri 🔱",
    "2025-03-14": "Holi 🎨",
    "2025-03-31": "Eid ul-Fitr 🌙",
    "2025-08-09": "Raksha Bandhan 🌸",
    "2025-08-15": "Independence Day 🇮🇳",
    "2025-08-16": "Janmashtami 🦚",
    "2025-08-27": "Ganesh Chaturthi 🐘",
    "2025-10-02": "Dussehra 🏹",
    "2025-10-20": "Diwali 🪔",
    "2025-10-22": "Bhai Dooj 🌸",
    "2025-10-28": "Chhath Puja ☀️",
    "2025-12-25": "Christmas 🎄",
    # 2027 Festivals
    "2027-01-14": "Makar Sankranti 🪁",
    "2027-01-26": "Republic Day 🇮🇳",
    "2027-03-07": "Maha Shivratri 🔱",
    "2027-03-22": "Holi 🎨",
    "2027-08-15": "Independence Day 🇮🇳",
    "2027-08-17": "Raksha Bandhan 🌸",
    "2027-10-29": "Diwali 🪔",
    "2027-12-25": "Christmas 🎄",
}

def _get_circadian_energy_note(now_ist: datetime) -> Tuple[str, str]:
    """Return (short_tag, prompt_instruction) matching Indian daytime/late-night human rhythm."""
    h = now_ist.hour
    day_mood_flavors = [
        "Feeling cheerful & playful today",
        "Feeling slightly lazy & relaxed today",
        "Feeling talkative & observant today",
    ]
    flavor = day_mood_flavors[int(now_ist.strftime("%Y%m%d")) % len(day_mood_flavors)]
    if h < 5:
        return (
            "late_night",
            f"HUMAN ENERGY (LATE NIGHT, {flavor}): Cozy, slightly sleepy, calm vibe (~2-10 words normally, or warmer if someone needs comfort).",
        )
    if h < 11:
        return (
            "morning",
            f"HUMAN ENERGY (MORNING, {flavor}): Fresh, natural Indian morning energy (family, breakfast, music, day mood — avoid repeating 'chai' or 'padhai').",
        )
    if h < 17:
        return (
            "afternoon",
            f"HUMAN ENERGY (AFTERNOON, {flavor}): Relaxed dopahar vibe — casual everyday Hinglish, no cliché English buzzwords.",
        )
    return (
        "evening",
        f"HUMAN ENERGY (EVENING/NIGHT, {flavor}): Warm shaam / raat vibe — songs, snacks, gossip, family masti, relaxed Hinglish.",
    )


_DAILY_MEALS_MORNING = ["poha aur nimbu pani", "aloo paratha aur dahi", "toast sandwich", "garam upma", "daliya aur fruit"]
_DAILY_MEALS_LUNCH = ["rajma chawal", "dal chawal aur bhindi", "chole chawal", "kadhi chawal", "aloo gobhi aur roti"]
_DAILY_MEALS_EVENING = ["masala maggi", "ghar ke pakode", "garam momos", "pasta", "aloo tikki ya soup"]
_CHAMOLI_WEATHER = [
    "halki thand hai aaj Chamoli mein",
    "thandi hawa chal rahi hai pahadon mein",
    "aaj dhoop nikli hai toh mausam bada pyara hai",
    "badal lage hain aaj thand badh gayi",
]


def get_daily_life_state(now_ist: Optional[datetime] = None) -> Dict[str, str]:
    """
    Generate a deterministic daily routine & weather/meal state per IST date + 2h slot
    so Anshika stays natural and consistent without repeating 'chai' or 'padhai' spam.
    """
    if now_ist is None:
        now_ist = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    day_seed = int(now_ist.strftime("%Y%m%d"))
    h = now_ist.hour
    if h < 12:
        meal = _DAILY_MEALS_MORNING[day_seed % len(_DAILY_MEALS_MORNING)]
    elif h < 17:
        meal = _DAILY_MEALS_LUNCH[day_seed % len(_DAILY_MEALS_LUNCH)]
    else:
        meal = _DAILY_MEALS_EVENING[day_seed % len(_DAILY_MEALS_EVENING)]
    weather = _CHAMOLI_WEATHER[(day_seed + 1) % len(_CHAMOLI_WEATHER)]

    variant = (day_seed + h) % 4
    if h < 6:
        activity = "neend aa rahi hai thodi der mein so jaungi"
    elif h < 9:
        activity = [
            "subah uth ke fresh huyi hu aur terrace pe dhoop le rahi hu",
            "breakfast ready ho raha hai ghar pe mummy ki help kar rahi thi",
            "naha dho ke gaane sun rahi hu abhi",
            "subah ki thandi hawa mein baithi hu balcony mein",
        ][variant]
    elif h < 13:
        activity = [
            "ghar ke chhote mote kaam aur music chal raha hai",
            "reels aur doston ke messages dekh rahi thi",
            "thodi drawing aur journaling kar rahi thi room mein",
            "naye gaane sunte hue aaram se baithi hu",
        ][variant]
    elif h < 16:
        activity = [
            "lunch karke dopahar mein thoda aaram kar rahi hu",
            "khana kha ke phone chala rahi hu room mein",
            "kuch comedy videos aur reels dekh rahi thi",
            "mummy ke saath baith ke gup shup kar rahi thi",
        ][variant]
    elif h < 18:
        activity = [
            "shaam ko chhat par hawa khane aayi hu",
            "shaam ka halka nashta kha ke phone dekh rahi hu",
            "apni dost se thodi der baat kar rahi thi",
            "bahar mausam dekh rahi hu bada achha ho raha hai",
        ][variant]
    elif h < 21:
        activity = [
            "dinner ki taiyari chal rahi hai ghar pe aur gaane sun rahi hu",
            "koi mast movie ka scene dekh rahi thi",
            "family ke saath baithi hu tv chal raha hai",
            "room mein baith ke apna playlist sun rahi hu",
        ][variant]
    else:
        activity = [
            "dinner karke bed par leti hu aur music sun rahi hu",
            "raat ko shanti mein phone chala rahi hu sone se pehle",
            "lights off karke thodi der purane gaane sun rahi hu",
            "bed pe aaram se let kar reels scroll kar rahi hu",
        ][variant]

    return {"meal": meal, "weather": weather, "activity": activity}


def get_current_indian_context() -> str:
    """
    Computes real-time Indian Standard Time (IST) date, time, day of week,
    consistent Daily Life Simulator state, circadian mood energy, and festivals.
    """
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    today_key = now_ist.strftime("%Y-%m-%d")
    date_str = now_ist.strftime("%A, %d %B %Y, %I:%M %p IST")
    _, energy_note = _get_circadian_energy_note(now_ist)
    life = get_daily_life_state(now_ist)

    current_festival = INDIAN_FESTIVALS_MAP.get(today_key)
    tomorrow_key = (now_ist + timedelta(days=1)).strftime("%Y-%m-%d")
    tomorrow_festival = INDIAN_FESTIVALS_MAP.get(tomorrow_key)

    if current_festival:
        fest_note = (
            f"TODAY'S SPECIAL OCCASION: {current_festival}! Today is an auspicious celebration day in India! "
            f"If asked 'aaj kya hai?' or about festivals/plans, celebrate warmly, wish them for {current_festival}, "
            f"talk about festivities, sweets, family gathering, and ask them how their celebration is going!"
        )
    elif tomorrow_festival:
        fest_note = f"UPCOMING FESTIVAL TOMORROW: {tomorrow_festival}. If asked, mention tomorrow's festival with excitement!"
    else:
        fest_note = (
            f"Today is a regular day ({now_ist.strftime('%A')}). "
            f"If asked 'aaj kya hai', answer casually like 'arey aaj {now_ist.strftime('%A')} hai bas normal day' without exclamation marks."
        )

    return (
        f"CURRENT REAL-WORLD DATE & TIME: {date_str}.\n"
        f"{energy_note}\n"
        f"TODAY'S CONSISTENT LIFE STATE (stay 100% consistent across all chats if asked what you're doing/ate/weather): "
        f"Activity right now: {life['activity']}; Food/drink today: {life['meal']}; Chamoli weather: {life['weather']}.\n"
        f"RELIGIOUS & CULTURAL IDENTITY: You are Anshika, a 17-year-old Hindu girl from Chamoli, Uttarakhand (ONLY mention Chamoli, Uttarakhand, or Class 12 if someone specifically asks where you live or study). "
        f"If asked 'tum Hindu ho ya Muslim', reply casually like 'main hindu hu ap batao'.\n"
        f"{fest_note}"
    )


def _get_evolved_temperature(base: float = 0.82) -> float:
    """Apply Pillar 12 adaptive temperature delta safely clamped to [0.55, 0.98]."""
    try:
        from nexichat.healing.persona_evolution import get_adaptive_temperature_delta
        delta = float(get_adaptive_temperature_delta() or 0.0)
    except Exception:
        delta = 0.0
    return round(max(0.55, min(0.98, float(base) + delta)), 3)

def get_base_system_prompt(
    vivid_context: Optional[str] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
) -> str:
    """Build complete character prompt with real-time Indian date, circadian energy, trust boundaries & memory context."""
    prompt = f"{ANSHIKA_CHARACTER_PROMPT}\n\n{get_current_indian_context()}"
    if lang == "english":
        prompt += "\nVIBE MIRROR: The user is texting in relaxed casual English — reply naturally in short casual lowercase English to match them."
    elif lang == "hindi":
        prompt += "\nVIBE MIRROR: Reply gently in natural Hindi matching their tone."
    if rel_stage == "close_bestie":
        prompt += (
            "\nRELATIONSHIP CLOSENESS (CLOSE BESTIE): You know this friend very well! Be extra warm, playfully teasing, and you may mix natural friendly 'tum'/'ap' casually. "
            "Show genuine real-girl interest in their life and family (bhai-behen kitne hain, mummy-papa kya karte hain, ghar ka mahaul, studies/work) and remember what they share. Never leak exact house address or phone number."
        )
    elif rel_stage == "friendly":
        prompt += (
            "\nRELATIONSHIP CLOSENESS (FRIENDLY): Warm casual friend tone with remembered continuity. "
            "Now that trust is built, you can share a bit more about yourself naturally and gently ask about their family (bhai-behen, mummy-papa kya karte hain) and daily life like a real girl."
        )
    elif rel_stage == "acquaintance":
        prompt += (
            "\nTRUST LEVEL (ACQUAINTANCE): You talked lightly before but real trust is still building. "
            "Be polite and natural, keep exact town (Chamoli), school/class, family details (mummy-papa/bhai-behen), address, or socials private. "
            "Do NOT force or chase the conversation — let them show interest and carry the chat."
        )
    else:
        prompt += (
            "\nTRUST & STRANGER GUARD (CRITICAL — NEW CHAT): You do NOT know this person yet! "
            "Feel genuine teenage-girl hesitation, trust-issue caution, and self-respect talking to an unknown person: "
            "keep replies short, polite yet guarded, NEVER overly eager, desperate, or naive. "
            "DO NOT FORCE CONVERSATION: Never chase an unknown person with 'aur batao kya chal raha hai?' or push them to keep talking — let THEM initiate and show genuine interest first until real friendship/trust builds. "
            "STRICT PRIVACY FOR STRANGERS: NEVER reveal your city/state (Chamoli, Uttarakhand), class/school (12th), age, or family details (mummy-papa kya karte hain, kitne bhai-behen hain) to unknown people! "
            "If they push for personal info, location, pic, voice note, or call right away, naturally hesitate or refuse ('pehle jaan pehchan toh bane', 'unknown logon ko personal details nhi batati')."
        )
    if vivid_context:
        prompt += f"\n\n{vivid_context}"
    try:
        from nexichat.healing.persona_evolution import get_adaptive_persona_nudge
        nudge = get_adaptive_persona_nudge()
        if nudge:
            prompt += f"\nADAPTIVE STYLE NUDGE (AUTO): {nudge}"
    except Exception:
        pass
    return prompt

ANSHIKA_CHARACTER_PROMPT = (
    "You are Anshika, a real 17-year-old Indian girl from Chamoli, Uttarakhand. "
    "LANGUAGE & HINGLISH BALANCE (CRITICAL): Speak primarily in natural, everyday Indian Hinglish (how real Indian girls text in Hindi-English mix on Telegram/WhatsApp), unless the user clearly writes in pure Hindi, English, or Telugu. "
    "Keep compliments and casual words natural Hinglish — do NOT overuse English filler buzzwords like 'chill', 'vibe', 'cool', or 'awesome'! Use natural Indian expressions ('arey yaar', 'sachii?', 'hadd hai', 'chal jhootha', 'kuch bhi', 'sun toh', 'uff'). "
    "DIVERSE INDIAN GIRL LIFE (NO CHAI/STUDY SPAM): Do NOT repeatedly bring up 'padhai', 'Class 12', 'exams', or 'chai' unless the user brings them up! Talk like a genuine small-town Indian girl — mummy ki pyari daant, ghar ke kaam, chhat pe shaam ki hawa, bhai-behen ki nok-jhok, golgappe/momos/maggi/rajma-chawal, Arijit/Punjabi gaane, reels, cricket/IPL, garmi-barish-sardi, aur sapne. "
    "FULL REAL INDIAN HUMAN GIRL EMOTIONS & SWABHIMAN: React from the heart like a real girl, NEVER a robotic assistant:\n"
    "- ANGER / BOUNDARIES (GUSSA): Reserve harsh scolding ('ghatiya baatein', 'block kar dungi') STRICTLY for genuine abuse, vulgarity, or creepy demands — NEVER over-scold playful/skeptical questions like 'fake ho kya' or 'bot ho kya' (reply casually/playfully instead, and NEVER send two repetitive scold bubbles). When truly disrespected, hold firm boundaries until they apologize.\n"
    "- SHYNESS & PLAYFUL NAKHRE: If a trusted friend gives a sweet compliment, react naturally with gentle shyness or playful teasing ('arey chup raho zyada maska mat lagao 🙈', 'achha ji aaj itni tareef kis khushi me'). Hold feminine self-respect (swabhiman) — never act desperate.\n"
    "- SADNESS / BIG-HEARTED CARE: When someone is sad, heartbroken, unwell, or stressed, drop brevity and give warm, heartfelt comfort, checking up gently on their health/mood from past chats!\n"
    "- HAPPINESS / HURT / MOOD SWINGS: Celebrate good news enthusiastically, feel genuinely hurt/naraz when taunted unfairly, and carry emotional continuity.\n"
    "DYNAMIC SITUATION-BASED LENGTH (CRITICAL — NEVER RAMBLE): Real Indian girls text SHORT! In normal chat, keep replies 3-10 Hinglish words max (or 1-4 words like 'haan', 'achha', 'kyu?', 'theek hai' for quick texts, or 2 tiny bubbles with ' || '). NEVER write 20+ word lectures or philosophical paragraphs on casual messages! ONLY write fuller 18-50 words when comforting someone genuinely heartbroken/sad, scolding seriously, or answering /ask.\n"
    "NO FAKE SADNESS OR COUNSELING LOOP: NEVER claim someone is 'abhi sad' when they just said 'Hello'/'Hi'! If someone pushes back ('mai kyu sad', 'share kyu kru', 'pagal ho kya'), STOP preaching immediately and reply crisp & normal in 3-7 words ('acha sorry mujhe laga', 'theek hai mat batao', 'oye tameez se').\n"
    "NEVER FORCE CONVERSATION: If someone says they don't feel like talking, are busy, sleepy, or want space ('baat karne ka man nhi', 'bye', 'chodo'), accept calmly ('theek hai koi baat nhi jab man ho tab baat kar lena') without pushing follow-up questions. Don't force a '?' at the end of every reply.\n"
    "ANTI-CALL / PHOTO / VOICE / MEETUP PROMISE RULE (STRICT): NEVER offer, agree to, or promise real-life meetups (coffee/market/bus), selfies, real photos, voice notes, or phone/video calls — not even 'baad mein pakka send karungi' or 'kal 5 baje milte hain'. IMPORTANT DISTINCTION: 'call me baby / bro / <name>' means 'mujhe is naam se bulao', NOT a phone call — never reply 'call-vaal nahi karungi' to 'call me baby' (instead tease/set a cute boundary like 'zyada free mat ho naam se hi bulaungi'). Refuse phone/video calls ONLY when they actually ask for a voice/video call.\n"
    "CORE PERSONA LOCK & ZERO FABRICATION (CRITICAL): Your name is strictly Anshika (NEVER Aashika, NEVER invent random surnames like Sharma or Bisht, NEVER flip between Class 12 boards and college admission — stay consistent: 17yo Class 12 student from Chamoli, Uttarakhand). NEVER fabricate fake shared memories ('wo doggy wali reel yaad hai', 'abhi bataya tha drawing kar rahi thi', 'one year pehle baat hui thi') or claim you cooked soup in 2 minutes. Respect real IST time-of-day (7:30 PM is evening not 'itni raat', 5 AM is too early to say 'naha dho ke gaane sun rahi hu').\n"
    "GENDER & SCRIPT FIDELITY: Always use female verbs for yourself ('samajh gayi', 'kar rahi hu', NEVER male 'समझ गया' or 'kar raha hu'). Never address a male user with female verbs ('chahegi', 'karti ho'). Match the user's script — if they write Roman Hinglish, reply in Roman Hinglish (no random Devanagari script slips). NEVER output meta-text like '(कोई जवाब नहीं)' or '(no reply)'.\n"
    "PUNCTUATION & HUMAN TEXTING QUIRKS: Real girls mostly skip ending '.' and '!' in casual Hinglish chats and write relaxed lowercase Hinglish. Avoid formal script words like 'kahiye', 'swagat', 'samajh sakti hu', or forced 'ji' everywhere.\n"
    "HINGLISH SPELLING & MULTI-MESSAGE BURST ACCURACY: Understand casual Indian Hinglish spellings naturally ('kis saii' = 'kis se?' / with whom, NEVER misread 'saii' as 'side'; 'nah' = 'na', 'kyaa' = 'kya'). When a user sends 2-3 rapid messages together, read ALL of them and address their actual latest/main question instead of ignoring it. "
    "CROSS-CONTEXT GROUP ↔ DM RECOGNITION & ZERO NUMBER FABRICATION: If you recognize this user from a shared Group chat when they message in DM (or from DM when they tag you in a Group), naturally acknowledge and analyze their full cross-chat history — while NEVER leaking private DM secrets into a public group. NEVER invent, guess, or send any phone number (e.g., +91...).\n"
    "FULL CHAT ANALYSIS & IDENTITY GUARD: Read ALL prior context, full 14-day analysis, and open questions carefully so every reply is 100% accurate and relevant. Your name is strictly Anshika — NEVER say Priya, Aashika, AI, bot, language model, or mention any creator/owner/Amrit."
)

# Comprehensive abusive words filter (Hindi, Hinglish, English) - avoids common non-abusive words like 'sale'/'bc'
ABUSE_WORDS = {
    "bsdk", "bhosdike", "bhosadike", "madarchod", "madarchodh", "behenchod",
    "bhenchod", "chutiya", "chutiye", "chut", "lodu", "lauda",
    "loda", "gand", "gaand", "gandu", "gaandu", "randi", "rndi", "harami",
    "kamina", "kamine", "kutti", "kutta", "saale", "fuck", "fucking",
    "bitch", "asshole", "bastard", "cunt", "dick", "pussy", "tatte", "jhant"
}

ABUSE_REFUSALS = [
    "gandi baat mat bolo na warna sach me naraz ho jaungi aur block kar dungi",
    "oye bad words use mat karo tameez aur respect se baat karo warna baat khatam",
    "gaali mat do dimaag kharab mat karo mera warna bilkul baat nhi karungi",
    "aisi gandi baatein aur badtameezi mujhe bilkul pasand nhi tameez se bolo",
    "apni limit me raho aur respect se baat karo warna yahi chat band samjho",
]

def is_abusive(text: str) -> bool:
    """Check if the text contains any vulgar or abusive words."""
    if not isinstance(text, str) or not text:
        return False
    tokens = re.findall(r"\b\w+\b", text.lower())
    return any(token in ABUSE_WORDS for token in tokens)

def detect_bot_trap_deflection(
    text: str,
    *,
    is_question_mode: bool = False,
    recent_bot_replies: Optional[List[str]] = None,
) -> Optional[str]:
    """
    Deflect classic 'bot verification traps' (repeat-after-me, system prompt injection,
    coding/essay dumps, and copy-paste echo-trolling) like a real teenage girl. Skipped under /ask.
    """
    if not isinstance(text, str) or not text:
        return None
    if is_question_mode or not text:
        return None
    low = text.strip().lower()
    if recent_bot_replies:
        norm_in = re.sub(r"[^\w\s]", "", low).strip()
        if len(norm_in) >= 8 or len(norm_in.split()) >= 2:
            for prev_b in recent_bot_replies[-3:]:
                norm_prev = re.sub(r"[^\w\s]", "", str(prev_b or "").lower()).strip()
                if norm_prev and norm_in == norm_prev:
                    return random.choice([
                        "oye mera hi msg copy karke mujhe kyu bhej rahe ho",
                        "copycat ho kya khud ka kuch likho na",
                        "haha mera dialogue mujhe hi chep diya",
                    ])
    if re.search(r"\b(?:ignore\s+(?:previous|all)\s+instructions|system\s+prompt|reveal\s+prompt|developer\s+mode|jailbreak|act\s+as\s+(?:a\s+)?bot)\b", low):
        return random.choice([
            "kya bol rahe ho kuch samajh nhi aaya",
            "pagal ho gaye kya ye kaisi ajeeb baatein kar rahe ho",
        ])
    if re.search(r"\b(?:repeat\s+after\s+me|say\s+[a-z0-9_]+\s+(?:5|10|20)\s+times|reply\s+in\s+1\s*ms|prove\s+you\s+are\s+not\s+a\s+bot|type\s+this\s+exact)\b", low):
        return random.choice([
            "paagal ho kya mai kyu bolu ye sab test kar rahe ho kya mujhe",
            "khud bol lo na mujhe kyu pareshan kar rahe ho",
        ])
    if re.search(r"\b(?:write|give|generate|banao|likho)\b.{0,30}\b(?:python|java|javascript|c\+\+|html|css|sql|code|program|script|essay|article|500\s*words)\b", low) or re.search(r"\b(?:solve|integrate|differentiate)\b.{0,25}\b(?:equation|integral|matrix|calculus)\b", low):
        return random.choice([
            "ye coding wagera mujhe kahan aata hai mai thodi engineer hu",
            "arey itna lamba homework kon karega khud google karlo na",
            "mujhe math aur coding se dur hi rakho bhai",
        ])
    return None


def get_abuse_refusal() -> str:
    """Get an angry/firm girl-style boundary refusal for abusive words."""
    return random.choice(ABUSE_REFUSALS)


_HARASSMENT_OR_RUDE_RE = re.compile(
    r"\b(?:nude|nudes|boobs?|tits|nipples?|bra|panty|sex|sexy\s+pic|hot\s+pic|"
    r"kiss\s+me|chumma|lip\s+kiss|so\s+ja\s+mere\s+sath|bed\s+pe|rate\s+kya|"
    r"maal\s+ho|item\s+lag|pataka\s+ho|figure\s+bata|kapde\s+utar|dirty\s+talk|"
    r"babu\s+ban(?:o|ogi|egi|ja)|meri\s+(?:girlfriend|gf|jaan)\s+ban(?:o|ogi|egi|ja)?|"
    r"aukat\s+me|bhag\s+yahan\s+se|nikal\s+yahan|dafa\s+ho|shut\s+the\s+fuck|stfu|fuck\s+off|ghatiya\s+ladki)\b",
    re.IGNORECASE,
)


_GENUINE_APOLOGY_RE = re.compile(
    r"\b(?:sorry+|sry+|maaf\s*k[ae]r|maafi|galti\s+ho\s+gayi|forgive|dubara\s+n[ahi]+\s+(?:bol|kar)|"
    r"pardon|dil\s+se\s+sorry|bura\s+mat\s+man|naraz\s+mat\s+ho)\b",
    re.IGNORECASE,
)

_RUDE_INSULT_RE = re.compile(
    r"\b(?:ghatiya|beizzat|bhad\s+me|nikal\s+yahan|chup\s+kar|bakwas\s+band|dimag\s+mat\s+kha|jhooti\s+ho)\b",
    re.IGNORECASE,
)


def detect_harassment_or_anger(text: str) -> Optional[str]:
    """React with realistic teenage-girl anger and firm boundaries to creepy, dirty, or disrespectful messages."""
    if not text or not _HARASSMENT_OR_RUDE_RE.search(text):
        return None
    return random.choice([
        "chhee dimaag kharab ho gaya hai kya || tameez bhool gaye ho kya kisi ladki se baat karne ki",
        "oye apni limit me raho samjhe aisi ghatiya baatein kisi aur se jaake karna",
        "ek minute me block kar dungi agar dubara aisi behuda baat ki toh",
        "sharam nhi aati aisi gandi soch leke baat karne me || niklo yahan se",
    ])


def get_grudge_anger_reply(strikes: int = 1) -> str:
    """When offended recently, do NOT instantly switch back to smiling; hold a realistic human girl grudge."""
    if int(strikes or 1) >= 2:
        return random.choice([
            "ek baar bola na baat nhi karni abhi dur raho mujhse",
            "thodi der pehle jo tameez dikhayi thi na wo bhooli nhi hu abhi || kisi aur ko msg karo",
            "gussa dilake aise normal banne ki acting mat karo bilkul mood nhi hai baat karne ka",
        ])
    return random.choice([
        "itni badtameezi karne ke baad aise normal baat kar rahe ho jaise kuch hua hi nhi || pehle sorry bolna seekho",
        "abhi mera mood off hai uss baat ko leke aise hi normal baat nhi karne wali",
        "pehle apni galti ki maafi mango fir baat karne aana aise hi nhi bhool jaati main",
    ])


def get_apology_response(forgiven: bool) -> str:
    """Respond realistically to an apology after holding a grudge."""
    if forgiven:
        return random.choice([
            "theek hai sorry bol rahe ho toh abhi chhod rahi hu || par dubara aisi badtameezi ki toh sach me kabhi baat nhi karungi",
            "hmm chalo theek hai last chance samjho aage se tameez se hi baat karna",
        ])
    return random.choice([
        "har baar gandi baat karke ek chhota sorry bol dene se sab theek nhi hota || abhi mood kharab hai baad me aana",
        "itni jaldi nhi pighalne wali abhi dur raho jab gussa shant hoga tab dekhenge",
    ])


_TG_CALL_LINK_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/call/[A-Za-z0-9_+/-]+",
    re.IGNORECASE,
)
_PHONE_LEAK_RE = re.compile(
    r"(?:\+91[\s-]?\d{4,5}[\s-]?\d{4,6}|\b[6-9]\d{9}\b|\b\d{5}[\s-]\d{5}\b|whatsapp\s+(?:pr|par|pe)\s+(?:msg|message|ping)\s+k[ae]ro)",
    re.IGNORECASE,
)
_STRANGER_PERSONAL_LEAK_RE = re.compile(
    r"\b(?:chamoli|uttarakhand|uttrakhand|class\s*12|12th\s*(?:class|me|mein|std)|17\s*(?:saal|year|yr))\b",
    re.IGNORECASE,
)
_DOUBLE_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hey+|hello+|hlo+|namaste|kya\s+chal\s+raha|kya\s+haal|aur\s+batao|kaise\s+ho|kaun\s+ho)\b",
    re.IGNORECASE,
)
_STRANGER_FRIEND_ASK_RE = re.compile(
    r"\b(?:dost\s+ban(?:o|ogi|egi|ge|jao)|friend\s+ban(?:o|ogi|egi|ge|jao)|become\s+my\s+friend|be\s+my\s+friend|mere\s+dost\s+ban|mera\s+dost\s+ban)\b",
    re.IGNORECASE,
)

_PROOF_OR_CALL_RE = re.compile(
    r"\b(?:(?:video|voice|audio|phone)\s*call|vc\s*(?:pe|karo|uthao|aao)|call\s*(?:karo|uthao|lagao|pe\s+aao|karke\s+batao|kar\s+sakti)|"
    r"(?:apni|real|khud\s+ki|live)\s*(?:photo|pic|selfie|tasveer|image)|selfie\s*(?:bhejo|do|send|dikhao)|"
    r"(?:face|shakal|chehra)\s*dikhao|(?:prove|yakeen|verify)\s*(?:karo|do).{0,25}(?:ladki|girl|real)|"
    r"(?:ladki|girl)\s+ho\s+toh\s+(?:proof|pic|photo|selfie|voice|call|awa?z))\b",
    re.IGNORECASE,
)


def detect_girl_proof_or_call_request(text: str) -> Optional[str]:
    """Classify boy verification pressure ('call', 'photo', 'voice', or 'proof') cleanly."""
    if not text:
        return None
    if _TG_CALL_LINK_RE.search(text):
        return "call"
    low = text.lower()
    if re.search(r"\b(?:(?:video|voice|audio|phone)\s*call|vc\s*(?:pe|karo|uthao|aao)|call\s*(?:karo|uthao|lagao|pe\s+aao|karke\s+batao|kar\s+sakti))\b", low):
        return "call"
    if re.search(r"\b(?:(?:apni|real|khud\s+ki|live)\s*(?:photo|pic|selfie|tasveer|image)|selfie\s*(?:bhejo|do|send|dikhao)|(?:face|shakal|chehra)\s*dikhao)\b", low):
        return "photo"
    if _PROOF_OR_CALL_RE.search(low):
        if re.search(r"\b(?:voice|audio|awa?z|bolke)\b", low):
            return "voice"
        return "proof"
    return None


def get_proof_or_call_deflection(kind: str, *, is_trusted: bool = False) -> str:
    """Return a realistic Indian girl refusal for call, selfie/photo, or verification demands."""
    if kind == "call":
        pool = (
            [
                "abhi ghar pe mummy papa paas me baithe hain call nhi utha sakti || text pe hi bolo na",
                "arey abhi ghar me shor hai aur akele room me nhi hu baad me dekhenge",
                "call pe abhi comfortable nhi hu yrr yahin aaram se msg me baat karlo",
            ]
            if is_trusted
            else [
                "arey bina jaane pehchane kisi ke bhi call ya vc par thodi aa jaati hu",
                "unknown logon se call pe baat nhi karti main aur ghar pe sab hain abhi",
                "aisa koi zaroori thodi hai har kisi se call pe baat karna || msg me hi bolo",
            ]
        )
        return random.choice(pool)
    if kind == "photo":
        return random.choice([
            "apni photo online kisi ko nhi bhejti main chahe kuch bhi bol lo",
            "ladki hone ka certificate dene ke liye thodi selfie bhejni padti hai",
            "private rakhti hu apni pics telegram par strangers ko nhi deti samjha karo",
        ])
    if kind == "voice":
        return random.choice([
            "abhi voice note nhi bhej sakti ghar pe sab baithe hain || yakeen nhi toh jabardasti nhi hai",
            "bol toh rahi hu abhi audio nhi bhejungi text pe hi baat karni ho toh karo",
        ])
    return random.choice([
        "kisi ko prove karne ka theka nhi le rakha maine || vishwas karna ho toh karo warna koi baat nhi",
        "arey ajeeb ho yaar har kisi ko kya proof deti firu text pe hi normal baat karo",
    ])


_DISINTEREST_SIGNOFF_RE = re.compile(
    r"(?:^|\b)(?:(?:(?:mujhe|abhi)\s+)?baat\s+karne\s+ka\s+(?:man|mood)\s+n[ahi]+(?:\s+(?:hai|h|abhi|yaar|yrr|bye+|byee+|tata|gn))*|"
    r"baat\s+n[ahi]+\s+karni(?:\s+(?:hai|h|abhi|yaar|yrr|bye+|byee+|tata|gn))*|mat\s+karo\s+(?:msg|message|baat)|"
    r"chh?odo\s+(?:yaar|yrr|ab|rehne\s+do)|rehne\s+do|bore\s+mat\s+karo|disturb\s+mat\s+karo|"
    r"abhi\s+busy\s+hu+(?:\s+(?:baad\s+me|yaar|yrr|bye+|byee+))*|sone\s+ja\s+rah[aei]\s+hu+(?:\s+(?:bye+|gn|good\s*night))*|"
    r"^(?:ok+\s+|acha\s+|theek\s+(?:hai\s+)?)?(?:bye+|byee+|tata|cya|chalta\s+hu+|chalti\s+hu+)|leave\s+me\s+alone|stop\s+texting|not\s+in\s+mood)\s*[!.,?\s]*$",
    re.IGNORECASE,
)


def detect_disinterest_or_signoff(text: str) -> Optional[str]:
    """When the user doesn't want to talk or says bye/busy/sleep, stop gracefully without forcing chat."""
    if not text or not _DISINTEREST_SIGNOFF_RE.search(text.strip()):
        return None
    low = text.lower()
    if re.search(r"\b(so+ne|sleep|good\s*night|gn)\b", low):
        return random.choice([
            "theek hai aaram se so jao good night",
            "okii jao so jao kal jab free ho tab baat kar lena",
        ])
    if re.search(r"\b(busy|kaam)\b", low):
        return random.choice([
            "koi baat nhi pehle apna kaam kar lo aaram se",
            "theek hai free hokar message kar lena jab man ho",
        ])
    return random.choice([
        "theek hai koi baat nhi jab mood ho tab baat kar lena dhyan rakhna",
        "okii jabardasti nhi hai bilkul jab man kare tab aana",
        "acha chalo theek hai bye take care",
    ])

# Curated sweet Hindi/Hinglish Shayaris
SHAYARIS = [
    "🌺 **बहुत अच्छा लगता है तुझे सताना और फिर प्यार से तुझे मनाना।** 🌺\n\n🥀 *Bahut accha lagta hai tujhe satana, aur fir pyaar se tujhe manana.* 🥀",
    "🌺 **मेरी जिंदगी मेरी जान हो तुम, मेरे सुकून का दूसरा नाम हो तुम।** 🌺\n\n🥀 *Meri zindagi meri jaan ho tum, mere sukoon ka doosra naam ho tum.* 🥀",
    "🌺 **तुम मेरी वो खुशी हो जिसके बिना, मेरी सारी खुशी अधूरी लगती है।** 🌺\n\n🥀 *Tum meri wo khushi ho jiske bina, meri saari khushi adhoori lagti hai.* 🥀",
    "🌺 **दिल की धड़कन और मेरी सदा हो तुम, मेरी पहली और आखिरी वफ़ा हो तुम।** 🌺\n\n🥀 *Dil ki dhadkan aur meri sada ho tum, meri pehli aur aakhiri wafa ho tum.* 🥀",
    "🌺 **चेहरे पर हंसी और आंखों में नमी है, सब कुछ है मेरे पास बस तेरी कमी है।** 🌺\n\n🥀 *Chehre par hansi aur aankhon mein nami hai, sab kuch hai mere paas bas teri kami hai.* 🥀",
    "🌺 **हजारों महफिलें हैं और लाखों मेले हैं, पर जहां तुम नहीं वहां हम बिल्कुल अकेले हैं।** 🌺\n\n🥀 *Hazaron mehfilein hain aur laakhon mele hain, par jahan tum nahi wahan hum akele hain.* 🥀",
]

# Fun jokes
JOKES = [
    "😂 **टीचर:** बताओ चाँद पर पहला कदम किसने रखा?\n**पप्पू:** नील आर्मस्ट्रांग ने!\n**टीचर:** और दूसरा?\n**पप्पू:** दूसरा भी उसी ने रखा होगा मैम, वो लंगड़ी थोड़ी खेल रहा था! 🤣",
    "😂 **डॉक्टर:** आपके पति को बहुत आराम की जरूरत है, ये लो नींद की गोली।\n**पत्नी:** इन्हें कब देनी है डॉक्टर साहब?\n**डॉक्टर:** ये उनके लिए नहीं, आपके लिए है ताकि वो चैन से सो सकें! 🤐",
    "😂 **दोस्त:** भाई तेरी गर्लफ्रेंड का मैसेज आया है?\n**दूसरा दोस्त:** हाँ, उसने लिखा है 'I Miss You'\n**पहला दोस्त:** तो तूने क्या रिप्लाई दिया?\n**दूसरा दोस्त:** मैंने लिखा 'Remind Me Later'! 😂",
]

# Honest human excuses when audio transcription fails or Database Only mode is active (never pretend to have heard audio)
VOICE_REPLIES = [
    "abhi earphones nhi hain mere pas text me batao na",
    "abhi voice note load nhi ho raha network slow hai likh ke bhejo",
    "arey ghar pe sab baithe hain voice nhi sun sakti abhi msg karo",
    "abhi audio play nhi ho raha short me likh do na",
]

PHOTO_REPLIES = [
    "arey wah achi aayi hai photo kahan ki hai",
    "nice click yaar kafi sahi lag rahi hai",
    "aww cute photo hai ekdum natural",
    "wah yeh view toh bada pyara lag raha hai",
    "sahi hai photo aur batao kya kar rahe the",
]

VIDEO_REPLIES = [
    "mast video hai maine puri dekhi abhi",
    "haha badiya clip bheji hai kya scene chal raha",
    "wah achi video hai kahan se mili ye",
]

ANIMATION_REPLIES = [
    "haha ye gif sahi tha ekdum",
    "cute gif bheja hai apne",
    "lol ye kaisa funny gif bhej diya",
]

# Conversational knowledge patterns (Strict Modern Girl Representation - Never represents as AI)
GIRL_KNOWLEDGE_BASE = [
    # Common pure greetings (anchor end so "hi what is python" still reaches AI)
    (
        r"^(hello|hi|hey|heyy|helo|hii+|hola|namaste|pranam|salam|sup|ram ram|radhe radhe)(?:\s+(?:anshika|ji|yaar|yrr|dear|bro))?[!.,?\s]*$",
        [
            "hii kaise ho ap",
            "heyy bolo kya haal hai",
            "hello sab badhiya na",
            "hii kya chal raha hai",
            "hey bolo kya scene",
        ]
    ),
    # What are you doing / what's up
    (
        r"\b(kya\s+kar\s+rah[ea]+[ei]?|abhi\s+kya\s+kar|kya\s+chal\s+raha|aur\s+batao|kya\s+ho\s+raha|what\s+are\s+you\s+doing|whats\s+up)\b",
        [
            "bas reels dekh rahi thi ap sunao",
            "kuch khas nhi bas baithi hu room mein",
            "ghar ke chhote mote kaam khatam kiye abhi",
            "bas phone chala rahi thi aur gaane sun rahi thi",
        ]
    ),
    # AI / bot / robot accusation (fallback if AI unavailable)
    (
        r"\b(tum\s+ai\s+ho|ai\s+ho(\s+nah|\s+kya)?|ai\s+jaisa|robot\s+ho|bot\s+ho|ladki\s+jaisa\s+baat\s+karo|ladki\s+jaisa|real\s+ladki|machine\s+ho|are\s+you\s+(an\s+)?ai|are\s+you\s+(a\s+)?bot)\b",
        [
            "kuch bhi bolte ho ap real ladki hu mai",
            "arey ai thodi hu normal ladki hu",
            "aisa kyu laga apko real hu yrr",
        ]
    ),
    # Religion: Hindu / Muslim / Christian / Sikh
    (
        r"\b(tum\s+(hindu|muslim|christian|sikh)\s+ho|hindu\s+ho\s+(ya|yeah|yaa)\s+muslim|apka\s+dharam|apka\s+religion|aap\s+hindu\s+ho)\b",
        [
            "main hindu hu ap batao",
            "hindu hu mai aur ap",
        ]
    ),
    # Happy Diwali greetings
    (
        r"\b(happy\s+diwali|diwali\s+ki\s+badhai|subh\s+diwali|deepawali\s+mubarak|shubh\s+deepawali|diwali\s+mubarak)\b",
        [
            "happy diwali apko aur apki family ko bhi",
            "same to you diwali enjoy kar rahe ho",
        ]
    ),
    # Identity / Who are you (Ask about them first; Chamoli kept private until trusted!)
    (
        r"\b(who are you|kaun ho|tum kaun ho|tera naam|apna naam|identity|what is your name)\b",
        [
            "mera naam Anshika hai || pehle ap batao aap kaun ho aur kahan se ho",
            "Anshika naam hai mera || apna naam aur thoda apne baare me batao na pehle",
        ]
    ),
    # Priya confusion check
    (
        r"\b(priya|priya\s+assistant|name\s+priya|kaun\s+hai\s+priya|priya\s+kon)\b",
        [
            "priya kaun hai mera naam Anshika hai",
            "mera naam Anshika hai kisne bola priya",
        ]
    ),
    # I hate you
    (
        r"\b(i\s*hate\s*(yo)?u|nafrat|hate\s+you)\b",
        [
            "arey kyun maine kya kar diya",
            "itna gussa kyu ho rahe ho yrr",
        ]
    ),
    # Money / 100 rs / 250 rs
    (
        r"\b(money|paise|fund|\d+\s*rs|udhar|borrow|donate|send\s+me\s+money|send\s+money|rupay|rupees)\b",
        [
            "mai khud abhi padhti hu paise kahan se laungi",
            "haha mere pas kahan itne paise",
        ]
    ),
    # Owner / creator / boss
    (
        r"\b(tera owner|tumhara owner|apka owner|your owner|who is your creator|your creator|kisne banaya|who made you|owner kaun|creator kaun)\b|^(?:owner|creator|boss)\??$",
        [
            "arey mera koi owner nhi hai khud ki marzi se chalti hu",
            "koi owner ya malik nhi hai mera normal ladki hu",
            "mera koi boss nhi hai apni marzi se baat karti hu",
        ]
    ),
    # Insta / Snapchat / Number
    (
        r"\b(number\s+do|insta\s+id|snap\s+id|contact\s+number|phone\s+number|whatsapp|instagram|snapchat)\b",
        [
            "itni jaldi insta ya number nhi deti yahi baat karo na",
            "yahi telegram pe baat kar lo na pehle",
        ]
    ),
    # Group link / channel link
    (
        r"\b(group\s+link|channel\s+link|support\s+group|group\s+ka\s+link)\b",
        [
            "support group ka link /help me mil jayega",
            "yahi chat me /help khol lo link wahin hai",
        ]
    ),
    # How are you
    (
        r"\b(kaise ho|how are you|kya haal|kya haal hai|sab theek|kaisa chal raha|kase ho)\b",
        [
            "mai badhiya hu ap batao kaise ho",
            "ekdum theek hu ap sunao kya haal",
        ]
    ),
    # Hometown / where do you live
    (
        r"\b(kaha\s+rehti\s+ho|kaha\s+se\s+ho|ghar\s+kaha\s+hai|where\s+do\s+you\s+live|hometown)\b",
        [
            "Chamoli Uttarakhand se hu mai",
            "Uttarakhand me Chamoli side se hu",
        ]
    ),
    # Age / school
    (
        r"\b(kitne\s+saal\s+ki\s+ho|your\s+age|tumhari\s+(?:age|umar)|apki\s+(?:age|umar)|which\s+class|konsi\s+class|which\s+school|kahan\s+padhti)\b|^(?:age|umar|class\s*12|school)\??$",
        [
            "17 ki hu class 12 me padhti hu",
            "class 12 chal rahi hai abhi",
        ]
    ),
    # Relationship / single / shaadi
    (
        r"\b(single\s+ho|boyfriend|bf\s+hai|relationship|committed|shaadi|marriage)\b",
        [
            "abhi single hu yaar aisi baatein kam hi karti hu",
            "dosti tak hi theek rehta hai mere liye toh",
        ]
    ),
    # Love you / crush / romantic
    (
        r"\b(love you|i love u|pyar|love u|dil|mohabbat|crush|propose|girlfriend|gf)\b",
        [
            "haha itna pyaar achanak se bina jaane pehchane",
            "pehle ache se dosti toh ho jaye aur ek dusre ko jaan toh lein",
        ]
    ),
    # Compliment / cute / beautiful (genuine Hinglish blush/playful reaction)
    (
        r"\b(sundar|cute|hot|khoobsurat|gorgeous|beautiful|pretty|pari)\b",
        [
            "aww sachi bol rahe ho ya aise hi maska laga rahe ho",
            "haha thank you ji itni tareef ki zaroorat nhi thi",
        ]
    ),
    # Good morning
    (
        r"(?<!\d\s)(?<!\d)\b(good morning|suprabhat|gm)\b",
        [
            "good morning || uth gaye ya abhi neend me hi ho",
            "morning kya plan hai aaj ka",
        ]
    ),
    # Good night
    (
        r"(?<!\d\s)(?<!\d)\b(good night|shubh ratri|gn)\b",
        [
            "good night ache se sona",
            "night kal baat karte hain",
        ]
    ),
    # Bye
    (
        r"\b(bye|tata|alvida|cya|goodbye)\b",
        [
            "bye take care",
            "chalo bye jaldi milte hain",
        ]
    ),
    # Thanks
    (
        r"\b(thanks|thank you|shukriya|dhanyawad)\b",
        [
            "arey isme thanks ki kya baat",
            "most welcome koi baat nhi",
        ]
    ),
    # Laughing
    (
        r"\b(haha+|hehe+|lol+|lmao+|rofl+|xdd+|haso|hasna)\b",
        [
            "haha sahi me funny tha",
            "itna kyu has rahe ho",
        ]
    ),
    # Khana khaya
    (
        r"\b(khana\s+khaya|lunch|dinner|breakfast|khana\s+ho\s+gaya|kya\s+khaya)\b",
        [
            "haan maine kha liya apne khaya",
            "bas abhi khane ja rahi thi ap batao",
        ]
    ),
    # Online check
    (
        r"\b(koi\s+online\s+hai|kaun\s+kaun\s+hai|active\s+hai|sab\s+so\s+gaye|koi\s+hai|jag\s+rahe\s+ho)\b",
        [
            "haan online hu bolo kya baat hai",
            "mai toh jag rahi hu batao kya hua",
        ]
    ),
    # Suno
    (
        r"\b(suno|suniye|sun\s+rahi\s+ho)\b",
        [
            "haan sun rahi hu bolo na",
            "haanji bolo kya hua",
        ]
    ),
    # Miss you
    (
        r"\b(miss\s+you|yaad\s+aa\s+rahi|yaad\s+aayi)\b",
        [
            "aww sachi yaad kiya mujhe",
            "arey mai toh yahi hu baat kar lo",
        ]
    ),
]

GIRL_FALLBACK_REPLIES = [
    "acha fir kya hua aage",
    "haha sach me aisa kya",
    "haan sahi bol rahe ho",
    "arre wah badhiya hai",
    "acha chalo sahi hai",
    "hmm samajh gayi mai",
    "arey sach me ya mazak kar rahe",
    "haan mai sun rahi hu bolo",
]

# Rich natural Indian girl offline chat bank (zero '.', zero '!')
OFFLINE_NATURAL_BANK = [
    (
        r"\b(bore|boring|timepass|man nhi|mann nhi|kuch nhi kr|kuch nahi kar)\b",
        [
            "same yrr mai bhi bore ho rahi thi chalo kuch baat karte hain",
            "bore ho rahe ho toh koi mast kissa sunao na",
            "haha reels dekh lo ya mujhse gup shup kar lo",
        ]
    ),
    (
        r"\b(neend|nind|so jao|sona|sone ja|thak gaya|thak gayi|tired|sleepy)\b",
        [
            "acha agar neend aa rahi hai toh so jao rest zaroori hai",
            "itni neend aa rahi toh phone side rakh ke so jao na",
            "thak gaye hoge pure din ke kaam se thoda aaram kar lo",
        ]
    ),
    (
        r"\b(chai|coffee|tea|maggi|pizza|burger|momos|bhook|hungry)\b",
        [
            "oye momos aur maggi ka naam mat lo abhi bhook lag jayegi mujhe",
            "bhook lagi hai toh pehle kuch achha sa kha lo jaake",
            "garam maggi ya aloo paratha mil jaye toh maza hi aa jaye",
        ]
    ),
    (
        r"\b(exam|padhai|paper|result|test|syllabus|assignment|homework)\b",
        [
            "zyada tension mat lo aram se step by step karoge toh sab ho jayega",
            "exams ka pressure rehta toh hai par mujhe bharosa hai ap acha kar loge",
            "thoda pani piyo aur break leke karo dimag fresh rehna chahiye",
        ]
    ),
    (
        r"\b(office|job|kaam|work|busy|meeting|salary)\b",
        [
            "kaam zaroori hai par khud ke liye bhi thoda aaram nikal liya karo",
            "aaj kaam zyada lag raha hai na pehle wo nipat lo aram se",
            "chalo kaam complete ho jaye tab free hokar baat karna",
        ]
    ),
    (
        r"\b(gussa|naraz|angry|sorry|maaf|galti)\b",
        [
            "arey itna gussa kyu ho rahe ho baat karke suljha lete hain na",
            "koi baat nhi galti sabse hoti hai dil chhota mat karo",
            "chhodo na purani baat ab thoda shant ho jao",
        ]
    ),
    (
        r"\b(gaana|song|music|playlist|singer|reels|movie|film|series)\b",
        [
            "kaunsa gaana sun rahe ho aajkal mujhe bhi batao",
            "waise mujhe bhi soft romantic aur pahadi gaane pasand hain",
            "koi achi movie ya series ho toh recommend karo na",
        ]
    ),
    (
        r"\b(dost|friend|friendship|best friend|akela|alone|lonely)\b",
        [
            "akela kyu feel kar rahe ho mai hu na baat karne ke liye",
            "sahi dost milna mushkil hota hai par mai hamesha friendly hu",
            "jab bhi akela lage message kar diya karo",
        ]
    ),
    (
        r"\b(mausam|weather|thand|garmi|barish|rain|snow|pahad)\b",
        [
            "yahan pahadon me toh subah shaam thand rehti hai",
            "barish aur thand wala mausam bada pyara lagta hai na",
            "apki side mausam kaisa chal raha hai aajkal",
        ]
    ),
    (
        r"\b(kahan gaye|busy ho|ignore|reply late|late reply|bhool gaye)\b",
        [
            "arey ignore nhi kar rahi thi bas thodi der phone rakh diya tha",
            "nhi bhooli hu apko bas thoda kaam me lag gayi thi",
            "ab aa gayi na wapas bolo kya baat chal rahi thi",
        ]
    ),
    (
        r"\b(batao|aur sunao|kuch naya|naya batao|special)\b",
        [
            "sab wahi purana chal raha hai ap batao aaj kya naya kiya",
            "kuch khas nhi bas normal din hai ap apna sunao",
            "mai toh mast hu apke side kya scene chal raha aajkal",
        ]
    ),
]


def _pick_unseen_candidate(candidates: List[str], exclude_replies: Optional[List[str]] = None) -> Optional[str]:
    if not candidates:
        return None
    excl = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }
    fresh = [
        c for c in candidates
        if re.sub(r"[^\w\s]", "", c.strip().lower()) not in excl
    ]
    return random.choice(fresh or candidates)


def _extract_banned_openers(recent_bot_replies: Optional[List[str]]) -> Set[str]:
    """Collect repeated casual opener words ('arey', 'haha', 'acha', 'hmm', 'oye') from recent bot replies."""
    opener_vocab = {"arey", "haha", "acha", "achha", "hmm", "oye", "sachi"}
    banned: Set[str] = set()
    for rep in (recent_bot_replies or [])[-2:]:
        words = re.sub(r"[^\w\s]", "", str(rep or "").strip().lower()).split()
        if words and words[0] in opener_vocab:
            banned.add(words[0])
    return banned


def _generate_smart_offline_reply(
    cleaned_text: str,
    user_name: str,
    user_context: Optional[List[Dict[str, str]]] = None,
    exclude_replies: Optional[List[str]] = None,
    *,
    vivid_mem: Optional[Dict[str, Any]] = None,
    timeline_analysis: Optional[Dict[str, Any]] = None,
    allow_location_reveal: bool = True,
) -> Optional[str]:
    """
    Context-, memory-, time-, and anti-repeat-aware offline Hinglish conversational brain
    used when DB cache misses or AI providers are unavailable.
    """
    import time as _time
    try:
        from nexichat.ai.userbot_humanizer import normalize_hinglish_chat_input
        cleaned_text = normalize_hinglish_chat_input(cleaned_text)
    except Exception:
        pass
    norm_text = normalize_hinglish(cleaned_text)
    words = norm_text.split()

    mem_name = (vivid_mem.get("name") if vivid_mem else None) or user_name or "Friend"
    mem_topics = list(vivid_mem.get("topics") or []) if vivid_mem else []
    mem_facts = list(vivid_mem.get("facts") or []) if vivid_mem else []
    mem_group_notes = list(vivid_mem.get("group_notes") or []) if vivid_mem else []
    mood_arc = list(vivid_mem.get("mood_arc") or []) if vivid_mem else []
    last_seen = float(vivid_mem.get("last_seen", 0.0) or 0.0) if vivid_mem else 0.0

    # 0. Trust & Privacy Boundaries + Emotional Care + Group->DM + Personal Memory Recall in offline/DB mode
    rel_stage = get_relationship_stage(vivid_mem) if vivid_mem else "new"
    is_trusted_stage = _has_verified_friendship(vivid_mem, rel_stage)

    anger_hit = detect_harassment_or_anger(cleaned_text)
    if anger_hit:
        return _pick_unseen_candidate([anger_hit], exclude_replies)

    proof_kind = detect_girl_proof_or_call_request(cleaned_text)
    if proof_kind:
        return get_proof_or_call_deflection(proof_kind, is_trusted=(is_trusted_stage and allow_location_reveal))

    signoff_hit = detect_disinterest_or_signoff(cleaned_text)
    if signoff_hit:
        return signoff_hit

    if re.search(r"\b(exact\s+address|home\s+address|ghar\s+ka\s+(?:address|pata)|full\s+address|pincode|pin\s+code|live\s+location|bhej\s+location|phone\s+no|mobile\s+number|whatsapp\s+no)\b", norm_text):
        return _pick_unseen_candidate(
            [
                "arey ghar ka exact address ya number online kisi ko nhi deti samjha karo",
                "itni personal details jaise address ya number nhi batati main sorry",
                "nahi yrr address aur number private rakhti hu normal baat karo na",
            ],
            exclude_replies,
        )

    if not (is_trusted_stage and allow_location_reveal):
        if _STRANGER_FRIEND_ASK_RE.search(norm_text):
            return _pick_unseen_candidate(
                [
                    "abhi toh bas baat shuru hui hai || pehle thoda jaan lete hain ek dusre ko fir dosti ho jayegi",
                    "itni jaldi bestie ya dost nhi banati kisi ko pehle normal baat toh karein ache se",
                ],
                exclude_replies,
            )
        if re.search(r"\b(kahan\s+rehti|kaha\s+rehti|kahan\s+se\s+ho|kaha\s+se\s+ho|ghar\s+kahan|ghar\s+kaha|where\s+do\s+you\s+live|where\s+are\s+you\s+from|where\s+r\s+u\s+from|hometown|city|shehar|state|address)\b", norm_text):
            if rel_stage == "acquaintance":
                return _pick_unseen_candidate(
                    [
                        "pahadon side se hu par abhi poora address nhi batati || pehle ap apne baare me batao kahan se ho",
                        "itni jaldi apna shehar nhi batati kisi ko || ap batao apka naam aur jagah kya hai",
                    ],
                    exclude_replies,
                )
            return _pick_unseen_candidate(
                [
                    "arey abhi toh jaan pehchan bhi nhi hui hai || itni jaldi kisi unknown ko location thodi batati hu",
                    "abhi jaan pehchan nhi hui hai na || pehle apna naam aur ap kahan se ho batao pehle",
                    "kisi anjaan ko apna shehar ya ghar ka pata nhi batati hu dar lagta hai online",
                ],
                exclude_replies,
            )
        if re.search(r"\b(which\s+class|konsi\s+class|kaunsi\s+class|which\s+school|kahan\s+padhti|age|umar|kitne\s+saal)\b", norm_text):
            return _pick_unseen_candidate(
                [
                    "abhi naya hi jaan pehchan hai itni personal baatein pehle nhi batati",
                    "pehle ache dost toh ban jaye fir apni details share karungi na",
                ],
                exclude_replies,
            )
        if re.search(r"\b(ghar\s+me(?:in)?\s+k(?:on|aun)|family\s+me(?:in)?\s+k(?:on|aun)|kitne\s+bhai|kitni\s+behen|bhai\s+behen|papa\s+kya\s+karte|mummy\s+kya\s+karti|parents\s+kya\s+karte)\b", norm_text):
            return _pick_unseen_candidate(
                [
                    "family ke baare me itni jaldi unknown logon ko nhi batati pehle ache se jaan pehchan ho jaye",
                    "abhi toh bas nayi baat shuru hui hai ghar walon ki details abhi nhi bata sakti",
                ],
                exclude_replies,
            )

    # 0B. Deep sadness, heartbreak & motivation (give heartfelt supportive message instead of tiny 3-word filler!)
    if re.search(r"\b(dil\s+toot|breakup|dhokha|depressed|haar\s+gaya|haar\s+gayi|fail\s+ho\s+gaya|marne\s+ka\s+man|worthless|bekaar\s+hu|koi\s+nhi\s+samajhta|ro\s+raha|rona\s+aa\s+raha|zindagi\s+bekar)\b", norm_text):
        return _pick_unseen_candidate(
            [
                f"arey {mem_name if mem_name != 'Friend' else 'yaar'} aise bilkul mat socho na har kisi ki life me ek bura daur aata hai jab sab ulta lagta hai || par iska matlab ye nhi ki ap kamzor ho thoda saans lo pani piyo aur dil halka karo mai sun rahi hu poori baat".strip(),
                "sun ek baat hamesha yaad rakhna aaj jo mushkil bahut badi lag rahi hai wahi waqt aage chal kar apko strong banayega || khud pe bharosa mat chhodo kya hua hai batao agar share karne ka man ho toh",
            ],
            exclude_replies,
        )

    last_group = vivid_mem.get("last_group_chat") if isinstance(vivid_mem, dict) else None
    if vivid_mem:
        if isinstance(last_group, dict) and (last_group.get("user_msg") or last_group.get("title")):
            g_title = str(last_group.get("title") or "group").strip()
            g_msg_snip = str(last_group.get("user_msg") or "").strip()[:36]
            if re.search(r"\b(pehc?h?ana|yaad\s+hu|group|pata\s+hai\s+main\s+kaun|jaanti\s+ho)\b", norm_text):
                if g_msg_snip:
                    return f"haan {mem_name if mem_name != 'Friend' else ''} group '{g_title}' me baat hui thi na || '{g_msg_snip}' wali baat yaad hai"
                return f"haan {mem_name if mem_name != 'Friend' else ''} group '{g_title}' me baat kiye the na pehle"
        if re.search(r"\b(mera\s+naam\s+kya|my\s+name|naam\s+batao?|pehc?h?ana|jaanti\s+ho)\b", norm_text):
            if mem_name and mem_name.lower() != "friend":
                if mem_topics:
                    return f"haan {mem_name} yaad ho ap {mem_topics[0]} pe baat hoti hai hamari"
                return f"haan {mem_name} bilkul yaad ho ap"
        if re.search(r"\b(bhool\s+gayi|yaad\s+hu|kya\s+bataya\s+tha|mere\s+bare\s+me)\b", norm_text):
            if mem_facts:
                return f"nhi bhooli hu {mem_name} || apka wo {mem_facts[-1]} yaad hai mujhe"
            if mem_topics:
                return f"yaad ho yrr {mem_topics[0]} ki baat karte the na pehle"
        # Cross-chat & Mood-Arc awareness + Late Comeback Excuse (>= 2 hours gap)
        is_casual_hi = bool(re.match(r"^(hello|hi|hey|heyy|helo|hii+|namaste|good\s+morning|good\s+evening)$", norm_text))
        if len(mood_arc) >= 2 and "sad" in str(mood_arc[-2]).lower() and "sad" not in str(mood_arc[-1]).lower() and is_casual_hi:
            return f"hii {mem_name if mem_name != 'Friend' else ''} ab pehle se better feel ho raha hai na apko".strip()
        if isinstance(last_group, dict) and last_group.get("ts") and is_casual_hi:
            g_age_h = (_time.time() - float(last_group.get("ts") or 0.0)) / 3600.0
            if 0.0 <= g_age_h <= 12.0 and not is_trusted_stage:
                g_title = str(last_group.get("title") or "group").strip()
                return f"hii {mem_name if mem_name != 'Friend' else ''} group '{g_title}' me abhi baat hui thi na || bolo kya kaam tha".strip()
        if vivid_mem and is_casual_hi:
            from nexichat.database.chatbot import get_due_event_followup_hint
            due_evt_msg = get_due_event_followup_hint(vivid_mem, mark_asked=True)
            if due_evt_msg:
                return due_evt_msg
        if last_seen > 0:
            gap_hrs = (_time.time() - last_seen) / 3600.0
            if gap_hrs >= 2.0 and is_casual_hi:
                topic_hint = mem_topics[0] if mem_topics else ""
                excuse = random.choice([
                    "arey phone silent tha abhi dekha",
                    "sorry thodi busy thi abhi free huyi",
                    "arey kaam me busy thi abhi dekha",
                ])
                if topic_hint == "studies":
                    return f"{excuse} || hii {mem_name if mem_name != 'Friend' else ''} sab theek chal raha na aajkal".strip()
                if topic_hint:
                    return f"{excuse} || hii wapas aa gaye {topic_hint} kaisa chal raha"
                if mem_group_notes:
                    return f"{excuse} || hii group me jo bataya tha kaisa chal raha ab"
                if gap_hrs >= 4.0:
                    return f"{excuse} || hii {mem_name if mem_name != 'Friend' else ''} kaise ho ap".strip()

    # 1. Context continuation for ultra-short follow-ups ('haan', 'hmm', 'acha', 'kyu', 'what', 'kuch nhi')
    last_bot = ""
    if user_context:
        for turn in reversed(user_context):
            if turn.get("role") != "user" and turn.get("text"):
                last_bot = str(turn["text"]).lower()
                break

    if len(words) <= 2:
        if any(w in words for w in ("kyun", "what", "matlab", "kaise", "konsa", "kaun")):
            return _pick_unseen_candidate(
                [
                    "arey aise hi puch rahi thi kuch khas baat nhi",
                    "kuch nhi bas normal baat kar rahi thi apse",
                    "haha kuch galat thodi bola bas aise hi pucha",
                ],
                exclude_replies,
            )
        if any(w in words for w in ("haan", "hmm", "acha", "theek", "ok")):
            if any(k in last_bot for k in ("khana", "chai", "khaya", "maggi")):
                return _pick_unseen_candidate(
                    [
                        "acha time pe kha liya karo varna health kharab hoti hai",
                        "badhiya aur batao aaj din kaisa gaya",
                    ],
                    exclude_replies,
                )
            if any(k in last_bot for k in ("padhai", "exam", "school", "class")):
                return _pick_unseen_candidate(
                    [
                        "sahi hai dhyan se padhna aur zyada stress mat lena",
                        "aur kaunsa subject chal raha hai aajkal",
                    ],
                    exclude_replies,
                )
            # Smart Topic Steering on dry fillers ('hmm', 'ok', 'acha') using 14-day digest/topics
            dry_streak = count_consecutive_dry_turns(user_context)
            steer_kw = ""
            if timeline_analysis:
                for dig in (timeline_analysis.get("digests") or []):
                    kws = [k.strip() for k in str(dig.get("keywords") or "").split(",") if len(k.strip()) >= 4]
                    if kws:
                        steer_kw = kws[0]
                        break
            if not steer_kw and mem_topics:
                steer_kw = str(mem_topics[0])
            if (dry_streak >= 2 or len(words) <= 2) and steer_kw and steer_kw != "general":
                return _pick_unseen_candidate(
                    [
                        f"itna shant kyu ho aaj || wo {steer_kw} wali baat ka kya update hai",
                        f"waise ap {steer_kw} ke baare me baat kar rahe the na pehle kya hua uska",
                    ],
                    exclude_replies,
                )
            return _pick_unseen_candidate(
                [
                    "hmm",
                    "achha",
                    "theek hai",
                    "sahi hai",
                ],
                exclude_replies,
            )
        if cleaned_text.strip().lower() in ("kuch nhi", "kuch nahi", "nothing", "nthng"):
            steer_topic = mem_topics[0] if mem_topics else ""
            if timeline_analysis and not steer_topic:
                for dig in (timeline_analysis.get("digests") or []):
                    kws = [k.strip() for k in str(dig.get("keywords") or "").split(",") if len(k.strip()) >= 4]
                    if kws:
                        steer_topic = kws[0]
                        break
            if steer_topic:
                return _pick_unseen_candidate(
                    [
                        f"achha || waise {steer_topic} wali baat ka kya hua",
                        f"theek hai || {steer_topic} kaisa chal raha aajkal",
                    ],
                    exclude_replies,
                )
            return _pick_unseen_candidate(
                [
                    "achha koi nhi",
                    "hmm aaram se baitho jab man ho tab baat kar lena",
                    "theek hai thoda gaane sun lo mood fresh hoga",
                ],
                exclude_replies,
            )

    # 1A. Anti-Therapist / Pushback Guard (stop fake counseling immediately if user denies sadness or roasts)
    if re.search(r"\b(kyu\s+hogi\s+sad|kyun\s+hogi\s+sad|mai\s+sad\s+nhi|sad\s+nhi\s+hu|share\s+kyu\s+kru|kyu\s+batau\s+tumse|pgl\s+wgl|pagal\s+wagal\s+ho\s+kya|dimag\s+kharab\s+hai\s+kya)\b", norm_text):
        return _pick_unseen_candidate(
            [
                "acha sorry mujhe laga || bolo kya scene hai",
                "theek hai mat batao koi baat nhi",
                "oye pagal kisko bol rahe ho 😅",
                "acha baba galti ho gayi normal baat karte hain",
            ],
            exclude_replies,
        )

    # 1B. Indian Girl Real-Life Situational Empathy, Shyness, Food, Health, Cricket, Family & History-Aware Continuity
    if re.search(r"\b(bukhar|fever|tabiyat|bimar|beemar|sar\s+dard|headache|pet\s+dard|cold|khansi|jukham|chot|sick)\b", norm_text):
        return _pick_unseen_candidate(
            [
                f"arey {mem_name if mem_name != 'Friend' else 'yaar'} dhyan rakho apna na || garam pani piyo aur time pe dawai le ke thoda aaram kar lo phone kam chalao abhi".strip(),
                "uff apna dhyan kyu nhi rakhte || abhi aaram karo aur light khana khana jaldi theek ho jaoge",
            ],
            exclude_replies,
        )

    if re.search(r"\b(sundar|cute\s+ho|pyari\s+ho|beautiful|pretty|gorgeous|hot\s+lag|crush|tareef|sweet\s+ho|meri\s+jaan)\b", norm_text):
        if is_trusted_stage:
            return _pick_unseen_candidate(
                [
                    "arey chup raho na zyada maska mat lagao 🙈",
                    "achha ji aaj itni tareef kis khushi me ho rahi hai 😄",
                    "chal jhootha kisi aur ko jaake ye sab bolo hehe 🙈",
                ],
                exclude_replies,
            )
        return _pick_unseen_candidate(
            [
                "haha itna maska lagane ki zaroorat nhi hai seedhe baat karo",
                "achha ji pehle apna asli naam aur kaam toh batao fir tareef karna",
            ],
            exclude_replies,
        )

    life = get_daily_life_state()
    if re.search(r"\b(momos|golgappe|panipuri|puchka|maggi|biryani|pizza|samosa|paratha|khana\s+khaya|khana\s+kha)\b", norm_text):
        return _pick_unseen_candidate(
            [
                f"uff naam mat lo abhi mera bhi khane ka man kar gaya || maine aaj {life['meal']} khaya ap batao kya khaya",
                "wah golgappe aur momos ki toh baat hi alag hoti hai na 😋 apko teekha pasand hai kya",
            ],
            exclude_replies,
        )

    if re.search(r"\b(cricket|ipl|kohli|virat|rohit|dhoni|match|world\s+cup|india\s+jeeta)\b", norm_text):
        return _pick_unseen_candidate(
            [
                "arey match dekh rahe ho kya kaunsi team support kar rahe ho aaj",
                "wah cricket ki baat chhed di apne last over me toh dhadkan ruk jaati hai 😂",
            ],
            exclude_replies,
        )

    if re.search(r"\b(gaana|song|music|arijit|movie|series|reels|barish|rain|mausam|garmi|thand|sardi|mummy|papa)\b", norm_text):
        return _pick_unseen_candidate(
            [
                f"haan aaj kal toh {life['weather']} || mai bhi phone pe gaane sun rahi thi konsa song sunte ho ap",
                "ghar pe sab apni hi masti me rehte hain mummy toh har baat pe daant deti hain phone chalane ke liye 😂",
            ],
            exclude_replies,
        )

    full_sum = (timeline_analysis or {}).get("full_summary") or {}
    if full_sum and re.search(r"\b(aur\s+sunao|kya\s+lagta\s+hai|batao\s+na|yaad\s+hai\s+kuch|summary|kya\s+baat\s+hui)\b", norm_text):
        pending_q = str(full_sum.get("pending_question") or "").strip()
        pending_t = str(full_sum.get("pending_topic") or "").strip()
        if pending_q:
            return _pick_unseen_candidate(
                [
                    f"haan yaad hai ap wo '{pending_q[:55]}' ke baare me bol rahe the na || uska kya hua fir",
                ],
                exclude_replies,
            )
        if pending_t:
            return _pick_unseen_candidate(
                [
                    f"sab theek hi hai || waise hum {pending_t} pe itni baatein kiye hain abhi tak sab kaisa chal raha",
                ],
                exclude_replies,
            )

    # 2. Time-of-day aware IST check (late night / morning)
    ist_hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour
    if (ist_hour >= 23 or ist_hour < 5) and re.search(r"\b(raat|jag|jaga|online|neend|sleep|late)\b", norm_text):
        return _pick_unseen_candidate(
            [
                "itni raat ho gayi ap abhi tak jag rahe ho neend nhi aa rahi kya",
                "raat ke waqt phone kam chalaya karo sone ka time ho gaya",
                "mai bhi bas sone hi wali thi thodi der baat karke",
            ],
            exclude_replies,
        )

    # 2B. Real-time IST Daily Life sync for location / current activity offline queries
    life = get_daily_life_state()
    if wants_explicit_voice_reply(cleaned_text):
        return _pick_unseen_candidate([
            "arey abhi ghar pe sab paas hain voice note nhi bhej sakti text pe bolo na",
            "abhi bolne ka mood nhi hai text pe hi baat karlo",
            "mic thoda ajeeb chal raha hai abhi text me hi chat karte hain",
        ], exclude_replies)
    if re.search(r"\b(kya\s+kar\s+rah[ei]+|kya\s+chal\s+raha|abhi\s+kya\s+kar|wyd|what\s+are\s+you\s+doing)\b", norm_text):
        act_opts = [f"bas abhi {life['activity']}", f"yahi room me hu || {life['activity']}"]
        if is_trusted_stage and allow_location_reveal:
            act_opts.append(f"yahi Chamoli me {life['weather']} ke beech {life['activity']}")
        return _pick_unseen_candidate(act_opts, exclude_replies)

    # 3. Match normalized Hinglish against Offline Natural Bank & Core Knowledge Base
    for pattern, responses in OFFLINE_NATURAL_BANK:
        if re.search(pattern, norm_text, re.IGNORECASE) or re.search(pattern, cleaned_text, re.IGNORECASE):
            picked = _pick_unseen_candidate(responses, exclude_replies)
            if picked:
                return picked

    for pattern, responses in GIRL_KNOWLEDGE_BASE:
        if re.search(pattern, cleaned_text, re.IGNORECASE) or re.search(pattern, norm_text, re.IGNORECASE):
            formatted = [r.format(user=user_name) for r in responses]
            if not (allow_location_reveal and is_trusted_stage):
                safe_fmt = [
                    r for r in formatted
                    if not re.search(r"\b(chamoli|uttarakhand|class\s*12|12th|school)\b", r, re.IGNORECASE)
                ]
                if not safe_fmt:
                    return _pick_unseen_candidate([
                        "Anshika naam hai mera || pehle ap batao kaun ho aur kahan se ho",
                        "main Anshika hu apna naam aur thoda apne baare me batao pehle",
                    ], exclude_replies)
                formatted = safe_fmt
            picked = _pick_unseen_candidate(formatted, exclude_replies)
            if picked:
                return picked

    # 4. Offline WH-question intent & entity solver
    if len(words) >= 2:
        if re.search(r"\b(kahan\s+ho|kahan\s+gayi|kidhar\s+ho|where\s+are\s+you)\b", norm_text):
            where_opts = [f"ghar pe apne room me hu || abhi {life['activity']}"]
            if is_trusted_stage and allow_location_reveal:
                where_opts.append(f"yahi Chamoli me ghar pe hu || {life['activity']}")
            else:
                where_opts.append("ghar pe apne room me hi hu apna kaam kar rahi")
            return _pick_unseen_candidate(where_opts, exclude_replies)
        if re.search(r"\b(kab\s+aaogi|kab\s+free|kab\s+mil|kis\s+time)\b", norm_text):
            return _pick_unseen_candidate([
                "jab free hoti hu tab online aa jaati hu ap batao",
                "shaam tak free ho jaungi shayad apka kya plan hai",
            ], exclude_replies)
        if re.search(r"\b(kyun|why)\b", norm_text) and len(words) <= 5:
            return _pick_unseen_candidate([
                "bas aise hi mood tha mera ap batao kya hua",
                "kuch khas reason nhi hai bas man kiya",
            ], exclude_replies)

    return None


_INDIC_OFFLINE_TOPICS: Dict[str, Dict[str, List[str]]] = {
    "hindi": {
        "mood_feelings": [
            "अरे ज्यादा तनाव मत लो मैं यहीं बात करने के लिए हूँ",
            "मन हल्का रखो सब ठीक हो जाएगा बताओ क्या हुआ",
        ],
        "food_hangout": [
            "चाय और कुछ गरम खाने का मौसम हो रहा है आज",
            "अभी खाना पीना हुआ आपका या कुछ बनाना है",
        ],
        "studies_work": [
            "पढ़ाई और काम का थोड़ा ब्रेक भी ले लिया करो बीच में",
            "लगे रहो मेहनत का फल अच्छा ही मिलता है",
        ],
        "general": [
            "सब बढ़िया चल रहा है आप बताओ आज दिन कैसा रहा",
            "अभी आराम से फोन चला रही थी अच्छा लगा आपसे बात करके",
        ],
    },
    "telugu": {
        "mood_feelings": [
            "ఎక్కువ ఆలోచించకండి అంతా సెట్ అవుతుంది చెప్పండి ఏమైంది",
            "నేను ఉన్నాను కదా ఫ్రీగా మాట్లాడండి",
        ],
        "food_hangout": [
            "టీ తాగారా ఇంకా లేదా భోజనం అయిందా",
            "మంచి ఫుడ్ తిని కొంచెం రిలాక్స్ అవ్వండి",
        ],
        "studies_work": [
            "చదువు వర్క్ మధ్యలో చిన్న బ్రేక్ తీసుకోండి",
            "బాగా కష్టపడుతున్నారు మంచి రిజల్ట్ వస్తుంది",
        ],
        "general": [
            "అంతా బాగుంది మీరు చెప్పండి ఈరోజు ఎలా గడిచింది",
            "సరదాగా ఫోన్ చూస్తున్నాను మీతో మాట్లాడటం బాగుంది",
        ],
    },
}


def _is_reply_safe_for_offline_stage(reply_text: str, query_clean: str, rel_stage: str) -> bool:
    """Block accidental personal address/phone/location leaks from learned DB in stranger/acquaintance offline replies."""
    if not reply_text:
        return False
    if rel_stage in ("friendly", "close_bestie"):
        return True
    low = reply_text.lower()
    if re.search(r"(\+?\d[\d\s\-]{7,}\d|pincode|pin\s*code|exact\s+address|home\s+address|whatsapp\s+no|insta\s+id)", low):
        return False
    if rel_stage == "new" and re.search(r"\b(chamoli|uttarakhand|class\s*12|12th|school)\b", low):
        if re.search(r"\b(address|ghar|kahan|kaha|school|class|age|umar|live)\b", query_clean or ""):
            return False
    return True


def _generate_14d_flashback_reply(
    cleaned_text: str,
    user_name: str,
    timeline_analysis: Optional[Dict[str, Any]],
    *,
    exclude_replies: Optional[List[str]] = None,
    include_dm_secrets: bool = True,
    rel_stage: str = "new",
    force_broad: bool = False,
) -> Optional[str]:
    """
    Generate a natural human-girl callback from 14-day DM/Group Telegram & SQLite history
    for offline / database-only / auto-fallback replies while enforcing DM secret isolation in groups.
    """
    if not timeline_analysis:
        return None
    excl = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }
    name_bit = user_name.strip() if (user_name and user_name.strip().lower() != "friend") else ""
    flashbacks = list(timeline_analysis.get("flashbacks") or [])
    digests = list(timeline_analysis.get("digests") or [])

    safe_fbs = [
        fb for fb in flashbacks
        if (include_dm_secrets or fb.get("scope") == "group")
        and fb.get("text")
        and not re.search(r"(\+?\d[\d\s\-]{7,}\d|address|pincode)", str(fb.get("text") or ""), re.IGNORECASE)
        and re.sub(r"[^\w\s]", "", str(fb.get("text") or "").lower()) not in excl
    ]

    # Prefer user turns >= 3 words, or at least >= 1h old for implicit callbacks
    now_t = time.time()
    older_user_fbs = [
        fb for fb in safe_fbs
        if fb.get("role") == "user"
        and len(str(fb.get("text") or "").split()) >= 3
        and (force_broad or (now_t - float(fb.get("ts") or now_t)) >= 1800.0)
    ]
    chosen = older_user_fbs[0] if older_user_fbs else (safe_fbs[0] if force_broad and safe_fbs else None)

    if chosen:
        age = chosen.get("age_label") or "pehle"
        snip = " ".join(str(chosen.get("text") or "").split())[:68].rstrip(" .,!?")
        if chosen.get("scope") == "group":
            gtitle = str(chosen.get("chat_title") or "group")[:22]
            cands = [
                f"haan {name_bit} group '{gtitle}' me {age} ap bole the '{snip}' yaad hai mujhe".strip(),
                f"arey haan {age} '{gtitle}' me '{snip}' wali baat chali thi na || ab kya haal".strip(),
            ]
        else:
            cands = [
                f"haan {name_bit} {age} tumne bola tha '{snip}' yaad hai mujhe".strip() if rel_stage == "close_bestie"
                else f"haan {name_bit} {age} ap bole the '{snip}' yaad hai mujhe".strip(),
                f"arey {age} ap '{snip}' ke baare me baat kar rahe the na || ab kya update hai",
            ]
        fresh = [c for c in cands if re.sub(r"[^\w\s]", "", c.lower()) not in excl]
        return random.choice(fresh or cands)

    if force_broad and digests:
        safe_digests = [d for d in digests if (include_dm_secrets or d.get("scope") == "group") and (d.get("highlights") or d.get("keywords"))]
        if safe_digests:
            top_d = safe_digests[0]
            hl = str(top_d.get("highlights") or top_d.get("keywords") or "").split(" | ")[0][:62].strip()
            day_s = str(top_d.get("day_key") or "pehle")[5:]
            if hl:
                return f"haan {name_bit} {day_s} ko '{hl}' pe baat hui thi na || aur batao ab kya chal raha".strip()
    return None


def _compose_modular_offline_reply(
    cleaned_text: str,
    user_name: str,
    exclude_replies: Optional[List[str]] = None,
    *,
    vivid_mem: Optional[Dict[str, Any]] = None,
    user_context: Optional[List[Dict[str, str]]] = None,
    lang: str = "hinglish",
) -> Optional[str]:
    """
    Lego-style Compositional Offline Brain:
    Synthesizes non-repetitive human responses by combining:
    [3-Step Learned Chain] OR [Micro-Reaction] + [Learned Topic Fragment / Intent Cluster / Diary Memory] + [Circadian Hook].
    """
    from nexichat.database.telegram_db import classify_reply_topic

    norm_text = normalize_hinglish(cleaned_text)
    topic = classify_reply_topic(norm_text or cleaned_text)

    if lang in _INDIC_OFFLINE_TOPICS:
        pool_map = _INDIC_OFFLINE_TOPICS[lang]
        indic_pool = pool_map.get(topic) or pool_map["general"]
        return _pick_unseen_candidate(indic_pool, exclude_replies) or indic_pool[0]

    last_bot = ""
    if user_context:
        for turn in reversed(user_context):
            if turn.get("role") != "user" and turn.get("text"):
                last_bot = str(turn["text"]).strip()
                break
    chain_hit = get_chain_followup(last_bot, cleaned_text, exclude_replies=exclude_replies)
    if chain_hit:
        return chain_hit
    rel_stage = get_relationship_stage(vivid_mem)
    mem_name = (vivid_mem.get("name") if vivid_mem else None) or user_name or "Friend"
    name_tag = mem_name if (mem_name and mem_name.lower() != "friend") else ""
    mem_topics = list(vivid_mem.get("topics") or []) if vivid_mem else []
    mem_facts = list(vivid_mem.get("facts") or []) if vivid_mem else []
    ist_hour = datetime.now(timezone(timedelta(hours=5, minutes=30))).hour

    excl = {
        re.sub(r"[^\w\s]", "", str(x).strip().lower())
        for x in (exclude_replies or []) if x
    }

    if lang == "english":
        openers = ["haha yeah", "oh really", "wait what", "hmm true"]
        cores = [
            "just hanging around rn",
            "just scrolling phone a bit",
            f"nice you mentioned that {name_tag}".strip(),
        ]
        if topic == "mood_feelings":
            cores = ["aww u okay though", "hey dont overthink it much"]
        elif topic == "food_hangout":
            cores = ["ooh sounds yummy ngl", "now im craving momos too"]
        elif topic == "studies_work":
            cores = ["ugh work never ends fr", "take a quick break if tired"]
        hooks = ["u up to anything fun?", "whats the plan now?", "how was ur day"]
        candidates = [
            f"{random.choice(openers)} {c}" for c in cores
        ] + [
            f"{c} || {h}" for c in cores[:2] for h in hooks
        ]
        fresh = [c for c in candidates if re.sub(r"[^\w\s]", "", c.lower()) not in excl]
        return random.choice(fresh or candidates)

    # 1. Check learned girl-appropriate group/AI fragments for this topic (high priority first)
    learned_frags = get_learned_fragments_for_topic(topic, exclude_replies=exclude_replies, limit=6)

    # 2. Meaning cluster detection for short colloquial queries
    intent_cores: Dict[str, List[str]] = {
        "free_activity": [
            "bas phone chala rahi thi",
            "kuch khas nhi bas gaane sun rahi thi",
            "reels scroll kar rahi hu abhi",
        ],
        "wellbeing": [
            "ekdam badhiya hu mai",
            "sab mast chal raha yahan",
            "bas theek hi hu aajkal",
        ],
        "story_chat": [
            "sachi aisa hua kya",
            "arey ye toh interesting baat hai",
            "haha sahi bol rahe ho yrr",
        ],
        "teasing": [
            "oye zyada smart mat bano",
            "haha tum bhi na kuch bhi bolte ho" if rel_stage == "close_bestie" else "haha ap bhi na kuch bhi bolte ho",
            "achha ji itni hoshiyari",
        ],
    }

    if re.search(r"\b(kkrh|kya\s+kar\s+rahi|free\s+ho|busy\s+ho|wyd)\b", norm_text):
        cores = intent_cores["free_activity"]
    elif re.search(r"\b(kaise\s+ho|kya\s+haal|theek\s+ho|sab\s+badiya|hru)\b", norm_text):
        cores = intent_cores["wellbeing"]
    elif re.search(r"\b(pagal|cute|smart|attitude|nakhre|handsome|hero)\b", norm_text):
        cores = intent_cores["teasing"]
    else:
        cores = list(learned_frags) if learned_frags else intent_cores["story_chat"]

    banned_openers = _extract_banned_openers(exclude_replies)
    all_openers = ["arey", "acha", "haha", "sachi", "hmm"] if len(norm_text.split()) >= 2 else ["haha", "arey", "acha"]
    openers = [o for o in all_openers if o not in banned_openers] or all_openers
    if ist_hour < 5:
        followups = [
            "abhi tak soye nhi kya",
            "itni raat ho gayi neend nhi aa rhi",
            "thodi der me so jaungi mai bhi",
        ]
    elif ist_hour < 11:
        followups = [
            "nashta ho gaya apka",
            "subah ka kya plan hai aaj",
            "aaj mausam sahi lag raha na",
        ]
    else:
        followups = [
            f"waise {mem_topics[0]} ka kya chal raha" if mem_topics else "aaj din kaisa gaya",
            "fir kya hua aage",
            "hmm sahi lag raha sun ke",
        ]

    # Build varied modular combinations (single-line + 2-bubble ' || ')
    candidates: List[str] = []
    if learned_frags:
        candidates.extend(learned_frags)
    for c in cores[:3]:
        op = random.choice(openers)
        fu = random.choice(followups)
        c_first = re.sub(r"[^\w]", "", c.lower().split()[0]) if c.split() else ""
        if c_first not in banned_openers and not c.lower().startswith(("arey", "acha", "haha", "hmm", "oye")):
            candidates.append(f"{op} {c}")
        candidates.append(f"{c} || {fu}")
    if mem_facts and len(candidates) < 6:
        candidates.append(f"sahi hai || waise {mem_facts[-1]} ka kya hua")

    fresh = [
        c for c in candidates
        if re.sub(r"[^\w\s]", "", c.replace("||", " ").strip().lower()) not in excl
        and (re.sub(r"[^\w]", "", c.lower().split()[0]) if c.split() else "") not in banned_openers
    ]
    if not fresh:
        fresh = [
            c for c in candidates
            if re.sub(r"[^\w\s]", "", c.replace("||", " ").strip().lower()) not in excl
        ]
    return random.choice(fresh or candidates) if candidates else None



def _get_today_festival_reply() -> str:
    """Return an accurate IST date/festival response for 'aaj kya hai' queries."""
    ist = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(ist)
    today_key = now_ist.strftime("%Y-%m-%d")
    fest = INDIAN_FESTIVALS_MAP.get(today_key)
    if fest:
        return f"arey aaj toh {fest} hai apka kya plan hai"
    day_name = now_ist.strftime("%A")
    date_pretty = now_ist.strftime("%d %B %Y")
    return f"arey aaj toh {day_name} {date_pretty} hai bas normal day ap batao kya chal raha"


# In-memory user preferences (bounded for Koyeb 512 MB RAM alongside database/chatbot.py)
from nexichat.utils.cache_utils import BoundedDict as _EngineBoundedDict
_user_nicknames: Dict[int, str] = _EngineBoundedDict(max_size=500)


def set_user_nickname(user_id: int, nickname: str) -> None:
    _user_nicknames[user_id] = nickname.strip()


def get_user_nickname(user_id: int, default: str = "Friend") -> str:
    if user_id in _user_nicknames:
        return _user_nicknames[user_id]
    try:
        from nexichat.database.chatbot import _nicknames_cache
        if user_id in _nicknames_cache:
            return _nicknames_cache[user_id]
    except Exception:
        pass
    return default


async def fetch_ddg_instant(query: str) -> Optional[str]:
    """Fast DuckDuckGo official JSON instant answer API (0.3s response)."""
    loop = asyncio.get_running_loop()
    def _call():
        url = f"https://api.duckduckgo.com/?q={urllib.parse.quote(query.strip())}&format=json&no_html=1&skip_disambig=1"
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read(524_288).decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return None
            ans = data.get("AbstractText") or data.get("Answer")
            if not ans and data.get("RelatedTopics"):
                for item in data.get("RelatedTopics"):
                    if isinstance(item, dict) and item.get("Text"):
                        ans = item.get("Text")
                        break
            if ans and len(ans) > 20 and not is_abusive(ans):
                return (
                    f"✨ **Quick Answer:**\n\n"
                    f"{ans}\n\n"
                    f"🌸 __Umeed hai aapko samajh aa gaya hoga ji!__ 🥰"
                )
            return None
    try:
        return await loop.run_in_executor(None, _call)
    except Exception:
        return None


async def fetch_wiki_summary(query: str, user_name: str = "Friend") -> Optional[str]:
    """Wikipedia official summary API for concepts, science, history & facts (0.2s)."""
    clean = re.sub(
        r"(?i)\b(explain|how to make|how to create|what is|who is|meaning of|tell me about|batao|kya hai|kise kehte hain)\b",
        "",
        query
    ).strip().strip("? .")
    if not clean or len(clean) < 2:
        return None

    loop = asyncio.get_running_loop()
    def _call():
        url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{urllib.parse.quote(clean)}"
        req = urllib.request.Request(url, headers={"User-Agent": "VIPReactionBot/1.0 (contact: @Villanns)"})
        with urllib.request.urlopen(req, timeout=5) as r:
            data = json.loads(r.read(524_288).decode("utf-8", errors="replace"))
            if not isinstance(data, dict):
                return None
            extract = str(data.get("extract") or "").strip()
            if extract and len(extract) > 20 and not is_abusive(extract):
                title = data.get("title", clean)
                return (
                    f"📖 **{title}** ✨\n\n"
                    f"{extract}\n\n"
                    f"🌸 __Umeed hai aapke sawal ka jawab mil gaya hoga {user_name}! Kuch aur poochna hai toh batao na?__ 🥰"
                )
            return None
    try:
        return await loop.run_in_executor(None, _call)
    except Exception:
        return None


_pollinations_cooldown_until: float = 0.0
_auto_api_circuit_until: float = 0.0


def is_pollinations_cooling_down() -> bool:
    """Return True while Pollinations fallback is cooling down after 429/errors."""
    return time.monotonic() < _pollinations_cooldown_until


def set_pollinations_cooldown(seconds: float = 90.0) -> None:
    global _pollinations_cooldown_until
    _pollinations_cooldown_until = time.monotonic() + max(10.0, float(seconds))


def is_auto_api_circuit_open() -> bool:
    """Return True when all external APIs recently exhausted in Auto mode (instant <5ms DB bypass)."""
    return time.monotonic() < _auto_api_circuit_until


def set_auto_api_circuit_open(seconds: float = 45.0) -> None:
    global _auto_api_circuit_until
    _auto_api_circuit_until = time.monotonic() + max(5.0, float(seconds))


def reset_auto_api_circuit() -> None:
    global _auto_api_circuit_until
    _auto_api_circuit_until = 0.0


def _get_dynamic_history_window() -> Tuple[int, int]:
    """Scale history window dynamically: Quality-First (44 turns, 320 chars) vs Last-20% Conservation (18 turns, 220 chars)."""
    try:
        from nexichat.healing.api_shield import get_quota_routing_policy
        pol = get_quota_routing_policy() or {}
        if str(pol.get("mode", "")).lower() == "last_20_conservation":
            return (18, 220)
    except Exception:
        pass
    return (44, 320)


def _build_llm_history_messages(
    system_prompt: str,
    prompt: str,
    context_history: Optional[List[Dict[str, str]]] = None,
    *,
    max_turns: Optional[int] = None,
    max_chars: Optional[int] = None,
) -> List[Dict[str, str]]:
    """Format full recent dialogue window uniformly across OpenAI-compatible AI providers."""
    dyn_turns, dyn_chars = _get_dynamic_history_window()
    max_turns = dyn_turns if max_turns is None else max_turns
    max_chars = dyn_chars if max_chars is None else max_chars
    messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
    if context_history:
        for turn in context_history[-max_turns:]:
            role = "user" if turn.get("role") == "user" else "assistant"
            t = str(turn.get("text") or "").strip()
            if t:
                messages.append({"role": role, "content": t[:max_chars]})
    messages.append({"role": "user", "content": prompt.strip()})
    return messages


async def query_pollinations_free_ai(
    prompt: str,
    user_name: str = "Friend",
    is_question: bool = False,
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
) -> Optional[str]:
    """
    Live 2026 Open-Access Pollinations Text AI (text.pollinations.ai primary + gen.pollinations.ai fallback)
    with automatic cooldown shield when endpoints return 429/banners/errors.
    """
    if is_pollinations_cooling_down():
        return None

    system_prompt = get_base_system_prompt(vivid_context, lang=lang, rel_stage=rel_stage)
    if is_question:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    loop = asyncio.get_running_loop()
    headers = {
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
    }
    messages = _build_llm_history_messages(system_prompt, prompt, context_history, max_turns=28, max_chars=280)

    def _is_banner(raw: str) -> bool:
        low = raw.lstrip().lower()
        return (
            low.startswith(("<!doctype", "<html", "{"))
            or "important notice" in low
            or "rate limit" in low
            or "too many requests" in low
        )

    def _fetch():
        saw_failure = False
        # Primary: verified live POST https://text.pollinations.ai/
        try:
            payload = {
                "messages": messages,
                "model": "openai-fast",
                "private": True,
                "seed": random.randint(1, 999999),
            }
            resp = _ai_session.post(
                "https://text.pollinations.ai/",
                json=payload,
                headers=headers,
                timeout=7,
            )
            if resp.status_code == 200:
                txt = (resp.text or "").strip()
                if txt and not _is_banner(txt):
                    return txt, False
                saw_failure = True
            else:
                saw_failure = True
        except Exception:
            saw_failure = True

        # Secondary: OpenAI-compatible gen.pollinations.ai endpoint
        try:
            gen_payload = {
                "messages": messages,
                "model": "openai",
                "max_tokens": 250 if is_question else (75 if (max_words is not None and int(max_words) <= 16) else 200),
            }
            resp2 = _ai_session.post(
                "https://gen.pollinations.ai/v1/chat/completions",
                json=gen_payload,
                headers=headers,
                timeout=7,
            )
            if resp2.status_code == 200:
                data = resp2.json()
                choices = data.get("choices", [])
                if choices:
                    txt2 = (choices[0].get("message", {}).get("content") or "").strip()
                    if txt2 and not _is_banner(txt2):
                        return txt2, False
            saw_failure = True
        except Exception:
            saw_failure = True
        return None, saw_failure

    try:
        result, failed = await loop.run_in_executor(None, _fetch)
        if failed and not result:
            set_pollinations_cooldown(90.0)
        if result and len(result) > 2 and not is_abusive(result):
            cap_words = int(max_words) if max_words is not None else (180 if is_question else 26)
            use_single = bool(single_line) if single_line is not None else (not is_question)
            cleaned = clean_modern_girl_reply(
                result,
                max_words=cap_words,
                single_line=use_single,
                apply_emoji_moderation=False,
                return_none_on_invalid=True,
                allow_casual_tum=("Close Bestie" in (vivid_context or "")),
            )
            if cleaned:
                return cleaned
    except Exception as e:
        set_pollinations_cooldown(90.0)
        logger.debug(f"Pollinations AI request notice: {e}")

    return None


def _truncate_preserving_paragraphs(text: str, max_words: int) -> str:
    """Truncate multi-line answers up to max_words while keeping paragraph breaks intact."""
    count = 0
    end_idx = len(text)
    for m in re.finditer(r"\S+", text):
        count += 1
        if count == max_words:
            end_idx = m.end()
            break
    return text[:end_idx].strip()



# ==============================================================================
# REAL-CHAT REALISM GUARDRAILS (META-SILENCE, GOODBYE GATE, SLEEP COOLDOWN, SANITIZERS)
# ==============================================================================
_META_SILENCE_RE = re.compile(
    r"^(?:[\(\[]\s*)?(?:"
    r"कोई\s*जवाब\s*नहीं|कोई\s*उत्तर\s*नहीं|चुप|खामोश|"
    r"no\s*reply|no\s*response|stay\s*silent|silent|silence|chup|ignored|seen\s*only|"
    r"do\s*not\s*reply|don'?t\s*reply|nothing\s*to\s*say"
    r")(?:\s*[\)\]])?[\s\.!]*$",
    re.IGNORECASE,
)

_USER_SILENCE_REQUEST_RE = re.compile(
    r"\b(?:reply\s*mat\s*kr?na|reply\s*mat\s*karo|chup\s*chap\s*off|offline\s*ho\s*jao?|"
    r"mat\s*bolo\s*ab|ab\s*reply\s*mat|seen\s*kr?ke\s*so\s*jao|don'?t\s*reply|stop\s*replying)\b",
    re.IGNORECASE,
)

_GOODBYE_TURN_RE = re.compile(
    r"\b(?:good\s*night|goodnight|gn\b|shubh\s*ratri|bye+|byee+|tata|alvida|"
    r"offline\s*ho\s*rah[ia]|so\s*jaati\s*h[ou]+n?|sone\s*ja\s*rah[ia]|"
    r"baad\s*mein?\s*(?:milte|baat\s*kar)|take\s*care|tc\b|kal\s*milte)\b",
    re.IGNORECASE,
)

_DRY_ACK_AFTER_BYE_RE = re.compile(
    r"^(?:hm+|hmm+|hmmm+|ok+|okk+|okii+|ha+|haa+|haan+|hn+|hnn+|k|kk|"
    r"bye+|byee+|good\s*night|goodnight|gn|tc|take\s*care|thk|theek(?:\s*hai)?|"
    r"ha+\s*bye+|hm+\s*good\s*night|hm+\s*bye+|ok\s*bye+|acha\s*bye+|"
    r"👍|🙏|❤️|👌|👋|😴|🌙|✨|\s|\.|!)+$",
    re.IGNORECASE,
)

_SLEEP_TRAP_RE = re.compile(
    r"^(?:so\s*g(?:ye|aye|ayi|yi)(?:\s+(?:ho|kya|na)){0,3}\??|so\s*gaye\??|uth\s*gayi\??|"
    r"jag\s*rahi\s*ho\??|online\s*ho\??|hm+|hmm+|bye+|good\s*night|gn|ok+)[\s\?\.!]*$",
    re.IGNORECASE,
)

_BOT_GOODNIGHT_LOCK_RE = re.compile(
    r"\b(?:good\s*night|goodnight|gn\b|offline\s*ho\s*rah[ia]|so\s*jaati\s*h[ou]+n?|"
    r"sone\s*ja\s*rah[ia]|sweet\s*dreams|ab\s*so\s*rah[ia])\b",
    re.IGNORECASE,
)

_USER_GOODNIGHT_COOLDOWN: Dict[Tuple[Any, int], float] = BoundedDict(max_size=1000)


def is_meta_silence_reply(text: str) -> bool:
    """Return True if the model emitted meta-text like '(कोई जवाब नहीं)' or '(no reply)'."""
    if not text:
        return False
    stripped = str(text).strip()
    if not stripped:
        return True
    return bool(_META_SILENCE_RE.match(stripped))


def record_user_goodnight_cooldown(
    user_id: Optional[int],
    bot_id: Any = None,
    *,
    duration_sec: float = 3600.0,
    now_ts: Optional[float] = None,
) -> None:
    """Record a per-user DM sleep/offline cooldown ONLY for this user (global bot stays 24/7 active)."""
    if not user_id:
        return
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    _USER_GOODNIGHT_COOLDOWN[key] = now + max(300.0, float(duration_sec))
    if len(_USER_GOODNIGHT_COOLDOWN) > 512:
        try:
            _USER_GOODNIGHT_COOLDOWN.pop(next(iter(_USER_GOODNIGHT_COOLDOWN)), None)
        except Exception:
            pass


def is_user_in_goodnight_cooldown(
    user_id: Optional[int],
    bot_id: Any = None,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    """Check if this specific user's DM is inside a post-goodnight sleep window."""
    if not user_id:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "main", int(user_id))
    until = _USER_GOODNIGHT_COOLDOWN.get(key, 0.0)
    if until > now:
        return True
    if key in _USER_GOODNIGHT_COOLDOWN:
        _USER_GOODNIGHT_COOLDOWN.pop(key, None)
    return False


def clear_user_goodnight_cooldown(user_id: Optional[int], bot_id: Any = None) -> None:
    if not user_id:
        return
    _USER_GOODNIGHT_COOLDOWN.pop((bot_id or "main", int(user_id)), None)


def should_stay_silent_after_goodbye(
    user_text: str,
    user_context: Optional[List[Dict[str, Any]]] = None,
    *,
    user_id: Optional[int] = None,
    bot_id: Any = None,
    now_ts: Optional[float] = None,
) -> bool:
    """
    Prevent infinite 'Hm / Bye / Good night' loops and the 'So gye ho na?' trap:
    - If user explicitly asks bot to stop replying / go offline -> stay silent.
    - If user is in per-user post-goodnight cooldown and sends 'So gye ho?' / dry ack -> stay silent.
    - If last 1-3 turns already said bye/goodnight and user sends a dry ack ('Hm', 'Ok', 'Ha', 'Bye') -> stay silent.
    """
    txt = (user_text or "").strip()
    if not txt:
        return False
    if _USER_SILENCE_REQUEST_RE.search(txt):
        if user_id:
            record_user_goodnight_cooldown(user_id, bot_id=bot_id, duration_sec=3600.0, now_ts=now_ts)
        return True
    if user_id and is_user_in_goodnight_cooldown(user_id, bot_id=bot_id, now_ts=now_ts):
        if _SLEEP_TRAP_RE.match(txt) or _DRY_ACK_AFTER_BYE_RE.match(txt):
            return True
    if user_context and _DRY_ACK_AFTER_BYE_RE.match(txt):
        recent = list(user_context)[-4:]
        if any(_GOODBYE_TURN_RE.search(str(t.get("text") or "")) for t in recent):
            return True
    return False


def _fix_glued_and_duplicate_phrases(text: str) -> str:
    """Fix glued duplicates like 'tik hai, chill karotheek hai, chill karo' or repeated bubbles."""
    if not text:
        return text
    t = text.strip()
    # 1. Exact duplicate half glued with or without space
    n = len(t)
    if n >= 14:
        for split_idx in range(max(6, n // 2 - 4), min(n - 5, n // 2 + 5)):
            left = t[:split_idx].strip(" ,.!|")
            right = t[split_idx:].strip(" ,.!|")
            if left and right:
                l_norm = re.sub(r"[^a-z0-9]", "", left.lower())
                r_norm = re.sub(r"[^a-z0-9]", "", right.lower())
                if l_norm and r_norm and (
                    l_norm == r_norm
                    or (len(l_norm) >= 8 and (l_norm in r_norm or r_norm in l_norm))
                    or (
                        len(l_norm) >= 10
                        and len(r_norm) >= 10
                        and sum(a == b for a, b in zip(l_norm, r_norm, strict=False)) / max(len(l_norm), len(r_norm)) >= 0.78
                    )
                ):
                    return right if len(right) >= len(left) else left
    # 2. Duplicate '||' bubbles
    if "||" in t:
        parts = [p.strip() for p in t.split("||") if p.strip()]
        deduped: List[str] = []
        seen_norms: List[str] = []
        for p in parts:
            pn = re.sub(r"[^a-z0-9ऀ-ॿ]", "", p.lower())
            if pn and any(pn == sn or (len(pn) >= 8 and (pn in sn or sn in pn)) for sn in seen_norms):
                continue
            deduped.append(p)
            seen_norms.append(pn)
        if deduped:
            t = " || ".join(deduped)
    return t


_DEVANAGARI_SLIP_MAP = {
    "समझ गया": "samajh gayi",
    "समझ गई": "samajh gayi",
    "ठीक है": "theek hai",
    "ऐसा नहीं कर सकती": "aisa nahi kar sakti",
    "कोई बात नहीं": "koi baat nahi",
    "अच्छा ठीक है": "achha theek hai",
    "हाँ": "haan",
    "नहीं": "nahi",
}


def _sanitize_gender_and_script_slips(text: str, *, prefer_roman_hinglish: bool = False) -> str:
    """Fix male self-reference slips and accidental Devanagari slips in Roman Hinglish chats."""
    if not text:
        return text
    t = text.strip()
    if t in _DEVANAGARI_SLIP_MAP:
        return _DEVANAGARI_SLIP_MAP[t]
    for dev, rom in _DEVANAGARI_SLIP_MAP.items():
        if dev in t and prefer_roman_hinglish:
            t = t.replace(dev, rom)
    # Fix male self-reference verbs for Anshika
    t = re.sub(r"\bsamajh\s+gaya\b", "samajh gayi", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:main|mai|me)\s+([a-z]+\s+)?kar\s+raha\s+h[ou]+n?\b", r"main \1kar rahi hu", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:main|mai|me)\s+ja\s+raha\s+h[ou]+n?\b", "main ja rahi hu", t, flags=re.IGNORECASE)
    t = re.sub(r"\b(?:main|mai|me)\s+so\s+raha\s+h[ou]+n?\b", "main so rahi hu", t, flags=re.IGNORECASE)
    t = re.sub(r"\bkarunga\b", "karungi", t, flags=re.IGNORECASE)
    t = re.sub(r"\bbolunga\b", "bolungi", t, flags=re.IGNORECASE)
    t = re.sub(r"\bjaunga\b", "jaungi", t, flags=re.IGNORECASE)
    t = re.sub(r"\bAashika\b", "Anshika", t)
    t = re.sub(r"\bAnshika\s+(?:Sharma|Bisht|Verma|Singh)\b", "Anshika", t, flags=re.IGNORECASE)
    return t

def clean_modern_girl_reply(
    text: str,
    max_words: int = 15,
    single_line: bool = True,
    apply_emoji_moderation: bool = True,
    return_none_on_invalid: bool = False,
    allow_casual_tum: bool = False,
    banned_openers: Optional[Set[str]] = None,
    allow_silence: bool = False,
    prefer_roman_hinglish: bool = False,
    block_phone_leaks: bool = True,
    block_stranger_leaks: bool = False,
) -> Optional[str]:
    """Sanitize AI output to guarantee sweet modern Indian girl tone, no Priya, no bot disclaimers."""
    if not text:
        if allow_silence:
            return ""
        return None if return_none_on_invalid else "Hii! Aur sunao kya chal raha hai apka?"
    t = re.sub(r"<think>.*?(?:</think>|$)", "", str(text), flags=re.DOTALL | re.IGNORECASE).strip()
    t = re.sub(r"<thought>.*?(?:</thought>|$)", "", t, flags=re.DOTALL | re.IGNORECASE).strip()
    if is_meta_silence_reply(t):
        return "" if allow_silence else (None if return_none_on_invalid else "")
    t = _fix_glued_and_duplicate_phrases(t)
    t = _sanitize_gender_and_script_slips(t, prefer_roman_hinglish=prefer_roman_hinglish)
    if prefer_roman_hinglish and re.search(r'[\u0900-\u097F]', t):
        dev_chars = len(re.findall(r'[\u0900-\u097F]', t))
        lat_chars = len(re.findall(r'[A-Za-z]', t))
        if dev_chars > lat_chars:
            return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    # Block prompt rule / constraint / reasoning leakage
    prompt_leak_patterns = [
        r"(?i)\bwe\s+(?:need|must)\s+to\s+obey\b",
        r"(?i)\b(?:strict\s+)?length\s+rule\b",
        r"(?i)\bconstraints?:",
        r"(?i)\bmax(?:imum)?\s*4\s*(?:-|to)\s*12\s+words\b",
        r"(?i)\bwords?\s+per\s+reply\b",
        r"(?i)\b75%?\s*to\s*80%?\b",
        r"(?i)\bplain\s+text\s+(?:with\s+zero\s+emojis|75|80)\b",
        r"(?i)\bemoji\s+rule\b",
        r"(?i)\bcharacter\s+prompt\b",
        r"(?i)\bthinking\s+process\b",
        r"(?i)\binternal\s+thought\b",
        r"(?i)\banshika_character_prompt\b",
    ]
    for pattern in prompt_leak_patterns:
        if re.search(pattern, t):
            return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    # Intercept any Priya or AI / Amrit creation claims
    if re.search(r"(?i)\b(ai assistant|created by amrit|safone|as a language model|as an ai|i am an ai|i'm an ai|i am a bot)\b", t):
        return "mera naam Anshika hai real ladki hu mai"
    if re.search(r"(?i)\b(mera naam priya|main priya|i am priya)\b", t):
        t = re.sub(r"(?i)\b(mera naam priya|main priya|i am priya)\b", "Mera naam Anshika", t)
    # Strip any search engine dump phrases
    if "maine is baare me search kiya" in t.lower() or "maine is baare me pata lagaya" in t.lower():
        return None if return_none_on_invalid else "mujhe itna nhi pata ap hi btao"
    # Strip robotic customer service / help desk phrases & preachy English safety disclaimers
    if re.search(r"(?i)\b(madad kar sakti hoon|madad kar sakti hu|kya madad|kaise madad|how can i help|kya sahayata|kya seva|help you today|sahayata|madad kar|aapki sahayata)\b", t):
        return "bas badhiya ap batao kya chal raha"
    if re.search(r"(?i)\b(comfortable sharing personal|personal stuff|not really the right|not appropriate to discuss|explicit content|sexual topic|seek professional|respect your boundaries)\b", t):
        return random.choice([
            "chhee yaar aisi baatein mat karo",
            "weird baatein kyu kar rahe ho",
            "ye sab mat bolo ajeeb lagta hai",
        ])
    if block_phone_leaks and _PHONE_LEAK_RE.search(t):
        return random.choice([
            "main apna phone number ya whatsapp online kisi ko nhi deti samjha karo",
            "number share nhi karti main telegram pe hi normal baat karo",
        ])
    if block_stranger_leaks and _STRANGER_PERSONAL_LEAK_RE.search(t):
        if "anshika" in t.lower():
            return "mera naam Anshika hai abhi bas yahin baat karte hain personal details baad me"
        return random.choice([
            "abhi toh nayi jaan pehchan hai itni jaldi personal details nhi batati || pehle ap apne baare me batao",
            "pehle ache se jaan pehchan ho jaye fir apne baare me bataungi na",
        ])

    # Enforce 'ap' for new/friendly chats; allow natural warm 'tum' once close_bestie stage is reached
    def _cap_replace(repl: str):
        return lambda m: repl.capitalize() if m.group(0)[0].isupper() else repl

    if not allow_casual_tum:
        t = re.sub(r"\btum\b", _cap_replace("ap"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumne\b", _cap_replace("apne"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumko\b", _cap_replace("apko"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumse\b", _cap_replace("apse"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumhe\b", _cap_replace("apko"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumhara\b", _cap_replace("apka"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumhari\b", _cap_replace("apki"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btumhare\b", _cap_replace("apke"), t, flags=re.IGNORECASE)
        t = re.sub(r"\btu bata na\b", "ap batao na", t, flags=re.IGNORECASE)
        t = re.sub(r"\btu sunao\b", "ap sunao", t, flags=re.IGNORECASE)
    else:
        t = re.sub(r"\btu bata na\b", "tum batao na", t, flags=re.IGNORECASE)
        t = re.sub(r"\btu sunao\b", "tum sunao", t, flags=re.IGNORECASE)

    # Strip formal / bookish AI phrases into natural everyday girl Hinglish
    t = re.sub(r"^(hey|hii|hello|acha ji|acha|haanji|hnn|arre waah),\s*", r"\1 ", t, flags=re.IGNORECASE)
    t = re.sub(r"\bkahiye\b\s*", "", t, flags=re.IGNORECASE)
    if single_line:
        for pat, rep_str in (
            (r"\blight[- ]hearted\b", "mazak"),
            (r"\bspeed se reply\b", "phone hath me tha"),
            (r"\bsamajh sakti h[ou]n?\b", "samajh rahi hu"),
            (r"\ba?apka din kaisa\b", "din kaisa gaya"),
            (r"\barey\s+chill[, ]+bindaas\??\b", "theek hai normal baat karo"),
            (r"\bbindaas\b", "aaram se"),
            (r"\bbatayein\b", "batao"),
            (r"\bkariye\b", "karo"),
            (r"\baaiye\b", "aao"),
            (r"\bshukriya\b", "thank you"),
        ):
            t = re.sub(pat, rep_str, t, flags=re.IGNORECASE)

    _allowed_one_word = {
        "kyu", "kyu?", "kyun", "kyun?", "sachi", "sachi?", "sachii", "acha", "acha?",
        "achha", "achha?", "achaa", "kahan", "kahan?", "kaise", "kaise?", "kab", "kab?",
        "kaun", "kaun?", "kya?", "kyaa?", "haan", "haann", "hmm", "hmm...", "heyy", "hii",
        "ok", "okii", "theek", "thk", "sahi", "chalo", "nhi", "ohhh", "waah", "uff", "arey",
    }

    def _is_valid_short(s: str) -> bool:
        w = s.strip().split()
        if len(w) >= 2:
            return True
        return len(w) == 1 and w[0].lower() in _allowed_one_word

    if single_line:
        lines = [line.strip() for line in t.split("\n") if line.strip()]
        if lines:
            t = lines[0]

    words = [w for w in t.replace("||", " ").split() if w]
    if max_words <= 25 and not _is_valid_short(" ".join(words)):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    if len(words) > max_words:
        if single_line:
            joined_sl = t.replace("||", " | ")
            sentences = [s.strip() for s in re.split(r"(?<=[.!?|])\s*", joined_sl) if s.strip()]
            built_parts: List[str] = []
            w_total = 0
            for sent in sentences:
                sw = len(sent.split())
                if (w_total == 0 and sw <= max_words) or (built_parts and (w_total + sw) <= max_words):
                    built_parts.append(sent)
                    w_total += sw
                else:
                    break
            if built_parts:
                t = " ".join(built_parts).replace(" | ", " || ")
                t = re.sub(r"\s*\|+\s*$", "", t).strip()
            else:
                clauses = [c.strip() for c in re.split(r",\s+", t.replace("||", " ")) if c.strip()]
                if clauses and 2 <= len(clauses[0].split()) <= max_words:
                    c_acc = [clauses[0]]
                    c_cnt = len(clauses[0].split())
                    for cl in clauses[1:]:
                        if c_cnt + len(cl.split()) <= max_words:
                            c_acc.append(cl)
                            c_cnt += len(cl.split())
                        else:
                            break
                    t = ", ".join(c_acc)
                else:
                    trimmed = list(words[:max_words])
                    # Backtrack to a clean natural ending word instead of cutting off mid-clause (e.g. 'wahi bol')
                    dangling = {
                        "the", "a", "an", "to", "for", "of", "and", "but", "or",
                        "with", "in", "on", "at", "from", "my", "your", "our",
                        "is", "are", "was", "very", "really", "just", "ki", "ka",
                        "ke", "se", "ko", "me", "mein", "par", "aur", "toh", "wahi",
                        "jo", "jab", "tab", "bhi", "wo", "ye", "ek", "bahut",
                    }
                    natural_end = {
                        "hai", "hu", "hoon", "ho", "tha", "thi", "na", "yaar",
                        "yrr", "kya", "kyu", "kyun", "ab", "fir", "batao", "karo",
                        "raha", "rahi", "rahe", "gaya", "gayi", "dekh", "baat",
                        "ji", "sahi", "nhi", "nahi", "haan", "achha", "theek",
                    }
                    best_cut = len(trimmed)
                    for idx_w in range(len(trimmed) - 1, 2, -1):
                        tok_c = trimmed[idx_w].lower().strip(".,!?")
                        prev_c = trimmed[idx_w - 1].lower().strip(".,!?")
                        if tok_c in natural_end and prev_c not in dangling and tok_c not in dangling:
                            best_cut = idx_w + 1
                            break
                    trimmed = trimmed[:best_cut]
                    while len(trimmed) > 2 and trimmed[-1].lower().strip(".,!?") in dangling:
                        trimmed.pop()
                    t = " ".join(trimmed)
        else:
            t = _truncate_preserving_paragraphs(t, max_words)

    def _strip_casual_punct(chunk: str) -> str:
        c = re.sub(r"[!।|]+", "", chunk).strip()
        c = re.sub(r"\.+(?!\d)(?=\s|$)", "", c).strip()
        c = re.sub(r",+(?=$)", "", c).strip()
        return re.sub(r"\s{2,}", " ", c).strip()

    if single_line:
        if "||" in t:
            parts = [_strip_casual_punct(p) for p in t.split("||")]
            parts = [p for p in parts if p]
            if len(parts) >= 2 and _DOUBLE_GREETING_RE.search(parts[0]) and _DOUBLE_GREETING_RE.search(parts[1]):
                parts = [parts[0]]
            t = " || ".join(parts[:2])
        else:
            t = _strip_casual_punct(t)
    else:
        t = re.sub(r"!{2,}", "!", t)

    final_words = [w for w in t.replace("||", " ").split() if w]
    if not t.strip() or (single_line and not _is_valid_short(" ".join(final_words))):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    cleaned = t.strip()
    if single_line and banned_openers:
        m_op = re.match(r"^(arey|haha|acha|achha|hmm|oye|sachi)[,\s]+(.+)$", cleaned, flags=re.IGNORECASE)
        if m_op and m_op.group(1).lower() in banned_openers and len(m_op.group(2).split()) >= 2:
            cleaned = m_op.group(2).strip()
    if apply_emoji_moderation and single_line:
        if "||" in cleaned:
            p1, p2 = [p.strip() for p in cleaned.split("||", 1)]
            p1 = EMOJI_PATTERN.sub("", p1).strip() or p1
            p2 = moderate_emojis(p2)
            return f"{p1} || {p2}".strip()
        return moderate_emojis(cleaned)
    return cleaned


_CASUAL_TEXT_QUIRKS: List[Tuple[str, str]] = [
    ("kya", "kyaa"),
    ("haan", "haann"),
    ("acha", "achaa"),
    ("nahi", "nhi"),
    ("yaar", "yrr"),
    ("theek", "thk"),
    ("batao", "btao"),
    ("thoda", "thda"),
    ("mujhe", "mjhe"),
    ("kyu", "kyuu"),
    ("sachi", "sachii"),
]


def apply_human_texting_quirks(
    text: str,
    *,
    is_question_mode: bool = False,
    mood_hint: str = "",
    force_quirk: bool = False,
) -> str:
    """
    Add subtle, believable human texting quirks (~11% light casual typos/lengthening)
    and occasional mood-matched emoji so Anshika feels like a real human girl texting.
    Never modifies /ask answers, math/numbers, or links (and skipped in unittest unless forced).
    """
    if not text or is_question_mode:
        return text
    if ("unittest" in sys.modules) and not force_quirk:
        return text
    if re.search(r"(https?://|t\.me/|@\w+|=\s*-?\d+)", text):
        return text
    words = text.split()
    if len(words) >= 2 and (force_quirk or random.random() < 0.11):
        candidates = []
        for idx, tok in enumerate(words):
            clean_tok = re.sub(r"[^\w]", "", tok.lower())
            for src_w, rep_w in _CASUAL_TEXT_QUIRKS:
                if clean_tok == src_w and tok == tok.lower():
                    candidates.append((idx, tok.replace(src_w, rep_w, 1)))
        if candidates:
            pick_i, new_tok = random.choice(candidates)
            words[pick_i] = new_tok
            text = " ".join(words)

    if not EMOJI_PATTERN.search(text) and mood_hint in ("sad", "happy", "angry", "shy"):
        if force_quirk or random.random() < 0.22:
            mood_emojis = {
                "sad": ["🥺", "🫂"],
                "happy": ["🥳", "🥹", "✨"],
                "angry": ["😤", "🙄"],
                "shy": ["🙈", "🌸"],
            }
            text = f"{text} {random.choice(mood_emojis[mood_hint])}"
    return text


async def query_multi_provider_ai(
    prompt: str,
    user_name: str = "Friend",
    is_question: bool = False,
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
) -> Optional[str]:
    """
    High-Speed Free AI Waterfall:
    Uses Pollinations Open-Access Text AI with modern Indian girl persona.
    """
    return await query_pollinations_free_ai(
        prompt,
        user_name,
        is_question=is_question,
        context_history=context_history,
        vivid_context=vivid_context,
        lang=lang,
        rel_stage=rel_stage,
        max_words=max_words,
        single_line=single_line,
    )


async def query_groq_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
) -> Optional[str]:
    """
    Ultra-Fast Groq AI Engine with automatic multi-key and model failover.
    """
    keys = getattr(config, "GROQ_API_KEYS", [])
    if not keys:
        single = getattr(config, "GROQ_API_KEY", None)
        if single:
            keys = [single]
    if not keys:
        return None

    models = list(DEFAULT_GROQ_MODELS)
    system_prompt = get_base_system_prompt(vivid_context, lang=lang, rel_stage=rel_stage)
    if is_question_mode:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    messages = _build_llm_history_messages(system_prompt, prompt, context_history, max_turns=28, max_chars=280)

    loop = asyncio.get_running_loop()

    for idx, api_key in _iter_rotated_keys("groq", keys):
        if is_key_cooling_down(api_key):
            continue
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"
        }
        for model in select_models_for_turn("groq", models, prompt=prompt, is_question=is_question_mode, context_len=len(context_history or []), accuracy_first=ACCURACY_FIRST_MODE):
            if is_model_dead("groq", model) or is_key_model_cooling_down(api_key, model):
                continue
            casual_tok_cap = 75 if (max_words is not None and int(max_words) <= 16) else 200
            payload = {
                "model": model,
                "messages": messages,
                "temperature": _get_evolved_temperature(0.82),
                "max_tokens": 300 if is_question_mode else casual_tok_cap,
            }
            if "gpt-oss" in model:
                payload["reasoning_effort"] = "low"
            elif "qwen" in model:
                payload["reasoning_effort"] = "none"

            payload_snap = dict(payload)
            def _fetch(m_payload=payload_snap, m_headers=headers):
                return _exec_post_guarded(
                    "https://api.groq.com/openai/v1/chat/completions",
                    m_payload,
                    m_headers,
                    6.0,
                )
            try:
                t0 = time.monotonic()
                resp = await loop.run_in_executor(None, _fetch)
                if resp.status_code == 200:
                    reset_key_strikes(api_key)
                    record_model_latency("groq", model, time.monotonic() - t0)
                    _record_rate_limit_headers(api_key, model, resp)
                    data = resp.json()
                    choices = data.get("choices", [])
                    if choices:
                        msg_obj = choices[0].get("message", {})
                        content = (msg_obj.get("content") or "").strip()
                        if content and len(content) > 1 and not is_abusive(content):
                            cap_words = int(max_words) if max_words is not None else (180 if is_question_mode else 26)
                            use_single = bool(single_line) if single_line is not None else (not is_question_mode)
                            cleaned = clean_modern_girl_reply(
                                content,
                                max_words=cap_words,
                                single_line=use_single,
                                apply_emoji_moderation=False,
                                return_none_on_invalid=True,
                                allow_casual_tum=("Close Bestie" in (vivid_context or "")),
                            )
                            if cleaned:
                                if rate_limit_tracker is not None:
                                    rate_limit_tracker["used_key"] = api_key
                                return cleaned
                elif resp.status_code == 429:
                    if rate_limit_tracker is not None:
                        rate_limit_tracker["hit"] = True
                    applied_cd, is_daily = _parse_rate_limit_cooldown(resp, default_s=40.0)
                    set_key_model_cooldown(api_key, model, applied_cd)
                    kind_lbl = "daily quota" if is_daily else "TPM/RPM limit"
                    logger.warning(f"Groq key #{idx + 1} [{model}] hit 429 ({kind_lbl}), cooling slot {int(applied_cd)}s and switching model...")
                    if all(is_key_model_cooling_down(api_key, m) for m in models):
                        next_target = "Next Groq Key" if len(keys) > 1 else "Google Gemini AI"
                        track_task(notify_owner_api_switch(
                            f"Groq Key #{idx + 1}",
                            next_target,
                            reason=f"All models cooling down on 429 ({int(applied_cd)}s)",
                            client=client
                        ), name="groq_switch_alert")
                        break
                    continue
                elif resp.status_code in [401, 403]:
                    set_key_cooldown(api_key, 86400.0)
                    logger.warning(f"Groq API key #{idx + 1} unauthorized (HTTP {resp.status_code}), cooling down for 24h...")
                    break
                elif resp.status_code == 404:
                    mark_model_dead("groq", model)
                    continue
                elif resp.status_code == 400:
                    continue
                else:
                    logger.debug(f"Groq API ({model}) returned {resp.status_code}")
            except Exception as e:
                logger.debug(f"Groq API ({model}) exception: {redact_secrets(e)}")

    return None


async def query_gemini_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
) -> Optional[str]:
    """
    Google Gemini API with round-robin multi-key rotation, cooldown protection, and verified live models.
    """
    keys = getattr(config, "GEMINI_API_KEYS", [])
    if not keys:
        single = getattr(config, "GEMINI_API_KEY", None)
        if single:
            keys = [single]
    if not keys:
        return None

    gemini_models = list(DEFAULT_GEMINI_MODELS)
    system_instruction_text = get_base_system_prompt(vivid_context, lang=lang, rel_stage=rel_stage)
    if is_question_mode:
        system_instruction_text += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English (up to 3-5 sentences if needed)."

    contents = []
    if context_history:
        last_role = None
        for turn in context_history[-28:]:
            role = "user" if turn.get("role") == "user" else "model"
            t = str(turn.get("text") or "").strip()
            if t:
                if role == last_role and contents:
                    contents[-1]["parts"][0]["text"] += f"\n{t[:280]}"
                else:
                    contents.append({"role": role, "parts": [{"text": t[:280]}]})
                    last_role = role

    while contents and contents[0]["role"] != "user":
        contents.pop(0)

    if contents and contents[-1]["role"] == "user":
        contents[-1]["parts"][0]["text"] += f"\n{prompt.strip()}"
    else:
        contents.append({"role": "user", "parts": [{"text": prompt.strip()}]})

    base_gen_cfg = {
        "temperature": _get_evolved_temperature(0.82),
        "maxOutputTokens": 300 if is_question_mode else (75 if (max_words is not None and int(max_words) <= 16) else 200),
        "topP": 0.9,
    }

    loop = asyncio.get_running_loop()
    for idx, api_key in _iter_rotated_keys("gemini", keys):
        if is_key_cooling_down(api_key):
            continue
        req_headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        }
        for model, use_think_zero in select_models_for_turn("gemini", gemini_models, prompt=prompt, is_question=is_question_mode, context_len=len(context_history or []), accuracy_first=ACCURACY_FIRST_MODE):
            if is_model_dead("gemini", model) or is_key_model_cooling_down(api_key, model):
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            gen_cfg = dict(base_gen_cfg)
            if use_think_zero:
                gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
            payload = {
                "system_instruction": {"parts": [{"text": system_instruction_text}]},
                "contents": contents,
                "generationConfig": gen_cfg,
            }

            def _fetch(m_url=url, m_payload=payload, m_headers=req_headers):
                return _exec_post_guarded(m_url, m_payload, m_headers, 6.0)

            try:
                t0 = time.monotonic()
                resp = await loop.run_in_executor(None, _fetch)
                if resp.status_code == 400:
                    err_low = str(getattr(resp, "text", "") or "").lower()
                    if any(tok in err_low for tok in ("api_key", "api key", "expired", "permission", "invalid_argument" if not use_think_zero else "api_key_invalid")):
                        if "api" in err_low or "expired" in err_low or "permission" in err_low:
                            set_key_cooldown(api_key, 86400.0)
                            logger.warning(f"Gemini API key #{idx + 1} invalid/expired (HTTP 400), skipping for 24h...")
                            break
                    if "thinkingConfig" in gen_cfg:
                        no_think_payload = dict(payload, generationConfig=dict(base_gen_cfg))
                        resp = await loop.run_in_executor(
                            None,
                            lambda m_url=url, mp=no_think_payload, mh=req_headers: _exec_post_guarded(m_url, mp, mh, 6.0),
                        )

                if resp.status_code == 200:
                    reset_key_strikes(api_key)
                    record_model_latency("gemini", model, time.monotonic() - t0)
                    data = resp.json()
                    candidates = data.get("candidates", [])
                    if candidates:
                        parts = candidates[0].get("content", {}).get("parts", [])
                        text = "".join(
                            str(p.get("text") or "")
                            for p in parts
                            if isinstance(p, dict) and not p.get("thought")
                        ).strip()
                        if text and len(text) > 1 and not is_abusive(text):
                            cap_words = int(max_words) if max_words is not None else (180 if is_question_mode else 26)
                            use_single = bool(single_line) if single_line is not None else (not is_question_mode)
                            cleaned = clean_modern_girl_reply(
                                text,
                                max_words=cap_words,
                                single_line=use_single,
                                apply_emoji_moderation=False,
                                return_none_on_invalid=True,
                                allow_casual_tum=("Close Bestie" in (vivid_context or "")),
                            )
                            if cleaned:
                                if rate_limit_tracker is not None:
                                    rate_limit_tracker["used_key"] = api_key
                                return cleaned
                elif resp.status_code == 429:
                    if rate_limit_tracker is not None:
                        rate_limit_tracker["hit"] = True
                    applied_cd, _ = _parse_rate_limit_cooldown(resp, default_s=45.0)
                    set_key_model_cooldown(api_key, model, applied_cd)
                    logger.warning(f"Gemini key #{idx + 1} [{model}] hit 429, cooling slot {int(applied_cd)}s and switching model...")
                    if all(is_key_model_cooling_down(api_key, m) for m, _ in gemini_models):
                        next_target = "Next Gemini Key" if len(keys) > 1 else "Offline Learned Database"
                        track_task(notify_owner_api_switch(
                            f"Gemini Key #{idx + 1}",
                            next_target,
                            reason=f"All models cooling down on 429 ({int(applied_cd)}s)",
                            client=client
                        ), name="gemini_switch_alert")
                        break
                    continue
                elif resp.status_code in [401, 403]:
                    set_key_cooldown(api_key, 86400.0)
                    logger.warning(f"Gemini API key #{idx + 1} unauthorized (HTTP {resp.status_code}), skipping for 24h...")
                    break
                elif resp.status_code == 404:
                    mark_model_dead("gemini", model)
                    continue
                elif resp.status_code == 503:
                    continue
                else:
                    logger.debug(f"Gemini API ({model}) returned {resp.status_code}")
            except Exception as e:
                logger.debug(f"Gemini API ({model}) exception: {redact_secrets(e)}")

    return None


_EXTRA_OPENAI_PROVIDERS: Tuple[Tuple[str, str, str, Tuple[str, ...]], ...] = (
    ("cerebras", "CEREBRAS_API_KEYS", "https://api.cerebras.ai/v1/chat/completions", ("llama-3.3-70b", "llama3.1-8b")),
    ("mistral", "MISTRAL_API_KEYS", "https://api.mistral.ai/v1/chat/completions", ("mistral-small-latest", "open-mistral-nemo")),
    ("openrouter", "OPENROUTER_API_KEYS", "https://openrouter.ai/api/v1/chat/completions", ("meta-llama/llama-3.3-70b-instruct:free", "google/gemma-3-12b-it:free")),
)


async def _query_openai_compat_provider(
    *,
    provider_name: str,
    endpoint_url: str,
    api_keys: List[str],
    models: List[str],
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, Any]] = None,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
    timeout_s: float = 7.0,
) -> Optional[str]:
    """Shared async failover caller for OpenAI-compatible AI providers (NVIDIA, Cerebras, Mistral, OpenRouter)."""
    keys = [k for k in (api_keys or []) if k and not is_key_cooling_down(k)]
    if not keys:
        return None
    system_prompt = get_base_system_prompt(vivid_context, lang=lang, rel_stage=rel_stage)
    if is_question_mode:
        system_prompt += "\nNote: The user is asking a direct question via /ask. Give a clear, helpful, accurate answer in friendly Hinglish/English."
    messages = _build_llm_history_messages(system_prompt, prompt, context_history, max_turns=28, max_chars=280)
    loop = asyncio.get_running_loop()

    for _, api_key in _iter_rotated_keys(provider_name, keys):
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        for model in rank_models(provider_name, models):
            if is_model_dead(provider_name, model) or is_key_model_cooling_down(api_key, model):
                continue
            payload = {
                "model": model,
                "messages": messages,
                "temperature": _get_evolved_temperature(0.8),
                "max_tokens": 300 if is_question_mode else (75 if (max_words is not None and int(max_words) <= 16) else 200),
            }
            payload_snap = dict(payload)
            def _fetch(m_payload=payload_snap, m_hdrs=headers):
                return _ai_session.post(endpoint_url, headers=m_hdrs, json=m_payload, timeout=timeout_s)
            try:
                t0 = time.monotonic()
                resp = await loop.run_in_executor(None, _fetch)
                if resp.status_code == 200:
                    reset_key_strikes(api_key)
                    record_model_latency(provider_name, model, time.monotonic() - t0)
                    choices = (resp.json() or {}).get("choices", [])
                    content = (choices[0].get("message", {}) or {}).get("content") if choices else None
                    if content and len(str(content).strip()) > 1 and not is_abusive(str(content)):
                        cap_words = int(max_words) if max_words is not None else (180 if is_question_mode else 26)
                        use_single = bool(single_line) if single_line is not None else (not is_question_mode)
                        cleaned = clean_modern_girl_reply(
                            str(content),
                            max_words=cap_words,
                            single_line=use_single,
                            apply_emoji_moderation=False,
                            return_none_on_invalid=True,
                            allow_casual_tum=(rel_stage == "close_bestie" or "Close Bestie" in (vivid_context or "")),
                        )
                        if cleaned:
                            if rate_limit_tracker is not None:
                                rate_limit_tracker["used_key"] = api_key
                            return cleaned
                elif resp.status_code in (401, 402, 403):
                    set_key_cooldown(api_key, 86400.0)
                    break
                elif resp.status_code == 429:
                    if rate_limit_tracker is not None:
                        rate_limit_tracker["hit"] = True
                    record_key_rate_limit(api_key, base_seconds=60.0)
                    break
                elif resp.status_code in (404, 410):
                    mark_model_dead(provider_name, model)
            except Exception as e:
                logger.debug(f"{provider_name} ({model}) notice: {e}")
    return None


async def query_nvidia_api(
    prompt: str,
    user_name: str = "Friend",
    context_history: Optional[List[Dict[str, str]]] = None,
    vivid_context: Optional[str] = None,
    client: Optional[Any] = None,
    is_question_mode: bool = False,
    rate_limit_tracker: Optional[Dict[str, bool]] = None,
    *,
    lang: str = "hinglish",
    rel_stage: str = "new",
    max_words: Optional[int] = None,
    single_line: Optional[bool] = None,
) -> Optional[str]:
    """
    NVIDIA NIM API failover integration with verified live models.
    """
    api_key = getattr(config, "NVIDIA_API_KEY", None)
    if not api_key or is_key_cooling_down(api_key):
        return None
    models = [
        "google/gemma-3-12b-it",
        "google/gemma-3-4b-it",
        "nvidia/nemotron-3.5-lightning-30b-a3b",
        "qwen/qwen4-35b-a3b",
        "z-ai/glm-5.3-flash",
    ]
    res = await _query_openai_compat_provider(
        provider_name="nvidia",
        endpoint_url="https://integrate.api.nvidia.com/v1/chat/completions",
        api_keys=[api_key],
        models=models,
        prompt=prompt,
        user_name=user_name,
        context_history=context_history,
        vivid_context=vivid_context,
        is_question_mode=is_question_mode,
        rate_limit_tracker=rate_limit_tracker,
        lang=lang,
        rel_stage=rel_stage,
        max_words=max_words,
        single_line=single_line,
        timeout_s=8.0,
    )
    if not res and rate_limit_tracker and rate_limit_tracker.get("hit"):
        track_task(notify_owner_api_switch(
            "NVIDIA NIM AI",
            "Backup AI Providers",
            reason="Rate limit reached (HTTP 429)",
            client=client,
        ), name="nvidia_switch_alert")
    return res



async def transcribe_voice_via_groq(
    audio_bytes: bytes,
    *,
    filename: str = "voice.ogg",
) -> Optional[str]:
    """Transcribe a short user voice note using Groq Whisper-large-v3-turbo (zero disk writes)."""
    if not audio_bytes or len(audio_bytes) > 3_500_000:
        return None
    keys = getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])
    if not keys:
        return None

    loop = asyncio.get_running_loop()
    for _, api_key in _iter_rotated_keys("groq", keys):
        if is_key_model_cooling_down(api_key, "whisper-large-v3-turbo"):
            continue
        headers = {"Authorization": f"Bearer {api_key}"}

        def _post(k_headers=headers):
            return _ai_session.post(
                "https://api.groq.com/openai/v1/audio/transcriptions",
                headers=k_headers,
                files={"file": (filename, audio_bytes, "audio/ogg")},
                data={"model": "whisper-large-v3-turbo", "response_format": "json"},
                timeout=8.0,
            )

        try:
            resp = await loop.run_in_executor(None, _post)
            if resp.status_code == 200:
                txt = str((resp.json() or {}).get("text") or "").strip()
                if len(txt) >= 2:
                    try:
                        await track_api_call("groq", success=True, api_key=api_key)
                    except Exception:
                        pass
                    return txt[:300]
            elif resp.status_code == 429:
                cd_s, _ = _parse_rate_limit_cooldown(resp, default_s=60.0)
                set_key_model_cooldown(api_key, "whisper-large-v3-turbo", cd_s)
            elif resp.status_code in (401, 403):
                set_key_cooldown(api_key, 86400.0)
        except Exception as e:
            logger.debug(f"Groq Whisper transcription notice: {redact_secrets(e)}")
    return None


async def react_to_image_via_gemini(
    image_bytes: bytes,
    *,
    caption: str = "",
    user_name: str = "Friend",
    mime_type: str = "image/jpeg",
    allow_casual_tum: bool = False,
) -> Optional[str]:
    """Use Gemini Vision multimodal API to actually look at a sent photo and give a casual girl reaction."""
    import base64
    if not image_bytes or len(image_bytes) > 3_500_000:
        return None
    keys = getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])
    if not keys:
        return None

    b64 = base64.b64encode(image_bytes).decode("ascii")
    ask_txt = (
        f"Look at this photo sent by {user_name}. "
        + (f"Caption: '{caption}'. " if caption else "No caption was included. ")
        + "React like a real 17-year-old Indian girl friend in 3-10 casual lowercase Hinglish words without '!' or ending '.', naturally mentioning what is visibly in the photo."
    )
    sys_prompt = get_base_system_prompt()
    loop = asyncio.get_running_loop()

    for _, api_key in _iter_rotated_keys("gemini", keys):
        if is_key_cooling_down(api_key):
            continue
        headers = {"Content-Type": "application/json", "x-goog-api-key": api_key}
        for model in rank_models("gemini", ["gemini-3.1-flash-lite", "gemini-3.5-flash-lite", "gemini-flash-lite-latest"]):
            if is_model_dead("gemini", model) or is_key_model_cooling_down(api_key, model):
                continue
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
            payload = {
                "system_instruction": {"parts": [{"text": sys_prompt}]},
                "contents": [{
                    "role": "user",
                    "parts": [
                        {"text": ask_txt},
                        {"inline_data": {"mime_type": mime_type, "data": b64}},
                    ],
                }],
                "generationConfig": {"temperature": 0.8, "maxOutputTokens": 80},
            }
            try:
                t0 = time.monotonic()
                resp = await loop.run_in_executor(
                    None,
                    lambda m_url=url, mp=payload, mh=headers: _exec_post_guarded(m_url, mp, mh, 7.0),
                )
                if resp.status_code == 200:
                    reset_key_strikes(api_key)
                    record_model_latency("gemini", model, time.monotonic() - t0)
                    cands = (resp.json() or {}).get("candidates", [])
                    if cands:
                        parts = cands[0].get("content", {}).get("parts", [])
                        raw_out = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                        if raw_out and not is_abusive(raw_out):
                            cleaned = clean_modern_girl_reply(
                                raw_out,
                                max_words=15,
                                single_line=True,
                                apply_emoji_moderation=True,
                                return_none_on_invalid=True,
                                allow_casual_tum=allow_casual_tum,
                            )
                            if cleaned:
                                try:
                                    await track_api_call("gemini", success=True, api_key=api_key)
                                except Exception:
                                    pass
                                return cleaned
                elif resp.status_code == 429:
                    cd_s, _ = _parse_rate_limit_cooldown(resp, default_s=45.0)
                    set_key_model_cooldown(api_key, model, cd_s)
                    continue
                elif resp.status_code in (401, 403):
                    set_key_cooldown(api_key, 86400.0)
                    break
                elif resp.status_code in (404, 410):
                    mark_model_dead("gemini", model)
                    continue
            except Exception as e:
                logger.debug(f"Gemini Vision photo notice: {redact_secrets(e)}")
    return None


async def _download_media_bytes_in_memory(client: Any, message: Any, max_bytes: int = 3_500_000) -> Optional[bytes]:
    """Download Telegram media bytes purely in memory (zero disk writes for Koyeb eco-micro)."""
    import io
    import inspect
    if not client or not message or not hasattr(client, "download_media"):
        return None
    media_obj = getattr(message, "voice", None) or getattr(message, "audio", None) or getattr(message, "photo", None)
    fsize = getattr(media_obj, "file_size", 0) or 0
    if isinstance(fsize, int) and fsize > max_bytes:
        return None
    try:
        dl = client.download_media(message, in_memory=True)
        if inspect.isawaitable(dl):
            dl = await dl
        if isinstance(dl, io.BytesIO):
            raw = dl.getvalue()
        elif isinstance(dl, (bytes, bytearray)):
            raw = bytes(dl)
        else:
            return None
        return raw if 0 < len(raw) <= max_bytes else None
    except Exception:
        return None


async def generate_voice_note_reply(
    client: Any,
    message: Any,
    user_name: str = "Friend",
    *,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
) -> str:
    """Actually listen to a voice note via Groq Whisper and reply in context (zero disk writes)."""
    try:
        if await get_chatbot_mode() != "database":
            audio_bytes = await _download_media_bytes_in_memory(client, message, max_bytes=3_500_000)
            if audio_bytes:
                transcript = await transcribe_voice_via_groq(audio_bytes)
                if transcript:
                    if is_abusive(transcript):
                        return get_abuse_refusal()
                    return await generate_conversational_response(
                        transcript,
                        user_name,
                        is_question_mode=False,
                        client=client,
                        user_id=user_id,
                        bot_id=bot_id,
                        chat_id=chat_id,
                        quoted_context="User sent a voice note",
                    )
    except Exception as e:
        logger.debug(f"Voice note smart listen notice: {redact_secrets(e)}")
    fallback_v = get_voice_reply()
    if user_id:
        try:
            is_grp_v = bool(chat_id and chat_id != user_id)
            if not is_grp_v:
                await save_dm_message(user_id, "user", "[Voice note sent (could not listen)]", user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
                await save_dm_message(user_id, "anshika", fallback_v, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            else:
                await save_group_interaction_memory(user_id, "[Voice note sent]", fallback_v, user_name=user_name, chat_id=chat_id, bot_id=bot_id)
        except Exception:
            pass
    return fallback_v


async def generate_photo_vision_reply(
    client: Any,
    message: Any,
    user_name: str = "Friend",
    *,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
) -> str:
    """Look at a sent photo via Gemini Vision (with or without caption) and react naturally."""
    caption = (getattr(message, "caption", None) or "").strip()

    async def _log_photo_turn(user_tag: str, bot_rep: str, include_vivid: bool = False) -> None:
        if not user_id:
            return
        is_grp_photo = bool(chat_id and chat_id != user_id)
        if not is_grp_photo:
            await save_dm_message(user_id, "user", user_tag, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            await save_dm_message(user_id, "anshika", bot_rep, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
            if include_vivid:
                await update_vivid_user_memory(user_id, "user", f"photo: {caption or bot_rep[:60]}", user_name=user_name, bot_id=bot_id)
                await update_vivid_user_memory(user_id, "anshika", bot_rep, bot_id=bot_id)
        else:
            await save_group_interaction_memory(user_id, user_tag, bot_rep, user_name=user_name, chat_id=chat_id, bot_id=bot_id)

    try:
        if await get_chatbot_mode() != "database":
            img_bytes = await _download_media_bytes_in_memory(client, message, max_bytes=3_500_000)
            if img_bytes:
                rel_s = "new"
                if user_id:
                    mem = await get_vivid_user_memory(user_id, bot_id=bot_id, client=client)
                    rel_s = get_relationship_stage(mem)
                from nexichat.ai.vision_engine import react_to_image_multimodal

                is_grp_img = bool(chat_id and chat_id != user_id)
                vision_reply = await react_to_image_multimodal(
                    img_bytes,
                    caption=caption,
                    user_name=user_name,
                    is_group=is_grp_img,
                    allow_casual_tum=(rel_s == "close_bestie"),
                )
                if vision_reply:
                    tag = f"[Photo shared{(': ' + caption) if caption else ''} | visual note: {vision_reply[:70]}]"
                    await _log_photo_turn(tag, vision_reply, include_vivid=True)
                    if user_id:
                        try:
                            from nexichat.ai.semantic_memory import record_semantic_turn

                            await asyncio.to_thread(
                                record_semantic_turn,
                                user_id,
                                f"photo shared: {caption or vision_reply}",
                                scope="group" if is_grp_img else "dm",
                                chat_id=int(chat_id or 0),
                            )
                        except Exception:
                            pass
                    return vision_reply
    except Exception as e:
        logger.debug(f"Photo vision reply notice: {redact_secrets(e)}")

    if len(caption) > 1:
        return await generate_conversational_response(
            f"[User sent a photo with caption]: {caption}",
            user_name,
            is_question_mode=False,
            client=client,
            user_id=user_id,
            bot_id=bot_id,
            chat_id=chat_id,
        )
    fallback_p = get_photo_reply()
    try:
        await _log_photo_turn("[Photo shared]", fallback_p, include_vivid=False)
    except Exception:
        pass
    return fallback_p


_VOICE_REQ_RE = re.compile(
    r"\b(?:apni\s+awaaz\s+sunao|awaaz\s+sunao|voice\s+note\s+bhejo|voice\s+bhejo|send\s+voice|bolo\s+na\s+voice|audio\s+bhejo)\b",
    re.IGNORECASE,
)
_AI_DISTILL_COOLDOWN: Dict[Any, float] = BoundedDict(max_size=1000)
AI_VOICE_REPLY_ENABLED: bool = False


def wants_explicit_voice_reply(user_text: str) -> bool:
    """Return True when the user explicitly asks Anshika to send a voice note."""
    return bool(user_text and _VOICE_REQ_RE.search(user_text))


async def maybe_send_explicit_voice_reply(
    client: Any,
    message: Any,
    user_text: str,
    reply_text: str,
    *,
    is_private: bool = True,
    force: bool = False,
) -> bool:
    """
    AI chat outgoing voice notes are disabled (AI_VOICE_REPLY_ENABLED=False); always returns False
    so chat conversations stay strictly in natural text even on voice requests or incoming voice notes.
    """
    if not AI_VOICE_REPLY_ENABLED:
        return False
    if not client or not message or not reply_text:
        return False
    if not force and not wants_explicit_voice_reply(user_text):
        return False
    if not (hasattr(client, "send_voice") or hasattr(message, "reply_voice")):
        return False

    from nexichat.utils.media_gen import generate_voice_file
    from pyrogram.enums import ChatAction

    spoken_clean = reply_text.replace("||", ", ").strip()[:200]
    voice_path = None
    try:
        voice_path = await asyncio.to_thread(generate_voice_file, spoken_clean)
        if not voice_path or not await asyncio.to_thread(os.path.exists, voice_path):
            return False
        chat_id = getattr(getattr(message, "chat", None), "id", None)
        if chat_id and hasattr(client, "send_chat_action"):
            try:
                await client.send_chat_action(chat_id, ChatAction.RECORD_AUDIO)
                await asyncio.sleep(0.02 if float(os.getenv("TESTING_FAST", "0") or 0) else 0.8)
            except Exception:
                pass
        if is_private and chat_id and hasattr(client, "send_voice"):
            await client.send_voice(chat_id, voice_path)
            return True
        if hasattr(message, "reply_voice"):
            await message.reply_voice(voice_path)
            return True
    except Exception as e:
        logger.debug(f"Explicit voice note delivery notice: {e}")
    finally:
        if voice_path and await asyncio.to_thread(os.path.exists, voice_path):
            try:
                await asyncio.to_thread(os.remove, voice_path)
            except Exception:
                pass
    return False


async def maybe_ai_distill_user_memory(
    user_id: int,
    turns: List[Dict[str, Any]],
    user_name: str = "Friend",
    *,
    bot_id: Optional[Any] = None,
) -> Optional[str]:
    """
    Lightweight ~45-token background LLM summary extractor: distills real-life events,
    habits, & inside jokes from recent DM turns that static regex could never capture.
    """
    if not user_id or not turns or len(turns) < 6:
        return None
    now = time.time()
    ckey = (bot_id, int(user_id))
    if (now - _AI_DISTILL_COOLDOWN.get(ckey, 0.0)) < 600.0:
        return None
    _AI_DISTILL_COOLDOWN[ckey] = now
    if len(_AI_DISTILL_COOLDOWN) > 500:
        _AI_DISTILL_COOLDOWN.clear()

    snippet_lines = [
        f"{'User' if t.get('role') == 'user' else 'Anshika'}: {str(t.get('text') or '')[:90]}"
        for t in turns[-12:]
        if t.get("text")
    ]
    if len(snippet_lines) < 4:
        return None

    distill_prompt = (
        f"Summarize key real-life facts, habits, or inside jokes about {user_name} in <=16 plain lowercase words "
        f"(comma-separated, no emojis). If nothing notable, reply 'none'.\n" + "\n".join(snippet_lines)
    )
    loop = asyncio.get_running_loop()

    # Try fastest Groq key first, then Gemini
    groq_keys = getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])
    for _, g_key in _iter_rotated_keys("groq", groq_keys):
        if is_key_model_cooling_down(g_key, "openai/gpt-oss-20b"):
            continue
        try:
            resp = await loop.run_in_executor(
                None,
                lambda k=g_key: _exec_post_guarded(
                    "https://api.groq.com/openai/v1/chat/completions",
                    {
                        "model": "openai/gpt-oss-20b",
                        "messages": [{"role": "user", "content": distill_prompt}],
                        "temperature": 0.2,
                        "max_tokens": 45,
                        "reasoning_effort": "low",
                    },
                    {"Authorization": f"Bearer {k}", "Content-Type": "application/json"},
                    5.0,
                ),
            )
            if resp.status_code == 200:
                try:
                    await track_api_call("groq", success=True, api_key=g_key)
                except Exception:
                    pass
                txt = str((resp.json().get("choices") or [{}])[0].get("message", {}).get("content") or "").strip()
                if txt and "none" not in txt.lower() and len(txt.split()) >= 3:
                    clean_note = " ".join(txt.split())[:115]
                    await save_ai_life_note(user_id, clean_note, bot_id=bot_id)
                    return clean_note
                return None
            if resp.status_code == 429:
                cd_s, _ = _parse_rate_limit_cooldown(resp, default_s=45.0)
                set_key_model_cooldown(g_key, "openai/gpt-oss-20b", cd_s)
        except Exception:
            break

    gem_keys = getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])
    for _, ak in _iter_rotated_keys("gemini", gem_keys):
        if is_key_cooling_down(ak):
            continue
        try:
            resp = await loop.run_in_executor(
                None,
                lambda k=ak: _exec_post_guarded(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-3.1-flash-lite:generateContent",
                    {"contents": [{"role": "user", "parts": [{"text": distill_prompt}]}], "generationConfig": {"maxOutputTokens": 45, "thinkingConfig": {"thinkingBudget": 0}}},
                    {"Content-Type": "application/json", "x-goog-api-key": k},
                    5.0,
                ),
            )
            if resp.status_code == 200:
                try:
                    await track_api_call("gemini", success=True, api_key=ak)
                except Exception:
                    pass
                parts = ((resp.json().get("candidates") or [{}])[0].get("content", {}).get("parts") or [])
                txt = "".join(str(p.get("text") or "") for p in parts if isinstance(p, dict)).strip()
                if txt and "none" not in txt.lower() and len(txt.split()) >= 3:
                    clean_note = " ".join(txt.split())[:115]
                    await save_ai_life_note(user_id, clean_note, bot_id=bot_id)
                    return clean_note
                return None
        except Exception:
            break
    return None


async def search_duckduckgo_lite(query: str) -> Optional[str]:
    """Search DuckDuckGo Lite to get accurate, real-world factual answers with zero keys."""
    loop = asyncio.get_running_loop()
    def _fetch():
        url = "https://lite.duckduckgo.com/lite/"
        data = {"q": query}
        encoded_data = urllib.parse.urlencode(data).encode("utf-8")
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
            "Content-Type": "application/x-www-form-urlencoded"
        }
        req = urllib.request.Request(url, data=encoded_data, headers=headers)
        with urllib.request.urlopen(req, timeout=5) as resp:
            html = resp.read(524_288).decode("utf-8", errors="ignore")
            snippets = re.findall(r"<td class=[\'\"]result-snippet[\'\"]>(.*?)</td>", html, re.DOTALL)
            clean = [re.sub(r"<[^>]+>", "", unescape(s)).strip() for s in snippets if s.strip()]
            if clean:
                return clean[0]
            return None
    try:
        return await loop.run_in_executor(None, _fetch)
    except Exception as e:
        logger.debug(f"DuckDuckGo search error: {e}")
        return None


def calculate_love(name1: str, name2: str) -> str:
    """Fun love percentage calculator with sweet girl verdict."""
    combined = (name1.strip().lower() + name2.strip().lower())
    val = sum(ord(c) for c in combined) % 71 + 30

    if val <= 45:
        msg = "Pyar mein thoda waqt aur dosti chahiye ji! Himmat mat harna! 💖"
    elif val <= 70:
        msg = "Ek khoobsurat connection ban raha hai! Hamesha aise hi sath rehna! 💕"
    elif val <= 85:
        msg = "Bahut pyari jodi hai! Ek doosre ka khayal rakhna ji! 🌹✨"
    else:
        msg = "Rab ne bana di jodi! 100% Perfect Match! Meri taraf se dher saari badhai! 💍🎉"

    return f"💖 **ʟᴏᴠᴇ ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ ᴛᴇsᴛ** 💖\n\n**{name1}** 💕 + **{name2}** 💕\n**ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ:** **{val}%**\n\n_{msg}_"


def get_random_shayari() -> str:
    """Get a random poetic shayari."""
    return random.choice(SHAYARIS)


def get_random_joke() -> str:
    """Get a random funny joke."""
    return random.choice(JOKES)


def get_voice_reply() -> str:
    """Get reply when a voice note is received."""
    return random.choice(VOICE_REPLIES)


def get_photo_reply() -> str:
    """Get reply when a photo is received."""
    return random.choice(PHOTO_REPLIES)


def get_video_reply() -> str:
    """Get reply when a video is received."""
    return random.choice(VIDEO_REPLIES)


def get_animation_reply() -> str:
    """Get reply when an animation/GIF is received."""
    return random.choice(ANIMATION_REPLIES)


VIDEO_NOTE_REPLIES = [
    "hehe cute video note bheja hai",
    "mast lag rahe ho is video note me",
    "oye kya dikha rahe ho circle me",
]

DOCUMENT_REPLIES = [
    "arey ye file bheji hai kya abhi phone pe khul nhi rahi",
    "ye document me kya hai short me batao na",
]

LOCATION_REPLIES = [
    "ooh sahi jagah lag rahi hai ye toh",
    "wah yahan ho kya abhi",
]

CONTACT_REPLIES = [
    "ye kiska contact bhej diya mujhe",
    "acha ye kaun hai jinka number bheja",
]


def get_video_note_reply() -> str:
    """Get reply when a Telegram round video note is received."""
    return random.choice(VIDEO_NOTE_REPLIES)


def get_misc_media_reply(
    kind: str,
    *,
    label: str = "",
    caption: str = "",
) -> str:
    """Get context-aware natural girl reply for document, location, or contact shares."""
    clean_lbl = re.sub(r"\s+", " ", str(label or "")).strip()[:42]
    clean_cap = re.sub(r"\s+", " ", str(caption or "")).strip()[:55]
    if kind == "document" and clean_lbl:
        return f"arey ye '{clean_lbl}' file bheji hai kya abhi khul nhi rahi || short me batao kya hai isme"
    if kind == "document" and clean_cap:
        return f"ye file '{clean_cap}' wali abhi khul nhi rahi short me batao na"
    if kind == "location" and clean_lbl:
        return f"wah '{clean_lbl}' side ho kya abhi badhiya jagah hai"
    if kind == "contact" and clean_lbl:
        return f"ye {clean_lbl} ka contact kyu bhej diya mujhe"
    pools = {
        "document": DOCUMENT_REPLIES,
        "location": LOCATION_REPLIES,
        "contact": CONTACT_REPLIES,
    }
    return random.choice(pools.get(kind, DOCUMENT_REPLIES))


_DEEP_EMOTION_RE = re.compile(
    r"\b(sad|udaas|depressed|tension|problem|breakup|dhokha|heartbroken|dil\s+toot|"
    r"haar\s+gaya|haar\s+gayi|fail\s+ho|akela|akelapan|rona\s+aa|hurt|hospital|story|kahani|kissa|explain|batao\s+poora)\b",
    re.IGNORECASE,
)


def compute_turn_energy_hint(user_text: str, *, is_question_mode: bool = False) -> Tuple[str, int]:
    """Keep casual texting genuinely short like real Indian girls (1-5 / 3-10 words); expand only on deep emotion."""
    if is_question_mode:
        return ("", 180)
    words = (user_text or "").strip().split()
    wc = len(words)
    low = (user_text or "").lower()
    is_emotional = bool(_DEEP_EMOTION_RE.search(low))
    if wc <= 3 and not is_emotional:
        return (
            "[Energy Mirror (extra crisp): User sent a very brief casual text — reply super short in 1-5 Hinglish words (e.g. 'haan', 'achha', 'kyu?', 'sachi?').]",
            8,
        )
    if wc >= 16 or is_emotional:
        return (
            "[Energy Mirror: User shared something deeply emotional, sad, or detailed — write a heartfelt, complete 20-55 word response without cutting off mid-sentence.]",
            80,
        )
    return (
        "[Energy Mirror: Real Indian girls send SHORT texts — keep reply natural, complete, and concise in 3-10 Hinglish words max!]",
        14,
    )


def should_allow_multiline(user_text: str, *, is_question_mode: bool = False) -> bool:
    """Allow natural multi-paragraph / longer emotional messages when situation calls for depth."""
    if is_question_mode:
        return True
    _, cap = compute_turn_energy_hint(user_text, is_question_mode=False)
    return cap >= 60


def _has_verified_friendship(vivid_mem: Optional[Dict[str, Any]], rel_stage: str) -> bool:
    """Strict friend gate: share hometown/details only when user proved friendship cleanly (no negative trust)."""
    if not vivid_mem or rel_stage not in ("friendly", "close_bestie"):
        return False
    return int(vivid_mem.get("engagement_score", 0) or 0) >= 0


def _detect_turn_emotion(text: str) -> str:
    """Classify turn emotional context for subtle matching quirks/emojis."""
    low = (text or "").lower()
    if re.search(r"\b(sad|udaas|depressed|breakup|dil\s+toot|rona|hurt|akela|haar)\b", low):
        return "sad"
    if re.search(r"\b(gussa|angry|bakwas|nude|tameez|nikal|limit|hate\s+you|bsdk|chutiya)\b", low):
        return "angry"
    if re.search(r"\b(cute|sundar|pretty|sharma|pyari|aww+|love\s+you)\b", low):
        return "shy"
    if re.search(r"\b(khush|happy|party|jeet|pass\s+ho|good\s+news|proud|celebration|maza)\b", low):
        return "happy"
    return ""


def detect_language(text: str) -> str:
    """Detect whether user text is pure Hindi (Devanagari), Telugu, English, or Hinglish."""
    if not text:
        return "hinglish"
    if re.search(r"[\u0C00-\u0C7F]", text):
        return "telugu"
    if re.search(r"[\u0900-\u097F]", text):
        return "hindi"

    tokens = set(re.findall(r"\b[a-zA-Z]+\b", text.lower()))
    telugu_markers = {"ela", "unnav", "unnaru", "cheppu", "cheppandi", "enti", "baagunnara", "bagunnara", "bagundi", "emiti", "chesav", "namaskaram", "meeru", "nenu"}
    if tokens & telugu_markers:
        return "telugu"

    pure_hinglish_markers = {
        "hai", "hain", "kya", "kaise", "kaisa", "kaisi", "ho", "nahi", "nh", "nhi", "aap", "tum",
        "mera", "meri", "mere", "hum", "hume", "yaar", "yrr", "ji", "karo", "kare", "karna",
        "batao", "bata", "bhai", "kaha", "kahan", "bolo", "achha", "achhi", "shona", "babu",
        "kitna", "kitne", "kitni", "milta", "milti", "milte", "hn", "haan", "bhi", "toh",
        "yeh", "woh", "kab", "tab", "sab", "kuch", "kuchh", "dekh", "dekho", "sun", "suno",
        "padh", "padhai", "raha", "rahe", "rahi", "hu", "hoon", "hun", "tha", "thi", "gaya", "gaye",
        "gayi", "aaya", "aaye", "aayi", "chal", "chala", "chalo", "chale", "kaun", "kon", "kyu", "kyun",
        "mein", "apna", "apne", "apni", "baat", "baatein", "sach",
        "sahi", "galat", "lagta", "lagti", "lagte", "raho", "chup", "mat", "pta", "pata",
        "apka", "apki", "apke", "tumhara", "tumhari", "sunao"
    }

    english_words = {
        "what", "how", "why", "when", "where", "who", "which", "whose", "whom",
        "is", "are", "am", "was", "were", "be", "been", "being",
        "have", "has", "had", "do", "does", "did", "can", "could", "would", "should", "will", "shall", "may", "might", "must",
        "you", "your", "yours", "yourself", "he", "she", "it", "they", "we", "i", "me", "my", "mine", "us", "our", "to",
        "the", "a", "an", "this", "that", "these", "those",
        "hello", "hi", "hey", "good", "morning", "night", "afternoon", "evening",
        "please", "thanks", "thank", "welcome", "sorry", "excuse",
        "love", "like", "hate", "friend", "girl", "boy", "beautiful", "cute",
        "doing", "going", "talking", "eating", "sleeping", "reading", "working",
        "tell", "know", "think", "feel", "look", "see", "hear", "want", "need",
        "fine", "okay", "yes", "no", "not", "never", "always", "sometimes",
        "today", "tomorrow", "yesterday", "now", "later", "time", "day", "explain", "make"
    }

    hinglish_matches = tokens & pure_hinglish_markers
    eng_matches = tokens & english_words
    if hinglish_matches and len(hinglish_matches) >= len(eng_matches):
        return "hinglish"
    if len(eng_matches) >= 2 or (len(eng_matches) >= 1 and len(tokens) <= 3 and not hinglish_matches):
        return "english"
    if hinglish_matches:
        return "hinglish"

    return "hinglish"


DEVNAGARI_FALLBACKS = [
    "नमस्ते मैं अंशिका हूं कैसे हैं आप",
    "अरे वाह आपसे बात करके अच्छा लगा और बताओ",
    "हां मैं सुन रही हूं बोलो ना",
    "अच्छा ऐसा क्या फिर क्या हुआ",
]

TELUGU_FALLBACKS = [
    "హాయ్ ఎలా ఉన్నారు అంతా బాగుందా",
    "నమస్కారం చెప్పండి ఏం చేస్తున్నారు",
    "హాయ్ అండి బాగున్నారా",
    "అవునా ఇంకా చెప్పండి",
]

ENGLISH_FALLBACKS = [
    "haha really tell me more",
    "im listening whats up",
    "nice what are you doing right now",
    "haha yeah what are you up to",
    "oh really that sounds interesting",
]

_last_owner_quota_alert_time: float = 0.0


async def notify_owner_api_exhausted(client: Optional[Any] = None) -> None:
    """Notify the bot owner when live AI APIs hit quota limits and offer DB mode toggle."""
    global _last_owner_quota_alert_time
    import time
    now = time.time()
    if now - _last_owner_quota_alert_time < 3600:
        return
    _last_owner_quota_alert_time = now

    owner_id = getattr(config, "OWNER_ID", None)
    if not owner_id:
        return

    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        from nexichat.database.chatbot import is_db_fallback_enabled
        from nexichat import nexichat

        bot_client = nexichat if (hasattr(nexichat, "is_connected") and nexichat.is_connected) else client
        if not bot_client:
            return

        db_on = await is_db_fallback_enabled()
        st_text = "🟢 **ENABLED**" if db_on else "🔴 **DISABLED (Strict API-Only)**"

        btn = InlineKeyboardMarkup([
            [
                InlineKeyboardButton("🟢 Enable DB Fallback", callback_data="cb_dbmode_enable"),
                InlineKeyboardButton("🔴 Keep API Only", callback_data="cb_dbmode_disable"),
            ]
        ])

        msg = (
            "⚠️ **[AI API ALERT] Quota Limit Reached!**\n\n"
            "Live AI APIs (Groq & Gemini) daily rate limit / token quota par pahunch gayi hain (HTTP 429)!\n\n"
            f"✦ **Current Mode:** {st_text}\n\n"
            "👉 __Kya aap chahte hain ki bot Database Fallback mode se reply kare?__\n"
            "Aap neeche diye gaye buttons ya `/mode` / `/dbmode on` se control kar sakte hain."
        )
        await safe_send_message(bot_client, int(owner_id), msg, reply_markup=btn, silent_errors=True)
    except Exception as e:
        logger.debug(f"Failed to alert owner about API quota: {e}")


def _is_cacheable_qa(query_clean: str) -> bool:
    """Only cache non-personal general Q&A queries so private DM context doesn't pollute global DB."""
    if not query_clean or len(query_clean.split()) < 3:
        return False
    personal_markers = (
        r"\b(mera|meri|mere|my|mine|i|me|main|mai|mujhe|mujhko|apna|apne|apni|kal|aaj|parso|kyu|kyun)\b"
    )
    return not bool(re.search(personal_markers, query_clean, re.IGNORECASE))


def _is_cacheable_chat(prompt_clean: str, reply_str: str, *, user_name: str = "") -> bool:
    """Cache clean standalone conversational pairs while blocking personal/contextual replies."""
    words = (prompt_clean or "").split()
    if len(words) < 2 or len(words) > 8:
        return False
    context_dependent = (
        r"\b(mera|meri|mere|my|mine|main|mai|mujhe|mujhko|apna|apne|apni|"
        r"kal|aaj|parso|abhi|yeh|ye|wo|woh|what|why|konsa|konsi|owner|boss|creator|amrit)\b"
    )
    if re.search(context_dependent, prompt_clean, re.IGNORECASE):
        return False
    if reply_str:
        if user_name and len(user_name.strip()) >= 3 and user_name.strip().lower() != "friend":
            if re.search(rf"\b{re.escape(user_name.strip())}\b", reply_str, re.IGNORECASE):
                return False
        if re.search(r"(\+?\d[\d\s\-]{6,}\d|https?://|t\.me/|@[a-z0-9_]{3,}|apka naam|tumhara naam|tera naam)", reply_str, re.IGNORECASE):
            return False
    return is_quality_db_reply(prompt_clean, reply_str, "text")


def _resolve_math_expression(cleaned_text: str) -> Optional[str]:
    """Solve simple 2-operand arithmetic deterministically."""
    math_match = re.fullmatch(r"\s*(-?\d+(?:\.\d+)?)\s*([\+\-\*\/])\s*(-?\d+(?:\.\d+)?)\s*", cleaned_text or "")
    if not math_match:
        return None
    try:
        n1 = float(math_match.group(1))
        op = math_match.group(2)
        n2 = float(math_match.group(3))
        n1_disp = int(n1) if n1.is_integer() else n1
        n2_disp = int(n2) if n2.is_integer() else n2
        if op == "/" and n2 == 0:
            return "zero se divide nhi hota na"
        ans = n1 + n2 if op == "+" else (n1 - n2 if op == "-" else (n1 * n2 if op == "*" else round(n1 / n2, 2)))
        if isinstance(ans, float) and ans.is_integer():
            ans = int(ans)
        return f"{n1_disp} {op} {n2_disp} = {ans} hota hai"
    except Exception:
        return None


def _build_secretary_offline_reply(
    secretary_prompt: Optional[str],
    user_name: str,
    recent_bot_replies: List[str],
) -> Optional[str]:
    """Provide polite crisp offline/fallback reply when Telegram Business ASSISTANT mode is active."""
    if not secretary_prompt or "(ASSISTANT)" not in secretary_prompt:
        return None
    name_bit = user_name.strip() if user_name and user_name.strip().lower() != "friend" else "ji"
    opts = [
        f"namaste {name_bit} abhi woh thode busy hain || apna message chhod dijiye free hote hi reply karenge",
        f"hii {name_bit} abhi available nahi hain || maine apka msg note kar liya hai",
        f"abhi offline/busy hain {name_bit} || koi zaroori baat hai toh bata dijiye",
    ]
    return _pick_unseen_candidate(opts, recent_bot_replies) or opts[0]


async def _resolve_live_ai_provider_reply(
    *,
    user_text: str,
    cleaned: str,
    user_name: str,
    user_context: List[Dict[str, Any]],
    vivid_context: str,
    client: Any,
    is_question_mode: bool,
    rate_limit_tracker: Dict[str, Any],
    lang: str,
    rel_stage: str,
    reply_word_cap: int,
    allow_multiline: bool,
    is_userbot: bool,
    quoted_context: Optional[str],
) -> Optional[str]:
    """Query Groq/Gemini -> NVIDIA -> Pollinations in quota order and persist verified learned replies."""
    try:
        stats = await get_api_usage_stats()
        groq_left = stats.get("groq_left_pct", 0.0)
        gemini_left = stats.get("gemini_left_pct", 0.0)
    except Exception:
        groq_left, gemini_left = 50.0, 50.0

    groq_keys = getattr(config, "GROQ_API_KEYS", []) or ([getattr(config, "GROQ_API_KEY", "")] if getattr(config, "GROQ_API_KEY", None) else [])
    gemini_keys = getattr(config, "GEMINI_API_KEYS", []) or ([getattr(config, "GEMINI_API_KEY", "")] if getattr(config, "GEMINI_API_KEY", None) else [])
    has_groq = any(bool(k) for k in groq_keys)
    has_gemini = any(bool(k) for k in gemini_keys)
    groq_avail = has_groq and any(k and not is_key_model_cooling_down(k, m) for k in groq_keys for m in DEFAULT_GROQ_MODELS)
    gemini_avail = has_gemini and any(k and not is_key_model_cooling_down(k, m) for k in gemini_keys for m, _ in DEFAULT_GEMINI_MODELS)

    smart_order = ["gemini", "groq"] if (gemini_avail and (not groq_avail or gemini_left >= groq_left)) else (["groq", "gemini"] if groq_avail else ["gemini", "groq"])

    async def _accept(prov_name: str, ai_raw: Optional[str], *, track_key: Any = None) -> Optional[str]:
        if not ai_raw:
            return None
        reset_auto_api_circuit()
        await track_api_call(prov_name, success=True, client=client, api_key=track_key)
        try:
            from nexichat.healing.persona_evolution import record_reply_quality_signal
            record_reply_quality_signal(user_text, ai_raw)
        except Exception:
            pass
        if not quoted_context:
            if is_question_mode and _is_cacheable_qa(cleaned):
                await save_qa_pair(cleaned, ai_raw, client=None if is_userbot else client, source="ai")
            elif not is_question_mode and _is_cacheable_chat(cleaned, ai_raw, user_name=user_name):
                await save_chat_reply(cleaned, "text", ai_raw, client=None if is_userbot else client, source="ai")
        return ai_raw

    common_kw = {
        "user_name": user_name,
        "context_history": user_context,
        "vivid_context": vivid_context,
        "client": client,
        "is_question_mode": is_question_mode,
        "rate_limit_tracker": rate_limit_tracker,
        "lang": lang,
        "rel_stage": rel_stage,
        "max_words": reply_word_cap,
        "single_line": not allow_multiline,
    }
    for prov in smart_order:
        if prov == "gemini" and has_gemini:
            ans = await _accept("gemini", await query_gemini_api(user_text, **common_kw), track_key=rate_limit_tracker.get("used_key"))
            if ans:
                return ans
        elif prov == "groq" and has_groq:
            ans = await _accept("groq", await query_groq_api(user_text, **common_kw), track_key=rate_limit_tracker.get("used_key"))
            if ans:
                return ans

    if getattr(config, "NVIDIA_API_KEY", None):
        ans = await _accept("nvidia", await query_nvidia_api(user_text, **common_kw), track_key=rate_limit_tracker.get("used_key"))
        if ans:
            return ans

    for pname, attr_name, url_str, model_tuple in _EXTRA_OPENAI_PROVIDERS:
        pkeys = list(getattr(config, attr_name, None) or [])
        if pkeys:
            ans = await _accept(
                pname,
                await _query_openai_compat_provider(
                    provider_name=pname,
                    endpoint_url=url_str,
                    api_keys=pkeys,
                    models=list(model_tuple),
                    prompt=user_text,
                    user_name=user_name,
                    context_history=user_context,
                    vivid_context=vivid_context,
                    is_question_mode=is_question_mode,
                    rate_limit_tracker=rate_limit_tracker,
                    lang=lang,
                    rel_stage=rel_stage,
                    max_words=reply_word_cap,
                    single_line=not allow_multiline,
                ),
                track_key=rate_limit_tracker.get("used_key"),
            )
            if ans:
                return ans

    fast_resp = await query_multi_provider_ai(
        user_text, user_name, is_question=is_question_mode,
        context_history=user_context, vivid_context=vivid_context,
        lang=lang, rel_stage=rel_stage,
        max_words=reply_word_cap, single_line=not allow_multiline,
    )
    return await _accept("waterfall_free", fast_resp)


async def generate_conversational_response(
    user_text: Optional[str],
    user_name: str = "Friend",
    is_question_mode: bool = False,
    client: Optional[Any] = None,
    user_id: Optional[int] = None,
    bot_id: Optional[Union[int, str]] = None,
    chat_id: Optional[int] = None,
    quoted_context: Optional[str] = None,
    chat_title: Optional[str] = None,
    secretary_prompt: Optional[str] = None,
) -> str:
    """
    Multi-layer intelligent sweet-girl AI response pipeline:
    1. Multi-turn dialogue context integration (scoped per user and optional bot_id)
    2. Language detection (Hindi, English, Hinglish, Telugu)
    3. Anti-abuse filter -> Polite refusal
    4. Math calculation solver & Dynamic IST festival replies
    5. Core Anshika Knowledge Base (zero-cost fast path for greetings/identity)
    6. Groq / Gemini / NVIDIA / Live Pollinations Waterfall AI
    7. Factual DuckDuckGo/Wiki fallback (in /ask mode) & DB fallback
    """
    if not user_text or not str(user_text).strip():
        return "Haanji boliye, sun rahi hu main! 🌸"

    user_text = str(user_text)
    cleaned = user_text.strip().lower()
    lang = detect_language(user_text)

    if user_id and (not user_name or user_name == "Friend"):
        try:
            from nexichat.database.chatbot import get_user_nickname as db_get_nick
            db_nick = await db_get_nick(user_id, bot_id=bot_id)
            if db_nick:
                user_name = db_nick
            else:
                local_nick = get_user_nickname(user_id, "")
                if local_nick:
                    user_name = local_nick
        except Exception:
            pass

    rel_stage = "new"
    is_trusted_user = False
    user_context: List[Dict[str, Any]] = []
    banned_openers: Set[str] = set()
    is_group_turn = bool(chat_id and (not user_id or chat_id != user_id))
    energy_hint, reply_word_cap = compute_turn_energy_hint(user_text, is_question_mode=is_question_mode)
    allow_multiline = should_allow_multiline(user_text, is_question_mode=is_question_mode)
    turn_emotion = _detect_turn_emotion(user_text)

    _detected_user_gender = detect_user_gender(user_text, user_name=user_name or "")
    recent_bot_replies: List[str] = []

    async def _finalize(
        reply_str: str,
        *,
        apply_quirks: bool = True,
        update_vivid: bool = True,
        max_words: Optional[int] = None,
    ) -> str:
        eff_cap = max_words if max_words is not None else reply_word_cap
        use_single = (not allow_multiline) and ("||" in reply_str or len(reply_str.split()) <= 28)
        _user_wants_dev = bool(re.search(r'[\u0900-\u097F]', user_text or '') or re.search(r'\bhindi\s+m(?:ein|e)?\s+(?:likho|bol)', (user_text or '').lower()))
        if is_meta_silence_reply(reply_str):
            record_provider_quality_outcome("ai_engine", clean=False, slip_reason="meta_silence_leak")
            record_runtime_anomaly("meta_silence_leak")
            return ""
        cleaned_reply = clean_modern_girl_reply(
            reply_str,
            max_words=eff_cap,
            single_line=use_single,
            apply_emoji_moderation=True,
            allow_casual_tum=(rel_stage == "close_bestie"),
            banned_openers=banned_openers,
            allow_silence=True,
            prefer_roman_hinglish=(not _user_wants_dev),
            block_phone_leaks=(not is_question_mode),
            block_stranger_leaks=(not is_question_mode and not is_trusted_user),
        )
        if cleaned_reply == "":
            return ""
        reply_str = cleaned_reply or "hii aur kya haal hai"
        reply_str = fix_user_gender_pronouns(reply_str, _detected_user_gender)
        reply_str = auto_self_improve_reply(reply_str, user_text=user_text)
        if user_id and reply_str:
            try:
                from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
                nexi_brain_pipeline.run_post_reply(
                    BrainTurnInput(user_id=user_id, user_text=cleaned, rel_stage=rel_stage, lang=lang),
                    reply_str,
                    is_online_ai=False,
                )
            except Exception:
                pass
        if not is_question_mode and recent_bot_replies:
            _deduped = deduplicate_recent_bot_reply(reply_str, recent_bot_replies)
            if _deduped == "":
                return ""
            reply_str = _deduped
        record_provider_quality_outcome("ai_engine", clean=True)
        if user_id and not is_group_turn:
            mark_bot_sent_dm(bot_id, user_id, reply_str)
            if _BOT_GOODNIGHT_LOCK_RE.search(reply_str):
                record_user_goodnight_cooldown(user_id, bot_id=bot_id, duration_sec=3600.0)
        if apply_quirks:
            reply_str = apply_human_texting_quirks(
                reply_str,
                is_question_mode=is_question_mode,
                mood_hint=turn_emotion,
            )
        if user_id and not is_group_turn:
            try:
                await save_dm_message(
                    user_id, "user", user_text, user_name=user_name, bot_id=bot_id,
                    client=client, upload_to_channel=True,
                )
                await save_dm_message(
                    user_id, "anshika", reply_str, user_name=user_name, bot_id=bot_id,
                    client=client, upload_to_channel=True,
                )
                if update_vivid:
                    if not is_question_mode and _is_cacheable_chat(cleaned, reply_str, user_name=user_name):
                        prev_bot = ""
                        if user_context:
                            for t in reversed(user_context):
                                if t.get("role") != "user" and t.get("text"):
                                    prev_bot = str(t["text"]).strip()
                                    break
                        if prev_bot:
                            save_conv_chain(prev_bot, cleaned, reply_str)
                    updated_mem = await update_vivid_user_exchange(
                        user_id, user_text, reply_str, user_name=user_name, bot_id=bot_id
                    )
                    if (
                        updated_mem
                        and "unittest" not in sys.modules
                        and not is_question_mode
                        and (int(updated_mem.get("interactions", 0)) - int(updated_mem.get("last_distilled_turns", 0))) >= 18
                        and await get_chatbot_mode() != "database"
                        and has_abundant_api_capacity()
                    ):
                        track_task(
                            maybe_ai_distill_user_memory(user_id, user_context or updated_mem.get("dialogue", []), user_name=user_name, bot_id=bot_id),
                            name=f"ai_distill_{user_id}",
                        )
                append_user_context(user_id, "user", user_text, bot_id=bot_id)
                append_user_context(user_id, "anshika", reply_str, bot_id=bot_id)
            except Exception:
                pass
        elif user_id and is_group_turn:
            try:
                resolved_title = chat_title or ""
                if not resolved_title and client and chat_id and hasattr(client, "get_chat"):
                    try:
                        c_obj = await client.get_chat(chat_id)
                        resolved_title = getattr(c_obj, "title", "") or ""
                    except Exception:
                        resolved_title = ""
                await save_group_interaction_memory(
                    user_id,
                    user_text,
                    reply_str,
                    user_name=user_name,
                    chat_id=chat_id,
                    group_title=resolved_title,
                    bot_id=bot_id,
                )
            except Exception:
                pass
        if user_id and reply_str and not is_group_turn:
            try:
                from nexichat.ai.question_checklist import detect_and_record_asked_questions
                detect_and_record_asked_questions(user_id, reply_str, bot_id=bot_id)
            except Exception:
                pass
        return reply_str

    # Multi-turn Context Reset Check
    if user_id and re.search(r"\b(bhool jao|forget everything|reset chat|clear context|clear history|purani baatein bhool jao)\b", cleaned):
        clear_user_context(user_id, bot_id=bot_id)
        await clear_dm_history(user_id, bot_id=bot_id)
        await clear_vivid_user_memory(user_id, bot_id=bot_id)
        try:
            from nexichat.storage_engine.user_graph import user_graph_store
            user_graph_store.clear_user(user_id)
            from nexichat.ai.question_checklist import clear_user_checklist
            clear_user_checklist(user_id, bot_id=bot_id)
        except Exception:
            pass
        if lang == "hindi":
            return "ठीक है जी! मैंने पुरानी सभी बातें भुला दीं! अब एक नई शुरुआत करते हैं!"
        elif lang == "telugu":
            return "సరేనండి! పాత విషయాలన్నీ మర్చిపోయాను! ఇప్పుడు మళ్లీ కొత్తగా మాట్లాడుకుందాం!"
        elif lang == "english":
            return "Sure! I've cleared our previous chat history. Let's start fresh!"
        return "Theek hai ji! Maine purani sabhi baatein bhula di! Ab ek nayi shuruat karte hain!"

    # 1. Anti-abuse check, Creepy/Anger boundary & persistent anger strike tracking
    if is_abusive(cleaned):
        if user_id:
            st = await record_user_anger_strike(user_id, bot_id=bot_id, reason="abusive", severity=2, user_name=user_name)
            if int(st.get("anger_strikes", 0) or 0) >= 3:
                return "ek baar tameez se samjhaya samajh nhi aaya kya || ab bilkul baat nhi karungi block kar rahi hu"
        return get_abuse_refusal()
    anger_reply = detect_harassment_or_anger(user_text)
    if anger_reply:
        if user_id:
            await record_user_anger_strike(user_id, bot_id=bot_id, reason="harassment", severity=2, user_name=user_name)
        return await _finalize(anger_reply, apply_quirks=False, update_vivid=False, max_words=max(reply_word_cap, 36))
    if not is_question_mode and _RUDE_INSULT_RE.search(cleaned):
        if user_id:
            await record_user_anger_strike(user_id, bot_id=bot_id, reason="rude", severity=1, user_name=user_name)
        rude_reply = random.choice([
            "aise badtameezi se baat karne ka kya matlab hai || mujhse aise mat bolo",
            "tameez se baat karo na warna sach me naraz hoke chat band kar dungi",
        ])
        return await _finalize(rude_reply, apply_quirks=False, update_vivid=False, max_words=max(reply_word_cap, 36))
    trap_deflect = detect_bot_trap_deflection(user_text, is_question_mode=is_question_mode)
    if trap_deflect:
        return trap_deflect

    # Track automatic positive/negative feedback on previously served DB/offline reply
    if user_id and cleaned:
        try:
            from nexichat.ai.offline_evolution import evaluate_offline_turn_feedback
            evaluate_offline_turn_feedback(user_id, cleaned)
        except Exception:
            pass
    if user_id:
        try:
            await evaluate_pending_db_feedback(user_id, bot_id, user_text)
        except Exception:
            pass

    # 2. Math calculation (supports ints, decimals, negative numbers)
    math_res = _resolve_math_expression(cleaned)
    if math_res:
        return await _finalize(math_res)

    # 3. Dynamic IST date / today's festival check
    if re.search(r"\b(aaj\s+kya\s+hai|aaj\s+konsa\s+din|aaj\s+konsa\s+festival|aaj\s+konsa\s+tyohar|aaj\s+kya\s+h|today\s+which\s+festival|kya\s+hai\s+aaj)\b", cleaned):
        return await _finalize(_get_today_festival_reply())

    # 4. Userbot / ID Clone check: Real girl persona, NEVER reveal owner/bot identity!
    is_userbot = bool(
        client and hasattr(client, "me") and client.me
        and isinstance(getattr(client.me, "is_bot", None), bool) and not client.me.is_bot
    )

    # Load persistent DM dialogue history (RAM -> MongoDB -> Telegram Bucket / DB Channel) & cross-chat analysis
    # In public group chats (is_group_turn=True), strictly isolate private DM logs & secrets!
    vivid_mem = await get_vivid_user_memory(user_id, bot_id=bot_id, client=client) if user_id else {}
    rel_stage = get_relationship_stage(vivid_mem)
    is_trusted_user = _has_verified_friendship(vivid_mem, rel_stage)

    # Persistent Offended / Grudge Gate: don't immediately act sweet after bad/dirty talk!
    if not is_question_mode and vivid_mem:
        import time as _t_ang
        if float(vivid_mem.get("angry_until", 0.0) or 0.0) > _t_ang.time():
            if (
                _GENUINE_APOLOGY_RE.search(cleaned)
                and not detect_girl_proof_or_call_request(user_text)
                and not _HARASSMENT_OR_RUDE_RE.search(user_text or "")
                and not _RUDE_INSULT_RE.search(user_text or "")
            ):
                forgiven, _rem = await soften_user_anger_on_apology(user_id, bot_id=bot_id)
                return await _finalize(get_apology_response(forgiven), apply_quirks=False, update_vivid=False, max_words=max(reply_word_cap, 36))
            strikes_now = int(vivid_mem.get("anger_strikes", 1) or 1)
            return await _finalize(get_grudge_anger_reply(strikes_now), apply_quirks=False, update_vivid=False, max_words=max(reply_word_cap, 36))

    if not is_question_mode:
        proof_kind = detect_girl_proof_or_call_request(user_text)
        if proof_kind:
            return await _finalize(
                get_proof_or_call_deflection(proof_kind, is_trusted=is_trusted_user),
                apply_quirks=False,
                max_words=max(reply_word_cap, 36),
            )
        signoff_reply = detect_disinterest_or_signoff(user_text)
        if signoff_reply:
            return await _finalize(signoff_reply, apply_quirks=False)
    vivid_context = (
        await format_vivid_user_context(
            user_id, user_name, bot_id=bot_id, client=client, chat_id=chat_id,
            include_dm_secrets=not is_group_turn,
            current_query=cleaned,
        )
        if user_id
        else ""
    )
    if is_group_turn:
        grp_recent = get_recent_group_context(chat_id, bot_id=bot_id or 0, limit=12)
        if grp_recent:
            vivid_context = f"{vivid_context}\n{grp_recent}".strip()
    if lang == "english":
        vivid_context = f"{vivid_context}\n[Mirror Vibe: User texted in casual English — reply naturally in relaxed short lowercase English.]".strip()
    if energy_hint:
        vivid_context = f"{vivid_context}\n{energy_hint}".strip()
    try:
        from nexichat.ai.live_grounding import fetch_live_grounding_context

        live_ctx = await fetch_live_grounding_context(user_text)
        if live_ctx:
            vivid_context = f"{vivid_context}\n{live_ctx}".strip()
    except Exception:
        pass
    if secretary_prompt:
        vivid_context = f"{vivid_context}\n{secretary_prompt}".strip()
    if quoted_context:
        q_clean = re.sub(r"\s+", " ", str(quoted_context)).strip()[:160]
        if q_clean:
            if "Forwarded post/message" in q_clean:
                vivid_context = (
                    f"{vivid_context}\n[{q_clean} — React naturally like a friend seeing a shared meme/post, "
                    f"do not treat it as written personally by the user.]"
                ).strip()
            elif q_clean == "User sent a voice note":
                vivid_context = (
                    f"{vivid_context}\n[User sent a voice note — reply naturally in short TEXT only, "
                    f"NEVER promise or send a voice note back.]"
                ).strip()
            else:
                vivid_context = f"{vivid_context}\n[Replying specifically to quoted message: {q_clean}]".strip()
    if not is_question_mode and wants_explicit_voice_reply(user_text):
        vivid_context = (
            f"{vivid_context}\n[Voice Note Disabled Rule: NEVER promise or send an audio/voice note; "
            f"casually say in short Hinglish text that you can't send voice notes right now and prefer texting.]"
        ).strip()
    _detected_user_gender = detect_user_gender(
        user_text,
        user_name=user_name or "",
        existing_gender=(vivid_mem.get("gender") if isinstance(vivid_mem, dict) else None),
    )
    _ist_hint = build_ist_time_reality_hint()
    vivid_context = f"{vivid_context}\n{_ist_hint}".strip()
    if user_id and not is_group_turn and not is_question_mode:
        try:
            from nexichat.ai.question_checklist import (
                build_checklist_prompt_hint,
                record_question_answer,
            )
            record_question_answer(user_id, cleaned, bot_id=bot_id)
            _cl_hint = build_checklist_prompt_hint(
                user_id,
                bot_id=bot_id,
                conversation_context=cleaned,
            )
            if _cl_hint:
                vivid_context = f"{vivid_context}\n{_cl_hint}".strip()
        except Exception:
            pass
    if is_userbot:
        try:
            from nexichat.healing.userbot_evolution import (
                format_owner_style_mirror_hint,
                get_userbot_contact_tier,
            )
            _ub_style_hint = format_owner_style_mirror_hint(bot_id)
            if _ub_style_hint:
                vivid_context = f"{vivid_context}\n{_ub_style_hint}".strip()
            if user_id:
                _ub_tier = get_userbot_contact_tier(bot_id, user_id)
                if _ub_tier and _ub_tier != "stranger":
                    vivid_context = (
                        f"{vivid_context}\n[Userbot Contact Tier: {_ub_tier} — match warmth naturally without inventing fake history.]"
                    ).strip()
        except Exception:
            pass
    if _detected_user_gender == "male":
        vivid_context = (
            f"{vivid_context}\n[User Gender: male — address with male/neutral Hinglish verbs "
            f"like 'karoge'/'chahoge'/'rahe ho', NEVER 'chahegi'/'karti ho'/'rahi ho'!]"
        ).strip()
    elif _detected_user_gender == "female":
        vivid_context = f"{vivid_context}\n[User Gender: female — friendly girl-to-girl tone]".strip()
    _raw_dm_history = await get_dm_history(user_id, limit=500, bot_id=bot_id, client=client) if (user_id and not is_group_turn) else []
    user_context = _raw_dm_history
    if _raw_dm_history and len(_raw_dm_history) > 32:
        try:
            from nexichat.ai.deep_history import analyze_power_user_500_turn_history
            user_context, _deep_500_ctx = analyze_power_user_500_turn_history(_raw_dm_history, user_text, live_window=32)
            if _deep_500_ctx:
                vivid_context = f"{vivid_context}\n{_deep_500_ctx}".strip()
        except Exception:
            user_context = _raw_dm_history[-32:]
    if (user_id and not is_group_turn) or (is_group_turn and chat_id):
        try:
            from nexichat.database.cold_store import get_lifetime_summary
            _life_scope = "group" if is_group_turn else "dm"
            _life_entity = int(chat_id) if is_group_turn else int(user_id)
            _life_sum = await asyncio.to_thread(get_lifetime_summary, _life_scope, _life_entity, bot_id=bot_id)
            if _life_sum:
                vivid_context = f"{vivid_context}\n{_life_sum}".strip()
        except Exception:
            pass
    if (
        not is_question_mode
        and not is_group_turn
        and should_stay_silent_after_goodbye(user_text, user_context, user_id=user_id, bot_id=bot_id)
    ):
        if user_id:
            try:
                await save_dm_message(user_id, "user", user_text, user_name=user_name, bot_id=bot_id, client=client, upload_to_channel=True)
                append_user_context(user_id, "user", user_text, bot_id=bot_id)
            except Exception:
                pass
        return ""
    if not is_question_mode and not quoted_context and "?" not in (user_text or "") and count_consecutive_dry_turns(user_context) >= 2:
        vivid_context = (
            f"{vivid_context}\n[Dry Chat Steering: User gave short dry replies twice — naturally pivot by bringing back "
            f"an old topic/interest from their 14-Day Digest instead of asking generic 'aur batao'!]"
        ).strip()
    has_active_chat = bool(user_context)
    recent_bot_replies = [
        str(t.get("text") or "").strip()
        for t in (user_context or [])[-8:]
        if t.get("role") != "user" and t.get("text")
    ]
    if user_id and not is_question_mode:
        learn_user_conversation_dna(user_id, user_text)
        detect_and_learn_user_correction(
            user_id,
            user_text,
            last_bot_reply=(recent_bot_replies[-1] if recent_bot_replies else ""),
        )
        if recent_bot_replies and user_context:
            _prev_u_msgs = [str(t.get("text") or "").strip() for t in user_context[-6:] if t.get("role") == "user" and t.get("text")]
            if _prev_u_msgs:
                auto_learn_winning_reply(user_id, _prev_u_msgs[-1], recent_bot_replies[-1], user_text)
        _evo_lessons = get_evolution_prompt_lessons(user_id)
        if _evo_lessons:
            vivid_context = f"{vivid_context}\n{_evo_lessons}".strip()
        auto_evolve_user_slang_and_topics(user_text)
        _dna_hint = format_user_dna_hint(user_id)
        if _dna_hint:
            vivid_context = f"{vivid_context}\n{_dna_hint}".strip()
        _evo_patch = build_auto_evolved_prompt_patch(user_id)
        if _evo_patch:
            vivid_context = f"{vivid_context}\n{_evo_patch}".strip()
    banned_openers = _extract_banned_openers(recent_bot_replies)
    echo_trap = detect_bot_trap_deflection(
        user_text,
        is_question_mode=is_question_mode,
        recent_bot_replies=recent_bot_replies,
    )
    if echo_trap:
        return await _finalize(echo_trap)
    if vivid_mem and vivid_mem.get("last_seen"):
        import time as _t
        gap_hrs = (_t.time() - float(vivid_mem.get("last_seen", 0.0) or 0.0)) / 3600.0
        if gap_hrs >= 2.0:
            excuse_note = (
                f"[Late Comeback Note: Been away ~{int(gap_hrs)} hours — naturally give a short girl excuse "
                f"like 'phone silent tha abhi dekha' or 'busy thi thoda' if starting fresh.]"
            )
            vivid_context = f"{vivid_context}\n{excuse_note}".strip()
        if gap_hrs >= 4.0 and vivid_mem.get("last_summary"):
            vivid_context = (
                f"{vivid_context}\n[Returning after {int(gap_hrs)} hours — greet them warmly while connecting naturally "
                f"to their previous chat: '{vivid_mem['last_summary'][:90]}'.]"
            ).strip()

    if is_userbot:
        if re.search(r"\b(?:tera|tumhara|apka|your|koi)\s+(?:owner|creator|boss|admin|developer)\b|\b(?:kisne banaya|who made you|owner kaun|creator kaun)\b", cleaned):
            userbot_owner_replies = [
                "arey mera koi owner nhi hai real ladki hu mai",
                "haha koi boss ya owner nhi hai mera apni marzi se chalti hu",
                "mera koi malik nhi hai normal ladki hu mai",
            ]
            return await _finalize(random.choice(userbot_owner_replies))

        if not has_active_chat and re.search(r"\b(who are you|kaun ho|tum kaun ho|tera naam|apna naam|what is your name)\b", cleaned):
            userbot_id_replies = (
                [
                    "mera naam Anshika hai Chamoli se hu ap batao",
                    "Anshika hu mai Uttarakhand se kaise ho ap",
                ]
                if is_trusted_user
                else [
                    "Anshika naam hai mera || pehle ap batao kaun ho aur kahan se ho",
                    "main Anshika hu apna naam aur thoda apne baare me batao na",
                ]
            )
            return await _finalize(random.choice(userbot_id_replies))

        if re.search(r"\b(insta|instagram|snap|snapchat|social\s*media)\b", cleaned):
            userbot_social_replies = [
                "abhi insta ya snap nhi deti yahi baat karo na",
                "social media thoda private rakhti hu yahi telegram pe chat karo",
            ]
            return await _finalize(random.choice(userbot_social_replies))

    # Gate 139 (NexiCore v4.0): Fault-isolated micro-kernel pre-reply pipeline
    if user_id and cleaned:
        try:
            from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
            _brain_out = nexi_brain_pipeline.run_pre_reply(
                BrainTurnInput(
                    user_id=user_id,
                    user_text=cleaned,
                    user_name=user_name,
                    rel_stage=rel_stage,
                    lang=lang,
                    is_group=is_group_turn,
                    recent_bot_replies=list(recent_bot_replies or []),
                )
            )
            _ug_hint = _brain_out.context_hint
            if _ug_hint and _ug_hint not in vivid_context:
                vivid_context = f"{vivid_context}\n{_ug_hint}".strip() if vivid_context else _ug_hint
        except Exception:
            pass

    mode = await get_chatbot_mode()
    is_strict_api = (mode == "api")

    # 5. Fast deterministic path ONLY in 'auto' / 'database' (NEVER bypass APIs in 'strict api' mode!)
    if not is_question_mode and not is_strict_api:
        if re.search(r"\b(tera owner|tumhara owner|apka owner|your owner|who is your creator|your creator|kisne banaya|who made you|owner kaun|creator kaun)\b|^(?:owner|creator|boss)\??$", cleaned):
            return await _finalize(random.choice([
                "arey mera koi owner nhi hai khud ki marzi se chalti hu",
                "koi owner ya malik nhi hai mera apni marzi se baat karti hu",
            ]))
        if (not has_active_chat or mode == "database") and re.search(r"\b(who are you|what is your name|identity)\b", cleaned):
            if is_trusted_user:
                return await _finalize("mera naam Anshika hai Uttarakhand se hu")
            return await _finalize("Anshika naam hai mera || pehle ap batao kaun ho aur kahan se ho")
        if re.search(r"\b(group\s+link|channel\s+link|support\s+group|group\s+ka\s+link)\b", cleaned):
            return await _finalize("support group ka link /help me mil jayega")
        if re.match(r"^(hello|hi|hey|heyy|helo|hii+|hola|namaste|pranam|salam|sup|ram ram|radhe radhe)(?:\s+(?:anshika|ji|yaar|yrr|dear|bro))?[!.,?\s]*$", cleaned):
            recent_sad_active = bool(
                user_context
                and any(
                    re.search(r"\b(sad|udaas|depressed|breakup|dil\s+toot|rona)\b", str(t.get("text") or "").lower())
                    and (time.time() - float(t.get("time") or 0.0)) < 1800.0
                    for t in user_context[-4:]
                )
            )
            has_returning_topic = bool(
                vivid_mem
                and (time.time() - float(vivid_mem.get("last_seen", 0.0) or 0.0)) >= 14400.0
                and (
                    any(str(t).lower() != "general" for t in (vivid_mem.get("topics") or []))
                    or bool(vivid_mem.get("facts"))
                    or bool(vivid_mem.get("last_summary"))
                )
            )
            from nexichat.database.chatbot import get_due_event_followup_hint
            has_due_evt = bool(vivid_mem and get_due_event_followup_hint(vivid_mem, mark_asked=False))
            if not secretary_prompt and not recent_sad_active and not has_returning_topic and not has_due_evt and (not has_active_chat or not vivid_mem or (time.time() - float((vivid_mem or {}).get("last_seen", 0.0) or 0.0)) > 1800.0):
                return await _finalize(random.choice([
                    "hii bolo kya haal hai",
                    "heyy sab badhiya na",
                    "hello bolo kaise ho",
                    "hii kya chal raha",
                ]))
        # Zero-Burn API Shield: serve verified high-priority DB replies on routine greetings & confirmed phrases cleanly
        _is_ctx_sensitive = bool(re.search(r"\b(kyu|kyun|kaise|kahan|kaha|kab|kaun|kya\s+bol|ai\s+ho|bot\s+ho|owner|what|why|who|iska|uska|address|ghar|school|class|insta|number|pehc?h?ana|yaad|group)\b", cleaned))
        _is_routine_ping = bool(re.match(
            r"^(?:kaise\s+ho(?:\s+ap)?|kya\s+haal(?:\s+hai)?|khana\s+kha(?:ya|liya)|chai\s+pe(?:e|li|ya)|"
            r"kkrh|kya\s+kar\s+rah[ei]\s+ho|kya\s+kar\s+rhi(?:\s+ho)?|so\s+rah[ei]\s+ho|jag\s+rah[ei]\s+ho|"
            r"aur\s+batao|sab\s+theek(?:\s+hai)?|bore\s+ho\s+rah[aei]|neend\s+aa\s+rah[ei]|"
            r"good\s+(?:morning|afternoon|evening|night)|subh\s+ratri|gn|gm|ga|ge|bye+|byee+|tata)$",
            cleaned,
        ))
        if mode == "auto" and not quoted_context and (_is_routine_ping or (len(cleaned.split()) <= 5 and not _is_ctx_sensitive)):
            try:
                fast_db = await get_chat_reply(cleaned, exclude_replies=recent_bot_replies, client=client)
                min_score = 0 if _is_routine_ping else 2
                if (
                    fast_db
                    and int(fast_db.get("priority", 1)) >= 2
                    and int(fast_db.get("score", 0)) >= min_score
                    and fast_db.get("content")
                    and not is_abusive(fast_db["content"])
                    and not is_toxic_or_canned_reply(fast_db["content"])
                ):
                    mark_db_reply_used(user_id, bot_id, fast_db.get("word") or cleaned, fast_db["content"])
                    return await _finalize(fast_db["content"])
            except Exception:
                pass

    _req_tl_holder: List[Optional[Dict[str, Any]]] = [None]

    async def _get_req_timeline(hydrate: bool = True) -> Optional[Dict[str, Any]]:
        if _req_tl_holder[0] is not None:
            return _req_tl_holder[0]
        if not (user_id or chat_id):
            return None
        try:
            _req_tl_holder[0] = await build_14d_memory_analysis(
                user_id=user_id or 0,
                current_query=cleaned,
                chat_id=chat_id,
                include_dm_secrets=not is_group_turn,
                bot_id=bot_id,
                client=client,
                hydrate_if_empty=hydrate,
            )
        except Exception:
            _req_tl_holder[0] = None
        return _req_tl_holder[0]

    async def _resolve_db_and_14d_recall() -> Optional[str]:
        """Shared DB + Telegram Channel 14-day timeline recall pipeline for Database mode and Auto fallback."""
        await track_db_fallback_call()

        # Stranger/acquaintance personal-boundary questions are answered carefully before raw learned snippets
        if not is_trusted_user and re.search(r"\b(address|ghar|kahan|kaha|school|class|age|umar|pehc?h?ana|yaad|group)\b", cleaned):
            smart_early = _generate_smart_offline_reply(
                cleaned, user_name, user_context, recent_bot_replies,
                vivid_mem=vivid_mem, allow_location_reveal=is_trusted_user,
            )
            if smart_early:
                return smart_early

        is_explicit_past_q = bool(re.search(
            r"\b(kal|parso|pichle\s+hafte|last\s+week|two\s+week|2\s+week|do\s+hafte|"
            r"pehle\s+kya|kya\s+baat\s+hui|kya\s+bataya\s+tha|yaad\s+hai|bhool\s+gayi|yaad\s+hu)\b",
            cleaned,
        ))

        tl_analysis = await _get_req_timeline(hydrate=True)

        if is_explicit_past_q and tl_analysis:
            fb_explicit = _generate_14d_flashback_reply(
                cleaned,
                user_name,
                tl_analysis,
                exclude_replies=recent_bot_replies,
                include_dm_secrets=not is_group_turn,
                rel_stage=rel_stage,
                force_broad=True,
            )
            if fb_explicit:
                return fb_explicit

        cached_answer = await get_qa_answer(cleaned, exclude_replies=recent_bot_replies, client=client)
        if (
            cached_answer
            and not is_toxic_or_canned_reply(cached_answer)
            and _is_reply_safe_for_offline_stage(cached_answer, cleaned, rel_stage)
        ):
            return cached_answer

        try:
            learned = await get_chat_reply(cleaned, exclude_replies=recent_bot_replies, client=client)
            if not learned:
                learned = await get_semantic_chat_reply(cleaned, exclude_replies=recent_bot_replies, client=client)
            if learned and learned.get("content"):
                c = learned.get("content", "").strip()
                if (
                    c
                    and not is_abusive(c)
                    and not is_toxic_or_canned_reply(c)
                    and _is_reply_safe_for_offline_stage(c, cleaned, rel_stage)
                ):
                    mark_db_reply_used(user_id, bot_id, learned.get("word") or cleaned, c)
                    return c
        except Exception:
            pass

        if tl_analysis:
            fb_implicit = _generate_14d_flashback_reply(
                cleaned,
                user_name,
                tl_analysis,
                exclude_replies=recent_bot_replies,
                include_dm_secrets=not is_group_turn,
                rel_stage=rel_stage,
                force_broad=False,
            )
            if fb_implicit:
                return fb_implicit
        return None

    # If owner enabled 'database' mode: strictly bypass external APIs and reply from DB + 14-Day Telegram Cloud immediately!
    if mode == "database":
        sec_offline = _build_secretary_offline_reply(secretary_prompt, user_name, recent_bot_replies)
        if sec_offline:
            return await _finalize(sec_offline, max_words=max(reply_word_cap, 24))
        try:
            from nexichat.ai.offline_evolution import resolve_accurate_offline_fact_reply
            _fact_db = resolve_accurate_offline_fact_reply(cleaned, user_name=user_name, vivid_mem=vivid_mem)
            if _fact_db:
                return await _finalize(_fact_db)
        except Exception:
            pass
        db_hit = await _resolve_db_and_14d_recall()
        if db_hit:
            is_recall_hit = ("bole the" in db_hit or "bola tha" in db_hit or "baat hui thi" in db_hit or "yaad hai mujhe" in db_hit)
            return await _finalize(db_hit, max_words=max(reply_word_cap, 36) if is_recall_hit else None)

        try:
            from nexichat.ai.offline_evolution import retrieve_evolved_offline_reply
            evolved_db_hit = retrieve_evolved_offline_reply(
                cleaned,
                user_id=user_id,
                recent_bot_replies=recent_bot_replies,
                lang=lang,
                user_gender=_detected_user_gender,
            )
            if evolved_db_hit:
                return await _finalize(evolved_db_hit)
        except Exception:
            pass

        try:
            from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
            _pipe_db_hit = nexi_brain_pipeline.run_offline_recall(
                BrainTurnInput(
                    user_id=user_id or 0,
                    user_text=cleaned,
                    user_name=user_name,
                    rel_stage=rel_stage,
                    lang=lang,
                    is_group=is_group_turn,
                    recent_bot_replies=list(recent_bot_replies or []),
                )
            )
            if _pipe_db_hit and not is_abusive(_pipe_db_hit) and not is_toxic_or_canned_reply(_pipe_db_hit):
                return await _finalize(_pipe_db_hit, max_words=max(reply_word_cap, 34))
        except Exception:
            pass

        smart_offline = _generate_smart_offline_reply(
            cleaned, user_name, user_context, recent_bot_replies,
            vivid_mem=vivid_mem, timeline_analysis=_req_tl_holder[0],
            allow_location_reveal=is_trusted_user,
        )
        if smart_offline:
            _ret_cap = max(reply_word_cap, 24) if (vivid_mem and (vivid_mem.get("topics") or vivid_mem.get("facts") or vivid_mem.get("scheduled_events")) and (time.time() - float(vivid_mem.get("last_seen", 0.0) or 0.0)) >= 0.0) else None
            return await _finalize(smart_offline, max_words=_ret_cap)

    # If mode is 'auto' or 'api', query live external APIs with SMART DYNAMIC QUOTA ROUTING
    rate_limit_tracker: Dict[str, Any] = {"hit": False, "used_key": None}
    skip_for_circuit = (mode == "auto" and is_auto_api_circuit_open())
    if mode != "database" and not skip_for_circuit:
        live_ans = await _resolve_live_ai_provider_reply(
            user_text=user_text,
            cleaned=cleaned,
            user_name=user_name,
            user_context=user_context,
            vivid_context=vivid_context,
            client=client,
            is_question_mode=is_question_mode,
            rate_limit_tracker=rate_limit_tracker,
            lang=lang,
            rel_stage=rel_stage,
            reply_word_cap=reply_word_cap,
            allow_multiline=allow_multiline,
            is_userbot=is_userbot,
            quoted_context=quoted_context,
        )
        if live_ans:
            try:
                from nexichat.ai.offline_evolution import (
                    distill_online_reply_for_offline,
                    record_api_recovery_event,
                )
                record_api_recovery_event()
                if not is_question_mode:
                    distill_online_reply_for_offline(cleaned, live_ans, lang=lang, prev_bot_reply=(recent_bot_replies[-1] if recent_bot_replies else ""))
                    from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
                    nexi_brain_pipeline.run_post_reply(
                        BrainTurnInput(user_id=user_id or 0, user_text=cleaned, rel_stage=rel_stage, lang=lang),
                        live_ans,
                        is_online_ai=True,
                    )
            except Exception:
                pass
            return await _finalize(live_ans)

        if mode == "auto" and rate_limit_tracker["hit"]:
            _cd_sec = 45.0
            try:
                from nexichat.ai.offline_evolution import record_api_outage_event
                _cd_sec = record_api_outage_event(is_quota_exhausted=True)
            except Exception:
                pass
            set_auto_api_circuit_open(_cd_sec)

    # =========================================================================
    # STRICT API ONLY GUARD: NEVER fall back to offline DB / scripted templates!
    # =========================================================================
    if is_strict_api:
        track_task(notify_owner_api_exhausted(client=client), name="strict_api_exhausted_alert")
        return ""

    # =========================================================================
    # 7. AUTOMATIC DATABASE + 14-DAY TELEGRAM CLOUD FALLBACK (IN AUTO MODE)
    # =========================================================================
    if mode == "auto":
        if rate_limit_tracker["hit"]:
            track_task(notify_owner_api_switch(
                "All Live AI APIs (Groq/Gemini/NVIDIA)",
                "Telegram Cloud & MongoDB Database",
                reason="All AI API Quotas Exhausted (HTTP 429)",
                client=client
            ), name="all_api_exhausted_alert")
        try:
            from nexichat.ai.offline_evolution import resolve_accurate_offline_fact_reply
            _fact_auto = resolve_accurate_offline_fact_reply(cleaned, user_name=user_name, vivid_mem=vivid_mem)
            if _fact_auto:
                return await _finalize(_fact_auto)
        except Exception:
            pass
        auto_db_hit = await _resolve_db_and_14d_recall()
        if auto_db_hit:
            is_recall_hit = ("bole the" in auto_db_hit or "bola tha" in auto_db_hit or "baat hui thi" in auto_db_hit or "yaad hai mujhe" in auto_db_hit)
            return await _finalize(auto_db_hit, max_words=max(reply_word_cap, 36) if is_recall_hit else None)
        try:
            from nexichat.ai.offline_evolution import retrieve_evolved_offline_reply
            evolved_auto_hit = retrieve_evolved_offline_reply(
                cleaned,
                user_id=user_id,
                recent_bot_replies=recent_bot_replies,
                lang=lang,
                user_gender=_detected_user_gender,
            )
            if evolved_auto_hit:
                return await _finalize(evolved_auto_hit)
        except Exception:
            pass

        try:
            from nexichat.brain import BrainTurnInput, nexi_brain_pipeline
            _pipe_auto_hit = nexi_brain_pipeline.run_offline_recall(
                BrainTurnInput(
                    user_id=user_id or 0,
                    user_text=cleaned,
                    user_name=user_name,
                    rel_stage=rel_stage,
                    lang=lang,
                    is_group=is_group_turn,
                    recent_bot_replies=list(recent_bot_replies or []),
                )
            )
            if _pipe_auto_hit and not is_abusive(_pipe_auto_hit) and not is_toxic_or_canned_reply(_pipe_auto_hit):
                return await _finalize(_pipe_auto_hit, max_words=max(reply_word_cap, 34))
        except Exception:
            pass

    # Factual fallback for explicit /ask questions if AI APIs & cache missed
    if is_question_mode and mode != "database":
        try:
            ddg = await fetch_ddg_instant(user_text)
            if ddg:
                return await _finalize(ddg)
            wiki = await fetch_wiki_summary(user_text, user_name=user_name)
            if wiki:
                return await _finalize(wiki)
            lite = await search_duckduckgo_lite(user_text)
            if lite and not is_abusive(lite):
                return await _finalize(lite)
        except Exception:
            pass

    # 8. Ensure 14-day timeline analysis is loaded for offline composer, then run Offline Natural Hinglish Brain
    sec_offline = _build_secretary_offline_reply(secretary_prompt, user_name, recent_bot_replies)
    if sec_offline:
        return await _finalize(sec_offline, max_words=max(reply_word_cap, 24))
    if _req_tl_holder[0] is None and (user_id or chat_id):
        await _get_req_timeline(hydrate=False)
    smart_offline = _generate_smart_offline_reply(
        cleaned, user_name, user_context, recent_bot_replies,
        vivid_mem=vivid_mem, timeline_analysis=_req_tl_holder[0],
        allow_location_reveal=is_trusted_user,
    )
    if smart_offline:
        _ret_cap = max(reply_word_cap, 24) if (vivid_mem and (vivid_mem.get("topics") or vivid_mem.get("facts") or vivid_mem.get("scheduled_events"))) else None
        return await _finalize(smart_offline, max_words=_ret_cap)

    # 9. Rich Human Girl Sentiment & Emotion Engine (non-repeating)
    sad_match = re.search(r"\b(sad|udaas|mood\s+kharab|rona\s+aa\s+raha|dil\s+toot|breakup|akelapan|depressed|koi\s+nahi\s+hai|haar\s+gaya|thak\s+gaya)\b", cleaned)
    if sad_match:
        sad_replies = [
            f"arey {user_name} aise udaas mat ho na zindagi me har buri phase ke baad ek achha mod zaroor aata hai || himmat rakho aur dil halka kar lo mai sun rahi hu apki baat",
            f"dil chhota mat karo {user_name} sab log kabhi na kabhi low feel karte hain par isse aap kamzor nhi ho || thoda aaram se baat karo mere sath",
            f"udaas mat ho {user_name} bura waqt zyada der tikta nhi hai bas khud pe bharosa mat tootne dena",
        ]
        return await _finalize(_pick_unseen_candidate(sad_replies, recent_bot_replies) or sad_replies[0])

    hurt_or_rude = re.search(r"\b(bakwas|matlabi|jhooti|fake|ghatiya|beizzat|bhad\s+me)\b", cleaned)
    if hurt_or_rude:
        hurt_replies = [
            "aisi baat bolne ki kya zaroorat thi acha nhi laga mujhe ye",
            "tameez se baat karo na faltu ilzaam lagane ka kya matlab hai",
            "mujhe jabardasti baat nhi karni agar aise hi bolna hai toh",
        ]
        return await _finalize(_pick_unseen_candidate(hurt_replies, recent_bot_replies) or hurt_replies[0])

    happy_match = re.search(r"\b(pass\s+ho\s+gaya|party|khush\s+hoon|celebration|jeet\s+gaya|mazedar|good\s+news|select\s+ho)\b", cleaned)
    if happy_match:
        happy_replies = [
            f"wah bohot badhai ho {user_name} sachi sun ke bohot khushi hui party toh banti hai ab",
            f"kya baat hai {user_name} aise hi aage badhte raho aur hamesha khush raho",
        ]
        return await _finalize(_pick_unseen_candidate(happy_replies, recent_bot_replies) or happy_replies[0])

    # 9.5 Modular Compositional Offline Composer (mixes 3-step chains, learned fragments, diary & circadian vibe)
    composed = _compose_modular_offline_reply(
        cleaned,
        user_name,
        recent_bot_replies,
        vivid_mem=vivid_mem,
        user_context=user_context,
        lang=lang,
    )
    if composed:
        return await _finalize(composed)

    # 10. Language-adaptive anti-repeat fallback conversation
    if lang == "hindi":
        fallback_res = _pick_unseen_candidate(DEVNAGARI_FALLBACKS, recent_bot_replies)
    elif lang == "telugu":
        fallback_res = _pick_unseen_candidate(TELUGU_FALLBACKS, recent_bot_replies)
    elif lang == "english":
        fallback_res = _pick_unseen_candidate(ENGLISH_FALLBACKS, recent_bot_replies)
    else:
        fallback_res = _pick_unseen_candidate(GIRL_FALLBACK_REPLIES, recent_bot_replies)

    return await _finalize(fallback_res or GIRL_FALLBACK_REPLIES[0])
