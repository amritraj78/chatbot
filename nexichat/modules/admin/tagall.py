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
import time
import logging
from typing import Dict, Any
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.utils.tg_compat import (
    escape_md,
    get_msg_arg,
    is_chat_admin_cached,
    is_group_chat,
    safe_answer_callback,
    safe_reply_text,
    safe_send_message,
)

logger = logging.getLogger(__name__)

ACTIVE_TAGALL: Dict[Any, Any] = {}
MAX_BOT_TAGALL_MEMBERS = 500
MAX_CONSECUTIVE_SEND_FAILURES = 3


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is group admin, sudoer, or owner (cached per chat/client)."""
    return await is_chat_admin_cached(client, message, sudoers=SUDOERS, owner_id=OWNER_ID)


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
        sent = await safe_send_message(client, chat_id, text_payload[:4090], silent_errors=True)
        return count if sent is not None else 0

    try:
        stop_markup = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🛑 Stop Tagging", callback_data=f"tagall_stop_{chat_id}"),
                    InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
                ]
            ]
        )
        status_msg = await safe_reply_text(
            message,
            "📢 **ᴛᴀɢ-ᴀʟʟ sᴛᴀʀᴛᴇᴅ...** 🌸\n__Stop karne ke liye niche button dabaye ya `/cancel` likhein!__",
            reply_markup=stop_markup,
            silent_errors=True,
        )

        emojis = ["🌸", "✨", "💖", "🦋", "💫"]
        batch = []
        total_tagged = 0
        queued_members = 0
        scanned_raw = 0
        max_raw_scan = MAX_BOT_TAGALL_MEMBERS * 4
        tagall_started_ts = time.monotonic()
        consecutive_failures = 0

        async for member in client.get_chat_members(chat_id):
            if ACTIVE_TAGALL.get(key) is not run_token:
                break
            if queued_members >= MAX_BOT_TAGALL_MEMBERS:
                break
            scanned_raw += 1
            if scanned_raw > max_raw_scan or (time.monotonic() - tagall_started_ts) > 180.0:
                break

            if member.user and not member.user.is_bot and not member.user.is_deleted:
                batch.append(member.user)
                queued_members += 1
                if len(batch) >= 5:
                    lines = [f"{emojis[i % len(emojis)]} {u.mention}" for i, u in enumerate(batch)]
                    tag_text = (
                        f"📢 **ᴀɴsʜɪᴋᴀ ᴀɴɴᴏᴜɴᴄᴇᴍᴇɴᴛ**\n\n"
                        f"• **ᴍᴇssᴀɢᴇ:** {safe_custom_text}\n\n"
                        + "\n".join(lines)
                    )
                    sent_cnt = await _send_batch(tag_text, len(batch))
                    batch = []
                    if sent_cnt > 0:
                        total_tagged += sent_cnt
                        consecutive_failures = 0
                    else:
                        consecutive_failures += 1
                        if consecutive_failures >= MAX_CONSECUTIVE_SEND_FAILURES:
                            logger.warning(f"Aborting tagall in {chat_id} after {consecutive_failures} consecutive send failures.")
                            break
                    await asyncio.sleep(2.5)  # FloodWait safe delay

        # Send any remaining members in last batch
        if batch and consecutive_failures < MAX_CONSECUTIVE_SEND_FAILURES and ACTIVE_TAGALL.get(key) is run_token:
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


@nexichat.on_callback_query(filters.regex(r"^tagall_stop_(-?\d+)$"))
async def tagall_stop_callback(client: Client, query: CallbackQuery):
    """One-tap inline Stop Tagging button for group admins/sudoers."""
    if not query.from_user or not query.message or not query.message.chat:
        return
    try:
        target_chat_id = int(query.data.split("_")[-1])
    except Exception:
        return await safe_answer_callback(query, "❌ Invalid tag-all action.", show_alert=True)
    if target_chat_id != query.message.chat.id:
        return await safe_answer_callback(query, "🔒 Invalid cross-chat tag-all action.", show_alert=True)

    class _FakeMsg:
        def __init__(self, chat, user):
            self.chat = chat
            self.from_user = user

    if not await is_admin_or_sudo(client, _FakeMsg(query.message.chat, query.from_user)):
        return await safe_answer_callback(query, "🔒 Only administrators can stop tagall!", show_alert=True)

    key = _tagall_key(client, target_chat_id)
    if ACTIVE_TAGALL.pop(key, None) is not None or ACTIVE_TAGALL.pop(target_chat_id, None) is not None:
        await safe_answer_callback(query, "🛑 Tag-all stopped!", show_alert=False)
        try:
            await query.message.edit_text("🛑 **Tag-all process rok diya gaya hai ji!** 🌸", reply_markup=None)
        except Exception:
            pass
    else:
        await safe_answer_callback(query, "ℹ️ Tag-all already finished.", show_alert=False)
