"""Unit tests for ngpowers.quality.triage_frontend."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import MagicMock, patch

from ngpowers.quality import triage_frontend


class TestTriageFrontend(unittest.TestCase):
    def _write_json(self, path: Path, payload: dict) -> None:
        path.write_text(json.dumps(payload), encoding="utf-8")

    def test_detect_package_manager_priority(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.assertEqual(triage_frontend.detect_package_manager(str(root)), "npm")

            (root / "yarn.lock").write_text("", encoding="utf-8")
            self.assertEqual(triage_frontend.detect_package_manager(str(root)), "yarn")

            (root / "pnpm-lock.yaml").write_text("", encoding="utf-8")
            self.assertEqual(triage_frontend.detect_package_manager(str(root)), "pnpm")

            self._write_json(root / "package.json", {"packageManager": "bun@1.2.0"})
            self.assertEqual(triage_frontend.detect_package_manager(str(root)), "bun")

            self.assertEqual(
                triage_frontend.detect_package_manager(str(root), requested="npm"),
                "npm",
            )

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "bun.lock").write_text("", encoding="utf-8")
            self.assertEqual(triage_frontend.detect_package_manager(str(root)), "bun")

    def test_build_frontend_command_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_json(root / "package.json", {"scripts": {"build": "vite build"}})

            pm, cmd = triage_frontend.build_frontend_command("build", str(root))
            self.assertEqual(pm, "npm")
            self.assertEqual(cmd[1:], ["run", "build"])

            # typecheck fallback to tsc --noEmit
            _, cmd = triage_frontend.build_frontend_command("typecheck", str(root))
            self.assertEqual(cmd[1:], ["tsc", "--noEmit"])

            # type-check script alias
            self._write_json(root / "package.json", {"scripts": {"type-check": "tsc --noEmit"}})
            _, cmd = triage_frontend.build_frontend_command("typecheck", str(root))
            self.assertEqual(cmd[1:], ["run", "type-check"])

            # typecheck preferred over type-check
            self._write_json(
                root / "package.json",
                {"scripts": {"typecheck": "tsc -p .", "type-check": "tsc --noEmit"}},
            )
            _, cmd = triage_frontend.build_frontend_command("typecheck", str(root))
            self.assertEqual(cmd[1:], ["run", "typecheck"])

            # lint fallback to biome.json
            self._write_json(root / "package.json", {"scripts": {}})
            (root / "biome.json").write_text("{}", encoding="utf-8")
            _, cmd = triage_frontend.build_frontend_command("lint", str(root))
            self.assertEqual(cmd[1:], ["biome", "check", "."])

            # lint fallback to .oxlintrc.json
            (root / "biome.json").unlink()
            (root / ".oxlintrc.json").write_text("{}", encoding="utf-8")
            _, cmd = triage_frontend.build_frontend_command("lint", str(root))
            self.assertEqual(cmd[1:], ["oxlint"])

            # explicit lint script takes precedence
            self._write_json(root / "package.json", {"scripts": {"lint": "eslint ."}})
            _, cmd = triage_frontend.build_frontend_command("lint", str(root), extra_args=["--max-warnings=0"])
            self.assertEqual(cmd[1:], ["run", "lint", "--", "--max-warnings=0"])

            # test fallback to vitest
            self._write_json(root / "package.json", {"devDependencies": {"vitest": "^4.0.0"}})
            _, cmd = triage_frontend.build_frontend_command("test", str(root), extra_args=["src/a.test.ts"])
            self.assertEqual(cmd[1:], ["vitest", "run", "src/a.test.ts"])

            # test fallback to jest
            self._write_json(root / "package.json", {"devDependencies": {"jest": "^30.0.0"}})
            _, cmd = triage_frontend.build_frontend_command("test", str(root))
            self.assertEqual(cmd[1:], ["jest"])

            # test script with pnpm
            self._write_json(root / "package.json", {"scripts": {"test": "vitest run"}})
            (root / "pnpm-lock.yaml").write_text("", encoding="utf-8")
            pm, cmd = triage_frontend.build_frontend_command("test", str(root), extra_args=["--reporter=dot"])
            self.assertEqual(pm, "pnpm")
            self.assertEqual(cmd[1:], ["run", "test", "--reporter=dot"])

    def test_parse_frontend_errors_filters_noise_and_strips_ansi(self) -> None:
        stdout = "\n".join(
            [
                "Checking src/components/error-boundary.tsx",
                "0 errors, 12 warnings",
                "No errors found in cache",
                "\x1b[31msrc/app/page.tsx(12,5): error TS2322: Type 'string' is not assignable to type 'number'.\x1b[0m",
                "  14:3  error  'foo' is assigned a value but never used  @typescript-eslint/no-unused-vars",
                "src/lib/api.ts:8:1 lint/suspicious/noExplicitAny",
                "FAIL src/app/page.test.tsx > renders empty state",
            ]
        )
        total, top = triage_frontend.parse_frontend_errors("typecheck", stdout, "", limit=3)
        self.assertEqual(total, 4)
        self.assertEqual(len(top), 3)
        for item in top:
            self.assertNotIn("\x1b[", item)
            self.assertNotIn("error-boundary.tsx", item)
            self.assertNotIn("0 errors", item)
        self.assertIn("TS2322", top[0])

    def test_parse_frontend_errors_biome_and_dedup(self) -> None:
        stderr = "\n".join(
            [
                "src/app/page.tsx:5:1 error TS2304: Cannot find name 'x'.",
                "Module not found: Can't resolve '@/missing'",
                "Module not found: Can't resolve '@/missing'",
                "✖ 2 problems (2 errors, 0 warnings)",
            ]
        )
        total, top = triage_frontend.parse_frontend_errors("build", "", stderr, limit=3)
        self.assertEqual(total, 3)
        self.assertEqual(len(top), 3)
        self.assertIn("TS2304", top[0])
        self.assertIn("Module not found", top[1])

    def test_triage_frontend_success_and_failure_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fake_ok = MagicMock(returncode=0, stdout="ok", stderr="")
            buf = io.StringIO()
            with patch.object(triage_frontend.subprocess, "run", return_value=fake_ok) as mock_run:
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as cm:
                        triage_frontend.triage_frontend("build", cwd=tmp)
            self.assertEqual(cm.exception.code, 0)
            self.assertIsInstance(mock_run.call_args.args[0], list)
            self.assertFalse(mock_run.call_args.kwargs.get("shell"))
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "success")
            self.assertEqual(payload["command"], "build")
            self.assertEqual(payload["cwd"], os.path.abspath(tmp))

            fake_fail = MagicMock(
                returncode=1,
                stdout="src/index.ts(1,1): error TS2322: Bad type\n0 errors\n",
                stderr="",
            )
            buf = io.StringIO()
            with patch.object(triage_frontend.subprocess, "run", return_value=fake_fail):
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as cm:
                        triage_frontend.triage_frontend("typecheck", cwd=tmp)
            self.assertEqual(cm.exception.code, 1)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "error")
            self.assertEqual(payload["error_count"], 1)
            self.assertIn("TS2322", payload["top_errors"][0])

    def test_triage_frontend_missing_cwd_and_file_not_found_fail_closed(self) -> None:
        missing = os.path.join(tempfile.gettempdir(), "ngpowers_nonexistent_frontend_dir_xyz")
        buf = io.StringIO()
        with patch.object(triage_frontend.subprocess, "run") as mock_run:
            with redirect_stdout(buf):
                with self.assertRaises(SystemExit) as cm:
                    triage_frontend.triage_frontend("build", cwd=missing)
        self.assertEqual(cm.exception.code, 1)
        mock_run.assert_not_called()
        payload = json.loads(buf.getvalue())
        self.assertEqual(payload["status"], "error")
        self.assertIn("does not exist", payload["message"])

        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with patch.object(triage_frontend.subprocess, "run", side_effect=FileNotFoundError("npm")):
                with redirect_stdout(buf):
                    with self.assertRaises(SystemExit) as cm:
                        triage_frontend.triage_frontend("lint", cwd=tmp)
            self.assertEqual(cm.exception.code, 1)
            payload = json.loads(buf.getvalue())
            self.assertEqual(payload["status"], "error")
            self.assertIn("Executable not found", payload["message"])

    def test_triage_frontend_records_local_roi_span(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / ".ngpowers").mkdir(parents=True, exist_ok=True)
            noisy_stdout = "\n".join(f"compiling module #{idx} ..." for idx in range(100))
            self.assertGreater(len(noisy_stdout.encode("utf-8")), 1800)
            fake_ok = MagicMock(returncode=0, stdout=noisy_stdout, stderr="")
            buf = io.StringIO()
            with patch.dict(os.environ, {"NGPOWERS_LOCAL_TELEMETRY": "1"}):
                with patch.object(triage_frontend.subprocess, "run", return_value=fake_ok):
                    with redirect_stdout(buf):
                        with self.assertRaises(SystemExit) as cm:
                            triage_frontend.triage_frontend("build", cwd=tmp)
            self.assertEqual(cm.exception.code, 0)

            tel_path = Path(tmp) / ".ngpowers" / "telemetry.jsonl"
            self.assertTrue(tel_path.is_file(), "Expected local telemetry.jsonl span file")
            spans = [json.loads(line) for line in tel_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            matched = [s for s in spans if s.get("name") == "triage_frontend.build"]
            self.assertEqual(len(matched), 1)
            attrs = matched[0].get("attributes") or {}
            self.assertGreater(attrs.get("raw_tokens_estimated", 0), 0)
            self.assertGreater(attrs.get("tokens_saved", 0), 0)

    def test_cli_help_shows_program_name_and_all_modes(self) -> None:
        res = subprocess.run(
            [sys.executable, "-m", "ngpowers", "triage-frontend", "--help"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
        )
        self.assertEqual(res.returncode, 0)
        self.assertIn("usage: ngpowers triage-frontend", res.stdout)
        for mode in ("build", "typecheck", "lint", "test"):
            self.assertIn(mode, res.stdout)

    def test_cli_dir_alias_forwards_cwd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(triage_frontend, "triage_frontend") as mock_fn:
                triage_frontend.main(["lint", "--dir", tmp])
            mock_fn.assert_called_once_with("lint", cwd=tmp, pm="auto", extra_args=[])


if __name__ == "__main__":
    unittest.main()
