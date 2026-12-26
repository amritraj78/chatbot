"""
Userbot-Specific Telegram AUTO Self-Improvement, Self-Learning, Self-Healing & Self-Evolve Engine.

Built specifically for Telegram ID Clones (Userbots):
1. AUTO Owner Style DNA Cloner: Learns the account owner's real Hinglish phrasing, word length,
   emoji appetite, and signature expressions from manual DM replies (never muting the userbot).
2. AUTO FloodWait & Anti-Ban Adaptive Pacer: Automatically scales human pacing multiplier upward
   (1.0x -> 1.4x -> 1.8x, NEVER below 1.0x) on FloodWait spikes and auto-heals back to 1.0x after clean operation.
3. AUTO Dead/Blocked Peer Quarantine: Auto-quarantines peers returning USER_IS_BLOCKED /
   INPUT_USER_DEACTIVATED / PEER_ID_INVALID for 24h so the userbot never spams dead peers.
4. AUTO Contact Closeness Evolution: Promotes contacts automatically when the owner manually chats
   with them or after multi-turn clean exchanges (stranger -> known -> close_contact -> inner_circle).
"""

from __future__ import annotations

from nexichat.utils.cache_utils import BoundedDict
import re
import time
from collections import Counter
from typing import Any, Dict, Optional, Tuple

_UB_AUTO_MODE = True
_OWNER_STYLE_DNA: Dict[Any, Dict[str, Any]] = BoundedDict(max_size=500)
_UB_PACE_STATE: Dict[Any, Dict[str, Any]] = BoundedDict(max_size=500)
_UB_PEER_QUARANTINE: Dict[Tuple[Any, int], Dict[str, Any]] = BoundedDict(max_size=1000)
_UB_CONTACT_TIERS: Dict[Tuple[Any, int], Dict[str, Any]] = BoundedDict(max_size=1000)

_EMOJI_RE = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")
_SIGNATURE_STOPWORDS = {
    "hai", "ho", "hu", "me", "mein", "ko", "ki", "ka", "ke", "se", "pe", "par",
    "to", "toh", "the", "and", "is", "are", "you", "i", "a", "an", "of", "in",
    "for", "it", "my", "na", "ne", "bhi", "kya", "nhi", "nahi",
}
_DEAD_PEER_ERR_RE = re.compile(
    r"(?:USER_IS_BLOCKED|INPUT_USER_DEACTIVATED|PEER_ID_INVALID|USER_DEACTIVATED|CHAT_WRITE_FORBIDDEN)",
    re.IGNORECASE,
)


_UB_STATE_LOADED = False


def _ensure_ub_loaded() -> None:
    global _UB_STATE_LOADED, _UB_AUTO_MODE
    if _UB_STATE_LOADED:
        return
    try:
        from nexichat.database.cold_store import load_evolution_meta
        saved = load_evolution_meta("userbot_evolution_state")
        if isinstance(saved, dict):
            if "ub_auto_mode" in saved:
                _UB_AUTO_MODE = bool(saved["ub_auto_mode"])
            styles = saved.get("owner_styles")
            if isinstance(styles, dict):
                for bid_str, st in styles.items():
                    if not isinstance(st, dict):
                        continue
                    try:
                        bid_key: Any = int(bid_str)
                    except (TypeError, ValueError):
                        bid_key = bid_str
                    if bid_key not in _OWNER_STYLE_DNA:
                        top_w = st.get("top_words") if isinstance(st.get("top_words"), list) else []
                        _OWNER_STYLE_DNA[bid_key] = {
                            "samples": int(st.get("samples", 0) or 0),
                            "avg_words": float(st.get("avg_words", 5.0) or 5.0),
                            "emoji_msgs": int(st.get("emoji_msgs", 0) or 0),
                            "lowercase_msgs": int(st.get("lowercase_msgs", 0) or 0),
                            "word_counts": Counter({str(w): 2 for w in top_w if w}),
                        }
        _UB_STATE_LOADED = True
    except Exception:
        pass


def is_userbot_auto_evolve_enabled() -> bool:
    _ensure_ub_loaded()
    return bool(_UB_AUTO_MODE)


def set_userbot_auto_evolve(enabled: bool) -> bool:
    global _UB_AUTO_MODE
    _ensure_ub_loaded()
    _UB_AUTO_MODE = bool(enabled)
    _persist_userbot_evolution()
    return _UB_AUTO_MODE


