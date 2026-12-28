"""Userbot Conversational Humanizer, Anti-Repetition, Cliché Diversity & Slang/Mood Guard.

Directly eliminates real-world Telegram DM userbot glitches:
1. Indian Hinglish slang/typo normalization ('sanp' -> 'snapchat', 'kkrh' -> 'kya kar rahi ho', etc.).
2. Playful hook interceptor (e.g. pure 'knock knock' openers get playful replies instead of dry 'achha').
3. Anti-AI-leak DM post-processing (strips ChatGPT-style '1. 2. 3.' numbered lists & condenses 5-6 line essay walls).
4. Cliché diversity rotator (prevents 'rajma chawal' / 'maska mat lagao' / 'insta ya snap nhi deti' from repeating across chats).
5. Per-chat bounded LRU anti-repetition guard (blocks repeating the same line 3-4x in a row).
6. Apology-aware angry-loop auto-cooler & pre-send stale-angry suppressor.
7. Self-learning telemetry exposed to /ubevolve.
"""

from __future__ import annotations

import random
import re
import threading
import time
from collections import OrderedDict, deque
from typing import Any, Deque, Dict, Iterable, Optional, Tuple

_LOCK = threading.RLock()
_MAX_TRACKED_CHATS = 500
_HISTORY_PER_CHAT = 12

# (bot_id, chat_id) -> deque of (ts, normalized_text, raw_text, is_angry)
_RECENT_REPLIES: "OrderedDict[Tuple[Any, Any], Deque[Tuple[float, str, str, bool]]]" = OrderedDict()
# Track last used index per (bot_id, chat_id, cliché_group) so chats never interfere (R3-9)
_CLICHE_CURSOR: "OrderedDict[Tuple[Any, Any, str], int]" = OrderedDict()
_MAX_CLICHE_KEYS = 2000

_STATS: Dict[str, int] = {
    "slang_normalized": 0,
    "lists_flattened": 0,
    "walls_condensed": 0,
    "cliches_diversified": 0,
    "playful_hooks": 0,
    "duplicates_rewritten": 0,
    "angry_loops_cooled": 0,
    "stale_angry_dropped": 0,
    "read_sync_healed": 0,
}

_ANGRY_RE = re.compile(
    r"(?i)\b(maafi\s+mango|niklo\s+yahan\s+se|sharam\s+nahi|sharam\s+nhi|gandi\s+soch|"
    r"badtameezi|block\s+kar\s+dungi|mood\s+(?:off|kharab)\s+hai|baat\s+(?:mat\s+karo|n[ahi]+\s+karni)|gandi\s+baat|dur\s+raho)\b"
)
_APOLOGY_RE = re.compile(
    r"(?i)\b(sorry|sry|soory|maaf|maafi|galti\s+ho\s+gayi|galti\s+maani|solly)\b"
)
_SIGNOFF_AFTER_SCOLD_RE = re.compile(
    r"(?i)^\s*(?:ok+|okk+|bye+|byee+|tata|tc|take\s+care|theek\s+hai|good\s*night|gn|achha\s+bye)[\s!.,👋👌👍🙏]*$"
)
_EXPLAIN_REQ_RE = re.compile(
    r"(?i)\b(explain|code|python|formula|essay|steps|points|list|details|syllabus|chapter|story|shayari|poem)\b"
)
_NUMBERED_LIST_LINE_RE = re.compile(r"^\s*(?:\d+[\.\)]\s+|[-•*]\s+)")
_KNOCK_KNOCK_RE = re.compile(r"(?i)^\s*knock[\s\-]+knock[!?.…\s👀✊🚪😄😜😊]*$")

_KNOCK_KNOCK_REPLIES = (
    "who's there? 😄",
    "kaun hai bhai? 👀",
    "who's there, batao batao 😄",
    "darwaza khula hai, kaun hai? 👀",
)

_FRESH_SOFT_VARIATIONS = (
    "theek hai yrr chhodo ab, aage batao",
    "koi na chalo normal baat karte hain",
    "haan samajh gayi",
    "acha chalo ab kuch aur batao",
)

