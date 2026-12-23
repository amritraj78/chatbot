import hashlib
import logging
import os
from nexichat.utils.tg_compat import safe_env_int
import asyncio
from nexichat.clones.vault import (
    CLONE_OP_LOCKS,
    check_clone_caps,
    check_clone_rate_limit,
    find_clone_by_secret,
    protect_clone_secret,
    scrub_credential_message,
)
from datetime import datetime, timedelta, timezone
_IST_CLONE = timezone(timedelta(hours=5, minutes=30))
from pyrogram import Client, filters
from pyrogram.enums import ChatType
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from pyrogram.errors import PeerIdInvalid
from pyrogram.errors.exceptions.bad_request_400 import AccessTokenExpired, AccessTokenInvalid
from config import API_HASH, API_ID, OWNER_ID
from nexichat import (
    SUDOERS,
    delete_clone_owner,
    nexichat as app,
    save_clonebot_owner,
    save_idclonebot_owner,
)
from nexichat import db as mongodb
from nexichat.utils.tg_compat import (
    clean_handle,
    escape_code,
    redact_secrets,
    escape_md,
    get_msg_arg,
    get_msg_text,
    safe_edit_text,
    is_userbot_me,
    safe_get_me,
    safe_reply_text,
    safe_send_message,
)

from nexichat.modules.clones.clone import (
    CLONES,
    CLONE_CLIENTS,
    CLONE_STATS,
    _clone_commands,
    _schedule_userbot_unread_catchup,
    get_clone_stat_summary,
    mark_clone_online,
)
cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb
cloneuserdb = mongodb.cloneuserdb

async def _userbot_clone_cmd_blocked(client, message) -> bool:
    """Return True (and stay silent) when a non-owner sends clone management commands to a Userbot."""
    bot_me = await safe_get_me(client)
    if not bot_me or not is_userbot_me(bot_me):
        return False
    uid = message.from_user.id if message.from_user else 0
    if not uid:
        return True
    if uid == bot_me.id or uid == int(OWNER_ID) or uid in SUDOERS:
        return False
    from nexichat.mplugin.helpers import is_owner
    return not await is_owner(bot_me.id, uid)



