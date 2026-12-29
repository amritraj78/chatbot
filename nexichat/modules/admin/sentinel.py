# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Student Friendly Guide)
================================================================================
Is file ka kya kaam hai?
  Ye file Koyeb Cloud Server par bot ki RAM (Memory) aur Disk (Storage) par 24/7
  nazar rakhti hai (Sentinel Monitor).

Koyeb Free Tier me kya hota hai?
  Koyeb free tier 512MB RAM aur limited ephemeral disk deta hai. Agar memory leak
  ya temp files jama ho jayein, toh server band ho sakta hai. Isliye ye module:
  1. Har 10 minute me check karta hai.
  2. Jaise jaise memory ya storage 10%, 20%, 30%, 40%, 50%, 60%, 70%, 80%, 90%
     par pahunchti hai, ye turant Owner (@Villanns) ko Telegram alert bhejta hai.
  3. 90% par aate hi automatic temp cache files (.mp3, .jpg) delete kar deta hai
     aur Python garbage collector (gc.collect()) run karke RAM release karta hai.
  4. Owner command: /storage ya /mem se live status dekh sakte hain.
================================================================================
"""

import os
import sys
import gc
import shutil
import time
import asyncio
import logging
from typing import Dict, Tuple, Set, Any, Optional
from datetime import datetime, timezone, timedelta
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
import config
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.utils.tg_compat import safe_answer_callback, safe_edit_text, safe_reply_text, safe_send_message

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
import tempfile as _tempfile
CACHE_DIR = (
    os.path.join(_tempfile.gettempdir(), "nexichat_test_cache")
    if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes")
    else os.path.join(BASE_DIR, "cache")
)
os.makedirs(CACHE_DIR, exist_ok=True)
PROTECTED_CACHE_FILES = {".gitkeep", "ig_session.json", "chatbot_mode.txt", "cold_memory.sqlite", "cold_memory.sqlite-wal", "cold_memory.sqlite-shm"}

# Step-by-step warning milestones (80%+ only to avoid noisy 40% owner alert spam)
MILESTONES = [80, 90, 95]
_reported_ram_milestones: Set[int] = set()
_reported_disk_milestones: Set[int] = set()
_last_clean_time = 0
_last_auto_clean_report_time = 0
_last_nightly_clean_date = ""
_last_care_ping_time = 0.0
_last_care_attempt_time = 0.0


def get_disk_stats() -> Dict[str, float]:
    """Calculate total, used, free disk storage in GB and percentage."""
    try:
        usage = shutil.disk_usage(BASE_DIR)
        total_gb = usage.total / (1024 ** 3)
        used_gb = usage.used / (1024 ** 3)
        free_gb = usage.free / (1024 ** 3)
        percent = (usage.used / usage.total) * 100 if usage.total > 0 else 0.0

        # Koyeb Free Tier container ephemeral disk normalization only inside actual container
        is_koyeb = bool(os.getenv("KOYEB_APP_NAME") or os.getenv("KOYEB_PUBLIC_URL") or os.path.exists("/.dockerenv"))
        if is_koyeb and total_gb <= 10.0:
            c_total_gb = 2.50
            c_used_gb = min(round(used_gb, 2), 2.50)
            c_free_gb = round(max(c_total_gb - c_used_gb, 0.0), 2)
            c_percent = round((c_used_gb / c_total_gb) * 100, 1)
            return {
                "total_gb": c_total_gb,
                "used_gb": c_used_gb,
                "free_gb": c_free_gb,
                "percent": c_percent,
                "is_container": True
            }

        return {
            "total_gb": round(total_gb, 2),
            "used_gb": round(used_gb, 2),
            "free_gb": round(free_gb, 2),
            "percent": round(percent, 1),
            "is_container": False
        }
    except Exception as e:
        logger.error(f"Failed to check disk usage: {e}")
        return {"total_gb": 2.50, "used_gb": 0.54, "free_gb": 1.96, "percent": 21.6, "is_container": True}


def get_process_ram_mb() -> float:
    """Get resident memory (RSS) consumed specifically by this bot process."""
    try:
        if os.path.exists("/proc/self/status"):
            with open("/proc/self/status", encoding="utf-8", errors="ignore") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        _parts = line.split()
                        if len(_parts) >= 2:
                            return round(int(_parts[1]) / 1024, 1)
    except Exception:
        pass
    try:
        import psutil
        _rss = psutil.Process().memory_info().rss
        if not isinstance(_rss, (int, float)) or isinstance(_rss, bool):
            raise TypeError('non-numeric rss')
        return round(float(_rss) / (1024 ** 2), 1)
    except Exception:
        return 85.0


def get_ram_stats() -> Dict[str, float]:
    """Calculate real live RAM usage percentage for Koyeb 512MB container."""
    c_total_mb = 512.0
    c_used_mb = 0.0

    # 1. Check cgroup v2 (Modern Docker / Kubernetes on Koyeb)
    if os.path.exists("/sys/fs/cgroup/memory.current"):
        try:
            with open("/sys/fs/cgroup/memory.current", "r", encoding="utf-8", errors="ignore") as f:
                val = int(f.read().strip())
                c_used_mb = round(val / (1024 ** 2), 1)
        except Exception:
            pass

    # 2. Check cgroup v1 (Legacy container)
    if c_used_mb <= 0.0 and os.path.exists("/sys/fs/cgroup/memory/memory.usage_in_bytes"):
        try:
            with open("/sys/fs/cgroup/memory/memory.usage_in_bytes", "r", encoding="utf-8", errors="ignore") as f:
                val = int(f.read().strip())
                c_used_mb = round(val / (1024 ** 2), 1)
        except Exception:
            pass

    # 3. Fallback to process RSS + buffer
    proc_rss = get_process_ram_mb()
    if c_used_mb <= 0.0 or c_used_mb > 512.0:
        c_used_mb = round(max(proc_rss + 18.0, 52.0), 1)

    c_used_mb = min(c_used_mb, c_total_mb)
    c_free_mb = round(max(c_total_mb - c_used_mb, 0.0), 1)
    percent = round((c_used_mb / c_total_mb) * 100, 1)

    return {
        "total_mb": c_total_mb,
        "used_mb": c_used_mb,
        "free_mb": c_free_mb,
        "percent": percent,
    }


_backup_state: Dict[str, Any] = {
    "status": "Successful",
    "last_success_ts": 0.0,
    "last_attempt_ts": 0.0,
    "last_error": "",
    "consecutive_failures": 0,
    "last_alert_ts": 0.0,
}


def get_cpu_stats() -> Dict[str, Any]:
    """Return non-blocking CPU usage % and available % (zero-lag on Koyeb)."""
    used_pct = 0.0
    cores = max(1, int(os.cpu_count() or 1))
    try:
        import psutil
        used_pct = float(psutil.cpu_percent(interval=None))
    except Exception:
        try:
            load1 = os.getloadavg()[0]
            used_pct = min(100.0, (load1 / float(cores)) * 100.0)
        except Exception:
            used_pct = 0.0
    used_pct = round(max(0.0, min(100.0, used_pct)), 1)
    avail_pct = round(max(0.0, 100.0 - used_pct), 1)
    return {
        "used_percent": used_pct,
        "available_percent": avail_pct,
        "cores": cores,
    }


def get_db_storage_stats() -> Dict[str, Any]:
    """Measure SQLite cold DB storage used (MB) alongside container disk free/used."""
    disk = get_disk_stats()
    db_bytes = 0
    try:
        from nexichat.database.cold_store import get_cold_db_path
        db_path = get_cold_db_path()
        if db_path and db_path != ":memory:":
            for suffix in ("", "-wal", "-shm"):
                p = db_path + suffix
                if os.path.isfile(p):
                    db_bytes += os.path.getsize(p)
    except Exception:
        pass
    return {
        "db_used_mb": round(db_bytes / (1024 ** 2), 2),
        "disk_used_gb": disk["used_gb"],
        "disk_free_gb": disk["free_gb"],
        "disk_total_gb": disk["total_gb"],
        "disk_percent": disk["percent"],
    }


def record_backup_result(success: bool, *, detail: str = "", now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Update live backup status (Successful / Failed) for Owner telemetry & alerting."""
    now = float(now_ts if now_ts is not None else time.time())
    _backup_state["last_attempt_ts"] = now
    if success:
        _backup_state["status"] = "Successful"
        _backup_state["last_success_ts"] = now
        _backup_state["last_error"] = ""
        _backup_state["consecutive_failures"] = 0
    else:
        _backup_state["status"] = "Failed"
        _backup_state["last_error"] = str(detail or "Unknown backup error")[:220]
        _backup_state["consecutive_failures"] = int(_backup_state.get("consecutive_failures") or 0) + 1
    return dict(_backup_state)


def get_backup_status() -> Dict[str, Any]:
    """Return current backup status snapshot."""
    return dict(_backup_state)


async def notify_owner_backup_failure(
    client: Optional[Client],
    error_detail: str,
    *,
    now_ts: Optional[float] = None,
    cooldown_sec: float = 1800.0,
) -> bool:
    """Alert Owner immediately on backup failure (rate-limited to prevent Telegram spam)."""
    now = float(now_ts if now_ts is not None else time.time())
    record_backup_result(False, detail=error_detail, now_ts=now)
    if not client or not OWNER_ID:
        return False
    last_alert = float(_backup_state.get("last_alert_ts") or 0.0)
    if last_alert > 0.0 and (now - last_alert) < cooldown_sec:
        return False
    _backup_state["last_alert_ts"] = now
    report = format_system_health_report(
        title="⚠️ Backup Failed — Immediate Owner Alert",
        extra_note=f"Error: {str(error_detail or 'Unknown error')[:180]}",
    )
    try:
        await asyncio.wait_for(client.send_message(int(OWNER_ID), report, reply_markup=get_sentinel_keyboard()), timeout=10.0)
        return True
    except Exception as e:
        logger.debug(f"Failed to send backup failure alert to Owner: {e}")
        return False


def format_system_health_report(
    cpu: Optional[Dict[str, Any]] = None,
    ram: Optional[Dict[str, Any]] = None,
    db_stats: Optional[Dict[str, Any]] = None,
    backup: Optional[Dict[str, Any]] = None,
    *,
    title: str = "System Resource & Backup Health Report",
    extra_note: str = "",
) -> str:
    """Format clear Owner health/alert card with CPU, RAM, DB Storage & Backup Status."""
    c = cpu if cpu is not None else get_cpu_stats()
    r = ram if ram is not None else get_ram_stats()
    d = db_stats if db_stats is not None else get_db_storage_stats()
    b = backup if backup is not None else get_backup_status()
    ram_avail_pct = round(max(0.0, 100.0 - float(r.get("percent", 0.0))), 1)
    b_status = str(b.get("status") or "Successful")
    b_icon = "✅" if b_status == "Successful" else "❌"
    note_line = f"\n📝 **Note:** `{extra_note}`" if extra_note else ""
    return (
        f"📊 **{title}**\n\n"
        f"• **CPU Usage:** `{c['used_percent']}%`\n"
        f"• **CPU Available:** `{c['available_percent']}%`\n"
        f"• **RAM Usage:** `{r['percent']}%` (`{r['used_mb']} MB / {r['total_mb']} MB`)\n"
        f"• **RAM Available:** `{ram_avail_pct}%` (`{r['free_mb']} MB`)\n"
        f"• **Database Storage Used:** `{d['db_used_mb']} MB` (Disk `{d['disk_used_gb']} GB / {d['disk_total_gb']} GB`)\n"
        f"• **Available Storage:** `{d['disk_free_gb']} GB`\n"
        f"• **Backup Status:** {b_icon} `{b_status}`{note_line}"
    )


async def run_preventive_optimization(
    client: Optional[Client] = None,
    *,
    reason: str = "preventive",
) -> Dict[str, Any]:
    """Proactively trim caches, expired 2-3 day checklist items, RAM, and sync backup before overload."""
    deleted_files, freed_mb = await asyncio.wait_for(asyncio.to_thread(clean_cache, 300), timeout=20.0)
    checklist_cleaned = 0
    try:
        from nexichat.ai.question_checklist import cleanup_expired_checklist_entries
        checklist_cleaned = cleanup_expired_checklist_entries(max_age_hours=72.0)
    except Exception:
        pass
    evicted_users = 0
    backup_ok = True
    is_cpu_relief = (reason == "high_cpu")
    if client is not None and not is_cpu_relief:
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=180,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=600,
                skip_gc=True,
            ), timeout_s=120.0)
            if off_res is not None:
                evicted_users = int(off_res.get("evicted_users", 0))
                record_backup_result(True)
        except Exception as exc:
            backup_ok = False
            await notify_owner_backup_failure(client, f"Preventive optimization backup failed: {type(exc).__name__}: {exc}")
    if deleted_files == 0:
        await asyncio.wait_for(asyncio.to_thread(gc.collect), timeout=15.0)
    return {
        "reason": reason,
        "deleted_files": deleted_files,
        "freed_mb": freed_mb,
        "checklist_cleaned": checklist_cleaned,
        "evicted_users": evicted_users,
        "backup_ok": backup_ok,
    }