def _persist_userbot_evolution() -> None:
    """Persist lightweight userbot AUTO mode & owner style summaries in SQLite cold_evolution_meta."""
    try:
        from nexichat.database.cold_store import save_evolution_meta

        style_export = {}
        for bid, st in list(_OWNER_STYLE_DNA.items())[:16]:
            style_export[str(bid)] = {
                "samples": int(st.get("samples", 0)),
                "avg_words": float(st.get("avg_words", 5.0)),
                "emoji_msgs": int(st.get("emoji_msgs", 0)),
                "lowercase_msgs": int(st.get("lowercase_msgs", 0)),
                "top_words": [w for w, _ in Counter(st.get("word_counts") or {}).most_common(6)],
            }
        payload = {
            "ub_auto_mode": _UB_AUTO_MODE,
            "owner_styles": style_export,
            "updated_at": time.time(),
        }
        save_evolution_meta("userbot_evolution_state", payload)
    except Exception:
        pass


# ==============================================================================
# 1. USERBOT AUTO SELF-LEARNING: OWNER STYLE DNA CLONER
# ==============================================================================
def learn_owner_dm_style_dna(bot_id: Any, owner_text: str, *, peer_user_id: Optional[int] = None) -> Dict[str, Any]:
    """Learn the account owner's real Hinglish texting DNA from manual outgoing DM replies."""
    if not _UB_AUTO_MODE or not owner_text:
        return {}
    txt = owner_text.strip()
    words = [w for w in txt.split() if w]
    if not words or len(words) > 40:
        return {}

    key = bot_id or "userbot"
    st = _OWNER_STYLE_DNA.setdefault(
        key,
        {
            "samples": 0,
            "avg_words": 5.0,
            "emoji_msgs": 0,
            "lowercase_msgs": 0,
            "word_counts": {},
        },
    )
    n = int(st["samples"])
    st["samples"] = n + 1
    st["avg_words"] = round((float(st["avg_words"]) * min(n, 20) + len(words)) / (min(n, 20) + 1), 2)
    if _EMOJI_RE.search(txt):
        st["emoji_msgs"] += 1
    if txt == txt.lower():
        st["lowercase_msgs"] += 1

    wc: Dict[str, int] = st["word_counts"]
    for tok in re.findall(r"[a-zA-Z]{3,14}", txt.lower()):
        if tok not in _SIGNATURE_STOPWORDS:
            wc[tok] = int(wc.get(tok, 0)) + 1
    if len(wc) > 120:
        # Keep top 80 signature words
        top_items = dict(Counter(wc).most_common(80))
        st["word_counts"] = top_items

    if peer_user_id:
        auto_evolve_userbot_contact_tier(key, int(peer_user_id), owner_replied=True)

    if st["samples"] % 5 == 0:
        _persist_userbot_evolution()
    return st


def format_owner_style_mirror_hint(bot_id: Any) -> str:
    """Build a compact 1-line Owner Style Mirror directive once >= 3 manual owner replies are observed."""
    if not _UB_AUTO_MODE:
        return ""
    st = _OWNER_STYLE_DNA.get(bot_id or "userbot")
    if not st or int(st.get("samples", 0)) < 3:
        return ""
    avg_w = float(st.get("avg_words", 5.0))
    len_hint = "very short (2-6 words)" if avg_w <= 5.0 else "natural casual (5-12 words)"
    lower_ratio = int(st.get("lowercase_msgs", 0)) / max(1, int(st.get("samples", 1)))
    case_hint = "relaxed lowercase" if lower_ratio >= 0.5 else "normal casing"
    top_words = [w for w, c in Counter(st.get("word_counts") or {}).most_common(4) if c >= 2]
    sig_str = f", natural words like {', '.join(top_words)}" if top_words else ""
    return f"[Userbot Owner Style Mirror (AUTO): Keep replies {len_hint}, {case_hint}{sig_str}.]"


