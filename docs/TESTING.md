# Testing & Pre-Deploy Verification Guide (Pass 110)

## 1. One-Command Pre-Deploy Gate (`scripts/safe_check.py`)

Run the canonical pre-deploy check from any working directory:

```bash
python3 scripts/safe_check.py
```

`scripts/safe_check.py` builds an allowlist-isolated environment (scrubbing all parent AI, Mongo, Telegram, and Instagram credentials) and injects the exact CI dummy variables from `.github/workflows/tests.yml`:

- `TESTING=1` and `NEXICHAT_NO_DOTENV=1`
- `BOT_TOKEN=123456:test_placeholder_bot_token_for_ci_only`
- `OWNER_ID=100000001`
- `API_ID=1234567`
- `API_HASH=0123456789abcdef0123456789abcdef`
- `CLONE_SECRET_KEY=ci_test_clone_secret_key_only_not_for_production`
- `TG_DB_HMAC_KEY=ci_test_tg_db_hmac_key_only_not_for_production`

It runs:
1. Per-file shell syntax check (`bash -n start` and `bash -n scripts/manage.sh`)
2. Bytecode compile check (`python3 -m compileall -q nexichat tests config.py scripts`)
3. Canonical Ruff lint (`ruff check nexichat tests config.py scripts` using `pyproject.toml`, plus S110 on `web`/`clones`) — fails loudly if `ruff` is missing
4. Repository secret scan (`python3 scripts/secret_scan.py .`)
5. Full `unittest` suite (`python3 -m unittest discover -s tests -t . -p "test_*.py"`)

## 2. Running Both CI and Bare Test Environments Manually

**CI Dummy Environment (production-shaped):**
```bash
env -i PATH="$PATH" HOME="$HOME" \
  TESTING=1 \
  BOT_TOKEN="123456:test_placeholder_bot_token_for_ci_only" \
  OWNER_ID="100000001" \
  API_ID="1234567" \
  API_HASH="0123456789abcdef0123456789abcdef" \
  CLONE_SECRET_KEY="ci_test_clone_secret_key_only_not_for_production" \
  TG_DB_HMAC_KEY="ci_test_tg_db_hmac_key_only_not_for_production" \
  python3 -m unittest discover -s tests -t . -p "test_*.py" -v
```

**Bare Environment (`TESTING=1` only, zero keys):**
```bash
env -i PATH="$PATH" HOME="$HOME" TESTING=1 \
  python3 -m unittest discover -s tests -t . -p "test_*.py"
```

## 3. Canonical Lint & Secret Scan

All lint rules are defined in a single source of truth in `pyproject.toml` (pinned to `ruff==0.17.8` in CI):

```bash
ruff check nexichat tests config.py scripts
ruff check --select S110 nexichat/web nexichat/clones nexichat/modules/clones nexichat/mplugin/clones
python3 scripts/secret_scan.py .
```

## 4. CWD-Independent & Single-File Verification

Every file under `tests/test_*.py` bootstraps `tests.mock_helper` and anchors repo paths to `__file__`, so tests can be run individually or from outside the repo root:

```bash
cd /tmp && TESTING=1 python3 -m unittest discover -s /path/to/repo/tests -t /path/to/repo -p "test_*.py"
```
