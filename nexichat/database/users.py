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
from nexichat import db
from nexichat.utils.tg_compat import is_userbot_me

usersdb = db.users
_SEEN_SERVED_USERS: set = set()
_SEEN_DM_USERS: set = set()


def _cap_seen_set(s: set, cap: int = 5000) -> None:
    if len(s) > cap:
        s.clear()


async def is_served_user(user_id: int) -> bool:
    if (id(usersdb), user_id) in _SEEN_SERVED_USERS:
        return True
    try:
        user = await asyncio.wait_for(usersdb.find_one({"user_id": user_id}), timeout=6.0)
        if user:
            _cap_seen_set(_SEEN_SERVED_USERS)
            _SEEN_SERVED_USERS.add((id(usersdb), user_id))
            if user.get("dm_started") is not False:
                _cap_seen_set(_SEEN_DM_USERS)
                _SEEN_DM_USERS.add((id(usersdb), user_id))
        return bool(user)
    except Exception:
        return False


async def get_served_users(*, dm_only: bool = False) -> list:
    try:
        users_list = []
        filt = {"user_id": {"$gt": 0}, "dm_started": {"$ne": False}} if dm_only else {"user_id": {"$gt": 0}}
        async def _drain_users():
            async for user in usersdb.find(filt):
                users_list.append(user)
                if len(users_list) >= 10000:
                    break

        await asyncio.wait_for(_drain_users(), timeout=10.0)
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
    db_tok = id(usersdb)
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
        _cap_seen_set(_SEEN_SERVED_USERS)
        _SEEN_SERVED_USERS.add((db_tok, user_id))
        if is_dm:
            _cap_seen_set(_SEEN_DM_USERS)
            _SEEN_DM_USERS.add((db_tok, user_id))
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
    _SEEN_SERVED_USERS.discard((id(usersdb), user_id))
    _SEEN_DM_USERS.discard((id(usersdb), user_id))
    try:
        await asyncio.wait_for(usersdb.delete_one({"user_id": user_id}), timeout=6.0)
    except Exception:
        pass
