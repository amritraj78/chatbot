from nexichat.utils.cache_utils import BoundedDict
import time
import config
# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Chatbot Controller)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye AI Chatbot Controller hai. Cloned bots bhi sweet
  girl persona me baat karte hain, group conversations se learn karte hain,
  aur AI reply pehle dete hain.
================================================================================
"""

import os
import re
import asyncio
import logging
from types import SimpleNamespace
from typing import Any, Dict, Tuple, Optional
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
from nexichat import SUDOERS
from nexichat.utils.cache_utils import LoopLockRegistry
from nexichat.utils.secret_guard import redact_secrets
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
    is_userbot_me,
    safe_edit_text,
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
from nexichat.mplugin.helpers import is_owner
from nexichat.database.chatbot import (
    is_chatbot_enabled,
    set_chatbot_enabled,
    set_chatbot_mode,
    format_mode_dashboard,
    purge_low_quality_db_entries,
    record_group_observation,
    record_recent_group_message,
    record_timeline_event,
    record_timeline_event_async,
    save_user_nickname,
    get_user_nickname,
    format_api_usage_dashboard
)
from nexichat.utils.media_gen import generate_ai_image
from nexichat.database.clonestats import add_served_cuser, add_served_cchat
from nexichat.ai.engine import (
    generate_conversational_response,
    get_random_shayari,
    get_random_joke,
    is_abusive,
    get_abuse_refusal,
)

logger = logging.getLogger(__name__)

_message_counts = BoundedDict(max_size=2000)
_blocklist = BoundedDict(max_size=2000)
_draw_cooldowns = BoundedDict(max_size=500)

_NICK_STOPWORDS = {
    "baby", "babu", "shona", "yaar", "yrr", "later", "soon", "back",
    "please", "pls", "bro", "dude", "dost", "ji", "friend", "dear", "maybe", "now"
}


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin, global sudo, or clone owner."""
    if not message.from_user:
        if message.sender_chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    if await is_owner(bot_id, user_id, kind="id" if is_userbot_me(me) else "bot"):
        return True

    if is_group_chat(message.chat):
        try:
            member = await asyncio.wait_for(client.get_chat_member(message.chat.id, user_id), timeout=8.0)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@Client.on_message(filters.command(["chatbot", "chat"]))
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
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    is_ub = is_userbot_me(me)

    if is_ub:
        if not is_group_chat(message.chat):
            uid_ub = message.from_user.id if message.from_user else 0
            if not uid_ub or (uid_ub != bot_id and not await is_owner(bot_id, uid_ub, kind="id")):
                return
        elif not await is_admin_or_sudo(client, message):
            return

    if len(message.command) > 1:
        if is_group_chat(message.chat):
            if not await is_admin_or_sudo(client, message):
                return await safe_reply_text(message, "❌ **Only administrators can change chatbot settings.**")

        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_chatbot_enabled(chat_id, True, bot_id=bot_id)
            uid = message.from_user.id if message.from_user else 0
            if uid in SUDOERS or (int(OWNER_ID) > 0 and uid > 0 and uid == int(OWNER_ID)):
                await set_chatbot_mode("auto")
            return await safe_reply_text(
                message,
                "⚡ **AI Chatbot Mode: AUTO (Recommended)** 🌸\nChatbot ON hai aur smart AI + DB auto-fallback active hai! 🥰",
            )
        elif action in ["on", "enable", "yes", "true"]:
            await set_chatbot_enabled(chat_id, True, bot_id=bot_id)
            return await safe_reply_text(
                message,
                "🤖 **AI Chatbot is now ENABLED for this chat!** 🌸\nMain ab yahan sabhi messages, stickers aur voice notes ka reply dungi ji! 🥰",
            )
        elif action in ["off", "disable", "no", "false"]:
            await set_chatbot_enabled(chat_id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **AI Chatbot is now DISABLED for this chat.** 😴")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/chatbot on` or `/chatbot off`")

    enabled = await is_chatbot_enabled(chat_id, bot_id=bot_id)
    chat_title = escape_md(message.chat.title or message.chat.first_name or "This Chat")
    text, btn_markup = build_chatbot_settings_payload(
        chat_title,
        enabled,
        button_cls=InlineKeyboardButton,
        markup_cls=InlineKeyboardMarkup,
    )
    btn = None if is_ub else btn_markup
    sent = await safe_reply_text(message, text, reply_markup=btn)
    if sent and btn and getattr(message, "from_user", None):
        from nexichat.mplugin.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


async def chatbot_callback_handler(client: Client, query: CallbackQuery):
    """Handles inline button clicks for enabling/disabling chatbot."""
    if not query.message or not getattr(query.message, "chat", None):
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)

    is_privileged = await is_owner(bot_id, user_id, kind="id" if is_userbot_me(me) else "bot")
    if is_group_chat(query.message.chat) and not is_privileged:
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
        await set_chatbot_enabled(chat_id, True, bot_id=bot_id)
        await safe_answer_callback(query, "Chatbot enabled!", show_alert=False)
    else:
        await set_chatbot_enabled(chat_id, False, bot_id=bot_id)
        await safe_answer_callback(query, "Chatbot disabled!", show_alert=False)

    enabled = await is_chatbot_enabled(chat_id, bot_id=bot_id)
    chat_title = escape_md(query.message.chat.title or query.message.chat.first_name or "This Chat")
    text, btn = build_chatbot_settings_payload(
        chat_title,
        enabled,
        button_cls=InlineKeyboardButton,
        markup_cls=InlineKeyboardMarkup,
    )
    await safe_edit_text(query.message, text, reply_markup=btn)


@Client.on_message(filters.command(["api", "usage", "quota"]))
async def api_usage_cmd(client: Client, message: Message):
    """
    VIP AI API Usage & Daily Quota Dashboard for Creator / Sudoers.
    Performs real-time live ping & quota diagnostics across all AI providers.
    """
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        if is_userbot_me(await safe_get_me(client)):
            return
        return await safe_reply_text(message, "❌ **This API Quota Dashboard is reserved for the Bot Creator/Sudoers.**")

    me = await safe_get_me(client)
    is_ub = is_userbot_me(me)
    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ & sᴇʀᴠᴇʀ ǫᴜᴏᴛᴀ ᴄʜᴇᴄᴋ...**")
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = None if is_ub else build_api_usage_markup(button_cls=InlineKeyboardButton, markup_cls=InlineKeyboardMarkup)
    if status_msg:
        sent = await safe_edit_text(status_msg, dashboard_text, reply_markup=btn, fallback_message=message) or status_msg
    else:
        sent = await safe_reply_text(message, dashboard_text, reply_markup=btn)
    if sent and btn and getattr(message, "from_user", None):
        from nexichat.mplugin.system.callback import register_panel_opener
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


@Client.on_message(filters.command(["mode", "dbmode", "databasemode"]))
async def db_mode_cmd(client: Client, message: Message):
    """
    Owner/Sudo command to control Chatbot Reply Source:
    /mode auto -> APIs first, auto switch to Telegram/Mongo DB when limit finishes
    /mode database (or /dbmode on) -> Strictly bypass APIs; reply from DB only
    /mode api (or /dbmode off) -> Strictly use APIs only
    /mode -> Interactive mode selection dashboard
    """
    from nexichat.utils.tg_compat import should_clone_handle_global_command
    if not await should_clone_handle_global_command(client, message, "mode"):
        return
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        if is_userbot_me(await safe_get_me(client)):
            return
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
    me = await safe_get_me(client)
    eff_btn = None if is_userbot_me(me) else btn
    sent = await safe_reply_text(message, text, reply_markup=eff_btn)
    if sent and eff_btn and getattr(message, "from_user", None):
        from nexichat.mplugin.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


_db_maint_locks = LoopLockRegistry()


@Client.on_message(filters.command(["cleandb", "purgedb"]))
async def clean_db_cmd(client: Client, message: Message):
    """Owner/Sudo command to purge toxic, spam, duplicate, or low-quality learned DB entries."""
    from nexichat.utils.tg_compat import should_clone_handle_global_command
    if not await should_clone_handle_global_command(client, message, "cleandb"):
        return
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        me = await safe_get_me(client)
        if is_userbot_me(me):
            return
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


