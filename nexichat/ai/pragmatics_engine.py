"""Pragmatics, Subtext, Multi-Topic Coverage, Group Attribution & Social Context Engine (V3-V7)."""

from __future__ import annotations

import re
import threading
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from nexichat.utils.cache_utils import BoundedDict
from nexichat.healing.watchdog import register_bounded_cache

_THREAD_LOCK = threading.Lock()
_MAX_STATE_ENTRIES = 600
# Bounded per-(user_id, chat_id) multi-topic threads + formality memory + pending unresolved questions
_TOPIC_THREADS: Dict[Tuple[int, int], Dict[str, Any]] = register_bounded_cache(BoundedDict(max_size=_MAX_STATE_ENTRIES))
_FORMALITY_MEMORY: Dict[Tuple[int, int], str] = register_bounded_cache(BoundedDict(max_size=_MAX_STATE_ENTRIES))
_CURIOSITY_WINDOW: Dict[int, Deque[float]] = register_bounded_cache(BoundedDict(max_size=_MAX_STATE_ENTRIES))

_MICRO_ACK_RE = re.compile(r"^(?:hm+|hmm+|ha+n+|h[ae]n|ok+|okk+|kk|k|acha|achha|theek|thik|sahi|oh+|o+|wow|\?+|👍|❤️|🙂|👌)+[.!?\s]*$", re.I)
_UNFINISHED_RE = re.compile(r"(?:\.\.\.$|chh?odo\s*(?:rehne\s+do|yr|yaar)?|rehne\s+do|baad\s+me\s+batata|chhodo\s+na|actually\s+wo|wait\s+ek\s+sec|ruko\s+batata)", re.I)
_DELAYED_CTX_RE = re.compile(r"\b(?:kal\s+ki\s+baat|parso\s+wala|jo\s+pehle\s+bola|before\s+we\s+got\s+cut|back\s+to\s+that|wo\s+topic|uske\s+baare\s+me|what\s+about\s+earlier)\b", re.I)
_SURPRISE_RE = re.compile(r"\b(?:sachi|sachhi|seriously|what\!*\?+|kyaa+\??|wait\s+kya|no\s+way|arrey\s+wah|omg)\b", re.I)
_SARCASM_CUE_RE = re.compile(r"\b(?:haan\s+bilkul\s+mahan|wah\s+kya\s+baat\s+hai|great\s+job\s+breaking|yeah\s+right|sure\s+genius|bahut\s+tezz\s+ho\s+gaye)\b", re.I)
_ADVICE_ASK_RE = re.compile(r"\b(?:kya\s+karu|what\s+should\s+i|suggest\s+karo|advice\s+do|batao\s+kaise|solution|help\s+me\s+decide|samjhao)\b", re.I)
_VENT_LISTENING_RE = re.compile(r"\b(?:bas\s+sun\s+lo|mood\s+off|dil\s+halka|thak\s+gaya|thak\s+gayi|bura\s+lag\s+raha|vent\s+karna|share\s+karna\s+tha)\b", re.I)
_EXPLAIN_REQ_RE = re.compile(r"\b(?:explain|samjhao|difference\s+between|kyu\s+hota|how\s+does|meaning\s+of|matlab\s+kya)\b", re.I)
_ETIQUETTE_MAP: Tuple[Tuple[str, re.Pattern[str]], ...] = (
    ("apology", re.compile(r"\b(?:sorry|maaf|galti\s+ho\s+gayi|my\s+bad)\b", re.I)),
    ("gratitude", re.compile(r"\b(?:thank\s*you|thanks|thnx|ty\b|shukriya|dhanyawad)\b", re.I)),
    ("disagreement", re.compile(r"\b(?:nahi\s+galat|disagree|aisa\s+nhi|you\s+are\s+wrong|galat\s+bola)\b", re.I)),
    ("greeting", re.compile(r"^(?:hi+|hii+|hey+|hello+|namaste|gm|good\s*(?:morning|evening|afternoon))\b", re.I)),
    ("closure", re.compile(r"\b(?:bye+|byee+|good\s*night|gn\b|chalta\s+hu|baat\s+khatam|talk\s+later|leave\s+it)\b", re.I)),
)
_CORRECTION_RE = re.compile(r"\b(?:nahi\s+mera\s+matlab|i\s+meant|actually\s+i|galat\s+samjha|tumne\s+galat|not\s+that|correction|vo\s+nahi)\b", re.I)
_COMPLIMENT_RE = re.compile(r"\b(?:smart\s+ho|cute\s+ho|sweet\s+ho|best\s+ho|pretty|beautiful|tareef|hot\b|sexy)\b", re.I)
_RHETORICAL_RE = re.compile(r"\b(?:kya\s+hi\s+bolu|ab\s+kya\s+fayda|kaun\s+samjhega|who\s+even\s+cares)\b", re.I)


