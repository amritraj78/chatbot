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
  Ye file Group Tag-All / Mention-All module hai.
  
Features:
  1. /tagall <message> ya /mention <message> se group ke members ko tag karti hai.
  2. FloodWait Shield: Members ko 5-5 ke pyare batches me tag karti hai taaki
     Telegram spam block ya floodwait na de!
  3. /cancel se ongoing tag-all turant stop ho jata hai.
  4. Only group admins, sudoers, and owner can use it.
================================================================================
"""

import asyncio
import logging
from typing import Dict, Any
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus
from pyrogram.errors import FloodWait
from pyrogram.types import Message

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import escape_md, get_msg_arg, is_group_chat, safe_get_me, safe_reply_text

logger = logging.getLogger(__name__)

ACTIVE_TAGALL: Dict[Any, Any] = {}


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is group admin, sudoer, or owner."""
    if not message.from_user:
        if message.sender_chat and message.chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    if user_id in SUDOERS or user_id == int(OWNER_ID):
        return True

    if is_group_chat(message.chat):
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


def _tagall_key(client: Client, chat_id: int) -> Any:
    me = getattr(client, "me", None)
    bot_id = getattr(me, "id", 0) or 0
    return (bot_id, chat_id)


@nexichat.on_message(filters.command(["tagall", "mention", "all"]))
async def tagall_command(client: Client, message: Message):
    """Mention all group members in safe batches of 5 with Anshika emojis."""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can use tagall!** 😴")

    chat_id = message.chat.id
    key = _tagall_key(client, chat_id)
    if ACTIVE_TAGALL.get(key) or ACTIVE_TAGALL.get(chat_id):
        return await safe_reply_text(message, "⚠️ **Ek tag-all process pehle se chal raha hai ji!**\nUse `/cancel` to stop it.")

    raw_custom = get_msg_arg(message) or "Utho sabhi, gupshup ka time ho gaya! 🌸✨"
    safe_custom_text = escape_md(raw_custom)[:1500]
    run_token = object()
    ACTIVE_TAGALL[key] = run_token
    status_msg = None

    async def _send_batch(text_payload: str, count: int) -> int:
        payload = text_payload[:4090]
        try:
            await client.send_message(chat_id, payload)
            return count
        except FloodWait as e:
            await asyncio.sleep(int(e.value) + 1)
            try:
                await client.send_message(chat_id, payload)
                return count
            except Exception as ex:
                logger.debug(f"Tagall retry notice: {ex}")
        except Exception as ex:
            logger.debug(f"Tagall send notice: {ex}")
        return 0

    try:
        status_msg = await safe_reply_text(
            message,
            "📢 **ᴛᴀɢ-ᴀʟʟ sᴛᴀʀᴛᴇᴅ...** 🌸\n__Stop karne ke liye `/cancel` likhein!__",
            silent_errors=True,
        )

        emojis = ["🌸", "✨", "💖", "🦋", "💫"]
        batch = []
        total_tagged = 0

        async for member in client.get_chat_members(chat_id):
            if ACTIVE_TAGALL.get(key) is not run_token:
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
                    await asyncio.sleep(2.5)  # FloodWait safe delay

        # Send any remaining members in last batch
        if batch and ACTIVE_TAGALL.get(key) is run_token:
            lines = [f"{emojis[i % len(emojis)]} {u.mention}" for i, u in enumerate(batch)]
            tag_text = (
                f"📢 **ᴀɴsʜɪᴋᴀ ᴀɴɴᴏᴜɴᴄᴇᴍᴇɴᴛ**\n\n"
                f"• **ᴍᴇssᴀɢᴇ:** {safe_custom_text}\n\n"
                + "\n".join(lines)
            )
            total_tagged += await _send_batch(tag_text, len(batch))

        if ACTIVE_TAGALL.get(key) is run_token:
            await safe_reply_text(message, f"✅ **Tag-all completed successfully!** 🌸\nTotal **{total_tagged}** members ko tag kar diya ji! 🥰")
    except Exception as e:
        logger.error(f"Error in tagall: {e}")
        await safe_reply_text(message, "❌ Tag-all mein thodi pareshani aayi ji!", silent_errors=True)
    finally:
        if ACTIVE_TAGALL.get(key) is run_token:
            ACTIVE_TAGALL.pop(key, None)
        ACTIVE_TAGALL.pop(chat_id, None)
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass


@nexichat.on_message(filters.command(["cancel", "stopmention", "stoptag"]))
async def cancel_tagall_command(client: Client, message: Message):
    """Cancel an active tag-all process in this group."""
    if not message.chat or not is_group_chat(message.chat):
        return

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can cancel tagall!**")

    chat_id = message.chat.id
    key = _tagall_key(client, chat_id)
    if ACTIVE_TAGALL.get(key) or ACTIVE_TAGALL.get(chat_id):
        ACTIVE_TAGALL.pop(key, None)
        ACTIVE_TAGALL.pop(chat_id, None)
        await safe_reply_text(message, "🛑 **Tag-all process rok diya gaya hai ji!** 🌸")
    else:
        await safe_reply_text(message, "ℹ️ **Koi active tag-all process nahi chal raha hai!**")
