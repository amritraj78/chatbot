"""NexiCore v4.0 Micro-Module — Smart Zlib+B64 Cold Compression & MongoDB Server-Side TTL Specs."""

from __future__ import annotations

import asyncio
import base64
import inspect
import json
import zlib
from typing import Any, Dict, Tuple

DEFAULT_TTL_SPECS: Tuple[Tuple[str, str, int], ...] = (
    ("ttl_cache", "created_at", 7 * 86400),        # 7 days auto-delete on Atlas server
    ("ephemeral_logs", "created_at", 3 * 86400),   # 3 days auto-delete on Atlas server
)


def compress_chat_blob(payload: Any, *, level: int = 6) -> Dict[str, Any]:
    """Compress JSON-serializable archived chat payload using zlib + base64 (safe for MongoDB/JSON)."""
    raw_bytes = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str).encode("utf-8")
    comp_bytes = zlib.compress(raw_bytes, level=max(1, min(9, int(level))))
    ratio = round(len(raw_bytes) / max(1, len(comp_bytes)), 2)
    return {
        "codec": "zlib+b64",
        "raw_bytes": len(raw_bytes),
        "comp_bytes": len(comp_bytes),
        "ratio": ratio,
        "data": base64.b64encode(comp_bytes).decode("ascii"),
    }


def decompress_chat_blob(blob: Any) -> Any:
    """Decompress a blob produced by compress_chat_blob; returns original payload safely."""
    if not isinstance(blob, dict) or blob.get("codec") != "zlib+b64":
        return blob
    raw_b64 = blob.get("data")
    if not isinstance(raw_b64, str) or not raw_b64:
        return []
    try:
        comp_bytes = base64.b64decode(raw_b64.encode("ascii"))
        decomp = zlib.decompressobj()
        raw_bytes = decomp.decompress(comp_bytes, 8 * 1024 * 1024)
        if decomp.unconsumed_tail:
            return []
        return json.loads(raw_bytes.decode("utf-8"))
    except Exception:
        return []


def ensure_ttl_indexes(mongo_db: Any) -> int:
    """Idempotently create MongoDB server-side TTL indexes so Atlas purges expired data with 0 Koyeb CPU."""
    if mongo_db is None:
        return 0
    created = 0
    for col_name, field_name, expire_s in DEFAULT_TTL_SPECS:
        try:
            col = mongo_db[col_name]
            if hasattr(col, "create_index"):
                res = col.create_index(field_name, expireAfterSeconds=int(expire_s), background=True)
                if inspect.isawaitable(res):
                    try:
                        loop = asyncio.get_running_loop()
                        task = loop.create_task(asyncio.wait_for(res, timeout=6.0))
                        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
                    except RuntimeError:
                        if hasattr(res, "close"):
                            res.close()
                created += 1
        except Exception:
            pass
    return created