_FRESH_ANGRY_COOLDOWN_VARIATIONS = (
    "ab aage se tameez aur limit me hi baat karna",
    "dubara aisi baat mat karna ab normal rehna bas",
    "last chance samjho, aise behaviour dubara mat dikhana",
)

# Cliché pattern -> (group_key, fresh Hinglish rotations)
_CLICHE_RULES: Tuple[Tuple[re.Pattern[str], str, Tuple[str, ...]], ...] = (
    (
        re.compile(r"(?i)\brajma\s+chawal\b"),
        "food",
        ("aloo paratha aur dahi", "dal chawal aur achar", "paneer roti", "poha aur namkeen", "chole chawal"),
    ),
    (
        re.compile(r"(?i)\bzyada\s+maska\s+mat\s+lagao\b"),
        "maska",
        ("itni tareef bhi mat karo ab", "bas bas zyada makkhan mat lagao", "hehe chup raho ab itna bhi nahi"),
    ),
    (
        re.compile(r"(?i)\babhi\s+insta\s+ya\s+snap\s+nhi\s+deti\b"),
        "socials",
        (
            "abhi socials nahi share karti",
            "pehle yahin ache se jaan lete hain socials baad me",
            "abhi telegram pe hi baat kar lete hain",
        ),
    ),
    (
        re.compile(r"(?i)\barey\s+chill[, ]+bindaas\b"),
        "chill_cliche",
        ("theek hai normal baat karo", "han bolo kya baat hai", "koi baat nahi"),
    ),
    (
        re.compile(r"(?i)\bbindaas\b"),
        "bindaas",
        ("aaram se", "khul ke", "normal hokar"),
    ),
    (
        re.compile(r"(?i)\bchill\s+(?:kar|karo|karte\s+raho)\b"),
        "chill_verb",
        ("aaram se raho", "relax karo", "mast raho", "tension mat lo"),
    ),
    (
        re.compile(r"(?i)\bbestu+(?:\s+ji)?\b"),
        "bestuu",
        ("yaar", "dost", "buddy"),
    ),
    (
        re.compile(r"(?i)\bcheekh[- ]pukaar\b"),
        "dramatic_cliche",
        ("bakwas", "drama", "baatein"),
    ),
    (
        re.compile(r"(?i)\bmost\s+welcome(?:\s+koi\s+baat\s+nhi)?\b"),
        "most_welcome",
        ("koi na", "arey mention not", "chalta hai ji"),
    ),
    (
        re.compile(r"(?i)\b(?:aur|ap)\s+batao\s+kya\s+chal\s+raha(?:\s+hai)?\b"),
        "aur_batao_loop",
        ("aaj kya scene h", "kya kar rahe ho abhi", "din kaisa gaya aaj"),
    ),
    (
        re.compile(r"(?i)\b(?:cute\s+gif|nice\s+click|mast\s+video\s+hai)\b"),
        "media_cliche",
        ("hahaha sahi hai ye", "arey badiya h", "ye sahi bheja 😂"),
    ),
)


def _norm_tokens(text: str) -> set[str]:
    clean = re.sub(r"[^a-z0-9\u0900-\u097F\s]", " ", (text or "").lower())
    return {w for w in clean.split() if len(w) >= 2}


