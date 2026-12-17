from nexichat import db, SUDOERS
from nexichat.database.sudoers import get_sudoers
from config import OWNER_ID

cloneownerdb = db.clone_owners
cloneuserdb = db.cloneuserdb


async def get_clone_owner(bot_id):
    if not bot_id:
        return None
    data = await cloneownerdb.find_one({"bot_id": bot_id})
    if data and data.get("user_id"):
        return data.get("user_id")
    id_data = await cloneownerdb.find_one({"clone_id": bot_id})
    if id_data and id_data.get("user_id"):
        return id_data.get("user_id")
    udata = await cloneuserdb.find_one({"user_id": bot_id})
    if udata:
        return udata.get("cloned_by") or udata.get("user_id")
    return None


async def is_owner(bot_id, user_id):
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    owner_id = await get_clone_owner(bot_id)
    if (owner_id is not None and owner_id == user_id) or user_id == int(OWNER_ID) or user_id in SUDOERS:
        return True
    clone_sudos = await get_sudoers(bot_id=bot_id)
    if user_id in clone_sudos:
        return True
    return False


async def is_strict_clone_owner(bot_id, user_id):
    """True only for the clone's actual owner, main OWNER_ID, or main SUDOERS (not clone sudoers)."""
    if not user_id or not isinstance(user_id, int) or user_id <= 0:
        return False
    owner_id = await get_clone_owner(bot_id)
    return (owner_id is not None and owner_id == user_id) or user_id == int(OWNER_ID) or user_id in SUDOERS
