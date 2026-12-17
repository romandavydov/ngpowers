#!/usr/bin/env python3
"""Tests for 1-to-1 EN/RU bilingual documentation parity and demo assets."""

import json
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from ngpowers.specs import doc_parity


class TestDocsBilingualParity(unittest.TestCase):
    def test_repository_bilingual_docs_have_full_1_to_1_parity(self):
        report = doc_parity.audit_bilingual_docs(str(ROOT), run_slop_check=True)
        self.assertTrue(report["passed"], f"Bilingual doc parity errors: {report['errors']}")
        self.assertGreaterEqual(report["pairs_checked"], 14)

    def test_cli_check_doc_slop_parity_flag(self):
        cp = subprocess.run(
            [sys.executable, "-m", "ngpowers", "check-doc-slop", "--parity", "--json"],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertEqual(cp.returncode, 0, cp.stderr or cp.stdout)
        payload = json.loads(cp.stdout)
        self.assertTrue(payload["passed"])
        self.assertGreaterEqual(payload["pairs_checked"], 14)

    def test_demo_assets_exist_and_are_valid(self):
        demo_dir = ROOT / "docs" / "demo"
        tape = demo_dir / "quickstart.tape"
        cast = demo_dir / "quickstart.cast"
        svg = demo_dir / "quickstart.svg"
        self.assertTrue(tape.is_file())
        self.assertTrue(cast.is_file())
        self.assertTrue(svg.is_file())

        tape_txt = tape.read_text(encoding="utf-8")
        for token in ("ngpowers init", "ngpowers worktree spawn", "ngpowers context-slice", "ngpowers triage-go"):
            self.assertIn(token, tape_txt)

        cast_lines = cast.read_text(encoding="utf-8").splitlines()
        header = json.loads(cast_lines[0])
        self.assertEqual(header.get("version"), 2)
        cast_body = "".join(json.loads(ln)[2] for ln in cast_lines[1:] if ln.strip())
        for token in ("init", "worktree", "context-slice", "triage-go"):
            self.assertIn(token, cast_body)

        svg_txt = svg.read_text(encoding="utf-8")
        self.assertNotIn("<script", svg_txt.lower())
        ET.fromstring(svg_txt)

    def test_parity_auditor_catches_drift_and_orphans(self):
        with tempfile.TemporaryDirectory(prefix="ngp_parity_") as td:
            tmp = Path(td)
            (tmp / "docs" / "cases").mkdir(parents=True)
            (tmp / "README.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n"
                "# NGPowers (`v2.3.0`)\n\n"
                "## Install\n\n"
                "Run `ngpowers init --preset pdlc-lite` and check [Guide](docs/guide.md).\n",
                encoding="utf-8",
            )
            (tmp / "README.ru.md").write_text(
                "[English](README.md) | [Русский](README.ru.md)\n\n"
                "# NGPowers (`v2.3.0`)\n\n"
                "## Установка\n\n"
                "Выполните `ngpowers init --preset pdlc-lite` и откройте [Гайд](docs/guide.ru.md).\n",
                encoding="utf-8",
            )
            (tmp / "docs" / "guide.md").write_text(
                "[English](guide.md) | [Русский](guide.ru.md)\n\n# Guide\n\n## Usage\n\nRun `ngpowers doctor`.\n",
                encoding="utf-8",
            )
            (tmp / "docs" / "guide.ru.md").write_text(
                "[English](guide.md) | [Русский](guide.ru.md)\n\n# Гайд\n\n## Использование\n\nЗапустите `ngpowers doctor`.\n",
                encoding="utf-8",
            )

            clean_rep = doc_parity.audit_bilingual_docs(str(tmp), run_slop_check=True)
            self.assertTrue(clean_rep["passed"], clean_rep["errors"])

            # Introduce command, section, and link drift in RU
            (tmp / "docs" / "guide.ru.md").write_text(
                "# Гайд без переключателя\n\nЗапустите `ngpowers nonexistent` и смотрите [EN](../README.md).\n",
                encoding="utf-8",
            )
            bad_rep = doc_parity.audit_bilingual_docs(str(tmp), run_slop_check=True)
            self.assertFalse(bad_rep["passed"])
            joined = "\n".join(bad_rep["errors"])
            self.assertIn("switcher", joined)
            self.assertIn("H2 heading count mismatch", joined)
            self.assertIn("CLI command mismatch", joined)
            self.assertIn("RU doc links to EN target", joined)


if __name__ == "__main__":
    unittest.main()