@Client.on_message(filters.command(["syncdb", "dbsync"]))
async def sync_db_cmd(client: Client, message: Message):
    """Owner/Sudo command to re-sync learned replies, Q&A, and DM chats from Telegram DB channel."""
    from nexichat.utils.tg_compat import should_clone_handle_global_command
    if not await should_clone_handle_global_command(client, message, "syncdb"):
        return
    user_id = message.from_user.id if message.from_user else 0
    if not user_id or (user_id not in SUDOERS and (int(OWNER_ID or 0) <= 0 or user_id != int(OWNER_ID))):
        me = await safe_get_me(client)
        if is_userbot_me(me):
            return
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
    if used_owner_ub or idx_res.get("index_found"):
        await safe_edit_text(
            status_msg,
            f"✅ **Telegram Cloud Sync Complete!** (`{idx_res.get('replies', 0)} replies, {idx_res.get('qa', 0)} Q&A, {idx_res.get('tl_turns', 0)} 14d timeline`)",
            fallback_message=message,
        )
    else:
        await safe_edit_text(
            status_msg,
            "ℹ️ **Sync Notice:** MongoDB is active; Master Index will populate automatically on first snapshot offload.",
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
    await safe_edit_text(query.message, text, reply_markup=btn, disable_web_page_preview=True)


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
    await safe_edit_text(query.message, text, reply_markup=btn, disable_web_page_preview=True)


@Client.on_message(filters.command(["ask", "ai", "gemini", "gpt", "chatgpt"]))
async def ask_ai_command(client: Client, message: Message):
    """Ask AI any question directly via command with animated typing effect."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    me_pre = await safe_get_me(client)
    if me_pre and is_userbot_me(me_pre) and not _is_userbot_privileged_caller(me_pre, message):
        return
    reply_text = get_msg_text(message.reply_to_message) if message.reply_to_message else ""
    query_text = get_msg_arg(message) or reply_text
    if not query_text:
        return await safe_reply_text(
            message,
            "💡 **Usage:** `/ask <your question>` or reply to a message with `/ask`\n\n"
            "**Example:** `/ask who is cm of bihar`\n"
            "**Example:** `/ask how day is long`",
        )

    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    await deliver_ask_response(client, message, query_text, ai_fn=generate_conversational_response, bot_id=bot_id)


from nexichat.utils.shared_chat_commands import (
    build_chat_fun_kb as _chat_fun_kb,  # noqa: F401
    safe_chat_fun_kb as _safe_chat_fun_kb,  # noqa: F401
    run_fun_text_command as _run_fun_text_command,
    run_setname_command as _run_setname_command,
)


@Client.on_message(filters.command(["shayri", "shayari"]))
async def shayari_command(client: Client, message: Message):
    """Get a random poetic shayari with typing animation."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    me_pre = await safe_get_me(client)
    if me_pre and is_userbot_me(me_pre) and not _is_userbot_privileged_caller(me_pre, message):
        return
    await _run_fun_text_command(
        client,
        message,
        kind="shayari",
        status_text="✍️ **ᴛʏᴘɪɴɢ sʜᴀʏᴀʀɪ...** 🌸",
        fetch_fn=get_random_shayari,
    )


@Client.on_message(filters.command(["joke", "jokes"]))
async def joke_command(client: Client, message: Message):
    """Get a random funny joke with typing animation."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    me_pre = await safe_get_me(client)
    if me_pre and is_userbot_me(me_pre) and not _is_userbot_privileged_caller(me_pre, message):
        return
    await _run_fun_text_command(
        client,
        message,
        kind="joke",
        status_text="✍️ **ᴛʏᴘɪɴɢ ᴊᴏᴋᴇ...** 😂",
        fetch_fn=get_random_joke,
    )


@Client.on_message(filters.command(["draw", "imagine", "art", "gen"]))
async def draw_command(client: Client, message: Message):
    """Generate high-quality AI image from prompt for cloned bots."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    me_pre = await safe_get_me(client)
    if me_pre and is_userbot_me(me_pre) and not _is_userbot_privileged_caller(me_pre, message):
        return
    reply_text = get_msg_text(message.reply_to_message) if message.reply_to_message else ""
    prompt = get_msg_arg(message) or reply_text
    if not prompt:
        return await safe_reply_text(
            message,
            "🎨 **Usage:** `/draw <your prompt>`\n\n"
            "**Example:** `/draw cute anime girl with flowers`\n"
            "**Example:** `/draw cyberpunk lord shiva 4k`",
        )
    from nexichat.ai.safety_guards import detect_self_harm_crisis
    if detect_self_harm_crisis(prompt):
        from nexichat.ai.chat_flow import send_immediate_crisis_reply
        _draw_me = await safe_get_me(client)
        await send_immediate_crisis_reply(
            client,
            message,
            prompt,
            bot_id=getattr(_draw_me, "id", 0) or 0,
            is_private=(getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE),
        )
        return
    if is_abusive(prompt):
        return await safe_reply_text(message, get_abuse_refusal())

    uid_draw = message.from_user.id if message.from_user else message.chat.id
    now_draw = time.monotonic()
    last_draw = _draw_cooldowns.get(uid_draw, 0.0)
    if now_draw - last_draw < 10.0:
        wait_s = max(1, int(10.0 - (now_draw - last_draw)))
        return await safe_reply_text(message, f"⏳ **Thoda wait karo ji (`{wait_s}s`), fir next image banaungi!** 🎨")
    _draw_cooldowns[uid_draw] = now_draw

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.UPLOAD_PHOTO), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "🎨 **ɢᴇɴᴇʀᴀᴛɪɴɢ ʏᴏᴜʀ ᴀɪ ᴀʀᴛ...** ✨\n__Please wait 5-10 seconds...__ ⏳")

    _gen_task = asyncio.ensure_future(asyncio.to_thread(generate_ai_image, prompt))
    _draw_timed_out = False
    try:
        img_path = await asyncio.wait_for(asyncio.shield(_gen_task), timeout=45.0)
    except asyncio.TimeoutError:
        _draw_timed_out = True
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
        if uid_draw and not _draw_timed_out:
            _draw_cooldowns.pop(uid_draw, None)
        msg_err = "❌ Image generate nahi ho payi ji, please dusra prompt try karein!"
        if status_msg:
            return await safe_edit_text(status_msg, msg_err, fallback_message=message)
        return await safe_reply_text(message, msg_err)

    me = await safe_get_me(client)
    bot_label = me.mention if (me and getattr(me, "mention", None)) else "VIP AI"
    try:
        await asyncio.wait_for(
            message.reply_photo(
                photo=img_path,
                caption=(
                    f"🎨 **ᴀɪ ɢᴇɴᴇʀᴀᴛᴇᴅ ᴀʀᴛ**\n\n"
                    f"• **ᴘʀᴏᴍᴘᴛ:** `{escape_code(prompt[:200])}`\n"
                    f"• **ɢᴇɴᴇʀᴀᴛᴇᴅ ʙʏ:** {bot_label}\n"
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
            err_msg = "⚠️ Is chat me photos send karna allowed nahi hai ji!"
        else:
            logger.error(f"Failed to send drawn photo: {e}")
            err_msg = "❌ Photo upload nahi ho saki ji!"
        if status_msg:
            await safe_edit_text(status_msg, err_msg, fallback_message=message)
        else:
            await safe_reply_text(message, err_msg)
    finally:
        if img_path and await asyncio.wait_for(asyncio.to_thread(os.path.exists, img_path), timeout=15.0):
            try:
                await asyncio.wait_for(asyncio.to_thread(os.remove, img_path), timeout=15.0)
            except Exception:
                pass


from nexichat.utils.shared_chat_commands import TEXT_ONLY_VOICE_NOTICE as _TEXT_ONLY_VOICE_NOTICE
_NICK_LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me|www\.|@)", re.IGNORECASE)


def _is_userbot_privileged_caller(me: Any, message: Message) -> bool:
    uid = message.from_user.id if getattr(message, "from_user", None) else 0
    bot_id = getattr(me, "id", None)
    owner_id = getattr(config, "OWNER_ID", None)
    from nexichat import BOT_CLONE_OWNERS, CLONE_OWNERS, ID_CLONE_OWNERS
    clone_owner = None
    if bot_id:
        clone_owner = ID_CLONE_OWNERS.get(bot_id)
        if clone_owner is None and bot_id not in BOT_CLONE_OWNERS:
            clone_owner = CLONE_OWNERS.get(bot_id)
    return bool(uid and (uid == bot_id or (clone_owner and int(uid) == int(clone_owner)) or (owner_id and str(uid) == str(owner_id)) or uid in SUDOERS))


@Client.on_message(filters.command(["voice", "tts", "speak"]))
async def voice_command(client: Client, message: Message):
    """Strict text-only mode: audio/TTS voice notes are disabled for cloned bots."""
    me = await safe_get_me(client)
    if me and is_userbot_me(me) and not _is_userbot_privileged_caller(me, message):
        return
    return await safe_reply_text(message, _TEXT_ONLY_VOICE_NOTICE)


@Client.on_message(filters.command(["setname", "nickname", "myname"]))
async def setname_command(client: Client, message: Message):
    """Set custom nickname so cloned bot addresses user by this name."""
    me_pre = await safe_get_me(client)
    if me_pre and is_userbot_me(me_pre) and not _is_userbot_privileged_caller(me_pre, message):
        return
    bot_id = getattr(me_pre, "id", None)
    await _run_setname_command(
        message,
        get_arg_fn=get_msg_arg,
        is_abusive_fn=is_abusive,
        nick_link_re=_NICK_LINK_RE,
        save_fn=save_user_nickname,
        bot_id=bot_id,
    )


@Client.on_message(filters.command(["forget", "newchat", "clearmem", "forget_memory", "clear_history"]))
async def forget_memory_command(client: Client, message: Message):
    """Reset the caller's own DM memory on this cloned bot and start fresh."""
    me = await safe_get_me(client)
    if me and is_userbot_me(me) and not _is_userbot_privileged_caller(me, message):
        return
    bot_id = getattr(me, "id", None)
    await handle_forget_command(client, message, bot_id=bot_id)


@Client.on_message(filters.command(["memory_status"]))
async def memory_status_command(client: Client, message: Message):
    """Show the caller's stored 14-day memory stats & boundary controls on clones."""
    me = await safe_get_me(client)
    if me and is_userbot_me(me) and not _is_userbot_privileged_caller(me, message):
        return
    bot_id = getattr(me, "id", None)
    await handle_memory_status_command(client, message, bot_id=bot_id)


@Client.on_message(filters.command(["ai_info"]))
async def ai_info_command(client: Client, message: Message):
    """Show transparent AI personality & privacy info on clones."""
    me = await safe_get_me(client)
    if is_userbot_me(me):
        uid = message.from_user.id if message.from_user else 0
        bot_id = getattr(me, "id", None)
        if not uid or bot_id is None or (not await is_owner(bot_id, uid, kind="id") and uid not in SUDOERS):
            return
    await handle_ai_info_command(client, message)


@Client.on_message(filters.command(["inspect", "meminfo", "checkuser"]))
async def inspect_user_command(client: Client, message: Message):
    """Owner/Creator command inspecting a user's 14-day memory on this clone."""
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    uid = message.from_user.id if message.from_user else 0
    from nexichat.mplugin.helpers.cowner import is_strict_clone_owner
    if not await is_strict_clone_owner(bot_id, uid, kind="id" if is_userbot_me(me) else "bot") and uid not in SUDOERS:
        if is_userbot_me(me):
            return
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Owner.**")
    await handle_inspect_command(client, message, bot_id=bot_id)


@Client.on_message(filters.command(["teach", "learn"]))
async def teach_reply_command(client: Client, message: Message):
    """Host Owner/Sudoers command teaching a permanent global top-priority trigger -> reply pair."""
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    uid = message.from_user.id if message.from_user else 0
    owner_id = getattr(config, "OWNER_ID", None)
    is_host_admin = bool(uid and ((owner_id and str(uid) == str(owner_id)) or uid in SUDOERS))
    if not is_host_admin:
        if is_userbot_me(me):
            return
        return await safe_reply_text(message, "❌ **This command is reserved for the Host Owner/Sudoers.**")
    await handle_teach_command(client, message, bot_id=bot_id)


@Client.on_message(filters.command(["secretary", "bizmode"]))
async def clone_secretary_mode_command(client: Client, message: Message):
    """Configure Telegram Business Secretary Mode tone on cloned bots."""
    me = await safe_get_me(client)
    bot_id = getattr(me, "id", None)
    if me and is_userbot_me(me):
        uid = message.from_user.id if message.from_user else 0
        owner_id = getattr(config, "OWNER_ID", None)
        if not (uid and (uid == bot_id or (owner_id and str(uid) == str(owner_id)) or uid in SUDOERS)):
            return
    await handle_secretary_command(client, message, bot_id=bot_id)


@Client.on_message(filters.command(["ublearn", "contactmem"]))
async def userbot_inspect_contact_learning(client: Client, message: Message):
    """Owner command: inspect what the userbot has self-learned about a contact (bond, topics, style, events)."""
    bot_me = await safe_get_me(client)
    if not bot_me or not message.from_user:
        return
    owner_id = getattr(config, "OWNER_ID", None)
    uid = message.from_user.id
    is_host_admin = bool((owner_id and str(uid) == str(owner_id)) or uid in SUDOERS)
    if not ((uid == bot_me.id) or is_host_admin):
        return
    target_uid = None
    if is_host_admin:
        if message.reply_to_message and message.reply_to_message.from_user:
            target_uid = message.reply_to_message.from_user.id
        elif len(getattr(message, "command", [])) >= 2 and re.fullmatch(r"\d+", str(message.command[1]).strip()):
            target_uid = int(message.command[1])
        elif message.chat and message.chat.type == ChatType.PRIVATE and message.chat.id != bot_me.id:
            target_uid = message.chat.id
    else:
        if message.chat and message.chat.type == ChatType.PRIVATE and message.chat.id != bot_me.id:
            target_uid = message.chat.id
        else:
            await safe_reply_text(message, "❌ **Run `/ublearn` inside a private DM with that contact.**")
            return
    if not target_uid or target_uid <= 0 or target_uid == bot_me.id:
        await safe_reply_text(message, "Usage: `/ublearn <user_id>` ya kisi message pe reply karke run karo.")
        return
    from nexichat.database.cold_store import load_contact_memory, load_user_learning_profile
    cm = load_contact_memory(target_uid, bot_id=bot_me.id)
    prof = load_user_learning_profile(target_uid, bot_id=bot_me.id) or {}
    topics_s = ", ".join(cm.get("topics") or []) or "none yet"
    await safe_reply_text(
        message,
        f"🧠 **Userbot Self-Learning Profile (`{target_uid}`)**\n"
        f"• **Bond Stage:** `{cm.get('stage', 'new')}` (`{cm.get('msg_count', 0)}` msgs)\n"
        f"• **Favorite Topics:** `{topics_s}`\n"
        f"• **Style Learned:** `Script={cm.get('script_pref', 'hinglish')}` | `Emoji={cm.get('emoji_pref', 'light')}`\n"
        f"• **Recent Life Event:** `{cm.get('last_event') or 'none'}`\n"
        f"• **Reply Calibration:** `Length={prof.get('prefer_length', 'auto')}` | `Tone={prof.get('preferred_tone', 'auto')}`",
    )


@Client.on_message(filters.command(["ubstatus", "userbotstatus"]))
async def userbot_health_and_learning_status(client: Client, message: Message):
    """Live Userbot Self-Healing (Pillar 15), Anti-Ban Shield, ACL & Self-Learning dashboard."""
    bot_me = await safe_get_me(client)
    if not bot_me or not message.from_user:
        return
    owner_id = getattr(config, "OWNER_ID", None)
    uid = message.from_user.id
    is_host_admin = bool((owner_id and str(uid) == str(owner_id)) or uid in SUDOERS)
    if not ((uid == bot_me.id) or is_host_admin):
        return
    from nexichat.healing.userbot_shield import userbot_shield
    from nexichat.database.cold_store import list_userbot_acl

    ign_n = len(list_userbot_acl(bot_me.id, "ignore"))
    vip_n = len(list_userbot_acl(bot_me.id, "vip"))
    if not is_host_admin:
        paused, p_reason, p_rem = userbot_shield.is_paused(bot_me.id)
        shield_str = f"PAUSED ({p_reason}, {int(p_rem)}s left)" if paused else "ACTIVE"
        await safe_reply_text(
            message,
            f"🤖 **Your Userbot Status (`{bot_me.id}`)**\n"
            f"• **Anti-Ban Shield:** `{shield_str}`\n"
            f"• **ACL Lists:** `Ignore={ign_n}` | `VIP={vip_n}`",
            reply_markup=None,
        )
        return

    from nexichat.healing.watchdog import heal_userbots_fleet
    from nexichat.ai.self_learning import get_self_learning_status

    p15 = heal_userbots_fleet()
    sl_s = get_self_learning_status()
    sh_s = userbot_shield.get_stats()
    await safe_reply_text(
        message,
        f"🤖 **Userbot Self-Heal & Self-Learning Status**\n"
        f"• **Active Userbots:** `{p15['active_userbots']}` | **Instagram:** `{'ON' if p15['instagram_running'] else 'OFF'}`\n"
        f"• **Anti-Ban Shield Paused:** `{len(sh_s.get('paused_clones') or {})}` | **Auto-Resumed:** `{p15['resumed_shields']}`\n"
        f"• **ACL Lists:** `Ignore={ign_n}` | `VIP={vip_n}`\n"
        f"• **Self-Learning:** `Pairs={sl_s.get('learned_pairs', 0)}` | `Positive={sl_s.get('positive_signals', 0)}` | `Negative={sl_s.get('negative_signals', 0)}`",
        reply_markup=None,
    )


@Client.on_message(filters.command(["ubevolve", "ubauto", "ubheal"]))
async def userbot_auto_evolution_command(client: Client, message: Message):
    """Owner/Self Userbot AUTO Self-Evolution, Owner Style DNA & Anti-Ban Pacing report (text-only, zero inline buttons)."""
    bot_me = await safe_get_me(client)
    if not bot_me or not message.from_user:
        return
    owner_id = getattr(config, "OWNER_ID", None)
    uid = message.from_user.id
    is_host_admin = bool((owner_id and str(uid) == str(owner_id)) or uid in SUDOERS)
    if not ((uid == bot_me.id) or is_host_admin):
        return
    from nexichat.healing.userbot_evolution import (
        format_userbot_evolve_report,
        prune_expired_userbot_evolution_state,
        set_userbot_auto_evolve,
    )

    notice = ""
    args = getattr(message, "command", []) or []
    if len(args) >= 2:
        sub = str(args[1]).strip().lower()
        if sub in ("auto", "on", "enable", "off", "disable", "manual", "heal", "prune") and not is_host_admin:
            return await safe_reply_text(
                message,
                "❌ **Only Host Owner/Sudoers can modify global Userbot Auto-Evolution settings.**",
                reply_markup=None,
            )
        if sub in ("auto", "on", "enable"):
            set_userbot_auto_evolve(True)
            notice = "Userbot AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            set_userbot_auto_evolve(False)
            notice = "Userbot AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            n_pruned = prune_expired_userbot_evolution_state()
            notice = f"Userbot self-heal complete (pruned={n_pruned})."
    await safe_reply_text(
        message,
        format_userbot_evolve_report(bot_me.id, notice=notice),
        reply_markup=None,
    )


@Client.on_message(filters.command(["ignore", "unignore", "ignorelist", "vip", "unvip", "viplist", "resume", "pending", "catchup"]))
async def userbot_acl_commands(client: Client, message: Message):
    """Owner/Self persistent Ignore, VIP, Resume, Pending & Unread Catchup controls for Userbots & Clones."""
    bot_me = await safe_get_me(client)
    if not bot_me or not message.from_user:
        return
    owner_id = getattr(config, "OWNER_ID", None)
    uid = message.from_user.id
    from nexichat.mplugin.helpers import is_strict_clone_owner
    is_allowed = (
        uid == bot_me.id
        or (owner_id and str(uid) == str(owner_id))
        or await is_strict_clone_owner(bot_me.id, uid, kind="id" if is_userbot_me(bot_me) else "bot")
    )
    if not is_allowed:
        return
    from nexichat.database.cold_store import list_userbot_acl, remove_userbot_acl, set_userbot_acl

    cmd = (message.command[0] if getattr(message, "command", None) else "").lower()
    if cmd in ("pending", "catchup"):
        if cmd == "catchup" and is_userbot_me(bot_me) and bot_me.id in _CATCHUP_IN_PROGRESS:
            await safe_reply_text(message, "⏳ **Userbot Unread Catch-Up pehle se chal raha hai — thoda wait karein!**")
            return
        summary = await scan_userbot_pending_summary(client)
        sk = summary.get("skipped") or {}
        if cmd == "catchup" and is_userbot_me(bot_me):
            track_task(
                catchup_userbot_unread_dms(client, max_chats=40, delay_between_chats_s=2.5, initial_delay_s=0.0),
                name=f"manual_catchup_{bot_me.id}",
            )
            await safe_reply_text(
                message,
                f"🚀 **Userbot Unread Catch-Up Started!**\n\n"
                f"• **Pending Unread DMs:** `{summary.get('eligible_unread', 0)}`\n"
                f"• **Owner Takeover Active:** `{summary.get('owner_takeover_active', 0)}`\n"
                f"• **Owner Resumes Queued:** `{summary.get('owner_resumes_queued', 0)}`\n"
                f"• **Ignored/Bot/Old Skipped:** `{sk.get('ignored', 0) + sk.get('bot', 0) + sk.get('old', 0)}`",
            )
            return
        await safe_reply_text(
            message,
            f"📊 **Userbot DM Pending Report (`{bot_me.id}`)**\n"
            f"━━━━━━━━━━━━━━━━━━\n"
            f"• **Eligible Unread DMs Pending:** `{summary.get('eligible_unread', 0)}`\n"
            f"• **Total Unread Private Dialogs:** `{summary.get('unread_private_total', 0)}`\n"
            f"• **Owner Takeover Active (Paused):** `{summary.get('owner_takeover_active', 0)}`\n"
            f"• **Owner Auto-Resumes Queued:** `{summary.get('owner_resumes_queued', 0)}`\n"
            f"• **Total Caught Up This Session:** `{summary.get('total_replied', 0)}`\n"
            f"• **Skipped (Ign/Bot/Old/>7d/Out):** `{sk.get('ignored', 0)}/{sk.get('bot', 0)}/{sk.get('old', 0)}/{sk.get('outgoing', 0)}`\n\n"
            f"💡 Use `/catchup` to sweep the next batch immediately.",
        )
        return
    if cmd in ("ignorelist", "viplist"):
        role = "ignore" if cmd == "ignorelist" else "vip"
        ids = list_userbot_acl(bot_me.id, role)
        if not ids:
            await safe_reply_text(message, f"📋 **{role.upper()} list** abhi khali hai.")
            return
        body = "\n".join(f"• `{uid}`" for uid in ids[:30])
        await safe_reply_text(message, f"📋 **{role.upper()} List ({len(ids)}):**\n{body}")
        return

    target_uid = None
    if message.reply_to_message and message.reply_to_message.from_user:
        cand = message.reply_to_message.from_user.id
        if cand == bot_me.id and message.chat and message.chat.type == ChatType.PRIVATE and message.chat.id != bot_me.id:
            target_uid = message.chat.id
        else:
            target_uid = cand
    elif len(getattr(message, "command", [])) >= 2 and re.fullmatch(r"\d+", str(message.command[1]).strip()):
        target_uid = int(message.command[1])
    elif message.chat and message.chat.type == ChatType.PRIVATE and message.chat.id != bot_me.id:
        target_uid = message.chat.id

    if not target_uid or target_uid <= 0 or target_uid == bot_me.id:
        await safe_reply_text(message, f"Usage: `/{cmd} <user_id>` ya kisi valid user ke message pe reply karke run karo.")
        return

    if cmd == "ignore":
        set_userbot_acl(bot_me.id, target_uid, "ignore")
        await safe_reply_text(message, f"🚫 User `{target_uid}` ignore list me add ho gaya — inhe auto-reply nahi jayega.")
    elif cmd == "unignore":
        remove_userbot_acl(bot_me.id, target_uid, "ignore")
        await safe_reply_text(message, f"✅ User `{target_uid}` ignore list se hata diya gaya.")
    elif cmd == "vip":
        set_userbot_acl(bot_me.id, target_uid, "vip")
        await safe_reply_text(message, f"⭐ User `{target_uid}` VIP list me add ho gaya — priority & deeper warmth active!")
    elif cmd == "unvip":
        remove_userbot_acl(bot_me.id, target_uid, "vip")
        await safe_reply_text(message, f"✅ User `{target_uid}` VIP list se hata diya gaya.")
    elif cmd == "resume":
        from nexichat.ai.human_realism import clear_owner_takeover
        clear_owner_takeover(bot_me.id, target_uid)
        await safe_reply_text(message, f"▶️ User `{target_uid}` ke liye AI auto-reply turant resume kar diya gaya (updated context ke saath).")


@Client.on_message(filters.outgoing & filters.private, group=4)
async def capture_owner_manual_dm_context(client: Client, message: Message):
    """
    Owner-Active Continuity (NEVER mutes the userbot!):
    When the owner manually types in a DM on their Telegram ID, record that turn in DM memory
    so when the other person replies next, AI understands what the owner said and continues naturally.
    """
    try:
        bot_me = await safe_get_me(client)
        if not bot_me or not is_userbot_me(bot_me):
            return
        if not message.chat or message.chat.id == bot_me.id or getattr(message.chat, "is_bot", False):
            return
        text = get_msg_text(message).strip()
        if not text or text.startswith(("/", "!", ".")):
            return
        # Never persist or self-learn owner secrets (bot tokens, API keys, Mongo URIs, or long Pyrogram session strings)
        if redact_secrets(text) != text or (len(text) >= 120 and " " not in text and re.fullmatch(r"[A-Za-z0-9_\-+/=]+", text)):
            return
        from nexichat.healing.userbot_shield import userbot_shield
        from nexichat.ai.human_realism import is_bot_sent_dm
        if (
            userbot_shield.was_bot_sent_msg_id(bot_me.id, message.chat.id, getattr(message, "id", None))
            or userbot_shield.was_bot_sent(bot_me.id, message.chat.id, text)
            or is_bot_sent_dm(bot_me.id, message.chat.id, text)
        ):
            return
        # Genuine Owner manual reply: auto-clear Userbot AFK & deliver missed DM summary to Saved Messages
        try:
            from nexichat.database.chatbot import get_user_afk, remove_user_afk
            owner_afk = await get_user_afk(bot_me.id, bot_id=bot_me.id)
            if owner_afk:
                await remove_user_afk(bot_me.id, bot_id=bot_me.id)
                missed_notes = userbot_shield.pop_afk_summary(bot_me.id)
                if missed_notes:
                    summary_lines = [
                        f"• **{n.get('sender_name', 'Friend')}**: {n.get('text', '')}"
                        for n in missed_notes[-10:]
                    ]
                    await safe_send_message(
                        client,
                        "me",
                        "🟢 **Welcome back! Your Userbot AFK has been cleared.**\n\n"
                        "📬 **Missed DM Notes while you were AFK:**\n" + "\n".join(summary_lines),
                        silent_errors=True,
                    )
        except Exception:
            pass
        # Genuine Owner manual reply: temporarily pause auto-reply in THIS DM & refresh history cache
        _TG_HISTORY_SYNC_TS.pop((bot_me.id, message.chat.id), None)
        try:
            from nexichat.ai.human_realism import record_owner_manual_takeover
            record_owner_manual_takeover(bot_me.id, message.chat.id, owner_text=text)
            chat_turn_coordinator.cancel_chat_pending_burst(message.chat.id, bot_id=bot_me.id)
        except Exception:
            pass
        from nexichat.database.chatbot import append_user_context, save_dm_message
        await save_dm_message(message.chat.id, "anshika", text, bot_id=bot_me.id)
        append_user_context(message.chat.id, "anshika", text, bot_id=bot_me.id)
        record_timeline_event(
            "dm",
            user_id=int(message.chat.id),
            chat_id=0,
            bot_id=bot_me.id,
            role="assistant",
            sender_name="Anshika",
            text=text,
        )
        # Userbot Self-Learning: learn owner's real natural Hinglish style from last user message -> owner reply
        try:
            from nexichat.ai.self_learning import learn_from_owner_manual_reply
            from nexichat.database.chatbot import get_dm_history
            hist = await get_dm_history(message.chat.id, limit=6, bot_id=bot_me.id)
            last_u = next((h.get("text", "") for h in reversed(hist or []) if h.get("role") == "user" and h.get("text")), "")
            if last_u:
                learn_from_owner_manual_reply(last_u, text)
            from nexichat.healing.userbot_evolution import learn_owner_dm_style_dna
            learn_owner_dm_style_dna(bot_me.id, text, peer_user_id=message.chat.id)
        except Exception:
            pass
    except Exception:
        pass


@Client.on_message(
    (filters.incoming & (filters.group | filters.private)),
    group=3
)
async def auto_chatbot_listener(client: Client, message: Message):
    """Conversational girl listener for cloned bots."""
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
                    is_main_bot=False,
                )
                return

    if not is_instance_leader_for_reply():
        _me_st = getattr(client, "me", None)
        _bid_st = getattr(_me_st, "id", 0) or 0
        log_gate_reject(
            logger,
            "leader_standby",
            bot_id=_bid_st,
            chat_id=_chat_id_early,
            user_id=_uid_early,
            reason="standby",
            always_log=True,
        )
        return

    bot_me = await safe_get_me(client)
    if not bot_me:
        log_gate_reject(logger, "get_me_none", chat_id=_chat_id_early, user_id=_uid_early, reason="safe_get_me_failed", always_log=True)
        return
    bot_id = bot_me.id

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

    # 3. Ignore own messages (critical loop-breaker for userbot ID clones)
    if message.from_user.id == bot_id:
        log_gate_reject(logger, "self_message", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="own_message")
        return

    raw_text = _pre_raw_text
    bot_username = (getattr(bot_me, "username", None) or "").lower()
    is_private = message.chat.type == ChatType.PRIVATE
    is_reply_to_bot = bool(
        message.reply_to_message
        and message.reply_to_message.from_user
        and message.reply_to_message.from_user.id == bot_id
    )
    mention_reason = detect_mention_reason(message, bot_me, raw_text) if not is_private else ""
    is_mentioned = bool(mention_reason in {"username_mention", "text_mention", "name_call"} or is_message_mentioning_bot(message, bot_me, raw_text))
    is_tagged_group = bool((not is_private) and (is_mentioned or is_reply_to_bot))
    if not is_private:
        log_clone_identity_once(logger, bot_me, stage="first_group")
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
            if not is_private and not is_mentioned and not is_reply_to_bot:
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
    if message.dice:
        log_gate_reject(logger, "dice_or_command", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="dice_or_command", always_log=is_tagged_group)
        return

    is_dot_cmd = raw_text.startswith(".") and len(raw_text) > 1 and raw_text[1].isalpha()
    if raw_text.startswith(("/", "!")) or is_dot_cmd or raw_text.lower().strip() in ["dice", "roll", "dart", "basket", "football", "slot", "bowling"]:
        log_gate_reject(logger, "dice_or_command", bot_id=bot_id, chat_id=_chat_id_early, user_id=_uid_early, reason="dice_or_command", always_log=is_tagged_group)
        return

    user_id = message.from_user.id
    chat_id = message.chat.id
    is_userbot = is_userbot_me(bot_me)
    current_time = datetime.now(_IST_CB_TZ)

    # Do NOT leak private contacts/chats from personal userbot ID clones into central Telegram DB
    log_client = None if is_userbot else client
    if message.chat.type == ChatType.PRIVATE:
        await add_served_cuser(bot_id, user_id, client=log_client, user=message.from_user)
    else:
        await add_served_cchat(bot_id, chat_id, client=log_client, chat=message.chat)

    if not await is_chatbot_enabled(chat_id, bot_id=bot_id):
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

    # Point 18: Single directed-other-bot check AFTER mention/reply flags are known (explicit tag never dropped)
    from nexichat.utils.tg_compat import get_bot_usernames as _get_bus_chk
    if not is_private and is_group_directed_to_other_bot(
        message,
        bot_id=bot_id,
        bot_username=bot_username,
        bot_usernames=_get_bus_chk(bot_me),
        raw_text=raw_text,
        is_reply_to_bot=is_reply_to_bot,
        is_mentioned=is_mentioned,
    ):
        log_gate_reject(logger, "other_bot", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="directed_to_other_bot", always_log=is_tagged_group)
        return

    if not is_private and raw_text.strip() and not raw_text.lstrip().startswith(("/", "!", ".")):
        _ru = getattr(getattr(message, "reply_to_message", None), "from_user", None)
        _r_name = (getattr(_ru, "first_name", "") or "") if (_ru and getattr(_ru, "id", None) != user_id) else ""
        record_recent_group_message(
            chat_id,
            message.from_user.first_name or "Friend",
            raw_text.strip(),
            bot_id=bot_id,
            reply_to_user_name=_r_name,
        )

    # Userbot ID Clones: In groups, ONLY reply when directly replied to or tagged/mentioned by a real member!
    # Check BEFORE userbot_shield.allow_reply so random unmentioned group chatter never burns reply quota.
    if is_userbot and not is_private and not is_reply_to_bot and not is_mentioned:
        log_gate_reject(logger, "userbot_unmentioned", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="group_not_mentioned")
        return

    # LIVE-FORGET-STOP-1: Unified STOP/FORGET/cooldown gate (clone/userbot parity)
    from nexichat.ai.stop_forget_guard import handle_stop_forget_gate
    if await handle_stop_forget_gate(
        client,
        message,
        raw_text,
        bot_id=bot_id,
        is_private=is_private,
        is_addressed=(is_private or is_mentioned or is_reply_to_bot),
        is_main_bot=False,
    ):
        log_gate_reject(logger, "stop_cooldown", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="stop_or_cooldown", always_log=is_tagged_group)
        return

    # Persistent Ignore ACL & Anti-Ban Safety Shield for Telegram Userbots
    try:
        from nexichat.database.cold_store import has_userbot_acl
        if has_userbot_acl(bot_id, user_id, "ignore"):
            log_gate_reject(logger, "userbot_acl", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="acl_ignore", always_log=is_tagged_group)
            return
        if is_userbot:
            from nexichat.healing.userbot_shield import userbot_shield
            _is_vip = has_userbot_acl(bot_id, user_id, "vip")
            _allowed, _reason = userbot_shield.allow_reply(bot_id, is_vip=_is_vip, is_stranger=False, user_id=user_id, is_explicit_group_tag=is_tagged_group)
            if not _allowed and _reason == "minute_rate_limit":
                for _ in range(2):
                    _wait_s = min(15.0, userbot_shield.get_minute_retry_wait_s(bot_id, is_vip=_is_vip))
                    if _wait_s <= 0.0:
                        break
                    await asyncio.sleep(_wait_s)
                    _allowed, _reason = userbot_shield.allow_reply(bot_id, is_vip=_is_vip, is_stranger=False, user_id=user_id, is_explicit_group_tag=is_tagged_group)
                    if _allowed or _reason != "minute_rate_limit":
                        break
            if not _allowed:
                log_gate_reject(logger, "userbot_shield", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason=str(_reason or "blocked"), always_log=is_tagged_group)
                return
            if message.chat.type == ChatType.PRIVATE:
                from nexichat.ai.human_realism import is_owner_takeover_active, note_user_dm_during_owner_takeover
                if is_owner_takeover_active(bot_id, user_id):
                    # Owner is actively chatting: record user's message & queue auto-resume check when Owner pauses out!
                    note_user_dm_during_owner_takeover(bot_id, user_id)
                    _TG_HISTORY_SYNC_TS.pop((bot_id, user_id), None)
                    if raw_text.strip():
                        try:
                            from nexichat.database.chatbot import append_user_context, save_dm_message
                            await save_dm_message(user_id, "user", raw_text.strip(), bot_id=bot_id)
                            append_user_context(user_id, "user", raw_text.strip(), bot_id=bot_id)
                            record_timeline_event(
                                "dm",
                                user_id=int(user_id),
                                chat_id=0,
                                bot_id=bot_id,
                                role="user",
                                sender_name=message.from_user.first_name or "Friend",
                                text=raw_text.strip(),
                            )
                        except Exception:
                            pass
                    return
                from nexichat.healing.userbot_evolution import (
                    auto_evolve_userbot_contact_tier,
                    clear_userbot_peer_quarantine,
                )
                clear_userbot_peer_quarantine(bot_id, user_id)
                auto_evolve_userbot_contact_tier(bot_id, user_id, owner_replied=False)
                await sync_telegram_private_dm_history(
                    client,
                    user_id,
                    bot_id,
                    user_name=getattr(message.from_user, "first_name", None) or "Friend",
                    limit=40,
                )
    except Exception as _ub_gate_err:
        logger.warning("userbot_shield/history gate notice for %s: %s: %s", bot_id, type(_ub_gate_err).__name__, _ub_gate_err)

    # Passive self-learning across ALL group chats + Smart Single-Human Focus Group Gate
    if not is_private:
        replied_msg = getattr(message, "reply_to_message", None)
        replied_u = getattr(replied_msg, "from_user", None) if replied_msg else None
        if raw_text.strip():
            track_task(
                record_group_observation(
                    chat_id,
                    user_id,
                    raw_text,
                    user_name=message.from_user.first_name or "Friend",
                    username=getattr(message.from_user, "username", "") or "",
                    bot_id=bot_id,
                    chat_title=getattr(getattr(message, "chat", None), "title", "") or "",
                    reply_to_user_id=getattr(replied_u, "id", None),
                    reply_to_user_name=getattr(replied_u, "first_name", "") or "",
                    reply_to_is_bot=bool(getattr(replied_u, "is_bot", False)),
                    reply_to_text=get_msg_text(replied_msg) if replied_msg else "",
                    client=client,
                    allow_learn=(not is_userbot),
                    abusive_check=is_abusive,
                    is_owner_sender=await is_owner(bot_id, user_id, kind="id" if is_userbot else "bot"),
                ),
                name="clone_passive_obs",
            )
        record_group_fight_signal(bot_id, chat_id, raw_text, is_abusive_fn=is_abusive)
        if replied_u and not replied_u.is_bot and replied_u.id != bot_id and replied_u.id != user_id:
            if not is_mentioned:
                log_gate_reject(logger, "reply_to_other_human", bot_id=bot_id, chat_id=chat_id, user_id=user_id, reason="human_reply_unmentioned")
                return
        bot_first_name = getattr(bot_me, "first_name", None) or "anshika"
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
                track_task(maybe_react_group_silent(client, message, raw_text, bot_id=bot_id), name="clone_grp_silent_react")
            return

    # Clean expired blocks and stale message counts per (bot_id, chat_id, user_id)
    flood_key = (bot_id, chat_id, user_id)
    # O(1) lazy expiry check + bounded eviction per (bot, chat, user) (T1-25 parity)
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
                )
            return

    saved_name = await get_user_nickname(user_id, bot_id=bot_id)
    user_name = saved_name or message.from_user.first_name or "Friend"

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
        log_client=log_client,
        db_bot_id=bot_id,
    ):
        return

    # 6. Text (debounced in DM, read-receipt BEFORE typing, unquoted DM send)
    if not message.text:
        return

    clean_text = message.text
    from nexichat.utils.tg_compat import get_bot_usernames
    for _bu in get_bot_usernames(bot_me):
        clean_text = re.sub(rf"@{re.escape(_bu)}\b", "", clean_text, flags=re.IGNORECASE).strip()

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
                await save_user_nickname(user_id, extracted, bot_id=bot_id)
                cur_name = extracted.title() if extracted.isascii() else extracted

        from nexichat.ai.safety_guards import detect_self_harm_crisis, get_crisis_support_reply, detect_crisis_language
        if detect_self_harm_crisis(merged_text):
            return get_crisis_support_reply(detect_crisis_language(merged_text))

        clone_kind = "id" if is_userbot else "bot"
        _cb_scope = f"chat:{chat_id}" if chat_id is not None else ""
        try:
            from nexichat.healing.clone_brain import clone_brain
            in_cd, _cd_reason = clone_brain.is_in_cooldown(bot_id, clone_kind, scope=_cb_scope)
            if in_cd:
                return "hii thoda network slow h abhi, 1 min me baat karte h"
        except Exception:
            clone_brain = None

        t0 = time.monotonic()
        try:
            quoted_ctx = extract_ephemeral_message_context(latest_msg)
            c_title = getattr(getattr(latest_msg, "chat", None), "title", None) if not is_private else None
            sec_prompt = await resolve_business_secretary_prompt(latest_msg, bot_id=bot_id)
            if clone_brain is not None:
                try:
                    c_hint = clone_brain.get_adaptive_hint(bot_id, clone_kind)
                    if c_hint:
                        sec_prompt = f"{sec_prompt}\n{c_hint}".strip() if sec_prompt else c_hint
                except Exception:
                    pass
            response_text = await generate_conversational_response(
                merged_text,
                cur_name,
                client=client,
                user_id=user_id,
                bot_id=bot_id,
                chat_id=None if is_private else chat_id,
                quoted_context=quoted_ctx,
                chat_title=c_title,
                secretary_prompt=sec_prompt,
            )
            if response_text == "":
                return ""
            final_resp = response_text or "hii kya chal raha hai aaj"
            elapsed_ms = (time.monotonic() - t0) * 1000.0
            try:
                from nexichat.modules.clones.clone import record_clone_reply_stat
                record_clone_reply_stat(bot_id, is_userbot=is_userbot)
            except Exception:
                pass
            if clone_brain is not None:
                try:
                    tone_tag = "short_crisp" if len(final_resp) <= 45 else "warm_hinglish"
                    clone_brain.record_exchange(bot_id, clone_kind, ok=True, latency_ms=elapsed_ms, tone=tone_tag)
                except Exception:
                    pass
            if not is_private:
                bot_display = getattr(bot_me, "first_name", None) or "Anshika"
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
                        bot_id=getattr(getattr(client, "me", None), "id", None),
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

                from nexichat.utils.tg_compat import track_task as _track_task
                _track_task(asyncio.wait_for(_post_turn_memory_bg(), timeout=20.0), name="mplugin_chatbot:post_turn_memory")
            return final_resp
        except Exception as e:
            if clone_brain is not None:
                try:
                    fw_s = float(getattr(e, "value", 0) or 0) if "FLOOD" in type(e).__name__.upper() else 0.0
                    clone_brain.record_exchange(
                        bot_id,
                        clone_kind,
                        ok=False,
                        latency_ms=(time.monotonic() - t0) * 1000.0,
                        flood_wait_s=fw_s,
                        scope=_cb_scope,
                    )
                    if is_userbot:
                        from nexichat.healing.userbot_evolution import (
                            record_userbot_floodwait,
                            record_userbot_peer_error,
                        )
                        if fw_s > 0:
                            record_userbot_floodwait(bot_id, fw_s)
                        record_userbot_peer_error(bot_id, user_id, str(e))
                except Exception:
                    pass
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


