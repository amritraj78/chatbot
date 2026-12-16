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
from pyrogram.types import Message

from config import OWNER_ID
from nexichat.database.sudoers import add_sudo, remove_sudo, get_sudoers
from nexichat.mplugin.helpers.cowner import is_strict_clone_owner, get_clone_owner


@Client.on_message(filters.command("addsudo"))
async def useradd(client, message: Message):
    bot_id = client.me.id if client.me else (await client.get_me()).id
    user_id = message.from_user.id if message.from_user else 0
    if not await is_strict_clone_owner(bot_id, user_id):
        return await message.reply_text("❌ Only the clone bot owner can use this command.")

    target_user = None
    if not message.reply_to_message:
        if len(message.command) != 2:
            return await message.reply_text("ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        user = message.text.split(None, 1)[1].replace("@", "").strip()
        try:
            target_user = await client.get_users(user)
        except Exception as e:
            return await message.reply_text(f"❌ **User not found:** `{e}`")
    else:
        if not message.reply_to_message.from_user:
            return await message.reply_text("❌ **Cannot get user information from this message.**")
        target_user = message.reply_to_message.from_user

    clone_sudos = await get_sudoers(bot_id=bot_id)
    if target_user.id in clone_sudos:
        return await message.reply_text(f"{target_user.mention} ɪs ᴀʟʀᴇᴀᴅʏ ᴀ sᴜᴅᴏ ᴜsᴇʀ ғᴏʀ ᴛʜɪs ʙᴏᴛ.")

    added = await add_sudo(target_user.id, bot_id=bot_id)
    if added:
        await message.reply_text(f"ᴀᴅᴅᴇᴅ **{target_user.mention}** ᴛᴏ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀs.")
    else:
        await message.reply_text("ғᴀɪʟᴇᴅ")


@Client.on_message(filters.command(["rmsudo", "delsudo"]))
async def userdel(client, message: Message):
    bot_id = client.me.id if client.me else (await client.get_me()).id
    user_id = message.from_user.id if message.from_user else 0
    if not await is_strict_clone_owner(bot_id, user_id):
        return await message.reply_text("❌ Only the clone bot owner can use this command.")

    target_id = None
    if not message.reply_to_message:
        if len(message.command) != 2:
            return await message.reply_text("ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        user = message.text.split(None, 1)[1].replace("@", "").strip()
        try:
            target_id = (await client.get_users(user)).id
        except Exception as e:
            return await message.reply_text(f"❌ **User not found:** `{e}`")
    else:
        if not message.reply_to_message.from_user:
            return await message.reply_text("❌ **Cannot get user information from this message.**")
        target_id = message.reply_to_message.from_user.id

    clone_owner_id = await get_clone_owner(bot_id)
    if target_id == int(OWNER_ID) or (clone_owner_id and target_id == clone_owner_id):
        return await message.reply_text("❌ **Cannot remove the bot owner from sudoers.**")

    clone_sudos = await get_sudoers(bot_id=bot_id)
    if target_id not in clone_sudos:
        return await message.reply_text("ɴᴏᴛ ᴀ ᴘᴀʀᴛ ᴏꜰ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ.")

    removed = await remove_sudo(target_id, bot_id=bot_id)
    if removed:
        await message.reply_text("ʀᴇᴍᴏᴠᴇᴅ ꜰʀᴏᴍ ᴛʜɪs ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀs.")
    else:
        await message.reply_text("sᴏᴍᴇᴛʜɪɴɢ ᴡʀᴏɴɢ ʜᴀᴘᴘᴇɴᴇᴅ.")


@Client.on_message(filters.command(["sudo", "sudolist"]))
async def sudoers_list(client, message: Message):
    text = "🔥<u> **ᴏᴡɴᴇʀ:**</u>\n"
    count = 0
    bot_id = client.me.id if client.me else (await client.get_me()).id
    clone_owner_id = await get_clone_owner(bot_id) or int(OWNER_ID)
    try:
        user = await client.get_users(clone_owner_id)
        user_name = user.first_name if not user.mention else user.mention
        count += 1
        text += f"{count}➤ {user_name}\n"
    except Exception:
        pass

    smex = 0
    clone_sudos = await get_sudoers(bot_id=bot_id)
    for uid in clone_sudos:
        if uid != clone_owner_id:
            try:
                user = await client.get_users(uid)
                user_name = user.first_name if not user.mention else user.mention
                if smex == 0:
                    smex += 1
                    text += "\n🔥<u> **sᴜᴅᴏᴇʀs:**</u>\n"
                count += 1
                text += f"{count}➤ {user_name} ({user.id})\n"
            except Exception:
                continue

    await message.reply_text(text)
