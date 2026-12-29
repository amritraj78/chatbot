"""Shared STOP + FORGET intent detector, persistent per-user cooldown store, and live gate.

Single source of truth used by both main bot (`nexichat/modules/chat/chatbot.py`),
clone/userbot (`nexichat/mplugin/chat/chatbot.py`), `nexichat/ai/chat_flow.py`,
and `nexichat/ai/engine.py` (LIVE-FORGET-STOP-1).
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import threading
import time
from typing import Any, Dict, Optional, Tuple

logger = logging.getLogger("nexichat.ai.stop_forget_guard")

# Default quiet cooldown duration (4 hours), configurable via STOP_COOLDOWN_SECONDS
DEFAULT_STOP_COOLDOWN_SECONDS = 4 * 3600

_COOLDOWN_LOCK = threading.RLock()
from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

def _prune_expired_cooldowns() -> int:
    now = time.time()
    removed = 0
    with _COOLDOWN_LOCK:
        expired = [k for k, v in list(_COOLDOWN_CACHE.items()) if float(v[0]) <= now]
        for k in expired:
            _COOLDOWN_CACHE.pop(k, None)
            removed += 1
    return removed


def _prune_expired_pending_confirms() -> int:
    now = time.time()
    removed = 0
    with _COOLDOWN_LOCK:
        expired = [k for k, v in list(_PENDING_CONFIRM_CACHE.items()) if float(v.get("expires_at", 0.0)) <= now]
        for k in expired:
            _PENDING_CONFIRM_CACHE.pop(k, None)
            removed += 1
    return removed


_COOLDOWN_CACHE: BoundedDict = register_bounded_cache(
    BoundedDict(max_size=4096),
    "stop_cooldown_cache",
    trim_exempt=True,
    expired_pruner=_prune_expired_cooldowns,
)
_PENDING_CONFIRM_CACHE: BoundedDict = register_bounded_cache(
    BoundedDict(max_size=4096),
    "stop_pending_confirm_cache",
    trim_exempt=True,
    expired_pruner=_prune_expired_pending_confirms,
)
_PENDING_CONFIRM_TTL_S = 600.0
_TABLE_ENSURED_CONN_ID: int = 0

# --- Negative / non-command patterns stripped before STOP matching ---
_KOI_BAAT_NAHI_RE = re.compile(
    r"(?:\bkoi\s+baat\s+(?:nahi|nahin|nhi|naa?)\b|(?<![\u0900-\u097F])कोई\s+बात\s+(?:नहीं|नही)(?![\u0900-\u097F]))",
    re.IGNORECASE,
)
_BAAT_NAHI_BANI_RE = re.compile(
    r"\bbaat\s+(?:nahi|nahin|nhi)\s+(?:bani|banti|hui|huyi|ho\s+payi|ho\s+paayi|chali)\b",
    re.IGNORECASE,
)
_THIRD_PERSON_STOP_RE = re.compile(
    r"(?:\b(?:usse|ussey|unse|unsey|uske\s+saath|unke\s+saath|us\s+se|un\s+se)\s+(?:ab\s+)?(?:or\s+|aur\s+)?baat\s+(?:nahi|nahin|nhi|mat)\s+(?:karna|karni|krna|krni|karo|kro)\b"
    r"|(?<![\u0900-\u097F])(?:उससे|उनसे|उसके\s+साथ|उनके\s+साथ)\s+(?:अब\s+)?(?:और\s+)?बात\s+(?:नहीं|नही|मत)\s+(?:करनी|करना|करो)(?![\u0900-\u097F]))",
    re.IGNORECASE,
)
_NEG_FORGET_RE = re.compile(
    r"(?:\b(?:mat|nahi|nahin|nhi|naa?)\s+bh(?:oo|u)l\s+ja(?:o|na)?\b"
    r"|\b(?:don'?t|dont|do\s+not|never)\s+forget\b"
    r"|(?<![\u0900-\u097F])(?:मत|नहीं|नही)\s+भूल\s+जा(?:ओ|ना)?(?![\u0900-\u097F]))",
    re.IGNORECASE,
)
_THIRD_PERSON_FORGET_RE = re.compile(
    r"(?:\b(?:usko|use|usse|unhe|unhein|unse|us\s+ko|ex\s+ko)\s+bh(?:oo|u)l\s+ja(?:o|na)?\b"
    r"|(?<![\u0900-\u097F])(?:उसको|उसे|उनको|उन्हें)\s+भूल\s+जा(?:ओ|ना)?(?![\u0900-\u097F]))",
    re.IGNORECASE,
)

# --- STOP intent patterns (Hinglish + Devanagari + English) ---
_STOP_PATTERNS: Tuple[re.Pattern[str], ...] = (
    # Hinglish: "baat nahi karna", "baat nhi karna hai tum sai", "or baat nahi karni", etc.
    re.compile(
        r"\b(?:ab\s+)?(?:or\s+|aur\s+)?baat\s+(?:nahi|nahin|nhi|naa?)\s+"
        r"(?:karna|karni|krna|krni|karunga|karungi|krunga|krungi)\b",
        re.IGNORECASE,
    ),
    # Hinglish: "baat mat karo", "mujhse baat mat karo", "ab baat mat kar"
    re.compile(
        r"\bbaat\s+mat\s+(?:karo|kro|kar|kr|karna|karni)\b",
        re.IGNORECASE,
    ),
    # Hinglish: "tumse baat nahi / mat ...", "tum sai baat nhi ..."
    re.compile(
        r"\b(?:tum\s*s(?:e|ai)|tujh\s*se|aap\s*se|mujh\s*se)\s+(?:ab\s+)?(?:or\s+|aur\s+)?baat\s+"
        r"(?:nahi|nahin|nhi|mat)\b",
        re.IGNORECASE,
    ),
    # Hinglish: "chup ho jao", "chup karo", "chup raho"
    re.compile(
        r"\bchup\s+(?:ho\s*jao?|hojao?|karo|kro|raho|rho|reh|baitho)\b",
        re.IGNORECASE,
    ),
    # Hinglish: "reply mat karo", "jawab mat do", "msg mat karo"
    re.compile(
        r"\b(?:reply|msg|message|text)\s+mat\s+(?:karo|kro|kar|bhejo|do)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:jawab|jawaab)\s+mat\s+(?:do|dena|de)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bmujhe\s+(?:akela|akeli|akele)\s+(?:chhod|chod|chhor)\s+do\b",
        re.IGNORECASE,
    ),
    # Hinglish: "baat band karo/kar/kr"
    re.compile(
        r"\bbaat\s+band\s+(?:karo|kro|kar|kr|karna|karni)\b",
        re.IGNORECASE,
    ),
    # English: "leave me alone", "stop talking", "dont/do not talk to me", "don't/do not reply/message/text"
    re.compile(
        r"\b(?:leave\s+me\s+alone|stop\s+talking(?:\s+to\s+me)?|stop\s+chatting|"
        r"(?:don'?t|dont|do\s+not)\s+talk(?:\s+to\s+me)?|"
        r"(?:don'?t|dont|do\s+not)\s+reply(?:\s+to\s+me)?|"
        r"(?:don'?t|dont|do\s+not)\s+(?:text|message|msg)\s+me|"
        r"stop\s+(?:replying|texting\s+me|messaging\s+me)|shut\s+up)\b",
        re.IGNORECASE,
    ),
    # Devanagari: "बात नहीं करनी", "बात मत करो", "चुप हो जाओ", "जवाब मत दो"
    re.compile(
        r"(?<![\u0900-\u097F])बात\s+(?:नहीं|नही|मत)\s+(?:करनी|करना|करो|करूँगा|करूँगी|करूंगा|करूंगी)(?![\u0900-\u097F])"
    ),
    re.compile(
        r"(?<![\u0900-\u097F])चुप\s+(?:हो\s*जाओ|हो\s*जा|करो|रहो)(?![\u0900-\u097F])"
    ),
    re.compile(
        r"(?<![\u0900-\u097F])(?:जवाब|रिप्लाई|मैसेज)\s+मत\s+(?:दो|देना|करो)(?![\u0900-\u097F])"
    ),
    re.compile(
        r"(?<![\u0900-\u097F])बात\s+बंद\s+(?:करो|कर)(?![\u0900-\u097F])"
    ),
    re.compile(
        r"(?<![\u0900-\u097F])मुझे\s+अकेला\s+छोड़\s+दो(?![\u0900-\u097F])"
    ),
)

# --- FORGET intent patterns (Hinglish + Devanagari + English) ---
_FORGET_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:(?:mujhe|sab(?:\s+kuch)?|sabhi\s+baatein?|meri\s+baatein?|purani\s+baatein?)\s+)?"
        r"bh(?:oo|u)l\s+ja(?:o|na)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:forget\s+(?:me|about\s+me|everything|our\s+chat|all\s+this)|"
        r"reset\s+chat|clear\s+context|clear\s+history)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![\u0900-\u097F])(?:(?:मुझे|सब(?:\s+कुछ)?|पुरानी\s+बातें)\s+)?भूल\s+जा(?:ओ|ना)?(?![\u0900-\u097F])"
    ),
)

# --- Explicit RESUME patterns (only clear opt-in to resume after stop cooldown) ---
_RESUME_PATTERNS: Tuple[re.Pattern[str], ...] = (
    re.compile(
        r"\b(?:baat\s+(?:karte|karenge|karo|shuru\s+karo|karna\s+hai|karni\s+hai)|"
        r"dobara\s+baat|wapas\s+baat|ab\s+baat\s+kar(?:o|te)?|"
        r"ab\s+reply\s+karo|resume\s+(?:chat|talking)|unmute)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:let'?s\s+talk(?:\s+again)?|talk\s+to\s+me(?:\s+again)?|"
        r"we\s+can\s+talk(?:\s+now|\s+again)?|you\s+can\s+reply(?:\s+now)?|"
        r"start\s+talking\s+again)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?<![\u0900-\u097F])(?:बात\s+(?:करते|करो|शुरू\s+करो)|दोबारा\s+बात|वापस\s+बात)(?![\u0900-\u097F])"
    ),
)

_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")

# --- F1: Majak / joke markers & pending confirmation patterns ---
_JOKE_MARKER_RE = re.compile(
    r"(?:😂|🤣|😜|😅|🙈|"
    r"\b(?:haha+|hehe+|hihi+|lol+|lmao+|rofl|jk|just\s+kidding|"
    r"majaa?k|mazaa?k|maza+k|"
    r"majaa?k\s+kar\s+(?:raha|rahi|rha|rhi)(?:\s+(?:tha|thi|hu|hun))?|"
    r"mazaa?k\s+kar\s+(?:raha|rahi|rha|rhi)(?:\s+(?:tha|thi|hu|hun))?)\b|"
    r"(?<![\u0900-\u097F])(?:मजाक|मज़ाक|हाहा|हीही)(?![\u0900-\u097F]))",
    re.IGNORECASE,
)
_MAJAK_CANCEL_RE = re.compile(
    r"(?:\b(?:nahi|nahin|nhi|no|nope|cancel|rehne\s+do|mat\s+karo|chhodo|"
    r"(?:bas\s+|sirf\s+)?(?:majaa?k|mazaa?k)\s+tha|"
    r"(?:majaa?k|mazaa?k)\s+kar\s+(?:raha|rahi|rha|rhi)(?:\s+(?:tha|thi|hu|hun))?|"
    r"bas\s+(?:majaa?k|mazaa?k)|sirf\s+(?:majaa?k|mazaa?k)|just\s+kidding|jk)\b|"
    r"(?<![\u0900-\u097F])(?:नहीं|नही|(?:मजाक|मज़ाक)\s+था|"
    r"(?:मजाक|मज़ाक)\s+कर\s+(?:रहा|रही)(?:\s+(?:था|थी|हूँ|हूं))?|"
    r"रहने\s+दो|मत\s+करो)(?![\u0900-\u097F]))",
    re.IGNORECASE,
)
_MAJAK_CONFIRM_FORGET_RE = re.compile(
    r"(?:"
    r"\b(?:(?:haan+|ha+|han|ji\s+haan+)(?:\s+(?:sach\s+mei?n?|pakka))?|"
    r"pakka(?:\s+sach\s+mei?n?)?|sach\s+mei?n?(?:\s+pakka)?)"
    r"[\s,!.]+(?:(?:ab|please|pls|plz)\s+)*"
    r"(?:(?:mujhe|sab(?:\s+kuch)?|sabhi\s+baatein?|meri\s+baatein?|purani\s+baatein?)\s+)?"
    r"bh(?:oo|u)l\s+ja(?:o|na)?\b"
    r"|\b(?:yes|yeah|yep|yup|confirm|seriously|really|for\s+real)"
    r"[\s,!.]+(?:i\s+mean\s+it[\s,!.]+)?(?:please\s+)?"
    r"(?:forget\s+(?:me|about\s+me|everything|our\s+chat|all\s+this)|"
    r"reset\s+chat|clear\s+(?:context|history|memory))\b"
    r"|(?<![\u0900-\u097F])(?:(?:हाँ|हां)(?:\s+(?:सच\s+में|पक्का))?|पक्का|सच\s+में)"
    r"[\s,।!.]+(?:(?:मुझे|सब(?:\s+कुछ)?|मेरी\s+बातें|पुरानी\s+बातें)\s+)?"
    r"भूल\s+जा(?:ओ|ना)?(?![\u0900-\u097F])"
    r")",
    re.IGNORECASE,
)
_MAJAK_CONFIRM_STOP_RE = re.compile(
    r"(?:"
    r"\b(?:(?:haan+|ha+|han|ji\s+haan+)(?:\s+(?:sach\s+mei?n?|pakka))?|"
    r"pakka(?:\s+sach\s+mei?n?)?|sach\s+mei?n?(?:\s+pakka)?)"
    r"[\s,!.]+(?:(?:ab|please|pls|plz)\s+)*"
    r"(?:(?:mujh\s*se|tum\s*s(?:e|ai))\s+)?"
    r"(?:baat\s+(?:band\s+(?:karo|kro|kar|kr|karna|karni)|mat\s+(?:karo|kro|kar|kr)|"
    r"nahi\s+(?:karna|karni|krna|krni))|"
    r"chup\s+(?:ho\s*jao?|hojao?|karo|kro|raho|rho)|"
    r"(?:reply|msg|message|text)\s+mat\s+(?:karo|kro|kar|bhejo|do)|"
    r"(?:jawab|jawaab)\s+mat\s+(?:do|dena|de)|"
    r"mujhe\s+(?:akela|akeli|akele)\s+(?:chhod|chod|chhor)\s+do)\b"
    r"|\b(?:yes|yeah|yep|yup|confirm|seriously|really|for\s+real)"
    r"[\s,!.]+(?:please\s+)?"
    r"(?:stop\s+(?:talking(?:\s+to\s+me)?|chatting|replying|texting\s+me|messaging\s+me)|"
    r"leave\s+me\s+alone|(?:don'?t|dont|do\s+not)\s+(?:talk|reply|text|message)(?:\s+to\s+me)?)\b"
    r"|(?<![\u0900-\u097F])(?:(?:हाँ|हां)(?:\s+(?:सच\s+में|पक्का))?|पक्का|सच\s+में)"
    r"[\s,।!.]+(?:अब\s+)?"
    r"(?:बात\s+(?:बंद\s+(?:करो|कर)|मत\s+करो|नहीं\s+(?:करनी|करना))|"
    r"चुप\s+(?:हो\s*जाओ|करो|रहो)|(?:जवाब|रिप्लाई|मैसेज)\s+मत\s+(?:दो|करो)|"
    r"मुझे\s+अकेला\s+छोड़\s+दो)(?![\u0900-\u097F])"
    r")",
    re.IGNORECASE,
)


_UNCERTAIN_OR_HALF_RE = re.compile(
    r"(?:"
    r"\?|"
    r"\.{2,}|…|"
    r"\b(?:shayad|shyd|maybe|perhaps|lagta\s+hai|agar\s+mai?n?|soch\s+raha|soch\s+rahi|kar\s+du\s+kya|kya\s+bolu)\b|"
    r"(?<![\u0900-\u097F])(?:शायद|अगर\s+मैं|लगता\s+है|सोच\s+(?:रहा|रही))(?![\u0900-\u097F])"
    r")",
    re.IGNORECASE,
)


def has_joke_marker(text: str) -> bool:
    return bool(_JOKE_MARKER_RE.search(str(text or "")))


def is_uncertain_or_half_stop_forget(text: str) -> bool:
    """Return True for questions, trailing ellipsis, or hypothetical/uncertain stop/forget phrases."""
    raw = str(text or "").strip()
    if not raw:
        return False
    return bool(_UNCERTAIN_OR_HALF_RE.search(raw))


def is_majak_cancel_reply(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return False
    if not _JOKE_MARKER_RE.search(raw) and _MAJAK_CONFIRM_STOP_RE.search(raw):
        return False
    return bool(_MAJAK_CANCEL_RE.search(raw))


def is_majak_confirm_reply(
    text: str,
    *,
    want_forget: bool = True,
    want_stop: bool = False,
) -> bool:
    """Require an explicit full-intent confirmation phrase (never bare haan/ha/yes/pakka/ok)."""
    raw = str(text or "").strip()
    if not raw or _JOKE_MARKER_RE.search(raw):
        return False
    if _NEG_FORGET_RE.search(raw) or _THIRD_PERSON_FORGET_RE.search(raw) or _THIRD_PERSON_STOP_RE.search(raw):
        return False
    if want_stop and _MAJAK_CONFIRM_STOP_RE.search(raw):
        return True
    if _MAJAK_CANCEL_RE.search(raw):
        return False
    if want_forget and _MAJAK_CONFIRM_FORGET_RE.search(raw):
        return True
    return False


def set_pending_stop_forget_confirm(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    *,
    want_stop: bool,
    want_forget: bool,
    ttl_s: float = _PENDING_CONFIRM_TTL_S,
    now_ts: Optional[float] = None,
) -> None:
    key = (_norm_bot_id(bot_id), _norm_id(chat_id), _norm_id(user_id))
    now = float(now_ts if now_ts is not None else time.time())
    with _COOLDOWN_LOCK:
        if len(_PENDING_CONFIRM_CACHE) >= 4096:
            expired = [k for k, v in list(_PENDING_CONFIRM_CACHE.items()) if float(v.get("expires_at", 0.0)) <= now]
            for k in expired:
                _PENDING_CONFIRM_CACHE.pop(k, None)
            while len(_PENDING_CONFIRM_CACHE) >= 4096:
                _PENDING_CONFIRM_CACHE.pop(next(iter(_PENDING_CONFIRM_CACHE)), None)
        _PENDING_CONFIRM_CACHE[key] = {
            "stop": bool(want_stop),
            "forget": bool(want_forget),
            "expires_at": now + min(_PENDING_CONFIRM_TTL_S, max(1.0, float(ttl_s))),
        }


def get_pending_stop_forget_confirm(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    *,
    now_ts: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    key = (_norm_bot_id(bot_id), _norm_id(chat_id), _norm_id(user_id))
    now = float(now_ts if now_ts is not None else time.time())
    with _COOLDOWN_LOCK:
        entry = _PENDING_CONFIRM_CACHE.get(key)
        if not entry:
            return None
        if float(entry.get("expires_at", 0.0)) <= now:
            _PENDING_CONFIRM_CACHE.pop(key, None)
            return None
        return dict(entry)


def clear_pending_stop_forget_confirm(bot_id: Any, chat_id: Any, user_id: Any) -> None:
    key = (_norm_bot_id(bot_id), _norm_id(chat_id), _norm_id(user_id))
    with _COOLDOWN_LOCK:
        _PENDING_CONFIRM_CACHE.pop(key, None)


def clear_all_pending_confirms() -> None:
    with _COOLDOWN_LOCK:
        _PENDING_CONFIRM_CACHE.clear()


def _norm_bot_id(bot_id: Any) -> int:
    if bot_id in (None, "", 0, "0", "main"):
        return 0
    try:
        return int(bot_id)
    except (TypeError, ValueError):
        return 0


def _norm_id(val: Any) -> int:
    try:
        return int(val or 0)
    except (TypeError, ValueError):
        return 0


def get_stop_cooldown_seconds() -> float:
    raw = os.getenv("STOP_COOLDOWN_SECONDS", "").strip()
    if raw:
        try:
            val = float(raw)
            if val > 0.0:
                return min(val, 7 * 86400.0)
        except ValueError:
            pass
    return float(DEFAULT_STOP_COOLDOWN_SECONDS)


def log_stop_forget_event(
    event: str,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    user_id: Any = 0,
    reason: str = "",
) -> None:
    """Emit a structured stop/forget decision log WITHOUT logging message text."""
    logger.info(
        "stop_forget_decision event=%s bot_id=%s chat_id=%s user_id=%s reason=%s",
        str(event or ""),
        _norm_bot_id(bot_id),
        _norm_id(chat_id),
        _norm_id(user_id),
        str(reason or ""),
    )


def detect_stop_forget_intent(
    text: str,
    *,
    is_group: bool = False,
    is_addressed: bool = True,
) -> Dict[str, Any]:
    """Detect STOP, FORGET, and explicit RESUME intents across Hinglish, Devanagari, and English.

    In groups, unaddressed messages (`is_group=True, is_addressed=False`) never trigger STOP/FORGET
    so talking about a third person never silences or erases the bot.
    """
    raw = str(text or "").strip()
    if not raw:
        return {"stop": False, "forget": False, "resume": False, "reason": ""}

    if is_group and not is_addressed:
        return {"stop": False, "forget": False, "resume": False, "reason": ""}

    # Strip known negative / benign phrases before STOP matching
    scrubbed_for_stop = _KOI_BAAT_NAHI_RE.sub(" ", raw)
    scrubbed_for_stop = _BAAT_NAHI_BANI_RE.sub(" ", scrubbed_for_stop)
    scrubbed_for_stop = _THIRD_PERSON_STOP_RE.sub(" ", scrubbed_for_stop)

    scrubbed_for_forget = _NEG_FORGET_RE.sub(" ", raw)
    scrubbed_for_forget = _THIRD_PERSON_FORGET_RE.sub(" ", scrubbed_for_forget)

    is_stop = any(p.search(scrubbed_for_stop) for p in _STOP_PATTERNS)
    is_forget = any(p.search(scrubbed_for_forget) for p in _FORGET_PATTERNS)
    is_resume = (not is_stop) and any(p.search(scrubbed_for_stop) for p in _RESUME_PATTERNS)

    reason = ""
    if is_forget and is_stop:
        reason = "forget_stop_silent"
    elif is_stop:
        reason = "stop_intent"
    elif is_forget:
        reason = "forget_only"
    elif is_resume:
        reason = "resume_intent"

    return {
        "stop": bool(is_stop),
        "forget": bool(is_forget),
        "resume": bool(is_resume),
        "reason": reason,
    }


def _ensure_cooldown_table(conn: Any) -> None:
    global _TABLE_ENSURED_CONN_ID
    cid = id(conn)
    if _TABLE_ENSURED_CONN_ID == cid:
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS user_stop_cooldowns (
            bot_id INTEGER NOT NULL,
            chat_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            until_ts REAL NOT NULL,
            reason TEXT NOT NULL DEFAULT '',
            updated_at REAL NOT NULL,
            PRIMARY KEY (bot_id, chat_id, user_id)
        )
        """
    )
    conn.commit()
    _TABLE_ENSURED_CONN_ID = cid


