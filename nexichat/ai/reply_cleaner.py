"""Girl reply sanitizer, punctuation/length balancer & casual human texting quirks."""

from __future__ import annotations

import random
import re
from typing import Optional, Set

from nexichat.ai.knowledge_bank import GIRL_FALLBACK_REPLIES
from nexichat.ai.reply_cleaner_rules import (
    _AI_CLAIM_RE, _AI_EMDASH_RE, _ALLOWED_ONE_WORD, _CASUAL_COMMA_RE, _CASUAL_DOT_RE,
    _CASUAL_EXCL_RE, _CASUAL_TEXT_QUIRKS, _CASUAL_TUM_REQ_RE, _COLLEGE_BACKSTORY_RE,
    _COMMA_SPLIT_RE, _DANGLING_WORDS, _DEV_CHAR_RE, _EXPLICIT_DISCLAIMER_RE,
    _FAKE_PROMISE_RE, _GREETING_COMMA_RE, _HELP_DESK_RE, _KAHIYE_RE, _KEEP_CAP_AFTER_COMMA,
    _LAT_CHAR_RE, _MID_SENT_DOT_CAP_RE, _MID_SENT_DOT_RE, _MID_SENT_EXCL_CAP_RE,
    _MID_SENT_EXCL_RE, _MULTI_EXCL_RE, _MULTI_SPACE_RE, _NATURAL_END_WORDS, _NIGHT_CTX_RE,
    _NIGHT_ENGLISH_BLEED_RE, _OPENER_STRIP_RE, _PRIYA_CLAIM_RE, _PROMPT_LEAK_RES,
    _ROMANTIC_HEART_EMOJI_RE, _SENT_SPLIT_RE, _SINGLE_LINE_PHRASE_RULES, _SKIP_QUIRK_RE,
    _STRIP_PUNCT_WORD_RE, _THINK_RE, _THOUGHT_RE, _TRAIL_PIPE_RE, _TU_BATA_RE,
    _TU_SUNAO_RE, _TUM_TO_AP_RULES, _TUM_VERB_AGREEMENT_RULES,
)
from nexichat.ai.safety_guards import (
    _DOUBLE_GREETING_RE, _MALE_GF_CLAIM_RE, _MONEY_SOLICIT_RE, _PHONE_LEAK_RE,
    _ROMANTIC_LOVE_LEAK_RE, _STRANGER_PERSONAL_LEAK_RE, is_canonical_crisis_reply,
)
from nexichat.ai.text_sanitizer import (
    EMOJI_PATTERN, _fix_glued_and_duplicate_phrases, _sanitize_gender_and_script_slips,
    _truncate_preserving_paragraphs, is_meta_silence_reply, moderate_emojis,
)

__all__ = [
    "clean_modern_girl_reply",
    "apply_human_texting_quirks",
    "detect_casual_tum_request",
    "_COLLEGE_BACKSTORY_RE",
    "_MID_SENT_DOT_RE",
    "_MID_SENT_EXCL_RE",
]


def detect_casual_tum_request(user_text: str) -> bool:
    return bool(user_text and _CASUAL_TUM_REQ_RE.search(str(user_text)))


def _lower_after_comma(match: re.Match[str]) -> str:
    word = match.group(1)
    if word in _KEEP_CAP_AFTER_COMMA or (word.isupper() and len(word) >= 2):
        return f", {word}"
    if word[0].isupper() and (len(word) == 1 or word[1:].islower()):
        return f", {word[0].lower()}{word[1:]}"
    return f", {word}"


def _is_valid_short(s: str) -> bool:
    w = s.strip().split()
    return len(w) >= 2 or (len(w) == 1 and w[0].lower() in _ALLOWED_ONE_WORD)


def _strip_casual_punct(chunk: str) -> str:
    c = _AI_EMDASH_RE.sub(", ", chunk)
    c = _MID_SENT_DOT_CAP_RE.sub(_lower_after_comma, c)
    c = _MID_SENT_EXCL_CAP_RE.sub(_lower_after_comma, c)
    c = _CASUAL_COMMA_RE.sub("", _CASUAL_DOT_RE.sub("", _CASUAL_EXCL_RE.sub("", c).strip()).strip()).strip()
    return _MULTI_SPACE_RE.sub(" ", c).strip()


