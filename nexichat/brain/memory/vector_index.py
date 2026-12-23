"""NexiCore v4.0 Memory Micro-Module — Self-Learning Semantic Vector Q&A Index."""

from __future__ import annotations

import asyncio
import inspect
import re
import time

_UNSAFE_QA_LEARN_RE = re.compile(
    r"(?:as\s+an\s+ai|language\s+model|i\s+am\s+a\s+bot|oops,?\s*i'?m\s+done|"
    r"(?:terrace|chhat)\s+pe\s+(?:chill|mil)\w*|(?:saari|sari|best)\s+jagah\s+ghuma?ungi|"
    r"(?:bus|auto|cab)\s+se\s+aati\s+hu|\b(?:pic|photo)\s+(?:baad\s+me|kal)\s+(?:pakka\s+)?(?:send|bhej))",
    re.I,
)
from typing import Any, Dict, Iterable, List, Optional, Tuple

from nexichat.brain.config.patterns import _PRIVATE_STRANGER_LEAK_RE, _STAGE_RANK
from nexichat.brain.embeddings import compute_lightweight_embedding, cosine_sim


class SemanticVectorIndex:
    """Bounded per-user vector memory + self-learning online->offline Q&A recall index."""

    def __init__(self, *, max_users: int = 500, max_vecs_per_user: int = 40, max_qa_pairs: int = 600) -> None:
        from nexichat.utils.cache_utils import BoundedDict
        self._store: Dict[int, List[Dict[str, Any]]] = BoundedDict(max_size=max(50, int(max_users)))
        self._max_per_user = max(10, int(max_vecs_per_user))
        self._qa_pairs: List[Dict[str, Any]] = []
        self._max_qa_pairs = max(50, int(max_qa_pairs))
        self._qa_hits_total: int = 0

    def add_memory(self, user_id: int, text: str, *, embedding: Optional[List[float]] = None) -> Dict[str, Any]:
        uid = int(user_id)
        clean = str(text or "").strip()[:240]
        vec = embedding or compute_lightweight_embedding(clean)
        entry = {"text": clean, "embedding": vec, "ts": time.time()}
        bucket = list(self._store.get(uid) or [])
        bucket.append(entry)
        self._store[uid] = bucket[-self._max_per_user:]
        return entry

    def search_similar(self, user_id: int, query: str, *, top_k: int = 3, query_embedding: Optional[List[float]] = None) -> List[Tuple[float, str]]:
        uid = int(user_id)
        bucket = self._store.get(uid) or []
        if not bucket:
            return []
        qvec = query_embedding or compute_lightweight_embedding(query)
        scored = [(cosine_sim(qvec, item["embedding"]), item["text"]) for item in bucket if item.get("text")]
        scored.sort(key=lambda x: x[0], reverse=True)
        return [(round(s, 4), txt) for s, txt in scored[:max(1, int(top_k))] if s > 0.05]

    def learn_qa_pair(
        self,
        user_id: int,
        prompt_text: str,
        reply_text: str,
        *,
        rel_stage: str = "new",
        lang: str = "hinglish",
        mongo_db: Any = None,
    ) -> Optional[Dict[str, Any]]:
        """Teach the offline brain from a verified online AI reply with strict stranger-privacy gating."""
        p_clean = str(prompt_text or "").strip()[:200]
        r_clean = str(reply_text or "").strip()[:240]
        if len(p_clean) < 3 or len(r_clean) < 3 or _UNSAFE_QA_LEARN_RE.search(r_clean):
            return None

        stage = str(rel_stage or "new").lower()
        has_private_info = bool(_PRIVATE_STRANGER_LEAK_RE.search(r_clean))
        min_required_stage = "friendly" if has_private_info else stage
        # Never store replies containing private secrets under stranger stages
        if has_private_info and _STAGE_RANK.get(stage, 0) < _STAGE_RANK["friendly"]:
            return None

        vec = compute_lightweight_embedding(p_clean)
        entry = {
            "user_id": int(user_id or 0),
            "prompt": p_clean,
            "reply": r_clean,
            "min_stage": min_required_stage,
            "lang": str(lang or "hinglish").lower(),
            "embedding": vec,
            "ts": time.time(),
        }
        # Deduplicate exact same prompt+reply pair
        for existing in self._qa_pairs[-40:]:
            if existing["prompt"].lower() == p_clean.lower() and existing["reply"].lower() == r_clean.lower():
                existing["ts"] = entry["ts"]
                return existing

        self._qa_pairs.append(entry)
        if len(self._qa_pairs) > self._max_qa_pairs:
            self._qa_pairs = self._qa_pairs[-self._max_qa_pairs:]

        if mongo_db is not None:
            try:
                res = mongo_db["semantic_qa_memory"].update_one(
                    {"prompt": p_clean, "lang": entry["lang"]},
                    {"$set": entry},
                    upsert=True,
                )
                if inspect.isawaitable(res):
                    try:
                        loop = asyncio.get_running_loop()
                        task = loop.create_task(asyncio.wait_for(res, timeout=6.0))
                        task.add_done_callback(lambda t: t.exception() if not t.cancelled() else None)
                    except RuntimeError:
                        if hasattr(res, "close"):
                            res.close()
            except Exception:
                pass
        return entry

    def retrieve_best_offline_reply(
        self,
        user_id: int,
        query: str,
        *,
        rel_stage: str = "new",
        lang: str = "hinglish",
        exclude_replies: Optional[Iterable[str]] = None,
        min_score: float = 0.45,
    ) -> Optional[str]:
        """Find the highest-confidence learned reply for offline fallback without leaking private facts or repeating."""
        q_clean = str(query or "").strip()
        if not q_clean or not self._qa_pairs:
            return None

        qvec = compute_lightweight_embedding(q_clean)
        caller_rank = _STAGE_RANK.get(str(rel_stage or "new").lower(), 0)
        target_lang = str(lang or "hinglish").lower()
        excluded = {str(r or "").strip().lower() for r in (exclude_replies or []) if r}
        uid = int(user_id or 0)

        best_score = 0.0
        best_reply: Optional[str] = None
        for item in self._qa_pairs:
            if item.get("lang") != target_lang:
                continue
            item_min_rank = _STAGE_RANK.get(str(item.get("min_stage") or "new"), 0)
            if caller_rank < item_min_rank:
                continue
            reply = str(item.get("reply") or "").strip()
            if not reply or reply.lower() in excluded:
                continue
            if caller_rank < _STAGE_RANK["friendly"] and _PRIVATE_STRANGER_LEAK_RE.search(reply):
                continue

            sim = cosine_sim(qvec, item.get("embedding") or [])
            # Small bonus when the learned reply came from this exact user's history
            if uid and int(item.get("user_id") or 0) == uid:
                sim = min(1.0, sim + 0.06)
            if sim >= min_score and sim > best_score:
                best_score = sim
                best_reply = reply

        if best_reply is not None:
            self._qa_hits_total += 1
        return best_reply


    def export_qa_snapshot(self, *, max_pairs: int = 200) -> List[Dict[str, Any]]:
        """Export compact learned Q&A pairs (vectors recomputed on restore -> 10x smaller Telegram snapshot)."""
        out: List[Dict[str, Any]] = []
        for item in self._qa_pairs[-max(1, int(max_pairs)):]:
            out.append({
                "u": int(item.get("user_id", 0)),
                "p": str(item.get("prompt", ""))[:160],
                "r": str(item.get("reply", ""))[:200],
                "s": str(item.get("min_stage", "new")),
                "l": str(item.get("lang", "hinglish")),
            })
        return out

    def import_qa_snapshot(self, items: List[Dict[str, Any]]) -> int:
        """Restore learned Q&A pairs from Telegram DB snapshot and rebuild lightweight embeddings."""
        added = 0
        for it in items or []:
            if not isinstance(it, dict):
                continue
            try:
                uid = int(it.get("u", 0) or 0)
            except (TypeError, ValueError):
                continue
            res = self.learn_qa_pair(
                uid,
                str(it.get("p") or ""),
                str(it.get("r") or ""),
                rel_stage=str(it.get("s") or "new"),
                lang=str(it.get("l") or "hinglish"),
            )
            if res is not None:
                added += 1
        return added

    def clear_user(self, user_id: int) -> int:
        """Remove all per-user vector memories and user-attributed learned Q&A pairs on /forget_memory."""
        uid = int(user_id or 0)
        removed = len(self._store.pop(uid, None) or [])
        before_qa = len(self._qa_pairs)
        self._qa_pairs = [it for it in self._qa_pairs if int(it.get("user_id") or 0) != uid]
        return removed + (before_qa - len(self._qa_pairs))

    def get_snapshot(self) -> Dict[str, Any]:
        return {
            "indexed_users": len(self._store),
            "learned_qa_pairs": len(self._qa_pairs),
            "offline_qa_hits_total": self._qa_hits_total,
            "max_vecs_per_user": self._max_per_user,
            "cf_embedding_model": "@cf/google/embeddinggemma-2",
        }



semantic_vector_index = SemanticVectorIndex()
