# Automated Testing & Verification

Run the full syntax + unit + integration + security + batching test suite:
```bash
python3 scripts/safe_check.py
```
Run strict 28-rule static analysis:
```bash
ruff check nexichat --select F821,F811,F822,F823,E722,B006,B008,B015,B018,B023,B033,E711,E713,E714,F601,F602,F622,F631,F632,F633,F634,F701,F702,F704,F706,F707,F841,F901
```
Key test suites in `tests/`:
- `test_message_batching_and_master.py`: Consecutive bursts, mid-generation regeneration, duplicate updates, multi-user isolation, SQLite crash recovery, semantic chunking, config validation.
- `test_deep_audit_fixes.py`: 189+ regression tests covering userbot, clones, DB codecs, offline fallback, brain engine, and security.
- `test_master_intelligence_suite.py` & `test_v3_v7_intelligence_suite.py`: Personality, relationship levels, emotion detection, comfort boundaries, and 14-day memory.
