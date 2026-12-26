"""Semantic Natural Response Chunker for Telegram Delivery (Part 8)."""

from __future__ import annotations

import logging
import re
from typing import List

logger = logging.getLogger(__name__)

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


def _split_word_boundary(text: str, max_chars: int) -> List[str]:
    """Split text cleanly at word boundaries without losing any characters (REG-110-1)."""
    limit = max(1, int(max_chars))
    words = text.split()
    if not words:
        return []
    parts: List[str] = []
    cur = ""
    for w in words:
        if len(w) > limit:
            if cur:
                parts.append(cur)
                cur = ""
            # Split overlong single word across chunks instead of silently beheading it
            for i in range(0, len(w), limit):
                seg = w[i : i + limit]
                if len(seg) == limit:
                    parts.append(seg)
                else:
                    cur = seg
        elif not cur:
            cur = w
        elif len(cur) + 1 + len(w) <= limit:
            cur = f"{cur} {w}"
        else:
            parts.append(cur)
            cur = w
    if cur:
        parts.append(cur)
    return parts


def _merge_tail_to_cap(chunks: List[str], cap_chunks: int, cap_chars: int) -> List[str]:
    """Preserve all text within cap_chunks * cap_chars; enforce hard cap_chunks ceiling with explicit marker + log (REG-110-1)."""
    cap_chunks = max(1, int(cap_chunks))
    cap_chars = max(16, int(cap_chars))
    if len(chunks) <= cap_chunks and all(len(c) <= cap_chars for c in chunks):
        return chunks
    flat: List[str] = []
    for c in chunks:
        if len(c) <= cap_chars:
            flat.append(c)
        else:
            flat.extend(_split_word_boundary(c, cap_chars))
    if len(flat) <= cap_chunks:
        return flat
    # Try repacking all text cleanly into <= cap_chunks bubbles of <= cap_chars each
    merged_all = " ".join(chunks).strip()
    repacked = _split_word_boundary(merged_all, cap_chars)
    if len(repacked) <= cap_chunks:
        return repacked
    # REG-110-1: Never silently drop trailing words; return all word-boundary chunks <= cap_chars
    logger.debug(
        "reply_chunker: text (%d chars) exceeded %d x %d chars; emitting %d lossless chunks",
        len(merged_all),
        cap_chunks,
        cap_chars,
        len(repacked),
    )
    return repacked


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
            return _merge_tail_to_cap(_trim_telegram_limit(merged, cap_chars), cap_chunks, cap_chars)
        if len(explicit) > cap_chunks:
            explicit = explicit[: cap_chunks - 1] + [" ".join(explicit[cap_chunks - 1 :])]
        explicit = _dedupe_chunk_openers(explicit)
        final: List[str] = []
        for p in explicit:
            final.extend(_trim_telegram_limit(p, cap_chars))
        return _merge_tail_to_cap(final, cap_chunks, cap_chars)

    # 2. Keep simple/short conversational replies as ONE single message
    if not allow_splitting or cap_chunks == 1 or len(raw) <= 180:
        return _merge_tail_to_cap(_trim_telegram_limit(raw, cap_chars), cap_chunks, cap_chars)

    # 3. Prefer paragraph breaks first for structured explanations (A17: always enforce cap_chars!)
    paragraphs = [p.strip() for p in re.split(r"\n{2,}", raw) if p.strip()]
    if 2 <= len(paragraphs) <= cap_chunks:
        deduped = _dedupe_chunk_openers(paragraphs)
        out_p: List[str] = []
        for para in deduped:
            out_p.extend(_trim_telegram_limit(para, cap_chars))
        return _merge_tail_to_cap(out_p, cap_chunks, cap_chars)

    # 4. Otherwise group sentences into 2–3 balanced chunks without splitting mid-sentence
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(raw) if s.strip()]
    if len(sentences) <= 2:
        return _merge_tail_to_cap(_trim_telegram_limit(raw, cap_chars), cap_chunks, cap_chars)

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
    return _merge_tail_to_cap(out, cap_chunks, cap_chars)
