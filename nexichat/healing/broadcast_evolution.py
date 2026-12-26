"""
Broadcast AUTO Self-Improvement, Self-Healing, Self-Learning & Self-Evolve Engine.

Powers both main-bot (/gcast, /broadcast) and clone-bot broadcasts via execute_broadcast_pass:
1. AUTO FloodWait Adaptive Concurrency & Pacing Controller (Self-Healing):
   Automatically throttles concurrency (5 -> 3 -> 2 -> 1) and increases inter-send delay on
   Telegram FloodWait spikes, then auto-heals back toward optimal speed after clean runs.
2. AUTO Smart Target Prioritizer & Failing-Peer Quarantine (Self-Learning):
   Learns per-target delivery reliability, prioritizes proven-healthy targets first, and
   temporarily quarantines repeatedly failing targets so broadcasts never waste quota.
3. AUTO Transient Error Self-Healer:
   Detects transient network/5xx errors for automatic single retry while pruning permanent
   dead/blocked targets cleanly.
4. AUTO Broadcast Evolution Telemetry (Gen 1..5 + Best IST Hour Learner):
   Learns which IST hours achieve the highest delivery rate and persists fleet broadcast
   intelligence to SQLite `cold_evolution_meta`.
"""

from __future__ import annotations

import logging
import time

logger = logging.getLogger(__name__)
from nexichat.utils.cache_utils import BoundedDict
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

_IST = timezone(timedelta(hours=5, minutes=30))

_BC_AUTO_MODE = True
_BC_STATE: Dict[str, Any] = {
    "concurrency": 5,
    "delay_s": 0.03,
    "total_runs": 0,
    "total_sent": 0,
    "total_failed": 0,
    "total_pruned": 0,
    "flood_hits": 0,
    "transient_heals": 0,
    "clean_streak": 0,
    "last_flood_ts": 0.0,
    "total_heals": 0,
}
_TARGET_HEALTH: Dict[int, Dict[str, Any]] = BoundedDict(max_size=2000)  # target_id -> {ok, fail, streak, quarantine_until}
_HOUR_STATS: Dict[int, Dict[str, int]] = {}  # ist_hour (0..23) -> {sent, attempted}

_TRANSIENT_ERR_NAMES = {
    "TimeoutError",
    "ConnectionError",
    "OSError",
    "InternalServerError",
    "ServiceUnavailable",
    "BadGateway",
    "TimedOut",
}


_BC_STATE_LOADED = False


def _ensure_bc_loaded() -> None:
    global _BC_STATE_LOADED, _BC_AUTO_MODE
    if _BC_STATE_LOADED:
        return
    try:
        from nexichat.database.cold_store import load_evolution_meta
        saved = load_evolution_meta("broadcast_evolution_state")
        if isinstance(saved, dict):
            # Support both nested save schema {"bc_auto_mode": ..., "state": {...}} and legacy flat keys
            if "bc_auto_mode" in saved:
                _BC_AUTO_MODE = bool(saved["bc_auto_mode"])
            elif "auto_mode" in saved:
                _BC_AUTO_MODE = bool(saved["auto_mode"])
            st = saved.get("state") if isinstance(saved.get("state"), dict) else saved
            if "concurrency" in st:
                _BC_STATE["concurrency"] = max(1, min(10, int(st["concurrency"] or 5)))
            if "delay_s" in st:
                _BC_STATE["delay_s"] = max(0.03, min(0.65, float(st["delay_s"] or 0.03)))
            for k in ("total_sent", "total_failed", "total_runs", "flood_hits", "transient_heals", "clean_streak"):
                if k in st:
                    _BC_STATE[k] = int(st[k] or 0)
        _BC_STATE_LOADED = True
    except Exception:
        # Leave _BC_STATE_LOADED False so next call retries once cold_store is ready
        pass


def is_broadcast_auto_evolve_enabled() -> bool:
    _ensure_bc_loaded()
    return bool(_BC_AUTO_MODE)


