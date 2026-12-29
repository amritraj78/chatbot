"""Multi-instance MongoDB concurrency guard: config fingerprint, coordination cluster, OCC, per-user locks, forget tombstones, and shard write queue."""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import logging
import os
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

def normalize_cluster_identity(uri: str) -> str:
    from nexichat.storage_engine.shard_helpers import normalize_cluster_identity as _nci
    return _nci(uri)
from nexichat.utils.cache_utils import BoundedDict

logger = logging.getLogger(__name__)

CANONICAL_MAIN_BOT_ID: int = 0
_USER_LOCK_TTL_S: float = 30.0
_OCC_MAX_RETRIES: int = 3


def _after_return_document() -> Any:
    """Return pymongo.ReturnDocument.AFTER when available (with bool True fallback)."""
    try:
        from pymongo import ReturnDocument
        return ReturnDocument.AFTER
    except Exception:
        return True

# Local mirror of Mongo forget tombstones (exempt from cache trim)
_FORGET_TOMBSTONE_RAM: Dict[Tuple[Any, int], float] = BoundedDict(max_size=5000)
_CONFIG_GUARD_STATE: Dict[str, Any] = {
    "fingerprint": "",
    "matched": True,
    "remote_fingerprint": "",
    "coord_cluster_idx": 0,
    "checked": False,
    "alert_sent": False,
}


def normalize_bot_id(bot_id: Any) -> Any:
    """Normalize main bot_id variants (None, '', 0, '0', 'main') to one canonical value (0)."""
    if bot_id is None:
        return CANONICAL_MAIN_BOT_ID
    if isinstance(bot_id, bool):
        return CANONICAL_MAIN_BOT_ID
    if isinstance(bot_id, int):
        return CANONICAL_MAIN_BOT_ID if bot_id == 0 else bot_id
    s = str(bot_id).strip()
    if not s or s.lower() in ("0", "main", "none"):
        return CANONICAL_MAIN_BOT_ID
    try:
        iv = int(s, 10)
        return CANONICAL_MAIN_BOT_ID if iv == 0 else iv
    except ValueError:
        return s


def is_main_bot_id(bot_id: Any) -> bool:
    return normalize_bot_id(bot_id) == CANONICAL_MAIN_BOT_ID


def is_in_memory_db(db_obj: Any) -> bool:
    """Return True for None or InMemory mocks without triggering PyMongo bool() checks."""
    if db_obj is None:
        return True
    if getattr(db_obj, "is_in_memory", None) is True:
        return True
    return "inmemory" in type(db_obj).__name__.lower()


def is_async_mongo_collection(db_obj: Any, coll_name: str = "user_graph") -> bool:
    """Return True when db_obj[coll_name] is an async Motor/PyMongo collection."""
    if is_in_memory_db(db_obj):
        return False
    col = db_obj[coll_name] if hasattr(db_obj, "__getitem__") else getattr(db_obj, coll_name, None)
    if col is None:
        return False
    find_fn = getattr(col, "find_one", None)
    mod_name = type(col).__module__.lower()
    return bool(inspect.iscoroutinefunction(find_fn) or "motor" in mod_name or "asynchronous" in mod_name)


def build_user_scope_filter(user_id: int, bot_id: Any = 0) -> Dict[str, Any]:
    """Canonical (user_id, bot_id) filter using single normalized bot_id."""
    return {"user_id": int(user_id), "bot_id": normalize_bot_id(bot_id)}


def build_legacy_main_bot_or() -> List[Dict[str, Any]]:
    return [
        {"bot_id": CANONICAL_MAIN_BOT_ID},
        {"bot_id": {"$exists": False}},
        {"bot_id": None},
        {"bot_id": ""},
        {"bot_id": "0"},
        {"bot_id": "main"},
    ]


def extract_mongo_db_name(uri: str, default: str = "Anonymous") -> str:
    """Extract explicit database name from MongoDB URI path consistently across primary and shards."""
    raw = str(uri or "").strip()
    if not raw:
        return default
    try:
        from urllib.parse import urlsplit
        sp = urlsplit(raw)
        path = (sp.path or "").strip("/")
        if path:
            db_part = path.split("/", 1)[0].strip()
            if db_part and all(c.isalnum() or c in ("_", "-") for c in db_part):
                return db_part
    except Exception:
        pass
    return default


def compute_cluster_config_fingerprint(
    uris: List[str],
    *,
    primary_index: int = 1,
    auto_switch: bool = False,
) -> str:
    """Credential-free SHA-256 fingerprint of ordered cluster identities, primary_index, auto_switch & DB names."""
    clean = [str(u).strip() for u in (uris or []) if str(u).strip()]
    ordered_ids = [normalize_cluster_identity(u) for u in clean]
    db_names = [extract_mongo_db_name(u, default="Anonymous") for u in clean]
    payload = "|".join([
        f"n={len(ordered_ids)}",
        "ids=" + ",".join(ordered_ids),
        f"primary={int(primary_index)}",
        f"auto_switch={1 if auto_switch else 0}",
        "dbs=" + ",".join(db_names),
    ])
    return hashlib.sha256(payload.encode("utf-8", errors="ignore")).hexdigest()[:16]


def get_coordination_cluster_index(uris: List[str]) -> int:
    """Deterministic hash-ring-designated fixed cluster index independent of URI ordering & MONGO_PRIMARY_INDEX."""
    clean = [str(u).strip() for u in (uris or []) if str(u).strip()]
    if len(clean) <= 1:
        return 0
    best_idx = 0
    best_hash: Optional[bytes] = None
    for idx, uri in enumerate(clean):
        cid = normalize_cluster_identity(uri) or f"shard:{idx}"
        h = hashlib.sha256(f"nexi_coord_cluster:{cid}".encode("utf-8", errors="ignore")).digest()
        if best_hash is None or h < best_hash:
            best_hash = h
            best_idx = idx
    return best_idx


def get_config_guard_snapshot() -> Dict[str, Any]:
    return dict(_CONFIG_GUARD_STATE)


def _is_dup_key_exc(exc: Exception) -> bool:
    if getattr(exc, "code", None) == 11000:
        return True
    low = f"{type(exc).__name__} {exc}".lower()
    return ("e11000" in low) or ("duplicate" in low)


async def verify_or_register_cluster_config_async(
    coord_db: Any,
    fingerprint: str,
    *,
    instance_id: str,
    cluster_count: int = 1,
    coord_cluster_idx: int = 0,
    timeout_s: float = 5.0,
) -> Tuple[bool, str]:
    """Fail-closed config identity guard on fixed coordination cluster (`instance_config`)."""
    _CONFIG_GUARD_STATE["fingerprint"] = str(fingerprint or "")
    _CONFIG_GUARD_STATE["coord_cluster_idx"] = int(coord_cluster_idx)
    if not fingerprint:
        return True, ""
    if coord_db is None or "inmemory" in type(coord_db).__name__.lower():
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = True
        return True, fingerprint
    try:
        coll = coord_db["instance_config"]
        res = coll.find_one({"_id": "cluster_config_identity"})
        doc = await asyncio.wait_for(res, timeout=timeout_s) if inspect.isawaitable(res) else res
        now = time.time()
        if isinstance(doc, dict) and doc.get("fingerprint"):
            remote_fp = str(doc["fingerprint"])
            matched = remote_fp == fingerprint
            _CONFIG_GUARD_STATE["checked"] = True
            _CONFIG_GUARD_STATE["matched"] = matched
            _CONFIG_GUARD_STATE["remote_fingerprint"] = remote_fp
            if not matched:
                _allow_reset = os.getenv("MONGO_RESET_CONFIG_IDENTITY", "").strip().lower() in ("1", "true", "yes")
                if _allow_reset:
                    _other_active = False
                    try:
                        _lcoll = coord_db["instance_leases"]
                        _lres = _lcoll.find_one({"_id": "nexichat_primary_worker"})
                        _ldoc = await asyncio.wait_for(_lres, timeout=timeout_s) if inspect.isawaitable(_lres) else _lres
                        if isinstance(_ldoc, dict):
                            _lowner = str(_ldoc.get("owner") or "")
                            _lexp = float(_ldoc.get("expires_at") or 0.0)
                            if _lowner and _lowner != str(instance_id) and _lexp > now:
                                _other_active = True
                    except Exception:
                        _other_active = True
                    if not _other_active:
                        ures = coll.update_one(
                            {"_id": "cluster_config_identity", "fingerprint": remote_fp},
                            {
                                "$set": {
                                    "fingerprint": fingerprint,
                                    "cluster_count": int(cluster_count),
                                    "writer_id": str(instance_id)[:64],
                                    "updated_at": now,
                                }
                            },
                        )
                        if inspect.isawaitable(ures):
                            await asyncio.wait_for(ures, timeout=timeout_s)
                        _rchk = coll.find_one({"_id": "cluster_config_identity"})
                        _dchk = await asyncio.wait_for(_rchk, timeout=timeout_s) if inspect.isawaitable(_rchk) else _rchk
                        _new_remote = str((_dchk or {}).get("fingerprint") or "")
                        if _new_remote == fingerprint:
                            _CONFIG_GUARD_STATE["checked"] = True
                            _CONFIG_GUARD_STATE["matched"] = True
                            _CONFIG_GUARD_STATE["remote_fingerprint"] = fingerprint
                            logger.warning(
                                "MONGO_RESET_CONFIG_IDENTITY rebound cluster_config_identity %s -> %s (old owner=%s, lease inactive). Remove MONGO_RESET_CONFIG_IDENTITY after confirming ACTIVE.",
                                remote_fp,
                                fingerprint,
                                str(doc.get("writer_id") or "")[:32],
                            )
                            return True, fingerprint
                    else:
                        logger.error(
                            "MONGO_RESET_CONFIG_IDENTITY refused: another leader lease is still active (local=%s remote=%s). Stop the old instance first.",
                            fingerprint,
                            remote_fp,
                        )
                logger.error(
                    "CLUSTER CONFIG FINGERPRINT MISMATCH: local=%s remote=%s (owner=%s). Refusing leadership (STANDBY).",
                    fingerprint,
                    remote_fp,
                    str(doc.get("writer_id") or "")[:32],
                )
            return matched, remote_fp
        # Register atomically (only if absent)
        try:
            ins_doc = {
                "_id": "cluster_config_identity",
                "fingerprint": fingerprint,
                "cluster_count": int(cluster_count),
                "writer_id": str(instance_id)[:64],
                "updated_at": now,
            }
            if hasattr(coll, "insert_one"):
                ires = coll.insert_one(ins_doc)
                if inspect.isawaitable(ires):
                    await asyncio.wait_for(ires, timeout=timeout_s)
            else:
                ures = coll.update_one({"_id": "cluster_config_identity"}, {"$setOnInsert": ins_doc}, upsert=True)
                if inspect.isawaitable(ures):
                    await asyncio.wait_for(ures, timeout=timeout_s)
        except Exception as ins_exc:
            if not _is_dup_key_exc(ins_exc):
                raise
        # Re-read after insert/race to confirm winner
        res2 = coll.find_one({"_id": "cluster_config_identity"})
        doc2 = await asyncio.wait_for(res2, timeout=timeout_s) if inspect.isawaitable(res2) else res2
        remote_fp = str((doc2 or {}).get("fingerprint") or fingerprint)
        matched = remote_fp == fingerprint
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = matched
        _CONFIG_GUARD_STATE["remote_fingerprint"] = remote_fp
        return matched, remote_fp
    except Exception as exc:
        logger.warning("Cluster config identity check failed (fail-closed): %s", type(exc).__name__)
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = False
        return False, ""


