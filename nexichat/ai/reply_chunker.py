"""Semantic Natural Response Chunker for Telegram Delivery (Part 8)."""

from __future__ import annotations

import re
from typing import List

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?।])\s+")
_DUP_GREETING_RE = re.compile(
    r"^(?:hii+|hey+|hello|namaste|good\s+(?:morning|afternoon|evening|night)|haan\s+haan|ok\s+ok)\b[\s,!.]*",
    re.IGNORECASE,
)


def _trim_telegram_limit(text: str, max_chars: int) -> List[str]:
    limit = max(200, min(4096, int(max_chars)))
    if len(text) <= limit:
        return [text]
    parts: List[str] = []
    rem = text
    while len(rem) > limit:
        cut = rem.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = rem.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(rem[:cut].strip())
        rem = rem[cut:].strip()
    if rem:
        parts.append(rem)
    return parts


def _dedupe_chunk_openers(chunks: List[str]) -> List[str]:
    """Avoid repeated greetings/acknowledgements on chunk 2+."""
    if len(chunks) <= 1:
        return chunks
    out = [chunks[0]]
    seen_low = {chunks[0].strip().lower()}
    for c in chunks[1:]:
        cleaned = _DUP_GREETING_RE.sub("", c.strip()).strip() or c.strip()
        low = cleaned.lower()
        if cleaned and low not in seen_low:
            seen_low.add(low)
            out.append(cleaned)
    return out


def chunk_natural_reply(
    reply_text: str,
    *,
    max_chunks: int = 3,
    max_chunk_chars: int = 4000,
    allow_splitting: bool = True,
) -> List[str]:
    """
    Split a single coherent reply into 1 to `max_chunks` natural Telegram messages
    only when it genuinely improves readability or respects explicit `||` bubbles.
    """
    raw = str(reply_text or "").strip()
    if not raw:
        return []
    cap_chunks = max(1, min(4, int(max_chunks)))
    cap_chars = max(200, min(4096, int(max_chunk_chars)))

    # 1. Explicit bubble delimiter '||' from persona/humanizer
    if "||" in raw:
        explicit = [p.strip() for p in raw.split("||") if p.strip()]
        if not allow_splitting or cap_chunks == 1:
            merged = " ".join(explicit)
            return _trim_telegram_limit(merged, cap_chars)
        if len(explicit) > cap_chunks:
            explicit = explicit[: cap_chunks - 1] + [" ".join(explicit[cap_chunks - 1 :])]
        explicit = _dedupe_chunk_openers(explicit)
        final: List[str] = []
        for p in explicit:
            final.extend(_trim_telegram_limit(p, cap_chars))
        return final[:cap_chunks] if len(final) <= cap_chunks else final

    # 2. Keep simple/short conversational replies as ONE single message
    if not allow_splitting or cap_chunks == 1 or len(raw) <= 180:
        return _trim_telegram_limit(raw, cap_chars)

    # 3. Prefer paragraph breaks first for structured explanations (A17: always enforce cap_chars!)
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", raw) if p.strip()]
    if 2 <= len(paragraphs) <= cap_chunks:
        deduped = _dedupe_chunk_openers(paragraphs)
        out_p: List[str] = []
        for para in deduped:
            out_p.extend(_trim_telegram_limit(para, cap_chars))
        return out_p

    # 4. Otherwise group sentences into 2–3 balanced chunks without splitting mid-sentence
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(raw) if s.strip()]
    if len(sentences) <= 2:
        return _trim_telegram_limit(raw, cap_chars)

    target_chunks = min(cap_chunks, 2 if len(raw) < 380 else 3)
    target_len = max(80, len(raw) // target_chunks)
    grouped: List[str] = []
    buf: List[str] = []
    buf_len = 0
    for idx, sent in enumerate(sentences):
        remaining_sents = len(sentences) - idx
        remaining_slots = target_chunks - len(grouped)
        if buf and (buf_len + len(sent) > target_len and remaining_slots > 1) and remaining_sents >= remaining_slots:
            grouped.append(" ".join(buf))
            buf = [sent]
            buf_len = len(sent)
        else:
            buf.append(sent)
            buf_len += len(sent) + 1
    if buf:
        grouped.append(" ".join(buf))

    grouped = _dedupe_chunk_openers(grouped)
    out: List[str] = []
    for g in grouped:
        out.extend(_trim_telegram_limit(g, cap_chars))
    return out
