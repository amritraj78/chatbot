"""Persistent Mongo-backed Missed-Reply Catchup Queue & Clone Ownership Presence (Points 16, 20-23)."""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
import time
import uuid
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple

from nexichat.utils.tg_compat import hash_log_id, is_instance_leader_for_reply

logger = logging.getLogger(__name__)

PENDING_COLL_NAME = "pending_reply_queue"
CLONE_PRESENCE_COLL_NAME = "instance_clone_presence"

_DEFAULT_MAX_AGE_S = 86400.0  # 24h default (configurable via CATCHUP_MAX_AGE_SECONDS)
_DEFAULT_CLAIM_TTL_S = 60.0
_DEFAULT_MAX_ATTEMPTS = 3

from nexichat.healing.watchdog import register_bounded_cache as _reg_mrc_cache
from nexichat.utils.cache_utils import BoundedDict as _MrcBoundedDict

# In-process metrics counters & dedupe sets
_CATCHUP_REPLIED_COUNT = 0
_CATCHUP_EXPIRED_COUNT = 0
_CATCHUP_FAILED_ALERTED: set = set()
_BUSY_ACK_LAST_TS: Dict[Tuple[int, int, int], float] = _reg_mrc_cache(_MrcBoundedDict(max_size=1024), "mrc_busy_ack")
_CLONE_OWNERSHIP_ALERTED: set = set()


def reset_catchup_runtime_state() -> None:
    """Reset in-process catchup counters/dedupe caches (for tests)."""
    global _CATCHUP_REPLIED_COUNT, _CATCHUP_EXPIRED_COUNT
    _CATCHUP_REPLIED_COUNT = 0
    _CATCHUP_EXPIRED_COUNT = 0
    _CATCHUP_FAILED_ALERTED.clear()
    _BUSY_ACK_LAST_TS.clear()
    _CLONE_OWNERSHIP_ALERTED.clear()


def _get_max_age_s(override: Optional[float] = None) -> float:
    if override is not None:
        return max(1.0, float(override))
    raw = os.getenv("CATCHUP_MAX_AGE_SECONDS", "")
    try:
        val = float(raw)
        if val > 0:
            return val
    except Exception:
        pass
    return _DEFAULT_MAX_AGE_S


async def _maybe_await(res: Any) -> Any:
    if inspect.isawaitable(res):
        return await res
    return res


async def _cursor_to_list(cursor: Any, limit: int = 500) -> List[Dict[str, Any]]:
    if cursor is None:
        return []
    if isinstance(cursor, list):
        return cursor[:limit]
    if hasattr(cursor, "to_list"):
        out = await asyncio.wait_for(cursor.to_list(length=limit), timeout=5.0)
        return list(out or [])
    if hasattr(cursor, "__aiter__"):
        items = []
        async for doc in cursor:
            items.append(doc)
            if len(items) >= limit:
                break
        return items
    try:
        return list(cursor)[:limit]
    except Exception:
        return []


def _get_coll(mongo_db: Any, name: str) -> Any:
    if mongo_db is None:
        return None
    try:
        return mongo_db[name]
    except Exception:
        return None


def _make_pending_id(bot_id: Any, chat_id: Any, message_id: Any) -> str:
    return f"{int(bot_id or 0)}:{int(chat_id or 0)}:{int(message_id or 0)}"


