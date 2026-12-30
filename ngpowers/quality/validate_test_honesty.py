#!/usr/bin/env python3
"""
validate_test_honesty.py - Fast (<0.5s) static AST/pattern gate against dishonest & useless tests.

Detects fake-test anti-patterns across Go (*_test.go), Playwright/TS E2E (*.spec.ts),
Python (test_*.py / *_test.py), TS/JS unit (*.test.* / *.spec.js|tsx), Rust (*_test.rs / #[test]),
and C# (*Test*.cs / [Fact]|[Theory]|[Test]|[TestMethod]).
"""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Set, Tuple

try:
    from ngpowers.core.config import AGENT_ENV_DIRS
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".codex", ".qwen", ".vscode", ".gigacode", ".worktrees",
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

RE_TS_ROUTE_CALL = re.compile(r"\b(?:page|context)\.route\s*\(")
RE_FAULT_INJECTION_MARKER = re.compile(r"(?://|/\*)\s*@fault-injection\b")

DEFAULT_TEST_HONESTY_CONFIG: Dict[str, List[str]] = {
    "forbidden_sql_tables": [],
    "forbidden_db_clean_hooks": [],
    "duplicate_e2e_prefixes": [],
    "business_api_tokens": ["/api/"],
    "swallowed_try_markers": ["expect"],
    "custom_assert_helpers": [],
}


def load_test_honesty_config(root: str) -> Dict[str, List[str]]:
    """Load optional project-specific test honesty patterns from .ngpowers/config.yml."""
    cfg = {k: list(v) for k, v in DEFAULT_TEST_HONESTY_CONFIG.items()}
    try:
        from ngpowers.core.config import load_config
        full_cfg = load_config(root) or {}
        custom = full_cfg.get("test_honesty") or {}
        if isinstance(custom, dict):
            for key in cfg:
                if isinstance(custom.get(key), list):
                    cfg[key] = [str(x) for x in custom[key] if str(x).strip()]
    except Exception:
        pass
    return cfg


RE_RUST_CHAR_LITERAL = re.compile(
    r"'(?:[^'\\\r\n]|\\(?:x[0-9a-fA-F]{2}|u\{[0-9a-fA-F_]{1,6}\}|[^\r\n]))'"
)


def extract_brace_block(text: str, open_brace_idx: int, *, rust_mode: bool = False) -> Tuple[str, int]:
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
            elif ch == "'" and rust_mode:
                m_char = RE_RUST_CHAR_LITERAL.match(text, i)
                if m_char is not None:
                    i = m_char.end() - 1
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


def extract_paren_block(text: str, open_paren_idx: int) -> Tuple[str, int]:
    """Extract balanced (...) block starting at open_paren_idx, skipping strings and comments."""
    depth = 0
    i = open_paren_idx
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
            elif ch == "(":
                depth += 1
            elif ch == ")":
                depth -= 1
                if depth == 0:
                    return text[open_paren_idx : i + 1], i + 1
        i += 1
    return text[open_paren_idx:], n


def _split_first_call_arg(call_inner: str) -> Tuple[str, str]:
    """Split call argument list at the first top-level comma, ignoring strings and comments."""
    p_depth = 0
    b_depth = 0
    k_depth = 0
    i = 0
    n = len(call_inner)
    in_str = None
    in_line_comment = False
    in_block_comment = False

    while i < n:
        ch = call_inner[i]
        nxt = call_inner[i + 1] if i + 1 < n else ""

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
            elif ch == "(":
                p_depth += 1
            elif ch == ")":
                p_depth = max(0, p_depth - 1)
            elif ch == "{":
                b_depth += 1
            elif ch == "}":
                b_depth = max(0, b_depth - 1)
            elif ch == "[":
                k_depth += 1
            elif ch == "]":
                k_depth = max(0, k_depth - 1)
            elif ch == "," and p_depth == 0 and b_depth == 0 and k_depth == 0:
                return call_inner[:i], call_inner[i + 1 :]
        i += 1
    return call_inner, ""


def _scan_e2e_route_mocks(content: str, norm_rel: str, biz_tokens: List[str]) -> List[Dict]:
    """Detect business API route mocks and unmarked fault-injections in page/context.route calls."""
    violations: List[Dict] = []
    for m in RE_TS_ROUTE_CALL.finditer(content):
        if _line_is_comment(content, m.start()):
            continue
        call_block, _ = extract_paren_block(content, m.end() - 1)
        call_inner = call_block[1:-1] if call_block.endswith(")") else call_block[1:]
        route_arg, handler_body = _split_first_call_arg(call_inner)
        if not handler_body or not any(tok in route_arg for tok in biz_tokens):
            continue
        has_fulfill = bool(re.search(r"\bfulfill\s*\(", handler_body))
        has_abort = bool(re.search(r"\babort\s*\(", handler_body))
        if not has_fulfill and not has_abort:
            continue

        line_start = content.rfind("\n", 0, m.start()) + 1
        prev1_start = content.rfind("\n", 0, max(0, line_start - 1)) + 1 if line_start > 0 else 0
        preceding = content[prev1_start : m.start()]
        has_fault_marker = bool(
            RE_FAULT_INJECTION_MARKER.search(preceding)
            or RE_FAULT_INJECTION_MARKER.search(handler_body)
        )

        statuses = [int(s) for s in re.findall(r"\bstatus\s*:\s*(\d+)", handler_body)]
        is_pure_fault = (not has_fulfill and has_abort) or (
            has_fulfill and bool(statuses) and all(st >= 400 for st in statuses)
        )
        if has_fault_marker and is_pure_fault:
            continue

        if not has_fault_marker and is_pure_fault:
            detail = f"route({route_arg.strip()}) injects fault response without '// @fault-injection' marker."
        else:
            detail = f"route({route_arg.strip()}) mocks 200/OK response instead of hitting real service / fault-injection marker."
        violations.append({
            "rule": "E2E_BUSINESS_API_MOCK_200",
            "file": norm_rel,
            "line": line_number_at(content, m.start()),
            "detail": detail,
        })
    return violations


def _scan_e2e_hardcoded_waits(content: str, norm_rel: str) -> List[Dict]:
    """Detect hardcoded page.waitForTimeout / this.page.waitForTimeout calls."""
    violations: List[Dict] = []
    re_wait_timeout = re.compile(r"\b(?:page|this\.page)\s*\.\s*waitForTimeout\s*\(")
    for idx, raw_line in enumerate(content.splitlines(), start=1):
        stripped = raw_line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
            continue
        if re_wait_timeout.search(stripped):
            violations.append({
                "rule": "E2E_HARDCODED_WAIT",
                "file": norm_rel,
                "line": idx,
                "detail": "Hardcoded page.waitForTimeout(...) causes flakiness; use Web-First assertions.",
            })
    return violations


def _is_e2e_support_file(low_fn: str, disp_low: str) -> bool:
    """Return True for Playwright Page Object / fixture support files (excluding test specs)."""
    if not low_fn.endswith((".ts", ".tsx", ".js", ".jsx")):
        return False
    if low_fn.endswith((".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.js", ".spec.tsx")):
        return False
    norm = f"/{disp_low}"
    return (
        "/pages/" in norm
        or "/fixtures/" in norm
        or low_fn.startswith("fixtures")
        or low_fn.endswith((".page.ts", ".page.js", ".page.tsx", ".page.jsx"))
    )


