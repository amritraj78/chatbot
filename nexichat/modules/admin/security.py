from pyrogram.enums import ChatMemberStatus as ChatMemberStatus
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
  Ye file group security, anti-link, anti-spam aur AI Anti-Scam & Raid shield
  ko handle karti hai:
  1. /antilink on|off - Group me links (t.me/..., http://...) auto-delete karta hai.
  2. /antispam on|off - Mass-mention aur spam forwards ko auto-delete karta hai.
  3. /antiscam on|off|auto - Crypto scam, fake job, phishing aur toxic raid flood
     detect karke auto-delete, 3-strike warn aur auto-mute karta hai.
  4. /security ya /shield - Group security dashboard aur inline toggle buttons.
  5. Admins aur Sudoers safe rehte hain (unke messages delete nahi hote).
================================================================================
"""

import re
import asyncio
import logging
from datetime import datetime, timedelta, timezone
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

from config import OWNER_ID
from nexichat import nexichat, SUDOERS
from nexichat.ai.scam_shield import analyze_scam_or_raid, record_scam_strike
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    escape_md,
    is_callback_admin_cached,
    is_chat_admin_cached,
    is_group_chat,
    is_userbot_me,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
    track_task,
)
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
    """Verify if user is chat admin, owner, or bot sudoer (cached per chat/client)."""
    return await is_chat_admin_cached(client, message, sudoers=SUDOERS, owner_id=OWNER_ID)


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
        f"• **ᴄʜᴀᴛ:** {escape_md(chat_title or 'Group')}\n"
        f"• **ᴀɴᴛɪ-ʟɪɴᴋ:** {link_icon}\n"
        f"• **ᴀɴᴛɪ-sᴘᴀᴍ:** {spam_icon}\n"
        f"• **ᴀɪ ᴀɴᴛɪ-sᴄᴀᴍ & ʀᴀɪᴅ:** {scam_icon}\n\n"
        f"⚙️ **ǫᴜɪᴄᴋ ᴄᴏᴍᴍᴀɴᴅs:**\n"
        f"• `/antilink on` | `/antilink off` - Toggle link deletion\n"
        f"• `/antispam on` | `/antispam off` - Toggle spam deletion\n"
        f"• `/antiscam on` | `/antiscam off` - Toggle AI crypto/job/raid shield\n\n"
        f"🛡️ __Protects against crypto scams, fake jobs, phishing & toxic raids!__"
    )


@nexichat.on_message(filters.command(["security", "shield", "protect"]))
async def security_status_cmd(client: Client, message: Message):
    """View and toggle group security settings."""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Security shield sirf groups ke liye hai ji!** 🌸")
    chat_id = message.chat.id

    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ **Only administrators can view or modify security settings.**")

    if len(message.command) > 1 and message.command[1].lower() in ("auto", "smart", "recommended"):
        await set_antispam_enabled(chat_id, True)
        await set_antilink_enabled(chat_id, True)
        await set_antiscam_enabled(chat_id, True)
        return await safe_reply_text(
            message,
            "⚡ **Security Shield: AUTO MODE ACTIVATED!**\n"
            "Anti-Link, Anti-Spam aur AI Anti-Scam & Raid Shield teeno ON kar diye gaye hain! 🛡️",
        )

    antilink = await is_antilink_enabled(chat_id)
    antispam = await is_antispam_enabled(chat_id)
    antiscam = await is_antiscam_enabled(chat_id)

    text = _format_security_text(message.chat.title or "Group", antilink, antispam, antiscam)
    bot_me = await safe_get_me(client)
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    await safe_reply_text(message, text, reply_markup=markup)


@nexichat.on_callback_query(filters.regex(r"^sec_toggle_(antilink|antispam|antiscam|auto)$"))
async def security_callback_handler(client: Client, query: CallbackQuery):
    """Handle interactive toggle buttons for security."""
    if not query.message or not getattr(query.message, "chat", None):
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)
    chat_id = query.message.chat.id
    user_id = query.from_user.id if query.from_user else 0

    is_host_owner = bool(user_id and int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID))
    if not is_host_owner and (not user_id or user_id not in SUDOERS):
        if not await is_callback_admin_cached(
            client, query, sudoers=SUDOERS, owner_id=OWNER_ID, ttl_s=120.0
        ):
            return await safe_answer_callback(query, "❌ Only administrators can modify security shield!", show_alert=True)

    _sec_parts = (query.data or "").split("_")
    if len(_sec_parts) < 3:
        return await safe_answer_callback(query, "Invalid security action.", show_alert=True)
    action = _sec_parts[2]
    if action == "antilink":
        curr = await is_antilink_enabled(chat_id)
        await set_antilink_enabled(chat_id, not curr)
        await safe_answer_callback(query, f"Anti-Link set to {not curr}!")
    elif action == "antispam":
        curr = await is_antispam_enabled(chat_id)
        await set_antispam_enabled(chat_id, not curr)
        await safe_answer_callback(query, f"Anti-Spam set to {not curr}!")
    elif action == "antiscam":
        curr = await is_antiscam_enabled(chat_id)
        await set_antiscam_enabled(chat_id, not curr)
        await safe_answer_callback(query, f"AI Anti-Scam Shield set to {not curr}!")
    elif action == "auto":
        await set_antispam_enabled(chat_id, True)
        await set_antilink_enabled(chat_id, True)
        await set_antiscam_enabled(chat_id, True)
        await safe_answer_callback(query, "⚡ Auto Shield activated (Link + Spam + AI Scam ON)!")

    antilink = await is_antilink_enabled(chat_id)
    antispam = await is_antispam_enabled(chat_id)
    antiscam = await is_antiscam_enabled(chat_id)

    text = _format_security_text(query.message.chat.title or "Group", antilink, antispam, antiscam)
    await safe_edit_text(query.message, text, reply_markup=get_security_markup(antilink, antispam, antiscam))


@nexichat.on_message(filters.command("antilink"))
async def antilink_cmd(client: Client, message: Message):
    """Command toggle for Anti-Link: /antilink on|off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antilink_enabled(message.chat.id, True)
            return await safe_reply_text(message, "🛡️ **Anti-Link Shield is now ENABLED!**\nUnauthorized links will be automatically deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antilink_enabled(message.chat.id, False)
            return await safe_reply_text(message, "🛑 **Anti-Link Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id)
    antispam = await is_antispam_enabled(message.chat.id)
    antiscam = await is_antiscam_enabled(message.chat.id)
    status = "🟢 **ACTIVE (Auto-Delete Links)**" if antilink else "🔴 **INACTIVE**"
    bot_me = await safe_get_me(client)
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    return await safe_reply_text(
        message,
        f"🛡️ **Anti-Link Shield:** {status}\n\n"
        f"• `/antilink on` | `/antilink off` | `/antilink auto`",
        reply_markup=markup,
    )


@nexichat.on_message(filters.command("antispam"))
async def antispam_cmd(client: Client, message: Message):
    """Command toggle for Anti-Spam: /antispam on|off"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antispam_enabled(message.chat.id, True)
            return await safe_reply_text(message, "🛡️ **Anti-Spam Shield is now ENABLED!**\nMass-mentions and spam forwards will be deleted! 🌸")
        elif arg in ["off", "disable", "no"]:
            await set_antispam_enabled(message.chat.id, False)
            return await safe_reply_text(message, "🛑 **Anti-Spam Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id)
    antispam = await is_antispam_enabled(message.chat.id)
    antiscam = await is_antiscam_enabled(message.chat.id)
    status = "🟢 **ACTIVE (Auto-Delete Mass Spams)**" if antispam else "🔴 **INACTIVE**"
    bot_me = await safe_get_me(client)
    markup = None if is_userbot_me(bot_me) else get_security_markup(antilink, antispam, antiscam)
    return await safe_reply_text(
        message,
        f"🛡️ **Anti-Spam Shield:** {status}\n\n"
        f"• `/antispam on` | `/antispam off` | `/antispam auto`",
        reply_markup=markup,
    )


@nexichat.on_message(filters.command("antiscam"))
async def antiscam_cmd(client: Client, message: Message):
    """Command toggle for AI Anti-Scam & Toxic Raid Shield: /antiscam on|off|auto"""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ Group command only!")
    if not await is_admin_or_sudo(client, message):
        return await safe_reply_text(message, "❌ Admin command only!")

    if len(message.command) > 1:
        arg = message.command[1].lower()
        if arg in ["on", "enable", "yes", "auto", "smart"]:
            await set_antiscam_enabled(message.chat.id, True)
            return await safe_reply_text(
                message,
                "🛡️ **AI Anti-Scam & Toxic Raid Shield ENABLED!**\n"
                "Crypto scams, fake job tasks, phishing aur toxic raids auto-delete honge (3 strikes = 1hr auto-mute)! 🌸",
            )
        elif arg in ["off", "disable", "no"]:
            await set_antiscam_enabled(message.chat.id, False)
            return await safe_reply_text(message, "🛑 **AI Anti-Scam & Raid Shield is now DISABLED.**")
    antilink = await is_antilink_enabled(message.chat.id)
    antispam = await is_antispam_enabled(message.chat.id)
    antiscam = await is_antiscam_enabled(message.chat.id)
    status = "🟢 **ACTIVE (3-Strike Auto-Mute)**" if antiscam else "🔴 **INACTIVE**"
    bot_me = await safe_get_me(client)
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


def _contains_link(message: Message, raw_text: str) -> bool:
    if raw_text and LINK_REGEX.search(raw_text):
        return True
    url_type = getattr(MessageEntityType, "URL", "url")
    text_link_type = getattr(MessageEntityType, "TEXT_LINK", "text_link")
    ents = (getattr(message, "entities", None) or []) if isinstance(getattr(message, "entities", None), list) else []
    cents = (getattr(message, "caption_entities", None) or []) if isinstance(getattr(message, "caption_entities", None), list) else []
    for ent in ents + cents:
        etype = getattr(ent, "type", None)
        if etype in (url_type, text_link_type) or isinstance(getattr(ent, "url", None), str):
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


async def _stop_prop(message: Message) -> None:
    try:
        res = message.stop_propagation()
        if asyncio.iscoroutine(res):
            await res
    except StopPropagation:
        raise
    except Exception:
        pass


# High-priority security listener
@nexichat.on_message(
    (filters.group & ~filters.bot),
    group=-1,
)
@nexichat.on_edited_message(
    (filters.group & ~filters.bot),
    group=-1,
)
async def auto_security_guard(client: Client, message: Message):
    """
    Automatic guard checking incoming messages for unauthorized links, mass spam,
    and AI-detected crypto/fake-job/phishing scams or toxic raid floods.
    Runs with high priority (group=-1) before AFK, chatbot, and reaction handlers.
    """
    if not message.from_user and not getattr(message, "sender_chat", None):
        return

    if not getattr(message, "chat", None):
        return
    chat_id = message.chat.id
    user_id = message.from_user.id if message.from_user else 0
    raw_text = (message.text if isinstance(getattr(message, "text", None), str) else "") or (
        message.caption if isinstance(getattr(message, "caption", None), str) else ""
    )
    # W4-3r: Never delete/mute/stop a crisis message at group=1 before the chatbot listener delivers 14416
    if raw_text:
        from nexichat.ai.safety_guards import detect_self_harm_crisis
        if detect_self_harm_crisis(raw_text):
            return

    link_enabled = await is_antilink_enabled(chat_id)
    spam_enabled = await is_antispam_enabled(chat_id)
    scam_enabled = await is_antiscam_enabled(chat_id)

    contains_link = _contains_link(message, raw_text) if (link_enabled or spam_enabled) else False
    has_link = link_enabled and contains_link
    has_via_bot = spam_enabled and getattr(getattr(message, "via_bot", None), "is_bot", None) is True and contains_link
    has_spam = spam_enabled and (_count_mentions(message, raw_text) >= 5 or has_via_bot)
    from nexichat.healing.security_evolution import (
        get_security_evolution_stats,
        is_known_learned_threat,
        learn_security_threat,
    )
    scam_verdict = (
        analyze_scam_or_raid(raw_text, chat_id=chat_id, user_id=user_id)
        if scam_enabled
        else {"flagged": False}
    )
    if scam_enabled and not scam_verdict.get("flagged") and is_known_learned_threat(raw_text):
        scam_verdict = {"flagged": True, "label": "Auto-Learned Scam Domain", "kind": "phishing"}
    has_scam = bool(scam_verdict.get("flagged"))

    # Fast return without expensive get_chat_member RPC if message is completely clean
    if not has_link and not has_spam and not has_scam:
        return

    # Don't restrict group admins
    if await is_admin_or_sudo(client, message):
        return

    mention_str = (
        message.from_user.mention
        if message.from_user
        else escape_md(getattr(getattr(message, "sender_chat", None), "title", None) or "User")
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
                track_task(_delete_later(warn, 8), name="sec_del_antiscam")
        except Exception as e:
            logger.debug(f"AI Anti-Scam warn notice: {e}")
        await _stop_prop(message)
        return

    # 2. Anti-Link Filter
    if has_link:
        try:
            await asyncio.wait_for(message.delete(), timeout=8.0)
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! is group me unauthorized links allowed nhi hain",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5), name="sec_del_antilink")
        except Exception as e:
            logger.debug(f"Anti-link action notice: {e}")
        # T1-16: Always stop propagation for flagged messages even when delete fails
        await _stop_prop(message)
        return

    # 3. Anti-Spam Filter (mass mentions >= 5)
    if has_spam:
        try:
            await asyncio.wait_for(message.delete(), timeout=8.0)
            warn = await safe_send_message(
                client,
                chat_id,
                f"⚠️ {mention_str}! mass spamming allowed nhi hai",
                silent_errors=True,
            )
            if warn:
                track_task(_delete_later(warn, 5), name="sec_del_antispam")
        except Exception as e:
            logger.debug(f"Anti-spam action notice: {e}")
        # T1-16: Always stop propagation for flagged messages even when delete fails
        await _stop_prop(message)
        return


def get_security_evolve_keyboard() -> InlineKeyboardMarkup:
    from nexichat.healing.security_evolution import is_security_auto_evolve_enabled
    auto_lbl = "🟢 SEC AUTO: ON" if is_security_auto_evolve_enabled() else "🔴 SEC AUTO: OFF"
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(auto_lbl, callback_data="sentinel_secevo_auto"),
                InlineKeyboardButton("🩺 Self-Heal Shield", callback_data="sentinel_secevo_heal"),
            ],
            [
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_secevo_refresh"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ],
        ]
    )


async def execute_security_evolve_action(action: str) -> tuple:
    from nexichat.healing.security_evolution import (
        is_security_auto_evolve_enabled,
        run_security_autonomous_self_heal,
        set_security_auto_evolve_enabled,
    )
    if action == "sentinel_secevo_auto":
        new_val = set_security_auto_evolve_enabled(not is_security_auto_evolve_enabled())
        lbl = "ON" if new_val else "OFF"
        return (f"Security AUTO Self-Evolution switched {lbl}!", f"Security AUTO: {lbl}")
    if action == "sentinel_secevo_heal":
        res = await asyncio.wait_for(asyncio.to_thread(run_security_autonomous_self_heal), timeout=15.0)
        return (
            f"Security Self-Heal done (pruned={res.get('pruned_signatures', 0)}, threshold={res.get('strike_threshold', 3)}).",
            "Shield Self-Healed! 🩺",
        )
    return ("", "Security Evolution refreshed! 🔄")


@nexichat.on_message(filters.command(["secevolve", "secauto", "secheal"]))
async def security_evolve_command(client: Client, message: Message):
    """Owner/Sudo Autonomous Security Self-Evolution dashboard."""
    from nexichat.healing.security_evolution import format_security_evolve_report, set_security_auto_evolve_enabled

    uid = message.from_user.id if message.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_reply_text(message, "❌ **Only Owner/Sudoers can open /secevolve.**")
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("on", "auto", "enable"):
            set_security_auto_evolve_enabled(True)
            notice = "Security AUTO Self-Evolution enabled!"
        elif sub in ("off", "disable", "manual"):
            set_security_auto_evolve_enabled(False)
            notice = "Security AUTO Self-Evolution paused."
        elif sub == "heal":
            notice, _ = await execute_security_evolve_action("sentinel_secevo_heal")
    markup = None if is_userbot_me(await safe_get_me(client)) else get_security_evolve_keyboard()
    await safe_reply_text(message, format_security_evolve_report(notice=notice), reply_markup=markup)


@nexichat.on_callback_query(filters.regex(r"^sentinel_secevo_"))
async def security_evolve_callback_handler(client: Client, query: CallbackQuery):
    from nexichat.healing.security_evolution import format_security_evolve_report

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    uid = query.from_user.id if query.from_user else 0
    if not uid or ((int(OWNER_ID or 0) <= 0 or uid != int(OWNER_ID)) and uid not in SUDOERS):
        return await safe_answer_callback(query, "Owner/Sudoers only!", show_alert=True)
    notice, toast = await execute_security_evolve_action(query.data)
    await safe_answer_callback(query, toast, show_alert=False)
    await safe_edit_text(
        query.message,
        format_security_evolve_report(notice=notice),
        reply_markup=get_security_evolve_keyboard(),
        fallback_message=query.message,
    )
