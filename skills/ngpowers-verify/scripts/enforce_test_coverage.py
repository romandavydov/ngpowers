#!/usr/bin/env python3
"""
enforce_test_coverage.py - TDD & Code Coverage Enforcement Gate.
Measures test coverage percentage for Go, Python, and TypeScript, flagging untested functions if coverage < 80%.
"""

import os
import sys
import json
import argparse
import subprocess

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
from load_config import AGENT_ENV_DIRS, get_project_root

def run_cmd(cmd, cwd=None):
    res = subprocess.run(
        cmd,
        shell=isinstance(cmd, str),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    return res.returncode == 0, res.stdout, res.stderr

def _parse_coverage_reports(project_root):
    """Parse real coverage reports (coverage.xml, coverage.out, lcov.info) if present."""
    import xml.etree.ElementTree as ET
    reports = {}

    cov_xml = os.path.join(project_root, "coverage.xml")
    if os.path.isfile(cov_xml):
        try:
            root = ET.parse(cov_xml).getroot()
            line_rate = root.attrib.get("line-rate")
            if line_rate is not None:
                reports["xml"] = round(float(line_rate) * 100.0, 1)
        except (OSError, ET.ParseError, ValueError) as exc:
            print(f"Warning: Could not parse coverage.xml: {exc}", file=sys.stderr)

    for go_cov_rel in ("coverage.out", os.path.join("coverage", "coverage.out")):
        go_cov = os.path.join(project_root, go_cov_rel)
        if os.path.isfile(go_cov):
            try:
                total_stmts, covered_stmts = 0, 0
                with open(go_cov, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.startswith("mode:") or not line.strip():
                            continue
                        parts = line.strip().split()
                        if len(parts) >= 3:
                            stmts = int(parts[-2])
                            cnt = int(parts[-1])
                            total_stmts += stmts
                            if cnt > 0:
                                covered_stmts += stmts
                if total_stmts > 0:
                    reports["go"] = round((covered_stmts / total_stmts) * 100.0, 1)
                    break
            except (OSError, ValueError) as exc:
                print(f"Warning: Could not parse {go_cov_rel}: {exc}", file=sys.stderr)

    for lcov_rel in ("lcov.info", os.path.join("coverage", "lcov.info")):
        lcov_path = os.path.join(project_root, lcov_rel)
        if os.path.isfile(lcov_path):
            try:
                lf, lh = 0, 0
                with open(lcov_path, "r", encoding="utf-8", errors="ignore") as f:
                    for line in f:
                        if line.startswith("LF:"):
                            lf += int(line[3:].strip())
                        elif line.startswith("LH:"):
                            lh += int(line[3:].strip())
                if lf > 0:
                    reports["lcov"] = round((lh / lf) * 100.0, 1)
                    break
            except (OSError, ValueError) as exc:
                print(f"Warning: Could not parse {lcov_rel}: {exc}", file=sys.stderr)

    return reports


def _get_coverage_threshold(project_root):
    """Read minimum coverage threshold from ngpowers config (default 80.0)."""
    try:
        from load_config import load_config
        cfg = load_config(project_root) or {}
        val = cfg.get("verify", {}).get("min_test_coverage", 80.0)
        return float(val)
    except (ImportError, OSError, ValueError, TypeError):
        return 80.0


def measure_coverage(project_root):
    results = {
        "go_coverage": None,
        "python_coverage": None,
        "ts_coverage": None,
        "untested_files": [],
        "overall_percentage": 100.0,
        "heuristic_file_test_ratio": 100.0,
        "measurement_type": "heuristic_file_ratio",
        "threshold": _get_coverage_threshold(project_root),
        "passed": True,
    }

    # 1. Python Unit Test & Real Coverage Check (only if Python files/tests exist in project)
    test_dir = "tests" if os.path.isdir(os.path.join(project_root, "tests")) else "."
    has_py_tests = False
    check_py_dir = os.path.join(project_root, test_dir)
    if os.path.isdir(check_py_dir):
        for _, _, fnames in os.walk(check_py_dir):
            if any(fn.endswith(".py") and ("test" in fn.lower()) for fn in fnames):
                has_py_tests = True
                break
    if has_py_tests:
        py_ok, py_out, _ = run_cmd([sys.executable, "-m", "unittest", "discover", "-s", test_dir], cwd=project_root)
        results["python_tests_passed"] = py_ok
    else:
        py_ok = True
        results["python_tests_passed"] = None
    parsed_reports = _parse_coverage_reports(project_root)
    results["measured_reports"] = parsed_reports
    if "xml" in parsed_reports:
        results["python_coverage"] = parsed_reports["xml"]
    elif py_ok:
        results["python_coverage"] = None  # Tests passed; no coverage.xml generated

    # 2. Find files without tests
    code_files = []
    test_files = set()
    inline_tested_rust = set()
    cs_test_blobs = []

    ignored_cov_dirs = {
        ".git", "node_modules", "vendor", "__pycache__", "target",
        "bin", "obj", ".vs", "Properties", "TestResults", "packages",
    } | set(AGENT_ENV_DIRS)
    for root, dirs, files in os.walk(project_root):
        dirs[:] = [
            d for d in dirs
            if d not in ignored_cov_dirs and not d.startswith("target-")
        ]
        for file in files:
            ext = os.path.splitext(file)[1].lower()
            if ext in (".go", ".py", ".ts", ".js", ".rs", ".cs"):
                full_p = os.path.join(root, file)
                rel_path = os.path.relpath(full_p, project_root).replace("\\", "/")
                low_file = file.lower()
                if (
                    "test" in low_file
                    or "verifyharness" in low_file
                    or file.endswith("_test.go")
                    or file.endswith(".test.ts")
                    or file.endswith("_test.rs")
                    or "/tests/" in f"/{rel_path.lower()}"
                ):
                    test_files.add(rel_path)
                    if ext == ".cs":
                        try:
                            with open(full_p, "r", encoding="utf-8", errors="ignore") as cf_handle:
                                cs_test_blobs.append(cf_handle.read())
                        except OSError as exc:
                            print(f"Warning: Could not read {rel_path}: {exc}", file=sys.stderr)
                elif ext == ".rs":
                    if file in ("main.rs", "build.rs"):
                        continue
                    try:
                        with open(full_p, "r", encoding="utf-8", errors="ignore") as rf:
                            rs_content = rf.read()
                        # Skip pure module facade lib.rs/mod.rs without executable fn bodies
                        if file in ("lib.rs", "mod.rs") and "fn " not in rs_content:
                            continue
                        if "#[cfg(test)]" in rs_content or "#[test]" in rs_content or "#[tokio::test]" in rs_content:
                            inline_tested_rust.add(rel_path)
                    except OSError as exc:
                        print(f"Warning: Could not read {rel_path}: {exc}", file=sys.stderr)
                    code_files.append(rel_path)
                elif ext == ".cs":
                    if (
                        low_file in ("assemblyinfo.cs", "globalusings.cs", "program.cs")
                        or low_file.endswith(".g.cs")
                        or low_file.endswith(".designer.cs")
                    ):
                        continue
                    code_files.append(rel_path)
                else:
                    code_files.append(rel_path)

    cs_test_corpus = "\n".join(cs_test_blobs)
    untested = []
    for cf in code_files:
        if cf in inline_tested_rust:
            continue
        base = os.path.splitext(os.path.basename(cf))[0]
        stem_root = base.split(".")[0]
        has_test = any(base in tf or (cf.endswith(".cs") and stem_root in tf) for tf in test_files)
        if not has_test and cf.endswith(".cs") and cs_test_corpus and stem_root in cs_test_corpus:
            has_test = True
        if not has_test and not cf.startswith("scripts/"):
            untested.append(cf)

    results["untested_files"] = untested
    if len(code_files) > 0:
        tested_count = len(code_files) - len(untested)
        heuristic_pct = round((tested_count / len(code_files)) * 100.0, 1)
        results["heuristic_file_test_ratio"] = heuristic_pct
        results["overall_percentage"] = heuristic_pct

    if parsed_reports:
        results["go_coverage"] = parsed_reports.get("go", results["go_coverage"])
        results["ts_coverage"] = parsed_reports.get("lcov", results["ts_coverage"])
        results["measurement_type"] = "measured_report"
        results["overall_percentage"] = round(sum(parsed_reports.values()) / len(parsed_reports), 1)
    else:
        results["measurement_type"] = "heuristic_file_ratio"

    threshold = results["threshold"]
    results["passed"] = results["overall_percentage"] >= threshold
    return results

def main():
    parser = argparse.ArgumentParser(description="TDD & Code Coverage Enforcement Gate.")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    project_root = get_project_root()
    res = measure_coverage(project_root)

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        threshold = res.get("threshold", 80.0)
        label = "Measured Coverage" if res.get("measurement_type") == "measured_report" else "File-to-Test Ratio (heuristic)"
        print("[NGPowers] TDD & Code Coverage Enforcement Gate")
        print("=" * 80)
        print(f"{label}: {res['overall_percentage']}% | Threshold: {threshold}%")
        if res["passed"]:
            print("[OK] Test coverage satisfies quality requirements.")
        else:
            print(f"[!] Test coverage below threshold ({res['overall_percentage']}% < {threshold}%). Untested files:")
            for uf in res["untested_files"][:5]:
                print(f"  - [{uf}](file:///{uf})")

if __name__ == "__main__":
    main()