def _prune_state_dict(mapping: Dict[Any, Any]) -> None:
    if len(mapping) <= _MAX_STATE_ENTRIES:
        return
    if hasattr(mapping, "trim_to"):
        mapping.trim_to(_MAX_STATE_ENTRIES)
        return
    oldest = sorted(
        mapping.items(),
        key=lambda kv: float(kv[1].get("updated_ts", 0.0) if isinstance(kv[1], dict) else 0.0),
    )[: len(mapping) - _MAX_STATE_ENTRIES]
    for k, _ in oldest:
        mapping.pop(k, None)


def interpret_micro_response(text: str, *, last_bot_text: str = "") -> Dict[str, Any]:
    """Classify short acknowledgements ('hm', 'ok', '?', 'acha') without misreading mood."""
    raw = str(text or "").strip()
    low = raw.lower().strip(" .!")
    if not raw:
        return {"is_micro": True, "kind": "empty", "energy": "low", "allow_followup": False}
    if raw in ("?", "??", "???"):
        return {"is_micro": True, "kind": "confusion_ping", "energy": "curious", "allow_followup": True}
    if _MICRO_ACK_RE.match(raw):
        if low in ("hmm", "hm", "hmmm", "ok", "okk", "k", "kk"):
            kind = "low_energy_ack"
            energy = "low"
        elif "?" in raw or low in ("acha", "achha", "oh", "ohh"):
            kind = "reflective_ack"
            energy = "medium"
        else:
            kind = "warm_ack"
            energy = "medium"
        has_open_q = "?" in (last_bot_text or "")
        return {"is_micro": True, "kind": kind, "energy": energy, "allow_followup": has_open_q}
    return {"is_micro": False, "kind": "substantive", "energy": "normal", "allow_followup": True}


