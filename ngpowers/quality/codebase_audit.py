#!/usr/bin/env python3
"""
codebase_audit.py - Polyglot 7-Pillar Codebase & Architecture Scanner (Read-Only).

Detects active language stacks (Go, Rust, Frontend TS/JS, Python, C#/.NET, SQL)
across single-repo or polyrepo component workspaces and executes stack-relevant
static checks for God-files, coverage profiles, test hygiene, architecture,
CISO red flags, integration/E2E/load traceability, and repository hygiene.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple


from ngpowers.core.config import (  # noqa: E402
    AGENT_ENV_DIRS,
    get_project_root,
    load_profile,
    resolve_component_paths,
)

IGNORE_DIRS: Set[str] = {
    ".git",
    "node_modules",
    "vendor",
    ".next",
    "dist",
    "build",
    "coverage",
    "__pycache__",
    ".venv",
    "venv",
    "target",
    "bin",
    "bin_host",
    "obj",
    ".pytest_cache",
    "playwright-report",
    "test-results",
} | set(AGENT_ENV_DIRS)

STACK_ALIASES: Dict[str, str] = {
    "go": "go",
    "golang": "go",
    "rust": "rust",
    "rs": "rust",
    "frontend": "frontend",
    "ts": "frontend",
    "tsx": "frontend",
    "js": "frontend",
    "jsx": "frontend",
    "typescript": "frontend",
    "javascript": "frontend",
    "react": "frontend",
    "nextjs": "frontend",
    "web": "frontend",
    "playwright-e2e": "frontend",
    "python": "python",
    "py": "python",
    "csharp": "csharp",
    "c#": "csharp",
    "dotnet": "csharp",
    "cs": "csharp",
    "sql": "sql",
}

LOC_THRESHOLDS: Dict[str, Tuple[int, int]] = {
    "go_prod": (400, 600),
    "go_test": (600, 900),
    "rs_prod": (400, 600),
    "rs_test": (600, 900),
    "cs_prod": (350, 550),
    "cs_test": (600, 900),
    "tsx_comp": (300, 500),
    "ts_code": (350, 550),
    "js_code": (400, 600),
    "css_code": (400, 600),
    "py_prod": (400, 600),
    "py_test": (600, 900),
}

CATEGORY_TO_STACK: Dict[str, str] = {
    "go_prod": "go",
    "go_test": "go",
    "rs_prod": "rust",
    "rs_test": "rust",
    "cs_prod": "csharp",
    "cs_test": "csharp",
    "tsx_comp": "frontend",
    "ts_code": "frontend",
    "js_code": "frontend",
    "css_code": "frontend",
    "py_prod": "python",
    "py_test": "python",
}

GARBAGE_EXTS = {".exe", ".dll", ".out", ".prof", ".test", ".bak", ".orig"}

# Go patterns
GO_CISO_PATTERNS: List[Tuple[str, str, bool, str, re.Pattern[str]]] = [
    ("A09-SILENT-LOG", "HIGH", False, "gormlogger.Silent hides SQL errors/injections (use gormlogger.Warn)",
     re.compile(r"(?:logger|gormlogger)\.Silent\b")),
    ("A09-RAW-PRINTLN", "LOW", False, "Unstructured fmt.Println/Printf in prod code (use slog/zap)",
     re.compile(r"\bfmt\.Print(?:ln|f)\s*\(")),
    ("A05-SQL-CONCAT", "CRITICAL", False, "Potential SQL string interpolation via fmt.Sprintf",
     re.compile(r'fmt\.Sprintf\s*\(\s*"(?i:SELECT|INSERT|UPDATE|DELETE)\b')),
    ("A04-WEAK-RNG", "MEDIUM", False, "Weak math/rand import (ensure crypto/rand for tokens/IDs)",
     re.compile(r'"math/rand"')),
    ("A10-UNBOUNDED-HTTP", "MEDIUM", False, "Direct &http.Client{} instantiation (verify Timeout & pooling)",
     re.compile(r"&http\.Client\s*\{\s*\}")),
    ("CISO-DEV-BYPASS-GUARD", "HIGH", False, "Negative prod env check (use explicit allowlist: development/test)",
     re.compile(r'(?:APP_ENV|appEnv|env)\s*!=\s*"prod(?:uction)?"')),
    ("A10-PANIC-SWALLOW", "HIGH", True, "Test swallowing panic via recover()",
     re.compile(r"defer\s+func\s*\(\s*\)\s*\{\s*(?:_\s*=\s*)?recover\(\)\s*\}\(\)")),
    ("TEST-TIME-SLEEP", "MEDIUM", True, "time.Sleep in unit test causes slow/flaky runs (use channels/Eventually)",
     re.compile(r"\btime\.Sleep\s*\(")),
    ("TEST-FIREWALL-BIND", "HIGH", True,
     "Unit test binds non-127.0.0.1 socket (triggers OS Firewall popup); use httptest.NewRecorder or 127.0.0.1:0",
     re.compile(
         r'(?:net\.Listen|\.Listen)\s*\(\s*(?:[^,]+,\s*)?"tcp[46]?"\s*,\s*"(?::\d+|0\.0\.0\.0:\d+|localhost:\d+|\[::\]:\d+)"'
         r'|(?:http\.ListenAndServe|app\.Listen)\s*\(\s*"(?::\d+|0\.0\.0\.0:\d+|localhost:\d+)"'
     )),
]

GO_PERF_PATTERNS: List[Tuple[str, str, re.Pattern[str]]] = [
    ("HT-FOR-UPDATE", "Row-level lock contention / external IO risk inside SELECT FOR UPDATE path (verify load tests)",
     re.compile(r"(?i)FOR\s+UPDATE")),
    ("HT-RPC-IN-LOOP", "Network/DB call inside loop (potential N+1 or sequential RPC bottleneck under load)",
     re.compile(r"for\s+.*\{[\s\S]{1,280}?(?:\.(?:Query|Exec|Raw|Where|Find|First|RequestWithContext|Publish)\s*\()", re.MULTILINE)),
    ("HT-UNBOUNDED-GO", "Goroutine spawned in handler/service (verify bounded semaphore/workerpool & graceful wait)",
     re.compile(r"\bgo\s+func\s*\(")),
    ("HT-HEAVY-READ-AGG", "Heavy SQL aggregation / materialized view refresh (verify composite index, singleflight & load test)",
     re.compile(r"(?i)\b(?:REFRESH\s+MATERIALIZED\s+VIEW|GROUP\s+BY\s+[a-z0-9_.,\s]+HAVING)\b")),
]

GO_INTEGRATION_PATTERNS: List[Tuple[str, str, re.Pattern[str]]] = [
    ("INT-SYNC-FANOUT", "Synchronous cross-service RPC (Broker Request / HTTP / gRPC client call)",
     re.compile(r"\b(?:RequestWithContext|nc\.Request|http\.NewRequestWithContext)\s*\(")),
    ("INT-ASYNC-SAGA", "Asynchronous message broker event publish or subscription",
     re.compile(r"\b(?:QueueSubscribe|Subscribe|Publish|PublishMsg|PublishAsync)\s*\(")),
    ("INT-POLYGLOT-STORAGE", "External storage/search/realtime integration (S3/MinIO, Typesense, Centrifugo, ScyllaDB, ClickHouse)",
     re.compile(r"\b(?:minio\.New|typesense\.NewClient|gocent\.New|gocql\.NewCluster|clickhouse\.Open)\b")),
]

WILDCARD_SERVER_ADDR_RE = re.compile(
    r'Addr\s*:\s*(?:":\d*"|fmt\.Sprintf\s*\(\s*":%[ds]")'
    r'|net\.Listen\s*\(\s*"tcp"\s*,\s*":"\s*\+'
    r'|app\.Listen\s*\(\s*":"\s*\+'
)
SIGNAL_TRAP_RE = re.compile(r"\b(?:signal\.Notify|SetupGracefulShutdown|ManageGracefulShutdown)\s*\(")
ROUTE_RE = re.compile(
    r"""(?:\.(?:HandleFunc|Get|Post|Put|Delete|Patch|Handle)\s*\(\s*["']([^"']*?/api/[^"']+|/[a-zA-Z0-9_\-/]+)["'])"""
)
GO_TEST_FUNC_RE = re.compile(r"\bfunc\s+Test[A-Za-z0-9_]+\s*\(\s*t\s+\*testing\.T\s*\)")
GO_TPARALLEL_RE = re.compile(r"\bt\.Parallel\s*\(\s*\)")

# Rust patterns
RUST_WILDCARD_USE_RE = re.compile(r"^\s*pub\s+use\s+[^;]+::\*\s*;", re.MULTILINE)
RUST_PROD_PANIC_RE = re.compile(r"\.(?:unwrap|expect)\s*\(|\bpanic!\s*\(")
RUST_UNSAFE_RE = re.compile(r"\bunsafe\s*\{")
RUST_CFG_TEST_MOD_RE = re.compile(
    r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]\s*(?:#\[[^\]]*\]\s*)*(?:pub(?:\([^)]*\))?\s+)?mod\s+([A-Za-z_][A-Za-z0-9_]*)\s*;"
)
RUST_STD_MUTEX_RE = re.compile(r"\bstd::sync::(?:Mutex\b|\{[^}]*\bMutex\b)")
RUST_STD_RWLOCK_RE = re.compile(r"\bstd::sync::(?:RwLock\b|\{[^}]*\bRwLock\b)")
RUST_ASYNC_FN_RE = re.compile(r"\basync\s+fn\b")
RUST_BLOCKING_ASYNC_RE = re.compile(r"\bstd::(?:thread::sleep|fs::(?:read|write|OpenOptions|File))\b")
RUST_LET_BINDING_RE = re.compile(r"^\s*(?:(?:if|while)\s+)?let\s+(?:mut\s+)?([A-Za-z_][A-Za-z0-9_]*)(?:\s*:\s*[^=]+)?\s*=(?!=)(.*)$", re.DOTALL)
RUST_IF_LET_GUARD_RE = re.compile(r"^\s*(?:if|while)\s+let\s+[A-Za-z_][A-Za-z0-9_:]*\s*\(\s*(?:mut\s+)?([A-Za-z_][A-Za-z0-9_]*)\s*\)\s*=(?!=)(.*)$", re.DOTALL)
RUST_DROP_CALL_RE = re.compile(r"\b(?:std::mem::|mem::)?drop\s*\(\s*(?:&(?:mut\s+)?)?([A-Za-z_][A-Za-z0-9_]*)\s*\)")

# Frontend patterns
FE_XSS_RE = re.compile(r"\bdangerouslySetInnerHTML\b")
FE_EVAL_RE = re.compile(r"\b(?:eval|new\s+Function)\s*\(")
FE_USE_EFFECT_RE = re.compile(r"\buseEffect\s*\(")
FE_SUBSCRIPTION_RE = re.compile(
    r"\b(?:addEventListener|setInterval|setTimeout|WebSocket|EventSource|subscribe)\b"
)
FE_CLEANUP_RE = re.compile(
    r"\breturn\s*(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>|\breturn\s+function\b|\breturn\s+[A-Za-z_$][A-Za-z0-9_$]*\s*;"
)
FE_CONCISE_CLEANUP_ARROW_RE = re.compile(
    r"^\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][A-Za-z0-9_$]*)\s*=>\s*(?:\([^)]*\)\s*=>|[A-Za-z_$][A-Za-z0-9_$]*\s*=>|function\b)"
)

# Python patterns
PY_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:\s*(?:#.*)?$", re.MULTILINE)
PY_EVAL_RE = re.compile(r"\b(?:eval|exec)\s*\(")
PY_SHELL_TRUE_RE = re.compile(r"subprocess\.[A-Za-z0-9_]+\([^\)]*\bshell\s*=\s*True")
PY_SQL_FSTRING_RE = re.compile(r'\.(?:execute|executemany)\s*\(\s*f["\'](?i:SELECT|INSERT|UPDATE|DELETE)\b')
PY_ASYNC_DEF_RE = re.compile(r"\basync\s+def\b")
PY_BLOCKING_ASYNC_RE = re.compile(r"\b(?:time\.sleep|requests\.(?:get|post|put|delete|patch|request))\s*\(")
PY_TIME_SLEEP_RE = re.compile(r"\btime\.sleep\s*\(")

# C# patterns
CS_ASYNC_VOID_RE = re.compile(r"\basync\s+void\s+([A-Za-z0-9_]+)\s*\(")
CS_SYNC_OVER_ASYNC_RE = re.compile(r"\)\s*\.(?:Result\b|Wait\s*\(\s*\)|GetAwaiter\s*\(\s*\)\.GetResult\s*\(\s*\))")
CS_SQL_INTERP_RE = re.compile(r'\$"(?i:SELECT|INSERT|UPDATE|DELETE)\b[^"]*\{')
CS_HOST_SIDE_EFFECT_RE = re.compile(r"\b(?:SpecialFolder\.MyDocuments|USERPROFILE|Registry\.(?:CurrentUser|LocalMachine|SetValue))\b")


@dataclass
class FileMetric:
    path: str
    service: str
    category: str
    lines: int
    status: str  # OK, WARN, GOD_FILE


@dataclass
class Finding:
    pillar: str
    severity: str
    code: str
    file: str
    line: int
    message: str


@dataclass
class CoverageReport:
    service: str
    stack: str
    raw_pct: float
    internal_pct: Optional[float]
    clean_prod_pct: float
    passed_gate: bool


@dataclass
class ParallelTestStats:
    service: str
    test_funcs: int = 0
    parallel_calls: int = 0


@dataclass
class IntegrationPoint:
    service: str
    kind: str
    file: str
    line: int
    detail: str
    covered_in_e2e: bool = False


@dataclass
class AuditSummary:
    timestamp: str
    workspace: str
    detected_stacks: List[str] = field(default_factory=list)
    total_files_scanned: int = 0
    total_loc: int = 0
    god_files: List[FileMetric] = field(default_factory=list)
    warn_files: List[FileMetric] = field(default_factory=list)
    top_files_by_service: Dict[str, List[FileMetric]] = field(default_factory=dict)
    coverage_reports: List[CoverageReport] = field(default_factory=list)
    parallel_test_stats: Dict[str, ParallelTestStats] = field(default_factory=dict)
    findings: List[Finding] = field(default_factory=list)
    integration_points: List[IntegrationPoint] = field(default_factory=list)
    discovered_routes: List[str] = field(default_factory=list)
    uncovered_e2e_routes: List[str] = field(default_factory=list)
    uncovered_k6_routes: List[str] = field(default_factory=list)
    hotspot_services_missing_k6: List[str] = field(default_factory=list)
    hygiene_issues: List[str] = field(default_factory=list)


@dataclass
class _ScanContext:
    summary: AuditSummary
    active_stacks: Set[str]
    routes_set: Set[str] = field(default_factory=set)
    e2e_corpus: List[str] = field(default_factory=list)
    k6_corpus: List[str] = field(default_factory=list)
    svc_signal_traps: Dict[str, List[str]] = field(default_factory=dict)
    svc_has_run_test: Set[str] = field(default_factory=set)
    svc_wildcard_listeners: Dict[str, List[Tuple[str, int]]] = field(default_factory=dict)
    svc_perf_hotspots: Dict[str, int] = field(default_factory=dict)
    up_migrations: Dict[str, Tuple[Path, str]] = field(default_factory=dict)
    down_migrations: Set[str] = field(default_factory=set)
    per_service_files: Dict[str, List[FileMetric]] = field(default_factory=dict)
    rust_cfg_test_modules: Set[str] = field(default_factory=set)


def normalize_stack_name(name: str) -> Optional[str]:
    return STACK_ALIASES.get(str(name or "").strip().lower())


def _line_number(content: str, offset: int) -> int:
    return content.count("\n", 0, max(0, offset)) + 1


def classify_file(path: Path) -> Optional[str]:
    name = path.name
    low = name.lower()
    suffix = path.suffix.lower()

    if suffix == ".go":
        if low.endswith(".pb.go") or "_gen.go" in low or "_mock" in low or "mocks" in path.parts:
            return None
        return "go_test" if low.endswith("_test.go") else "go_prod"

    if suffix == ".rs":
        parts_low = {p.lower() for p in path.parts}
        is_test = (
            "tests" in parts_low
            or "server_tests" in parts_low
            or low.startswith("tests_")
            or low.endswith(("_test.rs", "_tests.rs"))
            or low == "tests.rs"
        )
        return "rs_test" if is_test else "rs_prod"

    if suffix == ".cs":
        if low.endswith((".designer.cs", ".g.cs", ".g.i.cs")):
            return None
        is_test = (
            low.endswith(("test.cs", "tests.cs"))
            or low == "verifyharness.cs"
            or any(p.lower() in ("tests", "test", "verifyharness") for p in path.parts)
        )
        return "cs_test" if is_test else "cs_prod"

    if suffix == ".tsx":
        return "tsx_comp"
    if suffix == ".ts" and not low.endswith(".d.ts"):
        return "ts_code"
    if suffix in (".js", ".jsx") and not low.endswith(".min.js"):
        return "js_code"
    if suffix == ".css" and not low.endswith(".min.css"):
        return "css_code"

    if suffix == ".py":
        is_test = low.startswith("test_") or low.endswith("_test.py") or "tests" in path.parts
        return "py_test" if is_test else "py_prod"

    return None


def _is_test_file(path: Path, category: str) -> bool:
    if category.endswith("_test"):
        return True
    low = path.name.lower()
    return low.endswith((".spec.ts", ".spec.tsx", ".test.ts", ".test.tsx", ".spec.js", ".test.js"))


def _resolve_scan_roots(workspace: Path) -> List[Tuple[str, Path]]:
    """Resolve scan roots supporting both single-repo and polyrepo component layouts."""
    roots: List[Tuple[str, Path]] = []
    seen_real: Set[str] = set()

    comps = resolve_component_paths(str(workspace))
    if comps:
        for comp in comps:
            comp_path = Path(comp["abs_path"])
            if not comp_path.is_dir():
                continue
            real_key = os.path.normcase(os.path.realpath(comp_path))
            if real_key in seen_real:
                continue
            seen_real.add(real_key)
            roots.append((comp["name"], comp_path))

        # Include workspace-level test/docs/infra directories not covered by component dirs
        ws_real = os.path.normcase(os.path.realpath(workspace))
        for extra_name in ("test", "tests", "e2e", "load", "migrations", "db", "deploy"):
            extra_dir = workspace / extra_name
            if not extra_dir.is_dir():
                continue
            extra_real = os.path.normcase(os.path.realpath(extra_dir))
            if any(
                extra_real == r or extra_real.startswith(r + os.sep)
                for r in seen_real
                if r != ws_real
            ):
                continue
            if extra_real not in seen_real:
                seen_real.add(extra_real)
                roots.append((extra_name, extra_dir))

    if not roots:
        roots.append((workspace.name, workspace))
    return roots


def detect_stacks(workspace: Path, scan_roots: Sequence[Tuple[str, Path]], explicit_stacks: Optional[str] = None) -> List[str]:
    """Detect active tech stacks from --stacks, .ngpowers/profile.yml, or repo files."""
    if explicit_stacks:
        parsed: Set[str] = set()
        for raw in explicit_stacks.split(","):
            norm = normalize_stack_name(raw)
            if norm:
                parsed.add(norm)
        if parsed:
            return sorted(parsed)

    detected: Set[str] = set()
    prof = load_profile(str(workspace)) or {}
    for raw in prof.get("stacks") or []:
        norm = normalize_stack_name(str(raw))
        if norm:
            detected.add(norm)

    for _, root_dir in scan_roots:
        for dirpath, dirnames, filenames in os.walk(root_dir):
            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]
            for fn in filenames:
                low = fn.lower()
                if low in ("go.mod", "go.work") or low.endswith(".go"):
                    detected.add("go")
                elif low == "cargo.toml" or low.endswith(".rs"):
                    detected.add("rust")
                elif low == "package.json" or low.endswith((".ts", ".tsx", ".js", ".jsx")):
                    detected.add("frontend")
                elif (
                    low in ("pyproject.toml", "requirements.txt", "uv.lock", "pylock.toml", "poetry.lock", "setup.py", "setup.cfg", "pipfile")
                    or (low.startswith("requirements") and low.endswith(".txt"))
                    or low.endswith(".py")
                ):
                    detected.add("python")
                elif low.endswith((".csproj", ".sln", ".slnx", ".cs")):
                    detected.add("csharp")
                elif low.endswith(".sql"):
                    detected.add("sql")

    return sorted(detected)


def detect_service_name(workspace: Path, root_label: str, root_dir: Path, file_path: Path) -> str:
    if root_dir != workspace:
        return root_label
    try:
        rel = file_path.relative_to(workspace)
        parts = rel.parts
        if len(parts) >= 2 and parts[0] in ("services", "apps", "crates", "packages", "web", "util", "test"):
            return f"{parts[0]}/{parts[1]}"
        return parts[0] if len(parts) > 1 else workspace.name
    except ValueError:
        return root_label


def parse_go_coverage(cov_file: Path, service: str) -> Optional[CoverageReport]:
    if not cov_file.is_file():
        return None
    raw_stmt = raw_cov = int_stmt = int_cov = clean_stmt = clean_cov = 0
    for line in cov_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("mode:") or not line.strip():
            continue
        parts = line.split()
        if len(parts) != 3:
            continue
        file_part = parts[0].split(":")[0]
        try:
            stmts, count = int(parts[1]), int(parts[2])
        except ValueError:
            continue
        covered = stmts if count > 0 else 0
        raw_stmt += stmts
        raw_cov += covered

        is_mock_or_gen = any(tok in file_part for tok in ("/mocks/", "_mock", ".pb.go", "_gen.go"))
        is_cmd = "/cmd/" in file_part or file_part.endswith("main.go")
        if "/internal/" in file_part and not is_mock_or_gen:
            int_stmt += stmts
            int_cov += covered
        if not is_mock_or_gen and not is_cmd:
            clean_stmt += stmts
            clean_cov += covered

    if raw_stmt == 0:
        return None
    raw_pct = round(raw_cov * 100.0 / raw_stmt, 1)
    int_pct = round(int_cov * 100.0 / int_stmt, 1) if int_stmt else raw_pct
    clean_pct = round(clean_cov * 100.0 / clean_stmt, 1) if clean_stmt else raw_pct
    return CoverageReport(service, "go", raw_pct, int_pct, clean_pct, clean_pct >= 80.0)


def parse_lcov_coverage(lcov_file: Path, service: str, stack: str) -> Optional[CoverageReport]:
    if not lcov_file.is_file():
        return None
    total_lf = 0
    total_lh = 0
    for line in lcov_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if line.startswith("LF:"):
            try:
                total_lf += int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
        elif line.startswith("LH:"):
            try:
                total_lh += int(line.split(":", 1)[1].strip())
            except ValueError:
                pass
    if total_lf == 0:
        return None
    pct = round(total_lh * 100.0 / total_lf, 1)
    return CoverageReport(service, stack, pct, None, pct, pct >= 80.0)


def parse_xml_coverage(xml_file: Path, service: str, stack: str) -> Optional[CoverageReport]:
    if not xml_file.is_file():
        return None
    try:
        root = ET.parse(xml_file).getroot()
    except (OSError, ET.ParseError):
        return None
    line_rate = root.attrib.get("line-rate")
    if line_rate is None:
        return None
    try:
        pct = round(float(line_rate) * 100.0, 1)
    except ValueError:
        return None
    return CoverageReport(service, stack, pct, None, pct, pct >= 80.0)


def parse_json_coverage_summary(summary_file: Path, service: str, stack: str) -> Optional[CoverageReport]:
    if not summary_file.is_file():
        return None
    try:
        data = json.loads(summary_file.read_text(encoding="utf-8", errors="ignore"))
        pct = float(data["total"]["lines"]["pct"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    pct = round(pct, 1)
    return CoverageReport(service, stack, pct, None, pct, pct >= 80.0)


def _mask_rust_non_code(content: str) -> str:
    """Replace Rust comments, string/raw-string literals, and char literals with spaces.

    Preserves newlines and character offsets so line numbers remain exact while
    brace tracking ignores braces inside literals and comments.
    """
    n = len(content)
    out = list(content)
    i = 0

    def _blank(start: int, end: int) -> None:
        for idx in range(start, end):
            if out[idx] != "\n":
                out[idx] = " "

    while i < n:
        ch = content[i]
        nxt = content[i + 1] if i + 1 < n else ""

        # Line comment // ...
        if ch == "/" and nxt == "/":
            j = content.find("\n", i + 2)
            end = n if j == -1 else j
            _blank(i, end)
            i = end
            continue

        # Nested block comment /* ... */
        if ch == "/" and nxt == "*":
            depth = 1
            j = i + 2
            while j < n and depth > 0:
                if content[j] == "/" and j + 1 < n and content[j + 1] == "*":
                    depth += 1
                    j += 2
                elif content[j] == "*" and j + 1 < n and content[j + 1] == "/":
                    depth -= 1
                    j += 2
                else:
                    j += 1
            _blank(i, j)
            i = j
            continue

        # Raw string literals: r"...", r#"..."#, br#"..."#, rb#"..."#
        prev_is_ident = i > 0 and (content[i - 1].isalnum() or content[i - 1] == "_")
        if not prev_is_ident and ch in ("r", "b"):
            prefix_end = i
            if ch == "r":
                prefix_end = i + 1
            elif ch == "b" and nxt == "r":
                prefix_end = i + 2
            if prefix_end > i:
                k = prefix_end
                while k < n and content[k] == "#":
                    k += 1
                if k < n and content[k] == '"':
                    hashes = k - prefix_end
                    closing = '"' + ("#" * hashes)
                    end_idx = content.find(closing, k + 1)
                    end = n if end_idx == -1 else end_idx + len(closing)
                    _blank(i, end)
                    i = end
                    continue

        # Byte string b"..." or regular string "..."
        if (ch == "b" and not prev_is_ident and nxt == '"') or ch == '"':
            j = i + (2 if ch == "b" else 1)
            while j < n:
                if content[j] == "\\":
                    j += 2
                    continue
                if content[j] == '"':
                    j += 1
                    break
                j += 1
            _blank(i, min(j, n))
            i = j
            continue

        # Char literal '{', '\'', '\x7b', '\u{7b}' or byte literal b'{' (not lifetimes 'a)
        if (ch == "b" and not prev_is_ident and nxt == "'") or ch == "'":
            q_start = i + 1 if ch == "b" else i
            if q_start + 1 < n and content[q_start + 1] == "\\":
                j = q_start + 2
                while j < n and content[j] != "\n":
                    if content[j] == "\\":
                        j += 2
                        continue
                    if content[j] == "'":
                        _blank(i, j + 1)
                        i = j + 1
                        break
                    j += 1
                else:
                    i += 1
                continue
            if q_start + 2 < n and content[q_start + 2] == "'" and content[q_start + 1] != "\n":
                _blank(i, q_start + 3)
                i = q_start + 3
                continue

        i += 1

    return "".join(out)


def _strip_rust_cfg_test(content: str) -> str:
    """Remove #[cfg(test)] blocks so inline unit tests do not trigger prod findings."""
    masked = _mask_rust_non_code(content)
    lines = content.splitlines(keepends=True)
    masked_lines = masked.splitlines(keepends=True)
    out: List[str] = []
    idx = 0
    total = len(lines)
    while idx < total:
        if "#[cfg(test)]" in masked_lines[idx] or re.search(r"#\[\s*cfg\s*\(\s*test\s*\)\s*\]", masked_lines[idx]):
            # Skip attribute line and the attached block/item
            out.append("\n")
            idx += 1
            depth = 0
            seen_brace = False
            while idx < total:
                cur_masked = masked_lines[idx]
                depth += cur_masked.count("{") - cur_masked.count("}")
                if "{" in cur_masked:
                    seen_brace = True
                out.append("\n")
                idx += 1
                if seen_brace and depth <= 0:
                    break
                if not seen_brace and cur_masked.strip().endswith(";"):
                    break
            continue
        out.append(lines[idx])
        idx += 1
    return "".join(out)


def _collect_rust_cfg_test_modules(curr_dir: Path, filenames: Sequence[str], out: Set[str]) -> None:
    """Collect module files declared under #[cfg(test)] in sibling lib.rs/main.rs/mod.rs."""
    for entry in filenames:
        if entry not in ("lib.rs", "main.rs", "mod.rs"):
            continue
        entry_path = curr_dir / entry
        try:
            text = entry_path.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        masked = _mask_rust_non_code(text)
        for m in RUST_CFG_TEST_MOD_RE.finditer(masked):
            mod_name = m.group(1)
            out.add(os.path.normcase(str((curr_dir / f"{mod_name}.rs").resolve())))
            out.add(os.path.normcase(str((curr_dir / mod_name / "mod.rs").resolve())))


def _find_matching_paren(text: str, open_idx: int) -> int:
    depth = 0
    for idx in range(open_idx, len(text)):
        ch = text[idx]
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return idx
    return -1


def _find_rust_await_lock_lines(masked_prod: str) -> List[int]:
    """Find .await points where a std::sync Mutex/RwLock guard is still held in scope."""
    has_std_mutex = bool(RUST_STD_MUTEX_RE.search(masked_prod))
    has_std_rwlock = bool(RUST_STD_RWLOCK_RE.search(masked_prod))
    if not (has_std_mutex or has_std_rwlock) or ".await" not in masked_prod:
        return []

    methods: List[str] = []
    if has_std_mutex:
        methods.append("lock")
    if has_std_rwlock:
        methods.extend(("read", "write"))
    sync_lock_call_re = re.compile(rf"\.\s*(?:{'|'.join(methods)})\s*\(")

    def _has_sync_lock_call(snippet: str, snippet_start: int) -> bool:
        for m in sync_lock_call_re.finditer(snippet):
            open_paren = m.end() - 1
            close_paren = _find_matching_paren(snippet, open_paren)
            if close_paren == -1:
                return True
            abs_after = snippet_start + close_paren + 1
            tail = masked_prod[abs_after:abs_after + 24].lstrip()
            # Ignore async lock calls such as tokio::sync::Mutex::lock().await
            if re.match(r"^\.\s*await\b", tail):
                continue
            return True
        return False

    # Scan braced scopes and statements sequentially
    scope_stack: List[bool] = []  # True if current block is inside an async body
    active_guards: Dict[str, int] = {}  # guard_name -> scope depth where it is dropped
    pending_async = False
    pending_non_async = False
    stmt_start = 0
    await_lines: List[int] = []
    seen_lines: Set[int] = set()

    token_re = re.compile(r"\basync\s+fn\b|\basync\s+(?:move\s*)?(?=\{)|\bfn\b|\.\s*await\b|[{};]")

    def _process_stmt_segment(seg_start: int, seg_end: int, cur_depth: int, next_brace: bool) -> bool:
        """Process text before ;, {, }, or .await; return True if snippet holds a sync lock."""
        if not (scope_stack and scope_stack[-1]):
            return False
        seg = masked_prod[seg_start:seg_end]
        for dm in RUST_DROP_CALL_RE.finditer(seg):
            active_guards.pop(dm.group(1), None)

        has_sync_call = _has_sync_lock_call(seg, seg_start)
        if has_sync_call:
            if_let_m = RUST_IF_LET_GUARD_RE.match(seg)
            if if_let_m and next_brace:
                name = if_let_m.group(1)
                if name != "_":
                    active_guards[name] = cur_depth + 1
            else:
                let_m = RUST_LET_BINDING_RE.match(seg)
                if let_m:
                    name = let_m.group(1)
                    rhs_offset = seg_start + let_m.start(2)
                    rhs = let_m.group(2)
                    rhs_stripped = rhs.lstrip()
                    rhs_abs = rhs_offset + (len(rhs) - len(rhs_stripped))
                    if (
                        name != "_"
                        and not rhs_stripped.startswith(("match ", "match("))
                        and _has_sync_lock_call(rhs_stripped, rhs_abs)
                    ):
                        active_guards[name] = cur_depth
        return has_sync_call

    for m in token_re.finditer(masked_prod):
        tok = m.group(0)
        if tok == "{":
            _process_stmt_segment(stmt_start, m.start(), len(scope_stack), next_brace=True)
            if pending_async:
                scope_stack.append(True)
            elif pending_non_async:
                scope_stack.append(False)
            else:
                scope_stack.append(scope_stack[-1] if scope_stack else False)
            pending_async = False
            pending_non_async = False
            stmt_start = m.end()
        elif tok == "}":
            _process_stmt_segment(stmt_start, m.start(), len(scope_stack), next_brace=False)
            closing_depth = len(scope_stack)
            if scope_stack:
                scope_stack.pop()
            for gname in [k for k, d in active_guards.items() if d >= closing_depth]:
                del active_guards[gname]
            pending_async = False
            pending_non_async = False
            stmt_start = m.end()
        elif tok == ";":
            _process_stmt_segment(stmt_start, m.start(), len(scope_stack), next_brace=False)
            pending_async = False
            pending_non_async = False
            stmt_start = m.end()
        elif tok.startswith("async"):
            if "fn" in tok:
                pending_async = True
                pending_non_async = False
            else:
                pending_async = True
                pending_non_async = False
        elif tok == "fn":
            if not pending_async:
                pending_non_async = True
        elif tok.startswith("."):  # .await
            # Check if this .await belongs directly to a sync lock call (e.g. async tokio lock)
            seg_has_sync = _process_stmt_segment(stmt_start, m.start(), len(scope_stack), next_brace=False)
            if scope_stack and scope_stack[-1] and (active_guards or seg_has_sync):
                ln = _line_number(masked_prod, m.start())
                if ln not in seen_lines:
                    seen_lines.add(ln)
                    await_lines.append(ln)
    return await_lines


def _mask_js_non_code(content: str) -> str:
    """Replace JS/TS comments and string literals with spaces while preserving newlines."""
    n = len(content)
    out = list(content)
    i = 0

    def _blank(start: int, end: int) -> None:
        for idx in range(start, end):
            if out[idx] != "\n":
                out[idx] = " "

    while i < n:
        ch = content[i]
        nxt = content[i + 1] if i + 1 < n else ""
        if ch == "/" and nxt == "/":
            j = content.find("\n", i + 2)
            end = n if j == -1 else j
            _blank(i, end)
            i = end
            continue
        if ch == "/" and nxt == "*":
            end_idx = content.find("*/", i + 2)
            end = n if end_idx == -1 else end_idx + 2
            _blank(i, end)
            i = end
            continue
        if ch in ("'", '"', "`"):
            quote = ch
            j = i + 1
            while j < n:
                if content[j] == "\\":
                    j += 2
                    continue
                if content[j] == quote:
                    j += 1
                    break
                j += 1
            _blank(i, min(j, n))
            i = j
            continue
        i += 1
    return "".join(out)


def _extract_first_call_arg(masked: str, open_paren: int, close_paren: int) -> str:
    """Extract first argument of a call expression respecting nested brackets."""
    p_depth = b_depth = s_depth = 0
    for idx in range(open_paren + 1, close_paren):
        ch = masked[idx]
        if ch == "(":
            p_depth += 1
        elif ch == ")":
            p_depth -= 1
        elif ch == "{":
            b_depth += 1
        elif ch == "}":
            b_depth -= 1
        elif ch == "[":
            s_depth += 1
        elif ch == "]":
            s_depth -= 1
        elif ch == "," and p_depth == 0 and b_depth == 0 and s_depth == 0:
            return masked[open_paren + 1:idx]
    return masked[open_paren + 1:close_paren]


def _find_fe_effects_without_cleanup(content: str) -> List[int]:
    """Return line numbers of useEffect calls that register subscriptions without cleanup."""
    masked = _mask_js_non_code(content)
    lines: List[int] = []
    for m in FE_USE_EFFECT_RE.finditer(masked):
        open_paren = m.end() - 1
        close_paren = _find_matching_paren(masked, open_paren)
        if close_paren == -1:
            continue
        callback = _extract_first_call_arg(masked, open_paren, close_paren)
        if FE_CONCISE_CLEANUP_ARROW_RE.match(callback):
            continue
        if not FE_SUBSCRIPTION_RE.search(callback):
            continue
        if FE_CLEANUP_RE.search(callback):
            continue
        lines.append(_line_number(content, m.start()))
    return lines


def _scan_go_file(
    file_path: Path,
    rel_path: str,
    svc: str,
    content: str,
    is_test: bool,
    ctx: _ScanContext,
) -> None:
    norm = rel_path.replace("\\", "/")

    if is_test:
        t_funcs = len(GO_TEST_FUNC_RE.findall(content))
        t_par = len(GO_TPARALLEL_RE.findall(content))
        if t_funcs > 0:
            st = ctx.summary.parallel_test_stats.setdefault(svc, ParallelTestStats(service=svc))
            st.test_funcs += t_funcs
            st.parallel_calls += t_par
        if re.search(r"\b(?:svc|srv|app|s)\.Run\s*\(", content):
            ctx.svc_has_run_test.add(svc)
    else:
        if "/domain/" in norm and re.search(r'"(?:gorm\.io/[^"]+|net/http|[^"]*/handlers|[^"]*/repository)"', content):
            ctx.summary.findings.append(Finding(
                "P2-Arch", "HIGH", "ARCH-DOMAIN-LEAK", rel_path, 1,
                "Domain layer imports transport/ORM/repository package",
            ))
        if ("/handlers/" in norm or "/delivery/" in norm) and re.search(r"\b(?:db\.Exec|db\.Raw|SELECT\s+.*\s+FROM)\b", content):
            ctx.summary.findings.append(Finding(
                "P2-Arch", "MEDIUM", "ARCH-SQL-IN-HANDLER", rel_path, 1,
                "Direct SQL / DB execution inside transport handler (move to UseCase/Repository)",
            ))
        if ("/handlers/" in norm or "/usecase/" in norm) and "context.Background()" in content:
            ln = _line_number(content, content.find("context.Background()"))
            ctx.summary.findings.append(Finding(
                "P2-Arch", "MEDIUM", "ARCH-CTX-BG", rel_path, ln,
                "context.Background() in handler/usecase drops request cancellation & trace_id",
            ))

        if "time.NewTicker(" in content and not any(
            tok in content for tok in ("<-ctx.Done()", "<-s.stop", "<-w.stop", "<-stopCh", "<-done", ".Stop()")
        ):
            ln = _line_number(content, content.find("time.NewTicker("))
            ctx.summary.findings.append(Finding(
                "P2-Shutdown", "HIGH", "ARCH-DETACHED-TICKER", rel_path, ln,
                "Background time.NewTicker without ctx.Done()/stop channel cancellation on shutdown",
            ))

        if ("/cmd/" in norm or "/internal/app/" in norm) and "nc.Close()" in content and "nc.Drain()" not in content:
            ln = _line_number(content, content.find("nc.Close()"))
            ctx.summary.findings.append(Finding(
                "P2-Shutdown", "MEDIUM", "ARCH-NATS-NO-DRAIN", rel_path, ln,
                "NATS connection closed via nc.Close() without prior nc.Drain() during graceful shutdown",
            ))

        if "/cmd/" in norm or "/internal/app/" in norm:
            for m in SIGNAL_TRAP_RE.finditer(content):
                ln = _line_number(content, m.start())
                ctx.svc_signal_traps.setdefault(svc, []).append(f"{rel_path}:{ln}")
            if "test.v" not in content and "127.0.0.1" not in content:
                for m in WILDCARD_SERVER_ADDR_RE.finditer(content):
                    ln = _line_number(content, m.start())
                    ctx.svc_wildcard_listeners.setdefault(svc, []).append((rel_path, ln))

        if "io.ReadAll(r.Body)" in content and "MaxBytesReader" not in content:
            ln = _line_number(content, content.find("io.ReadAll(r.Body)"))
            ctx.summary.findings.append(Finding(
                "P4-CISO", "MEDIUM", "CISO-UNBOUNDED-BODY", rel_path, ln,
                "io.ReadAll(r.Body) without http.MaxBytesReader guard risks memory exhaustion DoS",
            ))

        for int_code, int_desc, int_pat in GO_INTEGRATION_PATTERNS:
            for m in int_pat.finditer(content):
                ln = _line_number(content, m.start())
                ctx.summary.integration_points.append(IntegrationPoint(
                    service=svc, kind=int_code, file=rel_path, line=ln, detail=int_desc,
                ))
                break

        for code, msg, pattern in GO_PERF_PATTERNS:
            for match in pattern.finditer(content):
                if code == "HT-UNBOUNDED-GO" and ("/cmd/" in norm or "/internal/app/" in norm):
                    continue
                ln = _line_number(content, match.start())
                ctx.summary.findings.append(Finding("P6-PerfHT", "MEDIUM", code, rel_path, ln, msg))
                ctx.svc_perf_hotspots[svc] = ctx.svc_perf_hotspots.get(svc, 0) + 1

        for match in ROUTE_RE.finditer(content):
            r = normalize_route(match.group(1))
            if len(r) > 1 and not r.startswith("/debug"):
                ctx.routes_set.add(r)

    for code, sev, test_only, msg, pattern in GO_CISO_PATTERNS:
        if test_only != is_test:
            continue
        for match in pattern.finditer(content):
            ln = _line_number(content, match.start())
            pillar = "P1-TestHonesty" if test_only else "P4-CISO"
            ctx.summary.findings.append(Finding(pillar, sev, code, rel_path, ln, msg))


def _scan_rust_file(
    file_path: Path,
    rel_path: str,
    svc: str,
    content: str,
    is_test: bool,
    ctx: _ScanContext,
) -> None:
    if file_path.name == "mod.rs":
        ctx.summary.findings.append(Finding(
            "P2-Arch", "LOW", "RUST-LEGACY-MOD-RS", rel_path, 1,
            "Legacy mod.rs module layout (prefer Rust 2018+ module.rs naming)",
        ))

    if is_test:
        return

    prod_content = _strip_rust_cfg_test(content)
    masked_prod = _mask_rust_non_code(prod_content)

    for m in RUST_WILDCARD_USE_RE.finditer(masked_prod):
        ctx.summary.findings.append(Finding(
            "P2-Arch", "MEDIUM", "RUST-WILDCARD-REEXPORT", rel_path, _line_number(masked_prod, m.start()),
            "Wildcard `pub use ...::*` obscures crate API boundaries",
        ))

    panic_matches = list(RUST_PROD_PANIC_RE.finditer(masked_prod))
    if panic_matches:
        first_ln = _line_number(masked_prod, panic_matches[0].start())
        ctx.summary.findings.append(Finding(
            "P1-ProdSafety", "MEDIUM" if len(panic_matches) < 3 else "HIGH", "RUST-PROD-PANIC",
            rel_path, first_ln,
            f"Found {len(panic_matches)} panicking .unwrap()/.expect()/panic!() call(s) in production Rust code",
        ))

    for m in RUST_UNSAFE_RE.finditer(masked_prod):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "LOW", "RUST-UNSAFE-BLOCK", rel_path, _line_number(masked_prod, m.start()),
            "`unsafe` block requires explicit safety invariant comment and audit",
        ))

    for ln in _find_rust_await_lock_lines(masked_prod):
        ctx.summary.findings.append(Finding(
            "P6-PerfHT", "HIGH", "RUST-AWAIT-LOCK", rel_path, ln,
            "std::sync::Mutex/RwLock guard held across .await without drop or inner block scope",
        ))

    if RUST_ASYNC_FN_RE.search(masked_prod):
        for m in RUST_BLOCKING_ASYNC_RE.finditer(masked_prod):
            ctx.summary.findings.append(Finding(
                "P6-PerfHT", "HIGH", "RUST-BLOCKING-ASYNC", rel_path, _line_number(masked_prod, m.start()),
                "Blocking std::thread::sleep or std::fs call inside async Rust module",
            ))


def _scan_frontend_file(
    file_path: Path,
    rel_path: str,
    svc: str,
    content: str,
    is_test: bool,
    ctx: _ScanContext,
) -> None:
    norm = rel_path.replace("\\", "/")
    if is_test:
        return

    if "/app/api/" in norm and norm.endswith("/route.ts"):
        ctx.summary.integration_points.append(IntegrationPoint(
            service=svc, kind="INT-BFF-PROXY", file=rel_path, line=1,
            detail="Next.js BFF API Route Handler (requires E2E / boundary verification)",
        ))

    for m in FE_XSS_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "HIGH", "A05-XSS-HTML", rel_path, _line_number(content, m.start()),
            "Raw HTML injection risk via dangerouslySetInnerHTML",
        ))
    for m in FE_EVAL_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "HIGH", "A05-DYNAMIC-EVAL", rel_path, _line_number(content, m.start()),
            "Dynamic code execution via eval() or new Function()",
        ))

    for ln in _find_fe_effects_without_cleanup(content):
        ctx.summary.findings.append(Finding(
            "P6-PerfHT", "MEDIUM", "FE-EFFECT-NO-CLEANUP", rel_path, ln,
            "useEffect registers listener/interval/timeout/WebSocket/EventSource/subscribe without visible cleanup function",
        ))