def reset_cooldown_memory_cache() -> None:
    """Clear in-memory cooldown cache (used by tests to simulate process restart)."""
    global _TABLE_ENSURED_CONN_ID
    with _COOLDOWN_LOCK:
        _COOLDOWN_CACHE.clear()
        _PENDING_CONFIRM_CACHE.clear()
        _TABLE_ENSURED_CONN_ID = 0


def set_user_stop_cooldown(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    *,
    duration_s: Optional[float] = None,
    reason: str = "stop_intent",
    now_ts: Optional[float] = None,
) -> float:
    """Persist per-(bot_id, chat_id, user_id) quiet cooldown to SQLite + RAM cache."""
    bid = _norm_bot_id(bot_id)
    cid = _norm_id(chat_id)
    uid = _norm_id(user_id)
    if uid <= 0:
        return 0.0
    now = float(now_ts if now_ts is not None else time.time())
    dur = float(duration_s) if duration_s is not None else get_stop_cooldown_seconds()
    until_ts = now + max(0.1, dur)
    key = (bid, cid, uid)

    with _COOLDOWN_LOCK:
        _COOLDOWN_CACHE[key] = (until_ts, str(reason or "stop_intent"))
        conn = None
        try:
            from nexichat.database import cold_store as cs

            with cs._lock:
                conn = cs._connect()
                _ensure_cooldown_table(conn)
                conn.execute(
                    """
                    INSERT OR REPLACE INTO user_stop_cooldowns
                        (bot_id, chat_id, user_id, until_ts, reason, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (bid, cid, uid, until_ts, str(reason or "stop_intent")[:64], now),
                )
                conn.commit()
        except Exception as exc:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
            logger.warning("stop_cooldown_persist_failed bot_id=%s chat_id=%s user_id=%s err=%s", bid, cid, uid, type(exc).__name__)
    return until_ts


def clear_user_stop_cooldown(bot_id: Any, chat_id: Any, user_id: Any) -> bool:
    """Clear per-(bot_id, chat_id, user_id) quiet cooldown from RAM cache + SQLite."""
    bid = _norm_bot_id(bot_id)
    cid = _norm_id(chat_id)
    uid = _norm_id(user_id)
    key = (bid, cid, uid)
    removed = False
    with _COOLDOWN_LOCK:
        if key in _COOLDOWN_CACHE:
            _COOLDOWN_CACHE.pop(key, None)
            removed = True
        conn = None
        try:
            from nexichat.database import cold_store as cs

            with cs._lock:
                conn = cs._connect()
                _ensure_cooldown_table(conn)
                cur = conn.execute(
                    "DELETE FROM user_stop_cooldowns WHERE bot_id = ? AND chat_id = ? AND user_id = ?",
                    (bid, cid, uid),
                )
                conn.commit()
                removed = removed or (int(cur.rowcount or 0) > 0)
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
    return removed


def get_user_stop_cooldown_until(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    *,
    now_ts: Optional[float] = None,
) -> float:
    """Return active cooldown expiry epoch timestamp, or 0.0 if inactive/expired."""
    bid = _norm_bot_id(bot_id)
    cid = _norm_id(chat_id)
    uid = _norm_id(user_id)
    if uid <= 0:
        return 0.0
    now = float(now_ts if now_ts is not None else time.time())
    key = (bid, cid, uid)

    with _COOLDOWN_LOCK:
        cached = _COOLDOWN_CACHE.get(key)
        if cached is not None:
            until_ts, _reason = cached
            if until_ts > now:
                return until_ts
            _COOLDOWN_CACHE.pop(key, None)

        conn = None
        try:
            from nexichat.database import cold_store as cs

            with cs._lock:
                conn = cs._connect()
                _ensure_cooldown_table(conn)
                row = conn.execute(
                    "SELECT until_ts, reason FROM user_stop_cooldowns WHERE bot_id = ? AND chat_id = ? AND user_id = ?",
                    (bid, cid, uid),
                ).fetchone()
                if row is None:
                    return 0.0
                until_ts = float(row[0] or 0.0)
                reason = str(row[1] or "stop_intent")
                if until_ts > now:
                    _COOLDOWN_CACHE[key] = (until_ts, reason)
                    return until_ts
                # Expired — clean up lazily
                conn.execute(
                    "DELETE FROM user_stop_cooldowns WHERE bot_id = ? AND chat_id = ? AND user_id = ?",
                    (bid, cid, uid),
                )
                conn.commit()
        except Exception:
            if conn is not None:
                try:
                    conn.rollback()
                except Exception:
                    pass
    return 0.0


def is_user_stop_cooldown_active(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    *,
    now_ts: Optional[float] = None,
) -> bool:
    return get_user_stop_cooldown_until(bot_id, chat_id, user_id, now_ts=now_ts) > 0.0


def format_short_forget_confirmation(text: str = "", lang: str = "") -> str:
    """Return a single short confirmation line for FORGET-ONLY (no long paragraph, zero typing)."""
    low_lang = str(lang or "").strip().lower()
    if low_lang == "hindi" or (not low_lang and _DEVANAGARI_RE.search(str(text or ""))):
        return "ठीक है, मैंने सब भुला दिया।"
    if low_lang == "english" or (
        not low_lang
        and re.search(r"\b(?:forget\s+(?:me|everything|our\s+chat)|reset\s+chat|clear\s+(?:context|history))\b", str(text or ""), re.IGNORECASE)
    ):
        return "Done, I've cleared our chat memory."
    return "Theek hai, maine sab bhula diya."


async def _run_forget_memory(
    user_id: int,
    *,
    bot_id: Any = 0,
    is_main_bot: bool = False,
    client: Any = None,
) -> Dict[str, Any]:
    from nexichat.database.store_registry import forget_user_everywhere_async

    scope_bot_id = None if is_main_bot else bot_id
    receipt = await forget_user_everywhere_async(user_id, bot_id=scope_bot_id, client=client)
    if is_main_bot or _norm_bot_id(bot_id) == 0:
        try:
            from nexichat.storage_engine.user_graph import user_graph_store

            user_graph_store.clear_user(user_id)
        except Exception:
            pass
    return receipt if isinstance(receipt, dict) else {"ok": True}


async def apply_post_crisis_stop_forget(
    client: Any,
    message: Any,
    text: str,
    *,
    bot_id: Any = 0,
    is_private: bool = True,
    is_addressed: bool = True,
    is_main_bot: bool = False,
) -> None:
    """Apply forget/stop AFTER canonical crisis reply has already been delivered (Requirement 6)."""
    chat_id = _norm_id(getattr(getattr(message, "chat", None), "id", 0))
    user_id = _norm_id(getattr(getattr(message, "from_user", None), "id", 0))
    if user_id <= 0:
        return
    clear_pending_stop_forget_confirm(bot_id, chat_id, user_id)
    intent = detect_stop_forget_intent(text, is_group=(not is_private), is_addressed=(is_private or is_addressed))
    if not intent["stop"] and not intent["forget"]:
        return

    from nexichat.ai.chat_flow import chat_turn_coordinator

    chat_turn_coordinator.cancel_user_active_turn(
        bot_id=bot_id,
        chat_id=chat_id,
        user_id=user_id,
        reason="crisis_then_stop_forget",
    )
    if intent["forget"]:
        try:
            await _run_forget_memory(user_id, bot_id=bot_id, is_main_bot=is_main_bot, client=client)
        except Exception:
            pass
    if intent["stop"]:
        set_user_stop_cooldown(bot_id, chat_id, user_id, reason="crisis_then_stop")
    log_stop_forget_event(
        "stop_intent" if intent["stop"] else "forget_stop_silent",
        bot_id=bot_id,
        chat_id=chat_id,
        user_id=user_id,
        reason="crisis_then_stop_forget",
    )


async def handle_stop_forget_gate(
    client: Any,
    message: Any,
    raw_text: str,
    *,
    bot_id: Any = 0,
    is_private: bool = True,
    is_addressed: bool = True,
    is_main_bot: bool = False,
) -> bool:
    """Unified live gate for STOP, FORGET, FORGET+STOP, and active stop cooldown.

    Returns True if the message was completely handled (caller must return immediately
    with zero further reply/typing/reaction). Returns False to continue normal flow.
    """
    chat_id = _norm_id(getattr(getattr(message, "chat", None), "id", 0))
    user_id = _norm_id(getattr(getattr(message, "from_user", None), "id", 0))
    if user_id <= 0:
        return False

    from nexichat.ai.chat_flow import chat_turn_coordinator, safe_reply_text, safe_send_message
    from nexichat.utils.tg_compat import get_business_connection_id

    async def _send_quick_line(line: str) -> None:
        if is_private:
            bc_id = get_business_connection_id(message)
            send_kw: Dict[str, Any] = {"silent_errors": True}
            if bc_id:
                send_kw["business_connection_id"] = bc_id
            await safe_send_message(client, chat_id, line, **send_kw)
        else:
            await safe_reply_text(message, line, quote=True, silent_errors=True)

    # 0. F1: Pending majak confirmation resolution (per bot, chat, user; 10-min expiry)
    pending = get_pending_stop_forget_confirm(bot_id, chat_id, user_id)
    confirmed_pending_intent: Optional[Dict[str, Any]] = None
    if pending is not None and (is_private or is_addressed):
        clear_pending_stop_forget_confirm(bot_id, chat_id, user_id)
        if is_majak_cancel_reply(raw_text):
            cancel_line = (
                "हेहे ठीक है, डरा दिया था 😅"
                if _DEVANAGARI_RE.search(str(raw_text or ""))
                else "Hehe theek hai, dara diya tha 😅"
            )
            await _send_quick_line(cancel_line)
            log_stop_forget_event(
                "majak_cancelled",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="user_cancelled_pending",
            )
            return True
        if is_majak_confirm_reply(
            raw_text,
            want_forget=bool(pending.get("forget")),
            want_stop=bool(pending.get("stop")),
        ):
            confirmed_pending_intent = {
                "stop": bool(pending.get("stop")),
                "forget": bool(pending.get("forget")),
                "resume": False,
                "reason": "majak_confirmed",
            }
            log_stop_forget_event(
                "majak_confirmed",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="explicit_user_confirm",
            )
        else:
            # Normal chat cancels pending confirmation silently and continues normal turn
            log_stop_forget_event(
                "majak_pending_cleared",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="normal_chat_cancelled_pending",
            )

    if confirmed_pending_intent is not None:
        intent = confirmed_pending_intent
    else:
        intent = detect_stop_forget_intent(
            raw_text,
            is_group=(not is_private),
            is_addressed=(is_private or is_addressed),
        )
        # F1: Joke/majak or half/uncertain markers on stop/forget -> DO NOT delete or cooldown; ask 1-line confirmation
        if (intent["stop"] or intent["forget"]) and (
            has_joke_marker(raw_text) or is_uncertain_or_half_stop_forget(raw_text)
        ):
            set_pending_stop_forget_confirm(
                bot_id,
                chat_id,
                user_id,
                want_stop=bool(intent["stop"]),
                want_forget=bool(intent["forget"]),
            )
            if intent["forget"]:
                ask_line = (
                    "मज़ाक कर रहे हो या सच में? सच में भूलना है तो 'हाँ सच में भूल जाओ' बोलो।"
                    if _DEVANAGARI_RE.search(str(raw_text or ""))
                    else "Majak kar rahe ho ya sach me? Sach me bhoolna hai to 'haan sach me bhool jao' bolo."
                )
            else:
                ask_line = (
                    "मज़ाक कर रहे हो या सच में? सच में बात बंद करनी है तो 'हाँ सच में बात बंद करो' बोलो।"
                    if _DEVANAGARI_RE.search(str(raw_text or ""))
                    else "Majak kar rahe ho ya sach me? Sach me baat band karni hai to 'haan sach me baat band karo' bolo."
                )
            await _send_quick_line(ask_line)
            log_stop_forget_event(
                "majak_confirm_requested",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason=intent["reason"] or "joke_marker_detected",
            )
            return True

    # 1. FORGET + STOP together -> forget memory, set cooldown, stay 100% silent (no reply, no typing, no reaction)
    if intent["forget"] and intent["stop"]:
        chat_turn_coordinator.cancel_user_active_turn(
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="forget_stop_silent",
        )
        await _run_forget_memory(user_id, bot_id=bot_id, is_main_bot=is_main_bot, client=client)
        set_user_stop_cooldown(bot_id, chat_id, user_id, reason="forget_stop_silent")
        log_stop_forget_event(
            "forget_stop_silent",
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="forget_and_stop",
        )
        return True

    # 2. STOP only -> keep memory intact, cancel active turn/typing, set persistent cooldown, stay 100% silent
    if intent["stop"]:
        chat_turn_coordinator.cancel_user_active_turn(
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="stop_intent",
        )
        set_user_stop_cooldown(bot_id, chat_id, user_id, reason="stop_intent")
        log_stop_forget_event(
            "stop_intent",
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="user_requested_stop",
        )
        return True

    # 3. FORGET only -> cancel active turn/typing, forget memory, send max 1 short line with ZERO typing
    if intent["forget"]:
        chat_turn_coordinator.cancel_user_active_turn(
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="forget_only",
        )
        pre_ver = chat_turn_coordinator.get_user_turn_version(bot_id, chat_id, user_id)
        receipt = await _run_forget_memory(user_id, bot_id=bot_id, is_main_bot=is_main_bot, client=client)

        # Silent zero-typing grace window in DM so a back-to-back STOP message (screenshot pattern)
        # cancels even the 1-line forget confirmation before anything is sent.
        if is_private:
            from nexichat.ai.chat_flow import TIMING_CONFIG
            _grace_s = min(1.5, max(0.0, float(TIMING_CONFIG.get("debounce_quiet_s", 1.5))))
            _left = _grace_s
            while _left > 0.0:
                if (
                    chat_turn_coordinator.get_user_turn_version(bot_id, chat_id, user_id) != pre_ver
                    or is_user_stop_cooldown_active(bot_id, chat_id, user_id)
                ):
                    break
                _step = min(0.05, _left)
                await asyncio.sleep(_step)
                _left -= _step

        # If a STOP message arrived while forgetting or in the grace window, stay 100% silent!
        if (
            chat_turn_coordinator.get_user_turn_version(bot_id, chat_id, user_id) != pre_ver
            or is_user_stop_cooldown_active(bot_id, chat_id, user_id)
        ):
            log_stop_forget_event(
                "forget_stop_silent",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="stop_arrived_during_forget",
            )
            return True

        if not receipt.get("ok") or receipt.get("failed"):
            confirm_text = "⚠️ Kuch memory stores clear nahi ho paaye — please `/forget` try karo."
        else:
            confirm_text = format_short_forget_confirmation(raw_text)

        if is_private:
            bc_id = get_business_connection_id(message)
            send_kw: Dict[str, Any] = {"silent_errors": True}
            if bc_id:
                send_kw["business_connection_id"] = bc_id
            await safe_send_message(client, chat_id, confirm_text, **send_kw)
        else:
            await safe_reply_text(message, confirm_text, quote=True, silent_errors=True)
        log_stop_forget_event(
            "forget_only_fast",
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="short_confirm_no_typing",
        )
        return True

    # 4. Active STOP cooldown check (per bot_id, chat_id, user_id)
    if is_user_stop_cooldown_active(bot_id, chat_id, user_id):
        # Allow explicit resume only when addressed (always true in DM; requires mention/reply in group)
        if (is_private or is_addressed) and intent["resume"]:
            clear_user_stop_cooldown(bot_id, chat_id, user_id)
            log_stop_forget_event(
                "cooldown_resumed",
                bot_id=bot_id,
                chat_id=chat_id,
                user_id=user_id,
                reason="explicit_user_resume",
            )
            return False
        log_stop_forget_event(
            "cooldown_active",
            bot_id=bot_id,
            chat_id=chat_id,
            user_id=user_id,
            reason="quiet_until_expiry_or_resume",
        )
        return True

    return False


def should_silence_command_in_cooldown(
    bot_id: Any,
    chat_id: Any,
    user_id: Any,
    text: str = "",
) -> bool:
    """F5: Silence normal commands (e.g. /joke) during active stop cooldown in that chat.

    Always allows:
    - crisis messages (checked first; never suppressed),
    - explicit resume intent (clears cooldown and allows),
    - active pending majak confirmation reply.
    """
    uid = _norm_id(user_id)
    cid = _norm_id(chat_id)
    if uid <= 0:
        return False
    raw = str(text or "").strip()
    if raw:
        try:
            from nexichat.ai.safety_guards import detect_self_harm_crisis
            if detect_self_harm_crisis(raw):
                return False
        except Exception:
            pass
    if get_pending_stop_forget_confirm(bot_id, cid, uid) is not None:
        return False
    bid = _norm_bot_id(bot_id)
    active = is_user_stop_cooldown_active(bid, cid, uid) or (bid != 0 and is_user_stop_cooldown_active(0, cid, uid))
    if not active:
        return False
    if raw:
        intent = detect_stop_forget_intent(raw, is_group=False, is_addressed=True)
        if intent["resume"]:
            clear_user_stop_cooldown(bid, cid, uid)
            if bid != 0:
                clear_user_stop_cooldown(0, cid, uid)
            log_stop_forget_event(
                "cooldown_resumed",
                bot_id=bid,
                chat_id=cid,
                user_id=uid,
                reason="explicit_resume_in_command",
            )
            return False
    log_stop_forget_event(
        "command_skipped_cooldown",
        bot_id=bid,
        chat_id=cid,
        user_id=uid,
        reason="quiet_until_expiry_or_resume",
    )
    return True