@Client.on_message(filters.command(["clone", "host", "deploy"]))
async def clone_txt(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous or channel accounts cannot clone bots.**")

    bot_token = get_msg_arg(message)
    if not bot_token:
        return await safe_reply_text(
            message,
            "**Provide Bot Token after /clone Command from @BotFather.**\n\n"
            "**Example:** `/clone <bot_token>`\n\n"
            "🔒 __Please send your bot token only in Private DM!__",
        )

    if getattr(message.chat, "type", None) != ChatType.PRIVATE:
        try:
            await message.delete()
        except Exception:
            pass
        return await safe_reply_text(
            message,
            "🔒 **Security Alert:** Please send `/clone <bot_token>` ONLY in Private DM (Inbox), never in a public group!",
        )

    if not message.from_user:
        return
    user_id = message.from_user.id
    await scrub_credential_message(message)
    is_priv = (user_id == int(OWNER_ID)) or (user_id in SUDOERS)
    ok_rl, wait_s = check_clone_rate_limit(user_id, is_privileged=is_priv)
    if not ok_rl:
        return await safe_reply_text(message, f"⏳ **Please wait `{wait_s}s` before trying to clone again.**")
    try:
        enc_token, token_hash = protect_clone_secret(bot_token)
    except Exception as vault_err:
        return await safe_reply_text(message, f"⚠️ **Clone vault not configured:** `{escape_code(str(vault_err))}`")

    mi = await safe_reply_text(message, "⏳ **Please wait while I check the bot token...**")
    existing_bot = await find_clone_by_secret(clonebotdb, bot_token, field="token", hash_field="token_hash")
    if existing_bot and existing_bot.get("bot_id") in CLONE_CLIENTS:
        return await safe_edit_text(mi, "**🤖 Your bot is already cloned and running ✅**", fallback_message=message)
    if not existing_bot:
        ok_cap, cap_msg = await check_clone_caps(clonebotdb, user_id, kind="bot", is_privileged=is_priv)
        if not ok_cap:
            return await safe_edit_text(mi, cap_msg, fallback_message=message)

    ai = None
    bot = None
    try:
        token_digest = hashlib.sha256(bot_token.encode()).hexdigest()[:16]
        ai = Client(
            name=f"clone_{token_digest}",
            api_id=API_ID,
            api_hash=API_HASH,
            bot_token=bot_token,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
            in_memory=True,
        )
        await asyncio.wait_for(ai.start(), timeout=25.0)
        bot = await safe_get_me(ai)
        if not bot or not getattr(bot, "is_bot", True):
            try:
                await asyncio.wait_for(ai.stop(), timeout=5.0)
            except Exception:
                pass
            return await safe_edit_text(mi, "❌ **Invalid bot account. Only Telegram bot tokens are allowed here.**", fallback_message=message)

        bot_id = bot.id
        await save_clonebot_owner(bot_id, user_id)
        try:
            await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
        except Exception as cmd_err:
            logging.debug(f"set_bot_commands skipped for @{getattr(bot, 'username', None)}: {cmd_err}")
    except (AccessTokenExpired, AccessTokenInvalid):
        if ai:
            try:
                await asyncio.wait_for(ai.stop(), timeout=5.0)
            except Exception:
                pass
        return await safe_edit_text(mi, "**Invalid bot token. Please provide a valid one.**", fallback_message=message)
    except Exception as e:
        if ai:
            try:
                await asyncio.wait_for(ai.stop(), timeout=5.0)
            except Exception:
                pass
        if existing_bot:
            return await safe_edit_text(mi, "**🤖 Your bot is already cloned ✅**", fallback_message=message)
        return await safe_edit_text(
            mi,
            f"⚠️ **Error starting bot:**\n\n`{escape_code(redact_secrets(str(e)))}`\n\n**Forward this message to @Villanns for assistance**",
            fallback_message=message,
        )

    await safe_edit_text(mi, "**Cloning process started. Please wait for the bot to finish setup...**", fallback_message=message)
    try:
        bot_uname = clean_handle(getattr(bot, "username", None), "unknown")
        details = {
            "bot_id": bot.id,
            "is_bot": True,
            "user_id": user_id,
            "name": bot.first_name or "CloneBot",
            "token": enc_token,
            "token_hash": token_hash,
            "username": getattr(bot, "username", None) or "",
        }
        await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": details}, upsert=True), timeout=8.0)
        old_bot_cli = CLONE_CLIENTS.get(bot.id)
        if old_bot_cli and old_bot_cli is not ai:
            try:
                await asyncio.wait_for(old_bot_cli.stop(), timeout=5.0)
            except Exception:
                pass
        CLONES.add(bot.id)
        CLONE_CLIENTS[bot.id] = ai
        mark_clone_online("bot", bot.id)
        cloned_bots_list = await asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0)
        total_clones = len(cloned_bots_list)

        await safe_send_message(
            app,
            int(OWNER_ID),
            f"**#New_Clone**\n\n**Bot:- @{bot_uname}**\n\n**Owner ID:-** `{user_id}`\n\n**Total Cloned:-** {total_clones}",
            silent_errors=True,
        )
        try:
            from nexichat.database.telegram_db import send_to_telegram_db
            await send_to_telegram_db(
                app if getattr(app, "is_connected", False) else client,
                f"✦ **#DATABASE #NEW_CLONE** ✦\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"🤖 **Bot:** @{bot_uname}\n"
                f"🆔 **Bot ID:** `{bot.id}`\n"
                f"👤 **Cloned By User:** `{user_id}`\n"
                f"📊 **Total Clones:** {total_clones}\n"
                f"📅 **Date:** {datetime.now(_IST_CLONE).strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━",
            )
        except Exception:
            pass

        await safe_edit_text(
            mi,
            f"**Bot @{bot_uname} has been successfully cloned and started ✅.**\n"
            f"**Remove clone by :-** `/delclone`\n**Check your cloned bots by :-** `/cloned`",
            fallback_message=message,
        )
    except PeerIdInvalid:
        app_uname = clean_handle(getattr(app, "username", None), "bot")
        await safe_edit_text(
            mi,
            f"**Your bot successfully cloned 👍**\n**You can check by `/cloned`**\n\n"
            f"**Please start @{app_uname} from owner ID to receive notifications.**",
            fallback_message=message,
        )
    except Exception as e:
        logging.exception("Error while cloning bot.")
        await safe_edit_text(
            mi,
            f"⚠️ **Error:**\n\n`{escape_code(redact_secrets(str(e)))}`\n\n**Forward this message to @Villanns for assistance**",
            fallback_message=message,
        )