def clean_modern_girl_reply(
    text: str,
    max_words: int = 15,
    single_line: bool = True,
    apply_emoji_moderation: bool = True,
    return_none_on_invalid: bool = False,
    allow_casual_tum: bool = False,
    banned_openers: Optional[Set[str]] = None,
    allow_silence: bool = False,
    prefer_roman_hinglish: bool = False,
    block_phone_leaks: bool = True,
    block_stranger_leaks: bool = False,
    is_crisis_reply: bool = False,
) -> Optional[str]:
    """Sanitize AI output to guarantee sweet modern Indian girl tone, no Priya, no bot disclaimers."""
    if not text:
        return "" if allow_silence else (None if return_none_on_invalid else "Hii! Aur sunao kya chal raha hai apka?")
    t = _THOUGHT_RE.sub("", _THINK_RE.sub("", str(text))).strip()
    # U3-3 / T3-1: Exempt ONLY exact canonical crisis replies or explicit caller flag (never untrusted model output)
    if is_crisis_reply or is_canonical_crisis_reply(t):
        return t
    if is_meta_silence_reply(t):
        return "" if allow_silence else (None if return_none_on_invalid else "")
    t = _sanitize_gender_and_script_slips(_fix_glued_and_duplicate_phrases(t), prefer_roman_hinglish=prefer_roman_hinglish)
    if prefer_roman_hinglish and _DEV_CHAR_RE.search(t) and len(_DEV_CHAR_RE.findall(t)) > len(_LAT_CHAR_RE.findall(t)):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)
    if any(p.search(t) for p in _PROMPT_LEAK_RES):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)
    if _AI_CLAIM_RE.search(t):
        return "mera naam Anshika hai real ladki hu mai"
    if _PRIYA_CLAIM_RE.search(t):
        t = _PRIYA_CLAIM_RE.sub("Mera naam Anshika", t)
    if "maine is baare me search kiya" in t.lower() or "maine is baare me pata lagaya" in t.lower():
        return None if return_none_on_invalid else "mujhe itna nhi pata ap hi btao"
    if _HELP_DESK_RE.search(t):
        return "bas badhiya ap batao kya chal raha"
    if _EXPLICIT_DISCLAIMER_RE.search(t):
        return random.choice(["chhee yaar aisi baatein mat karo", "weird baatein kyu kar rahe ho", "ye sab mat bolo ajeeb lagta hai"])
    if _MONEY_SOLICIT_RE.search(t):
        return None if return_none_on_invalid else "aur sunao aaj din kaisa gaya"
    if _MALE_GF_CLAIM_RE.search(t):
        return "main khud ek ladki hu aisi ajeeb baatein mat karo"
    if _ROMANTIC_LOVE_LEAK_RE.search(t):
        return "oye mazak me bhi aisi filmy lines mat bolo || normal dost ki tarah baat karo"
    if block_phone_leaks and _PHONE_LEAK_RE.search(t):
        return random.choice(["main apna phone number ya whatsapp online kisi ko nhi deti samjha karo", "number share nhi karti main telegram pe hi normal baat karo"])
    if _FAKE_PROMISE_RE.search(t):
        return random.choice(["nahi yaar photo, video call, trip ya milne ka plan nahi kar sakti, yahin text pe normal baat kar lete hain", "arey main online kisi se video call, photo, trip ya meetup ka promise nahi karti, yahin chat pe hi theek hai"])
    if _COLLEGE_BACKSTORY_RE.search(t):
        t = _COLLEGE_BACKSTORY_RE.sub("bas apni padhai aur ghar ke kaam chal rahe hain", t)
    if _NIGHT_ENGLISH_BLEED_RE.search(t) and _NIGHT_CTX_RE.search(t):
        t = _NIGHT_ENGLISH_BLEED_RE.sub("", t).strip()
    if block_stranger_leaks and _STRANGER_PERSONAL_LEAK_RE.search(t):
        if "anshika" in t.lower():
            return "mera naam Anshika hai abhi bas yahin baat karte hain personal details baad me"
        return random.choice(["abhi toh nayi jaan pehchan hai itni jaldi personal details nhi batati || pehle ap apne baare me batao", "pehle ache se jaan pehchan ho jaye fir apne baare me bataungi na"])

    if not allow_casual_tum:
        for pat, rep in _TUM_TO_AP_RULES:
            t = pat.sub(lambda m, r=rep: r.capitalize() if m.group(0)[0].isupper() else r, t)
        t = _TU_SUNAO_RE.sub("ap sunao", _TU_BATA_RE.sub("ap batao na", t))
    else:
        t = _TU_SUNAO_RE.sub("tum sunao", _TU_BATA_RE.sub("tum batao na", t))
        for pat, rep in _TUM_VERB_AGREEMENT_RULES:
            t = pat.sub(lambda m, r=rep: r.capitalize() if m.group(0)[0].isupper() else r, t)

    t = _KAHIYE_RE.sub("bolo ", _GREETING_COMMA_RE.sub(r"\1 ", t))
    if single_line:
        for pat, rep_str in _SINGLE_LINE_PHRASE_RULES:
            t = pat.sub(rep_str, t)
        lines = [line.strip() for line in t.split("\n") if line.strip()]
        if lines:
            t = lines[0]

    words = [w for w in t.replace("||", " ").split() if w]
    if max_words <= 25 and not _is_valid_short(" ".join(words)):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    if len(words) > max_words:
        if single_line:
            sentences = [s.strip() for s in _SENT_SPLIT_RE.split(t.replace("||", " | ")) if s.strip()]
            built, w_total = [], 0
            for sent in sentences:
                sw = len(sent.split())
                if (w_total == 0 and sw <= max_words) or (built and (w_total + sw) <= max_words):
                    built.append(sent)
                    w_total += sw
                else:
                    break
            if built:
                t = _TRAIL_PIPE_RE.sub("", " ".join(built).replace(" | ", " || ")).strip()
            else:
                clauses = [c.strip() for c in _COMMA_SPLIT_RE.split(t.replace("||", " ")) if c.strip()]
                if clauses and 2 <= len(clauses[0].split()) <= max_words:
                    c_acc, c_cnt = [clauses[0]], len(clauses[0].split())
                    for cl in clauses[1:]:
                        if c_cnt + len(cl.split()) <= max_words:
                            c_acc.append(cl)
                            c_cnt += len(cl.split())
                        else:
                            break
                    t = ", ".join(c_acc)
                else:
                    trimmed = list(words[:max_words])
                    best_cut = len(trimmed)
                    for idx_w in range(len(trimmed) - 1, 2, -1):
                        tok_c = trimmed[idx_w].lower().strip(".,!?")
                        prev_c = trimmed[idx_w - 1].lower().strip(".,!?")
                        if tok_c in _NATURAL_END_WORDS and prev_c not in _DANGLING_WORDS and tok_c not in _DANGLING_WORDS:
                            best_cut = idx_w + 1
                            break
                    trimmed = trimmed[:best_cut]
                    while len(trimmed) > 2 and trimmed[-1].lower().strip(".,!?") in _DANGLING_WORDS:
                        trimmed.pop()
                    if (
                        trimmed
                        and trimmed[-1].lower().strip(".,!?") in ("rahi", "raha", "rahe")
                        and len(trimmed) < len(words)
                        and words[len(trimmed)].lower().strip(".,!?") in ("hu", "hoon", "hai", "hain", "ho", "thi", "tha", "the")
                    ):
                        trimmed.append(words[len(trimmed)])
                    t = " ".join(trimmed)
        else:
            t = _truncate_preserving_paragraphs(t, max_words)

    if single_line:
        if "||" in t:
            parts = [p for p in (_strip_casual_punct(p) for p in t.split("||")) if p]
            if len(parts) >= 2 and _DOUBLE_GREETING_RE.search(parts[0]) and _DOUBLE_GREETING_RE.search(parts[1]):
                parts = [parts[0]]
            t = " || ".join(parts[:2])
        else:
            t = _strip_casual_punct(t)
    else:
        t = _MULTI_EXCL_RE.sub("!", t)

    if not t.strip() or (single_line and not _is_valid_short(" ".join(t.replace("||", " ").split()))):
        return None if return_none_on_invalid else random.choice(GIRL_FALLBACK_REPLIES)

    cleaned = t.strip()
    if single_line and banned_openers:
        m_op = _OPENER_STRIP_RE.match(cleaned)
        if m_op and m_op.group(1).lower() in banned_openers and len(m_op.group(2).split()) >= 2:
            cleaned = m_op.group(2).strip()
    cleaned = _MULTI_SPACE_RE.sub(" ", _ROMANTIC_HEART_EMOJI_RE.sub("", cleaned)).strip()
    if apply_emoji_moderation:
        if "||" in cleaned:
            p1, p2 = [p.strip() for p in cleaned.split("||", 1)]
            p1 = EMOJI_PATTERN.sub("", p1).strip() or p1
            return f"{p1} || {moderate_emojis(p2)}".strip()
        return moderate_emojis(cleaned)
    return cleaned


