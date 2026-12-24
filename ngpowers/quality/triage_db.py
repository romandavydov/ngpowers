#!/usr/bin/env python3
"""Static SQL migration triage for destructive, blocking, and unindexed DDL."""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, Dict, List, Pattern, Set, Tuple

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
]

_BLOCK_COMMENT_RE: Pattern[str] = re.compile(r"/\*.*?\*/", re.DOTALL)
_LINE_COMMENT_RE: Pattern[str] = re.compile(r"--[^\n]*")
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


def _strip_comments_preserve_lines(content: str) -> str:
    """Replace SQL comments with spaces/newlines so line numbers remain exact."""
    def _mask_block(match: re.Match[str]) -> str:
        return "".join("\n" if ch == "\n" else " " for ch in match.group(0))

    without_blocks = _BLOCK_COMMENT_RE.sub(_mask_block, content)
    return _LINE_COMMENT_RE.sub("", without_blocks)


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


def analyze_migration_file(filepath: str) -> List[Dict[str, Any]]:
    """Analyze a single SQL migration file and return detected issues."""
    issues: List[Dict[str, Any]] = []
    if not os.path.exists(filepath):
        return issues

    with open(filepath, "r", encoding="utf-8", errors="ignore") as handle:
        raw_content = handle.read()

    cleaned_content = _strip_comments_preserve_lines(raw_content)
    lines = cleaned_content.splitlines()

    for line_idx, line in enumerate(lines, start=1):
        clean_line = line.strip()
        if not clean_line:
            continue
        for pattern, severity, recommendation in DANGEROUS_PATTERNS:
            if pattern.search(clean_line):
                _add_issue(issues, filepath, line_idx, severity, clean_line, recommendation)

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


def triage_db(target_dir: str = ".") -> None:
    """Scan SQL migration files under target_dir and emit JSON triage results."""
    migration_files = _discover_migration_files(target_dir)

    if not migration_files:
        print(json.dumps({"status": "success", "message": "No SQL migration files found or all checked."}))
        sys.exit(0)

    all_issues: List[Dict[str, Any]] = []
    for mig_file in migration_files:
        all_issues.extend(analyze_migration_file(mig_file))

    if not all_issues:
        print(json.dumps({"status": "success", "message": f"Checked {len(migration_files)} migration file(s). No dangerous DDL operations detected."}))
        sys.exit(0)

    print(json.dumps({
        "status": "unsafe_migrations",
        "total_files_checked": len(migration_files),
        "total_issues": len(all_issues),
        "issues": all_issues,
    }, indent=2, ensure_ascii=False))
    sys.exit(1)


if __name__ == "__main__":
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        print("Usage: ngpowers triage-db [target_dir]")
        sys.exit(0)
    target = sys.argv[1] if len(sys.argv) > 1 else "."
    triage_db(target)
