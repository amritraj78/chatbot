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
  Ye file Group & Private AFK (Away From Keyboard) System manage karti hai.
  
Features:
  1. /afk <reason> se user apna AFK status set kar sakta hai.
  2. Jab bhi koi doosra user AFK person ko tag ya reply karta hai, toh bot
     Anshika sweet tone me unko bata deti hai ki wo AFK hain.
  3. Jab AFK user wapas aakar koi bhi message bhejta hai, toh bot automatically
     unka AFK remove karti hai aur sweet welcome back karti hai!
================================================================================
"""

import time
from typing import Dict, Any
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, MessageEntityType
from pyrogram.types import Message

from nexichat import nexichat
from nexichat.core.tg_compat import escape_code, get_msg_text, safe_get_user, safe_reply_text
from nexichat.database.chatbot import set_user_afk, get_user_afk, remove_user_afk

# Throttle per (chat_id, target_user_id) so we don't cross-mute AFK alerts across groups
_afk_notified: Dict[Any, float] = {}


def format_duration(seconds: float) -> str:
    """Format seconds into readable time string."""
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} seconds"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minutes"
    hours = minutes // 60
    rem_min = minutes % 60
    if hours < 24:
        return f"{hours}h {rem_min}m"
    days = hours // 24
    rem_hours = hours % 24
    return f"{days}d {rem_hours}h"


@nexichat.on_message(filters.command(["afk"]))
async def afk_command(client: Client, message: Message):
    """Set AFK status with optional reason."""
    user = message.from_user
    if not user:
        return

    reason = " ".join(message.command[1:]).strip() if len(message.command) > 1 else "Busy with life / offline"
    await set_user_afk(user.id, reason)

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass

    text = (
        f"😴 **ᴀғᴋ sᴛᴀᴛᴜs sᴇᴛ**\n\n"
        f"• **ᴜsᴇʀ:** {user.mention}\n"
        f"• **sᴛᴀᴛᴜs:** Away From Keyboard (AFK)\n"
        f"• **ʀᴇᴀsᴏɴ:** `{escape_code(reason)}`\n\n"
        f"🌸 __Anshika: Jaldi aana ji, hum sab aapko bohot miss karenge!__ ✨"
    )
    await safe_reply_text(message, text)


def _extract_utf16_slice(text: str, offset: int, length: int) -> str:
    """Slice Telegram entity bounds accurately using UTF-16 code units (handles emojis before @mentions)."""
    try:
        raw = text.encode("utf-16-le")
        return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")
    except Exception:
        return text[offset : offset + length]


@nexichat.on_message(filters.incoming & (filters.group | filters.private), group=2)
async def afk_listener(client: Client, message: Message):
    """
    1. If an AFK user speaks, remove their AFK and welcome them back.
    2. If anyone mentions or replies to an AFK user, notify them.
    """
    global _afk_notified
    user = message.from_user
    if not user or getattr(user, "is_bot", False):
        return

    # Periodic cleanup of _afk_notified cache to prevent memory leaks
    if len(_afk_notified) > 500:
        cutoff = time.time() - 3600
        _afk_notified = {k: ts for k, ts in _afk_notified.items() if ts > cutoff}

    raw_text = get_msg_text(message)
    cmd_head = raw_text.lstrip().split(None, 1)[0].lower() if raw_text.strip() else ""
    is_afk_cmd = cmd_head in ("/afk", "!afk") or cmd_head.startswith(("/afk@", "!afk@"))

    # 1. Check if the sender was AFK
    user_afk = await get_user_afk(user.id)
    if user_afk and not is_afk_cmd:
        await remove_user_afk(user.id)
        elapsed = time.time() - user_afk.get("time", time.time())
        duration_str = format_duration(elapsed)

        try:
            await client.send_chat_action(message.chat.id, ChatAction.TYPING)
        except Exception:
            pass

        text = (
            f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ʙᴀᴄᴋ!**\n\n"
            f"• **ᴜsᴇʀ:** {user.mention} ɪs ɴᴏᴡ ʙᴀᴄᴋ ᴏɴʟɪɴᴇ! 🥰\n"
            f"• **ᴀғᴋ ᴅᴜʀᴀᴛɪᴏɴ:** `{duration_str}`\n\n"
            f"🌸 __Anshika: Aap wapas aa gaye, sach mein bohot khushi hui ji!__ 💖✨"
        )
        await safe_reply_text(message, text, silent_errors=True)

    # 2. Check if this message replies to an AFK user
    chat_id = message.chat.id if message.chat else 0
    now = time.time()
    if message.reply_to_message and message.reply_to_message.from_user:
        replied_user = message.reply_to_message.from_user
        if replied_user.id != user.id and not getattr(replied_user, "is_bot", False):
            replied_afk = await get_user_afk(replied_user.id)
            if replied_afk:
                tkey = (chat_id, replied_user.id)
                last_notice = _afk_notified.get(tkey, 0)
                if now - last_notice > 12:  # Throttle 12s per (chat, user)
                    _afk_notified[tkey] = now
                    elapsed = now - replied_afk.get("time", now)
                    dur_str = format_duration(elapsed)
                    reason_str = escape_code(replied_afk.get("reason", "Busy"))
                    text = (
                        f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                        f"• **ᴜsᴇʀ:** {replied_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                        f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                        f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                        f"🌸 __Anshika: Unko thoda time do na ji, aate hi reply karenge!__ 🌸"
                    )
                    await safe_reply_text(message, text, silent_errors=True)

    # 3. Check if someone was mentioned via @username or text mention (text OR caption entities)
    entities = getattr(message, "entities", None) or getattr(message, "caption_entities", None)
    if entities:
        seen_unames = set()
        for ent in entities:
            target_user = None
            if ent.type == MessageEntityType.TEXT_MENTION and ent.user:
                target_user = ent.user
            elif ent.type == MessageEntityType.MENTION and raw_text:
                uname = _extract_utf16_slice(raw_text, ent.offset, ent.length).lstrip("@").lower()
                if not uname or uname in seen_unames:
                    continue
                seen_unames.add(uname)
                target_user = await safe_get_user(client, uname)

            if target_user and target_user.id != user.id and not getattr(target_user, "is_bot", False):
                t_afk = await get_user_afk(target_user.id)
                if t_afk:
                    tkey = (chat_id, target_user.id)
                    last_notice = _afk_notified.get(tkey, 0)
                    if now - last_notice > 12:
                        _afk_notified[tkey] = now
                        elapsed = now - t_afk.get("time", now)
                        dur_str = format_duration(elapsed)
                        reason_str = escape_code(t_afk.get("reason", "Busy"))
                        text = (
                            f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                            f"• **ᴜsᴇʀ:** {target_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                            f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                            f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                            f"🌸 __Anshika: Jaise hi aayenge, main unhe bata dungi ji!__ 🌸"
                        )
                        await safe_reply_text(message, text, silent_errors=True)
