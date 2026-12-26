"""
Clone Fleet Self-Healing, Self-Improvement & Self-Learning Engine.

Provides four autonomous capabilities across both Bot Clones (CLONE_CLIENTS)
and User ID Clones (USER_CLONES):
  1. Zombie Clone Active Ping & Exponential-Backoff Auto-Heal
  2. Per-Clone Adaptive Response & Quality Self-Learning (audience tone/length/score)
  3. Per-Clone Circuit Breaker & FloodWait Cooldown Isolation
  4. Fleet Health Telemetry & Dashboard Summary for /clonehealth
"""

import asyncio
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

LOGGER = logging.getLogger("nexichat.clone_brain")

_MAX_TRACKED_CLONES = 256
_BACKOFF_STEPS_S = (30.0, 60.0, 120.0, 300.0, 600.0)
_ZOMBIE_TIMEOUT_STRIKES = 2
_ERROR_BREAKER_THRESHOLD = 4
_DEFAULT_BREAKER_COOLDOWN_S = 60.0
_MAX_BREAKER_COOLDOWN_S = 300.0
_PROBE_MIN_INTERVAL_S = 300.0

_FATAL_CLONE_TOKENS = (
    "AUTH_KEY_UNREGISTERED",
    "ACCESS_TOKEN_INVALID",
    "ACCESS_TOKEN_EXPIRED",
    "USER_DEACTIVATED",
    "SESSION_REVOKED",
    "AUTH_KEY_DUPLICATED",
)


