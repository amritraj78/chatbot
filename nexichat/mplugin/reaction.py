# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Reaction Engine)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye High-Speed Auto Reaction Engine hai. Cloned bots
  bhi context-based emojis (morning/love, funny, questions, fire) turant react
  karti hain.
================================================================================
"""

from collections import OrderedDict
import random
import logging
import asyncio
import requests
from pyrogram import Client, filters
from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.errors import FloodWait, ReactionInvalid, ChatAdminRequired
from pyrogram.types import Message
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
from nexichat.database.reactions import (
    DEFAULT_EMOJIS,
    get_chat_emojis,
    is_reactions_enabled,
    reset_chat_emojis,
    set_chat_emojis,
    set_reactions_enabled,
)
from nexichat.database.clonestats import add_served_cchat, add_served_cuser
from nexichat.core.chat_flow import process_message_reaction_feedback
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.mplugin.helpers.cowner import is_owner
from nexichat.modules.helpers.reaction_utils import parse_reaction_emojis, detect_contextual_reaction

from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

logger = logging.getLogger(__name__)
_http_session = requests.Session()
_adapter = HTTPAdapter(pool_connections=25, pool_maxsize=30, max_retries=Retry(total=1, backoff_factor=0.1))
_http_session.mount("https://", _adapter)
_http_session.mount("http://", _adapter)

_seen_media_groups: OrderedDict = OrderedDict()


async def send_bot_reaction(bot_token: str, chat_id: int, message_id: int, emoji: str) -> bool:
    """Send an emoji reaction using Telegram Bot API setMessageReaction with 429 & invalid-emoji fallback."""
    url = f"https://api.telegram.org/bot{bot_token}/setMessageReaction"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reaction": [{"type": "emoji", "emoji": emoji}],
        "is_big": False,
    }
    try:
        resp = await asyncio.to_thread(_http_session.post, url, json=payload, timeout=4)
        data = resp.json()
        if not data.get("ok"):
            if resp.status_code == 429 or data.get("error_code") == 429:
                retry_after = int(data.get("parameters", {}).get("retry_after", 2))
                await asyncio.sleep(min(retry_after, 5) + 0.5)
                resp = await asyncio.to_thread(_http_session.post, url, json=payload, timeout=4)
                data = resp.json()
                if data.get("ok"):
                    return True
            desc = data.get("description", "")
            if "REACTION_INVALID" in desc and emoji != "❤️":
                fb_payload = dict(payload, reaction=[{"type": "emoji", "emoji": "❤️"}])
                fb_resp = await asyncio.to_thread(_http_session.post, url, json=fb_payload, timeout=3)
                if fb_resp.json().get("ok"):
                    return True
            logger.debug(f"Cloned Bot API reaction notice: {desc}")
            return False
        return True
    except Exception as e:
        logger.debug(f"Failed to send cloned bot reaction: {e}")
        return False


async def is_clone_admin_or_owner(client: Client, message: Message) -> bool:
    """Check if the user is an admin of the chat or owner of the cloned bot."""
    if not message.from_user:
        if message.sender_chat and message.sender_chat.id == message.chat.id:
            return True
        return False

    user_id = message.from_user.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if await is_owner(bot_id, user_id):
        return True

    if is_group_chat(message.chat):
        try:
            member = await client.get_chat_member(message.chat.id, user_id)
            if member.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return True
        except Exception:
            return False

    return False


@Client.on_message(filters.command(["reactions", "reaction"]))
async def reaction_status_toggle(client: Client, message: Message):
    """View status or toggle reactions for cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        if is_group_or_channel(message.chat):
            if not await is_clone_admin_or_owner(client, message):
                return await safe_reply_text(message, "❌ **Only chat administrators can modify reaction settings.**")

        action = message.command[1].lower()
        if action in ["on", "enable", "yes", "true"]:
            await set_reactions_enabled(chat_id, True, bot_id=bot_id)
            return await safe_reply_text(message, "✅ **Automatic reactions are now ENABLED for this chat!**")
        elif action in ["off", "disable", "no", "false"]:
            await set_reactions_enabled(chat_id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Automatic reactions are now DISABLED for this chat.**")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/reactions on` or `/reactions off`")

    enabled = await is_reactions_enabled(chat_id, bot_id=bot_id)
    emojis = await get_chat_emojis(chat_id, bot_id=bot_id)
    status_text = "🟢 **ENABLED**" if enabled else "🔴 **DISABLED**"
    emojis_str = " ".join(emojis)
    chat_label = escape_md(message.chat.title or message.chat.first_name or "Chat")

    text = (
        f"✨ **Reactions Settings for {chat_label}** ✨\n\n"
        f"**Status:** {status_text}\n"
        f"**Active Emojis:** {emojis_str}\n\n"
        f"**Commands:**\n"
        f"• `/reactions on` - Turn reactions ON\n"
        f"• `/reactions off` - Turn reactions OFF\n"
        f"• `/setreactions 👍 ❤️ 🔥` - Set custom emojis\n"
        f"• `/resetreactions` - Reset to default emojis"
    )
    await safe_reply_text(message, text)


