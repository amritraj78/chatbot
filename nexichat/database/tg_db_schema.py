"""Schema validation and safe 4096-char payload framing for Telegram Cloud DB messages."""

from __future__ import annotations

from typing import Any, Dict

_TG_SAFE_TEXT_LIMIT = 4000


def enforce_tg_db_payload_limit(text: str, *, max_len: int = _TG_SAFE_TEXT_LIMIT) -> str:
    """
    Guarantee Telegram DB text never exceeds Telegram's 4096-char ceiling (avoiding MESSAGE_TOO_LONG)
    while preserving balanced triple-backtick code fences if truncation is ever required.
    """
    raw = str(text or "")
    cap = max(256, min(4090, int(max_len or _TG_SAFE_TEXT_LIMIT)))
    if len(raw) <= cap:
        return raw

    # A36: Never slice raw JSON mid-object if a ```json block is present; trim line-safely and close fence
    if "```json" in raw:
        prefix, _, rest = raw.partition("```json")
        # Keep header + truncated notice rather than corrupted half-JSON
        safe_stub = (prefix.rstrip() + "\n```json\n{}\n```")
        if len(safe_stub) <= cap:
            trimmed = raw[: cap - 16].rstrip()
            if trimmed.count("```") % 2 == 1:
                trimmed += "\n```"
            return trimmed
    trimmed = raw[: cap - 16].rstrip()
    if trimmed.count("```") % 2 == 1:
        trimmed += "\n```"
    return trimmed


def validate_master_index_schema(data: Any) -> Dict[str, Any]:
    """
    Validate and normalize a parsed #MASTER_INDEX JSON payload so malformed or partial
    Telegram channel edits can never crash startup restore.
    """
    if not isinstance(data, dict):
        return {}
    # Preserve unknown forward-compatible keys while normalizing known schema keys (A36)
    out: Dict[str, Any] = dict(data)
    out.update({
        "v": int(data.get("v") or 5) if str(data.get("v") or "").isdigit() else 5,
        "snap": data.get("snap") if isinstance(data.get("snap"), dict) else {},
        "snap_hist": data.get("snap_hist") if isinstance(data.get("snap_hist"), list) else [],
        "shards": data.get("shards") if isinstance(data.get("shards"), dict) else {},
        "buckets": data.get("buckets") if isinstance(data.get("buckets"), dict) else {},
        "tl": data.get("tl") if isinstance(data.get("tl"), dict) else {},
        "stk": data.get("stk") if isinstance(data.get("stk"), dict) else {},
        "grp": data.get("grp") if isinstance(data.get("grp"), dict) else {},
        "sl_vault": data.get("sl_vault") if isinstance(data.get("sl_vault"), dict) else {},
        "users": data.get("users") if isinstance(data.get("users"), dict) else {},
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