def set_broadcast_auto_evolve(enabled: bool) -> bool:
    global _BC_AUTO_MODE
    _ensure_bc_loaded()
    _BC_AUTO_MODE = bool(enabled)
    _persist_broadcast_state()
    return _BC_AUTO_MODE


def is_transient_broadcast_error(exc: Exception) -> bool:
    name = type(exc).__name__
    if name in _TRANSIENT_ERR_NAMES:
        return True
    low = str(exc or "").lower()
    return any(tok in low for tok in ("timeout", "timed out", "temporarily unavailable", "502", "503", "504", "connection reset"))


def get_adaptive_broadcast_params(*, default_concurrency: int = 5) -> Tuple[int, float]:
    """Return (concurrency, inter_message_delay_s) tuned automatically by recent FloodWait history."""
    _ensure_bc_loaded()
    if not _BC_AUTO_MODE:
        return max(1, int(default_concurrency)), 0.03
    conc = max(1, min(int(default_concurrency), int(_BC_STATE.get("concurrency", 5))))
    delay = max(0.03, min(0.65, float(_BC_STATE.get("delay_s", 0.03))))
    return conc, round(delay, 3)


def record_broadcast_floodwait(wait_seconds: float, *, now_ts: Optional[float] = None) -> Tuple[int, float]:
    """Self-Heal on FloodWait: drop concurrency & increase pacing delay so broadcast finishes safely."""
    _ensure_bc_loaded()
    now = float(now_ts if now_ts is not None else time.time())
    _BC_STATE["flood_hits"] = int(_BC_STATE.get("flood_hits", 0)) + 1
    _BC_STATE["clean_streak"] = 0
    _BC_STATE["last_flood_ts"] = now
    if _BC_AUTO_MODE:
        cur_c = int(_BC_STATE.get("concurrency", 5))
        drop = 2 if float(wait_seconds or 0) >= 20.0 else 1
        _BC_STATE["concurrency"] = max(1, cur_c - drop)
        cur_d = float(_BC_STATE.get("delay_s", 0.03))
        bump = 0.12 if float(wait_seconds or 0) >= 20.0 else 0.06
        _BC_STATE["delay_s"] = round(min(0.65, cur_d + bump), 3)
    return int(_BC_STATE["concurrency"]), float(_BC_STATE["delay_s"])


def record_broadcast_target_outcome(
    target_id: int,
    *,
    ok: bool,
    pruned: bool = False,
    transient_retried: bool = False,
    sender_id: Any = None,
    now_ts: Optional[float] = None,
) -> None:
    """Learn strictly sender-scoped per-target reliability; quarantine repeatedly failing targets for 24h (T1-40/U2-6)."""
    if not target_id:
        return
    if sender_id is None:
        logger.debug("Skipping broadcast target outcome recording for target=%s: sender_id is None (U2-6).", target_id)
        return
    _ensure_bc_loaded()
    now = float(now_ts if now_ts is not None else time.time())
    tid = (int(sender_id), int(target_id))
    if len(_TARGET_HEALTH) > 4096 and tid not in _TARGET_HEALTH:
        try:
            _TARGET_HEALTH.pop(next(iter(_TARGET_HEALTH)), None)
        except Exception:
            pass
    st = _TARGET_HEALTH.setdefault(tid, {"ok": 0, "fail": 0, "streak": 0, "quarantine_until": 0.0})
    if transient_retried and ok:
        _BC_STATE["transient_heals"] = int(_BC_STATE.get("transient_heals", 0)) + 1
    if ok:
        st["ok"] = int(st["ok"]) + 1
        st["streak"] = 0
        st["quarantine_until"] = 0.0
    else:
        st["fail"] = int(st["fail"]) + 1
        st["streak"] = int(st["streak"]) + 1
        if pruned:
            _TARGET_HEALTH.pop(tid, None)
        elif _BC_AUTO_MODE and st["streak"] >= 3:
            st["quarantine_until"] = now + 86400.0


