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
import time
import logging
from typing import Dict, Tuple
from pyrogram import Client, filters
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from nexichat.utils.tg_compat import (
    escape_md,
    get_msg_arg,
    is_chat_admin_cached,
    is_group_chat,
    is_userbot_me,
    safe_answer_callback,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
)
from nexichat.mplugin.helpers import is_owner

logger = logging.getLogger(__name__)

ACTIVE_TAGALL: Dict[Tuple[int, int], object] = {}
MAX_USERBOT_TAGALL_MEMBERS = 100
MAX_BOT_TAGALL_MEMBERS = 500
MAX_CONSECUTIVE_SEND_FAILURES = 3


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if sender is group admin, clone owner, or global sudo (cached)."""
    return await is_chat_admin_cached(client, message, owner_check=is_owner)


@Client.on_message(filters.command(["tagall", "mention", "all"]))
async def tagall_command(client: Client, message: Message):
    """Mention all group members in safe batches of 5 with Anshika emojis."""
    bot_me = await safe_get_me(client)
    is_ub = bool(bot_me and is_userbot_me(bot_me))
    if is_ub:
        uid = message.from_user.id if message.from_user else 0
        if not uid or not await is_owner(bot_me.id, uid):
            return
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ **Only administrators can use tagall!** 😴")
    bot_id = getattr(bot_me, "id", 0)
    chat_id = message.chat.id
    tag_key = (bot_id, chat_id)

    if is_ub:
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            paused, _p_reason, rem_s = userbot_shield.is_paused(bot_id)
            if paused:
                return await safe_reply_text(
                    message,
                    f"🛡️ **Userbot Safety Shield active hai ({int(rem_s)}s baaki).**\n"
                    "Account safety ke liye abhi `/tagall` nahi chalaya ja sakta.",
                )
        except Exception:
            pass

    if ACTIVE_TAGALL.get(tag_key) is not None:
        return await safe_reply_text(message, "⚠️ **Ek tag-all process pehle se chal raha hai ji!**\nUse `/cancel` to stop it.")

    custom_text = get_msg_arg(message) or "Utho sabhi, gupshup ka time ho gaya! 🌸✨"
    safe_custom_text = escape_md(custom_text)[:1500]
    run_token = object()
    ACTIVE_TAGALL[tag_key] = run_token
    stop_markup = (
        None
        if is_ub
        else InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("🛑 Stop Tagging", callback_data=f"tagall_stop_{chat_id}"),
                    InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE"),
                ]
            ]
        )
    )
    status_msg = await safe_reply_text(
        message,
        "📢 **ᴛᴀɢ-ᴀʟʟ sᴛᴀʀᴛᴇᴅ...** 🌸\n__Stop karne ke liye `/cancel` likhein!__",
        reply_markup=stop_markup,
    )

    emojis = ["🌸", "✨", "💖", "🦋", "💫"]
    batch = []
    total_tagged = 0
    queued_members = 0
    scanned_raw = 0
    consecutive_failures = 0
    max_members = MAX_USERBOT_TAGALL_MEMBERS if is_ub else MAX_BOT_TAGALL_MEMBERS
    max_raw_scan = max_members * 4
    tagall_started_ts = time.monotonic()
    batch_delay = 5.0 if is_ub else 2.5

    async def _send_batch(text_payload: str, count: int) -> int:
        sent = await safe_send_message(client, chat_id, text_payload[:4096], silent_errors=True)
        return count if sent is not None else 0

    try:
        async for member in client.get_chat_members(chat_id):
            if ACTIVE_TAGALL.get(tag_key) is not run_token:
                break
            if queued_members >= max_members:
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
                    await asyncio.sleep(batch_delay)

        if batch and consecutive_failures < MAX_CONSECUTIVE_SEND_FAILURES and ACTIVE_TAGALL.get(tag_key) is run_token:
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

    bot_me = await safe_get_me(client)
    is_ub = bool(bot_me and is_userbot_me(bot_me))
    if is_ub:
        uid = message.from_user.id if message.from_user else 0
        if not uid or not await is_owner(bot_me.id, uid):
            return

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can cancel tagall!**")
    bot_id = getattr(bot_me, "id", 0)
    chat_id = message.chat.id
    tag_key = (bot_id, chat_id)

    if ACTIVE_TAGALL.pop(tag_key, None) is not None:
        await safe_reply_text(message, "🛑 **Tag-all process rok diya gaya hai ji!** 🌸")
    else:
        await safe_reply_text(message, "ℹ️ **Koi active tag-all process nahi chal raha hai!**")


@Client.on_callback_query(filters.regex(r"^tagall_stop_(-?\d+)$"))
async def tagall_stop_callback(client: Client, query: CallbackQuery):
    """One-tap inline Stop Tagging button on cloned bots."""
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

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    tag_key = (bot_id, target_chat_id)
    if ACTIVE_TAGALL.pop(tag_key, None) is not None:
        await safe_answer_callback(query, "🛑 Tag-all stopped!", show_alert=False)
        try:
            await query.message.edit_text("🛑 **Tag-all process rok diya gaya hai ji!** 🌸", reply_markup=None)
        except Exception:
            pass
    else:
        await safe_answer_callback(query, "ℹ️ Tag-all already finished.", show_alert=False)