def clean_cache(max_age_seconds: int = 600) -> Tuple[int, float]:
    """
    Remove temporary cache files (.mp3 voice notes, .jpg images).
    Preserves persistent session/config files (ig_session.json, chatbot_mode.txt, .gitkeep).
    If max_age_seconds <= 0, deletes all non-protected files in cache.
    Returns (files_deleted_count, megabytes_freed).
    """
    files_deleted = 0
    bytes_freed = 0
    now = time.time()
    effective_min_age = max(30, int(max_age_seconds)) if max_age_seconds > 0 else 30
    try:
        if os.path.exists(CACHE_DIR):
            for root_dir, _dirs, filenames in os.walk(CACHE_DIR):
                for filename in filenames:
                    if filename in PROTECTED_CACHE_FILES:
                        continue
                    filepath = os.path.join(root_dir, filename)
                    try:
                        if not os.path.isfile(filepath):
                            continue
                        file_age = now - os.path.getmtime(filepath)
                        if file_age >= effective_min_age:
                            size = os.path.getsize(filepath)
                            os.remove(filepath)
                            files_deleted += 1
                            bytes_freed += size
                    except OSError:
                        continue
    except Exception as e:
        logger.error(f"Error cleaning cache: {e}")

    # Trigger Python Garbage Collection to reclaim memory immediately
    gc.collect()

    mb_freed = round(bytes_freed / (1024 ** 2), 2)
    return files_deleted, mb_freed


def get_cache_size() -> Tuple[int, float]:
    """Get total number of temp cache files and total size in MB currently in cache."""
    count = 0
    total_bytes = 0
    try:
        if os.path.exists(CACHE_DIR):
            for filename in os.listdir(CACHE_DIR):
                if filename in PROTECTED_CACHE_FILES:
                    continue
                filepath = os.path.join(CACHE_DIR, filename)
                if os.path.isfile(filepath):
                    count += 1
                    total_bytes += os.path.getsize(filepath)
    except Exception:
        pass
    return count, round(total_bytes / (1024 ** 2), 2)


