"""
Autonomous Self-Improvement, Self-Learning & Self-Healing v2 Engine.

Capabilities:
1. Real-Time Mistake Detector & Auto-Lesson Learner:
   Catches when users explicitly correct Anshika (gender, bot suspicion, hallucination/amnesia,
   repetition, time-of-day, factual errors), saves per-user lessons, and promotes recurring
   patterns (>=3 users) into Global Auto-Rules.
2. Adaptive User Texting DNA Mirroring:
   Learns each user's message length, script (Roman Hinglish / Devanagari / English),
   emoji appetite, and politeness register ('aap' / 'tum') from live messages.
3. Provider Realism Quality Scorer:
   Tracks clean replies vs. sanitizer-caught slips per AI provider (Groq, Gemini, OpenRouter, etc.)
   so the owner and router know which provider produces the most human-like Hinglish.
4. Autonomous Self-Healing Hygiene Cycle:
   SQLite quick_check + WAL checkpoint, toxic/low-score learned reply purge, expired cooldown &
   rolling #DM_CHAT state pruning, with a bounded IST incident ledger.
"""

from __future__ import annotations

from nexichat.utils.cache_utils import BoundedDict
import re
import time
from collections import deque
from datetime import datetime, timedelta, timezone
from typing import Any, Deque, Dict, List, Optional, Tuple

_IST_TZ = timezone(timedelta(hours=5, minutes=30))

# ==============================================================================
# 1. REAL-TIME USER CORRECTION DETECTOR & AUTO-LESSON LEARNER
# ==============================================================================
_CORRECTION_RULES: Tuple[Tuple[str, re.Pattern, str], ...] = (
    (
        "gender_mistake",
        re.compile(
            r"\b(?:mai|main|me)\s+(?:ladka|larka|boy)\s+hu|"
            r"\bladki\s+n[ahi]+\s+hu|\bchahegi\s+mat\s+bol|\b(?:ladka|boy)\s+hu\s+yaar\b",
            re.IGNORECASE,
        ),
        "User is MALE — strictly use male/neutral verbs ('karoge', 'chahoge', 'rahe ho'), NEVER 'chahegi'/'karti ho'.",
    ),
    (
        "bot_suspicion",
        re.compile(
            r"\b(?:tum\s+(?:chat)?bot\s+ho|pakka\s+(?:chat)?bot|robot\s+ho|ai\s+ho\s+kya|"
            r"ek\s+human\s+aisa\s+kaise|itni\s+fast\s+reply|seen\s+kr?ke\s+so\s+jana)\b",
            re.IGNORECASE,
        ),
        "User suspected bot behavior — stay super casual, brief (3-7 words), ZERO robotic excuses, ZERO forced follow-up questions, and respect silence on 'hm/bye'.",
    ),
    (
        "hallucination_or_amnesia",
        re.compile(
            r"\b(?:kab\s+bole|hamne\s+puche?\s+vi\s+n[ahi]+|kitne\s+vulakkar|bhool\s+gayi|"
            r"pehle\s+hi\s+bola\s+tha|abhi\s+toh\s+bataya\s+tha|maine\s+kab\s+kaha|jhut\s+mat\s+bol)\b",
            re.IGNORECASE,
        ),
        "User caught memory slip/fabrication — NEVER invent past events or re-ask answered questions; stick strictly to facts in chat history.",
    ),
    (
        "repetition_complaint",
        re.compile(
            r"\b(?:kitni\s+baar\s+bol|wahi\s+baat\s+baar|3\s+baar\s+bol|same\s+baat|repeat\s+mat\s+kar)\b",
            re.IGNORECASE,
        ),
        "User complained about repetition — vary wording completely, never repeat the same warning/refusal/bye line twice.",
    ),
    (
        "time_mismatch",
        re.compile(
            r"\b(?:raat\s+kaha\s+hui|itni\s+jaldi\s+kaise|time\s+too?\s+lagega|abhi\s+shaam\s+hai|itni\s+subah)\b",
            re.IGNORECASE,
        ),
        "User caught a time-of-day/duration slip — obey the exact Real IST Clock and realistic activity durations.",
    ),
    (
        "factual_correction",
        re.compile(
            r"\b(?:movie\s+hai\s+series\s+n[ahi]+|galat\s+bol\s+rhi|galat\s+bata\s+rhi|aisa\s+n[ahi]+\s+hai)\b",
            re.IGNORECASE,
        ),
        "User corrected a factual detail — accept gracefully ('oops my bad') and never double down on guessed trivia.",
    ),
)

from nexichat.utils.cache_utils import BoundedDict as _EvoBoundedDict
_USER_LESSONS: Dict[int, List[Dict[str, Any]]] = _EvoBoundedDict(max_size=500)
_GLOBAL_MISTAKE_USERS: Dict[str, set] = _EvoBoundedDict(max_size=250)
_GLOBAL_AUTO_RULES: Dict[str, str] = {}
_TOTAL_CORRECTIONS_LEARNED = 0
_SELF_HEAL_TOXIC_RE = re.compile(
    r"\b(?:tameez\s+se\s+baat|block\s+kar\s+dungi|bakwas\s+mat|madarchod|behenchod|bsdk|chutiya)\b",
    re.IGNORECASE,
)



