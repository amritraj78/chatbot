# NexiCore v4.0 — Micro-Modular Architecture Map

This project uses a **fault-isolated, micro-modular folder structure** where **every single module** in `nexichat/brain/` and `nexichat/storage_engine/` is strictly small (`<= 270` lines) and single-purpose, so you can edit one tiny feature without risking the rest of the bot.

## Folder Structure

```text
nexichat/
├── brain/                         # Intelligent brain micro-kernel (plug-and-play)
│   ├── contracts.py               # Stage input/output contracts (BrainTurnInput/Output)
│   ├── pipeline.py                # Fault-isolated orchestrator (auto-quarantines buggy stages)
│   ├── registry.py                # Default 6-stage pipeline wiring
│   ├── compression.py             # Smart Zlib+B64 cold compression & MongoDB TTL specs
│   ├── embeddings.py              # Zero-dep Hinglish subword vectors & cosine similarity
│   ├── routine.py                 # IST time-of-day buckets & daily routine extractor
│   ├── config/
│   │   ├── env_tuning.py          # Safe clamped Koyeb Env-Var readers
│   │   └── patterns.py            # Privacy, mood, family, cooldown & curiosity patterns
│   └── memory/
│       ├── pyramid.py             # 3-Level Pyramid Memory (noise filter, episodes, profile)
│       └── vector_index.py        # Self-learning offline Q&A vector index + privacy guard
│
├── storage_engine/                # Distributed free storage engine (micro-modules)
│   ├── shard_router.py            # Live multi-cluster MongoDB router (user_id % N)
│   ├── telegram_codec.py          # 16-bucket auto-compacting multi-part Telegram DB codec
│   ├── graph_models.py            # UserGraphRecord schema & trust-stage calculator
│   ├── graph_signals.py           # Zero-API mood, family, routine, tone & pyramid extractor
│   ├── graph_cooldowns.py         # Routine topic cooldown lock ("khana khaya?" anti-repeat)
│   ├── graph_recall.py            # Offline pyramid recall, trusted follow-ups & context briefs
│   ├── graph_snapshots.py         # 16-bucket & compact snapshot export/import helpers
│   └── user_graph.py              # Slim UserGraph store & 12s async write-behind flusher
│
├── database/
│   └── nextgen_storage.py         # Tiny backward-compatible facade re-exporting above modules
│
scripts/
└── safe_check.py                  # One-command pre-deploy safety check
.github/workflows/
└── ci_guard.yml                   # Auto-runs Ruff + full unittest suite on every GitHub push
```

## Quick Edit Guide

| What you want to change | Open ONLY this tiny file |
| :--- | :--- |
| Meal/chai/sleep cooldowns or mood/family words | `nexichat/brain/config/patterns.py` |
| Change timings without editing code | Koyeb Env Vars (`NEXI_MEAL_COOLDOWN_HOURS`, `NEXI_FLUSH_INTERVAL_SECONDS`, `NEXI_SHARD_POOL_SIZE`, `NEXI_DISABLE_STAGES`) |
| Daily routine detection (school/gym/office) | `nexichat/brain/routine.py` |
| Episode summary / Master Profile builder | `nexichat/brain/memory/pyramid.py` |
| Offline self-learning Q&A recall | `nexichat/brain/memory/vector_index.py` |
| User profile fields & trust levels | `nexichat/storage_engine/graph_models.py` |
| Real-time mood/city/meal/tone extraction | `nexichat/storage_engine/graph_signals.py` |
| Routine anti-repeat cooldown logic | `nexichat/storage_engine/graph_cooldowns.py` |
| Offline recall & trusted follow-up questions | `nexichat/storage_engine/graph_recall.py` |
| MongoDB multi-cluster sharding (`user_id % N`) | `nexichat/storage_engine/shard_router.py` |
| Telegram 16-bucket backup compression/splitting | `nexichat/storage_engine/telegram_codec.py` |

## Safety Check Before Deploying

```bash
python3 scripts/safe_check.py
```
