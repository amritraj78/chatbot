"""One-command non-coder pre-deploy safety check for amritraj78/chatbot.

Usage:
    python3 scripts/safe_check.py
"""

from __future__ import annotations

import os
import subprocess
import sys


def _run(label: str, cmd: list[str], *, env: dict[str, str] | None = None) -> bool:
    print(f"\n[CHECK] {label}...")
    proc = subprocess.run(cmd, env=env, check=False)
    if proc.returncode == 0:
        print(f"[PASS]  {label}")
        return True
    print(f"[FAIL]  {label} (exit={proc.returncode})")
    return False


def main() -> int:
    env = dict(os.environ)
    env["TESTING"] = "1"

    ok_compile = _run(
        "Python Syntax Check (nexichat)",
        [sys.executable, "-m", "compileall", "-q", "nexichat"],
        env=env,
    )
    ok_tests = _run(
        "Full Automated Test Suite",
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
        env=env,
    )

    if ok_compile and ok_tests:
        print("\n✅ ALL CHECKS PASSED — SAFE TO DEPLOY ON KOYEB!")
        return 0
    print("\n❌ SOME CHECKS FAILED — DO NOT DEPLOY YET (fix errors above first).")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
