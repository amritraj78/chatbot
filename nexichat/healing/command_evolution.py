# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""Pillar 11: Autonomous Command, Callback & Latency Self-Evolution Engine.

Tracks command/callback execution outcomes, rolling EMA latency, and transient
error patterns in a bounded thread-safe store persisted to SQLite
`cold_evolution_meta`. Automatically self-heals expired command error cooldowns,
prunes noisy error keys, and computes a live Command Health Grade for the
11-Pillar Master Auto Self-Evolution Command Center.
"""

from __future__ import annotations

from nexichat.utils.cache_utils import BoundedDict
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

LOGGER = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))
_META_KEY = "command_auto_evolution_v1"
_MAX_COMMANDS = 120
_MAX_ERRORS = 40
_LOCK = threading.RLock()

_STATE: Dict[str, Any] = {
    "auto_enabled": True,
    "generation": 1,
    "total_calls": 0,
    "total_errors": 0,
    "self_heals": 0,
    "latency_ema_ms": 18.0,
    "grade": "A+",
    "last_heal_ist": "",
    "last_heal_ts": 0.0,
    "top_commands": {},
    "error_patterns": {},
}
_LOADED = False
_COOLDOWN_UNTIL: Dict[str, float] = BoundedDict(max_size=500)


def _now_ist_str() -> str:
    return datetime.now(_IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _load_state() -> None:
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            from nexichat.database.cold_store import load_evolution_meta

            saved = load_evolution_meta(_META_KEY)
            if isinstance(saved, dict):
                _STATE["auto_enabled"] = bool(saved.get("auto_enabled", True))
                _STATE["generation"] = max(1, int(saved.get("generation", 1) or 1))
                _STATE["total_calls"] = max(0, int(saved.get("total_calls", 0) or 0))
                _STATE["total_errors"] = max(0, int(saved.get("total_errors", 0) or 0))
                _STATE["self_heals"] = max(0, int(saved.get("self_heals", 0) or 0))
                _STATE["latency_ema_ms"] = float(saved.get("latency_ema_ms", 18.0) or 18.0)
                _STATE["grade"] = str(saved.get("grade", "A+") or "A+")
                _STATE["last_heal_ist"] = str(saved.get("last_heal_ist", "") or "")
                _STATE["last_heal_ts"] = float(saved.get("last_heal_ts", 0.0) or 0.0)
                if isinstance(saved.get("top_commands"), dict):
                    _STATE["top_commands"] = {
                        str(k)[:32]: int(v)
                        for k, v in list(saved["top_commands"].items())[:_MAX_COMMANDS]
                        if isinstance(v, (int, float))
                    }
                if isinstance(saved.get("error_patterns"), dict):
                    _STATE["error_patterns"] = {
                        str(k)[:48]: int(v)
                        for k, v in list(saved["error_patterns"].items())[:_MAX_ERRORS]
                        if isinstance(v, (int, float))
                    }
        except Exception as exc:
            LOGGER.debug("[CmdEvo] load notice: %s", exc)
        _LOADED = True


def _persist_state() -> None:
    try:
        from nexichat.database.cold_store import save_evolution_meta

        with _LOCK:
            payload = {
                "auto_enabled": bool(_STATE["auto_enabled"]),
                "generation": int(_STATE["generation"]),
                "total_calls": int(_STATE["total_calls"]),
                "total_errors": int(_STATE["total_errors"]),
                "self_heals": int(_STATE["self_heals"]),
                "latency_ema_ms": round(float(_STATE["latency_ema_ms"]), 2),
                "grade": str(_STATE["grade"]),
                "last_heal_ist": str(_STATE["last_heal_ist"]),
                "last_heal_ts": float(_STATE["last_heal_ts"]),
                "top_commands": dict(
                    sorted(_STATE["top_commands"].items(), key=lambda kv: kv[1], reverse=True)[:_MAX_COMMANDS]
                ),
                "error_patterns": dict(
                    sorted(_STATE["error_patterns"].items(), key=lambda kv: kv[1], reverse=True)[:_MAX_ERRORS]
                ),
            }
        save_evolution_meta(_META_KEY, payload)
    except Exception as exc:
        LOGGER.debug("[CmdEvo] persist notice: %s", exc)


def _compute_grade(calls: int, errors: int, latency_ema_ms: float) -> str:
    if calls <= 0:
        return "A+"
    err_rate = errors / max(1, calls)
    if err_rate <= 0.02 and latency_ema_ms < 250.0:
        return "A+"
    if err_rate <= 0.05 and latency_ema_ms < 600.0:
        return "A"
    if err_rate <= 0.12:
        return "B+"
    if err_rate <= 0.25:
        return "B"
    return "C"


def is_command_auto_evolve_enabled() -> bool:
    _load_state()
    with _LOCK:
        return bool(_STATE.get("auto_enabled", True))


def set_command_auto_evolve_enabled(enabled: bool) -> bool:
    _load_state()
    with _LOCK:
        _STATE["auto_enabled"] = bool(enabled)
    _persist_state()
    return bool(enabled)


def record_command_outcome(
    command_name: str,
    *,
    ok: bool = True,
    latency_ms: float = 0.0,
    error: str = "",
) -> Dict[str, Any]:
    """Record a command/callback execution outcome for autonomous learning & self-healing."""
    _load_state()
    cmd = str(command_name or "unknown").strip().lstrip("/!").lower()[:32] or "unknown"
    lat = max(0.0, min(60000.0, float(latency_ms or 0.0)))
    should_persist = False

    with _LOCK:
        _STATE["total_calls"] = int(_STATE["total_calls"]) + 1
        top_cmds = _STATE["top_commands"]
        top_cmds[cmd] = int(top_cmds.get(cmd, 0)) + 1
        if len(top_cmds) > _MAX_COMMANDS:
            pruned = dict(sorted(top_cmds.items(), key=lambda kv: kv[1], reverse=True)[:_MAX_COMMANDS])
            _STATE["top_commands"] = pruned

        if lat > 0.0:
            prev_ema = float(_STATE.get("latency_ema_ms", 18.0))
            _STATE["latency_ema_ms"] = round(prev_ema * 0.85 + lat * 0.15, 2)

        if not ok:
            _STATE["total_errors"] = int(_STATE["total_errors"]) + 1
            import hashlib as _hl
            _err_kind = (str(error or "runtime_error").split(":", 1)[0])[:24]
            _err_hash = _hl.sha256(str(error or "runtime_error").encode("utf-8", errors="ignore")).hexdigest()[:8]
            err_sig = f"{cmd}:{_err_kind}#{_err_hash}"
            errs = _STATE["error_patterns"]
            errs[err_sig] = int(errs.get(err_sig, 0)) + 1
            if len(errs) > _MAX_ERRORS:
                _STATE["error_patterns"] = dict(
                    sorted(errs.items(), key=lambda kv: kv[1], reverse=True)[:_MAX_ERRORS]
                )
            if _STATE.get("auto_enabled", True) and errs[err_sig] >= 3:
                _COOLDOWN_UNTIL[cmd] = time.time() + 15.0

        _STATE["grade"] = _compute_grade(
            int(_STATE["total_calls"]),
            int(_STATE["total_errors"]),
            float(_STATE["latency_ema_ms"]),
        )
        _now_p = time.time()
        _last_p = float(_STATE.get("_last_persist_ts", 0.0) or 0.0)
        should_persist = ((_STATE["total_calls"] % 10 == 0) or (not ok)) and ((_now_p - _last_p) >= 15.0)
        if should_persist:
            _STATE["_last_persist_ts"] = _now_p
        snap = {
            "command": cmd,
            "ok": bool(ok),
            "grade": _STATE["grade"],
            "latency_ema_ms": _STATE["latency_ema_ms"],
        }

    if should_persist:
        _persist_state()
    return snap


def is_command_in_heal_cooldown(command_name: str) -> bool:
    """Return True if a command is in a short autonomous self-heal backoff window."""
    cmd = str(command_name or "").strip().lstrip("/!").lower()[:32]
    if not cmd:
        return False
    with _LOCK:
        until = _COOLDOWN_UNTIL.get(cmd, 0.0)
        if until <= time.time():
            _COOLDOWN_UNTIL.pop(cmd, None)
            return False
        return True


def run_command_autonomous_self_heal() -> Dict[str, Any]:
    """Pillar 11 autonomous self-heal: clear expired cooldowns, decay stale error spikes, evolve generation."""
    _load_state()
    now = time.time()
    cleared_cooldowns = 0
    decayed_errors = 0

    with _LOCK:
        for cmd in [k for k, ts in list(_COOLDOWN_UNTIL.items()) if ts <= now]:
            _COOLDOWN_UNTIL.pop(cmd, None)
            cleared_cooldowns += 1

        errs = _STATE["error_patterns"]
        for k in list(errs.keys()):
            if errs[k] > 1:
                errs[k] = max(1, errs[k] // 2)
                decayed_errors += 1

        _STATE["self_heals"] = int(_STATE["self_heals"]) + 1
        _STATE["generation"] = int(_STATE["generation"]) + 1
        _STATE["grade"] = _compute_grade(
            int(_STATE["total_calls"]),
            int(_STATE["total_errors"]),
            float(_STATE["latency_ema_ms"]),
        )
        _STATE["last_heal_ist"] = _now_ist_str()
        _STATE["last_heal_ts"] = now
        snap = {
            "ok": True,
            "generation": int(_STATE["generation"]),
            "grade": str(_STATE["grade"]),
            "cleared_cooldowns": cleared_cooldowns,
            "decayed_errors": decayed_errors,
            "self_heals": int(_STATE["self_heals"]),
            "last_heal_ist": str(_STATE["last_heal_ist"]),
        }

    _persist_state()
    return snap


def get_command_evolution_stats() -> Dict[str, Any]:
    _load_state()
    with _LOCK:
        calls = int(_STATE["total_calls"])
        errors = int(_STATE["total_errors"])
        success_pct = round(((calls - errors) / max(1, calls)) * 100.0, 1) if calls > 0 else 100.0
        return {
            "auto_enabled": bool(_STATE["auto_enabled"]),
            "generation": int(_STATE["generation"]),
            "total_calls": calls,
            "total_errors": errors,
            "success_rate_pct": success_pct,
            "latency_ema_ms": round(float(_STATE["latency_ema_ms"]), 2),
            "self_heals": int(_STATE["self_heals"]),
            "grade": str(_STATE["grade"]),
            "active_cooldowns": len(_COOLDOWN_UNTIL),
            "tracked_commands": len(_STATE["top_commands"]),
            "error_patterns": dict(_STATE["error_patterns"]),
            "top_commands": dict(_STATE["top_commands"]),
            "last_heal_ist": str(_STATE["last_heal_ist"]),
        }


def format_command_evolve_report(notice: str = "") -> str:
    """Render the Pillar 11 Command & UX AUTO Self-Evolution dashboard card."""
    st = get_command_evolution_stats()
    badge = "🟢 AUTO (ON)" if st["auto_enabled"] else "🔴 MANUAL (OFF)"
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        f"🎛️ **PILLAR 11 — COMMAND & UX AUTO SELF-EVOLUTION**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ **Mode:** {badge} | `Gen {st['generation']}` • Grade `{st['grade']}`\n"
        f"📊 **Calls Tracked:** `{st['total_calls']}` ({st['tracked_commands']} commands)\n"
        f"✅ **Success Rate:** `{st['success_rate_pct']}%` | Errors: `{st['total_errors']}`\n"
        f"⚡ **Avg Latency EMA:** `{st['latency_ema_ms']} ms`\n"
        f"🩺 **Auto Self-Heals:** `{st['self_heals']}` | Active Cooldowns: `{st['active_cooldowns']}`"
        f"{note_line}"
    )