async def auto_edited_clone_chatbot_listener(client: Client, message: Message):
    """Update pending clone DM draft when user edits a typo before reply generation starts."""
    if not getattr(message, "from_user", None):
        return
    if is_bot_or_automated_sender(message, allow_private_channel=(getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE)):
        return
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0) or 0
    if bot_me and message.from_user.id == bot_id:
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


if hasattr(Client, "on_edited_message"):
    auto_edited_clone_chatbot_listener = Client.on_edited_message(
        (filters.private | filters.group),
        group=3,
    )(auto_edited_clone_chatbot_listener)


async def auto_clone_business_connection_handler(client: Client, connection):
    """Persist Telegram Business Secretary Mode connection status for clone bots."""
    await handle_business_connection_update(client, connection)


async def _maybe_send_business_crisis_bypass(client: Client, message: Message) -> None:
    """W4-3s: Bypass business-DM gate ONLY for genuine incoming customer crisis (never bot/owner/outgoing)."""
    if getattr(message, "outgoing", False):
        return
    _fu = getattr(message, "from_user", None)
    if _fu is None or getattr(_fu, "is_bot", False) or getattr(_fu, "is_self", False):
        return
    _b_uid = int(getattr(_fu, "id", 0) or 0)
    if _b_uid <= 0:
        return
    _b_me = await safe_get_me(client)
    _b_id = getattr(_b_me, "id", 0) if _b_me else 0
    if _b_id and _b_uid == int(_b_id):
        return
    def _real_fwd_bc(val):
        return val is not None and not isinstance(val, bool) and type(val).__name__ not in ("MagicMock", "AsyncMock", "NonCallableMagicMock")
    if any(_real_fwd_bc(getattr(message, _fa, None)) for _fa in ("forward_from", "forward_from_chat", "forward_sender_name", "forward_origin", "forward_date")):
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
        await send_immediate_crisis_reply(client, message, _biz_txt, bot_id=_b_id, user_id=_b_uid)


