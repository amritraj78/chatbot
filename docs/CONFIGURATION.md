# Configuration Reference

All variables are read via `config.py` and engine modules with safe defaults.

| Variable | Default | Purpose |
| :--- | :--- | :--- |
| `BOT_TOKEN` | Required | Main Telegram bot token from `@BotFather` |
| `OWNER_ID` | Required | Numeric Telegram user ID of the bot owner |
| `API_ID` / `API_HASH` | Built-in / Recommended | Telegram API credentials for Kurigram / userbot sessions |
| `MONGO_URL` / `MONGO_URLS` | Optional | Primary/multi-cluster MongoDB Atlas connection string(s) |
| `DATABASE_GROUP` | `-1004415957871` | Telegram backup group ID for Cloud DB |
| `DATABASE_CHANNEL` | `Yaarwinprofits` | Telegram backup channel username |
| `ANSHIKA_PERSONALITY_PROFILE` | `friendly` | Preset: `friendly`, `cheerful`, `calm`, `introverted`, `confident`, `playful`, `thoughtful`, `reserved` |
| `SHORT_TERM_MEMORY_WINDOW` | `30` | Bounded short-term turn count per conversation (minimum `10`) |
| `APP_TIMEZONE` | `Asia/Kolkata` | Timezone used for `day_key` daily summaries and greetings |
| `OWNER_MANUAL_PAUSE_SECONDS` | `180` | Auto-pause seconds after Owner manually replies in userbot DM |
| `GROQ_API_KEY` / `GROQ_MODEL` | `llama-3.3-70b-versatile` | Groq inference credentials and model |
| `GEMINI_API_KEY` | Optional | Google Gemini API key(s) |
| `OPENAI_API_KEY` / `OPENAI_MODEL` | `gpt-4o-mini` | Optional OpenAI API credentials & model |
| `NVIDIA_API_KEY` | Optional | NVIDIA NIM fallback key |
| `OLLAMA_BASE_URL` / `OLLAMA_MODEL` | `""` / `qwen2.5:1.5b` | Optional external HTTP Ollama server & model |
| `PORT` | `8000` | HTTP health check (`/health`) and WebApp port |
