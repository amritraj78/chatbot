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

from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, stable_method_id
import asyncio
import logging
from typing import Optional
from nexichat import db as mongodb

logger = logging.getLogger(__name__)
from nexichat.utils.tg_compat import is_userbot_me

cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb
_SEEN_SERVED_CUSERS: _BoundedDict = _BoundedDict(max_size=5000)
_SEEN_DM_CUSERS: _BoundedDict = _BoundedDict(max_size=5000)
_SEEN_SERVED_CCHATS: _BoundedDict = _BoundedDict(max_size=5000)
_INDEXED_CLONE_COLS: set = set()


async def _ensure_clone_col_index(coll, field: str) -> None:
    key = (getattr(coll, "name", id(coll)), field)
    if key in _INDEXED_CLONE_COLS:
        return
    if not hasattr(coll, "create_index"):
        _INDEXED_CLONE_COLS.add(key)
        return
    indexed = False
    try:
        await asyncio.wait_for(coll.create_index([(field, 1)], unique=True, background=True), timeout=4.0)
        indexed = True
    except Exception:
        try:
            await asyncio.wait_for(coll.create_index([(field, 1)], background=True), timeout=4.0)
            indexed = True
        except Exception:
            pass
    if indexed:
        _INDEXED_CLONE_COLS.add(key)


async def drop_clone_stats_collections(bot_id) -> bool:
    """Drop per-clone users/chats collections when a clone is deleted (U4-9)."""
    if bot_id is None:
        return False
    dropped = False
    for getter in (get_bot_users_collection, get_bot_chats_collection):
        try:
            coll = getter(bot_id)
            if hasattr(coll, "drop"):
                res = coll.drop()
                if asyncio.iscoroutine(res) or hasattr(res, "__await__"):
                    await asyncio.wait_for(res, timeout=6.0)
                dropped = True
            elif hasattr(coll, "delete_many"):
                await asyncio.wait_for(coll.delete_many({}), timeout=6.0)
                dropped = True
            _INDEXED_CLONE_COLS.discard((getattr(coll, "name", id(coll)), "user_id"))
            _INDEXED_CLONE_COLS.discard((getattr(coll, "name", id(coll)), "chat_id"))
        except Exception:
            pass
    return dropped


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
        ckey = (getattr(usersdb, 'name', ''), stable_method_id(usersdb, "find_one"), bot_id, user_id)
        if ckey in _SEEN_SERVED_CUSERS:
            return True
        user = await asyncio.wait_for(usersdb.find_one({"user_id": user_id}), timeout=6.0)
        if user:
            _SEEN_SERVED_CUSERS[ckey] = True
            if user.get("dm_started") is not False:
                _SEEN_DM_CUSERS[ckey] = True
        return bool(user)
    except Exception:
        return False


async def add_served_cuser(bot_id, user_id: int, client=None, user=None, *, is_dm: bool = True):
    if bot_id is None or not user_id:
        return None
    try:
        usersdb = get_bot_users_collection(bot_id)
        ckey = (getattr(usersdb, 'name', ''), stable_method_id(usersdb, "find_one"), bot_id, user_id)
        if (not is_dm and ckey in _SEEN_SERVED_CUSERS) or (is_dm and ckey in _SEEN_DM_CUSERS):
            return None
        is_served = await is_served_cuser(bot_id, user_id)
        if is_served and not is_dm:
            return None
        update_doc = {"$set": {"user_id": user_id, "dm_started": True}} if is_dm else {
            "$set": {"user_id": user_id},
            "$setOnInsert": {"dm_started": False},
        }
        await _ensure_clone_col_index(usersdb, "user_id")
        res = await asyncio.wait_for(
            usersdb.update_one(
                {"user_id": user_id},
                update_doc,
                upsert=True,
            ),
            timeout=6.0,
        )
        _SEEN_SERVED_CUSERS[ckey] = True
        if is_dm:
            _SEEN_DM_CUSERS[ckey] = True
        if not is_served and client and user and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_user_to_telegram
                await asyncio.wait_for(log_user_to_telegram(client, user), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def get_served_cusers(bot_id, *, dm_only: bool = False, max_items: Optional[int] = 10000) -> list:
    if max_items is not None and int(max_items) <= 0:
        raise ValueError("max_items must be a positive integer or None")
    if bot_id is None:
        return []
    try:
        usersdb = get_bot_users_collection(bot_id)
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        fetch_len = None if max_items is None else int(max_items) + 1
        rows = list(await asyncio.wait_for(usersdb.find(filt).to_list(length=fetch_len), timeout=10.0))
        if max_items is not None and len(rows) > max_items:
            logger.warning("get_served_cusers(%s) truncated at max_items=%s; pass max_items=None for full scan", bot_id, max_items)
            return rows[:max_items]
        return rows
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
        ckey = (getattr(chatsdb, 'name', ''), stable_method_id(chatsdb, "find_one"), bot_id, chat_id)
        if ckey in _SEEN_SERVED_CCHATS:
            return True
        chat = await asyncio.wait_for(chatsdb.find_one({"chat_id": chat_id}), timeout=6.0)
        if chat:
            _SEEN_SERVED_CCHATS[ckey] = True
        return bool(chat)
    except Exception:
        return False


async def add_served_cchat(bot_id, chat_id: int, client=None, chat=None):
    if bot_id is None or not chat_id:
        return None
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        ckey = (getattr(chatsdb, 'name', ''), stable_method_id(chatsdb, "find_one"), bot_id, chat_id)
        if ckey in _SEEN_SERVED_CCHATS:
            return None
        is_served = await is_served_cchat(bot_id, chat_id)
        if is_served:
            return None
        await _ensure_clone_col_index(chatsdb, "chat_id")
        res = await asyncio.wait_for(
            chatsdb.update_one(
                {"chat_id": chat_id},
                {"$set": {"chat_id": chat_id}},
                upsert=True,
            ),
            timeout=6.0,
        )
        _SEEN_SERVED_CCHATS[ckey] = True
        if client and chat and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_chat_to_telegram
                await asyncio.wait_for(log_chat_to_telegram(client, chat), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def get_served_cchats(bot_id, *, max_items: Optional[int] = 10000) -> list:
    if max_items is not None and int(max_items) <= 0:
        raise ValueError("max_items must be a positive integer or None")
    if bot_id is None:
        return []
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        fetch_len = None if max_items is None else int(max_items) + 1
        rows = list(await asyncio.wait_for(chatsdb.find({"chat_id": {"$lt": 0}}).to_list(length=fetch_len), timeout=10.0))
        if max_items is not None and len(rows) > max_items:
            logger.warning("get_served_cchats(%s) truncated at max_items=%s; pass max_items=None for full scan", bot_id, max_items)
            return rows[:max_items]
        return rows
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
                s.pop(k, None)
        if hasattr(usersdb, "delete_many"):
            await asyncio.wait_for(usersdb.delete_many({"user_id": user_id}), timeout=6.0)
        elif hasattr(usersdb, "delete_one"):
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
            _SEEN_SERVED_CCHATS.pop(k, None)
        if hasattr(chatsdb, "delete_many"):
            await asyncio.wait_for(chatsdb.delete_many({"chat_id": chat_id}), timeout=6.0)
        elif hasattr(chatsdb, "delete_one"):
            await asyncio.wait_for(chatsdb.delete_one({"chat_id": chat_id}), timeout=6.0)
    except Exception:
        pass
