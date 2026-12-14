#!/usr/bin/env python3
"""
validate_test_honesty.py - Fast (<0.5s) static AST/pattern gate against dishonest & useless tests.

Detects fake-test anti-patterns across Go (*_test.go) and Playwright/TS E2E (*.spec.ts):
  1. GO_RECOVER_SWALLOW: 'defer func() { recover() }()' used to swallow nil-pointer panics for fake coverage.
  2. GO_UNMET_SQLMOCK / GO_ZERO_ASSERT: sqlmock.New() without ExpectationsWereMet(), or Test*(t *testing.T) with 0 checks.
  3. E2E_SWALLOWED_EXPECT: 'try { ... expect(...) ... } catch {}' that silently swallows assertion failures.
  4. E2E_SELF_FULFILLING_SQL / E2E_PARALLEL_TRUNCATE_RACE: Configurable via config.yml -> test_honesty section.
  5. E2E_BUSINESS_API_MOCK_200: 'page.route' + 'route.fulfill' faking 200/201 JSON on business routes without '// @fault-injection'.
  6. E2E_SKIPPED_TEST / E2E_TAUTOLOGY_ASSERT: Skipped Playwright tests without '// @allow-skip' and trivial constant assertions like expect(true).toBe(true).
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:  # mutate: disable  # equivalent: bootstrap path loop
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):  # mutate: disable  # equivalent: bootstrap walk
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:  # mutate: disable  # equivalent: sys.path bootstrap
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
try:
    from load_config import AGENT_ENV_DIRS
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })

EXCLUDED_DIRS: Set[str] = {
    ".git",
    "node_modules",
    ".next",
    ".venv",
    "venv",
    "vendor",
    "playwright-report",
    "test-results",
    "dist",
    "build",
} | set(AGENT_ENV_DIRS)

RE_GO_TEST_FUNC = re.compile(r"^func\s+(Test\w+)\s*\(\s*(\w+)\s*\*testing\.T\s*\)\s*\{", re.MULTILINE)
RE_GO_RECOVER_SWALLOW = re.compile(r"defer\s+func\s*\(\s*\)\s*\{\s*(?:_\s*=\s*)?recover\s*\(\s*\)\s*;?\s*\}\s*\(\s*\)")
RE_GO_ASSERT_SIGNAL = re.compile(
    r"\b(?:assert|require)\.\w+|\b\w+\.(?:Fatal|Fatalf|Error|Errorf|Fail|FailNow)\s*\("
    r"|\b(?:assert|verify|check|expect|must)\w*\s*\(\s*t\b",
    re.IGNORECASE,
)

RE_TS_ROUTE_API = re.compile(
    r"page\.route\s*\(\s*([^\n,]+),\s*async\s*\([^)]*\)\s*=>\s*\{",
    re.MULTILINE,
)

DEFAULT_TEST_HONESTY_CONFIG: Dict[str, List[str]] = {
    "forbidden_sql_tables": [],
    "forbidden_db_clean_hooks": [],
    "duplicate_e2e_prefixes": [],
    "business_api_tokens": ["/api/"],
    "swallowed_try_markers": ["expect"],
}


def load_test_honesty_config(root: str) -> Dict[str, List[str]]:
    """Load optional project-specific test honesty patterns from .ngpowers/config.yml."""
    cfg = {k: list(v) for k, v in DEFAULT_TEST_HONESTY_CONFIG.items()}
    try:
        from load_config import load_config
        full_cfg = load_config(root) or {}
        custom = full_cfg.get("test_honesty") or {}
        if isinstance(custom, dict):
            for key in cfg:
                if isinstance(custom.get(key), list):
                    cfg[key] = [str(x) for x in custom[key] if str(x).strip()]
    except Exception:
        pass
    return cfg


def extract_brace_block(text: str, open_brace_idx: int) -> Tuple[str, int]:
    """Extract balanced {...} block starting at open_brace_idx, skipping strings and comments."""
    depth = 0
    i = open_brace_idx
    n = len(text)
    in_str = None
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""

        if in_line_comment:
            if ch == "\n":
                in_line_comment = False
        elif in_block_comment:
            if ch == "*" and nxt == "/":
                in_block_comment = False
                i += 1
        elif in_str:
            if ch == "\\" and in_str != "`":
                i += 1
            elif ch == in_str:
                in_str = None
        else:
            if ch == "/" and nxt == "/":
                in_line_comment = True
                i += 1
            elif ch == "/" and nxt == "*":
                in_block_comment = True
                i += 1
            elif ch in ("'", '"', "`"):
                in_str = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    return text[open_brace_idx : i + 1], i + 1
        i += 1
    return text[open_brace_idx:], n


def line_number_at(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def scan_go_helper_assert_funcs(pkg_files: List[Tuple[str, str]]) -> Set[str]:
    """Find helper functions in the same Go package that call t.Helper() or t.Fatal/assert/require."""
    helpers: Set[str] = set()
    re_helper_fn = re.compile(r"^func\s+(?:\([^)]+\)\s*)?(\w+)\s*\(([^)]*\*testing\.(?:T|TB)[^)]*)\)\s*(?:[^{]*)\{", re.MULTILINE)
    for _, content in pkg_files:
        for m in re_helper_fn.finditer(content):
            fn_name = m.group(1)
            if fn_name.startswith("Test"):
                continue
            brace_idx = m.end() - 1
            body, _ = extract_brace_block(content, brace_idx)
            if RE_GO_ASSERT_SIGNAL.search(body) or "ExpectationsWereMet" in body:
                helpers.add(fn_name)
    return helpers


def scan_go_package(pkg_dir: str, rel_files: List[str], root: str) -> List[Dict]:
    violations: List[Dict] = []
    pkg_files: List[Tuple[str, str]] = []
    for rel in rel_files:
        abs_p = os.path.join(root, rel)
        try:
            with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
                pkg_files.append((rel, f.read()))
        except OSError:
            continue

    helpers = scan_go_helper_assert_funcs(pkg_files)
    pkg_has_sqlmock_helper_cleanup = any(
        "t.Cleanup" in content and "ExpectationsWereMet" in content
        for _, content in pkg_files
    )

    for rel, content in pkg_files:
        norm_rel = rel.replace("\\", "/")

        # 1. Nil-panic coverage padding via defer func() { recover() }()
        for m in RE_GO_RECOVER_SWALLOW.finditer(content):
            violations.append({
                "rule": "GO_RECOVER_SWALLOW",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": "Swallowed panic via defer func() { recover() }() without assertion.",
            })

        # 2. sqlmock.New without ExpectationsWereMet
        if "sqlmock.New" in content and "ExpectationsWereMet" not in content and not pkg_has_sqlmock_helper_cleanup:
            first_pos = content.find("sqlmock.New")
            violations.append({
                "rule": "GO_UNMET_SQLMOCK",
                "file": norm_rel,
                "line": line_number_at(content, first_pos),
                "detail": "sqlmock.New() used in file without any mock.ExpectationsWereMet() verification.",
            })

        # 3. Test*(t *testing.T) with zero assertions
        for m in RE_GO_TEST_FUNC.finditer(content):
            fn_name = m.group(1)
            t_var = m.group(2)
            brace_idx = m.end() - 1
            body, _ = extract_brace_block(content, brace_idx)

            has_assert = bool(RE_GO_ASSERT_SIGNAL.search(body)) or ("ExpectationsWereMet" in body)
            if not has_assert and t_var != "t":
                if re.search(rf"\b{re.escape(t_var)}\.(?:Fatal|Fatalf|Error|Errorf|Fail|FailNow)\s*\(", body):
                    has_assert = True
            if not has_assert and helpers:
                for h_name in helpers:
                    if re.search(rf"\b{re.escape(h_name)}\s*\(", body):
                        has_assert = True
                        break

            if not has_assert:
                violations.append({
                    "rule": "GO_ZERO_ASSERT",
                    "file": norm_rel,
                    "line": line_number_at(content, m.start()),
                    "detail": f"{fn_name} contains 0 assertions or error checks.",
                })

    return violations


def scan_e2e_spec(
    rel: str,
    root: str,
    config: Optional[Dict[str, List[str]]] = None,
    re_fake_insert: Optional[re.Pattern] = None,
    re_hook_clean: Optional[re.Pattern] = None,
) -> List[Dict]:
    violations: List[Dict] = []
    abs_p = os.path.join(root, rel)
    try:
        with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return violations

    cfg = config or DEFAULT_TEST_HONESTY_CONFIG
    norm_rel = rel.replace("\\", "/")

    # 1. Duplicate/orphan E2E path check (configurable via config.yml -> test_honesty.duplicate_e2e_prefixes)
    for bad_prefix in cfg.get("duplicate_e2e_prefixes", []):
        if norm_rel.startswith(bad_prefix) or norm_rel == bad_prefix:
            violations.append({
                "rule": "E2E_DUPLICATE_OR_ORPHAN_SPEC",
                "file": norm_rel,
                "line": 1,
                "detail": f"E2E spec matches disallowed path pattern '{bad_prefix}'.",
            })
            break

    # 2. Swallowed expect inside try { ... expect ... } catch { ... }
    swallow_markers = cfg.get("swallowed_try_markers", ["expect"]) or ["expect"]
    for m in re.finditer(r"\btry\s*\{", content):
        try_brace = m.end() - 1
        try_body, after_try = extract_brace_block(content, try_brace)
        if not any(tok in try_body for tok in swallow_markers):
            continue
        rem = content[after_try:]
        cm = re.match(r"\s*catch(?:\s*\([^)]*\))?\s*\{", rem)
        if not cm:
            continue
        catch_brace = after_try + cm.end() - 1
        catch_body, _ = extract_brace_block(content, catch_brace)
        if "throw " not in catch_body and "expect(" not in catch_body and "test.fail" not in catch_body:
            violations.append({
                "rule": "E2E_SWALLOWED_EXPECT",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": "try/catch block swallows assertion or precondition failure without rethrowing.",
            })

    # 3. Manual self-fulfilling SQL INSERT inside test(...) body or per-spec DB TRUNCATE in hooks
    precondition_spans: List[Tuple[int, int]] = []
    for hm in re.finditer(r"\btest\.(?:beforeAll|beforeEach)\s*\([^\n]*?=>\s*\{", content):
        b_idx = hm.end() - 1
        _, after_b = extract_brace_block(content, b_idx)
        precondition_spans.append((b_idx, after_b))

    if re_fake_insert is not None:
        for m in re_fake_insert.finditer(content):
            pos = m.start()
            if any(s <= pos < e for s, e in precondition_spans):
                continue
            violations.append({
                "rule": "E2E_SELF_FULFILLING_SQL",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"Manual SQL INSERT INTO {m.group(1)} inside test(...) body masks broken backend worker/consumer.",
            })

    if re_hook_clean is not None:
        for m in re_hook_clean.finditer(content):
            line_start = content.rfind("\n", 0, m.start()) + 1
            line_end = content.find("\n", m.start())
            line_txt = content[line_start : line_end if line_end != -1 else len(content)]
            if "import " in line_txt:
                continue
            violations.append({
                "rule": "E2E_PARALLEL_TRUNCATE_RACE",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"Per-spec DB cleanup helper '{m.group(0).strip()}' races with parallel Playwright workers.",
            })

    # 4. Business API mocked with 200/201 via page.route + route.fulfill
    biz_tokens = cfg.get("business_api_tokens", ["/api/"]) or ["/api/"]
    for m in RE_TS_ROUTE_API.finditer(content):
        route_arg = m.group(1)
        brace_idx = m.end() - 1
        handler_body, _ = extract_brace_block(content, brace_idx)
        pre_start = max(0, content.rfind("\n", 0, max(0, m.start() - 120)))
        preceding = content[pre_start : m.start()]
        if "@fault-injection" in preceding or "@fault-injection" in handler_body:
            continue
        if "fulfill" not in handler_body:
            continue
        is_business_route = any(tok in route_arg for tok in biz_tokens)
        if not is_business_route:
            continue

        statuses = [int(s) for s in re.findall(r"status\s*:\s*(\d+)", handler_body)]
        is_pure_fault = bool(statuses) and all(st >= 400 or st == 204 for st in statuses)
        if not is_pure_fault:
            violations.append({
                "rule": "E2E_BUSINESS_API_MOCK_200",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"page.route({route_arg.strip()}) mocks 200/OK response instead of hitting real service / fault-injection marker.",
            })

    # 5. Skipped E2E tests without explicit '// @allow-skip' opt-out
    for m in re.finditer(r"\b(?:test|it|describe)\.(skip|fixme)\s*\(", content):
        line_start = content.rfind("\n", 0, m.start()) + 1
        prev_start = content.rfind("\n", 0, max(0, line_start - 1)) + 1
        line_end = content.find("\n", m.start())
        ctx_window = content[prev_start : line_end if line_end != -1 else len(content)]
        if "@allow-skip" in ctx_window:
            continue
        violations.append({
            "rule": "E2E_SKIPPED_TEST",
            "file": norm_rel,
            "line": line_number_at(content, m.start()),
            "detail": f"Skipped E2E block '.{m.group(1)}(...)' hides unverified behavior without '// @allow-skip'.",
        })

    # 6. Tautological constant assertions like expect(true).toBe(true)
    re_tautology = re.compile(
        r"expect\s*\(\s*(true|false|\d+|['\"][^'\"]*['\"])\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\s*\(\s*\1\s*\)"
        r"|expect\s*\(\s*true\s*\)\s*\.\s*toBeTruthy\s*\(\s*\)"
    )
    for m in re_tautology.finditer(content):
        violations.append({
            "rule": "E2E_TAUTOLOGY_ASSERT",
            "file": norm_rel,
            "line": line_number_at(content, m.start()),
            "detail": f"Tautological constant assertion '{m.group(0).strip()}' always passes without testing real behavior.",
        })

    return violations


def _collect_git_changed_files(root: str, base_ref: str = "") -> Optional[Set[str]]:
    """Collect posix paths (relative to `root`) modified in git diff/working tree/untracked files."""
    root_abs = os.path.abspath(root)
    repo_paths: List[str] = []
    seen_repos: Set[str] = set()
    if os.path.exists(os.path.join(root_abs, ".git")):
        seen_repos.add(os.path.normcase(root_abs))
        repo_paths.append(root_abs)
    try:
        from load_config import discover_git_repos, resolve_repo_target_branch
        for entry in discover_git_repos(root_abs):
            r_abs = os.path.abspath(entry["path"])
            r_norm = os.path.normcase(r_abs)
            if r_norm not in seen_repos:
                seen_repos.add(r_norm)
                repo_paths.append(r_abs)
    except Exception:
        resolve_repo_target_branch = None

    if not repo_paths:
        return None

    changed: Set[str] = set()
    for r_abs in repo_paths:
        if base_ref:
            eff_base = base_ref
        elif resolve_repo_target_branch is not None:
            eff_base = resolve_repo_target_branch(r_abs, root_abs) or "main"
        else:
            eff_base = "main"

        cmds = [
            ["git", "-c", "core.quotepath=false", "diff", "--name-only", f"{eff_base}...HEAD"],
            ["git", "-c", "core.quotepath=false", "diff", "--name-only", "HEAD"],
            ["git", "-c", "core.quotepath=false", "diff", "--cached", "--name-only"],
            ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"],
        ]
        for cmd in cmds:
            try:
                cp = subprocess.run(
                    cmd,
                    cwd=r_abs,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                )
                if cp.returncode == 0 and cp.stdout:
                    for raw_ln in cp.stdout.splitlines():
                        rel_git = raw_ln.strip()
                        if not rel_git:
                            continue
                        abs_fp = os.path.abspath(os.path.join(r_abs, rel_git))
                        try:
                            rel_to_root = os.path.relpath(abs_fp, root_abs).replace("\\", "/")
                        except ValueError:
                            continue
                        rel_to_root_norm = rel_to_root.replace("\\", "/")
                        parts = [p for p in rel_to_root_norm.split("/") if p]
                        if any(p in EXCLUDED_DIRS for p in parts):
                            continue
                        if not rel_to_root_norm.startswith("../") and rel_to_root_norm != "..":
                            changed.add(rel_to_root_norm)
            except Exception:
                continue
    return changed


def run_audit(
    root: str,
    exclude_patterns: List[str],
    diff_only: Any = False,
    base_ref: str = "",
) -> Dict:
    t0 = time.perf_counter()
    cfg = load_test_honesty_config(root)

    changed_filter: Optional[Set[str]] = None
    scan_mode = "full"
    if diff_only is True:
        changed = _collect_git_changed_files(root, base_ref=base_ref)
        if changed is not None:
            changed_filter = changed
            scan_mode = "diff"
    elif diff_only == "auto":
        changed = _collect_git_changed_files(root, base_ref=base_ref)
        if changed:
            changed_filter = changed
            scan_mode = "diff"

    tbls = [re.escape(t) for t in cfg.get("forbidden_sql_tables", []) if t]
    hooks = [re.escape(h) for h in cfg.get("forbidden_db_clean_hooks", []) if h]
    re_fake_insert = re.compile(rf"INSERT\s+INTO\s+(?:public\.)?\"?({'|'.join(tbls)})\"?", re.IGNORECASE) if tbls else None
    re_hook_clean = re.compile(rf"\b(?:{'|'.join(hooks)})\s*\(") if hooks else None

    go_pkgs: Dict[str, List[str]] = {}
    e2e_specs: List[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS]
        for fn in sorted(filenames):
            abs_fp = os.path.join(dirpath, fn)
            rel_fp = os.path.relpath(abs_fp, root).replace("\\", "/")
            if any(pat in rel_fp for pat in exclude_patterns):
                continue
            if fn.endswith("_test.go"):
                pkg_rel = os.path.dirname(rel_fp)
                go_pkgs.setdefault(pkg_rel, []).append(rel_fp)
            elif fn.endswith(".spec.ts"):
                if changed_filter is None or rel_fp in changed_filter:
                    e2e_specs.append(rel_fp)

    violations: List[Dict] = []
    scanned_go_files = 0
    for pkg_rel, files in sorted(go_pkgs.items()):
        if changed_filter is not None:
            pkg_changed = [f for f in files if f in changed_filter]
            if not pkg_changed:
                continue
            scanned_go_files += len(pkg_changed)
            # Scan whole package so helper assertions in sibling test files are recognized,
            # then keep violations strictly on changed test files.
            pkg_viols = scan_go_package(pkg_rel, files, root)
            violations.extend(v for v in pkg_viols if v.get("file") in changed_filter)
        else:
            scanned_go_files += len(files)
            violations.extend(scan_go_package(pkg_rel, files, root))
    for spec_rel in sorted(e2e_specs):
        violations.extend(scan_e2e_spec(spec_rel, root, cfg, re_fake_insert, re_hook_clean))

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 1)
    by_rule: Dict[str, int] = {}
    for v in violations:
        by_rule[v["rule"]] = by_rule.get(v["rule"], 0) + 1

    return {
        "passed": len(violations) == 0,
        "scan_mode": scan_mode,
        "elapsed_ms": elapsed_ms,
        "scanned_go_test_files": scanned_go_files,
        "scanned_e2e_spec_files": len(e2e_specs),
        "total_violations": len(violations),
        "by_rule": by_rule,
        "violations": violations,
    }


def _default_project_root() -> str:
    try:
        from load_config import get_project_root
        return get_project_root()
    except Exception:
        return os.getcwd()


def main() -> None:
    parser = argparse.ArgumentParser(description="Static Test Honesty Gate (<0.5s)")
    parser.add_argument("pos_root", nargs="?", default=None, help="Optional positional root directory")
    parser.add_argument("--root", "--project-root", "--dir", dest="root", default=None, help="Root directory of target codebase (defaults to active NGPowers project root)")
    parser.add_argument("--diff", "--changed-only", dest="diff_only", action="store_true", default=None, help="Scan only git-changed test files (default when git changes exist)")
    parser.add_argument("--full", "--all", dest="diff_only", action="store_false", help="Scan all test files across the entire repository")
    parser.add_argument("--base", default="", help="Optional Git base ref for diff scope")
    parser.add_argument("--exclude", action="append", default=[], help="Substring path pattern(s) to exclude")
    parser.add_argument("--json", action="store_true", help="Print full JSON report")
    parser.add_argument("--report-only", action="store_true", help="Exit 0 even when violations exist")
    args = parser.parse_args()

    root = os.path.abspath(args.pos_root or args.root or _default_project_root())
    diff_mode = "auto" if args.diff_only is None else args.diff_only
    result = run_audit(root, args.exclude, diff_only=diff_mode, base_ref=args.base)

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        status = "PASSED" if result["passed"] else "BLOCKED"
        print(
            f"[TestHonestyGate] {status} (mode={result['scan_mode']}) in {result['elapsed_ms']} ms | "
            f"Go files: {result['scanned_go_test_files']}, E2E specs: {result['scanned_e2e_spec_files']} | "
            f"Violations: {result['total_violations']}"
        )
        for rule, cnt in sorted(result["by_rule"].items()):
            print(f"  - {rule}: {cnt}")
        for v in result["violations"][:40]:
            print(f"    * {v['file']}:{v['line']} [{v['rule']}] {v['detail']}")
        if len(result["violations"]) > 40:
            print(f"    ... and {len(result['violations']) - 40} more violations.")

    if not result["passed"] and not args.report_only:
        sys.exit(1)


if __name__ == "__main__":
    main()
