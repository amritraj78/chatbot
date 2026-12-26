"""Shared SSRF guard, redirect-safe fetcher & bounded HTTP response reader (A40, N4-21, N5-2)."""

from __future__ import annotations

import ipaddress
import socket
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple
from urllib.parse import urljoin, urlparse

_BLOCKED_HOSTS = frozenset(
    {
        "localhost",
        "localhost.localdomain",
        "metadata.google.internal",
        "metadata.goog",
        "169.254.169.254",
        "0.0.0.0",
        "::1",
    }
)


def _parse_ip_strict(host: str) -> Optional[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """Parse standard, integer, hex, and octal IPv4/IPv6 forms (N4-21)."""
    clean = host.strip().strip("[]")
    if not clean:
        return None
    try:
        return ipaddress.ip_address(clean)
    except ValueError:
        pass
    # Handle integer / hex / octal IPv4 forms via inet_aton (e.g., 2130706433, 0x7f000001, 0177.0.0.1)
    try:
        packed = socket.inet_aton(clean)
        return ipaddress.IPv4Address(packed)
    except OSError:
        return None


def _is_blocked_ip(ip_str: str) -> bool:
    ip = _parse_ip_strict(ip_str)
    if ip is None:
        return True
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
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
    if parsed.username or parsed.password:
        return False
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host or host in _BLOCKED_HOSTS or host.endswith((".local", ".internal", ".localhost")):
        return False
    parsed_ip = _parse_ip_strict(host)
    if parsed_ip is not None:
        return not _is_blocked_ip(str(parsed_ip))
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80))
            if not infos:
                return False
            for info in infos:
                if _is_blocked_ip(info[4][0]):
                    return False
        except Exception:
            return False
    return True


def validate_outbound_url(url: str, *, resolve_dns: bool = False) -> str:
    """Validate an outbound HTTP(S) URL against SSRF rules; raise ValueError if unsafe."""
    clean = str(url or "").strip()
    if not is_safe_public_url(clean, resolve_dns=resolve_dns):
        raise ValueError(f"Blocked unsafe outbound URL: {clean[:80]}")
    return clean


def read_bounded_bytes(resp: Any, *, max_bytes: int = 10 * 1024 * 1024) -> bytes:
    """Read at most max_bytes from a requests/httpx/urllib-like response to prevent OOM."""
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
    if hasattr(resp, "iter_bytes"):
        for chunk in resp.iter_bytes(chunk_size=65536):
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


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def safe_http_get_bytes(
    url: str,
    *,
    timeout: float = 10.0,
    max_bytes: int = 5 * 1024 * 1024,
    max_redirects: int = 3,
    headers: Optional[Dict[str, str]] = None,
    resolve_dns: bool = True,
) -> Tuple[int, Dict[str, str], bytes]:
    """Perform a redirect-validated, SSRF-safe, byte-bounded HTTP GET using stdlib urllib (N4-21)."""
    current_url = str(url or "").strip()
    opener = urllib.request.build_opener(_NoRedirectHandler())
    req_headers = dict(headers or {})
    req_headers.setdefault("User-Agent", "Mozilla/5.0 (compatible; NexiChat/1.0)")

    for _hop in range(max(0, int(max_redirects)) + 1):
        if not is_safe_public_url(current_url, resolve_dns=resolve_dns):
            raise ValueError(f"Blocked unsafe URL target: {current_url[:120]}")
        req = urllib.request.Request(current_url, headers=req_headers, method="GET")
        try:
            with opener.open(req, timeout=float(timeout)) as resp:
                status = int(getattr(resp, "status", 200) or 200)
                resp_headers = {str(k).lower(): str(v) for k, v in dict(resp.headers or {}).items()}
                body = read_bounded_bytes(resp, max_bytes=max_bytes)
                return status, resp_headers, body
        except urllib.error.HTTPError as exc:
            status = int(getattr(exc, "code", 0) or 0)
            resp_headers = {str(k).lower(): str(v) for k, v in dict(getattr(exc, "headers", None) or {}).items()}
            if status in (301, 302, 303, 307, 308) and resp_headers.get("location"):
                current_url = urljoin(current_url, resp_headers["location"])
                continue
            body = b""
            try:
                body = read_bounded_bytes(exc, max_bytes=min(max_bytes, 262144))
            except Exception:
                body = b""
            return status, resp_headers, body
    raise ValueError("Too many HTTP redirects")
