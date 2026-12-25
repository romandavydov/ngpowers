#!/usr/bin/env python3
"""
validate_spec.py - Native Strict SDD 2.0 Validator for service_spec.md, *.spec.md, and *.delta.md.
Checks YAML frontmatter, unique SCN-*/REQ-* IDs, Given/When/Then scenarios, optional RFC-2119 MUST/SHALL,
Ground Truth file:/// existence, Section 6 Living BDD Baseline presence, and markdownlint hygiene.
"""

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional
from urllib.parse import unquote
import yaml

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    bootstrap_framework_paths,
    find_git_root,
    get_project_root,
    get_specs_config,
    is_workspace_master_index,
    resolve_component_paths,
)

bootstrap_framework_paths()

RE_FRONTMATTER = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
RE_SCENARIO_HDR = re.compile(r"^###\s*\[(SCN-[A-Za-z0-9_-]+)\]\s*(.+)$", re.MULTILINE)
RE_REQ_ID = re.compile(r"\b(REQ-[A-Za-z0-9_-]+)\b")
RE_FILE_LINK = re.compile(r"file:///([^\s\)#>\"'`]+)")
RE_HEADING = re.compile(r"^(#{1,6})\s+.+$")
RE_BAD_HEADING = re.compile(r"^(#{1,6})[^\s#]")
RE_RAW_ANGLE = re.compile(r"(?<!`)<([A-Za-z][A-Za-z0-9_:-]{1,30})>(?!`)")


def _issue(
    severity: str,
    rule: str,
    file_rel: str,
    line: int,
    message: str,
    fix_hint: str,
) -> Dict[str, Any]:
    return {
        "severity": severity,
        "rule": rule,
        "file": file_rel,
        "line": line,
        "message": message,
        "fix_hint": fix_hint,
    }


def _strip_code_and_urls(text: str) -> str:
    """Removes fenced code blocks, inline code, and <https://...> autolinks for prose lint checks."""
    out_lines = []
    in_fence = False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            in_fence = not in_fence
            out_lines.append("")
            continue
        if in_fence:
            out_lines.append("")
            continue
        cleaned = re.sub(r"`[^`]*`", "", line)
        cleaned = re.sub(r"<https?://[^>]+>", "", cleaned)
        out_lines.append(cleaned)
    return "\n".join(out_lines)