def _jaccard_similarity(a: str, b: str) -> float:
    ta, tb = _norm_tokens(a), _norm_tokens(b)
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def normalize_hinglish_chat_input(text: str, *, addressee_gender: str = "") -> str:
    """Fix common Indian Telegram DM typos/slang so AI never misinterprets intent."""
    if not text or not isinstance(text, str):
        return text or ""

    out = text
    changed = False

    replacements = (
        (
            r"(?i)\bsanp(?=\s+(?:chalati|chalaati|id|i['’]?d|hai|h\b|pe|par|de|do|dedo|username|user))",
            "snapchat",
        ),
        (r"(?i)\b(?:kkrh|kkh)\b", "kya kar rahe ho" if addressee_gender == "male" else "kya kar rahi ho"),
        (r"(?i)\b(?:so+ry+|sry+)\b", "sorry"),
        (r"(?i)\b(?:wbu|hbu)\b", "what about you"),
        (r"(?i)\bclg\b", "college"),
        (r"(?i)\bschl\b", "school"),
        (r"(?i)\bfrnd\b", "friend"),
        (r"(?i)\bidk\b", "mujhe nahi pata"),
        (r"(?i)\bwyd\b", "kya kar rahi ho" if addressee_gender == "female" else "kya kar rahe ho"),
        (r"(?i)^\s*hyd\??\s*$", "kaise ho"),
        (r"(?i)(?<![@._-])\bbta(?:o)?\b(?![._-])", "batao"),
        (r"(?i)\bthk\b", "theek"),
        (r"(?i)\b(?:tbyt|tabyt)\b", "tabiyat"),
        (r"(?i)\b(?:bkhr|bukhr)\b", "bukhar"),
        (r"(?i)\bkhrb\b", "kharab"),
        (r"(?i)\b(?:gmrng|gmng)\b", "good morning"),
        (r"(?i)\b(?:gn8|gnt)\b", "good night"),
        (r"(?i)\bsmjh\b", "samajh"),
        (r"(?i)\bmtlb\b", "matlab"),
        (r"(?i)\b(?:bht|bhut)\b", "bahut"),
        (r"(?i)\bkch\b", "kuch"),
        (r"(?i)\bphr\b", "phir"),
        (r"(?i)\b(?:tmrw|tmr)\b", "kal"),
        (r"(?i)\bbday\b", "birthday"),
        (r"(?i)\b(?:bcz|coz|cuz)\b", "kyunki"),
        (r"(?i)\b(?:plz+|pls+)\b", "please"),
        (r"(?i)\b(?:thnx|thnk)\b", "thanks"),
        (r"(?i)\bfyn\b", "fine"),
        (r"(?i)\bhm+\b", "hmm"),
        (r"(?i)\bnh\b", "nhi"),
        (r"(?i)\bt\.?c\.?(?!\s+(?:ka|ki|ke|matlab|meaning|full\s+form|means))\b", "take care"),
    )
    for pat, repl in replacements:
        new_out = re.sub(pat, repl, out)
        if new_out != out:
            out = new_out
            changed = True

    if changed:
        with _LOCK:
            _STATS["slang_normalized"] += 1
    return out


def maybe_get_playful_hook_reply(text: str) -> Optional[str]:
    """Catch playful DM openers like 'Knock knock' so the bot never kills the joke."""
    if not text or not isinstance(text, str):
        return None
    if _KNOCK_KNOCK_RE.match(text.strip()):
        with _LOCK:
            _STATS["playful_hooks"] += 1
        return random.choice(_KNOCK_KNOCK_REPLIES)
    return None


_STEP_OR_HOWTO_RE = re.compile(
    r"\b(?:kaise\s+karu|kaise\s+kare|steps?|tarika|process|guide|tutorial|install|setup|command|code)\b",
    re.I,
)


def flatten_ai_lists_in_dm(reply_text: str, *, user_text: str = "") -> str:
    """Convert only short casual bullet enumerations in DM; preserve ordered steps, code, and mixed caveats (T3-16)."""
    if not reply_text or not isinstance(reply_text, str):
        return reply_text or ""
    if "```" in reply_text or _EXPLAIN_REQ_RE.search(user_text or "") or _STEP_OR_HOWTO_RE.search(user_text or ""):
        return reply_text

    lines = [ln.strip() for ln in reply_text.splitlines() if ln.strip()]
    # T3-16: Never flatten numbered instructional steps or mixed intro+list+caveat walls
    numbered_steps = [ln for ln in lines if re.match(r"^\s*\d+[.)]\s+", ln)]
    if len(numbered_steps) >= 2 and any(
        re.search(r"\b(?:settings?|click|open|install|save|kholo|dabao|select|run|command|step|note|warning)\b", ln, re.I)
        for ln in numbered_steps
    ):
        return reply_text
    list_lines = [ln for ln in lines if _NUMBERED_LIST_LINE_RE.match(ln)]
    if len(list_lines) >= 2 and len(list_lines) == len(lines):
        cleaned = [_NUMBERED_LIST_LINE_RE.sub("", ln).strip().rstrip(".") for ln in lines]
        cleaned = [c for c in cleaned if c]
        if len(cleaned) >= 2:
            joined = ", ".join(cleaned[:-1]) + " aur " + cleaned[-1]
            with _LOCK:
                _STATS["lists_flattened"] += 1
            return joined
    return reply_text