def prioritize_broadcast_targets(
    target_ids: List[int],
    *,
    now_ts: Optional[float] = None,
    sender_id: Any = None,
) -> Tuple[List[int], int]:
    """
    Order broadcast targets with proven-healthy peers first and skip active quarantined targets.
    Returns (ordered_targets, skipped_quarantined_count).
    """
    _ensure_bc_loaded()
    if not _BC_AUTO_MODE or not target_ids:
        return list(target_ids), 0
    now = float(now_ts if now_ts is not None else time.time())
    active: List[Tuple[float, int]] = []
    skipped = 0
    seen = set()
    # U2-6: Expire/purge legacy bare-int global records so no sender ever inherits global quarantine
    for _legacy_k in [k for k in list(_TARGET_HEALTH.keys()) if not isinstance(k, tuple)]:
        _TARGET_HEALTH.pop(_legacy_k, None)
    for raw_tid in target_ids:
        tid = int(raw_tid)
        if tid in seen:
            continue
        seen.add(tid)
        st = _TARGET_HEALTH.get((int(sender_id), tid)) if sender_id is not None else None
        if st and float(st.get("quarantine_until", 0.0)) > now:
            skipped += 1
            continue
        if st:
            ok_c = int(st.get("ok", 0))
            fail_c = int(st.get("fail", 0))
            priority = (ok_c + 1.0) / (ok_c + fail_c + 2.0)
        else:
            priority = 0.5
        active.append((priority, tid))
    active.sort(key=lambda pair: pair[0], reverse=True)
    return [tid for _, tid in active], skipped


def record_broadcast_run_summary(
    *,
    attempted: int,
    sent: int,
    pruned: int,
    flood_hits_in_run: int = 0,
    now_ist: Optional[datetime] = None,
) -> None:
    """Update aggregate broadcast stats, best IST hour learner, and heal pacing after clean runs."""
    _ensure_bc_loaded()
    _BC_STATE["total_runs"] = int(_BC_STATE.get("total_runs", 0)) + 1
    _BC_STATE["total_sent"] = int(_BC_STATE.get("total_sent", 0)) + int(sent)
    _BC_STATE["total_pruned"] = int(_BC_STATE.get("total_pruned", 0)) + int(pruned)
    failed = max(0, int(attempted) - int(sent))
    _BC_STATE["total_failed"] = int(_BC_STATE.get("total_failed", 0)) + failed

    hr = (now_ist or datetime.now(_IST)).hour
    hs = _HOUR_STATS.setdefault(hr, {"sent": 0, "attempted": 0})
    hs["sent"] = int(hs["sent"]) + int(sent)
    hs["attempted"] = int(hs["attempted"]) + int(attempted)

    if flood_hits_in_run == 0 and sent > 0:
        _BC_STATE["clean_streak"] = int(_BC_STATE.get("clean_streak", 0)) + 1
        if _BC_AUTO_MODE and _BC_STATE["clean_streak"] >= 2:
            # Smoothly heal concurrency back up toward 5 and delay back down toward 0.03s
            _BC_STATE["concurrency"] = min(5, int(_BC_STATE.get("concurrency", 5)) + 1)
            _BC_STATE["delay_s"] = round(max(0.03, float(_BC_STATE.get("delay_s", 0.03)) - 0.04), 3)
    else:
        _BC_STATE["clean_streak"] = 0
    _persist_broadcast_state()


def run_broadcast_self_heal(*, now_ts: Optional[float] = None) -> Dict[str, int]:
    """Prune expired target quarantines and smoothly recover pacing after 30m clean."""
    _ensure_bc_loaded()
    now = float(now_ts if now_ts is not None else time.time())
    pruned_q = 0
    for _tid, st in list(_TARGET_HEALTH.items()):
        q_until = float(st.get("quarantine_until", 0.0))
        if 0.0 < q_until <= now:
            st["quarantine_until"] = 0.0
            st["streak"] = 0
            pruned_q += 1
    last_fw = float(_BC_STATE.get("last_flood_ts", 0.0))
    if (now - last_fw) >= 1800.0:
        _BC_STATE["concurrency"] = min(5, int(_BC_STATE.get("concurrency", 5)) + 1)
        _BC_STATE["delay_s"] = round(max(0.03, float(_BC_STATE.get("delay_s", 0.03)) - 0.05), 3)
    _BC_STATE["total_heals"] = int(_BC_STATE.get("total_heals", 0)) + 1
    _persist_broadcast_state()
    return {"quarantines_cleared": pruned_q, "concurrency": int(_BC_STATE["concurrency"])}


