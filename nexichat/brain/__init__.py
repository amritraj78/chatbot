"""NexiCore v4.0 — Fault-Isolated Plug-and-Play Brain Micro-Kernel Package."""

from nexichat.brain.contracts import BrainStageSpec, BrainTurnInput, BrainTurnOutput
from nexichat.brain.pipeline import NexiBrainPipeline
from nexichat.brain.registry import (
    BRAIN_MODULE_MAP,
    build_default_brain_pipeline,
    nexi_brain_pipeline,
)

__all__ = [
    "BRAIN_MODULE_MAP",
    "BrainStageSpec",
    "BrainTurnInput",
    "BrainTurnOutput",
    "NexiBrainPipeline",
    "build_default_brain_pipeline",
    "nexi_brain_pipeline",
]
