# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
Autonomous Security, Anti-Scam & Raid Self-Improvement, Self-Healing & Auto-Evolve Engine (Pillar 8).

Capabilities:
  1. AUTO Mode Toggle (persisted in SQLite `cold_evolution_meta`, default ON).
  2. Threat-Pattern Self-Learner: automatically learns recurring scam domains / phishing tokens
     caught across groups, tracks hit counts, and boosts detection speed on repeat offenders.
  3. Adaptive Raid Sensitivity Self-Tuner: tightens strike threshold (3 -> 2) during active raid
     bursts and relaxes back to 3 automatically once calm.
  4. Autonomous Strike-Decay & False-Positive Self-Healer (`run_security_autonomous_self_heal`):
     clears stale threat signatures (>7d) and resets raid tension cleanly.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List

logger = logging.getLogger("nexichat.security_evolution")

_IST = timezone(timedelta(hours=5, minutes=30))
_META_KEY = "security_auto_evolution_v1"
_LOCK = threading.RLock()
_MAX_PATTERNS = 60
_DOMAIN_RE = re.compile(r"(?:https?://)?(?:www\.)?([a-z0-9-]+\.[a-z]{2,12})", re.IGNORECASE)

_STATE: Dict[str, Any] = {
    "auto_enabled": True,
    "loaded": False,
    "threats_blocked": 0,
    "raids_deflected": 0,
    "self_heals": 0,
    "strike_threshold": 3,
    "last_threat_ts": 0.0,
    "last_heal_ts": 0.0,
    "learned_threats": {},  # token/domain -> {"hits": int, "kind": str, "last_ts": float}
}


def _ensure_loaded() -> None:
    if _STATE["loaded"]:
        return
    with _LOCK:
        if _STATE["loaded"]:
            return
        _STATE["loaded"] = True
        try:
            from nexichat.database.cold_store import _connect, _lock as _cs_lock
            with _cs_lock:
                conn = _connect()
                conn.execute(
                    "CREATE TABLE IF NOT EXISTS cold_evolution_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
                )
                row = conn.execute("SELECT v FROM cold_evolution_meta WHERE k = ?", (_META_KEY,)).fetchone()
            saved = json.loads(row[0]) if row and row[0] else None
            if isinstance(saved, dict):
                _STATE["auto_enabled"] = bool(saved.get("auto_enabled", True))
                _STATE["threats_blocked"] = int(saved.get("threats_blocked", 0) or 0)
                _STATE["raids_deflected"] = int(saved.get("raids_deflected", 0) or 0)
                _STATE["self_heals"] = int(saved.get("self_heals", 0) or 0)
                _STATE["strike_threshold"] = max(2, min(4, int(saved.get("strike_threshold", 3) or 3)))
                _STATE["last_threat_ts"] = float(saved.get("last_threat_ts", 0.0) or 0.0)
                _STATE["last_heal_ts"] = float(saved.get("last_heal_ts", 0.0) or 0.0)
                if isinstance(saved.get("learned_threats"), dict):
                    _STATE["learned_threats"] = dict(list(saved["learned_threats"].items())[:_MAX_PATTERNS])
        except Exception:
            pass


def _persist() -> None:
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock
        payload = {
            "auto_enabled": bool(_STATE["auto_enabled"]),
            "threats_blocked": int(_STATE["threats_blocked"]),
            "raids_deflected": int(_STATE["raids_deflected"]),
            "self_heals": int(_STATE["self_heals"]),
            "strike_threshold": int(_STATE["strike_threshold"]),
            "last_threat_ts": round(float(_STATE["last_threat_ts"]), 1),
            "last_heal_ts": round(float(_STATE["last_heal_ts"]), 1),
            "learned_threats": dict(list(_STATE["learned_threats"].items())[:_MAX_PATTERNS]),
        }
        with _cs_lock:
            conn = _connect()
            conn.execute(
                "CREATE TABLE IF NOT EXISTS cold_evolution_meta (k TEXT PRIMARY KEY, v TEXT NOT NULL, updated_at REAL NOT NULL DEFAULT 0)"
            )
            conn.execute(
                "INSERT OR REPLACE INTO cold_evolution_meta (k, v, updated_at) VALUES (?, ?, ?)",
                (_META_KEY, json.dumps(payload, ensure_ascii=False, default=str), time.time()),
            )
            conn.commit()
    except Exception:
        pass


def is_security_auto_evolve_enabled() -> bool:
    _ensure_loaded()
    return bool(_STATE["auto_enabled"])


def set_security_auto_evolve_enabled(enabled: bool) -> bool:
    _ensure_loaded()
    with _LOCK:
        _STATE["auto_enabled"] = bool(enabled)
        _persist()
        return bool(_STATE["auto_enabled"])


