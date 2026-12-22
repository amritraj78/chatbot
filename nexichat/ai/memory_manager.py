"""Unified 4-Layer Memory Manager Facade (Part 7 & 17)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from nexichat.ai.conversation_history import filter_duplicate_turns, get_short_term_messages
from nexichat.ai.daily_summarizer import summarize_user_day
from nexichat.ai.history_retrieval import retrieve_14day_context


class MemoryManager:
    """Coordinates Layer 1 (Short-Term), Layer 2 (Daily), Layer 3 (14-Day), and Layer 4 (Long-Term) memory."""

    def get_recent_window(self, turns: List[Dict[str, Any]], *, limit: Optional[int] = None) -> List[Dict[str, Any]]:
        return filter_duplicate_turns(get_short_term_messages(turns, window_size=limit))

    def summarize_day(
        self,
        user_id: int,
        day_key: Optional[str] = None,
        *,
        turns: Optional[List[Dict[str, Any]]] = None,
        bot_id: Optional[Any] = None,
    ) -> Dict[str, Any]:
        return summarize_user_day(user_id, day_key, turns=turns, bot_id=bot_id)

    def retrieve_context(
        self,
        user_id: int,
        query_text: str,
        *,
        chat_id: int = 0,
        include_dm: bool = True,
        bot_id: Optional[Any] = None,
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        return retrieve_14day_context(
            user_id,
            query_text,
            chat_id=chat_id,
            include_dm=include_dm,
            bot_id=bot_id,
            now_ts=now_ts,
        )

    def delete_user_local_memory(self, user_id: int, *, bot_id: Optional[Any] = None) -> int:
        from nexichat.database.cold_store import clear_user_cold_timeline
        from nexichat.ai.semantic_memory import invalidate_user_semantic_cache

        removed = clear_user_cold_timeline(user_id, bot_id=bot_id)
        invalidate_user_semantic_cache(int(user_id))
        return removed


memory_manager = MemoryManager()
