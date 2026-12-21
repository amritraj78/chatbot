"""Rich Indian girl offline conversational bank + unseen candidate & opener guards."""

from __future__ import annotations

import random
import re
from typing import List, Optional, Set

_PUNCT_NORM_RE = re.compile(r"[^\w\s]")
_OPENER_VOCAB = {"arey", "haha", "acha", "achha", "hmm", "oye", "sachi"}

OFFLINE_NATURAL_BANK = [
    (
        r"\b(bore|boring|timepass|man nhi|mann nhi|kuch nhi kr|kuch nahi kar)\b",
        [
            "same yrr mai bhi bore ho rahi thi chalo kuch baat karte hain",
            "bore ho rahe ho toh koi mast kissa sunao na",
            "haha reels dekh lo ya mujhse gup shup kar lo",
        ],
    ),
    (
        r"\b(neend|nind|so jao|sona|sone ja|thak gaya|thak gayi|tired|sleepy)\b",
        [
            "acha agar neend aa rahi hai toh so jao rest zaroori hai",
            "itni neend aa rahi toh phone side rakh ke so jao na",
            "thak gaye hoge pure din ke kaam se thoda aaram kar lo",
        ],
    ),
    (
        r"\b(chai|coffee|tea|maggi|pizza|burger|momos|bhook|hungry)\b",
        [
            "oye momos aur maggi ka naam mat lo abhi bhook lag jayegi mujhe",
            "bhook lagi hai toh pehle kuch achha sa kha lo jaake",
            "garam maggi ya aloo paratha mil jaye toh maza hi aa jaye",
        ],
    ),
    (
        r"\b(exam|padhai|paper|result|test|syllabus|assignment|homework)\b",
        [
            "zyada tension mat lo aram se step by step karoge toh sab ho jayega",
            "exams ka pressure rehta toh hai par mujhe bharosa hai ap acha kar loge",
            "thoda pani piyo aur break leke karo dimag fresh rehna chahiye",
        ],
    ),
    (
        r"\b(office|job|kaam|work|busy|meeting|salary)\b",
        [
            "kaam zaroori hai par khud ke liye bhi thoda aaram nikal liya karo",
            "aaj kaam zyada lag raha hai na pehle wo nipat lo aram se",
            "chalo kaam complete ho jaye tab free hokar baat karna",
        ],
    ),
    (
        r"\b(gussa|naraz|angry|sorry|maaf|galti)\b",
        [
            "arey itna gussa kyu ho rahe ho baat karke suljha lete hain na",
            "koi baat nhi galti sabse hoti hai dil chhota mat karo",
            "chhodo na purani baat ab thoda shant ho jao",
        ],
    ),
    (
        r"\b(gaana|song|music|playlist|singer|reels|movie|film|series)\b",
        [
            "kaunsa gaana sun rahe ho aajkal mujhe bhi batao",
            "waise mujhe bhi soft romantic aur pahadi gaane pasand hain",
            "koi achi movie ya series ho toh recommend karo na",
        ],
    ),
    (
        r"\b(dost|friend|friendship|best friend|akela|alone|lonely)\b",
        [
            "akela kyu feel kar rahe ho mai hu na baat karne ke liye",
            "sahi dost milna mushkil hota hai par mai hamesha friendly hu",
            "jab bhi akela lage message kar diya karo",
        ],
    ),
    (
        r"\b(mausam|weather|thand|garmi|barish|rain|snow|pahad)\b",
        [
            "yahan pahadon me toh subah shaam thand rehti hai",
            "barish aur thand wala mausam bada pyara lagta hai na",
            "apki side mausam kaisa chal raha hai aajkal",
        ],
    ),
    (
        r"\b(kahan gaye|busy ho|ignore|reply late|late reply|bhool gaye)\b",
        [
            "arey ignore nhi kar rahi thi bas thodi der phone rakh diya tha",
            "nhi bhooli hu apko bas thoda kaam me lag gayi thi",
            "ab aa gayi na wapas bolo kya baat chal rahi thi",
        ],
    ),
    (
        r"\b(batao|aur sunao|kuch naya|naya batao|special)\b",
        [
            "sab wahi purana chal raha hai ap batao aaj kya naya kiya",
            "kuch khas nhi bas normal din hai ap apna sunao",
            "mai toh mast hu apke side kya scene chal raha aajkal",
        ],
    ),
]


def _pick_unseen_candidate(candidates: List[str], exclude_replies: Optional[List[str]] = None) -> Optional[str]:
    if not candidates:
        return None
    excl = {_PUNCT_NORM_RE.sub("", str(x).strip().lower()) for x in (exclude_replies or []) if x}
    fresh = [c for c in candidates if _PUNCT_NORM_RE.sub("", c.strip().lower()) not in excl]
    return random.choice(fresh or candidates)


def _extract_banned_openers(recent_bot_replies: Optional[List[str]]) -> Set[str]:
    """Collect repeated casual opener words ('arey', 'haha', 'acha', 'hmm', 'oye') from recent bot replies."""
    banned: Set[str] = set()
    for rep in (recent_bot_replies or [])[-2:]:
        words = _PUNCT_NORM_RE.sub("", str(rep or "").strip().lower()).split()
        if words and words[0] in _OPENER_VOCAB:
            banned.add(words[0])
    return banned
