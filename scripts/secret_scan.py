"""Canonical repository secret scanner (P1.5 / R5-1 / S5-5 / T5-4 / U5-1..U5-4 / V5-2..V5-4 / W5-4).

Fail-closed guarantees:
- Skip list is strictly scoped to repo-root VCS/tool directories (`.git`, `.ruff_cache`,
  `.venv`, `venv`, `node_modules`). `__pycache__` is descended and only verified `.pyc`/`.pyo`
  bytecode is skipped; non-bytecode files inside `__pycache__/` are scanned.
- `cache/.gitkeep` is exempt ONLY when 0 bytes; non-empty `.gitkeep` is scanned.
- Static media suffixes (`.png`, `.jpg`, `.mp3`, etc.) are skipped ONLY when magic bytes
  confirm real media AND size <= MAX_SCAN_BYTES; smuggled text in `.png` is scanned.
- Archives & local DB files (`.zip`, `.tar`, `.gz`, `.pdf`, `.db`, `.sqlite`, `.sqlite3`)
  inside the scanned tree are flagged by presence so secrets cannot hide inside them.
- UTF-16 (LE/BE with or without BOM) and NUL-prefixed files are decoded and scanned
  instead of silently skipped as binary.
- Unreadable files (`OSError`), symlinks (file or directory), and non-regular files (FIFOs)
  fail closed and are reported.
- Chunked scanning with a per-file size cap (`MAX_SCAN_BYTES = 10 MiB`) avoids OOM/hangs
  while deduplicating overlap hits with accurate line numbers.

Usage:
    python3 scripts/secret_scan.py [root_dir]
"""

from __future__ import annotations

import os
import hashlib
import pathlib
import re
import stat
import sys
from typing import Iterable

