# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Security Controller)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Anti-Link, Anti-Spam aur AI Anti-Scam & Raid
  protection handle karti hai.
================================================================================
"""

import re
import asyncio
import logging
from datetime import datetime, timedelta, timezone
from config import OWNER_ID
from pyrogram import Client, filters
from pyrogram.enums import MessageEntityType
try:
    from pyrogram import StopPropagation
except ImportError:
    class StopPropagation(Exception):
        pass
from pyrogram.types import (
    Message,
    CallbackQuery,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)
try:
    from pyrogram.types import ChatPermissions
except ImportError:
    class ChatPermissions:  # type: ignore[no-redef]
        def __init__(self, **kwargs):
            self.kwargs = kwargs

from nexichat.ai.scam_shield import analyze_scam_or_raid, record_scam_strike
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    escape_md,
    get_msg_text,
    is_chat_admin_cached,
    is_group_chat,
    is_userbot_me,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
    track_task,
)
from nexichat.mplugin.helpers import is_owner
from nexichat.database.reactions import (
    is_antilink_enabled,
    set_antilink_enabled,
    is_antispam_enabled,
    set_antispam_enabled,
    is_antiscam_enabled,
    set_antiscam_enabled,
)

logger = logging.getLogger(__name__)

LINK_REGEX = re.compile(
    r"(https?://\S+|t\s*\.\s*me/\S+|telegram\.me/\S+|telegram\.dog/\S+|tg://\S+|www\.\S+|"
    r"(?<![\w@.])(?!(?:hai|nahi|nhi|kya|tha|thi|the|ho|yaar|bro|bhai|ok|okay|haan|han|ji|kar|aur|par|bhi|ab|kal|aaj|baat|kuch|sab|theek|thik|sahi|achha|acha|sorry|thanks|please|good|nice|yes|no|hi|hey|bye|lol|haha|hmm|wow)\.(?:me|in|to|co|us|uk|ai|tv|cc|ly|gg|io)(?![/\w]))"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+(?:com|org|net|io|gg|ly|me|co|in|uk|us|xyz|info|biz|app|dev|ai|site|online|club|vip|live|pro|shop|store|click|link|top|ru|cn|tk|ml|ga|cf|gq|tv|cc|to)(?:/\S*)?(?![\w@]))",
    re.IGNORECASE,
)


async def is_admin_or_sudo(client: Client, message: Message) -> bool:
    """Verify if user is chat admin, clone owner, or bot sudoer (cached)."""
    return await is_chat_admin_cached(client, message, owner_check=is_owner)


def get_security_markup(
    antilink: bool,
    antispam: bool,
    antiscam: bool = True,
) -> InlineKeyboardMarkup:
    """Inline keyboard for interactive security dashboard."""
    link_btn = "🔴 Turn OFF Link Shield" if antilink else "🟢 Turn ON Link Shield"
    spam_btn = "🔴 Turn OFF Spam Shield" if antispam else "🟢 Turn ON Spam Shield"
    scam_btn = "🔴 Turn OFF AI Scam Shield" if antiscam else "🟢 Turn ON AI Scam Shield"
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(link_btn, callback_data="sec_toggle_antilink"),
        ],
        [
            InlineKeyboardButton(spam_btn, callback_data="sec_toggle_antispam"),
        ],
        [
            InlineKeyboardButton(scam_btn, callback_data="sec_toggle_antiscam"),
        ],
        [
            InlineKeyboardButton("⚡ Auto Shield (Recommended)", callback_data="sec_toggle_auto"),
        ],
        [
            InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
        ],
    ])


def _format_security_text(chat_title: str, antilink: bool, antispam: bool, antiscam: bool) -> str:
    link_icon = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    spam_icon = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"
    scam_icon = "🟢 **ACTIVE (AI Scam & Raid 3-Strike Mute)**" if antiscam else "🔴 **INACTIVE**"
    return (
        f"🛡️ **ɢʀᴏᴜᴘ sᴇᴄᴜʀɪᴛʏ sʜɪᴇʟᴅ**\n\n"
        f"• **ᴄʜᴀᴛ:** {escape_md(chat_title or 'This Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n"
        f"• **ᴀɪ ᴀɴᴛɪ-sᴄᴀᴍ & ʀᴀɪᴅ:** {scam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n"
        f"• `/antiscam on` | `/antiscam off` - Toggle AI crypto/job/raid shield\n\n"
        f"🛡️ __Protects against crypto scams, fake jobs, phishing & toxic raids!__"
    )


@Client.on_message(filters.command(["security", "shield", "protect"]))
async def security_status_cmd(client: Client, message: Message):
    """View and toggle group security settings for cloned bot."""
    chat_id = message.chat.id
    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ **Security shield sirf groups ke liye hai ji!** 🌸")

    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ **Only administrators can view or modify security settings.**")
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1 and message.command[1].lower() in ("auto", "smart", "recommended"):
        await set_antispam_enabled(chat_id, True, bot_id=bot_id)
        await set_antilink_enabled(chat_id, True, bot_id=bot_id)
        await set_antiscam_enabled(chat_id, True, bot_id=bot_id)
        return await safe_reply_text(
            message,
            "⚡ **Security Shield: AUTO MODE ACTIVATED!**\n"
            "Anti-Link, Anti-Spam aur AI Anti-Scam & Raid Shield teeno ON kar diye gaye hain! 🛡️",
        )

    antilink = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam = await is_antispam_enabled(chat_id, bot_id=bot_id)
    antiscam = await is_antiscam_enabled(chat_id, bot_id=bot_id)

    text = _format_security_text(message.chat.title or "This Group", antilink, antispam, antiscam)
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    await safe_reply_text(message, text, reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sec_toggle_(antilink|antispam|antiscam|auto)$"))
async def security_callback_handler(client: Client, query: CallbackQuery):
    """Handle interactive toggle buttons for security."""
    if not query.message or not getattr(query.message, "chat", None):
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0
    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", None)

    from config import OWNER_ID
    from nexichat import SUDOERS
    is_priv = bool(
        (user_id and int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID))
        or (user_id and user_id in SUDOERS)
        or (user_id and bot_id is not None and await is_owner(bot_id, user_id, kind="id" if is_userbot_me(bot_me) else "bot"))
    )
    if not is_priv:
        from nexichat.utils.tg_compat import is_callback_admin_cached
        if not await is_callback_admin_cached(
            client, query, owner_id=int(OWNER_ID), sudoers=SUDOERS, owner_check=is_owner, ttl_s=120.0
        ):
            return await safe_answer_callback(query, "❌ Only administrators can modify security shield!", show_alert=True)

    _sec_parts = (query.data or "").split("_")
    if len(_sec_parts) < 3:
        return await safe_answer_callback(query, "Invalid security action.", show_alert=True)
    action = _sec_parts[2]
    if action == "antilink":
        curr = await is_antilink_enabled(chat_id, bot_id=bot_id)
        await set_antilink_enabled(chat_id, not curr, bot_id=bot_id)
        await safe_answer_callback(query, f"Anti-Link set to {not curr}!")
    elif action == "antispam":
        curr = await is_antispam_enabled(chat_id, bot_id=bot_id)
        await set_antispam_enabled(chat_id, not curr, bot_id=bot_id)
        await safe_answer_callback(query, f"Anti-Spam set to {not curr}!")
    elif action == "antiscam":
        curr = await is_antiscam_enabled(chat_id, bot_id=bot_id)
        await set_antiscam_enabled(chat_id, not curr, bot_id=bot_id)
        await safe_answer_callback(query, f"AI Anti-Scam Shield set to {not curr}!")
    elif action == "auto":
        await set_antispam_enabled(chat_id, True, bot_id=bot_id)
        await set_antilink_enabled(chat_id, True, bot_id=bot_id)
        await set_antiscam_enabled(chat_id, True, bot_id=bot_id)
        await safe_answer_callback(query, "⚡ Auto Shield activated (Link + Spam + AI Scam ON)!")

    antilink = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam = await is_antispam_enabled(chat_id, bot_id=bot_id)
    antiscam = await is_antiscam_enabled(chat_id, bot_id=bot_id)

    text = _format_security_text(query.message.chat.title or "This Group", antilink, antispam, antiscam)
    await safe_edit_text(query.message, text, reply_markup=get_security_markup(antilink, antispam, antiscam))


@Client.on_message(filters.command("antilink"))
async def antilink_cmd(client: Client, message: Message):
    """Command toggle for Anti-Link: /antilink on|off"""
    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Admin command only!")
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antilink_enabled(message.chat.id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🛡️ **Anti-Link Shield is now ENABLED!**\nUnauthorized links will be automatically deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antilink_enabled(message.chat.id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Anti-Link Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id, bot_id=bot_id)
    antispam = await is_antispam_enabled(message.chat.id, bot_id=bot_id)
    antiscam = await is_antiscam_enabled(message.chat.id, bot_id=bot_id)
    status = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    return await safe_reply_text(
        message,
        f"🛡️ **Anti-Link Shield:** {status}\n\n"
        f"• `/antilink on` | `/antilink off` | `/antilink auto`",
        reply_markup=markup,
    )


@Client.on_message(filters.command("antispam"))
async def antispam_cmd(client: Client, message: Message):
    """Command toggle for Anti-Spam: /antispam on|off"""
    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Admin command only!")
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antispam_enabled(message.chat.id, True, bot_id=bot_id)
            return await safe_reply_text(message, "🛡️ **Anti-Spam Shield is now ENABLED!**\nMass-mentions and spam forwards will be deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antispam_enabled(message.chat.id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **Anti-Spam Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id, bot_id=bot_id)
    antispam = await is_antispam_enabled(message.chat.id, bot_id=bot_id)
    antiscam = await is_antiscam_enabled(message.chat.id, bot_id=bot_id)
    status = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    return await safe_reply_text(
        message,
        f"🛡️ **Anti-Spam Shield:** {status}\n\n"
        f"• `/antispam on` | `/antispam off` | `/antispam auto`",
        reply_markup=markup,
    )


@Client.on_message(filters.command("antiscam"))
async def antiscam_cmd(client: Client, message: Message):
    """Command toggle for AI Anti-Scam & Toxic Raid Shield: /antiscam on|off|auto"""
    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    if not is_group_chat(message.chat):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        if is_ub:
            return
        return await safe_reply_text(message, "❌ Admin command only!")
    bot_id = getattr(bot_me, "id", None)

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antiscam_enabled(message.chat.id, True, bot_id=bot_id)
            return await safe_reply_text(
                message,
                "🛡️ **AI Anti-Scam & Toxic Raid Shield ENABLED!**\n"
                "Crypto scams, fake job tasks, phishing aur toxic raids auto-delete honge (3 strikes = 1hr auto-mute)! 🌸",
            )
        elif arg in ["off", "disable", "no"]:
            await set_antiscam_enabled(message.chat.id, False, bot_id=bot_id)
            return await safe_reply_text(message, "🛑 **AI Anti-Scam & Raid Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id, bot_id=bot_id)
    antispam = await is_antispam_enabled(message.chat.id, bot_id=bot_id)
    antiscam = await is_antiscam_enabled(message.chat.id, bot_id=bot_id)
    status = "🟢 **ACTIVE (3-Strike Auto-Mute)**" if antiscam else "🔴 **INACTIVE**"
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    return await safe_reply_text(
        message,
        f"🛡️ **AI Anti-Scam & Toxic Raid Shield:** {status}\n\n"
        f"• `/antiscam on` | `/antiscam off` | `/antiscam auto`",
        reply_markup=markup,
    )


async def _delete_later(msg: Message, delay: int = 5) -> None:
    if not msg:
        return
    try:
        await asyncio.sleep(delay)
        await msg.delete()
    except asyncio.CancelledError:
        raise
    except Exception:
        pass


def _contains_link(message: Message, raw_text: str) -> bool:
    """Detect URLs via regex, Telegram URL/TEXT_LINK entities, or inline URL buttons."""
    if raw_text and LINK_REGEX.search(raw_text):
        return True
    url_type = getattr(MessageEntityType, "URL", "url")
    text_link_type = getattr(MessageEntityType, "TEXT_LINK", "text_link")
    ents = (getattr(message, "entities", None) or []) if isinstance(getattr(message, "entities", None), list) else []
    cents = (getattr(message, "caption_entities", None) or []) if isinstance(getattr(message, "caption_entities", None), list) else []
    for ent in ents + cents:
        ent_type = getattr(ent, "type", None)
        if ent_type in (url_type, text_link_type) or isinstance(getattr(ent, "url", None), str):
            return True
    markup = getattr(message, "reply_markup", None)
    inline_kb = getattr(markup, "inline_keyboard", None)
    if isinstance(inline_kb, list):
        for row in inline_kb:
            if isinstance(row, list):
                for btn in row:
                    if isinstance(getattr(btn, "url", None), str) and btn.url:
                        return True
    return False


def _count_mentions(message: Message, raw_text: str) -> int:
    count = len(re.findall(r"@[A-Za-z0-9_]{3,}", raw_text or ""))
    mention_t = getattr(MessageEntityType, "MENTION", "mention")
    tmention_t = getattr(MessageEntityType, "TEXT_MENTION", "text_mention")
    ents = (getattr(message, "entities", None) or []) if isinstance(getattr(message, "entities", None), list) else []
    cents = (getattr(message, "caption_entities", None) or []) if isinstance(getattr(message, "caption_entities", None), list) else []
    ent_mentions = 0
    for ent in ents + cents:
        if getattr(ent, "type", None) in (mention_t, tmention_t):
            ent_mentions += 1
    return max(count, ent_mentions)


async def _stop_prop(message: Message) -> None:
    try:
        res = message.stop_propagation()
        if asyncio.iscoroutine(res):
            await res
    except StopPropagation:
        raise
    except Exception:
        pass


@Client.on_message(
    (filters.group & ~filters.bot),
    group=-1,
)
@Client.on_edited_message(
    (filters.group & ~filters.bot),
    group=-1,
)
async def auto_security_guard(client: Client, message: Message):
    """Automatic guard for cloned bots checking for links, mass spam, and AI scams/raids."""
    if not message.from_user and not getattr(message, "sender_chat", None):
        return

    bot_me = await safe_get_me(client)
    if not bot_me or is_userbot_me(bot_me) or (message.from_user and message.from_user.id == bot_me.id):
        return

    bot_id = bot_me.id
    chat_id = message.chat.id
    user_id = message.from_user.id if message.from_user else 0
    raw_text = get_msg_text(message)
    # W4-3r: Never delete/mute/stop a crisis message at group=1 before the chatbot listener delivers 14416
    if raw_text:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(raw_text):
            return

    antilink_on = await is_antilink_enabled(chat_id, bot_id=bot_id)
    antispam_on = await is_antispam_enabled(chat_id, bot_id=bot_id)
    antiscam_on = await is_antiscam_enabled(chat_id, bot_id=bot_id)

    contains_link = _contains_link(message, raw_text) if (antilink_on or antispam_on) else False
    has_link = antilink_on and contains_link
    has_via_bot = antispam_on and getattr(getattr(message, "via_bot", None), "is_bot", None) is True and contains_link
    is_spam = antispam_on and (_count_mentions(message, raw_text) >= 5 or has_via_bot)
    from nexichat.healing.security_evolution import (
        get_security_evolution_stats,
        is_known_learned_threat,
        learn_security_threat,
    )
    scam_verdict = (
        analyze_scam_or_raid(raw_text, chat_id=chat_id, user_id=user_id)
        if antiscam_on
        else {"flagged": False}
    )
    if antiscam_on and not scam_verdict.get("flagged") and is_known_learned_threat(raw_text):
        scam_verdict = {"flagged": True, "label": "Auto-Learned Scam Domain", "kind": "phishing"}
    has_scam = bool(scam_verdict.get("flagged"))

    if not has_link and not is_spam and not has_scam:
        return

    if await is_admin_or_sudo(client, message):
        return

    mention_str = (
        message.from_user.mention
        if message.from_user
        else escape_md(getattr(getattr(message, "sender_chat", None), "title", None) or "Channel")
    )

    # 1. AI Anti-Scam & Toxic Raid Filter (3-Strike Auto-Warn -> Auto-Mute)
    if has_scam:
        deleted = False
        try:
            await asyncio.wait_for(message.delete(), timeout=8.0)
            deleted = True
        except Exception as e:
            logger.debug(f"AI Anti-Scam delete notice: {e}")
        label = scam_verdict.get("label") or "Scam / Raid"
        if not deleted:
            await _stop_prop(message)
            return
        learn_security_threat(str(scam_verdict.get("kind") or "scam"), raw_text)
        if not user_id:
            warn_text = f"🛡️ {mention_str}! **{label}** detected & removed."
        else:
            adaptive_max = max(1, int(get_security_evolution_stats().get("strike_threshold", 3) or 3))
            strikes, should_mute = record_scam_strike(chat_id, user_id, max_strikes=adaptive_max)
            if should_mute:
                muted = False
                try:
                    until_dt = datetime.now(timezone.utc) + timedelta(hours=1)
                    await asyncio.wait_for(
                        client.restrict_chat_member(
                            chat_id,
                            user_id,
                            ChatPermissions(),
                            until_date=until_dt,
                        ),
                        timeout=8.0,
                    )
                    muted = True
                except Exception as e:
                    logger.debug(f"AI Anti-Scam auto-mute notice: {e}")
                warn_text = (
                    f"🔇 {mention_str} ko **1 hour ke liye auto-mute** kar diya gaya hai "
                    f"({strikes}/{adaptive_max} strikes — **{label}** detected) 🛡️"
                    if muted
                    else f"🚨 {mention_str}! **{strikes}/{adaptive_max} strikes ({label})** — message deleted! Admins please review 🛡️"
                )
            else:
                warn_text = (
                    f"🛡️ {mention_str}! **{label}** detected & removed "
                    f"(⚠️ Warning **{strikes}/{adaptive_max}** — strike {adaptive_max} par auto-mute ho jaoge)."
                )
        try:
            warn = await safe_send_message(client, chat_id, warn_text, silent_errors=True)
            if warn:
                track_task(_delete_later(warn, 8))
        except Exception as e:
            logger.debug(f"AI Anti-Scam warn notice: {e}")
        await _stop_prop(message)
        return

    if has_link:
        deleted = False
        try:
            await message.delete()
            deleted = True
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! is group me unauthorized links allowed nhi hain",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5))
        except Exception as e:
            logger.debug(f"Anti-link action notice: {e}")
        # T1-16: Always stop propagation for flagged messages even when delete fails
        await _stop_prop(message)
        return

    if is_spam:
        deleted = False
        try:
            await message.delete()
            deleted = True
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! mass spamming allowed nhi hai",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5))
        except Exception as e:
            logger.debug(f"Anti-spam action notice: {e}")
        # T1-16: Always stop propagation for flagged messages even when delete fails
        await _stop_prop(message)
        return


@Client.on_message(filters.command(["secevolve", "secauto", "secheal"]))
async def clone_security_evolve_command(client: Client, message: Message):
    """Clone parity command for /secevolve Security AUTO Self-Evolution."""
    from nexichat.healing.security_evolution import format_security_evolve_report, set_security_auto_evolve_enabled
    from nexichat.modules.admin.security import execute_security_evolve_action, get_security_evolve_keyboard

    bot_me = await safe_get_me(client)
    uid = message.from_user.id if message.from_user else 0
    from nexichat import SUDOERS
    from nexichat.mplugin.helpers import is_owner
    is_host_admin = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    is_allowed = is_host_admin or bool(bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid, kind="id" if is_userbot_me(bot_me) else "bot")))
    if not is_allowed:
        if is_userbot_me(bot_me):
            return
        return await safe_reply_text(message, "❌ **Only Bot/Clone Owner can open /secevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable", "off", "disable", "manual", "heal") and not is_host_admin:
            return await safe_reply_text(message, "❌ **Only Host Owner/Sudoers can modify global Security Auto-Evolution settings.**")
        if sub in ("on", "auto", "enable"):
            set_security_auto_evolve_enabled(True)
            notice = "Security AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_security_auto_evolve_enabled(False)
            notice = "Security AUTO Self-Evolution paused."
        elif sub == "heal":
            notice, _ = await execute_security_evolve_action("sentinel_secevo_heal")
    markup = None if is_userbot_me(bot_me) else get_security_evolve_keyboard()
    await safe_reply_text(message, format_security_evolve_report(notice=notice), reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sentinel_secevo_"))
async def clone_security_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.security_evolution import format_security_evolve_report
    from nexichat.modules.admin.security import execute_security_evolve_action, get_security_evolve_keyboard

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    bot_me = await safe_get_me(client)
    uid = query.from_user.id if query.from_user else 0
    from nexichat import SUDOERS
    from nexichat.mplugin.helpers import is_owner
    is_host_admin = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    is_allowed = is_host_admin or bool(bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid, kind="id" if is_userbot_me(bot_me) else "bot")))
    if not is_allowed:
        return await safe_answer_callback(query, "Bot/Clone Owner only!", show_alert=True)
    if query.data != "sentinel_secevo_refresh" and not is_host_admin:
        return await safe_answer_callback(query, "Host Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_security_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_security_evolve_report(notice=notice),
        reply_markup=get_security_evolve_keyboard(),
        fallback_message=query.message,
    )
