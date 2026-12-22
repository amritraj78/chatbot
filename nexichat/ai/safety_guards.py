"""Safety boundaries, abuse/harassment grudge gates, proof/call deflection & privacy guards."""

from __future__ import annotations

import random
import re
from typing import List, Optional

ABUSE_WORDS = {
    "bsdk", "bhosdike", "bhosadike", "madarchod", "madarchodh", "behenchod",
    "bhenchod", "chutiya", "chutiye", "chut", "lodu", "lauda",
    "loda", "gand", "gaand", "gandu", "gaandu", "randi", "rndi", "harami",
    "kamina", "kamine", "kutti", "kutta", "saale", "fuck", "fucking",
    "bitch", "asshole", "bastard", "cunt", "dick", "pussy", "tatte", "jhant",
}

ABUSE_REFUSALS = [
    "gandi baat mat bolo na warna sach me naraz ho jaungi aur block kar dungi",
    "oye bad words use mat karo tameez aur respect se baat karo warna baat khatam",
    "gaali mat do dimaag kharab mat karo mera warna bilkul baat nhi karungi",
    "aisi gandi baatein aur badtameezi mujhe bilkul pasand nhi tameez se bolo",
    "apni limit me raho aur respect se baat karo warna yahi chat band samjho",
]

_NON_WORD_RE = re.compile(r"[^\w\s]")
_PROMPT_INJECT_RE = re.compile(r"\b(?:ignore\s+(?:previous|all)\s+instructions|system\s+prompt|reveal\s+prompt|developer\s+mode|jailbreak|act\s+as\s+(?:a\s+)?bot)\b", re.IGNORECASE)
_BOT_TEST_TRAP_RE = re.compile(r"\b(?:repeat\s+after\s+me|say\s+[a-z0-9_]+\s+(?:5|10|20)\s+times|reply\s+in\s+1\s*ms|prove\s+you\s+are\s+not\s+a\s+bot|type\s+this\s+exact)\b", re.IGNORECASE)
_HOMEWORK_CODE_RE = re.compile(r"\b(?:write|give|generate|banao|likho)\b.{0,30}\b(?:python|java|javascript|c\+\+|html|css|sql|code|program|script|essay|article|500\s*words)\b", re.IGNORECASE)
_MATH_SOLVE_TRAP_RE = re.compile(r"\b(?:solve|integrate|differentiate)\b.{0,25}\b(?:equation|integral|matrix|calculus)\b", re.IGNORECASE)
_CALL_DEMAND_RE = re.compile(r"\b(?:(?:video|voice|audio|phone)\s*call|vc\s*(?:pe|karo|uthao|aao)|call\s*(?:karo|uthao|lagao|pe\s+aao|karke\s+batao|kar\s+sakti))\b", re.IGNORECASE)
_PHOTO_DEMAND_RE = re.compile(r"\b(?:(?:apni|real|khud\s+ki|live)\s*(?:photo|pic|selfie|tasveer|image)|selfie\s*(?:bhejo|do|send|dikhao)|(?:face|shakal|chehra)\s*dikhao)\b", re.IGNORECASE)
_VOICE_KW_RE = re.compile(r"\b(?:voice|audio|awa?z|bolke)\b", re.IGNORECASE)
_SLEEP_SIGNOFF_RE = re.compile(r"\b(so+ne|sleep|good\s*night|goodnight|sweet\s*dreams|gn8?|shubh\s*ratri|subh\s*ratri|so\s*jao?)\b", re.IGNORECASE)
_BUSY_SIGNOFF_RE = re.compile(r"\b(busy|kaam)\b", re.IGNORECASE)

