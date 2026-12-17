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
  Ye file group aur private chat ke liye Games & Fun Commands handle karti hai.
  
Isme kaun-kaun se commands hain?
  - /truth - Spicy aur sachai wale questions poochti hai.
  - /dare - Mazedaar challenges aur tasks deti hai.
  - /flirt - Sweet romantic flirts bolti hai.
  - /roast - Cute aur friendly roasts karti hai.
  - /toss - Sikka uchaal kar Heads/Tails batati hai.
  - /roll - Ludo dice roll karti hai (1 se 6).
  - /quote - Prernadayak (motivational) quotes share karti hai.
================================================================================
"""

import logging
import random
import asyncio
import hashlib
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
from nexichat import nexichat
from nexichat.core.tg_compat import escape_md, is_group_chat, safe_edit_text, safe_get_me, safe_get_user, safe_reply_text

logger = logging.getLogger(__name__)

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
    "Apni voice me ek gaana gaa kar group me voice note bhejo! 🎤",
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
    "🌟 __\"Koshish karne walon ki kabhi haar nahi hoti!\"__ - Harivansh Rai Bachchan",
    "✨ __\"Zindagi lambi nahi, badi honi chahiye babumoshai!\"__ - Anand",
    "🚀 __\"Sapne wo nahi jo hum sote huye dekhte hain, sapne wo hain jo humein sone nahi dete!\"__ - Dr. A.P.J. Abdul Kalam",
    "🌸 __\"Har din ek naya mauka hai apni kahani ko behtar banane ka!\"__",
]


@nexichat.on_message(filters.command(["truth"]))
async def truth_command(client: Client, message: Message):
    """Get a random truth question."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    truth = random.choice(TRUTHS)
    await safe_reply_text(
        message,
        f"🤫 **ᴛʀᴜᴛʜ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **sᴀᴡᴀʟ:** {truth}\n\n"
        f"🌸 __Sach sach batana padega haan ji! Jhooth nahi chalega!__ 🙈"
    )


@nexichat.on_message(filters.command(["dare"]))
async def dare_command(client: Client, message: Message):
    """Get a random dare challenge."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    dare = random.choice(DARES)
    await safe_reply_text(
        message,
        f"🎯 **ᴅᴀʀᴇ ᴄʜᴀʟʟᴇɴɢᴇ**\n\n"
        f"• **ᴄʜᴀʟʟᴇɴɢᴇ:** {dare}\n\n"
        f"🔥 __Darr ke bhaagna mana hai! Himmat hai toh pura karo!__"
    )


@nexichat.on_message(filters.command(["flirt"]))
async def flirt_command(client: Client, message: Message):
    """Get a sweet flirt line."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    flirt = random.choice(FLIRTS)
    await safe_reply_text(
        message,
        f"💖 **sᴡᴇᴇᴛ ғʟɪʀᴛ**\n\n"
        f"{flirt}\n\n"
        f"🌸 __Hehe sharmana mat haan ji!__ 🙈"
    )


