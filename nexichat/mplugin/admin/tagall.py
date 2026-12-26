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
from typing import Any, Dict, Tuple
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

from nexichat.utils.cache_utils import BoundedDict as _BoundedDict

logger = logging.getLogger(__name__)

ACTIVE_TAGALL: Dict[Tuple[int, int], object] = {}
TAGALL_LAST_RUN: Any = _BoundedDict(max_size=1000)
TAGALL_COOLDOWN_SECONDS = 30.0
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
        if not uid or not await is_owner(bot_me.id, uid, kind="id"):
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
    _now_cd = time.monotonic()
    _last_cd = TAGALL_LAST_RUN.get(tag_key, 0.0)
    if _last_cd > 0.0 and (_now_cd - _last_cd) < TAGALL_COOLDOWN_SECONDS:
        _rem_cd = max(1, int(TAGALL_COOLDOWN_SECONDS - (_now_cd - _last_cd)))
        return await safe_reply_text(message, f"⏳ **Tag-all cooldown active hai ji — `{_rem_cd}s` baad dobara try karein.**")
    TAGALL_LAST_RUN[tag_key] = _now_cd

    custom_text = get_msg_arg(message) or "Utho sabhi, gupshup ka time ho gaya! 🌸✨"
    safe_custom_text = escape_md(custom_text[:1200])
    run_token = object()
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
    ACTIVE_TAGALL[tag_key] = run_token
    try:
        status_msg = await safe_reply_text(
            message,
            "📢 **ᴛᴀɢ-ᴀʟʟ sᴛᴀʀᴛᴇᴅ...** 🌸\n__Stop karne ke liye `/cancel` likhein!__",
            reply_markup=stop_markup,
        )
    except Exception:
        if ACTIVE_TAGALL.get(tag_key) is run_token:
            ACTIVE_TAGALL.pop(tag_key, None)
        raise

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

    failed_batches = 0
    truncated_reason = ""
    try:
        _member_iter = client.get_chat_members(chat_id).__aiter__()
        while ACTIVE_TAGALL.get(tag_key) is run_token:
            try:
                member = await asyncio.wait_for(_member_iter.__anext__(), timeout=15.0)
            except StopAsyncIteration:
                break
            except asyncio.TimeoutError:
                truncated_reason = "iterator_timeout"
                logger.warning("Clone tagall member iterator timed out in %s after %s tagged.", chat_id, total_tagged)
                break
            if ACTIVE_TAGALL.get(tag_key) is not run_token:
                break
            if queued_members >= max_members:
                truncated_reason = f"member_cap ({max_members})"
                break
            scanned_raw += 1
            if scanned_raw > max_raw_scan:
                truncated_reason = "scan_cap"
                break
            if (time.monotonic() - tagall_started_ts) > 180.0:
                truncated_reason = "time_cap"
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
                        failed_batches += 1
                        consecutive_failures += 1
                        if consecutive_failures >= MAX_CONSECUTIVE_SEND_FAILURES:
                            truncated_reason = "send_failures"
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
            rem_sent = await _send_batch(tag_text, len(batch))
            if rem_sent > 0:
                total_tagged += rem_sent
            else:
                failed_batches += 1

        if ACTIVE_TAGALL.get(tag_key) is run_token:
            if truncated_reason or failed_batches > 0:
                details = []
                if truncated_reason:
                    details.append(f"stopped early: {truncated_reason}")
                if failed_batches > 0:
                    details.append(f"{failed_batches} batch(es) failed")
                await safe_reply_text(
                    message,
                    f"⚠️ **Tag-all finished partially** ({', '.join(details)}).\n"
                    f"Total **{total_tagged}** members tagged.",
                )
            else:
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
        if not uid or not await is_owner(bot_me.id, uid, kind="id"):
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
