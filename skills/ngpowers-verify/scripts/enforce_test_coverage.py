#!/usr/bin/env python3
"""
enforce_test_coverage.py - TDD & Code Coverage Enforcement Gate.
Measures test coverage percentage for Go, Python, and TypeScript, flagging untested functions if coverage < 80%.
"""

import os
import re
import sys
import json
import argparse
import subprocess
from typing import Dict, List, Optional, Set, Tuple


def _has_coverage_module() -> bool:
    try:
        import coverage  # noqa: F401
        return True
    except ImportError:
        return False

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

def run_cmd(cmd, cwd=None, env=None):
    res = subprocess.run(
        cmd,
        shell=isinstance(cmd, str),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
        env=env,
    )
    return res.returncode == 0, res.stdout, res.stderr

def _cache_cov_dir(project_root):
    return os.path.join(project_root, ".ngpowers", "cache", "coverage")


def _candidate_xml_files(project_root):
    cache_dir = _cache_cov_dir(project_root)
    candidates = [
        os.path.join(cache_dir, "coverage.xml"),
        os.path.join(cache_dir, "cobertura.xml"),
    ]
    if os.path.isdir(cache_dir):
        for root, _, files in os.walk(cache_dir):
            for fn in sorted(files):
                if fn.lower() == "coverage.cobertura.xml":
                    candidates.append(os.path.join(root, fn))
    candidates.extend([
        os.path.join(project_root, "coverage.xml"),
        os.path.join(project_root, "cobertura.xml"),
    ])
    return candidates


def _parse_coverage_reports(project_root):
    """Parse real coverage reports (coverage.xml, cobertura.xml, coverage.out, lcov.info) if present."""
    import xml.etree.ElementTree as ET
    reports = {}

    for cov_xml in _candidate_xml_files(project_root):
        if os.path.isfile(cov_xml):
            try:
                root = ET.parse(cov_xml).getroot()
                line_rate = root.attrib.get("line-rate")
                if line_rate is not None:
                    reports["xml"] = round(float(line_rate) * 100.0, 1)
                    break
            except (OSError, ET.ParseError, ValueError) as exc:
                print(f"Warning: Could not parse {cov_xml}: {exc}", file=sys.stderr)

    go_candidates = (
        os.path.join(".ngpowers", "cache", "coverage", "coverage.out"),
        "coverage.out",
        os.path.join("coverage", "coverage.out"),
    )
    for go_cov_rel in go_candidates:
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

    lcov_candidates = (
        os.path.join(".ngpowers", "cache", "coverage", "lcov.info"),
        "lcov.info",
        os.path.join("coverage", "lcov.info"),
    )
    for lcov_rel in lcov_candidates:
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

    if "lcov" not in reports:
        sum_candidates = (
            os.path.join(".ngpowers", "cache", "coverage", "coverage-summary.json"),
            "coverage-summary.json",
            os.path.join("coverage", "coverage-summary.json"),
        )
        for sum_rel in sum_candidates:
            sum_path = os.path.join(project_root, sum_rel)
            if os.path.isfile(sum_path):
                try:
                    with open(sum_path, "r", encoding="utf-8", errors="ignore") as f:
                        data = json.load(f)
                    pct = (data.get("total") or {}).get("lines", {}).get("pct")
                    if pct is not None:
                        reports["lcov"] = round(float(pct), 1)
                        break
                except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
                    print(f"Warning: Could not parse {sum_rel}: {exc}", file=sys.stderr)

    return reports


