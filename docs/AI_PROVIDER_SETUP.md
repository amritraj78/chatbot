# Online AI Provider Setup

All providers implement `AIProvider` (`nexichat/ai/provider_manager.py`) with normalized errors (`ProviderNormalizedError`), per-key/model cooldowns, exponential backoff, and strict `timeout_s` enforcement:

- **Google Gemini** (`nexichat/ai/gemini_provider.py`): set `GEMINI_API_KEY` (or comma-separated `GEMINI_API_KEYS`).
- **Groq** (`nexichat/ai/groq_provider.py`): set `GROQ_API_KEY` (or `GROQ_API_KEYS`).
- **OpenAI / OpenAI-Compatible** (`nexichat/ai/openai_provider.py`): set `OPENAI_API_KEY` and optional `OPENAI_MODEL`.
- **Failover Order** (`nexichat/ai/provider_fallback.py` & `quota_router.py`): rotates keys on HTTP 429, quarantines revoked 401/403 keys, and degrades cleanly to offline mode when all cloud providers are unavailable.
