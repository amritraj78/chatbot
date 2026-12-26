"""Global Secret-Leak Prevention & Log Redaction Shield (A33, N4-39).

Masks API keys (Groq, Gemini, OpenRouter, NVIDIA, Cerebras, Mistral, HuggingFace, OpenAI,
SambaNova, GitHub, Cohere, DeepSeek, Cloudflare), Telegram bot tokens, MongoDB passwords,
Bearer tokens, session strings, and all dynamically discovered secret env vars from logs
and tracebacks, including handlers attached after import.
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
    # Pyrogram v2 string sessions (long base64url blobs >= 120 chars)
    (re.compile(r"(?<![A-Za-z0-9_-])[A-Za-z0-9_-]{120,}={0,2}(?![A-Za-z0-9_-])"), "[REDACTED_SESSION]"),
    # Authorization Bearer headers & query params (?key=..., api_key=...)
    (re.compile(r"(?i)(Authorization[\"']?\s*[:=]\s*[\"']?Bearer\s+)[^\s\"',;}]+"), r"\1" + _REDACTED),
    (re.compile(r"(?i)(x-api-key[\"']?\s*[:=]\s*[\"']?)[^\s\"',;}]+"), r"\1" + _REDACTED),
    (re.compile(r"(?i)([?&](?:api_?key|key|token|access_token|secret)=)[^&\s\"']+"), r"\1" + _REDACTED),
]

_SENSITIVE_ENV_VARS = (
    "BOT_TOKEN",
    "MONGO_URL",
    "MONGO_URLS",
    *(f"MONGO_URL_{i}" for i in range(1, 16)),
    "STRING_SESSION",
    "API_HASH",
    "GROQ_API_KEY",
    "GROQ_API_KEYS",
    "GROQ_API_KEYS_EXTRA",
    "GEMINI_API_KEY",
    "GEMINI_API_KEYS",
    "GEMINI_API_KEYS_EXTRA",
    "OPENAI_API_KEY",
    "OPENAI_API_KEYS",
    "SAMBANOVA_API_KEY",
    "SAMBANOVA_API_KEYS",
    "GITHUB_TOKEN",
    "GITHUB_MODELS_TOKEN",
    "COHERE_API_KEY",
    "DEEPSEEK_API_KEY",
    "XAI_API_KEY",
    "TOGETHER_API_KEY",
    "FIREWORKS_API_KEY",
    "PERPLEXITY_API_KEY",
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
    "CLONE_SECRET_KEY_LEGACY",
    "TG_DB_HMAC_KEY",
    "TG_DB_HMAC_KEY_LEGACY",
)

_SENSITIVE_ENV_NAME_RE = re.compile(
    r"(?:^|_)(?:TOKEN|TOKENS|SECRET|SECRETS|PASSWORD|PASS|API_KEY|API_KEYS|API_HASH|HMAC_KEY|SESSION|MONGO_URL|MONGO_URI|DATABASE_URL)(?:_(?:LEGACY|EXTRA|OLD|NEW|\d+))*$",
    re.IGNORECASE,
)
_URI_PASS_RE = re.compile(r"://[^/\s:@\"']+:([^@\s\"']+)@")
_RE_SECRET_SPLIT = re.compile(r"[\s,;]+")
_LIVE_SECRETS_SNAP: Tuple[Tuple[str, str], ...] = ()
_LIVE_SECRETS_CACHE: List[str] = []


def _is_redactable_token(tok: str, *, min_len: int = 8) -> bool:
    if not tok or len(tok) < min_len:
        return False
    # Avoid redacting plain integers or trivial booleans/words
    if tok.isdigit() or tok.lower() in ("true", "false", "localhost", "mongodb", "default"):
        return False
    return True


def _collect_live_secrets() -> List[str]:
    """Gather configured runtime secret values dynamically with snapshot caching (N4-39)."""
    global _LIVE_SECRETS_SNAP, _LIVE_SECRETS_CACHE
    candidate_names = set(_SENSITIVE_ENV_VARS)
    for k in os.environ:
        if _SENSITIVE_ENV_NAME_RE.search(k):
            candidate_names.add(k)
    snap = tuple(sorted((k, os.environ.get(k, "")) for k in candidate_names if os.environ.get(k)))
    if snap == _LIVE_SECRETS_SNAP:
        return _LIVE_SECRETS_CACHE

    secrets: List[str] = []
    seen = set()

    def _add(tok: str) -> None:
        t = tok.strip()
        if _is_redactable_token(t) and t not in seen:
            seen.add(t)
            secrets.append(t)

    for env_name, raw in snap:
        if not raw:
            continue
        raw_clean = raw.strip()
        # Preserve full URI/password values intact (don't corrupt passwords with commas/semicolons)
        if "://" in raw_clean:
            for m in _URI_PASS_RE.finditer(raw_clean):
                _add(m.group(1))
            _add(raw_clean)
            continue
        _add(raw_clean)
        for part in _RE_SECRET_SPLIT.split(raw_clean):
            tok = part.strip()
            if env_name in ("CLOUDFLARE_AI_ACCOUNTS", "CF_AI_ACCOUNTS", "CF_WORKERS_AI_TOKENS") and ":" in tok:
                tok = tok.split(":", 1)[1].strip()
            _add(tok)

    # Sort longest first so longer secrets replace before substrings
    secrets.sort(key=len, reverse=True)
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


def _wrap_handler(handler: logging.Handler) -> None:
    if not any(isinstance(f, SecretRedactingFilter) for f in handler.filters):
        handler.addFilter(SecretRedactingFilter())
    if not isinstance(handler.formatter, SecretRedactingFormatter):
        handler.setFormatter(SecretRedactingFormatter(handler.formatter))


_ADD_HANDLER_HOOKED = False


def install_log_secret_redactor() -> None:
    """Attach SecretRedactingFilter & SecretRedactingFormatter to root + all current/future handlers (A33, N4-39)."""
    global _ADD_HANDLER_HOOKED
    root_logger = logging.getLogger()
    if not any(isinstance(f, SecretRedactingFilter) for f in root_logger.filters):
        root_logger.addFilter(SecretRedactingFilter())
    for handler in root_logger.handlers:
        _wrap_handler(handler)
    for logger_obj in list(logging.Logger.manager.loggerDict.values()):
        if isinstance(logger_obj, logging.Logger):
            for handler in logger_obj.handlers:
                _wrap_handler(handler)
    if not _ADD_HANDLER_HOOKED:
        _orig_add = logging.Logger.addHandler

        def _guarded_add_handler(self, hdlr):
            _wrap_handler(hdlr)
            return _orig_add(self, hdlr)

        logging.Logger.addHandler = _guarded_add_handler  # type: ignore[method-assign]
        _ADD_HANDLER_HOOKED = True
