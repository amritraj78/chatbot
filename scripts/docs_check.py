#!/usr/bin/env python3
"""Verify that repo file paths referenced in Markdown documentation actually exist (T5-17)."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Tuple

ROOT = Path(__file__).resolve().parent.parent

# Match backtick-quoted repo-relative file paths under tracked top-level directories
PATH_RE = re.compile(
    r"`((?:nexichat|scripts|\.github/workflows|docs|tests)/[A-Za-z0-9_.\-/]+\.(?:py|yml|yaml|md|sh|txt|json|toml))`"
)


def scan_docs(root: Path = ROOT) -> List[Tuple[str, str]]:
    """Return list of (doc_rel_path, missing_ref_path) for any dead path reference."""
    missing: List[Tuple[str, str]] = []
    md_files: List[Path] = sorted(root.glob("*.md"))
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        md_files.extend(sorted(docs_dir.rglob("*.md")))

    for md in md_files:
        try:
            text = md.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        rel_doc = str(md.relative_to(root))
        for match in PATH_RE.finditer(text):
            ref = match.group(1)
            # Ignore wildcard/placeholder patterns
            if "*" in ref or "<" in ref or "..." in ref:
                continue
            target = root / ref
            if not target.exists():
                missing.append((rel_doc, ref))
    return missing


def main(argv: List[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    root = Path(args[0]).resolve() if args else ROOT
    if not root.exists() or not root.is_dir():
        print(f"Usage: python3 scripts/docs_check.py [root_dir] (invalid directory: {root})", file=sys.stderr)
        return 2
    missing = scan_docs(root)
    if missing:
        for doc, ref in missing:
            print(f"[FAIL] {doc}: referenced path does not exist -> {ref}", file=sys.stderr)
        return 1
    print("Docs path check OK (0 broken references)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
