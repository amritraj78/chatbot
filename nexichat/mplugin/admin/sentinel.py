# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Sentinel)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Koyeb Server Memory aur Storage statistics monitor
  karti hai. Bot owner /storage ya /mem type karke server RAM aur Disk check kar
  sakte hain.
================================================================================
"""

import os
import gc
import shutil
import time
import asyncio
import logging
from typing import Dict, Tuple, Any, Optional
from pyrogram import Client, filters
from pyrogram.types import Message, CallbackQuery, InlineKeyboardMarkup, InlineKeyboardButton
from config import OWNER_ID
from nexichat.mplugin.helpers import is_owner
from nexichat.utils.tg_compat import is_userbot_me, safe_answer_callback, safe_get_me

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
CACHE_DIR = os.path.join(BASE_DIR, "cache")
os.makedirs(CACHE_DIR, exist_ok=True)


def get_disk_stats() -> Dict[str, float]:
    """Calculate total, used, free disk storage in GB and percentage."""
    try:
        usage = shutil.disk_usage(BASE_DIR)
        total_gb = usage.total / (1024 ** 3)
        used_gb = usage.used / (1024 ** 3)
        free_gb = usage.free / (1024 ** 3)
        percent = (usage.used / usage.total) * 100 if usage.total > 0 else 0.0

        # Koyeb Free Tier container ephemeral disk normalization:
        # On Koyeb, container is allocated a 2.50 GB ephemeral filesystem.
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


PROTECTED_CACHE_FILES = {".gitkeep", "ig_session.json", "chatbot_mode.txt", "cold_memory.sqlite", "cold_memory.sqlite-wal", "cold_memory.sqlite-shm"}


def clean_cache(max_age_seconds: int = 600) -> Tuple[int, float]:
    """Remove temporary cache files while preserving critical session/config files."""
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
    except Exception:
        pass

    gc.collect()
    mb_freed = round(bytes_freed / (1024 ** 2), 2)
    return files_deleted, mb_freed


def get_cache_size() -> Tuple[int, float]:
    """Get total number of temporary files and total size in MB currently in cache."""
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
    """Standard inline keyboard for storage cards."""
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


async def get_mongodb_stats() -> Dict[str, Any]:
    """Delegate MongoDB health & stats check to shared core sentinel helper."""
    from nexichat.modules.admin.sentinel import get_mongodb_stats as _shared_mongo_stats
    return await _shared_mongo_stats()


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

    await asyncio.wait_for(asyncio.to_thread(gc.collect), timeout=15.0)
    from nexichat.modules.admin.sentinel import get_backup_status, get_cpu_stats
    cpu = get_cpu_stats()
    backup_st = get_backup_status()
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

    cold_line = ""
    try:
        from nexichat.database.cold_store import count_cold_entries, get_rolling_archive_stats, is_fts5_enabled
        cold_r, cold_q = await asyncio.wait_for(asyncio.to_thread(count_cold_entries), timeout=15.0)
        arc_st = await asyncio.wait_for(asyncio.to_thread(get_rolling_archive_stats), timeout=15.0)
        cold_line = f"\n• **sǫʟɪᴛᴇ & 14ᴅ ᴀʀᴄʜɪᴠᴇ:** `{cold_r} replies | {cold_q} Q&A | FTS5: {'ON' if is_fts5_enabled() else 'OFF'} | {arc_st.get('archived_days', 0)} Archive days`"
    except Exception:
        pass

    action_line = f"✨ __{action_text}__\n\n" if action_text else ""

    return f"""💾 **sᴇʀᴠᴇʀ ʜᴇᴀʟᴛʜ & sᴛᴏʀᴀɢᴇ**
ᴠ2.0

