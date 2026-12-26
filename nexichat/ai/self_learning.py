"""Autonomous Self-Learning & Self-Improvement Engine for VIP Reaction & AI Chatbot.

Capabilities:
1. Real-Time Implicit Feedback Learning: scores prior bot replies (+2 positive / -3 negative)
   based on natural user reactions and updates SQLite cold_replies automatically.
2. Verified Live-AI Auto-Learning: distills clean, non-personal, high-quality live AI replies
   into SQLite cold_replies so offline/auto mode improves continuously every day.
3. Per-User Self-Improvement Calibration: tracks what length, clarity, and tone works best
   for each user and injects live calibration hints before the next reply.
4. Autonomous Self-Curation Maintenance: purges negatively scored, robotic, or toxic learned
   replies from SQLite cold_replies & promotes verified patterns.
"""

import logging
import re
import time
from typing import Any, Dict, List, Optional, Tuple

from nexichat.utils.cache_utils import BoundedDict
from nexichat.ai.persona_analyzer import check_reply_quality
from nexichat.healing.watchdog import register_bounded_cache

LOGGER = logging.getLogger("nexichat.self_learning")

_USER_LEARN_PROFILE: Dict[Any, Dict[str, Any]] = register_bounded_cache(BoundedDict(max_size=2000))
_LAST_SERVED_EXCHANGE: Dict[Any, Dict[str, Any]] = register_bounded_cache(BoundedDict(max_size=2000))

_LEARNING_STATS: Dict[str, int] = {
    "learned_pairs": 0,
    "positive_signals": 0,
    "negative_signals": 0,
    "purged_bad_replies": 0,
    "maintenance_runs": 0,
}

_RE_POSITIVE_SIGNAL = re.compile(
    r"\b(haha+|hehe+|hihi+|lol+|lmao|sahi\s+bola|sahi\s+hai|bilkul\s+sahi|accha+|acha+|nice|cute|sweet|"
    r"mast|badiya|badhiya|amazing|perfect|thank\s*you|thanks|thx|shukriya|true+|relatable|maza\s+aaya|"
    r"smart|wah+|waah+|loved\s+it|sahi\s+baat)\b",
    re.IGNORECASE,
)
_RE_NEGATIVE_SIGNAL = re.compile(
    r"\b(kya\s+bol\s+rah[ei]|samajh\s+nhi|samajh\s+nahi|galat\s+hai|galat\s+bola|wrong|nonsense|bakwas|"
    r"repeat\s+mat|baar\s+baar\s+ek\s+hi|same\s+reply|bot\s+hai\s+kya|ai\s+hai\s+kya|fake\s+hai|"
    r"pagal\s+ho\s+gayi|kuch\s+bhi\s+bol|boring|chup\s+kar|sense\s+nhi|off\s+topic)\b",
    re.IGNORECASE,
)
_RE_TOO_LONG_SIGNAL = re.compile(
    r"\b(itna\s+lamba|bahut\s+lamba|short\s+me\s+bolo|chhota\s+likho|essay\s+mat|paragraph\s+mat|too\s+long)\b",
    re.IGNORECASE,
)
_RE_TOO_SHORT_SIGNAL = re.compile(
    r"\b(detail\s+me\s+batao|thoda\s+aur\s+batao|explain\s+karo|poora\s+batao|pura\s+batao|dry\s+reply)\b",
    re.IGNORECASE,
)
_RE_PRIVATE_OR_PERSONAL = re.compile(
    r"(\b\d{6,}\b|@\w+|https?://|\b(otp|password|token|address|ghar\s+ka\s+pata|phone\s+number|mobile\s+number|mera\s+naam)\b)",
    re.IGNORECASE,
)


def _sl_key(user_id: Any, bot_id: Optional[Any] = None) -> Any:
    if bot_id in (None, "", 0, "0", "main"):
        return user_id
    return (str(bot_id), user_id)


def _get_user_profile(user_id: Any, *, bot_id: Optional[Any] = None) -> Dict[str, Any]:
    k = _sl_key(user_id, bot_id)
    prof = _USER_LEARN_PROFILE.get(k)
    if prof is None:
        loaded = None
        if isinstance(user_id, int) and user_id > 0:
            try:
                from nexichat.database.cold_store import load_user_learning_profile
                loaded = load_user_learning_profile(user_id, bot_id=bot_id)
            except Exception:
                loaded = None
        prof = loaded or {
            "pos_count": 0,
            "neg_count": 0,
            "prefer_length": "auto",  # 'short' | 'medium' | 'auto'
            "preferred_tone": "auto",  # 'playful' | 'calm' | 'auto'
            "last_issue": "",
            "issue_until": 0.0,
            "updated_at": time.time(),
        }
        _USER_LEARN_PROFILE[k] = prof
    return prof