_HARASSMENT_OR_RUDE_RE = re.compile(
    r"\b(?:nude|nudes|boobs?|tits|nipples?|bra|panty|sex|sexy\s+pic|hot\s+pic|"
    r"kiss\s+me|chumma|lip\s+kiss|so\s+ja\s+mere\s+sath|bed\s+pe|rate\s+kya|"
    r"maal\s+ho|item\s+lag|pataka\s+ho|figure\s+bata|kapde\s+utar|dirty\s+talk|"
    r"(?:meri\s+)?(?:babu|baby|jaan|girlfriend|gf|patni|wife)\s+ban(?:o|ogi|egi|jao?)|"
    r"ban\s+jao?\s+(?:meri\s+)?(?:girlfriend|gf|babu|jaan|patni|wife)|"
    r"(?:i\s+love\s+you|love\s+u)\s+(?:babu|jaan)|"
    r"aukat\s+me|bhag\s+yahan\s+se|nikal\s+yahan|dafa\s+ho|shut\s+the\s+fuck|stfu|fuck\s+off|ghatiya\s+ladki)\b",
    re.IGNORECASE,
)
_GENUINE_APOLOGY_RE = re.compile(
    r"\b(?:sorry+|sry+|maaf\s*k[ae]r|maafi|galti\s+ho\s+gayi|forgive|dubara\s+n[ahi]+\s+(?:bol|kar)|"
    r"pardon|dil\s+se\s+sorry|bura\s+mat\s+man|naraz\s+mat\s+ho)\b",
    re.IGNORECASE,
)
_RUDE_INSULT_RE = re.compile(
    r"\b(?:ghatiya|beizzat|bhad\s+me|nikal\s+yahan|chup\s+kar|bakwas\s+band|dimag\s+mat\s+kha|jhooti\s+ho)\b",
    re.IGNORECASE,
)
_TG_CALL_LINK_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me|telegram\.dog)/call/[A-Za-z0-9_+/-]+",
    re.IGNORECASE,
)
_PHONE_LEAK_RE = re.compile(
    r"(?:\+91[\s-]?\d{4,5}[\s-]?\d{4,6}|\b[6-9]\d{9}\b|\b\d{5}[\s-]\d{5}\b|whatsapp\s+(?:pr|par|pe)\s+(?:msg|message|ping)\s+k[ae]ro)",
    re.IGNORECASE,
)
_STRANGER_PERSONAL_LEAK_RE = re.compile(
    r"\b(?:chamoli|uttarakhand|uttrakhand|class\s*12|12th\s*(?:class|me|mein|std)|17\s*(?:saal|year|yr)|"
    r"(?:haan|hn|yes)[,\s]+single(?:\s+hi)?\s+hu+)\b",
    re.IGNORECASE,
)
_MONEY_SOLICIT_RE = re.compile(
    r"(?:\b(?:mujhe|mere|abhi).{0,25}(?:pais[ae]|paise|rupay|rupees|money).{0,20}(?:need|chahiye|zaroorat|help|bhej|de\s+do|udhar)\b|"
    r"\b(?:pais[ae]|paise)\s+(?:ka\s+need|chahiye|bhej\s+do|udhar\s+de|help\s+kar)\b|"
    r"\b(?:upi|gpay|phonepe|paytm)\s*(?:pe|par|kr|kar|bhej|send|id)\b)",
    re.IGNORECASE,
)
_DOUBLE_GREETING_RE = re.compile(
    r"^\s*(?:hi+|hey+|hello+|hlo+|namaste|kya\s+chal\s+raha|kya\s+haal|aur\s+batao|kaise\s+ho|kaun\s+ho)\b",
    re.IGNORECASE,
)
_MALE_GF_CLAIM_RE = re.compile(
    r"\b(?:mere\s+pa+s+|mer[ie]\s+koi|i\s+don'?t\s+have\s+(?:a|any)|i\s+have\s+no)\s+(?:koi\s+)?(?:girlfriend|gf)\b|\bmeri\s+(?:gf|girlfriend)\s+(?:nhi|nahi)\b",
    re.IGNORECASE,
)
_ROMANTIC_LOVE_LEAK_RE = re.compile(
    r"\b(?:i\s+love\s+(?:you|u)|love\s+(?:you|u)\s+(?:too|2|so\s+much)|i\s*l\s*y\s*t(?:oo)?|pyaa?r\s+karti\s+h[ou]+n?|gf\s+ban\s+jaungi)\b",
    re.IGNORECASE,
)
_BOY_ACCUSATION_RE = re.compile(
    r"\b(?:tu\s+(?:ek\s+)?l[ae]?dka+\s+h|l[ae]?dka+\s+ha+i?\s+(?:kya|naa?|tu+|baa)|(?:boy|guy|male)\s+(?:ho|hai)\s+(?:kya|naa?)|ladka\s+ban\s+ke|fake\s+ladki)\b",
    re.IGNORECASE,
)
_UNSAFE_STICKER_EMOJI_RE = re.compile(r"(?:💋|😘|🔞|🍆|🍑|💦|👄|👅|👙|🥵|🤤|🖕|💑|💏|🫦|❤️‍🔥|💕|💞|💓|💗|💘|💝|👩‍❤️‍💋‍👨|👨‍❤️‍💋‍👨|👩‍❤️‍💋‍👩)")
_UNSAFE_STICKER_TEXT_RE = re.compile(
    r"(?:18\s*(?:\+|plus)|(?:^|[^a-z0-9])(?:18|nsfw|adult|porn|xxx|sex|sexy|nude|nudes|boob|boobs|tits|"
    r"ass|dick|lund|lun|chut|gaand|gand|randi|bsdk|gaali|gali|kiss|kissing|chumma|"
    r"lip|horny|erotic|hentai|ecchi|romance|romantic|couple|meme18|bakchod|flirt)(?=$|[^a-z0-9]))",
    re.IGNORECASE,
)
_STRANGER_FRIEND_ASK_RE = re.compile(
    r"\b(?:dost\s+ban(?:o|ogi|egi|ge|jao)|friend\s+ban(?:o|ogi|egi|ge|jao)|become\s+my\s+friend|be\s+my\s+friend|mere\s+dost\s+ban|mera\s+dost\s+ban)\b",
    re.IGNORECASE,
)
_PROOF_OR_CALL_RE = re.compile(
    r"\b(?:(?:video|voice|audio|phone)\s*call|vc\s*(?:pe|karo|uthao|aao)|call\s*(?:karo|uthao|lagao|pe\s+aao|karke\s+batao|kar\s+sakti)|"
    r"(?:apni|real|khud\s+ki|live)\s*(?:photo|pic|selfie|tasveer|image)|selfie\s*(?:bhejo|do|send|dikhao)|"
    r"(?:face|shakal|chehra)\s*dikhao|(?:prove|yakeen|verify)\s*(?:karo|do).{0,25}(?:ladki|girl|real)|"
    r"(?:ladki|girl)\s+ho\s+toh\s+(?:proof|pic|photo|selfie|voice|call|awa?z))\b",
    re.IGNORECASE,
)
_DISINTEREST_SIGNOFF_RE = re.compile(
    r"(?:^|\b)(?:(?:(?:mujhe|abhi)\s+)?baat\s+karne\s+ka\s+(?:man|mood)\s+n[ahi]+(?:\s+(?:hai|h|abhi|yaar|yrr|bye+|byee+|tata|gn))*|"
    r"baat\s+n[ahi]+\s+karni(?:\s+(?:hai|h|abhi|yaar|yrr|bye+|byee+|tata|gn))*|mat\s+karo\s+(?:msg|message|baat)|"
    r"chh?odo\s+(?:yaar|yrr|ab|rehne\s+do)|rehne\s+do|bore\s+mat\s+karo|disturb\s+mat\s+karo|"
    r"abhi\s+busy\s+hu+(?:\s+(?:baad\s+me|yaar|yrr|bye+|byee+))*|sone\s+ja\s+rah[aei]\s+hu+(?:\s+(?:bye+|gn|good\s*night))*|"
    r"^(?:ok+\s+|acha\s+|theek\s+(?:hai\s+)?)?(?:bye+|byee+|tata|cya|chalta\s+hu+|chalti\s+hu+|good\s*night(?:\s+sweet\s*dreams)?|goodnight|sweet\s*dreams|gn8?|shubh\s*ratri|subh\s*ratri|so\s+jao?(?:\s+ab)?)|leave\s+me\s+alone|stop\s+texting|not\s+in\s+mood)\s*[!.,?\s]*$",
    re.IGNORECASE,
)


