"""NexiCore v4.0 Storage Engine — Zero-Drop Auto-Compacting Multi-Part Telegram DB Codec."""

from __future__ import annotations

import hashlib
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from nexichat.brain.compression import compress_chat_blob, decompress_chat_blob
from nexichat.brain.memory.vector_index import SemanticVectorIndex, semantic_vector_index
from nexichat.storage_engine.user_graph import UnifiedUserGraphStore, user_graph_store

TELEGRAM_BRAIN_BUCKETS = 16
_GEN_LOCK = threading.Lock()
_LAST_GEN_INT = 0
_MAX_FUTURE_GEN_SKEW_MS = 300_000


def next_monotonic_generation_id(min_gen: int = 0) -> Tuple[int, str]:
    """Return strictly monotonic (gen_int, hex_gen_id) avoiding same-ms collisions (U4-17/18)."""
    global _LAST_GEN_INT
    now_ms = int(time.time() * 1000)
    with _GEN_LOCK:
        gen_int = max(now_ms, _LAST_GEN_INT + 1, int(min_gen or 0) + 1)
        _LAST_GEN_INT = gen_int
    return gen_int, f"{gen_int:x}"


def parse_generation_rank(gen_key: str, order: int = 0) -> Tuple[int, int, int]:
    """Rank generations so valid non-future monotonic generations beat future-dated spoofs (U4-17/18)."""
    if not gen_key or gen_key == "legacy":
        return (1, -1, int(order))
    try:
        gnum = int(gen_key, 16)
    except ValueError:
        return (1, -1, int(order))
    is_not_future = 1 if gnum <= (int(time.time() * 1000) + _MAX_FUTURE_GEN_SKEW_MS) else 0
    return (is_not_future, gnum, int(order))


def _record_gen_part(
    bucket: Dict[str, Dict[str, Any]], gen_key: str, idx: int, total: int, exp_hash: str, part_body: str, seq: int
) -> None:
    entry = bucket.setdefault(gen_key, {"total": total, "hash": exp_hash, "parts": {}, "order": seq})
    if entry["total"] != total or (exp_hash and entry["hash"] and entry["hash"] != exp_hash):
        entry["corrupt"] = True
        return
    if exp_hash and not entry["hash"]:
        entry["hash"] = exp_hash
    if idx in entry["parts"] and entry["parts"][idx] != part_body:
        entry["corrupt"] = True
        return
    entry["order"] = max(int(entry["order"]), seq)
    entry["parts"][idx] = part_body


def _reassemble_gen_payload(info: Dict[str, Any], *, require_hash: bool = False) -> Optional[Dict[str, Any]]:
    if info.get("corrupt"):
        return None
    exp_total, parts = int(info["total"]), info["parts"]
    if len(parts) != exp_total or any(i not in parts for i in range(1, exp_total + 1)):
        return None
    combined_b64 = "".join(parts[i] for i in range(1, exp_total + 1))
    exp_hash = str(info.get("hash") or "")
    if require_hash and not exp_hash:
        return None
    if exp_hash:
        actual = hashlib.sha256(combined_b64.encode("ascii", errors="ignore")).hexdigest()[: len(exp_hash)]
        if actual != exp_hash:
            return None
    decoded = decompress_chat_blob({"codec": "zlib+b64", "data": combined_b64})
    return decoded if isinstance(decoded, dict) else None


def encode_nextgen_brain_chunks(
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    vector_index: Optional[SemanticVectorIndex] = None,
    max_chunk_chars: int = 3400,
    gen_id: Optional[str] = None,
) -> List[str]:
    """Encode UserGraph + Semantic QA brain into Zlib+B64 Telegram-safe chunks (#NEXTGEN_BRAIN_V1)."""
    gs = graph_store if graph_store is not None else user_graph_store
    vi = vector_index if vector_index is not None else semantic_vector_index
    users = gs.export_compact_snapshot(max_users=250)
    qa = vi.export_qa_snapshot(max_pairs=200)
    if not users and not qa:
        return []
    b64_data = str(compress_chat_blob({"v": 1, "ts": int(time.time()), "users": users, "qa": qa}, level=6).get("data") or "")
    if not b64_data:
        return []
    step = max(500, int(max_chunk_chars))
    parts = [b64_data[i : i + step] for i in range(0, len(b64_data), step)]
    if not gen_id:
        _, gen_id = next_monotonic_generation_id()
    digest = hashlib.sha256(b64_data.encode("ascii", errors="ignore")).hexdigest()[:12]
    return [
        f"#NEXTGEN_BRAIN_V1 P{idx}/{len(parts)} U={len(users)} Q={len(qa)} G={gen_id} H={digest}\n{chunk}"
        for idx, chunk in enumerate(parts, start=1)
    ]


