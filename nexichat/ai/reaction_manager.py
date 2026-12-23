"""Per-User Reaction Frequency, Cooldown, Duplicate & Opt-Out State Manager (Master V2 Part 5)."""

from __future__ import annotations

import re
import time
from collections import deque
from typing import Any, Deque, Dict, Optional, Set, Tuple

_OPT_OUT_RE = re.compile(
    r"\b(?:reaction\s+mat\s+do|reactions?\s+band\s+kar|stop\s+reacting|don'?t\s+react|no\s+reactions?)\b",
    re.I,
)
_OPT_IN_RE = re.compile(
    r"\b(?:reaction\s+on\s+kar|enable\s+reactions?|you\s+can\s+react)\b",
    re.I,
)


def detect_reaction_preference_change(text: str) -> Optional[bool]:
    """Detect if the user explicitly asked to disable (False) or re-enable (True) automatic reactions."""
    raw = str(text or "").strip()
    if not raw:
        return None
    if _OPT_OUT_RE.search(raw):
        return False
    if _OPT_IN_RE.search(raw):
        return True
    return None


class ReactionManager:
    """Tracks per-user reaction frequency windows, cooldowns, duplicate guards, and opt-outs."""

    def __init__(self) -> None:
        self._user_history: Dict[int, Deque[float]] = {}
        self._reacted_messages: Set[Tuple[int, int]] = set()
        self._user_disabled: Set[int] = set()

    def set_user_enabled(self, user_id: int, enabled: bool) -> None:
        uid = int(user_id or 0)
        if not uid:
            return
        if enabled:
            self._user_disabled.discard(uid)
        else:
            self._user_disabled.add(uid)
        try:
            from nexichat.database.annotation_store import annotation_store
            annotation_store.set_reaction_preference(uid, enabled)
        except Exception:
            pass

    def is_user_enabled(self, user_id: int) -> bool:
        uid = int(user_id or 0)
        if uid in self._user_disabled:
            return False
        try:
            from nexichat.database.annotation_store import annotation_store
            pref = annotation_store.get_reaction_preference(uid)
            if pref is False:
                self._user_disabled.add(uid)
                return False
        except Exception:
            pass
        return True

    def clear_user_state(self, user_id: int) -> None:
        uid = int(user_id or 0)
        self._user_history.pop(uid, None)
        self._user_disabled.discard(uid)

    def has_reacted(self, chat_id: int, message_id: int) -> bool:
        return (int(chat_id or 0), int(message_id or 0)) in self._reacted_messages

    def _prune_window(self, user_id: int, now: float, window_seconds: float) -> Deque[float]:
        hist = self._user_history.setdefault(user_id, deque(maxlen=32))
        while hist and (now - hist[0]) > window_seconds:
            hist.popleft()
        if len(self._user_history) > 2000:
            for old_uid in list(self._user_history.keys())[:200]:
                if old_uid != user_id:
                    self._user_history.pop(old_uid, None)
        if len(self._reacted_messages) > 5000:
            self._reacted_messages = set(list(self._reacted_messages)[-2500:])
        return hist

    def check_rate_limit(self, user_id: int, now: float, policy: Dict[str, Any]) -> Optional[str]:
        """Return a block reason string if cooldown or window cap is hit, else None."""
        uid = int(user_id or 0)
        win = float(policy.get("window_seconds", 300.0))
        cd = float(policy.get("cooldown_seconds", 45.0))
        cap = int(policy.get("max_per_user_window", 3))
        hist = self._prune_window(uid, now, win)
        if hist and (now - hist[-1]) < cd:
            return "cooldown_active"
        if len(hist) >= cap:
            return "window_rate_limited"
        return None

    def record_sent(self, user_id: int, chat_id: int, message_id: int, emoji: str, now: Optional[float] = None, window_seconds: float = 300.0) -> None:
        ts = float(now if now is not None else time.time())
        uid = int(user_id or 0)
        cid = int(chat_id or 0)
        mid = int(message_id or 0)
        self._reacted_messages.add((cid, mid))
        self._prune_window(uid, ts, window_seconds).append(ts)
        try:
            from nexichat.database.annotation_store import annotation_store
            annotation_store.record_reaction(
                user_id=uid,
                chat_id=cid,
                message_id=mid,
                emoji=emoji,
                ts=ts,
            )
        except Exception:
            pass