def _scan_python_file(
    file_path: Path,
    rel_path: str,
    svc: str,
    content: str,
    is_test: bool,
    ctx: _ScanContext,
) -> None:
    if is_test:
        for m in PY_TIME_SLEEP_RE.finditer(content):
            ctx.summary.findings.append(Finding(
                "P1-TestHonesty", "MEDIUM", "TEST-TIME-SLEEP", rel_path, _line_number(content, m.start()),
                "time.sleep() in unit test causes slow/flaky runs",
            ))
        return

    for m in PY_BARE_EXCEPT_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P2-Arch", "MEDIUM", "PY-BARE-EXCEPT", rel_path, _line_number(content, m.start()),
            "Bare `except:` swallows SystemExit/KeyboardInterrupt and masks root errors",
        ))
    for m in PY_EVAL_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "HIGH", "A05-PY-EVAL", rel_path, _line_number(content, m.start()),
            "Dynamic eval()/exec() execution risk",
        ))
    for m in PY_SHELL_TRUE_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "HIGH", "A05-PY-SHELL-TRUE", rel_path, _line_number(content, m.start()),
            "subprocess call with shell=True risks command injection",
        ))
    for m in PY_SQL_FSTRING_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "CRITICAL", "A05-SQL-CONCAT", rel_path, _line_number(content, m.start()),
            "Potential SQL injection via f-string passed to execute()",
        ))
    if PY_ASYNC_DEF_RE.search(content):
        for m in PY_BLOCKING_ASYNC_RE.finditer(content):
            ctx.summary.findings.append(Finding(
                "P6-PerfHT", "HIGH", "PY-BLOCKING-ASYNC", rel_path, _line_number(content, m.start()),
                "Blocking time.sleep() or synchronous requests call inside async module",
            ))


