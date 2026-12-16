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
from typing import Dict
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, MessageEntityType
from pyrogram.types import Message

from nexichat import nexichat
from nexichat.database.chatbot import set_user_afk, get_user_afk, remove_user_afk

# Throttle so we don't spam AFK alerts for the same user repeatedly
_afk_notified: Dict[int, float] = {}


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
        f"• **ʀᴇᴀsᴏɴ:** `{reason}`\n\n"
        f"🌸 *Anshika: Jaldi aana ji, hum sab aapko bohot miss karenge!* ✨"
    )
    await message.reply_text(text)


def _extract_utf16_slice(text: str, offset: int, length: int) -> str:
    """Slice Telegram entity bounds accurately using UTF-16 code units (handles emojis before @mentions)."""
    try:
        raw = text.encode("utf-16-le")
        return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")
    except Exception:
        return text[offset : offset + length]


@nexichat.on_message(filters.incoming & (filters.group | filters.private), group=1)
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
        _afk_notified = {uid: ts for uid, ts in _afk_notified.items() if ts > cutoff}

    # 1. Check if the sender was AFK
    user_afk = await get_user_afk(user.id)
    if user_afk and not (message.text and message.text.lower().startswith(("/afk", "!afk"))):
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
            f"🌸 *Anshika: Aap wapas aa gaye, sach mein bohot khushi hui ji!* 💖✨"
        )
        await message.reply_text(text)

    # 2. Check if this message replies to an AFK user
    now = time.time()
    if message.reply_to_message and message.reply_to_message.from_user:
        replied_user = message.reply_to_message.from_user
        if replied_user.id != user.id and not replied_user.is_bot:
            replied_afk = await get_user_afk(replied_user.id)
            if replied_afk:
                last_notice = _afk_notified.get(replied_user.id, 0)
                if now - last_notice > 12:  # Throttle 12s per user
                    _afk_notified[replied_user.id] = now
                    elapsed = now - replied_afk.get("time", now)
                    dur_str = format_duration(elapsed)
                    reason_str = replied_afk.get("reason", "Busy")
                    text = (
                        f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                        f"• **ᴜsᴇʀ:** {replied_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                        f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                        f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                        f"🌸 *Anshika: Unko thoda time do na ji, aate hi reply karenge!* 🌸"
                    )
                    await message.reply_text(text)

    # 3. Check if someone was mentioned via @username or text mention
    if message.entities:
        seen_unames = set()
        for ent in message.entities:
            target_user = None
            if ent.type == MessageEntityType.TEXT_MENTION and ent.user:
                target_user = ent.user
            elif ent.type == MessageEntityType.MENTION and message.text:
                uname = _extract_utf16_slice(message.text, ent.offset, ent.length).lstrip("@").lower()
                if not uname or uname in seen_unames:
                    continue
                seen_unames.add(uname)
                try:
                    target_user = await client.get_users(uname)
                except Exception:
                    target_user = None

            if target_user and target_user.id != user.id and not target_user.is_bot:
                t_afk = await get_user_afk(target_user.id)
                if t_afk:
                    last_notice = _afk_notified.get(target_user.id, 0)
                    if now - last_notice > 12:
                        _afk_notified[target_user.id] = now
                        elapsed = now - t_afk.get("time", now)
                        dur_str = format_duration(elapsed)
                        reason_str = t_afk.get("reason", "Busy")
                        text = (
                            f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                            f"• **ᴜsᴇʀ:** {target_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                            f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                            f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                            f"🌸 *Anshika: Jaise hi aayenge, main unhe bata dungi ji!* 🌸"
                        )
                        await message.reply_text(text)
