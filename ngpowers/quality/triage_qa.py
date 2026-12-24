#!/usr/bin/env python3
"""Config-aware QA triage runner for Playwright UI E2E, API E2E, Go, and npm suites."""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Tuple


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")


def _strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text or "")


def _compact_error_text(raw: str, max_len: int = 300) -> str:
    cleaned = _strip_ansi(raw).strip()
    if not cleaned:
        return ""
    lines = [ln.strip() for ln in cleaned.splitlines() if ln.strip()]
    joined = " | ".join(lines[:3])
    return joined[:max_len]


def extract_playwright_failures(data: Dict[str, Any], limit: int = 3) -> Tuple[int, List[Dict[str, Any]]]:
    """Extract total failure count and up to `limit` compact failure summaries from Playwright JSON."""
    failures: List[Dict[str, Any]] = []

    for err in data.get("errors") or []:
        if isinstance(err, dict):
            msg = str(err.get("message") or err.get("value") or err.get("stack") or "")
            loc = err.get("location") if isinstance(err.get("location"), dict) else {}
            failures.append({
                "title": "config/setup error",
                "file": str(loc.get("file") or ""),
                "line": int(loc.get("line") or 0),
                "error": _compact_error_text(msg),
            })
        elif err:
            failures.append({
                "title": "config/setup error",
                "file": "",
                "line": 0,
                "error": _compact_error_text(str(err)),
            })

    def _walk_suites(suites: List[Any], parents: List[str]) -> None:
        for suite in suites or []:
            if not isinstance(suite, dict):
                continue
            s_title = str(suite.get("title") or "").strip()
            cur_parents = parents + ([s_title] if s_title else [])
            for spec in suite.get("specs") or []:
                if not isinstance(spec, dict):
                    continue
                spec_title = str(spec.get("title") or "").strip()
                spec_file = str(spec.get("file") or "")
                spec_line = int(spec.get("line") or 0)
                full_title = " > ".join(cur_parents + ([spec_title] if spec_title else []))
                for test_item in spec.get("tests") or []:
                    if not isinstance(test_item, dict):
                        continue
                    results = [r for r in (test_item.get("results") or []) if isinstance(r, dict)]
                    has_pass = any(str(r.get("status") or "") == "passed" for r in results)
                    test_status = str(test_item.get("status") or "")
                    if has_pass and test_status != "unexpected":
                        continue
                    failing_results = [
                        r for r in results
                        if str(r.get("status") or "") in ("failed", "timedOut", "interrupted")
                    ]
                    is_unexpected = test_status == "unexpected" and not has_pass
                    if not failing_results and not is_unexpected:
                        continue
                    chosen = failing_results[-1] if failing_results else (results[-1] if results else {})
                    err_obj = chosen.get("error") if isinstance(chosen.get("error"), dict) else {}
                    errs_list = chosen.get("errors") if isinstance(chosen.get("errors"), list) else []
                    msg = ""
                    loc_file = spec_file
                    loc_line = spec_line
                    if err_obj:
                        msg = str(err_obj.get("message") or err_obj.get("stack") or "")
                        loc = err_obj.get("location") if isinstance(err_obj.get("location"), dict) else {}
                        if loc.get("file"):
                            loc_file = str(loc["file"])
                        if loc.get("line"):
                            loc_line = int(loc["line"])
                    elif errs_list:
                        first_err = errs_list[0]
                        if isinstance(first_err, dict):
                            msg = str(first_err.get("message") or first_err.get("stack") or "")
                            loc = first_err.get("location") if isinstance(first_err.get("location"), dict) else {}
                            if loc.get("file"):
                                loc_file = str(loc["file"])
                            if loc.get("line"):
                                loc_line = int(loc["line"])
                        else:
                            msg = str(first_err)
                    if not msg:
                        msg = f"status={chosen.get('status') or test_item.get('status') or 'failed'}"
                    failures.append({
                        "title": full_title or spec_title or "unnamed test",
                        "file": loc_file,
                        "line": loc_line,
                        "error": _compact_error_text(msg),
                    })
            _walk_suites(suite.get("suites") or [], cur_parents)

    _walk_suites(data.get("suites") or [], [])
    return len(failures), failures[:max(1, limit)]