def _scan_csharp_file(
    file_path: Path,
    rel_path: str,
    svc: str,
    content: str,
    is_test: bool,
    ctx: _ScanContext,
) -> None:
    if is_test:
        for m in CS_HOST_SIDE_EFFECT_RE.finditer(content):
            ctx.summary.findings.append(Finding(
                "P1-TestHonesty", "HIGH", "CS-TEST-HOST-SIDE-EFFECT", rel_path, _line_number(content, m.start()),
                "Test references host UserProfile/Documents/Registry instead of isolated temp directory",
            ))
        return

    for m in CS_ASYNC_VOID_RE.finditer(content):
        method_name = m.group(1)
        if not method_name.startswith("On"):
            ctx.summary.findings.append(Finding(
                "P2-Arch", "HIGH", "CS-ASYNC-VOID", rel_path, _line_number(content, m.start()),
                f"async void method `{method_name}` risks unobserved exceptions (return Task)",
            ))
    for m in CS_SYNC_OVER_ASYNC_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P6-PerfHT", "HIGH", "CS-SYNC-OVER-ASYNC", rel_path, _line_number(content, m.start()),
            "Blocking .Result/.Wait() on async Task risks thread-pool starvation/deadlocks",
        ))
    for m in CS_SQL_INTERP_RE.finditer(content):
        ctx.summary.findings.append(Finding(
            "P4-CISO", "CRITICAL", "A05-SQL-CONCAT", rel_path, _line_number(content, m.start()),
            "Interpolated SQL string ($\"SELECT...\") risks SQL injection",
        ))


