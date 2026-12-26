"""Authenticated envelope encryption & HMAC signing for clone credentials and Telegram Cloud DB.

Uses Encrypt-then-MAC: PBKDF2-HMAC-SHA256 / HKDF-derived keys with SHA-256-CTR + HMAC-SHA256
(stdlib-only, zero external crypto dependencies).
"""

from __future__ import annotations

import base64
import binascii
import datetime
import hashlib
import hmac
import os
from nexichat.utils.env_bool import is_env_true
import re
import logging
import secrets

_logger = logging.getLogger(__name__)
from typing import Dict, Optional, Tuple

_ENC_PREFIX = "enc:v1:"
_BYTES_MAGIC = b"NXE1"
_BYTES_MAGIC_V2 = b"NXE2"
_MIN_PROD_KEY_LEN = 32
_PBKDF2_ITERS = 100_000

_EPHEMERAL_TEST_KEYS: Dict[str, str] = {}
_REAL_BOT_TOKEN_RE = re.compile(r"^\d{8,12}:[A-Za-z0-9_-]{30,}$")


def is_likely_real_bot_token(token: str) -> bool:
    """Return True if token looks like a live production Telegram bot token (not a test placeholder)."""
    t = str(token or "").strip()
    if not t or not _REAL_BOT_TOKEN_RE.match(t):
        return False
    low = t.lower()
    if t.startswith(("000000", "123456", "999999")) or "test" in low or "dummy" in low or "example" in low:
        return False
    return True


def is_testing_with_production_credentials() -> bool:
    """Detect dangerous misconfiguration: TESTING=1 alongside a real production BOT_TOKEN (N4-6)."""
    if not is_env_true("TESTING"):
        return False
    return is_likely_real_bot_token(os.getenv("BOT_TOKEN", ""))


def validate_key_strength(raw_key: str, env_name: str, *, strict: bool = True) -> None:
    """Enforce minimum key length/entropy in production (N4-20)."""
    val = str(raw_key or "").strip()
    if not val:
        raise RuntimeError(f"Missing required environment variable: {env_name}")
    if strict and len(val) < _MIN_PROD_KEY_LEN:
        raise RuntimeError(
            f"Weak {env_name}: must be at least {_MIN_PROD_KEY_LEN} characters of high-entropy random data."
        )


def _derive_key(secret: str, purpose: bytes) -> bytes:
    """Legacy v1 domain-separated HMAC-SHA256 key derivation (kept for v1 decryption & fast lookup)."""
    return hmac.new(secret.encode("utf-8"), purpose, hashlib.sha256).digest()


def _derive_salted_keys(secret: str, salt: bytes) -> Tuple[bytes, bytes]:
    """Derive independent encryption and MAC keys via PBKDF2-HMAC-SHA256 with per-message salt (N4-20)."""
    # Fast HKDF-extract+expand when key already has >=32 high-entropy chars; PBKDF2 for shorter passphrases.
    raw = secret.encode("utf-8")
    if len(secret) >= _MIN_PROD_KEY_LEN and len(set(secret)) >= 12:
        prk = hmac.new(salt, raw, hashlib.sha256).digest()
    else:
        prk = hashlib.pbkdf2_hmac("sha256", raw, salt, _PBKDF2_ITERS, dklen=32)
    enc_key = hmac.new(prk, b"nexichat:enc:v2" + salt, hashlib.sha256).digest()
    mac_key = hmac.new(prk, b"nexichat:mac:v2" + salt, hashlib.sha256).digest()
    return enc_key, mac_key


def get_env_key(env_name: str, *, required: bool = False) -> Optional[str]:
    if is_testing_with_production_credentials():
        raise RuntimeError(
            "FATAL: TESTING=1 is set while a real production BOT_TOKEN is present. "
            "Refusing vault operations; unset TESTING in production."
        )
    val = (os.getenv(env_name) or "").strip()
    if not val:
        if is_env_true("TESTING") and not is_env_true("STRICT_VAULT_KEYS"):
            eph = _EPHEMERAL_TEST_KEYS.get(env_name)
            if not eph:
                eph = secrets.token_urlsafe(32)
                _EPHEMERAL_TEST_KEYS[env_name] = eph
            return eph
        if required:
            raise RuntimeError(f"Missing required environment variable: {env_name}")
        return None
    if not is_env_true("TESTING") or is_env_true("STRICT_VAULT_KEYS"):
        validate_key_strength(val, env_name, strict=True)
    return val


def get_legacy_env_key(env_name: str) -> Optional[str]:
    """Return optional <ENV_NAME>_LEGACY decrypt-only key for zero-downtime key rotation (N4-5)."""
    val = (os.getenv(f"{env_name}_LEGACY") or "").strip()
    return val or None


