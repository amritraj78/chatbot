"""Bounded concurrency, per-user ordering, per-chat fairness, and crisis priority for AI replies (LOAD-1)."""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from collections import OrderedDict
from typing import Any, Awaitable, Callable, Dict, Optional

logger = logging.getLogger(__name__)

POLITE_BUSY_REPLY = "ek sec ruko na, abhi thoda zyada messages aa rahe hain — thodi der mein reply karti hoon 🙂"


def _env_int(name: str, default: int, *, lo: int = 1, hi: int = 2000) -> int:
    try:
        val = int((os.getenv(name) or str(default)).strip())
        return max(lo, min(hi, val))
    except Exception:
        return default


def compute_backoff_with_jitter(attempt: int, *, base_s: float = 0.5, cap_s: float = 12.0) -> float:
    """Exponential backoff with bounded jitter for provider rate limits (LOAD-1c)."""
    exp = min(cap_s, base_s * (2 ** max(0, int(attempt))))
    return round(exp * (0.75 + 0.5 * random.random()), 3)


class AILoadController:
    """
    Protects 0.1 CPU / 512MB RAM hosts under 100-200 concurrent users:
    - Global concurrency semaphore (AI_MAX_CONCURRENT, default 6)
    - Per-user FIFO serialization (AI_PER_USER_CONCURRENT, default 1)
    - Per-chat fairness cap (AI_MAX_PER_CHAT_INFLIGHT, default 2)
    - Bounded waiting queue (AI_MAX_QUEUE_DEPTH, default 64) with single rate-limited polite-busy reply
    - Bounded payload length (AI_MAX_PAYLOAD_CHARS, default 2000)
    - Immediate crisis bypass (never waits behind normal queue)
    - Live-traffic busy signal so background jobs yield to live replies
    """

    def __init__(self) -> None:
        self._loop_id: Optional[int] = None
        self._max_conc: int = 0
        self._global_sem: Optional[asyncio.Semaphore] = None
        self._user_locks: OrderedDict[Any, asyncio.Lock] = OrderedDict()
        self._chat_inflight: Dict[Any, int] = {}
        self._busy_reply_ts: OrderedDict[Any, float] = OrderedDict()
        self._waiting: int = 0
        self._in_flight: int = 0
        self._completed: int = 0
        self._rejected_busy: int = 0
        self._crisis_bypassed: int = 0

    def _ensure_loop_state(self) -> asyncio.Semaphore:
        loop = asyncio.get_running_loop()
        lid = id(loop)
        max_conc = _env_int("AI_MAX_CONCURRENT", 6, lo=1, hi=128)
        if self._loop_id != lid or self._global_sem is None:
            self._loop_id = lid
            self._max_conc = max_conc
            self._global_sem = asyncio.Semaphore(max_conc)
            self._user_locks.clear()
            self._chat_inflight.clear()
            self._waiting = 0
            self._in_flight = 0
        elif self._max_conc != max_conc and self._in_flight == 0 and self._waiting == 0:
            self._max_conc = max_conc
            self._global_sem = asyncio.Semaphore(max_conc)
        return self._global_sem

    def _get_user_lock(self, ukey: Any) -> asyncio.Lock:
        lock = self._user_locks.get(ukey)
        if lock is not None:
            self._user_locks.move_to_end(ukey)
            return lock
        while len(self._user_locks) >= 512:
            old_k, old_l = next(iter(self._user_locks.items()))
            if not old_l.locked():
                self._user_locks.pop(old_k, None)
            else:
                break
        lock = asyncio.Lock()
        self._user_locks[ukey] = lock
        return lock

    def is_live_traffic_busy(self) -> bool:
        """Return True when live AI replies are in-flight or queued (background jobs should yield)."""
        return self._in_flight > 0 or self._waiting > 0

    def bound_payload(self, text: Optional[str]) -> str:
        """Clamp incoming text payload to AI_MAX_PAYLOAD_CHARS to bound queue RAM."""
        max_chars = _env_int("AI_MAX_PAYLOAD_CHARS", 2000, lo=100, hi=16000)
        s = str(text or "")
        return s[:max_chars] if len(s) > max_chars else s

    def _polite_busy_for_user(self, ukey: Any) -> str:
        """Return polite-busy notice at most once per user per 15s (empty string if already notified)."""
        now_m = time.monotonic()
        last_ts = self._busy_reply_ts.get(ukey, 0.0)
        if (now_m - last_ts) < 15.0:
            return ""
        if len(self._busy_reply_ts) >= 512:
            self._busy_reply_ts.popitem(last=False)
        self._busy_reply_ts[ukey] = now_m
        return POLITE_BUSY_REPLY

    async def run_with_load_control(
        self,
        coro_factory: Callable[[], Awaitable[str]],
        *,
        bot_id: Any = 0,
        chat_id: Any = 0,
        user_id: Any = 0,
        is_crisis: bool = False,
    ) -> str:
        """Execute AI generation under bounded concurrency, per-user order, per-chat fairness, and crisis priority."""
        sem = self._ensure_loop_state()
        if is_crisis:
            self._crisis_bypassed += 1
            self._in_flight += 1
            try:
                return await coro_factory()
            finally:
                self._in_flight = max(0, self._in_flight - 1)
                self._completed += 1

        max_queue = _env_int("AI_MAX_QUEUE_DEPTH", 64, lo=1, hi=1000)
        max_per_chat = _env_int("AI_MAX_PER_CHAT_INFLIGHT", 2, lo=1, hi=32)
        ukey = (bot_id or 0, user_id or 0)
        ckey = (bot_id or 0, chat_id or 0)

        if self._waiting >= max_queue:
            self._rejected_busy += 1
            return self._polite_busy_for_user(ukey)

        if chat_id and chat_id != user_id and self._chat_inflight.get(ckey, 0) >= max_per_chat and self._waiting >= max(4, max_queue // 4):
            self._rejected_busy += 1
            return self._polite_busy_for_user(ukey)

        self._waiting += 1
        decremented_waiting = False
        user_lock = self._get_user_lock(ukey) if user_id else None

        async def _run_under_sem() -> str:
            nonlocal decremented_waiting
            async with sem:
                self._waiting = max(0, self._waiting - 1)
                decremented_waiting = True
                self._in_flight += 1
                if chat_id:
                    self._chat_inflight[ckey] = self._chat_inflight.get(ckey, 0) + 1
                try:
                    return await coro_factory()
                finally:
                    self._in_flight = max(0, self._in_flight - 1)
                    self._completed += 1
                    if chat_id:
                        nxt = self._chat_inflight.get(ckey, 1) - 1
                        if nxt <= 0:
                            self._chat_inflight.pop(ckey, None)
                        else:
                            self._chat_inflight[ckey] = nxt

        try:
            if user_lock is not None:
                async with user_lock:
                    return await _run_under_sem()
            return await _run_under_sem()
        finally:
            if not decremented_waiting:
                self._waiting = max(0, self._waiting - 1)

    def snapshot(self) -> Dict[str, Any]:
        return {
            "in_flight": self._in_flight,
            "waiting": self._waiting,
            "completed": self._completed,
            "rejected_busy": self._rejected_busy,
            "crisis_bypassed": self._crisis_bypassed,
            "tracked_users": len(self._user_locks),
            "active_chats": len(self._chat_inflight),
        }


load_controller = AILoadController()
