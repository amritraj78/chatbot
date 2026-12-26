"""Pillar 12: AUTO Adaptive Persona, Tone & Reply-Quality Self-Evolution Engine.

Continuously evaluates live AI reply quality (repetition drift, robotic/meta-AI
leakage, brevity balance vs. user message length, and user engagement signals),
self-learns optimal temperature/brevity nudges, self-heals drift spikes, and
persists telemetry safely via centralized SQLite cold_store evolution metadata.
"""

from __future__ import annotations

import logging
import re
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

LOGGER = logging.getLogger(__name__)
_IST = timezone(timedelta(hours=5, minutes=30))
_META_KEY = "persona_evolution_p12"

_ROBOTIC_PATTERNS = re.compile(
    r"\b(as an ai|language model|i am an ai|artificial intelligence|openai|chatgpt|cannot fulfill|as a virtual assistant)\b",
    re.IGNORECASE,
)

_LOCK = threading.RLock()
_LOADED = False
_STATE: Dict[str, Any] = {
    "auto_mode": True,
    "total_evaluated": 0,
    "repetition_flags": 0,
    "robotic_leak_flags": 0,
    "brevity_overshoot_flags": 0,
    "engaged_continuations": 0,
    "self_heals": 0,
    "adaptive_temp_delta": 0.0,
    "adaptive_brevity_bias": "balanced",
    "last_evolved_ist": "Never",
    "last_heal_ist": "Never",
}


def _now_ist_str() -> str:
    return datetime.now(_IST).strftime("%d %b %Y, %I:%M %p IST")


def _ensure_loaded() -> None:
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            from nexichat.database.cold_store import load_evolution_meta
            saved = load_evolution_meta(_META_KEY, default=None)
            if isinstance(saved, dict):
                for k in _STATE:
                    if k in saved:
                        _STATE[k] = saved[k]
        except Exception as ex:
            LOGGER.debug("[PersonaEvolve] Load state notice: %s", ex)
        _LOADED = True


def _persist_state() -> None:
    try:
        from nexichat.database.cold_store import save_evolution_meta
        save_evolution_meta(_META_KEY, dict(_STATE))
    except Exception as ex:
        LOGGER.debug("[PersonaEvolve] Persist state notice: %s", ex)


def is_persona_auto_evolve_enabled() -> bool:
    _ensure_loaded()
    with _LOCK:
        return bool(_STATE.get("auto_mode", True))


def set_persona_auto_evolve_enabled(enabled: bool) -> bool:
    _ensure_loaded()
    with _LOCK:
        _STATE["auto_mode"] = bool(enabled)
        _STATE["last_evolved_ist"] = _now_ist_str()
        _persist_state()
        return _STATE["auto_mode"]


