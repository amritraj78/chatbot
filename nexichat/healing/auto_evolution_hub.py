"""Unified 11-Pillar Master Autonomous Self-Evolution, Self-Healing & Self-Learning Hub.

Centralizes all 9 AUTO evolution engines (eliminating duplicated orchestration
across main/clone sentinel panels) and adds Pillar 9: Autonomous API & Runtime
Self-Evolution (api_shield cooldown recovery + RAM/GC hygiene + rolling health grade).
"""

from __future__ import annotations

import gc
import logging
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict

LOGGER = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))
_META_KEY_P9 = "api_runtime_auto_evolution_v1"
_LOCK = threading.RLock()

_P9_STATE: Dict[str, Any] = {
    "auto_enabled": True,
    "generation": 1,
    "cycles": 0,
    "healed_circuits": 0,
    "gc_reclaims": 0,
    "grade": "A+",
    "last_heal_ist": "",
    "last_heal_ts": 0.0,
}
_LOADED = False


def _now_ist_str() -> str:
    return datetime.now(_IST).strftime("%Y-%m-%d %H:%M:%S IST")


def _load_p9_state() -> None:
    global _LOADED
    if _LOADED:
        return
    with _LOCK:
        if _LOADED:
            return
        try:
            from nexichat.database.cold_store import load_evolution_meta

            parsed = load_evolution_meta(_META_KEY_P9)
            if isinstance(parsed, dict):
                _P9_STATE.update(parsed)
            _LOADED = True
        except Exception as exc:
            LOGGER.debug("[AutoEvoHub] P9 meta load notice: %s", exc)


def _persist_p9_state() -> None:
    try:
        from nexichat.database.cold_store import save_evolution_meta

        with _LOCK:
            payload = dict(_P9_STATE)
        save_evolution_meta(_META_KEY_P9, payload)
    except Exception as exc:
        LOGGER.debug("[AutoEvoHub] P9 meta persist notice: %s", exc)


def is_api_runtime_auto_evolve_enabled() -> bool:
    _load_p9_state()
    with _LOCK:
        return bool(_P9_STATE.get("auto_enabled", True))


def set_api_runtime_auto_evolve_enabled(enabled: bool) -> bool:
    _load_p9_state()
    with _LOCK:
        _P9_STATE["auto_enabled"] = bool(enabled)
    _persist_p9_state()
    return bool(enabled)


def get_api_runtime_evolution_stats() -> Dict[str, Any]:
    _load_p9_state()
    with _LOCK:
        return dict(_P9_STATE)


def run_api_runtime_autonomous_self_heal() -> Dict[str, Any]:
    """Pillar 9: Self-heal expired API circuits/cooldowns and reclaim stale runtime RAM."""
    _load_p9_state()
    t0 = time.perf_counter()
    healed_circuits = 0
    gc_reclaims = 0

    try:
        from nexichat.healing.watchdog import (
            heal_ai_provider_circuits,
            heal_floodwait_and_dead_models,
        )

        c_res = heal_ai_provider_circuits() or {}
        m_res = heal_floodwait_and_dead_models() or {}
        c_count = (
            int(c_res.get("recovered_keys", 0) or 0)
            + int(c_res.get("recovered_models", 0) or 0)
            + int(c_res.get("circuits_reset", 0) or 0)
            + int(c_res.get("healed", 0) or 0)
        )
        m_count = (
            int(m_res.get("dead_models_cleared", 0) or 0)
            + int(m_res.get("floodwait_cleared", 0) or 0)
            + int(m_res.get("cleared_models", 0) or 0)
        )
        healed_circuits += c_count + m_count
    except Exception as exc:
        LOGGER.debug("[AutoEvoHub] API circuit heal notice: %s", exc)

    try:
        reclaimed = gc.collect()
        if reclaimed > 0:
            gc_reclaims = int(reclaimed)
    except Exception:
        pass

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    with _LOCK:
        _P9_STATE["cycles"] = int(_P9_STATE.get("cycles", 0)) + 1
        _P9_STATE["generation"] = int(_P9_STATE.get("generation", 1)) + 1
        _P9_STATE["healed_circuits"] = int(_P9_STATE.get("healed_circuits", 0)) + healed_circuits
        _P9_STATE["gc_reclaims"] = int(_P9_STATE.get("gc_reclaims", 0)) + gc_reclaims
        _P9_STATE["grade"] = "A+" if elapsed_ms < 250.0 else ("A" if elapsed_ms < 600.0 else "B+")
        _P9_STATE["last_heal_ist"] = _now_ist_str()
        _P9_STATE["last_heal_ts"] = time.time()
        snap = dict(_P9_STATE)
    _persist_p9_state()
    snap["elapsed_ms"] = elapsed_ms
    return snap


