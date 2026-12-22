# Database Schema & Additive Migrations

The local SQLite Cold Store (`nexichat/database/cold_schema_ddl.py` & `nexichat/database/cold_store.py`) uses `WAL` mode, bounded connections protected by `_lock`, and idempotent `CREATE TABLE IF NOT EXISTS` + `CREATE INDEX IF NOT EXISTS` migrations alongside Telegram Cloud DB and MongoDB Atlas.

## Core & Intelligence Tables
1. `cold_timeline`: 14-day DM & Group message log (`id`, `scope`, `user_id`, `chat_id`, `bot_id`, `role`, `sender_name`, `chat_title`, `text`, `norm_text`, `ts`, `day_key`) indexed by `(scope, user_id, bot_id, ts)` and FTS5 triggers.
2. `cold_digests`: Rolling per-day summaries with `day_key`, `highlights`, and `keywords`.
3. `cold_rolling_archive`: Long-term compressed daily archives beyond the 14-day active timeline.
4. `cold_semantic_memories`: Compact 128-dim pure-Python semantic vectors per user.
5. `cold_relationship_profiles`: 5-level relationship intelligence (`unknown` .. `best_friend`), quality score, consistency days JSON, and explicit user preference.
6. `cold_comfort_boundaries`: Per-topic comfort state (`comfortable`, `neutral`, `sensitive`, `avoided`), `opt_out`, `strikes`, and reason — kept strictly independent of relationship level.
7. `cold_emotional_context`: Latest confidence-scored emotion (`detected_emotion`, `confidence`, `evidence_type`, `conversation_context`, `recommended_tone`, `updated_ts`) for temporal decay.
8. `cold_personality_prefs`: Active character personality configuration (`scope_key`, `profile_name`, `custom_json`).
9. `cold_sync_outbox`: Transactional retry outbox (`id`, `collection_name`, `entity_key`, `payload_json`, `idempotency_key` UNIQUE, `synced`, `attempts`, `created_ts`, `synced_ts`) ensuring remote sync resilience without losing local writes.

## Full Per-User Wipe
`clear_user_cold_timeline(user_id, ...)` atomically cleans `cold_timeline`, `cold_digests`, `cold_semantic_memories`, `cold_relationship_profiles`, `cold_comfort_boundaries`, and `cold_emotional_context` for that user.
