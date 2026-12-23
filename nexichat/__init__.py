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
_BACKGROUND_TASKS: set = set()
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

from nexichat.utils.secret_guard import install_log_secret_redactor
install_log_secret_redactor()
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
        def _sort_val_key(val):
            if val is None:
                return (0, 0, "")
            if isinstance(val, bool):
                return (1, int(val), "")
            if isinstance(val, (int, float)):
                return (2, float(val), "")
            if isinstance(val, str):
                return (3, 0, val)
            return (4, 0, repr(val))

        specs = []
        if isinstance(key_or_list, list) and key_or_list:
            specs = [(k, int(d)) for k, d in key_or_list]
        elif isinstance(key_or_list, str):
            rev = int(direction) if isinstance(direction, int) else 1
            specs = [(key_or_list, rev)]

        for key, dir_val in reversed(specs):
            is_desc = dir_val < 0
            non_null = [d for d in self._data if d.get(key) is not None]
            nulls = [d for d in self._data if d.get(key) is None]
            non_null.sort(key=lambda d: _sort_val_key(d.get(key)), reverse=is_desc)
            # Match MongoDB: nulls sort first on ascending, last on descending
            self._data = (non_null + nulls) if is_desc else (nulls + non_null)
        return self

    def __aiter__(self):
        self._iter = iter(self._data)
        return self

    async def __anext__(self):
        try:
            return copy.deepcopy(next(self._iter))
        except StopIteration:
            raise StopAsyncIteration from None

    async def to_list(self, length=None):
        if isinstance(length, int) and length >= 0:
            return copy.deepcopy(self._data[:length])
        return copy.deepcopy(self._data)

    def __iter__(self):
        return iter(self._data)


class InMemoryCollection:
    _id_counter = 0

    def __init__(self):
        self._data = []

    @classmethod
    def _next_id(cls) -> str:
        cls._id_counter += 1
        return f"mem_{cls._id_counter:012d}"

    @staticmethod
    def _apply_projection(doc: dict, projection=None) -> dict:
        out = copy.deepcopy(doc)
        if not isinstance(projection, dict) or not projection:
            return out
        include_keys = {k for k, v in projection.items() if v}
        exclude_keys = {k for k, v in projection.items() if not v}
        if include_keys - {"_id"}:
            projected = {k: out[k] for k in include_keys if k in out}
            if projection.get("_id", 1) and "_id" in out:
                projected["_id"] = out["_id"]
            return projected
        for k in exclude_keys:
            out.pop(k, None)
        return out

    @staticmethod
    def _get_nested(doc: dict, path: str, default=None):
        if "." not in path:
            return doc.get(path, default)
        cur = doc
        for part in path.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return default
            cur = cur[part]
        return cur

    @staticmethod
    def _set_nested(doc: dict, path: str, val) -> None:
        if "." not in path:
            doc[path] = val
            return
        parts = path.split(".")
        cur = doc
        for part in parts[:-1]:
            nxt = cur.get(part)
            if not isinstance(nxt, dict):
                nxt = {}
                cur[part] = nxt
            cur = nxt
        cur[parts[-1]] = val

    def _matches(self, doc, filt):
        for k, v in filt.items():
            if k == "$or" and isinstance(v, list):
                if not any(self._matches(doc, sub) for sub in v if isinstance(sub, dict)):
                    return False
                continue
            if isinstance(v, dict):
                val = self._get_nested(doc, k)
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
                    _missing = object()
                    exists = self._get_nested(doc, k, _missing) is not _missing
                    if bool(v["$exists"]) != exists:
                        return False
                if "$in" in v:
                    if isinstance(val, list):
                        if not any(x in v["$in"] for x in val):
                            return False
                    elif val not in v["$in"]:
                        return False
                if "$nin" in v:
                    if isinstance(val, list):
                        if any(x in v["$nin"] for x in val):
                            return False
                    elif val in v["$nin"]:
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
            elif self._get_nested(doc, k) != v:
                return False
        return True

    def find_one(self, filt=None, projection=None):
        filt = filt or {}
        for d in self._data:
            if self._matches(d, filt):
                return AwaitableDict(self._apply_projection(d, projection))
        return AwaitableNone()

    def find(self, filt=None, projection=None):
        filt = filt or {}
        matched = [self._apply_projection(d, projection) for d in self._data if self._matches(d, filt)]
        return InMemoryCursor(matched)

    def count_documents(self, filt=None):
        filt = filt or {}
        cnt = sum(1 for d in self._data if self._matches(d, filt))
        return AwaitableResult(cnt)

    _MAX_DOCS = 10000

    def _trim_if_needed(self):
        if len(self._data) > self._MAX_DOCS:
            del self._data[: len(self._data) - self._MAX_DOCS]

    def insert_one(self, doc):
        entry = copy.deepcopy(doc)
        entry.setdefault("_id", self._next_id())
        self._data.append(entry)
        self._trim_if_needed()
        return AwaitableResult(True)

    def _apply_update(self, doc, update, *, is_insert: bool = False):
        if "$setOnInsert" in update and is_insert:
            for k, val in update["$setOnInsert"].items():
                self._set_nested(doc, k, copy.deepcopy(val))
        if "$set" in update:
            for k, val in update["$set"].items():
                self._set_nested(doc, k, copy.deepcopy(val))
        if "$unset" in update:
            for k in update["$unset"]:
                if "." not in k:
                    doc.pop(k, None)
                else:
                    parts = k.split(".")
                    cur = doc
                    for part in parts[:-1]:
                        if not isinstance(cur, dict) or part not in cur:
                            cur = None
                            break
                        cur = cur[part]
                    if isinstance(cur, dict):
                        cur.pop(parts[-1], None)
        if "$inc" in update:
            for k, delta in update["$inc"].items():
                cur = self._get_nested(doc, k, 0) or 0
                self._set_nested(doc, k, cur + delta)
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
                    self._apply_update(d, update, is_insert=False)
                else:
                    d.update(copy.deepcopy(update))
                found = True
                break
        if not found and upsert:
            new_doc = {}
            for k, v in filt.items():
                if not k.startswith("$") and not isinstance(v, dict):
                    self._set_nested(new_doc, k, copy.deepcopy(v))
            if is_ops:
                self._apply_update(new_doc, update, is_insert=True)
            else:
                new_doc.update(copy.deepcopy(update))
            new_doc.setdefault("_id", self._next_id())
            self._data.append(new_doc)
            self._trim_if_needed()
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
from nexichat.utils.tg_compat import safe_env_int
import sys

