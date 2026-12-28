"""
Offline-Mode & Quota-Exhausted AUTO Self-Improvement, Self-Learning, Self-Healing & Self-Evolve Engine.

Built specifically for when live AI APIs (Groq / Gemini / NVIDIA / Pollinations) are down,
rate-limited, or have exhausted their daily quota — ensuring ACCURATE, context-aware, human
Hinglish replies with zero hallucination or off-topic guesses:

1. AUTO Online->Offline Knowledge & Context-Chain Distiller (Self-Learning):
   Passively distills clean live AI replies AND multi-turn context chains (prev_bot_intent -> user -> reply)
   into a SQLite-backed Offline Evolved Vault (`cold_offline_vault`) so short follow-ups ("haan", "kyu?",
   "aur batao") also get contextually accurate offline replies.
2. AUTO Offline Real-Time Grounded Micro-Fact & Profile Answerer (Zero-Hallucination Accuracy):
   Answers exact IST time/day/date, safe AST math calculations, and user-saved profile facts (name, city)
   with 100% accuracy even with zero API access.
3. AUTO Offline Semantic-Accuracy & Time-Contradiction Recall (Self-Evolution Gen 1..5):
   Uses Question-Type alignment + Token Jaccard + Bigram overlap + Quality weighting + IST time-of-day
   contradiction guard (never serves "good morning" at night or "good night" in the morning).
4. AUTO Offline Self-Improvement (Live Engagement Scoring + Male-Verb / Anshika Realism Polisher):
   Boosts warmly-received replies (+1.5), auto-penalizes & quarantines confused/bot-suspicious replies (-2.0),
   and polishes gender/Hinglish phrasing pre-flight.
5. AUTO Quota-Exhaustion Pre-Heal & Hallucination Self-Healer:
   When API quota hits 0 (HTTP 429 / RPD exhausted), auto-triggers a vault accuracy pre-heal, purges
   persona slips / time-locked stale replies / low-accuracy entries (<50% accuracy), and tracks
   adaptive cooldown + recovery cleanly.
"""

from __future__ import annotations

import ast
import hashlib
import logging
import math
import operator
import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

_IST = timezone(timedelta(hours=5, minutes=30))

_OFFLINE_AUTO_MODE = True
from nexichat.healing.watchdog import register_bounded_cache
from nexichat.utils.cache_utils import BoundedDict

_OFFLINE_VAULT: BoundedDict = register_bounded_cache(BoundedDict(max_size=800), "offline_vault")
_LAST_OFFLINE_SERVED: BoundedDict = register_bounded_cache(BoundedDict(max_size=512), "last_offline_served")
_VAULT_LOADED = False

_OUTAGE_STATE: Dict[str, Any] = {
    "outage_events": 0,
    "quota_exhausted_events": 0,
    "recovery_events": 0,
    "consecutive_outages": 0,
    "in_outage": False,
    "last_outage_ts": 0.0,
    "last_recovery_ts": 0.0,
    "total_offline_hits": 0,
    "total_fact_hits": 0,
    "total_distilled": 0,
    "total_context_chains": 0,
    "total_pos_boosts": 0,
    "total_neg_quarantines": 0,
    "total_heals": 0,
}

_STOPWORDS = {
    "hai", "ho", "hu", "hoon", "me", "mein", "ko", "ki", "ka", "ke", "se", "pe", "par",
    "to", "toh", "the", "and", "is", "are", "you", "i", "a", "an", "of", "in", "for",
    "it", "my", "na", "ne", "bhi", "kya", "nhi", "nahi", "ye", "yeh", "wo", "woh",
    "tum", "aap", "ap", "mai", "main", "aur", "ab", "bas", "hi", "yaar", "bhai",
}

_INTENT_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("greeting", re.compile(r"\b(?:hi+|hii+|hello+|hey+|helo|namaste|good\s*(?:morning|evening|afternoon)|gm\b|kaise\s*ho|kaisi\s*ho|kya\s*haal)\b", re.I)),
    ("sleep", re.compile(r"\b(?:neend|so\s*jao?|sone|good\s*night|goodnight|gn\b|late\s*night|soye|so\s*gaye)\b", re.I)),
    ("food", re.compile(r"\b(?:khana|dinner|lunch|breakfast|khaya|khayi|chai|coffee|bhook|maggi|pizza|khichdi|khichri|soup|nashta)\b", re.I)),
    ("study", re.compile(r"\b(?:padhai|study|exam|board|college|school|jee|neet|class|homework|practical|notes|result)\b", re.I)),
    ("mood", re.compile(r"\b(?:sad|udaas|bore|bored|mood|happy|khush|gussa|angry|tension|stress|thak|tired|lonely)\b", re.I)),
    ("media", re.compile(r"\b(?:movie|film|series|reel|reels|anime|song|gaana|music|youtube|netflix|marvel|cricket|match)\b", re.I)),
    ("work", re.compile(r"\b(?:office|work|kaam|job|meeting|project|coding|laptop|busy|free)\b", re.I)),
    ("tease", re.compile(r"\b(?:cute|sweet|miss\s*you|pyaar|flirt|crush|shaadi\s+kar|hug\s+me)\b", re.I)),
)

_QTYPE_PATTERNS: Tuple[Tuple[str, re.Pattern], ...] = (
    ("what_doing", re.compile(r"\b(?:kya\s+kar\s+rah[ia]|what\s+are\s+you\s+doing|kya\s+chal\s+raha|free\s+ho|busy\s+ho)\b", re.I)),
    ("how_are_you", re.compile(r"\b(?:kaise\s+ho|kaisi\s+ho|how\s+are\s+you|kya\s+haal|sab\s+theek)\b", re.I)),
    ("who_identity", re.compile(r"\b(?:tumhara\s+naam|tera\s+naam|your\s+name|kaun\s+ho|kahan\s+se\s+ho|where\s+are\s+you\s+from)\b", re.I)),
    ("why_reason", re.compile(r"\b(?:kyu+|kyun|why\b|kaise\s+hua|reason)\b", re.I)),
    ("short_followup", re.compile(r"^(?:haan+|ha+|hm+|hmm+|nahi|nhi|accha|achha|ok+|okay|theek\s+hai|aur\s+batao|fir|phir|sach\s+me\??|sachi\??)$", re.I)),
)