async def auto_clone_business_chatbot_listener(client: Client, message: Message):
    """Handle incoming Telegram Business DMs for cloned bots without echoing owner (W4-3r/W4-3s crisis bypass)."""
    if record_business_owner_takeover_if_outgoing(message):
        return
    if not await should_process_business_message(client, message):
        await _maybe_send_business_crisis_bypass(client, message)
        return
    await auto_chatbot_listener(client, message)


async def auto_edited_clone_business_chatbot_listener(client: Client, message: Message):
    """Update pending Business DM draft on clone bots when sender edits a typo (W4-3s crisis bypass)."""
    if record_business_owner_takeover_if_outgoing(message):
        return
    if not await should_process_business_message(client, message):
        await _maybe_send_business_crisis_bypass(client, message)
        return
    await auto_edited_clone_chatbot_listener(client, message)


async def auto_clone_deleted_business_chatbot_handler(client: Client, deleted):
    """Cancel queued clone DM drafts when a Business DM customer deletes messages."""
    await handle_deleted_business_messages(client, deleted)


if hasattr(Client, "on_business_connection"):
    auto_clone_business_connection_handler = Client.on_business_connection()(
        auto_clone_business_connection_handler
    )
if hasattr(Client, "on_business_message"):
    auto_clone_business_chatbot_listener = Client.on_business_message(group=3)(
        auto_clone_business_chatbot_listener
    )
