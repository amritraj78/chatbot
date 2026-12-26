import pathlib
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


class TestWave14CITooling(unittest.TestCase):
    def test_t5_3_per_file_bash_syntax_check_catches_error_in_second_file(self):
        """T5-3: Per-file bash -n loop catches a syntax error planted in the SECOND shell script."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_p = pathlib.Path(tmp)
            first = tmp_p / "start"
            second = tmp_p / "manage.sh"
            first.write_text("#!/usr/bin/env bash\necho ok\n", encoding="utf-8")
            second.write_text("#!/usr/bin/env bash\nif true; then\n  echo broken\n", encoding="utf-8")

            # Naive `bash -n first second` misses errors in `second`!
            # The CI per-file loop MUST fail when `second` has a syntax error.
            proc = subprocess.run(
                ["bash", "-c", f'for f in "{first}" "{second}"; do bash -n "$f" || exit 1; done'],
                capture_output=True,
                text=True,
                check=False,
                timeout=30,
            )
            self.assertNotEqual(proc.returncode, 0, "Per-file bash -n loop must catch syntax error in second file")

            # Verify CI workflow uses per-file loop (not `bash -n start scripts/manage.sh`)
            ci_txt = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
            self.assertIn('for f in start scripts/manage.sh; do bash -n "$f"; done', ci_txt)

    def test_u5_13_safe_check_enforces_python_311_and_pinned_ruff(self):
        """U5-13: safe_check checks Python >= 3.11 and pinned Ruff 0.17.8."""
        from scripts import safe_check

        self.assertTrue(safe_check._check_python_version((3, 11)))
        with patch.object(sys, "version_info", (3, 10, 0, "final", 0)):
            self.assertFalse(safe_check._check_python_version((3, 11)))

        self.assertEqual(safe_check.REQUIRED_RUFF_VERSION, "0.17.8")

    def test_v5_1_docs_check_passes_and_is_wired_into_ci_and_safe_check(self):
        """V5-1: docs_check.py passes with 0 broken references and is wired into CI + safe_check."""
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "docs_check.py")],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, f"docs_check failed: {proc.stdout}\n{proc.stderr}")

        ci_txt = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        sc_txt = (REPO_ROOT / "scripts" / "safe_check.py").read_text(encoding="utf-8")
        self.assertIn("docs_check.py", ci_txt)
        self.assertIn("docs_check.py", sc_txt)

    def test_n5_2_r5_2_t5_5_ci_hardening_and_cwd_independent_full_suite(self):
        """N5-2/R5-2/T5-5: CI has read-only perms, persist-credentials: false, pip-audit, full CWD suite, random hashseed."""
        ci_txt = (REPO_ROOT / ".github" / "workflows" / "tests.yml").read_text(encoding="utf-8")
        self.assertIn("permissions:\n  contents: read", ci_txt)
        self.assertIn("persist-credentials: false", ci_txt)
        self.assertIn("pip-audit", ci_txt)
        self.assertIn('PYTHONHASHSEED: "random"', ci_txt)
        self.assertIn('cd /tmp && python -m unittest discover -s "$GITHUB_WORKSPACE/tests" -t "$GITHUB_WORKSPACE" -p "test_*.py"', ci_txt)


if __name__ == "__main__":
    unittest.main()
