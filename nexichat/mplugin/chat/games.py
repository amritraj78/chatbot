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
  Ye file Cloned Bots ke liye Games & Fun Commands (/truth, /dare, /flirt, /roast,
  /toss, /roll, /quote) provide karti hai.
================================================================================
"""

import random
import asyncio
import logging
from datetime import datetime, timezone, timedelta

_IST = timezone(timedelta(hours=5, minutes=30))

def _dice_max(emoji: str) -> int:
    if emoji == "🎰":
        return 64
    if emoji in ("🏀", "⚽"):
        return 5
    return 6
from pyrogram import Client, filters
from pyrogram.enums import ChatAction
from pyrogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, CallbackQuery
from nexichat.utils.tg_compat import (
    safe_answer_callback,
    escape_md,
    is_group_chat,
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

TRUTHS = [
    "Aapka sabse bada secret kya hai jo aapne aaj tak kisi ko nahi bataya? 🤫",
    "Agar aapko kisi ek person ke sath poori zindagi bitani ho, toh wo kaun hoga? 💖",
    "Aapne life me sabse badi galti kya ki hai jiska aapko aaj bhi afsos hai? 🥺",
    "Aapka sabse ajeeb sapna (weirdest dream) kya raha hai? 🙈",
    "Kya aapne kabhi kisi par crush kiya hai jise aap bata nahi paye? Kaun tha wo? 🥰",
    "Agar aapko invisible hone ki power mil jaye, toh aap sabse pehle kya karoge? 👻",
    "Aapne aakhiri baar jhooth kab aur kyu bola tha? 🤥",
    "Aapke phone me sabse embarrassing photo kaun si hai? 📸",
]

DARES = [
    "Group me kisi bhi ek member ko tag karke bolo: 'Main tumhare bina nahi jee sakta!' 🙈",
    "Apne status par likho: 'I am getting married tomorrow!' aur 5 minute baad delete karna! 🤣",
    "Group ke owner ko ek sweet shayari likhkar bhejo! 🌺",
    "Apne favourite gaane ki 4 pyari lines group me likh kar bhejo! 🎶",
    "Apni gallery ki 5th photo bina dekhe group me share karo! 📸",
    "Group me kisi ko propose karo pure filmi style me! 💍",
    "Agli 3 baatein sirf shuddh Hindi me bolna hoga! 📜",
]

FLIRTS = [
    "Aapki smile itni pyari hai na, ki Google bhi fail ho jaye aap jaisa dhoondhne me! 🥰🌸",
    "Kya aapka naam Wi-Fi hai? Kyunki jaise hi aap paas aate ho, connection strong ho jata hai! 📶💖",
    "Aapko dekh kar lagta hai ki khuda ne badi fursat me banaya hai aapko! ✨🙈",
    "Doctors kehte hain dil 1 minute me 72 baar dhadakta hai, par mera dil aapko dekh kar double speed me chalta hai! 💓",
    "Aapke aage toh chaand bhi feeka lagta hai ji! 🌙💖",
]

ROASTS = [
    "Aapka dimaag itna fresh hai ji, kyunki aapne lagta hai use hi nahi kiya kabhi! 😂",
    "Agar overthinking ek sport hota, toh aapko Olympic me Gold Medal mil chuka hota! 🥇🤣",
    "Aapki baatein sunke lagta hai ki Google ko bhi ek baar refresh karne ki zaroorat pad jayegi! 🤐",
    "Aap single nahi ho ji, aap toh reserved ho... aane wale saalon ke shock ke liye! 🙈😂",
    "Aap itne unique ho na, ki aap jaisa doosra mil jaye toh duniya handle nahi kar payegi! 😜",
]

QUOTES = [
    '🌟 __"Koshish karne walon ki kabhi haar nahi hoti!"__ - Harivansh Rai Bachchan',
    '✨ __"Zindagi lambi nahi, badi honi chahiye babumoshai!"__ - Anand',
    '🚀 __"Sapne wo nahi jo hum sote huye dekhte hain, sapne wo hain jo humein sone nahi dete!"__ - Dr. A.P.J. Abdul Kalam',
    '🌸 __"Har din ek naya mauka hai apni kahani ko behtar banane ka!"__',
]



def _game_replay_kb(kind: str) -> InlineKeyboardMarkup:
    labels = {
        "truth": "🔁 Next Truth",
        "dare": "🔁 Next Dare",
        "flirt": "💘 Next Flirt",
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
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    truth = pick_evolved_game_prompt(message.chat.id, "truth", TRUTHS)
    await safe_reply_text(
        message,
        f"🤫 **ᴛʀᴜᴛʜ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **sᴀᴡᴀʟ:** {truth}\n\n"
        f"🌸 __sach sach batana padega no cheating__",
        reply_markup=await _safe_game_kb(client, "truth"),
    )


@Client.on_message(filters.command(["dare"]))
async def dare_command(client: Client, message: Message):
    """Get a random dare challenge."""
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    dare = pick_evolved_game_prompt(message.chat.id, "dare", DARES)
    await safe_reply_text(
        message,
        f"🎯 **ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **ᴄʜᴀʟʟᴇɴɢᴇ:** {dare}\n\n"
        f"🔥 __Darr ke bhaagna mana hai! Himmat hai toh pura karo!__",
        reply_markup=await _safe_game_kb(client, "dare"),
    )


@Client.on_message(filters.command(["flirt"]))
async def flirt_command(client: Client, message: Message):
    """Get a sweet flirt line."""
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    flirt = pick_evolved_game_prompt(message.chat.id, "flirt", FLIRTS)
    await safe_reply_text(
        message,
        f"💖 **sᴡᴇᴇᴛ ғʟɪʀᴛ**\n\n"
        f"{flirt}\n\n"
        f"🌸 __hehe sharmana mat batao kaisa laga__",
        reply_markup=await _safe_game_kb(client, "flirt"),
    )


@Client.on_message(filters.command(["roast"]))
async def roast_command(client: Client, message: Message):
    """Get a playful, friendly roast."""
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
    roast = pick_evolved_game_prompt(message.chat.id, "roast", ROASTS)
    await safe_reply_text(
        message,
        f"🔥 **ғʀɪᴇɴᴅʟʏ ʀᴏᴀsᴛ**\n\n"
        f"arey {target} 😂\n"
        f"{roast}\n\n"
        f"✨ __dil par mat lena sirf mazaak tha__ 😜",
        reply_markup=await _safe_game_kb(client, "roast"),
    )


@Client.on_message(filters.command(["toss", "coin"]))
async def toss_command(client: Client, message: Message):
    """Flip a coin (Heads or Tails)."""
    if await _is_userbot_stranger_blocked(client, message):
        return
    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass
    msg = await safe_reply_text(message, "🪙 **sɪᴋᴋᴀ ʜᴀᴡᴀ ᴍᴇɪɴ ʜᴀɪ...** 🌪️")
    await asyncio.sleep(0.8)
    outcome = random.choice(["HEADS (चित)", "TAILS (पट)"])
    if msg:
        await safe_edit_text(msg, f"🪙 **Toss Result:** `{outcome}`! 🎉", reply_markup=await _safe_game_kb(client, "toss"))
    else:
        await safe_reply_text(message, f"🪙 **Toss Result:** `{outcome}`! 🎉", reply_markup=await _safe_game_kb(client, "toss"))


@Client.on_message((filters.command(["roll", "dice", "dart", "basket", "football", "slot", "bowling"], prefixes=["/", "!", "."]) | filters.dice) & ~filters.bot)
async def interactive_dice_match(client: Client, message: Message):
    """
    Interactive Dice & Sports Minigame for Clone Bots:
    - Supports /dice, /roll, /dart, /basket, /football, /slot, /bowling
    - Supports direct Telegram animated emoji (🎲, 🎯, 🏀, ⚽, 🎰, 🎳)
    - Bot rolls back and plays against the user!
    """
    if not message.from_user:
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

    try:
        user_val = message.dice.value if message.dice else None

        max_val = _dice_max(emoji)
        if user_val is None:
            user_dice_msg = await message.reply_dice(emoji=emoji)
            await asyncio.sleep(2.0)
            user_val = user_dice_msg.dice.value if (user_dice_msg and user_dice_msg.dice) else random.randint(1, max_val)

        await asyncio.sleep(0.8)
        status = await safe_reply_text(message, f"🌸 **Meri baari! Dekhte hain mera kya aata hai...** {emoji}✨")
        await asyncio.sleep(1.0)

        bot_dice_msg = await client.send_dice(chat_id, emoji=emoji)
        await asyncio.sleep(2.2)
        bot_val = bot_dice_msg.dice.value if (bot_dice_msg and bot_dice_msg.dice) else random.randint(1, _dice_max(emoji))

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
        max_val = _dice_max(emoji)
        u_score = random.randint(1, max_val)
        b_score = random.randint(1, max_val)
        outcome = "Aap jeet gaye! 🎉" if u_score > b_score else ("Main jeet gayi! 🙈" if b_score > u_score else "Tie ho gaya! 🤝")
        await safe_reply_text(
            message,
            f"🎲 **Dice Rolled!**\n\n"
            f"• **Aapka :** `{u_score}`\n"
            f"• **Mera :** `{b_score}`\n\n"
            f"{outcome} ✨",
        )


@Client.on_message(filters.command(["quote", "motivation"]))
async def quote_command(client: Client, message: Message):
    """Get an inspirational quote."""
    if await _is_userbot_stranger_blocked(client, message):
        return
    quote = pick_evolved_game_prompt(message.chat.id, "quote", QUOTES)
    await safe_reply_text(
        message,
        f"🌟 **ᴅᴀɪʟʏ ᴍᴏᴛɪᴠᴀᴛɪᴏɴ**\n\n"
        f"{quote}",
        reply_markup=await _safe_game_kb(client, "quote"),
    )


@Client.on_message(filters.command(["couples", "couple"]))
async def couple_command(client: Client, message: Message):
    """Find the couple of the day in group chats (seeded by today's date)."""
    bot_me = await safe_get_me(client)
    if bot_me and is_userbot_me(bot_me):
        from nexichat import SUDOERS
        from config import OWNER_ID
        uid = message.from_user.id if message.from_user else 0
        if not (uid and (uid == bot_me.id or uid == int(OWNER_ID) or uid in SUDOERS)):
            return
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    try:
        await asyncio.wait_for(client.send_chat_action(message.chat.id, ChatAction.TYPING), timeout=4.0)
    except Exception:
        pass

    today_str = datetime.now(_IST).strftime("%Y-%m-%d")
    chat_id = message.chat.id

    from nexichat.utils.tg_compat import _COUPLE_DAILY_CACHE, get_or_build_daily_couple_text
    was_cached = (chat_id, today_str) in _COUPLE_DAILY_CACHE
    status = None
    if not was_cached:
        status = await safe_reply_text(message, "🔮 **ᴅʜᴏᴏɴᴅʜ ʀᴀʜɪ ʜᴏᴏɴ ᴀᴀᴊ ᴋɪ ᴊᴏᴅɪ...** ✨")

    text = await get_or_build_daily_couple_text(client, chat_id, today_str)
    if not text:
        msg = "🌸 Group mein couple banane ke liye kam se kam 2 active members hone chahiye ji! 🥰"
        if status:
            return await safe_edit_text(status, msg, fallback_message=message)
        return await safe_reply_text(message, msg)

    if status:
        await asyncio.sleep(0.5)
        await safe_edit_text(status, text, fallback_message=message)
    else:
        await safe_reply_text(message, text)


@Client.on_message(filters.command(["propose", "proposal"]))
async def propose_command(client: Client, message: Message):
    """Propose to a user in group with Accept/Reject inline buttons."""
    if await _is_userbot_stranger_blocked(client, message):
        return
    if not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    proposer = message.from_user
    if not proposer:
        return

    target = None
    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
    elif len(message.command) > 1:
        from nexichat.utils.tg_compat import safe_get_user_cached
        target = await safe_get_user_cached(client, message.command[1])

    if not target:
        return await safe_reply_text(
            message,
            "💍 **Usage:** Reply to someone's message with `/propose` or `/propose @username`\n\n"
            "**Example:** `/propose @username`",
        )

    if target.id == proposer.id:
        return await safe_reply_text(message, "Arey khud ko propose kaise karoge ji? Kisi aur ko propose karo na! 🙈😂")

    bot_me = await safe_get_me(client)
    bot_id = getattr(bot_me, "id", 0)
    is_ub = is_userbot_me(bot_me)

    if target.is_bot or (is_ub and bot_id and target.id == bot_id):
        if bot_id and target.id == bot_id:
            return await safe_reply_text(
                message,
                f"Aww {proposer.mention}! 🙈 Main toh bohot sharma gayi! "
                "Par main toh sabki pyari dost Anshika hoon ji! Chalo hum hamesha ke liye best friends ban jaate hain! 💖✨",
            )
        return await safe_reply_text(message, "Bot ko propose mat karo ji, wo reply nahi karega! 🤖😂")

    proposals = [
        "Dil se chaha hai aapko jaan se zyada, will you be mine forever? 💕💍",
        "Aapki ek smile pe dil fida ho gaya! Kya aap meri life partner banoge? 🌹✨",
        "Meri har khushi aapke sath judi hai, will you hold my hand through life? 💖",
    ]
    chosen_line = random.choice(proposals)

    buttons = None if is_ub else InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💍 Accept", callback_data=f"prop_acc_{proposer.id}_{target.id}"),
            InlineKeyboardButton("💔 Reject", callback_data=f"prop_rej_{proposer.id}_{target.id}"),
        ]
    ])

    footer_prompt = (
        f"🌸 __Anshika: Awww kitna romantic moment hai! {escape_md(target.first_name or 'Friend')}, apna jawaab reply mein do!__"
        if is_ub
        else f"🌸 __Anshika: Awww kitna romantic moment hai! {escape_md(target.first_name or 'Friend')}, jaldi reply do na!__ 🥰"
    )

    text = (
        f"💍 **ʟᴏᴠᴇ ᴘʀᴏᴘᴏsᴀʟ**\n\n"
        f"• **ғʀᴏᴍ:** {proposer.mention}\n"
        f"• **ᴛᴏ:** {target.mention}\n\n"
        f"💬 __\"{escape_md(proposer.first_name or 'Dost')} says: {chosen_line}\"__\n\n"
        f"{footer_prompt}"
    )
    await safe_reply_text(message, text, reply_markup=buttons)


