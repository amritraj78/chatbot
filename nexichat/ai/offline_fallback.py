"""History-Grounded & Emotion-Aware Offline Response Engine (Part 13)."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

from nexichat.ai.decision_engine import build_decision_state
from nexichat.ai.reply_variation import get_aged_natural_expression, pick_varied_reply

_SAFE_RECALL_SNIPPET_RE = re.compile(r"(?:exam|paper|jee|neet|problem|issue|maths|physics|study|college|project|bug|error|office)", re.I)


def generate_grounded_offline_reply(
    user_id: int,
    user_text: str,
    *,
    user_name: str = "Friend",
    chat_id: int = 0,
    include_dm: bool = True,
    bot_id: Optional[Any] = None,
    recent_bot_replies: Optional[List[str]] = None,
    now_ts: Optional[float] = None,
) -> Optional[Dict[str, Any]]:
    """
    Generate accurate offline answers strictly grounded in verified 14-day history,
    comfort boundaries, emotional confidence, and adaptive reply length — never inventing history.
    """
    decision = build_decision_state(
        user_id,
        user_text,
        chat_id=chat_id,
        include_dm=include_dm,
        bot_id=bot_id,
        now_ts=now_ts,
        persist=False,
    )

    if decision.get("override_reply"):
        return {"text": decision["override_reply"], "decision": decision, "source": "boundary_guard"}

    if decision.get("clarification_required"):
        clar = pick_varied_reply(
            [
                "kaunsi wali baat bol rahe ho thoda hint doge kya taaki sahi se samajh saku",
                "thoda sa yaad dilaoge kaunse topic ki baat ho rahi hai",
            ],
            recent_replies=recent_bot_replies or (),
        )
        return {"text": clar, "decision": decision, "source": "clarification"}

    hist = decision.get("history") or {}
    matches = hist.get("matches") or []
    is_hist_ref = bool(hist.get("is_historical_reference"))
    emotion = str(decision.get("emotion") or "neutral")
    length_cat = str(decision.get("reply_length") or "short")
    pragmatics = decision.get("pragmatics") or {}

    if pragmatics.get("correction_detected"):
        repair = get_aged_natural_expression("repair", recent_replies=recent_bot_replies or ())
        return {"text": f"{repair}, batao ab clear kya kehna chah rahe the", "decision": decision, "source": "correction_repair"}

    if pragmatics.get("unfinished"):
        return {
            "text": pick_varied_reply(
                ["koi baat nhi aaram se bata dena jab man ho", "theek hai no pressure jab share karna ho bolna"],
                recent_replies=recent_bot_replies or (),
            ),
            "decision": decision,
            "source": "unfinished_hesitation",
        }

    # 1. Grounded recall when older days' records exist (Scenario A / Scenario C)
    if matches and (is_hist_ref or decision.get("topic") in ("studies_work",) or _SAFE_RECALL_SNIPPET_RE.search(user_text)):
        relevant = [m for m in matches if m.get("role") == "user"] or matches
        latest_match = relevant[-1]
        snippet = str(latest_match.get("text") or "").strip()[:95]
        day_k = str(latest_match.get("day_key") or "pehle")
        if snippet:
            if decision.get("language") == "english":
                return {
                    "text": f"yeah from {day_k} you mentioned '{snippet}' — tell me what happened with it now",
                    "decision": decision,
                    "source": "14d_history_verified",
                }
            if is_hist_ref:
                return {
                    "text": f"haan yaad hai {day_k} wali baat ('{snippet}') || abhi exact kya problem aa rahi hai usme batao",
                    "decision": decision,
                    "source": "14d_history_verified",
                }

    # 2. Ambiguous / short agreement ('Haan theek hai.') -> calm neutral/brief reply, NEVER fake sadness!
    if emotion == "uncertain" and length_cat == "very_short":
        return {
            "text": pick_varied_reply(["haan theek hai", "achha", "hmm sahi hai"], recent_replies=recent_bot_replies or ()),
            "decision": decision,
            "source": "ambiguous_neutral",
        }

    # 3. Genuine explicit sadness/worry gets supportive depth matching listening-vs-advice mode
    if emotion in ("sad", "worried", "disappointed", "frustrated"):
        name_bit = user_name if (user_name and user_name.lower() != "friend") else "yaar"
        if pragmatics.get("ask_before_advice"):
            return {
                "text": f"samajh sakti hu {name_bit} thoda heavy lag raha hoga, main sun rahi hu chaho toh bas share kar lo ya suggestion chahiye toh batao",
                "decision": decision,
                "source": "emotional_support",
            }
        if length_cat in ("medium", "long"):
            return {
                "text": (
                    f"arey {name_bit} itna stress mat lo na har mushkil waqt nikal jata hai || "
                    f"thoda aaram se saans lo aur batao exact kya pareshan kar raha hai main sun rahi hu"
                ),
                "decision": decision,
                "source": "emotional_support",
            }
        return {
            "text": f"arey {name_bit} tension mat lo sab theek ho jayega bolo kya hua",
            "decision": decision,
            "source": "emotional_support",
        }

    # 4. Multi-question coverage fallback when external APIs are offline
    cov_items = decision.get("coverage_items") or []
    q_clauses = [c.get("clause", "") for c in cov_items if c.get("kind") == "question"]
    if len(q_clauses) >= 2:
        joined_q = " ".join(q_clauses).lower()
        if any(k in joined_q for k in ("exam", "padhai", "notes", "study", "syllabus")):
            return {
                "text": "aapke exam schedule ka exact record abhi saved nhi hai par padhai ke liye pehle weak topics short notes me revise karo aur practice questions solve karo",
                "decision": decision,
                "source": "multi_topic_coverage",
            }
        return {
            "text": f"dono baaton pe dhyan diya hai pehle part me exact detail saved nhi hai par second question ke hisab se aaram se step by step batao kya help chahiye",
            "decision": decision,
            "source": "multi_topic_coverage",
        }

    return None
