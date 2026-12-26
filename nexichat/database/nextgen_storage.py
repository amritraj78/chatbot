"""NexiCore v4.0 — Backward-Compatible Facade for Modular Brain & Storage Engine Packages.

The monolithic 1,329-line module has been decomposed into clean, single-responsibility folders:
- `nexichat/brain/config/`     (env_tuning.py, patterns.py)
- `nexichat/brain/memory/`     (pyramid.py, vector_index.py)
- `nexichat/brain/`            (compression.py, embeddings.py, routine.py, contracts.py, pipeline.py, registry.py)
- `nexichat/storage_engine/`   (shard_router.py, user_graph.py, telegram_codec.py)
"""

from __future__ import annotations

from nexichat.brain.compression import (
    DEFAULT_TTL_SPECS,
    compress_chat_blob,
    decompress_chat_blob,
    ensure_ttl_indexes,
)
from nexichat.brain.config import _env_float, _env_int
from nexichat.brain.embeddings import compute_lightweight_embedding, cosine_sim
from nexichat.brain.memory import (
    SemanticVectorIndex,
    rebuild_master_profile,
    semantic_vector_index,
    synthesize_episode_summary,
)
from nexichat.brain.routine import extract_daily_routine_signals, get_ist_time_bucket
from nexichat.storage_engine import (
    TELEGRAM_BRAIN_BUCKETS,
    MongoShardRouter,
    UnifiedUserGraphStore,
    UserGraphRecord,
    _compact_older_user_doc,
    compute_stage_from_trust,
    decode_and_restore_nextgen_brain_chunks,
    decode_and_restore_nextgen_bucket_chunk,
    decode_and_restore_nextgen_bucket_chunks,
    encode_nextgen_brain_chunks,
    encode_nextgen_bucket_chunk,
    encode_nextgen_bucket_chunks,
    mongo_shard_router,
    user_graph_flush_loop,
    user_graph_store,
)

__all__ = [
    "DEFAULT_TTL_SPECS",
    "TELEGRAM_BRAIN_BUCKETS",
    "MongoShardRouter",
    "SemanticVectorIndex",
    "UnifiedUserGraphStore",
    "UserGraphRecord",
    "_compact_older_user_doc",
    "_env_float",
    "_env_int",
    "compress_chat_blob",
    "compute_lightweight_embedding",
    "compute_stage_from_trust",
    "cosine_sim",
    "decode_and_restore_nextgen_brain_chunks",
    "decode_and_restore_nextgen_bucket_chunk",
    "decode_and_restore_nextgen_bucket_chunks",
    "decompress_chat_blob",
    "encode_nextgen_brain_chunks",
    "encode_nextgen_bucket_chunk",
    "encode_nextgen_bucket_chunks",
    "ensure_ttl_indexes",
    "extract_daily_routine_signals",
    "get_ist_time_bucket",
    "mongo_shard_router",
    "rebuild_master_profile",
    "semantic_vector_index",
    "synthesize_episode_summary",
    "user_graph_flush_loop",
    "user_graph_store",
]