_POS_FEEDBACK_RE = re.compile(
    r"\b(?:haha+|hehe+|lol|sachi+|sachii+|wah+|waah+|mast|badiya|aww+|nice|cute|sweet|"
    r"same\s+here|bilkul|maza\s+aa\s+gaya|sahi\s+bola|shi\s+bola|good\s+one|thanks|thank\s+you)\b|😂|❤️|😍|🥰|🔥|😊",
    re.I,
)
_NEG_FEEDBACK_RE = re.compile(
    r"\b(?:matlab\??|kya\s+bol\s+rah[ia]|samjh[ia]\s+nahi|same\s+reply|repeat|bot\s+ho|"
    r"chatbot\s+ho|robot\s+ho|pagal\s+ho|sense\s+nahi|bakwas|galat\s+reply|galat\s+jawab)\b",
    re.I,
)
_UNSAFE_OR_META_RE = re.compile(
    r"(?:as\s+an\s+ai|language\s+model|i\s+am\s+a\s+bot|openai|gemini|groq|prompt|"
    r"\(no\s+reply\)|\(कोई\s+जवाब\s+नहीं\)|tameez\s+se\s+baat|block\s+kar\s+dungi|"
    r"pais[ae]\s+ka\s+need|paise\s+chahiye|paise\s+bhej|help\s+kar\s+saktai|saktai|"
    r"dekh\s+nhi\s+hi\s+nahi|arey\s+beta|sochne\s+do\s+thoda|thoda\s+time\s+toh\s+do|"
    r"most\s+welcome\s+koi\s+baat|support\s+group\s+ka\s+link|/help|"
    r"\b(?:gpay|phonepe|paytm|upi)\b|gandi\s+baat|gaali|matchmaker|http://|https://|@\w+|"
    r"oops,?\s*i'?m\s+done|end\s+of\s+response|\[end\]|<\|eot_id\|>|mere\s+pas+\s+koi\s+gf\s+nhi|i\s+love\s+you\s+too)",
    re.I,
)
_HALLUCINATION_OR_PERSONA_SLIP_RE = re.compile(
    r"\b(?:aashika|anshika\s+sharma|rohit\s+sharma\s+ki\s+behen|kal\s+(?:sunday|monday|tuesday|wednesday|thursday|friday|saturday)\s+tha|"
    r"photo\s+bhej\s+dungi|pic\s+bhej\s+dungi|vc\s+kar\s+lungi|video\s+call\s+karungi|milne\s+aa\s+jaungi|"
    r"(?:terrace|chhat)\s+pe\s+(?:chill|mil)\w*|(?:saari|sari|best)\s+jagah\s+ghuma?ungi|(?:bus|auto|cab)\s+se\s+aati\s+hu)\b",
    re.I,
)
_MORNING_REPLY_RE = re.compile(r"\b(?:good\s*morning|subah\s+ho\s+gayi|gm\b|suprabhat)\b", re.I)
_NIGHT_REPLY_RE = re.compile(r"\b(?:good\s*night|goodnight|sweet\s+dreams|so\s+jao\s+ab|sone\s+ja\s+rahi)\b", re.I)

_MALE_VERB_FIXES: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bchahegi\b", re.I), "chahoge"),
    (re.compile(r"\bkarti\s+ho\b", re.I), "karte ho"),
    (re.compile(r"\bkar\s+rahi\s+ho\b", re.I), "kar rahe ho"),
    (re.compile(r"\bja\s+rahi\s+ho\b", re.I), "ja rahe ho"),
    (re.compile(r"\bso\s+rahi\s+ho\b", re.I), "so rahe ho"),
    (re.compile(r"\bkhayi\s+ho\b", re.I), "khaye ho"),
)
_SELF_GENDER_FIXES: Tuple[Tuple[re.Pattern, str], ...] = (
    (re.compile(r"\bsamajh\s+gaya\b", re.I), "samajh gayi"),
    (re.compile(r"\bkar\s+raha\s+hu\b", re.I), "kar rahi hu"),
    (re.compile(r"\bja\s+raha\s+hu\b", re.I), "ja rahi hu"),
    (re.compile(r"\bso\s+raha\s+hu\b", re.I), "so rahi hu"),
)

_SAFE_MATH_RE = re.compile(r"^\s*(?:what\s+is\s+|calculate\s+|kitna\s+hota\s+hai\s+)?([0-9]+(?:\.[0-9]+)?(?:\s*[\+\-\*\/\%]\s*[0-9]+(?:\.[0-9]+)?)+)\s*(?:=\s*\??|\?|kitna\s+hota\s+hai\??)?\s*$", re.I)
_SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
}


def is_offline_auto_evolve_enabled() -> bool:
    return bool(_OFFLINE_AUTO_MODE)


def set_offline_auto_evolve(enabled: bool) -> bool:
    global _OFFLINE_AUTO_MODE
    _OFFLINE_AUTO_MODE = bool(enabled)
    return _OFFLINE_AUTO_MODE


def detect_offline_intent(text: str) -> str:
    """Classify a message into a compact conversational intent cluster."""
    t = (text or "").strip()
    if not t:
        return "general"
    for intent, pat in _INTENT_PATTERNS:
        if pat.search(t):
            return intent
    return "general"


def detect_question_type(text: str) -> str:
    """Detect conversational question/turn type so offline recall stays strictly on-topic."""
    t = (text or "").strip()
    if not t:
        return "statement"
    for qtype, pat in _QTYPE_PATTERNS:
        if pat.search(t):
            return qtype
    if "?" in t:
        return "question"
    return "statement"


def _extract_tokens(text: str) -> List[str]:
    toks = [
        w for w in re.findall(r"[a-zA-Z0-9\u0900-\u097F]{2,20}", (text or "").lower())
        if w not in _STOPWORDS
    ]
    seen = set()
    out: List[str] = []
    for w in toks:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return out[:14]


def _extract_bigrams(tokens: List[str]) -> set:
    if len(tokens) < 2:
        return set()
    return {f"{tokens[i]}_{tokens[i + 1]}" for i in range(len(tokens) - 1)}


def _entry_id(
    intent: str,
    trigger: str,
    reply: str,
    prev_intent: str = "",
    *,
    bot_id: int = 0,
    user_id: Optional[int] = None,
    scope: str = "dm",
) -> str:
    uid_part = "" if user_id is None else str(int(user_id))
    scope_part = (scope or "dm").strip().lower()
    raw = f"{int(bot_id or 0)}|{uid_part}|{scope_part}|{intent}|{prev_intent}|{trigger.strip().lower()[:60]}|{reply.strip().lower()[:90]}"
    return hashlib.sha256(raw.encode("utf-8", errors="ignore")).hexdigest()[:14]