def _collect_mongo_candidate_uris() -> list[str]:
    uris: list[str] = []
    seen: set[str] = set()
    if config.MONGO_URL:
        for part in str(config.MONGO_URL).split(","):
            u = part.strip()
            if u and u not in seen:
                seen.add(u)
                uris.append(u)
    try:
        from nexichat.framework.storage_failover import MongoClusterPool
        for u in MongoClusterPool.discover_env_uris():
            if u and u not in seen:
                seen.add(u)
                uris.append(u)
    except Exception:
        pass
    return uris


_KOYEB_MONGO_OPTS = {
    "serverSelectionTimeoutMS": 11000,
    "connectTimeoutMS": 9500,
    "socketTimeoutMS": 12000,
    "maxPoolSize": 4,
    "minPoolSize": 0,
    "maxIdleTimeMS": 45000,
    "heartbeatFrequencyMS": 30000,
    "retryWrites": True,
}


def _setup_primary_mongo_indexes_and_shards(mongodb, async_db, candidate_uris, primary_index: int, used_mb: float) -> None:
    """Configure multi-cluster shard router cleanly and isolate legacy index conflicts per collection."""
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        mongo_shard_router.configure(
            candidate_uris,
            primary_db=mongodb,
            primary_async_db=async_db,
            primary_index=primary_index,
        )
        mongo_shard_router._sync_pool_status(primary_index, ok=True, used_mb=round(float(used_mb or 0.0), 3))
    except Exception:
        pass
    for _col, _spec in (
        (getattr(mongodb, "users", None), "user_id"),
        (getattr(mongodb, "chats", None), "chat_id"),
        (getattr(mongodb, "user_memory_profiles", None), "user_id"),
        (getattr(mongodb, "user_graph", None), "user_id"),
    ):
        if _col is not None and hasattr(_col, "create_index"):
            try:
                _col.create_index(_spec, background=True)
            except Exception:
                pass
    try:
        from nexichat.brain.compression import ensure_ttl_indexes
        ensure_ttl_indexes(mongodb)
    except Exception:
        pass