def get_best_broadcast_ist_hour() -> Optional[int]:
    """Return the IST hour (0..23) with the highest observed broadcast delivery rate."""
    best_hr = None
    best_rate = -1.0
    for hr, st in _HOUR_STATS.items():
        att = int(st.get("attempted", 0))
        if att < 1:
            continue
        rate = int(st.get("sent", 0)) / max(1, att)
        if rate > best_rate:
            best_rate = rate
            best_hr = hr
    return best_hr


def get_broadcast_evolution_generation() -> int:
    xp = int(_BC_STATE.get("total_sent", 0)) // 10 + int(_BC_STATE.get("total_runs", 0)) * 4 + int(_BC_STATE.get("transient_heals", 0)) * 2
    if xp >= 150:
        return 5
    if xp >= 70:
        return 4
    if xp >= 25:
        return 3
    if xp >= 8:
        return 2
    return 1


def _persist_broadcast_state() -> None:
    try:
        from nexichat.database.cold_store import save_evolution_meta

        payload = {
            "bc_auto_mode": _BC_AUTO_MODE,
            "state": dict(_BC_STATE),
            "best_ist_hour": get_best_broadcast_ist_hour(),
            "updated_at": time.time(),
        }
        save_evolution_meta("broadcast_evolution_state", payload)
    except Exception:
        pass


def get_broadcast_evolution_status() -> Dict[str, Any]:
    _ensure_bc_loaded()
    sent = int(_BC_STATE.get("total_sent", 0))
    failed = int(_BC_STATE.get("total_failed", 0))
    total = sent + failed
    rate = round((sent / total) * 100.0, 1) if total > 0 else 100.0
    now = time.time()
    q_cnt = sum(1 for st in _TARGET_HEALTH.values() if float(st.get("quarantine_until", 0.0)) > now)
    return {
        "auto_mode": _BC_AUTO_MODE,
        "generation": get_broadcast_evolution_generation(),
        "delivery_rate_pct": rate,
        "concurrency": int(_BC_STATE.get("concurrency", 5)),
        "delay_s": float(_BC_STATE.get("delay_s", 0.03)),
        "total_runs": int(_BC_STATE.get("total_runs", 0)),
        "total_sent": sent,
        "total_pruned": int(_BC_STATE.get("total_pruned", 0)),
        "flood_hits": int(_BC_STATE.get("flood_hits", 0)),
        "transient_heals": int(_BC_STATE.get("transient_heals", 0)),
        "quarantined_targets": q_cnt,
        "best_ist_hour": get_best_broadcast_ist_hour(),
        "total_heals": int(_BC_STATE.get("total_heals", 0)),
    }


def format_broadcast_evolve_report(notice: str = "") -> str:
    st = get_broadcast_evolution_status()
    hr = st["best_ist_hour"]
    hr_str = f"{hr:02d}:00 IST" if hr is not None else "learning..."
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        "📢 **Broadcast AUTO Self-Evolution & Anti-Flood Report**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ **Broadcast AUTO Mode:** `{'AUTO (ON)' if st['auto_mode'] else 'MANUAL (OFF)'}` | **Gen:** `Gen {st['generation']}`\n"
        f"📈 **Delivery Rate:** `{st['delivery_rate_pct']}%` (`{st['total_sent']}` sent across `{st['total_runs']}` runs)\n"
        f"⚡ **Adaptive Pacing:** `Concurrency={st['concurrency']}` • `Delay={st['delay_s']}s` (FloodWaits healed: `{st['flood_hits']}`)\n"
        f"🩺 **Self-Healing:** `Transient Retries={st['transient_heals']}` • `Dead Pruned={st['total_pruned']}` • `Quarantined={st['quarantined_targets']}`\n"
        f"🕒 **Best Delivery Window:** `{hr_str}`"
        f"{note_line}"
    )
