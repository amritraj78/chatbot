# Telegram Bot & Userbot Integration

- **Framework**: Pyrogram (`nexichat/modules/` for main bot, `nexichat/mplugin/` for bot & userbot clones).
- **Commands**: 200 main-bot commands, 207 clone/userbot commands, including user memory controls (`/memory_status`, `/forget_memory`, `/clear_history`, `/ai_info`).
- **Response Splitting**: `nexichat/ai/reply_chunker.py` (`chunk_natural_reply`) keeps simple replies as 1 message and splits long structured replies into 1–3 natural chunks without repeating greetings.
- **Userbot Shield**: `nexichat/healing/userbot_shield.py` enforces per-user fair-share pacing, flood-wait protection, and session warmup tracking.