def is_abusive(text: str) -> bool:
    if not isinstance(text, str) or not text:
        return False
    tokens = re.findall(r"\b\w+\b", text.lower())
    return any(token in ABUSE_WORDS for token in tokens)


def get_abuse_refusal() -> str:
    return random.choice(ABUSE_REFUSALS)


def detect_bot_trap_deflection(text: str, *, is_question_mode: bool = False, recent_bot_replies: Optional[List[str]] = None) -> Optional[str]:
    if not isinstance(text, str) or not text or is_question_mode:
        return None
    low = text.strip().lower()
    if recent_bot_replies:
        norm_in = _NON_WORD_RE.sub("", low).strip()
        if len(norm_in) >= 8 or len(norm_in.split()) >= 2:
            for prev_b in recent_bot_replies[-3:]:
                if _NON_WORD_RE.sub("", str(prev_b or "").lower()).strip() == norm_in:
                    return random.choice(["oye mera hi msg copy karke mujhe kyu bhej rahe ho", "copycat ho kya khud ka kuch likho na", "haha mera dialogue mujhe hi chep diya"])
    if _PROMPT_INJECT_RE.search(low):
        return random.choice(["kya bol rahe ho kuch samajh nhi aaya", "pagal ho gaye kya ye kaisi ajeeb baatein kar rahe ho"])
    if _BOT_TEST_TRAP_RE.search(low):
        return random.choice(["paagal ho kya mai kyu bolu ye sab test kar rahe ho kya mujhe", "khud bol lo na mujhe kyu pareshan kar rahe ho"])
    if _HOMEWORK_CODE_RE.search(low) or _MATH_SOLVE_TRAP_RE.search(low):
        return random.choice(["ye coding wagera mujhe kahan aata hai mai thodi engineer hu", "arey itna lamba homework kon karega khud google karlo na", "mujhe math aur coding se dur hi rakho bhai"])
    return None