def set_all_pillars_auto_mode(enabled: bool) -> Dict[str, Any]:
    """Atomically toggle AUTO mode across all 9 self-evolution engines."""
    from nexichat.ai.games_evolution import set_games_auto_evolve
    from nexichat.ai.offline_evolution import set_offline_auto_evolve
    from nexichat.ai.self_evolution import set_evolution_auto_mode
    from nexichat.healing.broadcast_evolution import set_broadcast_auto_evolve
    from nexichat.healing.clone_brain import clone_brain
    from nexichat.healing.command_evolution import set_command_auto_evolve_enabled
    from nexichat.healing.db_evolution import set_db_auto_evolve_enabled
    from nexichat.healing.memory_evolution import set_memory_auto_evolve_enabled
    from nexichat.healing.persona_evolution import set_persona_auto_evolve_enabled
    from nexichat.healing.security_evolution import set_security_auto_evolve_enabled
    from nexichat.healing.userbot_evolution import set_userbot_auto_evolve

    from nexichat.ai.games_evolution import is_games_auto_evolve_enabled
    from nexichat.ai.offline_evolution import is_offline_auto_evolve_enabled
    from nexichat.ai.self_evolution import is_evolution_auto_mode
    from nexichat.healing.broadcast_evolution import is_broadcast_auto_evolve_enabled
    from nexichat.healing.command_evolution import is_command_auto_evolve_enabled
    from nexichat.healing.db_evolution import is_db_auto_evolve_enabled
    from nexichat.healing.memory_evolution import is_memory_auto_evolve_enabled
    from nexichat.healing.persona_evolution import is_persona_auto_evolve_enabled
    from nexichat.healing.security_evolution import is_security_auto_evolve_enabled
    from nexichat.healing.userbot_evolution import is_userbot_auto_evolve_enabled

    en = bool(enabled)
    pillars = [
        ("core_ai", is_evolution_auto_mode, set_evolution_auto_mode),
        ("offline", is_offline_auto_evolve_enabled, set_offline_auto_evolve),
        ("userbot", is_userbot_auto_evolve_enabled, set_userbot_auto_evolve),
        ("clone_brain", clone_brain.is_auto_evolve_enabled, clone_brain.set_auto_evolve),
        ("broadcast", is_broadcast_auto_evolve_enabled, set_broadcast_auto_evolve),
        ("games", is_games_auto_evolve_enabled, set_games_auto_evolve),
        ("db", is_db_auto_evolve_enabled, set_db_auto_evolve_enabled),
        ("security", is_security_auto_evolve_enabled, set_security_auto_evolve_enabled),
        ("api_runtime", is_api_runtime_auto_evolve_enabled, set_api_runtime_auto_evolve_enabled),
        ("memory", is_memory_auto_evolve_enabled, set_memory_auto_evolve_enabled),
        ("command", is_command_auto_evolve_enabled, set_command_auto_evolve_enabled),
        ("persona", is_persona_auto_evolve_enabled, set_persona_auto_evolve_enabled),
    ]
    applied = []
    for pname, getter, setter in pillars:
        try:
            prev = bool(getter())
            setter(en)
            applied.append((pname, prev, setter))
        except Exception as exc:
            for _rp, prev_val, rsetter in reversed(applied):
                try:
                    rsetter(prev_val)
                except Exception:
                    pass
            return {"pillars": 12, "ok": False, "auto_enabled": en, "rolled_back": True, "failed_pillar": pname, "error": str(exc)}
    return {"pillars": 12, "ok": True, "auto_enabled": en}