def extract_go_json_failures(stdout: str, stderr: str, limit: int = 3) -> Tuple[int, List[Dict[str, Any]]]:
    """Extract total failure count and up to `limit` compact summaries from `go test -json` NDJSON."""
    test_outputs: Dict[Tuple[str, str], List[str]] = {}
    pkg_outputs: Dict[str, List[str]] = {}
    test_failures: List[Dict[str, Any]] = []
    pkg_failures: List[Dict[str, Any]] = []

    for raw_line in (stdout or "").splitlines():
        line = raw_line.strip()
        if not line.startswith("{"):
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        action = str(ev.get("Action") or "")
        pkg = str(ev.get("Package") or "")
        test_name = str(ev.get("Test") or "")
        output = str(ev.get("Output") or "")
        if action == "output" and output:
            clean_out = _strip_ansi(output).strip()
            if clean_out:
                if test_name:
                    test_outputs.setdefault((pkg, test_name), []).append(clean_out)
                else:
                    pkg_outputs.setdefault(pkg, []).append(clean_out)
        elif action == "fail":
            if test_name:
                lines = test_outputs.get((pkg, test_name), [])
                preferred = [ln for ln in lines if "_test.go:" in ln]
                chosen_lines = preferred if preferred else [
                    ln for ln in lines
                    if not ln.startswith(("=== RUN", "=== PAUSE", "=== CONT", "--- FAIL:"))
                ]
                summary = " | ".join(chosen_lines[:3]) if chosen_lines else f"Test {test_name} failed"
                test_failures.append({
                    "package": pkg,
                    "test": test_name,
                    "error": _compact_error_text(summary),
                })
            else:
                lines = pkg_outputs.get(pkg, [])
                chosen_lines = [ln for ln in lines if ln and not ln.startswith(("FAIL", "exit status"))]
                if not chosen_lines and stderr:
                    chosen_lines = [_strip_ansi(ln).strip() for ln in stderr.splitlines() if ln.strip()]
                summary = " | ".join(chosen_lines[:3]) if chosen_lines else f"Package {pkg} failed"
                pkg_failures.append({
                    "package": pkg,
                    "test": "",
                    "error": _compact_error_text(summary),
                })

    selected = test_failures if test_failures else pkg_failures
    return len(selected), selected[:max(1, limit)]


def extract_text_failures(stdout: str, stderr: str, limit: int = 3) -> List[str]:
    """Extract up to `limit` concise failure lines from raw stdout/stderr."""
    raw_output = _strip_ansi((stdout or "") + "\n" + (stderr or ""))
    all_lines = [ln.strip() for ln in raw_output.splitlines() if ln.strip()]
    matched = [
        ln[:300] for ln in all_lines
        if ("FAIL" in ln or "Error" in ln or "failed" in ln.lower() or "AssertionError" in ln or ln.startswith("E   "))
    ]
    if matched:
        return matched[:max(1, limit)]
    return [ln[:300] for ln in all_lines[-max(1, limit):]]


def _split_command(cmd_str: str) -> List[str]:
    tokens = shlex.split(cmd_str, posix=(os.name != "nt"))
    cleaned: List[str] = []
    for tok in tokens:
        if os.name == "nt" and len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ("'", '"'):
            cleaned.append(tok[1:-1])
        else:
            cleaned.append(tok)
    return cleaned


def _substitute_tags(cmd_str: str, grep: str) -> str:
    if grep:
        return cmd_str.replace("{tags}", grep)
    stripped = re.sub(r"(?:--grep|-g|-m)\s+['\"]?\{tags\}['\"]?", "", cmd_str)
    stripped = re.sub(r"['\"]?\{tags\}['\"]?", "", stripped)
    return " ".join(stripped.split())


