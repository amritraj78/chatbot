# 14-Day Memory, Relationship & Personality System

## 1. 4-Layer Memory (`nexichat/ai/memory_manager.py`)
- **Layer 1 (Short-Term)**: Bounded recent turn window (`SHORT_TERM_MEMORY_WINDOW`, default `30`, minimum `10`) with duplicate turn filtering (`conversation_history.py`).
- **Layer 2 (Daily Summaries)**: `daily_summarizer.py` summarizes `day_key` conversations in `APP_TIMEZONE` (`Asia/Kolkata`) while recording `source_msg_ids`.
- **Layer 3 (14-Day Cross-Date Retrieval)**: `history_retrieval.py` combines FTS5 flashbacks, chronological raw turns (`query_timeline_turns_with_ids`), daily digests, and semantic vectors.
- **Layer 4 (Long-Term & Rolling Archive)**: `cold_rolling_archive` and `cold_lifetime_summaries` store compressed history beyond 14 days.

## 2. Personality, Relationship & Comfort (`nexichat/ai/`)
- **Personality Engine**: 8 consistent presets (`friendly`, `cheerful`, `calm`, `introverted`, `confident`, `playful`, `thoughtful`, `reserved`) via `ANSHIKA_PERSONALITY_PROFILE`.
- **Relationship Engine**: 5 tiers (`unknown` -> `acquaintance` -> `friend` -> `close_friend` -> `best_friend`) guarded against spam promotion (requires multi-day meaningful engagement).
- **Comfort & Boundary Engine**: Per-topic states (`comfortable`, `neutral`, `sensitive`, `avoided`) and `opt_out` flags work independently from relationship level.
- **Emotional Intelligence**: Confidence scoring + 12h+ temporal decay prevent old sad states from poisoning current upbeat chats.