_EVOLUTION_AUTO_MODE = True


def is_evolution_auto_mode() -> bool:
    return bool(_EVOLUTION_AUTO_MODE)


def set_evolution_auto_mode(enabled: bool) -> bool:
    global _EVOLUTION_AUTO_MODE
    _EVOLUTION_AUTO_MODE = bool(enabled)
    _persist_evolution_state()
    return _EVOLUTION_AUTO_MODE


def load_evolution_state() -> Dict[str, Any]:
    """Hydrate persisted Global Auto-Rules, auto_mode, and correction count from SQLite after restart."""
    global _TOTAL_CORRECTIONS_LEARNED, _EVOLUTION_AUTO_MODE
    try:
        from nexichat.database.cold_store import load_evolution_meta

        data = load_evolution_meta("self_evolution_state")
        if not isinstance(data, dict):
            return {}
        _TOTAL_CORRECTIONS_LEARNED = max(
            _TOTAL_CORRECTIONS_LEARNED, int(data.get("total_corrections", 0) or 0)
        )
        if "auto_mode" in data:
            _EVOLUTION_AUTO_MODE = bool(data["auto_mode"])
        for k, v in (data.get("global_rules") or {}).items():
            if k and v:
                _GLOBAL_AUTO_RULES[str(k)] = str(v)
        for tk, tv in (data.get("trending_counts") or {}).items():
            if tk and int(tv or 0) > 0:
                _TRENDING_COUNTS[str(tk)] = max(int(_TRENDING_COUNTS.get(str(tk), 0)), int(tv))
        return data
    except Exception:
        return {}


def _persist_evolution_state() -> None:
    """Persist lightweight global auto-rules & counters to SQLite cold_evolution_meta."""
    try:
        from nexichat.database.cold_store import save_evolution_meta

        payload = {
            "total_corrections": _TOTAL_CORRECTIONS_LEARNED,
            "total_winning_learned": _TOTAL_WINNING_LEARNED,
            "total_auto_repairs": _TOTAL_AUTO_REPAIRS,
            "auto_mode": _EVOLUTION_AUTO_MODE,
            "global_rules": dict(_GLOBAL_AUTO_RULES),
            "trending_counts": dict(_TRENDING_COUNTS),
            "mistake_counts": {k: len(v) for k, v in _GLOBAL_MISTAKE_USERS.items()},
            "updated_at": time.time(),
        }
        save_evolution_meta("self_evolution_state", payload)
    except Exception:
        pass


def detect_and_learn_user_correction(
    user_id: Optional[int],
    user_text: str,
    last_bot_reply: str = "",
    *,
    now_ts: Optional[float] = None,
) -> List[str]:
    """
    Inspect an incoming user message for explicit corrections/complaints about Anshika's
    previous reply. Records a per-user lesson immediately and promotes patterns hit by
    >= 3 distinct users into Global Auto-Rules.
    Returns list of matched mistake categories.
    """
    global _TOTAL_CORRECTIONS_LEARNED
    txt = (user_text or "").strip()
    if not txt or len(txt) < 4:
        return []
    now = float(now_ts if now_ts is not None else time.time())
    uid = int(user_id) if user_id else 0
    matched: List[str] = []

    for cat, rx, lesson in _CORRECTION_RULES:
        if rx.search(txt):
            matched.append(cat)
            _TOTAL_CORRECTIONS_LEARNED += 1
            if uid:
                u_list = _USER_LESSONS.setdefault(uid, [])
                # Avoid duplicate category spam for same user; refresh timestamp
                u_list[:] = [item for item in u_list if item.get("category") != cat]
                u_list.append(
                    {
                        "category": cat,
                        "lesson": lesson,
                        "trigger": txt[:90],
                        "bad_reply": (last_bot_reply or "")[:90],
                        "ts": now,
                    }
                )
                if len(u_list) > 5:
                    del u_list[:-5]
                if len(_USER_LESSONS) > 512:
                    try:
                        _USER_LESSONS.pop(next(iter(_USER_LESSONS)), None)
                    except Exception:
                        pass

                users_set = _GLOBAL_MISTAKE_USERS.setdefault(cat, set())
                if len(users_set) < 50:
                    users_set.add(uid)
                if len(users_set) >= 3 and cat not in _GLOBAL_AUTO_RULES:
                    _GLOBAL_AUTO_RULES[cat] = lesson

    if matched:
        _persist_evolution_state()
    return matched


def get_evolution_prompt_lessons(user_id: Optional[int]) -> str:
    """Return compact per-user + global self-improvement lessons to inject into the prompt."""
    lines: List[str] = []
    seen_cats: set = set()
    if user_id and int(user_id) in _USER_LESSONS:
        for item in _USER_LESSONS[int(user_id)][-3:]:
            cat = item.get("category", "")
            lesson = item.get("lesson", "")
            if lesson and cat not in seen_cats:
                seen_cats.add(cat)
                lines.append(f"- {lesson}")
    for cat, lesson in list(_GLOBAL_AUTO_RULES.items())[:2]:
        if cat not in seen_cats:
            seen_cats.add(cat)
            lines.append(f"- {lesson}")
    if not lines:
        return ""
    return "[Self-Improvement Auto-Lessons (STRICT):\n" + "\n".join(lines) + "]"


