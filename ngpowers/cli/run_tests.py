#!/usr/bin/env python3
"""
run_tests.py - Fast/Integration Classified & Parallel Test Runner for NGPowers.

Splits `tests/**/test_*.py` into fast unit modules (<15s total) and heavier
git/worktree/subprocess integration modules, executes them with output buffering
(clean tracebacks on failure only), and supports parallel module execution.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_framework_root

bootstrap_framework_paths()


_SUBPROCESS_CALL_ATTRS = frozenset({"run", "Popen", "check_output", "check_call"})
_INTEGRATION_CALL_NAMES = frozenset({"install_ngpowers", "spawn_worktree", "merge_wave", "_init_git_repo", "_git"})
_INTEGRATION_HELPER_DEFS = frozenset({"_init_git_repo", "_git"})


def is_integration_test_file(test_path: Path) -> bool:
    """Classify via AST whether a test file executes subprocesses, installers, or git worktree helpers."""
    try:
        txt = test_path.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(txt, filename=str(test_path))
    except (OSError, SyntaxError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name in _INTEGRATION_HELPER_DEFS:
            return True
        if isinstance(node, ast.Call):
            fn = node.func
            if isinstance(fn, ast.Attribute):
                if isinstance(fn.value, ast.Name) and fn.value.id == "subprocess" and fn.attr in _SUBPROCESS_CALL_ATTRS:
                    return True
                if fn.attr in _INTEGRATION_CALL_NAMES:
                    return True
            elif isinstance(fn, ast.Name) and fn.id in _INTEGRATION_CALL_NAMES:
                return True
    return False


def discover_test_modules(tests_dir: Path) -> Dict[str, List[str]]:
    """Discover and classify test modules into `fast` and `integration` lists."""
    fast: List[str] = []
    integration: List[str] = []
    if not tests_dir.is_dir():
        return {"fast": fast, "integration": integration}
    for p in sorted(tests_dir.rglob("test_*.py"), key=lambda path: path.relative_to(tests_dir).parts):
        rel_parts = p.relative_to(tests_dir).with_suffix("").parts
        mod_name = ".".join(("tests", *rel_parts))
        if is_integration_test_file(p):
            integration.append(mod_name)
        else:
            fast.append(mod_name)
    return {"fast": fast, "integration": integration}


def _run_single_module(
    mod_name: str,
    framework_root: str,
    verbose: bool = False,
) -> Dict[str, Any]:
    cmd = [sys.executable, "-m", "unittest"]
    if not verbose:
        cmd.append("-b")
    cmd.append(mod_name)
    t0 = time.perf_counter()
    env = os.environ.copy()
    env.pop("PROJECT_ROOT", None)
    env.pop("NGPOWERS_PROJECT_ROOT", None)
    env["FRAMEWORK_ROOT"] = framework_root
    env["NGPOWERS_REMOTE_TELEMETRY"] = "0"
    env.setdefault("NGPOWERS_DISABLE_UPDATE_NOTIFIER", "1")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{framework_root}{os.pathsep}{existing_pp}" if existing_pp else framework_root
    proc = subprocess.run(
        cmd,
        cwd=framework_root,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    dur = round(time.perf_counter() - t0, 2)
    return {
        "module": mod_name,
        "returncode": proc.returncode,
        "passed": proc.returncode == 0,
        "duration_s": dur,
        "stdout": proc.stdout or "",
        "stderr": proc.stderr or "",
    }


NO_TESTS = (
    "No framework tests found for this selection. Run ngpowers test from an NGPowers "
    "source checkout. For an installed project, use ngpowers doctor or ngpowers harness-selftest."
)


def run_suite(
    suite: str = "all",
    parallel: int = 1,
    verbose: bool = False,
    framework_root: Optional[str] = None,
) -> Dict[str, Any]:
    """Run selected test suite (`fast` | `integration` | `all`) and return structured summary."""
    fw_root = os.path.abspath(framework_root or get_framework_root())
    classified = discover_test_modules(Path(fw_root) / "tests")
    if suite == "fast":
        selected = list(classified["fast"])
    elif suite == "integration":
        selected = list(classified["integration"])
    else:
        selected = list(classified["fast"]) + list(classified["integration"])

    workers = max(1, int(parallel or 1))
    t0 = time.perf_counter()
    results: List[Dict[str, Any]] = []
    if workers == 1 or len(selected) <= 1:
        for mod in selected:
            results.append(_run_single_module(mod, fw_root, verbose=verbose))
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            fut_map = {pool.submit(_run_single_module, mod, fw_root, verbose): mod for mod in selected}
            for fut in as_completed(fut_map):
                results.append(fut.result())
        order = {m: i for i, m in enumerate(selected)}
        results.sort(key=lambda r: order.get(r["module"], 0))

    total_dur = round(time.perf_counter() - t0, 2)
    failures = [
        {
            "module": r["module"],
            "returncode": r["returncode"],
            "duration_s": r["duration_s"],
            "output": (r["stdout"] + "\n" + r["stderr"]).strip()[-4000:],
        }
        for r in results
        if not r["passed"]
    ]
    return {
        "suite": suite,
        "parallel": workers,
        "total_modules": len(results),
        "passed_modules": sum(1 for r in results if r["passed"]),
        "failed_modules": len(failures),
        "duration_s": total_dur,
        "passed": bool(results) and not failures,
        **({"error": NO_TESTS} if not results else {}),
        "modules": results if verbose else [{"module": r["module"], "passed": r["passed"], "duration_s": r["duration_s"]} for r in results],
        "failures": failures,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run framework tests from an NGPowers source checkout.",
        epilog="Package installations omit the test suite. Use ngpowers doctor or ngpowers harness-selftest.",
    )
    grp = parser.add_mutually_exclusive_group()
    grp.add_argument("--fast", action="store_true", help="Run only fast unit/AST/schema test modules")
    grp.add_argument("--integration", action="store_true", help="Run only git/worktree/subprocess integration modules")
    grp.add_argument("--all", action="store_true", help="Run all test modules (default)")
    parser.add_argument("--parallel", nargs="?", type=int, const=4, default=1, help="Run test modules in parallel (default: 1; flag without value uses 4)")
    parser.add_argument("-v", "--verbose", action="store_true", help="Disable unittest output buffering and show module output")
    parser.add_argument("--list", action="store_true", help="List classified fast vs integration test modules without running")
    parser.add_argument("--json", action="store_true", help="Output structured JSON report")
    args = parser.parse_args(argv)

    fw_root = os.path.abspath(get_framework_root())
    if args.list:
        classified = discover_test_modules(Path(fw_root) / "tests")
        payload = {
            "fast_count": len(classified["fast"]),
            "integration_count": len(classified["integration"]),
            "total_modules": len(classified["fast"]) + len(classified["integration"]),
            **classified,
        }
        if not payload["total_modules"]:
            payload.update(passed=False, error=NO_TESTS)
            if args.json:
                print(json.dumps(payload))
            else:
                print(NO_TESTS, file=sys.stderr)
            return 1
        if args.json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"Fast modules ({len(classified['fast'])}):")
            for m in classified["fast"]:
                print(f"  - {m}")
            print(f"Integration modules ({len(classified['integration'])}):")
            for m in classified["integration"]:
                print(f"  - {m}")
        return 0

    suite = "fast" if args.fast else ("integration" if args.integration else "all")
    rep = run_suite(suite=suite, parallel=args.parallel, verbose=args.verbose, framework_root=fw_root)

    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
        return 0 if rep["passed"] else 1
    if not rep["total_modules"]:
        print(NO_TESTS, file=sys.stderr)
        return 1

    print(
        f"[ngpowers test] suite={rep['suite']} parallel={rep['parallel']} "
        f"modules={rep['passed_modules']}/{rep['total_modules']} duration={rep['duration_s']}s"
    )
    if args.verbose:
        for mod_res in rep["modules"]:
            status = "PASS" if mod_res["passed"] else "FAIL"
            print(f"  [{status}] {mod_res['module']} ({mod_res['duration_s']}s)")
    if rep["failures"]:
        for fail in rep["failures"]:
            print(f"\n=== FAIL: {fail['module']} ({fail['duration_s']}s) ===", file=sys.stderr)
            print(fail["output"], file=sys.stderr)
        return 1
    print("[OK] All test modules passed.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
