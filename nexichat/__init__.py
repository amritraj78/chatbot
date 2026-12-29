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
from types import SimpleNamespace
import time
import config

from pyrogram import Client, filters
from pyrogram.enums import ParseMode

import gc
import os
import tempfile
from logging.handlers import RotatingFileHandler

# Adaptive garbage collection tuning for Koyeb 512MB free-tier container
from nexichat.platform.koyeb_profile import get_gc_thresholds as _get_gc_thresholds

gc.set_threshold(*_get_gc_thresholds())
gc.enable()

SUDOERS = filters.user()
_BACKGROUND_TASKS: set = set()
CLONE_OWNERS = {}
BOT_CLONE_OWNERS = {}
ID_CLONE_OWNERS = {}

# Rotating file handler caps logs to 5MB (max 10MB total on disk forever)
_log_handlers = [logging.StreamHandler()]
def _should_enable_file_logging(env=None) -> bool:
    """Disable RotatingFileHandler by default on Koyeb (PERF-8) unless ENABLE_FILE_LOGGING=1."""
    _e = os.environ if env is None else env
    _on_koyeb = any(_e.get(k) for k in ("KOYEB_APP_NAME", "KOYEB_SERVICE_NAME", "KOYEB_REGION"))
    _file_log_env = (_e.get("ENABLE_FILE_LOGGING") or "").strip().lower()
    if _file_log_env:
        return _file_log_env in ("1", "true", "yes")
    return not _on_koyeb


