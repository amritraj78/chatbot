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

from nexichat.utils.cache_utils import LoopLockRegistry, BoundedDict
from nexichat.utils.secret_guard import redact_secrets
import os
import re
import asyncio
import time
import logging
from typing import Any, Dict
from datetime import datetime, timedelta, timezone
_IST_CB_TZ = timezone(timedelta(hours=5, minutes=30))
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
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    escape_code,
    escape_md,
    get_msg_arg,
    get_msg_text,
    is_bot_or_automated_sender,
    is_group_chat,
    is_group_directed_to_other_bot,
    is_message_mentioning_bot,
    is_instance_leader_for_reply,
    check_clone_pair_loop_guard,
    claim_incoming_message_once,
    detect_mention_reason,
    hash_log_id,
    log_clone_identity_once,
    log_gate_pass,
    log_gate_reject,
    safe_edit_text,
    is_userbot_me,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
    track_task,
)
from nexichat.ai.chat_flow import (
    build_api_usage_markup,
    build_chatbot_settings_payload,
    chat_turn_coordinator,
    deliver_ask_response,
    deliver_edited_message_update,
    extract_ephemeral_message_context,
    handle_ai_info_command,
    handle_forget_command,
    handle_business_connection_update,
    handle_deleted_business_messages,
    handle_incoming_media_message,
    handle_inspect_command,
    handle_memory_status_command,
    handle_secretary_command,
    handle_teach_command,
    maybe_react_group_silent,
    record_business_owner_takeover_if_outgoing,
    record_group_fight_signal,
    resolve_business_secretary_prompt,
    should_process_business_message,
    should_reply_in_group,
    should_skip_duplicate_album,
)
from nexichat.database.chatbot import (
    is_chatbot_enabled,
    set_chatbot_enabled,
    get_chatbot_mode,
    set_chatbot_mode,
    format_mode_dashboard,
    purge_low_quality_db_entries,
    record_group_observation,
    record_recent_group_message,
    record_timeline_event_async,
    save_user_nickname,
    get_user_nickname,
    format_api_usage_dashboard
)
from nexichat.utils.media_gen import generate_ai_image
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user
from nexichat.ai.engine import (
    generate_conversational_response,
    get_random_shayari,
    get_random_joke,
    is_abusive,
    get_abuse_refusal,
)

logger = logging.getLogger(__name__)

