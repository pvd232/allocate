"""The existing test suite enforces every declared CLI name and documented option."""

import subprocess
import sys
import unittest
from pathlib import Path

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