async def enqueue_pending_reply_async(
    mongo_db: Any,
    *,
    bot_id: Any,
    chat_id: Any,
    message_id: Any,
    user_id: Any,
    text: str,
    is_private: bool = True,
    is_mentioned: bool = False,
    is_reply_to_bot: bool = False,
    is_crisis: bool = False,
    ts: Optional[float] = None,
) -> Optional[str]:
    """Persist an eligible DM or group-mention message into Mongo pending_reply_queue (Point 20)."""
    col = _get_coll(mongo_db, PENDING_COLL_NAME)
    if col is None:
        return None
    if not is_private and not is_mentioned and not is_reply_to_bot and not is_crisis:
        return None
    bid = int(bot_id or 0)
    cid = int(chat_id or 0)
    mid = int(message_id or 0)
    uid = int(user_id or 0)
    if cid == 0 or mid <= 0:
        return None
    now_t = time.time() if ts is None else float(ts)
    doc_id = _make_pending_id(bid, cid, mid)
    doc = {
        "_id": doc_id,
        "bot_id": bid,
        "chat_id": cid,
        "message_id": mid,
        "user_id": uid,
        "user_ref": hash_log_id(uid, prefix="u"),
        "is_private": bool(is_private),
        "is_mentioned": bool(is_mentioned),
        "is_reply_to_bot": bool(is_reply_to_bot),
        "is_crisis": bool(is_crisis),
        "text": str(text or "")[:4000],
        "ts": now_t,
        "status": "pending",
        "attempts": 0,
        "claim_owner": "",
        "claim_token": "",
        "claim_expires_at": 0.0,
        "updated_at": now_t,
    }
    try:
        await _maybe_await(
            col.update_one(
                {"_id": doc_id},
                {"$setOnInsert": doc},
                upsert=True,
            )
        )
        return doc_id
    except Exception as exc:
        logger.debug("enqueue_pending_reply_async failed (%s): %s", hash_log_id(cid, prefix="c"), type(exc).__name__)
        return None


async def mark_pending_done_async(
    mongo_db: Any,
    *,
    bot_id: Any,
    chat_id: Any,
    message_id: Any,
    status: str = "done",
) -> bool:
    """Mark a persisted pending message as done/cancelled/expired idempotently (Point 20)."""
    col = _get_coll(mongo_db, PENDING_COLL_NAME)
    if col is None:
        return False
    doc_id = _make_pending_id(bot_id, chat_id, message_id)
    try:
        await _maybe_await(
            col.update_one(
                {"_id": doc_id},
                {"$set": {"status": status, "updated_at": time.time(), "claim_expires_at": 0.0}},
            )
        )
        return True
    except Exception:
        return False


async def cancel_pending_for_user_async(
    mongo_db: Any,
    *,
    bot_id: Any = None,
    chat_id: Any = None,
    user_id: Any,
    reason: str = "cancelled",
) -> int:
    """Cancel all pending/claimed catchup items for a user (e.g., on forget/stop/cooldown) (Point 22)."""
    col = _get_coll(mongo_db, PENDING_COLL_NAME)
    if col is None or not user_id:
        return 0
    flt: Dict[str, Any] = {"user_id": int(user_id), "status": {"$in": ["pending", "claimed"]}}
    if bot_id is not None:
        flt["bot_id"] = int(bot_id or 0)
    if chat_id is not None:
        flt["chat_id"] = int(chat_id or 0)
    try:
        res = await _maybe_await(
            col.update_many(
                flt,
                {"$set": {"status": reason, "updated_at": time.time(), "claim_expires_at": 0.0}},
            )
        )
        return int(getattr(res, "modified_count", 0) or 0)
    except Exception:
        return 0


async def send_busy_ack_once(
    client: Any,
    message: Any,
    *,
    bot_id: Any = 0,
    chat_id: Any = 0,
    user_id: Any = 0,
    cooldown_s: float = 90.0,
) -> bool:
    """Send a quick typing/busy acknowledgement when overloaded so user doesn't leave, leaving real reply pending (Point 20)."""
    key = (int(bot_id or 0), int(chat_id or 0), int(user_id or 0))
    now_m = time.monotonic()
    last_t = _BUSY_ACK_LAST_TS.get(key, 0.0)
    if (now_m - last_t) < cooldown_s:
        return False
    _BUSY_ACK_LAST_TS[key] = now_m
    try:
        if hasattr(client, "send_chat_action"):
            from pyrogram.enums import ChatAction
            await _maybe_await(client.send_chat_action(chat_id, ChatAction.TYPING))
    except Exception:
        pass
    try:
        from nexichat.utils.tg_compat import safe_reply_text
        await safe_reply_text(message, "ek min ruko, abhi reply karti hu", silent_errors=True)
        return True
    except Exception:
        try:
            if hasattr(message, "reply_text"):
                await _maybe_await(message.reply_text("ek min ruko, abhi reply karti hu"))
                return True
        except Exception:
            pass
    return False


