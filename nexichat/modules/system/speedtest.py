import threading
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
  Ye file Koyeb ya VPS server ki internet connection speed (download speed,
  upload speed, latency) measure karti hai using Ookla speedtest engine.

Kaise kaam karta hai?
  1. User /speedtest ya /spt command bhejta hai.
  2. Background asyncio executor thread me speedtest run hota hai (taki bot freeze na ho).
  3. Server ping, ISP, location aur download/upload result image ke sath reply karta hai.
================================================================================
"""

import asyncio
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.utils.tg_compat import escape_code, redact_secrets, escape_md, is_userbot_me, safe_edit_text, safe_get_me, safe_reply_text

from nexichat.utils.cache_utils import LoopLockRegistry
_speedtest_locks = LoopLockRegistry()

server_result_template = (
    "✯ **sᴩᴇᴇᴅᴛᴇsᴛ ʀᴇsᴜʟᴛs** ✯\n\n"
    "**ᴄʟɪᴇɴᴛ:**\n"
    "» ɪsᴩ: {isp}\n"
    "» ᴄᴏᴜɴᴛʀʏ: {country}\n\n"
    "**sᴇʀᴠᴇʀ:**\n"
    "» ɴᴀᴍᴇ: {server_name}\n"
    "» ᴄᴏᴜɴᴛʀʏ: {server_country}, {server_cc}\n"
    "» sᴩᴏɴsᴏʀ: {sponsor}\n"
    "» ʟᴀᴛᴇɴᴄʏ: {latency} ms\n"
    "» ᴩɪɴɢ: {ping} ms\n\n"
    "**sᴘᴇᴇᴅ:**\n"
    "» ᴅᴏᴡɴʟᴏᴀᴅ: `{download_mbps}` Mbps\n"
    "» ᴜᴘʟᴏᴀᴅ: `{upload_mbps}` Mbps"
)


_SPEEDTEST_RUNNING_LOCK = threading.Lock()
_SPEEDTEST_RUNNING = False


def try_acquire_speedtest_guard() -> bool:
    """Process-wide single-flight speedtest guard shared across main + mplugin (N2-20)."""
    global _SPEEDTEST_RUNNING
    with _SPEEDTEST_RUNNING_LOCK:
        if _SPEEDTEST_RUNNING:
            return False
        _SPEEDTEST_RUNNING = True
        return True


def release_speedtest_guard() -> None:
    global _SPEEDTEST_RUNNING
    with _SPEEDTEST_RUNNING_LOCK:
        _SPEEDTEST_RUNNING = False


def _run_speedtest_tracked():
    try:
        return run_speedtest()
    finally:
        release_speedtest_guard()


def run_speedtest():
    try:
        import speedtest
    except ImportError as exc:
        raise RuntimeError("`speedtest-cli` package installed nahi hai (`pip install speedtest-cli`).") from exc
    test = speedtest.Speedtest(secure=True, timeout=8)
    test.get_best_server()
    test.download()
    test.upload()
    results = test.results.dict()
    share_link = None
    try:
        share_link = test.results.share()
    except Exception:
        share_link = None
    results["share"] = share_link
    return results


@nexichat.on_message(filters.command(["speedtest", "spt"], prefixes=["/"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def speedtest_function(client, message: Message):
    if not try_acquire_speedtest_guard():
        return await safe_reply_text(message, "⏳ **A speedtest is already running. Please wait.**")
    m = await safe_reply_text(message, "ʀᴜɴɴɪɴɢ ꜱᴩᴇᴇᴅᴛᴇsᴛ...")
    timed_out = False
    try:
        result = await asyncio.wait_for(asyncio.to_thread(_run_speedtest_tracked), timeout=45.0)

        dl_mbps = round(float(result.get("download", 0) or 0) / 1_000_000, 2)
        ul_mbps = round(float(result.get("upload", 0) or 0) / 1_000_000, 2)
        client_info = result.get("client") or {}
        server_info = result.get("server") or {}

        output = server_result_template.format(
            isp=escape_md((client_info.get("isp") or "Unknown")),
            country=escape_md((client_info.get("country") or "Unknown")),
            server_name=escape_md((server_info.get("name") or "Unknown")),
            server_country=escape_md((server_info.get("country") or "Unknown")),
            server_cc=escape_md((server_info.get("cc") or "")),
            sponsor=escape_md((server_info.get("sponsor") or "Unknown")),
            latency=server_info.get("latency", 0),
            ping=result.get("ping", 0),
            download_mbps=dl_mbps,
            upload_mbps=ul_mbps,
        )

        bot_me = await safe_get_me(client)
        close_btn = None if is_userbot_me(bot_me) else InlineKeyboardMarkup([[InlineKeyboardButton("✖️ ᴄʟᴏsᴇ", callback_data="CLOSE")]])
        if result.get("share"):
            try:
                await asyncio.wait_for(
                    message.reply_photo(photo=result["share"], caption=output, reply_markup=close_btn),
                    timeout=10.0,
                )
            except Exception:
                await safe_reply_text(message, output, reply_markup=close_btn)
        else:
            await safe_reply_text(message, output, reply_markup=close_btn)

        try:
            if m:
                await m.delete()
        except Exception:
            pass
    except asyncio.TimeoutError:
        timed_out = True
        await safe_edit_text(m, "⏱️ Speedtest timed out after 45s. Please try again later.", fallback_message=message)
    except Exception as e:
        await safe_edit_text(m, f"❌ Speedtest error: `{escape_code(redact_secrets(str(e)))}`", fallback_message=message)
    finally:
        if not timed_out:
            release_speedtest_guard()