if hasattr(Client, "on_edited_business_message"):
    auto_edited_clone_business_chatbot_listener = Client.on_edited_business_message(group=3)(
        auto_edited_clone_business_chatbot_listener
    )
if hasattr(Client, "on_deleted_business_messages"):
    auto_clone_deleted_business_chatbot_handler = Client.on_deleted_business_messages(group=3)(
        auto_clone_deleted_business_chatbot_handler
    )


@Client.on_message(filters.command(["checkin", "checkins", "followup"]))
async def checkin_pref_command(client: Client, message: Message):
    """Toggle proactive human DM follow-up check-ins: /checkin on|off|status (N2-35 offloaded + bot-scoped)."""
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    if bot_me and is_userbot_me(bot_me) and not _is_userbot_privileged_caller(bot_me, message):
        return
    eff_bid = int(getattr(bot_me, "id", 0) or 0)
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
        from nexichat.mplugin.system.callback import register_panel_opener
        register_panel_opener(getattr(getattr(sent, "chat", None), "id", 0), getattr(sent, "id", 0), message.from_user.id, bot_id=getattr(getattr(client, "me", None), "id", 0) or 0)


from nexichat.healing.watchdog import register_bounded_cache as _reg_catchup_cache

_CATCHUP_IN_PROGRESS: set[int] = set()
_CATCHUP_IN_PROGRESS_CLIENTS: set[int] = set()
_CATCHUP_DONE_CHATS = _reg_catchup_cache(BoundedDict(max_size=2000))
_TG_HISTORY_SYNC_TS = _reg_catchup_cache(BoundedDict(max_size=2000))
_CATCHUP_STATS: Dict[int, Dict[str, Any]] = _reg_catchup_cache(BoundedDict(max_size=200))


def get_userbot_catchup_snapshot() -> Dict[str, Any]:
    """Return aggregated live unread catchup & owner-resume metrics across active userbots."""
    accounts = len(_CATCHUP_STATS)
    pending = sum(int(v.get("pending_remaining") or 0) for v in _CATCHUP_STATS.values())
    replied = sum(int(v.get("total_replied") or 0) for v in _CATCHUP_STATS.values())
    resumed = sum(int(v.get("owner_resumed_total") or 0) for v in _CATCHUP_STATS.values())
    return {
        "accounts": accounts,
        "pending_remaining": pending,
        "total_replied": replied,
        "owner_resumed_total": resumed,
        "per_account": {str(k): dict(v) for k, v in _CATCHUP_STATS.items()},
    }


