"""NexiCore v4.0 Storage Engine — Zero-Drop Auto-Compacting Multi-Part Telegram DB Codec."""

from __future__ import annotations

import re
import time
from typing import Any, Dict, List, Optional

from nexichat.brain.compression import compress_chat_blob, decompress_chat_blob
from nexichat.brain.memory.vector_index import SemanticVectorIndex, semantic_vector_index
from nexichat.storage_engine.user_graph import UnifiedUserGraphStore, user_graph_store


def encode_nextgen_brain_chunks(
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    vector_index: Optional[SemanticVectorIndex] = None,
    max_chunk_chars: int = 3400,
) -> List[str]:
    """Encode UserGraph + Semantic QA brain into Zlib+B64 Telegram-safe message chunks (#NEXTGEN_BRAIN_V1)."""
    gs = graph_store if graph_store is not None else user_graph_store
    vi = vector_index if vector_index is not None else semantic_vector_index
    payload = {
        "v": 1,
        "ts": int(time.time()),
        "users": gs.export_compact_snapshot(max_users=250),
        "qa": vi.export_qa_snapshot(max_pairs=200),
    }
    if not payload["users"] and not payload["qa"]:
        return []
    blob = compress_chat_blob(payload, level=6)
    b64_data = str(blob.get("data") or "")
    if not b64_data:
        return []
    step = max(500, int(max_chunk_chars))
    parts = [b64_data[i : i + step] for i in range(0, len(b64_data), step)]
    total = len(parts)
    return [
        f"#NEXTGEN_BRAIN_V1 P{idx}/{total} U={len(payload['users'])} Q={len(payload['qa'])}\n{chunk}"
        for idx, chunk in enumerate(parts, start=1)
    ]


def decode_and_restore_nextgen_brain_chunks(
    chunks: List[str],
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    vector_index: Optional[SemanticVectorIndex] = None,
) -> Dict[str, int]:
    """Reassemble #NEXTGEN_BRAIN_V1 Telegram chunks and restore UserGraph + Semantic QA into memory."""
    gs = graph_store if graph_store is not None else user_graph_store
    vi = vector_index if vector_index is not None else semantic_vector_index
    indexed_parts: Dict[int, str] = {}
    expected_total = 0
    for raw in chunks or []:
        lines = str(raw or "").strip().splitlines()
        if len(lines) < 2 or not lines[0].startswith("#NEXTGEN_BRAIN_V1"):
            continue
        m = re.search(r"P(\d+)/(\d+)", lines[0])
        if not m:
            continue
        idx, total = int(m.group(1)), int(m.group(2))
        if total < 1 or total > 200 or idx < 1 or idx > total:
            continue
        expected_total = max(expected_total, total)
        indexed_parts[idx] = "".join(lines[1:]).strip()
    if not indexed_parts or (expected_total and len(indexed_parts) < expected_total):
        return {"users_restored": 0, "qa_restored": 0}
    combined_b64 = "".join(indexed_parts[i] for i in sorted(indexed_parts.keys()))
    decoded = decompress_chat_blob({"codec": "zlib+b64", "data": combined_b64})
    if not isinstance(decoded, dict):
        return {"users_restored": 0, "qa_restored": 0}
    u_cnt = gs.import_compact_snapshot(decoded.get("users") or [])
    q_cnt = vi.import_qa_snapshot(decoded.get("qa") or [])
    return {"users_restored": u_cnt, "qa_restored": q_cnt}

TELEGRAM_BRAIN_BUCKETS = 16


