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

from nexichat import db as mongodb

cloneownerdb = mongodb.clone_owners
clonebotdb = mongodb.clonebotdb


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
        user = await usersdb.find_one({"user_id": user_id})
        return bool(user)
    except Exception:
        return False


async def add_served_cuser(bot_id, user_id: int, client=None, user=None, *, is_dm: bool = True):
    if bot_id is None or not user_id:
        return None
    try:
        usersdb = get_bot_users_collection(bot_id)
        is_served = await is_served_cuser(bot_id, user_id)
        if is_served and not is_dm:
            return None
        update_doc = {"$set": {"user_id": user_id, "dm_started": True}} if is_dm else {
            "$set": {"user_id": user_id},
            "$setOnInsert": {"dm_started": False},
        }
        res = await usersdb.update_one(
            {"user_id": user_id},
            update_doc,
            upsert=True,
        )
        if not is_served and client and user:
            try:
                from nexichat.database.telegram_db import log_user_to_telegram
                await log_user_to_telegram(client, user)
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
        return await usersdb.find(filt).to_list(length=10000)
    except Exception:
        return []


async def is_served_cchat(bot_id, chat_id: int) -> bool:
    if bot_id is None:
        return False
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        chat = await chatsdb.find_one({"chat_id": chat_id})
        return bool(chat)
    except Exception:
        return False


async def add_served_cchat(bot_id, chat_id: int, client=None, chat=None):
    if bot_id is None or not chat_id:
        return None
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        is_served = await is_served_cchat(bot_id, chat_id)
        if is_served:
            return None
        res = await chatsdb.update_one(
            {"chat_id": chat_id},
            {"$set": {"chat_id": chat_id}},
            upsert=True,
        )
        if client and chat:
            try:
                from nexichat.database.telegram_db import log_chat_to_telegram
                await log_chat_to_telegram(client, chat)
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
        return await chatsdb.find({"chat_id": {"$lt": 0}}).to_list(length=10000)
    except Exception:
        return []


async def remove_served_cuser(bot_id, user_id: int) -> None:
    """Remove a blocked/deactivated user cleanly from a clone's served_users collection."""
    if bot_id is None or not user_id:
        return
    try:
        usersdb = get_bot_users_collection(bot_id)
        await usersdb.delete_one({"user_id": user_id})
    except Exception:
        pass


async def remove_served_cchat(bot_id, chat_id: int) -> None:
    """Remove a dead/kicked group cleanly from a clone's served_chats collection."""
    if bot_id is None or not chat_id:
        return
    try:
        chatsdb = get_bot_chats_collection(bot_id)
        await chatsdb.delete_many({"chat_id": chat_id})
    except Exception:
        pass