@Client.on_callback_query(filters.regex(r"^prop_(acc|rej)_(\d+)_(\d+)$"))
async def propose_callback_handler(client: Client, query: CallbackQuery):
    """Handle accept/reject button clicks for proposals."""
    data_parts = query.data.split("_")
    action = data_parts[1]
    proposer_id = int(data_parts[2])
    target_id = int(data_parts[3])

    if not query.message:
        return await safe_answer_callback(query, "Message expired or unavailable.", show_alert=True)

    user_id = query.from_user.id if query.from_user else 0
    if user_id != target_id:
        return await safe_answer_callback(query, "❌ Arey ye proposal aapke liye nahi hai ji! Beech mein mat aao! 🙈", show_alert=True)

    from nexichat.utils.tg_compat import safe_get_user_cached
    proposer = await safe_get_user_cached(client, proposer_id)
    proposer_mention = (
        getattr(proposer, "mention", None)
        or getattr(proposer, "first_name", None)
        or f"[User](tg://user?id={proposer_id})"
    ) if proposer else f"[User](tg://user?id={proposer_id})"
    target_mention = (
        getattr(query.from_user, "mention", None)
        or getattr(query.from_user, "first_name", None)
        or f"[User](tg://user?id={target_id})"
    ) if query.from_user else f"[User](tg://user?id={target_id})"

    if action == "acc":
        text = (
            f"🎉 **ᴘʀᴏᴘᴏsᴀʟ ᴀᴄᴄᴇᴘᴛᴇᴅ!**\n\n"
            f"• **ʜᴀᴘᴘʏ ᴄᴏᴜᴘʟᴇ:** {proposer_mention} 💕 💍 💕 {target_mention}\n\n"
            f"🥳 **SHE/HE SAID YES!**\n"
            f"{target_mention} ne {proposer_mention} ka proposal ACCEPT kar liya hai!\n\n"
            f"🌸 __Anshika: Mubarak ho dono ko! Ekdum Rab ne bana di jodi! Dher saara pyaar aur duayein!__ 🌹✨"
        )
    else:
        text = (
            f"💔 **ᴘʀᴏᴘᴏsᴀʟ ʀᴇᴊᴇᴄᴛᴇᴅ**\n\n"
            f"• **ᴜɴғᴏʀᴛᴜɴᴀᴛᴇʟʏ:** {target_mention} ne {proposer_mention} ka proposal REJECT kar diya... 🥺\n\n"
            f"🥀 __Anshika: Ouch! Dil ke armaan aansuon me beh gaye... Koi baat nahi {proposer_mention}, aap bohot achhe ho! Himmat rakho!__ 🌸"
        )
    try:
        await safe_answer_callback(query, "🎉 Proposal accepted!" if action == "acc" else "💔 Proposal rejected...")
    except Exception:
        pass

    await safe_edit_text(query.message, text)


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
    from nexichat.utils.tg_compat import is_userbot_me

    from config import OWNER_ID
    from nexichat import SUDOERS

    bot_me = await safe_get_me(client)
    is_ub = is_userbot_me(bot_me)
    uid = message.from_user.id if getattr(message, "from_user", None) else 0
    is_priv = bool(uid and (uid == int(OWNER_ID) or uid in SUDOERS))
    if is_ub and not is_priv:
        from nexichat.mplugin.helpers import is_owner
        if not (bot_me and (uid == bot_me.id or await is_owner(bot_me.id, uid))):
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
    from nexichat.utils.tg_compat import safe_answer_callback

    if not query.message:
        return await safe_answer_callback(query, "Message expired.", show_alert=True)
    parts = (getattr(query, "data", None) or "").split("_")
    kind = parts[2] if len(parts) >= 3 else "truth"
    chat_id = query.message.chat.id if query.message.chat else 0
    if kind == "truth":
        val = pick_evolved_game_prompt(chat_id, "truth", TRUTHS)
        txt = f"🤫 **ᴛʀᴜᴛʜ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n• **sᴀᴡᴀʟ:** {val}\n\n🌸 __sach sach batana padega no cheating__"
    elif kind == "dare":
        val = pick_evolved_game_prompt(chat_id, "dare", DARES)
        txt = f"🎯 **ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n• **ᴄʜᴀʟʟᴇɴɢᴇ:** {val}\n\n🔥 __Darr ke bhaagna mana hai! Himmat hai toh pura karo!__"
    elif kind == "flirt":
        val = pick_evolved_game_prompt(chat_id, "flirt", FLIRTS)
        txt = f"💖 **sᴡᴇᴇᴛ ғʟɪʀᴛ**\n\n{val}\n\n🌸 __hehe sharmana mat batao kaisa laga__"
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
