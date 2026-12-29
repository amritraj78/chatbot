"""
Games AUTO Self-Improvement, Self-Learning, Self-Healing & Self-Evolve Engine.

Powers both main-bot and clone-bot games (/truth, /dare, /roast, /quote, /dice, /dart,
/basket, /football, /slot, /bowling, /toss):
1. AUTO Anti-Repeat Smart Prompt Picker (Self-Improvement):
   Eliminates repetitive Truth/Dare/Roast/Quote lines per chat using a sliding memory
   window + quality-weighted selection.
2. AUTO Player Rivalry, Win-Streak & Adaptive Banter Learner (Self-Learning):
   Tracks wins, losses, ties, streaks, and player tiers (Rookie -> Challenger -> Pro -> Legend)
   to generate dynamic Hinglish rivalry commentary during dice/sports matches.
3. AUTO Dynamic Prompt Bank Self-Evolution (Gen 1..5):
   Safely evolves and persists new Hinglish prompts in SQLite `cold_evolution_meta` with
   automatic deduplication and toxicity filtering.
4. AUTO Game Flood Shield & Self-Healer:
   Prevents rapid-fire game spam FloodWaits in busy groups and auto-prunes stale chat histories
   & cooldowns during the 30-min autonomous self-heal cycle.
"""

from __future__ import annotations

from nexichat.utils.cache_utils import BoundedDict
from nexichat.healing.watchdog import register_bounded_cache
import random
import re
import time
from collections import deque
from typing import Any, Deque, Dict, List, Optional, Tuple

_GAMES_AUTO_MODE = True
_CHAT_RECENT_PROMPTS: Dict[Tuple[int, str], Deque[str]] = register_bounded_cache(BoundedDict(max_size=500))
_EVOLVED_PROMPTS: Dict[str, List[str]] = {
    "truth": [],
    "dare": [],
    "roast": [],
    "quote": [],
}
_PLAYER_STATS: Dict[int, Dict[str, Any]] = register_bounded_cache(BoundedDict(max_size=1000))  # user_id -> {name, wins, losses, ties, streak, best_streak, last_ts}
_GAME_COOLDOWNS: Dict[Tuple[int, int], float] = register_bounded_cache(BoundedDict(max_size=1000))  # (chat_id, user_id) -> last_play_ts
_GAME_STATE: Dict[str, int] = {
    "total_prompts_served": 0,
    "total_matches": 0,
    "repeats_prevented": 0,
    "spam_blocked": 0,
    "total_heals": 0,
}

_UNSAFE_GAME_RE = re.compile(r"\b(?:gaali|mc|bc|bhenchod|madarchod|chutiya|nude|sex|porn)\b", re.I)


def is_games_auto_evolve_enabled() -> bool:
    return bool(_GAMES_AUTO_MODE)


def set_games_auto_evolve(enabled: bool) -> bool:
    global _GAMES_AUTO_MODE
    _GAMES_AUTO_MODE = bool(enabled)
    _persist_games_state()
    return _GAMES_AUTO_MODE