def scan_e2e_support_file(
    rel: str,
    root: str,
    config: Optional[Dict[str, List[str]]] = None,
) -> List[Dict]:
    """Scan Page Object / fixture support files for hidden business route mocks and hardcoded waits."""
    abs_p = _resolve_file_path(rel, root)
    content = _read_text_safe(abs_p)
    if content is None:
        return []
    cfg = config or DEFAULT_TEST_HONESTY_CONFIG
    norm_rel = rel.replace("\\", "/")
    biz_tokens = cfg.get("business_api_tokens", ["/api/"]) or ["/api/"]
    violations: List[Dict] = []
    violations.extend(_scan_e2e_route_mocks(content, norm_rel, biz_tokens))
    violations.extend(_scan_e2e_hardcoded_waits(content, norm_rel))
    return violations


def _display_path(abs_fp: str, root: str) -> str:
    """Return posix path relative to root when inside root, otherwise normalized posix abs path."""
    abs_norm = os.path.abspath(abs_fp)
    root_abs = os.path.abspath(root)
    try:
        common = os.path.commonpath([root_abs, abs_norm])
        if os.path.normcase(common) == os.path.normcase(root_abs):
            return os.path.relpath(abs_norm, root_abs).replace("\\", "/")
    except ValueError:
        pass
    return abs_norm.replace("\\", "/")


def _resolve_file_path(path_or_rel: str, root: str) -> str:
    return path_or_rel if os.path.isabs(path_or_rel) else os.path.join(root, path_or_rel)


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


