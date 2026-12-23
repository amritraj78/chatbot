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
    is_encrypted_secret,
    keyed_lookup_hash,
)
from nexichat.utils.tg_compat import safe_env_int

logger = logging.getLogger(__name__)

CLONE_OP_LOCKS = LoopLockRegistry(max_per_loop=512)
_CLONE_RATE_LIMIT: BoundedDict = BoundedDict(max_size=2048)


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
    except Exception:
        all_docs = []
    if not is_privileged and len(all_docs) >= max_total:
        return False, f"⚠️ **Global clone limit reached (`{max_total}`).** Please try again later."
    if not is_privileged:
        owner_field = "cloned_by" if kind == "id" else "user_id"
        mine = sum(1 for d in all_docs if isinstance(d, dict) and d.get(owner_field) == user_id)
        if mine >= max_per_user:
            return False, f"⚠️ **You have reached the maximum of `{max_per_user}` active clones per user.** Delete an old clone first."
    return True, ""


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
            filt = {id_field: doc[id_field]} if doc.get(id_field) is not None else {field: raw_val}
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
    h = keyed_lookup_hash(raw_secret, key_env="CLONE_SECRET_KEY")
    doc = await asyncio.wait_for(collection.find_one({hash_field: h}), timeout=8.0)
    if doc:
        return doc
    return await asyncio.wait_for(collection.find_one({field: raw_secret}), timeout=8.0)


async def scrub_credential_message(message: Any) -> bool:
    """Attempt to delete the user's message containing a sensitive bot token or string session (A31)."""
    if not message or not hasattr(message, "delete"):
        return False
    try:
        res = message.delete()
        if asyncio.iscoroutine(res):
            await asyncio.wait_for(res, timeout=5.0)
        return True
    except Exception:
        return False