# ==============================================================================
# 1. AUTO ANTI-REPEAT SMART PICKER (SELF-IMPROVEMENT)
# ==============================================================================
def pick_evolved_game_prompt(
    chat_id: int,
    category: str,
    base_pool: List[str],
    *,
    commit: bool = True,
) -> str:
    """Pick a fresh non-repeating prompt from deduplicated base_pool + evolved prompts for this chat (T3-38)."""
    cat = (category or "truth").strip().lower()
    raw_combined = list(base_pool or []) + list(_EVOLVED_PROMPTS.get(cat) or [])
    # Deduplicate case-insensitively while preserving order so duplicate entries don't defeat freshness
    seen_low = set()
    combined: List[str] = []
    for item in raw_combined:
        s = str(item or "").strip()
        if not s:
            continue
        low = s.lower()
        if low not in seen_low:
            seen_low.add(low)
            combined.append(s)
    if not combined:
        return ""
    if not _GAMES_AUTO_MODE:
        return random.choice(combined)

    key = (int(chat_id or 0), cat)
    target_maxlen = min(12, max(2, len(combined) - 1)) if len(combined) > 1 else 1
    existing = _CHAT_RECENT_PROMPTS.get(key)
    if existing is None:
        if len(_CHAT_RECENT_PROMPTS) >= 512:
            try:
                _CHAT_RECENT_PROMPTS.pop(next(iter(_CHAT_RECENT_PROMPTS)), None)
            except Exception:
                pass
        recent = deque(maxlen=target_maxlen)
        _CHAT_RECENT_PROMPTS[key] = recent
    elif existing.maxlen != target_maxlen:
        recent = deque(existing, maxlen=target_maxlen)
        _CHAT_RECENT_PROMPTS[key] = recent
    else:
        recent = existing

    fresh = [item for item in combined if item not in recent]
    if fresh:
        choice = random.choice(fresh)
        if len(fresh) < len(combined):
            _GAME_STATE["repeats_prevented"] = int(_GAME_STATE["repeats_prevented"]) + 1
    else:
        recent.clear()
        choice = random.choice(combined)

    if commit:
        recent.append(choice)
        _GAME_STATE["total_prompts_served"] = int(_GAME_STATE["total_prompts_served"]) + 1
    return choice


def commit_evolved_game_prompt(chat_id: int, category: str, choice: str, pool_size: int = 12) -> None:
    """Commit a picked game prompt only after confirmed delivery (T3-38)."""
    if not choice:
        return
    cat = (category or "truth").strip().lower()
    key = (int(chat_id or 0), cat)
    target_maxlen = min(12, max(2, int(pool_size) - 1)) if int(pool_size) > 1 else 1
    existing = _CHAT_RECENT_PROMPTS.get(key)
    if existing is None:
        recent = deque(maxlen=target_maxlen)
        _CHAT_RECENT_PROMPTS[key] = recent
    elif existing.maxlen != target_maxlen:
        recent = deque(existing, maxlen=target_maxlen)
        _CHAT_RECENT_PROMPTS[key] = recent
    else:
        recent = existing
    if choice not in recent:
        recent.append(choice)
    _GAME_STATE["total_prompts_served"] = int(_GAME_STATE["total_prompts_served"]) + 1


# ==============================================================================
# 2. AUTO DYNAMIC PROMPT SELF-EVOLUTION
# ==============================================================================
def add_evolved_game_prompt(category: str, prompt_text: str) -> bool:
    """Safely evolve a new Hinglish prompt into the specified game category."""
    cat = (category or "").strip().lower()
    txt = re.sub(r"\s+", " ", (prompt_text or "").strip())
    if cat not in _EVOLVED_PROMPTS or not txt or len(txt) < 8 or len(txt) > 220:
        return False
    if _UNSAFE_GAME_RE.search(txt):
        return False
    pool = _EVOLVED_PROMPTS[cat]
    if any(p.lower() == txt.lower() for p in pool):
        return False
    if len(pool) >= 40:
        pool.pop(0)
    pool.append(txt)
    _persist_games_state()
    return True


# ==============================================================================
# 3. AUTO PLAYER RIVALRY, STREAKS & ADAPTIVE BANTER (SELF-LEARNING)
# ==============================================================================
def get_player_tier(wins: int) -> str:
    if wins >= 25:
        return "Legend 👑"
    if wins >= 10:
        return "Pro 🔥"
    if wins >= 3:
        return "Challenger ⭐"
    return "Rookie 🌱"