def build_triage_plan(
    command: str,
    project_root: Optional[str] = None,
    tier: Optional[str] = None,
    grep: str = "",
    path: str = "",
    workers: str = "",
) -> Dict[str, Any]:
    """Resolve working directory, execution tier, and command args for QA triage."""
    try:
        from ngpowers.core.config import get_project_root, resolve_testing_tiers
        eff_root = os.path.abspath(project_root or get_project_root())
        tiers = resolve_testing_tiers(eff_root)
    except Exception:
        eff_root = os.path.abspath(project_root or os.getcwd())
        tiers = {
            "default_execution_tier": "pr_gate",
            "api_e2e": {"enabled": False, "raw_path": "", "abs_path": "", "exists": False, "command": "", "pr_command": "", "release_command": ""},
            "ui_e2e": {"enabled": False, "raw_path": "", "abs_path": "", "exists": False, "command": "", "pr_command": "", "release_command": ""},
        }

    default_exec = str(tiers.get("default_execution_tier") or "pr_gate").lower()
    eff_tier = tier if tier in ("pr", "release") else ("release" if "release" in default_exec else "pr")

    tier_map = {
        "playwright": tiers.get("ui_e2e"),
        "api-e2e": tiers.get("api_e2e"),
    }
    tier_entry = tier_map.get(command)

    if not path and isinstance(tier_entry, dict):
        if tier_entry.get("enabled") and tier_entry.get("raw_path") and not tier_entry.get("exists"):
            return {
                "status": "blocked",
                "command": command,
                "tier": eff_tier,
                "path": tier_entry.get("abs_path", ""),
                "message": "Configured testing tier path does not exist.",
            }

    if path:
        cwd = os.path.abspath(path)
    elif isinstance(tier_entry, dict) and tier_entry.get("exists") and tier_entry.get("abs_path"):
        cwd = tier_entry["abs_path"]
    else:
        cwd = os.getcwd()

    cmd: Optional[List[str]] = None
    if isinstance(tier_entry, dict):
        raw_cmd = tier_entry.get("release_command") if eff_tier == "release" else tier_entry.get("pr_command")
        raw_cmd = str(raw_cmd or tier_entry.get("command") or "").strip()
        if raw_cmd:
            formatted = _substitute_tags(raw_cmd, grep)
            cmd = _split_command(formatted)
            if command == "playwright" and grep and "{tags}" not in raw_cmd and "--grep" not in cmd:
                cmd.extend(["--grep", grep])

    if cmd is None:
        if command == "playwright":
            cmd = [shutil.which("npx") or "npx", "playwright", "test", "--reporter=json"]
            if grep:
                cmd.extend(["--grep", grep])
        elif command == "api-e2e":
            return {
                "status": "error",
                "command": command,
                "tier": eff_tier,
                "cwd": cwd,
                "message": "No command configured for verify.testing_tiers.api_e2e",
            }
        elif command == "go-test":
            cmd = [shutil.which("go") or "go", "test", "-json", "./..."]
        else:
            cmd = [shutil.which("npm") or "npm", "test"]

    eff_workers = str(workers or "").strip()
    if command == "playwright" and eff_workers:
        has_workers = any(tok == "--workers" or tok.startswith("--workers=") for tok in cmd)
        if not has_workers:
            cmd.append(f"--workers={eff_workers}")

    return {
        "status": "ready",
        "command": command,
        "tier": eff_tier,
        "cwd": cwd,
        "cmd": cmd,
    }


