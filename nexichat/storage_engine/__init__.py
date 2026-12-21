"""NexiCore v4.0 — Modular Storage Engine Package (Sharding, UserGraph, Telegram Codec)."""

from nexichat.storage_engine.shard_router import MongoShardRouter, mongo_shard_router
from nexichat.storage_engine.telegram_codec import (
    TELEGRAM_BRAIN_BUCKETS,
    _compact_older_user_doc,
    decode_and_restore_nextgen_brain_chunks,
    decode_and_restore_nextgen_bucket_chunk,
    decode_and_restore_nextgen_bucket_chunks,
    encode_nextgen_brain_chunks,
    encode_nextgen_bucket_chunk,
    encode_nextgen_bucket_chunks,
)
from nexichat.storage_engine.user_graph import (
    UnifiedUserGraphStore,
    UserGraphRecord,
    compute_stage_from_trust,
    user_graph_flush_loop,
    user_graph_store,
)

__all__ = [
    "TELEGRAM_BRAIN_BUCKETS",
    "MongoShardRouter",
    "UnifiedUserGraphStore",
    "UserGraphRecord",
    "_compact_older_user_doc",
    "compute_stage_from_trust",
    "decode_and_restore_nextgen_brain_chunks",
    "decode_and_restore_nextgen_bucket_chunk",
    "decode_and_restore_nextgen_bucket_chunks",
    "encode_nextgen_brain_chunks",
    "encode_nextgen_bucket_chunk",
    "encode_nextgen_bucket_chunks",
    "mongo_shard_router",
    "user_graph_flush_loop",
    "user_graph_store",
]