# ==============================================================================
# 2. ADAPTIVE USER TEXTING DNA MIRRORING
# ==============================================================================
_USER_DNA: Dict[int, Dict[str, Any]] = BoundedDict(max_size=1000)
_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def _dna_key(user_id: int, bot_id: Optional[int] = None, chat_id: Optional[int] = None):
    if bot_id is None and chat_id is None:
        return int(user_id)
    return (int(bot_id or 0), int(chat_id or 0), int(user_id))


def learn_user_conversation_dna(
    user_id: Optional[int],
    user_text: str,
    *,
    bot_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> Dict[str, Any]:
    """Continuously learn a user's texting length, script, emoji appetite, and politeness register (T3-18)."""
    if not user_id or not user_text:
        return {}
    key = _dna_key(int(user_id), bot_id=bot_id, chat_id=chat_id)
    txt = user_text.strip()
    words = [w for w in txt.split() if w]
    if not words:
        return _USER_DNA.get(key, {})

    if key not in _USER_DNA and len(_USER_DNA) >= 512:
        try:
            _USER_DNA.pop(next(iter(_USER_DNA)), None)
        except Exception:
            pass
    dna = _USER_DNA.setdefault(
        key,
        {
            "samples": 0,
            "avg_words": 0.0,
            "dev_count": 0,
            "eng_count": 0,
            "hinglish_count": 0,
            "emoji_msgs": 0,
            "aap_count": 0,
            "tum_count": 0,
        },
    )

    n = int(dna["samples"])
    dna["samples"] = n + 1
    dna["avg_words"] = round((float(dna["avg_words"]) * min(n, 15) + len(words)) / (min(n, 15) + 1), 2)

    low = txt.lower()
    dev_chars = sum(1 for ch in txt if "\u0900" <= ch <= "\u097F")
    alpha_chars = sum(1 for ch in txt if ch.isalpha())
    if dev_chars >= 2 and (dev_chars / max(1, alpha_chars)) >= 0.30:
        dna["dev_count"] += 1
    elif re.search(r"\b(?:kya|hai|nahi|nhi|haan|yaar|kaise|kahan|batao|theek|acha|achha|karo|bhai|tum|aap)\b", low):
        dna["hinglish_count"] += 1
    else:
        dna["eng_count"] += 1

    if _EMOJI_RE.search(txt):
        dna["emoji_msgs"] += 1
    if re.search(r"\b(?:aap|aapka|aapko|aapke|aapki|apka|apko|ji)\b", low):
        dna["aap_count"] += 1
    if re.search(r"\b(?:tum|tu|tera|tere|tumhara|tumhe|tujhe)\b", low):
        dna["tum_count"] += 1

    return dna


def format_user_dna_hint(
    user_id: Optional[int],
    *,
    bot_id: Optional[int] = None,
    chat_id: Optional[int] = None,
) -> str:
    """Return a concise 1-line texting-style mirror hint once >= 3 user messages are observed (T3-18)."""
    if not user_id:
        return ""
    key = _dna_key(int(user_id), bot_id=bot_id, chat_id=chat_id)
    dna = _USER_DNA.get(key)
    if not dna or int(dna.get("samples", 0)) < 3:
        return ""

    avg_w = float(dna.get("avg_words", 5.0))
    len_style = "ultra-short (2-6 words)" if avg_w <= 4.0 else ("normal short (4-10 words)" if avg_w <= 10.0 else "conversational (8-16 words)")

    dev_c = int(dna.get("dev_count", 0))
    hg_c = int(dna.get("hinglish_count", 0))
    eng_c = int(dna.get("eng_count", 0))
    total_s = max(1, dev_c + hg_c + eng_c)
    if dev_c / total_s >= 0.50:
        script = "Devanagari Hindi"
    elif eng_c / total_s >= 0.65:
        script = "casual Indian English"
    else:
        script = "Roman Hinglish"

    emoji_ratio = int(dna.get("emoji_msgs", 0)) / max(1, int(dna.get("samples", 1)))
    emoji_style = "no/rare emojis" if emoji_ratio < 0.15 else ("light emojis" if emoji_ratio < 0.5 else "warm emojis ok")

    aap_c = int(dna.get("aap_count", 0))
    tum_c = int(dna.get("tum_count", 0))
    if (aap_c + tum_c) < 2:
        reg = "neutral register"
    elif aap_c > tum_c:
        reg = "polite 'aap'"
    elif tum_c > aap_c:
        reg = "casual 'tum'"
    else:
        reg = "neutral register"
    return f"[Learned User Texting DNA: prefers {script}, {len_style}, {emoji_style}, {reg}.]"


# ==============================================================================
# 3. PROVIDER REALISM QUALITY SCORER (SELF-OPTIMIZING METRICS)
# ==============================================================================
_PROVIDER_STATS: Dict[str, Dict[str, Any]] = {}


def record_provider_quality_outcome(
    provider: str,
    *,
    clean: bool = True,
    slip_reason: str = "",
) -> None:
    """Track per-provider clean replies vs. sanitizer-caught slips for live quality ranking."""
    prov = (provider or "unknown").strip().lower()[:32]
    st = _PROVIDER_STATS.setdefault(
        prov,
        {"total": 0, "clean": 0, "slips": 0, "last_slip": ""},
    )
    st["total"] += 1
    if clean:
        st["clean"] += 1
    else:
        st["slips"] += 1
        if slip_reason:
            st["last_slip"] = slip_reason[:40]
        evaluate_provider_auto_demotion(prov)


def get_provider_quality_ranking() -> List[Dict[str, Any]]:
    """Return providers ranked by live Realism Quality Score (0-100%)."""
    ranked: List[Dict[str, Any]] = []
    for prov, st in _PROVIDER_STATS.items():
        tot = max(1, int(st.get("total", 0)))
        score = round((int(st.get("clean", 0)) / tot) * 100.0, 1)
        ranked.append(
            {
                "provider": prov,
                "score_pct": score,
                "total": int(st.get("total", 0)),
                "slips": int(st.get("slips", 0)),
                "last_slip": st.get("last_slip", ""),
            }
        )
    ranked.sort(key=lambda r: (r["score_pct"], r["total"]), reverse=True)
    return ranked


# ==============================================================================
# 4. AUTONOMOUS SELF-HEALING HYGIENE CYCLE & INCIDENT LEDGER
# ==============================================================================
_HEAL_LEDGER: Deque[Dict[str, Any]] = deque(maxlen=25)
_LAST_HEAL_SUMMARY: Dict[str, Any] = {
    "last_run_ist": "never",
    "runs": 0,
    "total_bad_replies_purged": 0,
    "total_stale_entries_pruned": 0,
    "sqlite_status": "unknown",
}


def run_autonomous_self_heal_cycle() -> Dict[str, Any]:
    """
    Execute a safe, non-destructive self-healing maintenance cycle:
    1. SQLite PRAGMA quick_check + WAL checkpoint (TRUNCATE).
    2. Purge low-score / toxic learned replies from self-learning & RAM cache.
    3. Prune expired per-user sleep cooldowns, owner takeover timers, bot DM sigs,
       and stale (>6h) rolling #DM_CHAT edit states to keep RAM tight 24/7.
    """
    now = time.time()
    ist_stamp = datetime.now(_IST_TZ).strftime("%Y-%m-%d %H:%M:%S IST")
    sqlite_status = "ok"
    purged_bad = 0
    pruned_stale = 0

    # 1. SQLite health + WAL checkpoint (thread-safe)
    try:
        from nexichat.database.cold_store import run_sqlite_health_pragma

        sqlite_status = run_sqlite_health_pragma("quick_check", checkpoint=True)
    except Exception as e:
        sqlite_status = f"error: {e}"

    # 2. Purge bad/toxic learned replies
    try:
        from nexichat.ai.self_learning import purge_bad_learned_replies

        purged_bad += int(purge_bad_learned_replies(min_score=-2) or 0)
    except Exception:
        pass

    try:
        from nexichat.database import chatbot as db_cb

        toxic_re = _SELF_HEAL_TOXIC_RE
        cache = getattr(db_cb, "_replies_cache", None)
        if isinstance(cache, list) and cache:
            before = len(cache)
            cache[:] = [
                r
                for r in cache
                if not (
                    toxic_re.search(str(r.get("word") or ""))
                    or toxic_re.search(str(r.get("content") or ""))
                )
            ]
            purged_bad += max(0, before - len(cache))
    except Exception:
        pass

    # 3. Prune expired cooldowns, takeover timers, bot sigs, and stale >6h #DM_CHAT edit states
    try:
        from nexichat.ai.engine import _USER_GOODNIGHT_COOLDOWN

        expired_gn = [k for k, ts in list(_USER_GOODNIGHT_COOLDOWN.items()) if ts <= now]
        for k in expired_gn:
            _USER_GOODNIGHT_COOLDOWN.pop(k, None)
        pruned_stale += len(expired_gn)
    except Exception:
        pass

    try:
        from nexichat.ai.human_realism import _BOT_SENT_SIGS, _OWNER_TAKEOVER_UNTIL

        expired_to = [k for k, ts in list(_OWNER_TAKEOVER_UNTIL.items()) if ts <= now]
        for k in expired_to:
            _OWNER_TAKEOVER_UNTIL.pop(k, None)
        pruned_stale += len(expired_to)

        empty_sig_keys = []
        for k, buf in list(_BOT_SENT_SIGS.items()):
            fresh = [(s, ts) for s, ts in buf if (now - ts) <= 120.0]
            pruned_stale += max(0, len(buf) - len(fresh))
            if fresh:
                buf[:] = fresh
            else:
                empty_sig_keys.append(k)
        for k in empty_sig_keys:
            _BOT_SENT_SIGS.pop(k, None)
    except Exception:
        pass

    try:
        from nexichat.database.telegram_db import _USER_DM_EDIT_STATE

        stale_dm = [
            k
            for k, st in list(_USER_DM_EDIT_STATE.items())
            if (now - float(st.get("ts", 0.0))) >= 21600.0
        ]
        for k in stale_dm:
            _USER_DM_EDIT_STATE.pop(k, None)
        pruned_stale += len(stale_dm)
    except Exception:
        pass

    _LAST_HEAL_SUMMARY["last_run_ist"] = ist_stamp
    _LAST_HEAL_SUMMARY["runs"] = int(_LAST_HEAL_SUMMARY["runs"]) + 1
    _LAST_HEAL_SUMMARY["total_bad_replies_purged"] = int(_LAST_HEAL_SUMMARY["total_bad_replies_purged"]) + purged_bad
    _LAST_HEAL_SUMMARY["total_stale_entries_pruned"] = int(_LAST_HEAL_SUMMARY["total_stale_entries_pruned"]) + pruned_stale
    _LAST_HEAL_SUMMARY["sqlite_status"] = sqlite_status

    recovered_provs = auto_recover_degraded_providers(now_ts=now)
    healed_convs = auto_heal_stuck_conversations()
    pruned_lessons = prune_stale_evolution_lessons(now_ts=now)
    pruned_ub = 0
    try:
        from nexichat.healing.userbot_evolution import prune_expired_userbot_evolution_state
        pruned_ub = prune_expired_userbot_evolution_state(now_ts=now)
    except Exception:
        pass
    pruned_off = 0
    try:
        from nexichat.ai.offline_evolution import run_offline_brain_self_heal
        _off_res = run_offline_brain_self_heal(now_ts=now)
        pruned_off = int(_off_res.get("purged_bad", 0)) + int(_off_res.get("deduped", 0)) + int(_off_res.get("pruned_stale", 0))
    except Exception:
        pass
    pruned_fleet = 0
    try:
        from nexichat.healing.clone_brain import clone_brain
        _fl_res = clone_brain.run_fleet_autonomous_self_heal(now_ts=now)
        pruned_fleet = int(_fl_res.get("pruned_ghosts", 0)) + int(_fl_res.get("recovered_cooldowns", 0))
    except Exception:
        pass
    pruned_bc = 0
    try:
        from nexichat.healing.broadcast_evolution import run_broadcast_self_heal
        _bc_res = run_broadcast_self_heal(now_ts=now)
        pruned_bc = int(_bc_res.get("quarantines_cleared", 0))
    except Exception:
        pass
    pruned_gm = 0
    try:
        from nexichat.ai.games_evolution import run_games_self_heal
        _gm_res = run_games_self_heal(now_ts=now)
        pruned_gm = int(_gm_res.get("cleared_cooldowns", 0)) + int(_gm_res.get("pruned_chat_caches", 0))
    except Exception:
        pass
    pruned_stale += healed_convs + pruned_lessons + pruned_ub + pruned_off + pruned_fleet + pruned_bc + pruned_gm
    entry = {
        "ts_ist": ist_stamp,
        "sqlite": sqlite_status,
        "purged_bad": purged_bad,
        "pruned_stale": pruned_stale,
        "recovered_providers": recovered_provs,
        "healed_stuck_convs": healed_convs,
    }
    _HEAL_LEDGER.append(entry)
    return entry


def get_self_evolution_report() -> Dict[str, Any]:
    """Return a consolidated snapshot for /evolve dashboard & tests."""
    return {
        "auto_mode": _EVOLUTION_AUTO_MODE,
        "total_corrections_learned": _TOTAL_CORRECTIONS_LEARNED,
        "users_with_lessons": len(_USER_LESSONS),
        "global_auto_rules": dict(_GLOBAL_AUTO_RULES),
        "users_with_dna": len(_USER_DNA),
        "provider_ranking": get_provider_quality_ranking(),
        "heal_summary": dict(_LAST_HEAL_SUMMARY),
        "total_winning_learned": _TOTAL_WINNING_LEARNED,
        "total_auto_repairs": _TOTAL_AUTO_REPAIRS,
        "demoted_providers": list(_DEMOTED_PROVIDERS.keys()),
        "total_auto_recoveries": _TOTAL_AUTO_RECOVERIES,
        "generation": get_evolution_generation(),
        "health_grade": compute_system_health_grade(),
        "trending_interests": get_trending_user_interests(top_k=4),
        "emergency_heals": _EMERGENCY_HEALS_TRIGGERED,
        "recent_heals": list(_HEAL_LEDGER)[-5:],
    }


# ==============================================================================
# 5. AUTO SELF-LEARNING: POSITIVE-ENGAGEMENT WINNING PHRASE DISTILLER
# ==============================================================================
_POSITIVE_ENGAGEMENT_RE = re.compile(
    r"\b(?:haha+|hehe+|lol|sachi+|sachii+|wah+|waah+|mast|badiya|aww+|nice|cute|sweet|"
    r"same\s+here|bilkul\s+sahi|maza\s+aa\s+gaya|good\s+one|shi\s+bola|sahi\s+bola)\b|😂|❤️|😍|🥰|🔥",
    re.IGNORECASE,
)
_UNSAFE_WIN_RE = re.compile(
    r"\b(?:tameez|block\s+kar|bakwas|gandi|gaali|ai\s+assistant|chatbot|matchmaker)\b",
    re.IGNORECASE,
)
_WINNING_PHRASES_LEARNED: Deque[Dict[str, Any]] = deque(maxlen=100)
_TOTAL_WINNING_LEARNED = 0


def auto_learn_winning_reply(
    user_id: Optional[int],
    prev_user_trigger: str,
    prev_bot_reply: str,
    current_user_reaction: str,
    *,
    bot_id: Optional[Any] = None,
) -> bool:
    """
    AUTO Self-Learning: When a user reacts warmly/positively to Anshika's previous reply,
    automatically score & save that clean exchange as a verified winning Hinglish pattern.
    """
    global _TOTAL_WINNING_LEARNED
    if not _EVOLUTION_AUTO_MODE:
        return False
    react = (current_user_reaction or "").strip()
    bot_r = (prev_bot_reply or "").strip()
    trig = (prev_user_trigger or "").strip()
    if not react or not bot_r or not trig:
        return False
    if not _POSITIVE_ENGAGEMENT_RE.search(react):
        return False
    words = bot_r.split()
    if len(words) < 2 or len(words) > 16 or _UNSAFE_WIN_RE.search(bot_r):
        return False

    _TOTAL_WINNING_LEARNED += 1
    _scope_bid = str(bot_id) if bot_id is not None and str(bot_id).strip() not in ("", "0") else "main"
    _WINNING_PHRASES_LEARNED.append(
        {
            "user_id": int(user_id or 0),
            "bot_id": _scope_bid,
            "trigger": trig[:80],
            "reply": bot_r[:120],
            "ts": time.time(),
        }
    )
    try:
        from nexichat.ai.self_learning import learn_from_verified_exchange

        learn_from_verified_exchange(trig, bot_r, bot_id=bot_id)
    except Exception:
        pass
    return True


# ==============================================================================
# 6. AUTO SELF-HEALING: PROVIDER AUTO-DEMOTION & AUTO-RECOVERY CIRCUIT
# ==============================================================================
_DEMOTED_PROVIDERS: Dict[str, float] = {}
_TOTAL_AUTO_DEMOTIONS = 0
_TOTAL_AUTO_RECOVERIES = 0


def evaluate_provider_auto_demotion(
    provider: str,
    *,
    min_samples: int = 5,
    min_score_pct: float = 55.0,
    cooldown_sec: float = 900.0,
    now_ts: Optional[float] = None,
) -> bool:
    """Automatically demote a slipping AI provider for cooldown_sec if quality drops below threshold."""
    global _TOTAL_AUTO_DEMOTIONS
    if not _EVOLUTION_AUTO_MODE:
        return False
    prov = (provider or "").strip().lower()
    st = _PROVIDER_STATS.get(prov)
    if not st or int(st.get("total", 0)) < min_samples:
        return False
    score_pct = (int(st.get("clean", 0)) / max(1, int(st.get("total", 1)))) * 100.0
    if score_pct < min_score_pct:
        now = float(now_ts if now_ts is not None else time.time())
        if prov not in _DEMOTED_PROVIDERS or _DEMOTED_PROVIDERS[prov] <= now:
            _TOTAL_AUTO_DEMOTIONS += 1
        _DEMOTED_PROVIDERS[prov] = now + max(60.0, float(cooldown_sec))
        return True
    return False


def is_provider_auto_demoted(provider: str, *, now_ts: Optional[float] = None) -> bool:
    prov = (provider or "").strip().lower()
    until = _DEMOTED_PROVIDERS.get(prov, 0.0)
    if not until:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    if until > now:
        return True
    auto_recover_degraded_providers(now_ts=now)
    return False


def auto_recover_degraded_providers(*, now_ts: Optional[float] = None) -> List[str]:
    """Automatically restore demoted AI providers whose cooldown has expired."""
    global _TOTAL_AUTO_RECOVERIES
    now = float(now_ts if now_ts is not None else time.time())
    recovered: List[str] = []
    for prov, until in list(_DEMOTED_PROVIDERS.items()):
        if until <= now:
            _DEMOTED_PROVIDERS.pop(prov, None)
            # Soft-reset provider counters so it gets a clean fresh evaluation window
            if prov in _PROVIDER_STATS:
                _PROVIDER_STATS[prov] = {"total": 0, "clean": 0, "slips": 0, "last_slip": ""}
            recovered.append(prov)
            _TOTAL_AUTO_RECOVERIES += 1
    return recovered


# ==============================================================================
# 7. AUTO SELF-IMPROVEMENT: PRE-FLIGHT REPLY AUTO-REPAIR
# ==============================================================================
_TOTAL_AUTO_REPAIRS = 0
_CUTOFF_FIXES = (
    (re.compile(r"(?i)^sorry\s+yaar,?\s+main\s+matchmaker\s*$"), "sorry yaar, main matchmaker nhi hu"),
    (re.compile(r"(?i)^main\s+matchmaker\s*$"), "main matchmaker nhi hu yaar"),
)


def auto_self_improve_reply(reply: str, user_text: str = "") -> str:
    """
    AUTO pre-flight reply polish (runs when AUTO mode is ON):
    1. Completes known cut-off fragments (e.g. 'sorry yaar, main matchmaker').
    2. Strips robotic curly quotes around casual movie/song names ('Barfi' -> Barfi).
    3. Trims double-question interrogation into a single natural question on casual turns.
    """
    global _TOTAL_AUTO_REPAIRS
    if not reply or not _EVOLUTION_AUTO_MODE:
        return reply
    original = reply
    t = reply.strip()

    # 1. Fix known dangling cut-off endings
    for rx, fixed in _CUTOFF_FIXES:
        if rx.match(t):
            t = fixed
            break

    # 2. Strip curly single quotes (‘...’) while preserving straight double quotes/titles (T3-17 / Gate 45)
    t = re.sub(r"[\u2018\u2019]", "", t)
    # 3. Collapse double-question interrogation ONLY when user did NOT ask multiple questions (T3-17 / Gate 45)
    user_q_count = (user_text or "").count("?")
    if t.count("?") >= 2 and "||" not in t and len(t.split()) <= 20 and user_q_count < 2:
        first_q = t.split("?", 1)[0].strip()
        if len(first_q.split()) >= 2:
            t = first_q + "?"

    if t != original.strip():
        _TOTAL_AUTO_REPAIRS += 1
    return t


# ==============================================================================
# 8. AUTO SELF-HEALING: STUCK CONVERSATION AUTO-COMPACTOR
# ==============================================================================
def auto_heal_stuck_conversations() -> int:
    """Detect & compact in-RAM user_context buffers stuck in repetitive filler loops."""
    healed = 0
    try:
        from nexichat.database import chatbot as db_cb

        ctx_map = getattr(db_cb, "_conversation_context", None)
        if not isinstance(ctx_map, dict):
            return 0
        for key, turns in list(ctx_map.items()):
            if not isinstance(turns, list) or len(turns) < 6:
                continue
            bot_tail = [str(t.get("text") or "").strip().lower() for t in turns[-6:] if t.get("role") != "user"]
            if len(bot_tail) >= 3 and len(set(bot_tail[-3:])) == 1 and bot_tail[-1]:
                # Compact duplicate tail while keeping earlier context intact
                ctx_map[key] = turns[:-2]
                healed += 1
    except Exception:
        pass
    return healed


async def auto_evolution_background_loop(interval_seconds: int = 1800) -> None:
    """Autonomous 30-min self-healing & self-evolution background loop (runs when AUTO mode is ON)."""
    import asyncio

    try:
        await asyncio.wait_for(asyncio.to_thread(load_evolution_state), timeout=15.0)
    except Exception:
        pass
    while True:
        try:
            await asyncio.sleep(max(60, int(interval_seconds)))
            if is_evolution_auto_mode():
                await asyncio.wait_for(asyncio.to_thread(run_autonomous_self_heal_cycle), timeout=30.0)
        except asyncio.CancelledError:
            break
        except Exception:
            pass


# ==============================================================================
# 9. AUTO SELF-EVOLVE v3: GENERATION ENGINE, LIVE PROMPT PATCH, TRENDING PULSE,
#    ANOMALY SPIKE AUTO-HEAL & HEALTH GRADE
# ==============================================================================
_TRENDING_INTEREST_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("cricket/ipl", re.compile(r"\b(?:cricket|ipl|kohli|rohit|dhoni|rcb|csk|mi|match)\b", re.IGNORECASE)),
    ("anime", re.compile(r"\b(?:anime|naruto|one\s*piece|jjk|aot|manga|goku)\b", re.IGNORECASE)),
    ("bollywood/music", re.compile(r"\b(?:arijit|diljit|srk|bollywood|gaana|song|playlist|qawwali|gazal)\b", re.IGNORECASE)),
    ("gaming", re.compile(r"\b(?:bgmi|pubg|valorant|freefire|gta|gaming|esports)\b", re.IGNORECASE)),
    ("jee/neet/college", re.compile(r"\b(?:jee|neet|btech|engineering|boards|12th|college|exam)\b", re.IGNORECASE)),
    ("food/chai", re.compile(r"\b(?:biryani|momos|maggi|khichri|chai|coffee|pizza|tikki|soup)\b", re.IGNORECASE)),
    ("movies/marvel", re.compile(r"\b(?:marvel|avengers|endgame|doomsday|netflix|movie|web\s*series)\b", re.IGNORECASE)),
    ("coding/tech", re.compile(r"\b(?:python|coding|github|bot|developer|ai|server)\b", re.IGNORECASE)),
)
_TRENDING_COUNTS: Dict[str, int] = BoundedDict(max_size=128)
_ANOMALY_WINDOW: Dict[str, Deque[float]] = BoundedDict(max_size=200)
_EMERGENCY_HEALS_TRIGGERED = 0