def _persist_user_profile(user_id: Any, prof: Dict[str, Any], *, bot_id: Optional[Any] = None) -> None:
    if isinstance(user_id, int) and user_id > 0:
        try:
            from nexichat.database.cold_store import save_user_learning_profile
            save_user_learning_profile(user_id, prof, bot_id=bot_id)
        except Exception:
            pass


def clear_user_self_learning(user_id: Any, *, bot_id: Optional[Any] = None) -> int:
    """Clear RAM self-learning profile & served exchange for a user (bot-scoped when bot_id given) (9r2(f))."""
    removed = 0
    if bot_id is None:
        for d in (_USER_LEARN_PROFILE, _LAST_SERVED_EXCHANGE):
            for k in list(d.keys()):
                if k == user_id or (isinstance(k, tuple) and len(k) == 2 and k[1] == user_id):
                    d.pop(k, None)
                    removed += 1
    else:
        k = _sl_key(user_id, bot_id)
        for d in (_USER_LEARN_PROFILE, _LAST_SERVED_EXCHANGE):
            if d.pop(k, None) is not None:
                removed += 1
    return removed


def _bump_metric(key: str, delta: int = 1) -> None:
    if key in _LEARNING_STATS:
        _LEARNING_STATS[key] += int(delta)
    try:
        from nexichat.database.cold_store import incr_learning_metric
        incr_learning_metric(key, int(delta))
    except Exception:
        pass


def record_served_exchange(user_id: Any, user_trigger: str, bot_reply: str, *, bot_id: Optional[Any] = None) -> None:
    """Remember the last (trigger -> reply) sent to a user so the next turn can score it (bot-scoped)."""
    if not user_id or not user_trigger or not bot_reply:
        return
    _LAST_SERVED_EXCHANGE[_sl_key(user_id, bot_id)] = {
        "trigger": str(user_trigger).strip()[:160],
        "reply": str(bot_reply).strip()[:240],
        "ts": time.time(),
    }


def evaluate_user_reaction_feedback(
    user_id: Any,
    current_user_text: str,
    *,
    now_ts: Optional[float] = None,
    bot_id: Optional[Any] = None,
) -> Dict[str, Any]:
    """Infer positive/negative/style feedback from the user's follow-up message and update DB scores (bot-scoped)."""
    now = time.time() if now_ts is None else float(now_ts)
    if not user_id or not isinstance(current_user_text, str) or not current_user_text.strip():
        return {"signal": "neutral", "delta": 0}

    text = current_user_text.strip()
    skey = _sl_key(user_id, bot_id)
    prof = _get_user_profile(user_id, bot_id=bot_id)
    prev = _LAST_SERVED_EXCHANGE.get(skey)
    signal = "neutral"
    delta = 0

    if _RE_TOO_LONG_SIGNAL.search(text):
        prof["prefer_length"] = "short"
        prof["last_issue"] = "keep_replies_short_and_crisp"
        prof["issue_until"] = now + 3600.0
        signal = "negative_length"
        delta = -1
    elif _RE_TOO_SHORT_SIGNAL.search(text):
        prof["prefer_length"] = "medium"
        prof["last_issue"] = "give_more_detail_and_warmth"
        prof["issue_until"] = now + 3600.0
        signal = "style_more_detail"
    elif _RE_NEGATIVE_SIGNAL.search(text):
        prof["neg_count"] = int(prof.get("neg_count", 0)) + 1
        prof["last_issue"] = "stay_strictly_on_topic_no_repetition"
        prof["issue_until"] = now + 1800.0
        _bump_metric("negative_signals", 1)
        signal = "negative"
        delta = -3
    elif _RE_POSITIVE_SIGNAL.search(text):
        prof["pos_count"] = int(prof.get("pos_count", 0)) + 1
        if re.search(r"\b(haha+|hehe+|lol+|lmao|maza)\b", text, re.IGNORECASE):
            prof["preferred_tone"] = "playful"
        _bump_metric("positive_signals", 1)
        signal = "positive"
        delta = 2

    prof["updated_at"] = now
    if signal != "neutral":
        _persist_user_profile(user_id, prof, bot_id=bot_id)

    if delta != 0 and prev and (now - float(prev.get("ts") or 0.0)) <= 900.0:
        # N3-27: Pop served exchange after scoring so repeated follow-ups don't re-score the same reply
        _LAST_SERVED_EXCHANGE.pop(skey, None)
        try:
            from nexichat.database.cold_store import update_cold_reply_score
            update_cold_reply_score(prev["trigger"], prev["reply"], delta)
        except Exception:
            pass

    cmem = update_contact_relationship_and_topics(user_id, text, bot_id=bot_id)
    return {"signal": signal, "delta": delta, "profile": dict(prof), "contact_memory": cmem}


