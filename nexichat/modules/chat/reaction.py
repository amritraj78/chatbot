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
  Ye file bot ka "High-Speed Auto Reaction Engine" hai!
  
Kaise kaam karta hai?
  1. Instant Emojis: Jab bhi koi user ya channel message bhejta hai, ye bot
     turant Telegram HTTP MTProto endpoint par message_id par emoji react karta hai.
  2. Smart Contextual Triggers:
     - Morning / Greeting text -> 👋, 😊
     - Funny / Joke text -> 😂, 🤣, 😁
     - Question mark (?) -> 🤔, 👀
     - Fire / OP text -> 🔥, ⚡
     - Sad text -> 🥺, 🫂
  3. Commands:
     - /reactions on|off - Reactions chalu ya band karein.
     - /setreactions 👍 🔥 😊 - Har group ke liye alag emojis set karein.
     - /resetreactions - Default emojis par reset karein.
================================================================================
"""

from nexichat.utils.cache_utils import BoundedDict
import asyncio
import random
import logging
import requests
import config
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait, ReactionInvalid, ChatAdminRequired
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.utils.tg_compat import (
    escape_md,
    get_business_connection_id,
    get_msg_arg,
    get_msg_text,
    is_callback_admin_cached,
    is_chat_admin_cached,
    is_group_or_channel,
    is_userbot_me,
    safe_answer_callback,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
)
from nexichat.ai.chat_flow import process_message_reaction_feedback
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.database.reactions import (
    DEFAULT_EMOJIS,
    get_chat_emojis,
    is_reactions_enabled,
    reset_chat_emojis,
    set_chat_emojis,
    set_reactions_enabled,
)
from nexichat.database.chats import add_served_chat
from nexichat.database.users import add_served_user
from nexichat.utils.reaction_utils import (
    parse_reaction_emojis,
    detect_contextual_reaction,
    deliver_bot_reaction,
)

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
_http_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=25, pool_maxsize=30, max_retries=Retry(total=1, backoff_factor=0.1))
_http_session.mount("https://", _adapter)
_http_session.mount("http://", _adapter)

_SEEN_MEDIA_GROUPS: dict = BoundedDict(max_size=500)


async def send_bot_reaction(bot_token: str, chat_id: int, message_id: int, emoji: str) -> bool:
    """Send an emoji reaction using Telegram Bot API setMessageReaction with 429 cooldown shield."""
    return await deliver_bot_reaction(
        _http_session,
        bot_token,
        chat_id,
        message_id,
        emoji,
        label="Telegram Bot API",
    )


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin in the group or a bot sudoer/owner (cached)."""
    return await is_chat_admin_cached(client, message, sudoers=SUDOERS, owner_id=OWNER_ID)


