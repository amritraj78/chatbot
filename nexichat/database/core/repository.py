"""NexiDB v2.0 — Clean Async Repository Layer wrapping legacy database modules."""

from __future__ import annotations

from typing import Any, Dict, List, Optional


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

    async def count_all(self) -> int:
        from nexichat.database.users import count_served_users

        return int(await count_served_users())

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

    async def count_all(self) -> int:
        from nexichat.database.chats import count_served_chats

        return int(await count_served_chats())

    async def has_entity(self, chat_id: int) -> bool:
        from nexichat.database.chats import is_served_chat

        return bool(await is_served_chat(int(chat_id)))

    async def add_entity(self, chat_id: int) -> Any:
        from nexichat.database.chats import add_served_chat

        return await add_served_chat(int(chat_id))


class SudoerRepository(BaseRepository):
    entity_name = "sudoers"

    async def list_all(self, *, bot_id: Optional[int] = None) -> List[Any]:
        from nexichat.database.sudoers import get_sudoers

        return list(await get_sudoers(bot_id=bot_id) or [])

    async def is_sudo(self, user_id: int, *, bot_id: Optional[int] = None) -> bool:
        return int(user_id) in set(await self.list_all(bot_id=bot_id))


class ReactionRepository(BaseRepository):
    entity_name = "reactions"

    async def get_for_chat(self, chat_id: int, *, bot_id: Optional[int] = None) -> List[str]:
        from nexichat.database.reactions import get_chat_emojis

        return list(await get_chat_emojis(int(chat_id), bot_id=bot_id) or [])

    async def is_enabled(self, chat_id: int, *, bot_id: Optional[int] = None) -> bool:
        from nexichat.database.reactions import is_reactions_enabled

        return bool(await is_reactions_enabled(int(chat_id), bot_id=bot_id))


class CloneStatsRepository(BaseRepository):
    entity_name = "clonestats"

    async def get_fleet_summary(self, bot_id: int) -> Dict[str, Any]:
        from nexichat.database.clonestats import count_served_cchats, count_served_cusers

        users = int(await count_served_cusers(int(bot_id)))
        chats = int(await count_served_cchats(int(bot_id)))
        return {"bot_id": int(bot_id), "users": users, "chats": chats}


class DmHistoryRepository(BaseRepository):
    """Sharded 14-day DM history repository wrapping chatbot Mongo/RAM shards."""

    entity_name = "dm_history"

    async def get_history(self, user_id: int, bot_id: Any = None, limit: int = 30) -> List[Dict[str, Any]]:
        from nexichat.database.chatbot import get_dm_history

        return list(await get_dm_history(int(user_id), limit=limit, bot_id=bot_id) or [])

    async def append_turn(self, user_id: int, role: str, text: str, bot_id: Any = None) -> Any:
        from nexichat.database.chatbot import save_dm_message

        return await save_dm_message(int(user_id), role, text, bot_id=bot_id)

    async def clear_history(self, user_id: int, bot_id: Any = None) -> Any:
        from nexichat.database.chatbot import clear_dm_history

        return await clear_dm_history(int(user_id), bot_id=bot_id)


class VividMemoryRepository(BaseRepository):
    """Sharded user relationship stage, mood arc & fact profile repository."""

    entity_name = "user_vivid_memory"

    async def get_profile(self, user_id: int, bot_id: Any = None) -> Dict[str, Any]:
        from nexichat.database.chatbot import get_vivid_user_memory

        return dict(await get_vivid_user_memory(int(user_id), bot_id=bot_id) or {})

    async def update_profile(self, user_id: int, role: str, text: str, **kwargs: Any) -> Any:
        from nexichat.database.chatbot import update_vivid_user_memory

        return await update_vivid_user_memory(int(user_id), role, text, **kwargs)

    async def clear_profile(self, user_id: int, bot_id: Any = None) -> Any:
        from nexichat.database.chatbot import clear_vivid_user_memory

        return await clear_vivid_user_memory(int(user_id), bot_id=bot_id)


class UserGraphRepository(BaseRepository):
    """3-Level Pyramid Memory & UserGraph repository backed by 16 Telegram buckets + shard buffer."""

    entity_name = "user_graph"

    def get_record(self, user_id: int) -> Any:
        from nexichat.storage_engine import user_graph_store

        return user_graph_store.get_user(int(user_id))

    async def flush_dirty(self, max_batch: int = 100) -> int:
        from nexichat.storage_engine import user_graph_store

        res = await user_graph_store.flush_dirty_async(max_batch=max_batch)
        return int(res.get("flushed", 0) if isinstance(res, dict) else (res or 0))


class QaCacheRepository(BaseRepository):
    """Collective learned Q&A and reply lookup repository."""

    entity_name = "qa_cache"

    async def get_answer(self, question: str) -> Any:
        from nexichat.database.chatbot import get_qa_answer

        return await get_qa_answer(question)

    async def learn_qa(self, question: str, answer: str, source: str = "ai") -> Any:
        from nexichat.database.chatbot import save_qa_pair

        return await save_qa_pair(question, answer, source=source)


class RepositoryRegistry:
    """Single clean entry point for all NexiDB v2.0 domain repositories."""

    def __init__(self) -> None:
        self.users = UserRepository()
        self.chats = ChatRepository()
        self.sudoers = SudoerRepository()
        self.reactions = ReactionRepository()
        self.clonestats = CloneStatsRepository()
        self.dm_history = DmHistoryRepository()
        self.vivid_memory = VividMemoryRepository()
        self.user_graph = UserGraphRepository()
        self.qa_cache = QaCacheRepository()

    def list_names(self) -> List[str]:
        return ["users", "chats", "sudoers", "reactions", "clonestats"]

    def list_extended_names(self) -> List[str]:
        return ["dm_history", "user_vivid_memory", "user_graph", "qa_cache"]

    def get_snapshot(self) -> Dict[str, Any]:
        names = self.list_names()
        ext = self.list_extended_names()
        return {
            "total_repositories": len(names),
            "repositories": names,
            "extended_repositories": ext,
        }


repositories = RepositoryRegistry()