def verify_or_register_cluster_config_sync(
    coord_db: Any,
    fingerprint: str,
    *,
    instance_id: str,
    cluster_count: int = 1,
    coord_cluster_idx: int = 0,
) -> Tuple[bool, str]:
    """Sync variant of fail-closed config identity guard."""
    _CONFIG_GUARD_STATE["fingerprint"] = str(fingerprint or "")
    _CONFIG_GUARD_STATE["coord_cluster_idx"] = int(coord_cluster_idx)
    if not fingerprint:
        return True, ""
    if coord_db is None or "inmemory" in type(coord_db).__name__.lower():
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = True
        return True, fingerprint
    try:
        coll = coord_db["instance_config"]
        doc = coll.find_one({"_id": "cluster_config_identity"})
        if inspect.isawaitable(doc):
            if hasattr(doc, "close"):
                doc.close()
            return False, ""
        now = time.time()
        if isinstance(doc, dict) and doc.get("fingerprint"):
            remote_fp = str(doc["fingerprint"])
            matched = remote_fp == fingerprint
            _CONFIG_GUARD_STATE["checked"] = True
            _CONFIG_GUARD_STATE["matched"] = matched
            _CONFIG_GUARD_STATE["remote_fingerprint"] = remote_fp
            return matched, remote_fp
        ins_doc = {
            "_id": "cluster_config_identity",
            "fingerprint": fingerprint,
            "cluster_count": int(cluster_count),
            "writer_id": str(instance_id)[:64],
            "updated_at": now,
        }
        try:
            if hasattr(coll, "insert_one"):
                r = coll.insert_one(ins_doc)
                if inspect.isawaitable(r) and hasattr(r, "close"):
                    r.close()
            else:
                r = coll.update_one({"_id": "cluster_config_identity"}, {"$setOnInsert": ins_doc}, upsert=True)
                if inspect.isawaitable(r) and hasattr(r, "close"):
                    r.close()
        except Exception as ins_exc:
            if not _is_dup_key_exc(ins_exc):
                raise
        doc2 = coll.find_one({"_id": "cluster_config_identity"})
        if inspect.isawaitable(doc2):
            if hasattr(doc2, "close"):
                doc2.close()
            return False, ""
        remote_fp = str((doc2 or {}).get("fingerprint") or fingerprint)
        matched = remote_fp == fingerprint
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = matched
        _CONFIG_GUARD_STATE["remote_fingerprint"] = remote_fp
        return matched, remote_fp
    except Exception:
        _CONFIG_GUARD_STATE["checked"] = True
        _CONFIG_GUARD_STATE["matched"] = False
        return False, ""


# ==============================================================================
# DURABLE MONGO FORGET TOMBSTONES
# ==============================================================================

def _tombstone_doc_id(user_id: int, bot_id: Any = 0) -> str:
    return f"forget:{normalize_bot_id(bot_id)}:{int(user_id)}"


def _get_live_coord_db(async_mode: bool = True) -> Any:
    try:
        from nexichat.storage_engine.shard_router import mongo_shard_router
        db_obj = mongo_shard_router.get_coordination_async_db() if async_mode else mongo_shard_router.get_coordination_sync_db()
        if db_obj is not None:
            return db_obj
    except Exception:
        pass
    try:
        import nexichat as _nx
        return getattr(_nx, "db", None)
    except Exception:
        return None


def record_forget_tombstone_ram(user_id: int, bot_id: Any, forget_ts: float) -> None:
    key = (normalize_bot_id(bot_id), int(user_id))
    prev = float(_FORGET_TOMBSTONE_RAM.get(key, 0.0) or 0.0)
    if float(forget_ts) > prev:
        _FORGET_TOMBSTONE_RAM[key] = float(forget_ts)


def get_forget_tombstone_ram(user_id: int, bot_id: Any = 0) -> float:
    return float(_FORGET_TOMBSTONE_RAM.get((normalize_bot_id(bot_id), int(user_id)), 0.0) or 0.0)


async def write_forget_tombstone_async(
    user_id: int,
    bot_id: Any = 0,
    forget_ts: Optional[float] = None,
    *,
    dbs: Optional[List[Any]] = None,
    writer_id: str = "",
) -> bool:
    """Persist durable forget tombstone in MongoDB (coordination cluster + user shard)."""
    uid = int(user_id)
    nbid = normalize_bot_id(bot_id)
    ts = float(forget_ts if forget_ts is not None else time.time())
    record_forget_tombstone_ram(uid, nbid, ts)
    targets: List[Any] = []
    if dbs:
        targets.extend(d for d in dbs if d is not None)
    else:
        cdb = _get_live_coord_db(async_mode=True)
        if cdb is not None:
            targets.append(cdb)
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            sdb = mongo_shard_router.get_async_db_for_user(uid)
            if sdb is not None and sdb not in targets:
                targets.append(sdb)
        except Exception:
            pass
    doc_id = _tombstone_doc_id(uid, nbid)
    ok_any = False
    for db_obj in targets:
        if db_obj is None or "inmemory" in type(db_obj).__name__.lower():
            continue
        try:
            coll = db_obj["forget_tombstones"]
            res = coll.update_one(
                {"_id": doc_id},
                {
                    "$max": {"forget_ts": ts},
                    "$set": {"user_id": uid, "bot_id": nbid, "updated_at": ts, "writer_id": str(writer_id)[:64]},
                },
                upsert=True,
            )
            if inspect.isawaitable(res):
                await asyncio.wait_for(res, timeout=4.0)
            ok_any = True
        except Exception:
            continue
    return ok_any


async def get_forget_tombstone_ts_async(
    user_id: int,
    bot_id: Any = 0,
    *,
    dbs: Optional[List[Any]] = None,
) -> float:
    """Read durable forget tombstone timestamp from RAM + MongoDB (returns max ts)."""
    uid = int(user_id)
    nbid = normalize_bot_id(bot_id)
    best = get_forget_tombstone_ram(uid, nbid)
    targets: List[Any] = []
    if dbs:
        targets.extend(d for d in dbs if d is not None)
    else:
        cdb = _get_live_coord_db(async_mode=True)
        if cdb is not None:
            targets.append(cdb)
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            sdb = mongo_shard_router.get_async_db_for_user(uid)
            if sdb is not None and sdb not in targets:
                targets.append(sdb)
        except Exception:
            pass
    doc_id = _tombstone_doc_id(uid, nbid)
    for db_obj in targets:
        if db_obj is None or "inmemory" in type(db_obj).__name__.lower():
            continue
        try:
            coll = db_obj["forget_tombstones"]
            res = coll.find_one({"_id": doc_id})
            doc = await asyncio.wait_for(res, timeout=3.0) if inspect.isawaitable(res) else res
            if isinstance(doc, dict):
                fts = float(doc.get("forget_ts") or 0.0)
                if fts > best:
                    best = fts
                    record_forget_tombstone_ram(uid, nbid, fts)
        except Exception:
            continue
    return best


