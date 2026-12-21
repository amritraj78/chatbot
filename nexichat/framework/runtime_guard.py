"""NexiCore v3.0 — Unified Runtime Policy & Architectural Boundary Guard.

Centralizes immutable runtime invariants across Main Bot, Userbot, Clones, Offline Engine,
and Koyeb Free Tier (0.1 vCPU / 512 MB RAM) resource governance.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict


@dataclass(frozen=True)
class NexiCorePolicy:
    """Immutable codebase-wide runtime policy shared across bot, userbot, and clones."""

    version: str = "3.0.0"
    dm_quote_rate: float = 0.80
    group_quote_rate: float = 1.00
    burst_remerge_max_passes: int = 1
    stranger_privacy_strict: bool = True
    stranger_no_force_talk: bool = True
    trusted_family_curiosity: bool = True
    cross_context_group_dm: bool = True
    text_only_mode: bool = True
    koyeb_ram_soft_mb: int = 380
    koyeb_ram_hard_mb: int = 440

    def to_dict(self) -> Dict[str, Any]:
        return {
            "version": self.version,
            "dm_quote_rate": self.dm_quote_rate,
            "group_quote_rate": self.group_quote_rate,
            "burst_remerge_max_passes": self.burst_remerge_max_passes,
            "stranger_privacy_strict": self.stranger_privacy_strict,
            "stranger_no_force_talk": self.stranger_no_force_talk,
            "trusted_family_curiosity": self.trusted_family_curiosity,
            "cross_context_group_dm": self.cross_context_group_dm,
            "text_only_mode": self.text_only_mode,
            "koyeb_ram_soft_mb": self.koyeb_ram_soft_mb,
            "koyeb_ram_hard_mb": self.koyeb_ram_hard_mb,
        }


default_runtime_policy = NexiCorePolicy()
