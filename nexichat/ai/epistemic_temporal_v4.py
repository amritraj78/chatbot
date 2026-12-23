"""Knowledge Confidence, Temporal Event Timeline, Focus Mode & Topic Expertise Router (Master V4)."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Sequence

_IST = timezone(timedelta(hours=5, minutes=30))

_TEMPORAL_PATTERNS = (
    ("today", re.compile(r"\b(?:today|aaj)\b", re.I), 0),
    ("yesterday", re.compile(r"\b(?:yesterday|kal\s+(?:raat|shaam|subah|din)|beete\s+kal)\b", re.I), -1),
    ("day_after_tomorrow", re.compile(r"\b(?:day\s+after\s+tomorrow|parso\s+(?:mile|exam|paper|hai|hoga|jaana|milenge))\b", re.I), 2),
    ("day_before_yesterday", re.compile(r"\b(?:day\s+before\s+yesterday|parso\s+(?:raat|shaam|subah|tha|hua)?)\b", re.I), -2),
    ("tomorrow", re.compile(r"\b(?:tomorrow|kal\s+(?:mile|exam|paper|subah\s+mil))\b", re.I), 1),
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
    facts = [str(f).strip() for f in (retrieved_facts or ()) if str(f).strip()]
    if facts:
        return {"status": "verified", "confidence": 0.90, "allow_definitive_claim": True, "evidence_count": len(facts)}
    if re.search(r"\b(?:exact\s+price|live\s+score|today'?s\s+news|current\s+weather|abhi\s+ka\s+rate)\b", q, re.I):
        return {"status": "unknown", "confidence": 0.20, "allow_definitive_claim": False, "evidence_count": 0}
    if _FACTUAL_RE.search(q) or _TECH_STEM_RE.search(q):
        return {"status": "uncertain", "confidence": 0.60, "allow_definitive_claim": False, "evidence_count": 0}
    return {"status": "conversational", "confidence": 0.75, "allow_definitive_claim": True, "evidence_count": 0}


def resolve_temporal_reference(text: str, *, anchor_ts: Optional[float] = None) -> Dict[str, Any]:
    """Resolve relative Hinglish/English time references (aaj, kal, parso, last week) against IST anchor."""
    raw = str(text or "").strip()
    now_ts = float(anchor_ts if anchor_ts is not None else time.time())
    anchor_dt = datetime.fromtimestamp(now_ts, tz=_IST)
    for label, pat, delta_days in _TEMPORAL_PATTERNS:
        if pat.search(raw):
            target_dt = anchor_dt + timedelta(days=delta_days)
            return {
                "resolved": True,
                "label": label,
                "offset_days": delta_days,
                "target_date_ist": target_dt.strftime("%Y-%m-%d"),
                "anchor_date_ist": anchor_dt.strftime("%Y-%m-%d"),
            }
    return {
        "resolved": False,
        "label": "unspecified",
        "offset_days": 0,
        "target_date_ist": anchor_dt.strftime("%Y-%m-%d"),
        "anchor_date_ist": anchor_dt.strftime("%Y-%m-%d"),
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
        self._focus_by_user: Dict[int, Dict[str, Any]] = {}

    def set_focus(self, user_id: int, topic: str, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
        uid = int(user_id or 0)
        clean = " ".join(str(topic or "").split()).strip()[:80]
        state = {"topic": clean, "active": bool(clean), "updated_at": float(now_ts if now_ts is not None else time.time())}
        if uid:
            if len(self._focus_by_user) > 2000:
                for old_k in list(self._focus_by_user.keys())[:250]:
                    if old_k != uid:
                        self._focus_by_user.pop(old_k, None)
            self._focus_by_user[uid] = state
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "focus_topic", clean)
            except Exception:
                pass
        return state

    def get_focus(self, user_id: int) -> Optional[Dict[str, Any]]:
        uid = int(user_id or 0)
        st = self._focus_by_user.get(uid)
        if st is None and uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                stored = annotation_store.get_user_pref(uid, "focus_topic")
                if stored:
                    st = {"topic": stored, "active": True, "updated_at": time.time()}
                    self._focus_by_user[uid] = st
            except Exception:
                pass
        if st and st.get("active"):
            # A38: Expire stale focus mode after 24 hours automatically
            if (time.time() - float(st.get("updated_at") or 0.0)) > 86400.0:
                self._focus_by_user.pop(uid, None)
                return None
            return dict(st)
        return None

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id or 0)
        self._focus_by_user.pop(uid, None)
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "focus_topic", "")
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
        self._prefs: Dict[int, str] = {}

    def detect_and_update(self, user_id: int, text: str) -> str:
        uid = int(user_id or 0)
        raw = " ".join(str(text or "").split()).strip()
        detected: Optional[str] = None
        if raw:
            if _FMT_DEFAULT_RE.search(raw):
                detected = "default"
            elif _FMT_LIST_RE.search(raw):
                detected = "list"
            elif _FMT_CONCISE_RE.search(raw):
                detected = "concise"
            elif _FMT_PARA_RE.search(raw):
                detected = "paragraph"
        if uid and detected is not None:
            if len(self._prefs) > 2000:
                for old_k in list(self._prefs.keys())[:250]:
                    if old_k != uid:
                        self._prefs.pop(old_k, None)
            self._prefs[uid] = detected
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "format_pref", "" if detected == "default" else detected)
            except Exception:
                pass
        return self.get_preference(uid)

    def get_preference(self, user_id: int) -> str:
        uid = int(user_id or 0)
        if uid in self._prefs:
            return self._prefs[uid]
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                stored = annotation_store.get_user_pref(uid, "format_pref")
                if stored:
                    self._prefs[uid] = stored
                    return stored
            except Exception:
                pass
        return "default"

    def clear_user(self, user_id: int) -> None:
        uid = int(user_id or 0)
        self._prefs.pop(uid, None)
        if uid > 0:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_user_pref(uid, "format_pref", "")
            except Exception:
                pass


user_format_preferences = UserFormatPreferenceStore()