def run_full_12_pillar_cycle() -> Dict[str, Any]:
    """Run an exception-isolated autonomous self-heal & evolution cycle with per-pillar enable checks (T1-10)."""
    results: Dict[str, Any] = {"pillars": 12, "ok": True}

    try:
        from nexichat.ai.self_evolution import is_evolution_auto_mode, run_autonomous_self_heal_cycle
        results["core_ai"] = (run_autonomous_self_heal_cycle() or {}) if is_evolution_auto_mode() else {"skipped": True}
    except Exception as exc:
        results["core_ai"] = {"error": str(exc)}

    try:
        from nexichat.healing.userbot_evolution import is_userbot_auto_evolve_enabled, prune_expired_userbot_evolution_state
        results["userbot_pruned"] = int(prune_expired_userbot_evolution_state() or 0) if is_userbot_auto_evolve_enabled() else 0
    except Exception as exc:
        results["userbot_pruned"] = 0
        LOGGER.debug("[AutoEvoHub] userbot prune notice: %s", exc)

    try:
        from nexichat.healing.db_evolution import is_db_auto_evolve_enabled, run_db_autonomous_self_heal
        results["db"] = (run_db_autonomous_self_heal() or {}) if is_db_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["db"] = {"error": str(exc)}

    try:
        from nexichat.healing.security_evolution import is_security_auto_evolve_enabled, run_security_autonomous_self_heal
        results["security"] = (run_security_autonomous_self_heal() or {}) if is_security_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["security"] = {"error": str(exc)}

    try:
        results["api_runtime"] = run_api_runtime_autonomous_self_heal() if is_api_runtime_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["api_runtime"] = {"error": str(exc)}

    try:
        from nexichat.healing.memory_evolution import is_memory_auto_evolve_enabled, run_memory_autonomous_self_heal
        results["memory"] = (run_memory_autonomous_self_heal() or {}) if is_memory_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["memory"] = {"error": str(exc)}

    try:
        from nexichat.healing.command_evolution import is_command_auto_evolve_enabled, run_command_autonomous_self_heal
        results["command"] = (run_command_autonomous_self_heal() or {}) if is_command_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["command"] = {"error": str(exc)}

    try:
        from nexichat.healing.persona_evolution import is_persona_auto_evolve_enabled, run_persona_autonomous_self_heal
        results["persona"] = (run_persona_autonomous_self_heal() or {}) if is_persona_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["persona"] = {"error": str(exc)}

    try:
        from nexichat.ai.offline_evolution import is_offline_auto_evolve_enabled, run_offline_brain_self_heal
        results["offline"] = (run_offline_brain_self_heal() or {}) if is_offline_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["offline"] = {"error": str(exc)}

    try:
        from nexichat.healing.clone_brain import clone_brain
        results["clone_brain"] = (
            (clone_brain.run_fleet_autonomous_self_heal() or {})
            if clone_brain.is_auto_evolve_enabled()
            else {"skipped": True}
        )
    except Exception as exc:
        results["clone_brain"] = {"error": str(exc)}

    try:
        from nexichat.healing.broadcast_evolution import is_broadcast_auto_evolve_enabled, run_broadcast_self_heal
        results["broadcast"] = (run_broadcast_self_heal() or {}) if is_broadcast_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["broadcast"] = {"error": str(exc)}

    try:
        from nexichat.ai.games_evolution import is_games_auto_evolve_enabled, run_games_self_heal
        results["games"] = (run_games_self_heal() or {}) if is_games_auto_evolve_enabled() else {"skipped": True}
    except Exception as exc:
        results["games"] = {"error": str(exc)}

    if any(isinstance(v, dict) and "error" in v for v in results.values()):
        results["ok"] = False
    return results


