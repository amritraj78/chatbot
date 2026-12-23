# 14-Day Rolling Memory Architecture

NexiChat maintains 4 isolated memory layers per `(bot_id, user_id)`:
1. **Short-Term Memory** (`nexichat/ai/conversation_history.py`): Configurable recent window (default 30 turns).
2. **Daily Memory** (`nexichat/ai/daily_summarizer.py`): Structured daily summaries with topics, facts, unresolved threads, and local `Asia/Kolkata` day keys.
3. **14-Day Rolling Retrieval** (`nexichat/ai/history_retrieval.py`, `nexichat/ai/deep_history.py`): Keyword, date, recency-weighted, and semantic retrieval with strict single-user isolation.
4. **Long-Term / UserGraph Pyramid** (`nexichat/storage_engine/user_graph.py`, `nexichat/brain/memory/pyramid.py`): Compressed episodic summaries and user-approved preferences, fully clearable via `/forget_memory` or `/clear_history`.