def record_reply_quality_signal(
    user_text: str,
    bot_reply: str,
    *,
    repeated: bool = False,
    engaged: bool = False,
) -> Dict[str, Any]:
    """Evaluate a live (user_text, bot_reply) pair and auto-evolve tone/temperature nudges."""
    _ensure_loaded()
    u_txt = str(user_text or "").strip()
    b_txt = str(bot_reply or "").strip()
    robotic = bool(b_txt and _ROBOTIC_PATTERNS.search(b_txt))
    overshoot = bool(b_txt and len(b_txt) > max(260, len(u_txt) * 4))

    with _LOCK:
        if not _STATE.get("auto_mode", True):
            return {
                "robotic_detected": robotic,
                "overshoot_detected": overshoot,
                "repeated": bool(repeated),
                "adaptive_temp_delta": float(_STATE.get("adaptive_temp_delta", 0.0)),
                "adaptive_brevity_bias": str(_STATE.get("adaptive_brevity_bias", "balanced")),
            }
        _STATE["total_evaluated"] = int(_STATE.get("total_evaluated", 0)) + 1
        if repeated:
            _STATE["repetition_flags"] = int(_STATE.get("repetition_flags", 0)) + 1
        if robotic:
            _STATE["robotic_leak_flags"] = int(_STATE.get("robotic_leak_flags", 0)) + 1
        if overshoot:
            _STATE["brevity_overshoot_flags"] = int(_STATE.get("brevity_overshoot_flags", 0)) + 1
        if engaged:
            _STATE["engaged_continuations"] = int(_STATE.get("engaged_continuations", 0)) + 1

        if _STATE.get("auto_mode", True):
            delta = float(_STATE.get("adaptive_temp_delta", 0.0))
            if repeated:
                delta = min(0.12, round(delta + 0.02, 3))
            elif robotic:
                delta = max(-0.12, round(delta - 0.02, 3))
            elif engaged and abs(delta) > 0.0:
                delta = round(delta * 0.9, 3)
            _STATE["adaptive_temp_delta"] = delta

            total = max(1, int(_STATE["total_evaluated"]))
            overshoot_rate = int(_STATE["brevity_overshoot_flags"]) / total
            engage_rate = int(_STATE["engaged_continuations"]) / total
            if overshoot_rate >= 0.25:
                _STATE["adaptive_brevity_bias"] = "concise"
            elif engage_rate >= 0.45 and overshoot_rate < 0.15:
                _STATE["adaptive_brevity_bias"] = "warm_expressive"
            else:
                _STATE["adaptive_brevity_bias"] = "balanced"
            _STATE["last_evolved_ist"] = _now_ist_str()

        # Rolling-window auto-decay: prevent stale historical spikes from permanently locking persona bias
        if int(_STATE["total_evaluated"]) >= 500:
            for k in (
                "total_evaluated",
                "repetition_flags",
                "robotic_leak_flags",
                "brevity_overshoot_flags",
                "engaged_continuations",
            ):
                _STATE[k] = max(0, int(_STATE.get(k, 0)) // 2)
            _STATE["adaptive_temp_delta"] = round(float(_STATE.get("adaptive_temp_delta", 0.0)) * 0.75, 3)

        if int(_STATE["total_evaluated"]) % 10 == 0 or robotic or repeated:
            _persist_state()

        return {
            "robotic_detected": robotic,
            "overshoot_detected": overshoot,
            "repeated": bool(repeated),
            "adaptive_temp_delta": float(_STATE["adaptive_temp_delta"]),
            "adaptive_brevity_bias": str(_STATE["adaptive_brevity_bias"]),
        }


def get_adaptive_temperature_delta() -> float:
    _ensure_loaded()
    with _LOCK:
        if not _STATE.get("auto_mode", True):
            return 0.0
        return float(_STATE.get("adaptive_temp_delta", 0.0))


def get_adaptive_persona_nudge() -> str:
    """Return a concise adaptive persona hint when drift is detected."""
    _ensure_loaded()
    with _LOCK:
        if not _STATE.get("auto_mode", True):
            return ""
        bias = str(_STATE.get("adaptive_brevity_bias", "balanced"))
        robotic = int(_STATE.get("robotic_leak_flags", 0))
        if robotic > 0 and bias == "concise":
            return "Keep replies short, natural Hinglish, zero AI-meta phrasing."
        if robotic > 0:
            return "Stay 100% in natural human Hinglish persona; never mention AI/model."
        if bias == "concise":
            return "Mirror the user's brevity with crisp 1-2 line natural replies."
        if bias == "warm_expressive":
            return "Maintain warm, playful, engaging Hinglish flow."
        return ""


def run_persona_autonomous_self_heal() -> Dict[str, Any]:
    """Self-heal persona drift spikes, re-center saturated temperature deltas, and persist."""
    _ensure_loaded()
    actions = []
    with _LOCK:
        delta = float(_STATE.get("adaptive_temp_delta", 0.0))
        if abs(delta) >= 0.10:
            _STATE["adaptive_temp_delta"] = round(delta * 0.5, 3)
            actions.append(f"recentered_temp_delta:{_STATE['adaptive_temp_delta']}")
        if int(_STATE.get("robotic_leak_flags", 0)) > 0:
            _STATE["robotic_leak_flags"] = max(0, int(_STATE["robotic_leak_flags"]) - 1)
            actions.append("decayed_robotic_drift")
        if int(_STATE.get("repetition_flags", 0)) > 0:
            _STATE["repetition_flags"] = max(0, int(_STATE["repetition_flags"]) - 1)
            actions.append("decayed_repetition_drift")
        _STATE["self_heals"] = int(_STATE.get("self_heals", 0)) + 1
        _STATE["last_heal_ist"] = _now_ist_str()
        _persist_state()
        return {
            "ok": True,
            "actions": actions,
            "self_heals": int(_STATE["self_heals"]),
            "adaptive_temp_delta": float(_STATE["adaptive_temp_delta"]),
            "adaptive_brevity_bias": str(_STATE["adaptive_brevity_bias"]),
        }


def get_persona_evolution_stats() -> Dict[str, Any]:
    _ensure_loaded()
    with _LOCK:
        total = int(_STATE.get("total_evaluated", 0))
        issues = (
            int(_STATE.get("repetition_flags", 0))
            + int(_STATE.get("robotic_leak_flags", 0))
            + int(_STATE.get("brevity_overshoot_flags", 0))
        )
        quality_pct = round(max(0.0, 100.0 * (1.0 - (issues / max(1, total)))), 1) if total > 0 else 100.0
        return {
            "auto_mode": bool(_STATE.get("auto_mode", True)),
            "total_evaluated": total,
            "repetition_flags": int(_STATE.get("repetition_flags", 0)),
            "robotic_leak_flags": int(_STATE.get("robotic_leak_flags", 0)),
            "brevity_overshoot_flags": int(_STATE.get("brevity_overshoot_flags", 0)),
            "engaged_continuations": int(_STATE.get("engaged_continuations", 0)),
            "quality_score_pct": quality_pct,
            "adaptive_temp_delta": float(_STATE.get("adaptive_temp_delta", 0.0)),
            "adaptive_brevity_bias": str(_STATE.get("adaptive_brevity_bias", "balanced")),
            "self_heals": int(_STATE.get("self_heals", 0)),
            "last_evolved_ist": str(_STATE.get("last_evolved_ist", "Never")),
            "last_heal_ist": str(_STATE.get("last_heal_ist", "Never")),
        }


def format_persona_evolution_report() -> str:
    st = get_persona_evolution_stats()
    mode_tag = "🟢 ON (AUTO)" if st["auto_mode"] else "🔴 OFF (MANUAL)"
    nudge = get_adaptive_persona_nudge() or "Balanced (no drift correction needed)"
    return (
        "🎭 **Pillar 12 — Persona & Reply-Quality AUTO Self-Evolution**\n\n"
        f"• **AUTO Mode:** {mode_tag}\n"
        f"• **Quality Score:** `{st['quality_score_pct']}%` (`{st['total_evaluated']}` replies audited)\n"
        f"• **Drift Signals:** Repetition `{st['repetition_flags']}` | Robotic `{st['robotic_leak_flags']}` | Verbose `{st['brevity_overshoot_flags']}`\n"
        f"• **Engaged Continuations:** `{st['engaged_continuations']}`\n"
        f"• **Adaptive Temp Δ:** `{st['adaptive_temp_delta']:+.3f}` | **Brevity Bias:** `{st['adaptive_brevity_bias']}`\n"
        f"• **Active Nudge:** _{nudge}_\n"
        f"• **Self-Heals Run:** `{st['self_heals']}` | **Last Heal:** `{st['last_heal_ist']}`\n"
    )
