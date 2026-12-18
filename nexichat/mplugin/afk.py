# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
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
  Ye file Cloned Bots ke liye AFK (Away From Keyboard) System provide karti hai.
================================================================================
"""

import time
from typing import Dict, Tuple
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, MessageEntityType
from pyrogram.types import Message

from nexichat.core.tg_compat import (
    escape_code,
    get_msg_arg,
    get_msg_text,
    is_userbot_me,
    safe_get_me,
    safe_get_user_cached,
    safe_reply_text,
)
from nexichat.database.chatbot import set_user_afk, get_user_afk, remove_user_afk
from nexichat.mplugin.helpers import is_owner

_afk_notified: Dict[Tuple[int, int, int], float] = {}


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


@Client.on_message(filters.command(["afk"]))
async def afk_command(client: Client, message: Message):
    """Set AFK status with optional reason."""
    user = message.from_user
    if not user:
        return

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    if is_userbot_me(bot_me) and not await is_owner(bot_id, user.id):
        return await safe_reply_text(message, "❌ **Only the account owner can set AFK on this userbot.**")

    reason = get_msg_arg(message) or "Busy with life / offline"
    await set_user_afk(user.id, reason, bot_id=bot_id)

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
    """Slice Telegram entity bounds accurately using UTF-16 code units."""
    try:
        raw = text.encode("utf-16-le")
        return raw[offset * 2 : (offset + length) * 2].decode("utf-16-le", errors="ignore")
    except Exception:
        return text[offset : offset + length]


@Client.on_message(filters.incoming & (filters.group | filters.private), group=2)
async def afk_listener(client: Client, message: Message):
    """
    1. If an AFK user speaks, remove their AFK and welcome them back.
    2. If anyone mentions or replies to an AFK user, notify them.
    """
    global _afk_notified
    user = message.from_user
    if not user or getattr(user, "is_bot", False) or getattr(message, "via_bot", None):
        return

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    db_bot_id = getattr(bot_me, "id", None)
    if bot_me and user.id == bot_me.id:
        return

    chat_id = message.chat.id
    raw_text = get_msg_text(message)
    is_ub = bool(bot_me and is_userbot_me(bot_me))

    # Periodic cleanup of _afk_notified cache to prevent memory leaks
    if len(_afk_notified) > 500:
        cutoff = time.time() - 3600
        _afk_notified = {k: ts for k, ts in _afk_notified.items() if ts > cutoff}

    # 1. Check if the sender was AFK
    user_afk = await get_user_afk(user.id, bot_id=db_bot_id)
    if user_afk and not raw_text.lower().startswith(("/afk", "!afk")):
        await remove_user_afk(user.id, bot_id=db_bot_id)
        elapsed = time.time() - user_afk.get("time", time.time())
        duration_str = format_duration(elapsed)

        try:
            await client.send_chat_action(chat_id, ChatAction.TYPING)
        except Exception:
            pass

        welcome_footer = (
            "✨ __Wapas aa gaye, great!__"
            if is_ub
            else "🌸 __Anshika: Aap wapas aa gaye, sach mein bohot khushi hui ji!__ 💖✨"
        )
        text = (
            f"🌸 **ᴡᴇʟᴄᴏᴍᴇ ʙᴀᴄᴋ!**\n\n"
            f"• **ᴜsᴇʀ:** {user.mention} ɪs ɴᴏᴡ ʙᴀᴄᴋ ᴏɴʟɪɴᴇ! 🥰\n"
            f"• **ᴀғᴋ ᴅᴜʀᴀᴛɪᴏɴ:** `{duration_str}`\n\n"
            f"{welcome_footer}"
        )
        await safe_reply_text(message, text, silent_errors=True)

    # 2. Check if this message replies to an AFK user
    now = time.time()
    if message.reply_to_message and message.reply_to_message.from_user:
        replied_user = message.reply_to_message.from_user
        if replied_user.id != user.id and not getattr(replied_user, "is_bot", False):
            replied_afk = await get_user_afk(replied_user.id, bot_id=db_bot_id)
            if replied_afk:
                notice_key = (bot_id, chat_id, replied_user.id)
                last_notice = _afk_notified.get(notice_key, 0)
                if now - last_notice > 12:
                    _afk_notified[notice_key] = now
                    elapsed = now - replied_afk.get("time", now)
                    dur_str = format_duration(elapsed)
                    reason_str = escape_code(replied_afk.get("reason", "Busy"))
                    reply_footer = (
                        "✨ __Abhi busy hain, free hote hi reply denge!__"
                        if is_ub
                        else "🌸 __Anshika: Unko thoda time do na ji, aate hi reply karenge!__ 🌸"
                    )
                    text = (
                        f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                        f"• **ᴜsᴇʀ:** {replied_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                        f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                        f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                        f"{reply_footer}"
                    )
                    await safe_reply_text(message, text, silent_errors=True)

    # 3. Check if someone was mentioned via @username or text mention (in text or captions)
    entities = (getattr(message, "entities", None) or []) + (getattr(message, "caption_entities", None) or [])
    if entities:
        seen_unames = set()
        for ent in entities:
            target_user = None
            if ent.type == MessageEntityType.TEXT_MENTION and getattr(ent, "user", None):
                target_user = ent.user
            elif ent.type == MessageEntityType.MENTION and raw_text:
                uname = _extract_utf16_slice(raw_text, ent.offset, ent.length).lstrip("@").lower()
                if not uname or uname in seen_unames:
                    continue
                seen_unames.add(uname)
                target_user = await safe_get_user_cached(client, uname)

            if target_user and target_user.id != user.id and not getattr(target_user, "is_bot", False):
                t_afk = await get_user_afk(target_user.id, bot_id=db_bot_id)
                if t_afk:
                    notice_key = (bot_id, chat_id, target_user.id)
                    last_notice = _afk_notified.get(notice_key, 0)
                    if now - last_notice > 12:
                        _afk_notified[notice_key] = now
                        elapsed = now - t_afk.get("time", now)
                        dur_str = format_duration(elapsed)
                        reason_str = escape_code(t_afk.get("reason", "Busy"))
                        mention_footer = (
                            "✨ __Online aate hi message dekh lenge!__"
                            if is_ub
                            else "🌸 __Anshika: Jaise hi aayenge, main unhe bata dungi ji!__ 🌸"
                        )
                        text = (
                            f"💤 **ᴀғᴋ ɴᴏᴛɪᴄᴇ**\n\n"
                            f"• **ᴜsᴇʀ:** {target_user.mention} ɪs ᴄᴜʀʀᴇɴᴛʟʏ ᴀғᴋ!\n"
                            f"• **ʀᴇᴀsᴏɴ:** `{reason_str}`\n"
                            f"• **sɪɴᴄᴇ:** `{dur_str} ago`\n\n"
                            f"{mention_footer}"
                        )
                        await safe_reply_text(message, text, silent_errors=True)
