# Configuration, First-Deploy & Migration Guide (Pass 111)

## 1. Environment Variables Reference

All templates (`.env.example`, `sample.env`, `app.json`) use unique keys with clearly fake placeholders. Never deploy template placeholder values as-is.

| Variable | Required | Default | Format / Notes | Fake Example |
|---|---|---|---|---|
| `API_ID` | Yes | `0` | Integer from my.telegram.org | `1234567` |
| `API_HASH` | Yes | `""` | 32-char hex string from my.telegram.org | `0123456789abcdef0123456789abcdef` |
| `BOT_TOKEN` | Yes | `None` | BotFather token `<id>:<secret>` | `123456:EXAMPLE_FAKE_TOKEN_REPLACE_ME` |
| `OWNER_ID` | Yes | `0` | Numeric Telegram user ID of bot owner | `100000001` |
| `CLONE_SECRET_KEY` | Yes (prod) | `""` | ≥32 chars, high-entropy, **different from `TG_DB_HMAC_KEY`** | `replace_with_32plus_char_random_clone_key_1` |
| `TG_DB_HMAC_KEY` | Yes (prod) | `""` | ≥32 chars, high-entropy, **different from `CLONE_SECRET_KEY`** | `replace_with_32plus_char_random_hmac_key_2` |
| `CLONE_SECRET_KEY_LEGACY` | Migration only | `""` | Previous `CLONE_SECRET_KEY` during rotation; remove after all clones re-encrypt | `old_32plus_char_clone_key_during_rotation` |
| `TG_DB_HMAC_KEY_LEGACY` | Migration only | `""` | Previous `TG_DB_HMAC_KEY` during rotation; remove after `#MASTER_INDEX` & snapshot re-sign | `old_32plus_char_hmac_key_during_rotation` |
| `MONGO_URL` | Recommended | `None` | Primary MongoDB URI (or comma-separated legacy list) | `mongodb+srv://user:pass@cluster0.example.net/Anonymous` |
| `MONGO_URLS` | Optional | `""` | Comma-separated additional shard URIs | `mongodb+srv://u:p@c1.example.net/db,mongodb+srv://u:p@c2.example.net/db` |
| `MONGO_URL_1` .. `MONGO_URL_15` | Optional | `""` | Numbered shard URIs (1-based) | `mongodb+srv://user:pass@shard1.example.net/Anonymous` |
| `MONGO_PRIMARY_INDEX` | Optional | `1` | 1-based primary shard index | `1` |
| `MONGO_AUTO_SWITCH_PRIMARY` | Optional | `0` (off) | Set `1` only to allow automatic failover off a pinned primary | `0` |
| `DATABASE_CHANNEL` | Recommended | `""` | Numeric `-100...` ID or public `@username` (rejects invite links `+...`, `joinchat/...`, `t.me/c/...`) | `-1001234567890` |
| `DATABASE_GROUP` | Optional | `""` | Numeric `-100...` ID or public `@username` | `-1001234567891` |
| `DATABASE_CHAT` | Optional | `""` | Fallback Telegram DB chat target | `-1001234567890` |
| `PORT` | Optional | `8000` | HTTP health/keepalive & WebApp port | `8000` |
| `TESTING` | **UNSET in prod** | unset | **Must be unset in production** (never `0` or `false`; strict parser treats only `1/true/yes/on` as True) | *(leave unset)* |
| `PING_URL` / `KOYEB_PUBLIC_URL` | Optional | `""` | Public HTTPS URL for self-keepalive; platform health check path is `/livez` | `https://example-app.koyeb.app` |
| `COLD_STORE_PATH` | Optional | `cache/cold_memory.sqlite` | SQLite cold store path (ephemeral unless mounted on a persistent volume) | `/data/cold_memory.sqlite` |
| `GROQ_API_KEYS` / `GROQ_API_KEY` | Optional | `""` | Comma-separated Groq keys (`GROQ_API_KEYS_EXTRA` also supported) | `replace_with_groq_key` |
| `GEMINI_API_KEYS` / `GEMINI_API_KEY` | Optional | `""` | Comma-separated Gemini keys (`GEMINI_API_KEYS_EXTRA` also supported) | `replace_with_gemini_key` |
| `NVIDIA_API_KEYS` / `NVIDIA_API_KEY` | Optional | `""` | Comma-separated NVIDIA NIM keys (rotated on 429) | `replace_with_nvidia_key` |
| `OPENROUTER_API_KEYS` / `OPENROUTER_API_KEY` | Optional | `""` | Comma-separated OpenRouter keys | `replace_with_openrouter_key` |
| `MISTRAL_API_KEYS` / `MISTRAL_API_KEY` | Optional | `""` | Comma-separated Mistral keys | `replace_with_mistral_key` |
| `CEREBRAS_API_KEYS` / `CEREBRAS_API_KEY` | Optional | `""` | Comma-separated Cerebras keys | `replace_with_cerebras_key` |
| `CF_ACCOUNT_ID` / `CF_WORKERS_AI_TOKEN` | Optional | `""` | Cloudflare Workers AI single or multi-account (`CLOUDFLARE_AI_ACCOUNTS`) | `replace_with_cf_token` |