STACK_SCANNERS: Dict[str, Callable[[Path, str, str, str, bool, _ScanContext], None]] = {
    "go": _scan_go_file,
    "rust": _scan_rust_file,
    "frontend": _scan_frontend_file,
    "python": _scan_python_file,
    "csharp": _scan_csharp_file,
}


def normalize_route(route: str) -> str:
    cleaned = re.sub(r"^(?:GET|POST|PUT|DELETE|PATCH)\s+", "", route.strip())
    cleaned = re.sub(r"\{[^}]+\}|:[a-zA-Z0-9_]+", "*", cleaned)
    return cleaned.rstrip("/") or "/"


def _mark_cov_seen(fpath: Path, seen_cov_files: Set[str]) -> bool:
    """Return True if coverage file has not been processed yet and record it."""
    key = os.path.normcase(str(fpath.resolve()))
    if key in seen_cov_files:
        return False
    seen_cov_files.add(key)
    return True


def _collect_coverage_in_dir(
    curr_dir: Path,
    filenames: Sequence[str],
    svc: str,
    active_stacks: Set[str],
    summary: AuditSummary,
    seen_cov_files: Optional[Set[str]] = None,
) -> None:
    seen = seen_cov_files if seen_cov_files is not None else set()
    file_set = set(filenames)

    if "go" in active_stacks and "coverage.out" in file_set:
        cov_path = curr_dir / "coverage.out"
        if _mark_cov_seen(cov_path, seen):
            rep = parse_go_coverage(cov_path, svc)
            if rep:
                summary.coverage_reports.append(rep)

    if "lcov.info" in file_set and ({"frontend", "rust"} & active_stacks):
        cov_path = curr_dir / "lcov.info"
        if _mark_cov_seen(cov_path, seen):
            stack = "rust" if "rust" in active_stacks and "frontend" not in active_stacks else "frontend"
            rep = parse_lcov_coverage(cov_path, svc, stack)
            if rep:
                summary.coverage_reports.append(rep)

    if "coverage-summary.json" in file_set and "frontend" in active_stacks:
        cov_path = curr_dir / "coverage-summary.json"
        if _mark_cov_seen(cov_path, seen):
            rep = parse_json_coverage_summary(cov_path, svc, "frontend")
            if rep:
                summary.coverage_reports.append(rep)

    for xml_name in ("coverage.xml", "cobertura.xml", "coverage.cobertura.xml"):
        if xml_name in file_set:
            cov_path = curr_dir / xml_name
            if not _mark_cov_seen(cov_path, seen):
                continue
            stack = (
                "csharp"
                if "csharp" in active_stacks and xml_name.endswith("cobertura.xml")
                else ("python" if "python" in active_stacks else next(iter(active_stacks & {"rust", "csharp"}), "python"))
            )
            rep = parse_xml_coverage(cov_path, svc, stack)
            if rep:
                summary.coverage_reports.append(rep)
                break