def get_forget_tombstone_ts_sync(
    user_id: int,
    bot_id: Any = 0,
    *,
    dbs: Optional[List[Any]] = None,
) -> float:
    """Sync check of durable forget tombstone (for sync user_graph flush paths)."""
    uid = int(user_id)
    nbid = normalize_bot_id(bot_id)
    best = get_forget_tombstone_ram(uid, nbid)
    targets: List[Any] = []
    if dbs:
        targets.extend(d for d in dbs if d is not None)
    else:
        cdb = _get_live_coord_db(async_mode=False)
        if cdb is not None:
            targets.append(cdb)
        try:
            from nexichat.storage_engine.shard_router import mongo_shard_router
            sdb = mongo_shard_router.get_db_for_user(uid)
            if sdb is not None and sdb not in targets:
                targets.append(sdb)
        except Exception:
            pass
    doc_id = _tombstone_doc_id(uid, nbid)
    for db_obj in targets:
        if db_obj is None or "inmemory" in type(db_obj).__name__.lower():
            continue
        try:
            coll = db_obj["forget_tombstones"]
            doc = coll.find_one({"_id": doc_id})
            if inspect.isawaitable(doc):
                if hasattr(doc, "close"):
                    doc.close()
                continue
            if isinstance(doc, dict):
                fts = float(doc.get("forget_ts") or 0.0)
                if fts > best:
                    best = fts
                    record_forget_tombstone_ram(uid, nbid, fts)
        except Exception:
            continue
    return best


def write_forget_tombstone_sync(
    user_id: int,
    bot_id: Any = 0,
    forget_ts: Optional[float] = None,
    *,
    dbs: Optional[List[Any]] = None,
    writer_id: str = "",
) -> bool:
    uid = int(user_id)
    nbid = normalize_bot_id(bot_id)
    ts = float(forget_ts if forget_ts is not None else time.time())
    record_forget_tombstone_ram(uid, nbid, ts)
    targets: List[Any] = []
    if dbs:
        targets.extend(d for d in dbs if d is not None)
    else:
        cdb = _get_live_coord_db(async_mode=False)
        if cdb is not None:
            targets.append(cdb)
    doc_id = _tombstone_doc_id(uid, nbid)
    ok_any = False
    for db_obj in targets:
        if db_obj is None or "inmemory" in type(db_obj).__name__.lower():
            continue
        try:
            coll = db_obj["forget_tombstones"]
            res = coll.update_one(
                {"_id": doc_id},
                {
                    "$max": {"forget_ts": ts},
                    "$set": {"user_id": uid, "bot_id": nbid, "updated_at": ts, "writer_id": str(writer_id)[:64]},
                },
                upsert=True,
            )
            if inspect.isawaitable(res):
                if hasattr(res, "close"):
                    res.close()
                continue
            ok_any = True
        except Exception:
            continue
    return ok_any


# ==============================================================================
# CROSS-INSTANCE PER-USER MONGO LOCK (30s TTL + HEARTBEAT)
# ==============================================================================

class _UserWriteLockCM:
    """Cross-instance atomic per-user Mongo lease lock with heartbeat. Never drops messages if busy."""

    def __init__(
        self,
        bot_id: Any,
        user_id: int,
        *,
        coord_db: Any = None,
        ttl_s: float = _USER_LOCK_TTL_S,
        acquire_timeout_s: float = 1.5,
        owner_prefix: str = "",
    ) -> None:
        self._bot_id = bot_id
        self._user_id = user_id
        self._coord_db = coord_db
        self._ttl_s = ttl_s
        self._acquire_timeout_s = acquire_timeout_s
        self._owner_prefix = owner_prefix
        self._acquired = False
        self._hb_task: Optional[asyncio.Task] = None
        self._coll: Any = None
        self._lock_id: str = ""
        self._token: str = ""

    async def __aenter__(self) -> bool:
        nbid = normalize_bot_id(self._bot_id)
        uid = int(self._user_id or 0)
        db_obj = self._coord_db if self._coord_db is not None else _get_live_coord_db(async_mode=True)
        if uid <= 0 or db_obj is None or "inmemory" in type(db_obj).__name__.lower():
            return True

        owner_prefix = self._owner_prefix
        if not owner_prefix:
            try:
                from nexichat.storage_engine.instance_lease import instance_leader_lease
                owner_prefix = instance_leader_lease.instance_id
            except Exception:
                owner_prefix = "inst"
        self._token = f"{owner_prefix}:{uuid.uuid4().hex[:8]}"
        self._lock_id = f"ulock:{nbid}:{uid}"
        self._coll = db_obj["user_write_locks"]
        deadline = time.monotonic() + max(0.05, float(self._acquire_timeout_s))
        ttl = max(5.0, float(self._ttl_s))

        while time.monotonic() < deadline:
            now = time.time()
            try:
                res = self._coll.find_one_and_update(
                    {"_id": self._lock_id, "$or": [{"owner": self._token}, {"expires_at": {"$lte": now}}]},
                    {"$set": {"owner": self._token, "expires_at": now + ttl, "updated_at": now, "user_id": uid, "bot_id": nbid}},
                    upsert=True,
                    return_document=_after_return_document(),
                )
                doc = await asyncio.wait_for(res, timeout=2.0) if inspect.isawaitable(res) else res
                if isinstance(doc, dict) and doc.get("owner") == self._token:
                    self._acquired = True
                    break
                if doc is not None and not isinstance(doc, dict):
                    break
            except Exception as exc:
                if not _is_dup_key_exc(exc):
                    break
            await asyncio.sleep(0.05)

        if self._acquired:
            coll_ref, lock_id_ref, token_ref = self._coll, self._lock_id, self._token

            async def _heartbeat() -> None:
                interval = max(2.0, ttl / 3.0)
                while True:
                    await asyncio.sleep(interval)
                    now_hb = time.time()
                    try:
                        r = coll_ref.update_one(
                            {"_id": lock_id_ref, "owner": token_ref},
                            {"$set": {"expires_at": now_hb + ttl, "updated_at": now_hb}},
                        )
                        if inspect.isawaitable(r):
                            await asyncio.wait_for(r, timeout=2.0)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        return

            from nexichat.utils.tg_compat import track_task
            self._hb_task = track_task(_heartbeat(), name=f"user_lock_hb:{uid}")
        return self._acquired

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> bool:
        if self._hb_task is not None:
            self._hb_task.cancel()
            try:
                await self._hb_task
            except (asyncio.CancelledError, Exception):
                pass
            self._hb_task = None
        if self._acquired and self._coll is not None:
            try:
                dres = self._coll.delete_one({"_id": self._lock_id, "owner": self._token})
                if inspect.isawaitable(dres):
                    await asyncio.wait_for(dres, timeout=2.0)
            except Exception:
                pass
        return False


def user_write_lock(
    bot_id: Any,
    user_id: int,
    *,
    coord_db: Any = None,
    ttl_s: float = _USER_LOCK_TTL_S,
    acquire_timeout_s: float = 1.5,
    owner_prefix: str = "",
) -> _UserWriteLockCM:
    """Cross-instance atomic per-user Mongo lease lock with heartbeat. Never drops messages if busy."""
    return _UserWriteLockCM(
        bot_id,
        user_id,
        coord_db=coord_db,
        ttl_s=ttl_s,
        acquire_timeout_s=acquire_timeout_s,
        owner_prefix=owner_prefix,
    )


# ==============================================================================
# IDEMPOTENT TURN IDS & FIELD-WISE DETERMINISTIC MERGE HELPERS
# ==============================================================================

