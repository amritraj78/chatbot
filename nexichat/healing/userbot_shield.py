"""Anti-Ban Safety Shield, Persistent Ignore/VIP ACL, AFK Summary & Owner-Continuity Helpers for Telegram & Instagram Userbots."""

import random
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

from nexichat.utils.cache_utils import BoundedDict
from nexichat.healing.watchdog import register_bounded_cache


class UserbotSafetyShield:
    """
    Protects Telegram ID Clones and Instagram Userbots from bans/PeerFlood/checkpoints:
    - Per-clone sliding rate limits (minute & hour windows; stricter for unknown non-VIPs)
    - Auto-pause on PeerFlood / severe FloodWait (>120s) / Instagram Throttled / Challenge
    - Recent bot-sent message fingerprint tracker so owner manual messages are cleanly distinguished
      from bot-generated replies (enabling seamless Owner-Continuity without ever muting the bot).
    """

    def __init__(
        self,
        *,
        max_per_min: int = 15,
        max_per_hour: int = 240,
        max_stranger_per_hour: int = 100,
    ) -> None:
        self.max_per_min = max(2, int(max_per_min))
        self.max_per_hour = max(10, int(max_per_hour))
        self.max_stranger_per_hour = max(5, int(max_stranger_per_hour))
        self._min_windows: Dict[str, Deque[float]] = register_bounded_cache(BoundedDict(max_size=500))
        self._hour_windows: Dict[str, Deque[float]] = register_bounded_cache(BoundedDict(max_size=500))
        self._stranger_hour_windows: Dict[str, Deque[float]] = register_bounded_cache(BoundedDict(max_size=500))
        self._paused_until: Dict[str, Tuple[float, str]] = register_bounded_cache(BoundedDict(max_size=500))
        self._bot_sent_fps: Dict[Tuple[str, str], float] = register_bounded_cache(BoundedDict(max_size=2000))
        self._bot_sent_msg_ids: Dict[Tuple[str, str, int], float] = register_bounded_cache(BoundedDict(max_size=4000))
        self._afk_notes: Dict[str, List[Dict[str, Any]]] = register_bounded_cache(BoundedDict(max_size=200))
        self._error_streaks: Dict[str, int] = register_bounded_cache(BoundedDict(max_size=500))
        self._degraded_until: Dict[str, float] = register_bounded_cache(BoundedDict(max_size=500))
        self._session_started_at: Dict[str, float] = register_bounded_cache(BoundedDict(max_size=500))
        self._flood_wait_counts: Dict[str, int] = register_bounded_cache(BoundedDict(max_size=500))
        self._last_flood_wait_ts: Dict[str, float] = register_bounded_cache(BoundedDict(max_size=500))
        self._user_hour_windows: Dict[Tuple[str, str], List[float]] = register_bounded_cache(BoundedDict(max_size=2000))
        self.max_per_user_busy_hour: int = max(8, min(30, int(self.max_per_hour // 12) or 20))

    @staticmethod
    def _cid(clone_id: Any) -> str:
        return str(clone_id if clone_id is not None else "main")

    def is_paused(self, clone_id: Any, *, now: Optional[float] = None) -> Tuple[bool, str, int]:
        ts = time.time() if now is None else float(now)
        rec = self._paused_until.get(self._cid(clone_id))
        if not rec:
            return (False, "", 0)
        until, reason = rec
        if ts >= until:
            self._paused_until.pop(self._cid(clone_id), None)
            return (False, "", 0)
        return (True, reason, max(1, int(until - ts)))

    def pause_clone(self, clone_id: Any, reason: str, duration_s: float = 600.0, *, now: Optional[float] = None) -> None:
        ts = time.time() if now is None else float(now)
        cid = self._cid(clone_id)
        candidate_until = ts + max(30.0, float(duration_s))
        existing = self._paused_until.get(cid)
        if existing and existing[0] > candidate_until:
            # Never shorten an active longer pause (A27)
            return
        self._paused_until[cid] = (candidate_until, str(reason)[:120])

    def resume_clone(self, clone_id: Any) -> bool:
        cid = self._cid(clone_id)
        self._flood_wait_counts.pop(cid, None)
        self._last_flood_wait_ts.pop(cid, None)
        return self._paused_until.pop(cid, None) is not None

    def record_safety_event(
        self,
        clone_id: Any,
        err_text: str,
        *,
        wait_seconds: int = 0,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Auto-pause clone on PeerFlood, severe FloodWait (>120s), or IG checkpoint/throttle."""
        low = str(err_text or "").lower()
        should_pause = False
        duration = 0.0
        reason = ""

        if "peer_flood" in low or "peerflood" in low or "spam" in low:
            should_pause = True
            duration = 1800.0
            reason = "PeerFlood protection (30m cooldown)"
        elif "challenge" in low or "checkpoint" in low or "sentry" in low:
            should_pause = True
            duration = 3600.0
            reason = "Instagram checkpoint/challenge protection (60m cooldown)"
        elif "throttl" in low or "rate limit" in low or "please wait a few minutes" in low:
            should_pause = True
            duration = 900.0
            reason = "Rate-limit throttle protection (15m cooldown)"
        elif int(wait_seconds or 0) > 120:
            should_pause = True
            duration = float(min(3600, int(wait_seconds) + 60))
            reason = f"Severe FloodWait ({int(wait_seconds)}s)"

        if int(wait_seconds or 0) > 0 or "flood" in low:
            try:
                from nexichat.healing.userbot_evolution import record_userbot_floodwait
                record_userbot_floodwait(clone_id, max(5, int(wait_seconds or 10)), now_ts=now)
            except Exception:
                pass
        if should_pause:
            self.pause_clone(clone_id, reason, duration_s=duration, now=now)
        return {"paused": should_pause, "duration_s": int(duration), "reason": reason}

    def record_flood_wait(
        self,
        clone_id: Any,
        wait_seconds: int,
        *,
        now: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record a Telegram FloodWait on a Userbot clone, track repeat hits, and auto-pause on severe waits."""
        secs = max(1, int(wait_seconds or 1))
        cid = self._cid(clone_id)
        ts_fw = time.time() if now is None else float(now)
        hits = int(self._flood_wait_counts.get(cid, 0)) + 1
        self._flood_wait_counts[cid] = hits
        self._last_flood_wait_ts[cid] = ts_fw
        res = self.record_safety_event(
            clone_id,
            f"FloodWait({secs}s)",
            wait_seconds=secs,
            now=now,
        )
        res["flood_wait_count"] = hits
        return res

    def allow_reply(
        self,
        clone_id: Any,
        *,
        is_vip: bool = False,
        is_stranger: bool = False,
        user_id: Optional[Any] = None,
        now: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """Check pause state + sliding per-minute, per-hour, and per-user fair-share caps."""
        ts = time.time() if now is None else float(now)
        paused, reason, rem = self.is_paused(clone_id, now=ts)
        if paused:
            return (False, f"paused:{reason} ({rem}s)")

        cid = self._cid(clone_id)
        mw = self._min_windows.setdefault(cid, deque(maxlen=120))
        hw = self._hour_windows.setdefault(cid, deque(maxlen=600))
        while mw and (ts - mw[0]) > 60.0:
            mw.popleft()
        while hw and (ts - hw[0]) > 3600.0:
            hw.popleft()

        warmup_start = self._session_started_at.get(cid, 0.0)
        in_warmup = warmup_start > 0.0 and (ts - warmup_start) < 600.0
        base_min = max(3, self.max_per_min // 2) if in_warmup else self.max_per_min
        base_hour = max(20, self.max_per_hour // 2) if in_warmup else self.max_per_hour
        min_cap = base_min + (4 if is_vip else 0)
        hour_cap = base_hour + (40 if is_vip else 0)
        if len(mw) >= min_cap:
            return (False, "minute_rate_limit")
        if len(hw) >= hour_cap:
            return (False, "hour_rate_limit")

        ukey = (cid, str(user_id)) if (user_id is not None and not is_vip) else None
        uw: Optional[List[float]] = None
        if ukey is not None:
            raw_uw = self._user_hour_windows.get(ukey) or []
            uw = [t for t in raw_uw if (ts - t) <= 3600.0]
            if len(hw) >= int(hour_cap * 0.60) and len(uw) >= self.max_per_user_busy_hour:
                self._user_hour_windows[ukey] = uw
                return (False, "user_fair_share_cap")

        if is_stranger and not is_vip:
            sw = self._stranger_hour_windows.setdefault(cid, deque(maxlen=300))
            while sw and (ts - sw[0]) > 3600.0:
                sw.popleft()
            if len(sw) >= self.max_stranger_per_hour:
                return (False, "stranger_hour_limit")
            sw.append(ts)

        mw.append(ts)
        hw.append(ts)
        if ukey is not None and uw is not None:
            uw.append(ts)
            if len(uw) > self.max_per_user_busy_hour + 10:
                del uw[:-(self.max_per_user_busy_hour + 10)]
            self._user_hour_windows[ukey] = uw
        return (True, "ok")

    def get_minute_retry_wait_s(
        self,
        clone_id: Any,
        *,
        is_vip: bool = False,
        now: Optional[float] = None,
    ) -> float:
        """Return bounded seconds until oldest minute-window slot frees up."""
        ts = time.time() if now is None else float(now)
        cid = self._cid(clone_id)
        mw = self._min_windows.get(cid)
        if not mw:
            return 0.0
        while mw and (ts - mw[0]) > 60.0:
            mw.popleft()
        min_cap = self.max_per_min + (4 if is_vip else 0)
        if len(mw) < min_cap:
            return 0.0
        rem = 60.2 - (ts - mw[0])
        return round(max(1.5, min(20.0, rem)), 2)

    def mark_bot_sent(self, clone_id: Any, peer_id: Any, text: str, *, now: Optional[float] = None) -> None:
        """Record fingerprint of a bot-generated reply so outgoing listener knows it wasn't manual."""
        if not text:
            return
        ts = time.time() if now is None else float(now)
        fp = f"{peer_id}:{' '.join(str(text).strip().lower().split())[:120]}"
        self._bot_sent_fps[(self._cid(clone_id), fp)] = ts

    def was_bot_sent(self, clone_id: Any, peer_id: Any, text: str, *, window_s: float = 90.0, now: Optional[float] = None) -> bool:
        """Return True if this outgoing message matches a reply the bot itself just sent."""
        if not text:
            return False
        ts = time.time() if now is None else float(now)
        fp = f"{peer_id}:{' '.join(str(text).strip().lower().split())[:120]}"
        key = (self._cid(clone_id), fp)
        sent_ts = self._bot_sent_fps.get(key)
        if sent_ts is None:
            return False
        if (ts - sent_ts) <= window_s:
            self._bot_sent_fps.pop(key, None)
            return True
        return False

    def mark_bot_sent_msg_id(self, clone_id: Any, peer_id: Any, msg_id: Any, *, now: Optional[float] = None) -> None:
        """Record exact Telegram message ID sent by the userbot so outgoing handler never mistakes it for owner."""
        if not isinstance(msg_id, int) or msg_id <= 0 or not peer_id:
            return
        ts = time.time() if now is None else float(now)
        self._bot_sent_msg_ids[(self._cid(clone_id), str(peer_id), int(msg_id))] = ts

    def was_bot_sent_msg_id(self, clone_id: Any, peer_id: Any, msg_id: Any, *, window_s: float = 180.0, now: Optional[float] = None) -> bool:
        """Return True if outgoing Telegram message ID was created by bot automation."""
        if not isinstance(msg_id, int) or msg_id <= 0 or not peer_id:
            return False
        ts = time.time() if now is None else float(now)
        key = (self._cid(clone_id), str(peer_id), int(msg_id))
        sent_ts = self._bot_sent_msg_ids.get(key)
        if sent_ts is None:
            return False
        if (ts - sent_ts) <= window_s:
            self._bot_sent_msg_ids.pop(key, None)
            return True
        return False

    def record_afk_note(self, owner_id: Any, sender_id: Any, sender_name: str, text: str) -> None:
        """Store incoming DM snippet while owner is AFK so they get a clean summary on return."""
        if not text or not str(text).strip():
            return
        oid = self._cid(owner_id)
        notes = self._afk_notes.setdefault(oid, [])
        notes.append({
            "sender_id": str(sender_id),
            "sender_name": str(sender_name or "Friend")[:40],
            "text": " ".join(str(text).strip().split())[:140],
            "ts": time.time(),
        })
        if len(notes) > 25:
            del notes[:-25]

    def pop_afk_summary(self, owner_id: Any) -> List[Dict[str, Any]]:
        """Return and clear collected AFK notes for owner."""
        return list(self._afk_notes.pop(self._cid(owner_id), []))


    def record_reply_outcome(self, clone_id: Any, *, ok: bool, now: Optional[float] = None) -> Dict[str, Any]:
        """Self-Healing circuit breaker: enters 5-min fast-fallback degraded mode after 3 consecutive failures."""
        cid = self._cid(clone_id)
        ts = time.time() if now is None else float(now)
        if ok:
            self._error_streaks[cid] = 0
            self._degraded_until.pop(cid, None)
            return {"degraded": False, "error_streak": 0}
        streak = int(self._error_streaks.get(cid, 0)) + 1
        self._error_streaks[cid] = streak
        if streak >= 3:
            self._degraded_until[cid] = ts + 300.0
            return {"degraded": True, "error_streak": streak}
        return {"degraded": False, "error_streak": streak}

    def is_degraded(self, clone_id: Any, *, now: Optional[float] = None) -> bool:
        cid = self._cid(clone_id)
        ts = time.time() if now is None else float(now)
        until = float(self._degraded_until.get(cid, 0.0))
        if until <= 0.0:
            return False
        if ts >= until:
            self._degraded_until.pop(cid, None)
            self._error_streaks[cid] = 0
            return False
        return True

    def get_stats(self) -> Dict[str, Any]:
        now = time.time()
        active_paused = {
            cid: {"reason": reason, "remaining_s": max(1, int(until - now))}
            for cid, (until, reason) in list(self._paused_until.items())
            if until > now
        }
        return {
            "tracked_clones": len(self._hour_windows),
            "paused_clones": active_paused,
            "afk_owners_with_notes": len(self._afk_notes),
            "degraded_clones": [c for c, u in self._degraded_until.items() if u > now],
            "tracked_bot_msg_ids": len(self._bot_sent_msg_ids),
        }

    def register_session_start(self, clone_id: Any, *, now: Optional[float] = None) -> None:
        """Start a 10-minute gentle warmup ramp for newly started userbot sessions to avoid sudden burst bans."""
        ts = time.time() if now is None else float(now)
        self._session_started_at[self._cid(clone_id)] = ts

    def get_adaptive_safety_status(self, clone_id: Any, *, now: Optional[float] = None) -> Dict[str, Any]:
        """Return GREEN/YELLOW/RED anti-ban health score and recommended human delay multiplier."""
        ts = time.time() if now is None else float(now)
        cid = self._cid(clone_id)
        paused, reason, rem = self.is_paused(clone_id, now=ts)
        mw = self._min_windows.get(cid) or ()
        hw = self._hour_windows.get(cid) or ()
        min_used = sum(1 for t in mw if (ts - t) <= 60.0)
        hour_used = sum(1 for t in hw if (ts - t) <= 3600.0)
        warmup_start = self._session_started_at.get(cid, 0.0)
        warmup_active = warmup_start > 0.0 and (ts - warmup_start) < 600.0

        last_fw = float(self._last_flood_wait_ts.get(cid, 0.0))
        if last_fw > 0.0 and (ts - last_fw) >= 3600.0:
            self._flood_wait_counts.pop(cid, None)
            self._last_flood_wait_ts.pop(cid, None)
        flood_hits = int(self._flood_wait_counts.get(cid, 0))
        hour_ratio = hour_used / max(1, self.max_per_hour)
        if paused or hour_ratio >= 0.85 or flood_hits >= 3:
            level, mult = "RED", 2.5
        elif warmup_active or flood_hits >= 1 or hour_ratio >= 0.60 or min_used >= max(2, int(self.max_per_min * 0.7)):
            level, mult = "YELLOW", 1.5
        else:
            level, mult = "GREEN", 1.0
        return {
            "level": level,
            "paused": paused,
            "pause_reason": reason,
            "pause_remaining_s": rem,
            "warmup_active": warmup_active,
            "flood_wait_count": flood_hits,
            "minute_used": min_used,
            "hour_used": hour_used,
            "recommended_delay_mult": mult,
        }



def enhance_typing_delay(base_delay_s: float, reply_text: str = "") -> float:
    """
    Preserve existing typing/seen delay (NEVER reduce it!) and add subtle human micro-realism
    for longer or multi-sentence replies.
    """
    base = max(0.0, float(base_delay_s or 0.0))
    if base <= 0.0:
        return 0.0
    tlen = len(str(reply_text or "").strip())
    extra = 0.0
    if tlen >= 90:
        extra = random.uniform(0.35, 0.85)
    elif tlen >= 40:
        extra = random.uniform(0.15, 0.45)
    return round(base + extra, 2)


# Global singleton shared by Telegram Userbots & Instagram Userbot
userbot_shield = UserbotSafetyShield()
