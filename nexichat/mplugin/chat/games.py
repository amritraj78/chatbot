from typing import Any
# ---------------------------------------------------------------------------------
#  VIP REACTION & AI CHATBOT (Cloned Bot Plugin)
#  Copyright (c) 2026 Amrit Raj (@Villanns). All Rights Reserved.
#  Support Group : https://t.me/amrit_feel
#  Updates Channel: https://t.me/privatethink
#  Licensed under Proprietary Terms. Unauthorized copying is strictly prohibited.
# ---------------------------------------------------------------------------------
"""
================================================================================
  FILE EXPLANATION & HINTS (Cloned Plugin Games)
================================================================================
Is file ka kya kaam hai?
  Ye file Cloned Bots ke liye Games & Fun Commands (/truth, /dare, /roast,
  /toss, /roll, /quote) provide karti hai.
================================================================================
"""

import random
import asyncio
import logging


def _dice_max(emoji: str) -> int:
    if emoji == "🎰":
        return 64
    if emoji in ("🏀", "⚽"):
        return 5
    return 6
from pyrogram import Client, filters
from pyrogram.enums import ChatAction
from pyrogram.types import CallbackQuery, Message, InlineKeyboardMarkup, InlineKeyboardButton
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    escape_md,
    is_userbot_me,
    safe_edit_text,
    safe_get_me,
    safe_reply_text,
)

logger = logging.getLogger(__name__)
from nexichat.ai.games_evolution import (
    check_game_cooldown,
    format_games_evolve_report,
    get_player_rivalry_line,
    is_games_auto_evolve_enabled,
    pick_evolved_game_prompt,
    record_game_match_outcome,
    run_games_self_heal,
    set_games_auto_evolve,
)

from nexichat.utils.game_prompts import DARES, QUOTES, ROASTS, TRUTHS



def _game_replay_kb(kind: str) -> InlineKeyboardMarkup:
    labels = {
        "truth": "🔁 Next Truth",
        "dare": "🔁 Next Dare",
        "roast": "🔥 Next Roast",
        "toss": "🪙 Flip Again",
        "quote": "✨ Next Quote",
    }
    lbl = labels.get(kind, "🔁 Play Again")
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(lbl, callback_data=f"game_replay_{kind}"),
                InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE"),
            ]
        ]
    )


async def _is_userbot_stranger_blocked(client: Client, message: Message) -> bool:
    bot_me = await safe_get_me(client)
    if not (bot_me and is_userbot_me(bot_me)):
        return False
    from nexichat import SUDOERS
    from config import OWNER_ID
    uid = message.from_user.id if getattr(message, "from_user", None) else 0
    return not (uid and (uid == bot_me.id or uid == int(OWNER_ID) or uid in SUDOERS))



def _game_bot_id(client: Any) -> int:
    _mid = getattr(getattr(client, "me", None), "id", None)
    return _mid if isinstance(_mid, int) and not isinstance(_mid, bool) else 0


def _register_game_opener(client: Any, message: Any, sent: Any) -> None:
    try:
        uid = getattr(getattr(message, "from_user", None), "id", None)
        cid = getattr(getattr(message, "chat", None), "id", None)
        mid = getattr(sent, "id", None) or getattr(sent, "message_id", None)
        if uid and cid and mid:
            from nexichat.mplugin.system.callback import register_panel_opener
            register_panel_opener(cid, mid, uid, bot_id=_game_bot_id(client))
    except Exception:
        pass


async def _safe_game_kb(client: Client, kind: str):
    from nexichat.utils.tg_compat import is_userbot_me, safe_get_me
    try:
        if is_userbot_me(await safe_get_me(client)):
            return None
    except Exception:
        pass
    return _game_replay_kb(kind)

