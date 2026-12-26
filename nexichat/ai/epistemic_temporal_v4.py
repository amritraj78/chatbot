"""Knowledge Confidence, Temporal Event Timeline, Focus Mode & Topic Expertise Router (Master V4)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

_IST = timezone(timedelta(hours=5, minutes=30))

_TEMPORAL_PATTERNS = (
    ("today", re.compile(r"\b(?:today|aaj(?!\s+kal\b))\b", re.I), 0),
    ("day_after_tomorrow", re.compile(r"\b(?:day\s+after\s+tomorrow|parso\b.*\b(?:mile\w*|exam|paper|hai|hoga|hogi|jaana|jaunga|jaungi|karunga|karungi|aaunga|aaungi|milenge))\b", re.I), 2),
    ("day_before_yesterday", re.compile(r"\b(?:day\s+before\s+yesterday|parso\b.*\b(?:raat|shaam|subah|tha|thi|the|hua|hui|gaya|gayi|dekha|mila|kiya))\b", re.I), -2),
    ("yesterday", re.compile(r"\b(?:yesterday|beete\s+kal|kal\s+(?:raat|shaam|subah|din)\b(?!.*\b(?:hoga|hogi|jaunga|karunga|milenge|milega)\b)|kal\b.*\b(?:tha|thi|the|hua|hui|gaya|gayi|dekha|mila|mili|kiya|khaya|soya|aaya|aayi))\b", re.I), -1),
    ("tomorrow", re.compile(r"\b(?:tomorrow|kal\b.*\b(?:mile\w*|exam|paper|hoga|hogi|jaana|jaunga|jaungi|karunga|karungi|aaunga|aaungi|milenge|subah\s+mil|hai))\b", re.I), 1),
    ("last_week", re.compile(r"\b(?:last\s+week|pichle\s+hafte|pichhle\s+hafte)\b", re.I), -7),
)

_TECH_STEM_RE = re.compile(
    r"\b(?:python|javascript|sql|docker|physics|chemistry|maths|calculus|integral|algorithm|"
    r"jee|neet|theorem|equation|api|bug|error|code|compile|linux)\b",
    re.I,
)
_FACTUAL_RE = re.compile(
    r"\b(?:capital\s+of|who\s+invented|when\s+was|population|gdp|formula\s+for|definition\s+of|"
    r"kitne\s+baje|kya\s+hota\s+hai|full\s+form)\b",
    re.I,
)


def evaluate_knowledge_confidence(
    query: str,
    *,
    retrieved_facts: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Classify epistemic confidence into verified, uncertain, or unknown to avoid unsupported claims."""
    q = " ".join(str(query or "").split()).strip()
    facts: list[str] = []
    for f in (retrieved_facts or ()):
        if isinstance(f, dict):
            ftxt = str(f.get("text") or f.get("content") or f.get("answer") or f.get("fact") or "").strip()
        else:
            ftxt = str(f or "").strip()
        if ftxt:
            facts.append(ftxt)
    _volatile = bool(re.search(r"\b(?:exact\s+price|live\s+score|today'?s\s+news|current\s+weather|abhi\s+ka\s+rate)\b", q, re.I))
    _stop = {"what", "is", "the", "of", "in", "a", "an", "to", "for", "and", "or", "kya", "hai", "ka", "ki", "ke", "me", "mein", "se", "ho", "hu", "ko", "how", "when", "who", "where"}
    q_toks = {w for w in re.findall(r"[a-z0-9\u0900-\u097f]{2,}", q.lower()) if w not in _stop}
    relevant_facts = [
        ft for ft in facts
        if not q_toks or bool(q_toks & {w for w in re.findall(r"[a-z0-9\u0900-\u097f]{2,}", ft.lower()) if w not in _stop})
    ]
    if _volatile and not relevant_facts:
        return {"status": "unknown", "confidence": 0.20, "allow_definitive_claim": False, "evidence_count": 0}
    if relevant_facts:
        return {"status": "verified", "confidence": 0.90, "allow_definitive_claim": True, "evidence_count": len(relevant_facts)}
    if _volatile:
        return {"status": "unknown", "confidence": 0.20, "allow_definitive_claim": False, "evidence_count": 0}
    if _FACTUAL_RE.search(q) or _TECH_STEM_RE.search(q):
        return {"status": "uncertain", "confidence": 0.60, "allow_definitive_claim": False, "evidence_count": 0}
    return {"status": "conversational", "confidence": 0.75, "allow_definitive_claim": True, "evidence_count": 0}