if _should_enable_file_logging():
    try:
        _log_handlers.insert(
            0, RotatingFileHandler(
                os.path.join(tempfile.gettempdir(), "nexichat_test.log")
                if os.getenv("TESTING", "").strip().lower() in ("1", "true", "yes")
                else "log.txt",
                maxBytes=5 * 1024 * 1024, backupCount=2, encoding="utf-8",
            )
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
        self._tombstones = []
        self._ops = []
        self._op_seq = 0

    def _next_seq(self) -> int:
        self._op_seq += 1
        return self._op_seq

    def _record_op(self, op: str, payload) -> int:
        seq = self._next_seq()
        self._ops.append((seq, op, payload))
        if len(self._ops) > 20000:
            dropped = self._ops[:-20000]
            kept = self._ops[-20000:]
            last_wipe = None
            for item in reversed(dropped):
                if item[1] == "delete_many" and item[2] == {}:
                    last_wipe = item
                    break
            if last_wipe is not None:
                self._ops = [last_wipe] + kept[-19999:]
            else:
                self._ops = kept
        return seq

    def _idempotent_replay_update(self, update, target_doc):
        """Convert $inc into post-update $set values so replayed updates are strictly idempotent (W4-4/8r)."""
        upd_copy = copy.deepcopy(update)
        if not isinstance(upd_copy, dict) or "$inc" not in upd_copy or not isinstance(target_doc, dict):
            return upd_copy
        inc_spec = upd_copy.pop("$inc", None)
        if isinstance(inc_spec, dict) and inc_spec:
            set_map = dict(upd_copy.get("$set") or {}) if isinstance(upd_copy.get("$set"), dict) else {}
            for field_path in inc_spec.keys():
                set_map[field_path] = copy.deepcopy(self._get_nested(target_doc, field_path))
            upd_copy["$set"] = set_map
        return upd_copy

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

    _SUPPORTED_FIELD_OPS = frozenset({"$gt", "$lt", "$gte", "$lte", "$ne", "$exists", "$in", "$nin", "$regex", "$options"})

    def _matches(self, doc, filt):
        for k, v in filt.items():
            if k == "$or" and isinstance(v, list):
                if not any(self._matches(doc, sub) for sub in v if isinstance(sub, dict)):
                    return False
                continue
            if k == "$and" and isinstance(v, list):
                if not all(self._matches(doc, sub) for sub in v if isinstance(sub, dict)):
                    return False
                continue
            if k == "$nor" and isinstance(v, list):
                if any(self._matches(doc, sub) for sub in v if isinstance(sub, dict)):
                    return False
                continue
            if isinstance(k, str) and k.startswith("$"):
                raise ValueError(f"Unsupported top-level query operator: {k}")
            if isinstance(v, dict):
                val = self._get_nested(doc, k)
                op_keys = [ok for ok in v.keys() if isinstance(ok, str) and ok.startswith("$")]
                if not op_keys:
                    # T4-21: Subdocument equality (exact dict match)
                    if val != v:
                        return False
                    continue
                unknown_ops = [ok for ok in op_keys if ok not in self._SUPPORTED_FIELD_OPS]
                if unknown_ops:
                    raise ValueError(f"Unsupported query operator(s): {unknown_ops}")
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
    _PROTECTED_NAMES = frozenset({"sudoers", "clone_owners", "clonebotdb", "cloneuserdb", "instance_leases"})

    def _trim_if_needed(self):
        if getattr(self, "_name", "") in self._PROTECTED_NAMES:
            return
        if len(self._data) > self._MAX_DOCS:
            del self._data[: len(self._data) - self._MAX_DOCS]

    def insert_one(self, doc):
        entry = copy.deepcopy(doc)
        entry.setdefault("_id", self._next_id())
        self._data.append(entry)
        self._record_op("insert", copy.deepcopy(entry))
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
        target_doc = None
        for d in self._data:
            if self._matches(d, filt):
                if is_ops:
                    self._apply_update(d, update, is_insert=False)
                else:
                    old_id = d.get("_id")
                    d.clear()
                    d.update(copy.deepcopy(update))
                    if old_id is not None and "_id" not in d:
                        d["_id"] = old_id
                found = True
                target_doc = d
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
            target_doc = new_doc
        replay_upd = self._idempotent_replay_update(update, target_doc) if is_ops else copy.deepcopy(update)
        self._record_op("update_one", (copy.deepcopy(filt) if isinstance(filt, dict) else {}, replay_upd, bool(upsert)))
        return AwaitableResult(True)

    def _record_tombstone(self, filt, *, kind: str = "many", allow_empty: bool = False) -> None:
        if isinstance(filt, dict) and (filt or allow_empty):
            entry = (kind, copy.deepcopy(filt))
            if not self._tombstones or self._tombstones[-1] != entry:
                self._tombstones.append(entry)
            if len(self._tombstones) > 2000:
                # Deduplicate oldest tombstones first before warning on overflow (S4-5)
                deduped = []
                seen = set()
                for item in reversed(self._tombstones):
                    key = repr(item)
                    if key not in seen:
                        seen.add(key)
                        deduped.append(item)
                deduped.reverse()
                self._tombstones = deduped
                if len(self._tombstones) > 2000:
                    self._tombstone_overflow = getattr(self, "_tombstone_overflow", 0) + (len(self._tombstones) - 2000)
                    LOGGER.warning(
                        "InMemoryCollection(%s) tombstone log exceeded 2000 entries (%d overflow); retaining latest 2000.",
                        getattr(self, "name", "in_memory"), self._tombstone_overflow,
                    )
                    del self._tombstones[:-2000]

    def delete_one(self, filt):
        norm_filt = copy.deepcopy(filt) if isinstance(filt, dict) else {}
        self._record_tombstone(norm_filt, kind="one", allow_empty=True)
        self._record_op("delete_one", copy.deepcopy(norm_filt))
        removed = 0
        for i, d in enumerate(self._data):
            if self._matches(d, norm_filt):
                self._data.pop(i)
                removed = 1
                break
        return AwaitableResult(SimpleNamespace(deleted_count=removed, acknowledged=True))

    def delete_many(self, filt=None):
        norm_filt = copy.deepcopy(filt) if isinstance(filt, dict) else {}
        if not norm_filt:
            removed = len(self._data)
            self._tombstones.clear()
            self._record_tombstone({}, kind="many", allow_empty=True)
            seq = self._next_seq()
            self._ops = [(seq, "delete_many", {})]
            self._data.clear()
        else:
            before = len(self._data)
            self._record_tombstone(norm_filt, kind="many")
            self._record_op("delete_many", copy.deepcopy(norm_filt))
            self._data = [d for d in self._data if not self._matches(d, norm_filt)]
            removed = before - len(self._data)
        return AwaitableResult(SimpleNamespace(deleted_count=removed, acknowledged=True))

    def update_many(self, filt, update, upsert=False):
        is_ops = any(k.startswith("$") for k in update)
        matched = 0
        matched_docs = []
        for d in self._data:
            if self._matches(d, filt):
                if is_ops:
                    self._apply_update(d, update, is_insert=False)
                else:
                    old_id = d.get("_id")
                    d.clear()
                    d.update(copy.deepcopy(update))
                    if old_id is not None and "_id" not in d:
                        d["_id"] = old_id
                matched += 1
                matched_docs.append(d)
        if matched == 0 and upsert:
            self.update_one(filt, update, upsert=True)
        elif is_ops and "$inc" in update and matched_docs:
            # 8r2/8r3: Convert $inc on update_many into per-doc idempotent $set replay ops ONLY when
            # every matched doc has an unambiguous natural key; otherwise replay as update_many (never ambiguous update_one).
            nat_pairs = [(d, _natural_upsert_filter(d)) for d in matched_docs]
            if all(nf is not None for _, nf in nat_pairs):
                for d, doc_filt in nat_pairs:
                    replay_upd = self._idempotent_replay_update(update, d)
                    self._record_op("update_one", (doc_filt, replay_upd, False))
            else:
                self._record_op("update_many", (copy.deepcopy(filt) if isinstance(filt, dict) else {}, copy.deepcopy(update), bool(upsert)))
        else:
            self._record_op("update_many", (copy.deepcopy(filt) if isinstance(filt, dict) else {}, copy.deepcopy(update), bool(upsert)))
        return AwaitableResult(matched)

    def find_one_and_update(self, filt, update, upsert=False, return_document=False, **kwargs):
        is_ops = any(k.startswith("$") for k in update)
        for d in self._data:
            if self._matches(d, filt):
                before = copy.deepcopy(d)
                if is_ops:
                    self._apply_update(d, update, is_insert=False)
                else:
                    old_id = d.get("_id")
                    d.clear()
                    d.update(copy.deepcopy(update))
                    if old_id is not None and "_id" not in d:
                        d["_id"] = old_id
                replay_upd = self._idempotent_replay_update(update, d) if is_ops else copy.deepcopy(update)
                self._record_op("update_one", (copy.deepcopy(filt) if isinstance(filt, dict) else {}, replay_upd, bool(upsert)))
                return AwaitableDict(copy.deepcopy(d) if return_document else before)
        if upsert:
            new_doc = {}
            for k, v in (filt or {}).items():
                if not k.startswith("$") and not isinstance(v, dict):
                    self._set_nested(new_doc, k, copy.deepcopy(v))
            if is_ops:
                self._apply_update(new_doc, update, is_insert=True)
            else:
                new_doc.update(copy.deepcopy(update))
            new_doc.setdefault("_id", self._next_id())
            self._data.append(new_doc)
            self._trim_if_needed()
            replay_upd = self._idempotent_replay_update(update, new_doc) if is_ops else copy.deepcopy(update)
            self._record_op("update_one", (copy.deepcopy(filt) if isinstance(filt, dict) else {}, replay_upd, bool(upsert)))
            return AwaitableDict(copy.deepcopy(new_doc) if return_document else {})
        return AwaitableNone()

    def bulk_write(self, requests, ordered=True):
        for req in (requests or []):
            filt = getattr(req, "_filter", None)
            doc = getattr(req, "_doc", None)
            upsert = bool(getattr(req, "_upsert", False))
            if filt is not None and doc is not None:
                self.update_one(filt, doc, upsert=upsert)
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
            col = InMemoryCollection()
            col._name = name
            self._cols[name] = col
        return self._cols[name]

    def __getitem__(self, name):
        return getattr(self, name)

import os
from nexichat.utils.tg_compat import safe_env_int
import sys

def _extract_mongo_db_name(uri: str, default: str = "Anonymous") -> str:
    """Honor explicit database name in MongoDB URI path instead of always forcing Anonymous (N4-3)."""
    try:
        from urllib.parse import urlparse
        parsed = urlparse(str(uri or "").strip())
        path = (parsed.path or "").strip("/")
        if path and "/" not in path and not any(ch in path for ch in (",", " ", "$", "\\", '"')):
            if path != default and not config.is_env_true("TESTING"):
                LOGGER.warning(
                    "MongoDB URI specifies explicit database '/%s' (pre-Pass-107 used '%s'). "
                    "Verify your existing collections live under '/%s' or remove the path segment to keep '%s' (N4-3).",
                    path, default, path, default,
                )
            return path
    except Exception:
        pass
    return default


def _collect_mongo_candidate_uris() -> list[str]:
    uris: list[str] = []
    seen: set[str] = set()
    if config.MONGO_URL:
        # Never split replica-set host commas; split legacy comma-separated multi-URIs only before mongodb:// or mongodb+srv:// (N4-3)
        for chunk in str(config.MONGO_URL).replace("\n", ";").split(";"):
            for part in re.split(r",\s*(?=mongodb(?:\+srv)?://)", chunk):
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


from nexichat.platform.koyeb_profile import get_active_profile as _get_koyeb_profile

_kp = _get_koyeb_profile()
_KOYEB_MONGO_OPTS = {
    "serverSelectionTimeoutMS": 11000,
    "connectTimeoutMS": 9500,
    "socketTimeoutMS": 12000,
    "maxPoolSize": _kp.mongo_max_pool_size,
    "minPoolSize": 0,
    "maxIdleTimeMS": _kp.mongo_max_idle_ms,
    "heartbeatFrequencyMS": 30000,
    "retryWrites": True,
}


def _setup_primary_mongo_indexes_and_shards(mongodb, async_db, candidate_uris, primary_index: int, used_mb: float) -> None:
    """Configure multi-cluster shard router cleanly and isolate legacy index conflicts per collection."""
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        _auto_sw = (os.getenv("MONGO_AUTO_SWITCH_PRIMARY") or "").strip().lower() in ("1", "true", "yes")
        mongo_shard_router.configure(
            candidate_uris,
            primary_db=mongodb,
            primary_async_db=async_db,
            primary_index=primary_index,
            auto_switch=_auto_sw,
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


MONGO_PRIMARY_DEGRADED: bool = False
_LAST_LOGGED_AUTO_SWITCH: tuple | None = None
MONGO_PRIMARY_STATUS: dict = {
    "degraded": False,
    "pinned_index": 1,
    "active_index": None,
    "auto_switch": False,
    "switched_from": None,
    "reason": "uninitialized",
    "policy": "in_memory_tombstoned_buffer_no_cross_cluster_writes",
    "updated_at": 0.0,
}


def get_mongo_primary_status() -> dict:
    """Return current MongoDB primary pinning/degraded state for health & diagnostics (N4-3)."""
    return dict(MONGO_PRIMARY_STATUS)


def _probe_primary_mongo_sync(candidate_uris: list[str], *, mongo_cls=None, motor_cls=None, opts: dict | None = None, budget_s: float = 22.0):
    """Connect to pinned MongoDB primary (fail-closed degraded mode when pinned down & auto-switch off) without leaking clients (N4-3)."""
    global MONGO_PRIMARY_DEGRADED, MONGO_PRIMARY_STATUS, _LAST_LOGGED_AUTO_SWITCH
    if not candidate_uris:
        return None
    custom_cls = mongo_cls is not None
    if mongo_cls is None:
        from pymongo import MongoClient as mongo_cls
    if motor_cls is None:
        from motor.motor_asyncio import AsyncIOMotorClient as motor_cls
    pool_opts = dict(opts or _KOYEB_MONGO_OPTS)
    auto_switch = (os.getenv("MONGO_AUTO_SWITCH_PRIMARY") or "").strip().lower() in ("1", "true", "yes")
    pinned_idx = safe_env_int("MONGO_PRIMARY_INDEX", 1, low=1, high=max(1, len(candidate_uris)))

    def _try_one(_idx: int, _uri: str):
        _cand_sync = None
        try:
            _cand_sync = mongo_cls(_uri, **pool_opts)
            _cand_sync.admin.command("ping")
            _db_name = _extract_mongo_db_name(_uri, default="Anonymous")
            _used_mb = None
            try:
                _db_obj = _cand_sync[_db_name] if hasattr(_cand_sync, "__getitem__") else getattr(_cand_sync, _db_name, None)
                _stats = _db_obj.command("dbStats") if _db_obj is not None else {}
                _used_mb = float(_stats.get("dataSize", 0) + _stats.get("indexSize", 0)) / (1024 * 1024)
            except Exception:
                _used_mb = None  # Unknown size, never assume 0MB empty (N4-3)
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
        # 5r: ALWAYS probe pinned_idx first (even when auto_switch=True) so healthy pinned primary stays pinned
        probe_order = (
            [(pinned_idx, candidate_uris[pinned_idx - 1])]
            + [(i, u) for i, u in enumerate(candidate_uris, start=1) if i != pinned_idx]
        )
        for pos, (_idx, _uri) in enumerate(probe_order):
            if pos > 0 and (time.monotonic() - started_at) >= budget_s:
                LOGGER.warning(f"MongoDB boot probe budget ({budget_s:.0f}s) reached at cluster #{_idx}/{len(candidate_uris)}; background recovery will retry.")
                break
            res_one = _try_one(_idx, _uri)
            results.append(res_one)
            if res_one[2] is not None and ((not auto_switch and _idx == pinned_idx) or (auto_switch and (res_one[3] is None or res_one[3] < 460.0))):
                break

    # Evaluate pinned_idx first so healthy pinned primary is never preempted by an earlier index (5r)
    results.sort(key=lambda x: (0 if x[0] == pinned_idx else 1, x[0]))
    chosen = None
    fallback_full = None
    pinned_err = None
    pinned_full_mb = None
    for _idx, _uri, _cand_sync, _used_mb, _err in results:
        if _err is not None or _cand_sync is None:
            LOGGER.warning(f"MongoDB cluster #{_idx}/{len(candidate_uris)} failed: {_err}")
            if _idx == pinned_idx:
                pinned_err = str(_err)
            continue
        size_mb = float(_used_mb) if _used_mb is not None else -1.0
        if not auto_switch:
            if _idx == pinned_idx:
                chosen = (_idx, _uri, _cand_sync, size_mb if size_mb >= 0 else 0.0)
            else:
                try:
                    _cand_sync.close()
                except Exception:
                    pass
            continue
        if size_mb >= 460.0:
            if _idx == pinned_idx:
                pinned_full_mb = size_mb
            if fallback_full is None:
                fallback_full = (_idx, _uri, _cand_sync, size_mb)
                LOGGER.warning(f"MongoDB cluster #{_idx}/{len(candidate_uris)} near 512MB cap ({size_mb:.1f}MB) — checking next cluster...")
            else:
                try:
                    _cand_sync.close()
                except Exception:
                    pass
            continue
        if chosen is None:
            chosen = (_idx, _uri, _cand_sync, size_mb if size_mb >= 0 else 0.0)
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
        MONGO_PRIMARY_DEGRADED = True
        reason = (
            f"all_clusters_unreachable (pinned_cluster_{pinned_idx}: {pinned_err or 'probe_timeout'})"
            if auto_switch
            else f"pinned_cluster_{pinned_idx}_unreachable: {pinned_err or 'probe_timeout'}"
        )
        MONGO_PRIMARY_STATUS = {
            "degraded": True,
            "pinned_index": pinned_idx,
            "active_index": None,
            "auto_switch": auto_switch,
            "switched_from": None,
            "reason": reason,
            "policy": "in_memory_tombstoned_buffer_no_cross_cluster_writes",
            "updated_at": time.time(),
        }
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            mongo_shard_router.set_degraded_mode(True)
        except Exception:
            pass
        if not auto_switch:
            LOGGER.error(
                "======================================================================\n"
                "MONGO PRIMARY DEGRADED (N4-3): Pinned cluster #%d/%d is unreachable (%s).\n"
                "MONGO_AUTO_SWITCH_PRIMARY=0 — REFUSING silent promotion to another cluster.\n"
                "Policy: writes buffered in tombstoned InMemoryDatabase (zero cross-cluster writes);\n"
                "background recovery will automatically rebind & replay when cluster #%d returns.\n"
                "======================================================================",
                pinned_idx, len(candidate_uris), pinned_err or "probe_timeout", pinned_idx,
            )
        else:
            LOGGER.error(
                "MONGO PRIMARY DEGRADED (N4-3): All %d MongoDB clusters unreachable (pinned #%d: %s); router locked in degraded mode.",
                len(candidate_uris), pinned_idx, pinned_err or "probe_timeout",
            )
        return None
    _idx, _uri, _cand_sync, _used_mb = picked
    was_degraded = bool(MONGO_PRIMARY_DEGRADED)
    MONGO_PRIMARY_DEGRADED = False
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        mongo_shard_router.set_degraded_mode(False)
    except Exception:
        pass
    switch_reason = "pinned_primary_recovered" if (was_degraded and _idx == pinned_idx) else "pinned_primary_healthy"
    if auto_switch and _idx != pinned_idx:
        switch_reason = (
            f"pinned_cluster_{pinned_idx}_near_cap_{pinned_full_mb:.1f}MB"
            if pinned_full_mb is not None
            else f"pinned_cluster_{pinned_idx}_unreachable"
        )
        sw_key = (pinned_idx, _idx, switch_reason)
        if _LAST_LOGGED_AUTO_SWITCH != sw_key:
            _LAST_LOGGED_AUTO_SWITCH = sw_key
            LOGGER.warning(
                "MONGO_AUTO_SWITCH_PRIMARY=1: Switching primary from pinned cluster #%d to healthy cluster #%d/%d (reason=%s) (N4-3).",
                pinned_idx, _idx, len(candidate_uris), switch_reason,
            )
    elif _idx == pinned_idx:
        _LAST_LOGGED_AUTO_SWITCH = None
    MONGO_PRIMARY_STATUS = {
        "degraded": False,
        "pinned_index": pinned_idx,
        "active_index": _idx,
        "auto_switch": auto_switch,
        "switched_from": pinned_idx if (auto_switch and _idx != pinned_idx) else None,
        "reason": switch_reason,
        "policy": "in_memory_tombstoned_buffer_no_cross_cluster_writes",
        "updated_at": time.time(),
    }
    _db_name = _extract_mongo_db_name(_uri, default="Anonymous")
    _async_cli = motor_cls(_uri, **pool_opts)
    _a_db = _async_cli[_db_name] if hasattr(_async_cli, '__getitem__') else getattr(_async_cli, _db_name, getattr(_async_cli, 'Anonymous', None))
    _s_db = _cand_sync[_db_name] if hasattr(_cand_sync, '__getitem__') else getattr(_cand_sync, _db_name, getattr(_cand_sync, 'Anonymous', None))
    return (_idx, _cand_sync, _async_cli, _a_db, _s_db, _used_mb)


def _rebind_live_mongo_handles(new_db, new_mongodb, new_mongo, *, reload_sudo: bool = True) -> None:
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
        # S4-2: Invalidate stale in-memory seen/sudo caches across live MongoDB rebind
        if hasattr(_ch, "_SEEN_SERVED_CHATS"):
            _ch._SEEN_SERVED_CHATS.clear()
        if hasattr(_us, "_SEEN_SERVED_USERS"):
            _us._SEEN_SERVED_USERS.clear()
        if hasattr(_us, "_SEEN_DM_USERS"):
            _us._SEEN_DM_USERS.clear()
        if hasattr(_su, "invalidate_sudoers_cache"):
            _su.invalidate_sudoers_cache()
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
        if reload_sudo and getattr(new_mongodb, "is_in_memory", None) is not True and callable(globals().get("sudo")):
            try:
                sudo()
            except Exception:
                pass
    except Exception:
        pass


_MONGO_RETRY_IN_FLIGHT = False


def _natural_upsert_filter(doc: dict) -> dict | None:
    """Derive a deterministic idempotent upsert filter for an InMemoryCollection doc (N4-4)."""
    if "_id" in doc and not str(doc["_id"]).startswith("mem_"):
        return {"_id": doc["_id"]}
    for key_tuple in (
        ("bot_id", "user_id"),
        ("bot_id", "chat_id"),
        ("scope_key", "_meta"),
        ("token_hash",),
        ("session_hash",),
        ("user_id",),
        ("chat_id",),
        ("bot_id",),
        ("word", "content"),
        ("word",),
        ("_meta",),
    ):
        if all(k in doc and doc[k] is not None for k in key_tuple):
            return {k: doc[k] for k in key_tuple}
    return None


async def _migrate_in_memory_writes(old_mem_db, new_async_db) -> int:
    """Replay buffered mutations and delete tombstones in recorded sequence order into recovered MongoDB (N4-4/W4-4/8r)."""
    if getattr(old_mem_db, "is_in_memory", None) is not True:
        return 0
    migrated = 0
    cols = getattr(old_mem_db, "_cols", {}) or {}
    for col_name, mem_col in list(cols.items()):
        ops = sorted(list(getattr(mem_col, "_ops", []) or []), key=lambda x: x[0])
        if ops:
            target_col = new_async_db[col_name]
            failed_idx = None
            covered_ids = set()
            covered_filters = []
            for idx_op, (_seq, op, payload) in enumerate(ops):
                try:
                    if op == "delete_one":
                        await asyncio.wait_for(target_col.delete_one(payload), timeout=3.0)
                        migrated += 1
                    elif op == "delete_many":
                        await asyncio.wait_for(target_col.delete_many(payload), timeout=3.0)
                        migrated += 1
                    elif op == "insert":
                        doc_body = {k: v for k, v in (payload or {}).items() if k != "_id"}
                        if not doc_body:
                            continue
                        if isinstance(payload, dict) and payload.get("_id") is not None:
                            covered_ids.add(payload.get("_id"))
                        filt = _natural_upsert_filter(payload)
                        if filt:
                            covered_filters.append(filt)
                            await asyncio.wait_for(target_col.update_one(filt, {"$set": doc_body}, upsert=True), timeout=3.0)
                        else:
                            await asyncio.wait_for(target_col.insert_one(doc_body), timeout=3.0)
                        migrated += 1
                    elif op == "update_one":
                        u_filt, u_upd, u_upsert = payload
                        if isinstance(u_filt, dict):
                            covered_filters.append(u_filt)
                        is_ops = isinstance(u_upd, dict) and any(str(k).startswith("$") for k in u_upd)
                        upd_arg = u_upd if is_ops else {"$set": {k: v for k, v in (u_upd or {}).items() if k != "_id"}}
                        await asyncio.wait_for(target_col.update_one(u_filt, upd_arg, upsert=u_upsert), timeout=3.0)
                        migrated += 1
                    elif op == "update_many":
                        u_filt, u_upd, _u_upsert = payload
                        if isinstance(u_filt, dict):
                            covered_filters.append(u_filt)
                        is_ops = isinstance(u_upd, dict) and any(str(k).startswith("$") for k in u_upd)
                        upd_arg = u_upd if is_ops else {"$set": {k: v for k, v in (u_upd or {}).items() if k != "_id"}}
                        await asyncio.wait_for(target_col.update_many(u_filt, upd_arg), timeout=3.0)
                        migrated += 1
                except Exception as exc:
                    failed_idx = idx_op
                    LOGGER.error(
                        "InMemory replay failed on collection '%s' op #%d (%s): %s — retaining %d pending op(s) & tombstones for retry (W4-4/8r).",
                        col_name, idx_op, op, exc, len(ops) - idx_op,
                    )
                    break
            if failed_idx is not None:
                if hasattr(mem_col, "_ops"):
                    mem_col._ops[:] = ops[failed_idx:]
                continue
            # All ops succeeded: clear ops & tombstones, then replay any unrecorded _data docs not covered by ops (8r)
            if hasattr(mem_col, "_ops"):
                mem_col._ops.clear()
            if hasattr(mem_col, "_tombstones"):
                mem_col._tombstones.clear()
            extra_docs = list(getattr(mem_col, "_data", []) or [])
            matcher = getattr(mem_col, "_matches", None)
            for doc in extra_docs:
                if not isinstance(doc, dict):
                    continue
                if doc.get("_id") in covered_ids:
                    continue
                if callable(matcher) and any(matcher(doc, cf) for cf in covered_filters):
                    continue
                payload = {k: v for k, v in doc.items() if k != "_id"}
                if not payload:
                    continue
                try:
                    filt = _natural_upsert_filter(doc)
                    if filt:
                        await asyncio.wait_for(target_col.update_one(filt, {"$set": payload}, upsert=True), timeout=3.0)
                    else:
                        await asyncio.wait_for(target_col.insert_one(payload), timeout=3.0)
                    migrated += 1
                except Exception as exc:
                    LOGGER.error("InMemory replay failed for unrecorded doc in '%s': %s (W4-4/8r).", col_name, exc)
            continue
        tombstones = list(getattr(mem_col, "_tombstones", []) or [])
        docs = list(getattr(mem_col, "_data", []) or [])
        if not tombstones and not docs:
            continue
        target_col = new_async_db[col_name]
        tomb_failed_idx = None
        for t_idx, tomb in enumerate(tombstones):
            try:
                if isinstance(tomb, tuple) and len(tomb) == 2:
                    t_kind, t_filt = tomb
                else:
                    t_kind, t_filt = "many", tomb
                if t_kind == "one":
                    await asyncio.wait_for(target_col.delete_one(t_filt), timeout=3.0)
                else:
                    await asyncio.wait_for(target_col.delete_many(t_filt), timeout=3.0)
                migrated += 1
            except Exception as exc:
                tomb_failed_idx = t_idx
                LOGGER.error(
                    "InMemory tombstone replay failed on collection '%s' tombstone #%d: %s — retaining %d pending tombstone(s) (W4-4/8r).",
                    col_name, t_idx, exc, len(tombstones) - t_idx,
                )
                break
        if tomb_failed_idx is not None:
            if hasattr(mem_col, "_tombstones"):
                mem_col._tombstones[:] = tombstones[tomb_failed_idx:]
            continue
        if hasattr(mem_col, "_tombstones"):
            mem_col._tombstones.clear()
        for doc in docs:
            try:
                payload = {k: v for k, v in doc.items() if k != "_id"}
                if not payload:
                    continue
                filt = _natural_upsert_filter(doc)
                if filt:
                    await asyncio.wait_for(target_col.update_one(filt, {"$set": payload}, upsert=True), timeout=3.0)
                else:
                    await asyncio.wait_for(target_col.insert_one(payload), timeout=3.0)
                migrated += 1
            except Exception as exc:
                LOGGER.error("InMemory doc replay failed on collection '%s': %s (W4-4/8r).", col_name, exc)
    return migrated


_PENDING_IN_MEMORY_REPLAYS: list = []


def _has_pending_in_memory_ops(mem_db) -> bool:
    cols = getattr(mem_db, "_cols", None)
    if not isinstance(cols, dict):
        return False
    for col in cols.values():
        if getattr(col, "_ops", None) or getattr(col, "_tombstones", None):
            return True
    return False


async def _drain_pending_in_memory_replays(target_db) -> int:
    if not _PENDING_IN_MEMORY_REPLAYS or getattr(target_db, "is_in_memory", None) is True:
        return 0
    total = 0
    still_pending = []
    for pending_mem in _PENDING_IN_MEMORY_REPLAYS:
        total += await _migrate_in_memory_writes(pending_mem, target_db)
        if _has_pending_in_memory_ops(pending_mem):
            still_pending.append(pending_mem)
    _PENDING_IN_MEMORY_REPLAYS[:] = still_pending
    return total


async def retry_primary_mongo_boot(candidate_uris: list[str] | None = None, *, mongo_cls=None, motor_cls=None) -> bool:
    """Recover live MongoDB + shard router in background if cold-boot timed out into InMemoryDatabase (N4-4/8r2)."""
    global _MONGO_RETRY_IN_FLIGHT
    if getattr(db, "is_in_memory", None) is not True:
        await _drain_pending_in_memory_replays(db)
        try:
            from nexichat.storage_engine.user_graph import user_graph_store
            user_graph_store.drain_pending_deletes()
        except Exception:
            pass
        return True
    if _MONGO_RETRY_IN_FLIGHT:
        return False
    uris = list(candidate_uris if candidate_uris is not None else _mongo_candidate_uris)
    if not uris:
        return False
    _MONGO_RETRY_IN_FLIGHT = True

    _probe_timed_out = False

    def _run_probe_single_flight():
        global _MONGO_RETRY_IN_FLIGHT
        try:
            probe_out = _probe_primary_mongo_sync(uris, mongo_cls=mongo_cls, motor_cls=motor_cls, budget_s=18.0)
            if _probe_timed_out and probe_out is not None:
                for _late_cli in (probe_out[1], probe_out[2]):
                    if _late_cli is not None and hasattr(_late_cli, "close"):
                        try:
                            _late_cli.close()
                        except Exception:
                            pass
                return None
            return probe_out
        finally:
            _MONGO_RETRY_IN_FLIGHT = False

    try:
        res = await asyncio.wait_for(
            asyncio.to_thread(_run_probe_single_flight),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        _probe_timed_out = True
        # Leave _MONGO_RETRY_IN_FLIGHT True until the worker thread actually exits (T1-11)
        return False
    if res is None:
        return False
    _idx, _sync_cli, _async_cli, _new_db, _new_mdb, _used_mb = res
    old_mem = db
    migrated = await _migrate_in_memory_writes(old_mem, _new_db)
    if _has_pending_in_memory_ops(old_mem) and old_mem not in _PENDING_IN_MEMORY_REPLAYS:
        _PENDING_IN_MEMORY_REPLAYS.append(old_mem)
    migrated += await _drain_pending_in_memory_replays(_new_db)
    _rebind_live_mongo_handles(_new_db, _new_mdb, _sync_cli, reload_sudo=False)
    global _mongo_async
    _old_async_cli = globals().get("_mongo_async")
    _mongo_async = _async_cli
    if _old_async_cli is not None and _old_async_cli is not _async_cli and hasattr(_old_async_cli, "close"):
        try:
            _old_async_cli.close()
        except Exception:
            pass
    # S1-10: Offload sync pymongo sudo() reload off the asyncio event loop during Mongo rebind
    if getattr(_new_mdb, "is_in_memory", None) is not True and callable(globals().get("sudo")):
        try:
            await asyncio.wait_for(asyncio.to_thread(sudo), timeout=8.0)
        except Exception:
            pass
    _setup_primary_mongo_indexes_and_shards(_new_mdb, _new_db, uris, _idx - 1, _used_mb)
    try:
        from nexichat.storage_engine.user_graph import user_graph_store
        user_graph_store.drain_pending_deletes()
    except Exception:
        pass
    LOGGER.info(
        "Background recovery connected to MongoDB cluster #%d/%d (used=%.1fMB, migrated=%d, pending_replay_dbs=%d).",
        _idx,
        len(uris),
        _used_mb,
        migrated,
        len(_PENDING_IN_MEMORY_REPLAYS),
    )
    return True


_mongo_candidate_uris = _collect_mongo_candidate_uris()

if _mongo_candidate_uris and "unittest" not in sys.modules and not config.is_env_true("TESTING"):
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
            _active_db_name = getattr(db, "name", None) or _extract_mongo_db_name(_mongo_candidate_uris[_idx - 1], default="Anonymous")
            LOGGER.info(
                f"Connected to MongoDB Atlas cluster #{_idx}/{len(_mongo_candidate_uris)} "
                f"(unified DB: {_active_db_name}, used={_used_mb:.1f}MB, pool<=4 Koyeb-tuned)."
            )
    except Exception as e:
        LOGGER.warning(f"MongoDB driver initialization failed: {e}")

    if not _connected_mongo:
        if MONGO_PRIMARY_DEGRADED:
            LOGGER.warning("Pinned MongoDB primary unavailable at boot (degraded mode active). Falling back to tombstoned in-memory buffer (background recovery armed).")
        else:
            LOGGER.warning("All configured MongoDB clusters failed at boot. Falling back to in-memory store (background recovery armed).")
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            mongo_shard_router.configure(_mongo_candidate_uris)
            mongo_shard_router.set_degraded_mode(True)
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

def sync_sudoers_filter(sudo_ids) -> None:
    """Rebuild live Pyrogram SUDOERS filter immediately on sudo add/remove (N4-12)."""
    try:
        SUDOERS.clear()
        if int(getattr(config, 'OWNER_ID', 0) or 0) > 0:
            SUDOERS.add(int(config.OWNER_ID))
        for uid in (sudo_ids or []):
            try:
                u = int(uid)
                if u > 0:
                    SUDOERS.add(u)
            except (ValueError, TypeError):
                continue
    except Exception:
        pass


def _invalidate_cowner_cache_safe(bot_id=None) -> None:
    try:
        from nexichat.mplugin.helpers.cowner import invalidate_clone_owner_cache
        invalidate_clone_owner_cache(bot_id)
    except Exception:
        pass


async def load_clone_owners():
    try:
        cursor = cloneownerdb.find()
        if hasattr(cursor, "to_list"):
            entries = await asyncio.wait_for(cursor.to_list(length=50000), timeout=15.0)
        else:
            entries = []
            async for entry in cursor:
                entries.append(entry)
        fresh_bot = {}
        fresh_id = {}
        dup_count = 0
        invalid_count = 0
        for entry in entries:
            raw_bid = entry.get("bot_id")
            raw_cid = entry.get("clone_id")
            raw_uid = entry.get("user_id")
            is_id_row = raw_bid is None and raw_cid is not None
            raw_key = raw_cid if is_id_row else raw_bid
            try:
                if isinstance(raw_key, bool) or isinstance(raw_uid, bool):
                    raise ValueError("bool id")
                key_id = int(raw_key)
                user_id = int(raw_uid)
                if key_id <= 0 or user_id <= 0:
                    raise ValueError("non-positive id")
            except (TypeError, ValueError):
                invalid_count += 1
                continue
            target_map = fresh_id if is_id_row else fresh_bot
            if key_id in target_map:
                dup_count += 1
            target_map[key_id] = user_id
        if dup_count or invalid_count:
            LOGGER.warning("load_clone_owners: skipped %d invalid and saw %d duplicate bot_id entries (U4-10)", invalid_count, dup_count)
        BOT_CLONE_OWNERS.clear()
        BOT_CLONE_OWNERS.update(fresh_bot)
        ID_CLONE_OWNERS.clear()
        ID_CLONE_OWNERS.update(fresh_id)
        CLONE_OWNERS.clear()
        CLONE_OWNERS.update(fresh_id)
        CLONE_OWNERS.update(fresh_bot)
        _invalidate_cowner_cache_safe(None)
    except Exception as e:
        LOGGER.warning(f"Failed to load clone owners: {e}")


async def save_clonebot_owner(bot_id, user_id):
    await asyncio.wait_for(cloneownerdb.update_one(
        {"bot_id": bot_id},
        {"$set": {"user_id": user_id, "kind": "bot"}},
        upsert=True
    ), timeout=6.0)
    BOT_CLONE_OWNERS[bot_id] = user_id
    CLONE_OWNERS[bot_id] = user_id
    _invalidate_cowner_cache_safe(bot_id)


async def get_clone_owner(bot_id):
    data = await asyncio.wait_for(cloneownerdb.find_one({"bot_id": bot_id}), timeout=6.0)
    if data:
        return data["user_id"]
    return None


async def delete_clone_owner(bot_id, kind=None):
    norm_kind = None if kind is None else ("id" if str(kind).lower() == "id" else "bot")
    if norm_kind == "bot":
        await asyncio.wait_for(cloneownerdb.delete_many({"bot_id": bot_id}), timeout=6.0)
        BOT_CLONE_OWNERS.pop(bot_id, None)
        if bot_id in ID_CLONE_OWNERS:
            CLONE_OWNERS[bot_id] = ID_CLONE_OWNERS[bot_id]
        else:
            CLONE_OWNERS.pop(bot_id, None)
    elif norm_kind == "id":
        await asyncio.wait_for(cloneownerdb.delete_many({"clone_id": bot_id}), timeout=6.0)
        ID_CLONE_OWNERS.pop(bot_id, None)
        if bot_id in BOT_CLONE_OWNERS:
            CLONE_OWNERS[bot_id] = BOT_CLONE_OWNERS[bot_id]
        else:
            CLONE_OWNERS.pop(bot_id, None)
    else:
        try:
            await asyncio.wait_for(
                cloneownerdb.delete_many({"$or": [{"bot_id": bot_id}, {"clone_id": bot_id}]}),
                timeout=6.0,
            )
        except Exception:
            await asyncio.wait_for(cloneownerdb.delete_one({"bot_id": bot_id}), timeout=6.0)
            try:
                await asyncio.wait_for(cloneownerdb.delete_one({"clone_id": bot_id}), timeout=6.0)
            except Exception:
                pass
        BOT_CLONE_OWNERS.pop(bot_id, None)
        ID_CLONE_OWNERS.pop(bot_id, None)
        CLONE_OWNERS.pop(bot_id, None)
    _invalidate_cowner_cache_safe(bot_id)


async def save_idclonebot_owner(clone_id, user_id):
    await asyncio.wait_for(cloneownerdb.update_one(
        {"clone_id": clone_id},
        {"$set": {"user_id": user_id, "kind": "id"}},
        upsert=True
    ), timeout=6.0)
    ID_CLONE_OWNERS[clone_id] = user_id
    if clone_id not in BOT_CLONE_OWNERS:
        CLONE_OWNERS[clone_id] = user_id
    _invalidate_cowner_cache_safe(clone_id)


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
            workers=safe_env_int("PYROGRAM_WORKERS", 2, low=1, high=16),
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


from nexichat.utils.leader_gate import install_central_leader_gate as _install_central_leader_gate

_install_central_leader_gate(client_cls=Client)
sudo()
nexichat = VIPClient()
_install_central_leader_gate(client_cls=VIPClient, client_instance=nexichat)