@Client.on_message(filters.command(["truth"]))
async def truth_command(client: Client, message: Message):
    """Get a random truth question."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    _uid = getattr(getattr(message, "from_user", None), "id", None)
    if _uid and not check_game_cooldown(message.chat.id, _uid):
        return
    truth = pick_evolved_game_prompt(message.chat.id, "truth", TRUTHS)
    sent = await safe_reply_text(
        message,
        f"🤫 **ᴛʀᴜᴛʜ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **sᴀᴡᴀʟ:** {truth}\n\n"
        f"🌸 __sach sach batana padega no cheating__",
        reply_markup=await _safe_game_kb(client, "truth"),
    )
    _register_game_opener(client, message, sent)


@Client.on_message(filters.command(["dare"]))
async def dare_command(client: Client, message: Message):
    """Get a random dare challenge."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    _uid = getattr(getattr(message, "from_user", None), "id", None)
    if _uid and not check_game_cooldown(message.chat.id, _uid):
        return
    dare = pick_evolved_game_prompt(message.chat.id, "dare", DARES)
    sent = await safe_reply_text(
        message,
        f"🎯 **ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **ᴄʜᴀʟʟᴇɴɢᴇ:** {dare}\n\n"
        f"🔥 __Darr ke bhaagna mana hai! Himmat hai toh pura karo!__",
        reply_markup=await _safe_game_kb(client, "dare"),
    )
    _register_game_opener(client, message, sent)


@Client.on_message(filters.command(["roast"]))
async def roast_command(client: Client, message: Message):
    """Get a playful, friendly roast."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    raw_target = (
        (message.reply_to_message.from_user.first_name or "Dost")
        if (message.reply_to_message and message.reply_to_message.from_user)
        else ((message.from_user.first_name or "Dost") if message.from_user else "Dost")
    )
    target = escape_md(raw_target)
    _uid = getattr(getattr(message, "from_user", None), "id", None)
    if _uid and not check_game_cooldown(message.chat.id, _uid):
        return
    roast = pick_evolved_game_prompt(message.chat.id, "roast", ROASTS)
    sent = await safe_reply_text(
        message,
        f"🔥 **ғʀɪᴇɴᴅʟʏ ʀᴏᴀsᴛ**\n\n"
        f"arey {target} 😂\n"
        f"{roast}\n\n"
        f"✨ __dil par mat lena sirf mazaak tha__ 😜",
        reply_markup=await _safe_game_kb(client, "roast"),
    )
    _register_game_opener(client, message, sent)


@Client.on_message(filters.command(["toss", "coin"]))
async def toss_command(client: Client, message: Message):
    """Flip a coin (Heads or Tails)."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    _uid = getattr(getattr(message, "from_user", None), "id", None)
    if _uid and not check_game_cooldown(message.chat.id, _uid):
        return
    outcome = random.choice(["HEADS (चित)", "TAILS (पट)"])
    sent = await safe_reply_text(message, f"🪙 **sɪᴋᴋᴀ ᴜᴄʜʜᴀʟ ɢᴀʏᴀ!** • **Toss Result:** `{outcome}`! 🎉", reply_markup=await _safe_game_kb(client, "toss"))
    _register_game_opener(client, message, sent)


