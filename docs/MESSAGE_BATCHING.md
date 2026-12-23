# Smart Telegram Message Batching Engine

Implemented in `ChatTurnCoordinator` (`nexichat/ai/chat_flow.py`) + `PendingMessageStore` (`nexichat/database/pending_message_store.py`):

- **Per-Conversation Isolation**: Separate `asyncio.Lock`, buffer, and monotonic version per `(bot_id, chat_id)` — never blocks other chats.
- **Debounce & Max Cap**: Collects consecutive DM bursts during `DEBOUNCE_SECONDS`, capped by `MAX_BATCH_WAIT_SECONDS` and `MAX_BATCH_MESSAGES` (default `12`).
- **Mid-Generation Revalidation**: Captures conversation `version` before calling `response_factory`; if new messages arrive during generation, absorbs them, marks them read, and regenerates up to `BATCH_REGENERATION_LIMIT` (default `2`) so stale replies are never sent.
- **Duplicate & Crash Safety**: Persists pending bursts to SQLite (`pending_message_batches`), updates on edits, removes on deletes, ignores duplicate Telegram `message_id` updates via `processed_message_ids`, and supports startup recovery via `recover_pending_batches()`.