run_full_11_pillar_cycle = run_full_12_pillar_cycle
run_full_10_pillar_cycle = run_full_12_pillar_cycle
run_full_9_pillar_cycle = run_full_12_pillar_cycle


def get_master_evolution_snapshot() -> Dict[str, Any]:
    """Collect a live 12-pillar snapshot for /autoevolve and /health."""
    from nexichat.ai.games_evolution import get_games_evolution_status
    from nexichat.ai.offline_evolution import get_offline_evolution_status
    from nexichat.ai.self_evolution import get_self_evolution_report
    from nexichat.healing.broadcast_evolution import get_broadcast_evolution_status
    from nexichat.healing.clone_brain import clone_brain
    from nexichat.healing.command_evolution import get_command_evolution_stats
    from nexichat.healing.db_evolution import get_db_evolution_stats
    from nexichat.healing.memory_evolution import get_memory_evolution_stats
    from nexichat.healing.persona_evolution import get_persona_evolution_stats
    from nexichat.healing.security_evolution import get_security_evolution_stats
    from nexichat.healing.userbot_evolution import is_userbot_auto_evolve_enabled

    core = get_self_evolution_report()
    off = get_offline_evolution_status()
    bc = get_broadcast_evolution_status()
    gm = get_games_evolution_status()
    db_st = get_db_evolution_stats()
    sec_st = get_security_evolution_stats()
    p9_st = get_api_runtime_evolution_stats()
    mem_st = get_memory_evolution_stats()
    cmd_st = get_command_evolution_stats()
    per_st = get_persona_evolution_stats()
    ub_on = bool(is_userbot_auto_evolve_enabled())
    fl_on = bool(clone_brain.is_auto_evolve_enabled())

    flags = [
        bool(core.get("auto_mode")),
        bool(off.get("auto_mode")),
        ub_on,
        fl_on,
        bool(bc.get("auto_mode")),
        bool(gm.get("auto_mode")),
        bool(db_st.get("auto_enabled")),
        bool(sec_st.get("auto_enabled")),
        bool(p9_st.get("auto_enabled")),
        bool(mem_st.get("auto_enabled")),
        bool(cmd_st.get("auto_enabled")),
        bool(per_st.get("auto_mode")),
    ]
    enabled_cnt = sum(1 for f in flags if f)
    overall_grade = "A+" if enabled_cnt == 12 else ("A" if enabled_cnt >= 10 else ("B+" if enabled_cnt >= 7 else "B"))
    return {
        "pillars": 12,
        "auto_enabled_count": enabled_cnt,
        "overall_grade": overall_grade,
        "db_grade": db_st.get("grade", "A+"),
        "security_grade": sec_st.get("grade", "A+"),
        "api_runtime_grade": p9_st.get("grade", "A+"),
        "memory_grade": mem_st.get("grade", "A+"),
        "command_grade": cmd_st.get("grade", "A+"),
        "memory": mem_st,
        "command": cmd_st,
        "persona": per_st,
        "core": core,
        "offline": off,
        "userbot_on": ub_on,
        "fleet_on": fl_on,
        "fleet_grade": clone_brain.compute_fleet_grade(),
        "fleet_vibe": getattr(clone_brain, "_hive_mind_vibe", "balanced"),
        "broadcast": bc,
        "games": gm,
        "db": db_st,
        "security": sec_st,
        "api_runtime": p9_st,
    }