@Client.on_message(filters.command("cloned"))
async def list_cloned_bots(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous accounts cannot list cloned bots.**")
    try:
        requester_id = message.from_user.id
        is_host_privileged = (requester_id == int(OWNER_ID) or requester_id in SUDOERS)
        query_filter = {} if is_host_privileged else {"user_id": requester_id}
        cloned_bots_list = await asyncio.wait_for(clonebotdb.find(query_filter).to_list(length=1000), timeout=10.0)
        if not cloned_bots_list:
            return await safe_reply_text(message, "No cloned bots found for your account.")

        total_clones = len(cloned_bots_list)
        header = "**Total Cloned Bots:**" if is_host_privileged else "**Your Cloned Bots:**"
        text = f"{header} {total_clones}\n\n"
        for b in cloned_bots_list[:20]:
            b_name = escape_md(b.get("name", "Unknown"))
            b_uname = clean_handle(b.get("username"), "unknown")
            text += f"**Bot ID:** `{b.get('bot_id')}`\n"
            text += f"**Bot Name:** {b_name}\n"
            text += f"**Bot Username:** @{b_uname}\n\n"
        if total_clones > 20:
            text += f"__...and {total_clones - 20} more.__"
        bot_me = await safe_get_me(client)
        markup = (
            None
            if (bot_me and is_userbot_me(bot_me))
            else InlineKeyboardMarkup([[InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]])
        )
        await safe_reply_text(message, text[:4096], reply_markup=markup)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, "**An error occurred while listing cloned bots.**")


