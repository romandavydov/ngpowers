#!/usr/bin/env python3
"""
self_heal_runner.py - Compact Self-Healing Test Runner & Diagnostic Extractor.
Executes test suites (Playwright, PyTest, Go test), captures failures,
strips ANSI noise and third-party stack frames, and formats a concise (<35 lines)
diagnostic context allowing AI agents to self-heal without context bloat.
"""

import os
import sys
import re
import time
import json
import subprocess
import argparse
from typing import Dict, List, Optional, Any, Tuple

# Setup local imports
_script_dir = os.path.dirname(os.path.abspath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

try:
    from load_config import get_project_root
except ImportError:
    def get_project_root():
        return os.getcwd()


class SelfHealRunner:
    """Executes targeted test runners and produces compact failure diagnostics."""

    ANSI_ESCAPE_RE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")

    FRAMEWORK_COMMANDS = {
        "playwright": ["npx", "playwright", "test"],
        "pytest": [sys.executable, "-m", "pytest"],
        "gotest": ["go", "test", "-v"],
    }

    # Third-party stack frames to filter out from error traces
    NOISE_PATTERNS = [
        re.compile(r"node_modules[/\\]"),
        re.compile(r"site-packages[/\\]"),
        re.compile(r"dist[/\\]"),
        re.compile(r"/usr/local/go/"),
        re.compile(r"[A-Z]:\\.*\\go\\src\\"),
        re.compile(r"playwright[/\\]lib[/\\]"),
        re.compile(r"_pytest[/\\]"),
    ]

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()

    def _record_telemetry(
        self,
        target: str,
        duration_ms: int,
        status: str,
        task_id: Optional[str],
        raw_tokens: int,
        diag_tokens: int,
        tokens_saved: int
    ) -> None:
        try:
            from agent_telemetry import get_telemetry
            tel = get_telemetry(self.project_root)
            tel.record_span(
                name="tool.self_heal_runner",
                duration_ms=duration_ms,
                status=status,
                task_id=task_id,
                attributes={
                    "target": target,
                    "raw_tokens_estimated": raw_tokens,
                    "diagnostic_tokens_estimated": diag_tokens,
                    "tokens_saved": tokens_saved
                }
            )
        except Exception:
            pass

    @classmethod
    def strip_ansi(cls, text: str) -> str:
        """Removes terminal ANSI color codes."""
        return cls.ANSI_ESCAPE_RE.sub("", text)

    def detect_framework(self, target_path: str) -> str:
        """Determines testing framework from file extension or location."""
        ext = os.path.splitext(target_path)[1].lower()
        if ext in (".ts", ".tsx", ".js", ".jsx"):
            return "playwright"
        elif ext == ".py":
            return "pytest"
        elif ext == ".go" or target_path.endswith("_test.go"):
            return "gotest"
        return "generic"

    def build_test_command(
        self,
        target_path: str,
        scenario_id: Optional[str] = None,
        framework: Optional[str] = None
    ) -> List[str]:
        """Constructs framework-specific command line for running the target test."""
        fw = framework or self.detect_framework(target_path)
        base_cmd = list(self.FRAMEWORK_COMMANDS.get(fw, ["python", "-m", "unittest"]))

        if fw == "playwright":
            cmd = base_cmd + [target_path]
            if scenario_id:
                cmd.extend(["--grep", scenario_id])
            return cmd
        elif fw == "pytest":
            try:
                import pytest
                has_pytest = True
            except ImportError:
                has_pytest = False

            if has_pytest:
                cmd = base_cmd + [target_path]
                if scenario_id:
                    cmd.extend(["-k", scenario_id])
                return cmd
            else:
                abs_target = os.path.abspath(os.path.join(self.project_root, target_path)) if not os.path.isabs(target_path) else target_path
                if os.path.isfile(abs_target) and os.path.isabs(target_path):
                    cmd = [sys.executable, "-m", "unittest", "discover", "-s", os.path.dirname(abs_target), "-p", os.path.basename(abs_target)]
                    if scenario_id:
                        cmd.extend(["-k", scenario_id])
                    return cmd
                cmd = [sys.executable, "-m", "unittest"]
                if scenario_id:
                    cmd.extend(["-k", scenario_id])
                cmd.append(target_path)
                return cmd
        elif fw == "gotest":
            pkg = target_path if os.path.isdir(target_path) else os.path.dirname(target_path) or "."
            cmd = ["go", "test", "-v", pkg]
            if scenario_id:
                cmd.extend(["-run", scenario_id.replace("-", "_")])
            return cmd

        return [sys.executable, "-m", "unittest", target_path]

    def filter_diagnostic_lines(self, raw_output: str, max_lines: int = 35) -> Tuple[List[str], Optional[str]]:
        """Extracts high-signal failure lines, stripping noise and runner boilerplate."""
        clean_text = self.strip_ansi(raw_output)
        lines = [line.rstrip() for line in clean_text.splitlines() if line.strip()]

        filtered: List[str] = []
        failure_summary: Optional[str] = None

        capture_active = False
        captured_count = 0

        # Markers indicating start of error or failure details
        ERROR_START_MARKERS = (
            "Error:", "FAIL:", "FAILED", "AssertionError:", "panic:", "=== RUN",
            "Error Details:", "Received:", "Expected:", "assert "
        )

        for line in lines:
            # Detect failure summary line
            if any(term in line for term in ("AssertionError:", "Error:", "panic:", "Failed:")):
                if not failure_summary:
                    failure_summary = line.strip()

            # Skip third party noise frames
            if any(pattern.search(line) for pattern in self.NOISE_PATTERNS):
                continue

            # Start capture on first error marker
            if not capture_active:
                if any(line.strip().startswith(m) or m in line for m in ERROR_START_MARKERS):
                    capture_active = True

            if capture_active:
                filtered.append(line)
                captured_count += 1
                if captured_count >= max_lines:
                    filtered.append("... [DIAGNOSTIC TRUNCATED FOR TOKEN BUDGET]")
                    break

        # Fallback if no specific marker was triggered
        if not filtered:
            filtered = lines[-max_lines:]

        return filtered, failure_summary

    def run_targeted_test(
        self,
        target_path: str,
        scenario_id: Optional[str] = None,
        framework: Optional[str] = None,
        timeout_seconds: int = 30,
        max_diagnostic_lines: int = 30,
        assert_red: bool = False,
        task_id: Optional[str] = None
    ) -> Dict[str, Any]:
        """Runs the test, captures output, and produces structured compact diagnostics.
        If assert_red=True, verifies that the test fails on an assertion (reproducer validation)
        preventing tautological tests before code implementation.
        """
        cmd = self.build_test_command(target_path, scenario_id, framework)
        start_time = time.time()

        try:
            res = subprocess.run(
                cmd,
                cwd=self.project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_seconds,
                shell=True if sys.platform == "win32" else False
            )
            duration_ms = round((time.time() - start_time) * 1000)
            passed = (res.returncode == 0)
            combined_output = (res.stdout or "") + "\n" + (res.stderr or "")

            if assert_red:
                if passed:
                    return {
                        "status": "tautology_error",
                        "red_verified": False,
                        "target": target_path,
                        "scenario_id": scenario_id,
                        "command": " ".join(cmd),
                        "duration_ms": duration_ms,
                        "failure_summary": "TAUTOLOGY ALERT: Test passed in RED phase before code implementation was applied.",
                        "diagnostic": (
                            "CRITICAL: The test passed on baseline code without changes!\n"
                            "Either: (1) The test does not properly assert the expected new behavior/defect, or\n"
                            "(2) The requirement is already fulfilled.\n"
                            "Red-Green TDD requires a reliable failing test before implementing logic."
                        ),
                        "self_heal_hint": "Update test assertions to verify the specific unfulfilled requirement."
                    }
                else:
                    # Distinguish test assertion failures from environment / syntax crashes
                    is_environment_error = any(
                        term in combined_output for term in (
                            "No module named",
                            "is not recognized as an internal or external command",
                            "command not found",
                            "SyntaxError:",
                            "ModuleNotFoundError:"
                        )
                    )
                    filtered_lines, summary = self.filter_diagnostic_lines(
                        combined_output,
                        max_lines=max_diagnostic_lines
                    )
                    diagnostic_text = "\n".join(filtered_lines)

                    if is_environment_error:
                        return {
                            "status": "error",
                            "red_verified": False,
                            "target": target_path,
                            "scenario_id": scenario_id,
                            "command": " ".join(cmd),
                            "duration_ms": duration_ms,
                            "failure_summary": "Environment or test syntax failure in RED phase.",
                            "diagnostic": diagnostic_text,
                            "self_heal_hint": "Fix runner toolchain or test syntax before verifying red phase."
                        }
                    
                    # Verify in state.db if task_id provided
                    if task_id:
                        try:
                            from state_db import StateDB, resolve_db_path
                            db = StateDB(resolve_db_path(project_root=self.project_root))
                            db.write_handoff(
                                task_id,
                                sender="agent-qa",
                                recipient="agent-dev",
                                action="red_phase_verified",
                                payload_data={
                                    "target": target_path,
                                    "scenario_id": scenario_id,
                                    "failure_summary": summary
                                }
                            )
                        except Exception:
                            pass

                    return {
                        "status": "red_verified",
                        "red_verified": True,
                        "target": target_path,
                        "scenario_id": scenario_id,
                        "command": " ".join(cmd),
                        "duration_ms": duration_ms,
                        "failure_summary": summary or "Expected failure in RED phase.",
                        "diagnostic": diagnostic_text,
                        "self_heal_hint": "RED phase passed. Now proceed to write production code to make this test GREEN."
                    }

            if passed:
                raw_tokens = len(combined_output) // 4
                diag_text = "All tests executed successfully. Zero errors."
                diag_tokens = len(diag_text) // 4
                saved = max(0, raw_tokens - diag_tokens)
                self._record_telemetry(target_path, duration_ms, "OK", task_id, raw_tokens, diag_tokens, saved)
                return {
                    "status": "passed",
                    "target": target_path,
                    "scenario_id": scenario_id,
                    "command": " ".join(cmd),
                    "duration_ms": duration_ms,
                    "raw_tokens_estimated": raw_tokens,
                    "diagnostic_tokens_estimated": diag_tokens,
                    "tokens_saved": saved,
                    "diagnostic": diag_text,
                    "failure_summary": None,
                }
            else:
                filtered_lines, summary = self.filter_diagnostic_lines(
                    combined_output,
                    max_lines=max_diagnostic_lines
                )
                diagnostic_text = "\n".join(filtered_lines)
                raw_tokens = len(combined_output) // 4
                diag_tokens = len(diagnostic_text) // 4
                saved = max(0, raw_tokens - diag_tokens)
                self._record_telemetry(target_path, duration_ms, "ERROR", task_id, raw_tokens, diag_tokens, saved)
                return {
                    "status": "failed",
                    "target": target_path,
                    "scenario_id": scenario_id,
                    "command": " ".join(cmd),
                    "duration_ms": duration_ms,
                    "raw_tokens_estimated": raw_tokens,
                    "diagnostic_tokens_estimated": diag_tokens,
                    "tokens_saved": saved,
                    "failure_summary": summary or "Test execution failed.",
                    "diagnostic": diagnostic_text,
                    "self_heal_hint": "Inspect failing assertion and file/line in diagnostic above. Apply targeted code fix without re-writing entire file."
                }

        except subprocess.TimeoutExpired:
            duration_ms = round((time.time() - start_time) * 1000)
            return {
                "status": "timeout",
                "red_verified": False,
                "target": target_path,
                "scenario_id": scenario_id,
                "command": " ".join(cmd),
                "duration_ms": duration_ms,
                "failure_summary": f"Test runner timed out after {timeout_seconds}s.",
                "diagnostic": f"Execution exceeded timeout limit ({timeout_seconds}s). Check for infinite loops, deadlocks, or unclosed network connections.",
                "self_heal_hint": "Check async awaits, loops, and external server dependencies."
            }
        except Exception as e:
            duration_ms = round((time.time() - start_time) * 1000)
            return {
                "status": "error",
                "red_verified": False,
                "target": target_path,
                "scenario_id": scenario_id,
                "command": " ".join(cmd),
                "duration_ms": duration_ms,
                "failure_summary": str(e),
                "diagnostic": f"Execution error: {e}",
                "self_heal_hint": "Verify runner toolchain and path."
            }


# ----------------------------------------------------------------------
# CLI Interface
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(description="NGPowers Compact Self-Healing Test Runner")
    parser.add_argument("target", help="Test file path, directory, or package.")
    parser.add_argument("--scenario", "-s", help="Optional scenario ID to filter test execution.")
    parser.add_argument("--framework", "-f", choices=["playwright", "pytest", "gotest"], help="Explicit framework.")
    parser.add_argument("--timeout", type=int, default=30, help="Execution timeout in seconds.")
    parser.add_argument("--max-lines", type=int, default=30, help="Maximum diagnostic lines to return.")
    parser.add_argument("--assert-red", action="store_true", help="Red-phase verification: assert that the test fails before code implementation.")
    parser.add_argument("--task", help="Task ID to log red phase verification in state.db.")
    parser.add_argument("--json", action="store_true", help="Output JSON result.")

    args = parser.parse_args()

    runner = SelfHealRunner()
    result = runner.run_targeted_test(
        target_path=args.target,
        scenario_id=args.scenario,
        framework=args.framework,
        timeout_seconds=args.timeout,
        max_diagnostic_lines=args.max_lines,
        assert_red=args.assert_red,
        task_id=args.task
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        if args.assert_red:
            status_badge = "🔴 RED VERIFIED" if result["status"] == "red_verified" else "⚠️ TAUTOLOGY ERROR"
        else:
            status_badge = "🟢 PASSED" if result["status"] == "passed" else "🔴 " + result["status"].upper()
            
        print("\n" + "=" * 70)
        print(f" [NGPowers Self-Healing Runner] {status_badge} ({result['duration_ms']}ms)")
        print("=" * 70)
        print(f" Target  : {result['target']}")
        if result["scenario_id"]:
            print(f" Scenario: {result['scenario_id']}")
        print(f" Command : {result['command']}")
        print("-" * 70)
        print(result["diagnostic"])
        if result.get("self_heal_hint"):
            print("\n💡 Self-Healing Hint: " + result["self_heal_hint"])
        print("=" * 70 + "\n")

    if args.assert_red:
        sys.exit(0 if result["status"] == "red_verified" else 1)
    else:
        sys.exit(0 if result["status"] == "passed" else 1)


if __name__ == "__main__":
    main()