def _normalize_cov_path(raw_path: str, project_root: str, go_module: str = "") -> str:
    norm = str(raw_path or "").strip().replace("\\", "/")
    if not norm:
        return ""
    if go_module and norm.startswith(go_module + "/"):
        norm = norm[len(go_module) + 1 :]
    if os.path.isabs(norm):
        try:
            norm = os.path.relpath(os.path.abspath(norm), os.path.abspath(project_root)).replace("\\", "/")
        except ValueError:
            pass
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def _read_go_module_name(project_root: str) -> str:
    go_mod = os.path.join(project_root, "go.mod")
    if not os.path.isfile(go_mod):
        return ""
    try:
        with open(go_mod, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                s = line.strip()
                if s.startswith("module "):
                    return s.split(None, 1)[1].strip()
    except OSError:
        pass
    return ""


def _parse_line_coverage(project_root: str) -> Dict[str, Dict[int, int]]:
    """Parse per-line execution hit counts from coverage.xml, cobertura.xml, coverage.out, and lcov.info."""
    import xml.etree.ElementTree as ET

    line_cov: Dict[str, Dict[int, int]] = {}
    go_module = _read_go_module_name(project_root)

    # 1. XML coverage (cache + root coverage.xml / cobertura.xml)
    for xml_path in _candidate_xml_files(project_root):
        if not os.path.isfile(xml_path):
            continue
        try:
            root = ET.parse(xml_path).getroot()
            for cls in root.findall(".//class"):
                fname = cls.attrib.get("filename", "")
                rel = _normalize_cov_path(fname, project_root)
                if not rel:
                    continue
                bucket = line_cov.setdefault(rel, {})
                for ln in cls.findall("./lines/line"):
                    try:
                        num = int(ln.attrib["number"])
                        hits = int(float(ln.attrib.get("hits", "0")))
                        bucket[num] = max(bucket.get(num, 0), hits)
                    except (KeyError, ValueError):
                        continue
            break
        except (OSError, ET.ParseError, ValueError):
            continue

    # 2. Go coverage.out (cache + root)
    re_go_blk = re.compile(r"^(.+?):(\d+)\.\d+,(\d+)\.\d+\s+\d+\s+(\d+)$")
    for go_rel in (
        os.path.join(".ngpowers", "cache", "coverage", "coverage.out"),
        "coverage.out",
        os.path.join("coverage", "coverage.out"),
    ):
        go_path = os.path.join(project_root, go_rel)
        if not os.path.isfile(go_path):
            continue
        try:
            with open(go_path, "r", encoding="utf-8", errors="ignore") as f:
                for raw in f:
                    s = raw.strip()
                    if not s or s.startswith("mode:"):
                        continue
                    m = re_go_blk.match(s)
                    if not m:
                        continue
                    rel = _normalize_cov_path(m.group(1), project_root, go_module=go_module)
                    if not rel:
                        continue
                    s_ln, e_ln, cnt = int(m.group(2)), int(m.group(3)), int(m.group(4))
                    bucket = line_cov.setdefault(rel, {})
                    for ln in range(s_ln, e_ln + 1):
                        bucket[ln] = max(bucket.get(ln, 0), cnt)
            break
        except (OSError, ValueError):
            continue

    # 3. LCOV (cache + root)
    for lcov_rel in (
        os.path.join(".ngpowers", "cache", "coverage", "lcov.info"),
        "lcov.info",
        os.path.join("coverage", "lcov.info"),
    ):
        lcov_path = os.path.join(project_root, lcov_rel)
        if not os.path.isfile(lcov_path):
            continue
        try:
            curr_file = ""
            with open(lcov_path, "r", encoding="utf-8", errors="ignore") as f:
                for raw in f:
                    s = raw.strip()
                    if s.startswith("SF:"):
                        curr_file = _normalize_cov_path(s[3:], project_root)
                    elif s.startswith("DA:") and curr_file:
                        parts = s[3:].split(",")
                        if len(parts) >= 2:
                            ln = int(parts[0])
                            hits = int(parts[1])
                            bucket = line_cov.setdefault(curr_file, {})
                            bucket[ln] = max(bucket.get(ln, 0), hits)
                    elif s == "end_of_record":
                        curr_file = ""
            break
        except (OSError, ValueError):
            continue

    return line_cov


def _is_test_or_ignored_path(rel_posix: str) -> bool:
    norm = rel_posix.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if any(p in AGENT_ENV_DIRS for p in parts):
        return True
    low = norm.lower()
    fn = os.path.basename(low)
    return (
        "/tests/" in f"/{low}"
        or fn.startswith("test_")
        or fn.endswith("_test.py")
        or fn.endswith("_test.go")
        or fn.endswith(".test.ts")
        or fn.endswith(".test.tsx")
        or fn.endswith(".test.js")
        or fn.endswith(".spec.ts")
        or fn.endswith("_test.rs")
        or "verifyharness" in fn
    )


def _collect_git_changed_lines(project_root: str, base_ref: str = "") -> Dict[str, Set[int]]:
    """Collect changed line numbers from git diff (<base>...HEAD, HEAD, --cached)."""
    root_abs = os.path.abspath(project_root)
    if not os.path.exists(os.path.join(root_abs, ".git")):
        return {}

    eff_base = base_ref
    if not eff_base:
        try:
            from load_config import resolve_repo_target_branch
            eff_base = resolve_repo_target_branch(root_abs, root_abs) or "main"
        except Exception:
            eff_base = "main"

    hunk_re = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
    changed: Dict[str, Set[int]] = {}
    cmds = [
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", f"{eff_base}...HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "HEAD"],
        ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "--cached"],
    ]
    for cmd in cmds:
        ok, stdout, _ = run_cmd(cmd, cwd=root_abs)
        if not ok or not stdout:
            continue
        curr_file: Optional[str] = None
        for line in stdout.splitlines():
            if line.startswith("+++ b/"):
                cand = line[6:].strip().replace("\\", "/")
                curr_file = None if _is_test_or_ignored_path(cand) else cand
            elif line.startswith("+++ /dev/null"):
                curr_file = None
            elif curr_file and line.startswith("@@ "):
                m = hunk_re.match(line)
                if m:
                    start = int(m.group(1))
                    count = int(m.group(2)) if m.group(2) is not None else 1
                    if count > 0:
                        changed.setdefault(curr_file, set()).update(range(start, start + count))

    return {k: v for k, v in changed.items() if v}