def get_self_improvement_hints(user_id: Any, *, now_ts: Optional[float] = None, bot_id: Optional[Any] = None) -> str:
    """Build a compact self-improvement calibration directive tailored to this user's feedback history (bot-scoped)."""
    if not user_id:
        return ""
    prof = _get_user_profile(user_id, bot_id=bot_id)
    if not prof:
        return ""
    now = time.time() if now_ts is None else float(now_ts)
    hints: List[str] = []
    if prof.get("prefer_length") == "short":
        hints.append("User prefers crisp short replies (under 14 words)")
    elif prof.get("prefer_length") == "medium":
        hints.append("User appreciates slightly detailed warm replies (15-28 words)")
    if prof.get("preferred_tone") == "playful":
        hints.append("User enjoys light playful banter")
    if prof.get("last_issue") and now < float(prof.get("issue_until") or 0.0):
        hints.append(f"Self-correction active: {prof['last_issue'].replace('_', ' ')}")
    try:
        uid_i = int(user_id)
        from nexichat.database.cold_store import load_contact_memory
        cm = load_contact_memory(uid_i, bot_id=(bot_id or 0))
        if cm.get("stage") and cm["stage"] != "new":
            hints.append(f"Bond stage={cm['stage']}")
        if cm.get("topics"):
            hints.append("Likes=" + "/".join(cm["topics"][:3]))
        if cm.get("script_pref") and cm["script_pref"] != "hinglish":
            hints.append(f"Script={cm['script_pref']}")
        if cm.get("emoji_pref") == "none":
            hints.append("Keep emojis minimal")
        elif cm.get("emoji_pref") == "expressive":
            hints.append("Match warm expressive emojis")
        ev_age = now - float(cm.get("last_event_ts") or 0.0)
        if cm.get("last_event") and 0 <= ev_age <= 172800.0:
            hints.append(f"Recent life event={cm['last_event']} (care naturally if relevant)")
    except Exception:
        pass
    if not hints:
        return ""
    return "[Self-Improvement Calibration: " + "; ".join(hints) + ".]"


def learn_from_verified_exchange(
    user_trigger: str,
    bot_reply: str,
    *,
    user_name: str = "",
    recent_bot_replies: Optional[List[str]] = None,
    bot_id: Optional[Any] = None,
) -> bool:
    """Auto-learn clean, non-personal, high-quality live AI replies into SQLite cold_replies (main-scoped; 9r4(f))."""
    if bot_id not in (None, "", 0, "0", "main"):
        return False
    if not isinstance(user_trigger, str) or not isinstance(bot_reply, str):
        return False
    trig = " ".join(user_trigger.strip().split())
    rep = " ".join(bot_reply.strip().split())
    if len(trig) < 3 or len(trig) > 85 or len(trig.split()) > 10:
        return False
    if len(rep) < 4 or len(rep) > 180 or len(rep.split()) > 28:
        return False
    if _RE_PRIVATE_OR_PERSONAL.search(trig) or _RE_PRIVATE_OR_PERSONAL.search(rep):
        return False
    if user_name and len(user_name.strip()) >= 3 and user_name.strip().lower() in rep.lower():
        return False

    q = check_reply_quality(rep, recent_bot_replies=recent_bot_replies or [])
    if not q.get("ok"):
        return False

    try:
        from nexichat.database.cold_store import upsert_cold_reply
        word_norm = re.sub(r"[^\w\s]", " ", trig.lower())
        word_norm = " ".join(word_norm.split())
        if not word_norm:
            return False
        upsert_cold_reply(
            word=trig.lower(),
            word_norm=word_norm,
            content=rep,
            source="self_learned_ai",
            priority=2,
            score=1,
        )
        _bump_metric("learned_pairs", 1)
        return True
    except Exception as ex:
        LOGGER.debug("[Self-Learning] upsert_cold_reply error: %s", ex)
        return False