def _is_time_contradicting_reply(reply_text: str, *, now_ist: Optional[datetime] = None) -> bool:
    """Prevent serving 'good morning' at night, 'good night' in daytime, or 'dinner' at noon."""
    dt = now_ist or datetime.now(_IST)
    hr = dt.hour
    if _MORNING_REPLY_RE.search(reply_text) and not (5 <= hr <= 11):
        return True
    if _NIGHT_REPLY_RE.search(reply_text) and (6 <= hr <= 18):
        return True
    try:
        from nexichat.ai.human_realism import is_reply_time_appropriate
        if not is_reply_time_appropriate(reply_text, "", now_ist=dt):
            return True
    except Exception:
        pass
    return False


_MAX_SAFE_MATH_LEN = 120
_MAX_SAFE_MATH_DEPTH = 32
_RE_OFFLINE_TIME = re.compile(
    r"\b(?:time\s+kya\s+hua|kitne\s+baje|abhi\s+kya\s+time|what\s+time\s+is\s+it|current\s+time)\b"
)
_RE_OFFLINE_DATE = re.compile(
    r"\b(?:aaj\s+kaun\s*sa\s+din|aaj\s+kya\s+din|what\s+day\s+is\s+(?:it|today)|aaj\s+ki\s+date|aaj\s+kitni\s+tarikh|today'?s\s+date)\b"
)
_RE_OFFLINE_MY_NAME = re.compile(
    r"\b(?:mera\s+naam\s+kya\s+hai|what\s+is\s+my\s+name|mera\s+naam\s+yaad\s+hai)\b"
)
_RE_OFFLINE_MY_FACTS = re.compile(
    r"\b(?:mere\s+baare\s+me\s+kya\s+yaad|kya\s+yaad\s+hai\s+mere\s+baare|main\s+kahan\s+se\s+hu|mai\s+kaha\s+se\s+hu)\b"
)
_RE_COUNTERFACTUAL_CLOCK = re.compile(r"\b(?:what\s+if|maan\s+lo|suppose|imagine|hota|hote|hoti)\b", re.IGNORECASE)
_RE_HYPOTHETICAL = re.compile(
    r"\b(?:agar|what\s+if|suppose|imagine|maan\s+lo|if\s+it\s+were|assuming)\b",
    re.IGNORECASE,
)
_RE_OFFLINE_LOC_QUERY = re.compile(r"\b(?:main\s+kahan\s+se\s+hu|mai\s+kaha\s+se\s+hu)\b", re.IGNORECASE)
_RE_LOC_FACT = re.compile(
    r"\b(?:se\s+hu|se\s+hai|lives?\s+in|from\s+[a-z]|rehta|rehti|city|town|staying\s+in|born\s+in)\b",
    re.IGNORECASE,
)


def _safe_eval_arithmetic(expr: str) -> Optional[float]:
    """Safely evaluate basic arithmetic (+, -, *, /, %) via bounded AST with finite-result guard."""
    if not expr or len(expr) > _MAX_SAFE_MATH_LEN:
        return None
    try:
        node = ast.parse(expr, mode="eval").body

        def _eval(n: ast.AST, depth: int = 0) -> float:
            if depth > _MAX_SAFE_MATH_DEPTH:
                raise ValueError("Expression too deep")
            if isinstance(n, ast.Constant) and isinstance(n.value, (int, float)):
                val = float(n.value)
                if not math.isfinite(val):
                    raise OverflowError("Non-finite constant")
                return val
            if isinstance(n, ast.BinOp) and type(n.op) in _SAFE_OPS:
                left = _eval(n.left, depth + 1)
                right = _eval(n.right, depth + 1)
                if isinstance(n.op, (ast.Div, ast.Mod)) and right == 0:
                    raise ZeroDivisionError()
                res = float(_SAFE_OPS[type(n.op)](left, right))
                if not math.isfinite(res):
                    raise OverflowError("Non-finite result")
                return res
            if isinstance(n, ast.UnaryOp) and isinstance(n.op, (ast.UAdd, ast.USub)):
                val = _eval(n.operand, depth + 1)
                return val if isinstance(n.op, ast.UAdd) else -val
            raise ValueError("Unsupported op")

        result = _eval(node, 0)
        return result if math.isfinite(result) else None
    except Exception:
        return None