@nexichat.on_message(filters.command(["reactions", "reaction"]))
async def reaction_status_toggle(client: Client, message: Message):
    """
    Check current reaction status or toggle on/off:
    /reactions -> View status & emojis
    /reactions on -> Enable auto reactions
    /reactions off -> Disable auto reactions
    """
    chat_id = message.chat.id

    if len(message.command) > 1:
        # User wants to toggle on/off
        if is_group_or_channel(message.chat):
            if not await is_admin_or_sudo(client, message):
                return await safe_reply_text(message, "❌ **Only chat administrators can modify reaction settings.**")

        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_reactions_enabled(chat_id, True)
            await reset_chat_emojis(chat_id)
            return await safe_reply_text(message, "⚡ **Reactions Mode: AUTO (Smart Contextual)**\nAuto-reactions ON hain aur smart contextual emojis active hain! ✨")
        elif action in ["on", "enable", "yes", "true"]:
            await set_reactions_enabled(chat_id, True)
            return await safe_reply_text(message, "✅ **Automatic reactions are now ENABLED for this chat!**")
        elif action in ["off", "disable", "no", "false"]:
            await set_reactions_enabled(chat_id, False)
            return await safe_reply_text(message, "🛑 **Automatic reactions are now DISABLED for this chat.**")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/reactions on` or `/reactions off`")

    # If no argument, show current settings
    enabled = await is_reactions_enabled(chat_id)
    emojis = await get_chat_emojis(chat_id)

    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    chat_title = escape_md(message.chat.title or getattr(message.chat, "first_name", None) or "Chat")
    text = _format_reaction_panel(chat_title, enabled, emojis)
    markup = None if is_ub else _reaction_panel_markup(enabled)
    await safe_reply_text(message, text, reply_markup=markup)


def _format_reaction_panel(chat_title: str, enabled: bool, emojis: list) -> str:
    status_text = "🟢 **ENABLED**" if enabled else "🔴 **DISABLED**"
    emojis_str = " ".join(emojis)
    return (
        f"✨ **Reactions Settings for {chat_title}** ✨\n\n"
        f"**Status:** {status_text}\n"
        f"**Active Emojis:** {emojis_str}\n\n"
        f"**Commands:**\n"
        f"• `/reactions on` - Turn reactions ON\n"
        f"• `/reactions off` - Turn reactions OFF\n"
        f"• `/setreactions 👍 🔥 😊` - Set custom emojis\n"
        f"• `/resetreactions` - Reset to default emojis"
    )


def _reaction_panel_markup(enabled: bool) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🟢 Enable" if not enabled else "✅ Enabled", callback_data="rxn_on"),
            InlineKeyboardButton("🔴 Disable" if enabled else "🛑 Disabled", callback_data="rxn_off"),
        ],
        [
            InlineKeyboardButton("⚡ Auto Mode", callback_data="rxn_auto"),
            InlineKeyboardButton("🔄 Reset Emojis", callback_data="rxn_reset"),
            InlineKeyboardButton("✖️ Close", callback_data="CLOSE"),
        ],
    ])


@nexichat.on_callback_query(filters.regex(r"^rxn_(on|off|reset|auto)$"))
async def reaction_panel_callback(client: Client, query: CallbackQuery):
    msg = query.message
    if not msg or not msg.chat:
        return await safe_answer_callback(query, "Chat unavailable.", show_alert=True)
    chat_id = msg.chat.id
    if is_group_or_channel(msg.chat):
        is_priv = await is_callback_admin_cached(
            client, query, sudoers=SUDOERS, owner_id=OWNER_ID, ttl_s=120.0
        )
        if not is_priv:
            return await safe_answer_callback(query, "❌ Only chat admins can change reaction settings!", show_alert=True)

    action = query.data
    if action == "rxn_auto":
        await set_reactions_enabled(chat_id, True)
        await reset_chat_emojis(chat_id)
        toast = "⚡ Reactions set to AUTO (Smart)!"
    elif action == "rxn_on":
        await set_reactions_enabled(chat_id, True)
        toast = "✅ Auto-reactions ENABLED!"
    elif action == "rxn_off":
        await set_reactions_enabled(chat_id, False)
        toast = "🛑 Auto-reactions DISABLED!"
    else:
        await reset_chat_emojis(chat_id)
        toast = "🔄 Reaction emojis reset to default!"

    enabled = await is_reactions_enabled(chat_id)
    emojis = await get_chat_emojis(chat_id)
    chat_title = escape_md(msg.chat.title or getattr(msg.chat, "first_name", None) or "Chat")
    await safe_edit_text(msg, _format_reaction_panel(chat_title, enabled, emojis), reply_markup=_reaction_panel_markup(enabled))
    await safe_answer_callback(query, toast)


@nexichat.on_message(filters.command(["setreactions", "setreaction"]))
async def set_reactions_cmd(client: Client, message: Message):
    """
    Set custom emojis for this chat.
    Usage: /setreactions 👍 🔥 😊 👏
    """
    chat_id = message.chat.id

    if is_group_or_channel(message.chat):
        if not await is_admin_or_sudo(client, message):
            return await safe_reply_text(message, "❌ **Only chat administrators can change reaction emojis.**")

    raw_args = get_msg_arg(message)
    if not raw_args:
        return await safe_reply_text(
            message,
            "⚠️ **Please provide one or more emojis after the command.**\n\n"
            "**Example:** `/setreactions 👍 🔥 😊 👏 🎉`"
        )

    # Extract valid Unicode emojis (supports both spaced and concatenated emojis, rejects plain text)
    extracted = parse_reaction_emojis(raw_args)

    if not extracted:
        return await safe_reply_text(message, "❌ **No valid emojis found. Please provide valid Telegram reaction emojis.**")

    from nexichat.ai.reaction_policy import filter_platonic_reactions
    safe_extracted = filter_platonic_reactions(extracted)
    if not safe_extracted:
        return await safe_reply_text(
            message,
            "❌ **Romantic or heart emojis are disabled by platonic policy. Please choose friendly emojis like 👍 🔥 😊 🎉.**",
        )
    saved_ok = await set_chat_emojis(chat_id, safe_extracted)
    if not saved_ok:
        return await safe_reply_text(message, "⚠️ **Failed to save custom reaction emojis. Please try again.**")
    await safe_reply_text(
        message,
        f"✅ **Custom reaction emojis updated successfully!**\n\n"
        f"**Active Emojis ({len(safe_extracted)}):** {' '.join(safe_extracted)}"
    )


@nexichat.on_message(filters.command(["resetreactions", "resetreaction"]))
async def reset_reactions_cmd(client: Client, message: Message):
    """Reset reaction emojis back to default list."""
    chat_id = message.chat.id

    if is_group_or_channel(message.chat):
        if not await is_admin_or_sudo(client, message):
            return await safe_reply_text(message, "❌ **Only chat administrators can reset reaction emojis.**")

    await reset_chat_emojis(chat_id)
    await safe_reply_text(
        message,
        f"🔄 **Reaction emojis have been reset to default!**\n\n"
        f"**Default Emojis:** {' '.join(DEFAULT_EMOJIS)}"
    )


# Handler for automatic reactions on incoming messages and channel posts
@nexichat.on_message(
    (filters.incoming & (filters.group | filters.private | filters.channel)),
    group=10
)
async def auto_react_handler(client: Client, message: Message):
    """Automatically reacts to messages and channel posts."""
    from nexichat.utils.tg_compat import is_instance_leader_for_reply, log_gate_reject
    if not is_instance_leader_for_reply():
        log_gate_reject(logger, "leader_standby", chat_id=getattr(getattr(message, "chat", None), "id", 0) or 0, reason="reaction_standby")
        return
    try:
        # Ignore empty, service, or Telegram Business Secretary Mode messages
        if (
            getattr(message, "empty", False)
            or getattr(message, "service", False)
            or get_business_connection_id(message)
        ):
            return

        # Ignore bots, inline bots, and self
        if message.from_user and isinstance(getattr(message.from_user, "is_bot", None), bool) and message.from_user.is_bot:
            return
        via_bot = getattr(message, "via_bot", None)
        if via_bot is not None and isinstance(getattr(via_bot, "id", None), int):
            return
        me = getattr(client, "me", None) or await safe_get_me(client)
        if me and message.from_user and message.from_user.id == me.id:
            return

        # Ignore bot commands so we don't react to commands like /start, /help, etc.
        text = get_msg_text(message)
        if text and text.startswith(("/", "!", ".")):
            return

        if not getattr(message, "chat", None):
            return
        chat_id = message.chat.id

        # Track served users and chats
        try:
            if message.chat.type == ChatType.PRIVATE and message.from_user:
                await asyncio.wait_for(
                    add_served_user(message.from_user.id, client=client, user=message.from_user),
                    timeout=4.0,
                )
            elif is_group_or_channel(message.chat):
                await asyncio.wait_for(
                    add_served_chat(chat_id, client=client, chat=message.chat),
                    timeout=4.0,
                )
        except Exception:
            pass

        # Check if reactions are enabled in this chat
        if not await is_reactions_enabled(chat_id):
            return
        # Deduplicate multi-photo album triggers so only first item triggers reaction
        mgid = getattr(message, "media_group_id", None)
        if isinstance(mgid, (str, int)):
            mkey = (message.chat.id, mgid)
            if mkey in _SEEN_MEDIA_GROUPS:
                return
            _SEEN_MEDIA_GROUPS[mkey] = True
            if len(_SEEN_MEDIA_GROUPS) > 500:
                _SEEN_MEDIA_GROUPS.pop(next(iter(_SEEN_MEDIA_GROUPS)), None)
        # A3: Enforce global REACTIONS_ENABLED, user opt-out, and sensitive-emotion policy
        try:
            from nexichat.ai.chat_flow import _reaction_allowed_by_policy
            _is_grp = message.chat.type != ChatType.PRIVATE
            if not await _reaction_allowed_by_policy(message, text, bot_id=getattr(me, "id", 0) or 0, is_group=_is_grp):
                return
        except Exception:
            return

        # Private DM with AI Chatbot enabled defers cleanly to delayed human reactions (after read ✓✓)
        if message.chat.type == ChatType.PRIVATE:
            try:
                from nexichat.ai.chat_flow import _get_dm_user_boundary_state
                is_angry, _ = _get_dm_user_boundary_state(message, bot_id=getattr(me, "id", 0) or 0)
                if is_angry:
                    return
                if await is_chatbot_enabled(chat_id):
                    return
            except Exception:
                pass

        # Fetch emojis configured for this chat
        emojis = await get_chat_emojis(chat_id)
        if not emojis:
            emojis = DEFAULT_EMOJIS

        # Smart contextual reaction detection intersected with configured chat emoji set (S1-14)
        chosen_emoji = detect_contextual_reaction(text)
        if chosen_emoji and emojis and set(emojis) != set(DEFAULT_EMOJIS) and chosen_emoji not in emojis:
            chosen_emoji = None

        if not chosen_emoji:
            if me and is_userbot_me(me):
                return
            chosen_emoji = random.choice(emojis)

        # React to the message using Telegram Bot API if bot, or direct MTProto if userbot
        token = getattr(client, "bot_token", None) or getattr(client, "token", None)
        if token:
            await asyncio.wait_for(send_bot_reaction(token, chat_id, message.id, chosen_emoji), timeout=8.0)
        elif getattr(me, "is_bot", True) is not False and config.BOT_TOKEN and client is nexichat:
            await asyncio.wait_for(send_bot_reaction(config.BOT_TOKEN, chat_id, message.id, chosen_emoji), timeout=8.0)
        else:
            ub_id = getattr(me, "id", 0) or 0
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                if ub_id and userbot_shield.is_paused(ub_id)[0]:
                    return
            except Exception:
                pass
            try:
                await asyncio.wait_for(client.send_reaction(chat_id, message.id, chosen_emoji), timeout=6.0)
            except FloodWait as fw:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    if ub_id:
                        userbot_shield.record_flood_wait(ub_id, int(getattr(fw, "value", getattr(fw, "x", 60))))
                except Exception:
                    pass
                logger.warning(f"Userbot FloodWait while reacting in chat {chat_id}")
            except Exception as e:
                logger.debug(f"Userbot reaction notice: {e}")

    except FloodWait as e:
        logger.warning(f"FloodWait of {getattr(e, 'value', getattr(e, 'x', 0))}s while reacting in chat {message.chat.id}")
    except (ReactionInvalid, ChatAdminRequired):
        pass
    except Exception as e:
        logger.debug(f"Reaction failed for msg {message.id} in chat {message.chat.id}: {e}")


async def bot_reply_reaction_feedback_listener(client: Client, update):
    """Adjust DB learned reply quality score when users react with emojis to bot messages."""
    await process_message_reaction_feedback(update)


if hasattr(nexichat, "on_message_reaction"):
    bot_reply_reaction_feedback_listener = nexichat.on_message_reaction()(bot_reply_reaction_feedback_listener)