def condense_long_dm_wall(reply_text: str, *, user_text: str = "", max_chars: int = 175) -> str:
    """Trim long AI essay walls in casual DM while preserving answer-bearing sentences (T3-16)."""
    if not reply_text or not isinstance(reply_text, str):
        return reply_text or ""
    if "||" in reply_text or "```" in reply_text or _EXPLAIN_REQ_RE.search(user_text or "") or _STEP_OR_HOWTO_RE.search(user_text or ""):
        return reply_text
    if len(reply_text) <= max_chars:
        return reply_text

    # Split cleanly into sentences while keeping punctuation
    sentences = [s.strip() for s in re.split(r"(?<=[.!?।])\s+", reply_text.strip()) if s.strip()]
    if len(sentences) >= 2:
        # T3-16: If sentence 1 is a short greeting/lead-in and the real answer is later, keep the answer sentence too
        picked = [sentences[0]]
        for s in sentences[1:]:
            if len(" ".join(picked)) + 1 + len(s) <= max_chars + 40:
                picked.append(s)
        if len(sentences) >= 3 and sentences[-1] not in picked:
            # Prefer preserving the concluding/answer-bearing sentence over filler opener
            lead_low = sentences[0].lower()
            if len(sentences[0]) <= 30 and any(k in lead_low for k in ("haan", "suno", "arey", "dekho", "hey", "hi")):
                picked = [sentences[0], sentences[-1]]
        condensed = " ".join(picked)
        if len(condensed) < len(reply_text):
            with _LOCK:
                _STATS["walls_condensed"] += 1
            return condensed

    # Fallback: trim cleanly at last comma/space near max_chars
    cut = reply_text[:max_chars].rsplit(" ", 1)[0].rstrip(",;:")
    if cut and len(cut) >= 40:
        with _LOCK:
            _STATS["walls_condensed"] += 1
        return cut
    return reply_text


def diversify_overused_cliches(
    reply_text: str,
    *,
    recent_texts: Iterable[str] = (),
    bot_id: Any = 0,
    chat_id: Any = 0,
    daily_life_meals: Iterable[str] = (),
) -> str:
    """Rotate overused canned clichés per-(bot, chat) while preserving daily-life meal state (R3-9)."""
    if not reply_text or not isinstance(reply_text, str):
        return reply_text or ""

    out = reply_text
    recent_joined = " ".join(recent_texts).lower()
    protected_meals = {str(m or "").strip().lower() for m in (daily_life_meals or ()) if str(m or "").strip()}
    for pat, group_key, alts in _CLICHE_RULES:
        m = pat.search(out)
        if m:
            if group_key == "food" and protected_meals and any(pm in m.group(0).lower() or m.group(0).lower() in pm for pm in protected_meals):
                continue
            ckey = (bot_id or 0, chat_id or 0, group_key)
            with _LOCK:
                seen_count = _CLICHE_CURSOR.get(ckey, 0)
                should_rotate = (seen_count > 0) or bool(pat.search(recent_joined))
                _CLICHE_CURSOR[ckey] = seen_count + 1
                _CLICHE_CURSOR.move_to_end(ckey)
                while len(_CLICHE_CURSOR) > _MAX_CLICHE_KEYS:
                    _CLICHE_CURSOR.popitem(last=False)
            if should_rotate and alts:
                replacement = alts[seen_count % len(alts)]
                out = pat.sub(replacement, out, count=1)
                with _LOCK:
                    _STATS["cliches_diversified"] += 1
    return out