def format_master_autoevolve_report(notice: str = "") -> str:
    """Render the unified 12-pillar Master Auto Self-Evolution Command Center card."""
    snap = get_master_evolution_snapshot()
    core = snap["core"]
    off = snap["offline"]
    bc = snap["broadcast"]
    gm = snap["games"]
    db_st = snap["db"]
    sec_st = snap["security"]
    p9_st = snap["api_runtime"]
    mem_st = snap["memory"]
    cmd_st = snap["command"]
    per_st = snap["persona"]

    def _b(flag: bool) -> str:
        return "🟢 AUTO" if flag else "🔴 OFF"

    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        f"🌌 **MASTER AUTO SELF-EVOLUTION COMMAND CENTER** (`{snap['auto_enabled_count']}/12 AUTO` • Grade `{snap['overall_grade']}`)\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧠 **1. Core AI Evolve:** {_b(core['auto_mode'])} | `Gen {core['generation']}` • Grade `{core['health_grade']}`\n"
        f"📴 **2. Offline/429 Brain:** {_b(off['auto_mode'])} | `Gen {off['generation']}` • Acc `{off['accuracy_pct']}%`\n"
        f"🤖 **3. Userbot Telegram:** {_b(snap['userbot_on'])} | Style DNA + Anti-Ban Pacer\n"
        f"🧬 **4. Clone Fleet Hive:** {_b(snap['fleet_on'])} | Grade `{snap['fleet_grade']}` • Vibe `{snap['fleet_vibe']}`\n"
        f"📢 **5. Broadcast Engine:** {_b(bc['auto_mode'])} | `Gen {bc['generation']}` • Rate `{bc['delivery_rate_pct']}%`\n"
        f"🎮 **6. Games Engine:** {_b(gm['auto_mode'])} | `Gen {gm['generation']}` • Matches `{gm['total_matches']}`\n"
        f"🗄️ **7. Database Engine:** {_b(db_st['auto_enabled'])} | `Gen {db_st['generation']}` • Grade `{db_st['grade']}`\n"
        f"🛡️ **8. Security Shield:** {_b(sec_st['auto_enabled'])} | `Gen {sec_st['generation']}` • Grade `{sec_st['grade']}`\n"
        f"⚡ **9. API & Runtime:** {_b(p9_st['auto_enabled'])} | `Gen {p9_st['generation']}` • Grade `{p9_st['grade']}`\n"
        f"💭 **10. Memory & Engagement:** {_b(mem_st['auto_enabled'])} | `Gen {mem_st['generation']}` • Grade `{mem_st['grade']}`\n"
        f"🎛️ **11. Command & UX Engine:** {_b(cmd_st['auto_enabled'])} | `Gen {cmd_st['generation']}` • Grade `{cmd_st['grade']}`\n"
        f"🎭 **12. Persona & Quality:** {_b(per_st['auto_mode'])} | Score `{per_st['quality_score_pct']}%` • Bias `{per_st['adaptive_brevity_bias']}`"
        f"{note_line}"
    )


def run_autonomous_self_audit() -> Dict[str, Any]:
    """Run a live autonomous self-diagnostic across SQLite, 12 AUTO pillars, and RAM; auto-heal if degraded."""
    import os as _os
    from nexichat.database.cold_store import run_sqlite_health_pragma

    t0 = time.perf_counter()
    sqlite_status = run_sqlite_health_pragma("quick_check")
    snap = get_master_evolution_snapshot()

    ram_mb = 0.0
    try:
        if _os.path.exists("/proc/self/status"):
            with open("/proc/self/status", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("VmRSS:"):
                        parts = line.split()
                        if len(parts) >= 2:
                            ram_mb = round(int(parts[1]) / 1024.0, 1)
                        break
    except Exception:
        ram_mb = 0.0

    degraded = (
        sqlite_status != "ok"
        or snap.get("overall_grade") in ("B", "C")
        or ram_mb > 420.0
    )
    auto_healed = False
    if degraded:
        try:
            run_full_12_pillar_cycle()
            gc.collect()
            auto_healed = True
            sqlite_status = run_sqlite_health_pragma("quick_check", checkpoint=True)
            snap = get_master_evolution_snapshot()
        except Exception as exc:
            LOGGER.debug("[AutoEvoHub] self-audit heal notice: %s", exc)

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "ok": sqlite_status == "ok",
        "sqlite": sqlite_status,
        "pillars": snap.get("pillars", 12),
        "auto_enabled_count": snap.get("auto_enabled_count", 0),
        "overall_grade": snap.get("overall_grade", "A+"),
        "ram_mb": ram_mb,
        "auto_healed": auto_healed,
        "elapsed_ms": elapsed_ms,
        "audited_ist": _now_ist_str(),
    }
