"""10-Pillar Autonomous Self-Healing Engine for VIP Reaction & AI Chatbot:
1. RAM Pressure Auto-Trimmer (Koyeb 512MB shield + GC + SQLite WAL checkpoint)
2. Stale Session-Journal Lock Cleaner (.session-journal)
3. AI Half-Open Circuit Breaker & Cooldown Auto-Recovery
4. Clone Fleet Auto-Reconnector & Revoked-Token Isolator
5. Disk & Temp Bloat Auto-Cleaner (cache/ temp files)
6. Stuck Chat Batch / Orphaned Debounce Healer (chat_flow)
7. MongoDB Health & Auto-Recovery Probe
8. KeepAlive Web Server Watchdog & Auto-Restarter
9. Instagram Userbot Crashed-Task Auto-Restarter (respects challenge pause)
10. Dead-Model & Reaction FloodWait Auto-Reset Healer
"""

import asyncio
import gc
import logging
import os
import time
from typing import Any, Callable, Dict, List, Optional

LOGGER = logging.getLogger("nexichat.self_heal")

_REGISTERED_CACHES: List[Any] = []
_MONGO_HEALTHY: bool = True
_DEAD_MODEL_LAST_RESET_TS: float = 0.0

_HEAL_STATS: Dict[str, Any] = {
    "cycles": 0,
    "ram_heals": 0,
    "entries_trimmed": 0,
    "journals_cleaned": 0,
    "circuits_recovered": 0,
    "clones_reconnected": 0,
    "clones_isolated": 0,
    "temp_files_cleaned": 0,
    "stuck_batches_cleared": 0,
    "mongo_recoveries": 0,
    "keepalive_restarts": 0,
    "instagram_restarts": 0,
    "dead_models_reset": 0,
    "last_heal_ts": 0.0,
}


def register_bounded_cache(cache_obj: Any) -> Any:
    """Register a BoundedDict/dict so the self-healer can trim it under RAM pressure."""
    if cache_obj is not None and cache_obj not in _REGISTERED_CACHES:
        _REGISTERED_CACHES.append(cache_obj)
    return cache_obj


def get_process_rss_mb() -> float:
    """Read current process RSS memory in MB (Linux /proc/self/statm with safe fallback)."""
    try:
        with open("/proc/self/statm", "r", encoding="utf-8") as fh:
            parts = fh.read().split()
            if len(parts) >= 2:
                rss_pages = int(parts[1])
                page_size = os.sysconf("SC_PAGE_SIZE")
                return (rss_pages * page_size) / (1024 * 1024)
    except Exception:
        pass
    return 0.0


