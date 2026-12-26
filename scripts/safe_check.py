"""One-command pre-deploy safety check for amritraj78/chatbot (S5-1 / S5-2 / T5-11 / T5-12).

Runs shell syntax checks, temp-dir compileall (no repo __pycache__), pinned Ruff lint,
secret scan, CI-dummy unittest suite, bare TESTING=1 suite, and foreign-CWD check.

Usage:
    python3 scripts/safe_check.py           # full CI-parity check
    python3 scripts/safe_check.py --quick   # single-pass CI-dummy check (partial)
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
REQUIRED_RUFF_VERSION = "0.17.8"

CI_DUMMY_ENV: dict[str, str] = {
    "TESTING": "1",
    "NEXICHAT_SKIP_DOTENV": "1",
    "NEXICHAT_NO_DOTENV": "1",
    "PYTHONNOUSERSITE": "1",
    "BOT_TOKEN": "123456:test_placeholder_bot_token_for_ci_only",
    "OWNER_ID": "100000001",
    "API_ID": "1234567",
    "API_HASH": "0123456789abcdef0123456789abcdef",
    "CLONE_SECRET_KEY": "ci_test_clone_secret_key_only_not_for_production",
    "TG_DB_HMAC_KEY": "ci_test_tg_db_hmac_key_only_not_for_production",
}

BARE_TEST_ENV: dict[str, str] = {
    "TESTING": "1",
    "NEXICHAT_SKIP_DOTENV": "1",
    "NEXICHAT_NO_DOTENV": "1",
    "PYTHONNOUSERSITE": "1",
}

# T5-12: PYTHONPATH and HOME are intentionally excluded to prevent sitecustomize/user-site injection.
# W5-1: TZ, PYTHONHASHSEED, and LC_ALL are excluded from parent copy so pinned determinism cannot be silently overridden.
_SAFE_SYSTEM_ENV_ALLOWLIST = (
    "PATH",
    "USER",
    "LANG",
    "TMPDIR",
    "TEMP",
    "TMP",
    "TERM",
    "SYSTEMROOT",
)


def _isolated_test_env(
    parent_env: dict[str, str] | None = None,
    *,
    bare: bool = False,
    unpinned: bool = False,
) -> dict[str, str]:
    """Build test env by strict allowlist so NO real credentials, PYTHONPATH, or HOME survive."""
    src = os.environ if parent_env is None else parent_env
    env: dict[str, str] = {}
    for k in _SAFE_SYSTEM_ENV_ALLOWLIST:
        if k in src:
            env[k] = src[k]
    env.update(BARE_TEST_ENV if bare else CI_DUMMY_ENV)
    if unpinned:
        env["PYTHONHASHSEED"] = src.get("PYTHONHASHSEED", "random")
        env["TZ"] = src.get("TZ", "Asia/Kolkata")
        env["LC_ALL"] = src.get("LC_ALL", "C.UTF-8")
    else:
        env["PYTHONHASHSEED"] = "0"
        env["TZ"] = "Asia/Kolkata"
        env["LC_ALL"] = "C.UTF-8"
    return env


def _check_python_version(min_ver: tuple[int, int] = (3, 11)) -> bool:
    if sys.version_info < min_ver:
        print(f"\n[FAIL]  Python >={min_ver[0]}.{min_ver[1]} required; found {sys.version.split()[0]}.")
        return False
    print(f"\n[PASS]  Python version check ({sys.version.split()[0]} >= {min_ver[0]}.{min_ver[1]})")
    return True


def _detect_missing_runtime_deps() -> list[str]:
    """Report core runtime packages missing in this env (stubbed by tests/mock_helper.py)."""
    missing: list[str] = []
    for mod_name in ("pyrogram", "motor", "pymongo", "flask"):
        try:
            __import__(mod_name)
        except Exception:
            missing.append(mod_name)
    return missing


def _check_ruff_version(env: dict[str, str], expected: str = REQUIRED_RUFF_VERSION) -> bool:
    ruff_bin = shutil.which("ruff", path=env.get("PATH"))
    if not ruff_bin:
        print("\n[FAIL]  LINT SKIPPED — NOT SAFE: 'ruff' is not installed on PATH.")
        return False
    try:
        proc = subprocess.run(
            [ruff_bin, "--version"],
            env=env,
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError) as exc:
        print(f"\n[FAIL]  Ruff version check failed ({exc})")
        return False
    out = (proc.stdout or proc.stderr or "").strip()
    m = re.search(r"(\d+\.\d+\.\d+)", out)
    actual = m.group(1) if m else ""
    if proc.returncode != 0 or actual != expected:
        print(f"\n[FAIL]  Ruff version mismatch: found '{out}', expected '{expected}'")
        return False
    print(f"\n[PASS]  Ruff version pinned check ({actual})")
    return True


def _run(
    label: str,
    cmd: list[str],
    *,
    env: dict[str, str],
    cwd: Path | str = REPO_ROOT,
    timeout_s: int = 300,
) -> bool:
    print(f"\n[CHECK] {label}...")
    try:
        proc = subprocess.run(cmd, env=env, cwd=str(cwd), timeout=timeout_s, check=False)
    except subprocess.TimeoutExpired:
        print(f"[FAIL]  {label} (timed out after {timeout_s}s)")
        return False
    except (FileNotFoundError, OSError) as exc:
        print(f"[FAIL]  {label} (command unavailable: {exc})")
        return False
    if proc.returncode == 0:
        print(f"[PASS]  {label}")
        return True
    print(f"[FAIL]  {label} (exit={proc.returncode})")
    return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Pre-deploy safety check for amritraj78/chatbot.")
    parser.add_argument("--quick", action="store_true", help="Skip bare-env and foreign-CWD suite passes (partial check).")
    parser.add_argument("--unpinned", action="store_true", help="Opt-in: inherit TZ/LC_ALL/PYTHONHASHSEED instead of deterministic pins.")
    args = parser.parse_args(argv)

    env = _isolated_test_env(bare=False, unpinned=args.unpinned)
    bare_env = _isolated_test_env(bare=True, unpinned=args.unpinned)
    print(f"[INFO]  Deterministic env: PYTHONHASHSEED={env['PYTHONHASHSEED']} TZ={env['TZ']} LC_ALL={env['LC_ALL']}")

    ok_py = _check_python_version((3, 11))
    missing_deps = _detect_missing_runtime_deps()
    if missing_deps:
        print(f"[INFO]  Runtime deps not installed in this venv (stubbed in unit tests): {', '.join(missing_deps)}")

    ok_bash = all(
        _run(f"Shell Syntax Check ({sh_file})", ["bash", "-n", sh_file], env=env, timeout_s=30)
        for sh_file in ("start", "scripts/manage.sh")
    )

    with tempfile.TemporaryDirectory(prefix="nexichat_pyc_") as pyc_dir:
        compile_env = dict(env)
        compile_env["PYTHONPYCACHEPREFIX"] = pyc_dir
        ok_compile = _run(
            "Python Syntax Check (temp pycache, nexichat, tests, config, scripts)",
            [sys.executable, "-m", "compileall", "-q", "nexichat", "tests", "config.py", "scripts"],
            env=compile_env,
            timeout_s=60,
        )

    ok_ruff = _check_ruff_version(env) and _run(
        "Canonical Ruff Lint Check (pyproject.toml)",
        ["ruff", "check", "nexichat", "tests", "config.py", "scripts"],
        env=env,
        timeout_s=60,
    ) and _run(
        "Ruff S110 Check (web/clones)",
        ["ruff", "check", "--select", "S110", "nexichat/web", "nexichat/clones", "nexichat/modules/clones", "nexichat/mplugin/clones"],
        env=env,
        timeout_s=60,
    )

    ok_secrets = _run(
        "Repository Secret Scan",
        [sys.executable, str(REPO_ROOT / "scripts" / "secret_scan.py"), str(REPO_ROOT)],
        env=env,
        timeout_s=60,
    )

    ok_docs = _run(
        "Documentation Path Check",
        [sys.executable, str(REPO_ROOT / "scripts" / "docs_check.py")],
        env=env,
        timeout_s=60,
    )

    ok_tests = _run(
        "Full Automated Test Suite (CI Dummy Env)",
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_*.py"],
        env=env,
        timeout_s=300,
    )

    ok_bare = True
    ok_cwd = True
    if not args.quick:
        ok_bare = _run(
            "Full Automated Test Suite (Bare TESTING=1 Env)",
            [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", ".", "-p", "test_*.py"],
            env=bare_env,
            timeout_s=300,
        )
        with tempfile.TemporaryDirectory(prefix="nexichat_cwd_") as tmp_cwd:
            ok_cwd = _run(
                "Full Automated Test Suite (Foreign Empty CWD)",
                [
                    sys.executable,
                    "-m",
                    "unittest",
                    "discover",
                    "-s",
                    str(REPO_ROOT / "tests"),
                    "-t",
                    str(REPO_ROOT),
                    "-p",
                    "test_*.py",
                ],
                env=bare_env,
                cwd=tmp_cwd,
                timeout_s=300,
            )

    if ok_py and ok_bash and ok_compile and ok_ruff and ok_secrets and ok_docs and ok_tests and ok_bare and ok_cwd:
        if args.quick:
            print("\n✅ QUICK CHECK PASSED (bash -n, compileall, pinned ruff, secret_scan, CI-dummy suite; bare-env & CWD skipped).")
        else:
            print("\n✅ FULL LOCAL CI-PARITY CHECK PASSED — SAFE TO DEPLOY ON KOYEB (bash -n, compileall, pinned ruff, secret_scan, CI-dummy + bare + foreign-CWD suites).")
        return 0
    print("\n❌ SOME CHECKS FAILED — DO NOT DEPLOY YET.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
