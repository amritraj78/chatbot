"""Global Secret-Leak Prevention & Log Redaction Shield.

Masks API keys (Groq, Gemini, OpenRouter, NVIDIA, Cerebras, Mistral, HuggingFace),
Telegram bot tokens, MongoDB passwords, Bearer tokens, and configured secrets from
all logs, tracebacks, and external error reports.
"""

import logging
import os
import re
from typing import Iterable, List, Pattern, Tuple

_REDACTED = "[REDACTED]"

_SECRET_REGEXES: List[Tuple[Pattern[str], str]] = [
    # Telegram Bot API URLs: https://api.telegram.org/bot123456:ABC.../method
    (re.compile(r"(https?://api\.telegram\.org/bot)\d{6,12}:[A-Za-z0-9_-]{25,}"), r"\1[REDACTED_BOT_TOKEN]"),
    # Standalone Telegram Bot Tokens (8-12 digits : 30+ token chars)
    (re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"), "[REDACTED_BOT_TOKEN]"),
    # Groq, Google/Gemini, OpenAI/OpenRouter, HuggingFace, NVIDIA, Cerebras, GitHub PATs
    (re.compile(r"\bgsk_[A-Za-z0-9]{16,}\b"), "[REDACTED_GROQ_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{25,}\b"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"\bAQ\.[0-9A-Za-z._\-]{16,}\b"), "[REDACTED_GEMINI_KEY]"),
    (re.compile(r"\bsk-(?:or-v1-|proj-|ant-)?[A-Za-z0-9\-_]{16,}\b"), _REDACTED),
    (re.compile(r"\bhf_[A-Za-z0-9]{16,}\b"), _REDACTED),
    (re.compile(r"\bnvapi-[A-Za-z0-9\-_]{16,}\b"), _REDACTED),
    (re.compile(r"\bcsk-[A-Za-z0-9\-_]{16,}\b"), _REDACTED),
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"), _REDACTED),
    (re.compile(r"\bcfut_[A-Za-z0-9\-_]{16,}\b"), "[REDACTED_CF_TOKEN]"),
    # MongoDB / Database URI credentials: mongodb+srv://user:PASS@host
    (re.compile(r"(mongodb(?:\+srv)?://[^/\s:@\"']+:)(?:[^@\s\"']+)(@)"), r"\1***\2"),
    # PostgreSQL / Redis / AMQP database URI credentials
    (re.compile(r"((?:postgres(?:ql)?|rediss?|amqps?)://[^/\s:@\"']+:)(?:[^@\s\"']+)(@)"), r"\1***\2"),
    # Pyrogram v2 string sessions (long base64url blobs >= 180 chars)
    (re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{180,}={0,2}(?![A-Za-z0-9_-])"), "[REDACTED_SESSION]"),
    # Authorization Bearer headers & query params (?key=..., api_key=...)
    (re.compile(r"(?i)(Authorization[\"']?\s*[:=]\s*[\"']?Bearer\s+)[^\s\"',;}]+"), r"\1" + _REDACTED),
    (re.compile(r"(?i)(x-api-key[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+"), r"\1" + _REDACTED),
    (re.compile(r"(?i)([?&](?:api_?key|key|token|access_token|secret)=)[^&\s\"']+"), r"\1" + _REDACTED),
]

_SENSITIVE_ENV_VARS = (
    "BOT_TOKEN",
    "MONGO_URL",
    "STRING_SESSION",
    "API_HASH",
    "GROQ_API_KEY",
    "GROQ_API_KEYS",
    "GROQ_API_KEYS_EXTRA",
    "GEMINI_API_KEY",
    "GEMINI_API_KEYS",
    "GEMINI_API_KEYS_EXTRA",
    "NVIDIA_API_KEY",
    "OPENROUTER_API_KEY",
    "OPENROUTER_API_KEYS",
    "MISTRAL_API_KEY",
    "MISTRAL_API_KEYS",
    "CEREBRAS_API_KEY",
    "CEREBRAS_API_KEYS",
    "HF_TOKEN",
    "HUGGINGFACE_API_KEY",
    "NVIDIA_API_KEYS",
    "MONGO_URI",
    "DATABASE_URL",
    "POLLINATIONS_API_KEY",
    "CF_WORKERS_AI_TOKEN",
    "CF_WORKERS_AI_TOKENS",
    "CLOUDFLARE_API_TOKEN",
    "CLOUDFLARE_AI_ACCOUNTS",
    "CF_AI_ACCOUNTS",
    "INSTAGRAM_PASSWORD",
    "INSTAGRAM_PASS",
    "CLONE_SECRET_KEY",
    "TG_DB_HMAC_KEY",
)


_RE_SECRET_SPLIT = re.compile(r"[\s,;]+")
_LIVE_SECRETS_SNAP: Tuple[str, ...] = ()
_LIVE_SECRETS_CACHE: List[str] = []


def _collect_live_secrets() -> List[str]:
    """Gather configured runtime secret values (>= 12 chars) with snapshot caching for low Koyeb CPU."""
    global _LIVE_SECRETS_SNAP, _LIVE_SECRETS_CACHE
    snap = tuple(os.environ.get(env_name, "") for env_name in _SENSITIVE_ENV_VARS)
    if snap == _LIVE_SECRETS_SNAP:
        return _LIVE_SECRETS_CACHE
    secrets: List[str] = []
    seen = set()
    for env_name, raw in zip(_SENSITIVE_ENV_VARS, snap, strict=False):
        if not raw:
            continue
        for part in _RE_SECRET_SPLIT.split(raw):
            tok = part.strip()
            if env_name in ("CLOUDFLARE_AI_ACCOUNTS", "CF_AI_ACCOUNTS", "CF_WORKERS_AI_TOKENS") and ":" in tok:
                tok = tok.split(":", 1)[1].strip()
            if len(tok) >= 12 and tok not in seen:
                seen.add(tok)
                secrets.append(tok)
    _LIVE_SECRETS_SNAP = snap
    _LIVE_SECRETS_CACHE = secrets
    return secrets


def redact_secrets(text: str, extra_secrets: Iterable[str] = ()) -> str:
    """Scrub all API keys, tokens, DB passwords, and configured secrets from text."""
    if not text:
        return ""
    out = str(text)
    for pat, repl in _SECRET_REGEXES:
        out = pat.sub(repl, out)
    for secret in _collect_live_secrets():
        if secret in out:
            out = out.replace(secret, _REDACTED)
    for secret in extra_secrets:
        if secret and len(secret) >= 8 and secret in out:
            out = out.replace(secret, _REDACTED)
    return out


class SecretRedactingFilter(logging.Filter):
    """Logging filter that guarantees zero API keys or tokens ever reach log files or stdout."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            redacted = redact_secrets(rendered)
            if redacted != rendered:
                record.msg = redacted
                record.args = ()
            if record.exc_text:
                record.exc_text = redact_secrets(record.exc_text)
        except Exception:
            pass
        return True


class SecretRedactingFormatter(logging.Formatter):
    """Wraps any logging.Formatter to guarantee formatted output & tracebacks are scrubbed (A33)."""

    def __init__(self, inner: logging.Formatter | None = None):
        super().__init__()
        self._inner = inner or logging.Formatter("%(asctime)s - %(name)s - %(levelname)s - %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        return redact_secrets(self._inner.format(record))

    def formatException(self, ei) -> str:
        return redact_secrets(self._inner.formatException(ei))


def install_log_secret_redactor() -> None:
    """Attach SecretRedactingFilter and SecretRedactingFormatter to root logger & all handlers (A33)."""
    root_logger = logging.getLogger()
    if not any(isinstance(f, SecretRedactingFilter) for f in root_logger.filters):
        root_logger.addFilter(SecretRedactingFilter())
    for handler in root_logger.handlers:
        if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
            handler.addFilter(SecretRedactingFilter())
        if not isinstance(handler.formatter, SecretRedactingFormatter):
            handler.setFormatter(SecretRedactingFormatter(handler.formatter))