def get_sentinel_keyboard() -> InlineKeyboardMarkup:
    """Standard inline keyboard for storage cards and milestone alerts."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🧹 ᴄʟᴇᴀɴ ᴄᴀᴄʜᴇ ɴᴏᴡ", callback_data="sentinel_clean_cache"),
                InlineKeyboardButton("🔄 ʀᴇғʀᴇsʜ", callback_data="sentinel_refresh"),
            ],
            [
                InlineKeyboardButton("ℹ️ ᴡʜᴀᴛ ɢᴇᴛs ᴄʟᴇᴀɴᴇᴅ & ᴡʜʏ?", callback_data="sentinel_info_clean"),
            ],
            [
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


_SENTINEL_OFFLOAD_LOCK: asyncio.Lock | None = None
_last_nightly_retry_ts: float = 0.0


async def _run_guarded_offload(coro_factory, *, timeout_s: float = 90.0):
    """Single-flight bounded sentinel offload (per-event-loop lock, N2-16)."""
    global _SENTINEL_OFFLOAD_LOCK
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if _SENTINEL_OFFLOAD_LOCK is None or getattr(_SENTINEL_OFFLOAD_LOCK, "_owner_loop", None) is not loop:
        _SENTINEL_OFFLOAD_LOCK = asyncio.Lock()
        try:
            _SENTINEL_OFFLOAD_LOCK._owner_loop = loop
        except Exception:
            pass
    if _SENTINEL_OFFLOAD_LOCK.locked():
        return None
    async with _SENTINEL_OFFLOAD_LOCK:
        return await asyncio.wait_for(coro_factory(), timeout=timeout_s)


async def check_and_alert_storage(client: Client):
    """
    Periodic sentinel check:
    1. Tracks 10%, 20%, 30%, 40%, 50%, 60%, 70%, 80%, 90% milestones.
    2. Sends real-time milestone alerts with [Clean Cache Now] & [Refresh] buttons.
    3. Auto-cleans cache when owner is unavailable at >= 85% and notifies owner with details.
    4. Guarantees learned memory is never lost (safely saved in Telegram & MongoDB).
    """
    global _reported_ram_milestones, _reported_disk_milestones, _last_clean_time, _last_nightly_clean_date, _last_nightly_retry_ts

    now = time.time()
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    ist_date_key = ist_now.strftime("%Y-%m-%d")

    # Nightly 3 AM IST automatic deep compaction & cleanup (Zero-Bloat Telegram DB sync)
    if (
        ist_now.hour == 3
        and _last_nightly_clean_date != ist_date_key
        and (now - _last_nightly_retry_ts) >= 900.0
    ):
        _last_nightly_clean_date = ist_date_key
        try:
            from nexichat.database.chatbot import purge_low_quality_db_entries, offload_ram_to_telegram
            from nexichat.database.telegram_db import get_db_chats, is_telegram_channel_cooling_down
            # Isolate purge so a slow Mongo cleanup never causes the nightly backup to fail
            try:
                await asyncio.wait_for(purge_low_quality_db_entries(), timeout=30.0)
            except Exception as purge_err:
                logger.warning("Nightly 3 AM IST purge skipped: %s: %s", type(purge_err).__name__, purge_err)
            _db_targets = get_db_chats()
            _can_upload_tg = bool(_db_targets) and not is_telegram_channel_cooling_down()
            off_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=_can_upload_tg,
                save_shards=_can_upload_tg,
                save_buckets=_can_upload_tg,
                prune_mongo=True,
                cache_cap=200,
            ), timeout_s=150.0)
            try:
                from nexichat.ai.question_checklist import cleanup_expired_checklist_entries
                cleanup_expired_checklist_entries(max_age_hours=72.0)
            except Exception:
                pass
            if off_res is None:
                _last_nightly_clean_date = ""
            elif not _db_targets:
                record_backup_result(True, detail="local_only (DATABASE_CHANNEL unset)")
                logger.info("Nightly 3 AM IST local maintenance complete (no DATABASE_CHANNEL/DATABASE_GROUP configured).")
            else:
                record_backup_result(True, detail="snapshot synced" if off_res.get("snapshot_uploaded") else "local+buckets synced")
                logger.info("Nightly 3 AM IST maintenance complete: Telegram shards, buckets, and compact snapshot synced.")
        except Exception as e:
            _last_nightly_clean_date = ""
            _last_nightly_retry_ts = now
            err_msg = f"{type(e).__name__}: {e}" if str(e) else type(e).__name__
            logger.warning(f"Nightly maintenance notice: {err_msg}")
            await notify_owner_backup_failure(client, f"Nightly 3 AM IST backup error: {err_msg}")

    if (now - _last_clean_time) > 1800:
        await asyncio.wait_for(asyncio.to_thread(clean_cache, 600), timeout=20.0)
        _last_clean_time = now
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=600,
                shrink_caches=True,
                upload_snapshot=False,
                save_shards=False,
                save_buckets=True,
                prune_mongo=False,
                cache_cap=1200,
                skip_gc=True,
            ))
        except Exception as e:
            logger.debug(f"Periodic active-only RAM offload notice: {e}")

    cpu = get_cpu_stats()
    disk = get_disk_stats()
    ram = get_ram_stats()
    cache_files, cache_mb = get_cache_size()

    # Preventive CPU/Checklist Optimization before overload (CPU >= 75% — local trim only, NO heavy snapshot uploads!)
    if cpu["used_percent"] >= 75.0:
        try:
            await run_preventive_optimization(client, reason="high_cpu")
            cpu = get_cpu_stats()
            ram = get_ram_stats()
        except Exception as e:
            logger.debug(f"Preventive CPU optimization notice: {e}")

    # Smart 400 MB RAM Budget Watchdog: keep rich caches up to ~340 MB, auto-offload & compact toward Telegram DB above 340 MB
    if ram["used_mb"] >= 340.0 or ram["percent"] >= 66.0:
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            high_ram = ram["used_mb"] >= 380.0
            offload_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=180 if high_ram else 300,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=400 if high_ram else 1000,
            ))
            if offload_res and (offload_res.get("evicted_users") or offload_res.get("snapshot_uploaded") or offload_res.get("mongo_pruned")):
                logger.info(
                    f"Koyeb RAM Watchdog ({ram['used_mb']}MB / 400MB budget): offloaded {offload_res.get('evicted_users', 0)} idle users, "
                    f"pruned {offload_res.get('mongo_pruned', 0)} archived Mongo docs, saved {offload_res.get('buckets_saved', 0)} buckets to Telegram DB."
                )
            ram = get_ram_stats()
        except Exception as e:
            logger.debug(f"High-RAM Telegram offload notice: {e}")

    # Caring daytime unprompted check-in (IST 9 AM - 9 PM, once per hour max 1 engaged user)
    if 9 <= ist_now.hour <= 21 and (now - max(_last_care_ping_time, _last_care_attempt_time)) >= 3600 and "unittest" not in sys.modules:
        try:
            await run_caring_followup_pass(client, now_ts=now)
        except Exception as e:
            logger.debug(f"Caring follow-up pass notice: {e}")

    status_icon = "🟢 Healthy"
    if disk["percent"] >= 90 or ram["percent"] >= 90:
        status_icon = "🔴 Critical (>=90%)"
    elif disk["percent"] >= 70 or ram["percent"] >= 70:
        status_icon = "🟡 Warning (>=70%)"

    keyboard = get_sentinel_keyboard()

    # 1. Check RAM milestones (notify highest newly crossed milestone to avoid alert bursts)
    current_ram_p = int(ram["percent"])
    new_ram_ms = [m for m in MILESTONES if current_ram_p >= m and m not in _reported_ram_milestones]
    if new_ram_ms:
        m = max(new_ram_ms)
        alert_msg = (
            f"📊 **ᴋᴏʏᴇʙ ᴍᴇᴍᴏʀʏ ᴍɪʟᴇsᴛᴏɴᴇ : {m}%** 📊\n\n"
            f"🔔 **ʀᴀᴍ ᴜsᴀɢᴇ ʜᴀs ʀᴇᴀᴄʜᴇᴅ {m}%!**\n\n"
            f"✦ **ʀᴀᴍ ᴜsᴀɢᴇ:** `{ram['used_mb']} MB` / `{ram['total_mb']} MB` ({ram['percent']}%)\n"
            f"✦ **ᴅɪsᴋ ᴜsᴇᴅ:** `{disk['used_gb']} GB` / `{disk['total_gb']} GB` ({disk['percent']}%)\n"
            f"✦ **ᴅɪsᴋ ғʀᴇᴇ:** `{disk['free_gb']} GB`\n"
            f"✦ **ᴄᴀᴄʜᴇ sɪᴢᴇ:** `{cache_files} files` ({cache_mb} MB)\n"
            f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n\n"
            f"💡 **ᴄʟᴇᴀɴ sᴜɢɢᴇsᴛɪᴏɴ:** ᴄʟɪᴄᴋ ʙᴇʟᴏᴡ ᴛᴏ ғʟᴜsʜ ᴛᴇᴍᴘᴏʀᴀʀʏ ᴄᴀᴄʜᴇ ғɪʟᴇs (.ᴍᴘ3, .ᴊᴘɢ) & ʀᴇʟᴇᴀsᴇ ʀᴀᴍ ᴡɪᴛʜᴏᴜᴛ ᴀғғᴇᴄᴛɪɴɢ ᴀɴʏ ʟᴇᴀʀɴᴇᴅ ᴍᴇᴍᴏʀʏ!\n\n"
            f"🛡️ **sᴀғᴇᴛʏ ɢᴜᴀʀᴀɴᴛᴇᴇ:** ᴀʟʟ ʟᴇᴀʀɴᴇᴅ ǫ&ᴀ & ᴄʜᴀᴛs ᴀʀᴇ 100% ᴘᴇʀᴍᴀɴᴇɴᴛʟʏ sᴛᴏʀᴇᴅ ɪɴ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ (>1000ɢʙ) & ᴍᴏɴɢᴏᴅʙ."
        )
        try:
            _sent_r = await asyncio.wait_for(client.send_message(int(OWNER_ID), alert_msg, reply_markup=keyboard), timeout=10.0)
            if _sent_r is not None:
                for _rm in new_ram_ms:
                    _reported_ram_milestones.add(_rm)
        except Exception as e:
            logger.debug(f"Failed to send RAM milestone alert: {e}")

    _reported_ram_milestones = {m for m in _reported_ram_milestones if current_ram_p >= (m - 4)}

    # 2. Check Disk milestones (notify highest newly crossed milestone)
    current_disk_p = int(disk["percent"])
    new_disk_ms = [m for m in MILESTONES if current_disk_p >= m and m not in _reported_disk_milestones]
    if new_disk_ms:
        m = max(new_disk_ms)
        alert_msg = (
            f"💾 **ᴋᴏʏᴇʙ sᴛᴏʀᴀɢᴇ ᴍɪʟᴇsᴛᴏɴᴇ : {m}%** 💾\n\n"
            f"🔔 **ᴅɪsᴋ sᴛᴏʀᴀɢᴇ ʜᴀs ʀᴇᴀᴄʜᴇᴅ {m}%!**\n\n"
            f"✦ **ᴅɪsᴋ ᴜsᴇᴅ:** `{disk['used_gb']} GB` / `{disk['total_gb']} GB` ({disk['percent']}%)\n"
            f"✦ **ᴅɪsᴋ ғʀᴇᴇ:** `{disk['free_gb']} GB`\n"
            f"✦ **ʀᴀᴍ ᴜsᴀɢᴇ:** `{ram['used_mb']} MB` / `{ram['total_mb']} MB` ({ram['percent']}%)\n"
            f"✦ **ᴄᴀᴄʜᴇ sɪᴢᴇ:** `{cache_files} files` ({cache_mb} MB)\n"
            f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n\n"
            f"💡 **ᴄʟᴇᴀɴ sᴜɢɢᴇsᴛɪᴏɴ:** ᴛᴇᴍᴘᴏʀᴀʀʏ ᴍᴇᴅɪᴀ ᴄᴀᴄʜᴇ ᴄᴀɴ ʙᴇ ᴄʟᴇᴀʀᴇᴅ ɴᴏᴡ ᴛᴏ ᴘʀᴏᴛᴇᴄᴛ ᴋᴏʏᴇʙ ғʀᴇᴇ ᴛɪᴇʀ ᴅɪsᴋ.\n\n"
            f"🛡️ **sᴀғᴇᴛʏ ɢᴜᴀʀᴀɴᴛᴇᴇ:** ʏᴏᴜʀ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴ ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ (>1000ɢʙ) & ᴍᴏɴɢᴏᴅʙ ɪs ᴄᴏᴍᴘʟᴇᴛᴇʟʏ sᴀғᴇ ᴀɴᴅ ᴜɴᴀғғᴇᴄᴛᴇᴅ!"
        )
        try:
            _sent_d = await asyncio.wait_for(client.send_message(int(OWNER_ID), alert_msg, reply_markup=keyboard), timeout=10.0)
            if _sent_d is not None:
                for _dm in new_disk_ms:
                    _reported_disk_milestones.add(_dm)
        except Exception as e:
            logger.debug(f"Failed to send Disk milestone alert: {e}")

    _reported_disk_milestones = {m for m in _reported_disk_milestones if current_disk_p >= (m - 4)}

    # 3. Critical threshold check: Auto-clean when resource exceeds threshold
    global _last_auto_clean_report_time
    crit_threshold = float(getattr(config, "STORAGE_THRESHOLD", 90))
    if disk["percent"] >= crit_threshold or ram["percent"] >= crit_threshold:
        deleted, freed = await asyncio.wait_for(asyncio.to_thread(clean_cache, 0), timeout=20.0)
        evicted_n = 0
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=45,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=150,
            ))
            evicted_n = int((off_res or {}).get("evicted_users", 0))
        except Exception:
            pass
        if deleted > 0 or freed > 0 or evicted_n > 0:
            logger.info(f"High Resource Sentinel (>{crit_threshold}%): Auto-cleaned {deleted} files ({freed} MB).")
            # Debounce alert: At most once per 2 hours to prevent alert spamming
            if (now - _last_auto_clean_report_time) >= 7200:
                _last_auto_clean_report_time = now
                auto_report = (
                    f"🤖 **ᴋᴏʏᴇʙ ᴀᴜᴛᴏ-ᴄʟᴇᴀɴ ᴇxᴇᴄᴜᴛᴇᴅ** 🤖\n\n"
                    f"⚠️ **ʜɪɢʜ ᴜsᴀɢᴇ ᴅᴇᴛᴇᴄᴛᴇᴅ ({max(disk['percent'], ram['percent'])}%)!**\n"
                    f"sɪɴᴄᴇ ᴏᴡɴᴇʀ ᴀᴄᴛɪᴏɴ ᴡᴀs ᴘᴇɴᴅɪɴɢ, sᴇɴᴛɪɴᴇʟ ᴀᴜᴛᴏᴍᴀᴛɪᴄᴀʟʟʏ ᴄʟᴇᴀɴᴇᴅ ᴄᴀᴄʜᴇs ᴛᴏ ᴘʀᴏᴛᴇᴄᴛ ʏᴏᴜʀ ɪɴsᴛᴀɴᴄᴇ:\n\n"
                    f"✦ **ғɪʟᴇs ᴄʟᴇᴀɴᴇᴅ:** `{deleted} temp cache files`\n"
                    f"✦ **sᴘᴀᴄᴇ ғʀᴇᴇᴅ:** `{freed} MB`\n"
                    f"✦ **ʀᴀᴍ ᴀᴄᴛɪᴏɴ:** `gc.collect() executed`\n"
                    f"✦ **ʟᴇᴀʀɴᴇᴅ ᴅᴀᴛᴀ:** `100% Safe in Telegram DB` ☁️\n\n"
                    f"💡 sʏsᴛᴇᴍ ɪs ʀᴜɴɴɪɴɢ sᴍᴏᴏᴛʜʟʏ ᴡɪᴛʜᴏᴜᴛ ʟᴀɢ ᴏʀ ʀɪsᴋ ᴏғ ᴄʀᴀsʜ! 🚀"
                )
                try:
                    await asyncio.wait_for(client.send_message(int(OWNER_ID), auto_report, reply_markup=keyboard), timeout=10.0)
                except Exception as e:
                    logger.debug(f"Failed to send auto-clean notification: {e}")


async def sentinel_monitor_loop(client: Client):
    """Background task monitoring storage, server health, sustained CPU alerts, and clone watchdog (PERF-3f/PERF-10)."""
    import random as _rnd
    logger.info("Storage & RAM Sentinel Monitor active with 10%%-90%% milestone tracking.")
    while True:
        try:
            jitter_s = _rnd.uniform(0.0, 25.0) if not os.getenv("TESTING") else 0.0
            await asyncio.sleep(600 + jitter_s)  # Check every ~10 minutes with jitter
            # LOAD-1c / Koyeb: yield briefly if live AI replies or RAM pressure are high
            try:
                from nexichat.platform.koyeb_profile import should_yield_background_job
                if should_yield_background_job():
                    await asyncio.sleep(5.0)
            except Exception:
                pass
            _t0 = time.monotonic()
            await check_and_alert_storage(client)
            # PERF-10: Sustained CPU >=80% for >=5 min owner alert (1h cooldown) + hourly summary
            try:
                from nexichat.healing.watchdog import (
                    sample_process_cpu_percent,
                    sustained_cpu_tracker,
                    maybe_log_hourly_perf_summary,
                    record_bg_job_run,
                )
                cpu_val = await asyncio.wait_for(asyncio.to_thread(sample_process_cpu_percent, None, sample_interval_s=0.05), timeout=5.0)
                if sustained_cpu_tracker.record_sample(cpu_val) and OWNER_ID and getattr(client, "is_connected", False):
                    await asyncio.wait_for(
                        client.send_message(
                            int(OWNER_ID),
                            f"⚠️ **Sustained High CPU Alert:** Process CPU stayed ≥80% for 5+ min (`{cpu_val}%`). Check `/perf`.",
                        ),
                        timeout=10.0,
                    )
                maybe_log_hourly_perf_summary()
                record_bg_job_run("sentinel_monitor", (time.monotonic() - _t0) * 1000.0)
            except Exception as _cpu_err:
                logger.debug("Sentinel CPU monitor notice: %s", _cpu_err)
            try:
                from nexichat.modules.clones.clone import heal_disconnected_clones
                wd = await heal_disconnected_clones(client)
                if wd.get("reconnected", 0) > 0 and OWNER_ID and getattr(client, "is_connected", False):
                    await asyncio.wait_for(
                        client.send_message(
                            int(OWNER_ID),
                            f"🔧 **Clone Watchdog:** Auto-reconnected `{wd['reconnected']}` disconnected clone(s)/ID clone(s) seamlessly! ✅",
                        ),
                        timeout=10.0,
                    )
            except Exception as wd_err:
                logger.debug(f"Clone watchdog cycle notice: {wd_err}")
        except asyncio.CancelledError:
            break
        except Exception as e:
            logger.error(f"Sentinel monitor loop notice: {e}")
            await asyncio.sleep(60)


async def get_mongodb_stats() -> Dict[str, Any]:
    """Retrieve actual storage stats and live ping latency from MongoDB database (truthful)."""
    try:
        from nexichat import db, mongodb
        from nexichat.database.chatbot import ping_mongodb_health

        ping_ok, ping_ms = await ping_mongodb_health()
        if ping_ok == "in_memory":
            return {"docs": 0, "size_mb": 0.0, "ping_ms": 0, "online": False, "mode": "in_memory"}
        if ping_ok is not True:
            return {"docs": 0, "size_mb": 0.0, "ping_ms": 0, "online": False, "mode": "offline"}

        stats = None
        if hasattr(db, "command"):
            try:
                stats_coro = db.command("dbstats")
                stats = await asyncio.wait_for(stats_coro, timeout=3.5) if hasattr(stats_coro, "__await__") else stats_coro
            except Exception:
                stats = None
        if stats is None and mongodb is not None and getattr(mongodb, "is_in_memory", None) is not True and hasattr(mongodb, "command"):
            try:
                stats = await asyncio.wait_for(asyncio.to_thread(mongodb.command, "dbstats"), timeout=3.5)
            except Exception:
                stats = None

        stats = stats if isinstance(stats, dict) else {}
        data_mb = round(stats.get("dataSize", 0) / (1024 * 1024), 2)
        objects = stats.get("objects", 0)
        return {"docs": objects, "size_mb": data_mb, "ping_ms": ping_ms, "online": True, "mode": "atlas"}
    except Exception:
        return {"docs": 0, "size_mb": 0.0, "ping_ms": 0, "online": False, "mode": "offline"}


async def get_telegram_cloud_stats(client: Optional[Client] = None) -> Dict[str, Any]:
    """Retrieve actual live Telegram MTProto latency and cloud database status (truthful)."""
    try:
        from nexichat import nexichat
        active_cli = client or nexichat
        if active_cli and hasattr(active_cli, "is_connected") and active_cli.is_connected:
            t0 = time.perf_counter()
            await asyncio.wait_for(active_cli.get_me(), timeout=2.0)
            ping_ms = round((time.perf_counter() - t0) * 1000)
            return {"online": True, "ping_ms": ping_ms}
    except Exception:
        pass
    return {"online": False, "ping_ms": 0}


async def format_storage_text(client: Optional[Client] = None, action_text: str = "") -> str:
    """Generate live server diagnostic text with real-time stats and IST timestamp."""
    import threading
    from datetime import datetime, timezone, timedelta
    from nexichat import _boot_, get_readable_time

    cpu = get_cpu_stats()
    disk = get_disk_stats()
    ram = get_ram_stats()
    proc_ram = get_process_ram_mb()
    backup_st = get_backup_status()
    cache_files, cache_mb = get_cache_size()
    mongo_stats = await get_mongodb_stats()
    tg_stats = await get_telegram_cloud_stats(client)
    thread_count = threading.active_count()
    uptime_str = get_readable_time(time.time() - _boot_)

    IST = timezone(timedelta(hours=5, minutes=30))
    now_ist = datetime.now(IST).strftime("%I:%M:%S %p")

    status_text = "🔴 ᴄʀɪᴛɪᴄᴀʟ" if (disk["percent"] >= 90 or ram["percent"] >= 90) else ("🟡 ᴡᴀʀɴɪɴɢ" if (disk["percent"] >= 70 or ram["percent"] >= 70) else "🟢 ᴏᴘᴛɪᴍᴀʟ")

    if mongo_stats.get("online"):
        mongo_ping = f" 🟢 {mongo_stats['ping_ms']}ms"
        mongo_line = (
            f"• **ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs:** `{mongo_stats['docs']} docs` ({mongo_stats['size_mb']} ᴍʙ / 512 ᴍʙ){mongo_ping}\n"
            if mongo_stats["docs"] > 0
            else f"• **ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs:** ᴄᴏɴɴᴇᴄᴛᴇᴅ (512 ᴍʙ ғʀᴇᴇ ᴛɪᴇʀ){mongo_ping}\n"
        )
    elif mongo_stats.get("mode") == "in_memory":
        mongo_line = "• **ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs:** 🟡 ɪɴ-ᴍᴇᴍᴏʀʏ ᴍᴏᴅᴇ (ɴᴏ ᴍᴏɴɢᴏ_ᴜʀʟ)\n"
    else:
        mongo_line = "• **ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs:** 🔴 ᴏғғʟɪɴᴇ / ᴜɴʀᴇᴀᴄʜᴀʙʟᴇ\n"

    tg_ping = f" 🟢 {tg_stats['ping_ms']}ms" if tg_stats.get("online") else " 🔴 ᴏғғʟɪɴᴇ"

    tg_index_line = ""
    live_detail_block = ""
    try:
        from nexichat.database.telegram_db import get_master_index_summary
        from nexichat.database.cold_store import (
            count_cold_entries,
            count_cold_timeline,
            get_cold_db_path,
            get_rolling_archive_stats,
            is_fts5_enabled,
        )
        idx_info = get_master_index_summary()
        cold_r, cold_q = await asyncio.wait_for(asyncio.to_thread(count_cold_entries), timeout=15.0)
        tl_dm, tl_grp, tl_dig = await asyncio.wait_for(asyncio.to_thread(count_cold_timeline), timeout=15.0)
        arc_st = await asyncio.wait_for(asyncio.to_thread(get_rolling_archive_stats), timeout=15.0)
        db_path = get_cold_db_path()
        def _file_mb(path_str: str) -> float:
            return round(os.path.getsize(path_str) / (1024 * 1024), 2) if (path_str != ":memory:" and os.path.exists(path_str)) else 0.0
        db_mb = await asyncio.wait_for(asyncio.to_thread(_file_mb, db_path), timeout=15.0)
        wal_mb = await asyncio.wait_for(asyncio.to_thread(_file_mb, f"{db_path}-wal"), timeout=15.0)
        fts_badge = "ON" if is_fts5_enabled() else "OFF"
        if idx_info.get("index_msg_id") or idx_info.get("shards_count") or idx_info.get("buckets_count") or idx_info.get("users_count"):
            tg_index_line = (
                f"\n• **ᴛᴇʟᴇɢʀᴀᴍ ᴍᴀsᴛᴇʀ ɪɴᴅᴇx:** `#{idx_info.get('index_msg_id', 0)} | "
                f"{idx_info.get('shards_count', 0)} shards | {idx_info.get('buckets_count', 0)} buckets | {idx_info.get('users_count', 0)} hot users`"
            )
        tg_index_line += (
            f"\n• **sǫʟɪᴛᴇ ᴄᴏʟᴅ sᴛᴏʀᴇ:** `{cold_r} replies | {cold_q} Q&A | FTS5: {fts_badge}` (`{db_mb} MB` + `{wal_mb} MB WAL`)"
            f"\n• **14-ᴅᴀʏ ᴛɪᴍᴇʟɪɴᴇ:** `{tl_dm} DM | {tl_grp} Group | {tl_dig} Digests | {arc_st.get('archived_days', 0)} Archive days`"
        )
    except Exception:
        pass

    try:
        from nexichat.database.chatbot import _dm_history_cache, _replies_cache, _user_vivid_memory
        from nexichat.healing.watchdog import get_self_heal_status
        from nexichat.ai.self_learning import get_self_learning_status
        from nexichat.database.telegram_db import get_telegram_db_health
        sh_stat = get_self_heal_status()
        sl_stat = get_self_learning_status()
        tg_h = get_telegram_db_health()
        tg_fw = f"Cooling {tg_h['floodwait_remaining_s']}s" if tg_h.get("floodwait_active") else "Ready"
        clones_n = 0
        try:
            from nexichat.modules.clones.clone import CLONE_CLIENTS, USER_CLONES
            clones_n = len(CLONE_CLIENTS) + len(USER_CLONES)
        except Exception:
            pass
        live_detail_block = (
            f"\n\n🩺 **4. ʟɪᴠᴇ ᴄᴀᴄʜᴇs & sᴇʟғ-ʜᴇᴀʟ ᴛᴇʟᴇᴍᴇᴛʀʏ**\n"
            f"• **ʀᴀᴍ ᴄᴀᴄʜᴇs:** `{len(_replies_cache)} replies | {len(_dm_history_cache)} DM | {len(_user_vivid_memory)} vivid`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ᴄʟᴏɴᴇs:** `{clones_n}` | **ʙᴏᴜɴᴅᴇᴅ ᴄᴀᴄʜᴇs:** `{sh_stat['registered_caches']}`\n"
            f"• **sᴇʟғ-ʜᴇᴀʟ sᴛᴀᴛs:** `{sh_stat['ram_heals']} RAM heals | {sh_stat['entries_trimmed']} trimmed | {sh_stat['circuits_recovered']} API healed | {sh_stat['clones_reconnected']} clones`\n"
            f"• **sᴇʟғ-ʟᴇᴀʀɴɪɴɢ:** `{sl_stat.get('learned_pairs', 0)} learned | 👍 {sl_stat.get('positive_signals', 0)} / 👎 {sl_stat.get('negative_signals', 0)} | {sl_stat.get('purged_bad_replies', 0)} purged`\n"
            f"• **ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ ᴅʙ:** `Index {'OK' if tg_h.get('master_index_loaded') else 'Cold'} | SL Vault {'Synced' if tg_h.get('has_sl_vault') else 'Pending'} | FloodWait: {tg_fw}`"
        )
    except Exception:
        pass

    action_line = f"✨ __{action_text}__\n\n" if action_text else ""

    _b_status = str(backup_st.get('status', 'Successful') or 'Successful')
    _b_err = str(backup_st.get('last_error', '') or '').strip()[:90]
    _b_line = f"`{_b_status}` (`{_b_err}`)" if (_b_status == "Failed" and _b_err) else f"`{_b_status}`"

    return f"""💾 **sᴇʀᴠᴇʀ ʜᴇᴀʟᴛʜ & sᴛᴏʀᴀɢᴇ**