def purge_bad_learned_replies(*, min_score: int = -2) -> int:
    """Autonomous self-curation: remove negatively-scored or robotic-leak replies from SQLite cold_replies."""
    removed = 0
    try:
        from nexichat.database import cold_store as cs
        with cs._lock:
            conn = cs._connect()
            cur = conn.execute("DELETE FROM cold_replies WHERE score <= ?", (int(min_score),))
            removed += max(0, int(cur.rowcount or 0))
            rows = conn.execute(
                "SELECT word, content FROM cold_replies WHERE source IN ('self_learned_ai', 'group', 'auto') LIMIT 500"
            ).fetchall()
            bad_pairs = []
            for w, c in rows:
                chk = check_reply_quality(str(c or ""))
                if not chk.get("ok") and chk.get("reason") in ("robotic_ai_leak", "empty_or_too_short"):
                    bad_pairs.append((w, c))
            for w, c in bad_pairs:
                conn.execute("DELETE FROM cold_replies WHERE word=? AND content=?", (w, c))
                removed += 1
            if removed > 0:
                conn.commit()
    except Exception as ex:
        LOGGER.debug("[Self-Learning] purge_bad_learned_replies notice: %s", ex)
    if removed > 0:
        _bump_metric("purged_bad_replies", removed)
    return removed


def run_self_learning_maintenance() -> Dict[str, Any]:
    """Periodic autonomous self-learning & self-improvement curation cycle (SQLite persisted)."""
    _bump_metric("maintenance_runs", 1)
    purged = purge_bad_learned_replies(min_score=-2)
    promoted = 0
    try:
        from nexichat.database.cold_store import promote_verified_quarantine_replies
        res = promote_verified_quarantine_replies(
            min_hits=2,
            quality_checker=lambda txt: bool(check_reply_quality(txt).get("ok")),
        )
        promoted = int(res.get("promoted", 0) or 0)
        if promoted > 0:
            _bump_metric("promoted_quarantine", promoted)
    except Exception:
        pass
    return {
        "purged_bad_replies": purged,
        "promoted_quarantine": promoted,
        "stats": get_self_learning_status(),
    }


def get_self_learning_status() -> Dict[str, Any]:
    """Live + SQLite-persisted telemetry snapshot for /storage and health dashboards."""
    db_metrics: Dict[str, int] = {}
    try:
        from nexichat.database.cold_store import get_all_learning_metrics
        db_metrics = get_all_learning_metrics()
    except Exception:
        db_metrics = {}
    return {
        "learned_pairs": max(_LEARNING_STATS["learned_pairs"], db_metrics.get("learned_pairs", 0)),
        "positive_signals": max(_LEARNING_STATS["positive_signals"], db_metrics.get("positive_signals", 0)),
        "negative_signals": max(_LEARNING_STATS["negative_signals"], db_metrics.get("negative_signals", 0)),
        "purged_bad_replies": max(_LEARNING_STATS["purged_bad_replies"], db_metrics.get("purged_bad_replies", 0)),
        "promoted_quarantine": db_metrics.get("promoted_quarantine", 0),
        "maintenance_runs": max(_LEARNING_STATS["maintenance_runs"], db_metrics.get("maintenance_runs", 0)),
        "tracked_users": len(_USER_LEARN_PROFILE),
    }