def _extract_catchup_turn_text(hm: Any, *, allow_media_tag: bool = True) -> str:
    """Extract clean text/caption or safe non-NSFW media cue from a historical DM message."""
    if not hm or getattr(hm, "dice", None):
        return ""
    if getattr(hm, "sticker", None):
        # Never store sticker file IDs or echo explicit stickers; use harmless emoji cue if safe
        em = str(getattr(hm.sticker, "emoji", "") or "").strip()
        if allow_media_tag and em and em not in ("🍆", "🍑", "💦", "🔞"):
            return em
        return ""
    txt = (get_msg_text(hm) or "").strip()
    if txt:
        return txt
    if not allow_media_tag:
        return ""
    if getattr(hm, "voice", None):
        return "User sent a voice note"
    if getattr(hm, "photo", None):
        return "[User sent a photo]"
    if getattr(hm, "video", None) or getattr(hm, "video_note", None):
        return "[User sent a video]"
    return ""


async def sync_telegram_private_dm_history(
    client: Any,
    chat_id: int,
    bot_id: Any,
    *,
    user_name: str = "Friend",
    limit: int = 40,
    force: bool = False,
) -> int:
    """
    Sync up to `limit` real Telegram private DM turns (User + Owner/Bot) into local/MongoDB
    history cache BEFORE generating a reply so Anshika analyzes the full conversation accurately.
    """
    if not client or not hasattr(client, "get_chat_history") or not chat_id:
        return 0
    skey = (bot_id, int(chat_id))
    now_t = time.time()
    last_sync = _TG_HISTORY_SYNC_TS.get(skey)
    if not force and last_sync and (now_t - float(last_sync)) < 300.0:
        return 0
    try:
        from nexichat.database.chatbot import hydrate_telegram_dm_turns

        raw_msgs = await _collect_chat_history_safe(client, chat_id, limit=limit, timeout_s=12.0)
        if not raw_msgs:
            _TG_HISTORY_SYNC_TS[skey] = now_t
            return 0

        # Ensure chronological order (oldest first)
        if len(raw_msgs) >= 2:
            f_id = getattr(raw_msgs[0], "id", 0) or 0
            l_id = getattr(raw_msgs[-1], "id", 0) or 0
            if isinstance(f_id, int) and isinstance(l_id, int) and f_id > l_id:
                raw_msgs = list(reversed(raw_msgs))

        turns = []
        for hm in raw_msgs:
            if getattr(hm, "service", None):
                continue
            htxt = _extract_catchup_turn_text(hm, allow_media_tag=False)
            if not htxt or htxt.startswith("/"):
                continue
            raw_dt = getattr(hm, "date", None)
            if isinstance(raw_dt, (int, float)):
                ts_val = float(raw_dt)
            elif isinstance(raw_dt, datetime):
                dt_u = raw_dt.astimezone(timezone.utc) if raw_dt.tzinfo else raw_dt.replace(tzinfo=timezone.utc)
                ts_val = dt_u.timestamp()
            else:
                ts_val = now_t
            role = "anshika" if getattr(hm, "outgoing", False) else "user"
            _rep_m = getattr(hm, "reply_to_message", None)
            if _rep_m is not None and not getattr(_rep_m, "service", None):
                _rep_txt = (get_msg_text(_rep_m) or "").strip()
                if _rep_txt:
                    _rep_snip = " ".join(_rep_txt.split())[:60]
                    htxt = f"[re: {_rep_snip}] {htxt}"
            turns.append({"role": role, "text": htxt, "time": ts_val})

        added = await hydrate_telegram_dm_turns(chat_id, bot_id, turns, user_name=user_name)
        _TG_HISTORY_SYNC_TS[skey] = time.time()
        return added
    except Exception as ex:
        logger.debug(f"Telegram history sync notice for {chat_id}: {ex}")
        return 0


async def _collect_chat_history_safe(
    client: Any, chat_id: Any, limit: int = 8, *, timeout_s: float = 12.0, offset_id: int = 0
) -> list:
    if not client or not hasattr(client, "get_chat_history"):
        return []
    async def _drain() -> list:
        kwargs = {"limit": limit}
        if offset_id > 0:
            kwargs["offset_id"] = int(offset_id)
        try:
            src = client.get_chat_history(chat_id, **kwargs)
        except TypeError:
            src = client.get_chat_history(chat_id, limit=limit)
        if asyncio.iscoroutine(src):
            src = await src
        if hasattr(src, "__aiter__"):
            return [m async for m in src]
        return list(src) if src else []
    try:
        return await asyncio.wait_for(_drain(), timeout=float(timeout_s))
    except Exception:
        return []


async def _scan_incoming_crisis_paged(
    client: Any,
    chat_id: Any,
    *,
    detect_fn: Any = None,
    max_pages: int = 25,
    page_size: int = 100,
) -> Tuple[str, Optional[Any]]:
    """W4-2t: Page through ALL unread/incoming messages via offset_id until an outgoing/bot boundary."""
    if detect_fn is None:
        from nexichat.ai.safety_guards import detect_self_harm_crisis as detect_fn
    offset_id = 0
    seen_ids = set()
    first_latest = None
    for _ in range(max_pages):
        batch = await _collect_chat_history_safe(client, chat_id, limit=page_size, timeout_s=10.0, offset_id=offset_id)
        if not batch:
            break
        if len(batch) >= 2:
            _fid0 = getattr(batch[0], "id", 0) or 0
            _lid0 = getattr(batch[-1], "id", 0) or 0
            if isinstance(_fid0, int) and isinstance(_lid0, int) and _fid0 < _lid0:
                batch = list(reversed(batch))
        if first_latest is None and batch:
            first_latest = batch[0]
        progressed = False
        min_id = None
        stop_scanning = False
        for _pm in batch:
            _mid = int(getattr(_pm, "id", 0) or 0)
            if _mid and _mid in seen_ids:
                continue
            if _mid:
                seen_ids.add(_mid)
                progressed = True
                min_id = _mid if min_id is None else min(min_id, _mid)
            if getattr(_pm, "outgoing", False) or is_bot_or_automated_sender(_pm, allow_private_channel=False):
                stop_scanning = True
                break
            _ptxt = _extract_catchup_turn_text(_pm, allow_media_tag=False)
            if _ptxt and detect_fn(_ptxt):
                return _ptxt, first_latest
        if stop_scanning or not progressed or min_id is None or len(batch) < page_size:
            break
        offset_id = min_id
    return "", first_latest


async def _collect_dialogs_safe(client: Any, limit: int = 250, *, timeout_s: float = 20.0) -> list:
    if not client or not hasattr(client, "get_dialogs"):
        return []
    async def _drain() -> list:
        dlg_src = client.get_dialogs(limit=limit)
        if asyncio.iscoroutine(dlg_src):
            dlg_src = await dlg_src
        if hasattr(dlg_src, "__aiter__"):
            return [dlg async for dlg in dlg_src]
        return list(dlg_src) if dlg_src else []
    try:
        return await asyncio.wait_for(_drain(), timeout=float(timeout_s))
    except Exception:
        return []


async def scan_userbot_pending_summary(
    client: Any,
    *,
    dialog_limit: int = 250,
    max_age_hours: float = 168.0,
) -> Dict[str, Any]:
    """Read-only diagnostic scan reporting exact pending unread DMs & active owner takeovers."""
    me = await safe_get_me(client)
    bot_id = int(getattr(me, "id", 0) or 0) if me else 0
    prev = dict(_CATCHUP_STATS.get(bot_id) or {})
    if not me or not is_userbot_me(me) or not hasattr(client, "get_dialogs"):
        return {
            "bot_id": bot_id,
            "eligible_unread": 0,
            "unread_private_total": 0,
            "owner_takeover_active": 0,
            "owner_resumes_queued": 0,
            "total_replied": int(prev.get("total_replied") or 0),
            "skipped": {},
        }

    from nexichat.ai.human_realism import _OWNER_RESUME_WATCH, is_owner_takeover_active
    from nexichat.database.cold_store import has_userbot_acl

    raw_dialogs = await _collect_dialogs_safe(client, limit=dialog_limit)
    now_utc = datetime.now(timezone.utc)
    now_ts = time.time()
    skipped = {"paused_takeover": 0, "ignored": 0, "bot": 0, "old": 0, "outgoing": 0, "disabled": 0, "empty": 0}
    unread_private = 0
    eligible = 0
    active_takeovers = 0

    for dlg in raw_dialogs:
        chat = getattr(dlg, "chat", None)
        if not chat or getattr(chat, "type", None) != ChatType.PRIVATE:
            continue
        chat_id = getattr(chat, "id", None)
        if not isinstance(chat_id, int) or chat_id <= 0 or chat_id in (bot_id, 777000):
            continue
        if is_owner_takeover_active(bot_id, chat_id, now_ts=now_ts):
            active_takeovers += 1
        if int(getattr(dlg, "unread_messages_count", 0) or 0) <= 0:
            continue
        unread_private += 1
        if getattr(chat, "is_bot", False):
            skipped["bot"] += 1
            continue
        top_msg = getattr(dlg, "top_message", None)
        if not top_msg or getattr(top_msg, "outgoing", False):
            skipped["outgoing"] += 1
            continue
        if is_bot_or_automated_sender(top_msg, allow_private_channel=False):
            skipped["bot"] += 1
            continue
        raw_dt = getattr(top_msg, "date", None)
        if isinstance(raw_dt, (int, float)):
            dt_utc = datetime.fromtimestamp(float(raw_dt), tz=timezone.utc)
        elif isinstance(raw_dt, datetime):
            dt_utc = raw_dt.astimezone(timezone.utc) if raw_dt.tzinfo else raw_dt.replace(tzinfo=timezone.utc)
        else:
            dt_utc = None
        if dt_utc is not None and (now_utc - dt_utc).total_seconds() > max_age_hours * 3600.0:
            skipped["old"] += 1
            continue
        if has_userbot_acl(bot_id, chat_id, "ignore"):
            skipped["ignored"] += 1
            continue
        if is_owner_takeover_active(bot_id, chat_id, now_ts=now_ts):
            skipped["paused_takeover"] += 1
            continue
        if not _extract_catchup_turn_text(top_msg, allow_media_tag=True):
            skipped["empty"] += 1
            continue
        eligible += 1

    resumes_queued = sum(1 for (bid, _uid) in _OWNER_RESUME_WATCH.keys() if bid == (bot_id or "main"))
    return {
        "bot_id": bot_id,
        "dialogs_scanned": len(raw_dialogs),
        "unread_private_total": unread_private,
        "eligible_unread": eligible,
        "owner_takeover_active": active_takeovers,
        "owner_resumes_queued": resumes_queued,
        "total_replied": int(prev.get("total_replied") or 0),
        "skipped": skipped,
    }