# ==============================================================================
# 2. USERBOT AUTO SELF-HEALING: FLOODWAIT ADAPTIVE PACER (NEVER REDUCES TIMING)
# ==============================================================================
def record_userbot_floodwait(
    bot_id: Any,
    wait_seconds: float,
    *,
    now_ts: Optional[float] = None,
) -> float:
    """Increase adaptive pacing multiplier (1.0x -> up to 2.2x) on FloodWait to protect Telegram ID."""
    now = float(now_ts if now_ts is not None else time.time())
    key = bot_id or "userbot"
    st = _UB_PACE_STATE.setdefault(
        key,
        {"multiplier": 1.0, "flood_hits": 0, "last_flood_ts": 0.0},
    )
    st["flood_hits"] = int(st["flood_hits"]) + 1
    st["last_flood_ts"] = now
    bump = 0.4 if float(wait_seconds or 0) >= 20.0 else 0.25
    st["multiplier"] = round(min(2.2, max(1.0, float(st["multiplier"]) + bump)), 2)
    return float(st["multiplier"])


def get_userbot_adaptive_pace_multiplier(
    bot_id: Any,
    *,
    now_ts: Optional[float] = None,
) -> float:
    """Return current userbot human-pacing multiplier (>= 1.0x), auto-healing toward 1.0x after 30m clean."""
    key = bot_id or "userbot"
    st = _UB_PACE_STATE.get(key)
    if not st:
        return 1.0
    now = float(now_ts if now_ts is not None else time.time())
    mult = float(st.get("multiplier", 1.0))
    last_ts = float(st.get("last_flood_ts", 0.0))
    if mult > 1.0 and (now - last_ts) >= 1800.0:
        # Auto-heal multiplier down smoothly toward 1.0x (0.25 per 30m of clean operation)
        steps = int((now - last_ts) // 1800.0)
        mult = round(max(1.0, mult - (0.25 * steps)), 2)
        st["multiplier"] = mult
        st["last_flood_ts"] = now if mult <= 1.0 else (last_ts + (steps * 1800.0))
    return max(1.0, mult)


# ==============================================================================
# 3. USERBOT AUTO SELF-HEALING: DEAD / BLOCKED PEER QUARANTINE
# ==============================================================================
def record_userbot_peer_error(
    bot_id: Any,
    peer_user_id: int,
    error_text: str,
    *,
    quarantine_sec: float = 86400.0,
    now_ts: Optional[float] = None,
) -> bool:
    """Auto-quarantine dead/blocked DM peers for 24h so the userbot never spams failed sends."""
    if not peer_user_id or not _UB_AUTO_MODE:
        return False
    if not _DEAD_PEER_ERR_RE.search(str(error_text or "")):
        return False
    now = float(now_ts if now_ts is not None else time.time())
    key = (bot_id or "userbot", int(peer_user_id))
    _UB_PEER_QUARANTINE[key] = {
        "until": now + max(300.0, float(quarantine_sec)),
        "reason": str(error_text)[:60],
    }
    if len(_UB_PEER_QUARANTINE) > 512:
        try:
            _UB_PEER_QUARANTINE.pop(next(iter(_UB_PEER_QUARANTINE)), None)
        except Exception:
            pass
    return True


def is_userbot_peer_quarantined(
    bot_id: Any,
    peer_user_id: int,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    if not peer_user_id:
        return False
    key = (bot_id or "userbot", int(peer_user_id))
    entry = _UB_PEER_QUARANTINE.get(key)
    if not entry:
        return False
    now = float(now_ts if now_ts is not None else time.time())
    if float(entry.get("until", 0.0)) > now:
        return True
    _UB_PEER_QUARANTINE.pop(key, None)
    return False


def clear_userbot_peer_quarantine(bot_id: Any, peer_user_id: int) -> None:
    if not peer_user_id:
        return
    _UB_PEER_QUARANTINE.pop((bot_id or "userbot", int(peer_user_id)), None)


# ==============================================================================
# 4. USERBOT AUTO SELF-EVOLVE: CONTACT CLOSENESS TIERING
# ==============================================================================
def auto_evolve_userbot_contact_tier(
    bot_id: Any,
    peer_user_id: int,
    *,
    owner_replied: bool = False,
) -> str:
    """Automatically evolve contact trust tier on the userbot (stranger -> known -> close_contact -> inner_circle)."""
    if not peer_user_id:
        return "stranger"
    key = (bot_id or "userbot", int(peer_user_id))
    if len(_UB_CONTACT_TIERS) >= 512 and key not in _UB_CONTACT_TIERS:
        try:
            _UB_CONTACT_TIERS.pop(next(iter(_UB_CONTACT_TIERS)), None)
        except Exception:
            pass
    st = _UB_CONTACT_TIERS.setdefault(
        key,
        {"turns": 0, "owner_replies": 0, "tier": "stranger"},
    )

    if owner_replied:
        st["owner_replies"] = int(st["owner_replies"]) + 1
    else:
        st["turns"] = int(st["turns"]) + 1

    o_cnt = int(st["owner_replies"])
    t_cnt = int(st["turns"])
    if o_cnt >= 3 or (o_cnt >= 1 and t_cnt >= 15):
        tier = "inner_circle"
    elif o_cnt >= 1 or t_cnt >= 10:
        tier = "close_contact"
    elif t_cnt >= 3:
        tier = "known"
    else:
        tier = "stranger"
    st["tier"] = tier
    return tier


def get_userbot_contact_tier(bot_id: Any, peer_user_id: int) -> str:
    st = _UB_CONTACT_TIERS.get((bot_id or "userbot", int(peer_user_id)))
    return str(st.get("tier", "stranger")) if st else "stranger"


def prune_expired_userbot_evolution_state(*, now_ts: Optional[float] = None) -> int:
    """Prune expired peer quarantines & heal FloodWait pacer during autonomous self-heal."""
    now = float(now_ts if now_ts is not None else time.time())
    pruned = 0
    for k, entry in list(_UB_PEER_QUARANTINE.items()):
        if float(entry.get("until", 0.0)) <= now:
            _UB_PEER_QUARANTINE.pop(k, None)
            pruned += 1
    for bid in list(_UB_PACE_STATE.keys()):
        get_userbot_adaptive_pace_multiplier(bid, now_ts=now)
    return pruned


def format_userbot_evolve_report(bot_id: Any, *, notice: str = "") -> str:
    """Clean text-only report for /ubevolve (100% userbot-safe, zero inline buttons)."""
    key = bot_id or "userbot"
    st = _OWNER_STYLE_DNA.get(key) or {}
    samples = int(st.get("samples", 0))
    top_words = [w for w, _ in Counter(st.get("word_counts") or {}).most_common(4)]
    pace = get_userbot_adaptive_pace_multiplier(key)
    flood_hits = int((_UB_PACE_STATE.get(key) or {}).get("flood_hits", 0))

    now = time.time()
    q_cnt = sum(1 for (b, _), v in _UB_PEER_QUARANTINE.items() if b == key and float(v.get("until", 0.0)) > now)
    tiers = Counter(v.get("tier", "stranger") for (b, _), v in _UB_CONTACT_TIERS.items() if b == key)

    try:
        from nexichat.ai.userbot_humanizer import get_userbot_humanizer_stats
        h_st = get_userbot_humanizer_stats()
    except Exception:
        h_st = {}
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        "🤖 **Userbot AUTO Self-Evolution & Safety Report**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ **Userbot AUTO Mode:** `{'AUTO (ON)' if _UB_AUTO_MODE else 'MANUAL (OFF)'}`\n"
        f"✍️ **Owner Style DNA:** `{samples}` manual samples | Top words: `{', '.join(top_words) if top_words else 'learning...'}`\n"
        f"⏱️ **Adaptive Anti-Ban Pace:** `{pace}x` (FloodWaits healed: `{flood_hits}`)\n"
        f"🚫 **Auto-Quarantined Dead/Blocked Peers:** `{q_cnt}`\n"
        f"✨ **DM Humanizer:** `Slang={h_st.get('slang_normalized', 0)}` • `Lists={h_st.get('lists_flattened', 0)}` • `Walls={h_st.get('walls_condensed', 0)}` • `Cliches={h_st.get('cliches_diversified', 0)}` • `Hooks={h_st.get('playful_hooks', 0)}` • `Dups={h_st.get('duplicates_rewritten', 0)}` • `Cooled={h_st.get('angry_loops_cooled', 0)}` • `ReadSync={h_st.get('read_sync_healed', 0)}`\n"
        f"🤝 **Evolved Contacts:** `inner_circle={tiers.get('inner_circle', 0)}` • `close={tiers.get('close_contact', 0)}` • `known={tiers.get('known', 0)}`"
        f"{note_line}"
    )