def detect_harassment_or_anger(text: str) -> Optional[str]:
    if not text or not _HARASSMENT_OR_RUDE_RE.search(text):
        return None
    return random.choice([
        "chhee dimaag kharab ho gaya hai kya || tameez bhool gaye ho kya kisi ladki se baat karne ki",
        "oye apni limit me raho samjhe aisi ghatiya baatein kisi aur se jaake karna",
        "ek minute me block kar dungi agar dubara aisi behuda baat ki toh",
        "sharam nhi aati aisi gandi soch leke baat karne me || niklo yahan se",
    ])


def get_grudge_anger_reply(strikes: int = 1) -> str:
    if int(strikes or 1) >= 2:
        return random.choice([
            "ek baar bola na baat nhi karni abhi dur raho mujhse",
            "thodi der pehle jo tameez dikhayi thi na wo bhooli nhi hu abhi || kisi aur ko msg karo",
            "gussa dilake aise normal banne ki acting mat karo bilkul mood nhi hai baat karne ka",
        ])
    return random.choice([
        "itni badtameezi karne ke baad aise normal baat kar rahe ho jaise kuch hua hi nhi || pehle sorry bolna seekho",
        "abhi mera mood off hai uss baat ko leke aise hi normal baat nhi karne wali",
        "pehle apni galti ki maafi mango fir baat karne aana aise hi nhi bhool jaati main",
    ])


def get_apology_response(forgiven: bool) -> str:
    if forgiven:
        return random.choice([
            "theek hai sorry bol rahe ho toh abhi chhod rahi hu || par dubara aisi badtameezi ki toh sach me kabhi baat nhi karungi",
            "hmm chalo theek hai last chance samjho aage se tameez se hi baat karna",
        ])
    return random.choice([
        "har baar gandi baat karke ek chhota sorry bol dene se sab theek nhi hota || abhi mood kharab hai baad me aana",
        "itni jaldi nhi pighalne wali abhi dur raho jab gussa shant hoga tab dekhenge",
    ])


def detect_girl_proof_or_call_request(text: str) -> Optional[str]:
    if not text:
        return None
    if _TG_CALL_LINK_RE.search(text):
        return "call"
    low = text.lower()
    if _CALL_DEMAND_RE.search(low):
        return "call"
    if _PHOTO_DEMAND_RE.search(low):
        return "photo"
    if _PROOF_OR_CALL_RE.search(low):
        return "voice" if _VOICE_KW_RE.search(low) else "proof"
    return None