@Client.on_message(filters.command(["setreactions", "setreaction"]))
async def set_reactions_cmd(client: Client, message: Message):
    """Set custom emojis for this chat on cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if is_group_or_channel(message.chat):
        if not await is_clone_admin_or_owner(client, message):
            return await safe_reply_text(message, "❌ **Only chat administrators can change reaction emojis.**")

    raw_args = get_msg_arg(message)
    if not raw_args:
        return await safe_reply_text(
            message,
            "⚠️ **Please provide one or more emojis after the command.**\n\n"
            "**Example:** `/setreactions 👍 ❤️ 🔥 🥰 👏`",
        )

    extracted = parse_reaction_emojis(raw_args)

    if not extracted:
        return await safe_reply_text(message, "❌ **No valid emojis found. Please provide valid Telegram reaction emojis.**")

    await set_chat_emojis(chat_id, extracted, bot_id=bot_id)
    await safe_reply_text(
        message,
        f"✅ **Custom reaction emojis updated successfully!**\n\n"
        f"**Active Emojis ({len(extracted)}):** {' '.join(extracted)}",
    )


@Client.on_message(filters.command(["resetreactions", "resetreaction"]))
async def reset_reactions_cmd(client: Client, message: Message):
    """Reset reaction emojis back to default list on cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if is_group_or_channel(message.chat):
        if not await is_clone_admin_or_owner(client, message):
            return await safe_reply_text(message, "❌ **Only chat administrators can reset reaction emojis.**")

    await reset_chat_emojis(chat_id, bot_id=bot_id)
    await safe_reply_text(
        message,
        f"🔄 **Reaction emojis have been reset to default!**\n\n"
        f"**Default Emojis:** {' '.join(DEFAULT_EMOJIS)}",
    )


@Client.on_message(
    (filters.incoming & (filters.group | filters.private | filters.channel)),
    group=10
)
async def clone_auto_react_handler(client: Client, message: Message):
    """Automatically reacts to messages and channel posts on cloned bots."""
    try:
        if getattr(message, "empty", False) or getattr(message, "service", False):
            return

        bot_me = await safe_get_me(client)
        if not bot_me:
            return
        bot_id = bot_me.id

        # 1. Userbot Check: Userbots (ID Clones) MUST NEVER auto-react to messages
        if is_userbot_me(bot_me):
            return

        # 2. Never react to other bots, via_bot, or own messages
        if message.from_user and (
            (isinstance(getattr(message.from_user, "is_bot", None), bool) and message.from_user.is_bot)
            or message.from_user.id == bot_id
        ):
            return
        via_bot = getattr(message, "via_bot", None)
        if via_bot is not None and isinstance(getattr(via_bot, "id", None), int):
            return

        text = get_msg_text(message)
        if text and text.startswith(("/", "!", ".")):
            return

        chat_id = message.chat.id

        # Deduplicate albums (media groups) so one album gets one reaction
        mg_id = getattr(message, "media_group_id", None)
        if isinstance(mg_id, (str, int)):
            mg_key = (bot_id, chat_id, mg_id)
            if mg_key in _seen_media_groups:
                return
            _seen_media_groups[mg_key] = True
            while len(_seen_media_groups) > 500:
                _seen_media_groups.popitem(last=False)

        if message.chat.type == ChatType.PRIVATE and message.from_user:
            await add_served_cuser(bot_id, message.from_user.id, client=client, user=message.from_user)
        elif is_group_or_channel(message.chat):
            await add_served_cchat(bot_id, chat_id, client=client, chat=message.chat)

        if not await is_reactions_enabled(chat_id, bot_id=bot_id):
            return

        # Private DM with AI Chatbot enabled defers cleanly to delayed human reactions (after read ✓✓)
        if message.chat.type == ChatType.PRIVATE:
            try:
                if await is_chatbot_enabled(chat_id, bot_id=bot_id):
                    return
            except Exception:
                pass

        emojis = await get_chat_emojis(chat_id, bot_id=bot_id)
        if not emojis:
            emojis = DEFAULT_EMOJIS

        chosen_emoji = detect_contextual_reaction(text)
        if not chosen_emoji:
            if bot_me and is_userbot_me(bot_me):
                return
            chosen_emoji = random.choice(emojis)

        token = getattr(client, "bot_token", None) or getattr(client, "token", None)
        if token:
            await send_bot_reaction(token, chat_id, message.id, chosen_emoji)
        else:
            try:
                await client.send_reaction(chat_id, message.id, chosen_emoji)
            except Exception as e:
                logger.debug(f"Fallback reaction notice: {e}")

    except FloodWait as e:
        logger.warning(f"FloodWait of {getattr(e, 'value', 0)}s while reacting in chat {message.chat.id}")
    except (ReactionInvalid, ChatAdminRequired):
        pass
    except Exception as e:
        logger.debug(f"Clone reaction failed: {e}")


async def clone_reply_reaction_feedback_listener(client: Client, update):
    """Adjust DB learned reply quality score when users react with emojis to clone bot messages."""
    await process_message_reaction_feedback(update)


if hasattr(Client, "on_message_reaction"):
    clone_reply_reaction_feedback_listener = Client.on_message_reaction()(clone_reply_reaction_feedback_listener)