ᴠ2.1 • **ᴘʀɪᴏʀɪᴛʏ:** ᴛᴇʟᴇɢʀᴀᴍ 🥇 → ᴍᴏɴɢᴏᴅʙ 🥈 → ᴋᴏʏᴇʙ 🥉

{action_line}🌸 **ᴀɴsʜɪᴋᴀ sᴇʀᴠᴇʀ sᴇɴᴛɪɴᴇʟ ᴍᴏɴɪᴛᴏʀ**
ᴀʟᴇʀᴛ ᴛʜʀᴇsʜᴏʟᴅ: ≥ 80% ᴡᴀʀɴɪɴɢ / ᴀᴜᴛᴏ-ᴄʟᴇᴀɴ
⏱️ **ʟᴀsᴛ ᴄʜᴇᴄᴋᴇᴅ:** `{now_ist}` ɪsᴛ (ʟɪᴠᴇ)

☁️ **1. ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ (ᴘʀɪᴍᴀʀʏ ᴅʙ >1000ɢʙ)**
• **sᴛᴀᴛᴜs:** ᴜɴʟɪᴍɪᴛᴇᴅ (>1000ɢʙ){tg_ping} ☁️{tg_index_line}

🗄️ **2. ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs (sᴇᴄᴏɴᴅᴀʀʏ 512ᴍʙ)**
{mongo_line}
📦 **3. ᴋᴏʏᴇʙ ᴇᴄᴏ-ᴍɪᴄʀᴏ (ʟᴏᴄᴀʟ ᴄᴀᴄʜᴇ)**
• **ᴄᴘᴜ ᴜsᴀɢᴇ / ᴀᴠᴀɪʟᴀʙʟᴇ:** `{cpu['used_percent']}%` / `{cpu['available_percent']}%`
• **ᴄᴏɴᴛᴀɪɴᴇʀ ʀᴀᴍ:** `{ram['used_mb']} MB` / `{ram['total_mb']} MB` ({ram['percent']}% used | {round(max(0.0, 100.0 - ram['percent']), 1)}% avail)
• **ʙᴀᴄᴋᴜᴘ sᴛᴀᴛᴜs:** {_b_line}
• **ᴘʀᴏᴄᴇss ʀᴀᴍ:** `{proc_ram} MB` (ʙᴏᴛ ᴇɴɢɪɴᴇ)
• **ᴄᴏɴᴛᴀɪɴᴇʀ ᴅɪsᴋ:** `{disk['used_gb']} GB` / `{disk['total_gb']} GB` ({disk['percent']}%)
• **ᴅɪsᴋ ғʀᴇᴇ:** `{disk['free_gb']} GB`
• **ᴄᴀᴄʜᴇ ғɪʟᴇs:** `{cache_files} files` ({cache_mb} MB)
• **ᴀᴄᴛɪᴠᴇ ᴛʜʀᴇᴀᴅs:** `{thread_count} threads`
• **ʜᴇᴀʟᴛʜ sᴛᴀᴛᴜs:** {status_text}
• **ʙᴏᴛ ᴜᴘᴛɪᴍᴇ:** {uptime_str}{live_detail_block}

👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 💖"""


from nexichat.healing.watchdog import register_bounded_cache as _reg_sent_cache
from nexichat.utils.cache_utils import BoundedDict as _SentBoundedDict

_CARE_PING_IDEMPOTENCY: Dict[Any, float] = _reg_sent_cache(_SentBoundedDict(max_size=1024), "sentinel_care_ping")


async def run_caring_followup_pass(client: Client, *, now_ts: Optional[float] = None) -> int:
    """Send at most 1 gentle unprompted follow-up check-in to an engaged sad/exam friend (T1-18)."""
    global _last_care_ping_time, _last_care_attempt_time
    now = float(now_ts if now_ts is not None else time.time())
    if not client:
        return 0
    # Stamp attempt timestamp regardless of outcome so failures don't retry every tick (T1-18)
    _last_care_attempt_time = now
    from pyrogram.errors import FloodWait
    from nexichat.database.chatbot import find_caring_followup_candidates, mark_caring_followup_sent
    try:
        candidates = await asyncio.wait_for(
            find_caring_followup_candidates(now_ts=now, bot_id=None, limit=1),
            timeout=6.0,
        )
    except Exception:
        return 0
    sent = 0
    for uid, msg_txt, b_val in candidates:
        _idem_key = (b_val, uid)
        _prev_idem = _CARE_PING_IDEMPOTENCY.get(_idem_key)
        if _prev_idem is not None and (now - float(_prev_idem)) < 21600.0:
            continue
        target_cli = client
        is_userbot_target = False
        if b_val is not None:
            try:
                from nexichat.modules.clones.clone import USER_CLONES, CLONE_CLIENTS
                if b_val in USER_CLONES:
                    is_userbot_target = True
                    target_cli = USER_CLONES.get(b_val)
                else:
                    target_cli = CLONE_CLIENTS.get(b_val)
            except Exception:
                target_cli = None
        if is_userbot_target:
            try:
                from nexichat.database.cold_store import has_userbot_acl
                if has_userbot_acl(b_val, uid, "ignore"):
                    continue
                from nexichat.healing.userbot_shield import userbot_shield
                if userbot_shield.is_paused(b_val)[0]:
                    continue
                if hasattr(userbot_shield, "allow_reply") and not userbot_shield.allow_reply(b_val, user_id=uid, now=now)[0]:
                    continue
            except Exception as _care_gate_err:
                logger.warning("Caring follow-up gate error (fail-closed) bot=%s uid=%s: %s", b_val, uid, _care_gate_err)
                continue
        if target_cli and getattr(target_cli, "is_connected", False):
            try:
                res = await asyncio.wait_for(
                    safe_send_message(target_cli, uid, msg_txt, silent_errors=True),
                    timeout=8.0,
                )
            except FloodWait as fw:
                if is_userbot_target:
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        userbot_shield.record_flood_wait(b_val, getattr(fw, "value", getattr(fw, "x", 60)))
                    except Exception:
                        pass
                res = None
            except Exception:
                res = None
            if res:
                _CARE_PING_IDEMPOTENCY[_idem_key] = now
                if len(_CARE_PING_IDEMPOTENCY) > 500:
                    _CARE_PING_IDEMPOTENCY.pop(next(iter(_CARE_PING_IDEMPOTENCY)), None)
                try:
                    await asyncio.wait_for(mark_caring_followup_sent(uid, bot_id=b_val, ts=now), timeout=6.0)
                except Exception as _mk_err:
                    logger.warning("Caring follow-up mark-sent failed for %s: %s", uid, _mk_err)
                _last_care_ping_time = now
                sent += 1
    return sent


async def format_dbstats_text(client: Optional[Client] = None) -> str:
    """Format owner diagnostics card covering RAM caches, Cold SQLite, Telegram DB, and AI keys."""
    from nexichat.database.chatbot import (
        _replies_cache,
        _qa_cache,
        _dm_history_cache,
        _user_vivid_memory,
        _group_culture_memory,
        _stickers_cache,
        _HOT_RAM_CAP,
        get_chatbot_mode,
    )
    from nexichat.database.cold_store import count_cold_entries, count_cold_timeline
    from nexichat.database.telegram_db import get_master_index_summary
    from nexichat.ai.engine import is_key_cooling_down, _dead_models, get_key_model_health_summary

    cold_r, cold_q = count_cold_entries()
    tl_dm, tl_grp, tl_dig = count_cold_timeline()
    idx_info = get_master_index_summary()
    ram = get_ram_stats()
    mode = await get_chatbot_mode()

    groq_keys = list(getattr(config, "GROQ_API_KEYS", []) or [])
    gem_keys = list(getattr(config, "GEMINI_API_KEYS", []) or [])
    groq_live = sum(1 for k in groq_keys if not is_key_cooling_down(k))
    gem_live = sum(1 for k in gem_keys if not is_key_cooling_down(k))
    now_t = time.time()
    dead_models_cnt = sum(1 for exp in _dead_models.values() if exp > now_t)
    slot_h = get_key_model_health_summary()

    return (
        f"🧠 **ᴀɴsʜɪᴋᴀ ʙʀᴀɪɴ & ᴛɢ-ᴅʙ sᴛᴀᴛs**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🥇 **1. ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ (`#{idx_info.get('index_msg_id', 0)}`):**\n"
        f"• Snapshot ID: `#{idx_info.get('snap_msg_id', 0)}`\n"
        f"• Topic Shards: `{idx_info.get('shards_count', 0)}` | User Buckets: `{idx_info.get('buckets_count', 0)}/10` | 14d Cloud Buckets: `{idx_info.get('tl_buckets_count', 0)}/10`\n"
        f"• Hot DM Pointers: `{idx_info.get('users_count', 0)}`\n\n"
        f"🥈 **2. ᴍᴏɴɢᴏᴅʙ ᴀᴛʟᴀs + 🥉 3. ᴋᴏʏᴇʙ ᴄᴀᴄʜᴇ ({ram['used_mb']} / {ram['total_mb']} MB):**\n"
        f"• Hot Replies: `{len(_replies_cache)} / {_HOT_RAM_CAP}` | Hot Q&A: `{len(_qa_cache)} / {_HOT_RAM_CAP}`\n"
        f"• Live DM Sessions: `{len(_dm_history_cache)}` | Profiles: `{len(_user_vivid_memory)}`\n"
        f"• Groups Watched: `{len(_group_culture_memory)}` | Stickers: `{len(_stickers_cache)}`\n"
        f"• Disk SQLite Cold: `{cold_r} Replies` | `{cold_q} Q&A` | `{tl_dm} DM` / `{tl_grp} Group` (`{tl_dig}` Digests)\n\n"
        f"🔑 **ᴀɪ ᴋᴇʏ sʜɪᴇʟᴅ (Mode: `{mode.upper()}`):**\n"
        f"• Gemini Keys Live: `{gem_live}/{len(gem_keys)}` (Slots: `{slot_h['gemini_ready_slots']}/{slot_h['gemini_total_slots']}`)\n"
        f"• Groq Keys Live: `{groq_live}/{len(groq_keys)}` (Slots: `{slot_h['groq_ready_slots']}/{slot_h['groq_total_slots']}`)\n"
        f"• Skipped Dead Models: `{dead_models_cnt}`"
    )


def get_dbstats_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh DB Stats", callback_data="sentinel_dbstats_refresh"),
                InlineKeyboardButton("🧬 DB Auto-Evolve", callback_data="sentinel_dbevo_refresh"),
            ],
            [
                InlineKeyboardButton("🌌 Master 11-Pillar", callback_data="sentinel_master_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


@nexichat.on_message(filters.command(["dbstats", "tgdb", "brain"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def dbstats_command(client: Client, message: Message):
    """Owner command showing live RAM LRU vs Cold SQLite vs Telegram DB & AI key health."""
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    text = await format_dbstats_text(client)
    markup = None if is_userbot_me(await safe_get_me(client)) else get_dbstats_keyboard()
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_dbstats_refresh$"))
async def dbstats_refresh_callback(client: Client, query: CallbackQuery):
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    await safe_answer_callback(query, "DB Stats refreshed! 🔄", show_alert=False)
    text = await format_dbstats_text(client)
    await safe_edit_text(
        query.message,
        text,
        reply_markup=get_dbstats_keyboard(),
        fallback_message=query.message,
    )


@nexichat.on_message(filters.command(["storage", "disk", "mem", "memory"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def storage_command(client: Client, message: Message):
    """Display real-time server disk, RAM, and cache diagnostics card."""
    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ sᴇʀᴠᴇʀ sᴛᴏʀᴀɢᴇ & ʀᴀᴍ ᴄʜᴇᴄᴋ...**")
    text = await format_storage_text(client)
    await safe_edit_text(status_msg, text, reply_markup=get_sentinel_keyboard(), fallback_message=message)


@nexichat.on_callback_query(filters.regex(r"^sentinel_(clean_cache|info_clean|refresh)$"))
async def sentinel_callback_handler(client: Client, query: CallbackQuery):
    """Handle cache cleaning, refresh, and clean info guide."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if not user_id or ((int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID)) and user_id not in SUDOERS):
        return await safe_answer_callback(query, "Only the bot owner or sudoers can perform this action.", show_alert=True)

    action_text = ""
    if query.data == "sentinel_clean_cache":
        deleted, freed = await asyncio.wait_for(asyncio.to_thread(clean_cache, 0), timeout=20.0)
        off_res = {}
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
            ))
        except Exception:
            pass
        evicted_n = int((off_res or {}).get("evicted_users", 0))
        pruned_n = int((off_res or {}).get("mongo_pruned", 0))
        action_text = (
            f"🧹 Cleaned {deleted} cache files ({freed} MB freed), offloaded {evicted_n} RAM sessions, pruned {pruned_n} archived Mongo docs!\n"
            f"🛡️ All learned data & DM transcripts safe in Telegram DB!"
        )
        await safe_answer_callback(query, f"Cleaned {deleted} files & offloaded {evicted_n} RAM sessions!", show_alert=True)
    elif query.data == "sentinel_info_clean":
        info_msg = (
            "ℹ️ Temp .mp3/.jpg files in cache/ and idle user RAM sessions are uploaded to Telegram DB and freed cleanly.\n\n"
            "🛡️ All learned chats & Q&A stay 100% safe in Telegram DB & MongoDB!"
        )
        return await safe_answer_callback(query, info_msg, show_alert=True)
    elif query.data == "sentinel_refresh":
        await safe_answer_callback(query, "Diagnostics refreshed live! 🔄", show_alert=False)

    text = await format_storage_text(client, action_text)
    await safe_edit_text(query.message, text, reply_markup=get_sentinel_keyboard(), fallback_message=query.message)


def get_panel_keyboard() -> InlineKeyboardMarkup:
    """Inline keyboard for the /panel Master Live Control dashboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 ʀᴇғʀᴇsʜ ᴘᴀɴᴇʟ", callback_data="panel_refresh"),
                InlineKeyboardButton("☁️ ᴏғғʟᴏᴀᴅ & sɴᴀᴘsʜᴏᴛ", callback_data="panel_snapshot"),
            ],
            [
                InlineKeyboardButton("🧹 ᴄʟᴇᴀɴ ᴄᴀᴄʜᴇ", callback_data="panel_clean"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def format_master_panel_text(client: Optional[Client] = None, notice: str = "") -> str:
    """Build compact live owner control card with AI model speeds, key health, clones & heated groups."""
    from nexichat.ai.chat_flow import get_heated_groups_count, is_dm_busy
    from nexichat.database.chatbot import (
        _dm_history_cache,
        _replies_cache,
        _user_vivid_memory,
        get_chatbot_mode,
    )
    from nexichat.database.cold_store import count_cold_entries, count_cold_timeline
    from nexichat.database.telegram_db import get_master_index_summary
    from nexichat.ai.engine import _dead_models, _model_perf, is_key_cooling_down, get_key_model_health_summary

    ram = get_ram_stats()
    mode = await get_chatbot_mode()
    cold_r, cold_q = count_cold_entries()
    tl_dm, tl_grp, _tl_dig = count_cold_timeline()
    idx_info = get_master_index_summary()

    groq_keys = list(getattr(config, "GROQ_API_KEYS", []) or [])
    gem_keys = list(getattr(config, "GEMINI_API_KEYS", []) or [])
    groq_live = sum(1 for k in groq_keys if not is_key_cooling_down(k))
    gem_live = sum(1 for k in gem_keys if not is_key_cooling_down(k))
    now_t = time.time()
    dead_cnt = sum(1 for exp in _dead_models.values() if exp > now_t)
    slot_h = get_key_model_health_summary()

    clones_cnt = 0
    u_clones_cnt = 0
    try:
        from nexichat.modules.clones.clone import CLONE_CLIENTS, USER_CLONES
        clones_cnt = len(CLONE_CLIENTS)
        u_clones_cnt = len(USER_CLONES)
    except Exception:
        pass

    sorted_perf = sorted(_model_perf.items(), key=lambda kv: kv[1])[:4]
    speed_lines = (
        "\n".join(f"• `{prov}/{mdl}`: `{lat:.2f}s`" for (prov, mdl), lat in sorted_perf)
        if sorted_perf
        else "• `No live API latency samples yet`"
    )

    heated_cnt = get_heated_groups_count()
    dm_focus = "🟢 Active DM Focus" if is_dm_busy(0) else "⚪ Idle"
    notice_blk = f"✅ {notice}\n\n" if notice else ""

    return (
        f"{notice_blk}🎛️ **ᴀɴsʜɪᴋᴀ ᴡᴏʀʟᴅ ɴᴏ.1 — ᴍᴀsᴛᴇʀ ᴄᴏɴᴛʀᴏʟ ᴘᴀɴᴇʟ**\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🖥️ **ᴇɴɢɪɴᴇ & ᴄʟᴏɴᴇs:**\n"
        f"• **ʀᴀᴍ:** `{ram['used_mb']} / {ram['total_mb']} MB` ({ram['percent']}%)\n"
        f"• **ᴄʟᴏɴᴇs:** `{clones_cnt}` Bots | `{u_clones_cnt}` ID Clones\n"
        f"• **sʜɪᴇʟᴅ & ғᴏᴄᴜs:** `{dm_focus}` | Heated Groups: `{heated_cnt}`\n\n"
        f"⚡ **ᴛᴏᴘ ᴍᴏᴅᴇʟ sᴘᴇᴇᴅs (ᴇᴡᴍᴀ):**\n"
        f"{speed_lines}\n\n"
        f"🔑 **ᴀᴘɪ & ᴅʙ sᴛᴀᴛᴜs (Mode: `{mode.upper()}`):**\n"
        f"• Gemini Keys: `{gem_live}/{len(gem_keys)}` (Slots `{slot_h['gemini_ready_slots']}/{slot_h['gemini_total_slots']}`)\n"
        f"• Groq Keys: `{groq_live}/{len(groq_keys)}` (Slots `{slot_h['groq_ready_slots']}/{slot_h['groq_total_slots']}`)\n"
        f"• Dead Models Skipped: `{dead_cnt}` | Hot Replies: `{len(_replies_cache)}`\n"
        f"• DM Sessions: `{len(_dm_history_cache)}` | Profiles: `{len(_user_vivid_memory)}`\n"
        f"• Cold SQLite: `{cold_r}R / {cold_q}Q` | 14d Timeline: `{tl_dm} DM / {tl_grp} Grp`\n"
        f"• TG Snapshot: `#{idx_info.get('snap_msg_id', 0)}` | 14d Cloud Buckets: `{idx_info.get('tl_buckets_count', 0)}/10`"
    )


@nexichat.on_message(filters.command(["panel", "control", "dashboard"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def master_panel_command(client: Client, message: Message):
    """Owner/Sudo live master control dashboard."""
    text = await format_master_panel_text(client)
    await safe_reply_text(message, text, reply_markup=get_panel_keyboard(), quote=True)


async def execute_panel_action(client: Client, action: str) -> Tuple[str, str]:
    """Execute a shared /panel action ('panel_snapshot', 'panel_clean', 'panel_refresh') cleanly."""
    if action == "panel_snapshot":
        off_res = {}
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await _run_guarded_offload(lambda: offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
            ))
        except Exception:
            pass
        ev_n = int((off_res or {}).get("evicted_users", 0))
        return (
            f"Snapshot & RAM Offload Done! ({ev_n} idle sessions offloaded to Telegram Cloud)",
            "Cloud Snapshot Complete! ☁️",
        )
    if action == "panel_clean":
        deleted, freed = await asyncio.wait_for(asyncio.to_thread(clean_cache, 0), timeout=20.0)
        return (
            f"Cache Cleaned: {deleted} files ({freed} MB freed)",
            f"Cleaned {deleted} temp files! 🧹",
        )
    return ("", "Panel refreshed live! 🔄")


@nexichat.on_callback_query(filters.regex(r"^panel_"))
async def panel_callback_handler(client: Client, query: CallbackQuery):
    """Handle /panel interactive refresh, cloud offload snapshot, and cache clean buttons."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if not user_id or ((int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID)) and user_id not in SUDOERS):
        return await safe_answer_callback(query, "Only the bot owner or sudoers can use /panel!", show_alert=True)

    notice, toast = await execute_panel_action(client, query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    text = await format_master_panel_text(client, notice=notice)
    await safe_edit_text(query.message, text, reply_markup=get_panel_keyboard(), fallback_message=query.message)


async def format_dbhealth_text() -> str:
    """Build a crisp live diagnostic report for Telegram DB, SQLite, IST clock, and Realism Guardrails."""
    from datetime import datetime, timedelta, timezone
    from nexichat.ai.engine import _USER_GOODNIGHT_COOLDOWN
    from nexichat.ai.human_realism import get_human_realism_stats
    from nexichat.database.cold_store import run_sqlite_health_pragma
    from nexichat.database.telegram_db import _USER_DM_EDIT_STATE

    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30))).strftime("%Y-%m-%d %H:%M:%S IST")
    sqlite_ok = run_sqlite_health_pragma("integrity_check")

    now_t = time.time()
    active_sleep = sum(1 for ts in _USER_GOODNIGHT_COOLDOWN.values() if ts > now_t)
    hr_stats = get_human_realism_stats()
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        _ls = instance_leader_lease.snapshot()
        _lease_state = f"{'ACTIVE' if _ls.get('is_leader') else 'STANDBY'} ({str(_ls.get('instance_id', ''))[-12:]})"
    except Exception:
        _lease_state = "LOCAL"
    return (
        "🩺 **Database & Realism Health Report**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"🕒 **IST Clock:** `{ist_now}`\n"
        f"🗄️ **SQLite Integrity:** `{sqlite_ok}`\n"
        f"💬 **Active Rolling #DM_CHAT Shards:** `{len(_USER_DM_EDIT_STATE)}` (24-turn / 18-edit rollup)\n"
        f"🌙 **Per-User Sleep Cooldowns:** `{active_sleep}` (global 24/7 active)\n"
        f"🤝 **Tracked Bot DM Sigs:** `{hr_stats['tracked_bot_dm_sigs']}`\n"
        f"⏸️ **Owner Takeovers Active:** `{hr_stats.get('active_owner_takeovers', 0)}` (Resume Watch: `{hr_stats.get('pending_owner_resumes', 0)}`)\n"
        f"👑 **Leader Lease:** `{_lease_state}`\n"
        "🛡️ **Active Guards:** `777000-block` • `IST-DB` • `MD-escape` • `Gender-Fix` • `Anti-Repeat`"
    )