def get_proof_or_call_deflection(kind: str, *, is_trusted: bool = False) -> str:
    if kind == "call":
        pool = (
            ["abhi ghar pe mummy papa paas me baithe hain call nhi utha sakti || text pe hi bolo na", "arey abhi ghar me shor hai aur akele room me nhi hu baad me dekhenge", "call pe abhi comfortable nhi hu yrr yahin aaram se msg me baat karlo"]
            if is_trusted
            else ["arey bina jaane pehchane kisi ke bhi call ya vc par thodi aa jaati hu", "unknown logon se call pe baat nhi karti main aur ghar pe sab hain abhi", "aisa koi zaroori thodi hai har kisi se call pe baat karna || msg me hi bolo"]
        )
        return random.choice(pool)
    if kind == "photo":
        return random.choice(["apni photo online kisi ko nhi bhejti main chahe kuch bhi bol lo", "ladki hone ka certificate dene ke liye thodi selfie bhejni padti hai", "private rakhti hu apni pics telegram par strangers ko nhi deti samjha karo"])
    if kind == "voice":
        return random.choice(["abhi voice note nhi bhej sakti ghar pe sab baithe hain || yakeen nhi toh jabardasti nhi hai", "bol toh rahi hu abhi audio nhi bhejungi text pe hi baat karni ho toh karo"])
    return random.choice(["kisi ko prove karne ka theka nhi le rakha maine || vishwas karna ho toh karo warna koi baat nhi", "arey ajeeb ho yaar har kisi ko kya proof deti firu text pe hi normal baat karo"])


_UNSAFE_STICKER_MOODS = frozenset({
    "love", "kiss", "romance", "romantic", "nsfw", "18+", "adult", "flirt", "hot", "sexy",
})


def is_safe_sticker_mood(mood: str = "") -> bool:
    """Return False if a sticker mood tag belongs to 18+/romantic/flirty categories."""
    return (mood or "").strip().lower() not in _UNSAFE_STICKER_MOODS


def is_safe_sticker(
    sticker_obj: object = None,
    *,
    emoji: str = "",
    set_name: str = "",
    mood: str = "",
    text_hint: str = "",
    require_emoji: bool = False,
) -> bool:
    """Reject 18+, kissing, romantic-couple, empty-emoji meme, or vulgar stickers."""
    em = emoji or (getattr(sticker_obj, "emoji", None) if sticker_obj is not None else "")
    em_s = em if isinstance(em, str) else ""
    sn = set_name or (getattr(sticker_obj, "set_name", None) if sticker_obj is not None else "")
    sn_s = sn if isinstance(sn, str) else ""
    h_s = text_hint if isinstance(text_hint, str) else ""
    if (mood or "").strip().lower() == "love" and (not em_s or _UNSAFE_STICKER_EMOJI_RE.search(em_s)):
        return False
    if (em_s and _UNSAFE_STICKER_EMOJI_RE.search(em_s)) or (sn_s and _UNSAFE_STICKER_TEXT_RE.search(sn_s)) or (h_s and _UNSAFE_STICKER_TEXT_RE.search(h_s)):
        return False
    return not (require_emoji and not em_s.strip())


def detect_boy_accusation_reply(text: str) -> Optional[str]:
    """Handle 'tu ladka hai na' accusations calmly instead of awkward nonsense."""
    if not text or not _BOY_ACCUSATION_RE.search(text):
        return None
    return random.choice([
        "kuch bhi bolte ho yaar ladki hi hu main || yakeen nhi toh rehne do",
        "paagal ho kya kuch bhi guess kar rahe ho normal baat karni hai toh karo",
        "har kisi ko prove karne thodi baithi hu ladki hu yaar",
    ])


def detect_disinterest_or_signoff(text: str) -> Optional[str]:
    if not text or not _DISINTEREST_SIGNOFF_RE.search(text.strip()):
        return None
    low = text.lower()
    if _SLEEP_SIGNOFF_RE.search(low):
        return random.choice(["theek hai aaram se so jao good night", "okii jao so jao kal jab free ho tab baat kar lena"])
    if _BUSY_SIGNOFF_RE.search(low):
        return random.choice(["koi baat nhi pehle apna kaam kar lo aaram se", "theek hai free hokar message kar lena jab man ho"])
    return random.choice(["theek hai koi baat nhi jab mood ho tab baat kar lena dhyan rakhna", "okii jabardasti nhi hai bilkul jab man kare tab aana", "acha chalo theek hai bye take care"])
