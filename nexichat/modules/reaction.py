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
     - Morning / Love text -> ❤️, 🥰
     - Funny / Joke text -> 😂, 🤣, 😁
     - Question mark (?) -> 🤔, 👀
     - Fire / OP text -> 🔥, ⚡
     - Sad text -> 🥺, 🫂
  3. Commands:
     - /reactions on|off - Reactions chalu ya band karein.
     - /setreactions 👍 ❤️ 🔥 - Har group ke liye alag emojis set karein.
     - /resetreactions - Default emojis par reset karein.
================================================================================
"""

import random
import re
import logging
import asyncio
import requests
import config
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.errors import FloodWait, ReactionInvalid, ChatAdminRequired
from pyrogram.types import Message

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.core.tg_compat import (
    escape_md,
    get_msg_arg,
    get_msg_text,
    is_group_chat,
    is_group_or_channel,
    is_userbot_me,
    safe_get_me,
    safe_reply_text,
)
from nexichat.core.chat_flow import process_message_reaction_feedback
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
from nexichat.modules.helpers.reaction_utils import parse_reaction_emojis, detect_contextual_reaction

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
_http_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=25, pool_maxsize=30, max_retries=Retry(total=1, backoff_factor=0.1))
_http_session.mount("https://", _adapter)
_http_session.mount("http://", _adapter)

_SEEN_MEDIA_GROUPS: dict = {}


async def send_bot_reaction(bot_token: str, chat_id: int, message_id: int, emoji: str) -> bool:
    """Send an emoji reaction using Telegram Bot API setMessageReaction with fallback and 429 retry."""
    url = f"https://api.telegram.org/bot{bot_token}/setMessageReaction"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reaction": [{"type": "emoji", "emoji": emoji}],
        "is_big": False
    }
    loop = asyncio.get_running_loop()
    try:
        resp = await loop.run_in_executor(
            None,
            lambda: _http_session.post(url, json=payload, timeout=4)
        )
        data = resp.json()
        if not data.get("ok"):
            desc = data.get("description", "")
            retry_after = (data.get("parameters") or {}).get("retry_after")
            if retry_after and int(retry_after) <= 5:
                await asyncio.sleep(int(retry_after) + 0.5)
                resp2 = await loop.run_in_executor(
                    None,
                    lambda: _http_session.post(url, json=payload, timeout=4)
                )
                if resp2.json().get("ok"):
                    return True
            if "REACTION_INVALID" in desc and emoji != "❤️":
                # Fallback to universal heart reaction if group restricts this specific emoji
                fb_payload = dict(payload, reaction=[{"type": "emoji", "emoji": "❤️"}])
                fb_resp = await loop.run_in_executor(
                    None,
                    lambda: _http_session.post(url, json=fb_payload, timeout=3)
                )
                if fb_resp.json().get("ok"):
                    logger.info(f"Fallback reacted with ❤️ to msg {message_id} in chat {chat_id}")
                    return True
            logger.debug(f"Telegram Bot API reaction notice: {desc}")
            return False
        logger.info(f"Successfully reacted with {emoji} to msg {message_id} in chat {chat_id}")
        return True
    except Exception as e:
        logger.debug(f"Failed to send reaction via HTTP API: {e}")
        return False


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Check if the sender is an admin in the group or a bot sudoer/owner."""
    if not message.from_user:
        # In channels or anonymous admin posts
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
        if action in ["on", "enable", "yes", "true"]:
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
    status_text = "🟢 **ENABLED**" if enabled else "🔴 **DISABLED**"
    emojis_str = " ".join(emojis)

    chat_title = escape_md(message.chat.title or getattr(message.chat, "first_name", None) or "Chat")
    text = (
        f"✨ **Reactions Settings for {chat_title}** ✨\n\n"
        f"**Status:** {status_text}\n"
        f"**Active Emojis:** {emojis_str}\n\n"
        f"**Commands:**\n"
        f"• `/reactions on` - Turn reactions ON\n"
        f"• `/reactions off` - Turn reactions OFF\n"
        f"• `/setreactions 👍 ❤️ 🔥` - Set custom emojis\n"
        f"• `/resetreactions` - Reset to default emojis"
    )
    await safe_reply_text(message, text)


