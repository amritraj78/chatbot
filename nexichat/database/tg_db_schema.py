"""Schema validation and safe 4096-char payload framing for Telegram Cloud DB messages (A36, N4-50)."""

from __future__ import annotations

import json
from typing import Any, Dict

_TG_SAFE_TEXT_LIMIT = 4000


def enforce_tg_db_payload_limit(text: str, *, max_len: int = _TG_SAFE_TEXT_LIMIT) -> str:
    """
    Guarantee Telegram DB text never exceeds Telegram's 4096-char ceiling (avoiding MESSAGE_TOO_LONG)
    without ever slicing JSON mid-object into corrupt half-JSON (A36, N4-50).
    """
    raw = str(text or "")
    cap = max(256, min(4090, int(max_len or _TG_SAFE_TEXT_LIMIT)))
    if len(raw) <= cap:
        return raw

    if "```json" in raw:
        prefix, _, rest = raw.partition("```json")
        body, _, tail = rest.partition("```")
        is_signed = "#sig:" in tail.lower()
        preserved_tail = tail if is_signed else ""
        try:
            parsed = json.loads(body.strip())
            compact = (
                prefix.rstrip()
                + "\n```json\n"
                + json.dumps(parsed, separators=(",", ":"), ensure_ascii=False, default=str)
                + "\n```"
                + preserved_tail
            )
            if len(compact) <= cap:
                return compact
        except Exception:
            pass
        if is_signed:
            raise ValueError("Signed Telegram DB payload exceeds safe 4096-char limit; refusing to truncate or strip #SIG (P2.2/R4-2)")
        safe_stub = prefix.rstrip() + "\n```json\n{\"_truncated\":true}\n```"
        if len(safe_stub) <= cap:
            return safe_stub
        return safe_stub[: cap - 4].rstrip()

    trimmed = raw[: cap - 16].rstrip()
    if trimmed.count("```") % 2 == 1:
        trimmed += "\n```"
    return trimmed


def _valid_ref_dict(obj: Any) -> Dict[str, Any]:
    """Validate nested {peer, mid} or {p, m} pointer refs in master index (N4-50)."""
    if not isinstance(obj, dict):
        return {}
    out: Dict[str, Any] = {}
    for k, v in obj.items():
        if isinstance(v, dict):
            mid = v.get("mid", v.get("m"))
            if mid is not None:
                try:
                    if int(mid) <= 0:
                        continue
                except (ValueError, TypeError):
                    continue
            out[str(k)] = v
        elif isinstance(v, (int, str, list)):
            out[str(k)] = v
    return out


def validate_master_index_schema(data: Any) -> Dict[str, Any]:
    """
    Validate and normalize a parsed #MASTER_INDEX JSON payload so malformed or partial
    Telegram channel edits can never crash startup restore (A36, N4-50).
    """
    if not isinstance(data, dict):
        return {}
    out: Dict[str, Any] = dict(data)
    out.update({
        "v": int(data.get("v") or 5) if str(data.get("v") or "").isdigit() else 5,
        "snap": data.get("snap") if isinstance(data.get("snap"), dict) else {},
        "snap_hist": [x for x in (data.get("snap_hist") or []) if isinstance(x, dict)] if isinstance(data.get("snap_hist"), list) else [],
        "shards": _valid_ref_dict(data.get("shards")),
        "buckets": _valid_ref_dict(data.get("buckets")),
        "tl": _valid_ref_dict(data.get("tl")),
        "stk": data.get("stk") if isinstance(data.get("stk"), dict) else {},
        "grp": data.get("grp") if isinstance(data.get("grp"), dict) else {},
        "sl_vault": data.get("sl_vault") if isinstance(data.get("sl_vault"), dict) else {},
        "users": _valid_ref_dict(data.get("users")),
    })
    return out


def compact_dm_transcript_lines(
    lines: Any,
    *,
    max_turns: int = 24,
    max_line_chars: int = 260,
) -> list[str]:
    """Keep the newest bounded DM transcript turns and trim oversized pasted walls cleanly."""
    if not isinstance(lines, (list, tuple)):
        return []
    keep = max(1, int(max_turns))
    cap = max(40, int(max_line_chars))
    cleaned: list[str] = []
    for raw in lines[-keep:]:
        s = " ".join(str(raw or "").split()).strip()
        if not s:
            continue
        if len(s) > cap:
            s = s[: cap - 1].rstrip() + "…"
        cleaned.append(s)
    return cleaned