SECRET_PATTERNS = (
    ("groq_key", re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b")),
    ("cerebras_key", re.compile(r"\bcsk-[A-Za-z0-9]{20,}\b")),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z\-_]{30,}\b")),
    ("openai_openrouter_key", re.compile(r"\bsk-(?:or-v1-|proj-|ant-)[A-Za-z0-9\-_]{20,}\b")),
    ("generic_sk_key", re.compile(r"\bsk-(?:live-|test-)?[A-Za-z0-9\-_]{24,}\b")),
    (
        "pyrogram_string_session",
        re.compile(
            r"""(?i)(?:["'])?\b(?:STRING_SESSION|SESSION_STRING|PYROGRAM_SESSION|USER_SESSION)\b(?:["'])?\s*[:=]\s*["']?([A-Za-z0-9_\-+/]{60,}=*)["']?"""
        ),
    ),
    (
        "telegram_api_hash",
        re.compile(
            r"""(?i)(?:["'])?\bAPI_HASH\b(?:["'])?\s*[:=]\s*["']?([0-9a-f]{32})["']?(?![0-9a-fA-F])"""
        ),
    ),
    (
        "credential_uri",
        re.compile(
            r"""\b(?:postgres(?:ql)?|redis|rediss|amqp|amqps|mysql|https?)://(?!user:pass@|username:password@|<)[^:\s"'/]+:"""
            r"""(?!<|your_password@|pass@|password@|dummy@|example@)[^@\s"'/]{6,}@[A-Za-z0-9._\-]+"""
        ),
    ),
    (
        "bearer_token",
        re.compile(
            r"""(?i)(?:Authorization\s*[:=]\s*["']?)?\bBearer\s+([A-Za-z0-9_\-\.]{24,})["']?"""
        ),
    ),
    ("xai_key", re.compile(r"\bxai-[A-Za-z0-9\-_]{20,}\b")),
    ("nvidia_key", re.compile(r"\bnvapi-[A-Za-z0-9\-_]{20,}\b")),
    ("github_pat", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{24,}|github_pat_[A-Za-z0-9_]{30,})\b")),
    ("aws_access_key_id", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("hf_token", re.compile(r"\bhf_[A-Za-z0-9]{24,}\b")),
    ("telegram_bot_token", re.compile(r"\b\d{6,12}:[A-Za-z0-9_\-]{35}\b")),
    (
        "mongodb_credentials",
        re.compile(
            r"mongodb(?:\+srv)?://(?!user:pass@|username:password@|<)[^:\s\"']+:"
            r"(?!<|your_password@|pass@|password@|dummy@|example@)[^@\s\"']{6,}@[A-Za-z0-9._\-]+"
        ),
    ),
    ("private_key_block", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----")),
    (
        "env_get_fallback_secret",
        re.compile(
            r"""(?i)(?:os\.environ\.get|os\.getenv)\(\s*["'][A-Z0-9_]*(?:API_KEYS?|SECRET_KEYS?|BOT_TOKENS?|ACCESS_TOKENS?|AUTH_TOKENS?|HMAC_KEYS?|PASSWORDS?|SESSION|API_HASH|MONGO_URLS?)[A-Z0-9_]*["']\s*,\s*["']([A-Za-z0-9_.\-/+=:]{20,})["']\s*\)"""
        ),
    ),
    (
        "generic_secret_assignment",
        re.compile(
            r"""(?i)(?:["'])?\b[A-Z0-9_-]*(?:API[-_]?KEYS?|SECRET[-_]?KEYS?|CLIENT[-_]?SECRET|REFRESH[-_]?TOKEN|PRIVATE[-_]?KEY|ACCESS[-_]?KEY|BOT[-_]?TOKENS?|ACCESS[-_]?TOKENS?|AUTH[-_]?TOKENS?|HMAC[-_]?KEYS?|PASSWORDS?|WORKERS_AI_TOKENS?|SESSION_STRINGS?|MONGO_URLS?)[A-Z0-9_-]*\b(?:["'])?\s*[:=]\s*["']?([A-Za-z0-9_.\-/+=,:@!#$%^&*]{20,})["']?"""
        ),
    ),
    (
        "bare_session_string",
        re.compile(
            r"""(?:^|[\s"'=:,\(\[])([A-Za-z0-9_\-+/]{90,}=*)(?:$|[\s"',\)\]])"""
        ),
    ),
)

# Strictly scoped to top-level repo tool directories (U5-1)
ROOT_SKIP_DIRS = {".git", ".ruff_cache", ".venv", "venv", "node_modules"}
# Static media assets skipped ONLY if magic bytes confirm genuine media (V5-2)
STATIC_MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".mp3", ".ogg", ".wav", ".mp4", ".woff", ".woff2", ".ttf"}
# Archives, databases, and PDFs are flagged by presence so secrets cannot be smuggled inside (U5-1)
FLAGGED_OPAQUE_SUFFIXES = {".zip", ".tar", ".gz", ".tgz", ".7z", ".rar", ".pdf", ".sqlite", ".sqlite3", ".db"}
MAX_SCAN_BYTES = 10 * 1024 * 1024  # 10 MiB hard cap per file
CHUNK_BYTES = 256 * 1024
OVERLAP_BYTES = 4096

# Anchored prefix / exact placeholder tokens (W5-4: NEVER substring-anywhere match)
PLACEHOLDER_PREFIXES = (
    "placeholder",
    "example",
    "dummy",
    "fake_test_",
    "fake_secret",
    "fake_token",
    "fake_key",
    "sample_",
    "xxxx",
    "00000000",
    "supersecret",
    "ci_test_",
    "test_only",
    "not_for_production",
    "your_",
    "changeme",
    "0123456789abcdef",
    "invalid_token",
    "1234567890",
    "a1b2c3d4e5f6",
    "syabcdefghijkl",
    "1234567890abcdefghij",
    "abcdefghijklmnop",
)

# Exact documented dummy triples / fixture literals allowed verbatim
EXACT_DUMMY_VALUES = frozenset(
    {
        "123456:abc-def1234ghikl-zyx57w2v1u123ew11",
        "123456789:aaabbbcccdddeeefffggghhhiiijjjkkkll",
        "000000000:aaabbbcccdddeeefffggghhhiiijjjkkkll",
        "1234567890:aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
        "mongodb://test:test@localhost:27017/test",
        "mongodb://user:pass@localhost:27017/db",
        "mongodb+srv://user:pass@cluster.example.net/db",
        "mongodb+srv://test:test@cluster.example.net/test",
        "postgres://user:pass@localhost:5432/db",
        "redis://user:pass@localhost:6379/0",
        "0123456789abcdef0123456789abcdef",
        "a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4",
        "123456:test_placeholder_bot_token_for_ci_only",
        "123456789:abcdefghijklmnopqrstuvwxyz_placeholder",
        "placeholder1234567890abcdef",
        "gsk_placeholder1234567890abcdef",
        "cfut_oktoken123456789",
        "123456789:abcdefghijklmnopqrstuvwxyz123456",
        "7812345678:aagx9kplmnqrstuvwxyz1234567890abcdef",
        "777000111:test_token_value_here_1234567890",
        "super_legacy_secret_value_99999999",
        "extra_secret_token_value_88888888",
        "123456789:aafaketokenvalueforunittestonly12345",
        "5550001:aafaketesttokenforwave1",
        "123456:test_token_for_wave2",
        "ci_test_clone_secret_key_only_not_for_production",
        "ci_test_tg_db_hmac_key_only_not_for_production",
        "invalid_token_without_colon",
    }
)


ALLOWED_TEST_FIXTURE_HASHES = frozenset({
    ('tests/test_bugfixes.py', 'bearer_token', 'fe972f92d2cc4a22'),
    ('tests/test_bugfixes.py', 'generic_secret_assignment', 'e3cd35480df6a0dc'),
    ('tests/test_deep_audit_fixes.py', 'mongodb_credentials', 'a487be0d13019fe8'),
    ('tests/test_pass106_comprehensive_fixes.py', 'telegram_bot_token', '09211017ae864cb0'),
    ('tests/test_pass107_part4_regressions.py', 'mongodb_credentials', '5a1079f69aa059ce'),
    ('tests/test_pass107_part5_regressions.py', 'generic_secret_assignment', '1684b6ccc14b1e26'),
    ('tests/test_pass107_regressions.py', 'generic_secret_assignment', '31a89a53a4b92f82'),
    ('tests/test_pass107_regressions.py', 'generic_secret_assignment', 'b65b69338e26de0c'),
    ('tests/test_pass111_regressions.py', 'bearer_token', '9ac91541d66f3039'),
    ('tests/test_pass111_regressions.py', 'credential_uri', 'e59dc247004e7d80'),
    ('tests/test_pass111_regressions.py', 'generic_sk_key', '98ea01fb45265b23'),
    ('tests/test_pass111_regressions.py', 'groq_key', 'c2b3ace612906cc1'),
    ('tests/test_self_heal_and_persona.py', 'google_api_key', '8cf2ca750332a2ac'),
    ('tests/test_self_heal_and_persona.py', 'mongodb_credentials', 'e548449998194f3e'),
    ('tests/test_self_heal_and_persona.py', 'openai_openrouter_key', 'd2eb22573a0c7e96'),
    ('tests/test_self_heal_and_persona.py', 'telegram_bot_token', '1fa6cdf2a0e7d0e4'),
    ('tests/test_strict_audit_suite.py', 'credential_uri', 'bf337de259739272'),
    ('tests/test_strict_audit_suite.py', 'groq_key', 'c54581060b7d7529'),
    ('tests/test_strict_audit_suite.py', 'groq_key', 'd081e917df2fa4a9'),
    ('tests/test_strict_audit_suite.py', 'mongodb_credentials', 'dfdff52a86f612b4'),
    ('tests/test_wave14_final_remainders_closure.py', 'generic_secret_assignment', '4ebe414f05dcf22a'),
    ('tests/test_wave14_final_remainders_closure.py', 'generic_secret_assignment', 'd7c831314afb9981'),
    ('tests/test_wave14_top_blockers_closure.py', 'groq_key', '673ea1eccae9d581'),
    ('tests/test_wave14_top_blockers_closure.py', 'telegram_bot_token', 'a908ec6b0427b452'),
    ('tests/test_wave6_platonic_and_carryovers.py', 'telegram_bot_token', '726f9416a3450841'),
    ('tests/test_pass106_comprehensive_fixes.py', 'generic_secret_assignment', '09211017ae864cb0'),
    ('tests/test_self_heal_and_persona.py', 'generic_sk_key', 'd2eb22573a0c7e96'),
    ('tests/test_bugfixes.py', 'groq_key', '08c72dd41fccf709'),
    ('tests/test_bugfixes.py', 'nvidia_key', '08c72dd41fccf709'),
    ('tests/test_bugfixes.py', 'google_api_key', '08c72dd41fccf709'),
    ('tests/test_bugfixes.py', 'mongodb_credentials', '08c72dd41fccf709'),
    ('tests/test_pass111_regressions.py', 'telegram_api_hash', '848f22565e0edc34'),
    ('tests/test_pass109_regressions.py', 'groq_key', 'f4b35271d372b817'),
    ('tests/test_pass112_regressions.py', 'groq_key', '65dbf6f762487c7f'),
    ('tests/test_wave12_13_full_closure.py', 'groq_key', '39308ef6e479cf4f'),
})


def _has_real_media_magic(suffix: str, header: bytes) -> bool:
    """Return True only when header bytes match the genuine binary format for suffix."""
    if len(header) < 4:
        return False
    if suffix == ".png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if suffix in (".jpg", ".jpeg"):
        return header.startswith(b"\xff\xd8\xff")
    if suffix == ".gif":
        return header.startswith((b"GIF87a", b"GIF89a"))
    if suffix == ".webp":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WEBP"
    if suffix == ".ico":
        return header.startswith(b"\x00\x00\x01\x00")
    if suffix == ".mp3":
        return header.startswith((b"ID3", b"\xff\xfb", b"\xff\xf3", b"\xff\xf2"))
    if suffix == ".ogg":
        return header.startswith(b"OggS")
    if suffix == ".wav":
        return len(header) >= 12 and header[:4] == b"RIFF" and header[8:12] == b"WAVE"
    if suffix == ".mp4":
        return len(header) >= 8 and header[4:8] == b"ftyp"
    if suffix == ".woff":
        return header.startswith(b"wOFF")
    if suffix == ".woff2":
        return header.startswith(b"wOF2")
    if suffix == ".ttf":
        return header.startswith((b"\x00\x01\x00\x00", b"OTTO", b"true"))
    return False


def _is_high_entropy_session_candidate(val: str) -> bool:
    """Require mixed character classes so long normal text/URLs are not false-flagged as bare sessions."""
    if len(val) < 90:
        return False
    if "://" in val or "/" * 2 in val or " " in val:
        return False
    has_upper = any("A" <= c <= "Z" for c in val)
    has_lower = any("a" <= c <= "z" for c in val)
    has_digit = any("0" <= c <= "9" for c in val)
    if not (has_upper and has_lower and has_digit):
        return False
    # Reject repetitive low-entropy padding
    return len(set(val)) >= 20


def _decode_chunk_variants(raw: bytes) -> list[str]:
    """Decode raw bytes as UTF-8 and (when NULs/BOM present) UTF-16LE/BE + NUL-stripped ASCII."""
    variants: list[str] = []
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            variants.append(raw.decode("utf-16", errors="ignore"))
        except Exception:
            pass
    elif b"\x00" in raw:
        for enc in ("utf-16-le", "utf-16-be"):
            try:
                dec = raw.decode(enc, errors="ignore")
                if dec.strip():
                    variants.append(dec)
            except Exception:
                pass
        stripped = raw.replace(b"\x00", b"").decode("utf-8", errors="ignore")
        if stripped.strip():
            variants.append(stripped)
    else:
        variants.append(raw.decode("utf-8", errors="ignore"))
    return variants


# Collapse adjacent string literal concatenations including mixed quotes and inline comments (V5-4)
_JOIN_LIST_RE = re.compile(r"""(?:""|'')\.join\(\s*[\[\(]([^\]\)]+)[\]\)]\s*\)""", re.DOTALL)
_FSTRING_RE = re.compile(r'''\bf(["'])(.*?)\1''')
_FROMHEX_RE = re.compile(r'''fromhex\(\s*["']([0-9a-fA-F\s]{24,})["']\s*\)''')
_B64DEC_RE = re.compile(r'''(?:urlsafe_)?b64decode\(\s*b?["']([A-Za-z0-9+/=_\-]{24,})["']\s*\)''')
_QUOTED_ATOM_RE = re.compile(r"""["']([^"'\r\n]*)["']""")
_CONCAT_LIT_RE = re.compile(r"""["']\s*(?:\+\s*)?(?:#[^\r\n]*)?(?:\r?\n\s*)?["']""")


def _extract_value_part(label: str, m: re.Match[str]) -> str:
    """Extract the secret value substring (never the variable name) for anchored placeholder checks."""
    if m.lastindex and m.group(1):
        val = m.group(1).strip(" \"'").lower()
    else:
        val = m.group(0).strip(" \"'").lower()
        if label not in ("mongodb_credentials", "credential_uri", "telegram_bot_token"):
            for sep in (":", "="):
                if sep in val:
                    val = val.split(sep, 1)[1].strip(" \"'")
                    break
    for pfx in (
        "gsk_", "csk-", "aiza", "sk-or-v1-", "sk-proj-", "sk-ant-",
        "sk-live-", "sk-test-", "sk-", "xai-", "nvapi-",
        "ghp_", "gho_", "ghu_", "ghs_", "ghr_", "hf_", "bearer ",
    ):
        if val.startswith(pfx):
            val = val[len(pfx):]
            break
    return val


def _is_allowed_placeholder(label: str, matched_lower: str, val_part: str) -> bool:
    """Anchored placeholder check only (W5-4): never allow arbitrary substring-anywhere bypasses."""
    if matched_lower in EXACT_DUMMY_VALUES or val_part in EXACT_DUMMY_VALUES:
        return True
    def _is_low_entropy_tail(tail: str) -> bool:
        if not tail:
            return True
        if len(set(tail)) <= 3:
            return True
        # Only allow pure known sequential/dummy tails — reject high-entropy alpha-only or mixed tails
        clean_tail = re.sub(r"[\s_\-]+", "", tail)
        for seq in ("0123456789", "1234567890", "abcdefghij", "abcdef", "000000", "111111", "xxxxxx"):
            clean_tail = clean_tail.replace(seq, "")
        for word in ("placeholder", "example", "dummy", "fake", "test", "only", "for", "ci", "unit", "token", "value", "here", "wave", "key", "secret", "bot"):
            clean_tail = clean_tail.replace(word, "")
        # If substantial high-entropy characters remain, it is NOT a benign placeholder tail
        if len(clean_tail) >= 10 and len(set(clean_tail)) >= 7:
            return False
        if len(tail) >= 14 and len(set(tail)) >= 11:
            return False
        return True

    if label == "telegram_bot_token":
        token_rhs = matched_lower.split(":", 1)[1] if ":" in matched_lower else matched_lower
        if len(set(token_rhs)) <= 2:
            return True
        for pfx in PLACEHOLDER_PREFIXES:
            if token_rhs.startswith(pfx):
                return _is_low_entropy_tail(token_rhs[len(pfx):])
        return False
    if label == "generic_secret_assignment" and any(s in val_part for s in ("mongodb://", "mongodb+srv://", "http://", "https://", "ftp://")):
        # Full URI credentials (including host) are checked by mongodb_credentials / credential_uri earlier in SECRET_PATTERNS
        return True
    if label in ("mongodb_credentials", "credential_uri"):
        # Allow only exact localhost/example dummy hosts with placeholder creds
        if any(h in matched_lower for h in ("@localhost", "@127.0.0.1", "@example.net", "@example.com", "@example.org")):
            creds = matched_lower.split("://", 1)[1].split("@", 1)[0]
            if creds in ("user:pass", "username:password", "test:test", "dummy:dummy", "u:p", "user:password"):
                return True
        return False
    if len(set(val_part)) <= 2 and len(val_part) >= 8:
        return True
    for pfx in PLACEHOLDER_PREFIXES:
        if val_part.startswith(pfx):
            return _is_low_entropy_tail(val_part[len(pfx):])
    return False


_VAR_ASSIGN_RE = re.compile(r'^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*["\']([^"\'\r\n]{2,120})["\']\s*(?:#.*)?$')
_CHR_CALL_RE = re.compile(r"chr\(\s*(\d{2,3})\s*\)")


def _scan_text_lines(rel_posix: str, text: str, line_offset: int = 0) -> list[tuple[str, int, str]]:
    hits: list[tuple[str, int, str]] = []
    seen_lines: set[tuple[int, str]] = set()
    is_scanner_self = rel_posix in ("scripts/secret_scan.py", "nexichat/utils/secret_guard.py")



    def _check_line(lineno: int, line: str, orig_line_hash: str | None = None) -> None:
        for label, pat in SECRET_PATTERNS:
            m = pat.search(line)
            if not m:
                continue
            if is_scanner_self and any(tok in m.group(0) for tok in ("(?:", "(?!", "[A-Za-z", "{20,", "{24,", "\\b", "\\d")):
                continue
            if label == "bare_session_string" and not _is_high_entropy_session_candidate(m.group(1)):
                continue
            if label == "generic_secret_assignment" and m.lastindex and m.group(1):
                raw_v = m.group(1)
                # Skip unquoted ALL_CAPS Python constant references or dotted Python attribute chains (e.g. config.GROQ_API_KEY)
                if ('"' not in m.group(0) and "'" not in m.group(0)):
                    if raw_v.isupper() and "_" in raw_v and not any(c.isdigit() for c in raw_v):
                        continue
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*(?:\.[A-Za-z_][A-Za-z0-9_]*)+", raw_v):
                        continue
            matched_lower = m.group(0).strip(" \"'").lower()
            val_part = _extract_value_part(label, m)
            if _is_allowed_placeholder(label, matched_lower, val_part):
                continue
            if label == "telegram_api_hash" and len(set(m.group(1).lower())) <= 2:
                continue
            if rel_posix.startswith("tests/") and orig_line_hash is not None:
                if (rel_posix, label, orig_line_hash) in ALLOWED_TEST_FIXTURE_HASHES:
                    continue
            key = (lineno, label)
            if key not in seen_lines:
                seen_lines.add(key)
                hits.append((rel_posix, lineno, label))
            break

    lines = text.splitlines()
    local_str_vars: dict[str, str] = {}
    line_hashes = [hashlib.sha256(ln.strip().encode("utf-8")).hexdigest()[:16] for ln in lines]
    for idx, line in enumerate(lines, 1):
        _check_line(line_offset + idx, line, line_hashes[idx - 1])
        # Track simple local string literal assignments for var-concat detection
        vm = _VAR_ASSIGN_RE.match(line)
        if vm and len(local_str_vars) < 200:
            local_str_vars[vm.group(1)] = vm.group(2)

    # U5-4 / V5-4 / R4-Reg10: Collapse "".join([...]) / ''.join((...)) split literals everywhere (incl. tests/)
    for idx, line in enumerate(lines, 1):
        if ".join(" in line:
            def _repl_join(jm: re.Match[str]) -> str:
                body = jm.group(1)
                resolved_parts = []
                for item in body.split(","):
                    tok = item.strip()
                    if not tok:
                        continue
                    if (len(tok) >= 2 and tok[0] in ("'", '"') and tok[-1] == tok[0]):
                        resolved_parts.append(tok[1:-1])
                    elif tok in local_str_vars:
                        resolved_parts.append(local_str_vars[tok])
                return '"' + "".join(resolved_parts) + '"' if resolved_parts else jm.group(0)
            collapsed = _JOIN_LIST_RE.sub(_repl_join, line)
            if collapsed != line:
                _check_line(line_offset + idx, collapsed, line_hashes[idx - 1])
        # Collapse chr(N) chains (e.g. chr(103) + chr(115) + ...)
        if "chr(" in line and line.count("chr(") >= 3:
            def _repl_chr(cm: re.Match[str]) -> str:
                code = int(cm.group(1))
                return '"' + chr(code) + '"' if 32 <= code <= 126 else cm.group(0)
            chr_sub = _CHR_CALL_RE.sub(_repl_chr, line)
            chr_joined = _CONCAT_LIT_RE.sub("", chr_sub)
            if chr_joined != line:
                _check_line(line_offset + idx, chr_joined, line_hashes[idx - 1])
        # Resolve simple var + var or var + "lit" concatenations
        if local_str_vars and "+" in line and "=" in line:
            resolved = line
            for vname, vval in local_str_vars.items():
                if vname in resolved:
                    resolved = re.sub(rf"\b{re.escape(vname)}\b", lambda _m, _v=vval: f'"{_v}"', resolved)
            if resolved != line:
                collapsed_v = _CONCAT_LIT_RE.sub("", resolved)
                _check_line(line_offset + idx, collapsed_v, line_hashes[idx - 1])

    # R5-Reg11: f-string interpolation, bytes.fromhex, and base64.b64decode passes
    import base64 as _b64
    for idx, line in enumerate(lines, 1):
        if local_str_vars and ("{" in line and "}" in line) and ('f"' in line or "f'" in line):
            def _repl_fstr(fm: re.Match[str]) -> str:
                body = fm.group(2)
                def _sub_var(vm: re.Match[str]) -> str:
                    k = vm.group(1).strip()
                    return local_str_vars.get(k, vm.group(0))
                return '"' + re.sub(r"\{([A-Za-z_][A-Za-z0-9_]*)(?:![rsa])?(?::[^}]*)?\}", _sub_var, body) + '"'
            f_resolved = _FSTRING_RE.sub(_repl_fstr, line)
            if f_resolved != line:
                _check_line(line_offset + idx, f_resolved, line_hashes[idx - 1])
        if "fromhex(" in line:
            _fh_line = _CONCAT_LIT_RE.sub("", line)
            for hm in _FROMHEX_RE.finditer(_fh_line):
                try:
                    dec_h = bytes.fromhex(hm.group(1)).decode("utf-8", errors="ignore")
                    if dec_h:
                        _check_line(line_offset + idx, dec_h, line_hashes[idx - 1])
                except Exception:
                    pass
        if "b64decode(" in line:
            _b64_line = _CONCAT_LIT_RE.sub("", line)
            for bm in _B64DEC_RE.finditer(_b64_line):
                try:
                    raw_b = bm.group(1)
                    pad = "=" * ((4 - len(raw_b) % 4) % 4)
                    dec_b = _b64.urlsafe_b64decode(raw_b + pad).decode("utf-8", errors="ignore")
                    if dec_b:
                        _check_line(line_offset + idx, dec_b, line_hashes[idx - 1])
                except Exception:
                    pass

    # R5-Reg11: Multiline "".join([...]) pass (up to 10 lines)
    if ".join(" in text:
        for idx in range(len(lines)):
            if ".join(" not in lines[idx]:
                continue
            window_j = "\n".join(lines[idx : idx + 40])
            def _repl_mjoin(jm: re.Match[str]) -> str:
                body = jm.group(1)
                if local_str_vars:
                    for _vn, _vv in local_str_vars.items():
                        if _vn in body:
                            body = re.sub(rf"\b{re.escape(_vn)}\b", lambda _m, _v=_vv: f'"{_v}"', body)
                parts = _QUOTED_ATOM_RE.findall(body)
                return '"' + "".join(parts) + '"' if parts else jm.group(0)
            collapsed_j = _JOIN_LIST_RE.sub(_repl_mjoin, window_j)
            if collapsed_j != window_j:
                _check_line(line_offset + idx + 1, collapsed_j.splitlines()[0], line_hashes[idx])

    # U5-4 / V5-4: Multi-line / mixed-quote / comment-tolerant string literal concatenation pass (up to 6 lines)
    if _CONCAT_LIT_RE.search(text):
        def _join_preserving_lines(m: re.Match[str]) -> str:
            return ""
        for idx in range(len(lines)):
            window_text = "\n".join(lines[idx : idx + 6])
            if _CONCAT_LIT_RE.search(window_text):
                joined = _CONCAT_LIT_RE.sub(_join_preserving_lines, window_text).splitlines()[0]
                _check_line(line_offset + idx + 1, joined, line_hashes[idx])

    return hits


def _iter_tree_entries(root: pathlib.Path) -> Iterable[tuple[pathlib.Path, pathlib.Path, str]]:
    """Walk directory tree failing closed on symlinks, unreadable dirs, and non-regular files (V5-2)."""
    stack: list[pathlib.Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = sorted(os.scandir(current), key=lambda e: e.name)
        except OSError:
            rel = current.relative_to(root)
            yield current, rel, "unreadable_directory"
            continue
        subdirs: list[pathlib.Path] = []
        for entry in entries:
            p = pathlib.Path(entry.path)
            rel = p.relative_to(root)
            parts = rel.parts
            if entry.is_symlink():
                yield p, rel, "symlink_unscanned"
                continue
            if entry.is_dir(follow_symlinks=False):
                # Skip repo-root VCS/tool dirs EXCEPT .git/config and any .env* files inside them (R3-P0#8)
                if len(parts) == 1 and parts[0] in ROOT_SKIP_DIRS:
                    if parts[0] == ".git":
                        git_cfg = p / "config"
                        if git_cfg.is_file() and not git_cfg.is_symlink():
                            yield git_cfg, git_cfg.relative_to(root), "file"
                        hooks_dir = p / "hooks"
                        if hooks_dir.is_dir() and not hooks_dir.is_symlink():
                            try:
                                for hk in sorted(os.scandir(hooks_dir), key=lambda e: e.name):
                                    if hk.is_file(follow_symlinks=False):
                                        hp = pathlib.Path(hk.path)
                                        yield hp, hp.relative_to(root), "file"
                            except OSError:
                                pass
                    else:
                        _skip_scan_exts = (
                            ".py", ".txt", ".yml", ".yaml", ".ini", ".cfg", ".sh",
                            ".md", ".json", ".js", ".ts", ".toml",
                        )
                        _skip_stack = [p]
                        while _skip_stack:
                            _cur_s = _skip_stack.pop()
                            try:
                                _s_entries = sorted(os.scandir(_cur_s), key=lambda e: e.name)
                            except OSError:
                                continue
                            _s_dirs = []
                            for sub in _s_entries:
                                sp = pathlib.Path(sub.path)
                                if sub.is_symlink():
                                    continue
                                if sub.is_dir(follow_symlinks=False):
                                    _s_dirs.append(sp)
                                elif sub.is_file(follow_symlinks=False) and (
                                    sub.name.startswith(".env")
                                    or pathlib.Path(sub.name).suffix.lower() in _skip_scan_exts
                                ):
                                    yield sp, sp.relative_to(root), "file"
                            _skip_stack.extend(reversed(_s_dirs))
                    continue
                subdirs.append(p)
            elif entry.is_file(follow_symlinks=False):
                yield p, rel, "file"
            else:
                # Non-regular file (FIFO, socket, device) fails closed (V5-2)
                yield p, rel, "non_regular_file_unscanned"
        stack.extend(reversed(subdirs))


def scan_directory(root: pathlib.Path) -> list[tuple[str, int, str]]:
    findings: list[tuple[str, int, str]] = []
    seen_global: set[tuple[str, int, str]] = set()

    def _add(item: tuple[str, int, str]) -> None:
        if item not in seen_global:
            seen_global.add(item)
            findings.append(item)

    for p, rel, kind in _iter_tree_entries(root):
        rel_posix = rel.as_posix()
        if kind != "file":
            _add((rel_posix, 0, kind))
            continue

        try:
            st = p.lstat()
        except OSError:
            _add((rel_posix, 0, "unreadable_file"))
            continue

        if not stat.S_ISREG(st.st_mode):
            _add((rel_posix, 0, "non_regular_file_unscanned"))
            continue

        # Allow empty cache/.gitkeep placeholder ONLY (V5-2)
        if rel_posix == "cache/.gitkeep" and st.st_size == 0:
            continue

        suffix = p.suffix.lower()
        # Inside __pycache__, skip only genuine .pyc/.pyo bytecode with ZERO trailing bytes (R4-Reg10/R5-Reg11)
        if "__pycache__" in rel.parts and suffix in (".pyc", ".pyo"):
            try:
                import io as _io
                import marshal as _marshal
                import types as _types
                with p.open("rb") as fh:
                    pyc_raw = fh.read(MAX_SCAN_BYTES + 1)
                if len(pyc_raw) >= 16 and pyc_raw[2:4] == b"\r\n":
                    _magic_num = int.from_bytes(pyc_raw[:2], "little")
                    if 3300 <= _magic_num <= 3700:
                        try:
                            _bio = _io.BytesIO(pyc_raw[16:])
                            _code_obj = _marshal.load(_bio)
                            if isinstance(_code_obj, _types.CodeType) and _bio.tell() == len(pyc_raw) - 16:
                                continue
                        except Exception:
                            pass
            except OSError:
                _add((rel_posix, 0, "unreadable_file"))
                continue

        if suffix in FLAGGED_OPAQUE_SUFFIXES:
            _add((rel_posix, 0, f"opaque_archive_or_db:{suffix.lstrip('.')}"))
            continue

        if st.st_size > MAX_SCAN_BYTES:
            _add((rel_posix, 0, "oversized_file_unscanned"))
            continue

        if suffix in STATIC_MEDIA_SUFFIXES:
            try:
                with p.open("rb") as fh:
                    hdr = fh.read(16)
                    if _has_real_media_magic(suffix, hdr):
                        # Scan ALL printable ASCII runs across the entire media file in chunks (catches >300KiB PNG appends)
                        tail_b = b""
                        while True:
                            chunk_b = fh.read(CHUNK_BYTES)
                            if not chunk_b:
                                break
                            win_b = tail_b + chunk_b
                            printable = re.sub(rb"[^\x20-\x7e\n\r\t]+", b"\n", win_b).decode("ascii", errors="ignore")
                            for h in _scan_text_lines(rel_posix, printable):
                                _add(h)
                            tail_b = chunk_b[-OVERLAP_BYTES:]
                        continue
            except OSError:
                _add((rel_posix, 0, "unreadable_file"))
                continue

        try:
            with p.open("rb") as fh:
                if st.st_size <= CHUNK_BYTES:
                    raw = fh.read()
                    for text in _decode_chunk_variants(raw):
                        for h in _scan_text_lines(rel_posix, text):
                            _add(h)
                else:
                    # Chunked streaming scan with accurate line offsets across overlap (V5-7)
                    tail = b""
                    tail_lines = 0
                    line_offset = 0
                    while True:
                        chunk = fh.read(CHUNK_BYTES)
                        if not chunk:
                            break
                        window = tail + chunk
                        win_line_offset = max(0, line_offset - tail_lines)
                        for text in _decode_chunk_variants(window):
                            for h in _scan_text_lines(rel_posix, text, line_offset=win_line_offset):
                                _add(h)
                        line_offset += chunk.count(b"\n")
                        tail = chunk[-OVERLAP_BYTES:]
                        tail_lines = tail.count(b"\n")
        except OSError:
            _add((rel_posix, 0, "unreadable_file"))
            continue
    return findings


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if len(args) > 1:
        print("Usage: python3 scripts/secret_scan.py [root_dir]", file=sys.stderr)
        return 2
    root = pathlib.Path(args[0]).resolve() if args else pathlib.Path(__file__).resolve().parents[1]
    if not root.exists() or not root.is_dir():
        print(f"Usage: python3 scripts/secret_scan.py [root_dir] (invalid directory: {root})", file=sys.stderr)
        return 2
    findings = scan_directory(root)
    if findings:
        for rel, lineno, label in findings:
            print(f"[SECRET-SCAN FAIL] {rel}:{lineno}:{label}", file=sys.stderr)
        return 1
    print("Secret scan OK (0 findings)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
