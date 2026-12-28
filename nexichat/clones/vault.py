"""Shared encrypted clone storage, keyed locks, caps, rate limits, and message scrubbing (A1, A8, A19, A31)."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Dict, Optional, Tuple

from nexichat.utils.cache_utils import BoundedDict, LoopLockRegistry
from nexichat.utils.crypto_vault import (
    decrypt_secret,
    encrypt_secret,
    keyed_lookup_hash,
)
from nexichat.utils.tg_compat import safe_env_int

logger = logging.getLogger(__name__)

CLONE_OP_LOCKS = LoopLockRegistry(max_per_loop=512)
_CLONE_RATE_LIMIT: BoundedDict = BoundedDict(max_size=2048)
_INFLIGHT_CLONE_SLOTS: Dict[str, Dict[int, int]] = {"bot": {}, "id": {}}


def check_clone_rate_limit(user_id: int, *, is_privileged: bool = False, cooldown_s: float = 15.0) -> Tuple[bool, int]:
    """Return (allowed, retry_after_seconds). Privileged owners/sudoers bypass rate limit."""
    if is_privileged:
        return True, 0
    now = time.monotonic()
    last = float(_CLONE_RATE_LIMIT.get(int(user_id), 0.0) or 0.0)
    rem = cooldown_s - (now - last)
    if rem > 0:
        return False, max(1, int(rem + 0.99))
    _CLONE_RATE_LIMIT[int(user_id)] = now
    return True, 0


async def check_clone_caps(
    collection: Any,
    user_id: int,
    *,
    kind: str = "bot",
    is_privileged: bool = False,
) -> Tuple[bool, str]:
    """Enforce per-user and global clone caps (A19)."""
    max_total = safe_env_int(
        "MAX_TOTAL_IDCLONES" if kind == "id" else "MAX_TOTAL_CLONES",
        25 if kind == "id" else 50,
        low=1,
        high=500,
    )
    max_per_user = safe_env_int(
        "MAX_IDCLONES_PER_USER" if kind == "id" else "MAX_CLONES_PER_USER",
        2 if kind == "id" else 3,
        low=1,
        high=50,
    )
    try:
        all_docs = await asyncio.wait_for(collection.find().to_list(length=max_total + 10), timeout=8.0)
    except Exception as _cap_err:
        logger.warning("Clone cap DB check failed (fail-closed): %s", _cap_err)
        if not is_privileged:
            return False, "⚠️ **Database temporarily unavailable — cannot verify clone limits right now. Please retry.**"
        all_docs = []
    if not is_privileged and len(all_docs) >= max_total:
        return False, f"⚠️ **Global clone limit reached (`{max_total}`).** Please try again later."
    if not is_privileged:
        owner_field = "cloned_by" if kind == "id" else "user_id"
        mine = sum(1 for d in all_docs if isinstance(d, dict) and normalize_clone_owner_id(d.get(owner_field)) == user_id)
        if mine >= max_per_user:
            return False, f"⚠️ **You have reached the maximum of `{max_per_user}` active clones per user.** Delete an old clone first."
    return True, ""


async def try_reserve_clone_cap_slot(
    collection: Any,
    user_id: int,
    *,
    kind: str = "bot",
    is_privileged: bool = False,
    skip_reservation: bool = False,
    check_caps_fn: Any = None,
) -> Tuple[bool, str, bool]:
    """Atomically check + reserve a clone cap slot; returns (ok, msg, reserved_flag) (W2-4/U2-4)."""
    if skip_reservation or is_privileged:
        return True, "", False
    if check_caps_fn is not None and check_caps_fn is not check_clone_caps:
        ok_ext, msg_ext = await check_caps_fn(collection, user_id, kind=kind, is_privileged=is_privileged)
        if not ok_ext:
            return False, msg_ext, False
    norm_kind = "id" if str(kind or "bot").lower() == "id" else "bot"
    uid = int(user_id)
    max_total = safe_env_int(
        "MAX_TOTAL_IDCLONES" if norm_kind == "id" else "MAX_TOTAL_CLONES",
        25 if norm_kind == "id" else 50,
        low=1,
        high=500,
    )
    max_per_user = safe_env_int(
        "MAX_IDCLONES_PER_USER" if norm_kind == "id" else "MAX_CLONES_PER_USER",
        2 if norm_kind == "id" else 3,
        low=1,
        high=50,
    )
    async with CLONE_OP_LOCKS.acquire(f"__cap_reserve_{norm_kind}__"):
        try:
            all_docs = await asyncio.wait_for(collection.find().to_list(length=max_total + 10), timeout=8.0)
        except Exception as _cap_err:
            logger.warning("Clone cap DB check failed (fail-closed): %s", _cap_err)
            return False, "⚠️ **Database temporarily unavailable — cannot verify clone limits right now. Please retry.**", False
        inflight_map = _INFLIGHT_CLONE_SLOTS.setdefault(norm_kind, {})
        inflight_total = sum(inflight_map.values())
        inflight_user = int(inflight_map.get(uid, 0))
        owner_field = "cloned_by" if norm_kind == "id" else "user_id"
        mine = sum(1 for d in all_docs if isinstance(d, dict) and normalize_clone_owner_id(d.get(owner_field)) == uid)
        if (len(all_docs) + inflight_total) >= max_total:
            return False, f"⚠️ **Global clone limit reached (`{max_total}`).** Please try again later.", False
        if (mine + inflight_user) >= max_per_user:
            return False, f"⚠️ **You have reached the maximum of `{max_per_user}` active clones per user.** Delete an old clone first.", False
        inflight_map[uid] = inflight_user + 1
        return True, "", True


async def release_clone_cap_slot(kind: str, user_id: int) -> None:
    norm_kind = "id" if str(kind or "bot").lower() == "id" else "bot"
    uid = int(user_id)
    async with CLONE_OP_LOCKS.acquire(f"__cap_reserve_{norm_kind}__"):
        inflight_map = _INFLIGHT_CLONE_SLOTS.setdefault(norm_kind, {})
        cur = int(inflight_map.get(uid, 0))
        if cur <= 1:
            inflight_map.pop(uid, None)
        else:
            inflight_map[uid] = cur - 1


class _CloneCapReservation:
    """Async context manager holding an atomic in-flight cap slot across start() + DB insert (W2-4/U2-4)."""

    def __init__(
        self,
        collection: Any,
        user_id: int,
        *,
        kind: str = "bot",
        is_privileged: bool = False,
        skip_reservation: bool = False,
        check_caps_fn: Any = None,
    ):
        self._collection = collection
        self._user_id = user_id
        self._kind = kind
        self._is_privileged = is_privileged
        self._skip = skip_reservation
        self._check_caps_fn = check_caps_fn
        self._reserved = False

    async def __aenter__(self) -> Tuple[bool, str]:
        if self._skip or self._is_privileged:
            return True, ""
        if self._check_caps_fn is not None and self._check_caps_fn is not check_clone_caps:
            ok_ext, msg_ext = await self._check_caps_fn(
                self._collection,
                self._user_id,
                kind=self._kind,
                is_privileged=self._is_privileged,
            )
            if not ok_ext:
                return False, msg_ext
        ok, msg, reserved = await try_reserve_clone_cap_slot(
            self._collection,
            self._user_id,
            kind=self._kind,
            is_privileged=self._is_privileged,
            skip_reservation=self._skip,
        )
        self._reserved = reserved
        return ok, msg

    async def __aexit__(self, exc_type, exc, tb):
        if self._reserved:
            await release_clone_cap_slot(self._kind, self._user_id)
            self._reserved = False
        return False


def reserve_clone_cap_slot(
    collection: Any,
    user_id: int,
    *,
    kind: str = "bot",
    is_privileged: bool = False,
    skip_reservation: bool = False,
    check_caps_fn: Any = None,
) -> _CloneCapReservation:
    """Return an async context manager holding an atomic in-flight cap slot (W2-4/U2-4)."""
    return _CloneCapReservation(
        collection,
        user_id,
        kind=kind,
        is_privileged=is_privileged,
        skip_reservation=skip_reservation,
        check_caps_fn=check_caps_fn,
    )

def protect_clone_secret(raw_secret: str) -> Tuple[str, str]:
    """Encrypt a bot token or Pyrogram session string and compute its keyed lookup hash (A1)."""
    enc = encrypt_secret(raw_secret, key_env="CLONE_SECRET_KEY")
    h = keyed_lookup_hash(raw_secret, key_env="CLONE_SECRET_KEY")
    return enc, h


async def reveal_and_migrate_clone_secret(
    collection: Any,
    doc: Dict[str, Any],
    *,
    field: str = "token",
    hash_field: str = "token_hash",
    id_field: str = "bot_id",
) -> Optional[str]:
    """Decrypt stored token/session; transparently migrate legacy plaintext documents in-place (A1)."""
    raw_val = str(doc.get(field) or "").strip()
    if not raw_val:
        return None
    try:
        plaintext, was_legacy = decrypt_secret(raw_val, key_env="CLONE_SECRET_KEY")
    except Exception as exc:
        logger.error("Failed to decrypt clone %s for %s=%s: %s", field, id_field, doc.get(id_field), exc)
        return None
    if was_legacy and plaintext:
        try:
            enc, h = protect_clone_secret(plaintext)
            filt = {id_field: doc[id_field], field: raw_val} if doc.get(id_field) is not None else {field: raw_val}
            await asyncio.wait_for(
                collection.update_one(filt, {"$set": {field: enc, hash_field: h}}),
                timeout=6.0,
            )
        except Exception as mig_err:
            logger.debug("Clone %s migrate-on-read notice: %s", field, mig_err)
    return plaintext


async def find_clone_by_secret(
    collection: Any,
    raw_secret: str,
    *,
    field: str = "token",
    hash_field: str = "token_hash",
) -> Optional[Dict[str, Any]]:
    """Find clone document by keyed hash (encrypted) or legacy plaintext (A1)."""
    from nexichat.utils.crypto_vault import get_legacy_env_key
    h = keyed_lookup_hash(raw_secret, key_env="CLONE_SECRET_KEY")
    doc = await asyncio.wait_for(collection.find_one({hash_field: h}), timeout=8.0)
    if doc:
        return doc
    legacy_k = get_legacy_env_key("CLONE_SECRET_KEY")
    if legacy_k:
        lh = keyed_lookup_hash(raw_secret, key_env="CLONE_SECRET_KEY", secret=legacy_k)
        doc = await asyncio.wait_for(collection.find_one({hash_field: lh}), timeout=8.0)
        if doc:
            return doc
    return await asyncio.wait_for(collection.find_one({field: raw_secret}), timeout=8.0)


async def scrub_credential_message(message: Any, *, also_scrub_reply: bool = True) -> bool:
    """Attempt to delete the user's message (and replied-to credential message if present) (A31)."""
    if not message:
        return False
    deleted_any = False
    targets = [message]
    if also_scrub_reply:
        rep = getattr(message, "reply_to_message", None)
        if rep is not None and rep is not message:
            targets.append(rep)
    for tgt in targets:
        if not hasattr(tgt, "delete"):
            continue
        try:
            res = tgt.delete()
            if asyncio.iscoroutine(res):
                await asyncio.wait_for(res, timeout=5.0)
            deleted_any = True
        except Exception:
            logger.debug("suppressed error in %s", __name__, exc_info=True)
    return deleted_any


def normalize_clone_owner_id(raw: Any) -> Optional[int]:
    """Normalize clone owner user_id: None/0/"0"/""/invalid -> None; positive int -> int (N2-1/N2-2)."""
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, str):
        s = raw.strip()
        if not s or s == "0":
            return None
        try:
            val = int(s)
        except ValueError:
            return None
        return val if val > 0 else None
    if isinstance(raw, int):
        return raw if raw > 0 else None
    try:
        val = int(raw)
        return val if val > 0 else None
    except Exception:
        return None
