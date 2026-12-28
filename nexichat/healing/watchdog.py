"""12-Pillar Autonomous Self-Healing & Evolution Engine for VIP Reaction & AI Chatbot:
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
import inspect
import logging
import os
import random
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

LOGGER = logging.getLogger("nexichat.self_heal")

_REGISTERED_CACHES: List[Any] = []
_REGISTERED_CACHE_NAMES: Dict[int, str] = {}
_TRIM_EXEMPT_CACHE_IDS: set = set()
_TRIM_EXEMPT_PRUNERS: Dict[int, Callable[[], int]] = {}
_BG_JOB_METRICS: Dict[str, Dict[str, Any]] = {}
_PSUTIL_PROC: Any = None
_PSUTIL_PRIMED: bool = False
_LAST_HOURLY_PERF_LOG_TS: float = 0.0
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


def register_bounded_cache(
    cache_obj: Any,
    name: str = "",
    *,
    trim_exempt: bool = False,
    expired_pruner: Optional[Callable[[], int]] = None,
) -> Any:
    """Register a BoundedDict/dict so the self-healer can monitor/trim it under RAM pressure.

    Caches marked ``trim_exempt=True`` (e.g. /forget tombstones, STOP cooldowns, pending-confirm
    states) are NEVER size-trimmed by ``heal_ram_pressure``; only time-expired entries are pruned
    when ``expired_pruner`` is provided.
    """
    if cache_obj is not None:
        cid = id(cache_obj)
        if not any(c is cache_obj for c in _REGISTERED_CACHES):
            _REGISTERED_CACHES.append(cache_obj)
        if name:
            _REGISTERED_CACHE_NAMES[cid] = str(name)[:48]
        if trim_exempt:
            _TRIM_EXEMPT_CACHE_IDS.add(cid)
        if expired_pruner is not None:
            _TRIM_EXEMPT_PRUNERS[cid] = expired_pruner
    return cache_obj


def get_top_cache_sizes(top_n: int = 5) -> List[Tuple[str, int]]:
    """Return top-N registered caches sorted by current entry count (PERF-10)."""
    items: List[Tuple[str, int]] = []
    for idx, cache in enumerate(tuple(_REGISTERED_CACHES)):
        try:
            sz = len(cache)
        except Exception:
            continue
        cname = _REGISTERED_CACHE_NAMES.get(id(cache)) or f"cache_{idx + 1}"
        items.append((cname, int(sz)))
    items.sort(key=lambda x: x[1], reverse=True)
    return items[: max(1, int(top_n))]


def record_bg_job_run(job_name: str, duration_ms: float, *, now_ts: Optional[float] = None) -> None:
    """Record last-run timestamp and duration for a background job (PERF-10)."""
    jname = str(job_name or "unknown").strip()[:40]
    if not jname:
        return
    if len(_BG_JOB_METRICS) >= 64 and jname not in _BG_JOB_METRICS:
        _BG_JOB_METRICS.pop(next(iter(_BG_JOB_METRICS)), None)
    prev = _BG_JOB_METRICS.get(jname) or {}
    _BG_JOB_METRICS[jname] = {
        "last_run_ts": float(now_ts if now_ts is not None else time.time()),
        "duration_ms": round(max(0.0, float(duration_ms)), 1),
        "runs": int(prev.get("runs", 0)) + 1,
    }


def get_bg_job_metrics() -> Dict[str, Dict[str, Any]]:
    """Return shallow snapshot of recorded background job timings (PERF-10)."""
    return {k: dict(v) for k, v in _BG_JOB_METRICS.items()}


def sample_process_cpu_percent(proc: Any = None, *, sample_interval_s: float = 0.05) -> float:
    """Sample process CPU% reliably without returning unprimed 0.0 on first call (PERF-10)."""
    global _PSUTIL_PROC, _PSUTIL_PRIMED
    try:
        target = proc
        if target is None:
            if _PSUTIL_PROC is None:
                import psutil
                _PSUTIL_PROC = psutil.Process()
                _PSUTIL_PRIMED = False
            target = _PSUTIL_PROC
        if proc is not None:
            val = float(target.cpu_percent(interval=sample_interval_s))
            return round(max(0.0, val), 1)
        if not _PSUTIL_PRIMED:
            val = float(target.cpu_percent(interval=sample_interval_s))
            _PSUTIL_PRIMED = True
            return round(max(0.0, val), 1)
        val = float(target.cpu_percent(interval=None))
        return round(max(0.0, val), 1)
    except Exception:
        return 0.0


class SustainedCpuTracker:
    """Detect sustained high CPU (>=80% for >=5 min) with 1-hour owner alert cooldown (PERF-10)."""

    def __init__(
        self,
        *,
        threshold_pct: float = 80.0,
        sustain_seconds: float = 300.0,
        cooldown_seconds: float = 3600.0,
    ) -> None:
        self.threshold_pct = float(threshold_pct)
        self.sustain_seconds = float(sustain_seconds)
        self.cooldown_seconds = float(cooldown_seconds)
        self._high_since_ts: Optional[float] = None
        self._last_alert_ts: float = 0.0

    def record_sample(self, cpu_pct: float, *, now_ts: Optional[float] = None) -> bool:
        """Return True when sustained high CPU crosses threshold+duration and cooldown allows alerting."""
        now = float(now_ts if now_ts is not None else time.monotonic())
        if float(cpu_pct) < self.threshold_pct:
            self._high_since_ts = None
            return False
        if self._high_since_ts is None:
            self._high_since_ts = now
            return False
        if (now - self._high_since_ts) < self.sustain_seconds:
            return False
        if self._last_alert_ts > 0.0 and (now - self._last_alert_ts) < self.cooldown_seconds:
            return False
        self._last_alert_ts = now
        return True

    def reset(self) -> None:
        self._high_since_ts = None
        self._last_alert_ts = 0.0


sustained_cpu_tracker = SustainedCpuTracker()


def maybe_log_hourly_perf_summary(*, now_ts: Optional[float] = None) -> bool:
    """Emit at most one compact perf summary INFO line per hour (PERF-10)."""
    global _LAST_HOURLY_PERF_LOG_TS
    now = float(now_ts if now_ts is not None else time.monotonic())
    if _LAST_HOURLY_PERF_LOG_TS > 0.0 and (now - _LAST_HOURLY_PERF_LOG_TS) < 3600.0:
        return False
    _LAST_HOURLY_PERF_LOG_TS = now
    rss = round(get_process_rss_mb(), 1)
    cpu = sample_process_cpu_percent(sample_interval_s=0.0)
    top_caches = get_top_cache_sizes(3)
    cache_str = ",".join(f"{n}:{sz}" for n, sz in top_caches) or "none"
    LOGGER.info(
        "[PERF-HOURLY] rss=%.1fMB cpu=%.1f%% cycles=%d top_caches=%s",
        rss,
        cpu,
        int(_HEAL_STATS.get("cycles", 0)),
        cache_str,
    )
    return True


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
    for cache in tuple(_REGISTERED_CACHES):
        try:
            cid = id(cache)
            if cid in _TRIM_EXEMPT_CACHE_IDS:
                pruner = _TRIM_EXEMPT_PRUNERS.get(cid)
                if pruner is not None:
                    trimmed += int(pruner() or 0)
                continue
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
    import shutil
    import subprocess

    removed: List[str] = []
    fuser_bin = shutil.which("fuser")
    try:
        for entry in os.listdir(work_dir):
            if entry.endswith(".session-journal"):
                full_path = os.path.join(work_dir, entry)
                if not os.path.isfile(full_path):
                    continue
                base_session = full_path[: -len("-journal")]
                if os.path.exists(f"{base_session}.lock"):
                    continue
                if fuser_bin and os.path.exists(base_session):
                    try:
                        res = subprocess.run(
                            [fuser_bin, base_session],
                            stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL,
                            timeout=2,
                            check=False,
                        )
                        if res.returncode == 0:
                            continue
                    except Exception:
                        pass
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

        mono_now = time.monotonic()

        def _is_expired_mixed(val: Any) -> bool:
            fv = float(val)
            if fv <= 0.0:
                return False
            # Monotonic timestamps are process uptime seconds (<< 1e9), epoch timestamps are >> 1e9
            return (mono_now >= fv) if fv < 1_000_000_000.0 else (now >= fv)

        auto_until = getattr(ai, "_auto_api_circuit_until", 0.0)
        legacy_auto_until = getattr(ai, "_auto_api_circuit_open_until", 0.0)
        if (auto_until and _is_expired_mixed(auto_until)) or (legacy_auto_until and _is_expired_mixed(legacy_auto_until)):
            ai.reset_auto_api_circuit()
            if legacy_auto_until and _is_expired_mixed(legacy_auto_until):
                ai._auto_api_circuit_open_until = 0.0
            circuits_reset += 1

        poll_until = getattr(ai, "_pollinations_cooldown_until", 0.0)
        if poll_until and _is_expired_mixed(poll_until):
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
    kind: str = "bot",
    force_probe: bool = False,
) -> Dict[str, List[Any]]:
    """Auto-reconnect disconnected clones, restart hung zombie clones, apply exponential backoff, and isolate revoked ones."""
    from nexichat.healing.clone_brain import clone_brain

    res = await clone_brain.probe_and_heal_clones(
        clone_clients,
        kind=kind,
        retry_delay_s=retry_delay_s,
        force_probe=force_probe,
    )
    if res["reconnected"]:
        _HEAL_STATS["clones_reconnected"] += len(res["reconnected"])
        _HEAL_STATS["last_heal_ts"] = time.time()
    if res["isolated"]:
        _HEAL_STATS["clones_isolated"] += len(res["isolated"])
        _HEAL_STATS["last_heal_ts"] = time.time()
    return res


# 5. Disk & Temp Bloat Auto-Cleaner
_IN_FLIGHT_MEDIA_PATHS: set = set()


def mark_media_in_flight(path: str) -> None:
    if path:
        _IN_FLIGHT_MEDIA_PATHS.add(os.path.abspath(path))


def unmark_media_in_flight(path: str) -> None:
    if path:
        _IN_FLIGHT_MEDIA_PATHS.discard(os.path.abspath(path))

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
        if os.path.abspath(fpath) in _IN_FLIGHT_MEDIA_PATHS:
            continue
        try:
            st = os.stat(fpath)
            if (now - st.st_atime) < 120.0 and (now - st.st_mtime) < 120.0:
                continue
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
        from nexichat.ai import chat_flow
        coord = getattr(chat_flow, "chat_turn_coordinator", None)
        batches = getattr(coord, "_batches", None)
        tasks_map = getattr(coord, "_tasks", None)
        if isinstance(batches, dict):
            for key, bdata in list(batches.items()):
                started = float(bdata.get("started_at", 0.0)) if isinstance(bdata, dict) else 0.0
                if started > 0.0 and (now_m - started) >= max_batch_age_s:
                    popped = batches.pop(key, None)
                    cand_tasks = []
                    if isinstance(popped, dict) and popped.get("task") is not None:
                        cand_tasks.append(popped.get("task"))
                    if isinstance(tasks_map, dict):
                        t = tasks_map.pop(key, None)
                        if t is not None:
                            cand_tasks.append(t)
                    for t in cand_tasks:
                        if hasattr(t, "done") and not t.done():
                            try:
                                t.cancel()
                            except Exception:
                                pass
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
            import sys as _sys
            import nexichat as _nx_pkg
            from config import is_env_true as _is_env_true
            _testing = bool(_is_env_true("TESTING") or os.getenv("PYTEST_CURRENT_TEST") or ("unittest" in _sys.modules))
            _mdb = getattr(_nx_pkg, "mongodb", None)
            _is_in_mem = _mdb is None or getattr(_mdb, "is_in_memory", None) is True or type(_mdb).__name__ == "InMemoryDatabase"
            if not _testing and mongo_client is None and _is_in_mem:
                _retry_fn = getattr(_nx_pkg, "retry_primary_mongo_boot", None)
                if callable(_retry_fn):
                    await _retry_fn()
                _mdb = getattr(_nx_pkg, "mongodb", None)
                _is_in_mem = _mdb is None or getattr(_mdb, "is_in_memory", None) is True or type(_mdb).__name__ == "InMemoryDatabase"
            cli = None if _is_in_mem else getattr(_mdb, "client", None)
        except Exception:
            cli = None

    if cli is None or not hasattr(cli, "admin"):
        return {"online": False, "recovered": False, "mode": "in_memory"}

    was_healthy = _MONGO_HEALTHY
    try:
        cmd_fn = cli.admin.command
        if inspect.iscoroutinefunction(cmd_fn):
            await asyncio.wait_for(cmd_fn("ping"), timeout=timeout_s)
        else:
            cmd = await asyncio.wait_for(asyncio.to_thread(cmd_fn, "ping"), timeout=timeout_s)
            if inspect.isawaitable(cmd):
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
        try:
            from nexichat.ai.self_evolution import record_runtime_anomaly
            record_runtime_anomaly("mongo_degraded")
        except Exception:
            pass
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
    try:
        from nexichat.healing.userbot_shield import userbot_shield as _ig_shield
        _ig_paused, _ig_reason, _ig_rem = _ig_shield.is_paused("instagram")
        if _ig_paused:
            return {"status": "paused_for_challenge", "restarted": False, "reason": _ig_reason, "remaining_s": int(_ig_rem)}
    except Exception:
        LOGGER.debug("[Self-Heal] Instagram shield pause check notice", exc_info=True)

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
            if not expired:
                if _DEAD_MODEL_LAST_RESET_TS <= 0.0:
                    _DEAD_MODEL_LAST_RESET_TS = now
                elif (now - _DEAD_MODEL_LAST_RESET_TS) >= reset_interval_s:
                    dead_cleared += len(dead_obj)
                    dead_obj.clear()
                    _DEAD_MODEL_LAST_RESET_TS = now
        elif isinstance(dead_obj, set) and dead_obj:
            if _DEAD_MODEL_LAST_RESET_TS <= 0.0:
                _DEAD_MODEL_LAST_RESET_TS = now
            elif (now - _DEAD_MODEL_LAST_RESET_TS) >= reset_interval_s:
                dead_cleared = len(dead_obj)
                dead_obj.clear()
                _DEAD_MODEL_LAST_RESET_TS = now
    except Exception:
        pass

    try:
        from nexichat.utils import reaction_utils as ru
        fw_until = float(getattr(ru, "_REACTION_FLOODWAIT_UNTIL", 0.0) or 0.0)
        if fw_until > 0.0 and now >= fw_until:
            ru._REACTION_FLOODWAIT_UNTIL = 0.0
            fw_cleared += 1
        chat_cds = getattr(ru, "_reaction_chat_cooldowns", None)
        if isinstance(chat_cds, dict) and chat_cds:
            mono_now = time.monotonic()
            expired_cds = [k for k, exp in list(chat_cds.items()) if isinstance(exp, (int, float)) and mono_now >= exp]
            for k in expired_cds:
                chat_cds.pop(k, None)
                fw_cleared += 1
    except Exception:
        pass

    if dead_cleared > 0:
        _HEAL_STATS["dead_models_reset"] += dead_cleared
        _HEAL_STATS["last_heal_ts"] = time.time()
    return {"dead_models_cleared": dead_cleared, "floodwait_cleared": fw_cleared}


def get_self_heal_status() -> Dict[str, Any]:
    """Return live 12-pillar self-healing telemetry snapshot for diagnostics, /storage & /api."""
    return {
        **dict(_HEAL_STATS),
        "mongo_healthy": _MONGO_HEALTHY,
        "rss_mb": round(get_process_rss_mb(), 1),
        "registered_caches": len(_REGISTERED_CACHES),
    }




def heal_sqlite_fts_and_bloat() -> Dict[str, Any]:
    """Pillar 11: Checkpoint SQLite WAL, run PRAGMA optimize, sync FTS5, and prune >14d timeline."""
    ok = False
    pruned = 0
    try:
        from nexichat.database.cold_store import (
            archive_expired_timeline_rows,
            checkpoint_and_verify_cold_store,
            prune_expired_timeline,
        )
        ok = bool(checkpoint_and_verify_cold_store())
        pruned = int(prune_expired_timeline(archive_fn=archive_expired_timeline_rows) or 0)
    except Exception as ex:
        LOGGER.debug("[Self-Heal] SQLite FTS/bloat heal notice: %s", ex)
    return {"sqlite_ok": ok, "pruned_expired_timeline": pruned}


def heal_unhealthy_reply_cache() -> Dict[str, Any]:
    """Pillar 12: Self-purge negatively scored/toxic replies, verify SQLite, and prune expired cooldowns/caches."""
    purged = 0
    pruned_stale = 0
    sqlite_status = "ok"
    try:
        from nexichat.ai.self_evolution import run_autonomous_self_heal_cycle
        res = run_autonomous_self_heal_cycle()
        purged = int(res.get("purged_bad", 0) or 0)
        pruned_stale = int(res.get("pruned_stale", 0) or 0)
        sqlite_status = str(res.get("sqlite", "ok"))
    except Exception as ex:
        LOGGER.debug("[Self-Heal] Reply cache heal notice: %s", ex)
    return {"purged_bad_replies": purged, "pruned_stale": pruned_stale, "sqlite": sqlite_status}




def heal_database_tables_and_quarantine() -> Dict[str, Any]:
    """Pillar 13: Verify self-learning DB tables & promote/clean quarantine_replies automatically."""
    promoted = 0
    dropped = 0
    try:
        from nexichat.ai.persona_analyzer import check_reply_quality
        from nexichat.database.cold_store import promote_verified_quarantine_replies
        res = promote_verified_quarantine_replies(
            min_hits=2,
            quality_checker=lambda txt: bool(check_reply_quality(txt).get("ok")),
        )
        promoted = int(res.get("promoted", 0) or 0)
        dropped = int(res.get("dropped", 0) or 0)
    except Exception as ex:
        LOGGER.debug("[Self-Heal] Pillar 13 quarantine heal notice: %s", ex)
    return {"promoted": promoted, "dropped": dropped}




async def heal_telegram_db_channel(client: Any = None) -> Dict[str, Any]:
    """Pillar 14: Self-heal Telegram Cloud DB (Pin Guard, Retry Queue drain, Master Index flush & Vault sync)."""
    try:
        from nexichat.database.telegram_db import (
            check_telegram_db_permissions,
            drain_telegram_retry_queue,
            ensure_master_index_healthy,
            flush_master_index_if_dirty,
            get_telegram_db_health,
            save_self_learning_vault_to_telegram,
            scrub_dead_master_index_pointers,
        )
        health = get_telegram_db_health()
        flushed_idx = False
        synced_sl = False
        index_ok = False
        replayed = 0
        if client is not None and not health.get("floodwait_active"):
            try:
                await check_telegram_db_permissions(client, force=False)
            except Exception:
                pass
            try:
                index_ok = await ensure_master_index_healthy(client)
            except Exception:
                pass
            try:
                dr = await drain_telegram_retry_queue(client, max_items=10)
                replayed = int(dr.get("replayed", 0) or 0)
            except Exception:
                pass
            try:
                res_idx = await flush_master_index_if_dirty(client, force=False)
                flushed_idx = bool(res_idx)
            except Exception:
                pass
            try:
                res_sl = await save_self_learning_vault_to_telegram(client, force=False)
                synced_sl = bool(res_sl)
            except Exception:
                pass
        scrubbed_dead = 0
        if client is not None and not health.get("floodwait_active"):
            try:
                scrubbed_dead = await scrub_dead_master_index_pointers(client, max_check=8)
            except Exception:
                pass
        return {
            "health": get_telegram_db_health(),
            "index_ok": index_ok,
            "replayed_retries": replayed,
            "scrubbed_dead_pointers": scrubbed_dead,
            "flushed_index": flushed_idx,
            "synced_sl_vault": synced_sl,
        }
    except Exception as ex:
        LOGGER.debug("[Self-Heal] Pillar 14 Telegram DB heal notice: %s", ex)
        return {"health": {}, "index_ok": False, "replayed_retries": 0, "flushed_index": False, "synced_sl_vault": False}




def heal_userbots_fleet() -> Dict[str, Any]:
    """
    Pillar 15: Autonomous Userbot Self-Healing (Telegram ID Clones + Instagram Userbot):
    - Auto-clears expired anti-ban / PeerFlood / Instagram throttle pauses so userbots self-resume
    - Audits live USER_CLONES connectivity and Instagram worker health
    """
    resumed = 0
    paused_active = 0
    active_userbots = 0
    ig_running = False
    try:
        from nexichat.healing.userbot_shield import userbot_shield
        now = time.time()
        for cid, (until, _reason) in list(userbot_shield._paused_until.items()):
            if now >= until:
                userbot_shield._paused_until.pop(cid, None)
                resumed += 1
        # Prune stale bot-sent dedup fingerprints (>120s) and msg IDs (>180s) to keep 24/7 RAM lean
        stale_fps = [k for k, ts in list(userbot_shield._bot_sent_fps.items()) if (now - ts) > 120.0]
        for k in stale_fps:
            userbot_shield._bot_sent_fps.pop(k, None)
        stale_mids = [k for k, ts in list(userbot_shield._bot_sent_msg_ids.items()) if (now - ts) > 180.0]
        for k in stale_mids:
            userbot_shield._bot_sent_msg_ids.pop(k, None)
        # Auto-recover expired userbot degraded circuit breakers
        for cid, until in list(userbot_shield._degraded_until.items()):
            if now >= float(until or 0.0):
                userbot_shield._degraded_until.pop(cid, None)
                userbot_shield._error_streaks[cid] = 0
        stats = userbot_shield.get_stats()
        paused_active = len(stats.get("paused_clones") or {})
    except Exception:
        pass
    stale_userbots = 0
    try:
        from nexichat.modules.clones.clone import USER_CLONES
        for c in USER_CLONES.values():
            if getattr(c, "is_connected", False):
                active_userbots += 1
            else:
                stale_userbots += 1
    except Exception:
        pass
    try:
        from nexichat.integrations.instagram_bot import get_instagram_userbot
        ig_bot = get_instagram_userbot()
        ig_running = bool(ig_bot and getattr(ig_bot, "is_running", False))
    except Exception:
        pass
    if resumed > 0:
        _HEAL_STATS["healed_events"] = int(_HEAL_STATS.get("healed_events", 0)) + resumed
    return {
        "resumed_shields": resumed,
        "paused_shields": paused_active,
        "active_userbots": active_userbots,
        "stale_userbots": stale_userbots,
        "instagram_running": ig_running,
    }


def heal_all_9_evolution_pillars() -> Dict[str, Any]:
    """Pillar 16: Autonomous 12-Pillar Self-Evolution, Self-Healing & Live Self-Audit with per-pillar gating (T1-10)."""
    try:
        from nexichat.healing.auto_evolution_hub import (
            run_autonomous_self_audit,
            run_full_12_pillar_cycle,
        )
        cycle_res = run_full_12_pillar_cycle()
        audit_res = run_autonomous_self_audit()
        if isinstance(cycle_res, dict):
            cycle_res["self_audit"] = audit_res
        return cycle_res
    except Exception as ex:
        LOGGER.debug("[Self-Heal] Pillar 16 12-pillar evolution pulse notice: %s", ex)
        return {"pillars": 12, "ok": False}


heal_all_11_evolution_pillars = heal_all_9_evolution_pillars
heal_all_12_evolution_pillars = heal_all_9_evolution_pillars


class SelfHealWatchdog:
    """Periodic async watchdog running all self-healing pillars automatically."""

    def __init__(
        self,
        *,
        interval_s: float = 60.0,
        ram_threshold_mb: float = 380.0,
        extra_checks: Optional[List[Callable[[], Any]]] = None,
        extra_check_timeout_s: float = 45.0,
    ):
        self.interval_s = max(5.0, float(interval_s))
        self.ram_threshold_mb = float(ram_threshold_mb)
        self.extra_checks = list(extra_checks or [])
        self.extra_check_timeout_s = max(5.0, float(extra_check_timeout_s))
        self._task: Optional[asyncio.Task] = None
        self._running = False
        self._tick_count: int = 0
        self._run_in_progress: bool = False
        self._heavy_thread_running: bool = False

    def start(self) -> Optional[asyncio.Task]:
        if self._running:
            return self._task
        self._running = True
        from nexichat.utils.tg_compat import track_task
        self._task = track_task(self._loop(), name="nexichat-self-heal")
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

    async def run_once(self, *, heavy: bool = True) -> Dict[str, Any]:
        """Execute a single self-healing cycle under single-flight guard (A27, N4-18)."""
        if self._run_in_progress:
            return {"skipped": True, "reason": "already_running", "heavy": heavy, "status": get_self_heal_status()}
        self._run_in_progress = True
        try:
            _HEAL_STATS["cycles"] += 1
            try:
                ram = await asyncio.wait_for(
                    asyncio.to_thread(heal_ram_pressure, threshold_mb=self.ram_threshold_mb),
                    timeout=15.0,
                )
            except asyncio.TimeoutError:
                ram = {"timeout": True}
            ai_c = heal_ai_provider_circuits()
            batches = heal_stuck_chat_locks_and_batches()
            models = heal_floodwait_and_dead_models()
            userbot_h = heal_userbots_fleet()
            if heavy:
                if self._heavy_thread_running:
                    disk = {"skipped": True, "reason": "previous_heavy_thread_alive"}
                    sqlite_h = {"skipped": True, "reason": "previous_heavy_thread_alive"}
                    reply_h = {"skipped": True, "reason": "previous_heavy_thread_alive"}
                    quarantine_h = {"skipped": True, "reason": "previous_heavy_thread_alive"}
                    evo9_h = {"pillars": 12, "skipped": True, "reason": "previous_heavy_thread_alive"}
                else:
                    self._heavy_thread_running = True

                    def _run_heavy_sync_pillars():
                        try:
                            return (
                                heal_disk_and_temp_bloat(),
                                heal_sqlite_fts_and_bloat(),
                                heal_unhealthy_reply_cache(),
                                heal_database_tables_and_quarantine(),
                                heal_all_9_evolution_pillars(),
                            )
                        finally:
                            self._heavy_thread_running = False

                    async def _run_heavy_offloaded():
                        return await asyncio.to_thread(_run_heavy_sync_pillars)

                    try:
                        disk, sqlite_h, reply_h, quarantine_h, evo9_h = await asyncio.wait_for(
                            _run_heavy_offloaded(),
                            timeout=30.0,
                        )
                    except asyncio.TimeoutError:
                        disk = {"timeout": True}
                        sqlite_h = {"timeout": True}
                        reply_h = {"timeout": True}
                        quarantine_h = {"timeout": True}
                        evo9_h = {"pillars": 12, "timeout": True}
            else:
                disk = {"skipped": True, "reason": "light_tick"}
                sqlite_h = {"skipped": True, "reason": "light_tick"}
                reply_h = {"skipped": True, "reason": "light_tick"}
                quarantine_h = {"skipped": True, "reason": "light_tick"}
                evo9_h = {"pillars": 12, "skipped": True, "reason": "light_tick"}
            if heavy:
                for fn in self.extra_checks:
                    try:
                        res = fn()
                        if asyncio.iscoroutine(res):
                            await asyncio.wait_for(res, timeout=self.extra_check_timeout_s)
                    except Exception as ex:
                        LOGGER.debug("[Self-Heal] Extra check error: %s", ex)
            return {
                "ram": ram,
                "ai_circuits": ai_c,
                "disk": disk,
                "stuck_batches": batches,
                "models": models,
                "sqlite_fts": sqlite_h,
                "reply_cache": reply_h,
                "quarantine_heal": quarantine_h,
                "userbot_heal": userbot_h,
                "evolution_9_pillars": evo9_h,
                "self_audit": evo9_h.get("self_audit", {}) if isinstance(evo9_h, dict) else {},
                "heavy": heavy,
                "status": get_self_heal_status(),
            }
        finally:
            self._run_in_progress = False
    async def _loop(self) -> None:
        while self._running:
            try:
                jitter_s = random.uniform(0.0, 12.0) if not os.getenv("TESTING") else 0.0
                await asyncio.sleep(self.interval_s + jitter_s)
                if not self._running:
                    break
                # LOAD-1c / PERF-3: yield briefly when live AI replies are active
                try:
                    from nexichat.ai.load_controller import load_controller as _lc
                    if _lc.is_live_traffic_busy():
                        await asyncio.sleep(2.0)
                except Exception:
                    pass
                self._tick_count += 1
                _t0 = time.monotonic()
                # Run heavy SQLite/disk/12-pillar audit every 3rd tick (~9 min at 180s interval) to stay lean on 0.1 vCPU
                await self.run_once(heavy=(self._tick_count % 3 == 1))
                record_bg_job_run("watchdog", (time.monotonic() - _t0) * 1000.0)
                maybe_log_hourly_perf_summary()
            except asyncio.CancelledError:
                break
            except Exception as ex:
                LOGGER.warning("[Self-Heal] Watchdog cycle error: %s", ex)
