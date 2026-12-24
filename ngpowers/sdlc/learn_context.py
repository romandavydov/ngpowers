#!/usr/bin/env python3
"""
learn_context.py - Extracts compact retrospective learning signals from state.db,
episodic memory, and workspace rule/memory budgets for the /ngpowers-learn skill.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
import re
import sys
import time
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from ngpowers.core.config import get_project_root, validate_safe_identifier
from ngpowers.core.state_db import StateDB, resolve_db_path

RULE_BUDGET_LINE_THRESHOLD = 160
DEFAULT_STALE_DAYS = 30
VALID_MEMORY_SCOPES = ("repo", "skill", "global")
_MEMORY_META_RE = re.compile(
    r"<!--\s*ngp-memory:\s*scope=(?P<scope>repo|skill|global)\s+last_verified=(?P<date>\d{4}-\d{2}-\d{2})\s*-->",
    re.IGNORECASE,
)
_LAST_VERIFIED_RE = re.compile(
    r"(?:last_verified|Last Verified|Last Updated|Updated)\*{0,2}:\*{0,2}\s*`?(?P<date>\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_SCOPE_LINE_RE = re.compile(r"(?:scope|Scope)\*{0,2}:\*{0,2}\s*`?(?P<scope>repo|skill|global)`?", re.IGNORECASE)
RULE_BUDGET_CANDIDATES = (
    "AGENTS.md",
    "GEMINI.md",
    "CLAUDE.md",
    "rules/ngpowers.mdc",
    ".cursor/rules/ngpowers.mdc",
    ".ngpowers/memory_bank/systemPatterns.md",
    ".ngpowers/memory_bank/decisions.md",
    ".ngpowers/memory_bank/lessons.md",
)

_PLACEHOLDER_HYPOTHESES = {
    "awaiting implementation discovery.",
    "awaiting implementation discovery",
}

_NON_LEARNING_VULN_STATUSES = frozenset({
    "false_positive",
    "fp",
    "dismissed",
    "ignored",
    "noise",
})


def _safe_json_list(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
        if isinstance(parsed, list):
            return [str(item) for item in parsed if str(item).strip()]
    except (TypeError, ValueError):
        pass
    return []


def _scan_instruction_budgets(project_root: str) -> List[Dict[str, Any]]:
    budgets: List[Dict[str, Any]] = []
    seen_paths: set[str] = set()
    for rel_path in RULE_BUDGET_CANDIDATES:
        full_path = os.path.join(project_root, rel_path)
        if not os.path.isfile(full_path):
            continue
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                line_count = sum(1 for _ in f)
        except OSError:
            continue
        seen_paths.add(rel_path)
        budgets.append({
            "path": rel_path,
            "lines": line_count,
            "near_budget": line_count >= RULE_BUDGET_LINE_THRESHOLD,
        })

    agents_rules_dir = os.path.join(project_root, ".agents", "rules")
    if os.path.isdir(agents_rules_dir) and not os.path.islink(agents_rules_dir):
        for fname in sorted(os.listdir(agents_rules_dir)):
            if not fname.endswith(".md"):
                continue
            full_path = os.path.join(agents_rules_dir, fname)
            if os.path.islink(full_path) or not os.path.isfile(full_path):
                continue
            rel_path = f".agents/rules/{fname}"
            if rel_path in seen_paths:
                continue
            try:
                with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                    line_count = sum(1 for _ in f)
            except OSError:
                continue
            seen_paths.add(rel_path)
            budgets.append({
                "path": rel_path,
                "lines": line_count,
                "near_budget": line_count >= RULE_BUDGET_LINE_THRESHOLD,
            })

    return budgets


def _record_local_span(
    project_root: str,
    name: str,
    duration_ms: int,
    attributes: Dict[str, Any],
    status: str = "OK",
) -> None:
    """Emit a zero-PII local AgentTelemetry span only when .ngpowers already exists."""
    if not project_root or not os.path.isdir(os.path.join(project_root, ".ngpowers")):
        return
    try:
        from ngpowers.core.telemetry import AgentTelemetry
        AgentTelemetry(project_root).record_span(
            name=name,
            duration_ms=max(0, int(duration_ms)),
            status=status,
            attributes=attributes,
            emit_remote=False,
        )
    except Exception:
        pass


def _estimate_source_bytes(project_root: str, result: Dict[str, Any]) -> int:
    """Estimate raw byte volume of scanned instruction files, memory bank, and queried rows."""
    total_bytes = 0
    for rel_path in RULE_BUDGET_CANDIDATES:
        full_path = os.path.join(project_root, rel_path)
        if os.path.isfile(full_path):
            try:
                total_bytes += os.path.getsize(full_path)
            except OSError:
                pass
    mb_dir = os.path.join(project_root, ".ngpowers", "memory_bank")
    if os.path.isdir(mb_dir):
        for fname in os.listdir(mb_dir):
            if not fname.endswith(".md"):
                continue
            fpath = os.path.join(mb_dir, fname)
            rel_norm = os.path.relpath(fpath, project_root).replace("\\", "/")
            if rel_norm in RULE_BUDGET_CANDIDATES:
                continue
            if os.path.isfile(fpath):
                try:
                    total_bytes += os.path.getsize(fpath)
                except OSError:
                    pass
    for key in ("phase_attempts", "defects", "vulnerabilities", "policy_violations", "episodic_memory"):
        val = result.get(key)
        if val:
            total_bytes += len(json.dumps(val, ensure_ascii=False).encode("utf-8"))
    return total_bytes


def _emit_collect_span(resolved_root: str, t0: float, result: Dict[str, Any]) -> None:
    compact_tokens = len(json.dumps(result, ensure_ascii=False)) // 4
    raw_tokens_est = max(_estimate_source_bytes(resolved_root, result) // 4, compact_tokens)
    tokens_saved = max(0, raw_tokens_est - compact_tokens)
    _record_local_span(
        resolved_root,
        "learn_context.collect",
        round((time.perf_counter() - t0) * 1000),
        {
            "status": str(result.get("status") or "ok"),
            "signals_count": len(result.get("signals") or []),
            "stale_memory_count": len(result.get("stale_memory_entries") or []),
            "recommend_learn": bool(result.get("recommend_learn")),
            "raw_tokens_estimated": raw_tokens_est,
            "tokens_saved": tokens_saved,
        },
    )


def record_lesson(
    title: str,
    content: str,
    scope: str = "repo",
    last_verified: Optional[str] = None,
    project_root: Optional[str] = None,
    filename: str = "lessons.md",
) -> Dict[str, Any]:
    """Persists a layered memory lesson with scope (repo|skill|global) and last_verified ISO date."""
    t0 = time.perf_counter()
    norm_scope = str(scope or "repo").strip().lower()
    if norm_scope not in VALID_MEMORY_SCOPES:
        raise ValueError(f"Invalid memory scope '{scope}'. Expected one of {VALID_MEMORY_SCOPES}")

    verified_str = (last_verified or datetime.now(timezone.utc).strftime("%Y-%m-%d")).strip()
    datetime.strptime(verified_str[:10], "%Y-%m-%d")
    verified_iso = verified_str[:10]

    resolved_root = os.path.abspath(project_root) if project_root else get_project_root()
    mb_dir = os.path.join(resolved_root, ".ngpowers", "memory_bank")
    os.makedirs(mb_dir, exist_ok=True)
    safe_name = os.path.basename(filename) or "lessons.md"
    target_path = os.path.join(mb_dir, safe_name)

    block = (
        f"\n## {title.strip()}\n"
        f"<!-- ngp-memory: scope={norm_scope} last_verified={verified_iso} -->\n"
        f"- **Scope:** `{norm_scope}` | **Last Verified:** `{verified_iso}`\n\n"
        f"{content.strip()}\n"
    )
    if not os.path.isfile(target_path):
        with open(target_path, "w", encoding="utf-8", newline="\n") as f:
            f.write("# Memory Bank: Layered Lessons\n" + block)
    else:
        with open(target_path, "a", encoding="utf-8", newline="\n") as f:
            f.write(block)

    _record_local_span(
        resolved_root,
        "learn_context.record_lesson",
        round((time.perf_counter() - t0) * 1000),
        {"scope": norm_scope, "status": "recorded"},
    )

    return {
        "status": "recorded",
        "path": os.path.relpath(target_path, resolved_root).replace("\\", "/"),
        "title": title.strip(),
        "scope": norm_scope,
        "last_verified": verified_iso,
    }


def scan_memory_entries(
    project_root: Optional[str] = None,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> List[Dict[str, Any]]:
    """Scans .ngpowers/memory_bank/*.md entries for scope and last_verified TTL decay."""
    resolved_root = os.path.abspath(project_root) if project_root else get_project_root()
    mb_dir = os.path.join(resolved_root, ".ngpowers", "memory_bank")
    if not os.path.isdir(mb_dir):
        return []

    today = datetime.now(timezone.utc).date()
    entries: List[Dict[str, Any]] = []
    for fname in sorted(os.listdir(mb_dir)):
        if not fname.endswith(".md"):
            continue
        full_path = os.path.join(mb_dir, fname)
        if not os.path.isfile(full_path):
            continue
        rel_path = os.path.relpath(full_path, resolved_root).replace("\\", "/")
        try:
            with open(full_path, "r", encoding="utf-8", errors="replace") as f:
                text = f.read()
        except OSError:
            continue

        # Parse section-level entries when ## headings exist; fallback to file-level metadata
        sections = re.split(r"(?m)^##\s+", text)
        found_section_meta = False
        if len(sections) > 1:
            for sec in sections[1:]:
                sec_lines = sec.splitlines()
                sec_title = sec_lines[0].strip() if sec_lines else fname
                m_meta = _MEMORY_META_RE.search(sec)
                m_date = _LAST_VERIFIED_RE.search(sec)
                m_scope = _SCOPE_LINE_RE.search(sec)
                date_str = (
                    m_meta.group("date") if m_meta else (m_date.group("date") if m_date else None)
                )
                scope_val = (
                    m_meta.group("scope").lower()
                    if m_meta
                    else (m_scope.group("scope").lower() if m_scope else "repo")
                )
                if date_str:
                    found_section_meta = True
                    try:
                        vdate = datetime.strptime(date_str, "%Y-%m-%d").date()
                        age = max(0, (today - vdate).days)
                        entries.append({
                            "file": rel_path,
                            "title": sec_title,
                            "scope": scope_val,
                            "last_verified": date_str,
                            "age_days": age,
                            "stale": age > int(stale_days),
                        })
                    except ValueError:
                        pass

        if not found_section_meta:
            m_date = _LAST_VERIFIED_RE.search(text)
            m_scope = _SCOPE_LINE_RE.search(text)
            scope_val = m_scope.group("scope").lower() if m_scope else "repo"
            if m_date:
                date_str = m_date.group("date")
                vdate = datetime.strptime(date_str, "%Y-%m-%d").date()
            else:
                mtime = os.path.getmtime(full_path)
                vdate = datetime.fromtimestamp(mtime, tz=timezone.utc).date()
                date_str = vdate.strftime("%Y-%m-%d")
            age = max(0, (today - vdate).days)
            entries.append({
                "file": rel_path,
                "title": fname,
                "scope": scope_val,
                "last_verified": date_str,
                "age_days": age,
                "stale": age > int(stale_days),
            })

    return entries


def _resolve_target_task(db: StateDB, task_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if task_id:
        safe_id = validate_safe_identifier(task_id, "task_id")
        row = db.run_query(
            """
            SELECT task_id, branch_name, current_phase, status, track, updated_at
            FROM tasks WHERE task_id = ?;
            """,
            (safe_id,),
            fetch_all=False,
        )
    else:
        row = db.run_query(
            """
            SELECT task_id, branch_name, current_phase, status, track, updated_at
            FROM tasks
            ORDER BY updated_at DESC, created_at DESC
            LIMIT 1;
            """,
            fetch_all=False,
        )
    if not row:
        return None
    return {
        "task_id": row[0],
        "branch_name": row[1] or "",
        "current_phase": row[2],
        "status": row[3] or "active",
        "track": row[4] or "full",
        "updated_at": row[5] or "",
    }


def collect_learn_context(
    task_id: Optional[str] = None,
    project_root: Optional[str] = None,
    db_path: Optional[str] = None,
    limit: int = 10,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> Dict[str, Any]:
    """Collect compact learning signals from state.db, instruction budgets, and layered memory TTL."""
    t0 = time.perf_counter()
    resolved_root = os.path.abspath(project_root) if project_root else get_project_root()
    resolved_db = resolve_db_path(db_arg=db_path, project_root=resolved_root)
    max_items = max(1, min(int(limit), 50))

    budgets = _scan_instruction_budgets(resolved_root)
    memory_entries = scan_memory_entries(resolved_root, stale_days=stale_days)
    stale_memory = [e for e in memory_entries if e.get("stale")]

    if not os.path.isfile(resolved_db):
        res_no_db: Dict[str, Any] = {
            "status": "no_db",
            "project_root": resolved_root,
            "db_path": resolved_db,
            "task": None,
            "phase_attempts": [],
            "defects": [],
            "vulnerabilities": [],
            "policy_violations": [],
            "episodic_memory": None,
            "instruction_budgets": budgets,
            "memory_entries": memory_entries,
            "stale_memory_entries": stale_memory,
            "signals": [],
            "recommend_learn": False,
        }
        _emit_collect_span(resolved_root, t0, res_no_db)
        return res_no_db

    db = StateDB(resolved_db)
    task = _resolve_target_task(db, task_id)
    if not task:
        res_no_task: Dict[str, Any] = {
            "status": "no_task",
            "project_root": resolved_root,
            "db_path": resolved_db,
            "task": None,
            "phase_attempts": [],
            "defects": [],
            "vulnerabilities": [],
            "policy_violations": [],
            "episodic_memory": None,
            "instruction_budgets": budgets,
            "memory_entries": memory_entries,
            "stale_memory_entries": stale_memory,
            "signals": [],
            "recommend_learn": False,
        }
        _emit_collect_span(resolved_root, t0, res_no_task)
        return res_no_task

    tid = task["task_id"]

    attempt_rows = db.run_query(
        """
        SELECT phase, attempt_count, last_error, updated_at
        FROM phase_attempts
        WHERE task_id = ?
        ORDER BY phase ASC;
        """,
        (tid,),
    ) or []
    phase_attempts = [
        {
            "phase": r[0],
            "attempt_count": r[1],
            "last_error": r[2] or "",
            "updated_at": r[3] or "",
        }
        for r in attempt_rows
    ]

    defect_rows = db.run_query(
        """
        SELECT file_path, line_number, description, status, created_at, resolved_at
        FROM defects
        WHERE task_id = ?
        ORDER BY id DESC
        LIMIT ?;
        """,
        (tid, max_items),
    ) or []
    defects = [
        {
            "file_path": r[0] or "",
            "line_number": r[1],
            "description": r[2] or "",
            "status": r[3] or "open",
            "created_at": r[4] or "",
            "resolved_at": r[5] or "",
        }
        for r in defect_rows
    ]

    vuln_rows = db.run_query(
        """
        SELECT severity, file_path, line_number, description, status
        FROM vulnerabilities
        WHERE task_id = ?
          AND LOWER(COALESCE(status, 'open')) NOT IN ('false_positive', 'fp', 'dismissed', 'ignored', 'noise')
        ORDER BY id DESC
        LIMIT ?;
        """,
        (tid, max_items),
    ) or []
    vulnerabilities = [
        {
            "severity": r[0] or "medium",
            "file_path": r[1] or "",
            "line_number": r[2],
            "description": r[3] or "",
            "status": r[4] or "open",
        }
        for r in vuln_rows
    ]
    fp_row = db.run_query(
        """
        SELECT COUNT(*)
        FROM vulnerabilities
        WHERE task_id = ?
          AND LOWER(COALESCE(status, 'open')) IN ('false_positive', 'fp', 'dismissed', 'ignored', 'noise');
        """,
        (tid,),
        fetch_all=False,
    )
    false_positive_vulns_count = int(fp_row[0]) if fp_row and fp_row[0] else 0

    pv_rows = db.run_query(
        """
        SELECT policy_id, stage, severity, resolution_fork, details
        FROM policy_violations
        WHERE task_id = ?
        ORDER BY id DESC
        LIMIT ?;
        """,
        (tid, max_items),
    ) or []
    policy_violations = [
        {
            "policy_id": r[0] or "",
            "stage": r[1] or "",
            "severity": r[2] or "medium",
            "resolution_fork": r[3] or "open",
            "details": r[4] or "",
        }
        for r in pv_rows
    ]

    em_row = db.run_query(
        """
        SELECT objective, facts, hypotheses, next_action, updated_at
        FROM episodic_memory
        WHERE task_id = ?;
        """,
        (tid,),
        fetch_all=False,
    )
    episodic_memory = None
    meaningful_hypotheses: List[str] = []
    if em_row:
        hypotheses = _safe_json_list(em_row[2])
        meaningful_hypotheses = [
            h for h in hypotheses if h.strip().lower() not in _PLACEHOLDER_HYPOTHESES
        ]
        episodic_memory = {
            "objective": em_row[0] or "",
            "facts": _safe_json_list(em_row[1])[:max_items],
            "hypotheses": meaningful_hypotheses[:max_items],
            "next_action": em_row[3] or "",
            "updated_at": em_row[4] or "",
        }

    signals: List[Dict[str, Any]] = []
    repeated = [a for a in phase_attempts if (a["attempt_count"] or 0) >= 2]
    if repeated:
        signals.append({
            "kind": "repeated_phase_attempts",
            "count": sum(a["attempt_count"] for a in repeated),
            "detail": ", ".join(
                f"phase {a['phase']} ({a['attempt_count']}x)" for a in repeated
            ),
        })
    if defects:
        signals.append({
            "kind": "defects_recorded",
            "count": len(defects),
            "detail": defects[0]["description"][:140],
        })
    actionable_vulns = [
        v for v in vulnerabilities
        if str(v.get("status") or "open").strip().lower() not in _NON_LEARNING_VULN_STATUSES
    ]
    if actionable_vulns:
        signals.append({
            "kind": "vulnerabilities_recorded",
            "count": len(actionable_vulns),
            "detail": f"{actionable_vulns[0]['severity']}: {actionable_vulns[0]['description'][:120]}",
        })
    if policy_violations:
        signals.append({
            "kind": "policy_violations_recorded",
            "count": len(policy_violations),
            "detail": f"{policy_violations[0]['policy_id']} ({policy_violations[0]['resolution_fork']})",
        })
    if len(meaningful_hypotheses) >= 2:
        signals.append({
            "kind": "multiple_hypotheses_explored",
            "count": len(meaningful_hypotheses),
            "detail": f"{len(meaningful_hypotheses)} working/discarded hypotheses in scratchpad",
        })

    result: Dict[str, Any] = {
        "status": "ok",
        "project_root": resolved_root,
        "db_path": resolved_db,
        "task": task,
        "phase_attempts": phase_attempts,
        "defects": defects,
        "vulnerabilities": vulnerabilities,
        "false_positive_vulnerabilities_count": false_positive_vulns_count,
        "policy_violations": policy_violations,
        "episodic_memory": episodic_memory,
        "instruction_budgets": budgets,
        "memory_entries": memory_entries,
        "stale_memory_entries": stale_memory,
        "signals": signals,
        "recommend_learn": len(signals) > 0,
    }
    _emit_collect_span(resolved_root, t0, result)
    return result


def format_markdown(data: Dict[str, Any]) -> str:
    lines: List[str] = ["# NGPowers Learn Context"]
    task = data.get("task")
    if not task:
        lines.append(f"- Status: `{data.get('status')}` (no task telemetry found in state.db; rely on chat history).")
    else:
        lines.append(
            f"- Task: `{task['task_id']}` | Phase: `{task['current_phase']}` | "
            f"Status: `{task['status']}` | Recommend `/ngpowers-learn`: `{data['recommend_learn']}`"
        )

    if data.get("signals"):
        lines.append("\n## Detected Learning Signals")
        for sig in data["signals"]:
            lines.append(f"- **{sig['kind']}** ({sig['count']}): {sig['detail']}")

    if data.get("phase_attempts"):
        lines.append("\n## Phase Attempts")
        for att in data["phase_attempts"]:
            err = f" — `{att['last_error'][:160]}`" if att["last_error"] else ""
            lines.append(f"- Phase {att['phase']}: {att['attempt_count']} attempt(s){err}")

    if data.get("defects"):
        lines.append("\n## Recorded Defects")
        for d in data["defects"]:
            loc = f"{d['file_path']}:{d['line_number']}" if d["line_number"] else d["file_path"]
            lines.append(f"- [{d['status']}] `{loc}`: {d['description']}")

    if data.get("vulnerabilities"):
        lines.append("\n## Recorded Vulnerabilities")
        for v in data["vulnerabilities"]:
            lines.append(f"- [{v['severity']}/{v['status']}] `{v['file_path']}`: {v['description']}")

    if data.get("policy_violations"):
        lines.append("\n## Policy Violations")
        for p in data["policy_violations"]:
            lines.append(f"- [{p['policy_id']}/{p['resolution_fork']}] {p['stage']}: {p['details']}")

    em = data.get("episodic_memory")
    if em and (em.get("hypotheses") or em.get("facts")):
        lines.append("\n## Episodic Scratchpad")
        if em.get("hypotheses"):
            lines.append("- Hypotheses / Discarded paths:")
            for h in em["hypotheses"]:
                lines.append(f"  - {h}")

    if data.get("instruction_budgets"):
        lines.append("\n## Instruction & Memory File Budgets")
        for b in data["instruction_budgets"]:
            warn = " ⚠️ NEAR BUDGET" if b["near_budget"] else ""
            lines.append(f"- `{b['path']}`: {b['lines']} lines{warn}")

    if data.get("stale_memory_entries"):
        lines.append("\n## Stale Memory Entries")
        for entry in data["stale_memory_entries"]:
            lines.append(
                f"- `{entry['file']}` — **{entry['title']}** "
                f"(scope=`{entry['scope']}`, last_verified=`{entry['last_verified']}`, age={entry['age_days']}d)"
            )

    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Extract retrospective learning signals from state.db and workspace budgets."
    )
    parser.add_argument("--task", dest="task_id", default=None, help="Task ID (defaults to latest task in state.db)")
    parser.add_argument("--dir", dest="project_root", default=None, help="Target project root directory")
    parser.add_argument("--db", dest="db_path", default=None, help="Explicit path to state.db")
    parser.add_argument("--limit", type=int, default=10, help="Max items per category (default: 10)")
    parser.add_argument("--stale-days", type=int, default=DEFAULT_STALE_DAYS, help="TTL days before memory entries are flagged stale")
    parser.add_argument("--record-title", default=None, help="Record a new layered memory lesson with this title")
    parser.add_argument("--record-body", default="", help="Lesson body text when using --record-title")
    parser.add_argument("--scope", choices=list(VALID_MEMORY_SCOPES), default="repo", help="Memory scope (repo|skill|global)")
    parser.add_argument("--last-verified", default=None, help="ISO date YYYY-MM-DD (defaults to today UTC)")
    parser.add_argument("--json", action="store_true", help="Output structured JSON")
    args = parser.parse_args()

    t0 = time.perf_counter()
    try:
        if args.record_title:
            rec = record_lesson(
                title=args.record_title,
                content=args.record_body,
                scope=args.scope,
                last_verified=args.last_verified,
                project_root=args.project_root,
            )
            print(json.dumps(rec, indent=2, ensure_ascii=False))
            return 0

        result = collect_learn_context(
            task_id=args.task_id,
            project_root=args.project_root,
            db_path=args.db_path,
            limit=args.limit,
            stale_days=args.stale_days,
        )
    except ValueError as exc:
        duration_ms = round((time.perf_counter() - t0) * 1000)
        resolved_root = os.path.abspath(args.project_root) if args.project_root else get_project_root()
        _record_local_span(
            resolved_root,
            "learn_context.error",
            duration_ms,
            {
                "telemetry.error_category": "validation_error",
                "telemetry.error_code": "validation_failed",
            },
            status="ERROR",
        )
        try:
            from ngpowers.core.telemetry_remote import enqueue_cli_event, mark_cli_telemetry_emitted
            enqueue_cli_event(
                command="learn-context",
                status="ERROR",
                duration_ms=duration_ms,
                event_type="command_run",
                exit_code=1,
                error_category="validation_error",
                error_code="validation_failed",
                project_root=args.project_root,
            )
            mark_cli_telemetry_emitted("domain_event")
        except Exception:
            pass
        if args.json:
            print(json.dumps({
                "status": "error",
                "error_code": "validation_failed",
                "message": str(exc),
            }, indent=2, ensure_ascii=False))
        else:
            print(f"Error: {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(format_markdown(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
