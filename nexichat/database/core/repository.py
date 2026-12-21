"""NexiDB v2.0 — Clean Async Repository Layer wrapping legacy database modules."""

from __future__ import annotations

from typing import Any, Dict, List


class BaseRepository:
    """Base contract for typed entity repositories."""

    entity_name: str = "base"

    async def list_all(self) -> List[Any]:
        return []

    async def count_all(self) -> int:
        return len(await self.list_all())


class UserRepository(BaseRepository):
    entity_name = "users"

    async def list_all(self) -> List[Any]:
        from nexichat.database.users import get_served_users

        return list(await get_served_users() or [])

    async def has_entity(self, user_id: int) -> bool:
        from nexichat.database.users import is_served_user

        return bool(await is_served_user(int(user_id)))

    async def add_entity(self, user_id: int) -> Any:
        from nexichat.database.users import add_served_user

        return await add_served_user(int(user_id))


class ChatRepository(BaseRepository):
    entity_name = "chats"

    async def list_all(self) -> List[Any]:
        from nexichat.database.chats import get_served_chats

        return list(await get_served_chats() or [])

    async def has_entity(self, chat_id: int) -> bool:
        from nexichat.database.chats import is_served_chat

        return bool(await is_served_chat(int(chat_id)))

    async def add_entity(self, chat_id: int) -> Any:
        from nexichat.database.chats import add_served_chat

        return await add_served_chat(int(chat_id))


class SudoerRepository(BaseRepository):
    entity_name = "sudoers"

    async def list_all(self) -> List[Any]:
        from nexichat.database.sudoers import get_sudoers

        return list(await get_sudoers() or [])

    async def is_sudo(self, user_id: int) -> bool:
        return int(user_id) in set(await self.list_all())


class ReactionRepository(BaseRepository):
    entity_name = "reactions"

    async def get_for_chat(self, chat_id: int) -> List[str]:
        from nexichat.database.reactions import get_chat_emojis

        return list(await get_chat_emojis(int(chat_id)) or [])

    async def is_enabled(self, chat_id: int) -> bool:
        from nexichat.database.reactions import is_reactions_enabled

        return bool(await is_reactions_enabled(int(chat_id)))


class CloneStatsRepository(BaseRepository):
    entity_name = "clonestats"

    async def get_fleet_summary(self, bot_id: int) -> Dict[str, Any]:
        from nexichat.database.clonestats import get_served_cchats, get_served_cusers

        users = await get_served_cusers(int(bot_id)) or []
        chats = await get_served_cchats(int(bot_id)) or []
        return {"bot_id": int(bot_id), "users": len(users), "chats": len(chats)}


class RepositoryRegistry:
    """Single clean entry point for all NexiDB v2.0 domain repositories."""

    def __init__(self) -> None:
        self.users = UserRepository()
        self.chats = ChatRepository()
        self.sudoers = SudoerRepository()
        self.reactions = ReactionRepository()
        self.clonestats = CloneStatsRepository()

    def list_names(self) -> List[str]:
        return ["users", "chats", "sudoers", "reactions", "clonestats"]

    def get_snapshot(self) -> Dict[str, Any]:
        names = self.list_names()
        return {"total_repositories": len(names), "repositories": names}


repositories = RepositoryRegistry()
