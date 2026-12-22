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
| `ANSHIKA_STRICT_AI_TRANSPARENCY` | `0` | Optional strict AI identity mode (`0` keeps natural realistic girl persona; `1` discloses fictional AI) |
| `ANSHIKA_ALLOW_TYPO_QUIRKS` | `1` | Enable natural casual texting quirks & rare self-edited typos |
| `ANSHIKA_ALLOW_BUBBLE_SPLIT` | `1` | Split `\|\|` responses into multi-bubble DM messages (`0` joins coherently) |
| `ANSHIKA_PRAGMATICS_ENABLED` | `1` | Enable subtext, unfinished-thought, and listening-vs-advice selection |
| `ANSHIKA_MULTI_TOPIC_COVERAGE` | `1` | Extract multi-clause question coverage checklists |
| `ANSHIKA_CURIOSITY_BUDGET` | `1` | Limit consecutive follow-up questions across rapid turns |
| `ANSHIKA_PHRASE_AGING` | `1` | Prevent repeated signature openers across consecutive replies |
| `ANSHIKA_STYLE_DRIFT_GUARD` | `1` | Strip cross-provider AI prefaces & emotional overstatements |
| `ANSHIKA_COMPLETENESS_VALIDATION` | `1` | Validate replies pre-send against schema leaks & boundaries |
