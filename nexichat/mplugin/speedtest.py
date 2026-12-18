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
  Ye file Cloned Bots ke liye network speedtest execute karti hai.

Kaise kaam karta hai?
  1. Clone bot par /speedtest run hone par ye background me server download/upload
     speed test karta hai aur visual graph card share karta hai.
================================================================================
"""

import asyncio
from pyrogram import filters, Client
from pyrogram.types import Message
from nexichat.core.tg_compat import escape_code, escape_md, safe_edit_text, safe_get_me, safe_reply_text
from nexichat.mplugin.helpers.cowner import is_strict_clone_owner

_speedtest_lock = asyncio.Lock()


async def _speedtest_owner_filter(_, client, message):
    if not message.from_user:
        return False
    bot_me = await safe_get_me(client)
    if not bot_me:
        return False
    return await is_strict_clone_owner(bot_me.id, message.from_user.id)


server_result_template = (
    "✯ sᴩᴇᴇᴅᴛᴇsᴛ ʀᴇsᴜʟᴛs ✯\n\n"
    "ᴄʟɪᴇɴᴛ:\n"
    "» ɪsᴩ: {isp}\n"
    "» ᴄᴏᴜɴᴛʀʏ: {country}\n\n"
    "sᴇʀᴠᴇʀ:\n"
    "» ɴᴀᴍᴇ: {server_name}\n"
    "» ᴄᴏᴜɴᴛʀʏ: {server_country}, {server_cc}\n"
    "» sᴩᴏɴsᴏʀ: {sponsor}\n"
    "» ʟᴀᴛᴇɴᴄʏ: {latency} ms\n"
    "» ᴩɪɴɢ: {ping} ms\n"
    "» ᴅᴏᴡɴʟᴏᴀᴅ: {download_mbps} Mbps\n"
    "» ᴜᴩʟᴏᴀᴅ: {upload_mbps} Mbps"
)


def run_speedtest():
    try:
        import speedtest
    except ImportError as exc:
        raise RuntimeError("`speedtest-cli` package installed nahi hai (`pip install speedtest-cli`).") from exc
    test = speedtest.Speedtest()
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


@Client.on_message(filters.command(["speedtest", "spt"], prefixes=["/"]) & filters.create(_speedtest_owner_filter))
async def speedtest_function(client, message: Message):
    if _speedtest_lock.locked():
        return await safe_reply_text(message, "⏳ **A speedtest is already running. Please wait!**")

    m = await safe_reply_text(message, "ʀᴜɴɴɪɴɢ ꜱᴩᴇᴇᴅᴛᴇsᴛ...")
    try:
        async with _speedtest_lock:
            result = await asyncio.to_thread(run_speedtest)

        output = server_result_template.format(
            isp=escape_md(result["client"]["isp"]),
            country=escape_md(result["client"]["country"]),
            server_name=escape_md(result["server"]["name"]),
            server_country=escape_md(result["server"]["country"]),
            server_cc=escape_md(result["server"]["cc"]),
            sponsor=escape_md(result["server"]["sponsor"]),
            latency=result["server"]["latency"],
            ping=result["ping"],
            download_mbps=round(result.get("download", 0) / 1_000_000, 2),
            upload_mbps=round(result.get("upload", 0) / 1_000_000, 2),
        )

        if result.get("share"):
            try:
                await message.reply_photo(photo=result["share"], caption=output)
            except Exception:
                await safe_reply_text(message, output)
        else:
            await safe_reply_text(message, output)

        if m:
            try:
                await m.delete()
            except Exception:
                pass
    except Exception as e:
        if m:
            await safe_edit_text(m, f"Error: `{escape_code(e)}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"Error: `{escape_code(e)}`")
