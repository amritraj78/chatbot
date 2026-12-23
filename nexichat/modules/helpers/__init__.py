import asyncio
from functools import wraps
from typing import Callable

from pyrogram.enums import ChatMemberStatus, ChatType
from pyrogram.types import Message

from nexichat import OWNER, SUDOERS, nexichat


def is_admins(func: Callable) -> Callable:
    @wraps(func)
    async def non_admin(c: nexichat, m: Message, *args, **kwargs):
        if not m.from_user:
            if getattr(m, "sender_chat", None) and m.chat and m.sender_chat.id == m.chat.id:
                return await func(c, m, *args, **kwargs)
            return
        if m.from_user.id == OWNER or m.from_user.id in SUDOERS:
            return await func(c, m, *args, **kwargs)
        if m.chat and m.chat.type == ChatType.PRIVATE:
            return await func(c, m, *args, **kwargs)
        if not m.chat:
            return

        try:
            admin = await asyncio.wait_for(c.get_chat_member(m.chat.id, m.from_user.id), timeout=8.0)
            if admin.status in [ChatMemberStatus.OWNER, ChatMemberStatus.ADMINISTRATOR]:
                return await func(c, m, *args, **kwargs)
        except Exception:
            pass

    return non_admin


from .read import *
from .inline import *
from nexichat.ai import engine as ai  # noqa: F401
from nexichat.utils import fonts as fonts, media_gen as media_gen
