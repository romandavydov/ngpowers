#!/usr/bin/env python3
"""
mutation_runner.py - Zero-dependency, cross-platform Python AST mutation testing runner.

Supports:
  - Diff-first mode (--diff, --staged, --since <git-ref>) for fast local and PR runs.
  - Targeted file/directory mode (--target <path>).
  - Config-driven critical core runs (--config .ngpowers/mutation.yml).
  - Baseline ratcheting (--save-baseline / --check-baseline --tolerance <float>).
  - Automatic test-to-module mapping, PYTHONDONTWRITEBYTECODE=1 safety, and
    guaranteed original-source restoration on exit or interrupt.
"""

import argparse
import ast
import atexit
import dataclasses
import fnmatch
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple


try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


DISABLE_MARKERS = ("mutate: disable", "pragma: no mutate", "no-mutate")
DEFAULT_EXCLUDE_FUNCTIONS = frozenset({"_bootstrap_ngpowers"})
NOISY_CALL_NAMES = frozenset({"print", "debug", "info", "warning", "warn", "error", "exception", "critical"})

COMPARE_MUTATIONS = {
    ast.Eq: ast.NotEq,
    ast.NotEq: ast.Eq,
    ast.Lt: ast.LtE,
    ast.LtE: ast.Lt,
    ast.Gt: ast.GtE,
    ast.GtE: ast.Gt,
    ast.In: ast.NotIn,
    ast.NotIn: ast.In,
    ast.Is: ast.IsNot,
    ast.IsNot: ast.Is,
}

BOOLOP_MUTATIONS = {
    ast.And: ast.Or,
    ast.Or: ast.And,
}

BINOP_MUTATIONS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
    ast.FloorDiv: ast.Div,
    ast.Mod: ast.FloorDiv,
    ast.Pow: ast.Mult,
}

AUGASSIGN_MUTATIONS = {
    ast.Add: ast.Sub,
    ast.Sub: ast.Add,
    ast.Mult: ast.Div,
    ast.Div: ast.Mult,
}

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
DEFAULT_BASELINE_TIMEOUT = 120.0
DEFAULT_MAX_IMPORTED_TESTS = 6
STANDARD_TEST_BASES = frozenset({"TestCase", "IsolatedAsyncioTestCase", "object"})
SETUP_TEARDOWN_METHODS = frozenset({"setUp", "tearDown", "setUpClass", "tearDownClass"})


class TimeBudgetExceeded(Exception):
    """Raised when the overall wall-clock budget is exhausted before mutating a target."""


@dataclasses.dataclass(frozen=True)
class Mutant:
    """Single deterministic AST mutation site."""

    mutant_id: str
    file_path: str
    lineno: int
    end_lineno: int
    col_offset: int
    end_col_offset: int
    kind: str
    original_code: str
    mutated_code: str


@dataclasses.dataclass
class MutantResult:
    """Execution outcome for a single mutant."""

    mutant: Mutant
    status: str  # KILLED | SURVIVED | TIMEOUT | ERROR
    duration_sec: float
    details: str = ""


@dataclasses.dataclass
class TargetSummary:
    """Aggregated mutation metrics for a single target file."""

    file_path: str
    total: int
    killed: int
    survived: int
    timeout: int
    errors: int
    score: float
    duration_sec: float
    survived_mutants: List[Dict[str, object]]
    file_hash: str


def compute_score(killed: int, timeout: int, survived: int) -> float:
    """Return mutation score percentage (timeouts count as killed)."""
    effective_total = killed + timeout + survived
    if effective_total == 0:
        return 100.0
    return round(((killed + timeout) / effective_total) * 100.0, 2)


def _line_has_disable_marker(lines: Sequence[str], lineno: int) -> bool:
    if lineno < 1 or lineno > len(lines):
        return False
    lowered = lines[lineno - 1].lower()
    return any(marker in lowered for marker in DISABLE_MARKERS)


def _is_main_guard(node: ast.If) -> bool:
    test = node.test
    if not isinstance(test, ast.Compare) or len(test.ops) != 1 or len(test.comparators) != 1:
        return False
    if not isinstance(test.ops[0], ast.Eq):
        return False
    left, right = test.left, test.comparators[0]
    return (
        (isinstance(left, ast.Name) and left.id == "__name__" and isinstance(right, ast.Constant) and right.value == "__main__")
        or (isinstance(right, ast.Name) and right.id == "__name__" and isinstance(left, ast.Constant) and left.value == "__main__")
    )


def _is_noisy_call(node: ast.Call) -> bool:
    func = node.func
    if isinstance(func, ast.Name) and func.id in NOISY_CALL_NAMES:
        return True
    if isinstance(func, ast.Attribute) and func.attr in NOISY_CALL_NAMES:
        return True
    return False


def _is_string_concat(node: ast.BinOp) -> bool:
    if not isinstance(node.op, ast.Add):
        return False
    return (
        (isinstance(node.left, ast.Constant) and isinstance(node.left.value, str))
        or (isinstance(node.right, ast.Constant) and isinstance(node.right.value, str))
        or isinstance(node.left, ast.JoinedStr)
        or isinstance(node.right, ast.JoinedStr)
    )


def _is_printf_mod(node: ast.BinOp) -> bool:
    return (
        isinstance(node.op, ast.Mod)
        and isinstance(node.left, ast.Constant)
        and isinstance(node.left.value, str)
    )


def _is_non_numeric_augassign(node: ast.AugAssign) -> bool:
    if not isinstance(node.op, ast.Add):
        return False
    return isinstance(node.value, (ast.JoinedStr, ast.List, ast.Tuple, ast.Set)) or (
        isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)
    )


def _slice_source_span(source: str, lineno: int, col: int, end_lineno: int, end_col: int) -> Tuple[int, int, str]:
    """Convert 1-based line + UTF-8 byte offsets into Python string character offsets."""
    lines = source.splitlines(keepends=True)
    if lineno < 1 or end_lineno > len(lines):
        raise ValueError(f"Span out of bounds: {lineno}:{col}-{end_lineno}:{end_col}")

    prefix_len = sum(len(lines[i]) for i in range(lineno - 1))
    start_line_bytes = lines[lineno - 1].encode("utf-8")
    start_char_in_line = len(start_line_bytes[:col].decode("utf-8"))
    start_idx = prefix_len + start_char_in_line

    end_prefix_len = sum(len(lines[i]) for i in range(end_lineno - 1))
    end_line_bytes = lines[end_lineno - 1].encode("utf-8")
    end_char_in_line = len(end_line_bytes[:end_col].decode("utf-8"))
    end_idx = end_prefix_len + end_char_in_line

    return start_idx, end_idx, source[start_idx:end_idx]


def apply_mutant_to_source(source: str, mutant: Mutant) -> str:
    """Apply a single Mutant span replacement to source code."""
    start_idx, end_idx, _ = _slice_source_span(
        source, mutant.lineno, mutant.col_offset, mutant.end_lineno, mutant.end_col_offset
    )
    return source[:start_idx] + mutant.mutated_code + source[end_idx:]


