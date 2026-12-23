# Centralized Configuration Guide

Configuration is centralized and validated at startup via `nexichat/ai/master_config.py` (`get_master_config()`, `validate_master_config()`).

| Env Variable | Default | Range / Notes |
|---|---|---|
| `APP_TIMEZONE` | `Asia/Kolkata` | Local day-key timezone for 14-day memory |
| `MEMORY_ROLLING_DAYS` | `14` | `1..90` rolling daily memory retention |
| `SHORT_TERM_MEMORY_WINDOW` | `30` | `10..200` recent turns kept in Layer 1 |
| `DEBOUNCE_SECONDS` | `2.0` | `0.0..30.0` quiet period before batch flush |
| `MAX_BATCH_WAIT_SECONDS` | `6.0` | `>= DEBOUNCE_SECONDS..60.0` max wait cap |
| `MAX_BATCH_MESSAGES` | `12` | `1..50` messages per burst before forced flush |
| `BATCH_REGENERATION_LIMIT` | `2` | `0..5` max mid-generation regenerations |
| `ALLOW_SEMANTIC_SPLITTING` | `true` | Enables 1-to-3 chunk splitting via `reply_chunker.py` |
| `MAX_RESPONSE_CHUNKS` | `3` | `1..4` max Telegram messages per reply |
| `AI_PRIMARY_PROVIDER` | `auto` | `auto`, `gemini`, `groq`, `openai`, `ollama` |
| `AI_OFFLINE_FALLBACK` | `true` | Enables local SQLite/pyramid/Ollama fallback |
