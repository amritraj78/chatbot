"""Adaptive Koyeb-aware userbot unread catchup policy with empty-sweep & FloodWait backoff."""

from __future__ import annotations

import threading
import time
from typing import Any, Dict

from nexichat.healing.watchdog import register_bounded_cache
from nexichat.platform.koyeb_profile import get_active_profile, should_yield_background_job
from nexichat.utils.cache_utils import BoundedDict


class UserbotCatchupPolicy:
    """Computes low-CPU adaptive catchup cadence for Telegram userbots on Koyeb free tier."""

    def __init__(self, max_idle_cap_s: int = 1800) -> None:
        self._lock = threading.Lock()
        self._max_idle_cap_s = max(300, int(max_idle_cap_s))
        self._consecutive_empty = 0
        self._flood_until: BoundedDict = register_bounded_cache(
            BoundedDict(max_size=128), "userbot_catchup_flood_until"
        )
        self._last_pending = 0
        self._yield_skips = 0

    def should_yield(self, *, rss_mb: float | None = None, live_busy: bool | None = None) -> bool:
        """Return True when background catchup should defer to live traffic or RAM limits."""
        busy = should_yield_background_job(rss_mb=rss_mb, live_busy=live_busy)
        if busy:
            with self._lock:
                self._yield_skips += 1
        return busy

    def record_flood_wait(self, uid: Any, wait_seconds: float, *, now: float | None = None) -> float:
        """Record a Telegram FloodWait cooldown for a specific userbot UID."""
        t = time.monotonic() if now is None else float(now)
        cooldown = max(30.0, min(3600.0, float(wait_seconds or 60.0)))
        until = t + cooldown
        with self._lock:
            self._flood_until[str(uid)] = until
        return until

    def is_uid_cooling_down(self, uid: Any, *, now: float | None = None) -> bool:
        """Return True if the given userbot UID is inside a FloodWait backoff window."""
        t = time.monotonic() if now is None else float(now)
        key = str(uid)
        with self._lock:
            until = self._flood_until.get(key)
            if until is None:
                return False
            if t >= float(until):
                self._flood_until.pop(key, None)
                return False
            return True

    def record_sweep_result(self, pending_remaining: int) -> None:
        """Track consecutive empty sweeps to stretch idle polling intervals safely."""
        pending = max(0, int(pending_remaining or 0))
        with self._lock:
            self._last_pending = pending
            if pending > 0:
                self._consecutive_empty = 0
            else:
                self._consecutive_empty = min(10, self._consecutive_empty + 1)

    def compute_sleep_seconds(self, *, override_pending_s: int | None = None) -> float:
        """Compute next sleep interval honoring active Koyeb profile and empty-sweep backoff."""
        prof = get_active_profile()
        pending_base = max(60, int(override_pending_s if override_pending_s is not None else prof.userbot_catchup_pending_s))
        idle_base = max(pending_base, int(prof.userbot_catchup_idle_s))
        with self._lock:
            if self._last_pending > 0:
                return float(pending_base)
            # Gentle exponential backoff up to 2x idle_base (capped at max_idle_cap_s)
            empty_steps = max(0, self._consecutive_empty - 1)
            mult = min(2.0, 1.0 + 0.25 * empty_steps)
            return float(min(self._max_idle_cap_s, int(idle_base * mult)))

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            return {
                "consecutive_empty": self._consecutive_empty,
                "last_pending": self._last_pending,
                "cooling_uids": len(self._flood_until),
                "yield_skips": self._yield_skips,
            }


userbot_catchup_policy = UserbotCatchupPolicy()