def discover_mutants(
    source: str,
    file_path: str,
    allowed_lines: Optional[Set[int]] = None,
    exclude_functions: Optional[Iterable[str]] = None,
) -> List[Mutant]:
    """Discover high-signal, syntactically valid AST mutants in Python source."""
    tree = ast.parse(source, filename=file_path)
    lines = source.splitlines()
    mutants: List[Mutant] = []
    seen_keys: Set[Tuple[int, int, int, int, str]] = set()
    excluded_funcs = set(DEFAULT_EXCLUDE_FUNCTIONS)
    if exclude_functions:
        excluded_funcs.update(str(fn).strip() for fn in exclude_functions if str(fn).strip())

    def _add(node: ast.AST, kind: str, mutated_expr: str) -> None:
        lineno = getattr(node, "lineno", None)
        end_lineno = getattr(node, "end_lineno", None)
        col = getattr(node, "col_offset", None)
        end_col = getattr(node, "end_col_offset", None)
        if None in (lineno, end_lineno, col, end_col):
            return
        if allowed_lines is not None and not any(ln in allowed_lines for ln in range(lineno, end_lineno + 1)):
            return
        if _line_has_disable_marker(lines, lineno):
            return

        try:
            _, _, orig = _slice_source_span(source, lineno, col, end_lineno, end_col)
        except Exception:
            return
        if orig.strip() == mutated_expr.strip():
            return

        key = (lineno, col, end_lineno, end_col, mutated_expr)
        if key in seen_keys:
            return
        seen_keys.add(key)

        digest = hashlib.sha256(f"{file_path}:{lineno}:{col}:{kind}:{mutated_expr}".encode("utf-8")).hexdigest()[:10]
        candidate = Mutant(
            mutant_id=f"{Path(file_path).stem}:{lineno}:{digest}",
            file_path=file_path,
            lineno=lineno,
            end_lineno=end_lineno,
            col_offset=col,
            end_col_offset=end_col,
            kind=kind,
            original_code=orig,
            mutated_code=mutated_expr,
        )
        # Validate syntax before accepting mutant
        try:
            mutated_src = apply_mutant_to_source(source, candidate)
            compile(mutated_src, file_path, "exec")
        except SyntaxError:
            return
        mutants.append(candidate)

    class _Visitor(ast.NodeVisitor):
        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            if node.name in excluded_funcs:
                return
            self.generic_visit(node)

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            if node.name in excluded_funcs:
                return
            self.generic_visit(node)

        def visit_If(self, node: ast.If) -> None:
            if _is_main_guard(node):
                return
            self.generic_visit(node)

        def visit_Call(self, node: ast.Call) -> None:
            if _is_noisy_call(node):
                return
            self.generic_visit(node)

        def visit_Compare(self, node: ast.Compare) -> None:
            if len(node.ops) == 1 and len(node.comparators) == 1:
                op_cls = type(node.ops[0])
                if op_cls in COMPARE_MUTATIONS:
                    mutated_node = ast.Compare(
                        left=node.left,
                        ops=[COMPARE_MUTATIONS[op_cls]()],
                        comparators=node.comparators,
                    )
                    _add(node, "compare_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_BoolOp(self, node: ast.BoolOp) -> None:
            op_cls = type(node.op)
            if op_cls in BOOLOP_MUTATIONS:
                mutated_node = ast.BoolOp(op=BOOLOP_MUTATIONS[op_cls](), values=node.values)
                _add(node, "bool_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_UnaryOp(self, node: ast.UnaryOp) -> None:
            if isinstance(node.op, ast.Not):
                _add(node, "negate_not", f"({ast.unparse(node.operand)})")
            elif isinstance(node.op, ast.USub):
                _add(node, "unary_usub", f"(+{ast.unparse(node.operand)})")
            self.generic_visit(node)

        def visit_BinOp(self, node: ast.BinOp) -> None:
            op_cls = type(node.op)
            if op_cls in BINOP_MUTATIONS and not _is_string_concat(node) and not _is_printf_mod(node):
                mutated_node = ast.BinOp(left=node.left, op=BINOP_MUTATIONS[op_cls](), right=node.right)
                _add(node, "bin_op", f"({ast.unparse(mutated_node)})")
            self.generic_visit(node)

        def visit_AugAssign(self, node: ast.AugAssign) -> None:
            op_cls = type(node.op)
            if op_cls in AUGASSIGN_MUTATIONS and not _is_non_numeric_augassign(node):
                mutated_node = ast.AugAssign(
                    target=node.target,
                    op=AUGASSIGN_MUTATIONS[op_cls](),
                    value=node.value,
                )
                _add(node, "aug_assign", ast.unparse(mutated_node))
            self.generic_visit(node)

        def visit_IfExp(self, node: ast.IfExp) -> None:
            _add(
                node,
                "ternary_swap",
                f"({ast.unparse(node.orelse)} if {ast.unparse(node.test)} else {ast.unparse(node.body)})",
            )
            self.generic_visit(node)

        def visit_Break(self, node: ast.Break) -> None:
            _add(node, "loop_control", "continue")

        def visit_Continue(self, node: ast.Continue) -> None:
            _add(node, "loop_control", "break")

        def visit_Constant(self, node: ast.Constant) -> None:
            if isinstance(node.value, bool):
                _add(node, "bool_const", "False" if node.value else "True")
            self.generic_visit(node)

    _Visitor().visit(tree)
    return mutants


def parse_git_diff_lines(diff_text: str) -> Dict[str, Set[int]]:
    """Parse unified git diff (-U0) into {relative_posix_path: {changed_line_numbers}}."""
    changed: Dict[str, Set[int]] = {}
    current_file: Optional[str] = None
    for line in diff_text.splitlines():
        if line.startswith("+++ b/"):
            current_file = line[6:].strip()
            changed.setdefault(current_file, set())
        elif line.startswith("+++ /dev/null"):
            current_file = None
        elif current_file and line.startswith("@@ "):
            m = HUNK_RE.match(line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2)) if m.group(2) is not None else 1
                if count > 0:
                    changed[current_file].update(range(start, start + count))
    return {k: v for k, v in changed.items() if v}


def get_git_diff_text(project_root: str, mode: str, since_ref: Optional[str] = None) -> str:
    """Return unified git diff (-U0 --no-color) for working tree, staged index, or since ref."""
    cmd = ["git", "diff", "-U0", "--no-color"]
    if mode == "staged":
        cmd.append("--cached")
    elif mode == "since" and since_ref:
        cmd.append(f"{since_ref}...HEAD")
    # For mode == "diff", diff HEAD to catch both staged and unstaged changes
    elif mode == "diff":
        cmd.append("HEAD")

    res = subprocess.run(
        cmd,
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    if res.returncode != 0:
        return ""
    return res.stdout or ""


def get_untracked_python_files(project_root: str) -> Dict[str, Set[int]]:
    """Return all line numbers for untracked non-ignored Python files under project_root."""
    res = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "*.py"],
        cwd=project_root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        shell=False,
    )
    if res.returncode != 0 or not res.stdout:
        return {}
    untracked: Dict[str, Set[int]] = {}
    root = Path(project_root)
    for raw_line in res.stdout.splitlines():
        rel = raw_line.strip().replace("\\", "/")
        if not rel or not rel.endswith(".py"):
            continue
        fpath = root / rel
        if not fpath.is_file():
            continue
        try:
            line_count = len(fpath.read_text(encoding="utf-8", errors="ignore").splitlines())
        except OSError:
            continue
        if line_count > 0:
            untracked[rel] = set(range(1, line_count + 1))
    return untracked


def get_git_changed_lines(project_root: str, mode: str, since_ref: Optional[str] = None) -> Dict[str, Set[int]]:
    """Query git for changed line numbers in working tree, staged index, or since ref."""
    diff_text = get_git_diff_text(project_root, mode, since_ref=since_ref)
    changed = parse_git_diff_lines(diff_text) if diff_text else {}
    if mode == "diff":
        for rel, line_nums in get_untracked_python_files(project_root).items():
            changed.setdefault(rel, line_nums)
    return changed


def _imports_stem(node: ast.AST, stem: str) -> Tuple[Set[str], bool]:
    """Return (imported_local_names, has_wildcard) if an import statement references stem."""
    names: Set[str] = set()
    if isinstance(node, ast.Import):
        for alias in node.names:
            if alias.name == stem or alias.name.endswith(f".{stem}"):
                names.add(alias.asname or alias.name.split(".")[0])
        return names, False
    if isinstance(node, ast.ImportFrom):
        mod = node.module or ""
        if mod == stem or mod.endswith(f".{stem}"):
            for alias in node.names:
                if alias.name == "*":
                    return names, True
                names.add(alias.asname or alias.name)
            return names, False
        for alias in node.names:
            if alias.name == stem:
                names.add(alias.asname or alias.name)
    return names, False


def _ast_references_stem(node: ast.AST, symbols: Set[str], stem: str) -> bool:
    """Return True if an AST subtree uses imported stem symbols, imports stem, or names stem."""
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id in symbols:
            return True
        if isinstance(sub, (ast.Import, ast.ImportFrom)):
            imp_names, wildcard = _imports_stem(sub, stem)
            if wildcard or imp_names:
                return True
        if isinstance(sub, ast.Constant) and isinstance(sub.value, str):
            val = sub.value
            if val == stem or f"{stem}.py" in val or f".{stem}." in val or val.endswith(f".{stem}"):
                return True
    return False


def _called_names(node: ast.AST) -> Tuple[Set[str], Set[str]]:
    """Collect direct function call names and self.<method> call names in an AST subtree."""
    direct: Set[str] = set()
    self_attrs: Set[str] = set()
    for sub in ast.walk(node):
        if not isinstance(sub, ast.Call):
            continue
        func = sub.func
        if isinstance(func, ast.Name):
            direct.add(func.id)
        elif isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name) and func.value.id == "self":
            self_attrs.add(func.attr)
    return direct, self_attrs


def _base_name(expr: ast.expr) -> str:
    if isinstance(expr, ast.Name):
        return expr.id
    if isinstance(expr, ast.Attribute):
        return expr.attr
    return ""