def record_game_match_outcome(
    user_id: Optional[int],
    user_name: str,
    outcome: str,
    *,
    now_ts: Optional[float] = None,
) -> Dict[str, Any]:
    """
    Record a match result ('win' | 'loss' | 'tie' from user's perspective) and return
    updated player profile + adaptive Hinglish rivalry banter line.
    """
    if not user_id:
        return {}
    uid = int(user_id)
    now = float(now_ts if now_ts is not None else time.time())
    if len(_PLAYER_STATS) > 1024 and uid not in _PLAYER_STATS:
        try:
            _PLAYER_STATS.pop(next(iter(_PLAYER_STATS)), None)
        except Exception:
            pass
    st = _PLAYER_STATS.setdefault(
        uid,
        {
            "name": (user_name or "Dost")[:24],
            "wins": 0,
            "losses": 0,
            "ties": 0,
            "streak": 0,       # positive = user win streak, negative = bot win streak
            "best_streak": 0,
            "last_ts": now,
        },
    )
    if user_name:
        st["name"] = str(user_name)[:24]
    st["last_ts"] = now

    out = (outcome or "").strip().lower()
    if out not in ("win", "loss", "tie"):
        return {}
    if out == "win":
        st["wins"] = int(st["wins"]) + 1
        st["streak"] = max(1, int(st["streak"]) + 1) if int(st["streak"]) >= 0 else 1
        st["best_streak"] = max(int(st["best_streak"]), int(st["streak"]))
    elif out == "loss":
        st["losses"] = int(st["losses"]) + 1
        st["streak"] = min(-1, int(st["streak"]) - 1) if int(st["streak"]) <= 0 else -1
    else:
        st["ties"] = int(st["ties"]) + 1
        st["streak"] = 0

    _GAME_STATE["total_matches"] = int(_GAME_STATE["total_matches"]) + 1
    if _GAME_STATE["total_matches"] % 5 == 0:
        _persist_games_state()
    return dict(st)


def get_player_rivalry_line(user_id: Optional[int]) -> str:
    """Build a crisp adaptive Hinglish rivalry/streak line for match results."""
    if not _GAMES_AUTO_MODE or not user_id:
        return ""
    st = _PLAYER_STATS.get(int(user_id))
    if not st:
        return ""
    streak = int(st.get("streak", 0))
    wins = int(st.get("wins", 0))
    losses = int(st.get("losses", 0))
    tier = get_player_tier(wins)
    if streak >= 3:
        return f"🔥 **{streak} win streak!** ({tier} | Record `{wins}W-{losses}L`) — aaj toh luck full on hai!"
    if streak <= -3:
        return f"😜 **Haha {-streak} baar lagatar hara diya!** ({tier} | Record `{wins}W-{losses}L`) — rematch loge?"
    if (wins + losses) >= 2:
        return f"🏅 **Rank:** `{tier}` • **Scoreboard:** `{wins}W - {losses}L`"
    return ""


# ==============================================================================
# 4. AUTO GAME FLOOD SHIELD & SELF-HEALING
# ==============================================================================
def check_game_cooldown(
    chat_id: int,
    user_id: Optional[int],
    *,
    cooldown_s: float = 2.5,
    now_ts: Optional[float] = None,
) -> bool:
    """Return True if allowed to play; False if user is spamming games too fast."""
    if not _GAMES_AUTO_MODE or not user_id:
        return True
    now = float(now_ts if now_ts is not None else time.time())
    key = (int(chat_id or 0), int(user_id))
    eff_cd = max(0.0, float(cooldown_s))
    last = float(_GAME_COOLDOWNS.get(key, 0.0))
    if (now - last) < eff_cd:
        _GAME_STATE["spam_blocked"] = int(_GAME_STATE["spam_blocked"]) + 1
        return False
    _GAME_COOLDOWNS[key] = now
    # N3-30: Evict oldest entries instead of wiping the entire cooldown map
    while len(_GAME_COOLDOWNS) > 1024:
        oldest_key = min(_GAME_COOLDOWNS, key=lambda k: float(_GAME_COOLDOWNS.get(k, 0.0)))
        _GAME_COOLDOWNS.pop(oldest_key, None)
    return True