def auto_evolve_user_slang_and_topics(user_text: str) -> List[str]:
    """AUTO Self-Learning: Track live trending Hinglish interests across real user chats."""
    if not user_text or not _EVOLUTION_AUTO_MODE:
        return []
    hits: List[str] = []
    for label, rx in _TRENDING_INTEREST_PATTERNS:
        if rx.search(user_text):
            _TRENDING_COUNTS[label] = int(_TRENDING_COUNTS.get(label, 0)) + 1
            hits.append(label)
    return hits


def get_trending_user_interests(top_k: int = 4) -> List[str]:
    ranked = sorted(_TRENDING_COUNTS.items(), key=lambda kv: kv[1], reverse=True)
    return [k for k, v in ranked[:top_k] if v > 0]


def get_evolution_generation() -> int:
    """Compute live Evolution Generation (Gen 1..Gen 10) from real self-learning & healing milestones."""
    xp = (
        _TOTAL_CORRECTIONS_LEARNED * 3
        + _TOTAL_WINNING_LEARNED * 2
        + _TOTAL_AUTO_REPAIRS * 1
        + int(_LAST_HEAL_SUMMARY.get("runs", 0)) * 2
        + len(_GLOBAL_AUTO_RULES) * 5
    )
    if xp >= 120:
        return 5
    if xp >= 60:
        return 4
    if xp >= 25:
        return 3
    if xp >= 8:
        return 2
    return 1