def _ensure_cold_offline_vault_schema(conn) -> None:
    """Ensure cold_offline_vault has scoped (bot_id, user_id, scope) columns and quarantine legacy unowned rows (N3-2)."""
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS cold_offline_vault (
            entry_id TEXT PRIMARY KEY,
            intent TEXT NOT NULL,
            lang TEXT NOT NULL,
            trigger_text TEXT NOT NULL,
            reply_text TEXT NOT NULL,
            score REAL NOT NULL DEFAULT 1.0,
            uses INTEGER NOT NULL DEFAULT 0,
            pos INTEGER NOT NULL DEFAULT 0,
            neg INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL,
            bot_id INTEGER NOT NULL DEFAULT 0,
            user_id INTEGER,
            scope TEXT NOT NULL DEFAULT 'dm'
        )
        """
    )
    cols = {str(r[1]).lower() for r in conn.execute("PRAGMA table_info(cold_offline_vault)").fetchall()}
    migrated_legacy = False
    if "bot_id" not in cols:
        conn.execute("ALTER TABLE cold_offline_vault ADD COLUMN bot_id INTEGER NOT NULL DEFAULT 0")
        migrated_legacy = True
    if "user_id" not in cols:
        conn.execute("ALTER TABLE cold_offline_vault ADD COLUMN user_id INTEGER")
        migrated_legacy = True
    if "scope" not in cols:
        conn.execute("ALTER TABLE cold_offline_vault ADD COLUMN scope TEXT NOT NULL DEFAULT 'legacy_quarantined'")
        migrated_legacy = True
    if migrated_legacy:
        # Quarantine all pre-migration unowned rows so they can never leak across users/bots (N3-2)
        conn.execute("UPDATE cold_offline_vault SET scope = 'legacy_quarantined' WHERE user_id IS NULL")
        conn.commit()


def _ensure_vault_loaded() -> None:
    global _VAULT_LOADED
    if _VAULT_LOADED:
        return
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _cs_lock:
            conn = _connect()
            _ensure_cold_offline_vault_schema(conn)
            # 10r: Quarantine any NULL user_id rows on every load so legacy/corrupt unowned rows never leak
            conn.execute(
                "UPDATE cold_offline_vault SET scope = 'legacy_quarantined' "
                "WHERE user_id IS NULL AND (scope IS NULL OR scope != 'legacy_quarantined')"
            )
            conn.commit()
            rows = conn.execute(
                "SELECT entry_id, intent, lang, trigger_text, reply_text, score, uses, pos, neg, updated_at, "
                "bot_id, user_id, scope "
                "FROM cold_offline_vault WHERE score > -1.5 ORDER BY score DESC, updated_at DESC LIMIT 600"
            ).fetchall()
            for r in rows:
                eid = str(r[0])
                row_uid = int(r[11]) if r[11] is not None else None
                row_scope = str(r[12] or "dm").strip().lower()
                # N3-2: Fail closed — quarantine unowned/legacy persisted rows so they are NEVER served across users
                if row_uid is None or row_scope == "legacy_quarantined":
                    continue
                trig = str(r[3])
                toks = _extract_tokens(trig)
                _OFFLINE_VAULT[eid] = {
                    "id": eid,
                    "intent": str(r[1]),
                    "prev_intent": "",
                    "qtype": detect_question_type(trig),
                    "lang": str(r[2]),
                    "trigger": trig,
                    "reply": str(r[4]),
                    "tokens": toks,
                    "score": float(r[5]),
                    "uses": int(r[6]),
                    "pos": int(r[7]),
                    "neg": int(r[8]),
                    "ts": float(r[9]),
                    "bot_id": int(r[10] or 0),
                    "user_id": row_uid,
                    "scope": row_scope,
                }
            _VAULT_LOADED = True
    except Exception:
        pass


def _persist_vault_entry(entry: Dict[str, Any]) -> None:
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _cs_lock:
            conn = _connect()
            _ensure_cold_offline_vault_schema(conn)
            conn.execute(
                """
                INSERT OR REPLACE INTO cold_offline_vault
                (entry_id, intent, lang, trigger_text, reply_text, score, uses, pos, neg, updated_at, bot_id, user_id, scope)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    entry["id"],
                    entry["intent"],
                    entry["lang"],
                    entry["trigger"][:160],
                    entry["reply"][:240],
                    float(entry["score"]),
                    int(entry["uses"]),
                    int(entry["pos"]),
                    int(entry["neg"]),
                    float(entry["ts"]),
                    int(entry.get("bot_id") or 0),
                    int(entry["user_id"]) if entry.get("user_id") is not None else None,
                    str(entry.get("scope") or "dm").strip().lower(),
                ),
            )
            conn.commit()
    except Exception:
        pass


def _delete_vault_entry_db(entry_id: str) -> None:
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock

        with _cs_lock:
            conn = _connect()
            conn.execute("DELETE FROM cold_offline_vault WHERE entry_id = ?", (entry_id,))
            conn.commit()
    except Exception:
        pass


# ==============================================================================
# 0. ZERO-HALLUCINATION REAL-TIME GROUNDED OFFLINE FACT & PROFILE ANSWERER
# ==============================================================================
def resolve_accurate_offline_fact_reply(
    user_text: str,
    *,
    user_name: str = "Friend",
    vivid_mem: Optional[Dict[str, Any]] = None,
    now_ist: Optional[datetime] = None,
) -> Optional[str]:
    """
    Give 100% accurate, verified answers in offline/quota-exhausted mode for:
    - Exact live IST time / day / date queries
    - Quick arithmetic calculations (safe AST evaluator)
    - User's own saved name / remembered facts from vivid_mem
    """
    if not _OFFLINE_AUTO_MODE or not user_text:
        return None
    txt = user_text.strip()
    low = txt.lower()
    dt = now_ist or datetime.now(_IST)

    # 1. Exact IST Time query (T3-20 / W3-2: skip counterfactuals like "agar abhi kitne baje hote toh")
    if _RE_OFFLINE_TIME.search(low) and not _RE_COUNTERFACTUAL_CLOCK.search(low):
        t_str = dt.strftime("%I:%M %p").lstrip("0")
        _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
        return f"abhi {t_str} ho rahe hain"

    # 2. Exact IST Day / Date query
    if _RE_OFFLINE_DATE.search(low) and not _RE_COUNTERFACTUAL_CLOCK.search(low):
        day_name = dt.strftime("%A")
        date_str = dt.strftime("%d %B %Y").lstrip("0")
        _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
        return f"aaj {day_name}, {date_str} hai"

    # 3. Safe Arithmetic calculation
    m_math = _SAFE_MATH_RE.match(txt)
    if m_math:
        val = _safe_eval_arithmetic(m_math.group(1))
        if val is not None and math.isfinite(val):
            rounded = round(val)
            ans_s = str(int(rounded)) if abs(val - rounded) < 1e-9 else f"{val:.6f}".rstrip("0").rstrip(".")
            _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
            return f"{ans_s} hota hai"

    # W3-2: Scope hypothetical guard to fact-recall only (allow clock/date/math)
    if _RE_HYPOTHETICAL.search(low):
        return None

    # 4. User's own name recall
    if _RE_OFFLINE_MY_NAME.search(low):
        clean_n = (user_name or "").strip()
        if clean_n and clean_n.lower() not in {"friend", "user", "unknown"}:
            _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
            return f"haan yaad hai, {clean_n} hi toh hai tumhara naam"

    # 5. User's own remembered facts (e.g., city/hobbies) from vivid_mem
    if vivid_mem and _RE_OFFLINE_MY_FACTS.search(low):
        facts = [str(f).strip() for f in (vivid_mem.get("facts") or []) if str(f).strip()]
        if facts:
            if _RE_OFFLINE_LOC_QUERY.search(low):
                loc_match = next((f for f in facts if _RE_LOC_FACT.search(f)), None)
                if not loc_match:
                    return None
                _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
                return f"haan yaad hai, {loc_match}"
            _OUTAGE_STATE["total_fact_hits"] = int(_OUTAGE_STATE["total_fact_hits"]) + 1
            return f"haan yaad hai, {', '.join(facts[:3])}"

    return None


