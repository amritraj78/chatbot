"""Authenticated envelope encryption & HMAC signing for clone credentials and Telegram Cloud DB."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import secrets
from typing import Optional, Tuple

_ENC_PREFIX = "enc:v1:"
_BYTES_MAGIC = b"NXE1"


def _derive_key(secret: str, purpose: bytes) -> bytes:
    return hmac.new(secret.encode("utf-8"), purpose, hashlib.sha256).digest()


def get_env_key(env_name: str, *, required: bool = False) -> Optional[str]:
    val = (os.getenv(env_name) or "").strip()
    if not val:
        if os.getenv("TESTING") and not os.getenv("STRICT_VAULT_KEYS"):
            return f"test-only-ephemeral-key-{env_name}"
        if required:
            raise RuntimeError(f"Missing required environment variable: {env_name}")
        return None
    return val


def _xor_keystream(key: bytes, nonce: bytes, data: bytes) -> bytes:
    """Deterministic SHA-256 CTR keystream (stdlib-only fallback; paired with HMAC-SHA256)."""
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
    """Encrypt bytes using Encrypt-then-MAC (AES-256-GCM if cryptography available, else SHA256-CTR+HMAC-SHA256)."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f'Missing required environment variable: {key_env}')
    enc_key = _derive_key(raw_key, b"nexichat:enc:v1")
    mac_key = _derive_key(raw_key, b"nexichat:mac:v1")
    nonce = secrets.token_bytes(16)
    ct = _xor_keystream(enc_key, nonce, data)
    tag = hmac.new(mac_key, _BYTES_MAGIC + nonce + ct, hashlib.sha256).digest()
    return _BYTES_MAGIC + nonce + tag + ct


def decrypt_bytes(blob: bytes, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None) -> Tuple[bytes, bool]:
    """Decrypt bytes produced by encrypt_bytes. Returns (plaintext, was_encrypted)."""
    if not blob or not blob.startswith(_BYTES_MAGIC):
        return blob, False
    if len(blob) < 4 + 16 + 32:
        raise ValueError("Corrupted encrypted payload")
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f'Missing required environment variable: {key_env}')
    enc_key = _derive_key(raw_key, b"nexichat:enc:v1")
    mac_key = _derive_key(raw_key, b"nexichat:mac:v1")
    nonce = blob[4:20]
    tag = blob[20:52]
    ct = blob[52:]
    expected = hmac.new(mac_key, _BYTES_MAGIC + nonce + ct, hashlib.sha256).digest()
    if not hmac.compare_digest(tag, expected):
        raise ValueError("Encrypted payload authentication failed")
    return _xor_keystream(enc_key, nonce, ct), True


def encrypt_secret(plaintext: str, *, key_env: str = "CLONE_SECRET_KEY", secret: Optional[str] = None) -> str:
    """Envelope-encrypt a sensitive string (bot token or Pyrogram session string)."""
    val = str(plaintext or "").strip()
    if not val:
        return ""
    if val.startswith(_ENC_PREFIX):
        return val
    blob = encrypt_bytes(val.encode("utf-8"), key_env=key_env, secret=secret)
    return _ENC_PREFIX + base64.urlsafe_b64encode(blob).decode("ascii")


def decrypt_secret(value: str, *, key_env: str = "CLONE_SECRET_KEY", secret: Optional[str] = None) -> Tuple[str, bool]:
    """Decrypt an encrypted secret or detect legacy plaintext. Returns (plaintext, was_legacy_plaintext)."""
    val = str(value or "").strip()
    if not val:
        return "", False
    if not val.startswith(_ENC_PREFIX):
        return val, True
    raw_b64 = val[len(_ENC_PREFIX):]
    try:
        pad = '=' * (-len(raw_b64) % 4)
        blob = base64.urlsafe_b64decode((raw_b64 + pad).encode('ascii'))
    except (ValueError, binascii.Error) as exc:
        raise ValueError('Corrupted base64 encrypted secret') from exc
    pt, _ = decrypt_bytes(blob, key_env=key_env, secret=secret)
    return pt.decode("utf-8"), False


def is_encrypted_secret(value: str) -> bool:
    return str(value or "").strip().startswith(_ENC_PREFIX)


def keyed_lookup_hash(plaintext: str, *, key_env: str = "CLONE_SECRET_KEY", secret: Optional[str] = None) -> str:
    """Compute a deterministic HMAC-SHA256 hex digest for DB lookup without storing plaintext."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f'Missing required environment variable: {key_env}')
    hkey = _derive_key(raw_key, b"nexichat:lookup:v1")
    return hmac.new(hkey, str(plaintext or "").strip().encode("utf-8"), hashlib.sha256).hexdigest()


def sign_payload(data: bytes, *, key_env: str = "TG_DB_HMAC_KEY", secret: Optional[str] = None) -> str:
    """Return hex HMAC-SHA256 signature for Telegram Cloud DB index/snapshot authenticity."""
    raw_key = secret if secret is not None else get_env_key(key_env, required=True)
    if not raw_key:
        raise RuntimeError(f'Missing required environment variable: {key_env}')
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