_BARE_FUTURE_KAL_RE = re.compile(
    r"\bkal\b.*\b(?:milte|milenge|bataunga|bataungi|karunga|karungi|jaunga|jaungi|dekhlenge|baat\s+karenge|aana|aaoge|chalenge)\b",
    re.I,
)
_BARE_FUTURE_PARSO_RE = re.compile(
    r"\bparso\b.*\b(?:milte|milenge|bataunga|bataungi|karunga|karungi|jaunga|jaungi|dekhlenge|baat\s+karenge|aana|aaoge|chalenge)\b",
    re.I,
)


def resolve_temporal_reference(text: str, *, anchor_ts: Optional[float] = None) -> Dict[str, Any]:
    """Resolve relative Hinglish/English time references in textual order with bare kal/parso support (T3-11)."""
    raw = str(text or "").strip()
    now_ts = float(anchor_ts if anchor_ts is not None else time.time())
    anchor_dt = datetime.fromtimestamp(now_ts, tz=_IST)
    cleaned_raw = re.sub(r"\baaj\s*kal\b", " ", raw, flags=re.IGNORECASE)

    matches = []
    for label, pat, delta_days in _TEMPORAL_PATTERNS:
        m = pat.search(cleaned_raw)
        if m:
            matches.append((m.start(), label, delta_days))
    if not matches:
        m_k = _BARE_FUTURE_KAL_RE.search(cleaned_raw)
        if m_k:
            matches.append((m_k.start(), "tomorrow", 1))
        m_p = _BARE_FUTURE_PARSO_RE.search(cleaned_raw)
        if m_p:
            matches.append((m_p.start(), "day_after_tomorrow", 2))

    if matches:
        matches.sort(key=lambda item: item[0])
        _, first_label, first_delta = matches[0]
        target_dt = anchor_dt + timedelta(days=first_delta)
        all_refs = [
            {
                "label": lbl,
                "offset_days": dlt,
                "target_date_ist": (anchor_dt + timedelta(days=dlt)).strftime("%Y-%m-%d"),
            }
            for _, lbl, dlt in matches
        ]
        return {
            "resolved": True,
            "label": first_label,
            "offset_days": first_delta,
            "target_date_ist": target_dt.strftime("%Y-%m-%d"),
            "anchor_date_ist": anchor_dt.strftime("%Y-%m-%d"),
            "references": all_refs,
        }

    # Bare ambiguous kal/parso without tense marker
    if re.search(r"\b(?:kal|parso)\b", cleaned_raw, re.I):
        return {
            "resolved": False,
            "label": "ambiguous",
            "offset_days": None,
            "target_date_ist": None,
            "anchor_date_ist": anchor_dt.strftime("%Y-%m-%d"),
            "references": [],
        }

    return {
        "resolved": False,
        "label": "unspecified",
        "offset_days": 0,
        "target_date_ist": None,
        "anchor_date_ist": anchor_dt.strftime("%Y-%m-%d"),
        "references": [],
    }


def route_topic_expertise(text: str, *, intent_tags: Sequence[str] = ()) -> Dict[str, Any]:
    """Route queries to the suitable answer strategy (technical_structured, factual_concise, or casual_conversational)."""
    raw = str(text or "").strip()
    intents = set(intent_tags or ())
    if _TECH_STEM_RE.search(raw):
        return {"route": "technical_structured", "verify_completeness": True, "prefer_concise_steps": True}
    if _FACTUAL_RE.search(raw) or "multi_question" in intents:
        return {"route": "factual_concise", "verify_completeness": True, "prefer_concise_steps": False}
    return {"route": "casual_conversational", "verify_completeness": False, "prefer_concise_steps": False}