# ==============================================================================
# 1. AUTO ONLINE -> OFFLINE KNOWLEDGE & CONTEXT-CHAIN DISTILLER (SELF-LEARNING)
# ==============================================================================
def distill_online_reply_for_offline(
    user_text: str,
    ai_reply: str,
    *,
    lang: str = "hinglish",
    prev_bot_reply: str = "",
    now_ts: Optional[float] = None,
    bot_id: Any = 0,
    user_id: Optional[int] = None,
    scope: str = "dm",
    is_group: bool = False,
    is_secretary: bool = False,
) -> Optional[str]:
    """
    Passively distill clean live AI replies & multi-turn context chains into the
    Offline Evolved Vault so offline/quota-exhausted replies stay natural and accurate.
    """
    if not _OFFLINE_AUTO_MODE:
        return None
    # N3-2: Never distill group or secretary-mode turns into the shared DM offline vault
    norm_scope = (scope or "dm").strip().lower()
    if is_group or is_secretary or norm_scope != "dm":
        return None
    # 10r: Fail closed — refuse distillation without a valid positive user_id
    if user_id is None or int(user_id or 0) <= 0:
        return None
    _ensure_vault_loaded()
    u_txt = re.sub(r"\s+", " ", (user_text or "").strip())
    raw_reply = re.sub(r"\s+", " ", (ai_reply or "").strip())
    if _UNSAFE_OR_META_RE.search(raw_reply) or _HALLUCINATION_OR_PERSONA_SLIP_RE.search(raw_reply):
        return None
    r_txt = improve_offline_reply_quality(raw_reply)
    if not u_txt or not r_txt:
        return None
    norm_lang = (lang or "hinglish").strip().lower()
    try:
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips
        r_txt = _sanitize_gender_and_script_slips(
            r_txt,
            prefer_roman_hinglish=(norm_lang != "hindi"),
            replace_cliches=(norm_lang != "english"),
        ) or r_txt
    except Exception:
        pass
    u_words = u_txt.split()
    r_words = r_txt.split()
    if len(u_words) < 1 or len(u_words) > 28 or len(r_words) < 2 or len(r_words) > 22:
        return None
    if _UNSAFE_OR_META_RE.search(r_txt) or _UNSAFE_OR_META_RE.search(u_txt):
        return None
    if _HALLUCINATION_OR_PERSONA_SLIP_RE.search(r_txt):
        return None
    if "?" in u_txt and len(u_words) >= 14:
        return None

    intent = detect_offline_intent(u_txt)
    qtype = detect_question_type(u_txt)
    prev_intent = detect_offline_intent(prev_bot_reply) if prev_bot_reply else ""
    if prev_intent == "general":
        prev_intent = ""
    eid = _entry_id(
        intent,
        u_txt,
        r_txt,
        prev_intent=prev_intent if qtype == "short_followup" else "",
        bot_id=int(bot_id or 0),
        user_id=(int(user_id) if user_id is not None else None),
        scope=norm_scope,
    )
    ts = float(now_ts if now_ts is not None else time.time())
    tokens = _extract_tokens(u_txt)

    if eid in _OFFLINE_VAULT:
        ent = _OFFLINE_VAULT[eid]
        ent["score"] = round(min(10.0, float(ent.get("score", 1.0)) + 0.35), 2)
        ent["ts"] = ts
        _persist_vault_entry(ent)
        return eid

    entry = {
        "id": eid,
        "intent": intent,
        "prev_intent": prev_intent if qtype == "short_followup" else "",
        "qtype": qtype,
        "lang": norm_lang,
        "trigger": u_txt[:160],
        "reply": r_txt[:240],
        "tokens": tokens,
        "score": 1.2,
        "uses": 0,
        "pos": 0,
        "neg": 0,
        "ts": ts,
        "bot_id": int(bot_id or 0),
        "user_id": int(user_id) if user_id is not None else None,
        "scope": norm_scope,
    }
    _OFFLINE_VAULT[eid] = entry
    _OUTAGE_STATE["total_distilled"] = int(_OUTAGE_STATE["total_distilled"]) + 1
    if entry["prev_intent"]:
        _OUTAGE_STATE["total_context_chains"] = int(_OUTAGE_STATE["total_context_chains"]) + 1
    # N3-34: Evict down to cap in one pass rather than only popping a single entry (snapshot items to avoid OrderedDict mutation during iteration)
    while len(_OFFLINE_VAULT) > 700:
        worst_id = min(
            list(_OFFLINE_VAULT.items()),
            key=lambda kv: (float(kv[1].get("score", 0.0)), float(kv[1].get("ts", 0.0))),
        )[0]
        _OFFLINE_VAULT.pop(worst_id, None)
        _delete_vault_entry_db(worst_id)
    _persist_vault_entry(entry)
    return eid


# ==============================================================================
# 2. AUTO OFFLINE SELF-IMPROVEMENT: PRE-FLIGHT POLISHER & LIVE FEEDBACK SCORER
# ==============================================================================
def improve_offline_reply_quality(
    reply_text: str,
    *,
    user_gender: Optional[str] = None,
) -> str:
    """Polish an offline reply for female Anshika Hinglish & male-user pronoun accuracy."""
    out = re.sub(r"\s+", " ", (reply_text or "").strip())
    if not out:
        return ""
    for pat, repl in _SELF_GENDER_FIXES:
        out = pat.sub(repl, out)
    try:
        from nexichat.ai.text_sanitizer import _sanitize_gender_and_script_slips
        out = _sanitize_gender_and_script_slips(out)
    except Exception:
        pass
    if (user_gender or "").lower() == "male":
        for pat, repl in _MALE_VERB_FIXES:
            out = pat.sub(repl, out)
    return out.strip()


def purge_bad_offline_vault_entries() -> int:
    """Purge masculine slips, money solicitations, or unsafe entries from Offline Vault & SQLite."""
    _ensure_vault_loaded()
    removed = 0
    try:
        from nexichat.database.hibiscus_lexicon import is_girl_persona_appropriate
    except Exception:
        is_girl_persona_appropriate = None
    for eid in list(_OFFLINE_VAULT.keys()):
        ent = _OFFLINE_VAULT.get(eid) or {}
        rep = str(ent.get("reply") or "").strip()
        trig = str(ent.get("trigger") or "").strip()
        bad_persona = bool(is_girl_persona_appropriate and not is_girl_persona_appropriate(rep))
        if (
            not rep
            or float(ent.get("score", 0.0)) <= -1.0
            or _UNSAFE_OR_META_RE.search(rep)
            or _UNSAFE_OR_META_RE.search(trig)
            or _HALLUCINATION_OR_PERSONA_SLIP_RE.search(rep)
            or bad_persona
        ):
            _OFFLINE_VAULT.pop(eid, None)
            _delete_vault_entry_db(eid)
            removed += 1
    return removed