def _collect_coverage_tree(
    cov_root: Path,
    svc: str,
    active_stacks: Set[str],
    summary: AuditSummary,
    seen_cov_files: Set[str],
    max_depth: int = 3,
) -> None:
    """Scan a dedicated coverage directory without descending into source/hygiene checks."""
    if not cov_root.is_dir():
        return
    cov_root_resolved = cov_root.resolve()
    for dirpath, dirnames, filenames in os.walk(cov_root_resolved):
        curr_dir = Path(dirpath)
        rel_depth = 0 if curr_dir == cov_root_resolved else len(curr_dir.relative_to(cov_root_resolved).parts)
        if rel_depth >= max_depth:
            dirnames[:] = []
        _collect_coverage_in_dir(curr_dir, filenames, svc, active_stacks, summary, seen_cov_files)


def run_audit(workspace: Path, explicit_stacks: Optional[str] = None) -> AuditSummary:
    workspace = workspace.resolve()
    scan_roots = _resolve_scan_roots(workspace)
    detected = detect_stacks(workspace, scan_roots, explicit_stacks=explicit_stacks)
    active_stacks = set(detected)

    summary = AuditSummary(
        timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        workspace=str(workspace),
        detected_stacks=detected,
    )
    ctx = _ScanContext(summary=summary, active_stacks=active_stacks)
    seen_cov_files: Set[str] = set()
    seen_cache_roots: Set[str] = set()

    for root_label, root_dir in scan_roots:
        cache_cov = root_dir / ".ngpowers" / "cache" / "coverage"
        if cache_cov.is_dir():
            cache_key = os.path.normcase(str(cache_cov.resolve()))
            if cache_key not in seen_cache_roots:
                seen_cache_roots.add(cache_key)
                _collect_coverage_tree(cache_cov, root_label, active_stacks, summary, seen_cov_files, max_depth=3)

    ws_cache_cov = workspace / ".ngpowers" / "cache" / "coverage"
    if ws_cache_cov.is_dir():
        ws_cache_key = os.path.normcase(str(ws_cache_cov.resolve()))
        if ws_cache_key not in seen_cache_roots:
            seen_cache_roots.add(ws_cache_key)
            _collect_coverage_tree(ws_cache_cov, workspace.name, active_stacks, summary, seen_cov_files, max_depth=3)

    for root_label, root_dir in scan_roots:
        for dirpath, dirnames, filenames in os.walk(root_dir):
            curr_dir = Path(dirpath)
            svc_hint = detect_service_name(workspace, root_label, root_dir, curr_dir / "placeholder")

            if "coverage" in dirnames:
                _collect_coverage_tree(curr_dir / "coverage", svc_hint, active_stacks, summary, seen_cov_files, max_depth=3)

            dirnames[:] = [d for d in dirnames if d not in IGNORE_DIRS]

            _collect_coverage_in_dir(curr_dir, filenames, svc_hint, active_stacks, summary, seen_cov_files)
            if "rust" in active_stacks:
                _collect_rust_cfg_test_modules(curr_dir, filenames, ctx.rust_cfg_test_modules)

            for fname in filenames:
                fpath = curr_dir / fname
                try:
                    rel_path = str(fpath.relative_to(workspace)).replace("\\", "/")
                except ValueError:
                    rel_path = f"{root_label}/{str(fpath.relative_to(root_dir)).replace(os.sep, '/')}"

                if fpath.suffix.lower() in GARBAGE_EXTS or fname in ("coverage.out", "coverage_clean.out"):
                    summary.hygiene_issues.append(f"Artifact/binary present in tree: `{rel_path}`")

                low_fname = fname.lower()
                if "sql" in active_stacks and low_fname.endswith(".sql"):
                    norm_rel = rel_path.lower()
                    if "/migrations/" in norm_rel or "/migrate/" in norm_rel:
                        if low_fname.endswith(".up.sql"):
                            key = rel_path[:-7]
                            ctx.up_migrations[key] = (fpath, rel_path)
                        elif low_fname.endswith(".down.sql"):
                            ctx.down_migrations.add(rel_path[:-9])

                if fname.endswith((".spec.ts", ".test.ts", "_e2e_test.go", ".spec.tsx", ".test.tsx")):
                    ctx.e2e_corpus.append(fpath.read_text(encoding="utf-8", errors="ignore"))
                if ("/load/" in f"/{rel_path}/" or fname.endswith(".k6.js")) and fname.endswith((".js", ".ts")):
                    ctx.k6_corpus.append(fpath.read_text(encoding="utf-8", errors="ignore"))

                cat = classify_file(fpath)
                if not cat:
                    continue
                if cat == "rs_prod" and os.path.normcase(str(fpath.resolve())) in ctx.rust_cfg_test_modules:
                    cat = "rs_test"
                file_stack = CATEGORY_TO_STACK.get(cat)
                if file_stack and active_stacks and file_stack not in active_stacks:
                    continue

                try:
                    content = fpath.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                loc = len(content.splitlines())
                summary.total_files_scanned += 1
                summary.total_loc += loc

                warn_lim, god_lim = LOC_THRESHOLDS[cat]
                status = "GOD_FILE" if loc > god_lim else ("WARN" if loc > warn_lim else "OK")
                svc = detect_service_name(workspace, root_label, root_dir, fpath)
                metric = FileMetric(path=rel_path, service=svc, category=cat, lines=loc, status=status)
                ctx.per_service_files.setdefault(svc, []).append(metric)

                if status == "GOD_FILE":
                    summary.god_files.append(metric)
                elif status == "WARN":
                    summary.warn_files.append(metric)

                scanner = STACK_SCANNERS.get(file_stack or "")
                if scanner:
                    scanner(fpath, rel_path, svc, content, _is_test_file(fpath, cat), ctx)

    # Post-pass: SQL migration rollback pairs
    for up_key, (_, up_rel) in sorted(ctx.up_migrations.items()):
        if up_key not in ctx.down_migrations:
            summary.hygiene_issues.append(f"Missing `.down.sql` rollback migration for `{up_rel}`")

    # Post-pass (Go): Duplicate signal traps & wildcard test listeners
    for svc, traps in ctx.svc_signal_traps.items():
        if len(traps) > 1:
            first_file, first_line = traps[0].rsplit(":", 1)
            summary.findings.append(Finding(
                "P2-Shutdown", "HIGH", "ARCH-DUPLICATE-SIGNAL-TRAP", first_file, int(first_line),
                f"Multiple OS signal traps in {svc} ({', '.join(traps)}) risk deadlocked SIGTERM shutdown",
            ))

    for svc in sorted(ctx.svc_has_run_test):
        for rel_file, ln in ctx.svc_wildcard_listeners.get(svc, []):
            summary.findings.append(Finding(
                "P1-TestHonesty", "HIGH", "ARCH-TEST-WILDCARD-LISTEN", rel_file, ln,
                f"Service {svc} binds wildcard ':port' without 127.0.0.1 test guard while unit tests call .Run()",
            ))

    for svc, metrics in ctx.per_service_files.items():
        summary.top_files_by_service[svc] = sorted(metrics, key=lambda m: m.lines, reverse=True)[:5]

    summary.discovered_routes = sorted(ctx.routes_set)
    joined_e2e = "\n".join(ctx.e2e_corpus)
    joined_k6 = "\n".join(ctx.k6_corpus)

    for ip in summary.integration_points:
        svc_short = ip.service.split("/")[-1].replace("-svc", "")
        ip.covered_in_e2e = bool(joined_e2e and svc_short in joined_e2e.lower())

    for svc, count in sorted(ctx.svc_perf_hotspots.items()):
        svc_short = svc.split("/")[-1].replace("-svc", "")
        if count > 0 and joined_k6 and svc_short not in joined_k6.lower():
            summary.hotspot_services_missing_k6.append(f"{svc} ({count} HT-* hotspots)")

    for route in summary.discovered_routes:
        probe = route.split("/*")[0]
        if len(probe) < 4:
            continue
        if joined_e2e and probe not in joined_e2e:
            summary.uncovered_e2e_routes.append(route)
        if joined_k6 and probe not in joined_k6:
            summary.uncovered_k6_routes.append(route)

    return summary