@nexichat.on_message(filters.command(["setreactions", "setreaction"]))
async def set_reactions_cmd(client: Client, message: Message):
    """
    Set custom emojis for this chat.
    Usage: /setreactions 👍 ❤️ 🔥 🥰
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
            "**Example:** `/setreactions 👍 ❤️ 🔥 🥰 👏`"
        )

    # Extract valid Unicode emojis (supports both spaced and concatenated emojis, rejects plain text)
    extracted = parse_reaction_emojis(raw_args)

    if not extracted:
        return await safe_reply_text(message, "❌ **No valid emojis found. Please provide valid Telegram reaction emojis.**")

    await set_chat_emojis(chat_id, extracted)
    await safe_reply_text(
        message,
        f"✅ **Custom reaction emojis updated successfully!**\n\n"
        f"**Active Emojis ({len(extracted)}):** {' '.join(extracted)}"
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
    try:
        # Ignore empty or service messages
        if getattr(message, "empty", False) or getattr(message, "service", False):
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

        # Deduplicate multi-photo album triggers so only first item triggers reaction
        mgid = getattr(message, "media_group_id", None)
        if isinstance(mgid, (str, int)):
            mkey = (message.chat.id, mgid)
            if mkey in _SEEN_MEDIA_GROUPS:
                return
            _SEEN_MEDIA_GROUPS[mkey] = True
            if len(_SEEN_MEDIA_GROUPS) > 500:
                _SEEN_MEDIA_GROUPS.pop(next(iter(_SEEN_MEDIA_GROUPS)), None)

        # Ignore bot commands so we don't react to commands like /start, /help, etc.
        text = get_msg_text(message)
        if text and (text.startswith("/") or text.startswith("!") or text.startswith(".")):
            return

        chat_id = message.chat.id

        # Track served users and chats
        if message.chat.type == ChatType.PRIVATE and message.from_user:
            await add_served_user(message.from_user.id, client=client, user=message.from_user)
        elif is_group_or_channel(message.chat):
            await add_served_chat(chat_id, client=client, chat=message.chat)

        # Check if reactions are enabled in this chat
        if not await is_reactions_enabled(chat_id):
            return

        # Private DM with AI Chatbot enabled defers cleanly to delayed human reactions (after read ✓✓)
        if message.chat.type == ChatType.PRIVATE:
            try:
                if await is_chatbot_enabled(chat_id):
                    return
            except Exception:
                pass

        # Fetch emojis configured for this chat
        emojis = await get_chat_emojis(chat_id)
        if not emojis:
            emojis = DEFAULT_EMOJIS

        # Smart contextual reaction detection (Whole-word boundaries, Telegram Bot API safe emojis)
        chosen_emoji = detect_contextual_reaction(text)

        if not chosen_emoji:
            if me and is_userbot_me(me):
                return
            chosen_emoji = random.choice(emojis)

        # React to the message using Telegram Bot API if bot, or direct MTProto if userbot
        token = getattr(client, "bot_token", None) or getattr(client, "token", None)
        if token:
            await send_bot_reaction(token, chat_id, message.id, chosen_emoji)
        elif getattr(me, "is_bot", True) is not False and config.BOT_TOKEN:
            await send_bot_reaction(config.BOT_TOKEN, chat_id, message.id, chosen_emoji)
        else:
            try:
                await client.send_reaction(chat_id, message.id, chosen_emoji)
            except Exception as e:
                logger.debug(f"Userbot reaction notice: {e}")

    except FloodWait as e:
        logger.warning(f"FloodWait of {e.value}s while reacting in chat {message.chat.id}")
    except (ReactionInvalid, ChatAdminRequired):
        pass
    except Exception as e:
        logger.debug(f"Reaction failed for msg {message.id} in chat {message.chat.id}: {e}")


async def bot_reply_reaction_feedback_listener(client: Client, update):
    """Adjust DB learned reply quality score when users react with emojis to bot messages."""
    await process_message_reaction_feedback(update)


if hasattr(nexichat, "on_message_reaction"):
    bot_reply_reaction_feedback_listener = nexichat.on_message_reaction()(bot_reply_reaction_feedback_listener)