def scan_go_package(
    pkg_dir: str,
    rel_files: List[str],
    root: str,
    extra_helpers: Optional[Set[str]] = None,
) -> List[Dict]:
    violations: List[Dict] = []
    pkg_files: List[Tuple[str, str]] = []
    for rel in rel_files:
        abs_p = _resolve_file_path(rel, root)
        try:
            with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
                pkg_files.append((rel, f.read()))
        except OSError:
            continue

    helpers = scan_go_helper_assert_funcs(pkg_files)
    if extra_helpers:
        helpers.update(extra_helpers)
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
            body, after_idx = extract_brace_block(content, brace_idx)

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
                    "_end_line": line_number_at(content, after_idx - 1),
                    "detail": f"{fn_name} contains 0 assertions or error checks.",
                })

            # 4. Hardcoded time.Sleep inside Go test function
            body_start_line = line_number_at(content, brace_idx)
            for offset, raw_line in enumerate(body.splitlines()):
                stripped = raw_line.strip()
                if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*"):
                    continue
                if "time.Sleep(" in stripped:
                    violations.append({
                        "rule": "GO_HARDCODED_SLEEP",
                        "file": norm_rel,
                        "line": body_start_line + offset,
                        "detail": f"{fn_name} uses hardcoded time.Sleep(...); use deterministic synchronization.",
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
    abs_p = _resolve_file_path(rel, root)
    try:
        with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
            content = f.read()
    except OSError:
        return violations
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

    # 4. Business API mocked via page.route / context.route (allow 4xx/5xx or abort ONLY with @fault-injection)
    biz_tokens = cfg.get("business_api_tokens", ["/api/"]) or ["/api/"]
    violations.extend(_scan_e2e_route_mocks(content, norm_rel, biz_tokens))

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

    # 7. Hardcoded waits (page.waitForTimeout)
    violations.extend(_scan_e2e_hardcoded_waits(content, norm_rel))

    # 8. Conditional isVisible() guard without else branch (silently skips assertions)
    re_cond_visible = re.compile(r"\bif\s*\(\s*await\s+[^\n;{}]+?\.isVisible\s*\([^)]*\)\s*\)\s*\{")
    for m in re_cond_visible.finditer(content):
        line_start = content.rfind("\n", 0, m.start()) + 1
        line_prefix = content[line_start : m.start()].strip()
        if line_prefix.startswith("//") or line_prefix.startswith("/*") or line_prefix.startswith("*"):
            continue
        if_brace = m.end() - 1
        _, after_if = extract_brace_block(content, if_brace)
        if not re.match(r"^\s*else\b", content[after_if:]):
            violations.append({
                "rule": "E2E_CONDITIONAL_VISIBLE_SKIP",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": "Conditional 'if (await ...isVisible())' without 'else' silently skips assertions when element is missing.",
            })

    return violations


def _read_text_safe(abs_p: str) -> Optional[str]:
    try:
        with open(abs_p, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _has_marker_near_line(lines: List[str], line_no: int, marker: str, check_prev: bool = True) -> bool:
    idx = line_no - 1
    if 0 <= idx < len(lines) and marker in lines[idx]:
        return True
    if check_prev and 0 <= idx - 1 < len(lines) and marker in lines[idx - 1]:
        return True
    return False


def _line_is_comment(text: str, pos: int) -> bool:
    line_start = text.rfind("\n", 0, pos) + 1
    prefix = text[line_start:pos].strip()
    return prefix.startswith("//") or prefix.startswith("/*") or prefix.startswith("*")


def _scan_try_catch_swallow(
    content: str,
    norm_rel: str,
    markers: Tuple[str, ...],
    rethrow_tokens: Tuple[str, ...],
    rule_name: str,
    detail: str,
) -> List[Dict]:
    violations: List[Dict] = []
    for m in re.finditer(r"\btry\s*\{", content):
        if _line_is_comment(content, m.start()):
            continue
        try_brace = m.end() - 1
        try_body, after_try = extract_brace_block(content, try_brace)
        if not any(tok in try_body for tok in markers):
            continue
        rem = content[after_try:]
        cm = re.match(r"\s*catch(?:\s*\([^)]*\))?(?:\s*when\s*\([^)]*\))?\s*\{", rem)
        if not cm:
            continue
        catch_brace = after_try + cm.end() - 1
        catch_body, _ = extract_brace_block(content, catch_brace)
        if not any(tok in catch_body for tok in rethrow_tokens):
            violations.append({
                "rule": rule_name,
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": detail,
            })
    return violations


# ---------------------------------------------------------------------------
# Python Test Honesty Scanner (AST-based)
# ---------------------------------------------------------------------------

RE_PY_ASSERT_FUNC_PREFIX = re.compile(r"^(?:assert|verify|check|expect|must)_", re.IGNORECASE)
PY_ASSERT_METHOD_NAMES = frozenset({"fail", "raises", "warns", "approx", "xfail"})


def _py_call_name(func_node: ast.AST) -> str:
    if isinstance(func_node, ast.Name):
        return func_node.id
    if isinstance(func_node, ast.Attribute):
        return func_node.attr
    return ""


def _py_full_dotted_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _py_full_dotted_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    if isinstance(node, ast.Call):
        return _py_full_dotted_name(node.func)
    return ""


def _py_node_has_assertion(node: ast.AST, helper_names: Set[str]) -> bool:
    for sub in ast.walk(node):
        if isinstance(sub, ast.Assert):
            return True
        if isinstance(sub, ast.Call):
            cname = _py_call_name(sub.func)
            low = cname.lower()
            if (
                low.startswith("assert")
                or low in PY_ASSERT_METHOD_NAMES
                or RE_PY_ASSERT_FUNC_PREFIX.match(cname)
                or cname in helper_names
            ):
                return True
    return False


def _py_stmts_have_assertion(stmts: List[ast.stmt], helper_names: Set[str]) -> bool:
    return any(_py_node_has_assertion(s, helper_names) for s in stmts)


def _scan_python_helper_assert_funcs(tree: ast.AST) -> Set[str]:
    helpers: Set[str] = set()
    candidates: List[Tuple[str, ast.AST]] = []
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and not node.name.startswith("test_"):
            candidates.append((node.name, node))

    changed = True
    while changed:
        changed = False
        for name, node in candidates:
            if name not in helpers and _py_node_has_assertion(node, helpers):
                helpers.add(name)
                changed = True
    return helpers


def _py_is_unconditional_skip_decorator(dec: ast.AST) -> Optional[str]:
    dotted = _py_full_dotted_name(dec)
    if dotted in ("unittest.skip", "pytest.mark.skip", "mark.skip"):
        return dotted
    return None


def scan_python_test(
    rel: str,
    root: str,
    extra_helpers: Optional[Set[str]] = None,
) -> List[Dict]:
    abs_p = _resolve_file_path(rel, root)
    content = _read_text_safe(abs_p)
    if content is None:
        return []

    try:
        tree = ast.parse(content, filename=rel)
    except SyntaxError:
        return []

    norm_rel = rel.replace("\\", "/")
    lines = content.splitlines()
    helpers = _scan_python_helper_assert_funcs(tree)
    if extra_helpers:
        helpers.update(extra_helpers)
    violations: List[Dict] = []

    def _visit_stmt_list(stmts: List[ast.stmt]) -> None:
        for node in stmts:
            if isinstance(node, ast.ClassDef):
                for dec in node.decorator_list:
                    dec_name = _py_is_unconditional_skip_decorator(dec)
                    if dec_name and not _has_marker_near_line(lines, dec.lineno, "@allow-skip"):
                        violations.append({
                            "rule": "PY_SKIPPED_TEST",
                            "file": norm_rel,
                            "line": dec.lineno,
                            "detail": f"Unconditional @{dec_name} skips test class '{node.name}' without '# @allow-skip'.",
                        })
                _visit_stmt_list(node.body)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                for dec in node.decorator_list:
                    dec_name = _py_is_unconditional_skip_decorator(dec)
                    if dec_name and not _has_marker_near_line(lines, dec.lineno, "@allow-skip"):
                        violations.append({
                            "rule": "PY_SKIPPED_TEST",
                            "file": norm_rel,
                            "line": dec.lineno,
                            "detail": f"Unconditional @{dec_name} skips test '{node.name}' without '# @allow-skip'.",
                        })

                if node.name.startswith("test_"):
                    start_ln = min([node.lineno] + [d.lineno for d in node.decorator_list])
                    allow_zero = any(
                        "@allow-zero-assert" in lines[ln - 1]
                        for ln in range(max(1, start_ln - 1), node.lineno + 1)
                        if 1 <= ln <= len(lines)
                    )
                    if not allow_zero and not _py_stmts_have_assertion(node.body, helpers):
                        end_ln = getattr(node, "end_lineno", None) or node.lineno
                        violations.append({
                            "rule": "PY_ZERO_ASSERT",
                            "file": norm_rel,
                            "line": node.lineno,
                            "_end_line": end_ln,
                            "detail": f"{node.name}() contains 0 assertions or verification checks.",
                        })

                    # Inspect body of test_* function for swallows, tautologies, skips, and sleeps
                    for sub in ast.walk(node):
                        if isinstance(sub, ast.Try):
                            if _py_stmts_have_assertion(sub.body, helpers):
                                for h in sub.handlers:
                                    has_raise = any(isinstance(x, ast.Raise) for x in ast.walk(h))
                                    if not has_raise and not _py_stmts_have_assertion(h.body, helpers):
                                        violations.append({
                                            "rule": "PY_SWALLOWED_ASSERT",
                                            "file": norm_rel,
                                            "line": sub.lineno,
                                            "detail": "try/except block swallows assertion failure without raise or assertion in handler.",
                                        })
                                        break
                        elif isinstance(sub, ast.Assert):
                            is_taut = False
                            if isinstance(sub.test, ast.Constant) and bool(sub.test.value) is True:
                                is_taut = True
                            elif (
                                isinstance(sub.test, ast.Compare)
                                and len(sub.test.ops) == 1
                                and len(sub.test.comparators) == 1
                                and isinstance(sub.test.ops[0], (ast.Eq, ast.Is))
                                and isinstance(sub.test.left, ast.Constant)
                                and isinstance(sub.test.comparators[0], ast.Constant)
                                and type(sub.test.left.value) is type(sub.test.comparators[0].value)
                                and sub.test.left.value == sub.test.comparators[0].value
                            ):
                                is_taut = True
                            if is_taut:
                                violations.append({
                                    "rule": "PY_TAUTOLOGY_ASSERT",
                                    "file": norm_rel,
                                    "line": sub.lineno,
                                    "detail": "Tautological constant assert always evaluates to True.",
                                })
                        elif isinstance(sub, ast.Call):
                            dotted = _py_full_dotted_name(sub.func)
                            cname = _py_call_name(sub.func)
                            if (
                                dotted in ("self.skipTest", "pytest.skip")
                                and not _has_marker_near_line(lines, sub.lineno, "@allow-skip")
                            ):
                                violations.append({
                                    "rule": "PY_SKIPPED_TEST",
                                    "file": norm_rel,
                                    "line": sub.lineno,
                                    "detail": f"Unconditional {dotted}(...) skips test without '# @allow-skip'.",
                                })
                            elif (
                                dotted in ("time.sleep", "asyncio.sleep")
                                and not _has_marker_near_line(lines, sub.lineno, "@allow-sleep", check_prev=False)
                            ):
                                violations.append({
                                    "rule": "PY_HARDCODED_SLEEP",
                                    "file": norm_rel,
                                    "line": sub.lineno,
                                    "detail": f"{dotted}(...) inside {node.name} causes flakiness/slowness.",
                                })
                            elif cname == "assertTrue" and len(sub.args) == 1:
                                a0 = sub.args[0]
                                if isinstance(a0, ast.Constant) and bool(a0.value) is True:
                                    violations.append({
                                        "rule": "PY_TAUTOLOGY_ASSERT",
                                        "file": norm_rel,
                                        "line": sub.lineno,
                                        "detail": "assertTrue(<truthy constant>) is a tautology.",
                                    })
                            elif cname == "assertFalse" and len(sub.args) == 1:
                                a0 = sub.args[0]
                                if isinstance(a0, ast.Constant) and isinstance(a0.value, bool) and a0.value is False:
                                    violations.append({
                                        "rule": "PY_TAUTOLOGY_ASSERT",
                                        "file": norm_rel,
                                        "line": sub.lineno,
                                        "detail": "assertFalse(False) is a tautology.",
                                    })
                            elif cname in ("assertEqual", "assertIs") and len(sub.args) >= 2:
                                a0, a1 = sub.args[0], sub.args[1]
                                if (
                                    isinstance(a0, ast.Constant)
                                    and isinstance(a1, ast.Constant)
                                    and type(a0.value) is type(a1.value)
                                    and a0.value == a1.value
                                ):
                                    violations.append({
                                        "rule": "PY_TAUTOLOGY_ASSERT",
                                        "file": norm_rel,
                                        "line": sub.lineno,
                                        "detail": f"{cname} compares identical constant literals.",
                                    })

    _visit_stmt_list(tree.body)
    return violations


# ---------------------------------------------------------------------------
# TS/JS Unit Test Honesty Scanner
# ---------------------------------------------------------------------------

RE_TS_UNIT_ASSERT_SIGNAL = re.compile(
    r"\bexpect\s*\(|\bassert(?:\.\w+|\s*\()|\.toThrow\b|\.rejects\b|\.resolves\b",
)


def _scan_ts_unit_helpers(content: str, include_class_methods: bool = False) -> Set[str]:
    helpers: Set[str] = set()
    fn_re = re.compile(
        r"(?:function\s+(\w+)\s*\([^)]*\)\s*(?::[^{]+)?\{|\bconst\s+(\w+)\s*=\s*(?:async\s*)?\([^)]*\)\s*(?::[^{=]+)?=>\s*\{)"
    )
    for m in fn_re.finditer(content):
        name = m.group(1) or m.group(2)
        if not name:
            continue
        body, _ = extract_brace_block(content, m.end() - 1)
        if RE_TS_UNIT_ASSERT_SIGNAL.search(body):
            helpers.add(name)
    if include_class_methods:
        ignored_kw = {"if", "else", "for", "while", "switch", "catch", "constructor", "test", "it", "describe", "function"}
        method_re = re.compile(r"^\s*(?:public\s+|private\s+|protected\s+)?(?:async\s+)?(\w+)\s*\([^)]*\)\s*(?::[^{=]+)?\{", re.MULTILINE)
        for m in method_re.finditer(content):
            name = m.group(1)
            if not name or name in ignored_kw:
                continue
            body, _ = extract_brace_block(content, m.end() - 1)
            if RE_TS_UNIT_ASSERT_SIGNAL.search(body):
                helpers.add(name)
    return helpers


def scan_ts_unit_test(
    rel: str,
    root: str,
    extra_helpers: Optional[Set[str]] = None,
) -> List[Dict]:
    abs_p = _resolve_file_path(rel, root)
    content = _read_text_safe(abs_p)
    if content is None:
        return []

    norm_rel = rel.replace("\\", "/")
    lines = content.splitlines()
    helpers = _scan_ts_unit_helpers(content)
    if extra_helpers:
        helpers.update(extra_helpers)
    violations: List[Dict] = []

    violations.extend(
        _scan_try_catch_swallow(
            content,
            norm_rel,
            markers=("expect", "assert"),
            rethrow_tokens=("throw ", "expect(", "fail("),
            rule_name="TS_UNIT_SWALLOWED_EXPECT",
            detail="try/catch block swallows assertion failure without rethrowing.",
        )
    )

    re_skip = re.compile(r"\b(?:test|it|describe)\.(skip|todo)\s*\(|\b(xit|xdescribe|xtest)\s*\(")
    for m in re_skip.finditer(content):
        if _line_is_comment(content, m.start()):
            continue
        ln = line_number_at(content, m.start())
        if not _has_marker_near_line(lines, ln, "@allow-skip"):
            violations.append({
                "rule": "TS_UNIT_SKIPPED_TEST",
                "file": norm_rel,
                "line": ln,
                "detail": f"Skipped unit test '{m.group(0).strip()}' hides unverified behavior without '// @allow-skip'.",
            })

    re_tautology = re.compile(
        r"expect\s*\(\s*(true|false|\d+|['\"][^'\"]*['\"])\s*\)\s*\.\s*(?:toBe|toEqual|toStrictEqual)\s*\(\s*\1\s*\)"
        r"|expect\s*\(\s*true\s*\)\s*\.\s*toBeTruthy\s*\(\s*\)"
    )
    for m in re_tautology.finditer(content):
        if not _line_is_comment(content, m.start()):
            violations.append({
                "rule": "TS_UNIT_TAUTOLOGY_ASSERT",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"Tautological constant assertion '{m.group(0).strip()}' always passes.",
            })

    re_test_block = re.compile(
        r"\b(?:test|it)\s*\(\s*[^,\n]+,\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_]\w*)\s*=>\s*\{"
        r"|\b(?:test|it)\s*\(\s*[^,\n]+,\s*(?:async\s*)?function(?:\s+\w+)?\s*\([^)]*\)\s*\{"
    )
    for m in re_test_block.finditer(content):
        if _line_is_comment(content, m.start()):
            continue
        ln = line_number_at(content, m.start())
        if _has_marker_near_line(lines, ln, "@allow-zero-assert"):
            continue
        body, after_idx = extract_brace_block(content, m.end() - 1)
        has_assert = bool(RE_TS_UNIT_ASSERT_SIGNAL.search(body))
        if not has_assert and helpers:
            has_assert = any(re.search(rf"\b{re.escape(h)}\s*\(", body) for h in helpers)
        if not has_assert:
            violations.append({
                "rule": "TS_UNIT_ZERO_ASSERT",
                "file": norm_rel,
                "line": ln,
                "_end_line": line_number_at(content, after_idx - 1),
                "detail": "Unit test block contains 0 assertions.",
            })

    re_sleep = re.compile(r"\bnew\s+Promise\b[^\n;]*\bsetTimeout\s*\(")
    for idx, raw_line in enumerate(lines, start=1):
        stripped = raw_line.strip()
        if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*") or "@allow-sleep" in stripped:
            continue
        if re_sleep.search(stripped):
            violations.append({
                "rule": "TS_UNIT_HARDCODED_SLEEP",
                "file": norm_rel,
                "line": idx,
                "detail": "Hardcoded setTimeout Promise sleep causes slow/flaky unit tests.",
            })

    return violations


# ---------------------------------------------------------------------------
# Rust Test Honesty Scanner
# ---------------------------------------------------------------------------

RE_RUST_ASSERT_SIGNAL = re.compile(
    r"\b(?:assert|assert_eq|assert_ne|debug_assert|debug_assert_eq|debug_assert_ne|"
    r"prop_assert|prop_assert_eq|panic|insta::assert|assert_matches)\w*\s*!"
)


def _scan_rust_helper_assert_funcs(content: str) -> Set[str]:
    helpers: Set[str] = set()
    re_fn = re.compile(r"\b(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*(?:<[^>]*>)?\s*\([^)]*\)(?:\s*->[^{]+)?\s*\{")
    for m in re_fn.finditer(content):
        name = m.group(1)
        pre_window = content[max(0, m.start() - 120) : m.start()]
        if re.search(r"#\[(?:\w+::)*test\b", pre_window):
            continue
        body, _ = extract_brace_block(content, m.end() - 1, rust_mode=True)
        if RE_RUST_ASSERT_SIGNAL.search(body):
            helpers.add(name)
    return helpers


def scan_rust_test(
    rel: str,
    root: str,
    extra_helpers: Optional[Set[str]] = None,
) -> List[Dict]:
    abs_p = _resolve_file_path(rel, root)
    content = _read_text_safe(abs_p)
    if content is None:
        return []

    norm_rel = rel.replace("\\", "/")
    lines = content.splitlines()
    helpers = _scan_rust_helper_assert_funcs(content)
    if extra_helpers:
        helpers.update(extra_helpers)
    violations: List[Dict] = []

    re_ignore = re.compile(r"#\[ignore(?:\s*=\s*[^\]]+)?\]")
    for m in re_ignore.finditer(content):
        if _line_is_comment(content, m.start()):
            continue
        ln = line_number_at(content, m.start())
        if not _has_marker_near_line(lines, ln, "@allow-skip"):
            violations.append({
                "rule": "RUST_IGNORED_TEST",
                "file": norm_rel,
                "line": ln,
                "detail": "Ignored Rust test '#[ignore]' skips verification without '// @allow-skip'.",
            })

    re_tautology = re.compile(
        r"\bassert!\s*\(\s*true\s*\)"
        r"|\bassert_eq!\s*\(\s*(true|false|\d+|\"[^\"]*\")\s*,\s*\1\s*\)"
    )
    for m in re_tautology.finditer(content):
        if not _line_is_comment(content, m.start()):
            violations.append({
                "rule": "RUST_TAUTOLOGY_ASSERT",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"Tautological assertion '{m.group(0).strip()}' always passes.",
            })

    re_test_fn = re.compile(
        r"((?:#\[[^\]]+\]\s*)+)(?:pub\s+)?(?:async\s+)?fn\s+(\w+)\s*(?:<[^>]*>)?\s*\([^)]*\)(?:\s*->[^{]+)?\s*\{"
    )
    for m in re_test_fn.finditer(content):
        attrs = m.group(1)
        fn_name = m.group(2)
        if not re.search(r"#\[(?:tokio::|async_std::)?test\b", attrs):
            continue
        brace_idx = m.end() - 1
        body, after_idx = extract_brace_block(content, brace_idx, rust_mode=True)
        fn_line = line_number_at(content, m.start())
        attr_end_line = line_number_at(content, brace_idx)
        allow_zero = any(
            "@allow-zero-assert" in lines[ln - 1]
            for ln in range(fn_line, attr_end_line + 1)
            if 1 <= ln <= len(lines)
        )
        if not allow_zero and "#[should_panic" not in attrs:
            has_assert = bool(RE_RUST_ASSERT_SIGNAL.search(body))
            if not has_assert and helpers:
                has_assert = any(re.search(rf"\b{re.escape(h)}\s*\(", body) for h in helpers)
            if not has_assert:
                violations.append({
                    "rule": "RUST_ZERO_ASSERT",
                    "file": norm_rel,
                    "line": attr_end_line,
                    "_end_line": line_number_at(content, after_idx - 1),
                    "detail": f"Rust test '{fn_name}' contains 0 assertions.",
                })

        body_start_line = attr_end_line
        for offset, raw_line in enumerate(body.splitlines()):
            stripped = raw_line.strip()
            if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*") or "@allow-sleep" in stripped:
                continue
            if "thread::sleep(" in stripped or "tokio::time::sleep(" in stripped:
                violations.append({
                    "rule": "RUST_HARDCODED_SLEEP",
                    "file": norm_rel,
                    "line": body_start_line + offset,
                    "detail": f"Rust test '{fn_name}' uses hardcoded sleep(...); use deterministic synchronization.",
                })

    return violations


# ---------------------------------------------------------------------------
# C# Test Honesty Scanner
# ---------------------------------------------------------------------------

RE_CS_ASSERT_SIGNAL = re.compile(
    r"\bAssert\.\w+|\.Should\w*\s*\(|\b\w+\.Verify(?:All)?\s*\(|\bThrows\w*\s*[<(]|\bExpect\s*\("
)


def _scan_csharp_helper_assert_funcs(content: str) -> Set[str]:
    helpers: Set[str] = set()
    re_method = re.compile(
        r"\b(?:private|protected|internal|public)\s+(?:static\s+)?(?:async\s+)?[\w<>\[\]?]+\s+(\w+)\s*\([^)]*\)\s*\{"
    )
    for m in re_method.finditer(content):
        name = m.group(1)
        pre_window = content[max(0, m.start() - 120) : m.start()]
        if re.search(r"\[(?:Fact|Theory|Test|TestMethod)\b", pre_window):
            continue
        body, _ = extract_brace_block(content, m.end() - 1)
        if RE_CS_ASSERT_SIGNAL.search(body):
            helpers.add(name)
    return helpers


def scan_csharp_test(
    rel: str,
    root: str,
    extra_helpers: Optional[Set[str]] = None,
) -> List[Dict]:
    abs_p = _resolve_file_path(rel, root)
    content = _read_text_safe(abs_p)
    if content is None:
        return []

    norm_rel = rel.replace("\\", "/")
    lines = content.splitlines()
    helpers = _scan_csharp_helper_assert_funcs(content)
    if extra_helpers:
        helpers.update(extra_helpers)
    violations: List[Dict] = []

    violations.extend(
        _scan_try_catch_swallow(
            content,
            norm_rel,
            markers=("Assert.", ".Should"),
            rethrow_tokens=("throw", "Assert.Fail"),
            rule_name="CS_SWALLOWED_ASSERT",
            detail="try/catch block swallows C# assertion failure without rethrowing.",
        )
    )

    re_skip = re.compile(r"\[(?:Fact|Theory)\s*\([^]]*\bSkip\s*=|\[Ignore(?:\s*\([^)]*\))?\]")
    for m in re_skip.finditer(content):
        if _line_is_comment(content, m.start()):
            continue
        ln = line_number_at(content, m.start())
        if not _has_marker_near_line(lines, ln, "@allow-skip"):
            violations.append({
                "rule": "CS_SKIPPED_TEST",
                "file": norm_rel,
                "line": ln,
                "detail": "Skipped C# test hides unverified behavior without '// @allow-skip'.",
            })

    re_tautology = re.compile(
        r"\bAssert\.True\s*\(\s*true\s*\)"
        r"|\bAssert\.(?:False|IsFalse)\s*\(\s*false\s*\)"
        r"|\bAssert\.(?:Equal|AreEqual)\s*\(\s*(true|false|\d+|\"[^\"]*\")\s*,\s*\1\s*\)"
    )
    for m in re_tautology.finditer(content):
        if not _line_is_comment(content, m.start()):
            violations.append({
                "rule": "CS_TAUTOLOGY_ASSERT",
                "file": norm_rel,
                "line": line_number_at(content, m.start()),
                "detail": f"Tautological assertion '{m.group(0).strip()}' always passes.",
            })

    re_test_method = re.compile(
        r"((?:\[[^\]]+\]\s*)+)(?:public|internal|private|protected)\s+(?:async\s+)?[\w<>\[\]?]+\s+(\w+)\s*\([^)]*\)\s*\{"
    )
    for m in re_test_method.finditer(content):
        attrs = m.group(1)
        fn_name = m.group(2)
        if not re.search(r"\[(?:Fact|Theory|Test|TestMethod)\b", attrs):
            continue
        brace_idx = m.end() - 1
        body, after_idx = extract_brace_block(content, brace_idx)
        attr_line = line_number_at(content, m.start())
        method_line = line_number_at(content, brace_idx)
        allow_zero = any(
            "@allow-zero-assert" in lines[ln - 1]
            for ln in range(attr_line, method_line + 1)
            if 1 <= ln <= len(lines)
        )
        if not allow_zero and "[ExpectedException" not in attrs:
            has_assert = bool(RE_CS_ASSERT_SIGNAL.search(body))
            if not has_assert and helpers:
                has_assert = any(re.search(rf"\b{re.escape(h)}\s*\(", body) for h in helpers)
            if not has_assert:
                violations.append({
                    "rule": "CS_ZERO_ASSERT",
                    "file": norm_rel,
                    "line": method_line,
                    "_end_line": line_number_at(content, after_idx - 1),
                    "detail": f"C# test method '{fn_name}' contains 0 assertions.",
                })

        for offset, raw_line in enumerate(body.splitlines()):
            stripped = raw_line.strip()
            if stripped.startswith("//") or stripped.startswith("/*") or stripped.startswith("*") or "@allow-sleep" in stripped:
                continue
            if "Thread.Sleep(" in stripped or "Task.Delay(" in stripped:
                violations.append({
                    "rule": "CS_HARDCODED_SLEEP",
                    "file": norm_rel,
                    "line": method_line + offset,
                    "detail": f"C# test '{fn_name}' uses hardcoded sleep/delay; use deterministic synchronization.",
                })

    return violations


RE_DIFF_HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def _is_excluded_git_rel(rel_git: str) -> bool:
    rel_git_norm = rel_git.replace("\\", "/")
    git_parts = [p for p in rel_git_norm.split("/") if p]
    return any(p in EXCLUDED_DIRS for p in git_parts)


def _discover_git_repos_with_base(root: str, base_ref: str = "") -> List[Tuple[str, str]]:
    """Discover git repositories under root (including external test roots) and resolve their base ref."""
    root_abs = os.path.abspath(root)
    repo_paths: List[str] = []
    seen_repos: Set[str] = set()
    if os.path.exists(os.path.join(root_abs, ".git")):
        seen_repos.add(os.path.normcase(root_abs))
        repo_paths.append(root_abs)
    try:
        from ngpowers.core.config import discover_git_repos, get_external_test_roots, resolve_repo_target_branch
        for entry in discover_git_repos(root_abs):
            r_abs = os.path.abspath(entry["path"])
            r_norm = os.path.normcase(r_abs)
            if r_norm not in seen_repos:
                seen_repos.add(r_norm)
                repo_paths.append(r_abs)
        for ext_entry in get_external_test_roots(root_abs):
            g_root = ext_entry.get("git_root")
            if g_root:
                g_abs = os.path.abspath(g_root)
                g_norm = os.path.normcase(g_abs)
                if g_norm not in seen_repos:
                    seen_repos.add(g_norm)
                    repo_paths.append(g_abs)
    except Exception:
        resolve_repo_target_branch = None

    resolved: List[Tuple[str, str]] = []
    for r_abs in repo_paths:
        if base_ref:
            eff_base = base_ref
        elif resolve_repo_target_branch is not None:
            eff_base = resolve_repo_target_branch(r_abs, root_abs) or "main"
        else:
            eff_base = "main"
        resolved.append((r_abs, eff_base))
    return resolved


def _collect_git_changed_files(root: str, base_ref: str = "") -> Optional[Set[str]]:
    """Collect posix paths (root-relative inside root, or normalized abs outside) modified in git."""
    root_abs = os.path.abspath(root)
    repos = _discover_git_repos_with_base(root_abs, base_ref=base_ref)
    if not repos:
        return None

    changed: Set[str] = set()
    for r_abs, eff_base in repos:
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
                        if not rel_git or _is_excluded_git_rel(rel_git):
                            continue
                        abs_fp = os.path.abspath(os.path.join(r_abs, rel_git))
                        changed.add(_display_path(abs_fp, root_abs))
            except Exception:
                continue
    return changed


def _collect_git_changed_lines(
    root: str,
    base_ref: str = "",
) -> Optional[Dict[str, Optional[Tuple[Set[int], Set[int]]]]]:
    """Collect changed line numbers per file across discovered git repos.

    Returns None when no git repository is found. Otherwise maps normalized
    absolute path -> (added_lines, touched_lines), or None for untracked files.
    """
    repos = _discover_git_repos_with_base(root, base_ref=base_ref)
    if not repos:
        return None

    changed: Dict[str, Optional[Tuple[Set[int], Set[int]]]] = {}
    for r_abs, eff_base in repos:
        diff_cmds = [
            ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", f"{eff_base}...HEAD"],
            ["git", "-c", "core.quotepath=false", "diff", "-U0", "--no-color", "HEAD"],
            ["git", "-c", "core.quotepath=false", "diff", "-U0", "--cached", "--no-color"],
        ]
        for cmd in diff_cmds:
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
            except Exception:
                continue
            if cp.returncode != 0 or not cp.stdout:
                continue

            current_fp: Optional[str] = None
            for raw_ln in cp.stdout.splitlines():
                if raw_ln.startswith("diff --git "):
                    current_fp = None
                elif raw_ln.startswith("+++ "):
                    if raw_ln.startswith("+++ /dev/null"):
                        current_fp = None
                    elif raw_ln.startswith("+++ b/"):
                        rel_git = raw_ln[6:]
                        if not rel_git or _is_excluded_git_rel(rel_git):
                            current_fp = None
                        else:
                            current_fp = os.path.normcase(os.path.abspath(os.path.join(r_abs, rel_git)))
                    else:
                        current_fp = None
                elif current_fp is not None:
                    hm = RE_DIFF_HUNK.match(raw_ln)
                    if hm:
                        start = int(hm.group(1))
                        count = int(hm.group(2)) if hm.group(2) is not None else 1
                        entry = changed.get(current_fp)
                        if entry is None:
                            if current_fp in changed:
                                continue
                            added: Set[int] = set()
                            touched: Set[int] = set()
                            changed[current_fp] = (added, touched)
                        else:
                            added, touched = entry
                        if count > 0:
                            rng = range(start, start + count)
                            added.update(rng)
                            touched.update(rng)
                        else:
                            touched.add(max(1, start))

        untracked_cmd = ["git", "-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard"]
        try:
            cp = subprocess.run(
                untracked_cmd,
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
                    if not rel_git or _is_excluded_git_rel(rel_git):
                        continue
                    norm_fp = os.path.normcase(os.path.abspath(os.path.join(r_abs, rel_git)))
                    if norm_fp not in changed:
                        changed[norm_fp] = None
        except Exception:
            pass

    return changed


def _collect_cross_file_helpers(scan_roots: List[str], root: str) -> Dict[str, Set[str]]:
    """Collect assertion helper names from shared conftest/fixtures/PageObject/TestBase/common helper files."""
    buckets: Dict[str, Set[str]] = {
        "python": set(),
        "ts": set(),
        "rust": set(),
        "csharp": set(),
        "go": set(),
    }
    seen: Set[str] = set()
    for scan_root in scan_roots:
        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and d not in ("target", "obj", "__pycache__")]
            for fn in sorted(filenames):
                abs_fp = os.path.abspath(os.path.join(dirpath, fn))
                abs_norm = os.path.normcase(abs_fp)
                if abs_norm in seen:
                    continue
                seen.add(abs_norm)
                disp_low = _display_path(abs_fp, root).lower()
                low_fn = fn.lower()

                if low_fn == "conftest.py":
                    txt = _read_text_safe(abs_fp)
                    if txt:
                        try:
                            buckets["python"].update(_scan_python_helper_assert_funcs(ast.parse(txt, filename=fn)))
                        except SyntaxError:
                            pass
                elif low_fn.endswith((".ts", ".tsx", ".js", ".jsx")) and not low_fn.endswith(
                    (".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.ts", ".spec.js", ".spec.tsx")
                ):
                    if (
                        low_fn.startswith("fixtures")
                        or "/fixtures/" in f"/{disp_low}"
                        or "page" in low_fn
                    ):
                        txt = _read_text_safe(abs_fp)
                        if txt:
                            buckets["ts"].update(_scan_ts_unit_helpers(txt, include_class_methods=True))
                elif low_fn.endswith(".cs") and (
                    low_fn.endswith("testbase.cs") or "asserthelper" in low_fn
                ):
                    txt = _read_text_safe(abs_fp)
                    if txt:
                        buckets["csharp"].update(_scan_csharp_helper_assert_funcs(txt))
                elif low_fn.endswith(".rs") and (
                    disp_low.endswith("common/mod.rs") or "test_helpers" in low_fn
                ):
                    txt = _read_text_safe(abs_fp)
                    if txt:
                        buckets["rust"].update(_scan_rust_helper_assert_funcs(txt))
    return buckets


def _normalize_custom_helpers(raw_list: List[str]) -> Set[str]:
    out: Set[str] = set()
    for raw in raw_list:
        tok = str(raw or "").strip()
        if not tok:
            continue
        out.add(tok)
        if "." in tok:
            out.add(tok.split(".")[-1])
    return out


def _empty_audit_result(scan_mode: str, t0: float) -> Dict:
    return {
        "passed": True,
        "scan_mode": scan_mode,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000, 1),
        "scanned_go_test_files": 0,
        "scanned_e2e_spec_files": 0,
        "scanned_python_test_files": 0,
        "scanned_ts_unit_test_files": 0,
        "scanned_rust_test_files": 0,
        "scanned_csharp_test_files": 0,
        "total_violations": 0,
        "by_rule": {},
        "violations": [],
    }


def run_audit(
    root: str,
    exclude_patterns: List[str],
    diff_only: Any = False,
    base_ref: str = "",
    config_root: Optional[str] = None,
    include_external_roots: bool = True,
) -> Dict:
    t0 = time.perf_counter()
    cfg = load_test_honesty_config(config_root or root)

    changed_lines_map: Optional[Dict[str, Optional[Tuple[Set[int], Set[int]]]]] = None
    changed_abs_filter: Optional[Set[str]] = None
    scan_mode = "full"
    if diff_only is True or diff_only == "auto":
        changed_lines_map = _collect_git_changed_lines(root, base_ref=base_ref)
        if changed_lines_map is not None:
            scan_mode = "diff"
            changed_abs_filter = set(changed_lines_map.keys())
            if not changed_abs_filter:
                return _empty_audit_result(scan_mode, t0)

    tbls = [re.escape(t) for t in cfg.get("forbidden_sql_tables", []) if t]
    hooks = [re.escape(h) for h in cfg.get("forbidden_db_clean_hooks", []) if h]
    re_fake_insert = re.compile(rf"INSERT\s+INTO\s+(?:public\.)?\"?({'|'.join(tbls)})\"?", re.IGNORECASE) if tbls else None
    re_hook_clean = re.compile(rf"\b(?:{'|'.join(hooks)})\s*\(") if hooks else None

    go_pkgs: Dict[str, List[str]] = {}
    e2e_specs: List[str] = []
    e2e_support_files: List[str] = []
    py_tests: List[str] = []
    ts_unit_tests: List[str] = []
    rust_tests: List[str] = []
    cs_tests: List[str] = []
    seen_files: Set[str] = set()

    ts_unit_exts = (".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.js", ".spec.tsx")

    scan_roots: List[str] = [os.path.abspath(root)]
    if include_external_roots:
        try:
            from ngpowers.core.config import get_external_test_roots
            for ext_entry in get_external_test_roots(root):
                if ext_entry.get("is_external") and ext_entry.get("abs_path"):
                    scan_roots.append(ext_entry["abs_path"])
        except Exception:
            pass

    for scan_root in scan_roots:
        for dirpath, dirnames, filenames in os.walk(scan_root):
            dirnames[:] = [d for d in dirnames if d not in EXCLUDED_DIRS and d not in ("target", "obj", "__pycache__")]
            for fn in sorted(filenames):
                abs_fp = os.path.abspath(os.path.join(dirpath, fn))
                abs_norm = os.path.normcase(abs_fp)
                if abs_norm in seen_files:
                    continue
                seen_files.add(abs_norm)

                disp_fp = _display_path(abs_fp, root)
                if any(pat in disp_fp for pat in exclude_patterns):
                    continue
                in_scope = changed_abs_filter is None or abs_norm in changed_abs_filter
                if fn.endswith("_test.go"):
                    pkg_key = os.path.dirname(disp_fp)
                    go_pkgs.setdefault(pkg_key, []).append(disp_fp)
                elif fn.endswith(".spec.ts"):
                    if in_scope:
                        e2e_specs.append(disp_fp)
                elif _is_e2e_support_file(fn.lower(), disp_fp.lower()):
                    if in_scope:
                        e2e_support_files.append(disp_fp)
                elif fn.endswith(ts_unit_exts):
                    if in_scope:
                        ts_unit_tests.append(disp_fp)
                elif fn.endswith(".py") and (fn.startswith("test_") or fn.endswith("_test.py")):
                    if in_scope:
                        py_tests.append(disp_fp)
                elif fn.endswith(".rs") and in_scope:
                    if fn.endswith("_test.rs"):
                        rust_tests.append(disp_fp)
                    else:
                        txt = _read_text_safe(abs_fp) or ""
                        if any(tok in txt for tok in ("#[test]", "#[tokio::test]", "#[async_std::test]")):
                            rust_tests.append(disp_fp)
                elif fn.endswith(".cs") and in_scope:
                    low_fn = fn.lower()
                    if "test" in low_fn or "spec" in low_fn or "/tests/" in f"/{disp_fp.lower()}":
                        txt = _read_text_safe(abs_fp) or ""
                        if any(tok in txt for tok in ("[Fact", "[Theory", "[Test]", "[TestMethod]")):
                            cs_tests.append(disp_fp)

    has_pending_go = any(
        any(os.path.normcase(os.path.abspath(_resolve_file_path(f, root))) in changed_abs_filter for f in files)
        for files in go_pkgs.values()
    ) if changed_abs_filter is not None else bool(go_pkgs)

    if not (has_pending_go or e2e_specs or e2e_support_files or py_tests or ts_unit_tests or rust_tests or cs_tests):
        return _empty_audit_result(scan_mode, t0)

    custom_helpers = _normalize_custom_helpers(cfg.get("custom_assert_helpers", []))
    cross_helpers = _collect_cross_file_helpers(scan_roots, root)

    violations: List[Dict] = []
    scanned_go_files = 0
    go_extra = cross_helpers["go"] | custom_helpers
    py_extra = cross_helpers["python"] | custom_helpers
    ts_extra = cross_helpers["ts"] | custom_helpers
    rs_extra = cross_helpers["rust"] | custom_helpers
    cs_extra = cross_helpers["csharp"] | custom_helpers

    for pkg_rel, files in sorted(go_pkgs.items()):
        if changed_abs_filter is not None:
            pkg_changed = [
                f for f in files
                if os.path.normcase(os.path.abspath(_resolve_file_path(f, root))) in changed_abs_filter
            ]
            if not pkg_changed:
                continue
            scanned_go_files += len(pkg_changed)
            pkg_changed_set = set(pkg_changed)
            # Scan whole package so helper assertions in sibling test files are recognized,
            # then keep violations strictly on changed test files.
            pkg_viols = scan_go_package(pkg_rel, files, root, extra_helpers=go_extra)
            violations.extend(v for v in pkg_viols if v.get("file") in pkg_changed_set)
        else:
            scanned_go_files += len(files)
            violations.extend(scan_go_package(pkg_rel, files, root, extra_helpers=go_extra))
    for spec_rel in sorted(e2e_specs):
        violations.extend(scan_e2e_spec(spec_rel, root, cfg, re_fake_insert, re_hook_clean))
    for sup_rel in sorted(e2e_support_files):
        violations.extend(scan_e2e_support_file(sup_rel, root, cfg))
    for py_rel in sorted(py_tests):
        violations.extend(scan_python_test(py_rel, root, extra_helpers=py_extra))
    for ts_rel in sorted(ts_unit_tests):
        violations.extend(scan_ts_unit_test(ts_rel, root, extra_helpers=ts_extra))
    for rs_rel in sorted(rust_tests):
        violations.extend(scan_rust_test(rs_rel, root, extra_helpers=rs_extra))
    for cs_rel in sorted(cs_tests):
        violations.extend(scan_csharp_test(cs_rel, root, extra_helpers=cs_extra))

    if scan_mode == "diff" and changed_lines_map is not None:
        filtered_violations: List[Dict] = []
        for v in violations:
            norm_fp = os.path.normcase(os.path.abspath(_resolve_file_path(v["file"], root)))
            if norm_fp not in changed_lines_map:
                continue
            entry = changed_lines_map[norm_fp]
            if entry is None:
                filtered_violations.append(v)
                continue
            added_lines, touched_lines = entry
            if str(v.get("rule", "")).endswith("_ZERO_ASSERT"):
                start_ln = v["line"]
                end_ln = v.get("_end_line", start_ln)
                if any(start_ln <= ln <= end_ln for ln in touched_lines):
                    filtered_violations.append(v)
            elif v["line"] in added_lines:
                filtered_violations.append(v)
        violations = filtered_violations

    for v in violations:
        for k in [k for k in v if k.startswith("_")]:
            del v[k]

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
        "scanned_python_test_files": len(py_tests),
        "scanned_ts_unit_test_files": len(ts_unit_tests),
        "scanned_rust_test_files": len(rust_tests),
        "scanned_csharp_test_files": len(cs_tests),
        "total_violations": len(violations),
        "by_rule": by_rule,
        "violations": violations,
    }


def _resolve_default_roots() -> Tuple[str, str]:
    """Return (scan_root, config_root), keeping CWD inside a polyrepo child repo or linked worktree."""
    try:
        from ngpowers.core.config import find_git_root, get_project_root
        cfg_root = os.path.abspath(get_project_root())
        cwd_git = find_git_root(os.getcwd())
        if cwd_git:
            cwd_git_abs = os.path.abspath(cwd_git)
            if os.path.normcase(cwd_git_abs) != os.path.normcase(cfg_root):
                return cwd_git_abs, cfg_root
        return cfg_root, cfg_root
    except Exception:
        cwd = os.path.abspath(os.getcwd())
        return cwd, cwd


def _default_project_root() -> str:
    return _resolve_default_roots()[0]


def _aggregate_target_audits(target_results: List[Tuple[str, str, Dict]]) -> Dict:
    """Aggregate multiple per-worktree/component honesty audits into a single report."""
    total_elapsed = sum(float(r.get("elapsed_ms") or 0.0) for _, _, r in target_results)
    counts = {
        "scanned_go_test_files": 0,
        "scanned_e2e_spec_files": 0,
        "scanned_python_test_files": 0,
        "scanned_ts_unit_test_files": 0,
        "scanned_rust_test_files": 0,
        "scanned_csharp_test_files": 0,
    }
    violations: List[Dict] = []
    by_rule: Dict[str, int] = {}
    modes: Set[str] = set()
    multi = len(target_results) > 1
    for label, _, res in target_results:
        modes.add(str(res.get("scan_mode") or "full"))
        for key in counts:
            counts[key] += int(res.get(key) or 0)
        for v in res.get("violations") or []:
            item = dict(v)
            if multi and label and not str(item.get("file", "")).startswith(f"{label}/"):
                item["file"] = f"{label}/{item['file']}"
            violations.append(item)
            by_rule[item["rule"]] = by_rule.get(item["rule"], 0) + 1
    return {
        "passed": len(violations) == 0,
        "scan_mode": "diff" if modes == {"diff"} else ("full" if modes == {"full"} else "mixed"),
        "elapsed_ms": round(total_elapsed, 1),
        **counts,
        "total_violations": len(violations),
        "by_rule": by_rule,
        "violations": violations,
        "targets": [path for _, path, _ in target_results],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Static Test Honesty Gate (<0.5s)")
    parser.add_argument("pos_root", nargs="?", default=None, help="Optional positional root directory")
    parser.add_argument("--root", "--project-root", "--dir", dest="root", default=None, help="Root directory of target codebase (defaults to active repo/worktree or project root)")
    parser.add_argument("--task", default="", help="Optional Task ID to scope audit to registered worktree(s)/component repos in state.db")
    parser.add_argument("--db", default=None, help="Optional custom path to SQLite state.db")
    parser.add_argument("--diff", "--changed-only", dest="diff_only", action="store_true", default=None, help="Scan only git-changed test files (default when git changes exist)")
    parser.add_argument("--full", "--all", dest="diff_only", action="store_false", help="Scan all test files across the entire repository")
    parser.add_argument("--base", default="", help="Optional Git base ref for diff scope")
    parser.add_argument("--exclude", action="append", default=[], help="Substring path pattern(s) to exclude")
    parser.add_argument("--json", action="store_true", help="Print full JSON report")
    parser.add_argument("--report-only", action="store_true", help="Exit 0 even when violations exist")
    args = parser.parse_args()

    explicit_root = args.pos_root or args.root
    default_scan_root, cfg_root = _resolve_default_roots()
    diff_mode = "auto" if args.diff_only is None else args.diff_only

    if args.task and not explicit_root:
        try:
            from ngpowers.core.config import resolve_task_verification_targets
            targets = resolve_task_verification_targets(
                project_root=cfg_root,
                task_id=args.task,
                db_path=args.db,
            ) or []
        except Exception:
            targets = []
        if targets:
            target_results = []
            for target in targets:
                t_path = target["path"]
                t_label = str(target.get("label") or os.path.basename(t_path)).strip()
                t_res = run_audit(
                    t_path,
                    args.exclude,
                    diff_only=diff_mode,
                    base_ref=args.base or str(target.get("base_ref") or ""),
                    config_root=cfg_root,
                    include_external_roots=False,
                )
                target_results.append((t_label, t_path, t_res))
            result = _aggregate_target_audits(target_results)
        elif not os.path.exists(os.path.join(cfg_root, ".git")):
            err_payload = {
                "passed": False,
                "status": "error",
                "message": f"No active worktrees or component repositories resolved for task '{args.task}' (pass --root/--dir explicitly).",
                "total_violations": 0,
                "by_rule": {},
                "violations": [],
            }
            if args.json:
                print(json.dumps(err_payload, indent=2, ensure_ascii=False))
            else:
                print(f"[TestHonestyGate] ERROR: {err_payload['message']}", file=sys.stderr)
            sys.exit(1)
        else:
            result = run_audit(cfg_root, args.exclude, diff_only=diff_mode, base_ref=args.base, config_root=cfg_root)
    else:
        root = os.path.abspath(explicit_root) if explicit_root else default_scan_root
        eff_cfg_root = cfg_root if (not explicit_root) else root
        if explicit_root:
            try:
                common = os.path.commonpath([os.path.normcase(cfg_root), os.path.normcase(root)])
                if common == os.path.normcase(cfg_root) and os.path.normcase(root) != os.path.normcase(cfg_root):
                    eff_cfg_root = cfg_root
            except ValueError:
                pass
        is_sub_scope = os.path.normcase(root) != os.path.normcase(eff_cfg_root)
        result = run_audit(
            root,
            args.exclude,
            diff_only=diff_mode,
            base_ref=args.base,
            config_root=eff_cfg_root,
            include_external_roots=not is_sub_scope,
        )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        status = "PASSED" if result["passed"] else "BLOCKED"
        extra_counts = []
        for label, key in (
            ("Py", "scanned_python_test_files"),
            ("TS", "scanned_ts_unit_test_files"),
            ("Rust", "scanned_rust_test_files"),
            ("C#", "scanned_csharp_test_files"),
        ):
            val = int(result.get(key, 0) or 0)
            if val > 0:
                extra_counts.append(f"{label}: {val}")
        extra_str = (", " + ", ".join(extra_counts)) if extra_counts else ""
        print(
            f"[TestHonestyGate] {status} (mode={result['scan_mode']}) in {result['elapsed_ms']} ms | "
            f"Go files: {result['scanned_go_test_files']}, E2E specs: {result['scanned_e2e_spec_files']}{extra_str} | "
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
