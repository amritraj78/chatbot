"""NexiCore v2.0 — 6-Layer Clean Architecture Manifest & Live Structural Auditor."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple


@dataclass(frozen=True)
class ArchitectureLayer:
    level: int
    code: str
    title: str
    packages: Tuple[str, ...]
    responsibility: str


CLEAN_ARCHITECTURE_LAYERS: Tuple[ArchitectureLayer, ...] = (
    ArchitectureLayer(
        level=0,
        code="L0",
        title="Core Utilities & Telegram Compat",
        packages=("utils",),
        responsibility="Pure helpers, fonts, secret redaction, bounded caches, safe Pyrogram/Kurigram wrappers.",
    ),
    ArchitectureLayer(
        level=1,
        code="L1",
        title="Persistence & 3-Tier Storage",
        packages=("database",),
        responsibility="Telegram Cloud DB, SQLite FTS5 cold store, MongoDB/RAM hot caches, user/chat models.",
    ),
    ArchitectureLayer(
        level=2,
        code="L2",
        title="AI & Cognitive Domain",
        packages=("ai",),
        responsibility="Multi-LLM failover engine, human realism, semantic memory, self-learning, scam shield.",
    ),
    ArchitectureLayer(
        level=3,
        code="L3",
        title="12-Pillar Autonomy & Self-Healing",
        packages=("healing",),
        responsibility="12-pillar auto-evolution hub, CPU-tuned watchdog, clone brain, API/userbot shields.",
    ),
    ArchitectureLayer(
        level=4,
        code="L4",
        title="NexiCore Structural Framework",
        packages=("framework", "clones", "userbot", "offline"),
        responsibility="DI container, lifecycle orchestrator, plugin base/registry, middleware, event bus, router.",
    ),
    ArchitectureLayer(
        level=5,
        code="L5",
        title="Presentation & Delivery Adapters",
        packages=("modules", "mplugin", "web", "integrations"),
        responsibility="Telegram Main Bot, Clone/Userbot plugins, Flask KeepAlive/MiniApp, Instagram userbot.",
    ),
)


def _count_py_files(base_dir: Path) -> int:
    if not base_dir.is_dir():
        return 0
    return sum(1 for p in base_dir.rglob("*.py") if "__pycache__" not in p.parts)


_ARCH_AUDIT_TTL_S: float = 60.0
_ARCH_AUDIT_CACHE: Dict[str, Any] = {}
_ARCH_AUDIT_TS: float = 0.0


def audit_codebase_architecture(*, force: bool = False) -> Dict[str, Any]:
    """Run a fast, cached (60s TTL) zero-import structural audit across all 6 Clean Architecture layers."""
    import time
    global _ARCH_AUDIT_CACHE, _ARCH_AUDIT_TS
    now = time.monotonic()
    if not force and _ARCH_AUDIT_CACHE and (now - _ARCH_AUDIT_TS) < _ARCH_AUDIT_TTL_S:
        return dict(_ARCH_AUDIT_CACHE)
    pkg_root = Path(__file__).resolve().parent.parent
    layers_report: List[Dict[str, Any]] = []
    total_files = 0

    for layer in CLEAN_ARCHITECTURE_LAYERS:
        count = sum(_count_py_files(pkg_root / p) for p in layer.packages)
        total_files += count
        layers_report.append(
            {
                "code": layer.code,
                "level": layer.level,
                "title": layer.title,
                "packages": list(layer.packages),
                "files": count,
            }
        )

    # Check Main (modules/) vs Clone (mplugin/) structural parity
    mod_dir = pkg_root / "modules"
    mp_dir = pkg_root / "mplugin"
    mod_rels = {
        p.relative_to(mod_dir).as_posix()
        for p in mod_dir.rglob("*.py")
        if not p.name.startswith("_") and "__pycache__" not in p.parts
    } if mod_dir.is_dir() else set()
    mp_rels = {
        p.relative_to(mp_dir).as_posix()
        for p in mp_dir.rglob("*.py")
        if not p.name.startswith("_") and "__pycache__" not in p.parts
    } if mp_dir.is_dir() else set()

    shared = mod_rels & mp_rels
    parity_pct = round((len(shared) / max(1, len(mod_rels))) * 100.0, 1)
    main_only = sorted(mod_rels - mp_rels)
    clone_only = sorted(mp_rels - mod_rels)

    grade = "A+" if parity_pct >= 85.0 and len(layers_report) == 6 else ("A" if parity_pct >= 70.0 else "B")
    result = {
        "framework_version": "2.0.0",
        "layers_count": len(layers_report),
        "total_layer_files": total_files,
        "layers": layers_report,
        "main_clone_parity_pct": parity_pct,
        "shared_plugins": len(shared),
        "main_only_plugins": main_only,
        "clone_only_plugins": clone_only,
        "structural_grade": grade,
    }
    _ARCH_AUDIT_CACHE = dict(result)
    _ARCH_AUDIT_TS = now
    return result