def should_drop_stale_angry_for_pending_apology(reply_text: str, pending_texts: Iterable[str]) -> bool:
    """If an angry reply is about to send while a fresh apology or signoff burst is already waiting, drop the stale scolding."""
    if not reply_text or not _ANGRY_RE.search(reply_text):
        return False
    texts_list = [str(t or "").strip() for t in pending_texts if str(t or "").strip()]
    combined_pending = " ".join(texts_list)
    if combined_pending and (
        _APOLOGY_RE.search(combined_pending)
        or any(_SIGNOFF_AFTER_SCOLD_RE.match(t) for t in texts_list)
    ):
        with _LOCK:
            _STATS["stale_angry_dropped"] += 1
        return True
    return False


_DEDUP_TTL_S: float = 300.0


def record_dm_reply_delivered(
    reply_text: str,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    is_angry: bool = False,
    now_ts: Optional[float] = None,
) -> None:
    """Record a DM reply in anti-repetition history only after confirmed delivery (T3-6)."""
    if not reply_text or not isinstance(reply_text, str):
        return
    key = (bot_id or 0, chat_id or 0)
    norm_now = " ".join(reply_text.lower().split())
    ts = float(now_ts if now_ts is not None else time.time())
    with _LOCK:
        hist_now = _RECENT_REPLIES.get(key)
        if hist_now is None:
            hist_now = deque(maxlen=_HISTORY_PER_CHAT)
            _RECENT_REPLIES[key] = hist_now
        else:
            _RECENT_REPLIES.move_to_end(key)
        while len(_RECENT_REPLIES) > _MAX_TRACKED_CHATS:
            _RECENT_REPLIES.popitem(last=False)
        hist_now.append((ts, norm_now, reply_text[:180], bool(is_angry)))