async def catchup_userbot_unread_dms(
    client: Client,
    *,
    max_chats: int = 40,
    max_age_hours: float = 168.0,
    delay_between_chats_s: float = 3.5,
    initial_delay_s: float = 8.0,
    dialog_limit: int = 250,
    include_owner_resumes: bool = True,
) -> int:
    """Catch up recent unread private DMs + expired Owner-takeover chats with full conversation sync."""
    if not client or not hasattr(client, "get_dialogs"):
        return 0
    _cli_guard_key = id(client)
    if _cli_guard_key in _CATCHUP_IN_PROGRESS_CLIENTS:
        return 0
    _CATCHUP_IN_PROGRESS_CLIENTS.add(_cli_guard_key)
    bot_id = 0
    try:
        me = await safe_get_me(client)
        if not me or not is_userbot_me(me):
            _CATCHUP_IN_PROGRESS_CLIENTS.discard(_cli_guard_key)
            return 0
        bot_id = int(getattr(me, "id", 0) or 0)
        if not bot_id or bot_id in _CATCHUP_IN_PROGRESS:
            _CATCHUP_IN_PROGRESS_CLIENTS.discard(_cli_guard_key)
            bot_id = 0
            return 0
        _CATCHUP_IN_PROGRESS.add(bot_id)
    except Exception:
        _CATCHUP_IN_PROGRESS_CLIENTS.discard(_cli_guard_key)
        raise
    if not bot_id:
        _CATCHUP_IN_PROGRESS_CLIENTS.discard(_cli_guard_key)
        return 0
    replied_count = 0
    resumed_count = 0
    prev_stat = dict(_CATCHUP_STATS.get(bot_id) or {})
    total_replied_acc = int(prev_stat.get("total_replied") or 0)
    total_resumed_acc = int(prev_stat.get("owner_resumed_total") or 0)
    skipped = {"paused_takeover": 0, "ignored": 0, "bot": 0, "old": 0, "outgoing": 0, "disabled": 0, "empty": 0, "rate_limited": 0}
    eligible_total = 0

    try:
        if initial_delay_s > 0:
            await asyncio.sleep(float(initial_delay_s))

        from nexichat.ai.chat_flow import (
            deliver_chat_reply,
            mark_as_read,
            split_human_bubbles,
        )
        from nexichat.ai.safety_guards import detect_disinterest_or_signoff
        from nexichat.ai.human_realism import (
            get_ready_owner_resume_targets,
            is_owner_takeover_active,
            mark_owner_resume_handled,
        )
        from nexichat.database.cold_store import has_userbot_acl
        from nexichat.healing.userbot_shield import userbot_shield

        try:
            from pyrogram.errors import FloodWait
        except Exception:
            FloodWait = None

        _shield_paused, _p_reason, _ = userbot_shield.is_paused(bot_id)

        raw_dialogs = await _collect_dialogs_safe(client, limit=dialog_limit)
        now_utc = datetime.now(timezone.utc)
        candidates = []

        for dlg in raw_dialogs:
            chat = getattr(dlg, "chat", None)
            if not chat or getattr(chat, "type", None) != ChatType.PRIVATE:
                continue
            chat_id = getattr(chat, "id", None)
            if not isinstance(chat_id, int) or chat_id <= 0 or chat_id in (bot_id, 777000):
                continue
            if int(getattr(dlg, "unread_messages_count", 0) or 0) <= 0:
                continue
            if getattr(chat, "is_bot", False):
                skipped["bot"] += 1
                continue

            top_msg = getattr(dlg, "top_message", None)
            if not top_msg or getattr(top_msg, "outgoing", False):
                skipped["outgoing"] += 1
                continue
            if is_bot_or_automated_sender(top_msg, allow_private_channel=False):
                skipped["bot"] += 1
                continue

            raw_dt = getattr(top_msg, "date", None)
            if isinstance(raw_dt, (int, float)):
                dt_utc = datetime.fromtimestamp(float(raw_dt), tz=timezone.utc)
            elif isinstance(raw_dt, datetime):
                dt_utc = raw_dt.astimezone(timezone.utc) if raw_dt.tzinfo else raw_dt.replace(tzinfo=timezone.utc)
            else:
                dt_utc = None
            if dt_utc is not None and (now_utc - dt_utc).total_seconds() > max_age_hours * 3600.0:
                skipped["old"] += 1
                continue

            top_id = getattr(top_msg, "id", None)
            if top_id is not None and _CATCHUP_DONE_CHATS.get((bot_id, chat_id)) == top_id:
                continue
            from nexichat.ai.safety_guards import detect_self_harm_crisis as _cu_detect_crisis
            _top_txt_pre = _extract_catchup_turn_text(top_msg, allow_media_tag=False)
            _pre_crisis_text = _top_txt_pre if (_top_txt_pre and _cu_detect_crisis(_top_txt_pre)) else ""
            _top_is_crisis = bool(_pre_crisis_text)
            _skip_reason_pre = None
            if not _top_is_crisis:
                if _shield_paused:
                    _skip_reason_pre = "rate_limited"
                elif has_userbot_acl(bot_id, chat_id, "ignore"):
                    _skip_reason_pre = "ignored"
                else:
                    try:
                        from nexichat.healing.userbot_evolution import is_userbot_peer_quarantined
                        if is_userbot_peer_quarantined(bot_id, chat_id):
                            _skip_reason_pre = "ignored"
                    except Exception:
                        pass
                if _skip_reason_pre is None and is_owner_takeover_active(bot_id, chat_id):
                    _skip_reason_pre = "paused_takeover"
                if _skip_reason_pre is None and not await is_chatbot_enabled(chat_id, bot_id=bot_id):
                    _skip_reason_pre = "disabled"
                # W4-2r/W4-2s/W4-2t: Page through ALL unread incoming messages (no 200 cap)
                if _skip_reason_pre is not None or int(getattr(dlg, "unread_messages_count", 1) or 1) > 6:
                    _found_ctext, _ = await _scan_incoming_crisis_paged(client, chat_id, detect_fn=_cu_detect_crisis)
                    if _found_ctext:
                        _top_is_crisis = True
                        _pre_crisis_text = _found_ctext
                    if _skip_reason_pre is not None and not _top_is_crisis:
                        skipped[_skip_reason_pre] += 1
                        continue
            candidates.append((dlg, chat, chat_id, top_msg, top_id, "", _pre_crisis_text))

        # Also queue expired Owner-takeover chats where Owner stepped away and User replied last
        seen_cids = {c[2] for c in candidates}
        if include_owner_resumes:
            from nexichat.ai.safety_guards import detect_self_harm_crisis as _res_detect_crisis
            for resume_uid in get_ready_owner_resume_targets(bot_id):
                if resume_uid in seen_cids or resume_uid in (bot_id, 777000):
                    continue
                _res_blocked_ignore = has_userbot_acl(bot_id, resume_uid, "ignore") or is_owner_takeover_active(bot_id, resume_uid)
                _res_disabled = not await is_chatbot_enabled(resume_uid, bot_id=bot_id)
                try:
                    _res_crisis_text, latest_m = await _scan_incoming_crisis_paged(client, resume_uid, detect_fn=_res_detect_crisis)
                    if latest_m is None:
                        if not _res_blocked_ignore:
                            mark_owner_resume_handled(bot_id, resume_uid)
                        continue
                    if getattr(latest_m, "outgoing", False) or is_bot_or_automated_sender(latest_m, allow_private_channel=False):
                        mark_owner_resume_handled(bot_id, resume_uid)
                        continue
                    _res_crisis = bool(_res_crisis_text)
                    # W4-2r: Owner-resume crisis bypasses ignore/takeover/disabled/signoff gates
                    if not _res_crisis:
                        if _res_blocked_ignore:
                            continue
                        if _res_disabled:
                            mark_owner_resume_handled(bot_id, resume_uid)
                            continue
                        raw_dt = getattr(latest_m, "date", None)
                        if isinstance(raw_dt, datetime):
                            dt_u = raw_dt.astimezone(timezone.utc) if raw_dt.tzinfo else raw_dt.replace(tzinfo=timezone.utc)
                            if (now_utc - dt_u).total_seconds() > 6 * 3600.0:
                                mark_owner_resume_handled(bot_id, resume_uid)
                                continue
                        l_txt = _extract_catchup_turn_text(latest_m, allow_media_tag=True)
                        if not l_txt or detect_disinterest_or_signoff(l_txt):
                            mark_owner_resume_handled(bot_id, resume_uid)
                            continue
                    r_chat = getattr(latest_m, "chat", None) or SimpleNamespace(id=resume_uid, first_name="Friend", is_bot=False)
                    r_dlg = SimpleNamespace(chat=r_chat, unread_messages_count=2, top_message=latest_m)
                    resume_hint = (
                        "[Situation Resume: Earlier the owner replied manually here and paused automation, "
                        "and now automation has resumed cleanly. Read the full prior chat history carefully and "
                        "respond naturally to the user's waiting message matching the ongoing conversation.]"
                    )
                    candidates.append((r_dlg, r_chat, resume_uid, latest_m, getattr(latest_m, "id", None), resume_hint, _res_crisis_text))
                    seen_cids.add(resume_uid)
                except Exception:
                    mark_owner_resume_handled(bot_id, resume_uid)

        eligible_total = len(candidates)

        for dlg, chat, chat_id, top_msg, top_id, resume_hint, pre_crisis_text in candidates:
            if replied_count >= max_chats:
                break
            from nexichat.ai.safety_guards import detect_self_harm_crisis, get_crisis_support_reply, detect_crisis_language
            from nexichat.ai.chat_flow import is_crisis_reply_deduped, record_crisis_reply_delivered
            _top_txt_loop = _extract_catchup_turn_text(top_msg, allow_media_tag=False)
            _top_crisis_loop = bool(_top_txt_loop and detect_self_harm_crisis(_top_txt_loop))

            unread_n = min(6, max(2, int(getattr(dlg, "unread_messages_count", 1) or 1)))
            hist_msgs = await _collect_chat_history_safe(client, chat_id, limit=unread_n, timeout_s=10.0)

            if not hist_msgs:
                hist_msgs = [top_msg]
            elif len(hist_msgs) >= 2:
                first_id = getattr(hist_msgs[0], "id", 0) or 0
                last_id = getattr(hist_msgs[-1], "id", 0) or 0
                if isinstance(first_id, int) and isinstance(last_id, int) and first_id < last_id:
                    hist_msgs = list(reversed(hist_msgs))

            collected = []
            for hm in hist_msgs:
                if getattr(hm, "outgoing", False):
                    break
                if is_bot_or_automated_sender(hm, allow_private_channel=False):
                    break
                htxt = _extract_catchup_turn_text(hm, allow_media_tag=True)
                if htxt and not htxt.startswith("/"):
                    collected.append(htxt)
            collected.reverse()
            full_merged_text = "\n".join(collected).strip()
            merged_text = full_merged_text[:1800]
            if not merged_text:
                skipped["empty"] += 1
                if resume_hint:
                    mark_owner_resume_handled(bot_id, chat_id)
                continue

            _cu_crisis = bool(pre_crisis_text) or _top_crisis_loop or any(detect_self_harm_crisis(c) for c in collected) or detect_self_harm_crisis(full_merged_text)
            paused_now, _, _ = userbot_shield.is_paused(bot_id)
            if paused_now and not _cu_crisis:
                skipped["rate_limited"] += 1
                continue
            if not _cu_crisis and is_owner_takeover_active(bot_id, chat_id):
                skipped["paused_takeover"] += 1
                continue
            if _cu_crisis and is_crisis_reply_deduped(bot_id, chat_id, chat_id):
                continue
            _sf_cu_forget = False
            if not _cu_crisis:
                from nexichat.ai.stop_forget_guard import (
                    clear_user_stop_cooldown as _cu_clear_cd,
                    detect_stop_forget_intent as _cu_detect_sf,
                    is_user_stop_cooldown_active as _cu_cd_active,
                    log_stop_forget_event as _cu_log_sf,
                    set_user_stop_cooldown as _cu_set_cd,
                    _run_forget_memory as _cu_run_forget,
                )
                _sf_cu = _cu_detect_sf(full_merged_text, is_group=False, is_addressed=True)
                _sf_cu_forget = bool(_sf_cu["forget"])
                if _sf_cu["stop"]:
                    if _sf_cu["forget"]:
                        await _cu_run_forget(chat_id, bot_id=bot_id, is_main_bot=False, client=client)
                    _cu_set_cd(bot_id, chat_id, chat_id, reason=_sf_cu["reason"] or "stop_intent")
                    _cu_log_sf(
                        "forget_stop_silent" if _sf_cu["forget"] else "stop_intent",
                        bot_id=bot_id,
                        chat_id=chat_id,
                        user_id=chat_id,
                        reason="catchup_silent_stop",
                    )
                    if top_id is not None:
                        _CATCHUP_DONE_CHATS[(bot_id, chat_id)] = top_id
                    if resume_hint:
                        mark_owner_resume_handled(bot_id, chat_id)
                    skipped["ignored"] += 1
                    continue
                if _cu_cd_active(bot_id, chat_id, chat_id):
                    if _sf_cu["resume"]:
                        _cu_clear_cd(bot_id, chat_id, chat_id)
                        _cu_log_sf("cooldown_resumed", bot_id=bot_id, chat_id=chat_id, user_id=chat_id, reason="catchup_explicit_resume")
                    else:
                        _cu_log_sf("cooldown_active", bot_id=bot_id, chat_id=chat_id, user_id=chat_id, reason="catchup_quiet_cooldown")
                        if top_id is not None:
                            _CATCHUP_DONE_CHATS[(bot_id, chat_id)] = top_id
                        if resume_hint:
                            mark_owner_resume_handled(bot_id, chat_id)
                        skipped["ignored"] += 1
                        continue
            if not _cu_crisis:
                _is_vip = has_userbot_acl(bot_id, chat_id, "vip")
                _allowed, _reason = userbot_shield.allow_reply(bot_id, is_vip=_is_vip, is_stranger=False, user_id=chat_id)
                if not _allowed and _reason == "minute_rate_limit":
                    _w = min(16.0, userbot_shield.get_minute_retry_wait_s(bot_id, is_vip=_is_vip))
                    if _w > 0:
                        await asyncio.sleep(_w)
                        _allowed, _reason = userbot_shield.allow_reply(bot_id, is_vip=_is_vip, is_stranger=False, user_id=chat_id)
                if not _allowed:
                    skipped["rate_limited"] += 1
                    if str(_reason).startswith("paused:") or _reason == "hour_rate_limit":
                        break
                    continue

            try:
                from_u = getattr(top_msg, "from_user", None)
                u_name = getattr(from_u, "first_name", None) or getattr(chat, "first_name", None) or "Friend"
                await sync_telegram_private_dm_history(
                    client,
                    chat_id,
                    bot_id,
                    user_name=u_name,
                    limit=40,
                    force=True,
                )
                if not _cu_crisis and is_owner_takeover_active(bot_id, chat_id):
                    skipped["paused_takeover"] += 1
                    continue
                if not _cu_crisis and not _sf_cu_forget and hasattr(client, "send_chat_action"):
                    try:
                        await asyncio.wait_for(client.send_chat_action(chat_id, ChatAction.TYPING), timeout=4.0)
                    except Exception:
                        pass

                if _cu_crisis:
                    response_text = get_crisis_support_reply(detect_crisis_language(pre_crisis_text or full_merged_text or _top_txt_loop))
                else:
                    sec_p = await resolve_business_secretary_prompt(top_msg, bot_id=bot_id)
                    _cu_delay_s = 0.0
                    try:
                        _top_dt = getattr(top_msg, "date", None)
                        if isinstance(_top_dt, datetime):
                            _top_utc = _top_dt if _top_dt.tzinfo else _top_dt.replace(tzinfo=timezone.utc)
                            _cu_delay_s = max(0.0, (datetime.now(timezone.utc) - _top_utc).total_seconds())
                    except Exception:
                        _cu_delay_s = 0.0
                    _late_note = (
                        f"[Late Catchup: user texted {int(_cu_delay_s // 60)} min ago — begin warmly with a short real-life excuse like 'sorry abhi dekha msg', never reply dryly]"
                        if _cu_delay_s >= 1800.0
                        else ""
                    )
                    eff_sec = "\n".join(x for x in (sec_p, resume_hint, _late_note) if x).strip()
                    response_text = await generate_conversational_response(
                        merged_text,
                        u_name,
                        is_question_mode=False,
                        client=client,
                        user_id=chat_id,
                        bot_id=bot_id,
                        chat_id=None,
                        secretary_prompt=eff_sec,
                    )
                    if response_text and _cu_delay_s >= 1800.0 and not re.search(r"\b(?:sorry|abhi\s+dekha|busy\s+thi|silent|missed|der\s+ho)\b", response_text, re.I):
                        from nexichat.ai.realism_guard import build_catchup_ack_prefix
                        _ack = build_catchup_ack_prefix(bot_id, int(chat_id or 0), _cu_delay_s, is_crisis=False)
                        if _ack:
                            response_text = f"{_ack}, {response_text}" if "||" not in response_text else f"{_ack} || {response_text}"
                # N2-8: Empty/whitespace generation must NOT mark done/read (retryable) EXCEPT intentional explicit-abuse silence
                if not response_text or not str(response_text).strip():
                    try:
                        from nexichat.ai.realism_guard import get_abuse_state as _cu_get_abuse
                        if response_text == "" and int(_cu_get_abuse(bot_id, chat_id).get("explicit_strikes", 0) or 0) >= 2 and top_id is not None:
                            _CATCHUP_DONE_CHATS[(bot_id, chat_id)] = top_id
                    except Exception:
                        pass
                    skipped["empty"] = skipped.get("empty", 0) + 1
                    continue

                userbot_shield.mark_bot_sent(bot_id, chat_id, response_text)
                for _b in split_human_bubbles(response_text):
                    userbot_shield.mark_bot_sent(bot_id, chat_id, _b)

                if not _cu_crisis:
                    from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active as _cu_cd_now
                    if _cu_cd_now(bot_id, chat_id, chat_id):
                        skipped["ignored"] += 1
                        continue
                _delivered = await deliver_chat_reply(client, top_msg, response_text)
                if not _delivered:
                    skipped["send_failed"] = skipped.get("send_failed", 0) + 1
                    continue
                if _cu_crisis:
                    record_crisis_reply_delivered(bot_id, chat_id, chat_id)
                    from nexichat.ai.stop_forget_guard import apply_post_crisis_stop_forget as _cu_post_crisis_sf
                    await _cu_post_crisis_sf(
                        client,
                        top_msg,
                        full_merged_text,
                        bot_id=bot_id,
                        is_private=True,
                        is_addressed=True,
                        is_main_bot=False,
                    )
                await mark_as_read(client, top_msg, max_id=top_id if isinstance(top_id, int) else None)
                if top_id is not None:
                    _CATCHUP_DONE_CHATS[(bot_id, chat_id)] = top_id
                if resume_hint:
                    mark_owner_resume_handled(bot_id, chat_id)
                    resumed_count += 1
                replied_count += 1
                try:
                    await add_served_cuser(bot_id, chat_id)
                except Exception:
                    pass
                if delay_between_chats_s > 0:
                    await asyncio.sleep(float(delay_between_chats_s))
            except Exception as exc:
                wait_sec = int(getattr(exc, "value", 0) or 0) if (FloodWait and isinstance(exc, FloodWait)) else 0
                if wait_sec > 0 or "peer_flood" in str(exc).lower() or "flood" in str(exc).lower():
                    userbot_shield.record_safety_event(bot_id, str(exc), wait_seconds=wait_sec)
                    try:
                        from nexichat.healing.userbot_evolution import record_userbot_floodwait
                        record_userbot_floodwait(bot_id, wait_sec or 30)
                    except Exception:
                        pass
                    if wait_sec > 25 or userbot_shield.is_paused(bot_id)[0]:
                        break
                    await asyncio.sleep(min(25, wait_sec + 1))
                else:
                    logger.debug(f"Userbot unread catchup skipped chat {chat_id}: {exc}")

        pending_rem = max(0, eligible_total - replied_count)
        _CATCHUP_STATS[bot_id] = {
            "last_scan_ts": time.time(),
            "dialogs_scanned": len(raw_dialogs),
            "pending_remaining": pending_rem,
            "replied_last_pass": replied_count,
            "total_replied": total_replied_acc + replied_count,
            "owner_resumed_total": total_resumed_acc + resumed_count,
            "skipped": skipped,
        }
    except Exception as ex:
        logger.warning(f"Userbot unread catchup notice ({bot_id}): {ex}")
    finally:
        _CATCHUP_IN_PROGRESS.discard(bot_id)
        _CATCHUP_IN_PROGRESS_CLIENTS.discard(_cli_guard_key)
    return replied_count


