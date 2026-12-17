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
  Ye file Cloned Bots ke liye Tag-All / Mention-All functionality provide karti hai.
================================================================================
"""

import asyncio
import logging
from typing import Dict, Tuple
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.types import Message

from nexichat.core.tg_compat import (
    escape_md,
    get_msg_arg,
    is_group_chat,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
)
from nexichat.mplugin.helpers import is_owner

logger = logging.getLogger(__name__)

ACTIVE_TAGALL: Dict[Tuple[int, int], object] = {}


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is group admin, sudoer, or owner."""
    if not message.from_user:
        if message.sender_chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    if await is_owner(bot_id, user_id):
        return True

    if is_group_chat(message.chat):
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@Client.on_message(filters.command(["tagall", "mention", "all"]))
async def tagall_command(client: Client, message: Message):
    """Mention all group members in safe batches of 5 with Anshika emojis."""
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can use tagall!** 😴")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    chat_id = message.chat.id
    tag_key = (bot_id, chat_id)

    if ACTIVE_TAGALL.get(tag_key) is not None:
        return await safe_reply_text(message, "⚠️ **Ek tag-all process pehle se chal raha hai ji!**\nUse `/cancel` to stop it.")

    custom_text = get_msg_arg(message) or "Utho sabhi, gupshup ka time ho gaya! 🌸✨"
    safe_custom_text = escape_md(custom_text)
    run_token = object()
    ACTIVE_TAGALL[tag_key] = run_token

    status_msg = await safe_reply_text(message, "📢 **ᴛᴀɢ-ᴀʟʟ sᴛᴀʀᴛᴇᴅ...** 🌸\n__Stop karne ke liye `/cancel` likhein!__")

    emojis = ["🌸", "✨", "💖", "🦋", "💫"]
    batch = []
    total_tagged = 0

    async def _send_batch(text_payload: str, count: int) -> int:
        sent = await safe_send_message(client, chat_id, text_payload[:4096], silent_errors=True)
        return count if sent is not None else 0

    try:
        async for member in client.get_chat_members(chat_id):
            if ACTIVE_TAGALL.get(tag_key) is not run_token:
                break

            if member.user and not member.user.is_bot and not member.user.is_deleted:
                batch.append(member.user)
                if len(batch) >= 5:
                    lines = [f"{emojis[i % len(emojis)]} {u.mention}" for i, u in enumerate(batch)]
                    tag_text = (
                        f"📢 **ᴀɴsʜɪᴋᴀ ᴀɴɴᴏᴜɴᴄᴇᴍᴇɴᴛ**\n\n"
                        f"• **ᴍᴇssᴀɢᴇ:** {safe_custom_text}\n\n"
                        + "\n".join(lines)
                    )
                    total_tagged += await _send_batch(tag_text, len(batch))
                    batch = []
                    await asyncio.sleep(2.5)

        if batch and ACTIVE_TAGALL.get(tag_key) is run_token:
            lines = [f"{emojis[i % len(emojis)]} {u.mention}" for i, u in enumerate(batch)]
            tag_text = (
                f"📢 **ᴀɴsʜɪᴋᴀ ᴀɴɴᴏᴜɴᴄᴇᴍᴇɴᴛ**\n\n"
                f"• **ᴍᴇssᴀɢᴇ:** {safe_custom_text}\n\n"
                + "\n".join(lines)
            )
            total_tagged += await _send_batch(tag_text, len(batch))

        if ACTIVE_TAGALL.get(tag_key) is run_token:
            await safe_reply_text(message, f"✅ **Tag-all completed successfully!** 🌸\nTotal **{total_tagged}** members ko tag kar diya ji! 🥰")
    except Exception as e:
        logger.error(f"Error in tagall: {e}")
        await safe_reply_text(message, "❌ Tag-all mein thodi pareshani aayi ji!")
    finally:
        if ACTIVE_TAGALL.get(tag_key) is run_token:
            ACTIVE_TAGALL.pop(tag_key, None)
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass


@Client.on_message(filters.command(["cancel", "stopmention", "stoptag"]))
async def cancel_tagall_command(client: Client, message: Message):
    """Cancel an active tag-all process in this group."""
    if not is_group_chat(message.chat):
        return

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can cancel tagall!**")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    chat_id = message.chat.id
    tag_key = (bot_id, chat_id)

    if ACTIVE_TAGALL.pop(tag_key, None) is not None:
        await safe_reply_text(message, "🛑 **Tag-all process rok diya gaya hai ji!** 🌸")
    else:
        await safe_reply_text(message, "ℹ️ **Koi active tag-all process nahi chal raha hai!**")