# Anti-spam flood protection
_message_counts = BoundedDict(max_size=2000)
_blocklist = BoundedDict(max_size=2000)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin or sudo."""
    if not message.from_user:
        if message.sender_chat and message.chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    if user_id in SUDOERS or (int(OWNER_ID) > 0 and user_id > 0 and user_id == int(OWNER_ID)):
        return True

    if is_group_chat(message.chat):
        try:
            member = await asyncio.wait_for(client.get_chat_member(message.chat.id, user_id), timeout=8.0)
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
    if not getattr(message, "chat", None):
        return
    chat_id = message.chat.id

    if len(message.command) > 1:
        if is_group_chat(message.chat):
            if not await is_admin_or_sudo(client, message):
                return await safe_reply_text(message, "❌ **Only administrators can change chatbot settings.**")

        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_chatbot_enabled(chat_id, True)
            uid = message.from_user.id if message.from_user else 0
            if uid in SUDOERS or (int(OWNER_ID) > 0 and uid > 0 and uid == int(OWNER_ID)):
                await set_chatbot_mode("auto")
                return await safe_reply_text(message, "⚡ **AI Chatbot Mode: AUTO (Recommended)** 🌸\nChatbot ON hai aur smart AI + DB auto-fallback active hai! 🥰")
            cur_mode = (await get_chatbot_mode() or "auto").upper()
            return await safe_reply_text(message, f"🤖 **AI Chatbot is now ENABLED for this chat!** 🌸\nCurrent global mode: `{cur_mode}` (global mode changes require Owner/Sudo).")
        elif action in ["on", "enable", "yes", "true"]:
            await set_chatbot_enabled(chat_id, True)
            return await safe_reply_text(message, "🤖 **AI Chatbot is now ENABLED for this chat!** 🌸\nMain ab yahan sabhi messages, stickers aur voice notes ka reply dungi ji! 🥰")
        elif action in ["off", "disable", "no", "false"]:
            await set_chatbot_enabled(chat_id, False)
            return await safe_reply_text(message, "🛑 **AI Chatbot is now DISABLED for this chat.** 😴")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/chatbot on` or `/chatbot off`")

    enabled = await is_chatbot_enabled(chat_id)
    chat_label = escape_md(message.chat.title or getattr(message.chat, "first_name", None) or "This Chat")
    text, btn_markup = build_chatbot_settings_payload(
        chat_label,
        enabled,
        button_cls=InlineKeyboardButton,
        markup_cls=InlineKeyboardMarkup,
    )
    _me_chk = await safe_get_me(client)
    btn = None if is_userbot_me(_me_chk) else btn_markup
    sent = await safe_reply_text(message, text, reply_markup=btn)
    if sent and btn and getattr(message, "from_user", None):
        from nexichat.modules.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


async def chatbot_callback_handler(client: Client, query: CallbackQuery):
    """Handles inline button clicks for enabling/disabling chatbot (delegated from callback.py)."""
    if not query.message or not getattr(query.message, "chat", None):
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    if is_group_chat(query.message.chat):
        if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
            try:
                member = await asyncio.wait_for(client.get_chat_member(chat_id, user_id), timeout=8.0)
                if member.status not in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                    return await safe_answer_callback(query, "❌ Only admins can toggle chatbot settings!", show_alert=True)
            except Exception:
                return await safe_answer_callback(query, "❌ Admin verification failed.", show_alert=True)

    _cb_parts = (query.data or "").split("_")
    if len(_cb_parts) < 2:
        return await safe_answer_callback(query, "Invalid action.", show_alert=True)
    action = _cb_parts[1]
    if action == "enable":
        await set_chatbot_enabled(chat_id, True)
        await safe_answer_callback(query, "Chatbot enabled!", show_alert=False)
    else:
        await set_chatbot_enabled(chat_id, False)
        await safe_answer_callback(query, "Chatbot disabled!", show_alert=False)

    enabled = await is_chatbot_enabled(chat_id)
    chat_label = escape_md(query.message.chat.title or getattr(query.message.chat, "first_name", None) or "This Chat")
    text, btn = build_chatbot_settings_payload(
        chat_label,
        enabled,
        button_cls=InlineKeyboardButton,
        markup_cls=InlineKeyboardMarkup,
    )
    await safe_edit_text(query.message, text, reply_markup=btn)


@nexichat.on_message(filters.command(["api", "usage", "quota"]))
async def api_usage_cmd(client: Client, message: Message):
    """
    VIP AI API Usage & Daily Quota Dashboard for Creator / Sudoers.
    Performs real-time live ping & quota diagnostics across all AI providers.
    """
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This API Quota Dashboard is reserved for the Bot Creator/Sudoers.**")

    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ & sᴇʀᴠᴇʀ ǫᴜᴏᴛᴀ ᴄʜᴇᴄᴋ...**")
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = build_api_usage_markup(button_cls=InlineKeyboardButton, markup_cls=InlineKeyboardMarkup)
    sent = await safe_edit_text(status_msg, dashboard_text, reply_markup=btn, fallback_message=message) or status_msg
    if sent and btn and getattr(message, "from_user", None):
        from nexichat.modules.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


async def api_usage_callback_handler(client: Client, query: CallbackQuery):
    """Refreshes the live API usage dashboard on demand for Creator/Sudoers."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_answer_callback(query, "❌ Only the Creator/Sudoers can view this dashboard!", show_alert=True)

    await safe_answer_callback(query, "🔄 Live re-testing all AI APIs...", show_alert=False)
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = build_api_usage_markup(button_cls=InlineKeyboardButton, markup_cls=InlineKeyboardMarkup)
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
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This setting is reserved for the Bot Creator/Sudoers.**")

    if len(message.command) > 1:
        action = message.command[1].lower()
        if action in ["auto", "default"]:
            if not await set_chatbot_mode("auto"):
                return await safe_reply_text(message, "❌ **Failed to persist mode change to database. Please retry.**")
            return await safe_reply_text(message, "🤖 **Chatbot Mode: AUTO (Recommended)**\nHigh-speed AI APIs will be used first. When API quotas hit limit, Telegram Cloud & MongoDB DB will be used automatically!")
        elif action in ["database", "db", "on", "enable", "yes", "true"]:
            if not await set_chatbot_mode("database"):
                return await safe_reply_text(message, "❌ **Failed to persist mode change to database. Please retry.**")
            return await safe_reply_text(message, "🗄️ **Chatbot Mode: DATABASE ONLY**\nAll external APIs are bypassed! Bot will strictly search and reply from Telegram Cloud Channel and MongoDB database (0 API credits used).")
        elif action in ["api", "off", "disable", "no", "false"]:
            if not await set_chatbot_mode("api"):
                return await safe_reply_text(message, "❌ **Failed to persist mode change to database. Please retry.**")
            return await safe_reply_text(message, "⚡ **Chatbot Mode: STRICT API ONLY**\nBot will strictly use Live AI APIs and will NOT fallback to database replies.")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/mode auto`, `/mode database`, or `/mode api`")

    text, btn = await format_mode_dashboard()
    sent = await safe_reply_text(message, text, reply_markup=btn)
    if sent and btn and getattr(message, "from_user", None):
        from nexichat.modules.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


_db_maint_locks = LoopLockRegistry()


@nexichat.on_message(filters.command(["cleandb", "purgedb"]))
async def clean_db_cmd(client: Client, message: Message):
    """Owner/Sudo command to purge toxic, spam, duplicate, or low-quality learned DB entries."""
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")

    mlock = _db_maint_locks.get_lock("db_maint")
    if mlock.locked():
        return await safe_reply_text(message, "⏳ **A database maintenance operation (`/cleandb` or `/syncdb`) is already running. Please wait.**")
    async with mlock:
        status_msg = await safe_reply_text(message, "🧹 **Cleaning low-quality & duplicate database records...**")
        try:
            res = await asyncio.wait_for(purge_low_quality_db_entries(), timeout=90.0)
        except asyncio.TimeoutError:
            await safe_edit_text(status_msg, "⏱️ **Database cleanup timed out after 90s.** Please try again later.", fallback_message=message)
            return
        except Exception as _cerr:
            await safe_edit_text(status_msg, f"❌ **Database cleanup failed:** `{escape_code(redact_secrets(str(_cerr)))}`", fallback_message=message)
            return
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
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")

    from nexichat.database.telegram_db import (
        sync_using_owner_userbot,
        sync_database_from_telegram,
        restore_from_telegram_master_index,
    )
    from nexichat.modules.clones.clone import USER_CLONES

    mlock = _db_maint_locks.get_lock("db_maint")
    if mlock.locked():
        return await safe_reply_text(message, "⏳ **A database maintenance operation (`/cleandb` or `/syncdb`) is already running. Please wait.**")
    async with mlock:
        status_msg = await safe_reply_text(message, "🔄 **Syncing memories from Telegram Cloud Database...**")
        try:
            idx_res = await asyncio.wait_for(restore_from_telegram_master_index(client), timeout=90.0)
            used_owner_ub = await asyncio.wait_for(sync_using_owner_userbot(USER_CLONES), timeout=90.0)
            if not used_owner_ub and not idx_res.get("index_found"):
                await asyncio.wait_for(sync_database_from_telegram(client), timeout=90.0)
        except asyncio.TimeoutError:
            await safe_edit_text(status_msg, "⏱️ **Telegram Cloud Database sync timed out after 90s.** Please try again later.", fallback_message=message)
            return
        except Exception as _serr:
            await safe_edit_text(status_msg, f"❌ **Database sync failed:** `{escape_code(redact_secrets(str(_serr)))}`", fallback_message=message)
            return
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
            f"• **14-Day Cloud Timeline:** `{idx_res.get('tl_buckets', 0)} buckets, {idx_res.get('tl_turns', 0)} turns restored`\n"
            f"• **Indexed Cloud Data:** `{idx_res.get('indexed_shards', 0)} topic shards, {idx_res.get('indexed_users', 0)} user threads`\n"
            "Bot read Telegram DB directly using Pinned Master Index!",
            fallback_message=message,
        )
    else:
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
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

    mode_map = {
        "cb_mode_auto": "auto",
        "cb_mode_database": "database",
        "cb_mode_api": "api"
    }
    if query.data not in mode_map:
        return await safe_answer_callback(query, "❌ Invalid mode selection.", show_alert=True)
    target_mode = mode_map[query.data]
    if not await set_chatbot_mode(target_mode):
        return await safe_answer_callback(query, "❌ Failed to persist mode change to database. Please retry.", show_alert=True)
    await safe_answer_callback(query, f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

    text, btn = await format_mode_dashboard()
    await safe_edit_text(query.message, text, reply_markup=btn)


async def dbmode_callback_handler(client: Client, query: CallbackQuery):
    """Handles legacy callbacks to toggle Database Fallback mode."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change this!", show_alert=True)

    action = query.data.split("_")[-1]
    is_en = (action == "enable")
    if not await set_chatbot_mode("auto" if is_en else "api"):
        return await safe_answer_callback(query, "❌ Failed to persist mode change to database. Please retry.", show_alert=True)
    await safe_answer_callback(query, "✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

    text, btn = await format_mode_dashboard()
    await safe_edit_text(query.message, text, reply_markup=btn)


@nexichat.on_message(filters.command(["ask", "ai", "gemini", "gpt", "chatgpt"]))
async def ask_ai_command(client: Client, message: Message):
    """Ask AI any question directly via command with animated typing effect."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    arg_q = get_msg_arg(message)
    reply_q = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    query = arg_q or reply_q
    if not query:
        return await safe_reply_text(
            message,
            "💡 **Usage:** `/ask <your question>` or reply to a message with `/ask`\n\n"
            "**Example:** `/ask who is cm of bihar`\n"
            "**Example:** `/ask how day is long`"
        )

    await deliver_ask_response(client, message, query, ai_fn=generate_conversational_response)


from nexichat.utils.shared_chat_commands import (
    build_chat_fun_kb as _chat_fun_kb,  # noqa: F401
    safe_chat_fun_kb as _safe_chat_fun_kb,  # noqa: F401
    run_fun_text_command as _run_fun_text_command,
    run_setname_command as _run_setname_command,
)


@nexichat.on_message(filters.command(["shayri", "shayari"]))
async def shayari_command(client: Client, message: Message):
    """Get a random poetic shayari with typing animation."""
    await _run_fun_text_command(
        client,
        message,
        kind="shayari",
        status_text="✍️ **ᴛʏᴘɪɴɢ sʜᴀʏᴀʀɪ...** 🌸",
        fetch_fn=get_random_shayari,
    )


@nexichat.on_message(filters.command(["joke", "jokes"]))
async def joke_command(client: Client, message: Message):
    """Get a random funny joke with typing animation."""
    await _run_fun_text_command(
        client,
        message,
        kind="joke",
        status_text="✍️ **ᴛʏᴘɪɴɢ ᴊᴏᴋᴇ...** 😂",
        fetch_fn=get_random_joke,
    )


_DRAW_COOLDOWN: dict = {}


@nexichat.on_message(filters.command(["draw", "imagine", "art", "gen"]))
async def draw_command(client: Client, message: Message):
    """Generate high-quality AI image from prompt."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    arg_p = get_msg_arg(message)
    reply_p = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    raw_prompt = (arg_p or reply_p).strip()
    if raw_prompt:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(raw_prompt):
            from nexichat.ai.chat_flow import send_immediate_crisis_reply
            _draw_me = await safe_get_me(client)
            await send_immediate_crisis_reply(
                client,
                message,
                raw_prompt,
                bot_id=getattr(_draw_me, "id", 0) or 0,
                is_private=(getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE),
            )
            return
    prompt = raw_prompt[:400]
    if not prompt:
        return await safe_reply_text(
            message,
            "🎨 **Usage:** `/draw <your prompt>`\n\n"
            "**Example:** `/draw cute anime girl with flowers`\n"
            "**Example:** `/draw cyberpunk lord shiva 4k`"
        )
    if is_abusive(prompt):
        return await safe_reply_text(message, get_abuse_refusal())

    _draw_uid = message.from_user.id if message.from_user else (message.chat.id if message.chat else 0)
    _now_draw = time.monotonic()
    if _draw_uid and (_now_draw - _DRAW_COOLDOWN.get(_draw_uid, 0.0)) < 10.0:
        return await safe_reply_text(message, "⏳ **Thoda ruk jao ji, 10s baad next image draw karo!** 🎨")
    if _draw_uid:
        if len(_DRAW_COOLDOWN) > 500:
            _DRAW_COOLDOWN.pop(next(iter(_DRAW_COOLDOWN)), None)
        _DRAW_COOLDOWN[_draw_uid] = _now_draw

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.UPLOAD_PHOTO), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "🎨 **ɢᴇɴᴇʀᴀᴛɪɴɢ ʏᴏᴜʀ ᴀɪ ᴀʀᴛ...** ✨\n__Please wait 5-10 seconds...__ ⏳")

    _gen_task = asyncio.ensure_future(asyncio.to_thread(generate_ai_image, prompt))
    try:
        img_path = await asyncio.wait_for(asyncio.shield(_gen_task), timeout=45.0)
    except asyncio.TimeoutError:
        img_path = None

        def _cleanup_orphan_draw(_fut):
            if _fut.cancelled():
                return
            try:
                _late_path = _fut.result()
                if isinstance(_late_path, str) and _late_path and os.path.exists(_late_path):
                    os.remove(_late_path)
            except Exception:
                pass

        _gen_task.add_done_callback(_cleanup_orphan_draw)
    if not img_path or not await asyncio.wait_for(asyncio.to_thread(os.path.exists, img_path), timeout=15.0):
        if _draw_uid:
            _DRAW_COOLDOWN.pop(_draw_uid, None)
        return await safe_edit_text(status_msg, "❌ Image generate nahi ho payi ji, please dusra prompt try karein!", fallback_message=message)

    try:
        me = await safe_get_me(client)
        await asyncio.wait_for(
            message.reply_photo(
                photo=img_path,
                caption=(
                    f"🎨 **ᴀɪ ɢᴇɴᴇʀᴀᴛᴇᴅ ᴀʀᴛ**\n\n"
                    f"• **ᴘʀᴏᴍᴘᴛ:** `{escape_code(prompt[:200])}`\n"
                    f"• **ɢᴇɴᴇʀᴀᴛᴇᴅ ʙʏ:** {me.mention if (me and getattr(me, 'mention', None)) else 'VIP AI'}\n"
                    f"• **ᴄʀᴇᴀᴛᴏʀ:** [ᴀᴍʀɪᴛ ʀᴀᴊ](https://t.me/Villanns) 👑"
                ),
            ),
            timeout=20.0,
        )
        if status_msg:
            try:
                await status_msg.delete()
            except Exception:
                pass
    except Exception as e:
        if "CHAT_SEND_PHOTOS_FORBIDDEN" in str(e) or "CHAT_RESTRICTED" in str(e):
            logger.info(f"Skipping drawn photo upload (chat media restricted): {e}")
            await safe_edit_text(status_msg, "⚠️ Is chat me photos send karna allowed nahi hai ji!", fallback_message=message)
        else:
            logger.error(f"Failed to send drawn photo: {e}")
            await safe_edit_text(status_msg, "❌ Photo upload nahi ho saki ji!", fallback_message=message)
    finally:
        if img_path:
            try:
                if await asyncio.wait_for(asyncio.to_thread(os.path.exists, img_path), timeout=5.0):
                    await asyncio.wait_for(asyncio.to_thread(os.remove, img_path), timeout=5.0)
            except Exception:
                pass


from nexichat.utils.shared_chat_commands import TEXT_ONLY_VOICE_NOTICE as _TEXT_ONLY_VOICE_NOTICE
_NICK_LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me|www\.|@)", re.IGNORECASE)


@nexichat.on_message(filters.command(["voice", "tts", "speak"]))
async def voice_command(client: Client, message: Message):
    """Strict text-only mode: audio/TTS voice notes are disabled."""
    return await safe_reply_text(message, _TEXT_ONLY_VOICE_NOTICE)


@nexichat.on_message(filters.command(["setname", "nickname", "myname"]))
async def setname_command(client: Client, message: Message):
    """Set custom nickname so the bot addresses the user by this name."""
    await _run_setname_command(
        message,
        get_arg_fn=get_msg_arg,
        is_abusive_fn=is_abusive,
        nick_link_re=_NICK_LINK_RE,
        save_fn=save_user_nickname,
    )


@nexichat.on_message(filters.command(["forget", "newchat", "clearmem", "forget_memory", "clear_history"]))
async def forget_memory_command(client: Client, message: Message):
    """Reset the caller's own DM memory and start fresh."""
    await handle_forget_command(client, message)


@nexichat.on_message(filters.command(["memory_status"]))
async def memory_status_command(client: Client, message: Message):
    """Show the caller's stored 14-day memory stats, boundaries & controls."""
    await handle_memory_status_command(client, message, bot_id=None)


@nexichat.on_message(filters.command(["ai_info"]))
async def ai_info_command(client: Client, message: Message):
    """Show transparent AI personality profile, privacy guarantees & controls."""
    await handle_ai_info_command(client, message)


@nexichat.on_message(filters.command(["inspect", "meminfo", "checkuser"]))
async def inspect_user_command(client: Client, message: Message):
    """Creator/Sudo command inspecting a user's 14-day timeline digests, trust stage & events."""
    uid = message.from_user.id if message.from_user else 0
    if not uid or (uid not in SUDOERS and (int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")
    await handle_inspect_command(client, message)


@nexichat.on_message(filters.command(["teach", "learn"]))
async def teach_reply_command(client: Client, message: Message):
    """Creator/Sudo command teaching a permanent high-priority trigger -> reply pair."""
    uid = message.from_user.id if message.from_user else 0
    if not uid or (uid not in SUDOERS and (int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID))):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")
    await handle_teach_command(client, message, bot_id=None)


@nexichat.on_message(filters.command(["secretary", "bizmode"]))
async def secretary_mode_command(client: Client, message: Message):
    """Configure Telegram Business Secretary Mode tone (Anshika vs Assistant vs Custom)."""
    await handle_secretary_command(client, message, bot_id=None)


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

    _chat_id_early = getattr(getattr(message, "chat", None), "id", 0) or 0
    _uid_early = getattr(getattr(message, "from_user", None), "id", 0) or 0
    _mid_early = getattr(message, "id", 0) or 0
    is_priv_chat = getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE
    _pre_raw_text = get_msg_text(message)

    # W4-3 / Point 5 / Point 12: Crisis NEVER suppressed by standby or dedupe (claim_crisis_delivery deduplicates across instances)
    if _pre_raw_text and getattr(message, "from_user", None):
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(_pre_raw_text):
            _me_c = await safe_get_me(client)
            _bid_c = getattr(_me_c, "id", 0) or 0
            if not (_me_c and message.from_user.id == _bid_c):
                from nexichat.ai.chat_flow import send_immediate_crisis_reply
                await send_immediate_crisis_reply(
                    client,
                    message,
                    _pre_raw_text,
                    bot_id=_bid_c,
                    is_private=is_priv_chat,
                )
                from nexichat.ai.stop_forget_guard import apply_post_crisis_stop_forget
                _crisis_addr = is_priv_chat or is_message_mentioning_bot(message, _me_c, _pre_raw_text) or bool(
                    getattr(getattr(message, "reply_to_message", None), "from_user", None)
                    and _bid_c
                    and getattr(message.reply_to_message.from_user, "id", None) == _bid_c
                )
                await apply_post_crisis_stop_forget(
                    client,
                    message,
                    _pre_raw_text,
                    bot_id=_bid_c,
                    is_private=is_priv_chat,
                    is_addressed=_crisis_addr,
                    is_main_bot=True,
                )
                return

    if not is_instance_leader_for_reply():
        _me_st = getattr(client, "me", None)
        _bid_st = getattr(_me_st, "id", 0) or 0
        _st_tagged = bool(not is_priv_chat and _me_st and is_message_mentioning_bot(message, _me_st, _pre_raw_text))
        log_gate_reject(
            logger,
            "leader_standby",
            bot_id=_bid_st,
            chat_id=_chat_id_early,
            user_id=_uid_early,
            reason="standby",
            always_log=_st_tagged or True,
        )
        return

    me = await safe_get_me(client)
    bot_id = getattr(me, "id", 0) or 0
    if not getattr(message, "from_user", None):
        _reason = "anonymous_admin" if getattr(message, "sender_chat", None) is not None else "no_from_user"
        log_gate_reject(logger, "sender_filter", bot_id=bot_id, chat_id=_chat_id_early, user_id=0, reason=_reason, always_log=(_reason == "anonymous_admin"))
        return

    # Point 12: Deduplicate per (bot_id, chat_id, message_id) so modules+mplugin or duplicate updates process once
    if not claim_incoming_message_once(bot_id, _chat_id_early, _mid_early):
        return
    if (
        getattr(message.from_user, "id", None) in {777000, 42777, 429000}
        or getattr(message.from_user, "is_support", False) is True
        or is_bot_or_automated_sender(message, allow_private_channel=is_priv_chat)
    ):
        log_gate_reject(logger, "sender_filter", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="bot_or_service")
        return

    # 3. Ignore own messages (loop-breaker; never remove)
    if me and message.from_user.id == me.id:
        log_gate_reject(logger, "self_message", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="own_message")
        return

    raw_text = _pre_raw_text
    bot_username = (getattr(me, "username", None) or "").lower()
    replied_msg = getattr(message, "reply_to_message", None)
    replied_u = getattr(replied_msg, "from_user", None) if replied_msg else None
    is_reply_to_bot = bool(replied_u and bot_id and getattr(replied_u, "id", None) == bot_id)
    mention_reason = detect_mention_reason(message, me, raw_text) if not is_priv_chat else ""
    is_mentioned = bool(mention_reason in {"username_mention", "text_mention", "name_call"} or is_message_mentioning_bot(message, me, raw_text))
    is_tagged_group = bool((not is_priv_chat) and (is_mentioned or is_reply_to_bot))
    if not is_priv_chat and me:
        log_clone_identity_once(logger, me, stage="first_group")
    if is_tagged_group:
        log_gate_pass(
            logger,
            "mention_pass",
            bot_id=bot_id,
            chat_id=_chat_id_early,
            user_id=_uid_early,
            reason=mention_reason or ("reply_to_bot" if is_reply_to_bot else "username_mention"),
        )

    # 4. Point 15: Clone-sender gate — allow explicit mention/reply from another clone (e.g. owner's 2nd ID), block unmentioned clone chatter & loops
    try:
        from nexichat.modules.clones.clone import CLONES, USER_CLONES
        if message.from_user.id in CLONES or message.from_user.id in USER_CLONES:
            if not is_priv_chat and not is_mentioned and not is_reply_to_bot:
                log_gate_reject(
                    logger,
                    "clone_sender",
                    bot_id=bot_id,
                    chat_id=_chat_id_early,
                    user_id=_uid_early,
                    reason="clone_sender_unmentioned",
                )
                return
            if not check_clone_pair_loop_guard(bot_id, _uid_early, _chat_id_early):
                log_gate_reject(
                    logger,
                    "clone_sender",
                    bot_id=bot_id,
                    chat_id=_chat_id_early,
                    user_id=_uid_early,
                    reason="clone_loop_guard",
                    always_log=True,
                )
                return
    except Exception:
        pass

    # Ignore animated dice and game triggers so games module processes them
    if getattr(message, "dice", None):
        log_gate_reject(logger, "dice_or_command", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="dice_or_command", always_log=is_tagged_group)
        return

    # Ignore bot commands so commands are handled by their own handlers (preserve '..' ellipsis!)
    is_dot_cmd = raw_text.startswith(".") and len(raw_text) > 1 and raw_text[1].isalpha()
    if raw_text.startswith(("/", "!")) or is_dot_cmd or raw_text.lower().strip() in ["dice", "roll", "dart", "basket", "football", "slot", "bowling"]:
        log_gate_reject(logger, "dice_or_command", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="dice_or_command", always_log=is_tagged_group)
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    current_time = datetime.now(_IST_CB_TZ)

    # Track served entities & log to Telegram DB
    is_private = (message.chat.type == ChatType.PRIVATE)
    if is_private:
        await add_served_user(user_id, client=client, user=message.from_user)
    else:
        await add_served_chat(chat_id, client=client, chat=message.chat)

    # Check if chatbot is enabled for this chat (GROUP-TAG-2: direct mention/reply override when enabled)
    if not await is_chatbot_enabled(chat_id):
        from nexichat.utils.env_bool import is_env_true
        _mention_override = is_env_true("CHATBOT_MENTION_OVERRIDE_WHEN_OFF", default=True)
        if not is_private and _mention_override and (is_mentioned or is_reply_to_bot):
            logger.info(
                "gate_override gate=chatbot_disabled %s %s %s reason=direct_mention_override",
                hash_log_id(bot_id, prefix="b"),
                hash_log_id(chat_id, prefix="c"),
                hash_log_id(user_id, prefix="u"),
            )
        else:
            log_gate_reject(logger, "chatbot_disabled", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="disabled_in_chat", always_log=is_tagged_group)
            return

    # LIVE-FORGET-STOP-1: Unified STOP/FORGET/cooldown gate (cancels active typing/generation immediately)
    from nexichat.ai.stop_forget_guard import handle_stop_forget_gate
    if await handle_stop_forget_gate(
        client,
        message,
        raw_text,
        bot_id=bot_id,
        is_private=is_private,
        is_addressed=(is_private or is_mentioned or is_reply_to_bot),
        is_main_bot=True,
    ):
        log_gate_reject(logger, "stop_cooldown", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="stop_or_cooldown", always_log=is_tagged_group)
        return

    # O(1) lazy expiry check + bounded eviction per (chat_id, user_id) (T1-25)
    flood_key = (chat_id, user_id)
    _blk_exp = _blocklist.get(flood_key)
    if _blk_exp is not None:
        if _blk_exp > current_time:
            return
        _blocklist.pop(flood_key, None)
    if len(_blocklist) > 500:
        for _bk in list(_blocklist.keys())[:50]:
            if _blocklist[_bk] <= current_time:
                _blocklist.pop(_bk, None)
        if len(_blocklist) > 500:
            _blocklist.pop(next(iter(_blocklist)), None)
    if len(_message_counts) > 500:
        for _mk in list(_message_counts.keys())[:50]:
            _md = _message_counts.get(_mk)
            if not _md or (current_time - _md["last_time"]).total_seconds() >= 20:
                _message_counts.pop(_mk, None)
        if len(_message_counts) > 500:
            _message_counts.pop(next(iter(_message_counts)), None)

    # Anti-spam flood check: Max 15 in private chats, 7 in groups per 10s
    flood_threshold = 15 if is_private else 7
    _frec = _message_counts.get(flood_key)
    if not _frec or "times" not in _frec:
        _frec = {"times": [current_time], "count": 1, "last_time": current_time}
        _message_counts[flood_key] = _frec
    else:
        _recent_ts = [ts for ts in _frec["times"] if (current_time - ts).total_seconds() <= 10.0]
        _recent_ts.append(current_time)
        _frec["times"] = _recent_ts
        _frec["count"] = len(_recent_ts)
        _frec["last_time"] = current_time

    if _frec["count"] >= flood_threshold:
            _blocklist[flood_key] = current_time + timedelta(seconds=8)
            _message_counts.pop(flood_key, None)
            warn_text = "arey thoda aaram se bhejo na ek sath itne msg 😅"
            if is_private:
                from nexichat.utils.tg_compat import get_business_connection_id
                bc_id = get_business_connection_id(message)
                send_kw: Dict[str, Any] = {"silent_errors": True}
                if bc_id:
                    send_kw["business_connection_id"] = bc_id
                await safe_send_message(client, chat_id, warn_text, **send_kw)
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
    # bot_id, is_mentioned, is_reply_to_bot already computed before enabled check

    from nexichat.utils.tg_compat import get_bot_usernames as _get_main_bus
    if not is_private and is_group_directed_to_other_bot(
        message,
        bot_id=bot_id,
        bot_username=bot_username,
        bot_usernames=_get_main_bus(me),
        raw_text=raw_text,
        is_reply_to_bot=is_reply_to_bot,
        is_mentioned=is_mentioned,
    ):
        log_gate_reject(logger, "other_bot", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="directed_to_other_bot", always_log=is_tagged_group)
        return

    # Passive self-learning across ALL group chats + Smart Single-Human Focus Group Gate
    if not is_private:
        if raw_text.strip() and not raw_text.lstrip().startswith(("/", "!", ".")):
            _r_name = (getattr(replied_u, "first_name", "") or "") if (replied_u and getattr(replied_u, "id", None) != user_id) else ""
            record_recent_group_message(
                chat_id,
                user_name,
                raw_text.strip(),
                bot_id=bot_id,
                reply_to_user_name=_r_name,
            )
        if raw_text.strip():
            track_task(
                record_group_observation(
                    chat_id,
                    user_id,
                    raw_text,
                    user_name=user_name,
                    username=getattr(message.from_user, "username", "") or "",
                    bot_id=bot_id,
                    chat_title=getattr(getattr(message, "chat", None), "title", "") or "",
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
                log_gate_reject(logger, "reply_to_other_human", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="human_reply_unmentioned")
                return
        bot_first_name = getattr(me, "first_name", None) or "anshika"
        if not should_reply_in_group(
            bot_id,
            chat_id,
            raw_text,
            is_reply_to_bot=is_reply_to_bot,
            is_mentioned=is_mentioned,
            bot_name=bot_first_name,
            user_id=user_id,
        ):
            if raw_text:
                track_task(maybe_react_group_silent(client, message, raw_text, bot_id=bot_id), name="grp_silent_react")
            return

    if should_skip_duplicate_album(message, bot_id=bot_id):
        return

    if await handle_incoming_media_message(
        client,
        message,
        user_id=user_id,
        user_name=user_name,
        bot_id=bot_id,
        raw_text=raw_text,
        is_private=is_private,
        log_client=client,
        db_bot_id=None,
    ):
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
        _extra_nick_stops = {"hai", "is", "not", "nahi", "nhi", "na", "no", "kya", "kaun", "koi", "mera", "my", "name"}
        _quoted_or_3p = bool(re.search(r'(?:usne|unhone|woh|wo|he|she|they)\s+(?:kaha|bola|said|told)|["\'](?:mera naam|my name is)', merged_text, re.IGNORECASE))
        _negated_intro = bool(re.search(r"\b(?:mera naam|my name is)\s+(?:not|nahi|nhi|na)\b", merged_text, re.IGNORECASE))
        name_match = None
        if not _quoted_or_3p and not _negated_intro:
            name_match = re.search(r"\b(?:mera naam(?:\s+hai)?|my name is)\s+([a-zA-Z\u0900-\u097F]+)\b", merged_text, re.IGNORECASE)
            if not name_match:
                name_match = re.search(r"\bcall me\s+([A-Z][a-zA-Z\u0900-\u097F]{1,18})\b", merged_text)
        if name_match:
            extracted = name_match.group(1).strip()
            if (
                2 <= len(extracted) <= 20
                and extracted.lower() not in _NICK_STOPWORDS
                and extracted.lower() not in _extra_nick_stops
                and not is_abusive(extracted)
            ):
                await save_user_nickname(user_id, extracted)
                cur_name = extracted.title() if extracted.isascii() else extracted

        from nexichat.ai.safety_guards import detect_self_harm_crisis, get_crisis_support_reply, detect_crisis_language
        if detect_self_harm_crisis(merged_text):
            return get_crisis_support_reply(detect_crisis_language(merged_text))

        try:
            quoted_ctx = extract_ephemeral_message_context(latest_msg)
            c_title = getattr(getattr(latest_msg, "chat", None), "title", None) if not is_private else None
            sec_prompt = await resolve_business_secretary_prompt(latest_msg, bot_id=None)
            response_text = await generate_conversational_response(
                merged_text,
                cur_name,
                client=client,
                user_id=user_id,
                chat_id=None if is_private else chat_id,
                quoted_context=quoted_ctx,
                chat_title=c_title,
                secretary_prompt=sec_prompt,
            )
            if response_text == "":
                return ""
            final_resp = response_text or "hii kya chal raha hai aaj"
            if not is_private:
                bot_display = getattr(me, "first_name", None) or "Anshika"
                record_recent_group_message(chat_id, bot_display, final_resp, bot_id=bot_id)
                if user_id:
                    await asyncio.gather(
                        record_timeline_event_async(
                            "group",
                            user_id=user_id,
                            chat_id=chat_id,
                            bot_id=bot_id,
                            role="user",
                            sender_name=cur_name,
                            chat_title=c_title or "",
                            text=merged_text,
                        ),
                        record_timeline_event_async(
                            "group",
                            user_id=user_id,
                            chat_id=chat_id,
                            bot_id=bot_id,
                            role="assistant",
                            sender_name=bot_display,
                            chat_title=c_title or "",
                            text=final_resp,
                        ),
                        return_exceptions=True,
                    )
            if user_id and merged_text:
                async def _post_turn_memory_bg(
                    _uid=user_id,
                    _txt=merged_text,
                    _priv=is_private,
                    _cid=chat_id,
                    _name=cur_name,
                    _bid=int(bot_id or 0),
                ):
                    try:
                        from nexichat.ai.semantic_memory import record_semantic_turn

                        async def _run_sem_turn():
                            await asyncio.to_thread(
                        record_semantic_turn,
                        _uid,
                        _txt,
                        scope="dm" if _priv else "group",
                        chat_id=0 if _priv else _cid,
                        bot_id=0,
                    )

                        await asyncio.wait_for(_run_sem_turn(), timeout=10.0)
                    except Exception:
                        pass
                    if _priv:
                        try:
                            from nexichat.ai.proactive_checkin import schedule_proactive_checkin_from_dm

                            async def _run_proactive_dm():
                                await asyncio.to_thread(
                            schedule_proactive_checkin_from_dm,
                            _uid,
                            _txt,
                            user_name=_name,
                            bot_id=_bid,
                        )

                            await asyncio.wait_for(_run_proactive_dm(), timeout=10.0)
                        except Exception:
                            pass

                track_task(asyncio.wait_for(_post_turn_memory_bg(), timeout=20.0), name="chatbot:post_turn_memory")
            return final_resp
        except Exception as e:
            logger.error(f"Error generating conversational reply: {e}", exc_info=True)
            return ""

    _pending_db = None
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router as _msr_p
        _pending_db = _msr_p.get_coordination_db()
    except Exception:
        _pending_db = None
    if _pending_db is not None and (is_private or is_mentioned or is_reply_to_bot):
        try:
            from nexichat.database.missed_reply_catchup import enqueue_pending_reply_async, mark_pending_done_async
            await enqueue_pending_reply_async(
                _pending_db,
                bot_id=bot_id,
                chat_id=chat_id,
                message_id=getattr(message, "id", 0) or 0,
                user_id=user_id,
                text=clean_text,
                is_private=is_private,
                is_mentioned=is_mentioned,
                is_reply_to_bot=is_reply_to_bot,
            )
        except Exception:
            pass
    _sent_res = await chat_turn_coordinator.process_text_turn(
        client,
        message,
        clean_text,
        _build_reply,
        bot_id=bot_id,
    )
    if _pending_db is not None and _sent_res is not None and (is_private or is_mentioned or is_reply_to_bot):
        try:
            from nexichat.database.missed_reply_catchup import mark_pending_done_async
            await mark_pending_done_async(
                _pending_db,
                bot_id=bot_id,
                chat_id=chat_id,
                message_id=getattr(message, "id", 0) or 0,
            )
        except Exception:
            pass


async def auto_edited_chatbot_listener(client: Client, message: Message):
    """Update pending DM draft when user edits a typo before reply generation starts."""
    if not message.from_user or getattr(message.from_user, "is_bot", False):
        return
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", 0) or 0
    if me and message.from_user.id == bot_id:
        return
    _ed_txt = get_msg_text(message)
    if _ed_txt:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(_ed_txt):
            from nexichat.ai.chat_flow import send_immediate_crisis_reply
            await send_immediate_crisis_reply(
                client,
                message,
                _ed_txt,
                bot_id=bot_id,
                is_private=(getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE),
            )
            return
    await deliver_edited_message_update(client, message, _ed_txt, bot_id=bot_id)


if hasattr(nexichat, "on_edited_message"):
    auto_edited_chatbot_listener = nexichat.on_edited_message(
        (filters.private | filters.group),
        group=3,
    )(auto_edited_chatbot_listener)


async def auto_business_connection_handler(client: Client, connection):
    """Persist Telegram Business Secretary Mode connection status."""
    await handle_business_connection_update(client, connection)


async def _maybe_send_main_business_crisis_bypass(client: Client, message: Message) -> None:
    """W4-3s: Bypass business-DM gate ONLY for genuine incoming customer crisis (never bot/owner/outgoing)."""
    if getattr(message, "outgoing", False):
        return
    _fu = getattr(message, "from_user", None)
    if _fu is None or getattr(_fu, "is_bot", False) or getattr(_fu, "is_self", False):
        return
    _b_uid = int(getattr(_fu, "id", 0) or 0)
    if _b_uid <= 0:
        return
    _me = getattr(client, "me", None)
    if _me and getattr(_me, "id", None) and _b_uid == int(_me.id):
        return
    def _real_fwd_b(val):
        return val is not None and not isinstance(val, bool) and type(val).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
    if any(_real_fwd_b(getattr(message, _fa, None)) for _fa in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")):
        return
    _bcid = getattr(message, "business_connection_id", None)
    if _bcid:
        try:
            from nexichat.database.chatbot import get_business_connection
            _me_bid = getattr(getattr(client, 'me', None), 'id', None)
            _conn = await get_business_connection(str(_bcid), bot_id=_me_bid if isinstance(_me_bid, int) and not isinstance(_me_bid, bool) else None)
            if isinstance(_conn, dict) and int(_conn.get("user_id") or 0) == _b_uid:
                return
        except Exception:
            # W4-3t: Fail-CLOSED if business connection lookup errors when bcid is present
            return
    _biz_txt = (message.text if isinstance(getattr(message, "text", None), str) else "") or (
        message.caption if isinstance(getattr(message, "caption", None), str) else ""
    )
    if not _biz_txt:
        return
    from nexichat.ai.safety_guards import detect_self_harm_crisis
    if detect_self_harm_crisis(_biz_txt):
        from nexichat.ai.chat_flow import send_immediate_crisis_reply
        await send_immediate_crisis_reply(client, message, _biz_txt, bot_id=0, user_id=_b_uid)


async def auto_business_chatbot_listener(client: Client, message: Message):
    """Handle incoming Telegram Business DMs for Secretary Mode without echoing owner (W4-3r/W4-3s crisis bypass)."""
    if record_business_owner_takeover_if_outgoing(message):
        return
    if not await should_process_business_message(client, message):
        await _maybe_send_main_business_crisis_bypass(client, message)
        return
    await auto_chatbot_listener(client, message)


async def auto_edited_business_chatbot_listener(client: Client, message: Message):
    """Update pending Business DM draft when sender edits a typo (W4-3s crisis bypass)."""
    if record_business_owner_takeover_if_outgoing(message):
        return
    if not await should_process_business_message(client, message):
        await _maybe_send_main_business_crisis_bypass(client, message)
        return
    await auto_edited_chatbot_listener(client, message)


async def auto_deleted_business_chatbot_handler(client: Client, deleted):
    """Cancel queued DM drafts when a Business DM customer deletes messages."""
    await handle_deleted_business_messages(client, deleted)


if hasattr(nexichat, "on_business_connection"):
    auto_business_connection_handler = nexichat.on_business_connection()(auto_business_connection_handler)
if hasattr(nexichat, "on_business_message"):
    auto_business_chatbot_listener = nexichat.on_business_message(group=3)(auto_business_chatbot_listener)
if hasattr(nexichat, "on_edited_business_message"):
    auto_edited_business_chatbot_listener = nexichat.on_edited_business_message(group=3)(
        auto_edited_business_chatbot_listener
    )
if hasattr(nexichat, "on_deleted_business_messages"):
    auto_deleted_business_chatbot_handler = nexichat.on_deleted_business_messages(group=3)(
        auto_deleted_business_chatbot_handler
    )


@nexichat.on_message(filters.command(["checkin", "checkins", "followup"]))
async def checkin_pref_command(client: Client, message: Message):
    """Toggle proactive human DM follow-up check-ins: /checkin on|off|status (N2-35 offloaded + bot-scoped)."""
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    eff_bid = 0
    from nexichat.database.cold_store import get_checkin_pref, set_checkin_enabled

    uid = message.from_user.id
    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ("on", "enable", "yes", "auto"):
            try:
                ok = await asyncio.wait_for(asyncio.to_thread(set_checkin_enabled, uid, True, bot_id=eff_bid), timeout=5.0)
            except Exception:
                ok = False
            if not ok:
                return await safe_reply_text(message, "⚠️ **Could not save your check-in preference right now. Please retry.**")
            return await safe_reply_text(
                message,
                "🔔 **Proactive Smart Check-ins ENABLED!**\n"
                "Agar tum DM me koi exam, interview, match ya trip mention karoge, toh main agle din khud pooch lungi! 🌸",
            )
        if arg in ("off", "disable", "no"):
            try:
                ok = await asyncio.wait_for(asyncio.to_thread(set_checkin_enabled, uid, False, bot_id=eff_bid), timeout=5.0)
            except Exception:
                ok = False
            if not ok:
                return await safe_reply_text(message, "⚠️ **Could not save your check-in preference right now. Please retry.**")
            return await safe_reply_text(
                message,
                "🔕 **Proactive Smart Check-ins DISABLED.**\nAb main khud se follow-up DM nahi bhejungi.",
            )

    try:
        pref = await asyncio.wait_for(asyncio.to_thread(get_checkin_pref, uid, bot_id=eff_bid), timeout=5.0)
    except Exception:
        return await safe_reply_text(message, "⚠️ **Could not load your check-in preference right now. Please retry.**")
    enabled = bool(pref.get("enabled", True))
    status_str = "🟢 **ON (Smart Human Follow-ups Active)**" if enabled else "🔴 **OFF**"
    btn_txt = "🔕 Turn OFF Check-ins" if enabled else "🔔 Turn ON Check-ins"
    markup = None if is_userbot_me(bot_me) else InlineKeyboardMarkup([
        [InlineKeyboardButton(btn_txt, callback_data="checkin_toggle")],
        [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
    ])
    sent = await safe_reply_text(
        message,
        f"🔔 **ᴘʀᴏᴀᴄᴛɪᴠᴇ sᴍᴀʀᴛ ᴄʜᴇᴄᴋ-ɪɴs**\n\n"
        f"• **sᴛᴀᴛᴜs:** {status_str}\n"
        f"• **ʟɪᴍɪᴛ:** Max 1 natural DM check-in per 24h (zero spam)\n\n"
        f"⚙️ `/checkin on` | `/checkin off`",
        reply_markup=markup,
    )
    if sent and markup and getattr(message, "from_user", None):
        from nexichat.modules.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)
