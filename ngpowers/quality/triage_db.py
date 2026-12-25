#!/usr/bin/env python3
"""Static SQL migration triage for destructive, blocking, and unindexed DDL."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Pattern, Set, Tuple

VALID_DIALECTS: Tuple[str, ...] = ("auto", "postgres", "mysql", "sqlite", "clickhouse")

SKIP_DIRS: frozenset[str] = frozenset({
    ".git",
    ".ngpowers",
    "__pycache__",
    "node_modules",
    ".venv",
    "venv",
})

DANGEROUS_PATTERNS: List[Tuple[Pattern[str], str, str]] = [
    (
        re.compile(r"\bDROP\s+COLUMN\b", re.IGNORECASE),
        "CRITICAL",
        "Dropping a column breaks zero-downtime deployment. Use the Expand-and-Contract pattern.",
    ),
    (
        re.compile(r"\bDROP\s+TABLE\b", re.IGNORECASE),
        "CRITICAL",
        "Dropping a table breaks queries in running application instances.",
    ),
    (
        re.compile(r"\bTRUNCATE(?:\s+TABLE)?\b", re.IGNORECASE),
        "CRITICAL",
        "TRUNCATE takes an exclusive lock and deletes all rows irreversibly. Require explicit approval and backup.",
    ),
    (
        re.compile(r"\bRENAME\s+COLUMN\b", re.IGNORECASE),
        "HIGH",
        "Renaming a column breaks the live application version. Add a new column and backfill instead.",
    ),
    (
        re.compile(r"\bRENAME\s+TO\b", re.IGNORECASE),
        "HIGH",
        "Renaming a table breaks queries in the live application version.",
    ),
    (
        re.compile(r"\bVACUUM\s+FULL\b", re.IGNORECASE),
        "HIGH",
        "VACUUM FULL takes an ACCESS EXCLUSIVE lock. Use REPACK (CONCURRENTLY) on PostgreSQL 19+ or online repack.",
    ),
    (
        re.compile(r"\bLOCK\s+TABLE\b", re.IGNORECASE),
        "CRITICAL",
        "Explicit LOCK TABLE blocks concurrent traffic. Avoid manual table locks in online migrations.",
    ),
]

_SQL_LEX_RE: Pattern[str] = re.compile(
    r"(?P<block>/\*.*?\*/)"
    r"|(?P<line>--[^\n]*)"
    r"|(?P<dollar>\$\$.*?\$\$|\$(?P<dtag>[A-Za-z_][A-Za-z0-9_]*)\$.*?\$(?P=dtag)\$)"
    r"|(?P<single>'(?:''|[^'])*')",
    re.DOTALL,
)
_CLICKHOUSE_DETECT_RE: Pattern[str] = re.compile(
    r"\bENGINE\s*=\s*(?:Replacing|Aggregating|Summing|Collapsing|VersionedCollapsing|Replicated)?MergeTree\b",
    re.IGNORECASE,
)
_MYSQL_DETECT_RE: Pattern[str] = re.compile(
    r"\bENGINE\s*=\s*InnoDB\b|\bAUTO_INCREMENT\b|\bALGORITHM\s*=\s*(?:INSTANT|INPLACE|COPY)\b",
    re.IGNORECASE,
)
_SQLITE_DETECT_RE: Pattern[str] = re.compile(
    r"\bPRAGMA\s+[A-Za-z_]|\bAUTOINCREMENT\b|\bWITHOUT\s+ROWID\b",
    re.IGNORECASE,
)
_MYSQL_ADD_COL_IF_NOT_EXISTS_RE: Pattern[str] = re.compile(
    r"\bALTER\s+TABLE\b[^;]*\bADD\s+COLUMN\s+IF\s+NOT\s+EXISTS\b[^;]*",
    re.IGNORECASE,
)
_CLICKHOUSE_MUTATION_RE: Pattern[str] = re.compile(
    r"\bALTER\s+TABLE\b[^;]*\b(?:UPDATE|DELETE)\b[^;]*",
    re.IGNORECASE,
)
_CREATE_INDEX_RE: Pattern[str] = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b(?P<rest>[^;]*)",
    re.IGNORECASE,
)
_ADD_NOT_NULL_RE: Pattern[str] = re.compile(
    r"\bALTER\s+TABLE\b[^;]*\bADD\s+(?:COLUMN\s+)?[^;]*\bNOT\s+NULL\b[^;]*",
    re.IGNORECASE,
)
_SET_NOT_NULL_RE: Pattern[str] = re.compile(
    r"\bALTER\s+COLUMN\b[^;]*\bSET\s+NOT\s+NULL\b[^;]*",
    re.IGNORECASE,
)
_ALTER_COLUMN_TYPE_RE: Pattern[str] = re.compile(
    r"\bALTER\s+TABLE\b[^;]*\bALTER\s+(?:COLUMN\s+)?[A-Za-z0-9_.\"]+\s+(?:SET\s+DATA\s+)?TYPE\b[^;]*",
    re.IGNORECASE,
)
_ADD_CONSTRAINT_RE: Pattern[str] = re.compile(
    r"\bALTER\s+TABLE\b[^;]*\bADD\s+CONSTRAINT\b[^;]*\b(?:CHECK|FOREIGN\s+KEY)\b[^;]*",
    re.IGNORECASE,
)
_FK_CONSTRAINT_RE: Pattern[str] = re.compile(
    r"\bFOREIGN\s+KEY\s*\(\s*\"?([A-Za-z_][A-Za-z0-9_]*)\"?\s*\)",
    re.IGNORECASE,
)
_INLINE_REF_RE: Pattern[str] = re.compile(
    r"^\s*\"?([A-Za-z_][A-Za-z0-9_]*)\"?\s+[A-Za-z0-9_(),\s]+?\bREFERENCES\b",
    re.IGNORECASE,
)
_INDEXED_COLS_RE: Pattern[str] = re.compile(
    r"\bCREATE\s+(?:UNIQUE\s+)?INDEX\b[^(]*\(\s*([^)]+)\)",
    re.IGNORECASE,
)
_IDENT_PART_RE: Pattern[str] = re.compile(r"\"?([A-Za-z_][A-Za-z0-9_]*)\"?")
_SQL_KEYWORDS: frozenset[str] = frozenset({
    "constraint",
    "primary",
    "unique",
    "foreign",
    "check",
    "exclude",
    "add",
    "column",
    "alter",
})


def _mask_non_newlines(text: str) -> str:
    return "".join("\n" if ch == "\n" else " " for ch in text)


def _strip_comments_and_literals_preserve_lines(content: str) -> str:
    """Replace SQL comments and string-literal contents while preserving line numbers."""
    def _replace(match: re.Match[str]) -> str:
        raw = match.group(0)
        if match.group("single") is not None:
            return "'" + _mask_non_newlines(raw[1:-1]) + "'"
        return _mask_non_newlines(raw)

    return _SQL_LEX_RE.sub(_replace, content)


_strip_comments_preserve_lines = _strip_comments_and_literals_preserve_lines


def _detect_dialect(cleaned_sql: str) -> str:
    """Infer SQL dialect from DDL tokens; defaults to postgres."""
    if _CLICKHOUSE_DETECT_RE.search(cleaned_sql):
        return "clickhouse"
    if _MYSQL_DETECT_RE.search(cleaned_sql):
        return "mysql"
    if _SQLITE_DETECT_RE.search(cleaned_sql):
        return "sqlite"
    return "postgres"


def _set_cli_error_code(error_code: str) -> None:
    """Best-effort canonical telemetry error code registration."""
    try:
        from ngpowers.core.telemetry_remote import set_last_cli_error_code
        set_last_cli_error_code(error_code)
    except Exception:
        pass


def _line_of_offset(content: str, offset: int) -> int:
    return content.count("\n", 0, offset) + 1


def _is_down_migration(filename: str) -> bool:
    lower = filename.lower()
    return lower.endswith(".down.sql") or lower == "down.sql"


def _extract_leading_indexed_columns(cleaned_sql: str) -> Set[str]:
    indexed: Set[str] = set()
    for match in _INDEXED_COLS_RE.finditer(cleaned_sql):
        col_list = match.group(1)
        first_item = col_list.split(",", 1)[0].strip()
        col_match = _IDENT_PART_RE.match(first_item)
        if col_match:
            indexed.add(col_match.group(1).lower())
    return indexed


def _add_issue(
    issues: List[Dict[str, Any]],
    filepath: str,
    line_num: int,
    severity: str,
    statement: str,
    recommendation: str,
) -> None:
    compact = " ".join(statement.split())
    issues.append({
        "file": filepath,
        "line": line_num,
        "severity": severity,
        "statement": compact[:240],
        "recommendation": recommendation,
    })


def analyze_migration_file(filepath: str, dialect: str = "auto") -> List[Dict[str, Any]]:
    """Analyze a single SQL migration file and return detected issues."""
    issues: List[Dict[str, Any]] = []
    if not os.path.exists(filepath):
        return issues

    with open(filepath, "r", encoding="utf-8", errors="ignore") as handle:
        raw_content = handle.read()

    cleaned_content = _strip_comments_and_literals_preserve_lines(raw_content)
    eff_dialect = _detect_dialect(cleaned_content) if dialect == "auto" else dialect
    lines = cleaned_content.splitlines()

    for line_idx, line in enumerate(lines, start=1):
        clean_line = line.strip()
        if not clean_line:
            continue
        for pattern, severity, recommendation in DANGEROUS_PATTERNS:
            if pattern.search(clean_line):
                _add_issue(issues, filepath, line_idx, severity, clean_line, recommendation)

    if eff_dialect == "postgres":
        for match in _CREATE_INDEX_RE.finditer(cleaned_content):
            stmt = match.group(0)
            if re.search(r"\bCONCURRENTLY\b", stmt, re.IGNORECASE):
                continue
            _add_issue(
                issues,
                filepath,
                _line_of_offset(cleaned_content, match.start()),
                "HIGH",
                stmt,
                "Creating an index without CONCURRENTLY blocks writes on live tables. Use CREATE INDEX CONCURRENTLY.",
            )
    elif eff_dialect == "mysql":
        for match in _MYSQL_ADD_COL_IF_NOT_EXISTS_RE.finditer(cleaned_content):
            _add_issue(
                issues,
                filepath,
                _line_of_offset(cleaned_content, match.start()),
                "HIGH",
                match.group(0),
                "MySQL 8.0/8.4/9.x does not support ADD COLUMN IF NOT EXISTS (syntax error; MariaDB only). Check INFORMATION_SCHEMA or rely on the migration runner.",
            )
    elif eff_dialect == "clickhouse":
        for match in _CLICKHOUSE_MUTATION_RE.finditer(cleaned_content):
            _add_issue(
                issues,
                filepath,
                _line_of_offset(cleaned_content, match.start()),
                "MEDIUM",
                match.group(0),
                "ALTER TABLE UPDATE/DELETE in ClickHouse schedules heavy asynchronous part-rewriting mutations. Prefer lightweight deletes/updates or partition operations.",
            )

    for match in _ADD_NOT_NULL_RE.finditer(cleaned_content):
        stmt = match.group(0)
        if re.search(r"\bDEFAULT\b", stmt, re.IGNORECASE):
            continue
        if re.search(r"\bNOT\s+VALID\b", stmt, re.IGNORECASE):
            continue
        _add_issue(
            issues,
            filepath,
            _line_of_offset(cleaned_content, match.start()),
            "HIGH",
            stmt,
            "Adding a NOT NULL column without DEFAULT can fail on existing rows and older app versions. Add nullable, backfill, then validate.",
        )

    for match in _SET_NOT_NULL_RE.finditer(cleaned_content):
        stmt = match.group(0)
        if re.search(r"\bNOT\s+VALID\b", stmt, re.IGNORECASE):
            continue
        _add_issue(
            issues,
            filepath,
            _line_of_offset(cleaned_content, match.start()),
            "MEDIUM",
            stmt,
            "Setting NOT NULL scans the table under lock. Use NOT NULL ... NOT VALID (PG 18+) or CHECK (...) NOT VALID then VALIDATE CONSTRAINT.",
        )

    for match in _ALTER_COLUMN_TYPE_RE.finditer(cleaned_content):
        stmt = match.group(0)
        _add_issue(
            issues,
            filepath,
            _line_of_offset(cleaned_content, match.start()),
            "HIGH",
            stmt,
            "Changing a column type can rewrite the table under ACCESS EXCLUSIVE lock. Use Expand-and-Contract.",
        )

    for match in _ADD_CONSTRAINT_RE.finditer(cleaned_content):
        stmt = match.group(0)
        if re.search(r"\bNOT\s+VALID\b", stmt, re.IGNORECASE):
            continue
        _add_issue(
            issues,
            filepath,
            _line_of_offset(cleaned_content, match.start()),
            "MEDIUM",
            stmt,
            "Adding a validated CHECK or FOREIGN KEY constraint scans the table under lock. Add as NOT VALID, then run VALIDATE CONSTRAINT.",
        )

    indexed_cols = _extract_leading_indexed_columns(cleaned_content)
    reported_fks: Set[str] = set()

    for match in _FK_CONSTRAINT_RE.finditer(cleaned_content):
        col = match.group(1).lower()
        if col not in indexed_cols and col not in reported_fks:
            reported_fks.add(col)
            _add_issue(
                issues,
                filepath,
                _line_of_offset(cleaned_content, match.start()),
                "MEDIUM",
                match.group(0),
                f"Foreign key column '{col}' has no matching index in this migration. Verify an index exists to prevent full child scans.",
            )

    for line_idx, line in enumerate(lines, start=1):
        inline_match = _INLINE_REF_RE.match(line)
        if not inline_match:
            continue
        col = inline_match.group(1).lower()
        if col in _SQL_KEYWORDS or col in indexed_cols or col in reported_fks:
            continue
        reported_fks.add(col)
        _add_issue(
            issues,
            filepath,
            line_idx,
            "MEDIUM",
            line.strip(),
            f"Foreign key column '{col}' has no matching index in this migration. Verify an index exists to prevent full child scans.",
        )

    return issues


def _discover_migration_files(target_dir: str) -> List[str]:
    migration_files: List[str] = []
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for file in sorted(files):
            if not file.endswith(".sql") or _is_down_migration(file):
                continue
            if (
                "migration" in root.lower()
                or "migrations" in root.lower()
                or file.startswith("V")
                or file.endswith(".up.sql")
            ):
                migration_files.append(os.path.join(root, file))
    return migration_files


def _discover_non_sql_migrations(target_dir: str) -> List[str]:
    """Detect common ORM migration files that static SQL triage does not parse."""
    non_sql_files: List[str] = []
    for root, dirs, files in os.walk(target_dir):
        dirs[:] = sorted(
            d for d in dirs if d not in SKIP_DIRS and d.lower() not in ("tests", "test")
        )
        norm_root = root.replace("\\", "/").lower()
        root_parts = [p for p in norm_root.split("/") if p]
        in_alembic_versions = (
            len(root_parts) >= 2 and root_parts[-2] == "alembic" and root_parts[-1] == "versions"
        )
        in_migrations_dir = bool(root_parts) and root_parts[-1] == "migrations"
        in_rails_migrate_dir = (
            len(root_parts) >= 2 and root_parts[-2] == "db" and root_parts[-1] == "migrate"
        )
        in_drizzle_dir = bool(root_parts) and root_parts[-1] == "drizzle"
        in_migrate_dir = bool(root_parts) and root_parts[-1] == "migrate" and not in_rails_migrate_dir
        if not (
            in_alembic_versions
            or in_migrations_dir
            or in_rails_migrate_dir
            or in_drizzle_dir
            or in_migrate_dir
        ):
            continue
        for file in sorted(files):
            lower = file.lower()
            if in_alembic_versions and lower.endswith(".py") and lower not in ("__init__.py", "env.py"):
                non_sql_files.append(os.path.join(root, file))
            elif in_migrations_dir:
                if lower.endswith(".py") and lower != "__init__.py":
                    non_sql_files.append(os.path.join(root, file))
                elif (
                    lower.endswith(".cs")
                    and not lower.endswith("designer.cs")
                    and not lower.endswith("modelsnapshot.cs")
                ):
                    non_sql_files.append(os.path.join(root, file))
                elif lower.endswith((".ts", ".js")) and lower not in ("index.ts", "index.js"):
                    non_sql_files.append(os.path.join(root, file))
            elif in_rails_migrate_dir and lower.endswith(".rb"):
                non_sql_files.append(os.path.join(root, file))
            elif in_drizzle_dir and lower.endswith((".ts", ".js")) and lower not in ("index.ts", "index.js"):
                non_sql_files.append(os.path.join(root, file))
            elif in_migrate_dir and lower.endswith((".py", ".ts", ".js")) and lower not in (
                "__init__.py",
                "env.py",
                "index.ts",
                "index.js",
            ):
                non_sql_files.append(os.path.join(root, file))
    return non_sql_files


def _attach_non_sql_warnings(payload: Dict[str, Any], non_sql_migrations: List[str]) -> Dict[str, Any]:
    if non_sql_migrations:
        payload["non_sql_migrations"] = non_sql_migrations
        payload["warnings"] = [
            f"Detected {len(non_sql_migrations)} non-SQL ORM migration file(s); static SQL triage does not parse them. Inspect generated SQL or review manually."
        ]
    return payload


def triage_db(target_dir: str = ".", fail_on_empty: bool = False, dialect: str = "auto") -> None:
    """Scan SQL migration files under target_dir and emit JSON triage results."""
    migration_files = _discover_migration_files(target_dir)
    non_sql_migrations = _discover_non_sql_migrations(target_dir)

    if not migration_files:
        if fail_on_empty:
            payload: Dict[str, Any] = {
                "status": "no_migrations_found",
                "dialect": dialect,
                "total_files_checked": 0,
                "message": "No SQL migration files found under target directory.",
            }
            _attach_non_sql_warnings(payload, non_sql_migrations)
            print(json.dumps(payload, indent=2, ensure_ascii=False))
            _set_cli_error_code("db_migrations_empty")
            sys.exit(2)
        payload = {
            "status": "success",
            "dialect": dialect,
            "total_files_checked": 0,
            "message": "No SQL migration files found or all checked.",
        }
        _attach_non_sql_warnings(payload, non_sql_migrations)
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    all_issues: List[Dict[str, Any]] = []
    for mig_file in migration_files:
        all_issues.extend(analyze_migration_file(mig_file, dialect=dialect))

    if not all_issues:
        payload = {
            "status": "success",
            "dialect": dialect,
            "total_files_checked": len(migration_files),
            "message": f"Checked {len(migration_files)} migration file(s). No dangerous DDL operations detected.",
        }
        _attach_non_sql_warnings(payload, non_sql_migrations)
        print(json.dumps(payload, ensure_ascii=False))
        sys.exit(0)

    payload = {
        "status": "unsafe_migrations",
        "dialect": dialect,
        "total_files_checked": len(migration_files),
        "total_issues": len(all_issues),
        "issues": all_issues,
    }
    _attach_non_sql_warnings(payload, non_sql_migrations)
    print(json.dumps(payload, indent=2, ensure_ascii=False))
    _set_cli_error_code("db_migration_unsafe")
    sys.exit(1)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ngpowers triage-db",
        description="Static SQL migration triage for destructive, blocking, and unindexed DDL.",
    )
    parser.add_argument(
        "target_dir",
        nargs="?",
        default=".",
        help="Target directory to scan for SQL migration files (default: .).",
    )
    parser.add_argument(
        "--dir",
        dest="target_dir_opt",
        default=None,
        help="Optional target directory flag (alias for positional target_dir).",
    )
    parser.add_argument(
        "--dialect",
        choices=VALID_DIALECTS,
        default="auto",
        help="SQL dialect for engine-specific checks (default: auto).",
    )
    parser.add_argument(
        "--fail-on-empty",
        action="store_true",
        help="Exit with code 2 (status: no_migrations_found) when no SQL migration files are found.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Output JSON (always enabled).",
    )
    return parser


def main(argv: Optional[List[str]] = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    target_dir = args.target_dir_opt if args.target_dir_opt is not None else args.target_dir
    triage_db(target_dir, fail_on_empty=args.fail_on_empty, dialect=args.dialect)


if __name__ == "__main__":
    main()