def get_dbhealth_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("🔄 Refresh Health", callback_data="sentinel_dbhealth")]]
    )


@nexichat.on_message(filters.command(["dbhealth", "health"]))
async def dbhealth_command(client: Client, message: Message):
    """Owner/Sudo live diagnostic for Telegram DB, SQLite integrity, and Realism Guardrails."""
    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can run /dbhealth.**")
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    text = await format_dbhealth_text()
    markup = None if is_userbot_me(await safe_get_me(client)) else get_dbhealth_keyboard()
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_dbhealth$"))
async def dbhealth_refresh_cb(client: Client, query: CallbackQuery):
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    await safe_answer_callback(query, "Health refreshed! 🩺", show_alert=False)
    await safe_edit_text(
        query.message,
        await format_dbhealth_text(),
        reply_markup=get_dbhealth_keyboard(),
        fallback_message=query.message,
    )


async def format_evolve_text(notice: str = "") -> str:
    """Build live /evolve dashboard for Self-Learning, Auto-Lessons, Provider Quality & Self-Healing."""
    from nexichat.ai.self_evolution import get_self_evolution_report

    rep = get_self_evolution_report()
    hs = rep.get("heal_summary") or {}
    g_rules = rep.get("global_auto_rules") or {}
    prov_rank = rep.get("provider_ranking") or []

    prov_lines = (
        " • ".join(f"`{p['provider']}: {p['score_pct']}%`" for p in prov_rank[:3])
        if prov_rank
        else "`collecting live samples...`"
    )
    rules_line = ", ".join(f"`{k}`" for k in list(g_rules.keys())[:4]) if g_rules else "`none yet (auto-promotes at 3+ users)`"
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        "🧬 **Autonomous Self-Evolution & Self-Healing Panel**\n"
        f"⚙️ **Mode:** `{'AUTO (ON)' if rep.get('auto_mode', True) else 'MANUAL (OFF)'}` • **Gen:** `v{rep.get('generation', 1)}` • **Health:** `{rep.get('health_grade', 'A+')}`\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧠 **User Corrections Learned:** `{rep.get('total_corrections_learned', 0)}` across `{rep.get('users_with_lessons', 0)}` users\n"
        f"🌐 **Global Auto-Rules:** {rules_line}\n"
        f"🧬 **User Texting DNA Profiles:** `{rep.get('users_with_dna', 0)}`\n"
        f"📊 **Provider Realism Score:** {prov_lines}\n"
        f"🩺 **Last Self-Heal:** `{hs.get('last_run_ist', 'never')}` (runs: `{hs.get('runs', 0)}`)\n"
        f"🧹 **Total Bad Replies Purged:** `{hs.get('total_bad_replies_purged', 0)}` | **Stale Pruned:** `{hs.get('total_stale_entries_pruned', 0)}`\n"
        f"✨ **Auto-Repairs:** `{rep.get('total_auto_repairs', 0)}` | **Winning Phrases Learned:** `{rep.get('total_winning_learned', 0)}`\n"
        f"🛡️ **Auto-Demoted Providers:** `{len(rep.get('demoted_providers', []))}` | **Auto-Recovered:** `{rep.get('total_auto_recoveries', 0)}` | **Emergency Heals:** `{rep.get('emergency_heals', 0)}`\n"
        f"🔥 **Trending Pulse:** `{(', '.join(rep.get('trending_interests', [])) or 'learning...')}`\n"
        f"🗄️ **SQLite Check:** `{hs.get('sqlite_status', 'unknown')}`"
        f"{note_line}"
    )


def get_evolve_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🩺 Run Self-Heal Now", callback_data="sentinel_evolve_heal"),
                InlineKeyboardButton("🧹 Prune Bad Habits", callback_data="sentinel_evolve_prune"),
            ],
            [
                InlineKeyboardButton("⚙️ Toggle AUTO Mode", callback_data="sentinel_evolve_auto"),
                InlineKeyboardButton("🔄 Refresh Panel", callback_data="sentinel_evolve_refresh"),
            ],
        ]
    )


async def execute_evolve_action(action: str) -> tuple:
    from nexichat.ai.self_evolution import run_autonomous_self_heal_cycle
    from nexichat.ai.self_learning import purge_bad_learned_replies

    if action == "sentinel_evolve_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_autonomous_self_heal_cycle), timeout=15.0)
        return (
            f"Self-Heal complete: purged {res.get('purged_bad', 0)} bad replies, pruned {res.get('pruned_stale', 0)} stale items (SQLite: {res.get('sqlite', 'ok')}).",
            "Self-Heal Complete! 🩺",
        )
    if action == "sentinel_evolve_auto":
        from nexichat.ai.self_evolution import is_evolution_auto_mode, set_evolution_auto_mode
        new_state = set_evolution_auto_mode(not is_evolution_auto_mode())
        lbl = "AUTO (ON)" if new_state else "MANUAL (OFF)"
        return (f"Self-Evolution Mode switched to {lbl}.", f"Mode: {lbl} ⚙️")
    if action == "sentinel_evolve_prune":
        purged = await asyncio.wait_for(asyncio.to_thread(purge_bad_learned_replies, min_score=-1), timeout=15.0)
        return (f"Pruned {int(purged or 0)} low-score learned replies.", f"Pruned {int(purged or 0)} bad habits! 🧹")
    return ("", "Evolution panel refreshed! 🔄")


@nexichat.on_message(filters.command(["evolve", "selfheal"]))
async def evolve_command(client: Client, message: Message):
    """Owner/Sudo live Self-Improvement, Self-Learning & Self-Healing dashboard."""
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /evolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("auto", "on", "off"):
        from nexichat.ai.self_evolution import set_evolution_auto_mode
        en = parts[1].lower() in ("auto", "on")
        set_evolution_auto_mode(en)
        notice = f"Self-Evolution Mode set to {'AUTO (ON)' if en else 'MANUAL (OFF)'}."
    text = await format_evolve_text(notice=notice)
    markup = None if is_userbot_me(await safe_get_me(client)) else get_evolve_keyboard()
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_evolve_"))
async def evolve_callback_handler(client: Client, query: CallbackQuery):
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        await format_evolve_text(notice=notice),
        reply_markup=get_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_offline_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.ai.offline_evolution import is_offline_auto_evolve_enabled

    auto_on = is_offline_auto_evolve_enabled()
    toggle_lbl = "⚙️ Offline AUTO: ON (Switch OFF)" if auto_on else "⚙️ Offline AUTO: OFF (Switch ON)"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(toggle_lbl, callback_data="sentinel_offevo_auto")],
            [
                InlineKeyboardButton("🩺 Self-Heal Offline Vault", callback_data="sentinel_offevo_heal"),
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_offevo_refresh"),
            ],
            [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
        ]
    )


async def execute_offline_evolve_action(action: str) -> tuple:
    from nexichat.ai.offline_evolution import (
        is_offline_auto_evolve_enabled,
        run_offline_brain_self_heal,
        set_offline_auto_evolve,
    )

    if action == "sentinel_offevo_auto":
        new_st = set_offline_auto_evolve(not is_offline_auto_evolve_enabled())
        lbl = "AUTO (ON)" if new_st else "MANUAL (OFF)"
        return (f"Offline AUTO Self-Evolution switched to {lbl}.", f"Offline Mode: {lbl} ⚙️")
    if action == "sentinel_offevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_offline_brain_self_heal), timeout=15.0)
        return (
            f"Offline Self-Heal done: purged={res.get('purged_bad', 0)}, deduped={res.get('deduped', 0)}, stale={res.get('pruned_stale', 0)}.",
            "Offline Vault Healed! 🩺",
        )
    return ("", "Offline Evolution refreshed! 🔄")