def _xor_keystream(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Deterministic SHA-256 CTR keystream paired with Encrypt-then-MAC HMAC-SHA256."""
    out = bytearray(len(data))
    block_idx = 0
    pos = 0
    n = len(data)
    while pos < n:
        ks = hashlib.sha256(key + nonce + block_idx.to_bytes(4, "big")).digest()
        chunk = min(32, n - pos)
        for i in range(chunk):
            out[pos + i] = data[pos + i] ^ ks[i]
        pos += chunk
        block_idx += 1
    return bytes(out)


def encrypt_bytes(data: bytes, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None) -> bytes:
    """Encrypt bytes using salted Encrypt-then-MAC (SHA256-CTR + HMAC-SHA256, NXE2 format)."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f"Missing required environment variable: {key_env}")
    salt = secrets.token_bytes(16)
    nonce = secrets.token_bytes(16)
    enc_key, mac_key = _derive_salted_keys(raw_key, salt)
    ct = _xor_keystream(enc_key, nonce, data)
    tag = hmac.new(mac_key, _BYTES_MAGIC_V2 + salt + nonce + ct, hashlib.sha256).digest()
    return _BYTES_MAGIC_V2 + salt + nonce + tag + ct


def decrypt_bytes(blob: bytes, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None, try_legacy: Optional[bool] = None) -> Tuple[bytes, bool]:
    _allow_legacy = (secret is None) if try_legacy is None else bool(try_legacy)
    """Decrypt bytes produced by encrypt_bytes (supports NXE2 and legacy NXE1). Returns (plaintext, was_encrypted)."""
    if not blob:
        return blob, False
    if blob.startswith(_BYTES_MAGIC_V2):
        if len(blob) < 4 + 16 + 16 + 32:
            raise ValueError("Corrupted encrypted payload")
        raw_key = secret if secret is not None else get_env_key(key_env, required=True)
        if not raw_key:
            raise RuntimeError(f"Missing required environment variable: {key_env}")
        salt = blob[4:20]
        nonce = blob[20:36]
        tag = blob[36:68]
        ct = blob[68:]
        enc_key, mac_key = _derive_salted_keys(raw_key, salt)
        expected = hmac.new(mac_key, _BYTES_MAGIC_V2 + salt + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            if _allow_legacy:
                legacy_k = get_legacy_env_key(key_env)
                if legacy_k:
                    l_enc, l_mac = _derive_salted_keys(legacy_k, salt)
                    l_exp = hmac.new(l_mac, _BYTES_MAGIC_V2 + salt + nonce + ct, hashlib.sha256).digest()
                    if hmac.compare_digest(tag, l_exp):
                        _logger.warning("Decrypted legacy NXE2 payload using %s_LEGACY (N4-5).", key_env)
                        return _xor_keystream(l_enc, nonce, ct), True
            raise ValueError("Encrypted payload authentication failed")
        return _xor_keystream(enc_key, nonce, ct), True
    if blob.startswith(_BYTES_MAGIC):
        if len(blob) < 4 + 16 + 32:
            raise ValueError("Corrupted encrypted payload")
        raw_key = secret if secret is not None else get_env_key(key_env, required=True)
        if not raw_key:
            raise RuntimeError(f"Missing required environment variable: {key_env}")
        enc_key = _derive_key(raw_key, b"nexichat:enc:v1")
        mac_key = _derive_key(raw_key, b"nexichat:mac:v1")
        nonce = blob[4:20]
        tag = blob[20:52]
        ct = blob[52:]
        expected = hmac.new(mac_key, _BYTES_MAGIC + nonce + ct, hashlib.sha256).digest()
        if not hmac.compare_digest(tag, expected):
            if _allow_legacy:
                legacy_k = get_legacy_env_key(key_env)
                if legacy_k:
                    l_enc = _derive_key(legacy_k, b"nexichat:enc:v1")
                    l_mac = _derive_key(legacy_k, b"nexichat:mac:v1")
                    l_exp = hmac.new(l_mac, _BYTES_MAGIC + nonce + ct, hashlib.sha256).digest()
                    if hmac.compare_digest(tag, l_exp):
                        _logger.warning("Decrypted legacy NXE1 payload using %s_LEGACY (N4-5).", key_env)
                        return _xor_keystream(l_enc, nonce, ct), True
            raise ValueError("Encrypted payload authentication failed")
        return _xor_keystream(enc_key, nonce, ct), True
    return blob, False


def _legacy_plaintext_allowed() -> bool:
    """Return False if operator disabled legacy plaintext fallback or deadline passed (N4-20)."""
    flag = (os.getenv("CLONE_ALLOW_LEGACY_PLAINTEXT", "1") or "1").strip().lower()
    if flag in ("0", "false", "no", "off"):
        return False
    deadline = (os.getenv("CLONE_PLAINTEXT_DEADLINE", "") or "").strip()
    if deadline:
        try:
            cutoff = datetime.date.fromisoformat(deadline)
            if datetime.datetime.now(datetime.timezone.utc).date() > cutoff:
                return False
        except ValueError:
            return False
    return True


def encrypt_secret(plaintext: str, *, key_env: str = "CLONE_SECRET_KEY", secret: Optional[str] = None) -> str:
    """Envelope-encrypt a sensitive string (bot token or Pyrogram session string).

    If the input already carries the enc:v1: prefix, it is authenticated before acceptance so
    attacker-supplied fake ciphertext is rejected (N4-20).
    """
    val = str(plaintext or "").strip()
    if not val:
        return ""
    if val.startswith(_ENC_PREFIX):
        # Verify it is a genuinely authenticated ciphertext under the active key (N4-20)
        decrypt_secret(val, key_env=key_env, secret=secret, allow_legacy_plaintext=False)
        return val
    blob = encrypt_bytes(val.encode("utf-8"), key_env=key_env, secret=secret)
    return _ENC_PREFIX + base64.urlsafe_b64encode(blob).decode("ascii")


def decrypt_secret(
    value: str,
    *,
    key_env: str = "CLONE_SECRET_KEY",
    secret: Optional[str] = None,
    allow_legacy_plaintext: Optional[bool] = None,
) -> Tuple[str, bool]:
    """Decrypt an encrypted secret or detect legacy plaintext. Returns (plaintext, was_legacy_plaintext)."""
    val = str(value or "").strip()
    if not val:
        return "", False
    if not val.startswith(_ENC_PREFIX):
        allow_plain = _legacy_plaintext_allowed() if allow_legacy_plaintext is None else bool(allow_legacy_plaintext)
        if not allow_plain:
            raise ValueError("Legacy plaintext secret rejected (encryption required)")
        return val, True
    raw_b64 = val[len(_ENC_PREFIX):]
    try:
        pad = "=" * (-len(raw_b64) % 4)
        blob = base64.urlsafe_b64decode((raw_b64 + pad).encode("ascii"))
    except (ValueError, binascii.Error) as exc:
        raise ValueError("Corrupted base64 encrypted secret") from exc
    if not blob.startswith((_BYTES_MAGIC_V2, _BYTES_MAGIC)):
        raise ValueError("Malformed encrypted secret header")
    try:
        pt, _ = decrypt_bytes(blob, key_env=key_env, secret=secret, try_legacy=False)
        return pt.decode("utf-8"), False
    except ValueError:
        if secret is None:
            legacy_k = get_legacy_env_key(key_env)
            if legacy_k:
                pt, _ = decrypt_bytes(blob, key_env=key_env, secret=legacy_k, try_legacy=False)
                _logger.warning(
                    "Decrypted legacy secret using %s_LEGACY — re-encrypting under strong %s (N4-5).",
                    key_env,
                    key_env,
                )
                return pt.decode("utf-8"), True
        raise


def is_encrypted_secret(value: str) -> bool:
    return str(value or "").strip().startswith(_ENC_PREFIX)


def keyed_lookup_hash(plaintext: str, *, key_env: str = "CLONE_SECRET_KEY", secret: Optional[str] = None) -> str:
    """Compute a deterministic HMAC-SHA256 hex digest for DB lookup without storing plaintext."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f"Missing required environment variable: {key_env}")
    hkey = _derive_key(raw_key, b"nexichat:lookup:v1")
    return hmac.new(hkey, str(plaintext or "").strip().encode("utf-8"), hashlib.sha256).hexdigest()


def sign_payload(data: bytes, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None) -> str:
    """Return hex HMAC-SHA256 signature for Telegram Cloud DB index/snapshot authenticity."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f"Missing required environment variable: {key_env}")
    skey = _derive_key(raw_key, b"nexichat:sign:v1")
    return hmac.new(skey, data, hashlib.sha256).hexdigest()


def verify_payload(data: bytes, signature: str, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None) -> bool:
    """Verify HMAC-SHA256 signature in constant time."""
    if not signature:
        return False
    raw_key = secret if secret is not None else get_env_key(key_env, required=False)
    if not raw_key:
        return False
    expected = sign_payload(data, key_env=key_env, secret=raw_key)
    return hmac.compare_digest(expected, str(signature).strip().lower())