@Client.on_message((filters.command(["roll", "dice", "dart", "basket", "football", "slot", "bowling"], prefixes=["/", "!", "."]) | filters.dice) & ~filters.bot)
async def interactive_dice_match(client: Client, message: Message):
    """
    Interactive Dice & Sports Minigame for Clone Bots:
    - Supports /dice, /roll, /dart, /basket, /football, /slot, /bowling
    - Supports direct Telegram animated emoji (🎲, 🎯, 🏀, ⚽, 🎰, 🎳)
    - Bot rolls back and plays against the user!
    """
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if not getattr(message, "from_user", None) or not getattr(message, "chat", None):
        return
    if str(getattr(message.chat, "type", "")).lower().endswith("channel"):
        return
    if isinstance(getattr(message.from_user, "is_bot", None), bool) and message.from_user.is_bot:
        return
    via_bot = getattr(message, "via_bot", None)
    if via_bot is not None and isinstance(getattr(via_bot, "id", None), int):
        return
    bot_me = await safe_get_me(client)
    if bot_me and message.from_user and message.from_user.id == bot_me.id:
        return
    if bot_me and is_userbot_me(bot_me):
        return

    chat_id = message.chat.id
    _uid = message.from_user.id if message.from_user else None
    if not check_game_cooldown(chat_id, _uid):
        return
    user_name = escape_md(message.from_user.first_name or "Dost")

    emoji = "🎲"
    if message.dice:
        emoji = message.dice.emoji or "🎲"
    elif message.command:
        cmd = message.command[0].lower()
        if "dart" in cmd:
            emoji = "🎯"
        elif "basket" in cmd:
            emoji = "🏀"
        elif "foot" in cmd:
            emoji = "⚽"
        elif "slot" in cmd:
            emoji = "🎰"
        elif "bowl" in cmd:
            emoji = "🎳"
        else:
            emoji = "🎲"

    bot_rolled = False
    try:
        user_val = message.dice.value if message.dice else None

        if user_val is None:
            user_dice_msg = await asyncio.wait_for(message.reply_dice(emoji=emoji), timeout=10.0)
            await asyncio.sleep(0.05)
            user_val = user_dice_msg.dice.value if (user_dice_msg and getattr(user_dice_msg, "dice", None) and getattr(user_dice_msg.dice, "value", None) is not None) else None
            if user_val is None:
                return await safe_reply_text(message, "⚠️ **Dice roll couldn't complete right now. Please try again!**")

        status = await safe_reply_text(message, f"🌸 **Meri baari! Dekhte hain mera kya aata hai...** {emoji}✨")

        bot_dice_msg = await asyncio.wait_for(client.send_dice(chat_id, emoji=emoji), timeout=10.0)
        bot_rolled = True
        await asyncio.sleep(0.05)
        bot_val = bot_dice_msg.dice.value if (bot_dice_msg and getattr(bot_dice_msg, "dice", None) and getattr(bot_dice_msg.dice, "value", None) is not None) else None
        if bot_val is None:
            return await safe_edit_text(status, "⚠️ **Dice roll couldn't complete right now. Please try again!**", fallback_message=message)

        if user_val > bot_val:
            record_game_match_outcome(_uid, user_name, "win")
            verdict = f"🎉 **Waah {user_name}! Aap jeet gaye!** 💖\nMera luck thoda kharab tha aaj, hehe! 🙈"
        elif bot_val > user_val:
            record_game_match_outcome(_uid, user_name, "loss")
            verdict = f"👑 **Yayyy! Main jeet gayi {user_name}!** 💃✨\nEk aur match khelein? Try again! 🌸"
        else:
            record_game_match_outcome(_uid, user_name, "tie")
            verdict = "🤝 **Arre waah! Hum dono ka tie ho gaya!** 🌟\nRab ne bana di jodi, score barabar! 🥰"
        _riv_line = get_player_rivalry_line(_uid)
        if _riv_line:
            verdict = f"{verdict}\n{_riv_line}"

        result_text = (
            f"🎲 **ᴍᴀᴛᴄʜ ʀᴇsᴜʟᴛ** {emoji}\n\n"
            f"• **{user_name}:** `{user_val}` {emoji}\n"
            f"• **Anshika:** `{bot_val}` {emoji}\n\n"
            f"{verdict}"
        )
        if status:
            await safe_edit_text(status, result_text, fallback_message=message)
        else:
            await safe_reply_text(message, result_text)
    except Exception as e:
        logger.debug(f"Dice match fallback: {e}")
        if bot_rolled:
            return
        await safe_reply_text(message, "⚠️ **Dice roll couldn't complete right now. Please try again!**")


