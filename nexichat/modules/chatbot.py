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
  Ye file Chatbot ka Main Controller hai. Yahi se decide hota hai ki user ke
  message ka reply kaise dena hai.
  
Kaise kaam karta hai?
  1. /chatbot on|off command handle karta hai.
  2. Har message type ka reply karta hai:
     - Sticker ka reply sticker se.
     - Voice note ka reply voice note se (/voice se banta hai).
     - Photo / Video / GIF ka sweet reply.
  3. Continuous Self-Learning: Group me log aapas me baat karte hain, toh ye
     unke sawal-jawab passive tareeqe se learn karke Telegram Database me save
     karti rehti hai!
  4. /voice <text> se girl voice generate karta hai.
  5. /draw <prompt> se free AI images generate karta hai.
================================================================================
"""

import os
import re
import random
import asyncio
import logging
from datetime import datetime, timedelta
from pyrogram import Client, filters
from pyrogram.enums import ChatAction, ChatMemberStatus, ChatType
from pyrogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    CallbackQuery
)

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import (
    escape_code,
    escape_md,
    get_msg_arg,
    get_msg_text,
    is_group_chat,
    safe_edit_text,
    safe_get_me,
    safe_reply_sticker,
    safe_reply_text,
    safe_send_message,
    track_task,
)
from nexichat.core.chat_flow import (
    TIMING_CONFIG,
    chat_turn_coordinator,
    deliver_edited_message_update,
    deliver_sticker_reply,
    deliver_video_or_gif_turn,
    deliver_voice_turn_reply,
    extract_ephemeral_message_context,
    extract_quoted_context,
    handle_misc_media_turn,
    mark_as_read,
    maybe_react_group_silent,
    record_group_fight_signal,
    run_media_cadence,
    send_natural_chat_reply,
    should_reply_in_group,
    should_skip_duplicate_album,
)
from nexichat.database.chatbot import (
    is_chatbot_enabled,
    set_chatbot_enabled,
    is_db_fallback_enabled,
    set_db_fallback_enabled,
    set_chatbot_mode,
    get_chatbot_mode,
    format_mode_dashboard,
    is_quality_db_reply,
    purge_low_quality_db_entries,
    record_group_observation,
    record_recent_group_message,
    save_chat_reply,
    save_sticker,
    detect_sticker_mood,
    get_mood_sticker,
    get_random_sticker,
    save_user_nickname,
    get_user_nickname,
    format_api_usage_dashboard
)
from nexichat.modules.helpers.media_gen import generate_ai_image, generate_voice_file
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user
from nexichat.modules.helpers.ai import (
    generate_conversational_response,
    calculate_love,
    get_random_shayari,
    get_random_joke,
    is_abusive,
    get_abuse_refusal,
    get_voice_reply,
    generate_voice_note_reply,
    get_photo_reply,
    generate_photo_vision_reply,
    get_video_reply,
    get_animation_reply,
    get_video_note_reply,
)

logger = logging.getLogger(__name__)

# Anti-spam flood protection
_message_counts = {}
_blocklist = {}


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin or sudo."""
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