def record_runtime_anomaly(
    kind: str,
    *,
    spike_threshold: int = 4,
    window_sec: float = 600.0,
    now_ts: Optional[float] = None,
) -> bool:
    """
    AUTO Self-Healing Anomaly Spike Detector:
    Records runtime error/slip spikes in a 10-minute sliding window.
    If hits >= spike_threshold and AUTO mode is ON, automatically triggers an emergency self-heal cycle!
    Returns True if an emergency self-heal was triggered.
    """
    global _EMERGENCY_HEALS_TRIGGERED
    k = (kind or "runtime_error").strip().lower()[:32]
    now = float(now_ts if now_ts is not None else time.time())
    dq = _ANOMALY_WINDOW.setdefault(k, deque(maxlen=25))
    dq.append(now)
    while dq and (now - dq[0]) > window_sec:
        dq.popleft()
    if _EVOLUTION_AUTO_MODE and len(dq) >= spike_threshold:
        dq.clear()
        _EMERGENCY_HEALS_TRIGGERED += 1
        run_autonomous_self_heal_cycle()
        return True
    return False


def compute_system_health_grade() -> str:
    """Compute live self-healing Health Grade (A+, A, B, C) from SQLite, provider quality & anomalies."""
    sqlite_ok = str(_LAST_HEAL_SUMMARY.get("sqlite_status", "ok")).lower() in ("ok", "unknown")
    if not sqlite_ok:
        return "C"
    now = time.time()
    recent_anomalies = sum(
        sum(1 for ts in dq if (now - ts) <= 600.0)
        for dq in _ANOMALY_WINDOW.values()
    )
    demoted_cnt = sum(1 for ts in _DEMOTED_PROVIDERS.values() if ts > now)
    if recent_anomalies >= 3 or demoted_cnt >= 2:
        return "B"
    if recent_anomalies >= 1 or demoted_cnt == 1:
        return "A"
    return "A+"