def _lookup_file_line_cov(rel_posix: str, line_coverage: Dict[str, Dict[int, int]]) -> Optional[Dict[int, int]]:
    if rel_posix in line_coverage:
        return line_coverage[rel_posix]
    low = rel_posix.lower()
    for cov_path, lines_map in line_coverage.items():
        cov_low = cov_path.lower()
        if cov_low == low or cov_low.endswith("/" + low) or low.endswith("/" + cov_low):
            return lines_map
    return None


def compute_diff_coverage(
    project_root: str,
    line_coverage: Dict[str, Dict[int, int]],
    changed_lines: Dict[str, Set[int]],
    threshold: float = 80.0,
) -> Dict:
    covered_lines = 0
    total_lines = 0
    uncovered_lines: Dict[str, List[int]] = {}
    uncovered_changed_files: List[str] = []

    present_exts = {os.path.splitext(p)[1].lower() for p in line_coverage}
    for rel_posix, ch_lines in sorted(changed_lines.items()):
        file_cov = _lookup_file_line_cov(rel_posix, line_coverage)
        if file_cov is None:
            ext = os.path.splitext(rel_posix)[1].lower()
            if ext and ext in present_exts:
                uncovered_changed_files.append(rel_posix)
            continue

        missed_for_file: List[int] = []
        for ln in sorted(ch_lines):
            if ln in file_cov:
                total_lines += 1
                if file_cov[ln] > 0:
                    covered_lines += 1
                else:
                    missed_for_file.append(ln)
        if missed_for_file:
            uncovered_lines[rel_posix] = missed_for_file[:20]

    available = total_lines > 0
    pct = round((covered_lines / total_lines) * 100.0, 1) if available else None
    passed = (pct >= threshold) if pct is not None else None
    return {
        "available": available,
        "percentage": pct,
        "covered_lines": covered_lines,
        "total_lines": total_lines,
        "threshold": float(threshold),
        "passed": passed,
        "uncovered_lines": uncovered_lines,
        "uncovered_changed_files": uncovered_changed_files,
    }


def _get_coverage_threshold(project_root):
    """Read minimum coverage threshold from ngpowers config (default 80.0)."""
    try:
        from load_config import load_config
        cfg = load_config(project_root) or {}
        val = cfg.get("verify", {}).get("min_test_coverage", 80.0)
        return float(val)
    except (ImportError, OSError, ValueError, TypeError):
        return 80.0


def _get_diff_coverage_threshold(project_root):
    """Read minimum diff coverage threshold from ngpowers config (default 80.0)."""
    try:
        from load_config import load_config
        cfg = load_config(project_root) or {}
        val = cfg.get("verify", {}).get("min_diff_coverage", 80.0)
        return float(val)
    except (ImportError, OSError, ValueError, TypeError):
        return 80.0