def record_offline_reply_served(
    user_id: Optional[int],
    entry_id: str,
    reply_text: str,
    *,
    now_ts: Optional[float] = None,
    bot_id: Any = 0,
) -> None:
    if not user_id or not entry_id:
        return
    _LAST_OFFLINE_SERVED[(int(bot_id or 0), int(user_id))] = {
        "entry_id": entry_id,
        "reply": (reply_text or "")[:200],
        "ts": float(now_ts if now_ts is not None else time.time()),
    }
    if len(_LAST_OFFLINE_SERVED) > 512:
        try:
            _LAST_OFFLINE_SERVED.pop(next(iter(_LAST_OFFLINE_SERVED)), None)
        except Exception:
            pass


def delete_user_offline_vault_entries(user_id: Optional[int], *, bot_id: Optional[int] = None) -> int:
    """Delete a user's distilled offline vault entries from BOTH RAM and SQLite (bot-scoped when bot_id given) (N3-2)."""
    if not user_id:
        return 0
    uid = int(user_id)
    bid_filter = int(bot_id) if bot_id is not None else None
    removed_ram = 0
    for eid in list(_OFFLINE_VAULT.keys()):
        ent = _OFFLINE_VAULT.get(eid) or {}
        if ent.get("user_id") != uid:
            continue
        if bid_filter is not None and int(ent.get("bot_id") or 0) != bid_filter:
            continue
        _OFFLINE_VAULT.pop(eid, None)
        removed_ram += 1
    removed_db = 0
    try:
        from nexichat.database.cold_store import _connect, _lock as _cs_lock
        with _cs_lock:
            conn = _connect()
            _ensure_cold_offline_vault_schema(conn)
            if bid_filter is not None:
                cur = conn.execute(
                    "DELETE FROM cold_offline_vault WHERE user_id = ? AND bot_id = ?",
                    (uid, bid_filter),
                )
            else:
                cur = conn.execute("DELETE FROM cold_offline_vault WHERE user_id = ?", (uid,))
            removed_db = int(cur.rowcount or 0)
            conn.commit()
    except Exception as exc:
        logger.error("delete_user_offline_vault_entries DB failure for uid=%s bot_id=%s: %s (10r)", uid, bid_filter, exc)
        raise
    return max(removed_ram, removed_db)


def clear_user_offline_state(user_id: Optional[int], *, bot_id: Optional[int] = None) -> int:
    """Clear bot-scoped per-user offline serving/feedback state AND offline vault entries on /forget (N3-2/10r)."""
    if not user_id:
        return 0
    uid = int(user_id)
    served_removed = 0
    if bot_id is not None:
        if _LAST_OFFLINE_SERVED.pop((int(bot_id), uid), None) is not None:
            served_removed = 1
    else:
        for k in [sk for sk in list(_LAST_OFFLINE_SERVED.keys()) if isinstance(sk, tuple) and len(sk) == 2 and sk[1] == uid]:
            _LAST_OFFLINE_SERVED.pop(k, None)
            served_removed += 1
    vault_removed = delete_user_offline_vault_entries(uid, bot_id=bot_id)
    return int(vault_removed) + int(served_removed)


def evaluate_offline_turn_feedback(
    user_id: Optional[int],
    next_user_text: str,
    *,
    now_ts: Optional[float] = None,
    bot_id: Any = 0,
) -> str:
    """
    Evaluate the user's reaction right after an offline evolved reply was sent:
    - Positive engagement -> boost score (+1.5)
    - Confusion / wrong answer / bot-suspicion -> penalize (-2.0) and auto-quarantine if <= -1.5
    """
    if not _OFFLINE_AUTO_MODE or not user_id or not next_user_text:
        return "none"
    uid = int(user_id)
    served = _LAST_OFFLINE_SERVED.pop((int(bot_id or 0), uid), None)
    if not served:
        return "none"
    now = float(now_ts if now_ts is not None else time.time())
    if (now - float(served.get("ts", 0.0))) > 900.0:
        return "none"

    eid = str(served.get("entry_id") or "")
    ent = _OFFLINE_VAULT.get(eid)
    if not ent:
        return "none"

    txt = next_user_text.strip()
    if _NEG_FEEDBACK_RE.search(txt):
        ent["neg"] = int(ent.get("neg", 0)) + 1
        ent["score"] = round(float(ent.get("score", 1.0)) - 2.0, 2)
        if ent["score"] <= -1.5:
            _OFFLINE_VAULT.pop(eid, None)
            _delete_vault_entry_db(eid)
            _OUTAGE_STATE["total_neg_quarantines"] = int(_OUTAGE_STATE["total_neg_quarantines"]) + 1
            return "quarantined"
        _persist_vault_entry(ent)
        return "penalized"

    if _POS_FEEDBACK_RE.search(txt):
        ent["pos"] = int(ent.get("pos", 0)) + 1
        ent["score"] = round(min(12.0, float(ent.get("score", 1.0)) + 1.5), 2)
        _OUTAGE_STATE["total_pos_boosts"] = int(_OUTAGE_STATE["total_pos_boosts"]) + 1
        _persist_vault_entry(ent)
        return "boosted"

    return "none"


