import hashlib
import logging
logger = logging.getLogger(__name__)
from nexichat.utils.tg_compat import safe_env_int
import asyncio
from nexichat.clones.vault import (
    CLONE_OP_LOCKS,
    check_clone_rate_limit,
    find_clone_by_secret,
    protect_clone_secret,
    release_clone_cap_slot,
    check_clone_caps,
    normalize_clone_owner_id,
    try_reserve_clone_cap_slot,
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
    purge_clone_runtime_and_data,
)
cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb
cloneuserdb = mongodb.cloneuserdb

async def _userbot_clone_cmd_blocked(client, message) -> bool:
    """Return True (and stay silent) when a non-owner sends clone management commands to a Userbot."""
    uid = message.from_user.id if message.from_user else 0
    if uid and (uid == int(OWNER_ID) or uid in SUDOERS):
        return False
    bot_me = await safe_get_me(client)
    if not bot_me:
        return True
    if not is_userbot_me(bot_me):
        return False
    if not uid:
        return True
    if uid == bot_me.id:
        return False
    from nexichat.mplugin.helpers import is_owner
    return not await is_owner(bot_me.id, uid, kind="id")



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
            logger.debug("suppressed error in %s", __name__, exc_info=True)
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
    _tok_bid_str = str(bot_token or "").split(":", 1)[0].strip()
    _op_lock_key = f"bot_id:{_tok_bid_str}" if _tok_bid_str.isdigit() else f"bot:{token_hash}"
    async with CLONE_OP_LOCKS.acquire(_op_lock_key):
      try:
          existing_bot = await find_clone_by_secret(clonebotdb, bot_token, field="token", hash_field="token_hash")
      except Exception as _pre_err:
          logger.warning("Pre-start mplugin clone token lookup failed (fail-closed): %s", _pre_err)
          return await safe_edit_text(mi, "⚠️ **Unable to verify bot ownership right now. Please retry shortly.**", fallback_message=message)
      if existing_bot and not is_priv and normalize_clone_owner_id(existing_bot.get("user_id")) not in (None, int(user_id)):
          return await safe_edit_text(mi, "⛔ **This bot token is already registered to another owner.**", fallback_message=message)
      if existing_bot and existing_bot.get("bot_id") in CLONE_CLIENTS:
          return await safe_edit_text(mi, "**🤖 Your bot is already cloned and running ✅**", fallback_message=message)
      _pre_by_id = None
      if _tok_bid_str.isdigit():
          try:
              _pre_by_id = await asyncio.wait_for(clonebotdb.find_one({"bot_id": int(_tok_bid_str)}), timeout=8.0)
          except Exception as _pre_id_err:
              logger.warning("Pre-start mplugin clone bot_id lookup failed (fail-closed): %s", _pre_id_err)
              return await safe_edit_text(mi, "⚠️ **Unable to verify bot ownership right now. Please retry shortly.**", fallback_message=message)
          if _pre_by_id and normalize_clone_owner_id(_pre_by_id.get("user_id")) not in (None, int(user_id)) and not is_priv:
              return await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
      ok_cap, cap_msg, bot_cap_reserved = await try_reserve_clone_cap_slot(
          clonebotdb, user_id, kind="bot", is_privileged=is_priv, skip_reservation=bool(existing_bot or _pre_by_id), check_caps_fn=check_clone_caps
      )
      if not ok_cap:
          return await safe_edit_text(mi, cap_msg, fallback_message=message)

      ai = None
      bot = None
      registered = False
      try:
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
            from nexichat.storage_engine.instance_lease import instance_leader_lease
            if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
                return await safe_edit_text(mi, "⚠️ **This worker is in standby (leader lease fenced). Please retry in a moment.**", fallback_message=message)
            await asyncio.wait_for(ai.start(), timeout=25.0)
            bot = await safe_get_me(ai)
            if not bot or not getattr(bot, "is_bot", True):
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                return await safe_edit_text(mi, "❌ **Invalid bot account. Only Telegram bot tokens are allowed here.**", fallback_message=message)

            bot_id = bot.id
            existing_by_id = await asyncio.wait_for(clonebotdb.find_one({"bot_id": bot_id}), timeout=8.0)
            if existing_by_id and normalize_clone_owner_id(existing_by_id.get("user_id")) not in (None, int(user_id)) and not is_priv:
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed stop error on unauthorized clone", exc_info=True)
                return await safe_edit_text(mi, "🔒 **This bot is already registered by another user.**", fallback_message=message)
            try:
                await asyncio.wait_for(ai.set_bot_commands(_clone_commands()), timeout=10.0)
            except Exception as cmd_err:
                logging.debug(f"set_bot_commands skipped for @{getattr(bot, 'username', None)}: {cmd_err}")
        except (AccessTokenExpired, AccessTokenInvalid):
            if ai:
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
            return await safe_edit_text(mi, "**Invalid bot token. Please provide a valid one.**", fallback_message=message)
        except Exception as e:
            if ai:
                try:
                    await asyncio.wait_for(ai.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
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
            prev_doc = dict(existing_by_id) if isinstance(existing_by_id, dict) else (dict(existing_bot) if isinstance(existing_bot, dict) else None)
            await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": details}, upsert=True), timeout=8.0)
            try:
                await save_clonebot_owner(bot.id, user_id)
            except Exception:
                try:
                    if prev_doc is not None:
                        prev_clean = {k: v for k, v in prev_doc.items() if k != "_id"}
                        await asyncio.wait_for(clonebotdb.update_one({"bot_id": bot.id}, {"$set": prev_clean}, upsert=True), timeout=6.0)
                    else:
                        await asyncio.wait_for(clonebotdb.delete_one({"bot_id": bot.id}), timeout=6.0)
                except Exception:
                    logger.debug("suppressed mplugin clonebotdb rollback error", exc_info=True)
                raise
            old_bot_cli = CLONE_CLIENTS.get(bot.id)
            if old_bot_cli and old_bot_cli is not ai:
                try:
                    await asyncio.wait_for(old_bot_cli.stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
            CLONES.add(bot.id)
            CLONE_CLIENTS[bot.id] = ai
            registered = True
            mark_clone_online("bot", bot.id)
            _notify_warn = ""
            try:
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
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
            except PeerIdInvalid:
                app_uname = clean_handle(getattr(app, "username", None), "bot")
                _notify_warn = f"\n\n⚠️ __Owner notification skipped: please start @{app_uname} from owner ID.__"
            except Exception as _notify_err:
                logger.warning("Post-registration mplugin clone notification warning (clone is running): %s", _notify_err)
                _notify_warn = "\n\n⚠️ __Non-fatal: owner/archive notification failed, but your clone is active and running.__"

            await safe_edit_text(
                mi,
                f"**Bot @{bot_uname} has been successfully cloned and started ✅.**\n"
                f"**Remove clone by :-** `/delclone`\n**Check your cloned bots by :-** `/cloned`{_notify_warn}",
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
      finally:
        if bot_cap_reserved:
          await release_clone_cap_slot("bot", user_id)
        if ai and not registered:
          try:
            await asyncio.wait_for(ai.stop(), timeout=5.0)
          except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)


async def _enforce_clone_dm_only(message, cmd_label: str) -> bool:
    """R2-3: Enforce Private DM-only for sensitive clone management/listing commands without parsing or echoing args."""
    _ctype = getattr(getattr(message, "chat", None), "type", None)
    _is_priv = (_ctype == ChatType.PRIVATE) or (isinstance(_ctype, str) and _ctype.strip().lower() in ("private", "chattype.private"))
    if not _is_priv:
        try:
            await message.delete()
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
        await safe_reply_text(
            message,
            f"🔒 **Security Alert:** Please use `{cmd_label}` ONLY in Private DM (Inbox), never in a group!",
            quote=False,
        )
        return True
    return False


@Client.on_message(filters.command("cloned"))
async def list_cloned_bots(client, message):
    if await _enforce_clone_dm_only(message, "/cloned"):
        return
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
    if await _enforce_clone_dm_only(message, "/delclone"):
        return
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


        deleted_token_msg = False
        if ":" in bot_token and bot_token.split(":", 1)[0].isdigit():
            deleted_token_msg = await scrub_credential_message(message, also_scrub_reply=False)
        ok = None
        if deleted_token_msg:
            try:
                ok = await safe_send_message(client, message.chat.id, "**Checking the cloned bot...**")
            except TypeError:
                ok = None
        if ok is None:
            ok = await safe_reply_text(message, "**Checking the cloned bot...**")

        cloned_bot = await find_clone_by_secret(clonebotdb, bot_token)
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
                return await safe_edit_text(ok, "❌ **No matching clone found that you are authorized to delete.**", fallback_message=message)

            bid = cloned_bot.get("bot_id")
            _del_filter = (
                None
                if bid is not None
                else (
                    {"_id": cloned_bot["_id"]}
                    if cloned_bot.get("_id") is not None
                    else ({"token_hash": cloned_bot["token_hash"]} if cloned_bot.get("token_hash") else None)
                )
            )
            purge_res = await purge_clone_runtime_and_data("bot", bid, stop_client=True, delete_db_record=True, fallback_filter=_del_filter, db_coll=clonebotdb, delete_owner_fn=delete_clone_owner)
            if purge_res.get("refused") or purge_res.get("stop_failed") or purge_res.get("errors"):
                _err_txt = ", ".join(str(x) for x in (purge_res.get("errors") or ["failed"]))
                return await safe_edit_text(
                    ok,
                    f"⚠️ **Could not cleanly stop/remove cloned bot:** `{escape_code(_err_txt)}`",
                    fallback_message=message,
                )

            await safe_edit_text(
                ok,
                "**🤖 Your cloned bot has been stopped and removed from the database ✅**",
                fallback_message=message,
            )
        else:
            await safe_edit_text(ok, "❌ **No matching clone found that you are authorized to delete.**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        await safe_reply_text(message, f"**An error occurred while deleting the cloned bot:** `{escape_code(redact_secrets(str(e)))}`")


@Client.on_message(filters.command(["delallclone", "delallclones"]))
async def delete_all_cloned_bots(client, message):
    if await _enforce_clone_dm_only(message, "/delallclone"):
        return
    if await _userbot_clone_cmd_blocked(client, message):
        return
    if not message.from_user or message.from_user.id != int(OWNER_ID):
        return
    a = None
    try:
        from nexichat.modules.clones.clone import _purge_all_clones_of_kind
        a = await safe_reply_text(message, "**Stopping and deleting all cloned bots...**")
        rep = await _purge_all_clones_of_kind("bot", coll=clonebotdb, owner_coll=cloneownerdb, stats_dict=CLONE_STATS)
        if rep["failed"] or rep["errors"]:
            await safe_edit_text(
                a,
                f"⚠️ **Cloned bots teardown finished with warnings:** purged `{rep['purged']}/{rep['total']}`, failed `{rep['failed']}`.",
                fallback_message=message,
            )
        else:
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
            "📱 **ʜᴏᴡ ᴛᴏ ɢᴇᴛ sᴇssɪᴏɴ (Local Only):**\n"
            "1. Run `python3 scripts/generate_session.py` locally on your own PC or Termux.\n"
            "⚠️ **NEVER share or paste your session string into any third-party bot or chat — it grants full account access!**\n\n"
            "🚀 **ᴄᴏᴍᴍᴀɴᴅ ᴜsᴀɢᴇ:**\n"
            "`/idclone <your_pyrogram_v2_string_session>`\n\n"
            "🔒 __Your session is encrypted in database & immediately deleted from chat history for your security!__",
        )

    # Privacy & Security: Immediately attempt to delete the message (and replied-to session) (S2-1)
    await scrub_credential_message(message)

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
    id_cap_reserved = False
    try:
      async with CLONE_OP_LOCKS.acquire(f"id:{session_hash}"):
        from nexichat.modules.clones.clone import USER_CLONES

        existing_session_doc = await find_clone_by_secret(cloneuserdb, session_string, field="session", hash_field="session_hash")
        ok_cap, cap_msg, id_cap_reserved = await try_reserve_clone_cap_slot(
            cloneuserdb, user_id, kind="id", is_privileged=is_priv, skip_reservation=bool(existing_session_doc), check_caps_fn=check_clone_caps
        )
        if not ok_cap:
            return await safe_edit_text(mi, cap_msg, fallback_message=message)
        if existing_session_doc and not is_priv and normalize_clone_owner_id(existing_session_doc.get("cloned_by")) not in (None, int(user_id)):
            return await safe_edit_text(mi, "⛔ **This session is already registered to another owner.**", fallback_message=message)
        _pre_stopped_old = None
        if existing_session_doc and existing_session_doc.get("session_hash") == session_hash:
            old_uid = existing_session_doc.get("user_id")
            if old_uid and old_uid in USER_CLONES:
                _pre_stopped_old = (old_uid, USER_CLONES[old_uid])
                try:
                    await asyncio.wait_for(USER_CLONES[old_uid].stop(), timeout=5.0)
                except Exception:
                    logger.debug("suppressed error in %s", __name__, exc_info=True)
                USER_CLONES.pop(old_uid, None)

        user_client = Client(
            name=f"user_{user_id}_{int(asyncio.get_running_loop().time())}",
            api_id=API_ID,
            api_hash=API_HASH,
            session_string=session_string,
            plugins={"root": "nexichat/mplugin"},
            workers=safe_env_int("CLONE_PYROGRAM_WORKERS", 8, low=1, high=12),
            in_memory=True,
        )
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        if not instance_leader_lease.check_fencing_token(expected_token=instance_leader_lease.fencing_token):
            return await safe_edit_text(mi, "⚠️ **This worker is in standby (leader lease fenced). Please retry in a moment.**", fallback_message=message)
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

        existing_by_uid = await asyncio.wait_for(cloneuserdb.find_one({"user_id": me.id}), timeout=8.0)
        if existing_by_uid and not is_priv and normalize_clone_owner_id(existing_by_uid.get("cloned_by")) not in (None, int(user_id)):
            try:
                await asyncio.wait_for(user_client.stop(), timeout=5.0)
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
            return await safe_edit_text(mi, "⛔ **This Telegram ID is already registered to another owner.**", fallback_message=message)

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
        prev_id_doc = dict(existing_by_uid) if isinstance(existing_by_uid, dict) else (dict(existing_session_doc) if isinstance(existing_session_doc, dict) else None)
        try:
            await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": details}, upsert=True), timeout=8.0)
            await save_idclonebot_owner(me.id, user_id)
        except Exception:
            try:
                if prev_id_doc is not None:
                    prev_clean = {k: v for k, v in prev_id_doc.items() if k != "_id"}
                    await asyncio.wait_for(cloneuserdb.update_one({"user_id": me.id}, {"$set": prev_clean}, upsert=True), timeout=6.0)
                else:
                    await asyncio.wait_for(cloneuserdb.delete_one({"user_id": me.id}), timeout=6.0)
            except Exception:
                logger.debug("suppressed mplugin cloneuserdb rollback error", exc_info=True)
            if _pre_stopped_old is not None:
                _rb_uid, _rb_cli = _pre_stopped_old
                try:
                    await asyncio.wait_for(_rb_cli.start(), timeout=10.0)
                    USER_CLONES[_rb_uid] = _rb_cli
                except Exception:
                    logger.debug("suppressed mplugin pre-stopped id clone restart rollback error", exc_info=True)
            raise
        old_client = USER_CLONES.pop(me.id, None)
        if old_client and old_client is not user_client:
            try:
                await asyncio.wait_for(old_client.stop(), timeout=5.0)
            except Exception:
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        USER_CLONES[me.id] = user_client
        user_client_registered = True
        mark_clone_online("id", me.id)
        try:
            from nexichat.healing.userbot_shield import userbot_shield
            userbot_shield.register_session_start(me.id)
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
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
            logger.debug("suppressed error in %s", __name__, exc_info=True)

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
                logger.debug("suppressed error in %s", __name__, exc_info=True)
        err_msg = str(e)
        if "session" in err_msg.lower() or "base64" in err_msg.lower() or "codec" in err_msg.lower():
            err_msg = "Invalid Pyrogram v2 string session format. Ensure you generated a Pyrogram v2 session."
        await safe_edit_text(
            mi,
            f"❌ **Failed to start ID Clone:**\n`{escape_code(redact_secrets(err_msg))}`\n\n**Contact @Villanns for support.**",
            fallback_message=message,
        )
    finally:
        if id_cap_reserved:
            await release_clone_cap_slot("id", user_id)


@Client.on_message(filters.command(["delidclone", "deleteidclone", "delid", "removeidclone"]))
async def del_id_clone_txt(client, message):
    if await _enforce_clone_dm_only(message, "/delidclone"):
        return
    if await _userbot_clone_cmd_blocked(client, message):
        return
    """Stop and delete a user ID clone."""
    if not message.from_user:
        return await safe_reply_text(message, "❌ **Anonymous accounts cannot delete ID clones.**")
    try:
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
                        logger.debug("suppressed error in %s", __name__, exc_info=True)
                doc = await find_clone_by_secret(cloneuserdb, arg, field="session", hash_field="session_hash")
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
            return await safe_reply_text(message, "❌ **No matching clone found that you are authorized to delete.**")

        if user_id != int(OWNER_ID) and user_id != clone_doc.get("cloned_by") and user_id != clone_doc.get("user_id"):
            return await safe_reply_text(message, "❌ **No matching clone found that you are authorized to delete.**")

        uid = clone_doc["user_id"]
        purge_res = await purge_clone_runtime_and_data("id", uid, stop_client=True, delete_db_record=True, db_coll=cloneuserdb, delete_owner_fn=delete_clone_owner)
        if purge_res.get("refused") or purge_res.get("stop_failed") or purge_res.get("errors"):
            _err_txt = ", ".join(str(x) for x in (purge_res.get("errors") or ["failed"]))
            return await safe_reply_text(
                message,
                f"⚠️ **Could not cleanly stop/remove ID Clone `{uid}`:** `{escape_code(_err_txt)}`",
            )

        await safe_reply_text(
            message,
            f"✅ **ID Clone for {escape_md(clone_doc.get('name', str(uid)))} (`{uid}`) has been successfully stopped and removed!**",
        )
    except Exception as e:
        logging.error("Error deleting ID clone: %s", redact_secrets(str(e)))
        await safe_reply_text(message, f"❌ **Error while deleting ID clone:** `{escape_code(redact_secrets(str(e)))}`")


@Client.on_message(filters.command(["idclones", "idcloned", "myidclones"]))
async def list_id_clones(client, message):
    if await _enforce_clone_dm_only(message, "/idclones"):
        return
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


@Client.on_message(filters.command("delallidclone"))
async def delete_all_user_clones_cmd(client, message):
    """Owner command: Stop and remove all ID clones via unified per-clone purge."""
    if await _enforce_clone_dm_only(message, "/delallidclone"):
        return
    if await _userbot_clone_cmd_blocked(client, message):
        return
    if not message.from_user or message.from_user.id != int(OWNER_ID):
        return
    msg = None
    try:
        from nexichat.modules.clones.clone import _purge_all_clones_of_kind
        msg = await safe_reply_text(message, "⏳ **Stopping and deleting all ID clones...**")
        rep = await _purge_all_clones_of_kind("id", coll=cloneuserdb, owner_coll=cloneownerdb, stats_dict=CLONE_STATS)
        if rep["failed"] or rep["errors"]:
            await safe_edit_text(
                msg,
                f"⚠️ **ID clones teardown finished with warnings:** purged `{rep['purged']}/{rep['total']}`, failed `{rep['failed']}`.",
                fallback_message=message,
            )
        else:
            await safe_edit_text(msg, "✅ **All ID clones have been stopped and deleted successfully!**", fallback_message=message)
    except Exception as e:
        logging.exception(e)
        if msg:
            await safe_edit_text(msg, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`", fallback_message=message)
        else:
            await safe_reply_text(message, f"❌ **Error deleting all ID clones:** `{escape_code(redact_secrets(str(e)))}`")
