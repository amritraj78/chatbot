"""Per-User Reaction Frequency, Cooldown, Duplicate & Opt-Out State Manager (Master V2 Part 5)."""

from __future__ import annotations

import re
import time
from collections import deque
from typing import Any, Deque, Dict, Optional, Tuple
from nexichat.utils.cache_utils import BoundedDict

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
        self._user_history: Dict[Tuple[int, int], Deque[float]] = {}
        self._reacted_messages: BoundedDict[Tuple[int, int, int], bool] = BoundedDict(max_size=5000)
        self._user_disabled: BoundedDict[Tuple[int, int], bool] = BoundedDict(max_size=10000)

    def set_user_enabled(self, user_id: int, enabled: bool, *, bot_id: int = 0) -> None:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        if not uid:
            return
        key = (bid, uid)
        if enabled:
            self._user_disabled.pop(key, None)
        else:
            self._user_disabled[key] = True
        try:
            from nexichat.database.annotation_store import annotation_store
            annotation_store.set_reaction_preference(uid, enabled, bot_id=bid)
        except TypeError:
            try:
                from nexichat.database.annotation_store import annotation_store
                annotation_store.set_reaction_preference(uid, enabled)
            except Exception:
                pass
        except Exception:
            pass

    def is_user_enabled(self, user_id: int, *, bot_id: int = 0) -> bool:
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        key = (bid, uid)
        if key in self._user_disabled:
            return False
        try:
            from nexichat.database.annotation_store import annotation_store
            try:
                pref = annotation_store.get_reaction_preference(uid, bot_id=bid)
            except TypeError:
                pref = annotation_store.get_reaction_preference(uid)
            if pref is False:
                self._user_disabled[key] = True
                return False
        except Exception:
            pass
        return True

    def clear_user_state(self, user_id: int, *, bot_id: Optional[int] = None) -> None:
        uid = int(user_id or 0)
        if bot_id is not None:
            bid = int(bot_id or 0)
            key = (bid, uid)
            self._user_history.pop(key, None)
            self._user_disabled.pop(key, None)
            for rk in [rk for rk in list(self._reacted_messages) if rk[0] == bid and rk[1] == uid]:
                self._reacted_messages.pop(rk, None)
            return
        for k in [k for k in list(self._user_history.keys()) if k[1] == uid]:
            self._user_history.pop(k, None)
        for k in [k for k in list(self._user_disabled.keys()) if k[1] == uid]:
            self._user_disabled.pop(k, None)
        for rk in [rk for rk in list(self._reacted_messages) if rk[1] == uid]:
            self._reacted_messages.pop(rk, None)

    def has_reacted(self, chat_id: int, message_id: int, *, bot_id: int = 0) -> bool:
        return (int(bot_id or 0), int(chat_id or 0), int(message_id or 0)) in self._reacted_messages

    def _prune_window(self, user_id: int, now: float, window_seconds: float, *, bot_id: int = 0) -> Deque[float]:
        key = (int(bot_id or 0), int(user_id or 0))
        hist = self._user_history.setdefault(key, deque(maxlen=32))
        while hist and (now - hist[0]) > window_seconds:
            hist.popleft()
        if len(self._user_history) > 2000:
            for old_key in list(self._user_history.keys())[:200]:
                if old_key != key:
                    self._user_history.pop(old_key, None)
        return hist

    def check_rate_limit(self, user_id: int, now: float, policy: Dict[str, Any], *, bot_id: int = 0) -> Optional[str]:
        """Return a block reason string if cooldown or window cap is hit, else None."""
        uid = int(user_id or 0)
        bid = int(bot_id or 0)
        win = float(policy.get("window_seconds", 300.0))
        cd = float(policy.get("cooldown_seconds", 45.0))
        cap = int(policy.get("max_per_user_window", 3))
        hist = self._prune_window(uid, now, win, bot_id=bid)
        if hist and (now - hist[-1]) < cd:
            return "cooldown_active"
        if len(hist) >= cap:
            return "window_rate_limited"
        return None

    def record_sent(self, user_id: int, chat_id: int, message_id: int, emoji: str, now: Optional[float] = None, window_seconds: float = 300.0, *, bot_id: int = 0) -> None:
        ts = float(now if now is not None else time.time())
        uid = int(user_id or 0)
        cid = int(chat_id or 0)
        mid = int(message_id or 0)
        bid = int(bot_id or 0)
        self._reacted_messages[(bid, cid, mid)] = True
        self._prune_window(uid, ts, window_seconds, bot_id=bid).append(ts)
        try:
            from nexichat.database.annotation_store import annotation_store
            annotation_store.record_reaction(
                user_id=uid,
                chat_id=cid,
                message_id=mid,
                emoji=emoji,
                ts=ts,
                bot_id=bid,
            )
        except Exception:
            pass
