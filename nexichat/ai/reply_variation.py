"""Anti-Repetition & Natural Opener Variation Helper (Part 10)."""

from __future__ import annotations

import random
import re
from typing import Iterable, List, Sequence

_LEADING_OPENER_RE = re.compile(r"^(?:arey|acha|achha|haha|hmm|haan|oye)[,!\s]+", re.IGNORECASE)


def pick_varied_reply(
    candidates: Sequence[str],
    *,
    recent_replies: Iterable[str] = (),
) -> str:
    """Select a candidate whose normalized body and opening word differ from recent replies."""
    pool = [str(c).strip() for c in (candidates or ()) if str(c).strip()]
    if not pool:
        return ""
    recent = [str(r).strip().lower() for r in (recent_replies or ()) if r]
    recent_openers = {r.split()[0].strip(",.!?") for r in recent[-4:] if r.split()}

    fresh_full: List[str] = [c for c in pool if c.lower() not in recent]
    if fresh_full:
        varied_opener = [
            c for c in fresh_full
            if c.lower().split()[0].strip(",.!?") not in recent_openers
        ]
        if varied_opener:
            return random.choice(varied_opener)
        return random.choice(fresh_full)
    return random.choice(pool)
