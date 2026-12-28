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
  Ye file Bot ke Sudoers (Administrators / Co-owners) ko manage karti hai.

Kaise kaam karta hai?
  1. /addsudo: Bot Owner kisi user ko Sudo bana sakta hai. Sudo users bot ke admin
     commands (gcast, stats, etc.) run kar sakte hain.
  2. /rmsudo / /delsudo: Sudo privileges revoke karne ke liye.
  3. /sudo / /sudolist: Current owner aur authorized sudo users ki list display karta hai.
================================================================================
"""

from collections import OrderedDict
import time
from pyrogram import filters
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import OWNER_ID
from nexichat import nexichat as app
from nexichat import SUDOERS
from nexichat.utils.cache_utils import LoopLockRegistry
from nexichat.utils.tg_compat import escape_code, escape_md, get_msg_arg, is_userbot_me, safe_get_me, safe_get_user_cached as safe_get_user, safe_reply_text
from nexichat.database import add_sudo, remove_sudo

_SUDOLIST_COOLDOWN: "OrderedDict[tuple, float]" = OrderedDict()
_SUDOLIST_COOLDOWN_S = 5.0
_SUDOLIST_COOLDOWN_MAX = 500
_SUDOLIST_DISPLAY_CAP = 50


_sudo_mutation_locks = LoopLockRegistry()


@app.on_message(filters.command("addsudo") & filters.user(int(OWNER_ID)))
async def useradd(client, message: Message):
    if not message.reply_to_message:
        arg = get_msg_arg(message)
        arg_parts = (arg or "").strip().split()
        if not arg_parts:
            return await safe_reply_text(message, "ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        target = arg_parts[0].strip().lstrip("@")
        user = await safe_get_user(app, target)
        if not user:
            return await safe_reply_text(message, f"❌ **User not found:** `{escape_code(target)}`")
        async with _sudo_mutation_locks.acquire("sudo_mut"):
            if user.id in SUDOERS:
                return await safe_reply_text(message, f"{user.mention} ɪs ᴀʟʀᴇᴀᴅʏ ᴀ sᴜᴅᴏ ᴜsᴇʀ.")
            added = await add_sudo(user.id)
            if added:
                SUDOERS.add(user.id)
        if added:
            await safe_reply_text(message, f"ᴀᴅᴅᴇᴅ **{user.mention}** ᴛᴏ sᴜᴅᴏ ᴜsᴇʀs.")
        else:
            await safe_reply_text(message, "ғᴀɪʟᴇᴅ")
        return
    if not message.reply_to_message.from_user:
        return await safe_reply_text(message, "❌ **Cannot get user information from this message.**")
    target_user = message.reply_to_message.from_user
    async with _sudo_mutation_locks.acquire("sudo_mut"):
        if target_user.id in SUDOERS:
            return await safe_reply_text(
                message,
                f"{target_user.mention} ɪs ᴀʟʀᴇᴀᴅʏ ᴀ sᴜᴅᴏ ᴜsᴇʀ."
            )
        added = await add_sudo(target_user.id)
        if added:
            SUDOERS.add(target_user.id)
    if added:
        await safe_reply_text(
            message,
            f"ᴀᴅᴅᴇᴅ **{target_user.mention}** ᴛᴏ sᴜᴅᴏ ᴜsᴇʀs."
        )
    else:
        await safe_reply_text(message, "ғᴀɪʟᴇᴅ")


@app.on_message(filters.command(["rmsudo", "delsudo"]) & filters.user(int(OWNER_ID)))
async def userdel(client, message: Message):
    if not message.reply_to_message:
        arg = get_msg_arg(message)
        arg_parts = (arg or "").strip().split()
        if not arg_parts:
            return await safe_reply_text(message, "ʀᴇᴘʟʏ ᴛᴏ ᴀ ᴜsᴇʀ's ᴍᴇssᴀɢᴇ ᴏʀ ɢɪᴠᴇ ᴜsᴇʀɴᴀᴍᴇ/ᴜsᴇʀ_ɪᴅ.")
        target = arg_parts[0].strip().lstrip("@")
        user = await safe_get_user(app, target)
        if not user:
            return await safe_reply_text(message, f"❌ **User not found:** `{escape_code(target)}`")
        if user.id == int(OWNER_ID):
            return await safe_reply_text(message, "❌ **Cannot remove the Bot Owner from sudoers.**")
        if user.id not in SUDOERS:
            return await safe_reply_text(message, "ɴᴏᴛ ᴀ ᴘᴀʀᴛ ᴏꜰ ʙᴏᴛ's sᴜᴅᴏ.")
        async with _sudo_mutation_locks.acquire("sudo_mut"):
            removed = await remove_sudo(user.id)
            if removed:
                SUDOERS.discard(user.id)
        if removed:
            await safe_reply_text(message, "ʀᴇᴍᴏᴠᴇᴅ ꜰʀᴏᴍ ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀ.")
            return
        await safe_reply_text(message, "sᴏᴍᴇᴛʜɪɴɢ ᴡʀᴏɴɢ ʜᴀᴘᴘᴇɴᴇᴅ")
        return
    if not message.reply_to_message.from_user:
        return await safe_reply_text(message, "❌ **Cannot get user information from this message.**")
    user_id = message.reply_to_message.from_user.id
    if user_id == int(OWNER_ID):
        return await safe_reply_text(message, "❌ **Cannot remove the Bot Owner from sudoers.**")
    if user_id not in SUDOERS:
        return await safe_reply_text(message, "ɴᴏᴛ ᴀ ᴘᴀʀᴛ ᴏꜰ ʙᴏᴛ's sᴜᴅᴏ.")
    async with _sudo_mutation_locks.acquire("sudo_mut"):
        removed = await remove_sudo(user_id)
        if removed:
            SUDOERS.discard(user_id)
    if removed:
        await safe_reply_text(message, "ʀᴇᴍᴏᴠᴇᴅ ꜰʀᴏᴍ ʙᴏᴛ's sᴜᴅᴏ ᴜsᴇʀ.")
        return
    await safe_reply_text(message, "sᴏᴍᴇᴛʜɪɴɢ ᴡʀᴏɴɢ ʜᴀᴘᴘᴇɴᴇᴅ.")


@app.on_message(filters.command(["sudo", "sudolist"]))
async def sudoers_list(client, message: Message):
    uid = message.from_user.id if getattr(message, "from_user", None) else 0
    cid = message.chat.id if getattr(message, "chat", None) else 0
    if not (int(OWNER_ID) > 0 and uid > 0 and uid == int(OWNER_ID)):
        now = time.monotonic()
        ckey = (cid, uid)
        last = _SUDOLIST_COOLDOWN.get(ckey, 0.0)
        if last > 0.0 and (now - last) < _SUDOLIST_COOLDOWN_S:
            return
        _SUDOLIST_COOLDOWN[ckey] = now
        _SUDOLIST_COOLDOWN.move_to_end(ckey)
        while len(_SUDOLIST_COOLDOWN) > _SUDOLIST_COOLDOWN_MAX:
            _SUDOLIST_COOLDOWN.popitem(last=False)

    text = "🔥 **ᴏᴡɴᴇʀ:**\n"
    count = 0
    owner_user = await safe_get_user(client or app, int(OWNER_ID)) if int(OWNER_ID) > 0 else None
    if owner_user:
        user_name = getattr(owner_user, "mention", None) or escape_md(owner_user.first_name or "Owner")
        count += 1
        text += f"{count}➤ {user_name}\n"

    smex = 0
    other_sudos = [u for u in list(SUDOERS) if not (int(OWNER_ID) > 0 and u == int(OWNER_ID))]
    for user_id in other_sudos[:_SUDOLIST_DISPLAY_CAP]:
        user = await safe_get_user(client or app, user_id)
        if not user:
            continue
        user_name = getattr(user, "mention", None) or escape_md(user.first_name or "User")
        if smex == 0:
            smex += 1
            text += "\n🔥 **sᴜᴅᴏᴇʀs:**\n"
        count += 1
        text += f"{count}➤ {user_name} (`{user.id}`)\n"
    if len(other_sudos) > _SUDOLIST_DISPLAY_CAP:
        text += f"\n_...and {len(other_sudos) - _SUDOLIST_DISPLAY_CAP} more sudoers_"

    me = await safe_get_me(client or app)
    markup = None if is_userbot_me(me) else InlineKeyboardMarkup([[InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]])
    await safe_reply_text(message, text, reply_markup=markup)