class ConversationFocusManager:
    """Tracks per-user active focus topic when the user wants an uninterrupted deep dive."""

    def __init__(self) -> None:
        self._focus_by_user: Dict[Any, Dict[str, Any]] = {}

    @staticmethod
    def _key(user_id: int, bot_id: int = 0) -> Any:
        bid = int(bot_id or 0)
        uid = int(user_id or 0)
        return (bid, uid) if bid else uid

    def set_focus(self, user_id: int, topic: str, *, now_ts: Optional[float] = None, bot_id: int = 0) -> Dict[str, Any]:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        k = self._key(uid, bid)
        clean = " ".join(str(topic or "").split()).strip()[:80]
        state = {"topic": clean, "active": bool(clean), "updated_at": float(now_ts if now_ts is not None else time.time())}
        if uid:
            if len(self._focus_by_user) > 2000:
                for old_k in list(self._focus_by_user.keys())[:250]:
                    if old_k != k:
                        self._focus_by_user.pop(old_k, None)
            self._focus_by_user[k] = state
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "focus_topic", f"{clean}||{int(state['updated_at'])}" if clean else "", bot_id=bid)
            except Exception:
                pass
        return state

    def get_focus(self, user_id: int, *, bot_id: int = 0) -> Optional[Dict[str, Any]]:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        k = self._key(uid, bid)
        st = self._focus_by_user.get(k)
        if st is None and uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                stored = annotation_store.get_user_pref(uid, "focus_topic", bot_id=bid)
                if stored:
                    if "||" in stored:
                        _t_part, _ts_part = stored.rsplit("||", 1)
                        try:
                            _stored_ts = float(_ts_part)
                        except (TypeError, ValueError):
                            _stored_ts = time.time()
                        st = {"topic": _t_part.strip(), "active": bool(_t_part.strip()), "updated_at": _stored_ts}
                    else:
                        st = {"topic": stored, "active": True, "updated_at": time.time()}
                    self._focus_by_user[k] = st
            except Exception:
                pass
        if st and st.get("active"):
            # A38: Expire stale focus mode after 24 hours automatically
            if (time.time() - float(st.get("updated_at") or 0.0)) > 86400.0:
                self._focus_by_user.pop(k, None)
                return None
            return dict(st)
        return None

    def clear_user(self, user_id: int, *, bot_id: Optional[int] = 0) -> None:
        uid = int(user_id or 0)
        if bot_id is None:
            self._focus_by_user.pop(uid, None)
            for k in [k for k in list(self._focus_by_user.keys()) if isinstance(k, tuple) and len(k) == 2 and k[1] == uid]:
                self._focus_by_user.pop(k, None)
            return
        bid = int(bot_id or 0)
        self._focus_by_user.pop(self._key(uid, bid), None)
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "focus_topic", "", bot_id=bid)
            except Exception:
                pass


conversation_focus_manager = ConversationFocusManager()


_FOCUS_SET_RE = re.compile(
    r"(?:(?:sirf|only)\s+(.{2,60}?)\s+(?:pe|par|ke\s+baare\s+mein)\s+(?:focus|baat)|"
    r"focus\s+(?:on|karo)\s+(.{2,60}?)(?:[.!?]|$)|"
    r"let'?s\s+stick\s+to\s+(.{2,60}?)(?:[.!?]|$))",
    re.I,
)
_FOCUS_CLEAR_RE = re.compile(
    r"\b(?:focus\s+off|exit\s+focus|stop\s+focus|normal\s+baat\s+karo|topic\s+change\s+karo)\b",
    re.I,
)
_SUMMARY_REQ_RE = re.compile(
    r"\b(?:summarize|summary\s+batao|recap\s+do|recap\s+batao|ab\s+tak\s+kya\s+baat\s+hui|"
    r"kal\s+kya\s+baat\s+hui\s+thi|short\s+recap)\b",
    re.I,
)
_FMT_LIST_RE = re.compile(r"\b(?:bullet\s*points?|points?\s+me|list\s+me|point\s+wise)\b", re.I)
_FMT_CONCISE_RE = re.compile(r"\b(?:short\s+me|brief\s+me|concise|zyada\s+lamba\s+mat|chhota\s+reply)\b", re.I)
_FMT_PARA_RE = re.compile(r"\b(?:paragraph\s+me|detail\s+me\s+likho|detailed\s+paragraph)\b", re.I)
_FMT_DEFAULT_RE = re.compile(r"\b(?:normal\s+style|default\s+format|jaise\s+pehle\s+bolti\s+thi)\b", re.I)


