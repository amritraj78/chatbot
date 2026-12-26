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
_HOST_EXTRACT_RE = re.compile(r"(?:https?://)?([a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+)", re.IGNORECASE)

_PERSIST_DEBOUNCE_S = 5.0

_STATE: Dict[str, Any] = {
    "auto_enabled": True,
    "loaded": False,
    "load_failed": False,
    "persist_failed": False,
    "dirty": False,
    "last_persist_ts": 0.0,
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
            _STATE["load_failed"] = True


def is_security_persistence_degraded() -> bool:
    """Return True when initial load or last persistence failed (in-memory only state) (T2-10)."""
    return bool(_STATE.get("load_failed") or _STATE.get("persist_failed"))


def _persist() -> bool:
    if _STATE.get("load_failed"):
        _STATE["dirty"] = True
        return False
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock
        with _LOCK:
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
        with _LOCK:
            _STATE["persist_failed"] = False
            _STATE["dirty"] = False
            _STATE["last_persist_ts"] = time.monotonic()
        return True
    except Exception as exc:
        with _LOCK:
            _STATE["persist_failed"] = True
            _STATE["dirty"] = True
        logger.warning("security_evolution persist failed (degraded in-memory only): %s", exc)
        return False


def _dispatch_persist(*, sync: bool = False, debounce_s: float = 0.0) -> bool:
    """Offload/debounce SQLite persistence so guard bursts never block the event loop (T2-10)."""
    if _STATE.get("load_failed"):
        _STATE["dirty"] = True
        return False
    now_m = time.monotonic()
    if debounce_s > 0.0 and (now_m - float(_STATE.get("last_persist_ts", 0.0) or 0.0)) < debounce_s:
        _STATE["dirty"] = True
        return True
    _STATE["last_persist_ts"] = now_m
    if not sync:
        try:
            import asyncio
            loop = asyncio.get_running_loop()
            fut = loop.run_in_executor(None, _persist)
            if fut is not None and hasattr(fut, "add_done_callback"):
                def _done(f):
                    try:
                        exc = f.exception()
                        if exc is not None:
                            _STATE["persist_failed"] = True
                            _STATE["dirty"] = True
                            logger.warning("security_evolution background persist error: %s", exc)
                    except Exception:
                        pass
                fut.add_done_callback(_done)
            return True
        except RuntimeError:
            pass
    return _persist()


def is_security_auto_evolve_enabled() -> bool:
    _ensure_loaded()
    return bool(_STATE["auto_enabled"])


def set_security_auto_evolve_enabled(enabled: bool) -> bool:
    _ensure_loaded()
    with _LOCK:
        _STATE["auto_enabled"] = bool(enabled)
        _dispatch_persist(sync=False, debounce_s=0.0)
        return bool(_STATE["auto_enabled"])


_SAFE_DOMAINS = {
    "t.me", "telegram.me", "youtube.com", "youtu.be", "google.com", "google.co.in",
    "github.com", "wikipedia.org", "instagram.com", "python.org", "reddit.com",
    "x.com", "twitter.com", "whatsapp.com", "spotify.com", "amazon.in", "amazon.com",
    "flipkart.com", "ncert.nic.in", "nta.ac.in", "nios.ac.in", "findahelpline.com",
}
_NON_DOMAIN_EXTS = {
    "txt", "py", "js", "ts", "json", "md", "png", "jpg", "jpeg", "gif", "pdf", "zip",
    "log", "csv", "html", "css", "yaml", "yml", "ini", "sh", "db", "sqlite", "exe",
    "apk", "mp3", "mp4", "webp", "svg", "xml", "toml", "lock", "env", "bak", "tmp",
}
_HINGLISH_STOP_SLD = {
    "hai", "nahi", "nhi", "kya", "tha", "thi", "the", "ho", "yaar", "bro", "bhai",
    "ok", "okay", "haan", "han", "ji", "kar", "aur", "par", "bhi", "ab", "kal",
    "aaj", "baat", "kuch", "sab", "theek", "thik", "sahi", "achha", "acha", "sorry",
    "thanks", "please", "good", "nice", "yes", "no", "hi", "hey", "bye", "lol",
    "haha", "hmm", "wow", "version", "ver", "file", "test", "user", "admin",
}
_LEARNABLE_TLDS = {
    "com", "org", "net", "io", "gg", "ly", "me", "co", "in", "uk", "us", "xyz",
    "info", "biz", "app", "dev", "ai", "site", "online", "club", "vip", "live",
    "pro", "shop", "store", "click", "link", "top", "ru", "cn", "tk", "ml", "ga",
    "cf", "gq", "tv", "cc", "to", "pw", "icu", "buzz", "work", "cfd", "sbs",
}
_MAX_DOMAINS_PER_MESSAGE = 3


def _extract_learnable_domains(sample_text: str) -> list[str]:
    """Extract bounded, verifiable scam domains while rejecting benign dotted tokens (U1-3)."""
    found: list[str] = []
    raw = sample_text or ""
    for m in _HOST_EXTRACT_RE.finditer(raw):
        host = m.group(1).lower().strip(".")
        if host.startswith("www."):
            host = host[4:]
        if not host or "." not in host:
            continue
        parts = host.split(".")
        sld = parts[-2]
        tld = parts[-1]
        if tld in _NON_DOMAIN_EXTS or not tld.isalpha() or len(tld) < 2:
            continue
        m_full = m.group(0).lower()
        has_scheme = "://" in m_full or m_full.startswith("www.")
        if not has_scheme:
            if tld not in _LEARNABLE_TLDS or len(sld) < 3 or sld.isdigit() or sld in _HINGLISH_STOP_SLD:
                continue
        if host in _SAFE_DOMAINS or any(host.endswith("." + s) for s in _SAFE_DOMAINS):
            continue
        if host not in found:
            found.append(host)
            if len(found) >= _MAX_DOMAINS_PER_MESSAGE:
                break
    return found


def learn_security_threat(kind: str, sample_text: str = "") -> Dict[str, Any]:
    """Learn from a blocked scam/link/raid event and adapt strike threshold automatically (T1-43)."""
    _ensure_loaded()
    with _LOCK:
        if not _STATE["auto_enabled"]:
            return {
                "learned_token": "",
                "strike_threshold": int(_STATE["strike_threshold"]),
                "threats_blocked": int(_STATE["threats_blocked"]),
            }
        now = time.time()
        clean_kind = (kind or "spam").strip().lower()[:24]
        domains = _extract_learnable_domains(sample_text or "")
        tokens = domains if domains else ([f"sig:{clean_kind}"] if clean_kind in ("raid", "crypto_scam", "phishing") else [])
        learned_token = tokens[0] if tokens else ""

        _STATE["threats_blocked"] = int(_STATE["threats_blocked"]) + 1
        if clean_kind == "raid":
            _STATE["raids_deflected"] = int(_STATE["raids_deflected"]) + 1
        if clean_kind == "raid" and _STATE["last_threat_ts"] > 0 and (now - float(_STATE["last_threat_ts"])) < 30.0:
            _STATE["strike_threshold"] = 2
        elif (now - float(_STATE["last_threat_ts"])) > 600.0:
            _STATE["strike_threshold"] = 3
        _STATE["last_threat_ts"] = now
        threats = _STATE["learned_threats"]
        for tok in tokens:
            cur = threats.get(tok) or {"hits": 0, "kind": clean_kind, "last_ts": 0.0}
            cur["hits"] = int(cur.get("hits", 0)) + 1
            cur["kind"] = clean_kind
            cur["last_ts"] = round(now, 1)
            threats[tok] = cur
            if len(threats) > _MAX_PATTERNS:
                # U1-3: Evict lowest-hit, oldest entry so established threats aren't flushed by 1-hit noise
                victim = min(
                    threats,
                    key=lambda k: (
                        int((threats[k] or {}).get("hits", 0)),
                        float((threats[k] or {}).get("last_ts", 0.0)),
                    ),
                )
                threats.pop(victim, None)
        _dispatch_persist(sync=False, debounce_s=_PERSIST_DEBOUNCE_S)
        return {
            "learned_token": learned_token,
            "strike_threshold": int(_STATE["strike_threshold"]),
            "threats_blocked": int(_STATE["threats_blocked"]),
        }


def _relax_threshold_if_calm(now: float | None = None) -> None:
    """Relax tightened raid threshold (2 -> 3) automatically after calm window on read paths (T2-10)."""
    ts = time.time() if now is None else float(now)
    last_ts = float(_STATE.get("last_threat_ts", 0.0) or 0.0)
    if int(_STATE.get("strike_threshold", 3)) < 3 and last_ts > 0.0 and (ts - last_ts) > 600.0:
        _STATE["strike_threshold"] = 3


def get_security_strike_threshold(now: float | None = None) -> int:
    _ensure_loaded()
    with _LOCK:
        _relax_threshold_if_calm(now)
        return int(_STATE["strike_threshold"])


def is_known_learned_threat(text: str) -> bool:
    """Exact domain/subdomain match against previously auto-learned scam/phishing domains (N4-19)."""
    _ensure_loaded()
    if not text or not _STATE["auto_enabled"] or not _STATE["learned_threats"]:
        return False
    extracted_hosts = {m.group(1).lower().strip(".") for m in _HOST_EXTRACT_RE.finditer(text)}
    if not extracted_hosts:
        return False
    for tok, info in _STATE["learned_threats"].items():
        if tok.startswith("sig:") or int((info or {}).get("hits", 0)) < 2:
            continue
        dom = tok.lower().strip(".")
        if any(h == dom or h.endswith("." + dom) for h in extracted_hosts):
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


def get_security_evolution_stats(now: float | None = None) -> Dict[str, Any]:
    _ensure_loaded()
    with _LOCK:
        _relax_threshold_if_calm(now)
        grade, gen = _compute_grade_and_gen()
        return {
            "auto_enabled": bool(_STATE["auto_enabled"]),
            "load_failed": bool(_STATE.get("load_failed", False)),
            "persist_failed": bool(_STATE.get("persist_failed", False)),
            "degraded": is_security_persistence_degraded(),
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
    degraded_line = "\n⚠️ **Persistence:** DEGRADED (in-memory only — changes may not survive restart)\n" if st.get("degraded") else ""
    return (
        "🛡️ **SECURITY AUTO SELF-EVOLUTION** 🛡️\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"{notice_line}"
        f"{degraded_line}"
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
