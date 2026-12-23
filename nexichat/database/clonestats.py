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
  Ye file Cloned Bots ke users aur chats ko separately isolate karke store karti hai.

Kaise kaam karta hai?
  1. Har clone bot ka apna alag collection banta hai `{bot_id}_users` aur `{bot_id}_chats`.
  2. Isse main bot aur cloned bots ka database mix nahi hota.
================================================================================
"""

from nexichat.utils.cache_utils import stable_method_id
import asyncio
from nexichat import db as mongodb
from nexichat.utils.tg_compat import is_userbot_me

cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb
_SEEN_SERVED_CUSERS: set = set()
_SEEN_DM_CUSERS: set = set()
_SEEN_SERVED_CCHATS: set = set()


def _cap_cseen(s: set, cap: int = 5000) -> None:
    if len(s) > cap:
        s.clear()


def get_bot_users_collection(bot_id):
    if bot_id is None:
        raise ValueError("bot_id cannot be None")
    from nexichat import db as mongodb
    return mongodb[f"{bot_id}_users"]


def get_bot_chats_collection(bot_id):
    if bot_id is None:
        raise ValueError("bot_id cannot be None")
    from nexichat import db as mongodb
    return mongodb[f"{bot_id}_chats"]


async def is_served_cuser(bot_id, user_id: int) -> bool:
    if bot_id is None:
        return False
    try:
        usersdb = get_bot_users_collection(bot_id)
        ckey = (id(usersdb), stable_method_id(usersdb, "find_one"), bot_id, user_id)
        if ckey in _SEEN_SERVED_CUSERS:
            return True
        user = await asyncio.wait_for(usersdb.find_one({"user_id": user_id}), timeout=6.0)
        if user:
            _cap_cseen(_SEEN_SERVED_CUSERS)
            _SEEN_SERVED_CUSERS.add(ckey)
            if user.get("dm_started") is not False:
                _cap_cseen(_SEEN_DM_CUSERS)
                _SEEN_DM_CUSERS.add(ckey)
        return bool(user)
    except Exception:
        return False


async def add_served_cuser(bot_id, user_id: int, client=None, user=None, *, is_dm: bool = True):
    if bot_id is None or not user_id:
        return None
    try:
        usersdb = get_bot_users_collection(bot_id)
        ckey = (id(usersdb), stable_method_id(usersdb, "find_one"), bot_id, user_id)
        if (not is_dm and ckey in _SEEN_SERVED_CUSERS) or (is_dm and ckey in _SEEN_DM_CUSERS):
            return None
        is_served = await is_served_cuser(bot_id, user_id)
        if is_served and not is_dm:
            return None
        update_doc = {"$set": {"user_id": user_id, "dm_started": True}} if is_dm else {
            "$set": {"user_id": user_id},
            "$setOnInsert": {"dm_started": False},
        }
        res = await asyncio.wait_for(
            usersdb.update_one(
                {"user_id": user_id},
                update_doc,
                upsert=True,
            ),
            timeout=6.0,
        )
        _cap_cseen(_SEEN_SERVED_CUSERS)
        _SEEN_SERVED_CUSERS.add(ckey)
        if is_dm:
            _cap_cseen(_SEEN_DM_CUSERS)
            _SEEN_DM_CUSERS.add(ckey)
        if not is_served and client and user and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_user_to_telegram
                await asyncio.wait_for(log_user_to_telegram(client, user), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def get_served_cusers(bot_id, *, dm_only: bool = False) -> list:
    if bot_id is None:
        return []
    try:
        usersdb = get_bot_users_collection(bot_id)
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        return await asyncio.wait_for(usersdb.find(filt).to_list(length=10000), timeout=10.0)
    except Exception:
        return []


async def count_served_cusers(bot_id, *, dm_only: bool = False) -> int:
    """Fast O(1)/index count of served clone users without loading up to 10,000 docs into RAM."""
    if bot_id is None:
        return 0
    try:
        usersdb = get_bot_users_collection(bot_id)
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        if hasattr(usersdb, "count_documents"):
            return int(await asyncio.wait_for(usersdb.count_documents(filt), timeout=8.0))
        return len(await get_served_cusers(bot_id, dm_only=dm_only))
    except Exception:
        return 0


async def is_served_cchat(bot_id, chat_id: int) -> bool:
    if bot_id is None:
        return False
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        ckey = (id(chatsdb), stable_method_id(chatsdb, "find_one"), bot_id, chat_id)
        if ckey in _SEEN_SERVED_CCHATS:
            return True
        chat = await asyncio.wait_for(chatsdb.find_one({"chat_id": chat_id}), timeout=6.0)
        if chat:
            _cap_cseen(_SEEN_SERVED_CCHATS)
            _SEEN_SERVED_CCHATS.add(ckey)
        return bool(chat)
    except Exception:
        return False


async def add_served_cchat(bot_id, chat_id: int, client=None, chat=None):
    if bot_id is None or not chat_id:
        return None
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        ckey = (id(chatsdb), stable_method_id(chatsdb, "find_one"), bot_id, chat_id)
        if ckey in _SEEN_SERVED_CCHATS:
            return None
        is_served = await is_served_cchat(bot_id, chat_id)
        if is_served:
            return None
        res = await asyncio.wait_for(
            chatsdb.update_one(
                {"chat_id": chat_id},
                {"$set": {"chat_id": chat_id}},
                upsert=True,
            ),
            timeout=6.0,
        )
        _cap_cseen(_SEEN_SERVED_CCHATS)
        _SEEN_SERVED_CCHATS.add(ckey)
        if client and chat and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_chat_to_telegram
                await asyncio.wait_for(log_chat_to_telegram(client, chat), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def get_served_cchats(bot_id) -> list:
    if bot_id is None:
        return []
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        return await asyncio.wait_for(chatsdb.find({"chat_id": {"$lt": 0}}).to_list(length=10000), timeout=10.0)
    except Exception:
        return []


async def count_served_cchats(bot_id) -> int:
    """Fast O(1)/index count of served clone chats without loading up to 10,000 docs into RAM."""
    if bot_id is None:
        return 0
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        if hasattr(chatsdb, "count_documents"):
            return int(await asyncio.wait_for(chatsdb.count_documents({"chat_id": {"$lt": 0}}), timeout=8.0))
        return len(await get_served_cchats(bot_id))
    except Exception:
        return 0


async def remove_served_cuser(bot_id, user_id: int) -> None:
    """Remove a blocked/deactivated user cleanly from a clone's served_users collection."""
    if bot_id is None or not user_id:
        return
    try:
        usersdb = get_bot_users_collection(bot_id)
        for s in (_SEEN_SERVED_CUSERS, _SEEN_DM_CUSERS):
            for k in [k for k in s if k[2] == bot_id and k[3] == user_id]:
                s.discard(k)
        await asyncio.wait_for(usersdb.delete_one({"user_id": user_id}), timeout=6.0)
    except Exception:
        pass


async def remove_served_cchat(bot_id, chat_id: int) -> None:
    """Remove a dead/kicked group cleanly from a clone's served_chats collection."""
    if bot_id is None or not chat_id:
        return
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        for k in [k for k in _SEEN_SERVED_CCHATS if k[2] == bot_id and k[3] == chat_id]:
            _SEEN_SERVED_CCHATS.discard(k)
        await asyncio.wait_for(chatsdb.delete_many({"chat_id": chat_id}), timeout=6.0)
    except Exception:
        pass
