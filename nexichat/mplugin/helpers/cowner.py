from nexichat.utils.cache_utils import stable_method_id
import asyncio
import logging
import time
from collections import OrderedDict
from nexichat import db, SUDOERS
from nexichat.database.sudoers import get_sudoers
from config import OWNER_ID

LOGGER = logging.getLogger(__name__)

cloneownerdb = db.clone_owners
cloneuserdb = db.cloneuserdb

_CLONE_OWNER_CACHE: OrderedDict = OrderedDict()
_CLONE_OWNER_TTL_S = 30.0
_CLONE_OWNER_MAX = 500
_DB_LOOKUP_TIMEOUT_S = 6.0


def invalidate_clone_owner_cache(bot_id=None) -> None:
    """Invalidate all cached owner entries (all kind variants) for bot_id or all."""
    if bot_id is None:
        _CLONE_OWNER_CACHE.clear()
        return
    for k in [k for k in list(_CLONE_OWNER_CACHE.keys()) if (isinstance(k, tuple) and ((len(k) >= 5 and k[4] == bot_id) or (len(k) == 2 and k[1] == bot_id))) or k == bot_id]:
        _CLONE_OWNER_CACHE.pop(k, None)


def _owner_cache_key(bot_id, kind=None) -> tuple:
    return (
        getattr(cloneownerdb, "name", "clone_owners"),
        stable_method_id(cloneownerdb, "find_one"),
        getattr(cloneuserdb, "name", "cloneuserdb"),
        stable_method_id(cloneuserdb, "find_one"),
        bot_id,
        kind,
    )


async def get_clone_owner(bot_id, *, kind: str | None = None):
    """Look up the owner of a bot or ID clone.

    S2-2 fail-closed contract: `kind` MUST be explicitly `"bot"` or `"id"`.
    Untyped `kind=None` fails closed (returns None) so bot and ID clone
    namespaces can never conflate.
    """
    if not bot_id:
        return None
    if kind not in ("bot", "id"):
        LOGGER.warning("get_clone_owner called without explicit kind ('bot'|'id') for %r — failing closed (S2-2)", bot_id)
        return None
    ckey = _owner_cache_key(bot_id, kind=kind)
    now = time.monotonic()
    cached = _CLONE_OWNER_CACHE.get(ckey)
    if cached is not None:
        owner_val, exp = cached
        if now < exp:
            _CLONE_OWNER_CACHE.move_to_end(ckey)
            return owner_val
        _CLONE_OWNER_CACHE.pop(ckey, None)

    owner_val = None
    try:
        if kind == "bot":
            data = await asyncio.wait_for(cloneownerdb.find_one({"bot_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
            if data and data.get("user_id"):
                owner_val = data.get("user_id")
        else:  # kind == "id"
            id_data = await asyncio.wait_for(cloneownerdb.find_one({"clone_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
            if id_data and id_data.get("user_id"):
                owner_val = id_data.get("user_id")
            else:
                udata = await asyncio.wait_for(cloneuserdb.find_one({"user_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
                if udata:
                    # R2-20: never fall back to udata["user_id"] (account itself is not its own owner)
                    owner_val = udata.get("cloned_by")
    except Exception:
        return None

    if len(_CLONE_OWNER_CACHE) >= _CLONE_OWNER_MAX:
        _CLONE_OWNER_CACHE.popitem(last=False)
    ttl = _CLONE_OWNER_TTL_S if owner_val is not None else 15.0
    _CLONE_OWNER_CACHE[ckey] = (owner_val, now + ttl)
    return owner_val


async def is_owner(bot_id, user_id, *, kind: str | None = None):
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    if (int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID)) or user_id in SUDOERS:
        return True
    if kind not in ("bot", "id"):
        return False
    owner_id = await get_clone_owner(bot_id, kind=kind)
    if owner_id is not None and owner_id == user_id:
        return True
    if kind == "bot":
        clone_sudos = await get_sudoers(bot_id=bot_id)
        if user_id in clone_sudos:
            return True
    return False


async def is_strict_clone_owner(bot_id, user_id, *, kind: str | None = None):
    """True only for the clone's actual owner or host OWNER_ID (never host/clone sudoers — T2-1)."""
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    if int(OWNER_ID or 0) > 0 and user_id == int(OWNER_ID):
        return True
    if kind not in ("bot", "id"):
        return False
    owner_id = await get_clone_owner(bot_id, kind=kind)
    return owner_id is not None and owner_id == user_id
