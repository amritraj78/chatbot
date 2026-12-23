# Offline AI & Fallback Setup

When internet or cloud APIs are unavailable, NexiChat seamlessly switches to its offline stack:
1. **Local Ollama** (`nexichat/ai/ollama_provider.py`, `nexichat/ai/local_model_manager.py`):
   - Set `OLLAMA_BASE_URL` (e.g. `http://127.0.0.1:11434`) and `OLLAMA_MODEL` (default `qwen2.5:1.5b`).
   - Never auto-downloads weights on 512 MB Koyeb containers.
2. **History-Grounded Offline Engine** (`nexichat/ai/offline_fallback.py`, `nexichat/ai/offline_evolution.py`, `nexichat/brain/memory/vector_index.py`):
   - Recalls verified 14-day history, respects comfort/boundary guards, adapts reply length, and avoids hallucinating unverified memories.