def detect_focus_mode_command(text: str) -> Optional[Dict[str, str]]:
    """Detect natural user requests to enter or exit Conversation Focus Mode."""
    raw = " ".join(str(text or "").split()).strip()
    if not raw:
        return None
    if _FOCUS_CLEAR_RE.search(raw):
        return {"action": "clear", "topic": ""}
    m = _FOCUS_SET_RE.search(raw)
    if m:
        topic = next((g.strip(" .!?,-") for g in m.groups() if g and g.strip()), "")
        if topic:
            return {"action": "set", "topic": topic[:80]}
    return None


def detect_summary_request(text: str) -> bool:
    """Detect explicit on-demand conversation recap or summary requests."""
    raw = " ".join(str(text or "").split()).strip()
    return bool(raw and _SUMMARY_REQ_RE.search(raw))


class UserFormatPreferenceStore:
    """Tracks per-user response formatting feedback (concise, list, paragraph, default)."""

    def __init__(self) -> None:
        self._prefs: Dict[Any, str] = {}

    @staticmethod
    def _key(user_id: int, bot_id: int = 0) -> Any:
        bid = int(bot_id or 0)
        uid = int(user_id or 0)
        return (bid, uid) if bid else uid

    def detect_and_update(self, user_id: int, text: str, *, bot_id: int = 0) -> str:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        k = self._key(uid, bid)
        raw = " ".join(str(text or "").split()).strip()
        detected: Optional[str] = None
        _neg_list = bool(re.search(r"\b(?:list|points?|bullet\s*points?)\b[^.!?]{0,20}\b(?:mat|nahi|nhi|no|not|chahiye\s+nahi|don'?t)\b", raw, re.I))
        _neg_para = bool(re.search(r"\b(?:paragraph|detail)\b[^.!?]{0,20}\b(?:mat|nahi|nhi|no|not|chahiye\s+nahi|don'?t)\b", raw, re.I))
        _neg_concise = bool(re.search(r"\b(?:short\s+me|brief\s+me|concise)\b[^.!?]{0,20}\b(?:mat|nahi|nhi|no|not|don'?t)\b", raw, re.I))
        if raw:
            if _FMT_DEFAULT_RE.search(raw):
                detected = "default"
            elif _FMT_LIST_RE.search(raw) and not _neg_list:
                detected = "list"
            elif _FMT_CONCISE_RE.search(raw) and not _neg_concise:
                detected = "concise"
            elif _FMT_PARA_RE.search(raw) and not _neg_para:
                detected = "paragraph"
        if uid and detected is not None:
            if len(self._prefs) > 2000:
                for old_k in list(self._prefs.keys())[:250]:
                    if old_k != k:
                        self._prefs.pop(old_k, None)
            self._prefs[k] = detected
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "format_pref", "" if detected == "default" else detected, bot_id=bid)
            except Exception:
                pass
        return self.get_preference(uid, bot_id=bid)

    def get_preference(self, user_id: int, *, bot_id: int = 0) -> str:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        k = self._key(uid, bid)
        if k in self._prefs:
            return self._prefs[k]
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                stored = annotation_store.get_user_pref(uid, "format_pref", bot_id=bid)
                if stored:
                    self._prefs[k] = stored
                    return stored
            except Exception:
                pass
        return "default"

    def clear_user(self, user_id: int, *, bot_id: Optional[int] = 0) -> None:
        uid = int(user_id or 0)
        if bot_id is None:
            self._prefs.pop(uid, None)
            for k in [k for k in list(self._prefs.keys()) if isinstance(k, tuple) and len(k) == 2 and k[1] == uid]:
                self._prefs.pop(k, None)
            return
        bid = int(bot_id or 0)
        self._prefs.pop(self._key(uid, bid), None)
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "format_pref", "", bot_id=bid)
            except Exception:
                pass


user_format_preferences = UserFormatPreferenceStore()