def detect_pragmatics_and_subtext(text: str, *, recent_history: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """Infer speech acts, subtext, sarcasm confidence, unfinished thoughts, and listening needs."""
    raw = " ".join(str(text or "").split())
    last_bot = ""
    for item in reversed(recent_history or ()):
        if str(item.get("role") or "") in ("anshika", "assistant", "bot"):
            last_bot = str(item.get("text") or "")
            break

    micro = interpret_micro_response(raw, last_bot_text=last_bot)
    unfinished = bool(_UNFINISHED_RE.search(raw))
    delayed_ctx = bool(_DELAYED_CTX_RE.search(raw))
    surprise = bool(_SURPRISE_RE.search(raw))
    rhetorical = bool(_RHETORICAL_RE.search(raw))
    correction = bool(_CORRECTION_RE.search(raw))

    sarcasm_conf = 0.78 if _SARCASM_CUE_RE.search(raw) else 0.12
    subtext = "normal"
    if unfinished:
        subtext = "hesitant_or_unfinished"
    elif rhetorical:
        subtext = "rhetorical_vent"
    elif sarcasm_conf >= 0.65:
        subtext = "possible_sarcasm"
    elif delayed_ctx:
        subtext = "delayed_callback"

    etiquette = "statement"
    for label, pat in _ETIQUETTE_MAP:
        if pat.search(raw):
            etiquette = label
            break

    if etiquette == "closure":
        dialogue_act = "closure"
    elif etiquette in ("apology", "gratitude", "disagreement", "greeting"):
        dialogue_act = etiquette
    elif rhetorical:
        dialogue_act = "rhetorical_question"
    elif "?" in raw and len(raw.split()) >= 3:
        dialogue_act = "direct_question"
    elif re.search(r"\b(?:batao|bata|tell\s+me|should\s+we|let\s*us|chalo)\b", raw, re.I):
        dialogue_act = "request_or_suggestion"
    elif micro["is_micro"]:
        dialogue_act = micro["kind"]
    else:
        dialogue_act = "share_update"

    # Listening vs Advice vs Explanation selector (V3 #6 / V5 #17)
    if dialogue_act == "closure":
        empathy_mode = "graceful_closure"
        ask_before_advice = False
    elif _VENT_LISTENING_RE.search(raw) and not _ADVICE_ASK_RE.search(raw):
        empathy_mode = "listen_first"
        ask_before_advice = True
    elif _EXPLAIN_REQ_RE.search(raw):
        empathy_mode = "explanation"
        ask_before_advice = False
    elif _ADVICE_ASK_RE.search(raw):
        empathy_mode = "practical_advice"
        ask_before_advice = False
    else:
        empathy_mode = "casual_dialogue"
        ask_before_advice = False

    return {
        "micro": micro,
        "dialogue_act": dialogue_act,
        "etiquette": etiquette,
        "subtext": subtext,
        "unfinished": unfinished,
        "delayed_callback": delayed_ctx,
        "surprise": surprise,
        "sarcasm_confidence": sarcasm_conf,
        "correction_detected": correction,
        "empathy_mode": empathy_mode,
        "ask_before_advice": ask_before_advice,
        "answer_first": dialogue_act in ("direct_question", "request_or_suggestion") or empathy_mode == "explanation",
    }


def extract_message_coverage_items(text: str) -> List[Dict[str, str]]:
    """Decompose multi-clause / multi-question user input into traceable coverage requirements."""
    raw = " ".join(str(text or "").split())
    if not raw:
        return []
    chunks = re.split(r"(?<=[?!.])\s+|\s+(?:and\s+also|aur\s+batao|aur\s+ek\s+baat|plus)\s+", raw, flags=re.I)
    items: List[Dict[str, str]] = []
    seen = set()
    for ch in chunks:
        c = ch.strip(" ,;")
        if len(c) < 2:
            continue
        low = c.lower()
        if low in seen:
            continue
        seen.add(low)
        kind = "question" if ("?" in c or re.search(r"\b(?:kya|kyu|kaise|kab|kahan|kaun|what|why|how|when)\b", low)) else "statement"
        items.append({"clause": c[:120], "kind": kind})
        if len(items) >= 5:
            break
    return items


def _pending_tokens(q: str) -> set:
    return {w for w in re.findall(r"[a-z0-9\u0900-\u097f]{2,}", str(q or "").lower()) if w not in {"kya", "hai", "ho", "the", "is", "are", "you", "me", "to", "a", "of", "in"}}


def _is_paraphrase_pending(a: str, b: str) -> bool:
    if a.strip().lower() == b.strip().lower():
        return True
    ta, tb = _pending_tokens(a), _pending_tokens(b)
    if not ta or not tb:
        return False
    return (len(ta & tb) / len(ta | tb)) >= 0.60


def update_topic_thread_state(
    user_id: int,
    chat_id: int,
    *,
    topic: str,
    text: str,
    coverage_items: List[Dict[str, str]],
    now_ts: Optional[float] = None,
    bot_id: Any = None,
) -> Dict[str, Any]:
    """Maintain independent bot-scoped topic threads, focus cues, silence gaps & pending unresolved questions."""
    key = (str(bot_id or "main"), int(user_id or 0), int(chat_id or 0))
    now = float(now_ts if now_ts is not None else time.time())
    focus_req = bool(re.search(r"\b(?:sirf\s+isi\s+pe|stay\s+on\s+this|focus\s+on|is\s+topic\s+pe)\b", text or "", re.I))
    switch_req = bool(re.search(r"\b(?:by\s+the\s+way|waise\s+ek\s+baat|chodo\s+ye\s+batao|topic\s+change|btw)\b", text or "", re.I))

    with _THREAD_LOCK:
        st = _TOPIC_THREADS.get(key)
        if st is None:
            st = {
                "active_topic": topic,
                "threads": [],
                "pending_questions": [],
                "focus_mode": False,
                "last_turn_ts": now,
                "updated_ts": now,
            }
            _TOPIC_THREADS[key] = st

        silence_gap_s = max(0.0, now - float(st.get("last_turn_ts") or now))
        recovery_after_silence = silence_gap_s >= 6 * 3600.0
        prev_topic = str(st.get("active_topic") or "daily_routine")
        if focus_req:
            st["focus_mode"] = True
        elif switch_req:
            st["focus_mode"] = False

        if topic and topic != prev_topic:
            if prev_topic not in st["threads"]:
                st["threads"].append(prev_topic)
                st["threads"] = st["threads"][-5:]
            st["active_topic"] = topic

        # Expire stale pending questions older than 30 minutes (T3-10)
        pq_meta = st.setdefault("pending_questions_meta", [])
        pq_meta = [m for m in pq_meta if (now - float(m.get("ts") or 0.0)) <= 1800.0]
        for item in coverage_items:
            if item["kind"] == "question":
                qtxt = item["clause"][:180]
                if not any(_is_paraphrase_pending(qtxt, m.get("text", "")) for m in pq_meta):
                    pq_meta.append({"text": qtxt, "ts": now})
                    pq_meta = pq_meta[-4:]
        st["pending_questions_meta"] = pq_meta
        st["pending_questions"] = [m["text"] for m in pq_meta]

        st["last_turn_ts"] = now
        st["updated_ts"] = now
        _prune_state_dict(_TOPIC_THREADS)
        return {
            "active_topic": st["active_topic"],
            "previous_topic": prev_topic,
            "topic_switched": prev_topic != st["active_topic"],
            "focus_mode": bool(st["focus_mode"]),
            "silence_gap_s": round(silence_gap_s, 1),
            "recovery_after_silence": recovery_after_silence,
            "pending_questions": list(st["pending_questions"]),
            "recent_threads": list(st["threads"]),
        }


def resolve_pending_questions(user_id: int, chat_id: int, *, bot_id: Any = None, reply_text: str = "") -> None:
    """Clear fulfilled pending questions after a response was delivered/verified (T3-10)."""
    key = (str(bot_id or "main"), int(user_id or 0), int(chat_id or 0))
    with _THREAD_LOCK:
        st = _TOPIC_THREADS.get(key)
        if st:
            if not reply_text:
                st["pending_questions"] = []
                st["pending_questions_meta"] = []
            else:
                # Keep only questions that clearly share zero tokens with a short non-answer; clear addressed ones
                r_toks = _pending_tokens(reply_text)
                if len(r_toks) >= 2:
                    st["pending_questions"] = []
                    st["pending_questions_meta"] = []


def _curiosity_key(user_id: int, *, bot_id: Any = None, chat_id: int = 0) -> Any:
    if bot_id is None and not chat_id:
        return int(user_id or 0)
    return (str(bot_id or "main"), int(user_id or 0), int(chat_id or 0))


def evaluate_curiosity_budget(
    user_id: int,
    *,
    dialogue_act: str,
    allow_followup: bool,
    now_ts: Optional[float] = None,
    bot_id: Any = None,
    chat_id: int = 0,
    consume: bool = True,
) -> Dict[str, Any]:
    """Prevent excessive follow-up questions across rapid consecutive turns (V5 #2, V6 #78, T3-10)."""
    key = _curiosity_key(user_id, bot_id=bot_id, chat_id=chat_id)
    now = float(now_ts if now_ts is not None else time.time())
    if not allow_followup or dialogue_act in ("closure", "low_energy_ack"):
        return {"allow_followup_question": False, "reason": "pacing_or_closure"}

    with _THREAD_LOCK:
        dq = _CURIOSITY_WINDOW.setdefault(key, deque(maxlen=6))
        # T3-10: Drop expired (>240s) and clamp/drop invalid future timestamps
        valid_ts = [min(ts, now) for ts in dq if (now - min(ts, now)) <= 240.0 and ts <= (now + 5.0)]
        dq.clear()
        dq.extend(valid_ts)
        recent_q_asks = len(dq)
        allowed = recent_q_asks < 2
        if consume and allowed and dialogue_act not in ("direct_question",):
            dq.append(now)
    return {"allow_followup_question": allowed, "recent_followups_4m": recent_q_asks}


def record_curiosity_followup_delivered(
    user_id: int,
    *,
    reply_text: str,
    bot_id: Any = None,
    chat_id: int = 0,
    now_ts: Optional[float] = None,
) -> bool:
    """Consume curiosity budget only after a delivered reply actually asks a follow-up question (T3-10)."""
    if not reply_text or "?" not in str(reply_text):
        return False
    key = _curiosity_key(user_id, bot_id=bot_id, chat_id=chat_id)
    now = float(now_ts if now_ts is not None else time.time())
    with _THREAD_LOCK:
        dq = _CURIOSITY_WINDOW.setdefault(key, deque(maxlen=6))
        while dq and (now - dq[0]) > 240.0:
            dq.popleft()
        dq.append(now)
    return True


def evaluate_social_context(
    user_id: int,
    chat_id: int,
    text: str,
    *,
    relationship_level: str = "unknown",
    comfort_state: str = "neutral",
    is_group: bool = False,
    mentioned_bot: bool = True,
    is_reply_to_bot: bool = False,
    sender_name: str = "User",
    quoted_sender_name: str = "",
    attachment_type: str = "",
) -> Dict[str, Any]:
    """Track contextual formality, compliment appropriateness, group attribution & reply participation."""
    key = (int(user_id or 0), int(chat_id or 0))
    raw = str(text or "")
    formal_cue = bool(re.search(r"\b(?:aap|ji\b|sir|madam|please|kindly|kripaya)\b", raw, re.I))
    casual_cue = bool(re.search(r"\b(?:tu\b|tum\b|yaar|yrr|bro|bhai|oye|abe)\b", raw, re.I))

    with _THREAD_LOCK:
        prev_reg = _FORMALITY_MEMORY.get(key, "neutral_polite")
        if formal_cue and not casual_cue:
            reg = "polite_formal"
        elif casual_cue and relationship_level in ("friend", "close_friend", "best_friend"):
            reg = "warm_casual"
        else:
            reg = prev_reg
        _FORMALITY_MEMORY[key] = reg

    compliment_present = bool(_COMPLIMENT_RE.search(raw))
    allow_warm_compliment = bool(relationship_level in ("friend", "close_friend", "best_friend") and comfort_state == "comfortable")
    allow_light_teasing = bool(relationship_level in ("close_friend", "best_friend") and comfort_state == "comfortable" and not is_group)

    should_participate = True
    if is_group and not (mentioned_bot or is_reply_to_bot):
        should_participate = False

    if quoted_sender_name and quoted_sender_name.lower() != sender_name.lower():
        attribution_note = f"Speaker {sender_name} replied to {quoted_sender_name}"
    else:
        attribution_note = f"Direct message from {sender_name}"
    if attachment_type:
        attribution_note += f" with {attachment_type} attachment"

    return {
        "register": reg,
        "compliment_present": compliment_present,
        "allow_warm_compliment": allow_warm_compliment,
        "allow_light_teasing": allow_light_teasing,
        "should_participate": should_participate,
        "attribution_note": attribution_note,
        "attachment_type": attachment_type or "",
    }