def make_dm_turn_id(
    bot_id: Any,
    chat_id: int,
    role: str,
    text: str,
    ts: float,
    *,
    message_id: Optional[int] = None,
) -> str:
    """Deterministic idempotent turn id: (bot_id, chat_id, message_id, role) or content hash fallback."""
    nbid = normalize_bot_id(bot_id)
    cid = int(chat_id or 0)
    r = str(role or "user").strip().lower()[:16]
    if message_id is not None and int(message_id or 0) > 0:
        return f"{nbid}:{cid}:{int(message_id)}:{r}"
    norm = " ".join(str(text or "").strip().lower().split())
    bucket = int(float(ts or 0.0) // 5)
    h = hashlib.sha256(f"{nbid}:{cid}:{r}:{bucket}:{norm}".encode("utf-8", errors="ignore")).hexdigest()[:12]
    return f"{nbid}:{cid}:h{h}:{r}"


def _dedupe_turn_list(turns: List[Dict[str, Any]], *, max_len: int = 120, forget_ts: float = 0.0) -> List[Dict[str, Any]]:
    seen_ids: set[str] = set()
    seen_sigs: set[tuple] = set()
    out: List[Dict[str, Any]] = []
    for t in turns:
        if not isinstance(t, dict):
            continue
        txt = str(t.get("text") or "").strip()
        if not txt:
            continue
        ts_val = float(t.get("time") or 0.0)
        if forget_ts > 0.0 and ts_val > 0.0 and ts_val <= forget_ts:
            continue
        tid = str(t.get("id") or "").strip()
        role = str(t.get("role") or "user")
        sig = (role, " ".join(txt.lower().split()), int(ts_val // 5) if ts_val > 0 else 0)
        if tid and tid in seen_ids:
            continue
        if not tid and sig in seen_sigs:
            continue
        if tid:
            seen_ids.add(tid)
        seen_sigs.add(sig)
        out.append(dict(t))
    out.sort(key=lambda x: float(x.get("time") or 0.0))
    return out[-max_len:]


def merge_dm_history_docs(
    remote: Optional[Dict[str, Any]],
    local_turns: List[Dict[str, Any]],
    *,
    user_id: int,
    bot_id: Any = 0,
    user_name: str = "",
    forget_ts: float = 0.0,
) -> Dict[str, Any]:
    """Append-only deterministic merge of DM turns without dropping concurrent remote turns."""
    base_turns = list((remote or {}).get("messages") or [])
    merged = _dedupe_turn_list([*base_turns, *(local_turns or [])], max_len=120, forget_ts=forget_ts)
    out_name = str(user_name or (remote or {}).get("user_name") or "").strip()
    doc: Dict[str, Any] = {
        "user_id": int(user_id),
        "bot_id": normalize_bot_id(bot_id),
        "messages": merged,
    }
    if out_name:
        doc["user_name"] = out_name
    return doc


def merge_vivid_docs(
    remote: Optional[Dict[str, Any]],
    local: Dict[str, Any],
    *,
    interactions_delta: int = 0,
    engagement_delta: int = 0,
    anger_delta: int = 0,
    forget_ts: float = 0.0,
) -> Dict[str, Any]:
    """Field-wise merge for user_vivid_memory: union facts/topics, $max/delta counters, turn-id dialogue merge."""
    rem = dict(remote or {})
    loc = dict(local or {})
    merged: Dict[str, Any] = {}
    for k in set(rem) | set(loc):
        if k in ("_id", "_v", "_db_read_error", "writer_id"):
            continue
        merged[k] = loc.get(k) if loc.get(k) not in (None, "", [], {}) else rem.get(k)

    # Set-unions preserving insertion order
    for list_key, cap in (
        ("facts", 30),
        ("topics", 8),
        ("group_notes", 15),
        ("call_names", 10),
        ("ai_life_notes", 12),
        ("mood_arc", 10),
    ):
        r_list = list(rem.get(list_key) or [])
        l_list = list(loc.get(list_key) or [])
        merged[list_key] = list(dict.fromkeys([*r_list, *l_list]))[-cap:]

    # Counters: apply explicit delta on top of remote when provided, else max
    r_inter = int(rem.get("interactions") or 0)
    l_inter = int(loc.get("interactions") or 0)
    merged["interactions"] = max(r_inter + interactions_delta, l_inter) if interactions_delta else max(r_inter, l_inter)

    r_eng = int(rem.get("engagement_score") or 0)
    l_eng = int(loc.get("engagement_score") or 0)
    merged["engagement_score"] = (r_eng + engagement_delta) if (rem and engagement_delta) else max(r_eng, l_eng)

    r_ang = int(rem.get("anger_strikes") or 0)
    l_ang = int(loc.get("anger_strikes") or 0)
    merged["anger_strikes"] = max(r_ang + anger_delta, l_ang) if anger_delta else max(r_ang, l_ang)

    # Monotonic last_seen; allow explicit clear (0.0) of angry_until/paused_until when local is newer/equal
    r_upd = float(rem.get("updated_at") or rem.get("last_seen") or 0.0)
    l_upd = float(loc.get("updated_at") or loc.get("last_seen") or 0.0)
    merged["last_seen"] = max(float(rem.get("last_seen") or 0.0), float(loc.get("last_seen") or 0.0))
    for ts_key in ("paused_until", "angry_until"):
        if ts_key in loc and float(loc.get(ts_key) or 0.0) == 0.0 and l_upd >= r_upd:
            merged[ts_key] = 0.0
        else:
            merged[ts_key] = max(float(rem.get(ts_key) or 0.0), float(loc.get(ts_key) or 0.0))
    if "anger_strikes" in loc and int(loc.get("anger_strikes") or 0) == 0 and merged.get("angry_until") == 0.0 and l_upd >= r_upd:
        merged["anger_strikes"] = 0
    r_cat = float(rem.get("created_at") or 0.0)
    l_cat = float(loc.get("created_at") or 0.0)
    merged["created_at"] = min(r_cat, l_cat) if (r_cat > 0 and l_cat > 0) else (r_cat or l_cat or time.time())

    # Dialogue merge by turn id / dedupe
    merged["dialogue"] = _dedupe_turn_list(
        [*(rem.get("dialogue") or []), *(loc.get("dialogue") or [])],
        max_len=24,
        forget_ts=forget_ts,
    )
    # Scheduled events union by (type, target_date)
    evts: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for ev in [*(rem.get("scheduled_events") or []), *(loc.get("scheduled_events") or [])]:
        if isinstance(ev, dict):
            ek = (str(ev.get("type") or ""), str(ev.get("target_date") or ""))
            prev_ev = evts.get(ek)
            if prev_ev is None or ev.get("wished"):
                evts[ek] = dict(ev)
    merged["scheduled_events"] = list(evts.values())[-12:]
    merged["bot_id"] = normalize_bot_id(loc.get("bot_id", rem.get("bot_id", CANONICAL_MAIN_BOT_ID)))
    return merged


def merge_user_graph_docs(
    remote: Optional[Dict[str, Any]],
    local: Dict[str, Any],
    *,
    trust_delta: int = 0,
) -> Dict[str, Any]:
    """Field-wise merge for user_graph docs: union facts/groups, merge dicts, monotonic trust/counts."""
    rem = dict(remote or {})
    loc = dict(local or {})
    merged = dict(rem)
    for k, v in loc.items():
        if k in ("_id", "_v", "writer_id"):
            continue
        if v not in (None, "", [], {}):
            merged[k] = v

    for lkey, cap in (
        ("distilled_facts", 25),
        ("seen_groups", 20),
        ("pending_followups", 5),
        ("recent_clean_turns", 30),
    ):
        merged[lkey] = list(dict.fromkeys([*(rem.get(lkey) or []), *(loc.get(lkey) or [])]))[-cap:]

    for dkey in ("family_graph", "known_slots", "daily_routine"):
        d_m = dict(rem.get(dkey) or {})
        d_m.update(dict(loc.get(dkey) or {}))
        merged[dkey] = d_m

    at_m = dict(rem.get("asked_topics") or {})
    for tk, tv in (loc.get("asked_topics") or {}).items():
        at_m[tk] = max(float(at_m.get(tk) or 0.0), float(tv or 0.0))
    merged["asked_topics"] = at_m

    atc_m = dict(rem.get("active_time_counts") or {})
    for ck, cv in (loc.get("active_time_counts") or {}).items():
        atc_m[ck] = max(int(atc_m.get(ck) or 0), int(cv or 0))
    merged["active_time_counts"] = atc_m

    r_trust = int(rem.get("trust_score") or 0)
    l_trust = int(loc.get("trust_score") or 0)
    merged["trust_score"] = max(0, min(100, max(r_trust + int(trust_delta), l_trust) if trust_delta else max(r_trust, l_trust)))
    merged["updated_at"] = max(float(rem.get("updated_at") or 0.0), float(loc.get("updated_at") or time.time()))
    merged["bot_id"] = normalize_bot_id(loc.get("bot_id", rem.get("bot_id", CANONICAL_MAIN_BOT_ID)))
    return merged


# ==============================================================================
# PER-SHARD PENDING WRITE QUEUE (ZERO CROSS-SHARD SPLIT WRITES)
# ==============================================================================

class ShardWriteQueue:
    """Bounded per-shard pending write queue: when a user's deterministic shard is down, queue instead of splitting."""

    def __init__(self, *, max_per_shard: int = 500) -> None:
        self._lock = threading.RLock()
        self._max_per_shard = max(50, int(max_per_shard))
        self._queues: Dict[int, List[Dict[str, Any]]] = {}

    def enqueue(
        self,
        shard_idx: int,
        *,
        coll_name: str,
        scope_filter: Dict[str, Any],
        user_id: int,
        bot_id: Any = 0,
        merge_fn: Callable[[Optional[Dict[str, Any]]], Dict[str, Any]],
        writer_id: str = "",
        write_ts: Optional[float] = None,
    ) -> int:
        sidx = int(shard_idx)
        item = {
            "coll_name": str(coll_name),
            "scope_filter": dict(scope_filter),
            "user_id": int(user_id),
            "bot_id": normalize_bot_id(bot_id),
            "merge_fn": merge_fn,
            "writer_id": str(writer_id),
            "write_ts": float(write_ts if write_ts is not None else time.time()),
        }
        with self._lock:
            q = self._queues.setdefault(sidx, [])
            q.append(item)
            if len(q) > self._max_per_shard:
                del q[:-self._max_per_shard]
            return len(q)

    def pending_count(self, shard_idx: Optional[int] = None) -> int:
        with self._lock:
            if shard_idx is not None:
                return len(self._queues.get(int(shard_idx), ()))
            return sum(len(q) for q in self._queues.values())

    async def drain_shard_async(self, shard_idx: int, shard_db: Any) -> int:
        if shard_db is None:
            return 0
        sidx = int(shard_idx)
        with self._lock:
            items = list(self._queues.pop(sidx, []))
        if not items:
            return 0
        drained = 0
        failed: List[Dict[str, Any]] = []
        for item in items:
            try:
                col = shard_db[item["coll_name"]]
                ok, _ = await occ_update_doc_async(
                    col,
                    item["scope_filter"],
                    build_merged_fn=item["merge_fn"],
                    writer_id=item["writer_id"],
                    user_id=item["user_id"],
                    bot_id=item["bot_id"],
                    write_ts=item["write_ts"],
                    enqueue_on_fail=False,
                )
                if ok:
                    drained += 1
                else:
                    failed.append(item)
            except Exception:
                failed.append(item)
        if failed:
            with self._lock:
                cur = self._queues.setdefault(sidx, [])
                self._queues[sidx] = (failed + cur)[-self._max_per_shard:]
        return drained

    def drain_shard_sync(self, shard_idx: int, shard_db: Any) -> int:
        if shard_db is None:
            return 0
        sidx = int(shard_idx)
        with self._lock:
            items = list(self._queues.pop(sidx, []))
        if not items:
            return 0
        drained = 0
        failed: List[Dict[str, Any]] = []
        for item in items:
            try:
                col = shard_db[item["coll_name"]]
                ok, _ = occ_update_doc_sync(
                    col,
                    item["scope_filter"],
                    build_merged_fn=item["merge_fn"],
                    writer_id=item["writer_id"],
                    user_id=item["user_id"],
                    bot_id=item["bot_id"],
                    write_ts=item["write_ts"],
                    enqueue_on_fail=False,
                )
                if ok:
                    drained += 1
                else:
                    failed.append(item)
            except Exception:
                failed.append(item)
        if failed:
            with self._lock:
                cur = self._queues.setdefault(sidx, [])
                self._queues[sidx] = (failed + cur)[-self._max_per_shard:]
        return drained

    def clear(self) -> None:
        with self._lock:
            self._queues.clear()


shard_write_queue = ShardWriteQueue()


# ==============================================================================
# OPTIMISTIC CONCURRENCY CONTROL (OCC) READ-MODIFY-WRITE
# ==============================================================================

def _build_versioned_filter(scope_filter: Dict[str, Any], seen_v: int) -> Dict[str, Any]:
    filt = dict(scope_filter)
    if seen_v <= 0:
        v_cond = {"$or": [{"_v": {"$exists": False}}, {"_v": None}, {"_v": 0}]}
        if "$or" in filt:
            orig_or = filt.pop("$or")
            filt["$and"] = [{"$or": orig_or}, v_cond]
        else:
            filt.update(v_cond)
    else:
        filt["_v"] = int(seen_v)
    return filt


def _current_writer_id() -> str:
    try:
        from nexichat.storage_engine.instance_lease import instance_leader_lease
        return str(instance_leader_lease.instance_id)
    except Exception:
        return "local"


def _has_real_find_one_and_update(col: Any) -> bool:
    if not hasattr(col, "find_one_and_update"):
        return False
    try:
        from unittest.mock import NonCallableMock
        if isinstance(col, NonCallableMock):
            return "find_one_and_update" in col.__dict__
    except Exception:
        pass
    return True


def _update_one_succeeded(ures: Any) -> bool:
    if ures is None:
        return True
    mc = getattr(ures, "modified_count", None)
    mat = getattr(ures, "matched_count", None)
    uid = getattr(ures, "upserted_id", None)
    if mc is None and mat is None and uid is None:
        return True
    return bool(mc or mat or uid is not None)


async def occ_update_doc_async(
    col: Any,
    scope_filter: Dict[str, Any],
    *,
    build_merged_fn: Callable[[Optional[Dict[str, Any]]], Dict[str, Any]],
    writer_id: str = "",
    max_retries: int = _OCC_MAX_RETRIES,
    user_id: int = 0,
    bot_id: Any = 0,
    write_ts: Optional[float] = None,
    shard_idx: Optional[int] = None,
    coll_name: str = "",
    enqueue_on_fail: bool = True,
    tombstone_dbs: Optional[List[Any]] = None,
    timeout_s: float = 5.0,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Optimistic-concurrency find_one_and_update with _v, updated_at, writer_id, legacy _v=0 migration & retry."""
    wid = writer_id or _current_writer_id()
    now_ts = float(write_ts if write_ts is not None else time.time())
    if user_id > 0:
        fts = await get_forget_tombstone_ts_async(user_id, bot_id=bot_id, dbs=tombstone_dbs)
        if fts > 0.0 and now_ts <= fts:
            return False, None

    if col is None:
        if enqueue_on_fail and shard_idx is not None and coll_name:
            shard_write_queue.enqueue(
                shard_idx,
                coll_name=coll_name,
                scope_filter=scope_filter,
                user_id=user_id,
                bot_id=bot_id,
                merge_fn=build_merged_fn,
                writer_id=wid,
                write_ts=now_ts,
            )
        return False, None

    for _attempt in range(max(1, int(max_retries))):
        try:
            fres = col.find_one(scope_filter)
            remote = await asyncio.wait_for(fres, timeout=timeout_s) if inspect.isawaitable(fres) else fres
        except Exception:
            remote = None
            break

        seen_v = int((remote or {}).get("_v") or 0) if isinstance(remote, dict) else 0
        merged = dict(build_merged_fn(remote if isinstance(remote, dict) else None))
        merged.pop("_id", None)
        merged.pop("_v", None)
        merged["updated_at"] = max(float(merged.get("updated_at") or 0.0), now_ts)
        merged["writer_id"] = wid

        v_filter = _build_versioned_filter(scope_filter, seen_v)
        upd_doc = {"$set": merged, "$inc": {"_v": 1}}
        try:
            if _has_real_find_one_and_update(col):
                ures = col.find_one_and_update(
                    v_filter,
                    upd_doc,
                    upsert=(remote is None),
                    return_document=_after_return_document(),
                )
                updated = await asyncio.wait_for(ures, timeout=timeout_s) if inspect.isawaitable(ures) else ures
                if isinstance(updated, dict):
                    return True, updated
            else:
                ures = col.update_one(v_filter, upd_doc, upsert=(remote is None))
                ures = await asyncio.wait_for(ures, timeout=timeout_s) if inspect.isawaitable(ures) else ures
                if _update_one_succeeded(ures):
                    out_doc = {**(remote if isinstance(remote, dict) else {}), **merged, "_v": seen_v + 1}
                    return True, out_doc
        except Exception as exc:
            if _is_dup_key_exc(exc):
                continue
            break

    if enqueue_on_fail and shard_idx is not None and coll_name:
        shard_write_queue.enqueue(
            shard_idx,
            coll_name=coll_name,
            scope_filter=scope_filter,
            user_id=user_id,
            bot_id=bot_id,
            merge_fn=build_merged_fn,
            writer_id=wid,
            write_ts=now_ts,
        )
    return False, None


def occ_update_doc_sync(
    col: Any,
    scope_filter: Dict[str, Any],
    *,
    build_merged_fn: Callable[[Optional[Dict[str, Any]]], Dict[str, Any]],
    writer_id: str = "",
    max_retries: int = _OCC_MAX_RETRIES,
    user_id: int = 0,
    bot_id: Any = 0,
    write_ts: Optional[float] = None,
    shard_idx: Optional[int] = None,
    coll_name: str = "",
    enqueue_on_fail: bool = True,
    tombstone_dbs: Optional[List[Any]] = None,
) -> Tuple[bool, Optional[Dict[str, Any]]]:
    """Sync OCC find_one_and_update with _v, updated_at, writer_id, legacy _v=0 migration & retry."""
    wid = writer_id or _current_writer_id()
    now_ts = float(write_ts if write_ts is not None else time.time())
    if user_id > 0:
        fts = get_forget_tombstone_ts_sync(user_id, bot_id=bot_id, dbs=tombstone_dbs)
        if fts > 0.0 and now_ts <= fts:
            return False, None

    if col is None:
        if enqueue_on_fail and shard_idx is not None and coll_name:
            shard_write_queue.enqueue(
                shard_idx,
                coll_name=coll_name,
                scope_filter=scope_filter,
                user_id=user_id,
                bot_id=bot_id,
                merge_fn=build_merged_fn,
                writer_id=wid,
                write_ts=now_ts,
            )
        return False, None

    for _attempt in range(max(1, int(max_retries))):
        try:
            remote = col.find_one(scope_filter)
            if inspect.isawaitable(remote):
                if hasattr(remote, "close"):
                    remote.close()
                return False, None
        except Exception:
            break

        seen_v = int((remote or {}).get("_v") or 0) if isinstance(remote, dict) else 0
        merged = dict(build_merged_fn(remote if isinstance(remote, dict) else None))
        merged.pop("_id", None)
        merged.pop("_v", None)
        merged["updated_at"] = max(float(merged.get("updated_at") or 0.0), now_ts)
        merged["writer_id"] = wid

        v_filter = _build_versioned_filter(scope_filter, seen_v)
        upd_doc = {"$set": merged, "$inc": {"_v": 1}}
        try:
            if _has_real_find_one_and_update(col):
                updated = col.find_one_and_update(
                    v_filter,
                    upd_doc,
                    upsert=(remote is None),
                    return_document=_after_return_document(),
                )
                if inspect.isawaitable(updated):
                    if hasattr(updated, "close"):
                        updated.close()
                    return False, None
                if isinstance(updated, dict):
                    return True, updated
            else:
                ures = col.update_one(v_filter, upd_doc, upsert=(remote is None))
                if inspect.isawaitable(ures):
                    if hasattr(ures, "close"):
                        ures.close()
                    return False, None
                if _update_one_succeeded(ures):
                    out_doc = {**(remote if isinstance(remote, dict) else {}), **merged, "_v": seen_v + 1}
                    return True, out_doc
        except Exception as exc:
            if _is_dup_key_exc(exc):
                continue
            break

    if enqueue_on_fail and shard_idx is not None and coll_name:
        shard_write_queue.enqueue(
            shard_idx,
            coll_name=coll_name,
            scope_filter=scope_filter,
            user_id=user_id,
            bot_id=bot_id,
            merge_fn=build_merged_fn,
            writer_id=wid,
            write_ts=now_ts,
        )
    return False, None


# ==============================================================================
# ATOMIC BUCKET GENERATION COUNTER & MASTER INDEX CAS
# ==============================================================================

async def next_bucket_generation_async(bucket_key: str, *, coord_db: Any = None, timeout_s: float = 4.0) -> int:
    """Atomically increment monotonic bucket generation counter in MongoDB."""
    db_obj = coord_db if coord_db is not None else _get_live_coord_db(async_mode=True)
    if db_obj is None or "inmemory" in type(db_obj).__name__.lower():
        return int(time.time())
    try:
        coll = db_obj["bucket_gen_counters"]
        res = coll.find_one_and_update(
            {"_id": f"bucket_gen:{bucket_key}"},
            {"$inc": {"gen": 1}, "$set": {"updated_at": time.time(), "writer_id": _current_writer_id()}},
            upsert=True,
            return_document=_after_return_document(),
        )
        doc = await asyncio.wait_for(res, timeout=timeout_s) if inspect.isawaitable(res) else res
        if isinstance(doc, dict) and doc.get("gen"):
            return int(doc["gen"])
    except Exception:
        pass
    return int(time.time())


# ==============================================================================
# LEADER FLIP SAFETY: DROP / INVALIDATE STALE RAM CACHES ON LEASE ACQUISITION
# ==============================================================================

def on_leader_acquired_reset_caches(is_leader_now: bool) -> None:
    """Drop stale RAM caches immediately on leader acquisition so first write always revalidates from Mongo."""
    if not is_leader_now:
        return
    try:
        from nexichat.database import chatbot as _cb
        _cb._user_vivid_memory.clear()
        _cb._dm_history_cache.clear()
        _cb._dm_history_hydrated.clear()
        _cb._dm_tg_refs.clear()
        _cb._chat_status_cache.clear()
    except Exception:
        pass
    try:
        from nexichat.storage_engine.user_graph import user_graph_store
        with user_graph_store._lock:
            user_graph_store._cache.clear()
            user_graph_store._bot_cache.clear()
            user_graph_store._dirty_ids.clear()
            user_graph_store._dirty_pin.clear()
            user_graph_store._dirty_buckets.clear()
    except Exception:
        pass
    try:
        from nexichat.ai import question_checklist as _qc
        if hasattr(_qc, "clear_all_checklist_cache"):
            _qc.clear_all_checklist_cache()
        elif hasattr(_qc, "_USER_CHECKLISTS") and isinstance(_qc._USER_CHECKLISTS, dict):
            _qc._USER_CHECKLISTS.clear()
    except Exception:
        pass
    try:
        from nexichat.database import telegram_db as _tdb
        _tdb._MASTER_INDEX_CACHE = {}
        _tdb._MASTER_INDEX_DIRTY = False
        _tdb._MASTER_INDEX_LOAD_STATE = "unloaded"
        _tdb._MASTER_INDEX_LOOKUP_STATUS = "unloaded"
        _tdb._USER_DM_EDIT_STATE.clear()
    except Exception:
        pass
    logger.info("Leader lease acquired: cleared stale RAM caches (vivid/dm/graph/checklist/master-index) before first write.")


def is_mongo_duplicate_key_error(exc: Exception) -> bool:
    """Return True when exc represents a MongoDB E11000 duplicate key failure."""
    if getattr(exc, "code", None) == 11000:
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return ("duplicatekey" in msg) or ("duplicate key" in msg) or ("e11000" in msg)


def is_mongo_index_conflict_error(exc: Exception) -> bool:
    """Return True when exc is MongoDB IndexOptionsConflict (85) or IndexKeySpecsConflict (86)."""
    if getattr(exc, "code", None) in (85, 86):
        return True
    msg = f"{type(exc).__name__} {exc}".lower()
    return any(
        tok in msg
        for tok in (
            "indexoptionsconflict",
            "indexkeyspecsconflict",
            "already exists with different options",
            "already exists with different name",
            "existing index has",
        )
    )


def _normalize_index_key_spec(key_spec: Any) -> List[Tuple[str, Any]]:
    """Normalize string / list / dict / SON index key specs into canonical [(field, dir), ...] list."""
    if isinstance(key_spec, str):
        return [(key_spec, 1)]
    if isinstance(key_spec, dict):
        items = list(key_spec.items())
    elif hasattr(key_spec, "items"):
        items = list(key_spec.items())
    else:
        try:
            items = list(key_spec)
        except Exception:
            return []
    out: List[Tuple[str, Any]] = []
    for pair in items:
        if not isinstance(pair, (tuple, list)) or len(pair) != 2:
            continue
        k, d = pair
        if isinstance(d, (int, float)) and not isinstance(d, bool):
            out.append((str(k), int(d)))
        else:
            out.append((str(k), d))
    return out


async def resolve_conflicting_index(
    col: Any,
    key_spec: Any,
    *,
    unique: bool = False,
    partial_expr: Optional[Dict[str, Any]] = None,
    conflict_exc: Optional[Exception] = None,
    timeout: float = 8.0,
) -> str:
    """Inspect index_information and either accept matching index ('already_ok') or drop conflicting one ('dropped')."""
    if not hasattr(col, "index_information") or not hasattr(col, "drop_index"):
        return "unchanged"
    try:
        info = col.index_information()
        if inspect.isawaitable(info):
            info = await asyncio.wait_for(info, timeout=timeout)
    except Exception:
        return "unchanged"
    if not isinstance(info, dict):
        return "unchanged"

    target_key = _normalize_index_key_spec(key_spec)
    if not target_key:
        return "unchanged"

    for idx_name, meta in info.items():
        if idx_name == "_id_" or not isinstance(meta, dict):
            continue
        if _normalize_index_key_spec(meta.get("key")) != target_key:
            continue
        if not unique:
            return "already_ok"
        has_unique = bool(meta.get("unique", False))
        existing_pf = meta.get("partialFilterExpression")
        pf_matches = (existing_pf == partial_expr) if partial_expr else (not existing_pf)
        if has_unique and pf_matches:
            return "already_ok"
        try:
            dres = col.drop_index(idx_name)
            if inspect.isawaitable(dres):
                await asyncio.wait_for(dres, timeout=timeout)
            logger.warning(
                "Dropped conflicting legacy index %s on %s before recreating %s (unique=%s, partial=%s).",
                idx_name,
                getattr(col, "name", col),
                target_key,
                unique,
                partial_expr,
            )
            return "dropped"
        except Exception as de:
            logger.warning("Failed dropping conflicting index %s on %s: %s", idx_name, getattr(col, "name", col), de)
            return "unchanged"

    # Handle IndexKeySpecsConflict (code 86): same default generated name pointing to a stale spec
    default_name = "_".join(f"{k}_{d}" for k, d in target_key)
    code = getattr(conflict_exc, "code", None) if conflict_exc is not None else None
    msg = f"{conflict_exc or ''}".lower()
    if default_name in info and default_name != "_id_" and (code == 86 or "indexkeyspecsconflict" in msg or "already exists" in msg):
        try:
            dres = col.drop_index(default_name)
            if inspect.isawaitable(dres):
                await asyncio.wait_for(dres, timeout=timeout)
            logger.warning("Dropped key-spec conflicting index %s on %s before recreating %s.", default_name, getattr(col, "name", col), target_key)
            return "dropped"
        except Exception as de:
            logger.warning("Failed dropping key-spec conflicting index %s on %s: %s", default_name, getattr(col, "name", col), de)
    return "unchanged"


async def _invoke_create_index(
    col: Any,
    key_spec: Any,
    *,
    unique: bool = False,
    partial_expr: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
) -> Any:
    """Invoke col.create_index with TypeError signature fallbacks for mock compatibility."""
    kwargs: Dict[str, Any] = {"unique": unique, "background": True}
    if partial_expr:
        kwargs["partialFilterExpression"] = partial_expr
    try:
        res = col.create_index(key_spec, **kwargs)
    except TypeError:
        kwargs.pop("partialFilterExpression", None)
        try:
            res = col.create_index(key_spec, **kwargs)
        except TypeError:
            res = col.create_index(key_spec, background=True)
    if inspect.isawaitable(res):
        return await asyncio.wait_for(res, timeout=timeout)
    return res


async def create_index_with_conflict_recovery(
    col: Any,
    key_spec: Any,
    *,
    unique: bool = False,
    partial_expr: Optional[Dict[str, Any]] = None,
    timeout: float = 10.0,
) -> Tuple[bool, Optional[Exception]]:
    """Create index and auto-drop/upgrade legacy conflicting non-unique or mismatched indexes."""
    try:
        await _invoke_create_index(col, key_spec, unique=unique, partial_expr=partial_expr, timeout=timeout)
        return True, None
    except Exception as first_exc:
        if is_mongo_index_conflict_error(first_exc):
            status = await resolve_conflicting_index(
                col,
                key_spec,
                unique=unique,
                partial_expr=partial_expr,
                conflict_exc=first_exc,
                timeout=timeout,
            )
            if status == "already_ok":
                return True, None
            if status == "dropped":
                try:
                    await _invoke_create_index(col, key_spec, unique=unique, partial_expr=partial_expr, timeout=timeout)
                    return True, None
                except Exception as retry_exc:
                    return False, retry_exc
        return False, first_exc


async def ensure_unique_user_indexes_on_db(async_db: Any) -> Tuple[bool, List[str]]:
    """Dedupe-merge and create unique (user_id, bot_id) indexes on dm_history, user_vivid_memory, tg_archive, user_graph."""
    if is_in_memory_db(async_db):
        return True, []
    failed: List[str] = []
    specs = (
        ("dm_history", [("user_id", 1), ("bot_id", 1)], None),
        ("user_vivid_memory", [("user_id", 1), ("bot_id", 1)], None),
        ("tg_archive", [("user_id", 1), ("bot_id", 1)], {"user_id": {"$type": "number"}}),
        ("user_graph", [("user_id", 1), ("bot_id", 1)], None),
    )
    for col_name, key_spec, partial_expr in specs:
        col = async_db[col_name]
        if not hasattr(col, "create_index"):
            continue
        try:
            if hasattr(col, "find"):
                cur = col.find({})
                if hasattr(cur, "to_list"):
                    docs = await asyncio.wait_for(cur.to_list(length=5000), timeout=10.0)
                else:
                    if hasattr(cur, "limit"):
                        try:
                            cur = cur.limit(5000)
                        except Exception:
                            pass
                    docs = list(cur)[:5000]
                seen: Dict[Tuple[int, Any], Dict[str, Any]] = {}
                for doc in docs:
                    if not isinstance(doc, dict) or "_id" not in doc or doc.get("user_id") is None:
                        continue
                    uid = int(doc["user_id"])
                    nbid = normalize_bot_id(doc.get("bot_id"))
                    if doc.get("bot_id") != nbid and hasattr(col, "update_one"):
                        try:
                            u = col.update_one({"_id": doc["_id"]}, {"$set": {"bot_id": nbid}})
                            if inspect.isawaitable(u):
                                await asyncio.wait_for(u, timeout=3.0)
                            doc["bot_id"] = nbid
                        except Exception:
                            pass
                    key = (uid, nbid)
                    if key in seen:
                        prev = seen[key]
                        p_ts = float(prev.get("updated_at") or prev.get("last_seen") or 0.0)
                        d_ts = float(doc.get("updated_at") or doc.get("last_seen") or 0.0)
                        winner, loser = (doc, prev) if (d_ts, str(doc["_id"])) > (p_ts, str(prev["_id"])) else (prev, doc)
                        patch: Dict[str, Any] = {"bot_id": nbid}
                        for lk, lv in loser.items():
                            if lk in ("_id", "_v") or lv in (None, "", [], {}):
                                continue
                            if isinstance(lv, list) and isinstance(winner.get(lk), list):
                                merged_items = [*winner[lk], *lv]
                                if lk in ("messages", "dialogue"):
                                    patch[lk] = merged_items[-120:]
                                else:
                                    try:
                                        patch[lk] = list(dict.fromkeys(merged_items))
                                    except TypeError:
                                        import json as _json
                                        _dedup_list: List[Any] = []
                                        _seen_sig = set()
                                        for _it in merged_items:
                                            try:
                                                _sig = _json.dumps(_it, sort_keys=True, default=str)
                                            except Exception:
                                                _sig = repr(_it)
                                            if _sig not in _seen_sig:
                                                _seen_sig.add(_sig)
                                                _dedup_list.append(_it)
                                        patch[lk] = _dedup_list
                            elif winner.get(lk) in (None, "", [], {}):
                                patch[lk] = lv
                        if hasattr(col, "update_one"):
                            u = col.update_one({"_id": winner["_id"]}, {"$set": patch})
                            if inspect.isawaitable(u):
                                await asyncio.wait_for(u, timeout=3.0)
                        if hasattr(col, "delete_one"):
                            d = col.delete_one({"_id": loser["_id"]})
                            if inspect.isawaitable(d):
                                await asyncio.wait_for(d, timeout=3.0)
                        winner.update(patch)
                        seen[key] = winner
                    else:
                        seen[key] = doc
        except Exception:
            pass
        ok_idx, exc_idx = await create_index_with_conflict_recovery(
            col,
            key_spec,
            unique=True,
            partial_expr=partial_expr,
            timeout=12.0,
        )
        if not ok_idx:
            failed.append(f"{col_name}:{type(exc_idx).__name__ if exc_idx is not None else 'IndexError'}")
    return len(failed) == 0, failed


def lease_allow_in_memory_self_elect(mongo_db: Any, *, banner_flag: List[bool], log: Any = None) -> bool:
    """Decide whether in-memory leader self-election is allowed (fail-closed on multi-cluster)."""
    from nexichat.storage_engine.shard_helpers import has_any_mongo_env_configured, has_multi_cluster_mongo_env
    single = (os.getenv("SINGLE_INSTANCE_MODE") or "").strip().lower()
    explicit = (os.getenv("ALLOW_IN_MEMORY_LEADER") or "").strip().lower()
    if single in ("1", "true", "yes") and has_multi_cluster_mongo_env():
        if not banner_flag[0]:
            banner_flag[0] = True
            (log or logger).error("SINGLE_INSTANCE_MODE=1 IGNORED: multi-cluster MongoDB configured; fail-closed to prevent dual-leader.")
        return False
    if single in ("1", "true", "yes") or explicit in ("1", "true", "yes"):
        if not banner_flag[0]:
            banner_flag[0] = True
            (log or logger).warning("SINGLE-INSTANCE MODE ACTIVE: leader lease fencing bypassed by explicit configuration (N4-4).")
        return True
    if explicit in ("0", "false", "no") or single in ("0", "false", "no"):
        return False
    return not has_any_mongo_env_configured()


async def router_ensure_all_cluster_unique_indexes(router: Any) -> Dict[int, Dict[str, Any]]:
    """Run dedupe + unique index creation across every configured cluster."""
    total, report = router._total_shards(), {}
    if total <= 0:
        if router._primary_async_db is not None:
            ok, failed = await ensure_unique_user_indexes_on_db(router._primary_async_db)
            report[router._primary_idx] = {"ok": ok, "failed": failed}
        router._cluster_index_status = dict(report)
        return report
    for idx in range(total):
        adb = router._connect_async_shard_lazy(idx)
        if adb is None:
            report[idx] = {"ok": False, "failed": ["cluster_unreachable"]}
        else:
            ok, failed = await ensure_unique_user_indexes_on_db(adb)
            report[idx] = {"ok": ok, "failed": failed}
    router._cluster_index_status = dict(report)
    return report


def _inspect_lease_dup_doc(lease: Any, cur_doc: Any, now: float) -> Tuple[str, Any, Any]:
    """Inspect conflicting lease doc; request CAS repair for malformed expires_at or record standby holder."""
    if not isinstance(cur_doc, dict):
        return "none", None, None
    cur_owner = str(cur_doc.get("owner") or "")
    cur_exp = cur_doc.get("expires_at")
    cur_upd = cur_doc.get("updated_at")
    cur_tok = int(cur_doc.get("fencing_token") or 0)
    if isinstance(cur_exp, bool) or not isinstance(cur_exp, (int, float)):
        _, upd_doc = lease._acquire_args(now)
        cas_filt = {"_id": lease.lease_name, "owner": cur_doc.get("owner"), "expires_at": cur_exp}
        return "cas_malformed", cas_filt, upd_doc
    rem_s = float(cur_exp) - now
    if hasattr(lease, "_record_standby_holder"):
        lease._record_standby_holder(owner=cur_owner, rem_s=rem_s, exp=cur_exp, upd=cur_upd, tok=cur_tok)
        return "recorded", cur_owner, cur_exp
    return "unrecorded", cur_owner, cur_exp


async def lease_try_acquire_mongo_async(lease: Any, mongo_db: Any, now: float, timeout_s: float) -> bool:
    ret_after = _after_return_document()
    coll = None
    try:
        coll = mongo_db["instance_leases"]
        if lease._is_leader:
            r_res = coll.find_one_and_update(*lease._renewal_args(now), upsert=False, return_document=ret_after)
            r_doc = await asyncio.wait_for(r_res, timeout=timeout_s) if inspect.isawaitable(r_res) else r_res
            if isinstance(r_doc, dict) and str(r_doc.get("owner") or "") == lease.instance_id:
                return lease._apply_doc_result(r_doc, now)
        res = coll.find_one_and_update(*lease._acquire_args(now), upsert=True, return_document=ret_after)
        doc = await asyncio.wait_for(res, timeout=timeout_s) if inspect.isawaitable(res) else res
        won = lease._apply_doc_result(doc, now)
        if not won and isinstance(doc, dict):
            _inspect_lease_dup_doc(lease, doc, now)
        return won
    except Exception as exc:
        if coll is not None and _is_dup_key_exc(exc) and hasattr(coll, "find_one"):
            try:
                cur_res = coll.find_one({"_id": lease.lease_name})
                cur_doc = await asyncio.wait_for(cur_res, timeout=min(2.5, timeout_s)) if inspect.isawaitable(cur_res) else cur_res
                kind, p1, p2 = _inspect_lease_dup_doc(lease, cur_doc, now)
                if kind == "cas_malformed":
                    cas_res = coll.find_one_and_update(p1, p2, upsert=False, return_document=ret_after)
                    cas_doc = await asyncio.wait_for(cas_res, timeout=min(2.5, timeout_s)) if inspect.isawaitable(cas_res) else cas_res
                    if isinstance(cas_doc, dict) and str(cas_doc.get("owner") or "") == lease.instance_id:
                        logger.warning("InstanceLeaderLease reclaimed malformed expires_at (%r).", p1.get("expires_at"))
                        return lease._apply_doc_result(cas_doc, now)
                if kind == "recorded":
                    return False
            except Exception:
                pass
        return lease._handle_db_error(exc)


def lease_try_acquire_mongo_sync(lease: Any, mongo_db: Any, now: float) -> bool:
    ret_after = _after_return_document()
    coll = None
    try:
        coll = mongo_db["instance_leases"]
        if lease._is_leader:
            r_res = coll.find_one_and_update(*lease._renewal_args(now), upsert=False, return_document=ret_after)
            if inspect.isawaitable(r_res):
                if hasattr(r_res, "close"):
                    r_res.close()
                raise TypeError("Async Motor DB passed to sync try_acquire_or_renew()")
            if isinstance(r_res, dict) and str(r_res.get("owner") or "") == lease.instance_id:
                return lease._apply_doc_result(r_res, now)
        res = coll.find_one_and_update(*lease._acquire_args(now), upsert=True, return_document=ret_after)
        if inspect.isawaitable(res):
            if hasattr(res, "close"):
                res.close()
            raise TypeError("Async Motor DB passed to sync try_acquire_or_renew()")
        won = lease._apply_doc_result(res, now)
        if not won and isinstance(res, dict):
            _inspect_lease_dup_doc(lease, res, now)
        return won
    except Exception as exc:
        if coll is not None and _is_dup_key_exc(exc) and hasattr(coll, "find_one"):
            try:
                cur_doc = coll.find_one({"_id": lease.lease_name})
                if inspect.isawaitable(cur_doc):
                    if hasattr(cur_doc, "close"):
                        cur_doc.close()
                    cur_doc = None
                kind, p1, p2 = _inspect_lease_dup_doc(lease, cur_doc, now)
                if kind == "cas_malformed":
                    cas_doc = coll.find_one_and_update(p1, p2, upsert=False, return_document=ret_after)
                    if inspect.isawaitable(cas_doc) and hasattr(cas_doc, "close"):
                        cas_doc.close()
                        cas_doc = None
                    if isinstance(cas_doc, dict) and str(cas_doc.get("owner") or "") == lease.instance_id:
                        return lease._apply_doc_result(cas_doc, now)
                if kind == "recorded":
                    return False
            except Exception:
                pass
        return lease._handle_db_error(exc)


async def lease_release_mongo_async(lease: Any, mongo_db: Any, timeout_s: float) -> bool:
    try:
        coll = mongo_db["instance_leases"]
        res = coll.update_one({"_id": lease.lease_name, "owner": lease.instance_id}, {"$set": {"expires_at": 0.0, "owner": "", "released_at": time.time()}}) if hasattr(coll, "update_one") else coll.delete_one({"_id": lease.lease_name, "owner": lease.instance_id})
        if inspect.isawaitable(res):
            await asyncio.wait_for(res, timeout=timeout_s)
        return True
    except Exception:
        return False


def lease_release_mongo_sync(lease: Any, mongo_db: Any) -> bool:
    try:
        coll = mongo_db["instance_leases"]
        res = coll.update_one({"_id": lease.lease_name, "owner": lease.instance_id}, {"$set": {"expires_at": 0.0, "owner": "", "released_at": time.time()}}) if hasattr(coll, "update_one") else coll.delete_one({"_id": lease.lease_name, "owner": lease.instance_id})
        if inspect.isawaitable(res) and hasattr(res, "close"):
            res.close()
            return False
        return True
    except Exception:
        return False


def router_resolve_shard_db(router: Any, user_id: int, *, for_write: bool, is_async: bool) -> tuple[int, Any]:
    if router.is_degraded():
        return (router._primary_idx, None)
    total = router._total_shards()
    fallback_db = router._primary_async_db if is_async else router._primary_db
    if total == 0:
        return (router._primary_idx, fallback_db)
    target_idx = router.shard_index_for_user(user_id)
    connect_fn = router._connect_async_shard_lazy if is_async else router._connect_shard_lazy
    if for_write:
        return (target_idx, None if router._failed_until.get(target_idx, 0.0) > time.time() else connect_fn(target_idx))
    for offset in range(total):
        cand_idx = (target_idx + offset) % total
        if router._failed_until.get(cand_idx, 0.0) > time.time():
            continue
        cand_db = connect_fn(cand_idx)
        if cand_db is not None:
            return (cand_idx, cand_db)
    return (router._primary_idx, fallback_db)


def build_graph_delta_doc(remote: Optional[Dict[str, Any]], full_doc: Dict[str, Any], kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Build a minimal delta $set payload when updating an existing user_graph doc via OCC."""
    if not isinstance(remote, dict):
        out = dict(full_doc)
        if not kwargs.get("trust_delta") and not out.get("trust_score"):
            out.pop("trust_score", None)
        if kwargs.get("dm_summary") is None and not out.get("dm_summary"):
            out.pop("dm_summary", None)
        return out
    keep = {"user_id", "bot_id", "master_profile", "updated_at"}
    if kwargs.get("name") is not None:
        keep.add("name")
    if kwargs.get("trust_delta"):
        keep.update({"trust_score", "rel_stage"})
    if kwargs.get("family_updates") is not None:
        keep.add("family_graph")
    if kwargs.get("group_title") is not None:
        keep.add("seen_groups")
    if kwargs.get("dm_summary") is not None:
        keep.add("dm_summary")
    if kwargs.get("mood") is not None:
        keep.add("last_mood")
    if kwargs.get("new_facts") is not None:
        keep.add("distilled_facts")
    if kwargs.get("archive_messages") is not None:
        keep.add("archived_blob")
    return {k: v for k, v in full_doc.items() if k in keep}
