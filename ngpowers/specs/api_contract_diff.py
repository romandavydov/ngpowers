"""Multi-target aggregation helpers for API contract diff validation."""

from __future__ import annotations

import os
from collections.abc import Callable
from typing import Any


def _skipped_diff_result() -> dict[str, Any]:
    return {
        "status": "skipped",
        "passed": True,
        "changed_contracts": [],
        "added_endpoints": [],
        "untested_endpoints": [],
        "breaking_changes": [],
        "lint_errors": [],
        "breaking_tool_status": {},
    }


def aggregate_contract_diff_targets(
    project_root: str,
    targets: list[dict[str, Any]] | None,
    diff_fn: Callable[..., dict[str, Any]],
    base_ref: str = "",
) -> dict[str, Any]:
    """Run `diff_fn` across one or more worktrees/component repos and merge results."""
    if not targets:
        return diff_fn(project_root=project_root, base_ref=base_ref)

    valid_targets: list[tuple[str, str, str]] = []
    for target in targets:
        t_path = os.path.abspath(str(target.get("path") or ""))
        if not t_path or not os.path.isdir(t_path):
            continue
        t_comp = str(target.get("component") or "").strip()
        t_label = str(target.get("label") or t_comp or os.path.basename(t_path)).strip()
        t_base = str(target.get("base_ref") or "").strip()
        valid_targets.append((t_label, t_path, t_base))

    if not valid_targets:
        return diff_fn(project_root=project_root, base_ref=base_ref)

    prefix_paths = len(valid_targets) > 1
    changed_contracts: list[str] = []
    added_endpoints: list[dict[str, str]] = []
    untested_endpoints: list[dict[str, str]] = []
    breaking_changes: list[str] = []
    lint_errors: list[str] = []
    breaking_tool_status: dict[str, str] = {}
    target_summaries: list[dict[str, Any]] = []

    for t_label, t_path, t_base in valid_targets:
        res = diff_fn(project_root=t_path, base_ref=base_ref or t_base)
        if res.get("status") == "skipped":
            continue
        t_contracts = [
            f"{t_label}/{c}" if prefix_paths else c for c in (res.get("changed_contracts") or [])
        ]
        changed_contracts.extend(t_contracts)
        for item in res.get("added_endpoints") or []:
            fp = str(item.get("file") or "")
            added_endpoints.append({
                "file": f"{t_label}/{fp}" if prefix_paths else fp,
                "symbol": str(item.get("symbol") or ""),
            })
        for item in res.get("untested_endpoints") or []:
            fp = str(item.get("file") or "")
            untested_endpoints.append({
                "file": f"{t_label}/{fp}" if prefix_paths else fp,
                "symbol": str(item.get("symbol") or ""),
            })
        for bc in res.get("breaking_changes") or []:
            breaking_changes.append(f"[{t_label}] {bc}" if prefix_paths else str(bc))
        for le in res.get("lint_errors") or []:
            lint_errors.append(f"[{t_label}] {le}" if prefix_paths else str(le))
        for tool_k, tool_v in (res.get("breaking_tool_status") or {}).items():
            breaking_tool_status[tool_k] = tool_v
        target_summaries.append({
            "label": t_label,
            "path": t_path,
            "passed": bool(res.get("passed", True)),
            "changed_contracts": t_contracts,
        })

    if not target_summaries:
        return _skipped_diff_result()

    passed = len(untested_endpoints) == 0 and len(breaking_changes) == 0 and len(lint_errors) == 0
    return {
        "status": "passed" if passed else "failed",
        "passed": passed,
        "changed_contracts": sorted(set(changed_contracts)),
        "added_endpoints": added_endpoints,
        "untested_endpoints": untested_endpoints,
        "breaking_changes": breaking_changes,
        "lint_errors": lint_errors,
        "breaking_tool_status": breaking_tool_status,
        "targets": target_summaries,
    }