# ==============================================================================
# 3. AUTO OFFLINE SELF-EVOLVE: ACCURACY-FIRST SEMANTIC & CONTEXT-CHAIN RECALL
# ==============================================================================
def retrieve_evolved_offline_reply(
    user_text: str,
    *,
    user_id: Optional[int] = None,
    recent_bot_replies: Optional[List[str]] = None,
    lang: str = "hinglish",
    user_gender: Optional[str] = None,
    min_relevance: float = 0.34,
    now_ist: Optional[datetime] = None,
    bot_id: Any = 0,
    scope: str = "dm",
    record_served: bool = False,
) -> Optional[str]:
    """
    Recall the most ACCURATE evolved offline reply using:
    - Question-type compatibility guard (prevents answering 'kya kar rahi ho' with unrelated topics)
    - Multi-turn context-chain alignment for short follow-ups ('haan', 'kyu?', 'aur batao')
    - Token Jaccard + Bigram phrase overlap + Intent alignment + Live quality score
    - IST time-of-day contradiction guard
    """
    if not _OFFLINE_AUTO_MODE:
        return None
    _ensure_vault_loaded()
    if not _OFFLINE_VAULT:
        return None

    q_tokens_list = _extract_tokens(user_text)
    q_tokens = set(q_tokens_list)
    q_bigrams = _extract_bigrams(q_tokens_list)
    q_intent = detect_offline_intent(user_text)
    q_type = detect_question_type(user_text)
    last_bot = (recent_bot_replies[-1] if recent_bot_replies else "") or ""
    prev_bot_intent = detect_offline_intent(last_bot) if last_bot else ""
    norm_lang = (lang or "hinglish").strip().lower()
    recent_low = {(r or "").strip().lower() for r in (recent_bot_replies or []) if r}

    best_entry: Optional[Dict[str, Any]] = None
    best_rank = 0.0

    req_bid = int(bot_id or 0)
    req_uid = int(user_id) if user_id is not None else None
    req_scope = (scope or "dm").strip().lower()
    for ent in _OFFLINE_VAULT.values():
        # N3-2: Strict fail-closed owner/bot/scope isolation (never leak across bots, users, or scopes)
        if ent.get("quarantined"):
            continue
        e_scope = str(ent.get("scope") or "dm").strip().lower()
        if e_scope == "legacy_quarantined" or e_scope != req_scope:
            continue
        e_bid = int(ent.get("bot_id") or 0)
        if e_bid != req_bid:
            continue
        e_uid = ent.get("user_id")
        # 10r: Unowned/NULL user_id entries are NEVER served to any user
        if e_uid is None or req_uid is None or int(e_uid) != req_uid:
            continue
        score = float(ent.get("score", 0.0))
        if score <= -1.0:
            continue
        rep_str = str(ent.get("reply") or "").strip()
        rep_low = rep_str.lower()
        if not rep_low or rep_low in recent_low:
            continue
        if _UNSAFE_OR_META_RE.search(rep_low) or _HALLUCINATION_OR_PERSONA_SLIP_RE.search(rep_low):
            continue
        if _is_time_contradicting_reply(rep_str, now_ist=now_ist):
            continue

        # Strict Question-Type compatibility: specific questions must match same qtype or high token overlap
        e_qtype = str(ent.get("qtype") or detect_question_type(str(ent.get("trigger") or "")))
        e_tokens_list = list(ent.get("tokens") or [])
        e_tokens = set(e_tokens_list)
        overlap = 0.0
        if q_tokens and e_tokens:
            overlap = len(q_tokens & e_tokens) / max(1, len(q_tokens | e_tokens))
        # T3-5: Require non-zero token overlap for non-followup queries so unrelated prompts never match on intent+lang alone
        if q_type != "short_followup" and q_tokens and overlap <= 0.0:
            continue
        if q_type in {"what_doing", "how_are_you", "who_identity"} and e_qtype != q_type and overlap < 0.5:
            continue

        # Multi-turn Context-Chain boost for short follow-ups ("haan", "nahi", "kyu?")
        chain_bonus = 0.0
        if q_type == "short_followup":
            e_prev = str(ent.get("prev_intent") or "")
            if prev_bot_intent and prev_bot_intent != "general" and e_prev == prev_bot_intent:
                chain_bonus = 0.35
            elif e_qtype != "short_followup":
                continue

        e_bigrams = _extract_bigrams(e_tokens_list)
        bigram_bonus = 0.18 * (len(q_bigrams & e_bigrams) / max(1, len(q_bigrams))) if (q_bigrams and e_bigrams) else 0.0
        intent_bonus = 0.24 if (ent.get("intent") == q_intent and q_intent != "general") else 0.0
        qtype_bonus = 0.15 if (q_type != "statement" and e_qtype == q_type) else 0.0
        lang_bonus = 0.08 if ent.get("lang") == norm_lang else 0.0

        relevance = overlap + bigram_bonus + intent_bonus + qtype_bonus + chain_bonus + lang_bonus
        if relevance < min_relevance:
            continue

        quality_mult = max(0.4, min(2.0, 0.8 + (score * 0.15)))
        freshness_pen = 1.0 / (1.0 + 0.08 * int(ent.get("uses", 0)))
        rank = relevance * quality_mult * freshness_pen
        if rank > best_rank:
            best_rank = rank
            best_entry = ent

    if not best_entry:
        return None

    polished = improve_offline_reply_quality(str(best_entry.get("reply") or ""), user_gender=user_gender)
    if not polished:
        return None
    if record_served:
        best_entry["uses"] = int(best_entry.get("uses", 0)) + 1
        _OUTAGE_STATE["total_offline_hits"] = int(_OUTAGE_STATE["total_offline_hits"]) + 1
        record_offline_reply_served(user_id, str(best_entry["id"]), polished, bot_id=bot_id)
    return polished


# ==============================================================================
# 4. AUTO OFFLINE SELF-HEALING: QUOTA-EXHAUSTION PRE-HEAL & VAULT AUDITOR
# ==============================================================================
def record_api_outage_event(*, is_quota_exhausted: bool = False, now_ts: Optional[float] = None) -> float:
    """
    Record that all live AI APIs failed or exhausted quota (HTTP 429 / RPD limit).
    Triggers an automatic accuracy pre-heal on quota exhaustion and returns adaptive
    circuit cooldown seconds (30s -> 60s -> 120s, capped at 180s).
    """
    now = float(now_ts if now_ts is not None else time.time())
    _OUTAGE_STATE["outage_events"] = int(_OUTAGE_STATE["outage_events"]) + 1
    if is_quota_exhausted:
        _OUTAGE_STATE["quota_exhausted_events"] = int(_OUTAGE_STATE["quota_exhausted_events"]) + 1
        run_offline_brain_self_heal(now_ts=now)
    _OUTAGE_STATE["consecutive_outages"] = int(_OUTAGE_STATE["consecutive_outages"]) + 1
    _OUTAGE_STATE["in_outage"] = True
    _OUTAGE_STATE["last_outage_ts"] = now
    streak = int(_OUTAGE_STATE["consecutive_outages"])
    return float(min(180.0, 30.0 * (2 ** min(streak - 1, 2))))


def record_api_recovery_event(*, now_ts: Optional[float] = None) -> None:
    """Record that a live AI API responded cleanly again and heal the outage streak."""
    now = float(now_ts if now_ts is not None else time.time())
    if _OUTAGE_STATE.get("in_outage") or int(_OUTAGE_STATE.get("consecutive_outages", 0)) > 0:
        _OUTAGE_STATE["recovery_events"] = int(_OUTAGE_STATE["recovery_events"]) + 1
    _OUTAGE_STATE["consecutive_outages"] = 0
    _OUTAGE_STATE["in_outage"] = False
    _OUTAGE_STATE["last_recovery_ts"] = now


