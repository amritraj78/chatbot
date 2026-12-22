# AI Provider Setup

## Architecture
- Production reply cascade in `nexichat/ai/engine.py` uses multi-key quota-aware rotation (`nexichat/healing/api_shield.py`).
- Unified pluggable `AIProvider` contract in `nexichat/ai/provider_manager.py` provides:
  - `OpenAIProvider` (`nexichat/ai/openai_provider.py`, uses `OPENAI_API_KEY`, default `OPENAI_MODEL=gpt-4o-mini`)
  - `GeminiProvider` (`nexichat/ai/gemini_provider.py`, uses `GEMINI_API_KEY`)
  - `GroqProvider` (`nexichat/ai/groq_provider.py`, uses `GROQ_API_KEY`, default `GROQ_MODEL=llama-3.3-70b-versatile`)
  - `OllamaProvider` (`nexichat/ai/ollama_provider.py`, uses `OLLAMA_BASE_URL`, default `OLLAMA_MODEL=qwen2.5:1.5b`)
- `ProviderManager` enforces normalized errors (`ProviderNormalizedError`), bounded retries, exponential backoff, and circuit-breaker cooldowns (opening after 3 failures).