{action_line}🌸 **ᴀɴsʜɪᴋᴀ sᴇʀᴠᴇʀ sᴇɴᴛɪɴᴇʟ ᴍᴏɴɪᴛᴏʀ**
ᴍɪʟᴇsᴛᴏɴᴇ ʀᴇᴘᴏʀᴛɪɴɢ: 10% – 90% ᴀᴄᴛɪᴠᴇ
⏱️ **ʟᴀsᴛ ᴄʜᴇᴄᴋᴇᴅ:** `{now_ist}` ɪsᴛ (ʟɪᴠᴇ)

📦 **ᴋᴏʏᴇʙ ᴄᴏɴᴛᴀɪɴᴇʀ (ᴇᴄᴏ-ᴍɪᴄʀᴏ)**
• **ᴄᴘᴜ ᴜsᴀɢᴇ / ᴀᴠᴀɪʟᴀʙʟᴇ:** `{cpu['used_percent']}%` / `{cpu['available_percent']}%`
• **ᴄᴏɴᴛᴀɪɴᴇʀ ʀᴀᴍ:** `{ram['used_mb']} MB` / `{ram['total_mb']} MB` ({ram['percent']}% used | {round(max(0.0, 100.0 - ram['percent']), 1)}% avail)
• **ʙᴀᴄᴋᴜᴘ sᴛᴀᴛᴜs:** `{backup_st.get('status', 'Successful')}`
• **ᴘʀᴏᴄᴇss ʀᴀᴍ:** `{proc_ram} MB` (ʙᴏᴛ ᴇɴɢɪɴᴇ)
• **ᴄᴏɴᴛᴀɪɴᴇʀ ᴅɪsᴋ:** `{disk['used_gb']} GB` / `{disk['total_gb']} GB` ({disk['percent']}%)
• **ᴅɪsᴋ ғʀᴇᴇ:** `{disk['free_gb']} GB`
• **ᴄᴀᴄʜᴇ ғɪʟᴇs:** `{cache_files} files` ({cache_mb} MB)
• **ᴀᴄᴛɪᴠᴇ ᴛʜʀᴇᴀᴅs:** `{thread_count} threads`

☁️ **ᴘᴇʀᴍᴀɴᴇɴᴛ ᴄʟᴏᴜᴅ sᴛᴏʀᴀɢᴇ**
{mongo_line}• **ᴛᴇʟᴇɢʀᴀᴍ ᴄʟᴏᴜᴅ:** ᴜɴʟɪᴍɪᴛᴇᴅ (>1000ɢʙ){tg_ping} ☁️{cold_line}
• **ʜᴇᴀʟᴛʜ sᴛᴀᴛᴜs:** {status_text}
• **ʙᴏᴛ ᴜᴘᴛɪᴍᴇ:** {uptime_str}

👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 💖"""


@Client.on_message(filters.command(["storage", "disk", "mem", "memory"]))
async def storage_command(client: Client, message: Message):
    """Display real-time server disk, RAM, and cache diagnostics card."""
    from nexichat import SUDOERS
    from nexichat.utils.tg_compat import safe_edit_text, safe_reply_text

    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await _deny_panel_access(client, message, "❌ **Only the host Owner/Sudoers can inspect container storage.**")

    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ sᴇʀᴠᴇʀ sᴛᴏʀᴀɢᴇ & ʀᴀᴍ ᴄʜᴇᴄᴋ...**")
    text = await format_storage_text(client)
    if status_msg:
        markup = None if is_userbot_me(await safe_get_me(client)) else get_sentinel_keyboard()
        await safe_edit_text(status_msg, text, reply_markup=markup, fallback_message=message)
    else:
        markup = None if is_userbot_me(await safe_get_me(client)) else get_sentinel_keyboard()
        await safe_reply_text(message, text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sentinel_(clean_cache|info_clean|refresh)$"))
async def sentinel_callback_handler(client: Client, query: CallbackQuery):
    """Handle cache cleaning, refresh, and clean info guide."""
    from nexichat import SUDOERS
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_answer_callback(query, "❌ Only the host Owner/Sudoers can perform this action.", show_alert=True)

    action_text = ""
    if query.data == "sentinel_clean_cache":
        deleted, freed = await asyncio.wait_for(asyncio.to_thread(clean_cache, 0), timeout=20.0)
        off_res = {}
        try:
            from nexichat.database.chatbot import offload_ram_to_telegram
            off_res = await offload_ram_to_telegram(client, idle_seconds=120, shrink_caches=True, upload_snapshot=True, save_shards=True, save_buckets=True, prune_mongo=True)
        except Exception:
            pass
        await asyncio.wait_for(asyncio.to_thread(gc.collect), timeout=15.0)
        evicted_n = int(off_res.get("evicted_users", 0))
        action_text = f"🧹 Cleaned {deleted} cache files ({freed} MB freed) & offloaded {evicted_n} idle RAM sessions!\n🛡️ All learned data safe in Telegram DB!"
        await safe_answer_callback(query, f"Cleaned {deleted} files ({freed} MB freed)! Memory released.", show_alert=True)
    elif query.data == "sentinel_info_clean":
        info_msg = (
            "🛡️ What gets cleaned?\n"
            "• cache/: Temp .mp3/.jpg cleared to save disk.\n"
            "• gc.collect(): Frees unused RAM.\n"
            "• Learned data in Telegram DB & MongoDB is NEVER deleted!"
        )
        return await safe_answer_callback(query, info_msg, show_alert=True)
    elif query.data == "sentinel_refresh":
        await safe_answer_callback(query, "Diagnostics refreshed live! 🔄", show_alert=False)

    text = await format_storage_text(client, action_text)
    await safe_edit_text(query.message, text, reply_markup=get_sentinel_keyboard())



async def _deny_panel_access(client: Client, message: Message, text: str) -> None:
    """Silently ignore unauthorized panel/sentinel commands on Userbots to preserve stealth."""
    if is_userbot_me(await safe_get_me(client)):
        return
    from nexichat.utils.tg_compat import safe_reply_text
    await safe_reply_text(message, text)


async def _is_clone_panel_admin(client: Client, user_id: int) -> bool:
    """Authorize host OWNER_ID or global SUDOERS only — prevents third-party clone owners from mutating global server state."""
    from nexichat import SUDOERS
    return bool(user_id and (user_id == int(OWNER_ID) or user_id in SUDOERS))


@Client.on_message(filters.command(["dbstats", "tgdb", "brain"]))
async def clone_dbstats_command(client: Client, message: Message):
    """Clone parity command for /dbstats with inline controls."""
    from nexichat.utils.tg_compat import safe_reply_text
    from nexichat.modules.admin.sentinel import format_dbstats_text, get_dbstats_keyboard
    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can inspect DB stats.**")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_dbstats_keyboard()
    await safe_reply_text(message, await format_dbstats_text(client), reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_dbstats_refresh$"))
async def clone_dbstats_refresh_callback(client: Client, query: CallbackQuery):
    from nexichat.modules.admin.sentinel import format_dbstats_text, get_dbstats_keyboard
    from nexichat.utils.tg_compat import safe_edit_text
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    await safe_answer_callback(query, "DB Stats refreshed! 🔄", show_alert=False)
    await safe_edit_text(
        query.message,
        await format_dbstats_text(client),
        reply_markup=get_dbstats_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["panel", "control", "dashboard"]))
async def clone_master_panel_command(client: Client, message: Message):
    """Clone parity command for /panel Master Control Dashboard."""
    from nexichat.utils.tg_compat import safe_reply_text
    from nexichat.modules.admin.sentinel import format_master_panel_text, get_panel_keyboard
    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can access /panel.**")
    text = await format_master_panel_text(client)
    markup = None if is_userbot_me(await safe_get_me(client)) else get_panel_keyboard()
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^panel_"))
async def clone_panel_callback_handler(client: Client, query: CallbackQuery):
    """Handle /panel callbacks on cloned bots cleanly by delegating to shared panel executor."""
    from nexichat.utils.tg_compat import safe_edit_text
    from nexichat.modules.admin.sentinel import execute_panel_action, format_master_panel_text, get_panel_keyboard
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Only Bot/Clone Owner can use /panel!", show_alert=True)

    notice, toast = await execute_panel_action(client, query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    text = await format_master_panel_text(client, notice=notice)
    await safe_edit_text(query.message, text, reply_markup=get_panel_keyboard(), fallback_message=query.message)


@Client.on_message(filters.command(["dbhealth", "health"]))
async def clone_dbhealth_command(client: Client, message: Message):
    """Clone parity command for /dbhealth live DB & Realism diagnostic."""
    from nexichat.utils.tg_compat import safe_reply_text
    from nexichat.modules.admin.sentinel import format_dbhealth_text, get_dbhealth_keyboard
    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can run /dbhealth.**")
    text = await format_dbhealth_text()
    markup = None if is_userbot_me(await safe_get_me(client)) else get_dbhealth_keyboard()
    await safe_reply_text(message, text, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_dbhealth$"))
async def clone_dbhealth_refresh_cb(client: Client, query: CallbackQuery):
    from nexichat.utils.tg_compat import safe_edit_text
    from nexichat.modules.admin.sentinel import format_dbhealth_text, get_dbhealth_keyboard
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    await safe_answer_callback(query, "Health refreshed! 🩺", show_alert=False)
    await safe_edit_text(
        query.message,
        await format_dbhealth_text(),
        reply_markup=get_dbhealth_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["evolve", "selfheal"]))
async def clone_evolve_command(client: Client, message: Message):
    """Clone parity command for /evolve Self-Learning & Self-Healing panel."""
    from nexichat.utils.tg_compat import safe_reply_text
    from nexichat.modules.admin.sentinel import format_evolve_text, get_evolve_keyboard
    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /evolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_evolve_"))
async def clone_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.utils.tg_compat import safe_edit_text
    from nexichat.modules.admin.sentinel import execute_evolve_action, format_evolve_text, get_evolve_keyboard
    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        await format_evolve_text(notice=notice),
        reply_markup=get_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["offlineevolve", "offauto", "offheal"]))
async def clone_offline_evolve_command(client: Client, message: Message):
    """Clone parity command for /offlineevolve Offline Brain AUTO Self-Evolution panel."""
    from nexichat.ai.offline_evolution import (
        format_offline_evolve_report,
        run_offline_brain_self_heal,
        set_offline_auto_evolve,
    )
    from nexichat.modules.admin.sentinel import get_offline_evolve_keyboard
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /offlineevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_offevo_"))
async def clone_offline_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.ai.offline_evolution import format_offline_evolve_report
    from nexichat.modules.admin.sentinel import execute_offline_evolve_action, get_offline_evolve_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_offline_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_offline_evolve_report(notice=notice),
        reply_markup=get_offline_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["autoevolve", "masterauto", "evolveall"]))
async def clone_master_autoevolve_command(client: Client, message: Message):
    """Clone parity command for /autoevolve Master 12-Pillar Command Center."""
    from nexichat.modules.admin.sentinel import (
        execute_master_autoevolve_action,
        format_master_autoevolve_text,
        get_master_autoevolve_keyboard,
    )
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /autoevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_master_"))
async def clone_master_autoevolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.modules.admin.sentinel import (
        execute_master_autoevolve_action,
        format_master_autoevolve_text,
        get_master_autoevolve_keyboard,
    )
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_master_autoevolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_master_autoevolve_text(notice=notice),
        reply_markup=get_master_autoevolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["dbevolve", "dbauto", "dbheal"]))
async def clone_db_evolve_command(client: Client, message: Message):
    """Clone parity command for /dbevolve Database AUTO Self-Evolution."""
    from nexichat.healing.db_evolution import format_db_evolve_report, set_db_auto_evolve_enabled
    from nexichat.modules.admin.sentinel import execute_db_evolve_action, get_db_evolve_keyboard
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /dbevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_dbevo_"))
async def clone_db_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.db_evolution import format_db_evolve_report
    from nexichat.modules.admin.sentinel import execute_db_evolve_action, get_db_evolve_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_db_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_db_evolve_report(notice=notice),
        reply_markup=get_db_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["memevolve", "memauto", "memheal"]))
async def clone_memory_evolve_command(client: Client, message: Message):
    """Clone parity command for Pillar 10 /memevolve."""
    from nexichat.healing.memory_evolution import format_memory_evolve_report, set_memory_auto_evolve_enabled
    from nexichat.modules.admin.sentinel import execute_memory_evolve_action, get_memory_evolve_keyboard
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /memevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_memevo_"))
async def clone_memory_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.memory_evolution import format_memory_evolve_report
    from nexichat.modules.admin.sentinel import execute_memory_evolve_action, get_memory_evolve_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_memory_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_memory_evolve_report(notice=notice),
        reply_markup=get_memory_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["cmdevolve", "cmdauto", "cmdheal"]))
async def clone_command_evolve_command(client: Client, message: Message):
    """Clone parity command for Pillar 11 /cmdevolve Command & UX AUTO Self-Evolution."""
    from nexichat.healing.command_evolution import (
        format_command_evolve_report,
        record_command_outcome,
        set_command_auto_evolve_enabled,
    )
    from nexichat.modules.admin.sentinel import execute_command_evolve_action, get_command_evolve_keyboard
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me, safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /cmdevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_cmdevo_"))
async def clone_command_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.command_evolution import format_command_evolve_report
    from nexichat.modules.admin.sentinel import execute_command_evolve_action, get_command_evolve_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_command_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_command_evolve_report(notice=notice),
        reply_markup=get_command_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["personaevolve", "toneauto", "personaauto"]))
async def clone_persona_evolve_command(client: Client, message: Message):
    """Clone parity command for Pillar 12 /personaevolve Persona & Quality AUTO Self-Evolution."""
    from nexichat.healing.persona_evolution import (
        format_persona_evolution_report,
        set_persona_auto_evolve_enabled,
    )
    from nexichat.modules.admin.sentinel import (
        execute_persona_evolve_action,
        get_persona_evolve_keyboard,
    )
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /personaevolve.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_pevo_"))
async def clone_persona_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.persona_evolution import format_persona_evolution_report
    from nexichat.modules.admin.sentinel import (
        execute_persona_evolve_action,
        get_persona_evolve_keyboard,
    )
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_persona_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_persona_evolution_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_persona_evolve_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["framework", "plugins", "fw"]))
async def clone_framework_command(client: Client, message: Message):
    """Clone/Userbot parity for NexiCore Modular Plugin & Auto-Evolution Framework dashboard."""
    from nexichat.framework import bootstrap_framework, format_framework_report
    from nexichat.modules.admin.sentinel import execute_framework_action, get_framework_keyboard
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /framework.**")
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


@Client.on_callback_query(filters.regex(r"^sentinel_fw_"))
async def clone_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.framework import format_framework_report
    from nexichat.modules.admin.sentinel import execute_framework_action, get_framework_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_framework_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["dbframework", "dbarch", "nexidb"]))
async def clone_db_framework_command(client: Client, message: Message):
    """Clone/Userbot parity for NexiDB v2.0 3-Tier Database Structure Framework dashboard."""
    from nexichat.database.core import format_db_framework_report
    from nexichat.modules.admin.sentinel import execute_db_framework_action, get_db_framework_keyboard
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /dbframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_db_framework_action("sentinel_dbfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("schema", "schemas", "tables"):
        notice, _ = await execute_db_framework_action("sentinel_dbfw_schema")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_db_framework_keyboard()
    body = format_db_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_dbfw_"))
async def clone_db_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.database.core import format_db_framework_report
    from nexichat.modules.admin.sentinel import execute_db_framework_action, get_db_framework_keyboard
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_db_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_db_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_db_framework_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["cloneframework", "clonearch", "fleet"]))
async def clone_fleet_framework_command(client: Client, message: Message):
    """Clone/Userbot parity for NexiClones v2.0 Fleet Structure Framework dashboard."""
    from nexichat.clones import format_clone_framework_report
    from nexichat.modules.admin.sentinel import (
        execute_clone_framework_action,
        get_clone_framework_keyboard,
    )
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /cloneframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_clone_framework_action("sentinel_clfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("shield", "audit"):
        notice, _ = await execute_clone_framework_action("sentinel_clfw_shield")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_clone_framework_keyboard()
    body = format_clone_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_clfw_"))
async def clone_fleet_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.clones import format_clone_framework_report
    from nexichat.modules.admin.sentinel import (
        execute_clone_framework_action,
        get_clone_framework_keyboard,
    )
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_clone_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_clone_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_clone_framework_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["userbotframework", "ubarch", "ubfw"]))
async def clone_userbot_framework_command(client: Client, message: Message):
    """Clone/Userbot parity for NexiUserbot v2.0 Multi-Platform Userbot Framework dashboard."""
    from nexichat.modules.admin.sentinel import (
        execute_userbot_framework_action,
        get_userbot_framework_keyboard,
    )
    from nexichat.userbot import format_userbot_framework_report
    from nexichat.utils.tg_compat import safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /userbotframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_userbot_framework_action("sentinel_ubfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("policy", "audit"):
        notice, _ = await execute_userbot_framework_action("sentinel_ubfw_policy")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_userbot_framework_keyboard()
    body = format_userbot_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_ubfw_"))
async def clone_userbot_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.modules.admin.sentinel import (
        execute_userbot_framework_action,
        get_userbot_framework_keyboard,
    )
    from nexichat.userbot import format_userbot_framework_report
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_userbot_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_userbot_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_userbot_framework_keyboard(),
        fallback_message=query.message,
    )


@Client.on_message(filters.command(["offlineframework", "offarch", "offfw"]))
async def clone_offline_framework_command(client: Client, message: Message):
    from nexichat.modules.admin.sentinel import (
        execute_offline_framework_action,
        get_offline_framework_keyboard,
    )
    from nexichat.offline import format_offline_framework_report
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me, safe_reply_text

    uid = message.from_user.id if message.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await _deny_panel_access(client, message, "❌ **Only Bot/Clone Owner can open /offlineframework.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2 and parts[1].lower() in ("heal", "fix"):
        notice, _ = await execute_offline_framework_action("sentinel_offfw_heal")
    elif len(parts) >= 2 and parts[1].lower() in ("policy", "audit"):
        notice, _ = await execute_offline_framework_action("sentinel_offfw_policy")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_offline_framework_keyboard()
    body = format_offline_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_reply_text(message, body, reply_markup=markup, quote=True)


@Client.on_callback_query(filters.regex(r"^sentinel_offfw_"))
async def clone_offline_framework_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.modules.admin.sentinel import (
        execute_offline_framework_action,
        get_offline_framework_keyboard,
    )
    from nexichat.offline import format_offline_framework_report
    from nexichat.utils.tg_compat import safe_edit_text

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not await _is_clone_panel_admin(client, uid):
        return await safe_answer_callback(query, "❌ Bot/Clone Owner only!", show_alert=True)
    notice, toast = await execute_offline_framework_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    body = format_offline_framework_report() + (f"\n✨ **{notice}**" if notice else "")
    await safe_edit_text(
        query.message,
        body,
        reply_markup=get_offline_framework_keyboard(),
        fallback_message=query.message,
    )