def measure_coverage(
    project_root,
    base_ref: str = "",
    diff_min: Optional[float] = None,
    run_python_tests: bool = True,
    with_coverage: bool = False,
):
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
    eff_with_cov = bool(with_coverage) or (os.environ.get("NGPOWERS_WITH_COVERAGE") == "1")
    if has_py_tests and run_python_tests:
        if eff_with_cov and _has_coverage_module():
            cache_dir = _cache_cov_dir(project_root)
            os.makedirs(cache_dir, exist_ok=True)
            cov_env = os.environ.copy()
            cov_env["COVERAGE_FILE"] = os.path.join(cache_dir, ".coverage")
            py_ok, py_out, _ = run_cmd(
                [sys.executable, "-m", "coverage", "run", "-m", "unittest", "discover", "-s", test_dir],
                cwd=project_root,
                env=cov_env,
            )
            if py_ok:
                run_cmd(
                    [sys.executable, "-m", "coverage", "xml", "-o", os.path.join(cache_dir, "coverage.xml")],
                    cwd=project_root,
                    env=cov_env,
                )
        else:
            if eff_with_cov:
                results["python_coverage_hint"] = (
                    "Install 'coverage' (pip install coverage) for automatic Python XML/diff-coverage capture."
                )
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
        results["coverage_report_missing_warning"] = (
            "No real coverage report (coverage.xml, coverage.out, lcov.info, coverage-summary.json) found; "
            "fell back to file-to-test ratio heuristic."
        )

    eff_diff_min = float(diff_min) if diff_min is not None else _get_diff_coverage_threshold(project_root)
    line_cov = _parse_line_coverage(project_root)
    changed_lines = _collect_git_changed_lines(project_root, base_ref=base_ref)
    diff_cov = compute_diff_coverage(project_root, line_cov, changed_lines, threshold=eff_diff_min)
    results["diff_coverage"] = diff_cov

    threshold = results["threshold"]
    results["passed"] = results["overall_percentage"] >= threshold
    if diff_cov["available"]:
        results["passed"] = results["passed"] and bool(diff_cov["passed"])
    return results

def main():
    parser = argparse.ArgumentParser(description="TDD & Code Coverage Enforcement Gate.")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--base", default="", help="Git base ref for diff coverage comparison")
    parser.add_argument("--diff-min", type=float, default=None, help="Minimum diff coverage threshold (%%)")
    parser.add_argument("--no-run", action="store_true", help="Read existing coverage reports without running tests")
    parser.add_argument("--with-coverage", action="store_true", help="Capture Python coverage XML into .ngpowers/cache/coverage/ if coverage package is installed")
    parser.add_argument("--strict", action="store_true", help="Exit 1 when coverage gate fails")
    parser.add_argument("--json", action="store_true", help="Output as JSON.")
    args = parser.parse_args()

    project_root = os.path.abspath(args.project_root) if args.project_root else get_project_root()
    res = measure_coverage(
        project_root,
        base_ref=args.base,
        diff_min=args.diff_min,
        run_python_tests=not args.no_run,
        with_coverage=args.with_coverage,
    )

    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        threshold = res.get("threshold", 80.0)
        label = "Measured Coverage" if res.get("measurement_type") == "measured_report" else "File-to-Test Ratio (heuristic)"
        print("[NGPowers] TDD & Code Coverage Enforcement Gate")
        print("=" * 80)
        print(f"{label}: {res['overall_percentage']}% | Threshold: {threshold}%")
        diff_cov = res.get("diff_coverage") or {}
        if diff_cov.get("available"):
            print(
                f"Diff Coverage: {diff_cov['percentage']}% "
                f"({diff_cov['covered_lines']}/{diff_cov['total_lines']} lines) | "
                f"Threshold: {diff_cov['threshold']}%"
            )
        elif res.get("coverage_report_missing_warning"):
            print(f"[WARN] {res['coverage_report_missing_warning']}")
        if res["passed"]:
            print("[OK] Test coverage satisfies quality requirements.")
        else:
            print(f"[!] Test coverage below threshold ({res['overall_percentage']}% < {threshold}%). Untested files:")
            for uf in res["untested_files"][:5]:
                print(f"  - [{uf}](file:///{uf})")
            if diff_cov.get("available") and not diff_cov.get("passed"):
                print(f"[!] Diff coverage below threshold ({diff_cov['percentage']}% < {diff_cov['threshold']}%).")

    if args.strict and not res["passed"]:
        sys.exit(1)

if __name__ == "__main__":
    main()