def learn_from_owner_manual_reply(
    user_trigger: str,
    owner_reply: str,
    *,
    user_name: str = "",
) -> bool:
    """
    Userbot Self-Improvement from Owner's Manual Replies:
    When the owner manually replies in a Telegram or Instagram DM, learn clean non-personal
    (trigger -> owner_reply) pairs with elevated priority so the userbot naturally adapts to
    the owner's real Hinglish style.
    """
    if not isinstance(user_trigger, str) or not isinstance(owner_reply, str):
        return False
    trig = " ".join(user_trigger.strip().split())
    rep = " ".join(owner_reply.strip().split())
    if len(trig) < 3 or len(trig) > 85 or len(trig.split()) > 12:
        return False
    if len(rep) < 3 or len(rep) > 180 or len(rep.split()) > 28:
        return False
    if _RE_PRIVATE_OR_PERSONAL.search(trig) or _RE_PRIVATE_OR_PERSONAL.search(rep):
        return False
    if user_name and len(user_name.strip()) >= 3 and user_name.strip().lower() in rep.lower():
        return False
    try:
        from nexichat.ai.safety_guards import _HARASSMENT_OR_RUDE_RE, _MONEY_SOLICIT_RE, _STRANGER_PERSONAL_LEAK_RE
        from nexichat.database.hibiscus_lexicon import is_quality_db_reply
        if _MONEY_SOLICIT_RE.search(trig) or _MONEY_SOLICIT_RE.search(rep):
            return False
        if _STRANGER_PERSONAL_LEAK_RE.search(rep) or _HARASSMENT_OR_RUDE_RE.search(rep):
            return False
        if not is_quality_db_reply(trig, rep, "text", require_girl_persona=True):
            return False
    except Exception:
        pass
    q = check_reply_quality(rep, recent_bot_replies=[])
    if not q.get("ok"):
        return False
    try:
        from nexichat.database.cold_store import upsert_cold_reply
        word_norm = re.sub(r"[^\w\s]", " ", trig.lower())
        word_norm = " ".join(word_norm.split())
        if not word_norm:
            return False
        upsert_cold_reply(
            word=trig.lower(),
            word_norm=word_norm,
            content=rep,
            source="owner_manual_style",
            priority=3,
        )
        _bump_metric("owner_style_learned", 1)
        _bump_metric("learned_pairs", 1)
        return True
    except Exception:
        return False

_TOPIC_PATTERNS = {
    "music": re.compile(r"\b(song|songs|gaana|gaane|music|spotify|playlist|singer|arijit)\b", re.I),
    "movies": re.compile(r"\b(movie|movies|film|netflix|web\s*series|anime|episode|show)\b", re.I),
    "college": re.compile(r"\b(college|exam|exams|assignment|class|notes|padhai|study|university)\b", re.I),
    "coding": re.compile(r"\b(code|coding|python|github|bot|server|bug|deploy|app|programming)\b", re.I),
    "food": re.compile(r"\b(chai|coffee|pizza|momos|biryani|maggi|khana|dinner|lunch|breakfast)\b", re.I),
    "gaming": re.compile(r"\b(game|gaming|bgmi|pubg|valorant|minecraft|free\s*fire|gta)\b", re.I),
    "cricket": re.compile(r"\b(cricket|ipl|match|kohli|rohit|dhoni|wicket|sixer)\b", re.I),
    "travel": re.compile(r"\b(trip|travel|pahad|mountains|goa|manali|shimla|ghoomne|train|flight)\b", re.I),
    "gym": re.compile(r"\b(gym|workout|fitness|running|diet|protein|exercise)\b", re.I),
}


_EVENT_PATTERNS = [
    ("exam", re.compile(r"\b(exam|paper|test|viva|result)\b", re.I)),
    ("interview", re.compile(r"\b(interview|placement|job\s+offer|joining)\b", re.I)),
    ("health", re.compile(r"\b(fever|bukhar|bimar|doctor|hospital|headache|sir\s+dard|tabiyat)\b", re.I)),
    ("trip", re.compile(r"\b(trip|travel|train|flight|manali|goa|shimla|vacation)\b", re.I)),
    ("birthday", re.compile(r"\b(birthday|bday|janamdin)\b", re.I)),
]
_RE_DEVANAGARI = re.compile(r"[\u0900-\u097F]")
_RE_HINGLISH_MARKERS = re.compile(r"\b(hai|nahi|nhi|kya|tum|aap|ap|mera|meri|kar|raha|rahi|hoon|hu|yaar|bhai|accha|thik|theek)\b", re.I)
_RE_EMOJI_CHAR = re.compile(r"[\U0001F300-\U0001FAFF\u2600-\u27BF]")


def detect_script_and_emoji_pref(text: str) -> Tuple[str, str]:
    """Detect user's preferred script (hindi/hinglish/english) & emoji density (none/light/expressive)."""
    if not isinstance(text, str) or not text.strip():
        return ("hinglish", "light")
    dev_n = len(_RE_DEVANAGARI.findall(text))
    if dev_n >= 4:
        script = "hindi"
    elif _RE_HINGLISH_MARKERS.search(text):
        script = "hinglish"
    else:
        script = "english" if len(text.split()) >= 4 else "hinglish"
    em_n = len(_RE_EMOJI_CHAR.findall(text))
    emoji_pref = "expressive" if em_n >= 2 else ("light" if em_n == 1 else "none")
    return (script, emoji_pref)


