# Security & Privacy Architecture

- **Zero Hardcoded Secrets**: All API keys, bot tokens, and MongoDB URIs are loaded exclusively from environment variables; logs pass through `redact_secrets()`.
- **Admin API Hardening**: `/api/admin/*` endpoints require HMAC signature verification and rate limiting.
- **Container Hardening**: `Dockerfile` runs as non-root `appuser` (`uid 10001`) on `python:3.12-slim`.
- **User Privacy & Controls**: Strict per-user memory isolation, prompt-injection sanitization (`sanitize_prompt_injection_text()`), comfort/boundary guards (`comfort_engine.py`, `boundary_manager.py`), and instant user deletion via `/forget_memory` and `/clear_history`.