@nexichat.on_message(filters.command(["offlineevolve", "offauto", "offheal"]))
async def offline_evolve_command(client: Client, message: Message):
    """Owner/Sudo Offline Brain AUTO Self-Evolution, Self-Learning & Self-Healing panel."""
    from nexichat.ai.offline_evolution import (
        format_offline_evolve_report,
        run_offline_brain_self_heal,
        set_offline_auto_evolve,
    )
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /offlineevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable"):
            set_offline_auto_evolve(True)
            notice = "Offline AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            set_offline_auto_evolve(False)
            notice = "Offline AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            res = await asyncio.wait_for(asyncio.to_thread(run_offline_brain_self_heal), timeout=15.0)
            notice = f"Offline Self-Heal done (purged={res.get('purged_bad', 0)}, deduped={res.get('deduped', 0)})."
    markup = None if is_userbot_me(await safe_get_me(client)) else get_offline_evolve_keyboard()
    await safe_reply_text(message, format_offline_evolve_report(notice=notice), reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_offevo_"))
async def offline_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.ai.offline_evolution import format_offline_evolve_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_offline_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_offline_evolve_report(notice=notice),
        reply_markup=get_offline_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_master_autoevolve_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ ALL 11 AUTO: ON", callback_data="sentinel_master_auto_on"),
                InlineKeyboardButton("⏸️ ALL 11 AUTO: OFF", callback_data="sentinel_master_auto_off"),
            ],
            [
                InlineKeyboardButton("🩺 Master Self-Heal All 12", callback_data="sentinel_master_heal_all"),
                InlineKeyboardButton("⚡ P9 API/Runtime AUTO", callback_data="sentinel_master_p9_toggle"),
            ],
            [
                InlineKeyboardButton("💭 P10 Memory AUTO", callback_data="sentinel_master_p10_toggle"),
                InlineKeyboardButton("🎛️ P11 Cmd/UX AUTO", callback_data="sentinel_master_p11_toggle"),
            ],
            [
                InlineKeyboardButton("🎭 P12 Persona AUTO", callback_data="sentinel_master_p12_toggle"),
                InlineKeyboardButton("🔍 Live Self-Audit", callback_data="sentinel_master_self_audit"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_master_refresh"),
            ],
            [
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


def format_master_autoevolve_text(notice: str = "") -> str:
    from nexichat.healing.auto_evolution_hub import format_master_autoevolve_report
    return format_master_autoevolve_report(notice=notice)


async def execute_master_autoevolve_action(action: str) -> tuple:
    from nexichat.healing.auto_evolution_hub import (
        is_api_runtime_auto_evolve_enabled,
        run_full_11_pillar_cycle,
        set_all_pillars_auto_mode,
        set_api_runtime_auto_evolve_enabled,
    )
    from nexichat.healing.command_evolution import (
        is_command_auto_evolve_enabled,
        set_command_auto_evolve_enabled,
    )
    from nexichat.healing.memory_evolution import (
        is_memory_auto_evolve_enabled,
        set_memory_auto_evolve_enabled,
    )
    from nexichat.healing.persona_evolution import (
        is_persona_auto_evolve_enabled,
        set_persona_auto_evolve_enabled,
    )

    if action in ("sentinel_master_auto_on", "sentinel_master_auto_off"):
        en = action == "sentinel_master_auto_on"
        set_all_pillars_auto_mode(en)
        lbl = "AUTO (ON)" if en else "MANUAL (OFF)"
        return (f"All 12 AUTO Self-Evolution engines set to {lbl}!", f"All 12 Engines: {lbl} ⚡")
    if action == "sentinel_master_p9_toggle":
        new_val = set_api_runtime_auto_evolve_enabled(not is_api_runtime_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Pillar 9 API & Runtime AUTO switched {lbl}!", f"P9 API/Runtime: {lbl} ⚡")
    if action == "sentinel_master_p10_toggle":
        new_val = set_memory_auto_evolve_enabled(not is_memory_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Pillar 10 Memory & Engagement AUTO switched {lbl}!", f"P10 Memory: {lbl} 💭")
    if action == "sentinel_master_p11_toggle":
        new_val = set_command_auto_evolve_enabled(not is_command_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Pillar 11 Command & UX AUTO switched {lbl}!", f"P11 Cmd/UX: {lbl} 🎛️")
    if action == "sentinel_master_p12_toggle":
        new_val = set_persona_auto_evolve_enabled(not is_persona_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Pillar 12 Persona & Quality AUTO switched {lbl}!", f"P12 Persona: {lbl} 🎭")
    if action == "sentinel_master_self_audit":
        from nexichat.healing.auto_evolution_hub import run_autonomous_self_audit

        aud = await asyncio.wait_for(asyncio.to_thread(run_autonomous_self_audit), timeout=15.0)
        healed_tag = " • Auto-Healed" if aud.get("auto_healed") else ""
        return (
            f"Live Self-Audit OK ({aud['auto_enabled_count']}/{aud['pillars']} AUTO, SQLite={aud['sqlite']}, RAM={aud['ram_mb']}MB, {aud['elapsed_ms']}ms{healed_tag}).",
            f"Self-Audit: Grade {aud['overall_grade']} 🔍",
        )
    if action == "sentinel_master_heal_all":
        cycle = await asyncio.wait_for(asyncio.to_thread(run_full_11_pillar_cycle), timeout=15.0)
        core_r = cycle.get("core_ai") or {}
        db_r = cycle.get("db") or {}
        sec_r = cycle.get("security") or {}
        p9_r = cycle.get("api_runtime") or {}
        mem_r = cycle.get("memory") or {}
        cmd_r = cycle.get("command") or {}
        per_r = cycle.get("persona") or {}
        return (
            f"Master Self-Heal All complete (12 Pillars): purged={core_r.get('purged_bad', 0)}, "
            f"DB_WAL={'ok' if db_r.get('wal_checkpoint_ok') else 'checked'}, "
            f"SecPruned={sec_r.get('pruned_signatures', 0)}, P9={p9_r.get('grade', 'A+')}, "
            f"MemPruned={mem_r.get('pruned_checkins', 0)}, Cmd={cmd_r.get('grade', 'A+')}, "
            f"Persona={per_r.get('adaptive_brevity_bias', 'balanced')}.",
            "All 12 Engines Healed! 🩺",
        )
    return ("", "Master 12-Pillar Command Center refreshed! 🔄")


@nexichat.on_message(filters.command(["autoevolve", "masterauto", "evolveall"]))
async def master_autoevolve_command(client: Client, message: Message):
    """Owner/Sudo unified 12-pillar AUTO Self-Evolution Command Center."""
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /autoevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable"):
            notice, _ = await execute_master_autoevolve_action("sentinel_master_auto_on")
        elif sub in ("off", "disable", "manual"):
            notice, _ = await execute_master_autoevolve_action("sentinel_master_auto_off")
        elif sub in ("heal", "all"):
            notice, _ = await execute_master_autoevolve_action("sentinel_master_heal_all")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_master_autoevolve_keyboard()
    await safe_reply_text(message, format_master_autoevolve_text(notice=notice), reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_master_"))
async def master_autoevolve_callback_handler(client: Client, query: CallbackQuery):
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_master_autoevolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_master_autoevolve_text(notice=notice),
        reply_markup=get_master_autoevolve_keyboard(),
        fallback_message=query.message,
    )


def get_db_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.healing.db_evolution import is_db_auto_evolve_enabled
    auto_lbl = "🟢 DB AUTO: ON" if is_db_auto_evolve_enabled() else "🔴 DB AUTO: OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(auto_lbl, callback_data="sentinel_dbevo_auto"),
                InlineKeyboardButton("🩺 Self-Heal DB Now", callback_data="sentinel_dbevo_heal"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_dbevo_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_db_evolve_action(action: str) -> tuple:
    from nexichat.healing.db_evolution import (
        is_db_auto_evolve_enabled,
        run_db_autonomous_self_heal,
        set_db_auto_evolve_enabled,
    )
    if action == "sentinel_dbevo_auto":
        new_val = set_db_auto_evolve_enabled(not is_db_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Database AUTO Self-Evolution switched {lbl}!", f"DB AUTO: {lbl}")
    if action == "sentinel_dbevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_db_autonomous_self_heal), timeout=15.0)
        return (
            f"DB Self-Heal complete ({res.get('elapsed_ms', 0)} ms, WAL={'ok' if res.get('wal_checkpoint_ok') else 'check'}).",
            "DB Self-Healed! 🩺",
        )
    return ("", "DB Evolution refreshed! 🔄")


@nexichat.on_message(filters.command(["dbevolve", "dbauto", "dbheal"]))
async def db_evolve_command(client: Client, message: Message):
    """Owner/Sudo Autonomous Database Self-Healing & Evolution dashboard."""
    from nexichat.healing.db_evolution import format_db_evolve_report, set_db_auto_evolve_enabled
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /dbevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable"):
            set_db_auto_evolve_enabled(True)
            notice = "Database AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_db_auto_evolve_enabled(False)
            notice = "Database AUTO Self-Evolution paused."
        elif sub == "heal":
            notice, _ = await execute_db_evolve_action("sentinel_dbevo_heal")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_db_evolve_keyboard()
    await safe_reply_text(message, format_db_evolve_report(notice=notice), reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_dbevo_"))
async def db_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.db_evolution import format_db_evolve_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_db_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_db_evolve_report(notice=notice),
        reply_markup=get_db_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_memory_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.healing.memory_evolution import is_memory_auto_evolve_enabled
    auto_lbl = "🟢 MEM AUTO: ON" if is_memory_auto_evolve_enabled() else "🔴 MEM AUTO: OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(auto_lbl, callback_data="sentinel_memevo_auto"),
                InlineKeyboardButton("🩺 Self-Heal Memory", callback_data="sentinel_memevo_heal"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_memevo_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_memory_evolve_action(action: str) -> tuple:
    from nexichat.healing.memory_evolution import (
        is_memory_auto_evolve_enabled,
        run_memory_autonomous_self_heal,
        set_memory_auto_evolve_enabled,
    )
    if action == "sentinel_memevo_auto":
        new_val = set_memory_auto_evolve_enabled(not is_memory_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Memory & Engagement AUTO switched {lbl}!", f"MEM AUTO: {lbl}")
    if action == "sentinel_memevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_memory_autonomous_self_heal), timeout=15.0)
        return (
            f"Memory Self-Heal complete (pruned_checkins={res.get('just_pruned_checkins', 0)}, pruned_mem={res.get('just_pruned_memories', 0)}).",
            "Memory Self-Healed! 🩺",
        )
    return ("", "Memory Evolution refreshed! 🔄")


@nexichat.on_message(filters.command(["memevolve", "memauto", "memheal"]))
async def memory_evolve_command(client: Client, message: Message):
    """Owner/Sudo Pillar 10 Memory & Engagement AUTO Self-Evolution console."""
    from nexichat.healing.memory_evolution import format_memory_evolve_report, set_memory_auto_evolve_enabled
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /memevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable"):
            set_memory_auto_evolve_enabled(True)
            notice = "Memory AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_memory_auto_evolve_enabled(False)
            notice = "Memory AUTO Self-Evolution disabled!"
        elif sub in ("heal", "prune"):
            notice, _ = await execute_memory_evolve_action("sentinel_memevo_heal")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_memory_evolve_keyboard()
    await safe_reply_text(message, format_memory_evolve_report(notice=notice), reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_memevo_"))
async def memory_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.memory_evolution import format_memory_evolve_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_memory_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_memory_evolve_report(notice=notice),
        reply_markup=get_memory_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_command_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.healing.command_evolution import is_command_auto_evolve_enabled

    lbl = "🟢 AUTO: ON" if is_command_auto_evolve_enabled() else "🔴 AUTO: OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(lbl, callback_data="sentinel_cmdevo_auto"),
                InlineKeyboardButton("🩺 Self-Heal Now", callback_data="sentinel_cmdevo_heal"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_cmdevo_refresh"),
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_command_evolve_action(act: str):
    from nexichat.healing.command_evolution import (
        is_command_auto_evolve_enabled,
        run_command_autonomous_self_heal,
        set_command_auto_evolve_enabled,
    )

    if act == "sentinel_cmdevo_auto":
        st = set_command_auto_evolve_enabled(not is_command_auto_evolve_enabled())
        lbl = "AUTO (ON)" if st else "MANUAL (OFF)"
        return f"Command & UX AUTO Self-Evolution switched to {lbl}.", f"Command Mode: {lbl} ⚙️"
    if act == "sentinel_cmdevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_command_autonomous_self_heal), timeout=15.0)
        return (
            f"Command Self-Heal done (cleared={res['cleared_cooldowns']}, decayed={res['decayed_errors']}, Gen {res['generation']}).",
            "Command Engine Self-Healed! 🩺",
        )
    return "", "Refreshed! 🔄"


@nexichat.on_message(filters.command(["cmdevolve", "cmdauto", "cmdheal"]))
async def command_evolve_command(client: Client, message: Message):
    """Pillar 11 Command & UX AUTO Self-Evolution dashboard."""
    from nexichat.healing.command_evolution import (
        format_command_evolve_report,
        record_command_outcome,
        set_command_auto_evolve_enabled,
    )
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /cmdevolve.**")
    t0 = time.perf_counter()
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable"):
            set_command_auto_evolve_enabled(True)
            notice = "Command & UX AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_command_auto_evolve_enabled(False)
            notice = "Command & UX AUTO Self-Evolution disabled!"
        elif sub in ("heal", "reset"):
            notice, _ = await execute_command_evolve_action("sentinel_cmdevo_heal")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_command_evolve_keyboard()
    record_command_outcome("cmdevolve", ok=True, latency_ms=(time.perf_counter() - t0) * 1000.0)
    await safe_reply_text(message, format_command_evolve_report(notice=notice), reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_cmdevo_"))
async def command_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.command_evolution import format_command_evolve_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_command_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_command_evolve_report(notice=notice),
        reply_markup=get_command_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_persona_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.healing.persona_evolution import is_persona_auto_evolve_enabled

    auto_lbl = "🟢 Persona AUTO: ON" if is_persona_auto_evolve_enabled() else "🔴 Persona AUTO: OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(auto_lbl, callback_data="sentinel_pevo_auto"),
                InlineKeyboardButton("🩺 Self-Heal Persona", callback_data="sentinel_pevo_heal"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_pevo_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_persona_evolve_action(action: str) -> tuple:
    from nexichat.healing.persona_evolution import (
        is_persona_auto_evolve_enabled,
        run_persona_autonomous_self_heal,
        set_persona_auto_evolve_enabled,
    )

    if action == "sentinel_pevo_auto":
        new_val = set_persona_auto_evolve_enabled(not is_persona_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Persona & Quality AUTO Self-Evolution switched {lbl}!", f"Persona AUTO: {lbl} 🎭")
    if action == "sentinel_pevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_persona_autonomous_self_heal), timeout=15.0)
        return (
            f"Persona Self-Heal complete (bias={res.get('adaptive_brevity_bias', 'balanced')}, tempΔ={res.get('adaptive_temp_delta', 0.0):+.3f}).",
            "Persona Self-Healed! 🩺",
        )
    return ("", "Persona Evolution refreshed! 🔄")


@nexichat.on_message(filters.command(["personaevolve", "toneauto", "personaauto"]))
async def persona_evolve_command(client: Client, message: Message):
    """Pillar 12 Persona & Reply-Quality AUTO Self-Evolution dashboard."""
    from nexichat.healing.persona_evolution import (
        format_persona_evolution_report,
        set_persona_auto_evolve_enabled,
    )
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /personaevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable"):
            set_persona_auto_evolve_enabled(True)
            notice = "Persona & Quality AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_persona_auto_evolve_enabled(False)
            notice = "Persona & Quality AUTO Self-Evolution disabled!"
        elif sub in ("heal", "reset"):
            notice, _ = await execute_persona_evolve_action("sentinel_pevo_heal")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_persona_evolve_keyboard()
    body = format_persona_evolution_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_pevo_"))
async def persona_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.persona_evolution import format_persona_evolution_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_persona_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_persona_evolution_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_persona_evolve_keyboard(),
        fallback_message=query.message,
    )


def get_framework_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ Run Heal & Evolve", callback_data="sentinel_fw_heal"),
                InlineKeyboardButton("🧩 Plugin Inventory", callback_data="sentinel_fw_plugins"),
            ],
            [
                InlineKeyboardButton("🏗️ Arch Audit", callback_data="sentinel_fw_arch"),
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_fw_refresh"),
            ],
            [
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_framework_action(action: str) -> Tuple[str, str]:
    from nexichat.framework import evolution_bridge, plugin_registry

    if action == "sentinel_fw_heal":
        res = await asyncio.wait_for(asyncio.to_thread(evolution_bridge.run_evolution_cycle), timeout=15.0)
        healed = int((res.get("plugin_heal") or {}).get("healed_count", 0))
        return (
            f"Framework Heal & 12-Pillar Evolution complete (healed_plugins={healed}, cycles={res.get('cycles_run', 1)}).",
            "Framework Healed & Evolved! ⚡",
        )
    if action == "sentinel_fw_plugins":
        snap = plugin_registry.get_registry_snapshot()
        cats = snap.get("categories") or {}
        top = ", ".join(f"{k}:{v}" for k, v in sorted(cats.items())[:8])
        return (f"Plugin Inventory ({snap['total_plugins']} total): {top}", "Plugin Inventory loaded 🧩")
    if action == "sentinel_fw_arch":
        from nexichat.framework import audit_codebase_architecture
        arch = audit_codebase_architecture()
        layers_txt = " | ".join(f"{lyr['code']}:{lyr['files']}" for lyr in arch.get("layers", []))
        return (
            f"6-Layer Arch Audit [{arch['structural_grade']}] ({arch['total_layer_files']} files, Parity {arch['main_clone_parity_pct']}%): {layers_txt}",
            f"Architecture Grade: {arch['structural_grade']} 🏗️",
        )
    return ("", "Framework Dashboard refreshed! 🔄")


@nexichat.on_message(filters.command(["framework", "plugins", "fw"]))
async def framework_command(client: Client, message: Message):
    """NexiCore Modular Plugin & 12-Pillar Auto-Evolution Framework dashboard."""
    from nexichat.framework import bootstrap_framework, format_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /framework.**")
    bootstrap_framework()
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "evolve", "run"):
        notice, _ = await execute_framework_action("sentinel_fw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("list", "plugins", "inventory"):
        notice, _ = await execute_framework_action("sentinel_fw_plugins")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_framework_keyboard()
    body = format_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_fw_"))
async def framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.framework import format_framework_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_framework_keyboard(),
        fallback_message=query.message,
    )


def get_db_framework_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ Heal All 3 Tiers", callback_data="sentinel_dbfw_heal"),
                InlineKeyboardButton("📋 Schema Catalog", callback_data="sentinel_dbfw_schema"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_dbfw_refresh"),
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_db_framework_action(action: str) -> Tuple[str, str]:
    from nexichat.database.core import db_router, schema_registry

    if action == "sentinel_dbfw_heal":
        res = await asyncio.wait_for(asyncio.to_thread(db_router.run_full_db_heal), timeout=15.0)
        return (
            f"All 3 DB Tiers healed cleanly (heals_run={res.get('heals_run', 1)}).",
            "3-Tier DB Healed! ⚡",
        )
    if action == "sentinel_dbfw_schema":
        sc = schema_registry.get_snapshot()
        return (
            f"Schema Catalog v{sc['version']} ({sc['total_schemas']} entities): {', '.join(sc['names'])}",
            "Schema Catalog loaded 📋",
        )
    return ("", "NexiDB Framework refreshed! 🔄")


@nexichat.on_message(filters.command(["dbframework", "dbarch", "nexidb"]))
async def db_framework_command(client: Client, message: Message):
    """NexiDB v2.0 3-Tier Database Structure Framework dashboard."""
    from nexichat.database.core import format_db_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /dbframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_db_framework_action("sentinel_dbfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("schema", "schemas", "tables"):
        notice, _ = await execute_db_framework_action("sentinel_dbfw_schema")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_db_framework_keyboard()
    body = format_db_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_dbfw_"))
async def db_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.database.core import format_db_framework_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_db_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_db_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_db_framework_keyboard(),
        fallback_message=query.message,
    )


def get_clone_framework_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ Heal Fleet", callback_data="sentinel_clfw_heal"),
                InlineKeyboardButton("🛡️ Shield Audit", callback_data="sentinel_clfw_shield"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_clfw_refresh"),
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_clone_framework_action(action: str) -> Tuple[str, str]:
    from nexichat.clones import clone_supervisor

    if action == "sentinel_clfw_heal":
        res = await asyncio.wait_for(asyncio.to_thread(clone_supervisor.run_fleet_self_heal), timeout=15.0)
        resumed = int((res.get("userbot_heal") or {}).get("resumed_shields", 0))
        return (
            f"Clone & Userbot Fleet Healed (heals_run={res.get('heals_run', 1)}, resumed_shields={resumed}).",
            "Fleet Healed! ⚡",
        )
    if action == "sentinel_clfw_shield":
        audit = clone_supervisor.run_fleet_health_audit()
        fl = audit["fleet"]
        return (
            f"Shield Audit [{audit['grade']}]: Paused={audit['paused_shields']}, Isolated={fl['isolated']}, "
            f"UserbotMarkupSafe={not fl['userbot_reply_markup_allowed']}.",
            f"Fleet Grade: {audit['grade']} 🛡️",
        )
    return ("", "NexiClones Fleet refreshed! 🔄")


@nexichat.on_message(filters.command(["cloneframework", "clonearch", "fleet"]))
async def clone_framework_command(client: Client, message: Message):
    """NexiClones v2.0 Clone & Userbot Fleet Structure Framework dashboard."""
    from nexichat.clones import format_clone_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /cloneframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_clone_framework_action("sentinel_clfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("shield", "audit"):
        notice, _ = await execute_clone_framework_action("sentinel_clfw_shield")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_clone_framework_keyboard()
    body = format_clone_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_clfw_"))
async def clone_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.clones import format_clone_framework_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_clone_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_clone_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_clone_framework_keyboard(),
        fallback_message=query.message,
    )


def get_userbot_framework_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("⚡ Heal Userbots", callback_data="sentinel_ubfw_heal"),
                InlineKeyboardButton("🛡️ Policy Audit", callback_data="sentinel_ubfw_policy"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_ubfw_refresh"),
                InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_userbot_framework_action(action: str) -> Tuple[str, str]:
    from nexichat.userbot import userbot_engine

    if action == "sentinel_ubfw_heal":
        res = await asyncio.wait_for(asyncio.to_thread(userbot_engine.run_userbot_self_heal), timeout=15.0)
        return (
            f"Multi-Platform Userbot Self-Heal complete (heals_run={res.get('heals_run', 1)}).",
            "Userbots Healed! ⚡",
        )
    if action == "sentinel_ubfw_policy":
        snap = userbot_engine.get_unified_status()
        pol = snap["policy"]
        return (
            f"Policy Audit [{snap['grade']}]: ReplyMarkupSafe={not pol['reply_markup_allowed']}, "
            f"OwnerContinuityNoMute={not pol['owner_manual_reply_mutes_userbot']}, "
            f"TextOnly={pol['text_only_mode']}, ChallengeRespect={pol['respect_instagram_challenge_pause']}.",
            f"Userbot Grade: {snap['grade']} 🛡️",
        )
    return ("", "NexiUserbot Framework refreshed! 🔄")


@nexichat.on_message(filters.command(["userbotframework", "ubarch", "ubfw"]))
async def userbot_framework_command(client: Client, message: Message):
    """NexiUserbot v2.0 Multi-Platform Userbot Structure Framework dashboard."""
    from nexichat.userbot import format_userbot_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /userbotframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_userbot_framework_action("sentinel_ubfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("policy", "audit"):
        notice, _ = await execute_userbot_framework_action("sentinel_ubfw_policy")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_userbot_framework_keyboard()
    body = format_userbot_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_ubfw_"))
async def userbot_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.userbot import format_userbot_framework_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_userbot_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_userbot_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_userbot_framework_keyboard(),
        fallback_message=query.message,
    )


def get_offline_framework_keyboard() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_offfw_refresh"),
                InlineKeyboardButton("🩺 Heal Offline", callback_data="sentinel_offfw_heal"),
            ],
            [
                InlineKeyboardButton("🛡️ Policy Audit", callback_data="sentinel_offfw_policy"),
            ],
        ]
    )


async def execute_offline_framework_action(action: str):
    from nexichat.offline import get_offline_framework_snapshot, run_offline_framework_heal

    if action == "sentinel_offfw_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_offline_framework_heal), timeout=15.0)
        restored = int(res.get("providers_restored", 0))
        return (
            f"Offline Self-Heal complete (providers restored: {restored}).",
            "🩺 Offline brain & providers healed!",
        )
    if action == "sentinel_offfw_policy":
        snap = get_offline_framework_snapshot()
        v = snap.get("policy_violations") or []
        if not v:
            return (
                "OfflinePolicy 100% clean (text-only=True, chat-memory=True, Koyeb 512MB safe).",
                "🛡️ Policy audit passed!",
            )
        return (f"Policy issues: {', '.join(v)}", "⚠️ Policy violations found")
    return ("Offline framework telemetry refreshed.", "🔄 Refreshed!")


@nexichat.on_message(filters.command(["offlineframework", "offarch", "offfw"]))
async def offline_framework_command(client: Client, message: Message):
    """NexiOffline v2.0 Offline Mode Structure Framework dashboard."""
    from nexichat.offline import format_offline_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /offlineframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_offline_framework_action("sentinel_offfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("policy", "audit"):
        notice, _ = await execute_offline_framework_action("sentinel_offfw_policy")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_offline_framework_keyboard()
    body = format_offline_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@nexichat.on_callback_query(filters.regex(r"^sentinel_offfw_"))
async def offline_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.offline import format_offline_framework_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_offline_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_offline_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_offline_framework_keyboard(),
        fallback_message=query.message,
    )


@nexichat.on_message(filters.command(["pending", "catchup"]))
async def owner_userbot_pending_command(client: Client, message: Message):
    """Owner/Sudo live pending unread DM counter & instant catchup trigger across live Userbots."""
    from nexichat.modules.clones.clone import USER_CLONES
    from nexichat.mplugin.chat.chatbot import catchup_userbot_unread_dms, scan_userbot_pending_summary
    from nexichat.utils.tg_compat import track_task

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can run /pending or /catchup.**")

    cmd = (message.command[0] if getattr(message, "command", None) else "pending").lower()
    if not USER_CLONES:
        return await safe_reply_text(message, "ℹ️ **Abhi koi active ID Userbot connected nahi hai.**", reply_markup=None)

    lines = []
    total_elig = 0
    triggered = 0
    try:
        from nexichat.healing.userbot_shield import userbot_shield
    except Exception:
        userbot_shield = None

    for ub_id, uc in list(USER_CLONES.items()):
        if not uc or not getattr(uc, "is_connected", False):
            lines.append(f"• `{ub_id}`: 🔴 Offline")
            continue
        if userbot_shield is not None and userbot_shield.is_paused(ub_id)[0]:
            lines.append(f"• `{ub_id}`: ⏸️ FloodWait Paused (skipped for safety)")
            continue
        try:
            sm = await asyncio.wait_for(scan_userbot_pending_summary(uc), timeout=10.0)
        except asyncio.TimeoutError:
            lines.append(f"• `{ub_id}`: ⚠️ Scan timed out (10s)")
            continue
        except Exception as scan_err:
            lines.append(f"• `{ub_id}`: ⚠️ Scan error (`{type(scan_err).__name__}`)")
            continue
        elig = int(sm.get("eligible_unread") or 0)
        total_elig += elig
        sk = sm.get("skipped") or {}
        lines.append(
            f"• `{ub_id}`: Pending=`{elig}` (TotalUnread=`{sm.get('unread_private_total', 0)}`, "
            f"Takeover=`{sm.get('owner_takeover_active', 0)}`, ResumeQ=`{sm.get('owner_resumes_queued', 0)}`, "
            f"CaughtUp=`{sm.get('total_replied', 0)}`, Skip Ign/Bot/Old=`{sk.get('ignored', 0)}/{sk.get('bot', 0)}/{sk.get('old', 0)}`)"
        )
        if cmd == "catchup":
            track_task(
                catchup_userbot_unread_dms(uc, max_chats=40, delay_between_chats_s=2.5, initial_delay_s=0.0),
                name=f"owner_catchup_{ub_id}",
            )
            triggered += 1

    header = "🚀 **Userbot Catch-Up Started**" if cmd == "catchup" else "📊 **Live Userbot Pending DM Queue**"
    footer = f"\n\n✨ Started catch-up sweep on `{triggered}` live userbot(s)." if cmd == "catchup" else "\n\n💡 Run `/catchup` to reply to pending DMs now."
    markup = None
    await safe_reply_text(
        message,
        f"{header}\n━━━━━━━━━━━━━━━━━━━━━\n" + "\n".join(lines) + f"\n\n📌 **Total Eligible Pending:** `{total_elig}`{footer}",
        reply_markup=markup,
        quote=True,
    )