@Client.on_message(
    filters.command(["deletecloned", "delcloned", "delclone", "deleteclone", "removeclone", "cancelclone"])
)
async def delete_cloned_bot(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous accounts cannot delete cloned bots.**")
    try:
        bot_token = get_msg_arg(message)
        if not bot_token:
            return await safe_reply_text(
                message,
                "**Provide Bot Token, Bot ID, or @username after /delclone Command.**\n\n**Example:** `/delclone <bot_token>`",
            )

        if getattr(message.chat, "type", None) != ChatType.PRIVATE:
            try:
                await message.delete()
            except Exception:
                pass

        ok = await safe_reply_text(message, "**Checking the cloned bot...**")

        cloned_bot = await asyncio.wait_for(clonebotdb.find_one({"token": bot_token}), timeout=8.0)
        if not cloned_bot and bot_token.lstrip("-").isdigit():
            cloned_bot = await asyncio.wait_for(clonebotdb.find_one({"bot_id": int(bot_token)}), timeout=8.0)
        if not cloned_bot:
            uname = bot_token.lstrip("@").lower()
            all_bots = await asyncio.wait_for(clonebotdb.find().to_list(length=1000), timeout=10.0)
            for b in all_bots:
                if str(b.get("username", "")).lower() == uname:
                    cloned_bot = b
                    break
        if cloned_bot:
            if not message.from_user:
                return await safe_edit_text(ok, "❌ **Anonymous admins cannot delete clones. Run this from your user account.**", fallback_message=message)
            requester_id = message.from_user.id
            if requester_id != int(OWNER_ID) and requester_id != cloned_bot.get("user_id"):
                return await safe_edit_text(ok, "❌ **Only the clone creator or bot owner can delete this clone.**", fallback_message=message)

            bid = cloned_bot.get("bot_id")
            running_cli = CLONE_CLIENTS.pop(bid, None)
            if running_cli:
                try:
                    await asyncio.wait_for(running_cli.stop(), timeout=5.0)
                except Exception:
                    pass
            await asyncio.wait_for(clonebotdb.delete_one({"token": cloned_bot["token"]}), timeout=8.0) if cloned_bot.get("token") else None
            if bid:
                await asyncio.wait_for(clonebotdb.delete_many({"bot_id": bid}), timeout=8.0)
                CLONES.discard(bid)
                CLONE_STATS.pop(("bot", bid), None)
                await delete_clone_owner(bid)

            await safe_edit_text(
                ok,
                "**🤖 Your cloned bot has been stopped and removed from the database ✅**",
                fallback_message=message,
            )
        else:
            await safe_edit_text(ok, "**⚠️ The provided bot token is not in the cloned list.**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, f"**An error occurred while deleting the cloned bot:** `{escape_code(redact_secrets(str(e)))}`")


@Client.on_message(filters.command("delallclone") & filters.user(int(OWNER_ID)))
async def delete_all_cloned_bots(client, message):
    if not message.from_user or message.from_user.id != int(OWNER_ID):
        return
    a = None
    try:
        a = await safe_reply_text(message, "**Stopping and deleting all cloned bots...**")
        for _bid, running_cli in list(CLONE_CLIENTS.items()):
            try:
                await asyncio.wait_for(running_cli.stop(), timeout=5.0)
            except Exception:
                pass
        CLONE_CLIENTS.clear()
        for _k in [k for k in list(CLONE_STATS.keys()) if isinstance(k, tuple) and k[0] == "bot"]:
            CLONE_STATS.pop(_k, None)
        await asyncio.wait_for(clonebotdb.delete_many({}), timeout=8.0)
        await asyncio.wait_for(cloneownerdb.delete_many({"bot_id": {"$exists": True}}), timeout=8.0)
        CLONES.clear()
        await safe_edit_text(a, "**All cloned bots have been stopped and deleted successfully ✅**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        if a:
            await safe_edit_text(a, f"**An error occurred while deleting all cloned bots.** `{escape_code(redact_secrets(str(e)))}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"**An error occurred while deleting all cloned bots.** `{escape_code(redact_secrets(str(e)))}`")


# ==============================================================================
#                      USER ID CLONE (PYROGRAM V2 STRING SESSION)
# ==============================================================================

@Client.on_message(filters.command(["idclone", "cloneid", "userclone"]))
async def id_clone_txt(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    """Clone a Telegram user account using a Pyrogram v2 string session."""
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous or channel accounts cannot create an ID clone.**")

    session_string = get_msg_arg(message)
    if not session_string and message.reply_to_message:
        session_string = get_msg_text(message.reply_to_message)

    if not session_string:
        return await safe_reply_text(
            message,
            "👤 **ɪᴅ ᴄʟᴏɴᴇ sᴇᴛᴜᴘ ɢᴜɪᴅᴇ**\n\n"
            "🌸 **What is ID Clone?**\n"
            "ID Clone connects your personal Telegram ID as an AI Userbot!\n"
            "Your ID will automatically chat, react with emojis, and play games.\n\n"
            "• **ʀᴇǫᴜɪʀᴇᴅ sᴇssɪᴏɴ:** `Pyrogram v2 (64-bit)`\n"
            "⚠️ __Telethon or Pyrogram v1 sessions are NOT supported!__\n\n"
            "📱 **ʜᴏᴡ ᴛᴏ ɢᴇᴛ sᴇssɪᴏɴ:**\n"
            "1. Bot: @StringSessionGeneratorRobot (Choose Pyrogram v2)\n"
            "2. Bot: @SessionGeneratorBot\n"
            "3. Termux Script: Run `python3 generate_session.py`\n\n"
            "🚀 **ᴄᴏᴍᴍᴀɴᴅ ᴜsᴀɢᴇ:**\n"
            "`/idclone <your_pyrogram_v2_string_session>`\n\n"
            "🔒 __Your session is encrypted in database & immediately deleted from chat history for your security!__",
        )

    # Privacy & Security: Immediately attempt to delete the message containing the sensitive string session
    try:
        await message.delete()
    except Exception:
        pass

    if getattr(message.chat, "type", None) != ChatType.PRIVATE:
        return await safe_reply_text(
            message,
            "🔒 **Security Alert:** Please send `/idclone <session>` ONLY in my Private DM (Inbox), never in a public group!",
        )

    mi = await safe_reply_text(message, "⏳ **Validating string session and starting ID Clone...**")
    if not message.from_user:
        return
    user_id = message.from_user.id
    is_priv = (user_id == int(OWNER_ID)) or (user_id in SUDOERS)
    ok_rl, wait_s = check_clone_rate_limit(user_id, is_privileged=is_priv)
    if not ok_rl:
        return await safe_edit_text(mi, f"⏳ **Please wait `{wait_s}s` before trying to ID-clone again.**", fallback_message=message)
    try:
        enc_session, session_hash = protect_clone_secret(session_string)
    except Exception as vault_err:
        return await safe_edit_text(mi, f"⚠️ **Clone vault not configured:** `{escape_code(str(vault_err))}`", fallback_message=message)

    user_client = None
    user_client_registered = False
    try:
      async with CLONE_OP_LOCKS.acquire(f"id:{session_hash}"):
        from nexichat.modules.clones.clone import USER_CLONES

        existing_session_doc = await find_clone_by_secret(cloneuserdb, session_string, field="session", hash_field="session_hash")
        if not existing_session_doc:
            ok_cap, cap_msg = await check_clone_caps(cloneuserdb, user_id, kind="id", is_privileged=is_priv)
            if not ok_cap:
                return await safe_edit_text(mi, cap_msg, fallback_message=message)

        if existing_session_doc and existing_session_doc.get("session_hash") == session_hash:
            old_uid = existing_session_doc.get("user_id")
            old_cli = USER_CLONES.pop(old_uid, None)
            if old_cli:
                try:
                    await asyncio.wait_for(old_cli.stop(), timeout=5.0)
                except Exception:
                    pass

        user_client = Client(
            name=f"user_{user_id}_{int(asyncio.get_running_loop().time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_string,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
            in_memory=True,
        )
        await asyncio.wait_for(user_client.start(), timeout=25.0)
        me = await safe_get_me(user_client)
        if not me:
            await asyncio.wait_for(user_client.stop(), timeout=5.0)
            return await safe_edit_text(mi, "❌ **Could not fetch account details for this session.**", fallback_message=message)

        if me.is_bot:
            await asyncio.wait_for(user_client.stop(), timeout=5.0)
            bot_uname = clean_handle(me.username, "bot")
            return await safe_edit_text(
                mi,
                f"❌ **This string session belongs to a Bot (@{bot_uname})!**\n"
                "For bots, please use `/clone <bot_token>` instead.",
                fallback_message=message,
            )

        old_client = USER_CLONES.pop(me.id, None)
        if old_client and old_client is not user_client:
            try:
                await asyncio.wait_for(old_client.stop(), timeout=5.0)
            except Exception:
                pass

        details = {
            "user_id": me.id,
            "cloned_by": user_id,
            "name": me.first_name or "User",
            "username": me.username or "",
            "session": enc_session,
            "session_hash": session_hash,
            "is_bot": False,
            "cloned_at": datetime.now(_IST_CLONE).strftime("%Y-%m-%d %H:%M:%S"),
        }

        await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": details}, upsert=True), timeout=8.0)
        await save_idclonebot_owner(me.id, user_id)
        USER_CLONES[me.id] = user_client
        user_client_registered = True
        mark_clone_online("id", me.id)
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            userbot_shield.register_session_start(me.id)
        except Exception:
            pass
        _schedule_userbot_unread_catchup(user_client, str(me.id))

        cloned_users_list = await asyncio.wait_for(cloneuserdb.find().to_list(length=1000), timeout=10.0)
        total_users = len(cloned_users_list)

        try:
            from nexichat.database.telegram_db import send_to_telegram_db
            await send_to_telegram_db(
                app if getattr(app, "is_connected", False) else client,
                f"✦ **#DATABASE #NEW_ID_CLONE** ✦\n"
                f"━━━━━━━━━━━━━━━━━━━━━\n"
                f"👤 **Account:** {escape_md(me.first_name)} (@{clean_handle(me.username, 'None')})\n"
                f"🆔 **User ID:** `{me.id}`\n"
                f"👑 **Cloned By:** `{user_id}`\n"
                f"📊 **Total ID Clones:** `{total_users}`\n"
                f"📅 **Date:** {datetime.now(_IST_CLONE).strftime('%Y-%m-%d %H:%M:%S')}\n"
                f"━━━━━━━━━━━━━━━━━━━━━",
            )
        except Exception:
            pass

        user_tag = f"@{clean_handle(me.username)}" if getattr(me, "username", None) else escape_md(me.first_name)
        await safe_edit_text(
            mi,
            f"👤 **ɪᴅ ᴄʟᴏɴᴇ ᴀᴄᴛɪᴠᴀᴛᴇᴅ**\n\n"
            f"🌸 **Congratulations! Your ID Clone is LIVE!** ⚡\n\n"
            f"• **ᴀᴄᴄᴏᴜɴᴛ:** {user_tag}\n"
            f"• **ᴜsᴇʀ ɪᴅ:** `{me.id}`\n"
            f"• **ᴘᴇʀsᴏɴᴀ:** Anshika Realistic Human Girl\n"
            f"• **ᴍᴏᴅᴇ:** DM & Group Mention/Reply Assistant\n"
            f"• **sᴛᴀᴛᴜs:** 🟢 Online & Active\n\n"
            f"⚙️ **ᴄᴏᴍᴍᴀɴᴅs:**\n"
            f"• `/delidclone` - Stop & delete ID clone\n"
            f"• `/idclones` - View active ID clones\n"
            f"• `/reactions on/off` - Toggle reacts\n\n"
            f"💡 __Your account is now connected as a userbot companion!__",
            fallback_message=message,
        )

    except Exception as e:
        logging.error("Error while ID cloning: %s", type(e).__name__)
        if user_client and not user_client_registered:
            try:
                await asyncio.wait_for(user_client.stop(), timeout=5.0)
            except Exception:
                pass
        err_msg = str(e)
        if "session" in err_msg.lower() or "base64" in err_msg.lower() or "codec" in err_msg.lower():
            err_msg = "Invalid Pyrogram v2 string session format. Ensure you generated a Pyrogram v2 session."
        await safe_edit_text(
            mi,
            f"❌ **Failed to start ID Clone:**\n`{escape_code(redact_secrets(err_msg))}`\n\n**Contact @Villanns for support.**",
            fallback_message=message,
        )


@Client.on_message(filters.command(["delidclone", "deleteidclone", "delid", "removeidclone"]))
async def del_id_clone_txt(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    """Stop and delete a user ID clone."""
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous accounts cannot delete ID clones.**")
    try:
        from nexichat.modules.clones.clone import USER_CLONES
        user_id = message.from_user.id
        target_uid = None

        arg = get_msg_arg(message)
        if arg:
            if arg.isdigit():
                target_uid = int(arg)
            else:
                if len(arg) > 50:
                    try:
                        await message.delete()
                    except Exception:
                        pass
                doc = await asyncio.wait_for(cloneuserdb.find_one({"session": arg}), timeout=8.0)
                if not doc:
                    uname = arg.lstrip("@").lower()
                    all_u = await asyncio.wait_for(cloneuserdb.find().to_list(length=1000), timeout=10.0)
                    for u in all_u:
                        if str(u.get("username", "")).lower() == uname:
                            doc = u
                            break
                if doc:
                    target_uid = doc.get("user_id")
        else:
            target_uid = user_id

        clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"user_id": target_uid}), timeout=8.0) if target_uid else None
        if not clone_doc and target_uid:
            clone_doc = await asyncio.wait_for(cloneuserdb.find_one({"cloned_by": target_uid}), timeout=8.0)

        if not clone_doc:
            return await safe_reply_text(message, "⚠️ **No active ID clone found for that account.**")

        if user_id != int(OWNER_ID) and user_id != clone_doc.get("cloned_by") and user_id != clone_doc.get("user_id"):
            return await safe_reply_text(message, "❌ **You are not authorized to delete this ID clone.**")

        uid = clone_doc["user_id"]
        if uid in USER_CLONES:
            try:
                await asyncio.wait_for(USER_CLONES[uid].stop(), timeout=5.0)
            except Exception:
                pass
            USER_CLONES.pop(uid, None)

        CLONE_STATS.pop(("id", uid), None)
        await asyncio.wait_for(cloneuserdb.delete_one({"user_id": uid}), timeout=8.0)
        await asyncio.wait_for(cloneownerdb.delete_one({"clone_id": uid}), timeout=8.0)

        await safe_reply_text(
            message,
            f"✅ **ID Clone for {escape_md(clone_doc.get('name', str(uid)))} (`{uid}`) has been successfully stopped and removed!**",
        )
    except Exception as e:
        logging.error("Error deleting ID clone: %s", redact_secrets(str(e)))
        await safe_reply_text(message, f"❌ **Error while deleting ID clone:** `{escape_code(redact_secrets(str(e)))}`")


@Client.on_message(filters.command(["idclones", "idcloned", "myidclones"]))
async def list_id_clones(client, message):
    if await _userbot_clone_cmd_blocked(client, message):
        return
    """List all registered user ID clones."""
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous accounts cannot list ID clones.**")
    try:
        from nexichat.modules.clones.clone import USER_CLONES
        user_id = message.from_user.id
        is_host_owner = (user_id == int(OWNER_ID))

        if is_host_owner:
            clones_cursor = cloneuserdb.find()
        else:
            clones_cursor = cloneuserdb.find({"cloned_by": user_id})

        clones_list = await asyncio.wait_for(clones_cursor.to_list(length=1000), timeout=10.0)
        if not clones_list:
            return await safe_reply_text(
                message,
                "ℹ️ **No ID clones are currently registered.**\n\n"
                "Use `/idclone <session>` to create your own Userbot ID clone!",
            )

        lines = []
        for c in clones_list[:20]:
            uid = c.get("user_id")
            name = escape_md(c.get("name", "Unknown"))
            uname = f"@{clean_handle(c['username'])}" if c.get("username") else "No username"
            status = "🟢 Live" if (uid in USER_CLONES and getattr(USER_CLONES[uid], "is_connected", False)) else "🔴 Offline"
            stat_badge = get_clone_stat_summary("id", uid)
            stat_part = f" | {stat_badge}" if stat_badge else ""
            lines.append(f"• **{name}** ({uname})\n  🆔 `{uid}` | Status: {status}{stat_part}")

        text = (
            f"👤 **ᴀᴄᴛɪᴠᴇ ɪᴅ ᴄʟᴏɴᴇs**\n\n"
            f"• **ᴛᴏᴛᴀʟ ʀᴇɢɪsᴛᴇʀᴇᴅ:** `{len(clones_list)}`\n"
            f"• **ᴀᴄᴛɪᴠᴇ ɪɴ ʀᴀᴍ:** `{len(USER_CLONES)}`\n\n"
            f"📋 **ᴄʟᴏɴᴇs ʟɪsᴛ:**\n"
            + "\n".join(lines) +
            "\n\n💡 __Use `/delidclone` to remove your ID clone.__"
        )
        bot_me = await safe_get_me(client)
        markup = (
            None
            if (bot_me and is_userbot_me(bot_me))
            else InlineKeyboardMarkup([[InlineKeyboardButton("⦿ Close ⦿", callback_data="CLOSE")]])
        )
        await safe_reply_text(message, text[:4096], reply_markup=markup)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, "❌ **An error occurred while listing ID clones.**")


@Client.on_message(filters.command("delallidclone") & filters.user(int(OWNER_ID)))
async def delete_all_user_clones_cmd(client, message):
    """Owner command: Stop and remove all ID clones."""
    if not message.from_user or message.from_user.id != int(OWNER_ID):
        return
    msg = None
    try:
        from nexichat.modules.clones.clone import USER_CLONES
        msg = await safe_reply_text(message, "⏳ **Stopping and deleting all ID clones...**")
        for _uid, uc in list(USER_CLONES.items()):
            try:
                await asyncio.wait_for(uc.stop(), timeout=5.0)
            except Exception:
                pass
        USER_CLONES.clear()
        for _k in [k for k in list(CLONE_STATS.keys()) if isinstance(k, tuple) and k[0] == "id"]:
            CLONE_STATS.pop(_k, None)
        await asyncio.wait_for(cloneuserdb.delete_many({}), timeout=8.0)
        await asyncio.wait_for(cloneownerdb.delete_many({"clone_id": {"$exists": True}}), timeout=8.0)
        await safe_edit_text(msg, "✅ **All ID clones have been stopped and deleted successfully!**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        if msg:
            await safe_edit_text(msg, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`")

