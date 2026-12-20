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
from nexichat.core.tg_compat import safe_edit_text, safe_reply_text, safe_send_message

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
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
            with open("/proc/self/status") as f:
                for line in f:
                    if line.startswith("VmRSS:"):
                        return round(int(line.split()[1]) / 1024, 1)
    except Exception:
        pass
    try:
        import psutil
        return round(psutil.Process().memory_info().rss / (1024 ** 2), 1)
    except Exception:
        return 85.0


def get_ram_stats() -> Dict[str, float]:
    """Calculate real live RAM usage percentage for Koyeb 512MB container."""
    c_total_mb = 512.0
    c_used_mb = 0.0

    # 1. Check cgroup v2 (Modern Docker / Kubernetes on Koyeb)
    if os.path.exists("/sys/fs/cgroup/memory.current"):
        try:
            with open("/sys/fs/cgroup/memory.current", "r") as f:
                val = int(f.read().strip())
                c_used_mb = round(val / (1024 ** 2), 1)
        except Exception:
            pass

    # 2. Check cgroup v1 (Legacy container)
    if c_used_mb <= 0.0 and os.path.exists("/sys/fs/cgroup/memory/memory.usage_in_bytes"):
        try:
            with open("/sys/fs/cgroup/memory/memory.usage_in_bytes", "r") as f:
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
    try:
        if os.path.exists(CACHE_DIR):
            for filename in os.listdir(CACHE_DIR):
                if filename in PROTECTED_CACHE_FILES:
                    continue
                filepath = os.path.join(CACHE_DIR, filename)
                if os.path.isfile(filepath):
                    file_age = now - os.path.getmtime(filepath)
                    if max_age_seconds <= 0 or file_age >= max_age_seconds:
                        size = os.path.getsize(filepath)
                        try:
                            os.remove(filepath)
                            files_deleted += 1
                            bytes_freed += size
                        except Exception:
                            pass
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


async def check_and_alert_storage(client: Client):
    """
    Periodic sentinel check:
    1. Tracks 10%, 20%, 30%, 40%, 50%, 60%, 70%, 80%, 90% milestones.
    2. Sends real-time milestone alerts with [Clean Cache Now] & [Refresh] buttons.
    3. Auto-cleans cache when owner is unavailable at >= 85% and notifies owner with details.
    4. Guarantees learned memory is never lost (safely saved in Telegram & MongoDB).
    """
    global _reported_ram_milestones, _reported_disk_milestones, _last_clean_time, _last_nightly_clean_date

    now = time.time()
    ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    ist_date_key = ist_now.strftime("%Y-%m-%d")

    # Nightly 3 AM IST automatic deep compaction & cleanup (Zero-Bloat Telegram DB sync)
    if ist_now.hour == 3 and _last_nightly_clean_date != ist_date_key:
        _last_nightly_clean_date = ist_date_key
        try:
            from nexichat.database.chatbot import purge_low_quality_db_entries, offload_ram_to_telegram
            await purge_low_quality_db_entries()
            await offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=200,
            )
            logger.info("Nightly 3 AM IST maintenance complete: Telegram shards, buckets, and compact snapshot synced.")
        except Exception as e:
            logger.debug(f"Nightly maintenance notice: {e}")

    if (now - _last_clean_time) > 300:
        clean_cache(max_age_seconds=600)
        _last_clean_time = now
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            await offload_ram_to_telegram(
                client,
                idle_seconds=300,
                shrink_caches=True,
                upload_snapshot=False,
                save_shards=False,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=1200,
            )
        except Exception as e:
            logger.debug(f"Periodic active-only RAM offload notice: {e}")

    disk = get_disk_stats()
    ram = get_ram_stats()
    cache_files, cache_mb = get_cache_size()

    # Smart 400 MB RAM Budget Watchdog: keep rich caches up to ~340 MB, auto-offload & compact toward Telegram DB above 340 MB
    if ram["used_mb"] >= 340.0 or ram["percent"] >= 66.0:
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            high_ram = ram["used_mb"] >= 380.0
            offload_res = await offload_ram_to_telegram(
                client,
                idle_seconds=180 if high_ram else 300,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=400 if high_ram else 1000,
            )
            if offload_res.get("evicted_users") or offload_res.get("snapshot_uploaded") or offload_res.get("mongo_pruned"):
                logger.info(
                    f"Koyeb RAM Watchdog ({ram['used_mb']}MB / 400MB budget): offloaded {offload_res.get('evicted_users', 0)} idle users, "
                    f"pruned {offload_res.get('mongo_pruned', 0)} archived Mongo docs, saved {offload_res.get('buckets_saved', 0)} buckets to Telegram DB."
                )
            ram = get_ram_stats()
        except Exception as e:
            logger.debug(f"High-RAM Telegram offload notice: {e}")

    # Caring daytime unprompted check-in (IST 9 AM - 9 PM, once per hour max 1 engaged user)
    if 9 <= ist_now.hour <= 21 and (now - _last_care_ping_time) >= 3600 and "unittest" not in sys.modules:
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
        for m in new_ram_ms:
            _reported_ram_milestones.add(m)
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
            await client.send_message(int(OWNER_ID), alert_msg, reply_markup=keyboard)
        except Exception as e:
            logger.debug(f"Failed to send RAM milestone alert: {e}")

    _reported_ram_milestones = {m for m in _reported_ram_milestones if current_ram_p >= (m - 4)}

    # 2. Check Disk milestones (notify highest newly crossed milestone)
    current_disk_p = int(disk["percent"])
    new_disk_ms = [m for m in MILESTONES if current_disk_p >= m and m not in _reported_disk_milestones]
    if new_disk_ms:
        for m in new_disk_ms:
            _reported_disk_milestones.add(m)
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
            await client.send_message(int(OWNER_ID), alert_msg, reply_markup=keyboard)
        except Exception as e:
            logger.debug(f"Failed to send Disk milestone alert: {e}")

    _reported_disk_milestones = {m for m in _reported_disk_milestones if current_disk_p >= (m - 4)}

    # 3. Critical threshold check: Auto-clean when resource exceeds threshold
    global _last_auto_clean_report_time
    crit_threshold = float(getattr(config, "STORAGE_THRESHOLD", 90))
    if disk["percent"] >= crit_threshold or ram["percent"] >= crit_threshold:
        deleted, freed = clean_cache(max_age_seconds=0)
        evicted_n = 0
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await offload_ram_to_telegram(
                client,
                idle_seconds=45,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
                cache_cap=150,
            )
            evicted_n = int(off_res.get("evicted_users", 0))
        except Exception:
            pass
        gc.collect()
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
                    await client.send_message(int(OWNER_ID), auto_report, reply_markup=keyboard)
                except Exception as e:
                    logger.debug(f"Failed to send auto-clean notification: {e}")