def apply_human_texting_quirks(text: str, *, is_question_mode: bool = False, mood_hint: str = "", force_quirk: bool = False) -> str:
    """Add subtle believable Hinglish texting quirks & occasional mood-matched emoji."""
    if not text or is_question_mode or _SKIP_QUIRK_RE.search(text):
        return text
    words = text.split()
    if len(words) >= 2 and (force_quirk or random.random() < 0.11):
        cands = []
        for idx, tok in enumerate(words):
            clean_tok = _STRIP_PUNCT_WORD_RE.sub("", tok.lower())
            for src_w, rep_w in _CASUAL_TEXT_QUIRKS:
                if clean_tok == src_w and tok == tok.lower():
                    cands.append((idx, tok.replace(src_w, rep_w, 1)))
        if cands:
            pick_i, new_tok = random.choice(cands)
            words[pick_i] = new_tok
            text = " ".join(words)
    if not EMOJI_PATTERN.search(text) and mood_hint in ("sad", "happy", "angry", "shy") and (force_quirk or random.random() < 0.22):
        mood_emojis = {"sad": ["🥺", "🫂"], "happy": ["🥳", "🥹", "✨"], "angry": ["😤", "🙄"], "shy": ["😊", "🌸"]}
        text = f"{text} {random.choice(mood_emojis[mood_hint])}"
    return text
