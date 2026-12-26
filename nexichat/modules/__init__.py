"""Dynamic module loader for all categorized main bot command modules."""

from pathlib import Path

_CATEGORIES = ("chat", "admin", "clones", "system")


def __list_all_modules():
    base_dir = Path(__file__).parent
    all_modules = []
    for category in _CATEGORIES:
        cat_dir = base_dir / category
        if not cat_dir.is_dir():
            continue
        for mod_file in sorted(cat_dir.glob("*.py")):
            if mod_file.name == "__init__.py" or mod_file.name.startswith("_"):
                continue
            all_modules.append(f"{category}.{mod_file.stem}")
    return sorted(all_modules)


ALL_MODULES = __list_all_modules()
if not ALL_MODULES:
    raise RuntimeError("No modules discovered under nexichat/modules/")
__all__ = ["ALL_MODULES"]