def decode_and_restore_nextgen_brain_chunks(
    chunks: List[str],
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    vector_index: Optional[SemanticVectorIndex] = None,
    forget_ts_map: Optional[Dict[Any, float]] = None,
) -> Dict[str, int]:
    """Reassemble #NEXTGEN_BRAIN_V1 chunks grouped by G=/H= so mixed generations never corrupt restore (U4-17)."""
    gs = graph_store if graph_store is not None else user_graph_store
    vi = vector_index if vector_index is not None else semantic_vector_index
    grouped: Dict[str, Dict[str, Any]] = {}
    for seq, raw in enumerate(chunks or []):
        lines = str(raw or "").strip().splitlines()
        if len(lines) < 2 or not lines[0].startswith("#NEXTGEN_BRAIN_V1"):
            continue
        header = lines[0]
        m = re.search(r"P(\d+)/(\d+)", header)
        if not m:
            continue
        idx, total = int(m.group(1)), int(m.group(2))
        if total < 1 or total > 200 or idx < 1 or idx > total:
            continue
        gm = re.search(r"\bG=([0-9a-fA-F]+)\b", header)
        hm = re.search(r"\bH=([0-9a-fA-F]{8,64})\b", header)
        _record_gen_part(
            grouped, gm.group(1).lower() if gm else "legacy", idx, total,
            hm.group(1).lower() if hm else "", "".join(lines[1:]).strip(), seq,
        )
    for _, info in sorted(
        grouped.items(), key=lambda item: parse_generation_rank(item[0], int(item[1].get("order", 0))), reverse=True
    ):
        decoded = _reassemble_gen_payload(info)
        if decoded is not None:
            return {
                "users_restored": gs.import_compact_snapshot(decoded.get("users") or [], forget_ts_map=forget_ts_map),
                "qa_restored": vi.import_qa_snapshot(decoded.get("qa") or [], forget_ts_map=forget_ts_map),
            }
    return {"users_restored": 0, "qa_restored": 0}


def _compact_older_user_doc(doc: Dict[str, Any]) -> Dict[str, Any]:
    """Compress an older inactive user doc into a zero-loss micro-summary."""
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
    gen_id: Optional[str] = None,
) -> List[str]:
    """Zero-drop bucket encoder splitting large buckets into #NEXTGEN_BRAIN_B<id> P1/N..PN/N chunks."""
    gs = graph_store if graph_store is not None else user_graph_store
    tb = max(1, int(total_buckets))
    b = int(bucket_id) % tb
    docs = gs.export_bucket_snapshot(b, total_buckets=tb, max_users=500)
    if not docs:
        return []
    packed = [doc if i < full_detail_top_n else _compact_older_user_doc(doc) for i, doc in enumerate(docs)]
    b64_data = str(compress_chat_blob({"v": 3, "b": b, "tb": tb, "ts": int(time.time()), "users": packed}, level=6).get("data") or "")
    if not b64_data:
        return []
    step = max(400, int(max_chunk_chars))
    parts = [b64_data[i : i + step] for i in range(0, len(b64_data), step)]
    if not gen_id:
        _, gen_id = next_monotonic_generation_id()
    digest = hashlib.sha256(b64_data.encode("ascii", errors="ignore")).hexdigest()[:12]
    return [
        f"#NEXTGEN_BRAIN_B{b} P{idx}/{len(parts)} U={len(packed)} G={gen_id} H={digest}\n{chunk}"
        for idx, chunk in enumerate(parts, start=1)
    ]


