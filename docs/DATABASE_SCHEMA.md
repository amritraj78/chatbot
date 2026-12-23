# Database & Storage Schema

## Storage Tiers
1. **MongoDB Atlas (Sharded via `nexichat/storage_engine/shard_router.py`)**:
   - `user_graph`, `user_memory_profiles`, `dm_history` (TTL-indexed), `user_vivid_memory`, `tg_archive`, `instance_leases` (rolling-deploy leader lease).
   - Lazy pool (`maxPoolSize=2` default) with circuit-breaker failover across clusters.
2. **SQLite Cold Store (`nexichat/database/cold_store.py`)**:
   - WAL mode, FTS5 full-text indexes (`cold_timeline_fts`, `cold_replies_fts`, `cold_qa_fts`), `userbot_contact_memory`, `tg_retry_queue`, `quarantine_replies`.
3. **Pending Batch Store (`nexichat/database/pending_message_store.py`)**:
   - `pending_message_batches` (`UNIQUE(conv_key, message_id)`) for crash-safe DM burst recovery.
   - `processed_message_ids` (7-day bounded retention) for idempotent duplicate Telegram update filtering.
4. **Telegram Cloud Backup (`nexichat/storage_engine/telegram_codec.py`)**:
   - 16 bucketed `#NEXTGEN_BRAIN_B<0..15>` compressed Base64 snapshots with strict per-bucket reassembly and checksums.