class CloneFleetBrain:
    """Tracks per-clone health, self-healing backoff, circuit breaker, and learned audience style."""

    def __init__(self) -> None:
        self._profiles: Dict[Tuple[str, Any], Dict[str, Any]] = {}
        self._auto_mode: bool = True
        self._hive_mind_vibe: str = "warm_hinglish"
        self._fleet_stats: Dict[str, int] = {
            "zombies_recovered": 0,
            "backoff_skips": 0,
            "breaker_trips": 0,
            "auto_recoveries": 0,
            "cross_clone_lessons": 0,
            "hive_syncs": 0,
            "auto_tunes": 0,
            "fleet_heals": 0,
        }
        self._load_persisted_state()

    def _entry(self, cid: Any, kind: str = "bot") -> Dict[str, Any]:
        key = (str(kind or "bot"), cid)
        if key not in self._profiles:
            if len(self._profiles) >= _MAX_TRACKED_CLONES:
                oldest_k = min(self._profiles, key=lambda k: self._profiles[k].get("last_seen_ts", 0.0))
                self._profiles.pop(oldest_k, None)
            now = time.time()
            self._profiles[key] = {
                "cid": cid,
                "kind": str(kind or "bot"),
                "created_at": now,
                "last_seen_ts": now,
                "replies_ok": 0,
                "replies_err": 0,
                "error_streak": 0,
                "ema_latency_ms": 0.0,
                "quality_score": 85.0,
                "pos_feedback": 0,
                "neg_feedback": 0,
                "tone_counts": {},
                "learned_vibe": "auto",
                "cooldown_until": 0.0,
                "cooldown_reason": "",
                "scoped_cooldowns": {},
                "backoff_level": 0,
                "next_reconnect_ts": 0.0,
                "zombie_strikes": 0,
                "last_probe_ts": 0.0,
                "zombies_healed": 0,
                "self_tune_patch": "",
            }
        return self._profiles[key]

    # ── 1. Per-Clone Circuit Breaker & FloodWait Cooldown ─────────────────────
    def is_in_cooldown(
        self,
        cid: Any,
        kind: str = "bot",
        *,
        scope: str = "",
        now_ts: Optional[float] = None,
    ) -> Tuple[bool, str]:
        """Return (True, reason) if this clone (or optional chat/provider scope) is in cooldown (T2-12)."""
        if not cid:
            return False, ""
        entry = self._profiles.get((str(kind or "bot"), cid))
        if not entry:
            return False, ""
        now = time.time() if now_ts is None else float(now_ts)
        until = float(entry.get("cooldown_until", 0.0) or 0.0)
        if until > now:
            return True, str(entry.get("cooldown_reason") or "cooldown")
        if until > 0.0:
            entry["cooldown_until"] = 0.0
            entry["cooldown_reason"] = ""
            entry["error_streak"] = 0
            self._fleet_stats["auto_recoveries"] += 1
        skey = str(scope or "").strip()
        if skey:
            scoped = entry.setdefault("scoped_cooldowns", {})
            sc = scoped.get(skey)
            if isinstance(sc, dict):
                sc_until = float(sc.get("until", 0.0) or 0.0)
                if sc_until > now:
                    return True, str(sc.get("reason") or "scoped_cooldown")
                scoped.pop(skey, None)
        return False, ""

    def trigger_cooldown(
        self,
        cid: Any,
        kind: str = "bot",
        *,
        seconds: float = _DEFAULT_BREAKER_COOLDOWN_S,
        reason: str = "error_streak",
        scope: str = "",
        now_ts: Optional[float] = None,
    ) -> float:
        """Isolate a struggling clone (or specific chat/provider scope) for `seconds` (T2-12)."""
        now = time.time() if now_ts is None else float(now_ts)
        dur = max(10.0, min(_MAX_BREAKER_COOLDOWN_S, float(seconds)))
        entry = self._entry(cid, kind)
        skey = str(scope or "").strip()
        if skey:
            scoped = entry.setdefault("scoped_cooldowns", {})
            prev_until = float((scoped.get(skey) or {}).get("until", 0.0) or 0.0)
            scoped[skey] = {
                "until": max(prev_until, now + dur),
                "reason": str(reason or "cooldown")[:48],
            }
            if len(scoped) > 64:
                oldest = min(scoped, key=lambda k: float((scoped[k] or {}).get("until", 0.0)))
                scoped.pop(oldest, None)
        else:
            entry["cooldown_until"] = max(float(entry.get("cooldown_until", 0.0)), now + dur)
            entry["cooldown_reason"] = str(reason or "cooldown")[:48]
        entry["last_seen_ts"] = now
        self._fleet_stats["breaker_trips"] += 1
        return dur

    # ── 2. Per-Clone Adaptive Response & Quality Self-Learning ────────────────
    def record_exchange(
        self,
        cid: Any,
        kind: str = "bot",
        *,
        ok: bool = True,
        latency_ms: float = 0.0,
        tone: str = "",
        feedback: Optional[int] = None,
        flood_wait_s: float = 0.0,
        scope: str = "",
        now_ts: Optional[float] = None,
    ) -> Dict[str, Any]:
        """Record a clone reply outcome to self-learn quality, latency, tone, and trip breaker if needed."""
        if not cid:
            return {}
        now = time.time() if now_ts is None else float(now_ts)
        entry = self._entry(cid, kind)
        entry["last_seen_ts"] = now

        if latency_ms > 0:
            prev = float(entry.get("ema_latency_ms", 0.0) or 0.0)
            entry["ema_latency_ms"] = round(latency_ms if prev <= 0 else (0.75 * prev + 0.25 * latency_ms), 1)

        score = float(entry.get("quality_score", 85.0))
        if ok:
            entry["replies_ok"] = int(entry.get("replies_ok", 0)) + 1
            entry["error_streak"] = 0
            if entry.get("cooldown_until", 0.0) > 0.0 and entry["cooldown_until"] <= now:
                entry["cooldown_until"] = 0.0
                entry["cooldown_reason"] = ""
            # Reward fast, healthy replies; gently penalize very slow replies (>6s)
            if latency_ms > 6000.0:
                score = max(20.0, score - 1.5)
            else:
                score = min(100.0, score + 0.8)
            if tone:
                t_clean = str(tone).strip().lower()[:24]
                tc = entry["tone_counts"]
                tc[t_clean] = int(tc.get(t_clean, 0)) + 1
                if len(tc) > 12:
                    weakest = min(tc, key=lambda k: tc[k])
                    tc.pop(weakest, None)
                self._recompute_learned_vibe(entry)
        else:
            entry["replies_err"] = int(entry.get("replies_err", 0)) + 1
            entry["error_streak"] = int(entry.get("error_streak", 0)) + 1
            score = max(10.0, score - 6.0)
            if flood_wait_s > 0:
                self.trigger_cooldown(cid, kind, seconds=flood_wait_s + 5.0, reason="flood_wait", scope=scope, now_ts=now)
            elif entry["error_streak"] >= _ERROR_BREAKER_THRESHOLD:
                backoff = min(_MAX_BREAKER_COOLDOWN_S, _DEFAULT_BREAKER_COOLDOWN_S * (entry["error_streak"] - 2))
                self.trigger_cooldown(cid, kind, seconds=backoff, reason="error_streak", scope=scope, now_ts=now)

        if feedback is not None:
            if feedback > 0:
                entry["pos_feedback"] = int(entry.get("pos_feedback", 0)) + 1
                score = min(100.0, score + 2.5)
                self._fleet_stats["cross_clone_lessons"] += 1
            elif feedback < 0:
                entry["neg_feedback"] = int(entry.get("neg_feedback", 0)) + 1
                score = max(10.0, score - 4.0)

        entry["quality_score"] = round(score, 1)
        return dict(entry)

    def _recompute_learned_vibe(self, entry: Dict[str, Any]) -> None:
        tc: Dict[str, int] = entry.get("tone_counts") or {}
        if not tc:
            entry["learned_vibe"] = "auto"
            return
        top_tone, top_cnt = max(tc.items(), key=lambda kv: kv[1])
        if top_cnt >= 3:
            entry["learned_vibe"] = top_tone

    def get_adaptive_hint(self, cid: Any, kind: str = "bot") -> str:
        """Return a concise self-learned audience hint for this clone's prompt (empty if default)."""
        if not cid:
            return ""
        entry = self._profiles.get((str(kind or "bot"), cid))
        if not entry:
            return ""
        hints: List[str] = []
        vibe = str(entry.get("learned_vibe") or "auto")
        if vibe != "auto":
            hints.append(f"Is clone ke users ko '{vibe}' natural vibe pasand aati hai.")
        neg = int(entry.get("neg_feedback", 0))
        pos = int(entry.get("pos_feedback", 0))
        if neg >= 3 and neg > pos:
            hints.append("Replies extra crisp, warm aur direct rakho (no boring/robotic lines).")
        if float(entry.get("ema_latency_ms", 0.0) or 0.0) > 4500.0:
            hints.append("Short 1-2 line crisp reply rakho taaki response fast aaye.")
        patch = str(entry.get("self_tune_patch") or "").strip()
        if patch:
            hints.append(patch)
        elif self._auto_mode and vibe == "auto" and self._hive_mind_vibe:
            hints.append(f"[Fleet Hive-Mind DNA: '{self._hive_mind_vibe}' natural human style follow karo.]")
        return " ".join(hints)

    # ── 3. Zombie Clone Active Ping & Exponential-Backoff Auto-Heal ──────────
    async def probe_and_heal_clones(
        self,
        clone_clients: Dict[Any, Any],
        *,
        kind: str = "bot",
        ping_timeout_s: float = 5.0,
        retry_delay_s: float = 0.25,
        force_probe: bool = False,
        now_ts: Optional[float] = None,
    ) -> Dict[str, List[Any]]:
        """
        Upgrade over basic is_connected check:
        - Detects hung 'zombie' clones via throttled get_me() ping timeout and restarts them.
        - Uses per-clone exponential backoff (30s..600s) for flapping disconnected clones.
        - Isolates permanently revoked/dead clones immediately.
        """
        now = time.time() if now_ts is None else float(now_ts)
        healthy: List[Any] = []
        reconnected: List[Any] = []
        zombies_healed: List[Any] = []
        isolated: List[Any] = []
        backoff_skipped: List[Any] = []

        for cid, cli in list(clone_clients.items()):
            entry = self._entry(cid, kind)
            if str(kind or "bot") == "id" and not force_probe:
                try:
                    from nexichat.healing.userbot_shield import userbot_shield
                    _ub_paused, _ub_reason, _ub_rem = userbot_shield.is_paused(cid, now=now)
                    if _ub_paused:
                        backoff_skipped.append(cid)
                        self._fleet_stats["backoff_skips"] += 1
                        LOGGER.debug(
                            "🩺 [Clone-Heal] Skipping shield-paused ID clone %s (%s, %.0fs left)",
                            cid, _ub_reason, _ub_rem,
                        )
                        continue
                except Exception:
                    pass
            connected = bool(getattr(cli, "is_connected", True))

            if connected:
                # Active zombie probe (throttled every 5 min unless force_probe=True)
                last_probe = float(entry.get("last_probe_ts", 0.0) or 0.0)
                get_me = getattr(cli, "get_me", None)
                if callable(get_me) and (force_probe or (now - last_probe) >= _PROBE_MIN_INTERVAL_S):
                    entry["last_probe_ts"] = now
                    try:
                        res = get_me()
                        me_obj = await asyncio.wait_for(res, timeout=max(0.2, float(ping_timeout_s))) if asyncio.iscoroutine(res) else res
                        me_id = getattr(me_obj, "id", None)
                        if me_id is not None and isinstance(cid, int) and int(me_id) != int(cid):
                            raise RuntimeError(f"get_me identity mismatch: expected {cid}, got {me_id}")
                        entry["zombie_strikes"] = 0
                        entry["backoff_level"] = 0
                        entry["next_reconnect_ts"] = 0.0
                        healthy.append(cid)
                        continue
                    except asyncio.TimeoutError:
                        entry["zombie_strikes"] = int(entry.get("zombie_strikes", 0)) + 1
                        if entry["zombie_strikes"] < _ZOMBIE_TIMEOUT_STRIKES:
                            healthy.append(cid)
                            continue
                        # Confirmed zombie clone -> stop & restart cleanly
                        LOGGER.warning("🩺 [Clone-Heal] Zombie %s clone %s timed out %dx — restarting", kind, cid, entry["zombie_strikes"])
                        try:
                            stop_fn = getattr(cli, "stop", None)
                            if callable(stop_fn):
                                sres = stop_fn()
                                if asyncio.iscoroutine(sres):
                                    await asyncio.wait_for(sres, timeout=3.0)
                        except Exception:
                            pass
                        try:
                            start_fn = getattr(cli, "start", None)
                            if callable(start_fn):
                                stres = start_fn()
                                if asyncio.iscoroutine(stres):
                                    await asyncio.wait_for(stres, timeout=max(2.0, float(ping_timeout_s)))
                            entry["zombie_strikes"] = 0
                            entry["backoff_level"] = 0
                            entry["zombies_healed"] = int(entry.get("zombies_healed", 0)) + 1
                            self._fleet_stats["zombies_recovered"] += 1
                            if str(kind or "bot") == "id":
                                try:
                                    from nexichat.healing.userbot_shield import userbot_shield
                                    userbot_shield.register_session_start(cid, now=now)
                                except Exception:
                                    pass
                            zombies_healed.append(cid)
                            reconnected.append(cid)
                            continue
                        except Exception as rex:
                            if any(tok in str(rex).upper() for tok in _FATAL_CLONE_TOKENS):
                                clone_clients.pop(cid, None)
                                try:
                                    stop_fn = getattr(cli, "stop", None)
                                    if callable(stop_fn):
                                        sres = stop_fn()
                                        if asyncio.iscoroutine(sres):
                                            await asyncio.wait_for(sres, timeout=3.0)
                                except Exception:
                                    pass
                                isolated.append(cid)
                                LOGGER.warning("🩺 [Clone-Heal] Isolated revoked zombie %s clone %s: %s", kind, cid, rex)
                                continue
                            lvl = min(len(_BACKOFF_STEPS_S) - 1, int(entry.get("backoff_level", 0)))
                            wait_s = _BACKOFF_STEPS_S[lvl]
                            entry["backoff_level"] = min(len(_BACKOFF_STEPS_S) - 1, lvl + 1)
                            entry["next_reconnect_ts"] = now + wait_s
                            LOGGER.warning("🩺 [Clone-Heal] Zombie %s clone %s restart failed (backoff %.0fs): %s", kind, cid, wait_s, rex)
                            continue
                    except Exception as pex:
                        if any(tok in str(pex).upper() for tok in _FATAL_CLONE_TOKENS):
                            clone_clients.pop(cid, None)
                            try:
                                stop_fn = getattr(cli, "stop", None)
                                if callable(stop_fn):
                                    sres = stop_fn()
                                    if asyncio.iscoroutine(sres):
                                        await asyncio.wait_for(sres, timeout=3.0)
                            except Exception:
                                pass
                            isolated.append(cid)
                            LOGGER.warning("🩺 [Clone-Heal] Isolated revoked %s clone %s: %s", kind, cid, pex)
                            continue
                        entry["zombie_strikes"] = int(entry.get("zombie_strikes", 0)) + 1
                        lvl = min(len(_BACKOFF_STEPS_S) - 1, int(entry.get("backoff_level", 0)))
                        entry["backoff_level"] = min(len(_BACKOFF_STEPS_S) - 1, lvl + 1)
                        entry["next_reconnect_ts"] = now + _BACKOFF_STEPS_S[lvl]
                        LOGGER.warning("🩺 [Clone-Heal] Probe error for %s clone %s: %s", kind, cid, pex)
                        continue
                healthy.append(cid)
                continue

            # Disconnected clone -> respect exponential backoff
            next_ts = float(entry.get("next_reconnect_ts", 0.0) or 0.0)
            if next_ts > now and not force_probe:
                backoff_skipped.append(cid)
                self._fleet_stats["backoff_skips"] += 1
                continue

            try:
                start_fn = getattr(cli, "start", None)
                if callable(start_fn):
                    res = start_fn()
                    if asyncio.iscoroutine(res):
                        await asyncio.wait_for(res, timeout=max(3.0, float(ping_timeout_s) * 2.0))
                entry["backoff_level"] = 0
                entry["next_reconnect_ts"] = 0.0
                entry["zombie_strikes"] = 0
                if str(kind or "bot") == "id":
                    try:
                        from nexichat.healing.userbot_shield import userbot_shield
                        userbot_shield.register_session_start(cid, now=now)
                    except Exception:
                        pass
                reconnected.append(cid)
            except Exception as ex:
                err_up = str(ex).upper()
                if any(tok in err_up for tok in _FATAL_CLONE_TOKENS):
                    clone_clients.pop(cid, None)
                    try:
                        stop_fn = getattr(cli, "stop", None)
                        if callable(stop_fn):
                            sres = stop_fn()
                            if asyncio.iscoroutine(sres):
                                await asyncio.wait_for(sres, timeout=3.0)
                    except Exception:
                        pass
                    isolated.append(cid)
                    LOGGER.warning("🩺 [Clone-Heal] Isolated revoked %s clone %s: %s", kind, cid, ex)
                else:
                    lvl = min(len(_BACKOFF_STEPS_S) - 1, int(entry.get("backoff_level", 0)))
                    wait_s = _BACKOFF_STEPS_S[lvl]
                    entry["backoff_level"] = min(len(_BACKOFF_STEPS_S) - 1, lvl + 1)
                    entry["next_reconnect_ts"] = now + wait_s
                    if retry_delay_s > 0:
                        await asyncio.sleep(min(retry_delay_s, 1.0))

        return {
            "healthy": healthy,
            "reconnected": reconnected,
            "zombies_healed": zombies_healed,
            "isolated": isolated,
            "backoff_skipped": backoff_skipped,
        }

    # ── 4. Fleet Telemetry & Dashboard Helpers ───────────────────────────────
    def get_clone_quality_badge(self, cid: Any, kind: str = "bot") -> str:
        entry = self._profiles.get((str(kind or "bot"), cid))
        if not entry:
            return ""
        score = int(round(float(entry.get("quality_score", 85.0))))
        in_cd, _ = self.is_in_cooldown(cid, kind)
        icon = "🟡" if in_cd else ("🟢" if score >= 70 else "🔴")
        return f"{icon} ⭐ `{score}/100`"

    def get_fleet_report(self) -> Dict[str, Any]:
        now = time.time()
        clones_out: List[Dict[str, Any]] = []
        for (_kind, _cid), e in list(self._profiles.items()):
            in_cd, cd_reason = self.is_in_cooldown(e["cid"], e["kind"], now_ts=now)
            clones_out.append(
                {
                    "cid": e["cid"],
                    "kind": e["kind"],
                    "quality_score": e["quality_score"],
                    "replies_ok": e["replies_ok"],
                    "replies_err": e["replies_err"],
                    "error_streak": e["error_streak"],
                    "ema_latency_ms": e["ema_latency_ms"],
                    "learned_vibe": e["learned_vibe"],
                    "in_cooldown": in_cd,
                    "cooldown_reason": cd_reason,
                    "zombies_healed": e["zombies_healed"],
                    "backoff_level": e["backoff_level"],
                }
            )
        return {
            "tracked_clones": len(clones_out),
            "fleet_stats": dict(self._fleet_stats),
            "clones": clones_out,
        }

    # ── 5. Clone Fleet AUTO Self-Evolution, Hive-Mind DNA & Self-Healing ─────
    def is_auto_evolve_enabled(self) -> bool:
        return bool(self._auto_mode)

    @property
    def auto_evolve_enabled(self) -> bool:
        return bool(self._auto_mode)

    def get_stats(self) -> Dict[str, Any]:
        return self.get_fleet_report()

    def set_auto_evolve(self, enabled: bool) -> bool:
        self._auto_mode = bool(enabled)
        self._persist_fleet_state()
        return self._auto_mode

    def get_clone_generation(self, cid: Any, kind: str = "bot") -> int:
        e = self._profiles.get((str(kind or "bot"), cid))
        if not e:
            return 1
        xp = int(e.get("replies_ok", 0)) + int(e.get("pos_feedback", 0)) * 5
        score = float(e.get("quality_score", 85.0))
        if xp >= 200 and score >= 88.0:
            return 5
        if xp >= 80 and score >= 82.0:
            return 4
        if xp >= 30 and score >= 75.0:
            return 3
        if xp >= 10:
            return 2
        return 1

    def sync_hive_mind_dna(self) -> str:
        """Promote the highest-scoring active clone's learned vibe to the Fleet Hive-Mind DNA."""
        if not self._auto_mode:
            return self._hive_mind_vibe
        best_vibe = ""
        best_weight = 0.0
        for e in self._profiles.values():
            vibe = str(e.get("learned_vibe") or "auto")
            if vibe == "auto":
                continue
            ok = int(e.get("replies_ok", 0))
            score = float(e.get("quality_score", 0.0))
            if ok >= 5 and score >= 80.0:
                w = score + min(40.0, ok * 0.5) + int(e.get("pos_feedback", 0)) * 4.0
                if w > best_weight:
                    best_weight = w
                    best_vibe = vibe
        if best_vibe:
            self._hive_mind_vibe = best_vibe
            self._fleet_stats["hive_syncs"] = int(self._fleet_stats.get("hive_syncs", 0)) + 1
            self._fleet_stats["cross_clone_lessons"] = int(self._fleet_stats.get("cross_clone_lessons", 0)) + 1
        return self._hive_mind_vibe

    def auto_tune_struggling_clones(self) -> int:
        """Auto-apply a recovery style patch to struggling clones (<68 quality) and clear once healed (>=80)."""
        if not self._auto_mode:
            return 0
        tuned = 0
        for e in self._profiles.values():
            score = float(e.get("quality_score", 85.0))
            neg = int(e.get("neg_feedback", 0))
            pos = int(e.get("pos_feedback", 0))
            if score < 68.0 or (neg >= 3 and neg > pos):
                if not e.get("self_tune_patch"):
                    e["self_tune_patch"] = (
                        f"[Clone Auto-Tune Patch: Reply ultra-natural, concise, warm Hinglish using '{self._hive_mind_vibe}' vibe.]"
                    )
                    self._fleet_stats["auto_tunes"] = int(self._fleet_stats.get("auto_tunes", 0)) + 1
                    tuned += 1
            elif score >= 80.0 and e.get("self_tune_patch"):
                e["self_tune_patch"] = ""
        return tuned

    def run_fleet_autonomous_self_heal(self, *, now_ts: Optional[float] = None) -> Dict[str, int]:
        """Run a complete Clone Fleet self-heal: clear expired cooldowns, prune ghost profiles, sync Hive-Mind & auto-tune."""
        now = time.time() if now_ts is None else float(now_ts)
        recovered = 0
        pruned_ghosts = 0
        for k, e in list(self._profiles.items()):
            until = float(e.get("cooldown_until", 0.0) or 0.0)
            if 0.0 < until <= now:
                e["cooldown_until"] = 0.0
                e["cooldown_reason"] = ""
                e["error_streak"] = 0
                recovered += 1
                self._fleet_stats["auto_recoveries"] = int(self._fleet_stats.get("auto_recoveries", 0)) + 1
            # Prune inactive ghost profiles (>7 days old with 0 replies)
            if int(e.get("replies_ok", 0)) == 0 and (now - float(e.get("last_seen_ts", now))) > (7 * 86400.0):
                self._profiles.pop(k, None)
                pruned_ghosts += 1
        self.sync_hive_mind_dna()
        tuned = self.auto_tune_struggling_clones()
        self._fleet_stats["fleet_heals"] = int(self._fleet_stats.get("fleet_heals", 0)) + 1
        self._persist_fleet_state()
        return {
            "recovered_cooldowns": recovered,
            "pruned_ghosts": pruned_ghosts,
            "auto_tuned": tuned,
            "tracked": len(self._profiles),
        }

    def _load_persisted_state(self) -> None:
        try:
            from nexichat.database.cold_store import load_evolution_meta
            data = load_evolution_meta("clone_fleet_evolution")
            if isinstance(data, dict):
                if "auto_mode" in data:
                    self._auto_mode = bool(data["auto_mode"])
                if data.get("hive_mind_vibe"):
                    self._hive_mind_vibe = str(data["hive_mind_vibe"])[:40]
        except Exception:
            pass

    def _persist_fleet_state(self) -> None:
        try:
            from nexichat.database.cold_store import save_evolution_meta

            payload = {
                "auto_mode": self._auto_mode,
                "hive_mind_vibe": self._hive_mind_vibe,
                "fleet_stats": dict(self._fleet_stats),
                "updated_at": time.time(),
            }
            save_evolution_meta("clone_fleet_evolution", payload)
        except Exception:
            pass

    def compute_fleet_grade(self) -> str:
        if not self._profiles:
            return "N/A"
        avg_q = sum(float(e.get("quality_score", 85.0)) for e in self._profiles.values()) / max(1, len(self._profiles))
        if avg_q >= 88.0:
            return "A+"
        if avg_q >= 78.0:
            return "A"
        if avg_q >= 65.0:
            return "B"
        return "C"

    def format_fleet_evolve_report(self, *, bot_clones_live: int = 0, id_clones_live: int = 0, notice: str = "") -> str:
        rep = self.get_fleet_report()
        fs = rep.get("fleet_stats") or {}
        grade = self.compute_fleet_grade()
        clones = rep.get("clones") or []
        champ = max(clones, key=lambda c: (c["quality_score"], c["replies_ok"])) if clones else None
        champ_s = f"`{champ['kind'].upper()}:{champ['cid']}` (⭐ {champ['quality_score']}/100, Gen {self.get_clone_generation(champ['cid'], champ['kind'])})" if champ else "`warming up...`"
        note_line = f"\n✨ **{notice}**" if notice else ""
        return (
            "🧬 **Clone Fleet AUTO Self-Evolution & Hive-Mind Report**\n"
            "━━━━━━━━━━━━━━━━━━━━━\n"
            f"⚙️ **Fleet AUTO Mode:** `{'AUTO (ON)' if self._auto_mode else 'MANUAL (OFF)'}` | **Grade:** `{grade}`\n"
            f"🤖 **Live Fleet:** `Bots={bot_clones_live}` • `ID Clones={id_clones_live}` • `Tracked={rep['tracked_clones']}`\n"
            f"🧠 **Hive-Mind DNA Vibe:** `{self._hive_mind_vibe}` (Syncs: `{fs.get('hive_syncs', 0)}` • Lessons: `{fs.get('cross_clone_lessons', 0)}`)\n"
            f"🏆 **Fleet Champion:** {champ_s}\n"
            f"🩺 **Self-Healing:** `Zombies={fs.get('zombies_recovered', 0)}` • `Auto-Tuned={fs.get('auto_tunes', 0)}` • `Heals={fs.get('fleet_heals', 0)}`"
            f"{note_line}"
        )

    def reset(self) -> None:
        self._profiles.clear()
        for k in self._fleet_stats:
            self._fleet_stats[k] = 0


clone_brain = CloneFleetBrain()