def render_markdown(s: AuditSummary) -> str:
    stacks_str = ", ".join(s.detected_stacks) if s.detected_stacks else "none"
    md = [
        "# NGPowers 7-Pillar Polyglot Audit Report (Read-Only)",
        f"- **Timestamp**: `{s.timestamp}`",
        f"- **Workspace**: `{s.workspace}`",
        f"- **Detected Stacks**: `{stacks_str}`",
        f"- **Total Source Files Scanned**: `{s.total_files_scanned}` (`{s.total_loc:,}` LOC)",
        "",
        "## 1. Unit Test Coverage (`>= 80.0%` Gate)",
    ]
    if not s.coverage_reports:
        md.append("_No coverage profiles (`coverage.out`, `lcov.info`, `coverage.xml`, `coverage-summary.json`) found._")
    else:
        md.append("| Service / Component | Stack | Raw % | Internal % | Clean Prod % | Gate (`>=80%`) |")
        md.append("| :--- | :---: | :---: | :---: | :---: | :---: |")
        for c in s.coverage_reports:
            badge = "PASS" if c.passed_gate else "FAIL (<80%)"
            int_cell = f"`{c.internal_pct}%`" if c.internal_pct is not None else "—"
            md.append(f"| `{c.service}` | `{c.stack}` | `{c.raw_pct}%` | {int_cell} | **`{c.clean_prod_pct}%`** | **{badge}** |")

    if s.parallel_test_stats:
        md.extend([
            "",
            "### Go Unit Test Parallelism (`t.Parallel()`) Stats",
            "| Service | `Test*` Funcs | `t.Parallel()` Calls | Status |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for svc, st in sorted(s.parallel_test_stats.items()):
            status = "PASS" if st.parallel_calls >= st.test_funcs else "WARN (Add t.Parallel)"
            md.append(f"| `{svc}` | `{st.test_funcs}` | `{st.parallel_calls}` | **{status}** |")

    md.extend(["", "## 2. God-Files & Complexity Gate"])
    md.append(f"- **Critical God-Files**: `{len(s.god_files)}` | **Warning Zone Files**: `{len(s.warn_files)}`")
    if s.god_files:
        md.append("\n| Service | File | Category | LOC | Status |")
        md.append("| :--- | :--- | :---: | :---: | :---: |")
        for g in sorted(s.god_files, key=lambda x: x.lines, reverse=True)[:25]:
            md.append(f"| `{g.service}` | `{g.path}` | `{g.category}` | **`{g.lines}`** | **GOD_FILE** |")

    md.extend(["", "## 3. Architecture, Safety, CISO & Performance Findings"])
    if not s.findings:
        md.append("- Zero static Architecture / Safety / CISO / Performance red flags detected.")
    else:
        sev_rank = {"CRITICAL": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}
        sorted_findings = sorted(s.findings, key=lambda x: (sev_rank.get(x.severity, 9), x.pillar, x.file, x.line))
        md.append("| Pillar | Severity | Code | Location | Message |")
        md.append("| :--- | :---: | :--- | :--- | :--- |")
        for f in sorted_findings[:60]:
            md.append(f"| `{f.pillar}` | **{f.severity}** | `{f.code}` | `{f.file}:{f.line}` | {f.message} |")

    if s.integration_points or s.discovered_routes or s.hotspot_services_missing_k6:
        md.extend([
            "",
            "## 4. Complex Integrations (`INT-*`), E2E & Load Testing Traceability",
            f"- **Detected Cross-Service / Polyglot Integration Points (`INT-*`)**: `{len(s.integration_points)}`",
            f"- **Discovered Backend Routes**: `{len(s.discovered_routes)}`",
            f"- **Uncovered by E2E Specs**: `{len(s.uncovered_e2e_routes)}`",
            f"- **Uncovered by Load Scenarios**: `{len(s.uncovered_k6_routes)}`",
            f"- **Services with `HT-*` Hotspots Missing Load Coverage**: `{len(s.hotspot_services_missing_k6)}`",
        ])
        for hs in s.hotspot_services_missing_k6:
            md.append(f"  - Missing Load Hotspot Coverage: `{hs}`")
        for r in s.uncovered_e2e_routes[:20]:
            md.append(f"  - E2E Gap: `{r}`")

    md.extend(["", "## 5. Repository Hygiene Issues"])
    if not s.hygiene_issues:
        md.append("- Clean tree: zero binary/coverage/migration-pair issues detected.")
    else:
        for h in s.hygiene_issues[:25]:
            md.append(f"- {h}")
    return "\n".join(md) + "\n"


def main() -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="NGPowers 7-Pillar Polyglot Codebase Audit Scanner")
    parser.add_argument("path", nargs="?", default=None, help="Optional target workspace directory")
    parser.add_argument(
        "--project-root", "--workspace", "--root", "--dir",
        dest="workspace",
        default=None,
        help="Root workspace directory to scan (default: active project root)",
    )
    parser.add_argument("--stacks", default=None, help="Comma-separated stack filter (go,rust,frontend,python,csharp,sql)")
    parser.add_argument("--output", default=None, help="Optional path to write Markdown report")
    parser.add_argument("--json", action="store_true", help="Print JSON summary")
    args = parser.parse_args()

    target = args.workspace or args.path or get_project_root()
    ws = Path(target).resolve()
    summary = run_audit(ws, explicit_stacks=args.stacks)

    report_md = render_markdown(summary)
    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(report_md, encoding="utf-8")
    if args.json:
        print(json.dumps(asdict(summary), indent=2, ensure_ascii=False))
    else:
        print(report_md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