def _is_deleted_message_error(exc: Exception) -> bool:
    name = type(exc).__name__.lower()
    msg = str(exc).lower()
    return any(tok in name or tok in msg for tok in ("messageidinvalid", "msgidinvalid", "message_id_invalid", "deleted", "not found"))


async def _atomic_claim_doc(
    col: Any,
    doc_id: str,
    *,
    instance_id: str,
    token: str,
    now_t: float,
    claim_ttl_s: float,
) -> Optional[Dict[str, Any]]:
    flt = {
        "_id": doc_id,
        "$or": [
            {"status": "pending"},
            {"status": "claimed", "claim_expires_at": {"$lte": now_t}},
        ],
    }
    upd = {
        "$set": {
            "status": "claimed",
            "claim_owner": instance_id,
            "claim_token": token,
            "claim_expires_at": now_t + max(1.0, float(claim_ttl_s)),
            "updated_at": now_t,
        },
        "$inc": {"attempts": 1},
    }
    try:
        res = await _maybe_await(col.find_one_and_update(flt, upd, return_document=True))
        if isinstance(res, dict):
            return res
    except TypeError:
        try:
            res = await _maybe_await(col.find_one_and_update(flt, upd))
            if isinstance(res, dict):
                return res
        except Exception:
            return None
    except Exception:
        return None
    return None


