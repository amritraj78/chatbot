"""NexiCore v2.0 — Zero-Lag Event-Loop Monitor & Low-vCPU GC Optimizer."""

from __future__ import annotations

import asyncio
import gc
import time
from typing import Any, Dict

_GC_TUNED: bool = False
_LAST_LAG_MS: float = 0.0
_MAX_LAG_MS: float = 0.0
_SAMPLES: int = 0


def tune_gc_for_low_vcpu() -> Dict[str, Any]:
    """Tune Python cyclic GC thresholds for 0.1 vCPU / 512 MB containers to reduce micro-stutters."""
    global _GC_TUNED
    prev = gc.get_threshold()
    target = (900, 15, 15)
    try:
        gc.set_threshold(*target)
        _GC_TUNED = True
    except Exception:
        pass
    return {
        "tuned": _GC_TUNED,
        "previous_threshold": prev,
        "current_threshold": gc.get_threshold(),
    }


async def measure_event_loop_lag_ms(probe_sleep_s: float = 0.005) -> float:
    """Measure real asyncio event-loop scheduling delay in milliseconds."""
    global _LAST_LAG_MS, _MAX_LAG_MS, _SAMPLES
    delay = max(0.001, float(probe_sleep_s))
    t0 = time.perf_counter()
    await asyncio.sleep(delay)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    lag_ms = round(max(0.0, elapsed_ms - (delay * 1000.0)), 2)
    _LAST_LAG_MS = lag_ms
    if lag_ms > _MAX_LAG_MS:
        _MAX_LAG_MS = lag_ms
    _SAMPLES += 1
    return lag_ms


def get_performance_snapshot() -> Dict[str, Any]:
    """Return compact runtime performance & GC telemetry for /health and diagnostics."""
    return {
        "gc_tuned": _GC_TUNED,
        "gc_threshold": list(gc.get_threshold()),
        "last_loop_lag_ms": _LAST_LAG_MS,
        "max_loop_lag_ms": _MAX_LAG_MS,
        "lag_samples": _SAMPLES,
    }
