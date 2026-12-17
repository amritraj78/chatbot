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
  Ye pooray package (nexichat) ka entry initialization file hai.
  Isme:
  1. Telegram Client (Pyrogram), Logging engine, aur Event loops initialize hote hain.
  2. MongoDB connection setup hota hai; agar MongoDB offline ya missing ho, toh
     fallback In-Memory database activate karta hai taki bot bina crash huye chale.
  3. Sudoers and Clone storage setup hote hain.
================================================================================
"""

import asyncio
try:
    import uvloop
    uvloop.install()
except Exception:
    pass

try:
    _loop = asyncio.get_event_loop()
    if _loop.is_closed():
        raise RuntimeError("loop closed")
except RuntimeError:
    _loop = asyncio.new_event_loop()
    asyncio.set_event_loop(_loop)

import logging
import re
import copy
import time
import config

from pyrogram import Client, filters
from pyrogram.enums import ParseMode

import gc
from logging.handlers import RotatingFileHandler

# Aggressive garbage collection tuning for 512MB RAM Koyeb container
gc.set_threshold(700, 10, 10)
gc.enable()

SUDOERS = filters.user()
CLONE_OWNERS = {}

# Rotating file handler caps logs to 5MB (max 10MB total on disk forever)
_log_handlers = [logging.StreamHandler()]
try:
    _log_handlers.insert(
        0, RotatingFileHandler("log.txt", maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8")
    )
except OSError:
    pass

logging.basicConfig(
    format="[%(asctime)s - %(levelname)s] - %(name)s - %(message)s",
    datefmt="%d-%b-%y %H:%M:%S",
    handlers=_log_handlers,
    level=logging.INFO,
)

logging.getLogger("pyrogram").setLevel(logging.ERROR)
LOGGER = logging.getLogger(__name__)
boot = time.time()

class AwaitableDict(dict):
    def __await__(self):
        async def _coro():
            return self
        return _coro().__await__()

class AwaitableNone:
    def __await__(self):
        async def _coro():
            return None
        return _coro().__await__()
    def __bool__(self):
        return False

class AwaitableResult:
    def __init__(self, val=True):
        self.val = val
    def __await__(self):
        async def _coro():
            return self.val
        return _coro().__await__()

class InMemoryCursor:
    def __init__(self, data):
        self._data = [copy.deepcopy(d) for d in data]

    def limit(self, count: int):
        if isinstance(count, int) and count > 0:
            self._data = self._data[:count]
        return self

    def sort(self, key_or_list, direction: int = 1):
        if isinstance(key_or_list, list) and key_or_list:
            for key, dir_val in reversed(key_or_list):
                self._data.sort(key=lambda d: (d.get(key) is None, d.get(key)), reverse=(dir_val < 0))
        elif isinstance(key_or_list, str):
            rev = (direction < 0) if isinstance(direction, int) else False
            self._data.sort(key=lambda d: (d.get(key_or_list) is None, d.get(key_or_list)), reverse=rev)
        return self

    def __aiter__(self):
        self._iter = iter(self._data)
        return self

    async def __anext__(self):
        try:
            return copy.deepcopy(next(self._iter))
        except StopIteration:
            raise StopAsyncIteration

    async def to_list(self, length=None):
        if isinstance(length, int) and length >= 0:
            return copy.deepcopy(self._data[:length])
        return copy.deepcopy(self._data)

    def __iter__(self):
        return iter(self._data)


class InMemoryCollection:
    def __init__(self):
        self._data = []

    def _matches(self, doc, filt):
        for k, v in filt.items():
            if k == "$or" and isinstance(v, list):
                if not any(self._matches(doc, sub) for sub in v if isinstance(sub, dict)):
                    return False
                continue
            if isinstance(v, dict):
                val = doc.get(k)
                if "$gt" in v:
                    if not isinstance(val, (int, float)) or not (val > v["$gt"]):
                        return False
                if "$lt" in v:
                    if not isinstance(val, (int, float)) or not (val < v["$lt"]):
                        return False
                if "$gte" in v:
                    if not isinstance(val, (int, float)) or not (val >= v["$gte"]):
                        return False
                if "$lte" in v:
                    if not isinstance(val, (int, float)) or not (val <= v["$lte"]):
                        return False
                if "$ne" in v:
                    if val == v["$ne"]:
                        return False
                if "$exists" in v:
                    exists = k in doc
                    if bool(v["$exists"]) != exists:
                        return False
                if "$in" in v:
                    if val not in v["$in"]:
                        return False
                if "$regex" in v:
                    if not isinstance(val, str):
                        return False
                    pattern = v["$regex"]
                    try:
                        if isinstance(pattern, re.Pattern):
                            flags = pattern.flags
                            if "i" in str(v.get("$options", "")):
                                flags |= re.IGNORECASE
                            if not re.search(pattern.pattern, val, flags):
                                return False
                        else:
                            flags = re.IGNORECASE if "i" in str(v.get("$options", "")) else 0
                            if not re.search(pattern, val, flags):
                                return False
                    except re.error:
                        return False
            elif doc.get(k) != v:
                return False
        return True

    def find_one(self, filt=None):
        filt = filt or {}
        for d in self._data:
            if self._matches(d, filt):
                return AwaitableDict(copy.deepcopy(d))
        return AwaitableNone()

    def find(self, filt=None):
        filt = filt or {}
        matched = [copy.deepcopy(d) for d in self._data if self._matches(d, filt)]
        return InMemoryCursor(matched)

    def count_documents(self, filt=None):
        filt = filt or {}
        cnt = sum(1 for d in self._data if self._matches(d, filt))
        return AwaitableResult(cnt)

    def insert_one(self, doc):
        self._data.append(copy.deepcopy(doc))
        return AwaitableResult(True)

    def _apply_update(self, doc, update):
        if "$set" in update:
            doc.update(copy.deepcopy(update["$set"]))
        if "$inc" in update:
            for k, delta in update["$inc"].items():
                doc[k] = (doc.get(k, 0) or 0) + delta
        if "$addToSet" in update:
            for k, val in update["$addToSet"].items():
                cur = doc.get(k)
                if not isinstance(cur, list):
                    cur = []
                items = val.get("$each", [val]) if isinstance(val, dict) and "$each" in val else [val]
                for item in items:
                    if item not in cur:
                        cur.append(copy.deepcopy(item))
                doc[k] = cur
        if "$pull" in update:
            for k, val in update["$pull"].items():
                cur = doc.get(k)
                if isinstance(cur, list):
                    doc[k] = [x for x in cur if x != val]
        if "$push" in update:
            for k, val in update["$push"].items():
                cur = doc.get(k)
                if not isinstance(cur, list):
                    cur = []
                if isinstance(val, dict) and "$each" in val:
                    cur.extend(copy.deepcopy(val["$each"]))
                    sl = val.get("$slice")
                    if isinstance(sl, int) and sl < 0:
                        cur = cur[sl:]
                else:
                    cur.append(copy.deepcopy(val))
                doc[k] = cur

    def update_one(self, filt, update, upsert=False):
        # Handle plain replacement or operator dicts
        is_ops = any(k.startswith("$") for k in update)
        found = False
        for d in self._data:
            if self._matches(d, filt):
                if is_ops:
                    self._apply_update(d, update)
                else:
                    d.update(copy.deepcopy(update))
                found = True
                break
        if not found and upsert:
            new_doc = {
                k: copy.deepcopy(v)
                for k, v in filt.items()
                if not k.startswith("$") and not isinstance(v, dict)
            }
            if is_ops:
                self._apply_update(new_doc, update)
            else:
                new_doc.update(copy.deepcopy(update))
            self._data.append(new_doc)
        return AwaitableResult(True)

    def delete_one(self, filt):
        for i, d in enumerate(self._data):
            if self._matches(d, filt):
                self._data.pop(i)
                break
        return AwaitableResult(True)

    def delete_many(self, filt=None):
        filt = filt or {}
        if not filt:
            self._data.clear()
        else:
            self._data = [d for d in self._data if not self._matches(d, filt)]
        return AwaitableResult(True)

    def create_index(self, *args, **kwargs):
        return AwaitableResult(True)

class InMemoryDatabase:
    is_in_memory = True

    def __init__(self):
        self._cols = {}

    def __getattr__(self, name):
        if name.startswith("__") and name.endswith("__"):
            raise AttributeError(name)
        if name not in self._cols:
            self._cols[name] = InMemoryCollection()
        return self._cols[name]

    def __getitem__(self, name):
        return getattr(self, name)

import os
import sys

if config.MONGO_URL and "unittest" not in sys.modules and not os.getenv("TESTING"):
    try:
        try:
            import dns.resolver
            if not os.path.exists("/etc/resolv.conf"):
                r = dns.resolver.Resolver(configure=False)
                r.nameservers = ["8.8.8.8", "1.1.1.1"]
                dns.resolver.default_resolver = r
                dns.resolver.reset_default_resolver = lambda: None
                dns.resolver.get_default_resolver = lambda: r
        except Exception:
            pass

        from pymongo import MongoClient
        from motor.motor_asyncio import AsyncIOMotorClient as MongoCli
        mongo = MongoClient(config.MONGO_URL, serverSelectionTimeoutMS=4000)
        mongo.admin.command("ping")
        _mongo_async = MongoCli(config.MONGO_URL, serverSelectionTimeoutMS=4000)
        db = _mongo_async.Anonymous
        mongodb = mongo.VIP
        LOGGER.info("Connected to MongoDB Atlas.")
    except Exception as e:
        LOGGER.warning(f"MongoDB connection failed: {e}. Falling back to in-memory store.")
        db = InMemoryDatabase()
        mongodb = db
        mongo = db
else:
    LOGGER.info("No MONGO_URL provided. Running with In-Memory database.")
    db = InMemoryDatabase()
    mongodb = db
    mongo = db

OWNER = config.OWNER_ID
_boot_ = time.time()

def sudo():
    global SUDOERS
    OWNER = config.OWNER_ID
    if isinstance(OWNER, int) and OWNER > 0:
        SUDOERS.add(OWNER)
    try:
        sudoersdb = mongodb.sudoers
        res = sudoersdb.find_one({"sudo": "sudo"})
        sudoers = list(res.get("sudoers", [])) if isinstance(res, dict) else []
        if isinstance(OWNER, int) and OWNER > 0 and OWNER not in sudoers:
            sudoers.append(OWNER)
            upd = sudoersdb.update_one(
                {"sudo": "sudo"},
                {"$set": {"sudoers": sudoers}},
                upsert=True,
            )
            if asyncio.iscoroutine(upd):
                try:
                    asyncio.get_running_loop().create_task(upd)
                except RuntimeError:
                    upd.close()
        for x in sudoers:
            if isinstance(x, int) and x > 0:
                SUDOERS.add(x)
        LOGGER.info(f"Sudoers Loaded ({len(SUDOERS)} members).")
    except Exception as e:
        LOGGER.info(f"Sudoers loaded (Owner only: {e})")

cloneownerdb = db.clone_owners

async def load_clone_owners():
    try:
        async for entry in cloneownerdb.find():
            bot_id = entry.get("bot_id")
            user_id = entry.get("user_id")
            if bot_id is not None and user_id is not None:
                CLONE_OWNERS[bot_id] = user_id
    except Exception as e:
        LOGGER.warning(f"Failed to load clone owners: {e}")

async def save_clonebot_owner(bot_id, user_id):
    CLONE_OWNERS[bot_id] = user_id
    await cloneownerdb.update_one(
        {"bot_id": bot_id},
        {"$set": {"user_id": user_id}},
        upsert=True
    )
async def get_clone_owner(bot_id):
    data = await cloneownerdb.find_one({"bot_id": bot_id})
    if data:
        return data["user_id"]
    return None

async def delete_clone_owner(bot_id):
    await cloneownerdb.delete_one({"bot_id": bot_id})
    CLONE_OWNERS.pop(bot_id, None)

async def save_idclonebot_owner(clone_id, user_id):
    await cloneownerdb.update_one(
        {"clone_id": clone_id},
        {"$set": {"user_id": user_id}},
        upsert=True
    )

async def get_idclone_owner(clone_id):
    data = await cloneownerdb.find_one({"clone_id": clone_id})
    if data:
        return data["user_id"]
    return None

    
class VIPClient(Client):
    def __init__(self):
        try:
            _loop = asyncio.get_event_loop()
            if _loop.is_closed():
                raise RuntimeError("loop closed")
        except RuntimeError:
            _loop = asyncio.new_event_loop()
            asyncio.set_event_loop(_loop)
        super().__init__(
            name="nexichat",
            api_id=config.API_ID,
            api_hash=config.API_HASH,
            bot_token=config.BOT_TOKEN,
            in_memory=True,
            parse_mode=ParseMode.DEFAULT,
            workers=8,
            sleep_threshold=60,
        )

    async def start(self):
        await super().start()
        self.id = self.me.id
        self.name = " ".join(filter(None, [self.me.first_name, self.me.last_name]))
        self.username = self.me.username
        self.mention = self.me.mention
        return self

    async def stop(self, *args, **kwargs):
        await super().stop(*args, **kwargs)


def get_readable_time(seconds: int) -> str:
    seconds = max(0, int(seconds))
    if seconds == 0:
        return "0s"
    count = 0
    ping_time = ""
    time_list = []
    time_suffix_list = ["s", "m", "h", "days"]
    while count < 3:
        count += 1
        divisor = 60 if count < 3 else 24
        remainder, result = divmod(seconds, divisor)
        if seconds == 0 and remainder == 0:
            break
        time_list.append(int(result))
        seconds = int(remainder)
    if seconds > 0:
        time_list.append(int(seconds))
    for i in range(len(time_list)):
        time_list[i] = str(time_list[i]) + time_suffix_list[i]
    if len(time_list) == 4:
        ping_time += time_list.pop() + ", "
    time_list.reverse()
    ping_time += ":".join(time_list)
    return ping_time


sudo()
nexichat = VIPClient()