def triage_qa(
    command: str,
    project_root: Optional[str] = None,
    tier: Optional[str] = None,
    grep: str = "",
    path: str = "",
    workers: str = "",
) -> None:
    plan = build_triage_plan(command, project_root=project_root, tier=tier, grep=grep, path=path, workers=workers)
    if plan.get("status") != "ready":
        print(json.dumps(plan, indent=2, ensure_ascii=False))
        sys.exit(1)

    cwd = plan["cwd"]
    cmd = plan["cmd"]
    eff_tier = plan["tier"]

    t0 = time.monotonic()
    try:
        res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", shell=False)
    except FileNotFoundError as exc:
        print(json.dumps({"status": "error", "command": command, "tier": eff_tier, "cwd": cwd, "message": f"Executable not found: {exc}"}, indent=2, ensure_ascii=False))
        sys.exit(1)
    dur_ms = int((time.monotonic() - t0) * 1000)

    try:
        from ngpowers.core.state_db import record_triage_test_outcome
        record_triage_test_outcome(
            project_root or cwd,
            f"qa:{command}:{eff_tier}",
            "passed" if res.returncode == 0 else "failed",
            tier=eff_tier,
            duration_ms=dur_ms,
        )
    except Exception:
        pass

    if res.returncode == 0:
        print(json.dumps({"status": "success", "command": command, "tier": eff_tier, "cwd": cwd, "message": f"QA test suite ({command}) passed successfully."}))
        sys.exit(0)

    if command == "playwright":
        try:
            data = json.loads(res.stdout)
        except (json.JSONDecodeError, TypeError):
            data = None
        if isinstance(data, dict) and ("suites" in data or "errors" in data):
            failed_count, top_failures = extract_playwright_failures(data, limit=3)
            if failed_count > 0:
                print(json.dumps({
                    "status": "failed_tests",
                    "command": command,
                    "tier": eff_tier,
                    "cwd": cwd,
                    "failed_count": failed_count,
                    "top_failures": top_failures,
                }, indent=2, ensure_ascii=False))
                sys.exit(1)
        top_text = extract_text_failures(res.stdout, res.stderr, limit=3)
        print(json.dumps({"status": "failed_tests", "command": command, "tier": eff_tier, "cwd": cwd, "top_failures": top_text}, indent=2, ensure_ascii=False))
        sys.exit(1)

    if command == "go-test":
        failed_count, top_failures = extract_go_json_failures(res.stdout, res.stderr, limit=3)
        if failed_count > 0:
            print(json.dumps({
                "status": "failed_tests",
                "command": command,
                "tier": eff_tier,
                "cwd": cwd,
                "failed_count": failed_count,
                "top_failures": top_failures,
            }, indent=2, ensure_ascii=False))
            sys.exit(1)
        top_text = extract_text_failures(res.stdout, res.stderr, limit=3)
        print(json.dumps({"status": "failed_tests", "command": command, "tier": eff_tier, "cwd": cwd, "top_failures": top_text}, indent=2, ensure_ascii=False))
        sys.exit(1)

    top_text = extract_text_failures(res.stdout, res.stderr, limit=3)
    print(json.dumps({"status": "failed_tests", "command": command, "tier": eff_tier, "cwd": cwd, "top_failures": top_text}, indent=2, ensure_ascii=False))
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers config-aware QA triage runner")
    parser.add_argument("command", nargs="?", default="playwright", choices=["playwright", "api-e2e", "go-test", "npm"], help="QA suite target to execute")
    parser.add_argument("--tier", choices=["pr", "release"], default=None, help="Execution tier override (pr or release)")
    parser.add_argument("--grep", default="", help="Scenario/spec tag filter passed to --grep or {tags}")
    parser.add_argument("--path", default="", help="Override working directory for test execution")
    parser.add_argument("--workers", default="", help="Parallel worker count/percent forwarded to Playwright (--workers=<val>)")
    parser.add_argument("--project-root", dest="project_root", default=None, help="Project root containing .ngpowers/config.yml")
    args = parser.parse_args()
    triage_qa(args.command, project_root=args.project_root, tier=args.tier, grep=args.grep, path=args.path, workers=args.workers)


if __name__ == "__main__":
    main()