def validate_spec_file(
    file_path: str,
    project_root: Optional[str] = None,
    strict: bool = False,
    rfc2119: bool = False,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    abs_path = os.path.abspath(file_path)
    if not os.path.isfile(abs_path):
        return {
            "passed": False,
            "file": abs_path,
            "issues": [_issue("error", "SPEC_NOT_FOUND", abs_path, 1, "Spec file does not exist.", "Verify the file path.")],
            "scenarios": [],
        }

    try:
        rel_path = os.path.relpath(abs_path, root).replace("\\", "/")
    except ValueError:
        rel_path = abs_path.replace("\\", "/")
    with open(abs_path, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()
    issues: List[Dict[str, Any]] = []
    is_delta = abs_path.endswith(".delta.md")
    is_service_spec = os.path.basename(abs_path) == "service_spec.md"
    is_cap_spec = abs_path.endswith(".spec.md")

    # 1. YAML Frontmatter check
    fm_match = RE_FRONTMATTER.match(content)
    meta: Optional[Dict[str, Any]] = None
    fm_parse_issue: Optional[Dict[str, Any]] = None
    if fm_match:
        try:
            loaded_meta = yaml.safe_load(fm_match.group(1))
            if not isinstance(loaded_meta, dict):
                fm_parse_issue = _issue("error", "INVALID_FRONTMATTER", rel_path, 1, "YAML frontmatter must be a mapping.", "Use key: value YAML fields.")
            else:
                meta = loaded_meta
                if is_delta and strict and not (meta.get("target_spec") or meta.get("service")):
                    fm_parse_issue = _issue(
                        "error",
                        "DELTA_MISSING_TARGET",
                        rel_path,
                        1,
                        "Delta spec frontmatter must specify 'target_spec' or 'service'.",
                        "Add target_spec: services/<svc>/service_spec.md to frontmatter.",
                    )
        except yaml.YAMLError as exc:
            fm_parse_issue = _issue("error", "INVALID_YAML_FRONTMATTER", rel_path, 1, f"Frontmatter YAML error: {exc}", "Fix YAML syntax in frontmatter.")

    is_workspace_index = is_workspace_master_index(abs_path, content, project_root=root, meta=meta)

    if not fm_match:
        if is_workspace_index:
            issues.append(
                _issue(
                    "warning",
                    "MISSING_FRONTMATTER",
                    rel_path,
                    1,
                    "Workspace Master Index missing optional YAML frontmatter ('--- ... ---').",
                    "Optionally add YAML frontmatter with 'type: workspace_index'.",
                )
            )
        elif strict or is_delta or is_cap_spec:
            issues.append(
                _issue(
                    "error" if strict else "warning",
                    "MISSING_FRONTMATTER",
                    rel_path,
                    1,
                    "Missing YAML frontmatter ('--- ... ---').",
                    "Add YAML frontmatter with service/capability/revision (or task_id/target_spec for .delta.md).",
                )
            )
    elif fm_parse_issue:
        issues.append(fm_parse_issue)

    # 2. Scenario blocks (SCN-*) uniqueness & Given/When/Then validation
    seen_scn: Dict[str, int] = {}
    scn_matches = list(RE_SCENARIO_HDR.finditer(content))
    scenarios_found: List[str] = []

    for idx, m in enumerate(scn_matches):
        scn_id = m.group(1)
        line_no = content[: m.start()].count("\n") + 1
        scenarios_found.append(scn_id)
        if scn_id in seen_scn:
            issues.append(
                _issue(
                    "error",
                    "DUPLICATE_SCENARIO_ID",
                    rel_path,
                    line_no,
                    f"Duplicate scenario ID '{scn_id}' (first seen on line {seen_scn[scn_id]}).",
                    f"Assign a unique SCN-* identifier after line {seen_scn[scn_id]}.",
                )
            )
        else:
            seen_scn[scn_id] = line_no

        block_end = scn_matches[idx + 1].start() if idx + 1 < len(scn_matches) else len(content)
        next_h2 = re.search(r"^##\s+", content[m.end():block_end], re.MULTILINE)
        if next_h2:
            block_end = m.end() + next_h2.start()
        block = content[m.start():block_end]

        if not any(tag in block for tag in ("[DEPRECATED]", "[DEP]", "[REMOVED]", "[REM]", "[DELETED]", "[DEL]")):
            has_given = bool(re.search(r"\bGiven\b", block, re.IGNORECASE))
            has_when = bool(re.search(r"\bWhen\b", block, re.IGNORECASE))
            has_then = bool(re.search(r"\bThen\b", block, re.IGNORECASE))
            if not (has_given and has_when and has_then):
                missing_kw = [kw for kw, ok in (("Given", has_given), ("When", has_when), ("Then", has_then)) if not ok]
                issues.append(
                    _issue(
                        "error" if (strict or is_delta) else "warning",
                        "INCOMPLETE_BDD_SCENARIO",
                        rel_path,
                        line_no,
                        f"Scenario {scn_id} missing BDD step(s): {', '.join(missing_kw)}.",
                        "Include bullet points '- **Given** ...', '- **When** ...', '- **Then** ...'.",
                    )
                )

    if is_delta and not scn_matches:
        issues.append(
            _issue(
                "error" if strict else "warning",
                "EMPTY_DELTA_SCENARIOS",
                rel_path,
                1,
                "Delta spec contains zero ### [SCN-*] blocks.",
                "Add at least one ### [SCN-...] scenario with [ADDED], [MODIFIED], [REMOVED], or [DEPRECATED].",
            )
        )

    # 3. Optional RFC-2119 MUST / SHALL normative language check
    if rfc2119 and (is_cap_spec or is_delta):
        if not re.search(r"\b(MUST|SHALL|MUST NOT|SHALL NOT)\b", content):
            issues.append(
                _issue(
                    "error" if strict else "warning",
                    "MISSING_RFC2119_NORMATIVE",
                    rel_path,
                    1,
                    "Strict RFC-2119 mode requires explicit MUST/SHALL normative statements.",
                    "Include MUST or SHALL requirement constraints inside scenario Then/requirement clauses.",
                )
            )

    # 4. Section 6 Living BDD Baseline check for service_spec.md
    if is_service_spec and strict and not is_workspace_index:
        has_bdd_section = bool(re.search(r"^##\s+[^\n]*(?:Living BDD Baseline|System Behavior Scenarios|Сценарии поведения системы)", content, re.MULTILINE))
        if not has_bdd_section:
            issues.append(
                _issue(
                    "error",
                    "MISSING_LIVING_BDD_SECTION",
                    rel_path,
                    1,
                    "service_spec.md missing Section 6 'Living BDD Baseline'.",
                    "Add '## 6. System Behavior Scenarios (Living BDD Baseline)' matching templates/service_spec.md.",
                )
            )

    # 5. Ground Truth file:/// existence check
    if strict:
        spec_dir = os.path.dirname(abs_path)
        comp_git_root = find_git_root(spec_dir, root)
        for m in RE_FILE_LINK.finditer(content):
            raw_target = unquote(m.group(1))
            if "<" in raw_target or ">" in raw_target or "path/to" in raw_target or raw_target.rstrip(".") == "":
                continue
            cand = raw_target.lstrip("/")
            candidates = [
                os.path.join(root, cand),
                os.path.join(spec_dir, cand),
                raw_target,
            ]
            if os.name != "nt" and not raw_target.startswith("/"):
                candidates.append("/" + cand)
            if comp_git_root:
                candidates.append(os.path.join(comp_git_root, cand))
            if not any(os.path.exists(p) for p in candidates):
                line_no = content[: m.start()].count("\n") + 1
                issues.append(
                    _issue(
                        "error",
                        "BROKEN_GROUND_TRUTH_LINK",
                        rel_path,
                        line_no,
                        f"Broken file:/// reference: {raw_target}",
                        f"Create '{cand}' or fix the Ground Truth file path link.",
                    )
                )

    # 6. Markdownlint hygiene (malformed ATX headings outside code fences + raw angle brackets)
    in_fence = False
    for line_no, raw_line in enumerate(content.splitlines(), 1):
        stripped = raw_line.strip()
        if stripped.startswith("```"):
            in_fence = not in_fence
            continue
        if not in_fence and RE_BAD_HEADING.match(stripped):
            issues.append(
                _issue(
                    "warning",
                    "MALFORMED_HEADING_SPACING",
                    rel_path,
                    line_no,
                    "Markdown ATX heading missing space after '#'.",
                    "Insert a space between '#' and the heading text (markdownlint MD018).",
                )
            )

    stripped_prose = _strip_code_and_urls(content)
    for m in RE_RAW_ANGLE.finditer(stripped_prose):
        tag = m.group(1)
        if tag.lower() in ("br", "hr", "details", "summary", "kbd", "sub", "sup", "a", "img"):
            continue
        line_no = stripped_prose[: m.start()].count("\n") + 1
        issues.append(
            _issue(
                "error" if strict else "warning",
                "UNESCAPED_ANGLE_BRACKET",
                rel_path,
                line_no,
                f"Unescaped '<{tag}>' placeholder outside code span triggers markdownlint MD033.",
                f"Wrap `<{tag}>` in backticks or use '{{{tag}}}'.",
            )
        )

    # 7. Anti-changelog check for living specs (Current State Only)
    is_living_spec = not is_delta and (
        is_service_spec or is_cap_spec or os.path.basename(abs_path) == "frontend_spec.md"
    )
    if is_living_spec:
        changelog_hdr_re = re.compile(
            r"^#{2,3}\s+[^\n]*(?:Дельта-история изменений|Delta Log|История изменений|Change\s*Log|Changelog|Revision History)\b",
            re.IGNORECASE | re.MULTILINE,
        )
        for m in changelog_hdr_re.finditer(content):
            line_no = content[: m.start()].count("\n") + 1
            issues.append(
                _issue(
                    "warning",
                    "IN_SPEC_CHANGELOG_DETECTED",
                    rel_path,
                    line_no,
                    "Living specifications must reflect Current State Only without an in-spec changelog section.",
                    "Remove the change history section; track changes in Git history, rationale in Micro-ADRs, and release notes in CHANGELOG.md.",
                )
            )

    # 8. Oversized service_spec.md soft warning (> 30 KB)
    if is_service_spec and not is_workspace_index:
        byte_size = len(content.encode("utf-8"))
        if byte_size > 30720:
            issues.append(
                _issue(
                    "warning",
                    "OVERSIZED_SERVICE_SPEC",
                    rel_path,
                    1,
                    f"service_spec.md is {byte_size} bytes (> 30 KB limit).",
                    "Split capability details into specs/*.spec.md (or services/<svc>/specs/*.spec.md) and generate symbol index via 'ngpowers code-map --component <name>'.",
                )
            )

    error_count = sum(1 for it in issues if it["severity"] == "error")
    return {
        "passed": error_count == 0,
        "file": rel_path,
        "error_count": error_count,
        "warning_count": len(issues) - error_count,
        "scenarios": scenarios_found,
        "issues": issues,
    }


def validate_all_specs(
    target: Optional[str] = None,
    project_root: Optional[str] = None,
    strict: Optional[bool] = None,
    rfc2119: Optional[bool] = None,
) -> Dict[str, Any]:
    root = os.path.abspath(project_root or get_project_root())
    specs_cfg = get_specs_config(root)
    use_strict = specs_cfg.get("strict_validation", True) if strict is None else strict
    use_rfc = specs_cfg.get("enforce_rfc2119_must", False) if rfc2119 is None else rfc2119

    ignored_spec_dirs = {
        ".git", "node_modules", "target", "target-linux", ".venv", "venv",
        ".mypy_cache", ".ruff_cache", ".pytest_cache", "bin", "obj",
        "vendor", "dist", "build", "__pycache__", ".next", ".turbo", ".out",
        "coverage", ".nyc_output", "htmlcov",
    } | set(AGENT_ENV_DIRS)
    files: List[str] = []
    if target:
        t_abs = target if os.path.isabs(target) else os.path.join(root, target)
        if os.path.isfile(t_abs):
            files.append(t_abs)
        elif os.path.isdir(t_abs):
            for dp, dns, fns in os.walk(t_abs):
                dns[:] = [d for d in dns if d not in ignored_spec_dirs]
                for fn in fns:
                    if fn in ("service_spec.md", "frontend_spec.md") or fn.endswith(".spec.md") or fn.endswith(".delta.md"):
                        files.append(os.path.join(dp, fn))
    else:
        seen_files = set()

        def _add_spec(fp: str) -> None:
            norm = os.path.normcase(os.path.abspath(fp))
            if norm not in seen_files:
                seen_files.add(norm)
                files.append(fp)

        def _walk_specs(base_dir: str) -> None:
            for dp, dns, fns in os.walk(base_dir):
                dns[:] = [d for d in dns if d not in (ignored_spec_dirs | {"templates"})]
                for fn in fns:
                    if fn in ("service_spec.md", "frontend_spec.md") or fn.endswith(".spec.md") or fn.endswith(".delta.md"):
                        _add_spec(os.path.join(dp, fn))

        _walk_specs(root)
        for comp in resolve_component_paths(root):
            comp_abs = comp["abs_path"]
            if not os.path.isdir(comp_abs):
                continue
            comp_spec = comp.get("spec")
            if comp_spec:
                cand = comp_spec if os.path.isabs(comp_spec) else os.path.join(comp_abs, comp_spec)
                if os.path.isfile(cand):
                    base_cand = os.path.basename(cand)
                    if base_cand in ("service_spec.md", "frontend_spec.md") or base_cand.endswith((".spec.md", ".delta.md")):
                        _add_spec(cand)
            _walk_specs(comp_abs)

    results = [validate_spec_file(fp, project_root=root, strict=use_strict, rfc2119=use_rfc) for fp in sorted(files)]
    all_issues = [iss for r in results for iss in r["issues"]]
    errors = sum(r["error_count"] for r in results)
    return {
        "passed": errors == 0,
        "checked_files": len(results),
        "error_count": errors,
        "warning_count": len(all_issues) - errors,
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Native SDD 2.0 Strict Spec Validator")
    parser.add_argument("target", nargs="?", default=None, help="Spec file or directory (default: scan workspace specs)")
    parser.add_argument("--strict", action="store_true", default=None, help="Enforce strict frontmatter, links, and baseline sections")
    parser.add_argument("--no-strict", dest="strict", action="store_false", help="Treat metadata checks as warnings")
    parser.add_argument("--rfc2119", action="store_true", default=None, help="Require explicit MUST/SHALL statements in specs")
    parser.add_argument("--json", action="store_true", help="Output JSON")
    args = parser.parse_args()

    res = validate_all_specs(target=args.target, strict=args.strict, rfc2119=args.rfc2119)
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        print(f"[NGPowers SpecValidator] checked={res['checked_files']} errors={res['error_count']} warnings={res['warning_count']}")
        for r in res["results"]:
            for iss in r["issues"]:
                print(f"  [{iss['severity'].upper()}] {iss['file']}:{iss['line']} {iss['rule']}: {iss['message']} (Hint: {iss['fix_hint']})")
    if not res["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
