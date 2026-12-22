# Testing & Verification Guide

## 1. Syntax & Bytecode Check
```bash
python3 -m compileall -q nexichat tests config.py
```

## 2. Targeted Intelligence Suite (`tests/test_master_intelligence_suite.py`)
Covers:
- All 8 personality presets
- 5-level relationship progression & anti-spam guard
- Topic comfort opt-out independence for `best_friend`
- Confidence-scored emotion (`"Haan theek hai."` -> `uncertain`) & temporal decay
- 14-day cross-date retrieval (Scenarios A–E), daily `source_msg_ids`, anti-hallucination clarification, and adaptive length (`very_short`..`long`)
- Unified `ProviderManager`, Ollama unavailable handling, SQLite `cold_sync_outbox`, prompt-injection sanitization, and privacy commands

Run with:
```bash
TESTING=1 python3 -m unittest tests/test_master_intelligence_suite.py tests/test_v3_v7_intelligence_suite.py -v
```

## 3. V3-V7 Pragmatics, Social & Benchmark Suite (`tests/test_v3_v7_intelligence_suite.py`)
Covers feature flags, preference conflict resolution, subtext & unfinished cues, multi-topic coverage, group speaker attribution, ephemeral memory expiration, derived memory invalidation, candidate ranking, delivery confirmation accuracy, concurrent isolation, and latency/completeness/RSS benchmarks.

## 4. Full Test Suite
```bash
TESTING=1 python3 -m unittest discover -s tests -p "test_*.py" -q
```