@Client.on_message(filters.command(["quote", "motivation"]))
async def quote_command(client: Client, message: Message):
    """Get an inspirational quote."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    if await _is_userbot_stranger_blocked(client, message):
        return
    _uid = getattr(getattr(message, "from_user", None), "id", None)
    if _uid and not check_game_cooldown(message.chat.id, _uid):
        return
    quote = pick_evolved_game_prompt(message.chat.id, "quote", QUOTES)
    sent = await safe_reply_text(
        message,
        f"🌟 **ᴅᴀɪʟʏ ᴍᴏᴛɪᴠᴀᴛɪᴏɴ**\n\n"
        f"{quote}",
        reply_markup=await _safe_game_kb(client, "quote"),
    )
    _register_game_opener(client, message, sent)


def _clone_get_game_evolve_keyboard() -> InlineKeyboardMarkup:
    auto_on = is_games_auto_evolve_enabled()
    lbl = "⚙️ Games AUTO: ON (Switch OFF)" if auto_on else "⚙️ Games AUTO: OFF (Switch ON)"
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(lbl, callback_data="sentinel_gameevo_auto")],
            [
                InlineKeyboardButton("🩺 Self-Heal Games", callback_data="sentinel_gameevo_heal"),
                InlineKeyboardButton("🔄 Refresh", callback_data="sentinel_gameevo_refresh"),
            ],
            [InlineKeyboardButton("⦿ ᴄʟᴏsᴇ ⦿", callback_data="CLOSE")],
        ]
    )


@Client.on_message(filters.command(["gameevolve", "gameauto", "gamestats"]))
async def clone_game_evolve_command(client: Client, message: Message):
    """Live Games AUTO Self-Evolution, Anti-Repeat & Rivalry Leaderboard dashboard."""
    from nexichat.ai.chat_flow import maybe_handle_game_crisis
    if await maybe_handle_game_crisis(client, message):
        return
    from nexichat.utils.tg_compat import is_userbot_me

    from config import OWNER_ID
    from nexichat import SUDOERS

    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    uid = message.from_user.id if getattr(message, "from_user", None) else 0
    is_priv = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    if is_ub and not is_priv:
        from nexichat.mplugin.helpers import is_owner
        if not (bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid, kind="id"))):
            return
    notice = ""
    parts = (getattr(message, "text", None) or "").strip().split()
    if len(parts) >= 2:
        sub = parts[1].lower()
        if sub in ("auto", "on", "enable", "off", "disable", "manual", "heal", "prune") and not is_priv:
            return await safe_reply_text(message, "❌ **Only Owner/Sudoers can modify Games Auto-Evolution settings.**")
        if sub in ("auto", "on", "enable"):
            set_games_auto_evolve(True)
            notice = "Games AUTO Self-Evolution ON kar diya gaya."
        elif sub in ("off", "disable", "manual"):
            set_games_auto_evolve(False)
            notice = "Games AUTO Self-Evolution MANUAL (OFF) kar diya gaya."
        elif sub in ("heal", "prune"):
            res = run_games_self_heal()
            notice = f"Games Self-Heal done (cleared_cooldowns={res['cleared_cooldowns']})."
    markup = None if is_ub else _clone_get_game_evolve_keyboard()
    await safe_reply_text(message, format_games_evolve_report(notice=notice), reply_markup=markup)


@Client.on_callback_query(filters.regex(r"^sentinel_gameevo_"))
async def clone_game_evolve_callback(client: Client, query: CallbackQuery):
    from nexichat.ai.chat_flow import maybe_handle_game_callback_crisis
    if await maybe_handle_game_callback_crisis(client, query):
        return
    from config import OWNER_ID
    from nexichat import SUDOERS

    act = query.data
    uid = query.from_user.id if getattr(query, "from_user", None) else 0
    if act in ("sentinel_gameevo_auto", "sentinel_gameevo_heal"):
        if not (uid and (uid == int(OWNER_ID) or uid in SUDOERS)):
            return await safe_answer_callback(query, "❌ Host Owner/Sudoers only!", show_alert=True)
    notice = ""
    toast = "Games panel refreshed! 🔄"
    if act == "sentinel_gameevo_auto":
        st = set_games_auto_evolve(not is_games_auto_evolve_enabled())
        lbl = "AUTO (ON)" if st else "MANUAL (OFF)"
        notice = f"Games Mode switched to {lbl}."
        toast = f"Games Mode: {lbl} ⚙️"
    elif act == "sentinel_gameevo_heal":
        res = run_games_self_heal()
        notice = f"Games Self-Heal done (cleared={res['cleared_cooldowns']})."
        toast = "Games Self-Healed! 🩺"

    await safe_answer_callback(query, toast, show_alert=False)
    if query.message:
        await safe_edit_text(
            query.message,
            format_games_evolve_report(notice=notice),
            reply_markup=_clone_get_game_evolve_keyboard(),
            fallback_message=query.message,
        )


@Client.on_callback_query(filters.regex(r"^game_replay_"))
async def game_replay_callback_handler(client: Client, query):
    from nexichat.ai.chat_flow import maybe_handle_game_callback_crisis
    if await maybe_handle_game_callback_crisis(client, query):
        return
    from nexichat.utils.tg_compat import safe_answer_callback

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    parts = (getattr(query, "data", None) or "").split("_")
    kind = parts[2] if len(parts) >= 3 else "truth"
    chat_id = query.message.chat.id if query.message.chat else 0
    _clicker = getattr(getattr(query, "from_user", None), "id", 0) or 0
    _msg_id = getattr(query.message, "id", None) or getattr(query.message, "message_id", None) or 0
    _bid = _game_bot_id(client)
    # S2-12: Opener check on game replay panels in group chats
    _chat_type_str = str(getattr(getattr(query.message, "chat", None), "type", "") or "").lower()
    if "group" in _chat_type_str and _clicker:
        from config import OWNER_ID
        from nexichat import SUDOERS
        from nexichat.mplugin.system.callback import _lookup_panel_opener
        _opener = _lookup_panel_opener(_bid, chat_id, _msg_id)
        if not _opener:
            _rtm = getattr(query.message, "reply_to_message", None)
            _opener = getattr(getattr(_rtm, "from_user", None), "id", 0) or 0
        _is_priv = _clicker == int(OWNER_ID) or _clicker in (SUDOERS or ())
        if not _is_priv and _bid:
            from nexichat import BOT_CLONE_OWNERS, ID_CLONE_OWNERS
            _is_priv = _clicker in (BOT_CLONE_OWNERS.get(_bid), ID_CLONE_OWNERS.get(_bid))
        if _opener and _clicker != _opener and not _is_priv:
            return await safe_answer_callback(
                query, "⚠️ Only the player who started this game can replay it!", show_alert=True
            )
    # S2-12 / N2-33: Cooldown on game replay callbacks
    if _clicker and not check_game_cooldown(chat_id, _clicker):
        return await safe_answer_callback(query, "⏳ Slow down a bit before replaying!", show_alert=False)
    if kind == "truth":
        val = pick_evolved_game_prompt(chat_id, "truth", TRUTHS)
        txt = f"🤫 **ᴛʀᴜᴛʜ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n• **sᴀᴡᴀʟ:** {val}\n\n🌸 __sach sach batana padega no cheating__"
    elif kind == "dare":
        val = pick_evolved_game_prompt(chat_id, "dare", DARES)
        txt = f"🎯 **ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n• **ᴄʜᴀʟʟᴇɴɢᴇ:** {val}\n\n🔥 __Darr ke bhaagna mana hai! Himmat hai toh pura karo!__"
    elif kind == "roast":
        who = escape_md(query.from_user.first_name) if query.from_user else "Dost"
        val = pick_evolved_game_prompt(chat_id, "roast", ROASTS)
        txt = f"🔥 **ғʀɪᴇɴᴅʟʏ ʀᴏᴀsᴛ**\n\narey {who} 😂\n{val}\n\n✨ __dil par mat lena sirf mazaak tha__ 😜"
    elif kind == "toss":
        outcome = random.choice(["HEADS (चित)", "TAILS (पट)"])
        txt = f"🪙 **Toss Result:** `{outcome}`! 🎉"
    else:
        val = pick_evolved_game_prompt(chat_id, "quote", QUOTES)
        txt = f"🌟 **ᴅᴀɪʟʏ ᴍᴏᴛɪᴠᴀᴛɪᴏɴ**\n\n{val}"
    await safe_answer_callback(query, "New round! 🎲", show_alert=False)
    await safe_edit_text(query.message, txt, reply_markup=_game_replay_kb(kind), fallback_message=query.message)