# 1. RAM Pressure Auto-Trimmer
def heal_ram_pressure(threshold_mb: float = 380.0, force: bool = False) -> Dict[str, Any]:
    """Trim registered caches, run gc.collect(), and checkpoint SQLite WAL when RAM is high."""
    rss_before = get_process_rss_mb()
    if not force and rss_before < threshold_mb:
        return {"healed": False, "rss_before_mb": round(rss_before, 1), "trimmed_entries": 0}

    trimmed = 0
    for cache in list(_REGISTERED_CACHES):
        try:
            if hasattr(cache, "trim_to"):
                trimmed += cache.trim_to(max(100, len(cache) // 2))
            elif isinstance(cache, dict) and len(cache) > 500:
                excess = len(cache) - 250
                for k in list(cache.keys())[:excess]:
                    cache.pop(k, None)
                    trimmed += 1
        except Exception:
            pass

    try:
        from nexichat.database import cold_store
        if hasattr(cold_store, "checkpoint_and_verify_cold_store"):
            cold_store.checkpoint_and_verify_cold_store()
    except Exception:
        pass

    gc.collect()
    rss_after = get_process_rss_mb()
    _HEAL_STATS["ram_heals"] += 1
    _HEAL_STATS["entries_trimmed"] += trimmed
    _HEAL_STATS["last_heal_ts"] = time.time()
    LOGGER.warning(
        "🩺 [Self-Heal] RAM trim completed: %.1fMB -> %.1fMB (trimmed=%d entries)",
        rss_before,
        rss_after,
        trimmed,
    )
    return {
        "healed": True,
        "rss_before_mb": round(rss_before, 1),
        "rss_after_mb": round(rss_after, 1),
        "trimmed_entries": trimmed,
    }


# 2. Stale Session-Journal Lock Cleaner
def heal_corrupted_session_journals(work_dir: str = ".") -> List[str]:
    """Remove stale Telegram SQLite .session-journal lock files that cause database-is-locked crashes."""
    removed: List[str] = []
    try:
        for entry in os.listdir(work_dir):
            if entry.endswith(".session-journal"):
                full_path = os.path.join(work_dir, entry)
                if os.path.isfile(full_path):
                    try:
                        os.remove(full_path)
                        removed.append(entry)
                    except OSError:
                        pass
    except OSError:
        pass
    if removed:
        _HEAL_STATS["journals_cleaned"] += len(removed)
        _HEAL_STATS["last_heal_ts"] = time.time()
        LOGGER.info("🩺 [Self-Heal] Cleaned stale session journals: %s", removed)
    return removed


# 3. AI Half-Open Circuit Breaker & Cooldown Auto-Recovery
def heal_ai_provider_circuits(now_ts: Optional[float] = None) -> Dict[str, int]:
    """Half-open circuit breaker healer: prune expired key/model cooldowns & reset expired global circuits."""
    now = time.time() if now_ts is None else float(now_ts)
    recovered_keys = 0
    recovered_models = 0
    circuits_reset = 0
    try:
        from nexichat.modules.helpers import ai

        key_cd = getattr(ai, "_key_cooldowns", None)
        if isinstance(key_cd, dict):
            for k in [k for k, exp in list(key_cd.items()) if isinstance(exp, (int, float)) and exp <= now]:
                key_cd.pop(k, None)
                recovered_keys += 1

        km_cd = getattr(ai, "_key_model_cooldowns", None)
        if isinstance(km_cd, dict):
            for k in [k for k, exp in list(km_cd.items()) if isinstance(exp, (int, float)) and exp <= now]:
                km_cd.pop(k, None)
                recovered_models += 1

        if getattr(ai, "_auto_api_circuit_open_until", 0.0) and now >= float(ai._auto_api_circuit_open_until):
            ai.reset_auto_api_circuit()
            circuits_reset += 1

        if getattr(ai, "_pollinations_cooldown_until", 0.0) and now >= float(ai._pollinations_cooldown_until):
            ai._pollinations_cooldown_until = 0.0
            circuits_reset += 1
    except Exception as ex:
        LOGGER.debug("[Self-Heal] AI circuit check skipped: %s", ex)

    total = recovered_keys + recovered_models + circuits_reset
    if total > 0:
        _HEAL_STATS["circuits_recovered"] += total
        _HEAL_STATS["last_heal_ts"] = time.time()
    return {
        "recovered_keys": recovered_keys,
        "recovered_models": recovered_models,
        "circuits_reset": circuits_reset,
    }


# 4. Clone Fleet Auto-Reconnector & Revoked-Token Isolator
async def heal_disconnected_clones(
    clone_clients: Dict[Any, Any],
    *,
    retry_delay_s: float = 0.5,
) -> Dict[str, List[Any]]:
    """Auto-reconnect disconnected clone bots and isolate permanently revoked clones without hurting main bot."""
    reconnected: List[Any] = []
    isolated: List[Any] = []
    healthy: List[Any] = []

    fatal_tokens = ("AUTH_KEY_UNREGISTERED", "ACCESS_TOKEN_INVALID", "USER_DEACTIVATED", "SESSION_REVOKED")
    for cid, cli in list(clone_clients.items()):
        if getattr(cli, "is_connected", True):
            healthy.append(cid)
            continue
        try:
            start_fn = getattr(cli, "start", None)
            if callable(start_fn):
                res = start_fn()
                if asyncio.iscoroutine(res):
                    await res
                reconnected.append(cid)
                _HEAL_STATS["clones_reconnected"] += 1
                _HEAL_STATS["last_heal_ts"] = time.time()
        except Exception as ex:
            err_up = str(ex).upper()
            if any(tok in err_up for tok in fatal_tokens):
                clone_clients.pop(cid, None)
                isolated.append(cid)
                _HEAL_STATS["clones_isolated"] += 1
                _HEAL_STATS["last_heal_ts"] = time.time()
                LOGGER.warning("🩺 [Self-Heal] Isolated revoked clone %s: %s", cid, ex)
            else:
                if retry_delay_s > 0:
                    await asyncio.sleep(min(retry_delay_s, 1.0))

    return {"healthy": healthy, "reconnected": reconnected, "isolated": isolated}


# 5. Disk & Temp Bloat Auto-Cleaner
def heal_disk_and_temp_bloat(
    cache_dir: str = "cache",
    *,
    max_age_s: float = 1800.0,
    max_total_mb: float = 80.0,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Delete stale temp/media files or oldest files when cache_dir exceeds max_total_mb."""
    if not os.path.isdir(cache_dir):
        return {"deleted": 0, "freed_mb": 0.0}
    now = time.time() if now_ts is None else float(now_ts)
    temp_exts = (".mp3", ".ogg", ".wav", ".jpg", ".jpeg", ".png", ".webp", ".tmp", ".part", ".mp4")
    files: List[tuple] = []
    for entry in os.listdir(cache_dir):
        if not entry.lower().endswith(temp_exts):
            continue
        fpath = os.path.join(cache_dir, entry)
        if not os.path.isfile(fpath):
            continue
        try:
            st = os.stat(fpath)
            files.append((st.st_mtime, st.st_size, fpath))
        except OSError:
            pass

    deleted = 0
    freed_bytes = 0
    remaining: List[tuple] = []
    for mtime, size, fpath in files:
        if (now - mtime) >= max_age_s:
            try:
                os.remove(fpath)
                deleted += 1
                freed_bytes += size
                continue
            except OSError:
                pass
        remaining.append((mtime, size, fpath))

    # If still over max_total_mb, evict oldest first
    remaining.sort(key=lambda x: x[0])
    total_bytes = sum(x[1] for x in remaining)
    max_bytes = int(max_total_mb * 1024 * 1024)
    for _mtime, size, fpath in remaining:
        if total_bytes <= max_bytes:
            break
        try:
            os.remove(fpath)
            deleted += 1
            freed_bytes += size
            total_bytes -= size
        except OSError:
            pass

    if deleted > 0:
        _HEAL_STATS["temp_files_cleaned"] += deleted
        _HEAL_STATS["last_heal_ts"] = time.time()
    return {"deleted": deleted, "freed_mb": round(freed_bytes / (1024 * 1024), 2)}


# 6. Stuck Chat Batch / Orphaned Debounce Healer
def heal_stuck_chat_locks_and_batches(max_batch_age_s: float = 120.0, now_mono: Optional[float] = None) -> int:
    """Clear stale orphaned message batches in ChatTurnCoordinator so no chat stays frozen."""
    cleared = 0
    now_m = time.monotonic() if now_mono is None else float(now_mono)
    try:
        from nexichat.core import chat_flow
        coord = getattr(chat_flow, "chat_turn_coordinator", None)
        batches = getattr(coord, "_batches", None)
        if isinstance(batches, dict):
            for key, bdata in list(batches.items()):
                started = float(bdata.get("started_at", 0.0)) if isinstance(bdata, dict) else 0.0
                if started > 0.0 and (now_m - started) >= max_batch_age_s:
                    batches.pop(key, None)
                    cleared += 1
    except Exception:
        pass
    if cleared > 0:
        _HEAL_STATS["stuck_batches_cleared"] += cleared
        _HEAL_STATS["last_heal_ts"] = time.time()
        LOGGER.warning("🩺 [Self-Heal] Cleared %d stuck chat debounce batches", cleared)
    return cleared


# 7. MongoDB Health & Auto-Recovery Probe
async def heal_mongodb_connection(mongo_client: Any = None, timeout_s: float = 4.0) -> Dict[str, Any]:
    """Ping MongoDB cleanly; tracks degraded->healthy recovery transitions without blocking event loop."""
    global _MONGO_HEALTHY
    cli = mongo_client
    if cli is None:
        try:
            from nexichat import mongodb as default_mongo
            cli = getattr(default_mongo, "client", None)
        except Exception:
            cli = None

    if cli is None or not hasattr(cli, "admin"):
        return {"online": False, "recovered": False, "mode": "in_memory"}

    was_healthy = _MONGO_HEALTHY
    try:
        cmd = cli.admin.command("ping")
        if asyncio.iscoroutine(cmd):
            await asyncio.wait_for(cmd, timeout=timeout_s)
        _MONGO_HEALTHY = True
        recovered = not was_healthy
        if recovered:
            _HEAL_STATS["mongo_recoveries"] += 1
            _HEAL_STATS["last_heal_ts"] = time.time()
            LOGGER.info("🩺 [Self-Heal] MongoDB connection recovered!")
        return {"online": True, "recovered": recovered, "mode": "atlas"}
    except Exception as ex:
        _MONGO_HEALTHY = False
        LOGGER.warning("🩺 [Self-Heal] MongoDB degraded (staying on SQLite/RAM): %s", ex)
        return {"online": False, "recovered": False, "mode": "degraded"}


# 8. KeepAlive Web Server Watchdog & Auto-Restarter
async def heal_keepalive_web_server(
    probe_fn: Optional[Callable[[], Any]] = None,
    restart_fn: Optional[Callable[[], Any]] = None,
) -> Dict[str, Any]:
    """Probe the KeepAlive/MiniApp HTTP server and auto-restart it if unresponsive."""
    if probe_fn is None:
        return {"healthy": True, "restarted": False}
    try:
        res = probe_fn()
        if asyncio.iscoroutine(res):
            res = await asyncio.wait_for(res, timeout=5.0)
        if res:
            return {"healthy": True, "restarted": False}
    except Exception:
        pass

    if callable(restart_fn):
        try:
            r = restart_fn()
            if asyncio.iscoroutine(r):
                await r
            _HEAL_STATS["keepalive_restarts"] += 1
            _HEAL_STATS["last_heal_ts"] = time.time()
            LOGGER.warning("🩺 [Self-Heal] KeepAlive web server was unresponsive — auto-restarted!")
            return {"healthy": False, "restarted": True}
        except Exception as ex:
            LOGGER.warning("🩺 [Self-Heal] KeepAlive restart failed: %s", ex)
    return {"healthy": False, "restarted": False}


# 9. Instagram Userbot Crashed-Task Auto-Restarter
async def heal_instagram_worker(ig_bot: Any = None) -> Dict[str, Any]:
    """Restart Instagram userbot worker if it unexpectedly exited (never overrides challenge pause)."""
    if ig_bot is None:
        return {"status": "not_configured", "restarted": False}
    if not getattr(ig_bot, "is_running", False):
        return {"status": "stopped_intentionally", "restarted": False}
    if getattr(ig_bot, "challenge_paused", False):
        return {"status": "paused_for_challenge", "restarted": False}

    task = getattr(ig_bot, "_worker_task", None) or getattr(ig_bot, "worker_task", None)
    if task is not None and not task.done():
        return {"status": "healthy", "restarted": False}

    start_fn = getattr(ig_bot, "restart_worker", None) or getattr(ig_bot, "start_worker", None)
    if callable(start_fn):
        res = start_fn()
        if asyncio.iscoroutine(res):
            await res
        _HEAL_STATS["instagram_restarts"] += 1
        _HEAL_STATS["last_heal_ts"] = time.time()
        LOGGER.warning("🩺 [Self-Heal] Restarted crashed Instagram userbot worker")
        return {"status": "restarted", "restarted": True}
    return {"status": "no_restart_hook", "restarted": False}


# 10. Dead-Model & Reaction FloodWait Auto-Reset Healer
def heal_floodwait_and_dead_models(reset_interval_s: float = 21600.0, now_ts: Optional[float] = None) -> Dict[str, int]:
    """Periodically clear stale _dead_models (every 6h) & expired reaction FloodWait shields."""
    global _DEAD_MODEL_LAST_RESET_TS
    now = time.time() if now_ts is None else float(now_ts)
    dead_cleared = 0
    fw_cleared = 0

    try:
        from nexichat.modules.helpers import ai
        dead_obj = getattr(ai, "_dead_models", None)
        if isinstance(dead_obj, dict) and dead_obj:
            expired = [m for m, exp in list(dead_obj.items()) if isinstance(exp, (int, float)) and exp <= now]
            for m in expired:
                dead_obj.pop(m, None)
                dead_cleared += 1
            if not expired and (now - _DEAD_MODEL_LAST_RESET_TS) >= reset_interval_s:
                dead_cleared += len(dead_obj)
                dead_obj.clear()
                _DEAD_MODEL_LAST_RESET_TS = now
        elif isinstance(dead_obj, set) and dead_obj and (now - _DEAD_MODEL_LAST_RESET_TS) >= reset_interval_s:
            dead_cleared = len(dead_obj)
            dead_obj.clear()
            _DEAD_MODEL_LAST_RESET_TS = now
    except Exception:
        pass

    try:
        from nexichat.modules.helpers import reaction_utils as ru
        fw_until = float(getattr(ru, "_REACTION_FLOODWAIT_UNTIL", 0.0) or 0.0)
        if fw_until > 0.0 and now >= fw_until:
            ru._REACTION_FLOODWAIT_UNTIL = 0.0
            fw_cleared = 1
    except Exception:
        pass

    if dead_cleared > 0:
        _HEAL_STATS["dead_models_reset"] += dead_cleared
        _HEAL_STATS["last_heal_ts"] = time.time()
    return {"dead_models_cleared": dead_cleared, "floodwait_cleared": fw_cleared}


def get_self_heal_status() -> Dict[str, Any]:
    """Return live 10-pillar self-healing telemetry snapshot for diagnostics, /storage & /api."""
    return {
        **dict(_HEAL_STATS),
        "mongo_healthy": _MONGO_HEALTHY,
        "rss_mb": round(get_process_rss_mb(), 1),
        "registered_caches": len(_REGISTERED_CACHES),
    }


class SelfHealWatchdog:
    """Periodic async watchdog running all self-healing pillars automatically."""

    def __init__(
        self,
        *,
        interval_s: float = 60.0,
        ram_threshold_mb: float = 380.0,
        extra_checks: Optional[List[Callable[[], Any]]] = None,
    ):
        self.interval_s = max(5.0, float(interval_s))
        self.ram_threshold_mb = float(ram_threshold_mb)
        self.extra_checks = list(extra_checks or [])
        self._task: Optional[asyncio.Task] = None
        self._running = False

    def start(self) -> Optional[asyncio.Task]:
        if self._running:
            return self._task
        self._running = True
        self._task = asyncio.create_task(self._loop(), name="nexichat-self-heal")
        return self._task

    async def stop(self) -> None:
        self._running = False
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
        self._task = None

    async def run_once(self) -> Dict[str, Any]:
        """Execute a single full self-healing cycle across core pillars immediately."""
        _HEAL_STATS["cycles"] += 1
        ram = heal_ram_pressure(threshold_mb=self.ram_threshold_mb)
        ai_c = heal_ai_provider_circuits()
        disk = heal_disk_and_temp_bloat()
        batches = heal_stuck_chat_locks_and_batches()
        models = heal_floodwait_and_dead_models()
        for fn in self.extra_checks:
            try:
                res = fn()
                if asyncio.iscoroutine(res):
                    await res
            except Exception as ex:
                LOGGER.debug("[Self-Heal] Extra check error: %s", ex)
        return {
            "ram": ram,
            "ai_circuits": ai_c,
            "disk": disk,
            "stuck_batches": batches,
            "models": models,
            "status": get_self_heal_status(),
        }

    async def _loop(self) -> None:
        while self._running:
            try:
                await asyncio.sleep(self.interval_s)
                if not self._running:
                    break
                await self.run_once()
            except asyncio.CancelledError:
                break
            except Exception as ex:
                LOGGER.warning("[Self-Heal] Watchdog cycle error: %s", ex)