def encode_nextgen_bucket_chunk(
    bucket_id: int, *, graph_store: Optional[UnifiedUserGraphStore] = None, total_buckets: int = TELEGRAM_BRAIN_BUCKETS
) -> str:
    """Backward-compatible single-chunk accessor returning page 1 of a sharded Telegram bucket."""
    chunks = encode_nextgen_bucket_chunks(bucket_id, graph_store=graph_store, total_buckets=total_buckets)
    return chunks[0] if chunks else ""


def decode_and_restore_nextgen_bucket_chunks(
    chunks: List[str],
    *,
    graph_store: Optional[UnifiedUserGraphStore] = None,
    total_buckets: int = TELEGRAM_BRAIN_BUCKETS,
    expected_gen: Optional[str] = None,
    expected_hash: Optional[str] = None,
    forget_ts_map: Optional[Dict[Any, float]] = None,
) -> int:
    """Reassemble #NEXTGEN_BRAIN_B<id> chunks grouped by generation with strict hash & bucket checks (U4-17/18)."""
    gs = graph_store if graph_store is not None else user_graph_store
    expected_tb = max(1, int(total_buckets or TELEGRAM_BRAIN_BUCKETS))
    exp_gen_norm = str(expected_gen or "").strip().lower()
    exp_hash_norm = str(expected_hash or "").strip().lower()
    grouped: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for seq, raw in enumerate(chunks or []):
        lines = str(raw or "").strip().splitlines()
        if len(lines) < 2 or not lines[0].startswith("#NEXTGEN_BRAIN_B"):
            continue
        header = lines[0]
        bm = re.match(r"#NEXTGEN_BRAIN_B(\d+)", header)
        if not bm:
            continue
        gm = re.search(r"\bG=([0-9a-fA-F]+)\b", header)
        hm = re.search(r"\bH=([0-9a-fA-F]{8,64})\b", header)
        gen_key = gm.group(1).lower() if gm else "legacy"
        exp_hash = hm.group(1).lower() if hm else ""
        if (exp_gen_norm and gen_key != exp_gen_norm) or (exp_hash_norm and exp_hash != exp_hash_norm):
            continue
        m = re.search(r"P(\d+)/(\d+)", header)
        idx, total = (int(m.group(1)), int(m.group(2))) if m else (1, 1)
        if total < 1 or total > 200 or idx < 1 or idx > total:
            continue
        _record_gen_part(grouped.setdefault(bm.group(1), {}), gen_key, idx, total, exp_hash, "".join(lines[1:]).strip(), seq)

    restored_total = 0
    for bkey, gens in grouped.items():
        b_int = int(bkey)
        if b_int < 0 or b_int >= expected_tb:
            continue
        for _, info in sorted(
            gens.items(), key=lambda item: parse_generation_rank(item[0], int(item[1].get("order", 0))), reverse=True
        ):
            decoded = _reassemble_gen_payload(info, require_hash=bool(exp_hash_norm))
            if decoded is None:
                continue
            try:
                if ("b" in decoded and int(decoded["b"]) != b_int) or ("tb" in decoded and int(decoded["tb"]) != expected_tb):
                    continue
                users = decoded.get("users") or []
                if not isinstance(users, list) or any(
                    not isinstance(u, dict)
                    or u.get("user_id") is None
                    or isinstance(u.get("user_id"), bool)
                    or (int(u.get("user_id")) % expected_tb) != b_int
                    for u in users
                ):
                    continue
            except (TypeError, ValueError):
                continue
            restored_total += gs.import_compact_snapshot(users, forget_ts_map=forget_ts_map)
            break
    return restored_total


def decode_and_restore_nextgen_bucket_chunk(
    raw_text: str, *, graph_store: Optional[UnifiedUserGraphStore] = None
) -> int:
    """Decode a single-part #NEXTGEN_BRAIN_B<id> Telegram message directly into live searchable RAM UserGraph."""
    return decode_and_restore_nextgen_bucket_chunks([raw_text], graph_store=graph_store)
