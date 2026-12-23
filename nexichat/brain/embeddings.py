"""NexiCore v4.0 Micro-Module — Zero-Dependency Hinglish Subword Vector Embeddings & Cosine Similarity."""

from __future__ import annotations

import math
import re
from typing import List


def _fnv1a_32(token: str) -> int:
    h = 2166136261
    for ch in token:
        h ^= ord(ch)
        h = (h * 16777619) & 0xFFFFFFFF
    return h


def compute_lightweight_embedding(text: str, *, dims: int = 48) -> List[float]:
    """Zero-dependency normalized word + char-trigram embedding (tolerant to Hinglish spelling variants)."""
    dims = int(dims) if (dims is not None and int(dims) > 0) else 48
    vec = [0.0] * dims
    cleaned = re.sub(r"[^a-z0-9\u0900-\u097f\s]", " ", str(text or "").lower())
    tokens = [t for t in cleaned.split() if len(t) >= 2]
    for tok in tokens:
        h = _fnv1a_32(tok)
        vec[h % dims] += 1.5 if ((h >> 8) & 1) == 0 else -1.5
        if len(tok) >= 3:
            for i in range(len(tok) - 2):
                tri = tok[i : i + 3]
                th = _fnv1a_32(tri)
                vec[th % dims] += 0.6 if ((th >> 8) & 1) == 0 else -0.6
    norm = math.sqrt(sum(v * v for v in vec))
    if norm <= 0.0:
        return vec
    return [round(v / norm, 5) for v in vec]


def cosine_sim(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    try:
        if not all(math.isfinite(x) for x in a) or not all(math.isfinite(y) for y in b):
            return 0.0
        dot = sum(x * y for x, y in zip(a, b, strict=True))
        na = math.sqrt(sum(x * x for x in a))
        nb = math.sqrt(sum(y * y for y in b))
    except (TypeError, ValueError):
        return 0.0
    if not (math.isfinite(na) and math.isfinite(nb)) or na <= 0.0 or nb <= 0.0:
        return 0.0
    res = dot / (na * nb)
    return res if math.isfinite(res) else 0.0
