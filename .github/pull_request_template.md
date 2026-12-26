## Summary
- Describe what changed and why.
- Link related issue(s) or audit ID(s).

## Pre-Merge Checklist
- [ ] `python3 scripts/safe_check.py` passes cleanly (bash syntax, compileall, pinned `ruff`, `secret_scan.py`, `docs_check.py`, and full unittest suite).
- [ ] Behavioural tests added/updated for the live caller path (both `nexichat/modules/` and `nexichat/mplugin/` where applicable).
- [ ] No real tokens, session strings, Mongo URIs, `.env`, or runtime `.db`/`.sqlite` files included in the diff.
- [ ] Documentation updated if env vars, commands, or paths changed.
