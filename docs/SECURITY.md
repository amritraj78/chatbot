# Security & Privacy Architecture

- **Zero Hardcoded Secrets**: All API keys, bot tokens, and MongoDB URIs are loaded exclusively from environment variables; logs pass through `redact_secrets()`.
- **Admin API Hardening**: `/api/admin/*` endpoints require HMAC signature verification and rate limiting.
- **Container Hardening**: `Dockerfile` runs as non-root `appuser` (`uid 10001`) on `python:3.12-slim`.
- **User Privacy & Controls**: Strict per-user memory isolation, prompt-injection sanitization (`sanitize_prompt_injection_text()`), comfort/boundary guards (`comfort_engine.py`, `boundary_manager.py`), and instant user deletion via `/forget_memory` and `/clear_history`.


## Credential Rotation (Git History)
Earlier commits in public git history previously contained hardcoded Telegram API credentials (`API_ID` / `API_HASH`) and personal IDs. Even though all hardcoded secrets have been removed from the current codebase, **you must manually rotate/recreate** any previously committed Telegram app credentials at `https://my.telegram.org`, regenerate any exposed `BOT_TOKEN` via `@BotFather`, rotate MongoDB passwords, and set fresh 32+ character random values for `CLONE_SECRET_KEY` and `TG_DB_HMAC_KEY` in Koyeb/Render environment variables.