def run_offline_brain_self_heal(*, max_age_days: float = 30.0, now_ts: Optional[float] = None) -> Dict[str, int]:
    """
    Autonomously heal the Offline Evolved Vault for maximum reply accuracy:
    - Purge entries with negative score, unsafe/meta text, or persona/hallucination slips
    - Purge low-accuracy entries (neg > pos after >= 3 feedbacks)
    - Deduplicate identical replies inside the same intent cluster
    - Prune stale unused entries older than max_age_days
    """
    _ensure_vault_loaded()
    now = float(now_ts if now_ts is not None else time.time())
    max_age_sec = max(86400.0, float(max_age_days) * 86400.0)
    purged_bad = 0
    deduped = 0
    pruned_stale = 0

    seen_reply_keys = set()
    ordered = sorted(
        _OFFLINE_VAULT.items(),
        key=lambda kv: (float(kv[1].get("score", 0.0)), float(kv[1].get("ts", 0.0))),
        reverse=True,
    )
    for eid, ent in ordered:
        rep = str(ent.get("reply") or "").strip()
        score = float(ent.get("score", 0.0))
        pos_c = int(ent.get("pos", 0))
        neg_c = int(ent.get("neg", 0))
        ts = float(ent.get("ts", now))
        low_acc = (pos_c + neg_c) >= 3 and neg_c > pos_c
        if (
            not rep
            or score <= -1.0
            or low_acc
            or _UNSAFE_OR_META_RE.search(rep)
            or _HALLUCINATION_OR_PERSONA_SLIP_RE.search(rep)
        ):
            _OFFLINE_VAULT.pop(eid, None)
            _delete_vault_entry_db(eid)
            purged_bad += 1
            continue
        rkey = (
            int(ent.get("bot_id") or 0),
            ent.get("user_id"),
            str(ent.get("scope") or "dm").lower(),
            str(ent.get("intent") or "general"),
            str(ent.get("prev_intent") or ""),
            rep.lower(),
        )
        if rkey in seen_reply_keys:
            _OFFLINE_VAULT.pop(eid, None)
            _delete_vault_entry_db(eid)
            deduped += 1
            continue
        seen_reply_keys.add(rkey)
        if (now - ts) > max_age_sec and pos_c == 0:
            _OFFLINE_VAULT.pop(eid, None)
            _delete_vault_entry_db(eid)
            pruned_stale += 1

    _OUTAGE_STATE["total_heals"] = int(_OUTAGE_STATE["total_heals"]) + 1
    return {
        "purged_bad": purged_bad,
        "deduped": deduped,
        "pruned_stale": pruned_stale,
        "remaining": len(_OFFLINE_VAULT),
    }


def compute_offline_accuracy_pct() -> float:
    """Compute live Offline Brain Accuracy % from verified fact hits + positive vs negative feedback."""
    good = int(_OUTAGE_STATE.get("total_pos_boosts", 0)) + int(_OUTAGE_STATE.get("total_fact_hits", 0))
    bad = int(_OUTAGE_STATE.get("total_neg_quarantines", 0))
    total = good + bad
    if total == 0:
        return 100.0
    return round((good / total) * 100.0, 1)


def get_offline_evolution_generation() -> int:
    """Compute Offline Brain Evolution Generation (Gen 1..5)."""
    xp = (
        len(_OFFLINE_VAULT)
        + int(_OUTAGE_STATE.get("total_pos_boosts", 0)) * 3
        + int(_OUTAGE_STATE.get("total_fact_hits", 0)) * 2
        + int(_OUTAGE_STATE.get("total_offline_hits", 0))
    )
    if xp >= 200:
        return 5
    if xp >= 90:
        return 4
    if xp >= 35:
        return 3
    if xp >= 10:
        return 2
    return 1


def get_offline_evolution_status() -> Dict[str, Any]:
    _ensure_vault_loaded()
    return {
        "auto_mode": _OFFLINE_AUTO_MODE,
        "generation": get_offline_evolution_generation(),
        "accuracy_pct": compute_offline_accuracy_pct(),
        "vault_size": len(_OFFLINE_VAULT),
        "context_chains": int(_OUTAGE_STATE.get("total_context_chains", 0)),
        "in_outage": bool(_OUTAGE_STATE.get("in_outage", False)),
        "outage_events": int(_OUTAGE_STATE.get("outage_events", 0)),
        "quota_exhausted_events": int(_OUTAGE_STATE.get("quota_exhausted_events", 0)),
        "recovery_events": int(_OUTAGE_STATE.get("recovery_events", 0)),
        "total_distilled": int(_OUTAGE_STATE.get("total_distilled", 0)),
        "total_offline_hits": int(_OUTAGE_STATE.get("total_offline_hits", 0)),
        "total_fact_hits": int(_OUTAGE_STATE.get("total_fact_hits", 0)),
        "total_pos_boosts": int(_OUTAGE_STATE.get("total_pos_boosts", 0)),
        "total_neg_quarantines": int(_OUTAGE_STATE.get("total_neg_quarantines", 0)),
        "total_heals": int(_OUTAGE_STATE.get("total_heals", 0)),
    }


def format_offline_evolve_report(notice: str = "") -> str:
    st = get_offline_evolution_status()
    note_line = f"\n✨ **{notice}**" if notice else ""
    api_state = "🔴 Offline / Quota Fallback Active" if st["in_outage"] else "🟢 Live APIs Healthy (Passive Learning ON)"
    return (
        "📴 **Offline Brain AUTO Self-Evolution & Accuracy Report**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ **Offline AUTO Mode:** `{'AUTO (ON)' if st['auto_mode'] else 'MANUAL (OFF)'}` | **Gen:** `Gen {st['generation']}` | **Accuracy:** `{st['accuracy_pct']}%`\n"
        f"🌐 **API Circuit State:** {api_state}\n"
        f"🧠 **Evolved Offline Vault:** `{st['vault_size']}` pairs (`{st['context_chains']}` multi-turn chains • `{st['total_fact_hits']}` exact fact hits)\n"
        f"📈 **Self-Improvement:** `+{st['total_pos_boosts']} boosted` • `-{st['total_neg_quarantines']} quarantined` • Served: `{st['total_offline_hits']}`\n"
        f"🩺 **Self-Healing Cycles:** `{st['total_heals']}` | Quota/Outages healed: `{st['recovery_events']}/{st['outage_events']}` (429/Quota: `{st['quota_exhausted_events']}`)"
        f"{note_line}"
    )
