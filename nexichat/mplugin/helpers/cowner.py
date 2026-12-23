from nexichat.utils.cache_utils import stable_method_id
import asyncio
import time
from collections import OrderedDict
from nexichat import db, SUDOERS
from nexichat.database.sudoers import get_sudoers
from config import OWNER_ID

cloneownerdb = db.clone_owners
cloneuserdb = db.cloneuserdb

_CLONE_OWNER_CACHE: OrderedDict = OrderedDict()
_CLONE_OWNER_TTL_S = 120.0
_CLONE_OWNER_MAX = 500
_DB_LOOKUP_TIMEOUT_S = 6.0


def invalidate_clone_owner_cache(bot_id=None) -> None:
    if bot_id is None:
        _CLONE_OWNER_CACHE.clear()
        return
    for k in [k for k in list(_CLONE_OWNER_CACHE.keys()) if k[4] == bot_id]:
        _CLONE_OWNER_CACHE.pop(k, None)


def _owner_cache_key(bot_id) -> tuple:
    return (
        id(cloneownerdb),
        stable_method_id(cloneownerdb, "find_one"),
        id(cloneuserdb),
        stable_method_id(cloneuserdb, "find_one"),
        bot_id,
    )


async def get_clone_owner(bot_id):
    if not bot_id:
        return None
    ckey = _owner_cache_key(bot_id)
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
        data = await asyncio.wait_for(cloneownerdb.find_one({"bot_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
        if data and data.get("user_id"):
            owner_val = data.get("user_id")
        else:
            id_data = await asyncio.wait_for(cloneownerdb.find_one({"clone_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
            if id_data and id_data.get("user_id"):
                owner_val = id_data.get("user_id")
            else:
                udata = await asyncio.wait_for(cloneuserdb.find_one({"user_id": bot_id}), timeout=_DB_LOOKUP_TIMEOUT_S)
                if udata:
                    owner_val = udata.get("cloned_by") or udata.get("user_id")
    except Exception:
        return None

    if len(_CLONE_OWNER_CACHE) >= _CLONE_OWNER_MAX:
        _CLONE_OWNER_CACHE.popitem(last=False)
    ttl = _CLONE_OWNER_TTL_S if owner_val is not None else 15.0
    _CLONE_OWNER_CACHE[ckey] = (owner_val, now + ttl)
    return owner_val


async def is_owner(bot_id, user_id):
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    if user_id == int(OWNER_ID) or user_id in SUDOERS:
        return True
    owner_id = await get_clone_owner(bot_id)
    if owner_id is not None and owner_id == user_id:
        return True
    clone_sudos = await get_sudoers(bot_id=bot_id)
    if user_id in clone_sudos:
        return True
    return False


async def is_strict_clone_owner(bot_id, user_id):
    """True only for the clone's actual owner, main OWNER_ID, or main SUDOERS (not clone sudoers)."""
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    if user_id == int(OWNER_ID) or user_id in SUDOERS:
        return True
    owner_id = await get_clone_owner(bot_id)
    return owner_id is not None and owner_id == user_id