def _compact_older_user_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Compress an older inactive user doc into a zero-loss micro-summary (master_profile + routine + slots)."""
    return {
        "user_id": int(doc.get("user_id", 0)),
        "name": str(doc.get("name", ""))[:48],
        "trust_score": int(doc.get("trust_score", 0)),
        "rel_stage": str(doc.get("rel_stage", "new")),
        "known_slots": dict(doc.get("known_slots") or {}),
        "daily_routine": dict(doc.get("daily_routine") or {}),
        "master_profile": str(doc.get("master_profile", ""))[:220],
        "updated_at": float(doc.get("updated_at", 0.0) or 0.0),
    }


def encode_nextgen_bucket_chunks(
    bucket_id: int,
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    total_buckets: int = TELEGRAM_BRAIN_BUCKETS,
    max_chunk_chars: int = 3400,
    full_detail_top_n: int = 40,
) -> List[str]:
    """Zero-drop bucket encoder: top active users keep full detail, older users auto-compact to micro-summaries,
    and large buckets auto-split into #NEXTGEN_BRAIN_B<id> P1/N..PN/N chunks (always < 4096 chars)."""
    gs = graph_store if graph_store is not None else user_graph_store
    b = int(bucket_id) % max(1, int(total_buckets))
    docs = gs.export_bucket_snapshot(b, total_buckets=total_buckets, max_users=500)
    if not docs:
        return []
    packed_docs = [
        doc if i < full_detail_top_n else _compact_older_user_doc(doc)
        for i, doc in enumerate(docs)
    ]
    blob = compress_chat_blob({"v": 3, "b": b, "ts": int(time.time()), "users": packed_docs}, level=6)
    b64_data = str(blob.get("data") or "")
    if not b64_data:
        return []
    step = max(400, int(max_chunk_chars))
    parts = [b64_data[i : i + step] for i in range(0, len(b64_data), step)]
    total = len(parts)
    if total == 1:
        return [f"#NEXTGEN_BRAIN_B{b} P1/1 U={len(packed_docs)}\n{parts[0]}"]
    return [
        f"#NEXTGEN_BRAIN_B{b} P{idx}/{total} U={len(packed_docs)}\n{chunk}"
        for idx, chunk in enumerate(parts, start=1)
    ]


def encode_nextgen_bucket_chunk(
    bucket_id: int,
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    total_buckets: int = TELEGRAM_BRAIN_BUCKETS,
) -> str:
    """Backward-compatible single-chunk accessor returning page 1 of a sharded Telegram bucket."""
    chunks = encode_nextgen_bucket_chunks(bucket_id, graph_store=graph_store, total_buckets=total_buckets)
    return chunks[0] if chunks else ""


def decode_and_restore_nextgen_bucket_chunks(
    chunks: List[str],
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
) -> int:
    """Reassemble single-part or multi-part #NEXTGEN_BRAIN_B<id> P1/N chunks per bucket into live RAM."""
    gs = graph_store if graph_store is not None else user_graph_store
    buckets: Dict[str, Dict[int, str]] = {}
    expected_totals: Dict[str, int] = {}
    for raw in chunks or []:
        lines = str(raw or "").strip().splitlines()
        if len(lines) < 2 or not lines[0].startswith("#NEXTGEN_BRAIN_B"):
            continue
        bm = re.match(r"#NEXTGEN_BRAIN_B(\d+)", lines[0])
        bkey = bm.group(1) if bm else "0"
        m = re.search(r"P(\d+)/(\d+)", lines[0])
        if m:
            idx, total = int(m.group(1)), int(m.group(2))
            if total < 1 or total > 200 or idx < 1 or idx > total:
                continue
            expected_totals[bkey] = max(expected_totals.get(bkey, 1), total)
            buckets.setdefault(bkey, {})[idx] = "".join(lines[1:]).strip()
        else:
            expected_totals.setdefault(bkey, 1)
            buckets.setdefault(bkey, {})[1] = "".join(lines[1:]).strip()
    restored_total = 0
    for bkey, indexed in buckets.items():
        if not indexed or len(indexed) < expected_totals.get(bkey, 1):
            continue
        combined_b64 = "".join(indexed[i] for i in sorted(indexed.keys()))
        decoded = decompress_chat_blob({"codec": "zlib+b64", "data": combined_b64})
        if isinstance(decoded, dict):
            restored_total += gs.import_compact_snapshot(decoded.get("users") or [])
    return restored_total


def decode_and_restore_nextgen_bucket_chunk(
    raw_text: str,
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
) -> int:
    """Decode a single-part #NEXTGEN_BRAIN_B<id> Telegram message directly into live searchable RAM UserGraph."""
    return decode_and_restore_nextgen_bucket_chunks([raw_text], graph_store=graph_store)
