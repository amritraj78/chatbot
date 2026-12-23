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
  Ye file Cloned Bots ke Sudoers (Administrators / Co-owners) ko manage karti hai.

Kaise kaam karta hai?
  1. /addsudo: Bot Owner kisi user ko Sudo bana sakta hai.
  2. /rmsudo / /delsudo: Sudo privileges revoke karta hai.
  3. /sudo / /sudolist: Owner aur sudo users ki list display karta hai.
================================================================================
"""

from pyrogram import filters, Client
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_ID
from nexichat.utils.tg_compat import (
    escape_code,
    get_msg_arg,
    is_userbot_me,
    safe_get_me,
    safe_get_user_cached as safe_get_user,
    safe_reply_text,
)
from nexichat.database.sudoers import add_sudo, remove_sudo, get_sudoers
from nexichat.mplugin.helpers.cowner import is_owner, is_strict_clone_owner, get_clone_owner


@Client.on_message(filters.command("addsudo"))
async def useradd(client, message: Message):
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    if not message.from_user:
        return
    bot_id = bot_me.id
    user_id = message.from_user.id
    if not await is_strict_clone_owner(bot_id, user_id):
        if is_userbot_me(bot_me):
            return
        return await safe_reply_text(message, "❌ Only the clone bot owner can use this command.")

    target_user = None
    if not message.reply_to_message:
        arg = get_msg_arg(message)
        if not arg:
            return await safe_reply_text(message, "ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        target_user = await safe_get_user(client, arg)
        if not target_user or getattr(target_user, "id", 0) <= 0:
            return await safe_reply_text(message, f"❌ **User not found:** `{escape_code(arg)}`")
    else:
        if not message.reply_to_message.from_user:
            return await safe_reply_text(message, "❌ **Cannot get user information from this message.**")
        target_user = message.reply_to_message.from_user

    clone_sudos = await get_sudoers(bot_id=bot_id)
    if target_user.id in clone_sudos:
        return await safe_reply_text(message, f"{target_user.mention} ɪs ᴀʟʀᴇᴀᴅʏ ᴀ sᴜᴅᴏ ᴜsᴇʀ ғᴏʀ ᴛʜɪs ʙᴏᴛ.")

    added = await add_sudo(target_user.id, bot_id=bot_id)
    if added:
        await safe_reply_text(message, f"ᴀᴅᴅᴇᴅ **{target_user.mention}** ᴛᴏ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀs.")
    else:
        await safe_reply_text(message, "ғᴀɪʟᴇᴅ")


@Client.on_message(filters.command(["rmsudo", "delsudo"]))
async def userdel(client, message: Message):
    if not message.from_user:
        return
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    if not message.from_user:
        return
    bot_id = bot_me.id
    user_id = message.from_user.id
    if not await is_strict_clone_owner(bot_id, user_id):
        if is_userbot_me(bot_me):
            return
        return await safe_reply_text(message, "❌ Only the clone bot owner can use this command.")

    target_id = None
    if not message.reply_to_message:
        arg = get_msg_arg(message)
        if not arg:
            return await safe_reply_text(message, "ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        target_user = await safe_get_user(client, arg)
        target_id = getattr(target_user, "id", 0) if target_user else 0
        if not target_id or target_id <= 0:
            return await safe_reply_text(message, f"❌ **User not found:** `{escape_code(arg)}`")
    else:
        if not message.reply_to_message.from_user:
            return await safe_reply_text(message, "❌ **Cannot get user information from this message.**")
        target_id = message.reply_to_message.from_user.id

    if not target_id or target_id <= 0:
        return await safe_reply_text(message, "❌ **Invalid user ID.**")

    clone_owner_id = await get_clone_owner(bot_id)
    if target_id == int(OWNER_ID) or (clone_owner_id and target_id == clone_owner_id):
        return await safe_reply_text(message, "❌ **Cannot remove the bot owner from sudoers.**")

    clone_sudos = await get_sudoers(bot_id=bot_id)
    if target_id not in clone_sudos:
        return await safe_reply_text(message, "ɴᴏᴛ ᴀ ᴘᴀʀᴛ ᴏꜰ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ.")

    removed = await remove_sudo(target_id, bot_id=bot_id)
    if removed:
        await safe_reply_text(message, "ʀᴇᴍᴏᴠᴇᴅ ꜰʀᴏᴍ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀs.")
    else:
        await safe_reply_text(message, "sᴏᴍᴇᴛʜɪɴɢ ᴡʀᴏɴɢ ʜᴀᴘᴘᴇɴᴇᴅ.")


@Client.on_message(filters.command(["sudo", "sudolist"]))
async def sudoers_list(client, message: Message):
    text = "🔥 **ᴏᴡɴᴇʀ:**\n"
    count = 0
    bot_me = await safe_get_me(client)
    if not bot_me:
        return
    bot_id = bot_me.id
    if is_userbot_me(bot_me):
        uid = message.from_user.id if message.from_user else 0
        if not uid or not await is_owner(bot_id, uid):
            return
    clone_owner_id = await get_clone_owner(bot_id) or int(OWNER_ID)
    user = await safe_get_user(client, clone_owner_id)
    if user:
        user_name = user.mention if getattr(user, "mention", None) else user.first_name
        count += 1
        text += f"{count}➤ {user_name}\n"

    smex = 0
    clone_sudos = await get_sudoers(bot_id=bot_id)
    for uid in clone_sudos:
        if uid != clone_owner_id:
            s_user = await safe_get_user(client, uid)
            if not s_user:
                continue
            user_name = s_user.mention if getattr(s_user, "mention", None) else s_user.first_name
            if smex == 0:
                smex += 1
                text += "\n🔥 **sᴜᴅᴏᴇʀs:**\n"
            count += 1
            text += f"{count}➤ {user_name} ({s_user.id})\n"

    markup = None if is_userbot_me(bot_me) else InlineKeyboardMarkup([[InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]])
    await safe_reply_text(message, text, reply_markup=markup)