def build_auto_evolved_prompt_patch(user_id: Optional[int] = None, *, bot_id: Optional[Any] = None) -> str:
    """
    AUTO Self-Evolve: Dynamically synthesize a compact behavioral directive patch for the LLM
    using verified winning Hinglish exemplars + trending user pulse + active evolution generation.
    """
    if not _EVOLUTION_AUTO_MODE:
        return ""
    parts: List[str] = []
    _req_bid = str(bot_id) if bot_id is not None and str(bot_id).strip() not in ("", "0") else "main"
    wins = [w for w in _WINNING_PHRASES_LEARNED if w.get("bot_id", "main") == _req_bid][-3:]
    if wins:
        samples = "; ".join(f"'{w['reply'][:55]}'" for w in wins if w.get("reply"))
        if samples:
            parts.append(f"Verified natural Hinglish tone exemplars: {samples}")
    trending = get_trending_user_interests(top_k=3)
    if trending:
        parts.append("Trending user topics: " + ", ".join(trending))
    if not parts:
        return ""
    gen = get_evolution_generation()
    return f"[Auto-Evolved Style Patch (Gen {gen}): " + " | ".join(parts) + "]"


def prune_stale_evolution_lessons(*, max_age_sec: float = 1209600.0, now_ts: Optional[float] = None) -> int:
    """AUTO Self-Evolve Decay: Prune per-user lessons older than 14 days so prompts stay fresh."""
    now = float(now_ts if now_ts is not None else time.time())
    pruned = 0
    for uid in list(_USER_LESSONS.keys()):
        items = _USER_LESSONS.get(uid) or []
        fresh = [it for it in items if (now - float(it.get("ts", 0.0))) < max_age_sec]
        pruned += max(0, len(items) - len(fresh))
        if fresh:
            _USER_LESSONS[uid] = fresh
        else:
            _USER_LESSONS.pop(uid, None)
    return pruned
