"""Telegram Cloud DM transcript formatting & structured field codec."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from nexichat.utils.tg_compat import redact_secrets

_IST_TIMEZONE = timezone(timedelta(hours=5, minutes=30))
_RE_BUBBLE_SEP = re.compile(r"\s*\|\|\s*")

_DM_FILLER_SUMMARY_RE = re.compile(
    r"^[\s.!👍🙏❤️😂😊]*(?:ok+|hm+|ha+n?|hn+|k+|bye+|good\s+night|goodnight|gn|hi+|hey+|hello|theek|thk|achh?a)"
    r"(?:[\s.!👍🙏❤️😂😊]+(?:ok+|hm+|ha+n?|hn+|k+|bye+|good\s+night|goodnight|gn|hi+|hey+|hello|theek|thk|achh?a))*[\s.!👍🙏❤️😂😊]*$",
    re.IGNORECASE,
)


def _sanitize_tg_backup_text(raw: str) -> str:
    """Prevent '||', stray Markdown '*' / '_' / '`' from corrupting Telegram DB formatting."""
    cleaned = redact_secrets((raw or "").replace("\n", " ").strip())
    while "||" in cleaned:
        cleaned = _RE_BUBBLE_SEP.sub(" / ", cleaned)
    cleaned = cleaned.replace("**", "").replace("__", "").replace("*", "").replace("`", "'").replace("[", "(").replace("]", ")")
    return cleaned.strip()


_FACT_SPAM_BLOCK_RE = re.compile(
    r"(?:apna\s+ek\s+photo|pic\s+bhej|photo\s+bhej|photo\s+nahi\s+dikhaogi|do\s+me\s+dp|standing\s+pill|i\s+love\s+you)",
    re.IGNORECASE,
)


def sanitize_topics_list(topics: Optional[List[str]], *, max_items: int = 8) -> List[str]:
    """Strip legacy '| Talked:' / Summary bleed from topic tags and deduplicate cleanly."""
    out: List[str] = []
    seen = set()
    for raw in topics or []:
        if not raw:
            continue
        # Strip any legacy corruption like 'work | Talked: ...' or 'music | Facts: ...'
        base = re.split(r"\s*\|\s*(?:talked|facts|topics|summary)\s*:", str(raw), maxsplit=1, flags=re.IGNORECASE)[0]
        for piece in base.split(","):
            tok = _sanitize_tg_backup_text(piece).strip(" |,.;:-")
            low = tok.lower()
            if not tok or low in ("general", "none", "n/a") or "|" in tok:
                continue
            if len(tok) > 24 or len(tok.split()) > 2:
                continue
            if low not in seen:
                seen.add(low)
                out.append(tok)
                if len(out) >= max_items:
                    return out
    return out


def sanitize_facts_list(facts: Optional[List[str]], *, max_items: int = 6) -> List[str]:
    """Deduplicate exact/prefix-overlapping facts and filter out raw spam/photo-begging dumps."""
    cleaned: List[str] = []
    seen = set()
    for raw in facts or []:
        if not raw:
            continue
        f = _sanitize_tg_backup_text(str(raw)).strip(" ;,.-")
        low = f.lower()
        if not f or low in ("none", "n/a") or len(f) > 105:
            continue
        if _FACT_SPAM_BLOCK_RE.search(f):
            continue
        if low in seen:
            continue
        # Drop near-duplicate prefix overlaps (e.g. 'sorry abhi mood off hai kya' + 'sorry abhi mood off hai kya bio...')
        if any(low.startswith(prev + " ") or prev.startswith(low + " ") for prev in seen):
            continue
        seen.add(low)
        cleaned.append(f)
        if len(cleaned) >= max_items:
            break
    return cleaned


def build_smart_dm_summary(
    turns: List[Dict[str, Any]],
    *,
    facts: Optional[List[str]] = None,
    topics: Optional[List[str]] = None,
    fallback_summary: str = "",
) -> str:
    """Build a crisp, informative 1-line DM session summary instead of copying 'Haan'/'Ok'."""
    parts: List[str] = []
    clean_facts = sanitize_facts_list(facts, max_items=2)
    if clean_facts:
        parts.append("Facts: " + ", ".join(clean_facts))
    clean_topics = sanitize_topics_list(topics, max_items=3)
    if clean_topics:
        parts.append("Topics: " + ", ".join(clean_topics))

    meaningful_user_lines: List[str] = []
    for t in reversed(turns or []):
        if t.get("role") != "user":
            continue
        txt = _sanitize_tg_backup_text(str(t.get("text") or ""))
        if not txt or _DM_FILLER_SUMMARY_RE.match(txt):
            continue
        if len(txt.split()) >= 3:
            meaningful_user_lines.append(txt[:90])
            break
    if meaningful_user_lines:
        parts.append("Talked: " + meaningful_user_lines[0])
    elif fallback_summary:
        fb = _sanitize_tg_backup_text(fallback_summary)
        if fb and not _DM_FILLER_SUMMARY_RE.match(fb):
            parts.append(fb[:120])

    return " | ".join(parts)[:240]


def _format_dm_transcript_block(
    user_id: int,
    user_name: str,
    turns: List[Dict[str, Any]],
    *,
    bot_id: Optional[Any] = None,
    bot_label: str = "Anshika",
    topics: Optional[List[str]] = None,
    facts: Optional[List[str]] = None,
    summary: str = "",
) -> str:
    """Format a compact, parseable DM transcript entry for Telegram DB channel backup."""
    safe_name = _sanitize_tg_backup_text(user_name or "Friend")[:60]
    bot_id_str = str(bot_id) if bot_id is not None else "main"
    clean_topics = sanitize_topics_list(topics, max_items=6)
    clean_facts = sanitize_facts_list(facts, max_items=5)
    topics_str = ", ".join(clean_topics) if clean_topics else "general"
    facts_str = "; ".join(clean_facts) or "none"
    summary_str = build_smart_dm_summary(turns, facts=clean_facts, topics=clean_topics, fallback_summary=summary or "")

    lines = []
    for turn in turns[-24:]:
        speaker = "User" if turn.get("role") == "user" else "Anshika"
        raw_t = _sanitize_tg_backup_text(str(turn.get("text") or ""))[:220]
        if raw_t:
            lines.append(f"{speaker}: {raw_t}")

    from nexichat.database.tg_db_schema import compact_dm_transcript_lines
    lines = compact_dm_transcript_lines(lines, max_turns=24, max_line_chars=240)
    transcript_body = "\n".join(lines)
    if len(transcript_body) > 2600:
        transcript_body = transcript_body[-2600:]

    header = (
        f"✦ **#DATABASE #DM_CHAT** ✦\n"
        f"━━━━━━━━━━━━━━━━━━━━━\n"
        f"🤖 **Bot:** {bot_label}\n"
        f"🆔 **BotID:** `{bot_id_str}`\n"
        f"👤 **User:** {safe_name}\n"
        f"🆔 **UserID:** `{user_id}`\n"
        f"🏷️ **Topics:** {topics_str}\n"
        f"📌 **Facts:** {facts_str}\n"
    )
    if summary_str:
        header += f"🧠 **Summary:** {summary_str}\n"
    header += (
        f"💬 **Transcript:**\n"
        f"{transcript_body}\n"
        f"📅 **Date:** {datetime.now(_IST_TIMEZONE).strftime('%Y-%m-%d %H:%M:%S.%f')[:-3] + ' IST'}\n"
        f"━━━━━━━━━━━━━━━━━━━━━"
    )
    return header


def _strip_header_md(val: str) -> str:
    """Strip only leading closing bold markers left after splitting '**Field:** value'."""
    s = val.strip()
    if s.startswith("**"):
        s = s[2:].strip()
    return s


_COMMON_FIELD_PATTERNS: Dict[str, re.Pattern[str]] = {
    fname: re.compile(rf"^[^A-Za-z0-9_]*{re.escape(fname)}\s*:", re.IGNORECASE)
    for fname in (
        "bot", "botid", "user", "userid", "topics", "facts", "summary",
        "transcript", "date", "question", "q", "answer", "a", "trigger",
        "type", "content", "reply",
    )
}


def _parse_multiline_fields(text: str, field_names: List[str]) -> dict:
    """Parse structured fields (including multiline values) from logged Telegram DB messages."""
    parsed = {}
    current_key = None
    for line in text.split("\n"):
        line_s = line.strip()
        if line_s.startswith(("━", "✦")):
            current_key = None
            continue
        if current_key == "transcript":
            meta_prefix = line_s.lstrip("🤖🧠📅*• \t").lower()
            if meta_prefix.startswith(("date:", "**date:", "learned by:", "bot:")):
                current_key = None
            elif line_s:
                parsed[current_key] = (parsed.get(current_key, "") + "\n" + line_s).strip()
            continue
        matched_key = None
        for fname in field_names:
            fkey = fname.lower()
            fpat = _COMMON_FIELD_PATTERNS.get(fkey)
            if fpat is not None:
                m = fpat.search(line_s)
                if m:
                    matched_key = fkey
                    parsed[matched_key] = _strip_header_md(line_s[m.end():])
                    break
            else:
                m_dyn = re.match(rf"^[^A-Za-z0-9_]*{re.escape(fkey)}\s*:", line_s, re.IGNORECASE)
                if m_dyn:
                    matched_key = fkey
                    parsed[matched_key] = _strip_header_md(line_s[m_dyn.end():])
                    break
        if matched_key:
            current_key = matched_key
        elif current_key and line_s:
            meta_prefix = line_s.lstrip("🤖🧠📅*• \t").lower()
            if meta_prefix.startswith(("learned by:", "date:", "bot:")):
                current_key = None
            else:
                parsed[current_key] = (parsed[current_key] + "\n" + line_s).strip()
    return parsed
