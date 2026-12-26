"""NexiCore v4.0 — Fault-Isolated Micro-Kernel Brain Pipeline."""

from __future__ import annotations

import dataclasses
import inspect
import logging
import os
import time
from typing import Any, Dict, List, Optional

from nexichat.brain.contracts import BrainStageSpec, BrainTurnInput, BrainTurnOutput

logger = logging.getLogger(__name__)
MAX_PIPELINE_TEXT_CHARS = 4000
_CLAIMED_SPEC_IDS: set[int] = set()
VALID_BRAIN_PHASES = frozenset({"pre_reply", "offline_recall", "post_reply"})


def _read_disabled_stages() -> set[str]:
    raw = os.getenv("NEXI_DISABLE_STAGES", "")
    return {s.strip().lower() for s in str(raw).split(",") if s.strip()}


class NexiBrainPipeline:
    """Modular, fault-isolated orchestrator for pre-reply, offline recall, and post-reply stages."""

    VERSION = "4.0.0"

    def __init__(self, quarantine_cooldown_s: float = 300.0) -> None:
        self._stages: Dict[str, BrainStageSpec] = {}
        self._order: List[str] = []
        self._quarantine_cooldown_s = max(1.0, float(quarantine_cooldown_s))
        self._quarantine_until: Dict[str, float] = {}

    def register_stage(self, spec: BrainStageSpec) -> None:
        phase = str(getattr(spec, "phase", "") or "").strip()
        if phase not in VALID_BRAIN_PHASES:
            raise ValueError(
                f"Invalid brain stage phase '{phase}' for stage '{getattr(spec, 'name', '')}'; "
                f"expected one of {sorted(VALID_BRAIN_PHASES)}"
            )
        key = spec.name.strip().lower()
        if dataclasses.is_dataclass(spec) and id(spec) in _CLAIMED_SPEC_IDS:
            spec = dataclasses.replace(spec)
        _CLAIMED_SPEC_IDS.add(id(spec))
        self._stages[key] = spec
        if key not in self._order:
            self._order.append(key)

    def unquarantine_stage(self, name: str) -> bool:
        key = name.strip().lower()
        spec = self._stages.get(key)
        if spec is None:
            return False
        spec.quarantined = False
        spec.consecutive_errors = 0
        spec.last_error = ""
        self._quarantine_until.pop(key, None)
        return True

    def _can_run(self, spec: BrainStageSpec, disabled_env: set[str]) -> bool:
        key = spec.name.strip().lower()
        if not spec.enabled or key in disabled_env:
            return False
        if spec.quarantined:
            until = self._quarantine_until.get(key, 0.0)
            if until <= 0.0 or time.monotonic() < until:
                return False
        return True

    def _invoke_safe(self, spec: BrainStageSpec, *args: Any, **kwargs: Any) -> Any:
        key = spec.name.strip().lower()
        try:
            res = spec.handler(*args, **kwargs)
            if inspect.isawaitable(res):
                if inspect.iscoroutine(res):
                    res.close()
                elif hasattr(res, "cancel"):
                    try:
                        res.cancel()
                    except Exception:
                        pass
                raise RuntimeError(f"Sync brain stage '{spec.name}' returned awaitable ({type(res).__name__})")
            spec.consecutive_errors = 0
            if spec.quarantined:
                spec.quarantined = False
                spec.last_error = ""
                self._quarantine_until.pop(key, None)
            return res
        except Exception as ex:
            spec.consecutive_errors += 1
            spec.last_error = f"{type(ex).__name__}: {str(ex)[:120]}"
            if spec.consecutive_errors >= max(1, int(spec.max_consecutive_errors)):
                spec.quarantined = True
                self._quarantine_until[key] = time.monotonic() + self._quarantine_cooldown_s
                logger.warning(
                    "NexiBrainPipeline isolated faulty stage '%s' after %d errors (%s).",
                    spec.name, spec.consecutive_errors, spec.last_error,
                )
            return None

    def _normalize_turn_text(self, turn: BrainTurnInput) -> None:
        if isinstance(getattr(turn, "user_text", None), str) and len(turn.user_text) > MAX_PIPELINE_TEXT_CHARS:
            turn.user_text = turn.user_text[:MAX_PIPELINE_TEXT_CHARS]

    def run_pre_reply(self, turn: BrainTurnInput) -> BrainTurnOutput:
        self._normalize_turn_text(turn)
        out = BrainTurnOutput()
        disabled = _read_disabled_stages()
        for key in self._order:
            spec = self._stages[key]
            if spec.phase != "pre_reply":
                continue
            if not self._can_run(spec, disabled):
                out.stages_skipped.append(spec.name)
                continue
            self._invoke_safe(spec, turn, out)
            (out.stages_skipped if spec.quarantined else out.stages_executed).append(spec.name)
        return out

    def run_offline_recall(self, turn: BrainTurnInput) -> Optional[str]:
        self._normalize_turn_text(turn)
        disabled = _read_disabled_stages()
        for key in self._order:
            spec = self._stages[key]
            if spec.phase != "offline_recall" or not self._can_run(spec, disabled):
                continue
            cand = self._invoke_safe(spec, turn)
            if isinstance(cand, str) and cand.strip():
                return cand.strip()
        return None

    def run_post_reply(self, turn: BrainTurnInput, final_reply: str, *, is_online_ai: bool = False) -> None:
        self._normalize_turn_text(turn)
        if not final_reply:
            return
        disabled = _read_disabled_stages()
        for key in self._order:
            spec = self._stages[key]
            if spec.phase != "post_reply" or not self._can_run(spec, disabled):
                continue
            self._invoke_safe(spec, turn, final_reply, is_online_ai)

    def get_snapshot(self) -> Dict[str, Any]:
        disabled = _read_disabled_stages()
        stages = [self._stages[k].to_status() for k in self._order]
        quarantined = [s["name"] for s in stages if s["quarantined"]]
        runnable = [s["name"] for s in stages if s["enabled"] and not s["quarantined"] and s["name"].lower() not in disabled]
        return {
            "version": self.VERSION,
            "architecture": "fault_isolated_microkernel_pipeline",
            "total_stages": len(stages),
            "runnable_stages": len(runnable),
            "quarantined_stages": quarantined,
            "env_disabled_stages": sorted(disabled),
            "stages": stages,
        }