def update_contact_relationship_and_topics(user_id: Any, user_text: str, *, bot_id: Optional[Any] = None) -> Dict[str, Any]:
    """Evolve per-contact bond stage, recurring topics, script/emoji preference & life-event follow-up."""
    if not user_id or not isinstance(user_text, str) or not user_text.strip():
        return {"stage": "new", "topics": [], "msg_count": 0, "script_pref": "hinglish", "emoji_pref": "light", "last_event": ""}
    try:
        uid = int(user_id)
    except (TypeError, ValueError):
        return {"stage": "new", "topics": [], "msg_count": 0, "script_pref": "hinglish", "emoji_pref": "light", "last_event": ""}
    try:
        from nexichat.database.cold_store import load_contact_memory, save_contact_memory
        mem = load_contact_memory(uid, bot_id=(bot_id or 0))
        cnt = int(mem.get("msg_count", 0)) + 1
        topics = list(mem.get("topics") or [])
        for tname, pat in _TOPIC_PATTERNS.items():
            if pat.search(user_text) and tname not in topics:
                topics.insert(0, tname)
        topics = topics[:6]

        script_pref, emoji_pref = detect_script_and_emoji_pref(user_text)
        last_event = str(mem.get("last_event") or "")
        last_event_ts = float(mem.get("last_event_ts") or 0.0)
        for ev_name, ev_pat in _EVENT_PATTERNS:
            if ev_pat.search(user_text):
                last_event = ev_name
                last_event_ts = time.time()
                break

        prof = _get_user_profile(uid, bot_id=bot_id) or {}
        pos = int(prof.get("pos_count", 0))
        neg = int(prof.get("neg_count", 0))
        if cnt >= 40 and pos >= neg:
            stage = "bestie"
        elif cnt >= 15 and pos >= neg:
            stage = "close"
        elif cnt >= 4:
            stage = "friendly"
        else:
            stage = "new"
        save_contact_memory(
            uid, cnt, stage, topics,
            script_pref=script_pref, emoji_pref=emoji_pref,
            last_event=last_event, last_event_ts=last_event_ts,
            bot_id=(bot_id or 0),
        )
        return {
            "stage": stage, "topics": topics, "msg_count": cnt,
            "script_pref": script_pref, "emoji_pref": emoji_pref, "last_event": last_event,
        }
    except Exception:
        return {"stage": "new", "topics": [], "msg_count": 0, "script_pref": "hinglish", "emoji_pref": "light", "last_event": ""}


def self_critique_and_improve_reply(
    candidate: str,
    *,
    user_id: Any = None,
    recent_bot_replies: Optional[List[str]] = None,
    bot_id: Optional[Any] = None,
) -> Dict[str, Any]:
    """
    Pre-send Self-Improvement Critique & Auto-Correction Gate for Userbots:
    - Blocks AI/robotic leaks or repetitive replies (needs_regen=True)
    - Auto-trims overly long drafts cleanly when this user prefers crisp short replies
    - Tracks live self_corrections_applied metric in SQLite
    """
    if not isinstance(candidate, str) or not candidate.strip():
        return {"ok": False, "reply": "", "corrected": False, "needs_regen": True, "reason": "empty"}
    clean = " ".join(candidate.strip().split())
    q = check_reply_quality(clean, recent_bot_replies=recent_bot_replies or [])
    if not q.get("ok"):
        _bump_metric("self_corrections_applied", 1)
        return {"ok": False, "reply": clean, "corrected": False, "needs_regen": True, "reason": q.get("reason", "quality_fail")}

    corrected = False
    prof = _get_user_profile(user_id, bot_id=bot_id) if user_id else None
    if prof and prof.get("prefer_length") == "short" and len(clean.split()) > 24:
        # Cleanly shorten to the first 1-2 natural sentences without cutting mid-word
        parts = re.split(r"(?<=[.!?।])\s+", clean)
        shortened = parts[0] if parts and len(parts[0].split()) >= 4 else " ".join(clean.split()[:18])
        if shortened != clean:
            clean = shortened.strip()
            corrected = True
            _bump_metric("self_corrections_applied", 1)

    return {"ok": True, "reply": clean, "corrected": corrected, "needs_regen": False, "reason": "ok"}
