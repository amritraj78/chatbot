import asyncio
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
  bhi context-based emojis (morning/greeting, funny, questions, fire) turant react
  karti hain.
================================================================================
"""

from collections import OrderedDict
import random
import logging
import requests
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.errors import FloodWait, ReactionInvalid, ChatAdminRequired
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from nexichat.utils.tg_compat import (
    escape_md,
    get_business_connection_id,
    get_msg_arg,
    get_msg_text,
    is_chat_admin_cached,
    is_group_or_channel,
    is_userbot_me,
    safe_answer_callback,
    safe_edit_text,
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
from nexichat.ai.chat_flow import process_message_reaction_feedback
from nexichat.database.chatbot import is_chatbot_enabled
from nexichat.mplugin.helpers.cowner import is_owner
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

_seen_media_groups: OrderedDict = OrderedDict()


async def send_bot_reaction(bot_token: str, chat_id: int, message_id: int, emoji: str) -> bool:
    """Send an emoji reaction using Telegram Bot API setMessageReaction with 429 cooldown shield."""
    return await deliver_bot_reaction(
        _http_session,
        bot_token,
        chat_id,
        message_id,
        emoji,
        label="Cloned Bot API",
    )


async def is_clone_admin_or_owner(client: Client, message: Message) -> bool:
    """Check if the user is an admin of the chat or owner of the cloned bot (cached)."""
    return await is_chat_admin_cached(client, message, owner_check=is_owner)


@Client.on_message(filters.command(["reactions", "reaction"]))
async def reaction_status_toggle(client: Client, message: Message):
    """View status or toggle reactions for cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    is_ub = is_userbot_me(bot_me)
    if is_ub:
        if not is_group_or_channel(message.chat):
            uid = message.from_user.id if message.from_user else 0
            if not uid or (uid != bot_id and not await is_owner(bot_id, uid, kind="id")):
                return
        elif not await is_clone_admin_or_owner(client, message):
            return

    if len(message.command) > 1:
        if is_group_or_channel(message.chat):
            if not await is_clone_admin_or_owner(client, message):
                return await safe_reply_text(message, "❌ **Only chat administrators can modify reaction settings.**")

        action = message.command[1].lower()
        if action in ["auto", "smart", "default"]:
            await set_reactions_enabled(chat_id, True, bot_id=bot_id)
            await reset_chat_emojis(chat_id, bot_id=bot_id)
            return await safe_reply_text(message, "⚡ **Reactions Mode: AUTO (Smart Contextual)**\nAuto-reactions ON hain aur smart contextual emojis active hain! ✨")
        elif action in ["on", "enable", "yes", "true"]:
            await set_reactions_enabled(chat_id, True, bot_id=bot_id)
            return await safe_reply_text(message, "✅ **Automatic reactions are now ENABLED for this chat!**")
        elif action in ["off", "disable", "no", "false"]:
            await set_reactions_enabled(chat_id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Automatic reactions are now DISABLED for this chat.**")
        else:
            return await safe_reply_text(message, "ℹ️ **Usage:** `/reactions on` or `/reactions off`")

    enabled = await is_reactions_enabled(chat_id, bot_id=bot_id)
    emojis = await get_chat_emojis(chat_id, bot_id=bot_id)
    is_ub = is_userbot_me(bot_me)
    chat_label = escape_md(message.chat.title or message.chat.first_name or "Chat")
    text = _format_reaction_panel(chat_label, enabled, emojis)
    markup = None if is_ub else _reaction_panel_markup(enabled)
    await safe_reply_text(message, text, reply_markup=markup)


def _format_reaction_panel(chat_label: str, enabled: bool, emojis: list) -> str:
    status_text = "🟢 **ENABLED**" if enabled else "🔴 **DISABLED**"
    emojis_str = " ".join(emojis)
    return (
        f"✨ **Reactions Settings for {chat_label}** ✨\n\n"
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


@Client.on_callback_query(filters.regex(r"^rxn_(on|off|reset|auto)$"))
async def reaction_panel_callback(client: Client, query: CallbackQuery):
    msg = query.message
    if not msg or not msg.chat:
        return await safe_answer_callback(query, "Chat unavailable.", show_alert=True)
    chat_id = msg.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)
    user = query.from_user
    if is_group_or_channel(msg.chat):
        uid = getattr(user, "id", 0)
        from config import OWNER_ID
        from nexichat import SUDOERS
        from nexichat.utils.tg_compat import is_callback_admin_cached
        is_priv = bool(uid and ((int(OWNER_ID or 0) > 0 and uid == int(OWNER_ID)) or uid in SUDOERS or (bot_id is not None and await is_owner(bot_id, uid, kind="id" if is_userbot_me(bot_me) else "bot"))))
        if not is_priv:
            is_priv = await is_callback_admin_cached(
                client, query, owner_id=int(OWNER_ID), sudoers=SUDOERS, owner_check=is_owner, ttl_s=120.0
            )
        if not is_priv:
            return await safe_answer_callback(query, "❌ Only chat admins can change reaction settings!", show_alert=True)

    action = query.data
    if action == "rxn_auto":
        await set_reactions_enabled(chat_id, True, bot_id=bot_id)
        await reset_chat_emojis(chat_id, bot_id=bot_id)
        toast = "⚡ Reactions set to AUTO (Smart)!"
    elif action == "rxn_on":
        await set_reactions_enabled(chat_id, True, bot_id=bot_id)
        toast = "✅ Auto-reactions ENABLED!"
    elif action == "rxn_off":
        await set_reactions_enabled(chat_id, False, bot_id=bot_id)
        toast = "🛑 Auto-reactions DISABLED!"
    else:
        await reset_chat_emojis(chat_id, bot_id=bot_id)
        toast = "🔄 Reaction emojis reset to default!"

    enabled = await is_reactions_enabled(chat_id, bot_id=bot_id)
    emojis = await get_chat_emojis(chat_id, bot_id=bot_id)
    chat_label = escape_md(msg.chat.title or getattr(msg.chat, "first_name", None) or "Chat")
    await safe_edit_text(msg, _format_reaction_panel(chat_label, enabled, emojis), reply_markup=_reaction_panel_markup(enabled))
    await safe_answer_callback(query, toast)


@Client.on_message(filters.command(["setreactions", "setreaction"]))
async def set_reactions_cmd(client: Client, message: Message):
    """Set custom emojis for this chat on cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if is_group_or_channel(message.chat):
        if not await is_clone_admin_or_owner(client, message):
            if is_userbot_me(bot_me):
                return
            return await safe_reply_text(message, "❌ **Only chat administrators can change reaction emojis.**")
    elif is_userbot_me(bot_me):
        uid = message.from_user.id if message.from_user else 0
        if not uid or (uid != bot_id and not await is_owner(bot_id, uid, kind="id")):
            return

    raw_args = get_msg_arg(message)
    if not raw_args:
        return await safe_reply_text(
            message,
            "⚠️ **Please provide one or more emojis after the command.**\n\n"
            "**Example:** `/setreactions 👍 🔥 😊 👏 🎉`",
        )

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
    saved_ok = await set_chat_emojis(chat_id, safe_extracted, bot_id=bot_id)
    if not saved_ok:
        return await safe_reply_text(message, "⚠️ **Failed to save custom reaction emojis. Please try again.**")
    await safe_reply_text(
        message,
        f"✅ **Custom reaction emojis updated successfully!**\n\n"
        f"**Active Emojis ({len(safe_extracted)}):** {' '.join(safe_extracted)}",
    )


@Client.on_message(filters.command(["resetreactions", "resetreaction"]))
async def reset_reactions_cmd(client: Client, message: Message):
    """Reset reaction emojis back to default list on cloned bots."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    if is_group_or_channel(message.chat):
        if not await is_clone_admin_or_owner(client, message):
            if is_userbot_me(bot_me):
                return
            return await safe_reply_text(message, "❌ **Only chat administrators can reset reaction emojis.**")
    elif is_userbot_me(bot_me):
        uid = message.from_user.id if message.from_user else 0
        if not uid or (uid != bot_id and not await is_owner(bot_id, uid, kind="id")):
            return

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
        from nexichat.utils.tg_compat import is_instance_leader_for_reply
        if not is_instance_leader_for_reply():
            return
        if (
            getattr(message, "empty", False)
            or getattr(message, "service", False)
            or not getattr(message, "chat", None)
            or get_business_connection_id(message)
        ):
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

        if not await is_reactions_enabled(chat_id, bot_id=bot_id):
            return
        # A3: Enforce global REACTIONS_ENABLED, user opt-out, and sensitive-emotion policy
        try:
            from nexichat.ai.chat_flow import _reaction_allowed_by_policy
            _is_grp = message.chat.type != ChatType.PRIVATE
            if not await _reaction_allowed_by_policy(message, text, bot_id=bot_id, is_group=_is_grp):
                return
        except Exception:
            return

        # N2-31: Deduplicate albums AFTER enabled + policy checks so disabled chats don't consume albums forever
        mg_id = getattr(message, "media_group_id", None)
        if isinstance(mg_id, (str, int)):
            mg_key = (bot_id, chat_id, mg_id)
            if mg_key in _seen_media_groups:
                return
            _seen_media_groups[mg_key] = True
            while len(_seen_media_groups) > 500:
                _seen_media_groups.popitem(last=False)

        try:
            if message.chat.type == ChatType.PRIVATE and message.from_user:
                await asyncio.wait_for(
                    add_served_cuser(bot_id, message.from_user.id, client=client, user=message.from_user),
                    timeout=4.0,
                )
            elif is_group_or_channel(message.chat):
                await asyncio.wait_for(
                    add_served_cchat(bot_id, chat_id, client=client, chat=message.chat),
                    timeout=4.0,
                )
        except Exception:
            pass

        # Private DM with AI Chatbot enabled defers cleanly to delayed human reactions (after read ✓✓)
        if message.chat.type == ChatType.PRIVATE:
            try:
                from nexichat.ai.chat_flow import _get_dm_user_boundary_state
                is_angry, _ = _get_dm_user_boundary_state(message, bot_id=bot_id)
                if is_angry:
                    return
                if await is_chatbot_enabled(chat_id, bot_id=bot_id):
                    return
            except Exception:
                pass

        emojis = await get_chat_emojis(chat_id, bot_id=bot_id)
        if not emojis:
            emojis = DEFAULT_EMOJIS

        chosen_emoji = detect_contextual_reaction(text)
        # S1-14: When an admin configured a custom emoji set, restrict contextual
        # reactions to that configured set so disallowed emojis are never sent.
        if chosen_emoji and emojis and set(emojis) != set(DEFAULT_EMOJIS) and chosen_emoji not in emojis:
            chosen_emoji = None
        if not chosen_emoji:
            if bot_me and is_userbot_me(bot_me):
                return
            chosen_emoji = random.choice(emojis)

        token = getattr(client, "bot_token", None) or getattr(client, "token", None)
        if token:
            await asyncio.wait_for(send_bot_reaction(token, chat_id, message.id, chosen_emoji), timeout=8.0)
        else:
            try:
                await asyncio.wait_for(client.send_reaction(chat_id, message.id, chosen_emoji), timeout=8.0)
            except FloodWait:
                raise
            except Exception as e:
                logger.debug(f"Fallback reaction notice: {e}")

    except FloodWait as e:
        if bot_me and is_userbot_me(bot_me) and bot_id:
            try:
                from nexichat.healing.userbot_shield import userbot_shield
                userbot_shield.record_flood_wait(bot_id, int(getattr(e, "value", 0) or 60))
            except Exception:
                pass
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
