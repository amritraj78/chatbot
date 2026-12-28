from typing import Optional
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
  Ye file bot ke private chat users ko track aur save karti hai MongoDB aur
  Telegram Database Channel me.

Kaise kaam karta hai?
  1. Jab koi naya user bot ko private me start karta hai, add_served_user() use
     database me record karta hai aur Telegram channel par user details log karta hai.
  2. Broadcast (Gcast) ke time get_served_users() se sare users fetch kiye jaate hain.
================================================================================
"""

import asyncio
import logging
from nexichat import db

logger = logging.getLogger(__name__)
from nexichat.utils.cache_utils import BoundedDict as _BoundedDict, stable_method_id
from nexichat.utils.tg_compat import is_userbot_me

usersdb = db.users
_SEEN_SERVED_USERS: _BoundedDict = _BoundedDict(max_size=5000)
_SEEN_DM_USERS: _BoundedDict = _BoundedDict(max_size=5000)


def _users_tok():
    return (getattr(usersdb, 'name', 'users'), stable_method_id(usersdb, 'find_one'))


async def is_served_user(user_id: int) -> bool:
    if (_users_tok(), user_id) in _SEEN_SERVED_USERS:
        return True
    try:
        user = await asyncio.wait_for(usersdb.find_one({"user_id": user_id}), timeout=6.0)
        if user:
            _SEEN_SERVED_USERS[(_users_tok(), user_id)] = True
            if user.get("dm_started") is not False:
                _SEEN_DM_USERS[(_users_tok(), user_id)] = True
        return bool(user)
    except Exception:
        return False


async def get_served_users(*, dm_only: bool = False, max_items: Optional[int] = 10000) -> list:
    if max_items is not None and int(max_items) <= 0:
        raise ValueError("max_items must be a positive integer or None")
    try:
        users_list = []
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        async def _drain_users():
            async for user in usersdb.find(filt):
                if max_items is not None and len(users_list) >= max_items:
                    logger.warning("get_served_users truncated at max_items=%s; pass max_items=None for full scan", max_items)
                    break
                users_list.append(user)

        await asyncio.wait_for(_drain_users(), timeout=15.0)
        return users_list
    except Exception:
        return []


async def count_served_users(*, dm_only: bool = False) -> int:
    """Fast count of served users without loading up to 10,000 documents into RAM."""
    try:
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        if hasattr(usersdb, "count_documents"):
            return int(await asyncio.wait_for(usersdb.count_documents(filt), timeout=8.0))
        return len(await get_served_users(dm_only=dm_only))
    except Exception:
        return 0


async def add_served_user(user_id: int, client=None, user=None, *, is_dm: bool = True):
    if not user_id:
        return None
    db_tok = _users_tok()
    if (not is_dm and (db_tok, user_id) in _SEEN_SERVED_USERS) or (is_dm and (db_tok, user_id) in _SEEN_DM_USERS):
        return None
    try:
        is_served = await is_served_user(user_id)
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
        _SEEN_SERVED_USERS[(db_tok, user_id)] = True
        if is_dm:
            _SEEN_DM_USERS[(db_tok, user_id)] = True
        if not is_served and client and user and not is_userbot_me(getattr(client, "me", None)):
            try:
                from nexichat.database.telegram_db import log_user_to_telegram
                await asyncio.wait_for(log_user_to_telegram(client, user), timeout=5.0)
            except Exception:
                pass
        return res
    except Exception:
        return None


async def remove_served_user(user_id: int) -> None:
    """Remove a blocked/deactivated user cleanly from served_users."""
    try:
        await asyncio.wait_for(usersdb.delete_many({"user_id": user_id}), timeout=6.0)
    except Exception:
        pass
    finally:
        _SEEN_SERVED_USERS.pop((_users_tok(), user_id), None)
        _SEEN_DM_USERS.pop((_users_tok(), user_id), None)
