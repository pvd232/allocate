"""The existing test suite enforces every declared CLI name and documented option."""

import subprocess
import sys
import unittest
from pathlib import Path

from tools.check_cli_nomenclature import audit_preview

ROOT = Path(__file__).resolve().parents[1]


class NomenclatureTests(unittest.TestCase):
    def test_all_commands_options_help_docs_and_docstrings(self):
        result = subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "tools/check_cli_nomenclature.py"),
                "--check",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_preview_rejects_a_stale_installer_even_at_the_same_version(self):
        guide = (ROOT / "docs/first-worker.md").read_text()
        for change in ("@" + "a" * 40, "@other-branch", ""):
            with self.subTest(source=change):
                self.assertTrue(audit_preview(guide.replace("@main", change)))
        self.assertTrue(audit_preview(guide.replace("--reinstall ", "")))
        self.assertTrue(audit_preview(guide.replace("uv tool install", "uv tool list")))
