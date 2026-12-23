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
  Ye file bot ki latency (ping speed in milliseconds), uptime, aur system status
  (CPU, RAM, Disk) check karti hai jab koi user /ping command bhejta hai.

Kaise kaam karta hai?
  1. User /ping command deta hai.
  2. Bot command receive hote hi time calculate karta hai.
  3. Sentinel module se real-time RAM & Disk metrics fetch karta hai.
  4. Response me ping ms, RAM%, Disk%, Uptime, aur owner links show karta hai.
================================================================================
"""

import asyncio
import random
import time
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_USERNAME
from nexichat import _boot_, get_readable_time, nexichat
from nexichat.utils.tg_compat import clean_handle, is_userbot_me, safe_edit_text, safe_get_me, safe_reply_text
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user



PNG_BTN = [
    [
        InlineKeyboardButton(text="🛠️ ᴏᴘᴇɴ ᴄᴏᴍᴍᴀɴᴅs ⚙️", callback_data="HELP"),
    ],
    [
        InlineKeyboardButton(
            text="⦿ ᴄʟᴏsᴇ ⦿",
            callback_data="CLOSE",
        ),
    ],
]




IMG = [
    "https://graph.org/file/210751796ff48991b86a3.jpg",
    "https://graph.org/file/7b4924be4179f70abcf33.jpg",
    "https://graph.org/file/f6d8e64246bddc26b4f66.jpg",
    "https://graph.org/file/63d3ec1ca2c965d6ef210.jpg",
    "https://graph.org/file/9f12dc2a668d40875deb5.jpg",
    "https://graph.org/file/0f89cd8d55fd9bb5130e1.jpg",
    "https://graph.org/file/e5eb7673737ada9679b47.jpg",
    "https://graph.org/file/2e4dfe1fa5185c7ff1bfd.jpg",
    "https://graph.org/file/36af423228372b8899f20.jpg",
    "https://graph.org/file/c698fa9b221772c2a4f3a.jpg",
    "https://graph.org/file/61b08f41855afd9bed0ab.jpg",
    "https://graph.org/file/744b1a83aac76cb3779eb.jpg",
    "https://graph.org/file/814cd9a25dd78480d0ce1.jpg",
    "https://graph.org/file/e8b472bcfa6680f6c6a5d.jpg",
]


async def bot_sys_stats():
    bot_uptime = int(time.time() - _boot_)
    UP = f"{get_readable_time((bot_uptime))}"
    try:
        from nexichat.modules.admin.sentinel import get_disk_stats, get_ram_stats
        disk = get_disk_stats()
        ram = get_ram_stats()
        cpu = "Online"
        mem = f"{ram['percent']}%"
        disk_str = f"{disk['percent']}%"
        return UP, cpu, mem, disk_str
    except Exception:
        return UP, "Online", "Normal", "Normal"


@nexichat.on_message(filters.command("ping"))
async def ping(client: Client, message: Message):
    start = time.perf_counter()
    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    ms = round((time.perf_counter() - start) * 1000, 2)
    UP, CPU, RAM, DISK = await bot_sys_stats()
    markup = None if is_ub else InlineKeyboardMarkup(PNG_BTN)
    is_photo = False
    try:
        resp_msg = await asyncio.wait_for(
            message.reply_photo(
                photo=random.choice(IMG),
                caption="ᴘɪɴɢɪɴɢ...",
            ),
            timeout=8.0,
        )
        is_photo = resp_msg is not None
    except Exception:
        resp_msg = await safe_reply_text(message, "ᴘɪɴɢɪɴɢ...")
    owner_handle = clean_handle(OWNER_USERNAME, "Villanns")
    caption_text = (
        f"🌸 **ᴀɴsʜɪᴋᴀ ᴀɪ ᴄʜᴀᴛʙᴏᴛ**\n"
        f"ᴠ2.0\n\n"
        f"• **sᴛᴀᴛᴜs:** ᴏɴʟɪɴᴇ & ᴀᴄᴛɪᴠᴇ 🥀\n"
        f"• **ᴘɪɴɢ:** `{ms}` ms\n"
        f"• **ᴄᴘᴜ:** {CPU}\n"
        f"• **ʀᴀᴍ:** {RAM}\n"
        f"• **ᴅɪsᴋ:** {DISK}\n"
        f"• **ᴜᴘᴛɪᴍᴇ:** {UP}\n\n"
        f"👑 **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/{owner_handle}) 💖"
    )
    if is_photo and resp_msg is not None:
        try:
            await asyncio.wait_for(
                resp_msg.edit_caption(
                    caption=caption_text,
                    reply_markup=markup,
                ),
                timeout=8.0,
            )
        except Exception:
            await safe_reply_text(message, caption_text, reply_markup=markup, disable_web_page_preview=True)
    else:
        await safe_edit_text(
            resp_msg,
            caption_text,
            reply_markup=markup,
            disable_web_page_preview=True,
            fallback_message=message,
        )
    if message.chat:
        if message.chat.type == ChatType.PRIVATE:
            if message.from_user:
                await add_served_user(message.from_user.id, client=client, user=message.from_user)
        else:
            await add_served_chat(message.chat.id, client=client, chat=message.chat)
