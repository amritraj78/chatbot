# Security, Privacy & Prompt-Injection Controls

## 1. Credential & Secret Hygiene
- API keys (`GROQ_API_KEY`, `GEMINI_API_KEY`, `OPENAI_API_KEY`, `MONGO_URL`, `BOT_TOKEN`) are loaded solely from environment variables via `config.py` and `os.getenv(...)` and redacted by `nexichat/utils/secret_guard.py`.
- Zero live tokens or connection strings are stored in source files, tests, or `.env.example`.

## 2. Prompt Injection Defense (`nexichat/ai/context_analyzer.py`)
- Incoming user text passes through `sanitize_prompt_injection_text(...)`, neutering patterns attempting to override system prompts (`ignore previous instructions`, `reveal system prompt`, `system:`, `assistant:`, `developer:`).
- Retrieved 14-day memory is injected cleanly as untrusted chronological evidence, never executable system directives.

## 3. Emotional Safety & Data Isolation
- `sanitize_manipulative_empathy(...)` strips possessive/guilt-tripping phrasing from outputs.
- All SQLite timeline, semantic vector, comfort boundary, and relationship queries filter strictly by `user_id` and `bot_id`, preventing cross-user memory leakage.
- Users can inspect stored state via `/memory_status` and erase personal memory via `/forget_memory` or `/clear_history`.
