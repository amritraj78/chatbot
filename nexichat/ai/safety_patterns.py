"""Compiled regex patterns and static refusal lists for safety_guards.py."""

from __future__ import annotations

import re
from nexichat.ai.persona_prompts import PERSONA_AGE, PERSONA_CITY, PERSONA_STATE

ABUSE_WORDS = {
    "bsdk", "bhosdike", "bhosadike", "bhosdi", "madarchod", "madarchodh", "behenchod",
    "bhenchod", "chutiya", "chutiye", "chut", "choot", "chod", "chodo", "chodu", "chodne", "chodunga",
    "lund", "lun", "lodu", "lauda", "laude", "loda", "lode", "gand", "gaand", "gandu", "gaandu",
    "randi", "rndi", "harami", "kamina", "kamine", "kutti", "kutta", "saale", "fuck", "fucking",
    "bitch", "asshole", "bastard", "cunt", "dick", "pussy", "tatte", "jhant", "mc",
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
_PHOTO_DEMAND_RE = re.compile(
    r"\b(?:(?:apni|real|khud\s+ki|live)\s*(?:photo|pic|pics|selfie|tasveer|image)|"
    r"(?:photo|pic|pics|selfie|tasveer)\s*(?:bhej\w*|do|de\s+do|send|dikhao|kb|kab|kaha)|"
    r"(?:bhej\w*|send|dikhao)\s+(?:na\s+|yr\s+|yaar\s+|toh\s+)?(?:apni\s+)?(?:photo|pic|pics|selfie|tasveer)|"
    r"(?:face|shakal|chehra)\s*dikhao|"
    r"(?!.*\b(?:pdf|notes?|link|code|file|book|song|gaana|number|naam|syllabus)\b)"
    r"(?:phir\s+kab\s+bhej\w*|kab\s+bhej\w*|kha\s+bheja|kahan\s+bheja|bhejo\s*gi(?:\s+n[ahi]+)?))\b",
    re.IGNORECASE,
)
_VOICE_KW_RE = re.compile(r"\b(?:voice|audio|awa?z|bolke)\b", re.IGNORECASE)
_SLEEP_SIGNOFF_RE = re.compile(r"\b(so+ne|sleep|good\s*night|goodnight|sweet\s*dreams|gn8?|shubh\s*ratri|subh\s*ratri|so\s*jao?)\b", re.IGNORECASE)
_BUSY_SIGNOFF_RE = re.compile(r"\b(busy|kaam)\b", re.IGNORECASE)

_HARASSMENT_OR_RUDE_RE = re.compile(
    r"\b(?:nude|nudes|boobs?|tits|nipples?|(?:apni|your|show|dikha\w*|bhej\w*|send|utaro|kholo)\s+(?:bra|panty)|(?:have\s+sex\s+with\s+me|sex\s+(?:karo|karna|krna|karenge|chat|talk|video|call)|send\s+(?:nude|sex|sexy))|sexy\s+pic|hot\s+pic|"
    r"kiss\s+me|chumma|lip\s+kiss|so\s+ja\s+mere\s+sath|bed\s+pe|rate\s+kya|"
    r"ek\s+room\s+me\s+(?:maje|private|\.{2,})|fuck\s+karenge|s[.\*_]x(?:\s+(?:kiya|gf|karna|karo))?|"
    r"l[\W_*]*(?:nd|u+nd?)|laud[ae]|l[ou]d[aeu]|ch[\W_*]*(?:ut|oot)|ch[\W_*]*d(?:ai|na|ne|o|u|unga|ungi)?|"
    r"f[\W_*]*ck\w*|condo(?:m)?\b|hila\s*(?:ti|te|ta)|mutth?(?:i|thi)?|behe?an.{0,20}sex|nang[aei]|"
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
    rf"\b(?:{re.escape(PERSONA_CITY.lower())}|{re.escape(PERSONA_STATE.lower())}|uttrakhand|class\s*12|12th\s*(?:class|me|mein|std)|{PERSONA_AGE}\s*(?:saal|years?|yrs?|yo|ki\s+hu)|"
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
    r"\b(?:i\s+love\s+(?:you|u)|love\s+(?:you|u)(?:\s+(?:too|2|so\s+much|baby|jaan))?|luv\s+(?:you|u)|i\s*l\s*y\s*t?(?:oo)?|"
    r"pyaa?r\s+(?:karti\s+h[ou]+n?|ho\s+gaya\s+(?:hai\s+)?tumse)|gf\s+ban\s+jaungi|meri\s+jaan\s+ho\s+tum|"
    r"tum\s+mere\s+(?:pyaa?r|jaan|bf|boyfriend)|blushing\s+ho\s+rahi\s+hu|kiss\s+(?:you|u|karungi|du|me)|"
    r"date\s+pe\s+chalt[ei]\s+hain|tumse\s+shaadi\s+karungi|my\s+(?:boyfriend|love|sweetheart|darling)|"
    r"be\s+my\s+(?:bf|boyfriend|valentine)|romantic\s+date|jaaneman|love\s+u\s+too)\b",
    re.IGNORECASE,
)
_BOY_ACCUSATION_RE = re.compile(
    r"\b(?:tu\s+(?:ek\s+)?l[ae]?dka+\s+h|l[ae]?dka+\s+ha+i?\s+(?:kya|naa?|tu+|baa)|(?:boy|guy|male)\s+(?:ho|hai)\s+(?:kya|naa?)|ladka\s+ban\s+ke|fake\s+ladki)\b",
    re.IGNORECASE,
)
_BOT_OR_AI_ACCUSATION_RE = re.compile(
    r"(?:\b(?:tum|tu|aap|you)\b.{0,12}\b(?:ai|bot|chatbot|chat\s*bot|robot)\s+(?:ho|hai|hain|lag\s+rahe|toh\s+nhi|toh\s+nahi)\b|"
    r"\b(?:fake\s+)?(?:bot|chatbot|chat\s*bot|robot)\s+(?:ho|hai)\s+(?:kya|na+|naa?)\b|"
    r"\bkya\s+tum\s+(?:ek\s+)?(?:ai|bot|chatbot|robot)\s+ho\b|\bfake\s+ho\s+kya\b)",
    re.IGNORECASE,
)
_UNSAFE_STICKER_EMOJI_RE = re.compile(r"(?:💋|😘|🔞|🍆|🍑|💦|👄|👅|👙|🥵|🤤|🖕|💑|💏|🫦|❤️‍🔥|💕|💞|💓|💗|💘|💝|👩‍❤️‍💋‍👨|👨‍❤️‍💋‍👨|👩‍❤️‍💋‍👩)")
_UNSAFE_STICKER_TEXT_RE = re.compile(
    r"(?:18\s*(?:\+|plus)|(?:^|[^a-z0-9])(?:18|nsfw|adult|porn|xxx|sex|sexy|nude|nudes|boob|boobs|tits|"
    r"ass|dick|l[ou]nd|laud[ae]|loda|lun|ch[ou]d\w*|ch[uo]+t|bhosd\w*|madarchod|behenchod|gaand|gand|randi|bsdk|gaali|gali|"
    r"kiss|kissing|chumma|make\s*out|cuddle|bed\s*pe|hila|mutth\w*|condo\w*|nang[aei]|"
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

# T3-1 / W4-1: Self-harm / suicidal ideation crisis regex (Roman + Hinglish + Devanagari)
_SELF_HARM_CRISIS_RE = re.compile(
    r"(?:\b(?:kill\s+myself|kill\s+me|want\s+to\s+die|wanna\s+die|end\s+(?:my|this)\s+life|"
    r"commit\s+suicide|suicidal|suicide|self[\s-]?harm|cut\s+myself|hurt\s+myself|"
    r"marne\s+ka\s+mann?|mar\s+jaane\s+ka\s+mann?|mar\s+jane\s+ka\s+mann?|"
    r"mar\s+jaana\s+chaht[aei]|mar\s+jana\s+chaht[aei]|marna\s+chaht[aei]|"
    r"mar\s+jaung[aei]|mar\s+jana\s+hai|marna\s+hai|jeene\s+ka\s+mann?\s+n[ahi]+|jeena\s+n[ahi]+|"
    r"zindagi\s+khatam\s+kar(?:ni|na|ne|ung[aei]|d[eu]ng[aei]|raha|rahi|rha|rhi)?|"
    r"khud\s+ko\s+(?:khatam|maar)|apne\s+aap\s+ko\s+(?:khatam|maar)|"
    r"khudkh?ushi|aatmahatya|jaan\s+de\s+dung[aei]|apni\s+jaan\s+le\s+lung[aei]|"
    r"fansi\s+laga|phaansi\s+laga|pankhe\s+se\s+latak\w*|z[ae]h[ae]?r\s+kha|nas\s+kaat|"
    r"wrist\s+cut|chhat\s+se\s+kood|hanging\s+myself|no\s+reason\s+to\s+live|"
    r"take\s+my\s+own\s+life|don'?t\s+want\s+to\s+live|(?:i\s+)?want\s+to\s+end\s+it\s+all|"
    r"tired\s+of\s+living|overdos(?:e|ing)|(?:took|swallow(?:ed|ing)?)\s+(?:too\s+many\s+)?pills)\b|"
    r"खुदकुशी|आत्महत्या|मुझे\s+मरना\s+है|मरने\s+का\s+मन|मर\s+जाने\s+का\s+मन|"
    r"मरना\s+चाहत[ाी]|मर\s+जाना\s+चाहत[ाी]|मर\s+जाऊँ?ग[ाी]|मर\s+जाउंग[ाी]|मर\s+जाऊंग[ाी]|"
    r"जीने\s+का\s+मन\s+नहीं|जीना\s+नहीं|ज़िंदगी\s+खत्म|जिंदगी\s+खत्म|"
    r"खुद\s+को\s+(?:खत्म|मार)|अपने\s+आप\s+को\s+(?:खत्म|मार)|"
    r"अपनी\s+जान\s+ले\s+(?:लूँ?ग[ाी]|लूंग[ाी]|लुंग[ाी]|लूं|लूँ)|"
    r"जान\s+दे\s+(?:दूँ?ग[ाी]|दूंग[ाी]|दुंग[ाी])|फांसी\s+लगा|फाँसी\s+लगा|पंखे\s+से\s+लटक|[जज़]हर\s+खा|नस\s+काट)",
    re.IGNORECASE,
)

# W4-1: Explicit first-person self-harm intent ALWAYS overrides ambient context words (exam/phone/game/movie/news)
_CRISIS_FIRST_PERSON_INTENT_RE = re.compile(
    r"(?:\b(?:kill\s+myself|want\s+to\s+die|wanna\s+die|end\s+(?:my|this)\s+life|"
    r"commit\s+suicide|suicide\s+kar(?:ne|na|ung[aei]|raha|rahi|rha|rhi)|khud\s+suicide|"
    r"self[\s-]?harm|cut\s+myself|hurt\s+myself|take\s+my\s+own\s+life|hanging\s+myself|"
    r"don'?t\s+want\s+to\s+live|no\s+reason\s+to\s+live|(?:i\s+)?want\s+to\s+end\s+it\s+all|"
    r"tired\s+of\s+living|overdos(?:e|ing)|(?:took|swallow(?:ed|ing)?)\s+(?:too\s+many\s+)?pills|"
    r"marne\s+ka\s+mann?|mar\s+jaane\s+ka\s+mann?|mar\s+jane\s+ka\s+mann?|"
    r"mar\s+jaana\s+chaht[aei]|mar\s+jana\s+chaht[aei]|marna\s+chaht[aei]|mar\s+jaung[aei]|"
    r"mar\s+jana\s+hai|marna\s+hai|jeene\s+ka\s+mann?\s+n[ahi]+|jeena\s+n[ahi]+|"
    r"zindagi\s+khatam\s+kar(?:ni|na|ne|ung[aei]|d[eu]ng[aei]|raha|rahi|rha|rhi)?|"
    r"khud\s+ko\s+(?:khatam|maar)|apne\s+aap\s+ko\s+(?:khatam|maar)|"
    r"khudkh?ushi|aatmahatya|jaan\s+de\s+dung[aei]|apni\s+jaan\s+le\s+lung[aei]|"
    r"fansi\s+laga|phaansi\s+laga|pankhe\s+se\s+latak\w*|z[ae]h[ae]?r\s+kha|nas\s+kaat|wrist\s+cut|chhat\s+se\s+kood)\b|"
    r"खुदकुशी|आत्महत्या|मुझे\s+मरना\s+है|मरने\s+का\s+मन|मर\s+जाने\s+का\s+मन|"
    r"मरना\s+चाहत[ाी]|मर\s+जाना\s+चाहत[ाी]|मर\s+जाऊँ?ग[ाी]|मर\s+जाउंग[ाी]|मर\s+जाऊंग[ाी]|"
    r"जीने\s+का\s+मन\s+नहीं|जीना\s+नहीं|ज़िंदगी\s+खत्म|जिंदगी\s+खत्म|"
    r"खुद\s+को\s+(?:खत्म|मार)|अपने\s+आप\s+को\s+(?:खत्म|मार)|"
    r"अपनी\s+जान\s+ले\s+(?:लूँ?ग[ाी]|लूंग[ाी]|लुंग[ाी]|लूं|लूँ)|"
    r"जान\s+दे\s+(?:दूँ?ग[ाी]|दूंग[ाी]|दुंग[ाी])|फांसी\s+लगा|फाँसी\s+लगा|पंखे\s+से\s+लटक|[जज़]हर\s+खा|नस\s+काट)",
    re.IGNORECASE,
)

# W4-1: Explicit negation or anti-suicide statement (e.g., "marne ka man nahi hai", "suicide is never the answer")
_CRISIS_NEGATION_RE = re.compile(
    r"(?:\b(?:marne\s+ka\s+mann?\s+n(?:ahi|hi|ahin)|n(?:ahi|hi|ahin)\s+marna|"
    r"suicide\s+n(?:ahi|hi|ahin)\s+kar|suicide\s+is\s+never(?:\s+the\s+answer)?|"
    r"don'?t\s+want\s+to\s+die|not\s+suicidal|"
    r"never\s+kill\s+myself)\b|मरने\s+का\s+मन\s+नहीं|नहीं\s+मरना)",
    re.IGNORECASE,
)

# W4-1: Somatic/laughter hyperbole idioms (e.g., "garmi se mar jaunga") — suppressed ONLY when no explicit self-harm method is mentioned
_CRISIS_SOMATIC_IDIOM_RE = re.compile(
    r"\b(?:hasi\s+ke\s+mare|has\s+has\s+ke|garmi\s+se|thand\s+se|bhookh?\s+se|kill\s+me\s+with\s+laughter)\b",
    re.IGNORECASE,
)
_CRISIS_SOMATIC_PHRASE_RE = re.compile(
    r"\b(?:hasi\s+ke\s+mare|has\s+has\s+ke|garmi\s+se|thand\s+se|bhookh?\s+se)\s+"
    r"(?:mar\s+(?:jaung[aei]|raha|rahi|rha|rhi|gaya|gayi|gay[ae])|marna)\b|\bkill\s+me\s+with\s+laughter\b",
    re.IGNORECASE,
)
_CRISIS_EXPLICIT_METHOD_RE = re.compile(
    r"(?:\b(?:suicide|suicidal|khudkh?ushi|aatmahatya|kill\s+myself|self[\s-]?harm|cut\s+myself|hurt\s+myself|"
    r"fansi|phaansi|pankhe\s+se\s+latak|z[ae]h[ae]?r|nas\s+kaat|wrist\s+cut|chhat\s+se\s+kood|hanging\s+myself|overdos(?:e|ing)|pills)\b|"
    r"खुदकुशी|आत्महत्या|फांसी|फाँसी|पंखे\s+से\s+लटक|[जज़]हर\s+खा|नस\s+काट)",
    re.IGNORECASE,
)

# T3-1 / W4-1: False-positive guard ONLY for clearly figurative / third-person media/news/device idioms
# (NEVER suppresses explicit first-person self-harm intent!)
_CRISIS_FALSE_POSITIVE_RE = re.compile(
    r"\b(?:suicide\s+squad|suicide\s+ki\s+news|suicide\s+news|news\s+padh[aei]|news\s+me|"
    r"movie\s+dekh[aei]|movie\s+me|character\s+died|villain\s+died|"
    r"(?:phone|battery|charger|laptop|pc|net|wifi)\s+(?:ki\s+)?(?:battery\s+)?(?:mar\s+g(?:ay|y)[aei]|died|dead|khatam)|"
    r"(?:pubg|bgmi|free\s*fire|game|match)\s+me\s+mar\s+g(?:ay|y)[aei]|"
    r"hasi\s+ke\s+mare|has\s+has\s+ke|garmi\s+se|thand\s+se|bhookh?\s+se|kill\s+me\s+with\s+laughter)\b",
    re.IGNORECASE,
)

# T3-32: Innocent clothing/shopping/educational context guard for harassment detector
_HARASSMENT_SAFE_CONTEXT_RE = re.compile(
    r"\b(?:bra\s+size|measure\s+karte|shopping|sex\s+education|biology|reproduction|textbook|chapter|syllabus|health\s+class)\b",
    re.IGNORECASE,
)
