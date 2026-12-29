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




from nexichat.handlers_shared.ping_shared import (
    PING_COOLDOWN_S as _PING_COOLDOWN_S,
    PING_IMAGES as IMG,
    format_ping_caption,
    make_ping_cooldown_cache,
)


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


_PING_COOLDOWN: dict = make_ping_cooldown_cache("ping_cooldown", max_size=1000)


@nexichat.on_message(filters.command("ping"))
async def ping(client: Client, message: Message):
    _p_uid = message.from_user.id if getattr(message, "from_user", None) else 0
    _now_p = time.monotonic()
    _is_privileged = False
    if _p_uid:
        try:
            import config as _cfg
            from nexichat import SUDOERS as _SUDOERS
            _is_privileged = (_p_uid == int(getattr(_cfg, "OWNER_ID", 0) or 0)) or (_p_uid in _SUDOERS)
        except Exception:
            _is_privileged = False
    bot_me = await safe_get_me(client)
    _ping_bid = int(getattr(bot_me, "id", 0) or 0)
    _ping_key = (_ping_bid, _p_uid)
    if _p_uid and not _is_privileged and (_now_p - _PING_COOLDOWN.get(_ping_key, -999.0)) < _PING_COOLDOWN_S:
        return
    if _p_uid and not _is_privileged:
        _PING_COOLDOWN[_ping_key] = _now_p
    is_ub = is_userbot_me(bot_me)
    UP, CPU, RAM, DISK = await bot_sys_stats()
    markup = None if is_ub else InlineKeyboardMarkup(PNG_BTN)
    is_photo = False
    start = time.perf_counter()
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
    ms = round((time.perf_counter() - start) * 1000, 2)
    owner_handle = clean_handle(OWNER_USERNAME, "Villanns")
    caption_text = format_ping_caption(
        ms,
        owner_handle,
        is_privileged=_is_privileged,
        cpu=CPU,
        ram=RAM,
        disk=DISK,
        uptime=UP,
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
        try:
            if message.chat.type == ChatType.PRIVATE:
                if message.from_user:
                    await asyncio.wait_for(add_served_user(message.from_user.id, client=client, user=message.from_user), timeout=4.0)
            else:
                await asyncio.wait_for(add_served_chat(message.chat.id, client=client, chat=message.chat), timeout=4.0)
        except Exception:
            pass