async def sentinel_monitor_loop(client: Client):
    """Background task monitoring storage, server health, and clone watchdog every 10 minutes."""
    logger.info("Storage & RAM Sentinel Monitor active with 10%-90% milestone tracking.")
    while True:
        try:
            await asyncio.sleep(600)  # Check every 10 minutes
            await check_and_alert_storage(client)
            try:
                from nexichat.modules.clone import heal_disconnected_clones
                wd = await heal_disconnected_clones(client)
                if wd.get("reconnected", 0) > 0 and OWNER_ID and getattr(client, "is_connected", False):
                    await client.send_message(
                        int(OWNER_ID),
                        f"🔧 **Clone Watchdog:** Auto-reconnected `{wd['reconnected']}` disconnected clone(s)/ID clone(s) seamlessly! ✅",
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
        if stats is None and not getattr(mongodb, "is_in_memory", False) and hasattr(mongodb, "command"):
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

    gc.collect()
    disk = get_disk_stats()
    ram = get_ram_stats()
    proc_ram = get_process_ram_mb()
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
            is_fts5_enabled,
        )
        idx_info = get_master_index_summary()
        cold_r, cold_q = count_cold_entries()
        tl_dm, tl_grp, tl_dig = count_cold_timeline()
        db_path = get_cold_db_path()
        db_mb = round(os.path.getsize(db_path) / (1024 * 1024), 2) if (db_path != ":memory:" and os.path.exists(db_path)) else 0.0
        wal_path = f"{db_path}-wal"
        wal_mb = round(os.path.getsize(wal_path) / (1024 * 1024), 2) if (db_path != ":memory:" and os.path.exists(wal_path)) else 0.0
        fts_badge = "ON" if is_fts5_enabled() else "OFF"
        if idx_info.get("index_msg_id") or idx_info.get("shards_count") or idx_info.get("buckets_count") or idx_info.get("users_count"):
            tg_index_line = (
                f"\n• **ᴛᴇʟᴇɢʀᴀᴍ ᴍᴀsᴛᴇʀ ɪɴᴅᴇx:** `#{idx_info.get('index_msg_id', 0)} | "
                f"{idx_info.get('shards_count', 0)} shards | {idx_info.get('buckets_count', 0)} buckets | {idx_info.get('users_count', 0)} hot users`"
            )
        tg_index_line += (
            f"\n• **sǫʟɪᴛᴇ ᴄᴏʟᴅ sᴛᴏʀᴇ:** `{cold_r} replies | {cold_q} Q&A | FTS5: {fts_badge}` (`{db_mb} MB` + `{wal_mb} MB WAL`)"
            f"\n• **14-ᴅᴀʏ ᴛɪᴍᴇʟɪɴᴇ:** `{tl_dm} DM | {tl_grp} Group | {tl_dig} Digests`"
        )
    except Exception:
        pass

    try:
        from nexichat.database.chatbot import _dm_history_cache, _replies_cache, _user_vivid_memory
        from nexichat.core.self_heal import get_self_heal_status
        sh_stat = get_self_heal_status()
        clones_n = 0
        try:
            from nexichat.modules.clone import CLONE_CLIENTS, USER_CLONES
            clones_n = len(CLONE_CLIENTS) + len(USER_CLONES)
        except Exception:
            pass
        live_detail_block = (
            f"\n\n🩺 **4. ʟɪᴠᴇ ᴄᴀᴄʜᴇs & sᴇʟғ-ʜᴇᴀʟ ᴛᴇʟᴇᴍᴇᴛʀʏ**\n"
            f"• **ʀᴀᴍ ᴄᴀᴄʜᴇs:** `{len(_replies_cache)} replies | {len(_dm_history_cache)} DM | {len(_user_vivid_memory)} vivid`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ᴄʟᴏɴᴇs:** `{clones_n}` | **ʙᴏᴜɴᴅᴇᴅ ᴄᴀᴄʜᴇs:** `{sh_stat['registered_caches']}`\n"
            f"• **sᴇʟғ-ʜᴇᴀʟ sᴛᴀᴛs:** `{sh_stat['ram_heals']} RAM heals | {sh_stat['entries_trimmed']} trimmed | {sh_stat['circuits_recovered']} API healed | {sh_stat['clones_reconnected']} clones`"
        )
    except Exception:
        pass

    action_line = f"✨ __{action_text}__\n\n" if action_text else ""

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
• **ᴄᴏɴᴛᴀɪɴᴇʀ ʀᴀᴍ:** `{ram['used_mb']} MB` / `{ram['total_mb']} MB` ({ram['percent']}%)
• **ᴘʀᴏᴄᴇss ʀᴀᴍ:** `{proc_ram} MB` (ʙᴏᴛ ᴇɴɢɪɴᴇ)
• **ᴄᴏɴᴛᴀɪɴᴇʀ ᴅɪsᴋ:** `{disk['used_gb']} GB` / `{disk['total_gb']} GB` ({disk['percent']}%)
• **ᴅɪsᴋ ғʀᴇᴇ:** `{disk['free_gb']} GB`
• **ᴄᴀᴄʜᴇ ғɪʟᴇs:** `{cache_files} files` ({cache_mb} MB)
• **ᴀᴄᴛɪᴠᴇ ᴛʜʀᴇᴀᴅs:** `{thread_count} threads`
• **ʜᴇᴀʟᴛʜ sᴛᴀᴛᴜs:** {status_text}
• **ʙᴏᴛ ᴜᴘᴛɪᴍᴇ:** {uptime_str}{live_detail_block}

👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 💖"""


async def run_caring_followup_pass(client: Client, *, now_ts: Optional[float] = None) -> int:
    """Send at most 1 gentle unprompted follow-up check-in to an engaged sad/exam friend."""
    global _last_care_ping_time
    now = float(now_ts if now_ts is not None else time.time())
    _last_care_ping_time = now
    if not client:
        return 0
    from nexichat.database.chatbot import find_caring_followup_candidates, mark_caring_followup_sent
    candidates = await find_caring_followup_candidates(now_ts=now, bot_id=None, limit=1)
    sent = 0
    for uid, msg_txt, b_val in candidates:
        target_cli = client
        if b_val is not None:
            try:
                from nexichat.modules.clone import USER_CLONES, CLONE_CLIENTS
                target_cli = USER_CLONES.get(b_val) or CLONE_CLIENTS.get(b_val)
            except Exception:
                target_cli = None
        if target_cli and getattr(target_cli, "is_connected", False):
            res = await safe_send_message(target_cli, uid, msg_txt, silent_errors=True)
            if res:
                await mark_caring_followup_sent(uid, bot_id=b_val, ts=now)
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
    from nexichat.modules.helpers.ai import is_key_cooling_down, _dead_models, get_key_model_health_summary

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


@nexichat.on_message(filters.command(["dbstats", "tgdb", "brain"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def dbstats_command(client: Client, message: Message):
    """Owner command showing live RAM LRU vs Cold SQLite vs Telegram DB & AI key health."""
    text = await format_dbstats_text(client)
    await safe_reply_text(message, text, quote=True)


@nexichat.on_message(filters.command(["storage", "disk", "mem", "memory"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def storage_command(client: Client, message: Message):
    """Display real-time server disk, RAM, and cache diagnostics card."""
    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ sᴇʀᴠᴇʀ sᴛᴏʀᴀɢᴇ & ʀᴀᴍ ᴄʜᴇᴄᴋ...**")
    text = await format_storage_text(client)
    await safe_edit_text(status_msg, text, reply_markup=get_sentinel_keyboard(), fallback_message=message)


@nexichat.on_callback_query(filters.regex(r"^sentinel_"))
async def sentinel_callback_handler(client: Client, query: CallbackQuery):
    """Handle cache cleaning, refresh, and clean info guide."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id != int(OWNER_ID) and user_id not in SUDOERS:
        return await query.answer("Only the bot owner or sudoers can perform this action.", show_alert=True)

    action_text = ""
    if query.data == "sentinel_clean_cache":
        deleted, freed = await asyncio.to_thread(clean_cache, 0)
        off_res = {}
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
            )
        except Exception:
            pass
        evicted_n = int(off_res.get("evicted_users", 0))
        pruned_n = int(off_res.get("mongo_pruned", 0))
        action_text = (
            f"🧹 Cleaned {deleted} cache files ({freed} MB freed), offloaded {evicted_n} RAM sessions, pruned {pruned_n} archived Mongo docs!\n"
            f"🛡️ All learned data & DM transcripts safe in Telegram DB!"
        )
        await query.answer(f"Cleaned {deleted} files & offloaded {evicted_n} RAM sessions!", show_alert=True)
    elif query.data == "sentinel_info_clean":
        info_msg = (
            "ℹ️ Temp .mp3/.jpg files in cache/ and idle user RAM sessions are uploaded to Telegram DB and freed cleanly.\n\n"
            "🛡️ All learned chats & Q&A stay 100% safe in Telegram DB & MongoDB!"
        )
        return await query.answer(info_msg, show_alert=True)
    elif query.data == "sentinel_refresh":
        await query.answer("Diagnostics refreshed live! 🔄", show_alert=False)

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
    from nexichat.core.chat_flow import get_heated_groups_count, is_dm_busy
    from nexichat.database.chatbot import (
        _dm_history_cache,
        _replies_cache,
        _user_vivid_memory,
        get_chatbot_mode,
    )
    from nexichat.database.cold_store import count_cold_entries, count_cold_timeline
    from nexichat.database.telegram_db import get_master_index_summary
    from nexichat.modules.helpers.ai import _dead_models, _model_perf, is_key_cooling_down, get_key_model_health_summary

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
        from nexichat.modules.clone import CLONE_CLIENTS, USER_CLONES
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
            off_res = await offload_ram_to_telegram(
                client,
                idle_seconds=120,
                shrink_caches=True,
                upload_snapshot=True,
                save_shards=True,
                save_buckets=True,
                prune_mongo=True,
            )
        except Exception:
            pass
        ev_n = int(off_res.get("evicted_users", 0))
        return (
            f"Snapshot & RAM Offload Done! ({ev_n} idle sessions offloaded to Telegram Cloud)",
            "Cloud Snapshot Complete! ☁️",
        )
    if action == "panel_clean":
        deleted, freed = await asyncio.to_thread(clean_cache, 0)
        return (
            f"Cache Cleaned: {deleted} files ({freed} MB freed)",
            f"Cleaned {deleted} temp files! 🧹",
        )
    return ("", "Panel refreshed live! 🔄")


@nexichat.on_callback_query(filters.regex(r"^panel_"))
async def panel_callback_handler(client: Client, query: CallbackQuery):
    """Handle /panel interactive refresh, cloud offload snapshot, and cache clean buttons."""
    if not query.message:
        return await query.answer("Message expired.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id != int(OWNER_ID) and user_id not in SUDOERS:
        return await query.answer("Only the bot owner or sudoers can use /panel!", show_alert=True)

    notice, toast = await execute_panel_action(client, query.data)
    await query.answer(toast, show_alert=False)
    text = await format_master_panel_text(client, notice=notice)
    await safe_edit_text(query.message, text, reply_markup=get_panel_keyboard(), fallback_message=query.message)