@nexichat.on_message(filters.command(["chatbot", "chat"]))
async def chatbot_toggle_cmd(client: Client, message: Message):
    """
    Toggle or check chatbot status:
    /chatbot on -> Turn chatbot ON
    /chatbot off -> Turn chatbot OFF
    /chatbot -> Show interactive toggle menu
    """
    chat_id = message.chat.id

    if len(message.command) > 1:
        if is_group_chat(message.chat):
            if not await is_admin_or_sudo(client, message):
                return await safe_reply_text(message, "❌ **Only administrators can change chatbot settings.**")

        action = message.command[1].lower()
        if action in ["on", "enable", "yes", "true"]:
            await set_chatbot_enabled(chat_id, True)
            return await safe_reply_text(message, "🤖 **AI Chatbot is now ENABLED for this chat!** 🌸\nMain ab yahan sabhi messages, stickers aur voice notes ka reply dungi ji! 🥰")
        elif action in ["off", "disable", "no", "false"]:
            await set_chatbot_enabled(chat_id, False)
            return await safe_reply_text(message, "🛑 **AI Chatbot is now DISABLED for this chat.** 😴")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/chatbot on` or `/chatbot off`")

    enabled = await is_chatbot_enabled(chat_id)
    status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if enabled else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
            InlineKeyboardButton("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])

    chat_label = escape_md(message.chat.title or getattr(message.chat, "first_name", None) or "This Chat")
    text = (
        f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
        f"✦ **ᴄʜᴀᴛ:** {chat_label}\n"
        f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
        f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
        f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
        f"✦ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
        f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
        f"• `/ask &lt;query&gt;` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
        f"• `/love &lt;name1&gt; &lt;name2&gt;` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %\n"
        f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
        f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
    )
    await safe_reply_text(message, text, reply_markup=btn)


async def chatbot_callback_handler(client: Client, query: CallbackQuery):
    """Handles inline button clicks for enabling/disabling chatbot (delegated from callback.py)."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    if is_group_chat(query.message.chat):
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
            try:
                member = await client.get_chat_member(chat_id, user_id)
                if member.status not in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                    return await query.answer("❌ Only admins can toggle chatbot settings!", show_alert=True)
            except Exception:
                return await query.answer("❌ Admin verification failed.", show_alert=True)

    action = query.data.split("_")[1]
    if action == "enable":
        await set_chatbot_enabled(chat_id, True)
        await query.answer("Chatbot enabled!", show_alert=False)
    else:
        await set_chatbot_enabled(chat_id, False)
        await query.answer("Chatbot disabled!", show_alert=False)

    enabled = await is_chatbot_enabled(chat_id)
    status_icon = "🟢 **ᴇɴᴀʙʟᴇᴅ**" if enabled else "🔴 **ᴅɪsᴀʙʟᴇᴅ**"

    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟢 ᴇɴᴀʙʟᴇ", callback_data="cb_enable_chatbot"),
            InlineKeyboardButton("🔴 ᴅɪsᴀʙʟᴇ", callback_data="cb_disable_chatbot"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])

    chat_label = escape_md(query.message.chat.title or getattr(query.message.chat, "first_name", None) or "This Chat")
    text = (
        f"🤖 **ᴀɪ ᴄʜᴀᴛʙᴏᴛ sᴇᴛᴛɪɴɢs**\n\n"
        f"✦ **ᴄʜᴀᴛ:** {chat_label}\n"
        f"✦ **sᴛᴀᴛᴜs:** {status_icon}\n"
        f"✦ **ᴘᴇʀsᴏɴᴀ:** sᴡᴇᴇᴛ ɪɴᴅɪᴀɴ ɢɪʀʟ (ᴀɴsʜɪᴋᴀ) 🌸\n\n"
        f"ᴡʜᴇɴ ᴇɴᴀʙʟᴇᴅ, ɪ ᴡɪʟʟ ʀᴇᴘʟʏ ᴛᴏ ᴍᴇssᴀɢᴇs, ǫᴜᴇsᴛɪᴏɴs, sᴛɪᴄᴋᴇʀs ᴀɴᴅ ᴍᴇᴅɪᴀ!\n\n"
        f"✦ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/chatbot on` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏɴ\n"
        f"• `/chatbot off` - ᴛᴜʀɴ ᴄʜᴀᴛʙᴏᴛ ᴏғғ\n"
        f"• `/ask &lt;query&gt;` - ᴀsᴋ ᴀɴʏ ᴀɪ ǫᴜᴇsᴛɪᴏɴ\n"
        f"• `/love &lt;name1&gt; &lt;name2&gt;` - ʟᴏᴠᴇ ᴄᴀʟᴄᴜʟᴀᴛᴏʀ %\n"
        f"• `/shayri` - ᴘᴏᴇᴛɪᴄ sʜᴀʏᴀʀɪs\n"
        f"• `/joke` - ғᴜɴɴʏ ᴊᴏᴋᴇs"
    )
    await safe_edit_text(query.message, text, reply_markup=btn)


