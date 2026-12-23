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

from nexichat.utils.cache_utils import BoundedDict
import os
import re
import asyncio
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
from nexichat.utils.media_gen import generate_ai_image, generate_voice_file
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user
from nexichat.ai.engine import (
    generate_conversational_response,
    calculate_love,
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
    if user_id in SUDOERS or user_id == int(OWNER_ID):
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
            if uid in SUDOERS or uid == int(OWNER_ID):
                await set_chatbot_mode("auto")
            return await safe_reply_text(message, "⚡ **AI Chatbot Mode: AUTO (Recommended)** 🌸\nChatbot ON hai aur smart AI + DB auto-fallback active hai! 🥰")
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
    await safe_reply_text(message, text, reply_markup=btn)


async def chatbot_callback_handler(client: Client, query: CallbackQuery):
    """Handles inline button clicks for enabling/disabling chatbot (delegated from callback.py)."""
    if not query.message or not getattr(query.message, "chat", None):
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    if is_group_chat(query.message.chat):
        if user_id not in SUDOERS and user_id != int(OWNER_ID):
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
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This API Quota Dashboard is reserved for the Bot Creator/Sudoers.**")

    status_msg = await safe_reply_text(message, "🔍 **ʟɪᴠᴇ ᴀɪ ᴀᴘɪ & sᴇʀᴠᴇʀ ǫᴜᴏᴛᴀ ᴄʜᴇᴄᴋ...**")
    dashboard_text = await format_api_usage_dashboard(live_check=True)
    btn = build_api_usage_markup(button_cls=InlineKeyboardButton, markup_cls=InlineKeyboardMarkup)
    await safe_edit_text(status_msg, dashboard_text, reply_markup=btn, fallback_message=message)


async def api_usage_callback_handler(client: Client, query: CallbackQuery):
    """Refreshes the live API usage dashboard on demand for Creator/Sudoers."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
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
    from nexichat.modules.clones.clone import USER_CLONES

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
            f"• **14-Day Cloud Timeline:** `{idx_res.get('tl_buckets', 0)} buckets, {idx_res.get('tl_turns', 0)} turns restored`\n"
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
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change reply mode!", show_alert=True)

    mode_map = {
        "cb_mode_auto": "auto",
        "cb_mode_database": "database",
        "cb_mode_api": "api"
    }
    target_mode = mode_map.get(query.data, "auto")
    await set_chatbot_mode(target_mode)
    await safe_answer_callback(query, f"✅ Switched to {target_mode.upper()} mode!", show_alert=True)

    text, btn = await format_mode_dashboard()
    await safe_edit_text(query.message, text, reply_markup=btn)


async def dbmode_callback_handler(client: Client, query: CallbackQuery):
    """Handles legacy callbacks to toggle Database Fallback mode."""
    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    user_id = query.from_user.id if query.from_user else 0
    if user_id not in SUDOERS and user_id != int(OWNER_ID):
        return await safe_answer_callback(query, "❌ Only Creator/Sudoers can change this!", show_alert=True)

    action = query.data.split("_")[-1]
    is_en = (action == "enable")
    await set_chatbot_mode("auto" if is_en else "api")
    await safe_answer_callback(query, "✅ Database fallback mode ENABLED!" if is_en else "🛑 Strict API-only mode ENABLED!", show_alert=True)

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
            "💡 **Usage:** `/ask <your question>` or reply to a message with `/ask`\n\n"
            "**Example:** `/ask who is cm of bihar`\n"
            "**Example:** `/ask how day is long`"
        )

    await deliver_ask_response(client, message, query, ai_fn=generate_conversational_response)


@nexichat.on_message(filters.command(["love", "crush"]))
async def love_command(client: Client, message: Message):
    """Calculate love compatibility percentage with typing animation."""
    if len(message.command) < 3:
        return await safe_reply_text(
            message,
            "❤️ **Usage:** `/love <Name1> <Name2>`\n\n"
            "**Example:** `/love Rahul Anshika`",
            quote=True
        )

    name1 = escape_md(message.command[1])
    name2 = escape_md(message.command[2])

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "❤️ **ᴄᴀʟᴄᴜʟᴀᴛɪɴɢ ʟᴏᴠᴇ...** 🔮", quote=True)
    await asyncio.sleep(0.7)
    result = calculate_love(name1, name2)
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    _lv_kb = None if is_userbot_me(await safe_get_me(client)) else InlineKeyboardMarkup([[InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")]])
    if status_msg:
        await safe_edit_text(status_msg, result, reply_markup=_lv_kb, fallback_message=message)
    else:
        await safe_reply_text(message, result, reply_markup=_lv_kb, quote=True)



def _chat_fun_kb(kind: str) -> InlineKeyboardMarkup:
    lbl = "🔁 Next Shayari" if kind == "shayari" else "😂 Next Joke"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(lbl, callback_data=f"chat_fun_{kind}"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ]
        ]
    )


async def _safe_chat_fun_kb(client: Client, kind: str):
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    try:
        if is_userbot_me(await safe_get_me(client)):
            return None
    except Exception:
        pass
    return _chat_fun_kb(kind)

@nexichat.on_message(filters.command(["shayri", "shayari"]))
async def shayari_command(client: Client, message: Message):
    """Get a random poetic shayari with typing animation."""
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ sʜᴀʏᴀʀɪ...** 🌸", quote=True)
    await asyncio.sleep(0.6)
    shayari = get_random_shayari()
    await safe_edit_text(status_msg, shayari, reply_markup=await _safe_chat_fun_kb(client, "shayari"), fallback_message=message)


@nexichat.on_message(filters.command(["joke", "jokes"]))
async def joke_command(client: Client, message: Message):
    """Get a random funny joke with typing animation."""
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "✍️ **ᴛʏᴘɪɴɢ ᴊᴏᴋᴇ...** 😂", quote=True)
    await asyncio.sleep(0.6)
    joke = get_random_joke()
    await safe_edit_text(status_msg, joke, reply_markup=await _safe_chat_fun_kb(client, "joke"), fallback_message=message)


@nexichat.on_message(filters.command(["draw", "imagine", "art", "gen"]))
async def draw_command(client: Client, message: Message):
    """Generate high-quality AI image from prompt."""
    arg_p = get_msg_arg(message)
    reply_p = get_msg_text(message.reply_to_message).strip() if message.reply_to_message else ""
    prompt = arg_p or reply_p
    if not prompt:
        return await safe_reply_text(
            message,
            "🎨 **Usage:** `/draw <your prompt>`\n\n"
            "**Example:** `/draw cute anime girl with flowers`\n"
            "**Example:** `/draw cyberpunk lord shiva 4k`"
        )

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.UPLOAD_PHOTO), timeout=4.0)
    except Exception:
        pass
    status_msg = await safe_reply_text(message, "🎨 **ɢᴇɴᴇʀᴀᴛɪɴɢ ʏᴏᴜʀ ᴀɪ ᴀʀᴛ...** ✨\n__Please wait 5-10 seconds...__ ⏳")

    try:
        img_path = await asyncio.wait_for(asyncio.to_thread(generate_ai_image, prompt), timeout=45.0)
    except asyncio.TimeoutError:
        img_path = None
    if not img_path or not await asyncio.wait_for(asyncio.to_thread(os.path.exists, img_path), timeout=15.0):
        return await safe_edit_text(status_msg, "❌ Image generate nahi ho payi ji, please dusra prompt try karein!", fallback_message=message)

    try:
        me = await safe_get_me(client)
        await asyncio.wait_for(
            message.reply_photo(
                photo=img_path,
                caption=(
                    f"🎨 **ᴀɪ ɢᴇɴᴇʀᴀᴛᴇᴅ ᴀʀᴛ**\n\n"
                    f"• **ᴘʀᴏᴍᴘᴛ:** `{escape_code(prompt)}`\n"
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
        if img_path and await asyncio.wait_for(asyncio.to_thread(os.path.exists, img_path), timeout=15.0):
            try:
                await asyncio.wait_for(asyncio.to_thread(os.remove, img_path), timeout=15.0)
            except Exception:
                pass


_TEXT_ONLY_VOICE_NOTICE = (
    "abhi strict text-only mode ON hai ji — main voice notes ya calls nahi karti, yahi text me baat kar lete hain 🌸"
)
_NICK_LINK_RE = re.compile(r"(https?://|t\.me/|telegram\.me|www\.|@)", re.IGNORECASE)


@nexichat.on_message(filters.command(["voice", "tts", "speak"]))
async def voice_command(client: Client, message: Message):
    """Strict text-only mode: audio/TTS voice notes are disabled."""
    return await safe_reply_text(message, _TEXT_ONLY_VOICE_NOTICE)


@nexichat.on_message(filters.command(["setname", "nickname", "myname"]))
async def setname_command(client: Client, message: Message):
    """Set custom nickname so the bot addresses the user by this name."""
    new_name = get_msg_arg(message)
    if not new_name:
        return await safe_reply_text(
            message,
            "🏷️ **Usage:** `/setname <your nickname>`\n\n"
            "**Example:** `/setname Vicky`"
        )

    if not message.from_user:
        return await safe_reply_text(message, "❌ **Only personal users can set a nickname.**")

    clean_nick = " ".join(str(new_name).split()).strip()
    if len(clean_nick) < 2 or len(clean_nick) > 25 or is_abusive(clean_nick) or _NICK_LINK_RE.search(clean_nick):
        return await safe_reply_text(
            message,
            "❌ **Please enter a clean, short nickname (2-25 characters, without links or inappropriate words).**",
        )

    await save_user_nickname(message.from_user.id, clean_nick)
    await safe_reply_text(message, f"🌸 **Maine yaad kar liya ji!** 🥰\nAb se main aapko **{escape_md(clean_nick)}** bulaungi! ✨")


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
    if uid not in SUDOERS and uid != int(OWNER_ID):
        return await safe_reply_text(message, "❌ **This command is reserved for the Bot Creator/Sudoers.**")
    await handle_inspect_command(client, message)


@nexichat.on_message(filters.command(["teach", "learn"]))
async def teach_reply_command(client: Client, message: Message):
    """Creator/Sudo command teaching a permanent high-priority trigger -> reply pair."""
    uid = message.from_user.id if message.from_user else 0
    if uid not in SUDOERS and uid != int(OWNER_ID):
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

    is_priv_chat = getattr(getattr(message, "chat", None), "type", None) == ChatType.PRIVATE
    if (
        not getattr(message, "from_user", None)
        or getattr(message.from_user, "id", None) in {777000, 42777, 429000}
        or getattr(message.from_user, "is_support", False) is True
        or is_bot_or_automated_sender(message, allow_private_channel=is_priv_chat)
    ):
        return

    # 3. Ignore own messages
    me = await safe_get_me(client)
    if me and message.from_user.id == me.id:
        return

    # 4. Ignore cloned bots or userbots running on this system
    try:
        from nexichat.modules.clones.clone import CLONES, USER_CLONES
        if message.from_user.id in CLONES or message.from_user.id in USER_CLONES:
            return
    except Exception:
        pass

    # 5. In groups: if message was a reply to another bot/inline/channel-bot (and not to our bot), do not reply
    bot_id = getattr(me, "id", 0) or 0
    if is_group_chat(message.chat):
        if is_group_directed_to_other_bot(message, bot_id=bot_id):
            return

    # Ignore animated dice and game triggers so games module processes them
    if getattr(message, "dice", None):
        return

    # Ignore bot commands so commands are handled by their own handlers (preserve '..' ellipsis!)
    raw_text = get_msg_text(message)
    is_dot_cmd = raw_text.startswith(".") and len(raw_text) > 1 and raw_text[1].isalpha()
    if raw_text.startswith(("/", "!")) or is_dot_cmd or raw_text.lower().strip() in ["dice", "roll", "dart", "basket", "football", "slot", "bowling"]:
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

    # Check if chatbot is enabled for this chat before flood / DB lookups
    if not await is_chatbot_enabled(chat_id):
        return

    # Clean expired blocks and stale message counts per (chat_id, user_id)
    flood_key = (chat_id, user_id)
    for _bk in [k for k, t in list(_blocklist.items()) if t <= current_time]:
        _blocklist.pop(_bk, None)
    if len(_message_counts) > 200:
        for _mk in [
            k for k, data in list(_message_counts.items())
            if (current_time - data["last_time"]).total_seconds() >= 20
        ]:
            _message_counts.pop(_mk, None)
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
    bot_id = getattr(me, "id", 0) or 0
    bot_username = (getattr(me, "username", None) or "").lower()

    is_mentioned = is_message_mentioning_bot(message, me, raw_text)
    replied_msg = getattr(message, "reply_to_message", None)
    replied_u = getattr(replied_msg, "from_user", None) if replied_msg else None
    is_reply_to_bot = bool(replied_u and bot_id and getattr(replied_u, "id", None) == bot_id)

    if not is_private and is_group_directed_to_other_bot(
        message,
        bot_id=bot_id,
        bot_username=bot_username,
        raw_text=raw_text,
        is_reply_to_bot=is_reply_to_bot,
        is_mentioned=is_mentioned,
    ):
        return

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
                try:
                    from nexichat.ai.semantic_memory import record_semantic_turn

                    async def _run_sem_turn():
                        await asyncio.to_thread(
                        record_semantic_turn,
                        user_id,
                        merged_text,
                        scope="dm" if is_private else "group",
                        chat_id=0 if is_private else chat_id,
                    )

                    await asyncio.wait_for(_run_sem_turn(), timeout=10.0)
                    if is_private:
                        from nexichat.ai.proactive_checkin import schedule_proactive_checkin_from_dm

                        async def _run_proactive_dm():
                            await asyncio.to_thread(
                            schedule_proactive_checkin_from_dm,
                            user_id,
                            merged_text,
                            user_name=cur_name,
                            bot_id=int(bot_id or 0),
                        )

                        await asyncio.wait_for(_run_proactive_dm(), timeout=10.0)
                except Exception:
                    pass
            return final_resp
        except Exception as e:
            logger.error(f"Error generating conversational reply: {e}", exc_info=True)
            return ""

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


async def auto_business_connection_handler(client: Client, connection):
    """Persist Telegram Business Secretary Mode connection status."""
    await handle_business_connection_update(client, connection)


async def auto_business_chatbot_listener(client: Client, message: Message):
    """Handle incoming Telegram Business DMs for Secretary Mode without echoing owner."""
    if record_business_owner_takeover_if_outgoing(message):
        return
    if not await should_process_business_message(client, message):
        return
    await auto_chatbot_listener(client, message)


async def auto_edited_business_chatbot_listener(client: Client, message: Message):
    """Update pending Business DM draft when sender edits a typo."""
    if not await should_process_business_message(client, message):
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
    """Toggle proactive human DM follow-up check-ins: /checkin on|off|status"""
    if not message.from_user:
        return
    from nexichat.database.cold_store import get_checkin_pref, set_checkin_enabled

    uid = message.from_user.id
    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ("on", "enable", "yes", "auto"):
            set_checkin_enabled(uid, True)
            return await safe_reply_text(
                message,
                "🔔 **Proactive Smart Check-ins ENABLED!**\n"
                "Agar tum DM me koi exam, interview, match ya trip mention karoge, toh main agle din khud pooch lungi! 🌸",
            )
        if arg in ("off", "disable", "no"):
            set_checkin_enabled(uid, False)
            return await safe_reply_text(
                message,
                "🔕 **Proactive Smart Check-ins DISABLED.**\nAb main khud se follow-up DM nahi bhejungi.",
            )

    pref = get_checkin_pref(uid)
    enabled = bool(pref.get("enabled", True))
    status_str = "🟢 **ON (Smart Human Follow-ups Active)**" if enabled else "🔴 **OFF**"
    btn_txt = "🔕 Turn OFF Check-ins" if enabled else "🔔 Turn ON Check-ins"
    bot_me = await safe_get_me(client)
    markup = None if is_userbot_me(bot_me) else InlineKeyboardMarkup([
        [InlineKeyboardButton(btn_txt, callback_data="checkin_toggle")],
        [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
    ])
    await safe_reply_text(
        message,
        f"🔔 **ᴘʀᴏᴀᴄᴛɪᴠᴇ sᴍᴀʀᴛ ᴄʜᴇᴄᴋ-ɪɴs**\n\n"
        f"• **sᴛᴀᴛᴜs:** {status_str}\n"
        f"• **ʟɪᴍɪᴛ:** Max 1 natural DM check-in per 24h (zero spam)\n\n"
        f"⚙️ `/checkin on` | `/checkin off`",
        reply_markup=markup,
    )