async def drain_pending_replies_once(
    mongo_db: Any,
    *,
    instance_id: str = "leader",
    reply_callback: Callable[[Dict[str, Any], List[Dict[str, Any]]], Awaitable[bool]],
    seen_callback: Optional[Callable[[Dict[str, Any]], Awaitable[Any]]] = None,
    eligibility_check: Optional[Callable[[Dict[str, Any]], Awaitable[Tuple[bool, str]]]] = None,
    is_leader_fn: Optional[Callable[[], bool]] = None,
    max_batch: int = 20,
    per_user_cap: int = 1,
    claim_ttl_s: float = _DEFAULT_CLAIM_TTL_S,
    max_age_s: Optional[float] = None,
    max_attempts: int = _DEFAULT_MAX_ATTEMPTS,
    owner_alert_fn: Optional[Callable[[str], Awaitable[Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, int]:
    """Drain persistent pending replies oldest-first with crisis priority, round-robin fairness, and honest seen (Points 21-23)."""
    global _CATCHUP_REPLIED_COUNT, _CATCHUP_EXPIRED_COUNT
    stats = {"replied": 0, "expired": 0, "cancelled": 0, "failed": 0, "skipped_claim": 0}
    leader_ok = is_leader_fn() if callable(is_leader_fn) else is_instance_leader_for_reply()
    if not leader_ok:
        return stats
    col = _get_coll(mongo_db, PENDING_COLL_NAME)
    if col is None:
        return stats

    now_t = time.time() if now_ts is None else float(now_ts)
    age_limit = _get_max_age_s(max_age_s)
    candidates = await _cursor_to_list(
        col.find(
            {
                "$or": [
                    {"status": "pending"},
                    {"status": "claimed", "claim_expires_at": {"$lte": now_t}},
                ]
            }
        ),
        limit=max(100, max_batch * 20),
    )
    if not candidates:
        return stats

    # 1. Expire stale pending (> max_age_s) first
    live_docs: List[Dict[str, Any]] = []
    for doc in candidates:
        doc_ts = float(doc.get("ts", now_t) or now_t)
        if not doc.get("is_crisis") and (now_t - doc_ts) > age_limit:
            await _maybe_await(
                col.update_one(
                    {"_id": doc["_id"], "status": {"$in": ["pending", "claimed"]}},
                    {"$set": {"status": "expired", "updated_at": now_t, "claim_expires_at": 0.0}},
                )
            )
            stats["expired"] += 1
            _CATCHUP_EXPIRED_COUNT += 1
        else:
            live_docs.append(doc)
    if stats["expired"] > 0:
        logger.info("catchup_expired_summary count=%d max_age_s=%d", stats["expired"], int(age_limit))
    if not live_docs:
        return stats

    # 2. Separate crisis (ALWAYS first) vs normal user buckets (grouped by (bot_id, chat_id, user_id))
    crisis_docs = sorted(
        [d for d in live_docs if d.get("is_crisis")],
        key=lambda d: float(d.get("ts", 0.0) or 0.0),
    )
    normal_groups: Dict[Tuple[int, int, int], List[Dict[str, Any]]] = {}
    for d in live_docs:
        if d.get("is_crisis"):
            continue
        gk = (int(d.get("bot_id", 0) or 0), int(d.get("chat_id", 0) or 0), int(d.get("user_id", 0) or 0))
        normal_groups.setdefault(gk, []).append(d)
    for gk in normal_groups:
        normal_groups[gk].sort(key=lambda d: float(d.get("ts", 0.0) or 0.0))

    # Order user buckets by their oldest pending message (oldest-first fairness, 1 consolidated turn per user per round)
    ordered_keys = sorted(
        normal_groups.keys(),
        key=lambda k: float(normal_groups[k][0].get("ts", 0.0) or 0.0),
    )

    work_units: List[List[Dict[str, Any]]] = []
    for cd in crisis_docs:
        work_units.append([cd])

    # Round-robin across users, respecting per_user_cap (each consolidated user turn counts as 1 unit)
    user_dispatched: Dict[Tuple[int, int, int], int] = {}
    for gk in ordered_keys:
        if len(work_units) >= max_batch:
            break
        if user_dispatched.get(gk, 0) >= max(1, int(per_user_cap)):
            continue
        work_units.append(normal_groups[gk])
        user_dispatched[gk] = user_dispatched.get(gk, 0) + 1

    for group_docs in work_units:
        if callable(is_leader_fn) and not is_leader_fn():
            break
        lead = group_docs[-1]
        is_crisis_unit = bool(lead.get("is_crisis"))

        # Pre-reply safety checks (Point 22)
        if not is_crisis_unit:
            # Never catch up unmentioned group messages
            if not lead.get("is_private") and not lead.get("is_mentioned") and not lead.get("is_reply_to_bot"):
                for d in group_docs:
                    await mark_pending_done_async(mongo_db, bot_id=d["bot_id"], chat_id=d["chat_id"], message_id=d["message_id"], status="cancelled")
                    stats["cancelled"] += 1
                continue
            # Built-in stop/forget cooldown check
            try:
                from nexichat.ai.stop_forget_guard import is_user_stop_cooldown_active
                if is_user_stop_cooldown_active(lead.get("bot_id", 0), lead.get("chat_id", 0), lead.get("user_id", 0)):
                    for d in group_docs:
                        await mark_pending_done_async(mongo_db, bot_id=d["bot_id"], chat_id=d["chat_id"], message_id=d["message_id"], status="cancelled")
                        stats["cancelled"] += 1
                    continue
            except Exception:
                pass
            if callable(eligibility_check):
                ok_elig, elig_reason = await _maybe_await(eligibility_check(lead))
                if not ok_elig:
                    st = "expired" if elig_reason == "expired" else "cancelled"
                    for d in group_docs:
                        await mark_pending_done_async(mongo_db, bot_id=d["bot_id"], chat_id=d["chat_id"], message_id=d["message_id"], status=st)
                        if st == "expired":
                            stats["expired"] += 1
                        else:
                            stats["cancelled"] += 1
                    continue

        # Atomic claim all docs in this consolidated turn
        token = uuid.uuid4().hex[:12]
        claimed_docs: List[Dict[str, Any]] = []
        for d in group_docs:
            c = await _atomic_claim_doc(
                col,
                d["_id"],
                instance_id=instance_id,
                token=token,
                now_t=now_t,
                claim_ttl_s=claim_ttl_s,
            )
            if c is not None:
                claimed_docs.append(c)
        if not claimed_docs:
            stats["skipped_claim"] += 1
            continue

        lead_claimed = claimed_docs[-1]
        try:
            from nexichat.ai.realism_guard import build_catchup_ack_prefix, pick_last_substantive_message
            _oldest_created = min(float(d.get("ts") or d.get("enqueued_at") or d.get("created_at") or now_t) for d in claimed_docs)
            lead_claimed["catchup_ack_prefix"] = build_catchup_ack_prefix(
                lead_claimed.get("bot_id", 0),
                int(lead_claimed.get("user_id", 0) or 0),
                max(0.0, now_t - _oldest_created),
                is_crisis=bool(lead_claimed.get("is_crisis", False)),
            )
            lead_claimed["substantive_text"] = pick_last_substantive_message([str(d.get("text") or "") for d in claimed_docs])
        except Exception:
            pass
        # Point 23: Mark SEEN only right before generating/sending the real reply
        if callable(seen_callback):
            try:
                await _maybe_await(seen_callback(lead_claimed))
            except Exception:
                pass

        try:
            ok_sent = await _maybe_await(reply_callback(lead_claimed, claimed_docs))
            if ok_sent:
                for cd in claimed_docs:
                    await _maybe_await(
                        col.update_one(
                            {"_id": cd["_id"], "claim_token": token},
                            {"$set": {"status": "done", "updated_at": time.time(), "claim_expires_at": 0.0}},
                        )
                    )
                stats["replied"] += 1
                _CATCHUP_REPLIED_COUNT += 1
            else:
                raise RuntimeError("reply_callback_returned_false")
        except Exception as exc:
            if _is_deleted_message_error(exc):
                for cd in claimed_docs:
                    await _maybe_await(
                        col.update_one(
                            {"_id": cd["_id"]},
                            {"$set": {"status": "expired", "updated_at": time.time(), "claim_expires_at": 0.0}},
                        )
                    )
                stats["expired"] += 1
                _CATCHUP_EXPIRED_COUNT += 1
                continue
            # Transient failure: return to pending unless attempts >= max_attempts
            for cd in claimed_docs:
                att = int(cd.get("attempts", 1) or 1)
                if att >= max(1, int(max_attempts)):
                    await _maybe_await(
                        col.update_one(
                            {"_id": cd["_id"]},
                            {"$set": {"status": "failed", "updated_at": time.time(), "claim_expires_at": 0.0}},
                        )
                    )
                    stats["failed"] += 1
                    akey = str(cd["_id"])
                    if akey not in _CATCHUP_FAILED_ALERTED:
                        if len(_CATCHUP_FAILED_ALERTED) >= 512:
                            _CATCHUP_FAILED_ALERTED.clear()
                        _CATCHUP_FAILED_ALERTED.add(akey)
                        alert_msg = (
                            f"⚠️ Catchup reply exhausted {att} attempts "
                            f"({hash_log_id(cd.get('bot_id', 0), prefix='b')} "
                            f"{hash_log_id(cd.get('chat_id', 0), prefix='c')})."
                        )
                        if callable(owner_alert_fn):
                            try:
                                await _maybe_await(owner_alert_fn(alert_msg))
                            except Exception:
                                pass
                else:
                    await _maybe_await(
                        col.update_one(
                            {"_id": cd["_id"], "claim_token": token},
                            {"$set": {"status": "pending", "updated_at": time.time(), "claim_expires_at": 0.0}},
                        )
                    )
                    stats["failed"] += 1
    return stats


async def get_catchup_metrics_async(mongo_db: Any, *, now_ts: Optional[float] = None) -> Dict[str, Any]:
    """Return pending_count, oldest_pending_age_s, catchup_replied_count, expired_count for /perf (Point 23)."""
    now_t = time.time() if now_ts is None else float(now_ts)
    out = {
        "pending_count": 0,
        "oldest_pending_age_s": 0,
        "catchup_replied_count": int(_CATCHUP_REPLIED_COUNT),
        "expired_count": int(_CATCHUP_EXPIRED_COUNT),
    }
    col = _get_coll(mongo_db, PENDING_COLL_NAME)
    if col is None:
        return out
    try:
        docs = await _cursor_to_list(col.find({"status": {"$in": ["pending", "claimed"]}}), limit=500)
        out["pending_count"] = len(docs)
        if docs:
            oldest_ts = min(float(d.get("ts", now_t) or now_t) for d in docs)
            out["oldest_pending_age_s"] = max(0, int(now_t - oldest_ts))
    except Exception:
        pass
    return out


async def report_clone_ownership_and_check_mismatch_async(
    mongo_db: Any,
    *,
    instance_id: str,
    is_leader: bool,
    connected_clone_ids: List[Any],
    owner_alert_fn: Optional[Callable[[str], Awaitable[Any]]] = None,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """Record hashed clone ownership presence in Mongo & alert owner once if leader has 0 clones while standby has >=1 (Point 16)."""
    now_t = time.time() if now_ts is None else float(now_ts)
    hashed_clones = sorted({hash_log_id(cid, prefix="b") for cid in (connected_clone_ids or []) if cid})
    col = _get_coll(mongo_db, CLONE_PRESENCE_COLL_NAME)
    result = {
        "instance_id": instance_id,
        "is_leader": bool(is_leader),
        "connected_clones": hashed_clones,
        "mismatch_alerted": False,
    }
    if col is None:
        return result
    try:
        await _maybe_await(
            col.update_one(
                {"_id": str(instance_id)},
                {
                    "$set": {
                        "_id": str(instance_id),
                        "is_leader": bool(is_leader),
                        "connected_clones": hashed_clones,
                        "updated_at": now_t,
                    }
                },
                upsert=True,
            )
        )
        if is_leader and not hashed_clones:
            peers = await _cursor_to_list(col.find({"is_leader": False}), limit=20)
            standby_with_clones = [
                p for p in peers
                if str(p.get("_id", "")) != str(instance_id)
                and (now_t - float(p.get("updated_at", 0.0) or 0.0)) < 300.0
                and bool(p.get("connected_clones"))
            ]
            if standby_with_clones:
                alert_key = f"leader_no_clones:{instance_id}"
                if alert_key not in _CLONE_OWNERSHIP_ALERTED:
                    if len(_CLONE_OWNERSHIP_ALERTED) >= 512:
                        _CLONE_OWNERSHIP_ALERTED.clear()
                    _CLONE_OWNERSHIP_ALERTED.add(alert_key)
                    result["mismatch_alerted"] = True
                    msg = (
                        "⚠️ **Clone Ownership Mismatch**: Leader instance has `0` connected clones "
                        f"while standby instance reports `{len(standby_with_clones[0].get('connected_clones', []))}` clone(s). "
                        "Tags may be missed until leader connects clones."
                    )
                    logger.warning("clone_ownership_mismatch leader_clones=0 standby_clones=%d", len(standby_with_clones[0].get("connected_clones", [])))
                    if callable(owner_alert_fn):
                        await _maybe_await(owner_alert_fn(msg))
    except Exception:
        pass
    return result