def _probe_primary_mongo_sync(candidate_uris: list[str], *, mongo_cls=None, motor_cls=None, opts: dict | None = None, budget_s: float = 22.0):
    """Connect to the lowest-index healthy MongoDB cluster under 460MB without leaking failed clients."""
    if not candidate_uris:
        return None
    custom_cls = mongo_cls is not None
    if mongo_cls is None:
        from pymongo import MongoClient as mongo_cls
    if motor_cls is None:
        from motor.motor_asyncio import AsyncIOMotorClient as motor_cls
    pool_opts = dict(opts or _KOYEB_MONGO_OPTS)

    def _try_one(_idx: int, _uri: str):
        _cand_sync = None
        try:
            _cand_sync = mongo_cls(_uri, **pool_opts)
            _cand_sync.admin.command("ping")
            _used_mb = 0.0
            try:
                _stats = _cand_sync.Anonymous.command("dbStats")
                _used_mb = float(_stats.get("dataSize", 0) + _stats.get("indexSize", 0)) / (1024 * 1024)
            except Exception:
                _used_mb = 0.0
            return (_idx, _uri, _cand_sync, _used_mb, None)
        except Exception as _ce:
            if _cand_sync is not None:
                try:
                    _cand_sync.close()
                except Exception:
                    pass
            return (_idx, _uri, None, 0.0, _ce)

    results = []
    if not custom_cls and len(candidate_uris) > 1:
        from concurrent.futures import ThreadPoolExecutor, as_completed
        # Cap concurrent TLS+SRV handshakes at 4 so Koyeb 0.1 vCPU doesn't thrash on boot.
        workers = min(4, len(candidate_uris))
        ex = ThreadPoolExecutor(max_workers=workers)
        futs = [ex.submit(_try_one, _idx, _uri) for _idx, _uri in enumerate(candidate_uris, start=1)]
        collected = set()
        try:
            for fut in as_completed(futs, timeout=max(6.0, float(budget_s))):
                collected.add(fut)
                results.append(fut.result())
        except Exception:
            LOGGER.warning(f"MongoDB parallel probe budget ({budget_s:.0f}s) elapsed across {len(candidate_uris)} clusters.")
        finally:
            def _close_late_client(f):
                try:
                    res_late = f.result()
                    if res_late and res_late[2] is not None:
                        res_late[2].close()
                except Exception:
                    pass
            for fut in futs:
                if fut not in collected:
                    fut.cancel()
                    fut.add_done_callback(_close_late_client)
            ex.shutdown(wait=False, cancel_futures=True)
    else:
        started_at = time.monotonic()
        for _idx, _uri in enumerate(candidate_uris, start=1):
            if _idx > 1 and (time.monotonic() - started_at) >= budget_s:
                LOGGER.warning(f"MongoDB boot probe budget ({budget_s:.0f}s) reached at cluster #{_idx}/{len(candidate_uris)}; background recovery will retry.")
                break
            res_one = _try_one(_idx, _uri)
            results.append(res_one)
            if res_one[2] is not None and res_one[3] < 460.0:
                break

    results.sort(key=lambda x: x[0])
    chosen = None
    fallback_full = None
    for _idx, _uri, _cand_sync, _used_mb, _err in results:
        if _err is not None or _cand_sync is None:
            LOGGER.warning(f"MongoDB cluster #{_idx}/{len(candidate_uris)} failed: {_err}")
            continue
        if _used_mb >= 460.0:
            if fallback_full is None:
                fallback_full = (_idx, _uri, _cand_sync, _used_mb)
                LOGGER.warning(f"MongoDB cluster #{_idx}/{len(candidate_uris)} near 512MB cap ({_used_mb:.1f}MB) — checking next cluster...")
            else:
                try:
                    _cand_sync.close()
                except Exception:
                    pass
            continue
        if chosen is None:
            chosen = (_idx, _uri, _cand_sync, _used_mb)
        else:
            try:
                _cand_sync.close()
            except Exception:
                pass

    picked = chosen or fallback_full
    if picked is not None and chosen is not None and fallback_full is not None:
        try:
            fallback_full[2].close()
        except Exception:
            pass
    if picked is None:
        return None
    _idx, _uri, _cand_sync, _used_mb = picked
    _async_cli = motor_cls(_uri, **pool_opts)
    return (_idx, _cand_sync, _async_cli, _async_cli.Anonymous, _cand_sync.Anonymous, _used_mb)


