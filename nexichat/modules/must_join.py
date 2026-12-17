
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
  Ye file Force Subscribe (Must Join) feature implement karti hai.

Kaise kaam karta hai?
  1. Private chat me aane wale har naye user ko check karti hai ki usne Updates Channel
     (https://t.me/privatethink) join kiya hai ya nahi.
  2. Agar nahi kiya hai, toh bot user ko prompt karti hai join karne ke liye aur
     message processing stop_propagation() se pause kar deti hai.
================================================================================
"""

import asyncio
import logging
import time
from pyrogram import Client, filters
try:
    from pyrogram import StopPropagation
except ImportError:
    class StopPropagation(Exception):
        pass
from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton, Message
from pyrogram.errors import ChatAdminRequired, UserNotParticipant, ChatWriteForbidden
from nexichat import nexichat as app
from nexichat.core.tg_compat import LIVE_DEFAULT_IMAGE, clean_handle, normalize_peer, safe_reply_text
from config import UPDATE_CHNL as MUST_JOIN, OWNER_ID

logger = logging.getLogger(__name__)
_last_admin_warning = 0


@app.on_message(filters.incoming & filters.private, group=-1)
async def must_join_channel(app: Client, msg: Message):
    global _last_admin_warning
    if not MUST_JOIN or not msg.from_user or (isinstance(getattr(msg.from_user, "is_bot", None), bool) and msg.from_user.is_bot):
        return

    # Don't restrict the bot owner
    if msg.from_user.id == int(OWNER_ID):
        return

    channel_peer = normalize_peer(MUST_JOIN)
    if not channel_peer:
        return

    try:
        try:
            await app.get_chat_member(channel_peer, msg.from_user.id)
        except UserNotParticipant:
            link = None
            if isinstance(channel_peer, str):
                link = f"https://t.me/{channel_peer}"
            else:
                try:
                    chat_info = await app.get_chat(channel_peer)
                    uname = getattr(chat_info, "username", None)
                    inv = getattr(chat_info, "invite_link", None)
                    if inv:
                        link = inv
                    elif uname:
                        link = f"https://t.me/{uname}"
                except Exception:
                    link = None

            if link and link.startswith(("https://", "http://", "tg://")):
                notice_caption = (
                    f"**👋 ʜᴇʟʟᴏ {msg.from_user.mention},**\n\n"
                    f"**ʏᴏᴜ ɴᴇᴇᴅ ᴛᴏ ᴊᴏɪɴ ᴛʜᴇ [ᴄʜᴀɴɴᴇʟ]({link}) ᴛᴏ sᴇɴᴅ ᴍᴇssᴀɢᴇs ɪɴ ᴛʜɪs ʙᴏᴛ.** 🌸"
                )
                join_btn = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("๏ ᴊᴏɪɴ ᴄʜᴀɴɴᴇʟ ๏", url=link)]]
                )
            else:
                notice_caption = (
                    f"**👋 ʜᴇʟʟᴏ {msg.from_user.mention},**\n\n"
                    f"**ʏᴏᴜ ɴᴇᴇᴅ ᴛᴏ ᴊᴏɪɴ ᴏᴜʀ ᴜᴘᴅᴀᴛᴇs ᴄʜᴀɴɴᴇʟ ᴛᴏ sᴇɴᴅ ᴍᴇssᴀɢᴇs ɪɴ ᴛʜɪs ʙᴏᴛ.** 🌸"
                )
                join_btn = None

            try:
                try:
                    await msg.reply_photo(
                        photo=LIVE_DEFAULT_IMAGE,
                        caption=notice_caption,
                        reply_markup=join_btn,
                    )
                except Exception:
                    await safe_reply_text(
                        msg,
                        notice_caption,
                        reply_markup=join_btn,
                        disable_web_page_preview=True,
                        silent_errors=True,
                    )
            except ChatWriteForbidden:
                pass
            except Exception as ex:
                logger.debug(f"Must-join reply notice: {ex}")
            finally:
                try:
                    res = msg.stop_propagation()
                    if asyncio.iscoroutine(res):
                        await res
                except StopPropagation:
                    raise
                except Exception:
                    pass
    except StopPropagation:
        raise
    except ChatAdminRequired:
        now = time.time()
        if now - _last_admin_warning > 1800:
            _last_admin_warning = now
            handle_disp = clean_handle(MUST_JOIN, str(MUST_JOIN))
            logger.warning(f"Bot needs to be promoted as Admin in channel @{handle_disp} for Force Subscribe to verify members.")
            try:
                bot_uname = app.me.username if app.me else (getattr(app, "username", None) or "the bot")
                await app.send_message(
                    int(OWNER_ID),
                    f"⚠️ **[MUST JOIN NOTICE]**\n\n"
                    f"Please promote @{bot_uname} as an **Admin** in your Updates Channel (`{handle_disp}`) "
                    f"so the bot can check if users have joined before chatting! ✨"
                )
            except Exception:
                pass
    except Exception as e:
        logger.debug(f"Must join check notice: {e}")
