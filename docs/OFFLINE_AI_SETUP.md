# Offline AI & Database Fallback Setup

## 1. Grounded Offline Fallback (`nexichat/ai/offline_fallback.py`)
When `database` mode is active or all external AI APIs are unreachable/rate-limited:
- `generate_grounded_offline_reply(...)` builds a full `DecisionState` via `nexichat/ai/decision_engine.py`.
- Enforces topic opt-out and conversation-ending boundaries (`evaluate_boundaries`).
- Uses `retrieve_14day_context(...)` to verify recalled facts against SQLite `cold_timeline`, `cold_digests`, and `cold_semantic_memories`.
- If a user references prior context (`"Wahi problem phir se ho gayi."`) with no matching history, responds with an honest clarification question instead of fabricating memory.
- Short ambiguous inputs (`"Haan theek hai."`) stay brief and neutral instead of injecting fake emotional reassurance.

## 2. Optional External HTTP Ollama (`nexichat/ai/ollama_provider.py`)
On machines/VPS with Ollama running separately, configure:
```env
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen2.5:1.5b
```
On 512MB RAM Koyeb containers, leave `OLLAMA_BASE_URL` unset so `local_model_manager.py` skips downloading weights and falls back cleanly.
