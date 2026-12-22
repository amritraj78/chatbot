# Telegram Bot, Clone & Userbot Integration

## Command Handlers (`nexichat/modules/chat/chatbot.py` & `nexichat/mplugin/chat/chatbot.py`)
Both the main bot and cloned bots/userbots register:
- `/memory_status`: Reports stored 14-day timeline turns, digests, semantic facts, current relationship tier, and opted-out topics for the requesting user.
- `/forget` | `/forget_memory` | `/clear_history`: Clears that user's local 14-day timeline, digests, semantic memories, relationship profile, comfort boundaries, and emotional context (plus MongoDB vivid history when connected).
- `/ai_info`: Discloses that Anshika is an AI character, active personality preset, current memory summary count, and privacy delete command.
- `/resume`: Clears owner manual-reply pause in userbot DMs (`OWNER_MANUAL_PAUSE_SECONDS`).

## Userbot Safety Rules
- Userbots (`idclone`) never attach inline keyboards (`reply_markup=None`).
- All per-user DB reads/writes are isolated by `(scope, user_id, bot_id)`.
- Non-blocking `asyncio.to_thread(...)` wraps SQLite decision/offline queries inside async handlers.
