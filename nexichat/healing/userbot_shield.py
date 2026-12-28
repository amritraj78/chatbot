import asyncio
import logging

logger = logging.getLogger(__name__)
"""Anti-Ban Safety Shield, Persistent Ignore/VIP ACL, AFK Summary & Owner-Continuity Helpers for Telegram & Instagram Userbots."""

import random
import hashlib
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
        self._dirty_pauses: bool = False
        self._dirty_quotas: bool = False
        self._load_persisted_pauses()
        self._load_persisted_quotas()

    def _load_persisted_quotas(self) -> None:
        try:
            from nexichat.database.cold_store import load_evolution_meta
            saved = load_evolution_meta("userbot_shield_quotas") or {}
            if not isinstance(saved, dict):
                return
            now_ts = time.time()
            hw_map = saved.get("hour_windows") or {}
            if isinstance(hw_map, dict):
                for cid, ts_list in hw_map.items():
                    if isinstance(ts_list, list):
                        fresh = [float(t) for t in ts_list if (now_ts - float(t)) <= 3600.0]
                        if fresh:
                            self._hour_windows[str(cid)] = deque(fresh[-600:], maxlen=600)
            sw_map = saved.get("stranger_hour_windows") or {}
            if isinstance(sw_map, dict):
                for cid, ts_list in sw_map.items():
                    if isinstance(ts_list, list):
                        fresh = [float(t) for t in ts_list if (now_ts - float(t)) <= 3600.0]
                        if fresh:
                            self._stranger_hour_windows[str(cid)] = deque(fresh[-300:], maxlen=300)
            fw_map = saved.get("flood_wait_counts") or {}
            if isinstance(fw_map, dict):
                for cid, rec in fw_map.items():
                    if isinstance(rec, (list, tuple)) and len(rec) >= 2:
                        cnt = int(rec[0] or 0)
                        last_ts = float(rec[1] or 0.0)
                        if cnt > 0 and (now_ts - last_ts) < 7200.0:
                            self._flood_wait_counts[str(cid)] = cnt
                            self._last_flood_wait_ts[str(cid)] = last_ts
        except Exception:
            pass

    def _persist_quotas(self, *, now: Optional[float] = None) -> None:
        try:
            from nexichat.database.cold_store import save_evolution_meta
            now_ts = time.time() if now is None else float(now)
            hw_out = {}
            for cid, dq in list(self._hour_windows.items()):
                fresh = [float(t) for t in dq if (now_ts - float(t)) <= 3600.0]
                if fresh:
                    hw_out[str(cid)] = fresh[-600:]
            sw_out = {}
            for cid, dq in list(self._stranger_hour_windows.items()):
                fresh = [float(t) for t in dq if (now_ts - float(t)) <= 3600.0]
                if fresh:
                    sw_out[str(cid)] = fresh[-300:]
            fw_out = {}
            for cid, cnt in list(self._flood_wait_counts.items()):
                last_ts = float(self._last_flood_wait_ts.get(cid, 0.0) or 0.0)
                if int(cnt or 0) > 0 and (now_ts - last_ts) < 7200.0:
                    fw_out[str(cid)] = [int(cnt), last_ts]
            save_evolution_meta(
                "userbot_shield_quotas",
                {
                    "hour_windows": hw_out,
                    "stranger_hour_windows": sw_out,
                    "flood_wait_counts": fw_out,
                },
            )
        except Exception:
            pass

    def _load_persisted_pauses(self) -> None:
        try:
            from nexichat.database.cold_store import load_evolution_meta
            saved = load_evolution_meta("userbot_shield_pauses") or {}
            if isinstance(saved, dict):
                now_ts = time.time()
                for cid, entry in saved.items():
                    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                        until = float(entry[0] or 0.0)
                        if until > now_ts:
                            self._paused_until[str(cid)] = (until, str(entry[1])[:120])
        except Exception:
            pass

    def _persist_pauses(self) -> None:
        try:
            from nexichat.database.cold_store import save_evolution_meta
            now_ts = time.time()
            payload = {
                str(cid): [float(u), str(r)]
                for cid, (u, r) in list(self._paused_until.items())
                if float(u) > now_ts
            }
            save_evolution_meta("userbot_shield_pauses", payload)
        except Exception:
            pass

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

    def _persist_quotas_checked(self, *, now: Optional[float] = None) -> bool:
        from nexichat.database.cold_store import save_evolution_meta
        now_ts = time.time() if now is None else float(now)
        hw_out = {str(cid): [float(t) for t in dq if (now_ts - float(t)) <= 3600.0][-600:] for cid, dq in list(self._hour_windows.items())}
        hw_out = {k: v for k, v in hw_out.items() if v}
        sw_out = {str(cid): [float(t) for t in dq if (now_ts - float(t)) <= 3600.0][-300:] for cid, dq in list(self._stranger_hour_windows.items())}
        sw_out = {k: v for k, v in sw_out.items() if v}
        fw_out = {
            str(cid): [int(cnt), float(self._last_flood_wait_ts.get(cid, 0.0) or 0.0)]
            for cid, cnt in list(self._flood_wait_counts.items())
            if int(cnt or 0) > 0 and (now_ts - float(self._last_flood_wait_ts.get(cid, 0.0) or 0.0)) < 7200.0
        }
        return bool(save_evolution_meta(
            "userbot_shield_quotas",
            {"hour_windows": hw_out, "stranger_hour_windows": sw_out, "flood_wait_counts": fw_out},
        ))

    def _persist_pauses_checked(self) -> bool:
        from nexichat.database.cold_store import save_evolution_meta
        now_ts = time.time()
        payload = {
            str(cid): [float(u), str(r)]
            for cid, (u, r) in list(self._paused_until.items())
            if float(u) > now_ts
        }
        return bool(save_evolution_meta("userbot_shield_pauses", payload))

    def _dispatch_persist(self, *, pauses: bool = False, quotas: bool = False, now: Optional[float] = None, sync: bool = False) -> bool:
        """Persist shield state and clear dirty flags ONLY after confirmed write (R5-B)."""
        def _run_io() -> bool:
            ok_p = True
            ok_q = True
            if pauses:
                try:
                    ok_p = self._persist_pauses_checked()
                except Exception as exc:
                    ok_p = False
                    logger.warning("userbot_shield pause persist failed: %s", exc)
                if ok_p:
                    self._dirty_pauses = False
                else:
                    self._dirty_pauses = True
            if quotas:
                try:
                    ok_q = self._persist_quotas_checked(now=now)
                except Exception as exc:
                    ok_q = False
                    logger.warning("userbot_shield quota persist failed: %s", exc)
                if ok_q:
                    self._dirty_quotas = False
                else:
                    self._dirty_quotas = True
            return ok_p and ok_q

        if not sync:
            try:
                loop = asyncio.get_running_loop()
                fut = loop.run_in_executor(None, _run_io)

                def _log_done(f: Any) -> None:
                    try:
                        exc = f.exception()
                        if exc is not None:
                            logger.warning("userbot_shield background persist exception: %s", exc)
                            if pauses:
                                self._dirty_pauses = True
                            if quotas:
                                self._dirty_quotas = True
                    except Exception:
                        pass

                if fut is not None and hasattr(fut, "add_done_callback"):
                    fut.add_done_callback(_log_done)
                return True
            except RuntimeError:
                pass
        return _run_io()

    def flush_persisted_state(self, *, sync: bool = False) -> bool:
        pauses = self._dirty_pauses
        quotas = self._dirty_quotas
        if not pauses and not quotas:
            return False
        return self._dispatch_persist(pauses=pauses, quotas=quotas, sync=sync)

    def pause_clone(self, clone_id: Any, reason: str, duration_s: float = 600.0, *, now: Optional[float] = None, persist: bool = True) -> None:
        ts = time.time() if now is None else float(now)
        cid = self._cid(clone_id)
        candidate_until = ts + max(30.0, float(duration_s))
        existing = self._paused_until.get(cid)
        if existing and existing[0] > candidate_until:
            # Never shorten an active longer pause (A27)
            return
        self._paused_until[cid] = (candidate_until, str(reason)[:120])
        if persist:
            self._dispatch_persist(pauses=True)
        else:
            self._dirty_pauses = True

    def resume_clone(self, clone_id: Any, *, persist: bool = True) -> bool:
        cid = self._cid(clone_id)
        self._flood_wait_counts.pop(cid, None)
        self._last_flood_wait_ts.pop(cid, None)
        removed = self._paused_until.pop(cid, None) is not None
        if persist:
            self._dispatch_persist(pauses=removed, quotas=True)
        else:
            if removed:
                self._dirty_pauses = True
            self._dirty_quotas = True
        return removed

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

        if "peer_flood" in low or "peerflood" in low or "spam_bot" in low or "spambot" in low:
            should_pause = True
            duration = 1800.0
            reason = "PeerFlood protection (30m cooldown)"
        elif "challenge_required" in low or "checkpoint_required" in low or "checkpoint challenge" in low or "sentry_block" in low or "ig_checkpoint" in low:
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

    def _decay_flood_wait_count(self, clone_id: Any, *, now: Optional[float] = None, decay_window_s: float = 3600.0) -> int:
        """Decay stale FloodWait counts after calm window so read paths don't show stale counts (T2-13)."""
        cid = self._cid(clone_id)
        cnt = int(self._flood_wait_counts.get(cid, 0) or 0)
        if cnt <= 0:
            return 0
        ts = time.time() if now is None else float(now)
        last_ts = float(self._last_flood_wait_ts.get(cid, 0.0) or 0.0)
        if last_ts > 0.0 and (ts - last_ts) >= decay_window_s:
            steps = int((ts - last_ts) // decay_window_s)
            new_cnt = max(0, cnt - steps)
            if new_cnt == 0:
                self._flood_wait_counts.pop(cid, None)
                self._last_flood_wait_ts.pop(cid, None)
            else:
                self._flood_wait_counts[cid] = new_cnt
                self._last_flood_wait_ts[cid] = last_ts + steps * decay_window_s
            return new_cnt
        return cnt

    def get_flood_wait_count(self, clone_id: Any, *, now: Optional[float] = None) -> int:
        return self._decay_flood_wait_count(clone_id, now=now)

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
        self._persist_quotas(now=ts_fw)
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
        is_explicit_group_tag: bool = False,
    ) -> Tuple[bool, str]:
        """Check pause state + sliding per-minute, per-hour, and per-user fair-share caps."""
        ts = time.time() if now is None else float(now)
        self._decay_flood_wait_count(clone_id, now=ts)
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
        min_cap = base_min + (4 if is_vip else 0) + (base_min if is_explicit_group_tag else 0)
        hour_cap = base_hour + (40 if is_vip else 0) + (60 if is_explicit_group_tag else 0)
        if len(mw) >= min_cap:
            return (False, "minute_rate_limit")
        if len(hw) >= hour_cap:
            return (False, "hour_rate_limit")

        ukey = (cid, str(user_id)) if (user_id is not None and not is_vip and not is_explicit_group_tag) else None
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
        self._dirty_quotas = True
        try:
            asyncio.get_running_loop()
            last_pq = float(getattr(self, "_last_quota_persist_ts", 0.0) or 0.0)
            if (ts - last_pq) >= 20.0:
                self._last_quota_persist_ts = ts
                self._dispatch_persist(quotas=True, now=ts, sync=False)
        except RuntimeError:
            # Synchronous caller (e.g. unit tests / offline CLI): persist immediately for durability
            self._last_quota_persist_ts = ts
            self._persist_quotas(now=ts)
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
        norm_txt = " ".join(str(text).strip().lower().split())
        fp = f"{peer_id}:{hashlib.sha256(norm_txt.encode('utf-8')).hexdigest()}"
        self._bot_sent_fps[(self._cid(clone_id), fp)] = ts

    def was_bot_sent(self, clone_id: Any, peer_id: Any, text: str, *, window_s: float = 90.0, now: Optional[float] = None) -> bool:
        """Return True if this outgoing message matches a reply the bot itself just sent."""
        if not text:
            return False
        ts = time.time() if now is None else float(now)
        norm_txt = " ".join(str(text).strip().lower().split())
        fp = f"{peer_id}:{hashlib.sha256(norm_txt.encode('utf-8')).hexdigest()}"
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
