"""Shared SSRF guard & bounded HTTP response reader (A40)."""

from __future__ import annotations

import ipaddress
import socket
from typing import Any
from urllib.parse import urlparse

_BLOCKED_HOSTS = frozenset({"localhost", "metadata.google.internal", "169.254.169.254"})


def _is_blocked_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def is_safe_public_url(url: str, *, resolve_dns: bool = False) -> bool:
    """Return True only for http(s) URLs targeting public, non-internal hosts."""
    try:
        parsed = urlparse(str(url or "").strip())
    except Exception:
        return False
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").strip().lower()
    if not host or host in _BLOCKED_HOSTS or host.endswith(".local") or host.endswith(".internal"):
        return False
    try:
        ipaddress.ip_address(host)
        return not _is_blocked_ip(host)
    except ValueError:
        pass
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, None)
            if not infos:
                return False
            for info in infos:
                if _is_blocked_ip(info[4][0]):
                    return False
        except Exception:
            return False
    return True


def read_bounded_bytes(resp: Any, *, max_bytes: int = 10 * 1024 * 1024) -> bytes:
    """Read at most max_bytes from a requests/urllib-like response to prevent OOM."""
    limit = max(1024, int(max_bytes))
    chunks = []
    total = 0
    if hasattr(resp, "iter_content"):
        for chunk in resp.iter_content(chunk_size=65536):
            if not chunk:
                continue
            total += len(chunk)
            if total > limit:
                raise ValueError(f"Response exceeded max size limit ({limit} bytes)")
            chunks.append(chunk)
        return b"".join(chunks)
    if hasattr(resp, "read"):
        data = resp.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"Response exceeded max size limit ({limit} bytes)")
        return data
    raw = getattr(resp, "content", b"") or b""
    if len(raw) > limit:
        raise ValueError(f"Response exceeded max size limit ({limit} bytes)")
    return raw