def _narrow_test_file_for_stem(root: Path, test_file: Path, stem: str, test_runner: str) -> List[str]:
    """Narrow a multi-test file down to test methods/functions that reference stem."""
    rel = test_file.relative_to(root).as_posix()
    try:
        source = test_file.read_text(encoding="utf-8", errors="ignore")
        tree = ast.parse(source, filename=rel)
    except (OSError, SyntaxError):
        return [rel]

    mod_dotted = ""
    if test_runner == "unittest":
        rel_parts = Path(rel).with_suffix("").parts
        if not rel_parts or not all(p.isidentifier() for p in rel_parts):
            return [rel]
        mod_dotted = ".".join(rel_parts)

    top_symbols: Set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            imp_names, wildcard = _imports_stem(stmt, stem)
            if wildcard:
                return [rel]
            top_symbols.update(imp_names)

    top_funcs = [n for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    if test_runner == "unittest" and any(fn.name.startswith("test_") for fn in top_funcs):
        return [rel]

    top_calls = {fn.name: _called_names(fn)[0] for fn in top_funcs}
    tainted_top: Set[str] = {
        fn.name for fn in top_funcs if _ast_references_stem(fn, top_symbols, stem)
    }
    changed = True
    while changed:
        changed = False
        for fn_name, calls in top_calls.items():
            if fn_name not in tainted_top and (calls & tainted_top):
                tainted_top.add(fn_name)
                changed = True

    matched: List[str] = []
    total_tests = 0

    for stmt in tree.body:
        if not isinstance(stmt, ast.ClassDef):
            continue
        methods = [n for n in stmt.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
        test_methods = [m for m in methods if m.name.startswith("test_")]
        if not test_methods:
            continue
        total_tests += len(test_methods)

        non_standard_base = any(_base_name(b) not in STANDARD_TEST_BASES for b in stmt.bases)
        if non_standard_base:
            for m in test_methods:
                matched.append(
                    f"{mod_dotted}.{stmt.name}.{m.name}"
                    if test_runner == "unittest"
                    else f"{rel}::{stmt.name}::{m.name}"
                )
            continue

        non_test_methods = [m for m in methods if not m.name.startswith("test_")]
        method_calls = {m.name: _called_names(m) for m in non_test_methods}
        tainted_methods: Set[str] = set()
        for m in non_test_methods:
            direct_c, _ = method_calls[m.name]
            if _ast_references_stem(m, top_symbols, stem) or (direct_c & tainted_top):
                tainted_methods.add(m.name)

        changed = True
        while changed:
            changed = False
            for m_name, (_, self_c) in method_calls.items():
                if m_name not in tainted_methods and (self_c & tainted_methods):
                    tainted_methods.add(m_name)
                    changed = True

        class_tainted = bool(tainted_methods & SETUP_TEARDOWN_METHODS)
        for m in test_methods:
            if class_tainted:
                hit = True
            else:
                direct_c, self_c = _called_names(m)
                hit = (
                    _ast_references_stem(m, top_symbols, stem)
                    or bool(direct_c & tainted_top)
                    or bool(self_c & tainted_methods)
                )
            if hit:
                matched.append(
                    f"{mod_dotted}.{stmt.name}.{m.name}"
                    if test_runner == "unittest"
                    else f"{rel}::{stmt.name}::{m.name}"
                )

    if test_runner != "unittest":
        for fn in top_funcs:
            if fn.name.startswith("test_"):
                total_tests += 1
                if fn.name in tainted_top:
                    matched.append(f"{rel}::{fn.name}")

    if 0 < len(matched) < total_tests:
        return matched
    return [rel]


def _discover_sibling_facades(root: Path, target_rel: str) -> List[str]:
    """Find sibling modules in the same package that import `target_rel` as a facade."""
    target_path = root / target_rel
    pkg_dir = target_path.parent
    if not pkg_dir.is_dir():
        return []
    stem = target_path.stem
    dotted_mod = str(Path(target_rel).with_suffix("")).replace("\\", "/").replace("/", ".")
    facades: List[str] = []
    for sib in sorted(pkg_dir.glob("*.py")):
        if sib == target_path or sib.name == "__init__.py":
            continue
        try:
            tree = ast.parse(sib.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, SyntaxError):
            continue
        found = False
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                imp_names, wildcard = _imports_stem(node, stem)
                if wildcard or imp_names:
                    found = True
                    break
                if isinstance(node, ast.ImportFrom) and node.module and (
                    node.module == dotted_mod or node.module.endswith(f".{stem}")
                ):
                    found = True
                    break
        if found:
            facades.append(sib.stem)
    return facades


def _collect_tests_for_stem(
    root: Path,
    tdir: Path,
    stem: str,
    dotted_mod: Optional[str],
    test_runner: str,
    preferred: Set[str],
    max_imported_files: Optional[int],
    narrow_direct: bool = False,
) -> List[str]:
    """Match direct filename or import references for a module stem (including dotted imports)."""
    stem_tokens = [tok for tok in stem.split("_") if len(tok) >= 3]
    direct: List[Tuple[str, Path]] = []
    imported: List[Tuple[str, Path, int]] = []
    patterns = [
        rf"\b(?:import|from)\s+(?:[\w.]+\.)?{re.escape(stem)}\b",
        rf"\bfrom\s+[\w.]+\s+import\s+[^\n]*\b{re.escape(stem)}\b",
    ]
    if dotted_mod:
        patterns.append(rf"\b{re.escape(dotted_mod)}\b")
    import_re = re.compile("|".join(patterns))

    for test_file in sorted(tdir.glob("test_*.py")):
        rel = test_file.relative_to(root).as_posix()
        if test_file.stem == f"test_{stem}" or stem in test_file.stem:
            direct.append((rel, test_file))
            continue
        try:
            content = test_file.read_text(encoding="utf-8", errors="ignore")
            size_bytes = test_file.stat().st_size
        except OSError:
            continue
        if import_re.search(content):
            imported.append((rel, test_file, size_bytes))

    if direct:
        if narrow_direct:
            narrowed: List[str] = []
            for _, tf in direct:
                narrowed.extend(_narrow_test_file_for_stem(root, tf, stem, test_runner))
            return narrowed
        return [rel for rel, _ in direct]

    imported.sort(
        key=lambda item: (
            0 if item[0] in preferred else 1,
            0 if any(tok in item[1].stem for tok in stem_tokens) else 1,
            item[2],
            item[0],
        )
    )
    if max_imported_files is not None and max_imported_files > 0:
        imported = imported[:max_imported_files]

    selected: List[str] = []
    for _, test_file, _ in imported:
        selected.extend(_narrow_test_file_for_stem(root, test_file, stem, test_runner))
    return selected


def discover_tests_for_target(
    project_root: str,
    target_rel: str,
    tests_dir: str = "tests",
    test_runner: str = "unittest",
    preferred_tests: Optional[Set[str]] = None,
    max_imported_files: Optional[int] = DEFAULT_MAX_IMPORTED_TESTS,
) -> List[str]:
    """Auto-map a Python target file to relevant test files/methods by stem, imports, and facade links."""
    root = Path(project_root)
    tdir = root / tests_dir
    if not tdir.is_dir():
        return []

    stem = Path(target_rel).stem
    dotted_mod = str(Path(target_rel).with_suffix("")).replace("\\", "/").replace("/", ".")
    preferred = preferred_tests or set()

    found = _collect_tests_for_stem(
        root, tdir, stem, dotted_mod, test_runner, preferred, max_imported_files
    )
    if found:
        return found

    # Fallback: resolve tests targeting sibling facades (e.g. `worktree` -> `worktree_fs` / `installer` -> `installer_links`)
    target_pkg = ".".join(Path(target_rel).with_suffix("").parts[:-1])
    facade_results: List[str] = []
    seen: Set[str] = set()
    for fac_stem in _discover_sibling_facades(root, target_rel):
        fac_dotted = f"{target_pkg}.{fac_stem}" if target_pkg else fac_stem
        for entry in _collect_tests_for_stem(
            root,
            tdir,
            fac_stem,
            fac_dotted,
            test_runner,
            preferred,
            max_imported_files,
            narrow_direct=True,
        ):
            if entry not in seen:
                seen.add(entry)
                facade_results.append(entry)
    return facade_results


def _build_test_cmd(test_runner: str, test_files: Sequence[str], tests_dir: str = "tests") -> List[str]:
    if test_runner == "pytest":
        if test_files:
            return [sys.executable, "-B", "-m", "pytest", "-x", "-q", *test_files]
        return [sys.executable, "-B", "-m", "pytest", "-x", "-q", tests_dir]
    # Default: stdlib unittest (zero extra deps)
    if test_files:
        return [sys.executable, "-B", "-m", "unittest", "-f", *test_files]
    return [sys.executable, "-B", "-m", "unittest", "discover", "-s", tests_dir, "-f"]


def _sanitize_pythonpath_for_cwd(pythonpath: str, cwd: str) -> str:
    """Drop external PYTHONPATH entries containing `tests/__init__.py` so they cannot shadow `cwd/tests/`."""
    if not pythonpath:
        return ""
    norm_cwd = os.path.normcase(os.path.abspath(cwd))
    kept: List[str] = []
    for entry in pythonpath.split(os.pathsep):
        if not entry:
            continue
        norm_entry = os.path.normcase(os.path.abspath(entry))
        if norm_entry != norm_cwd and os.path.isfile(os.path.join(entry, "tests", "__init__.py")):
            continue
        kept.append(entry)
    return os.pathsep.join(kept)


def _run_test_suite(cmd: List[str], cwd: str, timeout_sec: float) -> Tuple[str, float, str]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if env.get("PYTHONPATH"):
        sanitized = _sanitize_pythonpath_for_cwd(env["PYTHONPATH"], cwd)
        if sanitized:
            env["PYTHONPATH"] = sanitized
        else:
            env.pop("PYTHONPATH", None)
    start = time.monotonic()
    try:
        proc = subprocess.run(
            cmd,
            cwd=cwd,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_sec,
            shell=False,
        )
        elapsed = time.monotonic() - start
        if proc.returncode == 0:
            return "PASS", elapsed, ""
        tail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        return "FAIL", elapsed, " | ".join(tail)
    except subprocess.TimeoutExpired:
        return "TIMEOUT", time.monotonic() - start, f"exceeded {timeout_sec:.1f}s"


def _clear_pycache_for(file_path: Path) -> None:
    pycache = file_path.parent / "__pycache__"
    if not pycache.is_dir():
        return
    prefix = f"{file_path.stem}."
    for pyc in pycache.iterdir():
        if pyc.name.startswith(prefix) and pyc.suffix == ".pyc":
            try:
                pyc.unlink()
            except OSError:
                pass


def _compute_tests_fingerprint(project_root: str, test_files: Sequence[str], test_runner: str = "unittest") -> str:
    h = hashlib.sha256()
    h.update(f"runner={test_runner}\n".encode("utf-8"))
    root = Path(project_root)
    if not test_files:
        tests_dir = root / "tests"
        if tests_dir.is_dir():
            for p in sorted(tests_dir.rglob("*.py")):
                try:
                    h.update(p.relative_to(root).as_posix().encode("utf-8"))
                    h.update(p.read_bytes())
                except OSError:
                    pass
    else:
        for t in sorted(test_files):
            rel_f = t.split("::")[0]
            cand = root / rel_f
            if not cand.is_file() and "." in t and test_runner == "unittest":
                mod_cand = root / (t.split(".")[0] + ".py")
                if not mod_cand.is_file():
                    parts = t.split(".")
                    for k in range(len(parts), 0, -1):
                        p_cand = root / ("/".join(parts[:k]) + ".py")
                        if p_cand.is_file():
                            cand = p_cand
                            break
            h.update(t.encode("utf-8"))
            if cand.is_file():
                try:
                    h.update(cand.read_bytes())
                except OSError:
                    pass
    return h.hexdigest()[:16]


def _load_mutation_cache(cache_path: str) -> Dict[str, Dict[str, object]]:
    p = Path(cache_path)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        entries = data.get("entries")
        return dict(entries) if isinstance(entries, dict) else {}
    except Exception:
        return {}


def _save_mutation_cache(cache_path: str, entries: Dict[str, Dict[str, object]]) -> None:
    p = Path(cache_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    # Keep cache bounded to recent entries
    if len(entries) > 5000:
        trimmed_keys = sorted(entries.keys())[-5000:]
        entries = {k: entries[k] for k in trimmed_keys}
    payload = {"version": "1.0", "entries": entries}
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _mutant_cache_key(file_hash: str, tests_fp: str, mutant: Mutant) -> str:
    return f"{file_hash}:{tests_fp}:{mutant.mutant_id}"


def run_mutations_for_file(
    project_root: str,
    target_rel: str,
    test_files: Sequence[str],
    allowed_lines: Optional[Set[int]] = None,
    test_runner: str = "unittest",
    timeout_factor: float = 3.0,
    min_timeout: float = 5.0,
    max_mutants: Optional[int] = None,
    verbose: bool = False,
    baseline_timeout: float = DEFAULT_BASELINE_TIMEOUT,
    deadline: Optional[float] = None,
    exclude_functions: Optional[Iterable[str]] = None,
    cache: Optional[Dict[str, Dict[str, object]]] = None,
    tests_fingerprint: str = "",
) -> TargetSummary:
    """Execute mutation testing on a single Python file with guaranteed source restoration."""
    abs_path = Path(project_root) / target_rel
    original_bytes = abs_path.read_bytes()
    original_source = original_bytes.decode("utf-8")
    file_hash = hashlib.sha256(original_bytes).hexdigest()[:16]

    mutants = discover_mutants(
        original_source,
        target_rel,
        allowed_lines=allowed_lines,
        exclude_functions=exclude_functions,
    )
    if max_mutants is not None and max_mutants > 0 and len(mutants) > max_mutants:
        mutants = mutants[:max_mutants]

    if not mutants:
        return TargetSummary(
            file_path=target_rel,
            total=0,
            killed=0,
            survived=0,
            timeout=0,
            errors=0,
            score=100.0,
            duration_sec=0.0,
            survived_mutants=[],
            file_hash=file_hash,
        )

    tests_fp = tests_fingerprint or _compute_tests_fingerprint(project_root, test_files, test_runner=test_runner)
    cache_keys = [_mutant_cache_key(file_hash, tests_fp, m) for m in mutants]
    valid_cached_statuses = ("KILLED", "SURVIVED", "TIMEOUT")
    has_uncached = (
        cache is None
        or any(
            not isinstance(cache.get(ck), dict) or cache[ck].get("status") not in valid_cached_statuses
            for ck in cache_keys
        )
    )

    cmd = _build_test_cmd(test_runner, test_files)
    mutant_timeout = min_timeout
    base_dur = 0.0
    if has_uncached:
        _clear_pycache_for(abs_path)

        # Sanity check: baseline tests must pass before mutating
        eff_base_timeout = max(min_timeout * 4, baseline_timeout)
        if deadline is not None:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeBudgetExceeded(f"budget exhausted before {target_rel}")
            eff_base_timeout = min(eff_base_timeout, remaining)

        base_status, base_dur, base_details = _run_test_suite(cmd, project_root, timeout_sec=eff_base_timeout)
        if base_status == "TIMEOUT" and deadline is not None and time.monotonic() >= deadline:
            raise TimeBudgetExceeded(f"budget exhausted during baseline for {target_rel}")
        if base_status != "PASS":
            raise RuntimeError(
                f"Baseline tests failed for {target_rel} before mutation ({base_status}): {base_details}"
            )

        mutant_timeout = max(min_timeout, base_dur * timeout_factor)

    restored = not has_uncached

    def _restore_original() -> None:
        nonlocal restored
        if not restored:
            abs_path.write_bytes(original_bytes)
            _clear_pycache_for(abs_path)
            restored = True

    if has_uncached:
        atexit.register(_restore_original)
        prev_sigint = signal.getsignal(signal.SIGINT)

        def _handle_sigint(signum, frame):
            _restore_original()
            raise KeyboardInterrupt

        signal.signal(signal.SIGINT, _handle_sigint)
    else:
        prev_sigint = None

    killed = 0
    survived = 0
    timeout = 0
    errors = 0
    executed = 0
    budget_stopped = False
    survived_details: List[Dict[str, object]] = []
    t_start = time.monotonic()

    try:
        for idx, (mutant, ckey) in enumerate(zip(mutants, cache_keys), 1):
            cached_entry = cache.get(ckey) if cache is not None else None
            if isinstance(cached_entry, dict) and cached_entry.get("status") in valid_cached_statuses:
                tag = str(cached_entry["status"])
                executed += 1
                if tag == "KILLED":
                    killed += 1
                elif tag == "TIMEOUT":
                    timeout += 1
                elif tag == "SURVIVED":
                    survived += 1
                    survived_details.append({
                        "id": mutant.mutant_id,
                        "line": mutant.lineno,
                        "kind": mutant.kind,
                        "original": mutant.original_code,
                        "mutated": mutant.mutated_code,
                    })
                if verbose:
                    print(
                        f"  [{idx}/{len(mutants)}] {tag:8s} {target_rel}:{mutant.lineno} "
                        f"[{mutant.kind}] {mutant.original_code} -> {mutant.mutated_code} (cache_hit)"
                    )
                continue

            if deadline is not None:
                rem = deadline - time.monotonic()
                if rem <= 0 or rem < min(mutant_timeout, max(base_dur, 1.0)):
                    budget_stopped = True
                    break

            mutated_src = apply_mutant_to_source(original_source, mutant)
            abs_path.write_text(mutated_src, encoding="utf-8")
            _clear_pycache_for(abs_path)

            outcome, dur, _ = _run_test_suite(cmd, project_root, timeout_sec=mutant_timeout)
            executed += 1
            if outcome == "FAIL":
                killed += 1
                tag = "KILLED"
            elif outcome == "TIMEOUT":
                timeout += 1
                tag = "TIMEOUT"
            elif outcome == "PASS":
                survived += 1
                tag = "SURVIVED"
                survived_details.append({
                    "id": mutant.mutant_id,
                    "line": mutant.lineno,
                    "kind": mutant.kind,
                    "original": mutant.original_code,
                    "mutated": mutant.mutated_code,
                })
            else:
                errors += 1
                tag = "ERROR"

            if cache is not None and tag in valid_cached_statuses:
                cache[ckey] = {"status": tag, "duration_sec": round(dur, 3)}

            if verbose:
                print(
                    f"  [{idx}/{len(mutants)}] {tag:8s} {target_rel}:{mutant.lineno} "
                    f"[{mutant.kind}] {mutant.original_code} -> {mutant.mutated_code} ({dur:.2f}s)"
                )
    finally:
        if has_uncached:
            _restore_original()
            if prev_sigint is not None:
                signal.signal(signal.SIGINT, prev_sigint)
            atexit.unregister(_restore_original)

    if budget_stopped and executed == 0:
        raise TimeBudgetExceeded(f"budget exhausted before mutating {target_rel}")

    total_dur = round(time.monotonic() - t_start, 2)
    return TargetSummary(
        file_path=target_rel,
        total=executed,
        killed=killed,
        survived=survived,
        timeout=timeout,
        errors=errors,
        score=compute_score(killed, timeout, survived),
        duration_sec=total_dur,
        survived_mutants=survived_details,
        file_hash=file_hash,
    )


def _targets_involve_rust(project_root: str, raw_targets: Sequence[str]) -> bool:
    """Return True if any target path is a .rs file or a directory containing Cargo.toml/.rs."""
    root = Path(project_root)
    for raw in raw_targets:
        tpath = root / raw
        if raw.endswith(".rs") or (tpath.is_file() and tpath.suffix == ".rs"):
            return True
        if tpath.is_dir():
            if (tpath / "Cargo.toml").is_file() or any(tpath.rglob("*.rs")):
                return True
    return False


def _read_cargo_package_name(cargo_toml_path: Path) -> Optional[str]:
    if not cargo_toml_path.is_file():
        return None
    try:
        text = cargo_toml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    in_package = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_package = line == "[package]"
            continue
        if in_package:
            m = re.match(r'^name\s*=\s*["\']([^"\']+)["\']', line)
            if m:
                return m.group(1)
    return None


def _cargo_toml_has_mutants_profile(cargo_toml_path: Path) -> bool:
    if not cargo_toml_path.is_file():
        return False
    try:
        text = cargo_toml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return bool(re.search(r"(?m)^\s*\[profile\.mutants\]", text))


def _resolve_rust_target_filters(
    project_root: str,
    raw_targets: Sequence[str],
) -> Tuple[List[str], List[str], Optional[str]]:
    """Map --target paths into (--file globs, --package names, --manifest-path)."""
    root = Path(project_root).resolve()
    root_has_manifest = (root / "Cargo.toml").is_file()
    file_filters: List[str] = []
    package_filters: List[str] = []
    manifest_path: Optional[str] = None

    for raw in raw_targets:
        tpath = Path(project_root) / raw
        try:
            rel = tpath.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = raw.replace("\\", "/")

        if tpath.is_file() or raw.endswith(".rs"):
            file_filters.append(rel)
            continue

        if tpath.is_dir():
            cargo_toml = tpath / "Cargo.toml"
            if cargo_toml.is_file():
                if tpath.resolve() == root:
                    continue
                if root_has_manifest:
                    pkg_name = _read_cargo_package_name(cargo_toml)
                    if pkg_name:
                        package_filters.append(pkg_name)
                    else:
                        file_filters.append(f"{rel}/**/*.rs")
                elif manifest_path is None:
                    manifest_path = str(cargo_toml)
            elif rel and rel != ".":
                file_filters.append(f"{rel}/**/*.rs")

    return file_filters, package_filters, manifest_path


def build_cargo_mutants_command(
    project_root: str,
    output_dir: str,
    patch_file: Optional[str] = None,
    raw_targets: Sequence[str] = (),
) -> List[str]:
    """Construct `cargo mutants` command with nextest, profile, jobs, and diff/target filters."""
    cargo = shutil.which("cargo") or "cargo"
    cmd: List[str] = [cargo, "mutants", "--json", "--output", str(output_dir)]

    if patch_file:
        cmd.extend(["--in-diff", str(patch_file)])

    manifest_to_check = Path(project_root) / "Cargo.toml"
    if not patch_file and raw_targets:
        file_filters, package_filters, manifest_path = _resolve_rust_target_filters(project_root, raw_targets)
        if manifest_path:
            cmd.extend(["--manifest-path", manifest_path])
            manifest_to_check = Path(manifest_path)
        for pkg in package_filters:
            cmd.extend(["--package", pkg])
        for fglob in file_filters:
            cmd.extend(["--file", fglob])

    if os.environ.get("NGPOWERS_RUST_NO_NEXTEST") != "1" and shutil.which("cargo-nextest"):
        cmd.append("--test-tool=nextest")

    if _cargo_toml_has_mutants_profile(manifest_to_check):
        cmd.append("--profile=mutants")

    jobs = (os.environ.get("NGPOWERS_MUTANTS_JOBS") or "").strip() or "4"
    cmd.extend(["-j", jobs])
    return cmd


def _extract_rust_original_label(mutant_obj: Dict[str, object]) -> str:
    name = str(mutant_obj.get("name") or "")
    m = re.search(r":\s*replace\s+(.+?)\s+with\s+", name)
    if m:
        return m.group(1).strip()
    fn_obj = mutant_obj.get("function")
    if isinstance(fn_obj, dict) and fn_obj.get("function_name"):
        return str(fn_obj["function_name"])
    return name or "<original>"


def parse_cargo_mutants_outcomes(outcomes_path: str, project_root: str) -> List[TargetSummary]:
    """Parse cargo-mutants `outcomes.json` into per-file TargetSummary objects."""
    data = json.loads(Path(outcomes_path).read_text(encoding="utf-8"))
    raw_outcomes = data.get("outcomes") or []

    grouped: Dict[str, Dict[str, object]] = {}

    for entry in raw_outcomes:
        if not isinstance(entry, dict):
            continue
        scenario = entry.get("scenario")
        summary_kind = str(entry.get("summary") or "")

        if scenario == "Baseline":
            if summary_kind != "Success":
                raise RuntimeError(f"Rust baseline tests failed before mutation ({summary_kind})")
            continue

        if not isinstance(scenario, dict) or "Mutant" not in scenario:
            continue
        mutant_obj = scenario.get("Mutant")
        if not isinstance(mutant_obj, dict):
            continue

        file_rel = str(mutant_obj.get("file") or "unknown").replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {
                "killed": 0,
                "survived": 0,
                "timeout": 0,
                "errors": 0,
                "duration": 0.0,
                "survived_mutants": [],
            },
        )

        phase_results = entry.get("phase_results") or []
        if isinstance(phase_results, list):
            for pr in phase_results:
                if isinstance(pr, dict) and pr.get("duration") is not None:
                    bucket["duration"] = float(bucket["duration"]) + float(pr["duration"])

        if summary_kind == "CaughtMutant":
            bucket["killed"] = int(bucket["killed"]) + 1
        elif summary_kind == "MissedMutant":
            bucket["survived"] = int(bucket["survived"]) + 1
            span = mutant_obj.get("span") or {}
            start = span.get("start") if isinstance(span, dict) else {}
            line_num = int((start or {}).get("line") or 0)
            col_num = int((start or {}).get("column") or 0)
            kind = str(mutant_obj.get("genre") or "mutant")
            mutated = str(mutant_obj.get("replacement") or "")
            original = _extract_rust_original_label(mutant_obj)
            digest = hashlib.sha256(
                f"{file_rel}:{line_num}:{col_num}:{kind}:{mutated}".encode("utf-8")
            ).hexdigest()[:10]
            survived_list = bucket["survived_mutants"]
            assert isinstance(survived_list, list)
            survived_list.append(
                {
                    "id": f"{Path(file_rel).stem}:{line_num}:{digest}",
                    "line": line_num,
                    "kind": kind,
                    "original": original,
                    "mutated": mutated,
                }
            )
        elif summary_kind == "Timeout":
            bucket["timeout"] = int(bucket["timeout"]) + 1
        elif summary_kind == "Unviable":
            bucket["errors"] = int(bucket["errors"]) + 1
        else:
            bucket["errors"] = int(bucket["errors"]) + 1

    summaries: List[TargetSummary] = []
    root = Path(project_root)
    for file_rel, bucket in sorted(grouped.items()):
        killed = int(bucket["killed"])
        survived = int(bucket["survived"])
        timeout = int(bucket["timeout"])
        errors = int(bucket["errors"])
        total = killed + survived + timeout + errors
        abs_file = root / file_rel
        file_hash = ""
        if abs_file.is_file():
            try:
                file_hash = hashlib.sha256(abs_file.read_bytes()).hexdigest()[:16]
            except OSError:
                file_hash = ""
        survived_list = bucket["survived_mutants"]
        assert isinstance(survived_list, list)
        summaries.append(
            TargetSummary(
                file_path=file_rel,
                total=total,
                killed=killed,
                survived=survived,
                timeout=timeout,
                errors=errors,
                score=compute_score(killed, timeout, survived),
                duration_sec=round(float(bucket["duration"]), 2),
                survived_mutants=survived_list,
                file_hash=file_hash,
            )
        )
    return summaries


def run_rust_mutations(
    project_root: str,
    diff_text: Optional[str] = None,
    raw_targets: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    """Run cargo-mutants in a temporary output dir (and optional temp diff file) and parse outcomes."""
    failures: List[str] = []
    with tempfile.TemporaryDirectory(prefix="ngp_mutants_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        out_dir = tmp_path / "out"
        out_dir.mkdir(parents=True, exist_ok=True)

        patch_file: Optional[str] = None
        if diff_text is not None:
            patch_path = tmp_path / "changes.patch"
            patch_path.write_text(diff_text, encoding="utf-8")
            patch_file = str(patch_path)

        cmd = build_cargo_mutants_command(
            project_root=project_root,
            output_dir=str(out_dir),
            patch_file=patch_file,
            raw_targets=raw_targets,
        )
        print(f"[NGPowers Mutate] Engine: rust | Command: {' '.join(cmd)}", flush=True)

        env = os.environ.copy()
        env["CARGO_TERM_COLOR"] = "never"
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            failures.append("cargo binary not found in PATH for Rust mutation testing.")
            return [], failures
        except subprocess.TimeoutExpired:
            failures.append(f"cargo mutants timed out after {max_duration:.0f}s")
            return [], failures

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)

        outcomes_file = out_dir / "mutants.out" / "outcomes.json"
        if not outcomes_file.is_file():
            snippet = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-5:]
            detail = " | ".join(s.strip() for s in snippet if s.strip()) or f"exit code {proc.returncode}"
            failures.append(f"cargo mutants did not produce outcomes.json ({detail})")
            return [], failures

        try:
            summaries = parse_cargo_mutants_outcomes(str(outcomes_file), project_root)
        except RuntimeError as exc:
            failures.append(str(exc))
            return [], failures

        for s in summaries:
            print(
                f"  -> {s.file_path}: Score {s.score:.2f}% "
                f"(killed={s.killed}, timeout={s.timeout}, survived={s.survived}, "
                f"unviable={s.errors}, total={s.total}, {s.duration_sec:.1f}s)",
                flush=True,
            )
        return summaries, failures


def _targets_involve_ext_or_marker(
    project_root: str,
    raw_targets: Sequence[str],
    extensions: Tuple[str, ...],
    marker_files: Tuple[str, ...] = (),
    marker_suffixes: Tuple[str, ...] = (),
) -> bool:
    root = Path(project_root)
    for raw in raw_targets:
        norm = str(raw).replace("\\", "/")
        if any(norm.endswith(ext) for ext in extensions):
            return True
        p = Path(raw) if os.path.isabs(raw) else (root / raw)
        if p.is_file():
            if any(p.name == m for m in marker_files) or any(p.name.endswith(s) for s in marker_suffixes):
                return True
        elif p.is_dir():
            for mf in marker_files:
                if (p / mf).is_file():
                    return True
            if marker_suffixes and any(
                f.is_file() and any(f.name.endswith(s) for s in marker_suffixes) for f in p.iterdir()
            ):
                return True
            for ext in extensions:
                if next(p.rglob(f"*{ext}"), None) is not None:
                    return True
    return False


def _detect_polyglot_engine(
    project_root: str,
    raw_targets: Sequence[str],
    changed_paths: Sequence[str],
) -> str:
    """Detect native mutation engine (rust | go | ts | csharp) when Python targets are absent."""
    if any(p.endswith(".rs") for p in changed_paths) or (
        raw_targets and _targets_involve_rust(project_root, raw_targets)
    ):
        return "rust"
    if any(p.endswith(".go") for p in changed_paths) or (
        raw_targets and _targets_involve_ext_or_marker(project_root, raw_targets, (".go",), ("go.mod",))
    ):
        return "go"
    ts_exts = (".ts", ".tsx", ".js", ".jsx")
    if any(p.endswith(ts_exts) for p in changed_paths) or (
        raw_targets
        and _targets_involve_ext_or_marker(
            project_root,
            raw_targets,
            ts_exts,
            ("package.json", "stryker.config.mjs", "stryker.config.js", "stryker.config.json"),
        )
    ):
        return "ts"
    if any(p.endswith((".cs", ".csproj", ".sln")) for p in changed_paths) or (
        raw_targets
        and _targets_involve_ext_or_marker(
            project_root, raw_targets, (".cs",), (), (".csproj", ".sln")
        )
    ):
        return "csharp"
    return "python"


def _file_sha256_prefix(abs_file: Path) -> str:
    if not abs_file.is_file():
        return ""
    try:
        return hashlib.sha256(abs_file.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _build_summaries_from_grouped(
    grouped: Dict[str, Dict[str, object]],
    project_root: str,
) -> List[TargetSummary]:
    root = Path(project_root)
    summaries: List[TargetSummary] = []
    for file_rel, bucket in sorted(grouped.items()):
        killed = int(bucket["killed"])
        survived = int(bucket["survived"])
        timeout = int(bucket["timeout"])
        errors = int(bucket["errors"])
        total = killed + survived + timeout + errors
        survived_list = bucket["survived_mutants"]
        assert isinstance(survived_list, list)
        summaries.append(
            TargetSummary(
                file_path=file_rel,
                total=total,
                killed=killed,
                survived=survived,
                timeout=timeout,
                errors=errors,
                score=compute_score(killed, timeout, survived),
                duration_sec=round(float(bucket.get("duration", 0.0)), 2),
                survived_mutants=survived_list,
                file_hash=_file_sha256_prefix(root / file_rel),
            )
        )
    return summaries


def build_go_gremlins_command(
    project_root: str,
    output_path: str,
    diff_ref: Optional[str] = None,
    raw_targets: Sequence[str] = (),
) -> List[str]:
    """Construct `gremlins unleash` command for Go mutation testing."""
    gremlins = shutil.which("gremlins") or "gremlins"
    cmd: List[str] = [gremlins, "unleash", "--output", str(output_path)]
    if diff_ref:
        cmd.extend(["--diff", str(diff_ref)])
    for tgt in raw_targets:
        norm = str(tgt).replace("\\", "/").strip()
        if norm:
            cmd.append(norm)
    return cmd


def parse_gremlins_output(json_path: str, project_root: str) -> List[TargetSummary]:
    """Parse Gremlins JSON report into per-file TargetSummary objects."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    grouped: Dict[str, Dict[str, object]] = {}

    file_entries: List[Tuple[str, List[Dict[str, object]]]] = []
    if isinstance(data.get("files"), list):
        for fobj in data["files"]:
            if isinstance(fobj, dict):
                fname = str(fobj.get("fileName") or fobj.get("file") or "unknown")
                file_entries.append((fname, list(fobj.get("mutations") or [])))
    elif isinstance(data.get("mutations"), list):
        by_file: Dict[str, List[Dict[str, object]]] = {}
        for mobj in data["mutations"]:
            if isinstance(mobj, dict):
                fname = str(mobj.get("file") or mobj.get("fileName") or "unknown")
                by_file.setdefault(fname, []).append(mobj)
        file_entries = list(by_file.items())

    for raw_file, muts in file_entries:
        file_rel = raw_file.replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {"killed": 0, "survived": 0, "timeout": 0, "errors": 0, "duration": 0.0, "survived_mutants": []},
        )
        for m in muts:
            if not isinstance(m, dict):
                continue
            status = str(m.get("status") or "").upper()
            if status in ("KILLED",):
                bucket["killed"] = int(bucket["killed"]) + 1
            elif status in ("TIMED_OUT", "TIMEOUT"):
                bucket["timeout"] = int(bucket["timeout"]) + 1
            elif status in ("LIVED", "SURVIVED", "NOT_COVERED"):
                bucket["survived"] = int(bucket["survived"]) + 1
                ln = int(m.get("line") or 0)
                col = int(m.get("column") or m.get("col") or 0)
                kind = str(m.get("type") or "mutant")
                digest = hashlib.sha256(f"{file_rel}:{ln}:{col}:{kind}".encode("utf-8")).hexdigest()[:10]
                s_list = bucket["survived_mutants"]
                assert isinstance(s_list, list)
                s_list.append({
                    "id": f"{Path(file_rel).stem}:{ln}:{digest}",
                    "line": ln,
                    "kind": kind,
                    "original": str(m.get("original") or m.get("type") or kind),
                    "mutated": str(m.get("mutated") or m.get("replacement") or f"<mutated:{kind}>"),
                })
            elif status in ("NOT_VIABLE", "RUNNABLE_ERROR", "ERROR"):
                bucket["errors"] = int(bucket["errors"]) + 1

    return _build_summaries_from_grouped(grouped, project_root)


def run_go_mutations(
    project_root: str,
    diff_ref: Optional[str] = None,
    raw_targets: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    failures: List[str] = []
    with tempfile.TemporaryDirectory(prefix="ngp_gremlins_") as tmp_dir:
        out_json = Path(tmp_dir) / "gremlins.json"
        cmd = build_go_gremlins_command(project_root, str(out_json), diff_ref=diff_ref, raw_targets=raw_targets)
        print(f"[NGPowers Mutate] Engine: go | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["gremlins binary not found in PATH for Go mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"gremlins timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)
        if not out_json.is_file():
            detail = f"exit code {proc.returncode}"
            return [], [f"gremlins did not produce JSON report ({detail})"]
        try:
            return parse_gremlins_output(str(out_json), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing gremlins output: {exc}"]


def parse_stryker_mutation_report(json_path: str, project_root: str) -> List[TargetSummary]:
    """Parse mutation-testing-elements JSON report (shared by StrykerJS & Stryker.NET)."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    files_obj = data.get("files") or {}
    grouped: Dict[str, Dict[str, object]] = {}

    for raw_file, fdata in files_obj.items():
        if not isinstance(fdata, dict):
            continue
        file_rel = str(raw_file).replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {"killed": 0, "survived": 0, "timeout": 0, "errors": 0, "duration": 0.0, "survived_mutants": []},
        )
        for m in fdata.get("mutants") or []:
            if not isinstance(m, dict):
                continue
            status = str(m.get("status") or "")
            if status == "Ignored":
                continue
            if status == "Killed":
                bucket["killed"] = int(bucket["killed"]) + 1
            elif status == "Timeout":
                bucket["timeout"] = int(bucket["timeout"]) + 1
            elif status in ("Survived", "NoCoverage"):
                bucket["survived"] = int(bucket["survived"]) + 1
                loc = (m.get("location") or {}).get("start") or {}
                ln = int(loc.get("line") or 0)
                col = int(loc.get("column") or 0)
                kind = str(m.get("mutatorName") or "mutant")
                mutated = str(m.get("replacement") or "")
                digest = hashlib.sha256(f"{file_rel}:{ln}:{col}:{kind}:{mutated}".encode("utf-8")).hexdigest()[:10]
                s_list = bucket["survived_mutants"]
                assert isinstance(s_list, list)
                s_list.append({
                    "id": str(m.get("id") or f"{Path(file_rel).stem}:{ln}:{digest}"),
                    "line": ln,
                    "kind": kind,
                    "original": str(m.get("description") or kind),
                    "mutated": mutated,
                })
            elif status in ("CompileError", "RuntimeError"):
                bucket["errors"] = int(bucket["errors"]) + 1

    return _build_summaries_from_grouped(grouped, project_root)


def build_stryker_js_command(
    project_root: str,
    report_path: str,
    mutate_files: Sequence[str] = (),
    since_ref: Optional[str] = None,
) -> List[str]:
    """Construct local StrykerJS command via npx (--no-install) for TypeScript/JavaScript mutation testing."""
    npx = shutil.which("npx") or "npx"
    cmd: List[str] = [
        npx,
        "--no-install",
        "stryker",
        "run",
        "--reporters",
        "json",
        "--jsonReporter.fileName",
        str(report_path),
    ]
    if since_ref:
        cmd.extend(["--incremental", "--since", str(since_ref)])
    cleaned_files = [str(f).replace("\\", "/").strip() for f in mutate_files if str(f).strip()]
    if cleaned_files:
        cmd.extend(["-m", ",".join(cleaned_files)])
    return cmd


def run_ts_mutations(
    project_root: str,
    since_ref: Optional[str] = None,
    mutate_files: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    with tempfile.TemporaryDirectory(prefix="ngp_stryker_js_") as tmp_dir:
        rep_json = Path(tmp_dir) / "mutation-report.json"
        cmd = build_stryker_js_command(project_root, str(rep_json), mutate_files=mutate_files, since_ref=since_ref)
        print(f"[NGPowers Mutate] Engine: ts | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["Node runner (npx) executable not found in PATH for TypeScript/JS mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"StrykerJS timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)
        if not rep_json.is_file():
            return [], [f"StrykerJS did not produce JSON report (exit code {proc.returncode})"]
        try:
            return parse_stryker_mutation_report(str(rep_json), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing StrykerJS report: {exc}"]


def build_stryker_net_command(
    project_root: str,
    output_dir: str,
    mutate_files: Sequence[str] = (),
    since_ref: Optional[str] = None,
) -> List[str]:
    """Construct `dotnet stryker` command for C# / .NET mutation testing."""
    dotnet = shutil.which("dotnet") or "dotnet"
    cmd: List[str] = [dotnet, "stryker", "--reporter", "json", "--output", str(output_dir)]
    if since_ref:
        cmd.append(f"--since:{since_ref}")
    cleaned_files = [str(f).replace("\\", "/").strip() for f in mutate_files if str(f).strip()]
    if cleaned_files:
        cmd.extend(["--mutate", ",".join(cleaned_files)])
    return cmd


def run_csharp_mutations(
    project_root: str,
    since_ref: Optional[str] = None,
    mutate_files: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    with tempfile.TemporaryDirectory(prefix="ngp_stryker_net_") as tmp_dir:
        out_dir = Path(tmp_dir) / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = build_stryker_net_command(project_root, str(out_dir), mutate_files=mutate_files, since_ref=since_ref)
        print(f"[NGPowers Mutate] Engine: csharp | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["dotnet binary not found in PATH for C# mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"Stryker.NET timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)

        candidates = list(out_dir.rglob("*mutation-report*.json"))
        if not candidates:
            return [], [f"Stryker.NET did not produce mutation-report.json (exit code {proc.returncode})"]
        try:
            return parse_stryker_mutation_report(str(candidates[0]), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing Stryker.NET report: {exc}"]


def load_mutation_config(config_path: str) -> Dict[str, object]:
    """Load .ngpowers/mutation.yml configuration."""
    p = Path(config_path)
    if not p.is_file():
        raise FileNotFoundError(f"Mutation config not found: {config_path}")
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        return json.loads(text)
    if yaml is None:
        raise RuntimeError("PyYAML is required to load YAML mutation config.")
    return yaml.safe_load(text) or {}


def is_excluded(rel_path: str, patterns: Sequence[str]) -> bool:
    norm = rel_path.replace("\\", "/")
    return any(fnmatch.fnmatch(norm, pat) for pat in patterns)


def format_markdown_report(summaries: Sequence[TargetSummary], overall_score: Optional[float]) -> str:
    """Render a clean Markdown report of mutation testing results."""
    score_display = f"{overall_score:.2f}%" if overall_score is not None else "N/A (time budget exhausted)"
    lines = [
        "# Mutation Testing Report",
        "",
        f"**Overall Mutation Score:** `{score_display}`",
        "",
        "| File | Total | Killed | Timeout | Survived | Score | Time |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in summaries:
        lines.append(
            f"| `{s.file_path}` | {s.total} | {s.killed} | {s.timeout} | {s.survived} | **{s.score:.2f}%** | {s.duration_sec:.1f}s |"
        )

    survived_all = [(s.file_path, m) for s in summaries for m in s.survived_mutants]
    if survived_all:
        lines.extend(["", "## Survived Mutants (Action Required)", ""])
        for fpath, m in survived_all:
            lines.append(
                f"- `{fpath}:{m['line']}` (`{m['kind']}`): `{m['original']}` -> `{m['mutated']}`"
            )
    else:
        lines.extend(["", "All generated mutants were killed!"])
    lines.append("")
    return "\n".join(lines)


def check_baseline_regressions(
    summaries: Sequence[TargetSummary],
    baseline_path: str,
    tolerance: float = 0.0,
) -> List[str]:
    """Compare current summaries against saved baseline; return regression messages."""
    bp = Path(baseline_path)
    if not bp.is_file():
        return [f"Baseline file not found: {baseline_path} (run with --save-baseline first)"]
    baseline = json.loads(bp.read_text(encoding="utf-8"))
    files_map = baseline.get("files", {})
    regressions: List[str] = []
    for s in summaries:
        prev = files_map.get(s.file_path)
        if not prev:
            continue
        prev_score = float(prev.get("score", 0.0))
        if s.score + tolerance < prev_score:
            regressions.append(
                f"{s.file_path}: score regressed {prev_score:.2f}% -> {s.score:.2f}% (tolerance {tolerance:.2f}%)"
            )
    return regressions


def save_baseline(summaries: Sequence[TargetSummary], baseline_path: str) -> None:
    """Persist per-file mutation scores as a ratcheting baseline JSON."""
    bp = Path(baseline_path)
    bp.parent.mkdir(parents=True, exist_ok=True)
    existing: Dict[str, object] = {}
    if bp.is_file():
        try:
            existing = json.loads(bp.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    files_map = dict(existing.get("files", {})) if isinstance(existing.get("files"), dict) else {}
    for s in summaries:
        files_map[s.file_path] = {
            "score": s.score,
            "killed": s.killed,
            "timeout": s.timeout,
            "survived": s.survived,
            "total": s.total,
            "file_hash": s.file_hash,
        }

    payload = {
        "version": "1.0",
        "files": dict(sorted(files_map.items())),
    }
    bp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ngpowers mutate",
        description="NGPowers zero-dependency Python AST mutation testing & diff/baseline runner.",
    )
    parser.add_argument("--project-root", default=os.getcwd(), help="Target project root directory.")
    parser.add_argument("--config", help="Path to mutation YAML/JSON config (e.g. .ngpowers/mutation.yml).")
    parser.add_argument("--target", action="append", default=[], help="Python file or directory to mutate (repeatable).")
    parser.add_argument("--tests", nargs="*", default=None, help="Explicit test file(s) to run.")
    parser.add_argument("--diff", action="store_true", help="Mutate only lines changed vs HEAD (staged + unstaged).")
    parser.add_argument("--staged", action="store_true", help="Mutate only staged lines (git diff --cached).")
    parser.add_argument("--since", help="Mutate only lines changed since given git ref (e.g. origin/main).")
    parser.add_argument(
        "--engine",
        choices=("auto", "python", "rust", "go", "ts", "csharp"),
        default="auto",
        help="Mutation engine to use (auto detects rust/go/ts/csharp when targets match and no Python targets match).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print resolved engine and native command without executing mutations.")
    parser.add_argument(
        "--runner",
        choices=("auto", "unittest", "pytest"),
        default="auto",
        help="Test runner to invoke (auto detects pytest from project config/markers, else unittest).",
    )
    parser.add_argument("--min-score", type=float, default=None, help="Minimum required overall mutation score (%%).")
    parser.add_argument("--max-mutants", type=int, default=None, help="Cap mutants per target file (for fast local runs).")
    parser.add_argument("--timeout-factor", type=float, default=3.0, help="Mutant timeout multiplier over baseline.")
    parser.add_argument("--min-timeout", type=float, default=5.0, help="Minimum timeout per mutant in seconds.")
    parser.add_argument("--baseline-timeout", type=float, default=None, help="Baseline test suite timeout in seconds.")
    parser.add_argument("--max-duration", type=float, default=None, help="Overall wall-clock budget in seconds.")
    parser.add_argument("--save-baseline", action="store_true", help="Save/update baseline JSON from this run.")
    parser.add_argument("--check-baseline", action="store_true", help="Fail if any target regresses below baseline.")
    parser.add_argument("--baseline-file", default=None, help="Path to baseline JSON (default: .ngpowers/mutation-baseline.json).")
    parser.add_argument("--tolerance", type=float, default=0.5, help="Allowed score tolerance (%%) for baseline ratchet.")
    parser.add_argument("--advisory", action="store_true", help="Report findings without failing exit code on low score.")
    parser.add_argument("--report-json", help="Write full JSON report to this path.")
    parser.add_argument("--report-md", help="Write Markdown report to this path.")
    parser.add_argument("--exclude-func", action="append", default=[], help="Function name to skip when mutating (repeatable).")
    parser.add_argument("--no-cache", action="store_true", help="Disable local mutant result cache.")
    parser.add_argument("--verbose", action="store_true", help="Print outcome for every single mutant.")

    args = parser.parse_args(argv)
    project_root = os.path.abspath(args.project_root)

    diff_mode = "staged" if args.staged else ("since" if args.since else ("diff" if args.diff else None))

    cfg: Dict[str, object] = {}
    if args.config:
        cfg_path = args.config if os.path.isabs(args.config) else os.path.join(project_root, args.config)
        cfg = load_mutation_config(cfg_path)
    elif (diff_mode is not None or bool(args.target)) and yaml is not None:
        default_cfg = os.path.join(project_root, ".ngpowers", "mutation.yml")
        if os.path.isfile(default_cfg):
            cfg = load_mutation_config(default_cfg)

    exclude_patterns = list(cfg.get("exclude_patterns", ["*/__pycache__/*", "tests/*"]))
    exclude_functions = list(cfg.get("exclude_functions") or []) + list(args.exclude_func or [])
    cache_path = os.path.join(project_root, ".ngpowers", "cache", "mutation-cache.json")
    mutant_cache = None if args.no_cache else _load_mutation_cache(cache_path)
    cache_snapshot_len = len(mutant_cache) if mutant_cache is not None else 0
    baseline_rel = args.baseline_file or str(cfg.get("baseline_file", ".ngpowers/mutation-baseline.json"))
    baseline_path = baseline_rel if os.path.isabs(baseline_rel) else os.path.join(project_root, baseline_rel)
    timeout_factor = float(cfg.get("timeout_factor", args.timeout_factor))
    min_timeout = float(cfg.get("min_timeout_seconds", args.min_timeout))
    test_runner = str(cfg.get("test_runner", args.runner)).strip().lower()
    if test_runner == "auto":
        try:
            from ngpowers.quality.triage_python import resolve_test_runner as _resolve_py_runner

            test_runner = _resolve_py_runner(project_root, requested="auto")
        except Exception:
            test_runner = "unittest"
    baseline_timeout = (
        args.baseline_timeout
        if args.baseline_timeout is not None
        else float(cfg.get("baseline_timeout_seconds", DEFAULT_BASELINE_TIMEOUT))
    )
    max_duration = (
        args.max_duration
        if args.max_duration is not None
        else (float(cfg["max_duration_seconds"]) if cfg.get("max_duration_seconds") is not None else None)
    )
    deadline = (time.monotonic() + max_duration) if (max_duration is not None and max_duration > 0) else None

    cfg_tests_map: Dict[str, List[str]] = {}
    for item in cfg.get("targets", []) or []:
        if isinstance(item, dict) and item.get("path") and item.get("tests"):
            cfg_tests_map[str(item["path"]).replace("\\", "/")] = list(item["tests"])

    # Build plan: list of (target_rel, test_files, allowed_lines, target_min_score)
    plan: List[Tuple[str, List[str], Optional[Set[int]], Optional[float]]] = []
    diff_text: str = ""
    changed_map: Dict[str, Set[int]] = {}

    if diff_mode:
        diff_text = get_git_diff_text(project_root, diff_mode, since_ref=args.since)
        changed_map = parse_git_diff_lines(diff_text) if diff_text else {}
        if diff_mode == "diff" and args.engine in ("auto", "python"):
            has_py = any(p.endswith(".py") for p in changed_map)
            poly = (
                _detect_polyglot_engine(project_root, list(args.target), list(changed_map.keys()))
                if (changed_map and not has_py)
                else "python"
            )
            if poly == "python":
                for rel, line_nums in get_untracked_python_files(project_root).items():
                    changed_map.setdefault(rel, line_nums)
        preferred_tests = {p for p in changed_map if p.startswith("tests/") and p.endswith(".py")}
        for rel_path, lines_set in sorted(changed_map.items()):
            if not rel_path.endswith(".py") or is_excluded(rel_path, exclude_patterns):
                continue
            if not os.path.isfile(os.path.join(project_root, rel_path)):
                continue
            mapped_tests = (
                list(args.tests)
                if args.tests
                else cfg_tests_map.get(rel_path)
                or discover_tests_for_target(
                    project_root,
                    rel_path,
                    test_runner=test_runner,
                    preferred_tests=preferred_tests,
                )
            )
            plan.append((rel_path, mapped_tests, lines_set, args.min_score))
    elif args.target:
        for raw_target in args.target:
            tpath = Path(project_root) / raw_target
            files = [tpath] if (tpath.is_file() and tpath.suffix == ".py") else sorted(tpath.rglob("*.py")) if tpath.is_dir() else []
            for f in files:
                rel = f.relative_to(project_root).as_posix()
                if is_excluded(rel, exclude_patterns):
                    continue
                mapped_tests = (
                    list(args.tests)
                    if args.tests
                    else cfg_tests_map.get(rel)
                    or discover_tests_for_target(project_root, rel, test_runner=test_runner)
                )
                plan.append((rel, mapped_tests, None, args.min_score))
    elif cfg.get("targets"):
        for item in cfg["targets"]:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            rel = str(item["path"]).replace("\\", "/")
            if not rel.endswith(".py") or not os.path.isfile(os.path.join(project_root, rel)):
                continue
            mapped_tests = list(item.get("tests") or []) or discover_tests_for_target(
                project_root, rel, test_runner=test_runner
            )
            t_min = float(item["min_score"]) if item.get("min_score") is not None else args.min_score
            plan.append((rel, mapped_tests, None, t_min))
    elif args.engine not in ("rust", "go", "ts", "csharp"):
        parser.print_help()
        return 2

    engine = args.engine
    if engine == "auto" and isinstance(cfg.get("engine"), str):
        cfg_engine = str(cfg["engine"]).lower()
        if cfg_engine in ("python", "rust", "go", "ts", "csharp"):
            engine = cfg_engine

    if engine == "auto" and not plan:
        cfg_paths = [
            str(item["path"])
            for item in (cfg.get("targets") or [])
            if isinstance(item, dict) and item.get("path")
        ]
        probe_targets = list(args.target) or cfg_paths
        detected = _detect_polyglot_engine(project_root, probe_targets, list(changed_map.keys()))
        if detected != "python":
            engine = detected

    summaries: List[TargetSummary] = []
    executed_entries: List[Tuple[str, Optional[float], TargetSummary]] = []
    failures: List[str] = []
    budget_exhausted = False

    raw_poly_targets = list(args.target)
    if not raw_poly_targets and cfg.get("targets") and not diff_mode:
        raw_poly_targets = [
            str(item["path"])
            for item in cfg["targets"]
            if isinstance(item, dict) and item.get("path")
        ]

    if engine in ("rust", "go", "ts", "csharp"):
        if args.dry_run:
            if engine == "rust":
                preview_cmd = build_cargo_mutants_command(
                    project_root,
                    output_dir="<temp_out>",
                    patch_file="<changes.patch>" if diff_mode else None,
                    raw_targets=raw_poly_targets,
                )
            elif engine == "go":
                preview_cmd = build_go_gremlins_command(
                    project_root,
                    output_path="<gremlins.json>",
                    diff_ref=(args.since or "HEAD") if diff_mode else None,
                    raw_targets=raw_poly_targets,
                )
            elif engine == "ts":
                ts_files = [p for p in changed_map if p.endswith((".ts", ".tsx", ".js", ".jsx"))] if diff_mode else raw_poly_targets
                preview_cmd = build_stryker_js_command(
                    project_root,
                    report_path="<mutation-report.json>",
                    mutate_files=ts_files,
                    since_ref=(args.since or "main") if diff_mode else None,
                )
            else:
                cs_files = [p for p in changed_map if p.endswith(".cs")] if diff_mode else raw_poly_targets
                preview_cmd = build_stryker_net_command(
                    project_root,
                    output_dir="<stryker_out>",
                    mutate_files=cs_files,
                    since_ref=(args.since or "main") if diff_mode else None,
                )
            print(f"[NGPowers Mutate] Dry-run Engine: {engine} | Command: {' '.join(preview_cmd)}", flush=True)
            return 0

        if engine == "rust":
            if diff_mode and not diff_text.strip():
                print("[NGPowers Mutate] No eligible Rust targets/lines found to mutate.")
                return 0
            summaries, failures = run_rust_mutations(
                project_root=project_root,
                diff_text=diff_text if diff_mode else None,
                raw_targets=raw_poly_targets,
                max_duration=max_duration,
                verbose=args.verbose,
            )
        elif engine == "go":
            if diff_mode and not any(p.endswith(".go") for p in changed_map):
                print("[NGPowers Mutate] No eligible Go targets/lines found to mutate.")
                return 0
            summaries, failures = run_go_mutations(
                project_root=project_root,
                diff_ref=(args.since or "HEAD") if diff_mode else None,
                raw_targets=raw_poly_targets,
                max_duration=max_duration,
                verbose=args.verbose,
            )
        elif engine == "ts":
            ts_files = [p for p in changed_map if p.endswith((".ts", ".tsx", ".js", ".jsx"))] if diff_mode else raw_poly_targets
            if diff_mode and not ts_files:
                print("[NGPowers Mutate] No eligible TypeScript/JS targets/lines found to mutate.")
                return 0
            summaries, failures = run_ts_mutations(
                project_root=project_root,
                since_ref=(args.since or "main") if diff_mode else None,
                mutate_files=ts_files,
                max_duration=max_duration,
                verbose=args.verbose,
            )
        elif engine == "csharp":
            cs_files = [p for p in changed_map if p.endswith(".cs")] if diff_mode else raw_poly_targets
            if diff_mode and not cs_files:
                print("[NGPowers Mutate] No eligible C# targets/lines found to mutate.")
                return 0
            summaries, failures = run_csharp_mutations(
                project_root=project_root,
                since_ref=(args.since or "main") if diff_mode else None,
                mutate_files=cs_files,
                max_duration=max_duration,
                verbose=args.verbose,
            )
    else:
        if args.dry_run:
            print(f"[NGPowers Mutate] Dry-run Engine: python | Targets: {len(plan)}", flush=True)
            return 0
        if not plan:
            print("[NGPowers Mutate] No eligible Python targets/lines found to mutate.")
            return 0

        for rel, test_files, allowed_lines, t_min in plan:
            if deadline is not None and time.monotonic() >= deadline:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break

            scope_label = f"{len(allowed_lines)} diff line(s)" if allowed_lines is not None else "full file"
            if not test_files:
                tests_label = "discover(tests/)"
            elif len(test_files) > 4:
                tests_label = f"{', '.join(test_files[:3])} (+{len(test_files) - 3} more)"
            else:
                tests_label = ", ".join(test_files)
            print(f"[NGPowers Mutate] Target: {rel} ({scope_label}) | Tests: {tests_label}", flush=True)
            try:
                summary = run_mutations_for_file(
                    project_root=project_root,
                    target_rel=rel,
                    test_files=test_files,
                    allowed_lines=allowed_lines,
                    test_runner=test_runner,
                    timeout_factor=timeout_factor,
                    min_timeout=min_timeout,
                    max_mutants=args.max_mutants,
                    verbose=args.verbose,
                    baseline_timeout=baseline_timeout,
                    deadline=deadline,
                    exclude_functions=exclude_functions,
                    cache=mutant_cache,
                )
            except TimeBudgetExceeded:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break
            except RuntimeError as exc:
                print(f"  -> SKIPPED: {exc}", file=sys.stderr, flush=True)
                failures.append(f"{rel}: {exc}")
                continue

            summaries.append(summary)
            executed_entries.append((rel, t_min, summary))
            print(
                f"  -> Score: {summary.score:.2f}% "
                f"(killed={summary.killed}, timeout={summary.timeout}, survived={summary.survived}, "
                f"total={summary.total}, {summary.duration_sec:.1f}s)",
                flush=True,
            )
            if deadline is not None and time.monotonic() >= deadline:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break

        if mutant_cache is not None and len(mutant_cache) > cache_snapshot_len:
            _save_mutation_cache(cache_path, mutant_cache)

    tot_killed = sum(s.killed for s in summaries)
    tot_timeout = sum(s.timeout for s in summaries)
    tot_survived = sum(s.survived for s in summaries)
    tot_evaluated = tot_killed + tot_timeout + tot_survived
    no_mutants_due_to_budget = budget_exhausted and tot_evaluated == 0
    overall_score: Optional[float] = (
        None if no_mutants_due_to_budget else compute_score(tot_killed, tot_timeout, tot_survived)
    )

    if overall_score is None:
        print("\n[NGPowers Mutate] Overall Score: N/A (time budget exhausted; 0 mutants evaluated)")
    else:
        print(
            f"\n[NGPowers Mutate] Overall Score: {overall_score:.2f}% "
            f"(killed={tot_killed}, timeout={tot_timeout}, survived={tot_survived})"
        )

    for s in summaries:
        for m in s.survived_mutants:
            print(f"  SURVIVED {s.file_path}:{m['line']} [{m['kind']}] {m['original']} -> {m['mutated']}")

    if args.report_json:
        out_json = Path(args.report_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "overall_score": overall_score,
            "time_budget_exhausted": budget_exhausted,
            "killed": tot_killed,
            "timeout": tot_timeout,
            "survived": tot_survived,
            "targets": [dataclasses.asdict(s) for s in summaries],
        }
        out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.report_md:
        out_md = Path(args.report_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(format_markdown_report(summaries, overall_score), encoding="utf-8")

    if args.save_baseline:
        save_baseline(summaries, baseline_path)
        print(f"[NGPowers Mutate] Baseline saved to: {baseline_path}")

    if args.check_baseline:
        failures.extend(check_baseline_regressions(summaries, baseline_path, tolerance=args.tolerance))

    if args.min_score is not None:
        if overall_score is None:
            failures.append(
                f"Time budget exhausted before any mutant was evaluated (min_score={args.min_score:.2f}%)"
            )
        elif overall_score < args.min_score:
            failures.append(f"Overall score {overall_score:.2f}% < min_score {args.min_score:.2f}%")

    for rel, t_min, s in executed_entries:
        if t_min is not None and s.total > 0 and s.score < t_min:
            failures.append(f"{rel}: score {s.score:.2f}% < target min_score {t_min:.2f}%")

    if failures:
        print("\n[NGPowers Mutate] Quality Gate Findings:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        return 0 if args.advisory else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
