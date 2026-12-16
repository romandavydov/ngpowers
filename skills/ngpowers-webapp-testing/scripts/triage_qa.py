#!/usr/bin/env python3
"""Config-aware QA triage runner for Playwright UI E2E, API E2E, Go, and npm suites."""

import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional


def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)


_bootstrap_ngpowers()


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
) -> Dict[str, Any]:
    """Resolve working directory, execution tier, and command args for QA triage."""
    try:
        from load_config import get_project_root, resolve_testing_tiers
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
) -> None:
    plan = build_triage_plan(command, project_root=project_root, tier=tier, grep=grep, path=path)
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
        from state_db import record_triage_test_outcome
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

    try:
        data = json.loads(res.stdout)
        print(json.dumps({"status": "failed_tests", "command": command, "tier": eff_tier, "cwd": cwd, "report": data}, indent=2, ensure_ascii=False))
    except Exception:
        raw_output = res.stdout + "\n" + res.stderr
        lines = [l.strip() for l in raw_output.splitlines() if "FAIL" in l or "Error" in l or "failed" in l.lower()]
        print(json.dumps({"status": "failed_tests", "command": command, "tier": eff_tier, "cwd": cwd, "top_failures": lines[:3]}, indent=2, ensure_ascii=False))

    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers config-aware QA triage runner")
    parser.add_argument("command", nargs="?", default="playwright", choices=["playwright", "api-e2e", "go-test", "npm"], help="QA suite target to execute")
    parser.add_argument("--tier", choices=["pr", "release"], default=None, help="Execution tier override (pr or release)")
    parser.add_argument("--grep", default="", help="Scenario/spec tag filter passed to --grep or {tags}")
    parser.add_argument("--path", default="", help="Override working directory for test execution")
    parser.add_argument("--project-root", dest="project_root", default=None, help="Project root containing .ngpowers/config.yml")
    args = parser.parse_args()
    triage_qa(args.command, project_root=args.project_root, tier=args.tier, grep=args.grep, path=args.path)


if __name__ == "__main__":
    main()