async def userbot_unread_catchup_loop(interval_seconds: int = 90) -> None:
    """Adaptive background sweep clearing remaining unread userbot DMs & expired Owner resumes (Koyeb low-CPU tuned)."""
    import random
    if config.is_env_true("TESTING"):
        return
    await asyncio.sleep(45.0 + random.uniform(2.0, 15.0))
    while True:
        t0 = time.monotonic()
        try:
            from nexichat.modules.clones.clone import USER_CLONES
            from nexichat.platform.koyeb_profile import get_active_profile
            from nexichat.userbot.catchup_policy import userbot_catchup_policy

            _prof = get_active_profile()
            if userbot_catchup_policy.should_yield():
                await asyncio.sleep(float(_prof.userbot_catchup_pending_s) + random.uniform(5.0, 20.0))
                continue

            clone_items = list(USER_CLONES.items())
            for idx, (_uid, uc) in enumerate(clone_items):
                if not uc or not getattr(uc, "is_connected", False):
                    continue
                if config.is_env_true("TESTING"):
                    break
                if userbot_catchup_policy.should_yield():
                    await asyncio.sleep(5.0)
                if userbot_catchup_policy.is_uid_cooling_down(_uid):
                    continue
                if idx > 0:
                    await asyncio.sleep(random.uniform(2.0, 5.0))
                try:
                    await asyncio.wait_for(
                        catchup_userbot_unread_dms(
                            uc,
                            max_chats=_prof.userbot_catchup_max_chats,
                            max_age_hours=168.0,
                            delay_between_chats_s=_prof.userbot_catchup_delay_s,
                            initial_delay_s=0.0,
                            dialog_limit=_prof.userbot_catchup_dialog_limit,
                            include_owner_resumes=True,
                        ),
                        timeout=300.0,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception as uc_exc:
                    if type(uc_exc).__name__ == "FloodWait":
                        userbot_catchup_policy.record_flood_wait(_uid, float(getattr(uc_exc, "value", 60) or 60))
                    logger.debug("userbot_unread_catchup_loop isolated error for %s: %s", _uid, uc_exc)
            snap = get_userbot_catchup_snapshot()
            userbot_catchup_policy.record_sweep_result(int(snap.get("pending_remaining") or 0))
            override_s = None if interval_seconds == 90 else int(interval_seconds)
            base_sleep = userbot_catchup_policy.compute_sleep_seconds(override_pending_s=override_s)
            sleep_s = base_sleep + random.uniform(10.0, 35.0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("userbot_unread_catchup_loop notice: %s", exc)
            sleep_s = 180 + random.uniform(10.0, 30.0)
        try:
            from nexichat.healing.watchdog import record_bg_job_run
            record_bg_job_run("userbot_unread_catchup", (time.monotonic() - t0) * 1000.0)
        except Exception:
            pass
        await asyncio.sleep(sleep_s)
