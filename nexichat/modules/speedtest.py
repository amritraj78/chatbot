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
from pyrogram.types import Message
from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import escape_code, escape_md, safe_edit_text, safe_reply_text

_speedtest_lock = asyncio.Lock()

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


@nexichat.on_message(filters.command(["speedtest", "spt"], prefixes=["/"]) & (SUDOERS | filters.user(int(OWNER_ID))))
async def speedtest_function(client, message: Message):
    if _speedtest_lock.locked():
        return await safe_reply_text(message, "⏳ **Ek speedtest pehle se chal raha hai ji, thoda wait karein!**")

    async with _speedtest_lock:
        m = await safe_reply_text(message, "ʀᴜɴɴɪɴɢ ꜱᴩᴇᴇᴅᴛᴇsᴛ...")
        try:
            loop = asyncio.get_running_loop()
            result = await loop.run_in_executor(None, run_speedtest)

            dl_mbps = round(float(result.get("download", 0) or 0) / 1_000_000, 2)
            ul_mbps = round(float(result.get("upload", 0) or 0) / 1_000_000, 2)
            client_info = result.get("client", {})
            server_info = result.get("server", {})

            output = server_result_template.format(
                isp=escape_md(client_info.get("isp", "Unknown")),
                country=escape_md(client_info.get("country", "Unknown")),
                server_name=escape_md(server_info.get("name", "Unknown")),
                server_country=escape_md(server_info.get("country", "Unknown")),
                server_cc=escape_md(server_info.get("cc", "")),
                sponsor=escape_md(server_info.get("sponsor", "Unknown")),
                latency=server_info.get("latency", 0),
                ping=result.get("ping", 0),
                download_mbps=dl_mbps,
                upload_mbps=ul_mbps,
            )

            if result.get("share"):
                try:
                    await message.reply_photo(photo=result["share"], caption=output)
                except Exception:
                    await safe_reply_text(message, output)
            else:
                await safe_reply_text(message, output)

            try:
                if m:
                    await m.delete()
            except Exception:
                pass
        except Exception as e:
            await safe_edit_text(m, f"❌ Speedtest error: `{escape_code(e)}`", fallback_message=message)
