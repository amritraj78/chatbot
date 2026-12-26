"""Lightweight Local SQLite Semantic Vector Memory + Mood & Relationship Evolution Engine.

Zero heavy ML dependencies (pure Python stdlib + SQLite):
1. Maps Hinglish/Hindi/English messages into 128-dim L2-normalized semantic vectors
   combining curated life-concept clusters (exams, jobs, family, love, health, travel,
   coding, money, hobbies) + deterministic word/char-ngram hashing.
2. Stores & searches long-term memories across months with cosine similarity (<2ms)
   while strictly filtering private DM secrets when recalled in public groups.
3. Smoothly evolves per-user relationship stages (stranger -> acquaintance -> dost ->
   close_friend -> bestie), tracks real-time mood, and sharpens Group vs. Private DM
   personality adaptation.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import time
from typing import Any, Dict, List, Optional, Tuple

_VEC_DIM = 128

# Curated Hinglish + English semantic concept clusters so meaning matches across months
# even when exact keywords differ (e.g. "JEE paper" <-> "result ka dar lag raha hai").
_SEMANTIC_CONCEPTS: Dict[str, Tuple[str, ...]] = {
    "study_exam": (
        "exam", "paper", "jee", "neet", "nios", "board", "boards", "test", "mock",
        "result", "marks", "rank", "college", "school", "padhai", "padhna", "study",
        "syllabus", "chapter", "lecture", "pw", "coaching", "homework", "assignment",
        "pass", "fail", "topper", "revision", "viva", "practical", "admission",
    ),
    "career_work": (
        "job", "interview", "office", "boss", "salary", "intern", "internship",
        "resume", "cv", "placement", "company", "startup", "client", "project",
        "kaam", "business", "dukaan", "work", "meeting", "deadline", "promotion",
    ),
    "love_feelings": (
        "crush", "love", "pyar", "pyaar", "gf", "bf", "girlfriend", "boyfriend",
        "breakup", "ex", "miss", "yaad", "dil", "heart", "propose", "date",
        "dating", "shaadi", "marriage", "flirt", "feelings", "ignore", "ghost",
    ),
    "health_wellness": (
        "sick", "bimar", "bimaar", "fever", "bukhar", "bukhaar", "headache",
        "sar dard", "doctor", "hospital", "medicine", "dawai", "sleep", "neend",
        "tired", "thak", "gym", "workout", "diet", "health", "tabiyat",
    ),
    "travel_places": (
        "trip", "travel", "train", "flight", "bus", "ghoomne", "ghumne", "vacation",
        "goa", "manali", "shimla", "delhi", "mumbai", "kota", "jaipur", "village",
        "gaon", "ghar", "hostel", "pg", "hotel", "station", "airport", "ticket",
    ),
    "family_events": (
        "mom", "mummy", "maa", "dad", "papa", "bhai", "behen", "sister", "brother",
        "family", "birthday", "bday", "festival", "diwali", "holi", "eid", "rakhi",
        "wedding", "function", "party", "anniversary", "gift", "parents",
    ),
    "tech_coding": (
        "code", "coding", "python", "github", "bot", "server", "deploy", "koyeb",
        "vps", "error", "bug", "database", "mongo", "sqlite", "api", "laptop",
        "phone", "app", "website", "ai", "script", "linux", "codespaces",
    ),
    "food_lifestyle": (
        "khana", "chai", "coffee", "maggi", "pizza", "biryani", "momos", "dinner",
        "lunch", "breakfast", "hungry", "bhook", "bhookh", "restaurant", "cafe",
    ),
    "fun_media": (
        "movie", "series", "anime", "song", "gaana", "music", "cricket", "ipl",
        "match", "game", "bgmi", "pubg", "valorant", "reel", "reels", "instagram",
        "youtube", "netflix", "meme", "memes",
    ),
    "money_finance": (
        "paisa", "paise", "money", "rupees", "budget", "emi", "loan", "bank",
        "upi", "paytm", "gpay", "shopping", "order", "amazon", "flipkart", "price",
    ),
}

_MOOD_PATTERNS: Dict[str, Tuple[str, ...]] = {
    "stressed": (
        "tension", "stress", "dar lag", "darr", "scared", "nervous", "anxious",
        "pressure", "overwhelmed", "confused", "kya karu", "samajh nahi", "pareshan",
        "deadline", "exam hai", "kal paper", "😰", "😟", "😫", "😣",
    ),
    "sad": (
        "sad", "udaas", "udas", "akela", "lonely", "rona", "cry", "crying", "hurt",
        "dukh", "dukhi", "depressed", "bura laga", "heartbroken", "miss you",
        "😢", "😭", "🥺", "💔", "😞", "😔",
    ),
    "angry": (
        "gussa", "angry", "irritated", "annoyed", "bakwas", "stupid", "pagal",
        "chup", "hate", "dimag kharab", "frustrated", "😡", "🤬", "😤",
    ),
    "excited": (
        "excited", "yay", "woohoo", "finally", "awesome", "amazing", "crazy",
        "pass ho gaya", "selected", "jeet", "won", "party", "🤩", "🔥", "🎉", "🥳",
    ),
    "playful": (
        "haha", "hehe", "lmao", "lol", "rofl", "mazaak", "mazak", "joke", "funny",
        "pagal", "shaitaan", "flirt", "😂", "🤣", "😜", "😏", "🤭",
    ),
    "happy": (
        "happy", "khush", "mast", "badhiya", "badiya", "great", "good", "nice",
        "love", "thanks", "thank you", "shukriya", "sweet", "😊", "🥰", "❤️", "💖",
    ),
}

_PRIVATE_SECRET_RE = re.compile(
    r"(?i)(\bpassword\b|\bpasscode\b|\botp\b|\b(?:atm|upi|bank)\s+pin\b|\bsecret\b|\bprivate\b|kisi ko mat|mat batana|"
    r"\bbank\s+(?:account|acc|number|details)\b|\bupi\s*(?:id|pin)\b|\b(?:debit|credit|atm)\s+card\b|\bcvv\b|\baadhaar\b|\bpan\s+(?:card|number)\b|\+?\d[\d\s\-]{8,14}\d|@gmail\.com)"
)

_TOKEN_RE = re.compile(r"[a-z0-9\u0900-\u097f]{2,}", re.IGNORECASE)

_RELATIONSHIP_STAGES: Tuple[Tuple[int, str, str], ...] = (
    (100, "bestie", "Bestie / Inner Circle"),
    (40, "close_friend", "Close Friend"),
    (15, "dost", "Good Dost"),
    (5, "acquaintance", "Casual Acquaintance"),
    (0, "stranger", "New / Stranger"),
)


def _hash_bucket(token: str) -> Tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8", errors="ignore"), digest_size=4).digest()
    val = int.from_bytes(digest, "big")
    idx = val % _VEC_DIM
    sign = 1.0 if ((val >> 31) & 1) == 0 else -1.0
    return idx, sign


def extract_semantic_concepts(text: str) -> List[str]:
    """Extract high-level semantic life-concepts from Hinglish/English text."""
    low = (text or "").lower()
    if not low:
        return []
    tokens = set(_TOKEN_RE.findall(low))
    matched: List[str] = []
    for concept, keywords in _SEMANTIC_CONCEPTS.items():
        for kw in keywords:
            if " " in kw:
                if kw in low:
                    matched.append(concept)
                    break
            elif kw in tokens:
                matched.append(concept)
                break
    return matched


def detect_user_mood(text: str) -> str:
    """Detect real-time user mood from Hinglish/English text and emojis with word-boundary & negation guards (T3-8)."""
    low = (text or "").lower().strip()
    if not low:
        return "chill"
    best_mood = "chill"
    best_score = 0
    for mood, cues in _MOOD_PATTERNS.items():
        score = 0
        for c in cues:
            if any(ord(ch) > 127 for ch in c):
                if c in low:
                    score += 1
            else:
                m = re.search(rf"\b{re.escape(c)}\b", low)
                if m:
                    # Negation guard: ignore cues preceded by not/no/nahi/nhi or followed by nahi/nhi
                    pre = low[max(0, m.start() - 14):m.start()]
                    post = low[m.end():min(len(low), m.end() + 12)]
                    if re.search(r"\b(?:not|no|nahi|nhi|bilkul\s+nahi|mat)\s+$", pre) or re.match(r"^\s+(?:nahi|nhi)\b", post):
                        continue
                    score += 1
        if score > best_score:
            best_score = score
            best_mood = mood
    return best_mood


def compute_semantic_vector(text: str) -> List[float]:
    """Compute a 128-dim L2-normalized semantic vector (concepts + word + char-3gram hashing)."""
    vec = [0.0] * _VEC_DIM
    low = (text or "").lower().strip()
    if not low:
        return vec

    # 1. Strong semantic concept weights (3.0x) so meaning matches across months
    concepts = extract_semantic_concepts(low)
    for c in concepts:
        idx, sign = _hash_bucket(f"concept::{c}")
        vec[idx] += 3.0 * sign
        idx2, sign2 = _hash_bucket(f"concept2::{c}")
        vec[idx2] += 2.0 * sign2

    # 2. Word token weights (1.5x)
    tokens = _TOKEN_RE.findall(low)
    for tok in tokens[:48]:
        if len(tok) <= 2:
            continue
        idx, sign = _hash_bucket(f"w::{tok}")
        vec[idx] += 1.5 * sign
        # 3. Character 3-grams (0.5x) for Hinglish spelling variants (padhai / padhayi / pdhai)
        if len(tok) >= 4:
            for i in range(len(tok) - 2):
                idx3, sign3 = _hash_bucket(f"g::{tok[i:i+3]}")
                vec[idx3] += 0.5 * sign3

    norm = math.sqrt(sum(v * v for v in vec))
    if norm > 1e-9:
        vec = [round(v / norm, 4) for v in vec]
    return vec


def cosine_similarity(v1: List[float], v2: List[float]) -> float:
    if not v1 or not v2 or len(v1) != len(v2):
        return 0.0
    return float(sum(a * b for a, b in zip(v1, v2, strict=True)))


def compute_relationship_stage(interaction_score: int) -> Tuple[str, str]:
    score = max(0, int(interaction_score or 0))
    for threshold, code, label in _RELATIONSHIP_STAGES:
        if score >= threshold:
            return code, label
    return "stranger", "New / Stranger"


def _human_age(ts: float, now_ts: Optional[float] = None) -> str:
    now = now_ts if now_ts is not None else time.time()
    delta = max(0.0, now - float(ts or 0.0))
    if delta < 3600:
        return f"{max(1, int(delta // 60))}m ago"
    if delta < 86400:
        return f"{int(delta // 3600)}h ago"
    days = int(delta // 86400)
    if days < 30:
        return f"{days}d ago"
    months = max(1, days // 30)
    return f"~{months}mo ago"


from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

_ABUSIVE_PENALTY_DAILY: BoundedDict = register_bounded_cache(BoundedDict(max_size=4096), "abusive_penalty_daily")

_SECRET_STORE_RE = re.compile(
    r"(?i)(?:\botp\b|\bpassword\b|\bpasscode\b|\bcvv\b|\bpin\b\s*[:=]?\s*\d{4,8}|\\b\\d{6,10}:[A-Za-z0-9_-]{25,}|sk-[A-Za-z0-9_-]{16,}|gsk_[A-Za-z0-9_-]{16,}|AIza[A-Za-z0-9_-]{20,})"
)


def record_semantic_turn(
    user_id: int,
    text: str,
    *,
    scope: str = "dm",
    chat_id: int = 0,
    is_vip: bool = False,
    bot_id: Optional[Any] = None,
) -> Dict[str, Any]:
    """Store a meaningful user turn in SQLite semantic vector memory & evolve relationship/mood."""
    if not user_id:
        return {"stored": False}
    clean = " ".join((text or "").split()).strip()
    if len(clean) < 6 or _SECRET_STORE_RE.search(clean):
        return {"stored": False}

    from nexichat.ai.safety_guards import detect_harassment_or_anger, is_abusive
    from nexichat.database.cold_store import (
        store_semantic_memory_row,
        upsert_relationship_evolution,
    )

    # T3-31 / S3-5 / W3-5: Never store abusive/harassing text; cap penalty per (bot_id, user_id, UTC day)
    if is_abusive(clean) or detect_harassment_or_anger(clean):
        _bkey = str(bot_id if bot_id is not None else "main")
        _day = time.strftime("%Y-%m-%d", time.gmtime())
        _pkey = (_bkey, int(user_id), _day)
        _prev_hits = _ABUSIVE_PENALTY_DAILY.get(_pkey, 0)
        if len(_ABUSIVE_PENALTY_DAILY) > 4000:
            _ABUSIVE_PENALTY_DAILY.clear()
        _ABUSIVE_PENALTY_DAILY[_pkey] = _prev_hits + 1
        _delta = -3 if _prev_hits < 2 else 0
        rel = upsert_relationship_evolution(
            user_id=int(user_id),
            scope="group" if scope == "group" else "dm",
            mood="angry",
            score_delta=_delta,
            top_concepts=[],
            bot_id=bot_id,
        )
        return {
            "stored": False,
            "mood": "angry",
            "concepts": [],
            "relationship": rel,
            "abusive": True,
        }

    concepts = extract_semantic_concepts(clean)
    mood = detect_user_mood(clean)
    vec = compute_semantic_vector(clean)

    # Higher importance for concept-rich or personal milestone messages
    importance = 1.0 + (0.6 * min(len(concepts), 3)) + (0.4 if len(clean) >= 30 else 0.0)
    if mood in ("stressed", "sad", "excited"):
        importance += 0.5

    stored = False
    # Only index substantive messages (concept match or >= 14 chars) to keep DB lean & high-signal
    if concepts or len(clean) >= 14:
        stored = store_semantic_memory_row(
            user_id=int(user_id),
            scope="group" if scope == "group" else "dm",
            chat_id=int(chat_id or 0),
            bot_id=bot_id,
            text=clean[:280],
            concepts=",".join(concepts),
            vec_json=json.dumps(vec, separators=(",", ":"), default=str),
            importance=round(importance, 2),
        )
        if stored:
            invalidate_user_semantic_cache(int(user_id))

    # Relationship score increments faster in DM / warm moods / VIP
    score_delta = 2 if scope == "dm" else 1
    if mood in ("happy", "playful", "excited"):
        score_delta += 1
    if is_vip:
        score_delta += 1

    rel = upsert_relationship_evolution(
        user_id=int(user_id),
        scope="group" if scope == "group" else "dm",
        mood=mood,
        score_delta=score_delta,
        top_concepts=concepts,
        bot_id=bot_id,
    )
    return {
        "stored": stored,
        "mood": mood,
        "concepts": concepts,
        "relationship": rel,
    }


from collections import OrderedDict

_USER_SEMANTIC_CACHE: "OrderedDict[Tuple[int, int], Tuple[float, List[Dict[str, Any]]]]" = OrderedDict()
_SEMANTIC_CACHE_MAX_USERS: int = 128
_SEMANTIC_CACHE_TTL_S: float = 45.0


def clear_all_semantic_caches() -> None:
    """Clear all in-process parsed semantic memory caches (11r4)."""
    _USER_SEMANTIC_CACHE.clear()


def invalidate_user_semantic_cache(user_id: int) -> None:
    """Drop all cached parsed vectors (all limits) for a user when a new semantic turn is recorded (T3-8)."""
    uid = int(user_id)
    for k in [key for key in list(_USER_SEMANTIC_CACHE.keys()) if (key[0] if isinstance(key, tuple) else key) == uid]:
        _USER_SEMANTIC_CACHE.pop(k, None)


def _copy_parsed_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [
        {
            **r,
            "vec": list(r["vec"]),
            "concepts": set(r["concepts"]),
        }
        for r in rows
    ]


def _get_parsed_semantic_rows(user_id: int, limit: int = 80, *, bot_id: Optional[Any] = None) -> List[Dict[str, Any]]:
    """Fetch and pre-parse bot-scoped semantic memory vectors with a 45s bounded (uid, bot_id, limit) LRU cache (T3-8/9r2(f))."""
    uid = int(user_id)
    lim = max(1, int(limit or 80))
    bkey = "main" if bot_id in (None, "", 0, "0", "main") else str(bot_id)
    try:
        from nexichat.database.cold_store import get_cold_store_epoch
        _cs_epoch = get_cold_store_epoch()
    except Exception:
        _cs_epoch = 0
    cache_key = (uid, bkey, lim, _cs_epoch)
    now = time.monotonic()
    cached = _USER_SEMANTIC_CACHE.get(cache_key)
    if cached is not None:
        ts, parsed_rows = cached
        if (now - ts) < _SEMANTIC_CACHE_TTL_S:
            _USER_SEMANTIC_CACHE.move_to_end(cache_key)
            return _copy_parsed_rows(parsed_rows)
        _USER_SEMANTIC_CACHE.pop(cache_key, None)

    from nexichat.database.cold_store import fetch_semantic_memory_rows

    try:
        raw_rows = fetch_semantic_memory_rows(uid, limit=limit, bot_id=bot_id) or []
    except TypeError:
        raw_rows = fetch_semantic_memory_rows(uid, limit=limit) or []
    parsed: List[Dict[str, Any]] = []
    for row in raw_rows:
        r_text = str(row.get("text") or "").strip()
        if not r_text:
            continue
        try:
            r_vec = json.loads(row.get("vec_json") or "[]")
        except Exception:
            continue
        parsed.append(
            {
                "text": r_text,
                "text_low": r_text.lower(),
                "scope": str(row.get("scope") or "dm"),
                "vec": r_vec,
                "concepts": {c for c in str(row.get("concepts") or "").split(",") if c},
                "importance": float(row.get("importance") or 1.0),
                "ts": float(row.get("ts") or time.time()),
            }
        )
    _USER_SEMANTIC_CACHE[cache_key] = (now, parsed)
    _USER_SEMANTIC_CACHE.move_to_end(cache_key)
    while len(_USER_SEMANTIC_CACHE) > _SEMANTIC_CACHE_MAX_USERS:
        _USER_SEMANTIC_CACHE.popitem(last=False)
    return _copy_parsed_rows(parsed)


def recall_semantic_memories(
    user_id: int,
    query_text: str,
    *,
    current_scope: str = "dm",
    top_k: int = 3,
    min_score: float = 0.28,
    bot_id: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Recall top-K semantically related long-term memories for a user from SQLite (bot-scoped)."""
    if not user_id or not query_text or len(query_text.strip()) < 3:
        return []

    q_vec = compute_semantic_vector(query_text)
    q_concepts = set(extract_semantic_concepts(query_text))
    rows = _get_parsed_semantic_rows(int(user_id), limit=80, bot_id=bot_id)
    if not rows:
        return []

    q_norm = (query_text or "").strip().lower()
    now_ts = time.time()
    scored: List[Tuple[float, Dict[str, Any]]] = []

    for row in rows:
        r_text = row["text"]
        if row["text_low"] == q_norm:
            continue
        r_scope = row["scope"]
        # N3-5: Strict privacy — never surface DM memories inside public groups by default
        if current_scope == "group" and r_scope != "group":
            continue
        sim = cosine_similarity(q_vec, row["vec"])
        r_concepts = row["concepts"]
        if q_concepts and (q_concepts & r_concepts):
            sim += 0.14  # Boost shared life-concept recall across months
        if sim < min_score:
            continue
        # Slight recency/importance tie-breaker without erasing months-old memories
        imp = row["importance"]
        rank_score = sim + min(0.08, (imp - 1.0) * 0.03)
        scored.append((
            rank_score,
            {
                "text": r_text,
                "scope": r_scope,
                "score": round(min(1.0, sim), 2),
                "age": _human_age(row["ts"], now_ts),
                "concepts": sorted(r_concepts),
            },
        ))

    scored.sort(key=lambda item: item[0], reverse=True)
    return [item[1] for item in scored[:max(1, int(top_k))]]


