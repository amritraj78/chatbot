"""NexiCore Framework — Unified Auto-Discovery Plugin Registry."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List, Optional

from nexichat.framework.plugin_base import NexiPlugin, PluginMeta, PluginState

logger = logging.getLogger("nexichat.framework.registry")


class PluginRegistry:
    """Central registry for both native NexiPlugin instances and auto-discovered legacy modules."""

    def __init__(self) -> None:
        self._plugins: Dict[str, NexiPlugin] = {}
        self._discovered: bool = False

    def register(self, plugin: NexiPlugin, *, replace: bool = True) -> NexiPlugin:
        """Register a NexiPlugin instance."""
        if not replace and plugin.name in self._plugins:
            return self._plugins[plugin.name]
        self._plugins[plugin.name] = plugin
        return plugin

    def unregister(self, name: str) -> bool:
        return self._plugins.pop(str(name), None) is not None

    def get_plugin(self, name: str) -> Optional[NexiPlugin]:
        return self._plugins.get(str(name))

    def list_plugins(self, *, category: Optional[str] = None) -> List[NexiPlugin]:
        items = list(self._plugins.values())
        if category:
            items = [p for p in items if p.meta.category == category]
        return sorted(items, key=lambda p: (p.meta.category, p.meta.name))

    def enable_plugin(self, name: str) -> bool:
        plug = self._plugins.get(str(name))
        if plug is None:
            return False
        plug.meta.enabled = True
        plug.state = PluginState.ACTIVE
        return True

    def disable_plugin(self, name: str) -> bool:
        plug = self._plugins.get(str(name))
        if plug is None:
            return False
        plug.meta.enabled = False
        plug.state = PluginState.DISABLED
        return True

    def discover_builtin_modules(self, *, force: bool = False) -> int:
        """Scan nexichat/modules/* and nexichat/mplugin/* without heavy imports to populate unified inventory."""
        if self._discovered and not force:
            return len(self._plugins)

        pkg_root = Path(__file__).resolve().parent.parent
        discovered_count = 0
        for layer in ("modules", "mplugin"):
            layer_dir = pkg_root / layer
            if not layer_dir.is_dir():
                continue
            for py_file in sorted(layer_dir.rglob("*.py")):
                if py_file.name.startswith("_"):
                    continue
                rel = py_file.relative_to(layer_dir)
                category = rel.parts[0] if len(rel.parts) > 1 else "root"
                plugin_name = f"{layer}.{'.'.join(rel.with_suffix('').parts)}"
                if plugin_name in self._plugins:
                    continue
                meta = PluginMeta(
                    name=plugin_name,
                    version="1.0.0",
                    category=f"{layer}/{category}",
                    description=f"Auto-discovered {layer} plugin ({rel.as_posix()})",
                    auto_heal=True,
                    enabled=True,
                    is_legacy=True,
                    module_path=f"nexichat.{plugin_name}",
                )
                self._plugins[plugin_name] = NexiPlugin(meta)
                discovered_count += 1

        self._discovered = True
        return discovered_count

    def run_plugin_health_audit(self) -> Dict[str, Any]:
        """Audit all registered plugins and summarize active, degraded, quarantined, and disabled counts."""
        counts = {"active": 0, "disabled": 0, "degraded": 0, "quarantined": 0, "registered": 0}
        unhealthy: List[str] = []
        for plug in self._plugins.values():
            st = plug.state.value
            counts[st] = counts.get(st, 0) + 1
            if plug.state in (PluginState.DEGRADED, PluginState.QUARANTINED):
                unhealthy.append(plug.name)
        return {
            "total": len(self._plugins),
            "counts": counts,
            "unhealthy": unhealthy,
        }

    def run_all_plugin_heals(self) -> Dict[str, Any]:
        """Run self_heal() across every degraded or quarantined plugin."""
        healed_names: List[str] = []
        for plug in self._plugins.values():
            if plug.state in (PluginState.DEGRADED, PluginState.QUARANTINED):
                res = plug.self_heal()
                if res.get("healed"):
                    healed_names.append(plug.name)
        return {
            "healed_count": len(healed_names),
            "healed_plugins": healed_names,
            "total_plugins": len(self._plugins),
        }

    def get_registry_snapshot(self) -> Dict[str, Any]:
        audit = self.run_plugin_health_audit()
        categories: Dict[str, int] = {}
        for plug in self._plugins.values():
            categories[plug.meta.category] = categories.get(plug.meta.category, 0) + 1
        return {
            "discovered": self._discovered,
            "total_plugins": audit["total"],
            "active": audit["counts"].get("active", 0),
            "degraded": audit["counts"].get("degraded", 0),
            "quarantined": audit["counts"].get("quarantined", 0),
            "disabled": audit["counts"].get("disabled", 0),
            "categories": categories,
        }


plugin_registry = PluginRegistry()