def humanize_dm_reply(
    reply_text: str,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    user_id: int = 0,
    user_text: str = "",
    is_private: bool = True,
    is_angry: bool = False,
    commit_history: bool = True,
    now_ts: Optional[float] = None,
) -> str:
    """Post-process private DM reply: strip AI lists, condense essay walls, rotate clichés, preserve meal/gender, and block duplicate & angry loops."""
    if not reply_text or not isinstance(reply_text, str) or not is_private:
        return reply_text or ""

    text = flatten_ai_lists_in_dm(reply_text, user_text=user_text).strip()
    text = condense_long_dm_wall(text, user_text=user_text).strip()
    if not text:
        return reply_text

    key = (bot_id or 0, chat_id or 0)
    is_angry_now = bool(is_angry or _ANGRY_RE.search(text))
    user_apologized = bool(_APOLOGY_RE.search(user_text or ""))

    with _LOCK:
        hist = _RECENT_REPLIES.get(key)
        if hist is None:
            hist = deque(maxlen=_HISTORY_PER_CHAT)
            _RECENT_REPLIES[key] = hist
        else:
            _RECENT_REPLIES.move_to_end(key)
        while len(_RECENT_REPLIES) > _MAX_TRACKED_CHATS:
            _RECENT_REPLIES.popitem(last=False)

        recent_list = list(hist)

    if not is_angry_now:
        _meals = ()
        try:
            from nexichat.ai.persona_prompts import get_daily_life_state
            _m = str((get_daily_life_state() or {}).get("meal") or "").strip()
            if _m:
                _meals = (_m,)
        except Exception:
            _meals = ()
        try:
            text = diversify_overused_cliches(
                text,
                recent_texts=[p[1] for p in recent_list],
                bot_id=bot_id,
                chat_id=chat_id,
                daily_life_meals=_meals,
            )
        except TypeError:
            text = diversify_overused_cliches(text, recent_texts=[p[1] for p in recent_list])

    # 1. Cool infinite angry loop only when user apologized and bot already scolded >= 3 times recently
    recent_angry_cnt = sum(1 for _, _, _, ang in recent_list[-5:] if ang)
    if is_angry_now and user_apologized and not is_angry and recent_angry_cnt >= 3:
        text = random.choice(_FRESH_ANGRY_COOLDOWN_VARIATIONS)
        is_angry_now = False
        with _LOCK:
            _STATS["angry_loops_cooled"] += 1

    # 2. Anti-repetition check against recent (TTL-bounded) replies in this chat (T3-6)
    _now = float(now_ts if now_ts is not None else time.time())
    _u_low = (user_text or "").strip().lower()
    _is_factual_reask = bool(
        "?" in _u_low
        or re.search(
            r"\b(?:kya|kab|kaha|kahan|kaun|kitna|kyu|kyun|kaise|mtlb|matlab|what|when|where|who|why|how|"
            r"capital|formula|full\s+form|naam|name|age|umar|malum|batao|ladka|larka|ladki|larki|khana|khaya|class|"
            r"bukhar|fever|tabiyat|bimar|dawai|school|college|office|exam|cricket|football|match|game|khel|"
            r"movie|song|gaana|good\s*morning|good\s*night|gm|gn|sorry|thanks|thank|yaad|bhool|bestie|dost|"
            r"sex|s\.x|nude|nudes|boobs|mutthi|fuck|condom)\b",
            _u_low,
            re.I,
        )
    )
    norm_now = " ".join(text.lower().split())
    is_dup = False
    if not _is_factual_reask:
        for prev_ts, prev_norm, _, _ in recent_list[-4:]:
            if (_now - float(prev_ts or 0.0)) > _DEDUP_TTL_S:
                continue
            if norm_now == prev_norm or (len(norm_now) >= 18 and _jaccard_similarity(norm_now, prev_norm) >= 0.85):
                is_dup = True
                break

    if is_dup:
        pool = _FRESH_ANGRY_COOLDOWN_VARIATIONS if is_angry_now else _FRESH_SOFT_VARIATIONS
        candidates = [c for c in pool if c.lower() not in {p[1] for p in recent_list[-4:]}]
        text = random.choice(candidates or list(pool))
        with _LOCK:
            _STATS["duplicates_rewritten"] += 1

    try:
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips
        _user_wants_dev = bool(re.search(r"[\u0900-\u097F]", user_text or ""))
        text = _sanitize_gender_and_script_slips(text, prefer_roman_hinglish=(not _user_wants_dev))
    except Exception:
        pass

    try:
        from nexichat.ai.human_realism import fix_user_gender_pronouns, resolve_user_gender
        _uid_eff = int(user_id or (chat_id if isinstance(chat_id, int) and chat_id > 0 else 0) or 0)
        _ug = resolve_user_gender(bot_id, _uid_eff, user_text=user_text)
        text = fix_user_gender_pronouns(text, _ug)
    except Exception:
        pass

    if commit_history:
        record_dm_reply_delivered(text, bot_id=bot_id, chat_id=chat_id, is_angry=is_angry_now, now_ts=_now)

    return text


def record_read_sync_heal() -> None:
    with _LOCK:
        _STATS["read_sync_healed"] += 1


def get_userbot_humanizer_stats() -> Dict[str, int]:
    with _LOCK:
        return dict(_STATS)


def clear_chat_humanizer_history(bot_id: Any = 0, chat_id: Any = 0) -> None:
    with _LOCK:
        _RECENT_REPLIES.pop((bot_id or 0, chat_id or 0), None)
        if not bot_id and not chat_id:
            _CLICHE_CURSOR.clear()
        else:
            b_k, c_k = (bot_id or 0), (chat_id or 0)
            for k in [ck for ck in list(_CLICHE_CURSOR.keys()) if ck[0] == b_k and ck[1] == c_k]:
                _CLICHE_CURSOR.pop(k, None)
