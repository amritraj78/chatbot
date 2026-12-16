from nexichat import db, SUDOERS
from nexichat.database.sudoers import get_sudoers
from config import OWNER_ID

cloneownerdb = db.clone_owners


async def get_clone_owner(bot_id):
    data = await cloneownerdb.find_one({"bot_id": bot_id})
    if data:
        return data.get("user_id")
    return None


async def is_owner(bot_id, user_id):
    owner_id = await get_clone_owner(bot_id)
    if owner_id == user_id or user_id == int(OWNER_ID) or user_id in SUDOERS:
        return True
    clone_sudos = await get_sudoers(bot_id=bot_id)
    if user_id in clone_sudos:
        return True
    return False


async def is_strict_clone_owner(bot_id, user_id):
    """True only for the clone's actual owner, main OWNER_ID, or main SUDOERS (not clone sudoers)."""
    owner_id = await get_clone_owner(bot_id)
    return owner_id == user_id or user_id == int(OWNER_ID) or user_id in SUDOERS
