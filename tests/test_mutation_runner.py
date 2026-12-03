import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "ngpowers-mutation-testing" / "scripts"))

import mutation_runner


class TestMutationRunner(unittest.TestCase):
    def test_discover_mutants_operators_and_exclusions(self):
        source = (
            "# Комментарий с кириллицей для проверки UTF-8 смещений\n"
            "def calc(x, flag):\n"
            "    print('debug', x > 0)\n"
            "    msg = 'a' + 'b'\n"
            "    if x >= 10 and not flag:\n"
            "        return x + 1\n"
            "    if x == 0:  # mutate: disable  # equivalent\n"
            "        return 0\n"
            "    return True\n"
            "\n"
            "if __name__ == '__main__':\n"
            "    calc(5, False)\n"
        )
        mutants = mutation_runner.discover_mutants(source, "sample.py")
        kinds = {m.kind for m in mutants}
        lines = {m.lineno for m in mutants}

        self.assertIn("compare_op", kinds)
        self.assertIn("bool_op", kinds)
        self.assertIn("negate_not", kinds)
        self.assertIn("bin_op", kinds)
        self.assertIn("bool_const", kinds)

        # Excluded: print() line 3, string concat line 4, mutate: disable line 7, __main__ lines 11-12
        self.assertNotIn(3, lines)
        self.assertNotIn(4, lines)
        self.assertNotIn(7, lines)
        self.assertNotIn(11, lines)
        self.assertNotIn(12, lines)

        # Every discovered mutant must produce valid compilable Python
        for m in mutants:
            mutated = mutation_runner.apply_mutant_to_source(source, m)
            compile(mutated, "sample.py", "exec")

    def test_discover_mutants_respects_allowed_lines(self):
        source = (
            "def f(a, b):\n"
            "    if a > 0:\n"
            "        return a + b\n"
            "    return False\n"
        )
        mutants = mutation_runner.discover_mutants(source, "f.py", allowed_lines={2})
        self.assertTrue(len(mutants) >= 1)
        self.assertTrue(all(m.lineno == 2 for m in mutants))

    def test_parse_git_diff_lines(self):
        diff = (
            "diff --git a/scripts/a.py b/scripts/a.py\n"
            "--- a/scripts/a.py\n"
            "+++ b/scripts/a.py\n"
            "@@ -10,0 +11,3 @@ def foo():\n"
            "+line1\n"
            "+line2\n"
            "+line3\n"
            "@@ -25 +28 @@ def bar():\n"
            "+single\n"
            "diff --git a/scripts/deleted.py b/scripts/deleted.py\n"
            "--- a/scripts/deleted.py\n"
            "+++ /dev/null\n"
            "@@ -1,5 +0,0 @@\n"
        )
        parsed = mutation_runner.parse_git_diff_lines(diff)
        self.assertEqual(parsed, {"scripts/a.py": {11, 12, 13, 28}})

    def test_compute_score_edge_cases(self):
        self.assertEqual(mutation_runner.compute_score(0, 0, 0), 100.0)
        self.assertEqual(mutation_runner.compute_score(3, 1, 1), 80.0)
        self.assertEqual(mutation_runner.compute_score(0, 0, 5), 0.0)

    def test_end_to_end_run_mutations_and_restore(self):
        with tempfile.TemporaryDirectory(prefix="ngp_mut_") as tmp:
            root = Path(tmp)
            (root / "tests").mkdir()
            target = root / "calc.py"
            original = (
                "def discount(amount):\n"
                "    if amount >= 100:\n"
                "        return amount - 10\n"
                "    return amount\n"
            )
            target.write_text(original, encoding="utf-8")

            # Deliberately weak test: tests 200 and 50, misses boundary 100 (>= vs > survives!)
            test_file = root / "tests" / "test_calc.py"
            test_file.write_text(
                "import sys, unittest\n"
                "from pathlib import Path\n"
                "sys.path.insert(0, str(Path(__file__).resolve().parent.parent))\n"
                "import calc\n"
                "class T(unittest.TestCase):\n"
                "    def test_basic(self):\n"
                "        self.assertEqual(calc.discount(200), 190)\n"
                "        self.assertEqual(calc.discount(50), 50)\n",
                encoding="utf-8",
            )

            summary = mutation_runner.run_mutations_for_file(
                project_root=str(root),
                target_rel="calc.py",
                test_files=["tests/test_calc.py"],
                min_timeout=5.0,
            )

            # Original file must be restored byte-for-byte
            self.assertEqual(target.read_text(encoding="utf-8"), original)
            # 2 mutants: (>= -> >) survives, (- -> +) killed
            self.assertEqual(summary.total, 2)
            self.assertEqual(summary.killed, 1)
            self.assertEqual(summary.survived, 1)
            self.assertEqual(summary.score, 50.0)
            self.assertEqual(summary.survived_mutants[0]["kind"], "compare_op")

            # Markdown report renders survived mutant details
            md = mutation_runner.format_markdown_report([summary], summary.score)
            self.assertIn("calc.py", md)
            self.assertIn("50.00%", md)
            self.assertIn("Survived Mutants", md)

            # Baseline save and ratchet regression check
            baseline_file = root / ".ngpowers" / "baseline.json"
            mutation_runner.save_baseline([summary], str(baseline_file))
            self.assertEqual(
                mutation_runner.check_baseline_regressions([summary], str(baseline_file), tolerance=0.0),
                [],
            )

            worse = mutation_runner.TargetSummary(
                file_path="calc.py",
                total=2,
                killed=0,
                survived=2,
                timeout=0,
                errors=0,
                score=0.0,
                duration_sec=0.1,
                survived_mutants=[],
                file_hash=summary.file_hash,
            )
            regressions = mutation_runner.check_baseline_regressions([worse], str(baseline_file), tolerance=1.0)
            self.assertEqual(len(regressions), 1)
            self.assertIn("regressed", regressions[0])


if __name__ == "__main__":
    unittest.main()
