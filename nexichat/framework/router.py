"""NexiCore v2.0 — Declarative Command Catalog & Unified Main/Clone Router."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


@dataclass
class CommandSpec:
    """Declarative specification for a bot command shared across Main & Clone layers."""

    name: str
    category: str = "general"
    description: str = ""
    aliases: List[str] = field(default_factory=list)
    owner_only: bool = False
    rate_limit_s: float = 0.0
    plugin: str = "core"


class CommandRouter:
    """Central catalog of declarative commands for help menus, BotCommand sync & telemetry."""

    def __init__(self) -> None:
        self._specs: Dict[str, CommandSpec] = {}
        self._alias_map: Dict[str, str] = {}

    def register_spec(self, spec: CommandSpec) -> CommandSpec:
        primary = str(spec.name).strip().lstrip("/").lower()
        spec.name = primary
        self._specs[primary] = spec
        for alias in spec.aliases:
            clean_a = str(alias).strip().lstrip("/").lower()
            if clean_a:
                self._alias_map[clean_a] = primary
        return spec

    def get_spec(self, name: str) -> Optional[CommandSpec]:
        key = str(name).strip().lstrip("/").lower()
        if key in self._specs:
            return self._specs[key]
        canonical = self._alias_map.get(key)
        return self._specs.get(canonical) if canonical else None

    def list_by_category(self) -> Dict[str, List[CommandSpec]]:
        grouped: Dict[str, List[CommandSpec]] = {}
        for spec in sorted(self._specs.values(), key=lambda s: (s.category, s.name)):
            grouped.setdefault(spec.category, []).append(spec)
        return grouped

    def build_bot_commands_manifest(self) -> List[Dict[str, str]]:
        """Return ordered [{command, description}] entries suitable for Telegram set_bot_commands."""
        return [
            {"command": s.name, "description": (s.description or f"/{s.name} command")[:256]}
            for s in sorted(self._specs.values(), key=lambda x: (x.category, x.name))
            if s.name
        ]

    def get_snapshot(self) -> Dict[str, Any]:
        by_cat = self.list_by_category()
        return {
            "total_commands": len(self._specs),
            "total_aliases": len(self._alias_map),
            "categories": {k: len(v) for k, v in by_cat.items()},
        }


command_router = CommandRouter()