def learn_security_threat(kind: str, sample_text: str = "") -> Dict[str, Any]:
    """Learn from a blocked scam/link/raid event and adapt strike threshold automatically."""
    _ensure_loaded()
    now = time.time()
    clean_kind = (kind or "spam").strip().lower()[:24]
    learned_token = ""
    m = _DOMAIN_RE.search(sample_text or "")
    if m:
        dom = m.group(1).lower()
        if dom not in ("t.me", "telegram.me", "youtube.com", "youtu.be", "google.com", "github.com"):
            learned_token = dom
    elif clean_kind in ("raid", "crypto_scam", "phishing"):
        learned_token = f"sig:{clean_kind}"

    with _LOCK:
        _STATE["threats_blocked"] = int(_STATE["threats_blocked"]) + 1
        if clean_kind == "raid":
            _STATE["raids_deflected"] = int(_STATE["raids_deflected"]) + 1
        # Tighten strike threshold during rapid burst (< 30s since last threat) when AUTO is ON
        if _STATE["auto_enabled"]:
            if clean_kind == "raid" and _STATE["last_threat_ts"] > 0 and (now - float(_STATE["last_threat_ts"])) < 30.0:
                _STATE["strike_threshold"] = 2
            elif (now - float(_STATE["last_threat_ts"])) > 600.0:
                _STATE["strike_threshold"] = 3
        _STATE["last_threat_ts"] = now
        if learned_token and _STATE["auto_enabled"]:
            threats = _STATE["learned_threats"]
            cur = threats.get(learned_token) or {"hits": 0, "kind": clean_kind, "last_ts": 0.0}
            cur["hits"] = int(cur.get("hits", 0)) + 1
            cur["kind"] = clean_kind
            cur["last_ts"] = round(now, 1)
            threats[learned_token] = cur
            if len(threats) > _MAX_PATTERNS:
                oldest = min(threats, key=lambda k: float((threats[k] or {}).get("last_ts", 0.0)))
                threats.pop(oldest, None)
        _persist()
        return {
            "learned_token": learned_token,
            "strike_threshold": int(_STATE["strike_threshold"]),
            "threats_blocked": int(_STATE["threats_blocked"]),
        }


def is_known_learned_threat(text: str) -> bool:
    """Fast O(1) check if text contains a previously auto-learned scam/phishing domain."""
    _ensure_loaded()
    if not text or not _STATE["auto_enabled"] or not _STATE["learned_threats"]:
        return False
    low = text.lower()
    for tok, info in _STATE["learned_threats"].items():
        if not tok.startswith("sig:") and int((info or {}).get("hits", 0)) >= 2 and tok in low:
            return True
    return False


def run_security_autonomous_self_heal() -> Dict[str, Any]:
    """Prune stale >7d threat signatures and reset strike threshold cleanly during calm windows."""
    _ensure_loaded()
    now = time.time()
    pruned = 0
    actions: List[str] = []
    with _LOCK:
        for k in list(_STATE["learned_threats"].keys()):
            if (now - float((_STATE["learned_threats"][k] or {}).get("last_ts", 0.0))) > 604800:
                _STATE["learned_threats"].pop(k, None)
                pruned += 1
        if pruned:
            actions.append(f"Pruned {pruned} expired threat signatures")
        if (now - float(_STATE["last_threat_ts"])) > 300.0 and _STATE["strike_threshold"] != 3:
            _STATE["strike_threshold"] = 3
            actions.append("Relaxed raid strike threshold back to 3")
        _STATE["self_heals"] = int(_STATE["self_heals"]) + 1
        _STATE["last_heal_ts"] = now
        _persist()
    return {
        "pruned_signatures": pruned,
        "strike_threshold": int(_STATE["strike_threshold"]),
        "self_heals": int(_STATE["self_heals"]),
        "actions": actions,
    }


def _compute_grade_and_gen() -> tuple[str, int]:
    xp = int(_STATE["threats_blocked"]) * 2 + int(_STATE["self_heals"]) * 4 + len(_STATE["learned_threats"]) * 3
    if xp >= 120:
        gen = 5
    elif xp >= 60:
        gen = 4
    elif xp >= 25:
        gen = 3
    elif xp >= 8:
        gen = 2
    else:
        gen = 1
    grade = "A+" if _STATE["auto_enabled"] else "B"
    return (grade, gen)


def get_security_evolution_stats() -> Dict[str, Any]:
    _ensure_loaded()
    grade, gen = _compute_grade_and_gen()
    return {
        "auto_enabled": bool(_STATE["auto_enabled"]),
        "grade": grade,
        "generation": gen,
        "threats_blocked": int(_STATE["threats_blocked"]),
        "raids_deflected": int(_STATE["raids_deflected"]),
        "self_heals": int(_STATE["self_heals"]),
        "strike_threshold": int(_STATE["strike_threshold"]),
        "learned_threats_count": len(_STATE["learned_threats"]),
        "learned_threats": dict(_STATE["learned_threats"]),
    }


def format_security_evolve_report(notice: str = "") -> str:
    st = get_security_evolution_stats()
    badge = "🟢 ON" if st["auto_enabled"] else "🔴 OFF"
    now_ist = datetime.now(_IST).strftime("%d %b %Y, %I:%M %p IST")
    top_t = sorted(
        (st.get("learned_threats") or {}).items(),
        key=lambda kv: int((kv[1] or {}).get("hits", 0)),
        reverse=True,
    )[:3]
    t_lines = ""
    if top_t:
        t_lines = "\n🧠 **Auto-Learned Threat Signatures:**\n" + "\n".join(
            f"  • `{tok}` ({info.get('kind', 'spam')}): `{info.get('hits', 0)}x`"
            for tok, info in top_t
        )
    notice_line = f"\n✅ **Action:** {notice}\n" if notice else ""
    return (
        "🛡️ **SECURITY AUTO SELF-EVOLUTION** 🛡️\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"{notice_line}"
        f"• **AUTO Mode:** {badge}\n"
        f"• **Shield Grade / Gen:** `{st['grade']}` • `Gen {st['generation']}`\n"
        f"• **Adaptive Strike Threshold:** `{st['strike_threshold']}` strikes\n"
        f"• **Threats Blocked / Raids:** `{st['threats_blocked']}` / `{st['raids_deflected']}`\n"
        f"• **Learned Signatures / Heals:** `{st['learned_threats_count']}` / `{st['self_heals']}`"
        f"{t_lines}\n"
        f"🕒 `{now_ist}`\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "💡 `/secevolve on|off|heal` • Auto Threat-Learner & Raid Self-Tuner"
    )