@nexichat.on_message(filters.command(["api", "usage", "quota"]))
async def api_usage_cmd(client: Client, message: Message):
    """
    VIP AI API Usage & Daily Quota Dashboard for Creator / Sudoers.
    Performs real-time live ping & quota diagnostics across all AI providers.
    """
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This API Quota Dashboard is reserved for the Bot Creator/Sudoers.**")

    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ & sᴇʀᴠᴇʀ ǫᴜᴏᴛᴀ ᴄʜᴇᴄᴋ...**")
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʟɪᴠᴇ ʀᴇ-ᴛᴇsᴛ & ʀᴇғʀᴇsʜ", callback_data="cb_refresh_api_usage"),
        ],
        [
            InlineKeyboardButton("🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ", callback_data="cb_mode_auto"),
            InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ", callback_data="cb_mode_api"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])
    await safe_edit_text(status_msg, dashboard_text, reply_markup=btn, fallback_message=message)


async def api_usage_callback_handler(client: Client, query: CallbackQuery):
    """Refreshes the live API usage dashboard on demand for Creator/Sudoers."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only the Creator/Sudoers can view this dashboard!", show_alert=True)

    await query.answer("🔄 Live re-testing all AI APIs...", show_alert=False)
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔄 ʟɪᴠᴇ ʀᴇ-ᴛᴇsᴛ & ʀᴇғʀᴇsʜ", callback_data="cb_refresh_api_usage"),
        ],
        [
            InlineKeyboardButton("🤖 ᴀᴜᴛᴏ ᴍᴏᴅᴇ", callback_data="cb_mode_auto"),
            InlineKeyboardButton("🗄️ ᴅᴀᴛᴀʙᴀsᴇ ᴏɴʟʏ", callback_data="cb_mode_database"),
            InlineKeyboardButton("⚡ sᴛʀɪᴄᴛ ᴀᴘɪ", callback_data="cb_mode_api"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")
        ]
    ])
    await safe_edit_text(query.message, dashboard_text, reply_markup=btn)


@nexichat.on_message(filters.command(["mode", "dbmode", "databasemode"]))
async def db_mode_cmd(client: Client, message: Message):
    """
    Owner/Sudo command to control Chatbot Reply Source:
    /mode auto -> APIs first, auto switch to Telegram/Mongo DB when limit finishes
    /mode database (or /dbmode on) -> Strictly bypass APIs; reply from DB only
    /mode api (or /dbmode off) -> Strictly use APIs only
    /mode -> Interactive mode selection dashboard
    """
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This setting is reserved for the Bot Creator/Sudoers.**")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["auto", "default"]:
            await set_chatbot_mode("auto")
            return await safe_reply_text(message, "🤖 **Chatbot Mode: AUTO (Recommended)**\nHigh-speed AI APIs will be used first. When API quotas hit limit, Telegram Cloud & MongoDB DB will be used automatically!")
        elif action in ["database", "db", "on", "enable", "yes", "true"]:
            await set_chatbot_mode("database")
            return await safe_reply_text(message, "🗄️ **Chatbot Mode: DATABASE ONLY**\nAll external APIs are bypassed! Bot will strictly search and reply from Telegram Cloud Channel and MongoDB database (0 API credits used).")
        elif action in ["api", "off", "disable", "no", "false"]:
            await set_chatbot_mode("api")
            return await safe_reply_text(message, "⚡ **Chatbot Mode: STRICT API ONLY**\nBot will strictly use Live AI APIs and will NOT fallback to database replies.")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/mode auto`, `/mode database`, or `/mode api`")

    text, btn = await format_mode_dashboard()
    await safe_reply_text(message, text, reply_markup=btn)


@nexichat.on_message(filters.command(["cleandb", "purgedb"]))
async def clean_db_cmd(client: Client, message: Message):
    """Owner/Sudo command to purge toxic, spam, duplicate, or low-quality learned DB entries."""
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")

    status_msg = await safe_reply_text(message, "🧹 **Cleaning low-quality & duplicate database records...**")
    res = await purge_low_quality_db_entries()
    summary = (
        f"✅ **Database Quality Cleanup Complete!**\n\n"
        f"• **Removed Chat Replies:** `{res.get('chatai_removed', 0)}`\n"
        f"• **Removed Q&A Entries:** `{res.get('qa_removed', 0)}`\n"
        f"• **Clean Chat Replies Kept:** `{res.get('chatai_kept', 0)}`\n"
        f"• **Clean Q&A Entries Kept:** `{res.get('qa_kept', 0)}`"
    )
    await safe_edit_text(status_msg, summary, fallback_message=message)


@nexichat.on_message(filters.command(["syncdb", "dbsync"]))
async def sync_db_cmd(client: Client, message: Message):
    """Owner/Sudo command to re-sync learned replies, Q&A, and DM chats from Telegram DB channel."""
    user_id = message.from_user.id if message.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")

    from nexichat.database.telegram_db import (
        sync_using_owner_userbot,
        sync_database_from_telegram,
        restore_from_telegram_master_index,
    )
    from nexichat.modules.clone import USER_CLONES

    status_msg = await safe_reply_text(message, "🔄 **Syncing memories from Telegram Cloud Database...**")
    idx_res = await restore_from_telegram_master_index(client)
    used_owner_ub = await sync_using_owner_userbot(USER_CLONES)
    if used_owner_ub:
        await safe_edit_text(
            status_msg,
            "✅ **Telegram Channel Sync Complete (Pinned Master Index + Owner Userbot)!**\n"
            f"• Restored Snapshot Items: `{idx_res.get('replies', 0)} replies, {idx_res.get('qa', 0)} Q&A, {idx_res.get('profiles', 0)} profiles`\n"
            "All manual Q&A, triggers, stickers, and DM chat histories are now updated in RAM & MongoDB.",
            fallback_message=message,
        )
    elif idx_res.get("index_found"):
        await safe_edit_text(
            status_msg,
            "✅ **Telegram Master Index Sync Complete!**\n"
            f"• **Snapshot Items:** `{idx_res.get('replies', 0)} replies, {idx_res.get('qa', 0)} Q&A, {idx_res.get('profiles', 0)} profiles`\n"
            f"• **Indexed Cloud Data:** `{idx_res.get('indexed_shards', 0)} topic shards, {idx_res.get('indexed_users', 0)} user threads`\n"
            "Bot read Telegram DB directly using Pinned Master Index!",
            fallback_message=message,
        )
    else:
        await sync_database_from_telegram(client)
        await safe_edit_text(
            status_msg,
            "ℹ️ **Sync Notice:**\n"
            "No pinned `#MASTER_INDEX` found yet in Telegram DB Channel (created automatically on first RAM offload / snapshot).\n"
            "MongoDB Atlas is active; connect your Owner ID Clone via `/idclone` to also pull raw message history.",
            fallback_message=message,
        )


async def mode_callback_handler(client: Client, query: CallbackQuery):
    """Handles owner/sudo callbacks to select chatbot reply mode."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

    mode_map = {
        "cb_mode_auto": "auto",
        "cb_mode_database": "database",
        "cb_mode_api": "api"
    }
    target_mode = mode_map.get(query.data, "auto")
    await set_chatbot_mode(target_mode)
    await query.answer(f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

    text, btn = await format_mode_dashboard()
    await safe_edit_text(query.message, text, reply_markup=btn)


async def dbmode_callback_handler(client: Client, query: CallbackQuery):
    """Handles legacy callbacks to toggle Database Fallback mode."""
    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await query.answer("❌ Only Creator/Sudoers can change this!", show_alert=True)

    action = query.data.split("_")[-1]
    is_en = (action == "enable")
    await set_chatbot_mode("auto" if is_en else "api")
    await query.answer("✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

    text, btn = await format_mode_dashboard()
    await safe_edit_text(query.message, text, reply_markup=btn)


@nexichat.on_message(filters.command(["ask", "ai", "gemini", "gpt", "chatgpt"]))
async def ask_ai_command(client: Client, message: Message):
    """Ask AI any question directly via command with animated typing effect."""
    arg_q = get_msg_arg(message)
    reply_q = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    query = arg_q or reply_q
    if not query:
        return await safe_reply_text(
            message,
            "💡 **Usage:** `/ask &lt;your question&gt;` or reply to a message with `/ask`\n\n"
            "**Example:** `/ask who is cm of bihar`\n"
            "**Example:** `/ask how day is long`"
        )

    user_name = message.from_user.first_name if message.from_user else "Friend"
    user_id = message.from_user.id if message.from_user else None

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ...** 🌸", quote=True)

    response = await generate_conversational_response(query, user_name, is_question_mode=True, client=client, user_id=user_id)

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
        if status_msg:
            await safe_edit_text(status_msg, "💭 **sᴏᴄʜ ʀᴀʜɪ ʜᴏᴏɴ...** ✨")
        await asyncio.sleep(0.5)
    except Exception:
        pass
    await safe_edit_text(status_msg, response, fallback_message=message)


@nexichat.on_message(filters.command(["love", "crush"]))
async def love_command(client: Client, message: Message):
    """Calculate love compatibility percentage with typing animation."""
    if len(message.command) < 3:
        return await safe_reply_text(
            message,
            "❤️ **Usage:** `/love &lt;Name1&gt; &lt;Name2&gt;`\n\n"
            "**Example:** `/love Rahul Anshika`",
            quote=True
        )

    name1 = escape_md(message.command[1])
    name2 = escape_md(message.command[2])

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "❤️ **ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ ʟᴏᴠᴇ...** 🔮", quote=True)
    await asyncio.sleep(0.7)
    result = calculate_love(name1, name2)
    await safe_edit_text(status_msg, result, fallback_message=message)


@nexichat.on_message(filters.command(["shayri", "shayari"]))
async def shayari_command(client: Client, message: Message):
    """Get a random poetic shayari with typing animation."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ sʜᴀʏᴀʀɪ...** 🌸", quote=True)
    await asyncio.sleep(0.6)
    shayari = get_random_shayari()
    await safe_edit_text(status_msg, shayari, fallback_message=message)


@nexichat.on_message(filters.command(["joke", "jokes"]))
async def joke_command(client: Client, message: Message):
    """Get a random funny joke with typing animation."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ ᴊᴏᴋᴇ...** 😂", quote=True)
    await asyncio.sleep(0.6)
    joke = get_random_joke()
    await safe_edit_text(status_msg, joke, fallback_message=message)


@nexichat.on_message(filters.command(["draw", "imagine", "art", "gen"]))
async def draw_command(client: Client, message: Message):
    """Generate high-quality AI image from prompt."""
    arg_p = get_msg_arg(message)
    reply_p = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    prompt = arg_p or reply_p
    if not prompt:
        return await safe_reply_text(
            message,
            "🎨 **Usage:** `/draw &lt;your prompt&gt;`\n\n"
            "**Example:** `/draw cute anime girl with flowers`\n"
            "**Example:** `/draw cyberpunk lord shiva 4k`"
        )

    try:
        await client.send_chat_action(message.chat.id, ChatAction.UPLOAD_PHOTO)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "🎨 **ɢᴇɴᴇʀᴀᴛɪɴɢ ʏᴏᴜʀ ᴀɪ ᴀʀᴛ...** ✨\n__Please wait 5-10 seconds...__ ⏳")

    img_path = await asyncio.to_thread(generate_ai_image, prompt)
    if not img_path or not os.path.exists(img_path):
        return await safe_edit_text(status_msg, "❌ Image generate nahi ho payi ji, please dusra prompt try karein!", fallback_message=message)

    try:
        me = await safe_get_me(client)
        await message.reply_photo(
            photo=img_path,
            caption=(
                f"🎨 **ᴀɪ ɢᴇɴᴇʀᴀᴛᴇᴅ ᴀʀᴛ**\n\n"
                f"• **ᴘʀᴏᴍᴘᴛ:** `{escape_code(prompt)}`\n"
                f"• **ɢᴇɴᴇʀᴀᴛᴇᴅ ʙʏ:** {me.mention if (me and getattr(me, 'mention', None)) else 'VIP AI'}\n"
                f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 👑"
            )
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Failed to send drawn photo: {e}")
        await safe_edit_text(status_msg, "❌ Photo upload nahi ho saki ji!", fallback_message=message)
    finally:
        if img_path and os.path.exists(img_path):
            try:
                os.remove(img_path)
            except Exception:
                pass


@nexichat.on_message(filters.command(["voice", "tts", "speak"]))
async def voice_command(client: Client, message: Message):
    """Generate a sweet girl voice note (.mp3) from text."""
    arg_t = get_msg_arg(message)
    reply_t = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    text = arg_t or reply_t
    if not text:
        return await safe_reply_text(
            message,
            "🎤 **Usage:** `/voice &lt;your text&gt;` or reply to a message with `/voice`\n\n"
            "**Example:** `/voice Namaste ji, kaise ho aap?`"
        )

    try:
        await client.send_chat_action(message.chat.id, ChatAction.RECORD_AUDIO)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "🎤 **ʀᴇᴄᴏʀᴅɪɴɢ ᴠᴏɪᴄᴇ ɴᴏᴛᴇ...** 🌸")

    voice_path = await asyncio.to_thread(generate_voice_file, text)
    if not voice_path or not os.path.exists(voice_path):
        return await safe_edit_text(status_msg, "❌ Voice note generate nahi ho paya ji, please thodi der baad try karein!", fallback_message=message)

    try:
        await message.reply_voice(
            voice=voice_path,
            caption="🎤 __Anshika Voice Note__ 🌸",
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        logger.error(f"Failed to send voice note: {e}")
        await safe_edit_text(status_msg, "❌ Voice note send nahi ho saka ji!", fallback_message=message)
    finally:
        if voice_path and os.path.exists(voice_path):
            try:
                os.remove(voice_path)
            except Exception:
                pass


@nexichat.on_message(filters.command(["setname", "nickname", "myname"]))
async def setname_command(client: Client, message: Message):
    """Set custom nickname so the bot addresses the user by this name."""
    new_name = get_msg_arg(message)
    if not new_name:
        return await safe_reply_text(
            message,
            "🏷️ **Usage:** `/setname &lt;your nickname&gt;`\n\n"
            "**Example:** `/setname Vicky`"
        )

    if not message.from_user:
        return await safe_reply_text(message, "❌ **Only personal users can set a nickname.**")

    await save_user_nickname(message.from_user.id, new_name)
    await safe_reply_text(message, f"🌸 **Maine yaad kar liya ji!** 🥰\nAb se main aapko **{escape_md(new_name)}** bulaungi! ✨")


_NICK_STOPWORDS = {
    "baby", "babu", "shona", "yaar", "yrr", "later", "soon", "back",
    "please", "pls", "bro", "dude", "dost", "ji", "friend", "dear", "maybe", "now"
}


# Automatic conversational listener for ALL media types
@nexichat.on_message(
    (filters.incoming & (filters.group | filters.private)),
    group=3
)
async def auto_chatbot_listener(client: Client, message: Message):
    """
    Conversational girl listener (group=3, after security=1 and afk=2):
    - Replies in private chats automatically.
    - Replies in groups when chatbot is enabled!
    - Handles text, stickers (with sticker), voice notes, photos, videos, GIFs!
    """
    global _message_counts, _blocklist

    if not message.from_user:
        return

    # 1. Strictly ignore any bot messages
    if getattr(message.from_user, "is_bot", False):
        return

    # 2. Ignore messages sent via inline bots
    if getattr(message, "via_bot", None):
        return

    # 3. Ignore own messages
    me = await safe_get_me(client)
    if me and message.from_user.id == me.id:
        return

    # 4. Ignore cloned bots or userbots running on this system
    try:
        from nexichat.modules.clone import CLONES, USER_CLONES
        if message.from_user.id in CLONES or message.from_user.id in USER_CLONES:
            return
    except Exception:
        pass

    # 5. In groups: if message was a reply to another bot (and not to our bot), do not reply
    if is_group_chat(message.chat):
        if (
            message.reply_to_message
            and message.reply_to_message.from_user
            and getattr(message.reply_to_message.from_user, "is_bot", False)
            and me
            and message.reply_to_message.from_user.id != me.id
        ):
            return

    # Ignore animated dice and game triggers so games module processes them
    if getattr(message, "dice", None):
        return

    # Ignore bot commands so commands are handled by their own handlers
    raw_text = get_msg_text(message)
    if raw_text.startswith(("/", "!", ".")) or raw_text.lower().strip() in ["dice", "roll", "dart", "basket", "football", "slot", "bowling"]:
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    current_time = datetime.now()

    # Track served entities & log to Telegram DB
    is_private = (message.chat.type == ChatType.PRIVATE)
    if is_private:
        await add_served_user(user_id, client=client, user=message.from_user)
    else:
        await add_served_chat(chat_id, client=client, chat=message.chat)

    # Check if chatbot is enabled for this chat before flood / DB lookups
    if not await is_chatbot_enabled(chat_id):
        return

    # Clean expired blocks and stale message counts per (chat_id, user_id)
    flood_key = (chat_id, user_id)
    _blocklist = {k: t for k, t in _blocklist.items() if t > current_time}
    if len(_message_counts) > 200:
        _message_counts = {
            k: data for k, data in _message_counts.items()
            if (current_time - data["last_time"]).total_seconds() < 20
        }
    if flood_key in _blocklist:
        return

    # Anti-spam flood check: Max 15 in private chats, 7 in groups per 10s
    flood_threshold = 15 if is_private else 7
    if flood_key not in _message_counts:
        _message_counts[flood_key] = {"count": 1, "last_time": current_time}
    else:
        diff = (current_time - _message_counts[flood_key]["last_time"]).total_seconds()
        if diff <= 10:
            _message_counts[flood_key]["count"] += 1
        else:
            _message_counts[flood_key] = {"count": 1, "last_time": current_time}

        if _message_counts[flood_key]["count"] >= flood_threshold:
            _blocklist[flood_key] = current_time + timedelta(seconds=8)
            _message_counts.pop(flood_key, None)
            warn_text = "arey thoda aaram se bhejo na ek sath itne msg 😅"
            if is_private:
                await safe_send_message(client, chat_id, warn_text, silent_errors=True)
            else:
                await safe_reply_text(
                    message,
                    f"arey {message.from_user.mention} thoda aaram se bhejo na ek sath 😅",
                    quote=True,
                    silent_errors=True,
                )
            return

    saved_name = await get_user_nickname(user_id)
    user_name = saved_name or message.from_user.first_name or "Friend"
    bot_id = getattr(me, "id", 0) or 0
    bot_username = (getattr(me, "username", None) or "").lower()

    is_mentioned = bool(bot_username and re.search(rf"@{re.escape(bot_username)}\b", raw_text, re.IGNORECASE))
    replied_msg = getattr(message, "reply_to_message", None)
    replied_u = getattr(replied_msg, "from_user", None) if replied_msg else None
    is_reply_to_bot = bool(replied_u and bot_id and getattr(replied_u, "id", None) == bot_id)

    # Passive self-learning across ALL group chats + Smart Single-Human Focus Group Gate
    if not is_private:
        if raw_text.strip():
            track_task(
                record_group_observation(
                    chat_id,
                    user_id,
                    raw_text,
                    user_name=user_name,
                    username=getattr(message.from_user, "username", "") or "",
                    bot_id=bot_id,
                    reply_to_user_id=getattr(replied_u, "id", None),
                    reply_to_user_name=getattr(replied_u, "first_name", "") or "",
                    reply_to_is_bot=bool(getattr(replied_u, "is_bot", False)),
                    reply_to_text=get_msg_text(replied_msg) if replied_msg else "",
                    client=client,
                    allow_learn=True,
                    abusive_check=is_abusive,
                    is_owner_sender=(user_id == int(OWNER_ID)),
                ),
                name="passive_group_obs",
            )
        record_group_fight_signal(bot_id, chat_id, raw_text, is_abusive_fn=is_abusive)
        if replied_u and not getattr(replied_u, "is_bot", False) and replied_u.id != bot_id and replied_u.id != user_id:
            if not is_mentioned:
                return
        bot_first_name = getattr(me, "first_name", None) or "anshika"
        if not should_reply_in_group(
            bot_id,
            chat_id,
            raw_text,
            is_reply_to_bot=is_reply_to_bot,
            is_mentioned=is_mentioned,
            bot_name=bot_first_name,
        ):
            if raw_text:
                track_task(maybe_react_group_silent(client, message, raw_text, bot_id=bot_id), name="grp_silent_react")
            return

    if should_skip_duplicate_album(message, bot_id=bot_id):
        return

    # ========================================================
    # 1. HANDLE STICKERS (Serialized turn + mood-matched sticker reply)
    # ========================================================
    if getattr(message, "sticker", None):
        reply_hint = get_msg_text(getattr(message, "reply_to_message", None)) or ""
        stk_mood = detect_sticker_mood(reply_hint or (getattr(message.sticker, "emoji", None) or ""))
        await save_sticker(message.sticker.file_id, client=client, bot_id=bot_id, mood=stk_mood)
        reply_stk = get_mood_sticker(
            reply_hint or (getattr(message.sticker, "emoji", None) or ""),
            fallback=message.sticker.file_id,
            bot_id=bot_id,
            exclude_file_id=message.sticker.file_id,
        )

        async def _handle_sticker():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=reply_hint)
            if reply_stk:
                try:
                    await client.send_chat_action(chat_id, ChatAction.CHOOSE_STICKER)
                    choose_s = 0.02 if float(TIMING_CONFIG.get("typing_min", 5.5)) < 0.5 else random.uniform(2.2, 4.0)
                    await asyncio.sleep(choose_s)
                    if await deliver_sticker_reply(client, message, reply_stk):
                        return
                except Exception:
                    try:
                        if is_private:
                            await message.copy(chat_id)
                        else:
                            await message.copy(chat_id, reply_to_message_id=message.id)
                        return
                    except Exception:
                        pass
            await send_natural_chat_reply(client, message, "hehe cute sticker hai ye", skip_read_wait=True)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_sticker, bot_id=bot_id)
        return

    # ========================================================
    # 2. HANDLE VOICE NOTES & AUDIO (Whisper listen + natural reply)
    # ========================================================
    if getattr(message, "voice", None) or getattr(message, "audio", None):
        async def _handle_voice():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=raw_text)
            v_reply = await generate_voice_note_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                chat_id=None if is_private else chat_id,
            )
            await deliver_voice_turn_reply(client, message, v_reply, user_id=user_id, bot_id=bot_id)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_voice, bot_id=bot_id)
        return

    # ========================================================
    # 3. HANDLE PHOTOS (Gemini Vision + caption fallback, zero essays)
    # ========================================================
    if getattr(message, "photo", None):
        async def _handle_photo():
            await run_media_cadence(client, message, bot_id=bot_id, text_hint=raw_text or "cute")
            p_reply = await generate_photo_vision_reply(
                client,
                message,
                user_name,
                user_id=user_id,
                chat_id=None if is_private else chat_id,
            )
            await send_natural_chat_reply(client, message, p_reply, skip_read_wait=True)

        await chat_turn_coordinator.process_media_turn(client, message, _handle_photo, bot_id=bot_id)
        return

    # ========================================================
    # 4. HANDLE VIDEOS (15% mood sticker-only or natural text)
    # ========================================================
    if getattr(message, "video", None):
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_video_reply(), bot_id=bot_id, caption_hint=raw_text),
            bot_id=bot_id,
        )
        return

    # ========================================================
    # 5. HANDLE ANIMATIONS / GIFS & VIDEO NOTES
    # ========================================================
    if getattr(message, "video_note", None):
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_video_note_reply(), bot_id=bot_id, caption_hint="video note"),
            bot_id=bot_id,
        )
        return

    if getattr(message, "animation", None):
        await chat_turn_coordinator.process_media_turn(
            client,
            message,
            lambda: deliver_video_or_gif_turn(client, message, get_animation_reply(), bot_id=bot_id, caption_hint=raw_text),
            bot_id=bot_id,
        )
        return

    if await handle_misc_media_turn(client, message, raw_text, bot_id=bot_id):
        return

    # ========================================================
    # 6. HANDLE TEXT MESSAGES (Debounced & unquoted in DM)
    # ========================================================
    if not message.text:
        return

    clean_text = message.text
    if bot_username:
        clean_text = re.sub(rf"@{re.escape(bot_username)}\b", "", clean_text, flags=re.IGNORECASE).strip()

    if not clean_text:
        clean_text = "hello"

    async def _build_reply(merged_text: str, latest_msg: Message) -> str:
        cur_name = user_name
        name_match = re.search(r"\b(?:mera naam|my name is)\s+([a-zA-Z\u0900-\u097F]+)\b", merged_text, re.IGNORECASE)
        if not name_match:
            name_match = re.search(r"\bcall me\s+([A-Z][a-zA-Z\u0900-\u097F]{1,18})\b", merged_text)
        if name_match:
            extracted = name_match.group(1).strip()
            if 2 <= len(extracted) <= 20 and extracted.lower() not in _NICK_STOPWORDS and not is_abusive(extracted):
                await save_user_nickname(user_id, extracted)
                cur_name = extracted.title()

        if is_abusive(merged_text):
            return get_abuse_refusal()

        try:
            quoted_ctx = extract_ephemeral_message_context(latest_msg)
            response_text = await generate_conversational_response(
                merged_text,
                cur_name,
                client=client,
                user_id=user_id,
                chat_id=None if is_private else chat_id,
                quoted_context=quoted_ctx,
            )
            final_resp = response_text or "hii kya chal raha hai aaj"
            if not is_private:
                record_recent_group_message(chat_id, getattr(me, "first_name", None) or "Anshika", final_resp, bot_id=bot_id)
            return final_resp
        except Exception as e:
            logger.error(f"Error generating conversational reply: {e}", exc_info=True)
            return "hii kaise ho ap"

    await chat_turn_coordinator.process_text_turn(
        client,
        message,
        clean_text,
        _build_reply,
        bot_id=bot_id,
    )


async def auto_edited_chatbot_listener(client: Client, message: Message):
    """Update pending DM draft when user edits a typo before reply generation starts."""
    if not message.from_user or getattr(message.from_user, "is_bot", False):
        return
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", 0) or 0
    if me and message.from_user.id == bot_id:
        return
    await deliver_edited_message_update(client, message, get_msg_text(message), bot_id=bot_id)


if hasattr(nexichat, "on_edited_message"):
    auto_edited_chatbot_listener = nexichat.on_edited_message(
        (filters.private | filters.group),
        group=3,
    )(auto_edited_chatbot_listener)
