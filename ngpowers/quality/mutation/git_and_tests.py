"""Git diff parsing, AST-narrowed Python test discovery, and subprocess test execution."""

from __future__ import annotations

import ast
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Set, Tuple

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
DEFAULT_MAX_IMPORTED_TESTS = 6
STANDARD_TEST_BASES = frozenset({"TestCase", "IsolatedAsyncioTestCase", "object"})
SETUP_TEARDOWN_METHODS = frozenset({"setUp", "tearDown", "setUpClass", "tearDownClass"})
_PYTHON_MARKERS = ("pyproject.toml", "setup.py", "requirements.txt", ".ngpowers/mutation.yml")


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


def project_has_python_markers(project_root: str) -> bool:
    """Return True when project_root contains standard Python markers or top-level .py files."""
    root = Path(project_root)
    for rel_marker in _PYTHON_MARKERS:
        if (root / rel_marker).is_file():
            return True
    try:
        return any(entry.is_file() and entry.suffix == ".py" for entry in root.iterdir())
    except OSError:
        return False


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