def run_games_self_heal(*, now_ts: Optional[float] = None) -> Dict[str, int]:
    """Prune stale game cooldowns & oversized recent-prompt caches during autonomous self-heal."""
    now = float(now_ts if now_ts is not None else time.time())
    cleared_cd = 0
    for k, ts in list(_GAME_COOLDOWNS.items()):
        if (now - float(ts)) > 300.0:
            _GAME_COOLDOWNS.pop(k, None)
            cleared_cd += 1
    pruned_chats = 0
    while len(_CHAT_RECENT_PROMPTS) > 256:
        try:
            _CHAT_RECENT_PROMPTS.pop(next(iter(_CHAT_RECENT_PROMPTS)), None)
            pruned_chats += 1
        except Exception:
            break
    _GAME_STATE["total_heals"] = int(_GAME_STATE["total_heals"]) + 1
    _persist_games_state()
    return {"cleared_cooldowns": cleared_cd, "pruned_chat_caches": pruned_chats}


def get_games_evolution_generation() -> int:
    evolved_cnt = sum(len(v) for v in _EVOLVED_PROMPTS.values())
    xp = int(_GAME_STATE.get("total_matches", 0)) * 2 + int(_GAME_STATE.get("total_prompts_served", 0)) + evolved_cnt * 4
    if xp >= 200:
        return 5
    if xp >= 90:
        return 4
    if xp >= 35:
        return 3
    if xp >= 10:
        return 2
    return 1


def _persist_games_state() -> None:
    try:
        from nexichat.database.cold_store import save_evolution_meta

        payload = {
            "games_auto_mode": _GAMES_AUTO_MODE,
            "state": dict(_GAME_STATE),
            "evolved_prompts": {k: list(v) for k, v in _EVOLVED_PROMPTS.items()},
            "updated_at": time.time(),
        }
        save_evolution_meta("games_evolution_state", payload)
    except Exception:
        pass


def get_games_evolution_status() -> Dict[str, Any]:
    evolved_cnt = sum(len(v) for v in _EVOLVED_PROMPTS.values())
    top_players = sorted(
        _PLAYER_STATS.values(),
        key=lambda p: (int(p.get("wins", 0)), int(p.get("best_streak", 0))),
        reverse=True,
    )[:3]
    return {
        "auto_mode": _GAMES_AUTO_MODE,
        "generation": get_games_evolution_generation(),
        "total_matches": int(_GAME_STATE.get("total_matches", 0)),
        "total_prompts_served": int(_GAME_STATE.get("total_prompts_served", 0)),
        "repeats_prevented": int(_GAME_STATE.get("repeats_prevented", 0)),
        "spam_blocked": int(_GAME_STATE.get("spam_blocked", 0)),
        "evolved_prompts": evolved_cnt,
        "tracked_players": len(_PLAYER_STATS),
        "top_players": top_players,
        "total_heals": int(_GAME_STATE.get("total_heals", 0)),
    }


def format_games_evolve_report(notice: str = "") -> str:
    st = get_games_evolution_status()
    top = st["top_players"]
    if top:
        lb_str = ", ".join(f"{p['name']} ({p['wins']}W)" for p in top)
    else:
        lb_str = "abhi koi match nahi khela gaya"
    note_line = f"\n✨ **{notice}**" if notice else ""
    return (
        "🎮 **Games AUTO Self-Evolution & Rivalry Report**\n"
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚙️ **Games AUTO Mode:** `{'AUTO (ON)' if st['auto_mode'] else 'MANUAL (OFF)'}` | **Gen:** `Gen {st['generation']}`\n"
        f"🎲 **Matches Played:** `{st['total_matches']}` • **Players Tracked:** `{st['tracked_players']}`\n"
        f"✨ **Anti-Repeat Smart Picker:** `{st['repeats_prevented']}` repeats blocked (`{st['evolved_prompts']}` evolved prompts)\n"
        f"🏆 **Top Players:** `{lb_str}`\n"
        f"🩺 **Self-Healing:** `Spam Blocked={st['spam_blocked']}` • `Heal Cycles={st['total_heals']}`"
        f"{note_line}"
    )