def _rebind_live_mongo_handles(new_db, new_mongodb, new_mongo) -> None:
    """Promote InMemory fallback globals and cached collection handles to a newly connected MongoDB instance."""
    global db, mongodb, mongo, cloneownerdb
    db, mongodb, mongo = new_db, new_mongodb, new_mongo
    cloneownerdb = new_db.clone_owners
    try:
        from nexichat.database import chatbot as _cb, chats as _ch, clonestats as _cs, reactions as _rx, sudoers as _su, users as _us
        _ch.chatsdb = new_db.chatsdb
        _us.usersdb = new_db.users
        _rx.reactionsdb = new_db.reactions
        _rx.welcome_db = new_db.welcome_status
        _rx.security_db = new_db.security_status
        _su.sudoersdb = new_mongodb.sudoers
        _cs.mongodb = new_db
        _cs.cloneownerdb = new_db.clone_owners
        _cs.clonebotdb = new_db.clonebotdb
        _cb.db = new_db
        for _attr, _col_name in (
            ("chatai_db", "chatai"),
            ("qa_cache_db", "qa_cache"),
            ("chatbot_status_db", "chatbot_status"),
            ("stickers_db", "stickers"),
            ("afk_db", "afk"),
            ("dm_history_db", "dm_history"),
            ("tg_archive_db", "tg_archive"),
            ("user_vivid_memory_db", "user_vivid_memory"),
            ("user_nicknames_db", "user_nicknames"),
            ("api_usage_db", "api_usage"),
        ):
            if hasattr(_cb, _attr):
                setattr(_cb, _attr, new_db[_col_name])
        for _mod_name in ("nexichat.modules.clones.clone", "nexichat.mplugin.clones.clone", "nexichat.mplugin.helpers.cowner"):
            _m = sys.modules.get(_mod_name)
            if _m is not None:
                if hasattr(_m, "cloneownerdb"):
                    _m.cloneownerdb = new_db.clone_owners
                if hasattr(_m, "clonebotdb"):
                    _m.clonebotdb = new_db.clonebotdb
                if hasattr(_m, "cloneuserdb"):
                    _m.cloneuserdb = new_db.cloneuserdb
        if getattr(new_mongodb, "is_in_memory", None) is not True and callable(globals().get("sudo")):
            try:
                sudo()
            except Exception:
                pass
    except Exception:
        pass


async def retry_primary_mongo_boot(candidate_uris: list[str] | None = None, *, mongo_cls=None, motor_cls=None) -> bool:
    """Recover live MongoDB + shard router in background if cold-boot timed out into InMemoryDatabase."""
    if getattr(db, "is_in_memory", None) is not True:
        return True
    uris = list(candidate_uris if candidate_uris is not None else _mongo_candidate_uris)
    if not uris:
        return False
    res = await asyncio.wait_for(asyncio.to_thread(_probe_primary_mongo_sync, uris, mongo_cls=mongo_cls, motor_cls=motor_cls, budget_s=22.0), timeout=15.0)
    if res is None:
        return False
    _idx, _sync_cli, _async_cli, _new_db, _new_mdb, _used_mb = res
    _rebind_live_mongo_handles(_new_db, _new_mdb, _sync_cli)
    _setup_primary_mongo_indexes_and_shards(_new_mdb, _new_db, uris, _idx - 1, _used_mb)
    LOGGER.info(f"Background recovery connected to MongoDB Atlas cluster #{_idx}/{len(uris)} (used={_used_mb:.1f}MB).")
    return True


_mongo_candidate_uris = _collect_mongo_candidate_uris()