## 2. Key Rules (Mandatory)

- `CLONE_SECRET_KEY` and `TG_DB_HMAC_KEY` MUST each be **≥32 characters**, high-entropy, and **strictly different from each other**.
- Set both keys **once** before first deploy and never change them casually. Changing `CLONE_SECRET_KEY` without `CLONE_SECRET_KEY_LEGACY` breaks decryption of existing stored clone tokens/sessions.
- Never deploy placeholder values from `.env.example`, `sample.env`, or `app.json`.

## 3. First-Deploy Procedure (Fresh Empty Mongo + Telegram DB)

1. Create a private Telegram channel for `DATABASE_CHANNEL`, add the main bot as administrator with post/edit/pin permissions, and set `DATABASE_CHANNEL=-100...`.
2. Generate two distinct ≥32-char random keys (`python3 -c "import secrets; print(secrets.token_urlsafe(36))"`) for `CLONE_SECRET_KEY` and `TG_DB_HMAC_KEY`.
3. Leave `TESTING` **completely unset**. Configure health check path `/livez` on port `PORT` (default `8000`).
4. Start the container. Startup logs from `nexichat/__main__.py` and `nexichat/__init__.py` report:
   - `No MONGO_URL provided. Running with In-Memory database.` (when `MONGO_URL` is unset) or MongoDB connection status
   - `nexichat` bot startup banner and loaded modules
5. Restart once and verify your pinned `#MASTER_INDEX` in `DATABASE_CHANNEL` is reused without creating a duplicate.

## 4. Upgrading / Migrating from Pass 108

1. Keep existing `CLONE_SECRET_KEY`, `TG_DB_HMAC_KEY`, and **exact shard URI order** (`MONGO_URL`, `MONGO_URL_1..15`). Reordering shard URIs triggers a consistent-hash migration warning and remaps user→shard routing.
2. If rotating keys: set the new key in `CLONE_SECRET_KEY` / `TG_DB_HMAC_KEY` and place the previous value in `CLONE_SECRET_KEY_LEGACY` / `TG_DB_HMAC_KEY_LEGACY`.
   - Encrypted snapshots and clone secrets automatically decrypt via `*_LEGACY` and re-sign/re-encrypt under the new key.
   - Keep `*_LEGACY` set for at least 24 hours (until one full snapshot + clone restart cycle completes), then remove `*_LEGACY`.
3. Legacy unsigned `#MASTER_INDEX` messages from a trusted sender are accepted once and automatically re-signed under `TG_DB_HMAC_KEY`.

## 5. Data-Preservation Guarantees

- **Survives redeploy:** MongoDB (`MONGO_URL*`) and Telegram Cloud DB (`DATABASE_CHANNEL` / `DATABASE_GROUP` pinned `#MASTER_INDEX`, snapshots, shards, user transcripts).
- **Ephemeral unless mounted on a persistent volume:** `cache/` media temp files and local SQLite cold store (`COLD_STORE_PATH`, default `cache/cold_memory.sqlite`). Override via `COLD_STORE_PATH` to point at a persistent volume mount.

## 6. Rollback to Pass 108

- Keep the exact same `CLONE_SECRET_KEY`, `TG_DB_HMAC_KEY`, and Mongo shard URI order.
- Note that newly signed `#MASTER_INDEX` messages and `NXE2` encrypted snapshots require `TG_DB_HMAC_KEY` to remain set on rollback; Pass 108 had a tuple-unpack bug when decrypting `NXE2` snapshots under `TG_DB_HMAC_KEY`, so rolling back to Pass 108 while `TG_DB_HMAC_KEY` is set will fail to restore encrypted snapshots until Pass 111 is restored.

## 7. Secret Rotation Note

Any credential that ever appeared in code, templates, logs, or an earlier archive MUST be rotated at the upstream provider (Telegram BotFather, MongoDB Atlas, Groq, Gemini, NVIDIA, OpenRouter, Cloudflare, Instagram) rather than merely deleted from files.
