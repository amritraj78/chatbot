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
from nexichat.mplugin.helpers.cowner import is_owner

async def _speedtest_owner_filter(_, client, message):
    if not message.from_user:
        return False
    bot_me = client.me or (await client.get_me())
    return await is_owner(bot_me.id, message.from_user.id)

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
    "» ᴩɪɴɢ: {ping} ms"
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
    m = await message.reply_text("ʀᴜɴɴɪɴɢ ꜱᴩᴇᴇᴅ...")
    try:
        loop = asyncio.get_running_loop()
        result = await loop.run_in_executor(None, run_speedtest)

        output = server_result_template.format(
            isp=result["client"]["isp"],
            country=result["client"]["country"],
            server_name=result["server"]["name"],
            server_country=result["server"]["country"],
            server_cc=result["server"]["cc"],
            sponsor=result["server"]["sponsor"],
            latency=result["server"]["latency"],
            ping=result["ping"],
        )

        if result.get("share"):
            try:
                await message.reply_photo(photo=result["share"], caption=output)
            except Exception:
                await message.reply_text(output)
        else:
            await message.reply_text(output)

        try:
            await m.delete()
        except Exception:
            pass
    except Exception as e:
        await m.edit_text(f"Error: {e}")