def build_semantic_and_mood_context(
    user_id: int,
    query_text: str,
    *,
    current_scope: str = "dm",
    bot_id: Optional[Any] = None,
) -> str:
    """Build a compact prompt block combining long-term semantic recall + mood/relationship tone."""
    if not user_id:
        return ""

    from nexichat.database.cold_store import load_relationship_evolution

    parts: List[str] = []

    # 1. Relationship Evolution + Mood + Sharp Group vs DM Personality
    rel = load_relationship_evolution(int(user_id), bot_id=bot_id)
    score = int(rel.get("score") or 0)
    stage_code, stage_label = compute_relationship_stage(score)
    live_mood = detect_user_mood(query_text) if query_text else str(rel.get("last_mood") or "chill")
    if live_mood == "chill" and rel.get("last_mood"):
        live_mood = str(rel["last_mood"])

    if current_scope == "group":
        persona_rule = (
            "GROUP PERSONALITY: Keep replies crisp, witty, playful, and socially sharp; "
            "be friendly based on bond stage but NEVER leak private DM secrets or sound overly clingy in public."
        )
    else:
        persona_rule = (
            "PRIVATE DM PERSONALITY: Be warmer, personal, emotionally attentive, and naturally remember "
            "past milestones; adapt closeness smoothly to the user's relationship stage."
        )

    mood_guidance = {
        "stressed": "User seems stressed/anxious — be calming, reassuring, and supportive first.",
        "sad": "User seems low/sad — be gentle, empathetic, and comforting without lecturing.",
        "angry": "User seems frustrated/angry — stay cool, playful or calm, de-escalate smoothly.",
        "excited": "User is excited — match their energy warmly and celebrate with them!",
        "playful": "User is joking/playful — match their witty Hinglish banter!",
        "happy": "User is in a good mood — keep the vibe warm, light, and cheerful.",
        "chill": "Normal casual vibe — natural Hinglish conversation.",
    }.get(live_mood, "Normal casual vibe.")

    parts.append(
        f"[RELATIONSHIP & MOOD]: Stage={stage_label} ({stage_code}, bond={score}) | "
        f"Mood={live_mood} ({mood_guidance}) | {persona_rule}"
    )

    # 2. Semantic Long-Term Memory Recall
    recalled = recall_semantic_memories(
        int(user_id),
        query_text,
        current_scope=current_scope,
        top_k=3,
        bot_id=bot_id,
    )
    if recalled:
        lines = [
            f"  - ({m['age']}, {m['scope'].upper()}, rel={m['score']}): {m['text']}"
            for m in recalled
        ]
        parts.append(
            "[LONG-TERM SEMANTIC MEMORY RECALL (bring up naturally ONLY if relevant)]:\n"
            + "\n".join(lines)
        )

    return "\n".join(parts)