if _mongo_candidate_uris and "unittest" not in sys.modules and not os.getenv("TESTING"):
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

    _connected_mongo = False
    try:
        _probe_res = _probe_primary_mongo_sync(_mongo_candidate_uris, opts=_KOYEB_MONGO_OPTS, budget_s=24.0)
        if _probe_res is not None:
            _idx, mongo, _mongo_async, db, mongodb, _used_mb = _probe_res
            _setup_primary_mongo_indexes_and_shards(mongodb, db, _mongo_candidate_uris, _idx - 1, _used_mb)
            _connected_mongo = True
            LOGGER.info(
                f"Connected to MongoDB Atlas cluster #{_idx}/{len(_mongo_candidate_uris)} "
                f"(unified DB: Anonymous, used={_used_mb:.1f}MB, pool<=4 Koyeb-tuned)."
            )
    except Exception as e:
        LOGGER.warning(f"MongoDB driver initialization failed: {e}")

    if not _connected_mongo:
        LOGGER.warning("All configured MongoDB clusters failed at boot. Falling back to in-memory store (background recovery armed).")
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            mongo_shard_router.configure(_mongo_candidate_uris)
        except Exception:
            pass
        db = InMemoryDatabase()
        mongodb = db
        mongo = db
else:
    LOGGER.info("No MONGO_URL provided. Running with In-Memory database.")
    db = InMemoryDatabase()
    mongodb = db
    mongo = db

def get_mongo_shard_db(user_id: int):
    """Return the live MongoDB shard assigned to user_id (user_id % N) with automatic healthy failover."""
    try:
        from nexichat.database.nextgen_storage import mongo_shard_router
        shard = mongo_shard_router.get_db_for_user(user_id)
        if shard is not None:
            return shard
    except Exception:
        pass
    return mongodb


def get_async_mongo_shard_db(user_id: int):
    """Return the async Motor DB shard assigned to user_id (user_id % N) with primary fallback."""
    try:
        from nexichat.database.nextgen_storage import mongo_shard_router
        shard = mongo_shard_router.get_async_db_for_user(user_id)
        if shard is not None:
            return shard
    except Exception:
        pass
    return db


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
        if not res and mongo is not None and getattr(mongo, "is_in_memory", None) is not True:
            # Migrate legacy VIP.sudoers doc into unified Anonymous DB once if present
            try:
                legacy_res = mongo.VIP.sudoers.find_one({"sudo": "sudo"})
                if isinstance(legacy_res, dict) and legacy_res.get("sudoers"):
                    res = legacy_res
                    sudoersdb.update_one(
                        {"sudo": "sudo"},
                        {"$set": {"sudoers": list(legacy_res["sudoers"])}},
                        upsert=True,
                    )
            except Exception:
                pass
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
                    def _harvest_init_task(t):
                        _BACKGROUND_TASKS.discard(t)
                        if not t.cancelled():
                            try:
                                t.exception()
                            except Exception:
                                pass

                    _bg_t = asyncio.get_running_loop().create_task(upd)
                    _BACKGROUND_TASKS.add(_bg_t)
                    _bg_t.add_done_callback(_harvest_init_task)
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
    await asyncio.wait_for(cloneownerdb.update_one(
        {"bot_id": bot_id},
        {"$set": {"user_id": user_id}},
        upsert=True
    ), timeout=6.0)
async def get_clone_owner(bot_id):
    data = await asyncio.wait_for(cloneownerdb.find_one({"bot_id": bot_id}), timeout=6.0)
    if data:
        return data["user_id"]
    return None

async def delete_clone_owner(bot_id):
    await asyncio.wait_for(cloneownerdb.delete_one({"bot_id": bot_id}), timeout=6.0)
    CLONE_OWNERS.pop(bot_id, None)

async def save_idclonebot_owner(clone_id, user_id):
    await asyncio.wait_for(cloneownerdb.update_one(
        {"clone_id": clone_id},
        {"$set": {"user_id": user_id}},
        upsert=True
    ), timeout=6.0)

async def get_idclone_owner(clone_id):
    data = await asyncio.wait_for(cloneownerdb.find_one({"clone_id": clone_id}), timeout=6.0)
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
            workers=safe_env_int("PYROGRAM_WORKERS", 4, low=2, high=16),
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
