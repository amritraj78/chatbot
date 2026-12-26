# Security Policy

## Reporting a Vulnerability
Please **do not** open a public GitHub issue for security vulnerabilities, exposed credentials, or auth/ACL bypasses.

Report security issues privately via GitHub Security Advisories (**Security -> Advisories -> Report a vulnerability**) on this repository. Include:
- Affected component/file and reproduction steps.
- Impact assessment (e.g., auth bypass, secret leak, SSRF, DoS).
- Any relevant **redacted** logs (never include live tokens, session strings, or database URIs).

## Exposed Secret / Credential Rotation
If a `BOT_TOKEN`, `SESSION_STRING`, `MONGO_URL`, `CLONE_SECRET_KEY`, `TG_DB_HMAC_KEY`, or LLM API key is ever committed or pasted into logs:
1. Revoke and rotate the credential immediately at the provider (`@BotFather`, MongoDB Atlas, Telegram Sessions, Groq/Gemini/NVIDIA console).
2. Rotate `CLONE_SECRET_KEY` / `TG_DB_HMAC_KEY` using `*_LEGACY` dual-key migration variables if decrypting existing vault payloads.
3. Run `python3 scripts/secret_scan.py` locally to verify zero residual secrets in the working tree.

For detailed architecture and hardening notes, see `docs/SECURITY.md`.