@nexichat.on_message(filters.command(["roast"]))
async def roast_command(client: Client, message: Message):
    """Get a playful, friendly roast."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    raw_target = message.reply_to_message.from_user.first_name if (message.reply_to_message and message.reply_to_message.from_user) else (message.from_user.first_name if message.from_user else "Dost")
    target = escape_md(raw_target)
    roast = random.choice(ROASTS)
    await safe_reply_text(
        message,
        f"🔥 **ғʀɪᴇɴᴅʟʏ ʀᴏᴀsᴛ**\n\n"
        f"Arey {target}! 😂\n"
        f"{roast}\n\n"
        f"✨ __Dil par mat lena ji, sirf mazak tha!__ 😜"
    )


@nexichat.on_message(filters.command(["toss", "coin"]))
async def toss_command(client: Client, message: Message):
    """Flip a coin (Heads or Tails)."""
    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass
    msg = await safe_reply_text(message, "🪙 **sɪᴋᴋᴀ ʜᴀᴡᴀ ᴍᴇɪɴ ʜᴀɪ...** 🌪️")
    await asyncio.sleep(0.8)
    outcome = random.choice(["HEADS (चित)", "TAILS (पट)"])
    await safe_edit_text(msg, f"🪙 **Toss Result:** `{outcome}`! 🎉", fallback_message=message)


@nexichat.on_message((filters.command(["roll", "dice", "dart", "basket", "football", "slot", "bowling"], prefixes=["/", "!", "."]) | filters.dice) & ~filters.bot)
async def interactive_dice_match(client: Client, message: Message):
    """
    Interactive Dice & Sports Minigame:
    - Supports /dice, /roll, /dart, /basket, /football, /slot, /bowling
    - Supports direct Telegram animated emoji (🎲, 🎯, 🏀, ⚽, 🎰, 🎳)
    - Bot rolls back and plays against the user!
    """
    if message.from_user and isinstance(getattr(message.from_user, "is_bot", None), bool) and message.from_user.is_bot:
        return
    via_bot = getattr(message, "via_bot", None)
    if via_bot is not None and isinstance(getattr(via_bot, "id", None), int):
        return
    me = await safe_get_me(client)
    if me and message.from_user and message.from_user.id == me.id:
        return

    chat_id = message.chat.id
    user_name = escape_md(message.from_user.first_name) if (message.from_user and message.from_user.first_name) else "Dost"

    # Determine the emoji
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
        # If user sent a native dice, read their score
        user_val = message.dice.value if message.dice else None

        # If user used a text command, roll user's dice first
        max_val = _dice_max(emoji)
        if user_val is None:
            user_dice_msg = await message.reply_dice(emoji=emoji)
            await asyncio.sleep(2.0)
            user_val = user_dice_msg.dice.value if (user_dice_msg and user_dice_msg.dice) else random.randint(1, max_val)

        # Now Anshika (bot) rolls her own dice to compete with user!
        await asyncio.sleep(0.8)
        status = await safe_reply_text(message, f"🌸 **Meri baari! Dekhte hain mera kya aata hai...** {emoji}✨")
        await asyncio.sleep(1.0)

        bot_dice_msg = await client.send_dice(chat_id, emoji=emoji)
        bot_rolled = True
        await asyncio.sleep(2.2)
        bot_val = bot_dice_msg.dice.value if (bot_dice_msg and bot_dice_msg.dice) else random.randint(1, max_val)

        # Declare the result
        if user_val > bot_val:
            verdict = f"🎉 **Waah {user_name}! Aap jeet gaye!** 💖\nMera luck thoda kharab tha aaj, hehe! 🙈"
        elif bot_val > user_val:
            verdict = f"👑 **Yayyy! Main jeet gayi {user_name}!** 💃✨\nEk aur match khelein? Try again! 🌸"
        else:
            verdict = f"🤝 **Arre waah! Hum dono ka tie ho gaya!** 🌟\nRab ne bana di jodi, score barabar! 🥰"

        await safe_edit_text(
            status,
            f"🎲 **ᴍᴀᴛᴄʜ ʀᴇsᴜʟᴛ** {emoji}\n\n"
            f"• **{user_name}:** `{user_val}` {emoji}\n"
            f"• **Anshika:** `{bot_val}` {emoji}\n\n"
            f"{verdict}",
            fallback_message=message,
        )
    except Exception as e:
        logger.debug(f"Dice interactive match fallback: {e}")
        if not bot_rolled:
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


@nexichat.on_message(filters.command(["quote", "motivation"]))
async def quote_command(client: Client, message: Message):
    """Get an inspirational quote."""
    quote = random.choice(QUOTES)
    await safe_reply_text(
        message,
        f"🌟 **ᴅᴀɪʟʏ ᴍᴏᴛɪᴠᴀᴛɪᴏɴ**\n\n"
        f"{quote}"
    )


@nexichat.on_message(filters.command(["couples", "couple"]))
async def couple_command(client: Client, message: Message):
    """Find the couple of the day in group chats (seeded by today's date)."""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    try:
        await client.send_chat_action(message.chat.id, ChatAction.TYPING)
    except Exception:
        pass

    today_str = datetime.now(_IST).strftime("%Y-%m-%d")
    chat_id = message.chat.id

    members = []
    try:
        async for member in client.get_chat_members(chat_id, limit=60):
            if member.user and not member.user.is_bot and not member.user.is_deleted:
                members.append(member.user)
    except Exception:
        pass

    if len(members) < 2:
        return await safe_reply_text(message, "🌸 Group mein couple banane ke liye kam se kam 2 active members hone chahiye ji! 🥰")

    # Deterministic seed using date and chat_id so couple of the day stays fixed today!
    seed_val = int(hashlib.md5(f"{chat_id}_{today_str}".encode()).hexdigest(), 16)
    rng = random.Random(seed_val)
    selected = rng.sample(members, 2)
    user1, user2 = selected[0], selected[1]
    compat = rng.randint(75, 99)

    verdicts = [
        "Rab ne bana di jodi! 💍✨ Nazar na lage kisi ki!",
        "Ekdum Perfect Match! Jaldi shaadi ka card bhej dena! 🥰💒",
        "In dono ka connection ekdum 5G speed me hai! 📶💖",
        "Dono ek doosre ke liye hi bane hain! Aise hi khush raho! 🌺🌹",
        "Kamaal ki understanding hai dono ke beech! 🌟💕",
    ]
    verdict = rng.choice(verdicts)

    status = await safe_reply_text(message, "🔮 **ᴅʜᴏᴏɴᴅʜ ʀᴀʜɪ ʜᴏᴏɴ ᴀᴀᴊ ᴋɪ ᴊᴏᴅɪ...** ✨")
    await asyncio.sleep(0.8)

    text = (
        f"💍 **ᴄᴏᴜᴘʟᴇ ᴏғ ᴛʜᴇ ᴅᴀʏ**\n\n"
        f"• **ᴅᴀᴛᴇ:** `{today_str}`\n"
        f"• **ʟᴜᴄᴋʏ ᴄᴏᴜᴘʟᴇ:** {user1.mention} 💕 + {user2.mention} 💕\n"
        f"• **ᴄᴏᴍᴘᴀᴛɪʙɪʟɪᴛʏ:** **{compat}%** 🔥\n"
        f"• **ᴀɴsʜɪᴋᴀ's ᴠᴇʀᴅɪᴄᴛ:** __{verdict}__"
    )
    await safe_edit_text(status, text, fallback_message=message)


@nexichat.on_message(filters.command(["propose", "proposal"]))
async def propose_command(client: Client, message: Message):
    """Propose to a user in group with Accept/Reject inline buttons."""
    if not message.chat or not is_group_chat(message.chat):
        return await safe_reply_text(message, "❌ **Ye command sirf groups mein kaam karta hai ji!** 🌸")

    proposer = message.from_user
    if not proposer:
        return

    target = None
    if message.reply_to_message and message.reply_to_message.from_user:
        target = message.reply_to_message.from_user
    elif len(message.command) > 1:
        target_username = message.command[1].replace("@", "")
        target = await safe_get_user(client, target_username)

    if not target:
        return await safe_reply_text(
            message,
            "💍 **Usage:** Reply to someone's message with `/propose` or `/propose @username`\n\n"
            "**Example:** `/propose @username`"
        )

    if target.id == proposer.id:
        return await safe_reply_text(message, "Arey khud ko propose kaise karoge ji? Kisi aur ko propose karo na! 🙈😂")

    if getattr(target, "is_bot", False):
        bot_me = await safe_get_me(client)
        bot_id = getattr(bot_me, "id", None)
        if bot_id and target.id == bot_id:
            return await safe_reply_text(
                message,
                f"Aww {proposer.mention}! 🙈 Main toh bohot sharma gayi! "
                "Par main toh sabki pyari dost Anshika hoon ji! Chalo hum hamesha ke liye best friends ban jaate hain! 💖✨"
            )
        return await safe_reply_text(message, "Bot ko propose mat karo ji, wo reply nahi karega! 🤖😂")

    buttons = InlineKeyboardMarkup([
        [
            InlineKeyboardButton("💍 Accept", callback_data=f"prop_acc_{proposer.id}_{target.id}"),
            InlineKeyboardButton("💔 Reject", callback_data=f"prop_rej_{proposer.id}_{target.id}"),
        ]
    ])

    proposals = [
        "Dil se chaha hai aapko jaan se zyada, will you be mine forever? 💕💍",
        "Aapki ek smile pe dil fida ho gaya! Kya aap meri life partner banoge? 🌹✨",
        "Meri har khushi aapke sath judi hai, will you hold my hand through life? 💖",
    ]
    chosen_line = random.choice(proposals)

    text = (
        f"💍 **ʟᴏᴠᴇ ᴘʀᴏᴘᴏsᴀʟ**\n\n"
        f"• **ғʀᴏᴍ:** {proposer.mention}\n"
        f"• **ᴛᴏ:** {target.mention}\n\n"
        f"💬 __\"{escape_md(proposer.first_name or 'Dost')} says: {chosen_line}\"__\n\n"
        f"🌸 __Anshika: Awww kitna romantic moment hai! {escape_md(target.first_name or 'Friend')}, jaldi reply do na!__ 🥰"
    )
    await safe_reply_text(message, text, reply_markup=buttons)


@nexichat.on_callback_query(filters.regex(r"^prop_(acc|rej)_(\d+)_(\d+)$"))
async def propose_callback_handler(client: Client, query: CallbackQuery):
    """Handle accept/reject button clicks for proposals."""
    data_parts = query.data.split("_")
    action = data_parts[1]
    proposer_id = int(data_parts[2])
    target_id = int(data_parts[3])

    if not query.message:
        return await query.answer("Message expired or unavailable.", show_alert=True)

    user_id = query.from_user.id if query.from_user else 0
    if user_id != target_id:
        return await query.answer("❌ Arey ye proposal aapke liye nahi hai ji! Beech mein mat aao! 🙈", show_alert=True)

    proposer = await safe_get_user(client, proposer_id)
    proposer_mention = getattr(proposer, "mention", None) or getattr(proposer, "first_name", None) or f"[User](tg://user?id={proposer_id})"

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
        await query.answer("🎉 Proposal accepted!" if action == "acc" else "💔 Proposal rejected...")
    except Exception:
        pass

    await safe_edit_text(query.message, text)

