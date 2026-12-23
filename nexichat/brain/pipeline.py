"""NexiCore v4.0 — Fault-Isolated Micro-Kernel Brain Pipeline.

Architectural Guarantee:
1. Loose Coupling: Each intelligence feature registers as an independent BrainStageSpec.
2. Automatic Fault Quarantine: If a manual edit breaks 1 stage, that stage is isolated
   after consecutive errors while the rest of the bot continues running with 0 crashes.
3. No-Code Kill Switch: Any stage can be disabled instantly via `NEXI_DISABLE_STAGES`
   in Koyeb Environment Variables without editing a single line of code.
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Dict, List, Optional

from nexichat.brain.contracts import BrainStageSpec, BrainTurnInput, BrainTurnOutput

logger = logging.getLogger(__name__)


def _read_disabled_stages() -> set[str]:
    raw = os.getenv("NEXI_DISABLE_STAGES", "")
    return {s.strip().lower() for s in str(raw).split(",") if s.strip()}


MAX_PIPELINE_TEXT_CHARS = 4000


class NexiBrainPipeline:
    """Modular, fault-isolated orchestrator for pre-reply analysis, offline recall, and post-reply learning."""

    VERSION = "4.0.0"

    def __init__(self, quarantine_cooldown_s: float = 300.0) -> None:
        self._stages: Dict[str, BrainStageSpec] = {}
        self._order: List[str] = []
        self._quarantine_cooldown_s = max(1.0, float(quarantine_cooldown_s))
        self._quarantine_until: Dict[str, float] = {}

    def register_stage(self, spec: BrainStageSpec) -> None:
        key = spec.name.strip().lower()
        self._stages[key] = spec
        if key not in self._order:
            self._order.append(key)

    def unquarantine_stage(self, name: str) -> bool:
        spec = self._stages.get(name.strip().lower())
        if spec is None:
            return False
        spec.quarantined = False
        spec.consecutive_errors = 0
        spec.last_error = ""
        self._quarantine_until.pop(name.strip().lower(), None)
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
                    "NexiBrainPipeline isolated faulty stage '%s' after %d errors (%s) — bot stays healthy.",
                    spec.name,
                    spec.consecutive_errors,
                    spec.last_error,
                )
            return None

    def run_pre_reply(self, turn: BrainTurnInput) -> BrainTurnOutput:
        """Execute all enabled pre-reply analysis stages safely (zero crash guarantee)."""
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
            if not spec.quarantined:
                out.stages_executed.append(spec.name)
            else:
                out.stages_skipped.append(spec.name)
        return out

    def run_offline_recall(self, turn: BrainTurnInput) -> Optional[str]:
        """Run isolated offline recall stages in priority order until a safe accurate reply is found."""
        disabled = _read_disabled_stages()
        for key in self._order:
            spec = self._stages[key]
            if spec.phase != "offline_recall":
                continue
            if not self._can_run(spec, disabled):
                continue
            cand = self._invoke_safe(spec, turn)
            if isinstance(cand, str) and cand.strip():
                return cand.strip()
        return None

    def run_post_reply(self, turn: BrainTurnInput, final_reply: str, *, is_online_ai: bool = False) -> None:
        """Run isolated post-reply learning & cooldown-lock stages safely."""
        if not final_reply:
            return
        disabled = _read_disabled_stages()
        for key in self._order:
            spec = self._stages[key]
            if spec.phase != "post_reply":
                continue
            if not self._can_run(spec, disabled):
                continue
            self._invoke_safe(spec, turn, final_reply, is_online_ai)

    def get_snapshot(self) -> Dict[str, Any]:
        disabled = _read_disabled_stages()
        stages = [self._stages[k].to_status() for k in self._order]
        quarantined = [s["name"] for s in stages if s["quarantined"]]
        return {
            "version": self.VERSION,
            "architecture": "fault_isolated_microkernel_pipeline",
            "total_stages": len(stages),
            "quarantined_stages": quarantined,
            "env_disabled_stages": sorted(disabled),
            "stages": stages,
        }
