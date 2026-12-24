#!/usr/bin/env python3
"""Hybrid NGPowers Skill Security & Quality Auditor (CLI, discovery, lockfiles, reporting)."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple

import yaml

from ngpowers.core.config import (
    discover_split_workspace_roots,
    get_framework_root,
    get_framework_version,
    get_project_root,
)
from ngpowers.security.skill_audit_external import (
    ALL_EXTERNAL_ADAPTERS,
    CiscoSkillScannerAdapter,
    ExternalScannerAdapter,
    SkillSpectorAdapter,
    SnykAgentScanAdapter,
    _extract_json_payload,
    _find_scanner_executable,
    _map_external_path_to_skill,
    _normalize_severity,
    _select_adapters,
)
from ngpowers.security.skill_audit_rules import (
    AuditReport,
    DEFAULT_MAX_SKILL_FILE_BYTES,
    DIMENSION_NAMES,
    Finding,
    RULE_PREFIX_TO_DIM,
    SEVERITIES,
    SEVERITY_DEDUCTION,
    SEVERITY_RANK,
    SKIP_WALK_DIRS,
    ScannerStatus,
    SkillAuditResult,
    TEXT_EXTENSIONS,
    _BASE64_BLOB_RE,
    _BIDI_OVERRIDE_CHARS,
    _BOOTSTRAP_ENV_ONLY_RE,
    _DESTRUCTIVE_CMD_PATTERNS,
    _EXCLUSION_CONTEXT_RE,
    _FILE_URI_RE,
    _FRONTMATTER_RE,
    _GENERIC_USER_NAMES,
    _GUARDRAIL_RE,
    _HARDCODED_USER_PATH_RE,
    _HEX_ESCAPE_BLOB_RE,
    _HTML_COMMENT_RE,
    _HTML_SUSPICIOUS_RE,
    _INLINE_PATH_RE,
    _KEBAB_RE,
    _LOOPBACK_SOCKET_RE,
    _MD_LINK_RE,
    _MD_NETWORK_DISCLOSURE_RE,
    _NETWORK_CALL_RE,
    _PLACEHOLDER_PATH_STEMS,
    _PROMPT_INJECTION_PATTERNS,
    _RAW_ENV_EXFIL_RE,
    _REMOTE_PIPE_EXEC_RE,
    _SECRET_PATTERNS,
    _SECRET_PLACEHOLDER_RE,
    _SENSITIVE_SOURCE_RE,
    _SHORTENER_RE,
    _SUPPRESS_HTML_RE,
    _SUPPRESS_LINE_RE,
    _UNPINNED_NPX_RE,
    _UNPINNED_PIP_RE,
    _ZERO_WIDTH_CHARS,
    _analyze_catalog,
    _analyze_errors,
    _analyze_honesty,
    _analyze_python_security,
    _analyze_security,
    _analyze_spec,
    _apply_suppressions,
    _ast_name,
    _collect_skill_files,
    _extract_inline_suppressions,
    _is_abs_fs_path,
    _is_benign_loopback_and_bootstrap,
    _is_ignorable_link,
    _is_ignored_path,
    _parse_frontmatter,
    _read_text_safe,
    _score_skill,
    _strip_fenced_code_lines,
    load_baseline,
    resolve_baseline_path,
)


def discover_skills(path_arg: Optional[str], project_root: str) -> List[Path]:
    """Return sorted list of skill directories from --path or default skills/."""
    if path_arg:
        cand = Path(path_arg)
        if not cand.is_absolute():
            cand = Path(project_root) / cand
        cand = cand.resolve()
        if (cand / "SKILL.md").is_file():
            return [cand]
        if cand.is_dir():
            dirs = [
                p for p in sorted(cand.iterdir())
                if p.is_dir() and not p.name.startswith(".") and (p / "SKILL.md").is_file()
            ]
            if dirs:
                return dirs
            return [p for p in sorted(cand.iterdir()) if p.is_dir() and not p.name.startswith(".")]
        return []

    for rel in ("skills", os.path.join(".ngpowers", "skills"), os.path.join(".agents", "skills")):
        cand = Path(project_root) / rel
        if cand.is_dir():
            return [
                p for p in sorted(cand.iterdir())
                if p.is_dir() and not p.name.startswith(".")
            ]
    return []

def collect_git_changed_skills(since_ref: str, project_root: str) -> Tuple[Set[str], bool, List[str]]:
    """
    Inspect files changed since `since_ref` and return:
    (affected_skill_names, catalog_touched, raw_changed_files).
    """
    cmds = [
        ["git", "diff", "--name-only", f"{since_ref}...HEAD"],
        ["git", "diff", "--name-only", since_ref, "HEAD"],
        ["git", "diff", "--name-only", since_ref],
    ]
    changed: List[str] = []
    for cmd in cmds:
        try:
            res = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            if res.returncode == 0:
                changed = [ln.strip().replace("\\", "/") for ln in res.stdout.splitlines() if ln.strip()]
                break
        except (OSError, subprocess.SubprocessError):
            continue

    # Include staged/uncommitted changes when comparing against local HEAD~1 or ref
    affected: Set[str] = set()
    catalog_touched = False
    skill_prefix_re = re.compile(r"^(?:\.ngpowers/|\.agents/)?skills/([^/]+)/")
    for rel in changed:
        m = skill_prefix_re.match(rel)
        if m:
            affected.add(m.group(1))
        if rel in ("plugin.json", "skills/catalog.yml"):
            catalog_touched = True

    return affected, catalog_touched, changed

def _compute_skill_hashes(skill_dir: Path) -> Dict[str, str]:
    hashes: Dict[str, str] = {}
    for p in _collect_skill_files(skill_dir):
        rel = p.relative_to(skill_dir).as_posix()
        try:
            digest = hashlib.sha256(p.read_bytes()).hexdigest()
            hashes[rel] = digest
        except OSError:
            continue
    return hashes

def _resolve_default_lock_path(project_root: str, explicit_lock: Optional[str] = None) -> Path:
    root = Path(project_root)
    if explicit_lock:
        p = Path(explicit_lock)
        return p if p.is_absolute() else (root / p)
    local_lock = root / ".ngpowers" / "skill-audit-lock.json"
    if local_lock.is_file():
        return local_lock
    skills_lock = root / "skills" / "skill-audit-lock.json"
    if (root / "skills").is_dir():
        return skills_lock
    return local_lock

def update_lockfile(lock_path: Path, skill_dirs: List[Path], merge_existing: bool = False) -> Dict[str, Any]:
    existing_skills: Dict[str, Any] = {}
    if merge_existing and lock_path.is_file():
        try:
            parsed = json.loads(lock_path.read_text(encoding="utf-8"))
            if isinstance(parsed, dict) and isinstance(parsed.get("skills"), dict):
                existing_skills = dict(parsed["skills"])
        except (OSError, json.JSONDecodeError):
            existing_skills = {}

    data: Dict[str, Any] = {
        "schema_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "skills": existing_skills,
    }
    for sd in skill_dirs:
        data["skills"][sd.name] = _compute_skill_hashes(sd)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_bytes((json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8"))
    return data

def verify_lockfile(lock_path: Path, skill_dir: Path) -> List[Finding]:
    if not lock_path.is_file():
        return [Finding(
            rule_id="HON-005",
            dimension="honesty",
            severity="MEDIUM",
            engine="native",
            file="SKILL.md",
            line=1,
            message=f"Integrity lockfile not found at '{lock_path.as_posix()}'. Run with --update-lock first.",
            remediation="Generate baseline SHA-256 lockfile via 'ngpowers skill-audit --all --update-lock'.",
        )]
    try:
        lock_data = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return [Finding(
            rule_id="HON-005",
            dimension="honesty",
            severity="HIGH",
            engine="native",
            file="SKILL.md",
            line=1,
            message=f"Corrupted integrity lockfile: {exc}",
            remediation="Regenerate lockfile via --update-lock.",
        )]

    expected = (lock_data.get("skills") or {}).get(skill_dir.name)
    if not isinstance(expected, dict):
        return [Finding(
            rule_id="HON-005",
            dimension="honesty",
            severity="MEDIUM",
            engine="native",
            file="SKILL.md",
            line=1,
            message=f"Skill '{skill_dir.name}' is not recorded in integrity lockfile.",
            remediation="Update integrity lockfile via --update-lock after review.",
        )]

    actual = _compute_skill_hashes(skill_dir)
    findings: List[Finding] = []
    for rel in sorted(set(expected) | set(actual)):
        if rel not in expected:
            findings.append(Finding(
                rule_id="HON-005",
                dimension="honesty",
                severity="MEDIUM",
                engine="native",
                file=rel,
                line=1,
                message=f"New untracked file '{rel}' not in integrity lockfile.",
                remediation="Review changes and update lockfile via --update-lock.",
            ))
        elif rel not in actual:
            findings.append(Finding(
                rule_id="HON-005",
                dimension="honesty",
                severity="MEDIUM",
                engine="native",
                file=rel,
                line=1,
                message=f"File '{rel}' listed in integrity lockfile was deleted.",
                remediation="Verify deletion and update lockfile via --update-lock.",
            ))
        elif expected[rel] != actual[rel]:
            findings.append(Finding(
                rule_id="HON-005",
                dimension="honesty",
                severity="MEDIUM",
                engine="native",
                file=rel,
                line=1,
                message=f"SHA-256 mismatch for '{rel}' compared to integrity lockfile.",
                remediation="Review diff and refresh lockfile via --update-lock.",
            ))
    return findings

def _git_tracked_files(project_root: str) -> Set[str]:
    """Return set of git-tracked POSIX relative paths under project_root (empty if not a git repo)."""
    try:
        res = subprocess.run(
            ["git", "ls-files"],
            cwd=project_root,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
        )
        if res.returncode == 0:
            return {ln.strip().replace("\\", "/") for ln in res.stdout.splitlines() if ln.strip()}
    except (OSError, subprocess.SubprocessError):
        pass
    return set()

def _stage_clean_skills(
    skill_dirs: List[Path],
    project_root: str,
) -> Tuple[tempfile.TemporaryDirectory[str], List[Path]]:
    """
    Create a temporary mirror of skill_dirs for external scanners, excluding
    untracked __pycache__/bytecode caches while preserving any git-tracked .pyc/.pyo
    so committed bytecode supply-chain anomalies are still caught.
    """
    tmp_dir = tempfile.TemporaryDirectory(prefix="ngp_skill_stage_")
    stage_root = Path(tmp_dir.name)
    root_resolved = Path(project_root).resolve()
    tracked = _git_tracked_files(project_root)
    staged_dirs: List[Path] = []

    for sd in skill_dirs:
        dst_skill = stage_root / sd.name
        dst_skill.mkdir(parents=True, exist_ok=True)
        for cur_root, dirs, fnames in os.walk(sd):
            cur_path = Path(cur_root)
            rel_dir = cur_path.relative_to(sd)
            kept_dirs: List[str] = []
            for d in sorted(dirs):
                if d in SKIP_WALK_DIRS or d.endswith(".egg-info"):
                    # Preserve dir only if git tracks files inside it
                    sub_path = cur_path / d
                    try:
                        sub_rel = sub_path.resolve().relative_to(root_resolved).as_posix() + "/"
                        if any(t.startswith(sub_rel) for t in tracked):
                            kept_dirs.append(d)
                    except ValueError:
                        pass
                else:
                    kept_dirs.append(d)
            dirs[:] = kept_dirs

            target_dir = dst_skill / rel_dir
            target_dir.mkdir(parents=True, exist_ok=True)
            for fname in sorted(fnames):
                src_file = cur_path / fname
                if src_file.suffix.lower() in (".pyc", ".pyo"):
                    try:
                        repo_rel = src_file.resolve().relative_to(root_resolved).as_posix()
                    except ValueError:
                        repo_rel = ""
                    if repo_rel not in tracked:
                        continue
                try:
                    if src_file.stat().st_size > DEFAULT_MAX_SKILL_FILE_BYTES:
                        continue
                except OSError:
                    continue
                shutil.copy2(src_file, target_dir / fname)
        staged_dirs.append(dst_skill)

    return tmp_dir, staged_dirs

def audit_skills(
    skill_dirs: List[Path],
    project_root: str,
    scanners_spec: str = "auto",
    with_llm: bool = False,
    baseline_path: Optional[str] = None,
    verify_lock: bool = False,
    lock_path: Optional[Path] = None,
    run_catalog_checks: bool = True,
    external_adapters_override: Optional[Sequence[ExternalScannerAdapter]] = None,
) -> AuditReport:
    run_native, adapters = _select_adapters(scanners_spec)
    if external_adapters_override is not None:
        adapters = list(external_adapters_override)

    baseline_rules = load_baseline(baseline_path, project_root)
    resolved_lock = lock_path or _resolve_default_lock_path(project_root)

    scanner_statuses: List[ScannerStatus] = []
    if run_native:
        t0 = time.monotonic()
        native_findings_total = 0

    all_skill_findings: Dict[str, List[Finding]] = {sd.name: [] for sd in skill_dirs}
    all_skill_metas: Dict[str, Dict[str, Any]] = {}
    inline_maps: Dict[str, Dict[str, Dict[int, Dict[str, str]]]] = {}

    if run_native:
        for sd in skill_dirs:
            files = _collect_skill_files(sd)
            skill_md_path = sd / "SKILL.md"
            skill_md_text = _read_text_safe(skill_md_path) if skill_md_path.is_file() else None

            # Collect inline suppressions across text files
            s_inline: Dict[str, Dict[int, Dict[str, str]]] = {}
            for fp in files:
                if fp.suffix.lower() in TEXT_EXTENSIONS:
                    txt = _read_text_safe(fp)
                    if txt is not None:
                        s_inline[fp.relative_to(sd).as_posix()] = _extract_inline_suppressions(
                            txt.splitlines(), fp.suffix
                        )
            inline_maps[sd.name] = s_inline

            spec_findings, meta_info = _analyze_spec(sd, skill_md_text)
            all_skill_metas[sd.name] = meta_info
            err_findings = _analyze_errors(sd, files, project_root)
            hon_findings = _analyze_honesty(sd, files, skill_md_text)
            sec_findings = _analyze_security(sd, files)

            combined = spec_findings + err_findings + hon_findings + sec_findings
            if verify_lock:
                combined.extend(verify_lockfile(resolved_lock, sd))

            all_skill_findings[sd.name].extend(combined)
            native_findings_total += len(combined)

        catalog_findings = _analyze_catalog(project_root, all_skill_metas) if run_catalog_checks else []
        native_findings_total += len(catalog_findings)
        scanner_statuses.append(ScannerStatus(
            name="native",
            available=True,
            version=get_framework_version(),
            executable=__file__,
            executed=True,
            findings_count=native_findings_total,
            duration_ms=int((time.monotonic() - t0) * 1000),
        ))
    else:
        catalog_findings = []

    # External scanners run against a clean staged mirror (skips untracked __pycache__ noise)
    if adapters:
        stage_tmp, staged_skill_dirs = _stage_clean_skills(skill_dirs, project_root)
        try:
            for ad in adapters:
                st, ext_map = ad.scan(staged_skill_dirs, with_llm=with_llm)
                scanner_statuses.append(st)
                for sname, flist in ext_map.items():
                    all_skill_findings.setdefault(sname, []).extend(flist)
        finally:
            stage_tmp.cleanup()

    # Apply suppressions and score
    skill_results: List[SkillAuditResult] = []
    matched_baseline_indices: Set[int] = set()
    for sd in skill_dirs:
        flist = all_skill_findings.get(sd.name, [])
        _apply_suppressions(
            sd.name,
            flist,
            inline_maps.get(sd.name, {}),
            baseline_rules,
            matched_baseline_indices=matched_baseline_indices,
        )
        flist.sort(key=lambda f: (-SEVERITY_RANK.get(f.severity, 0), f.file, f.line, f.rule_id))
        overall, dim_scores, verdict = _score_skill(flist)
        try:
            rel_dir = sd.resolve().relative_to(Path(project_root).resolve()).as_posix()
        except ValueError:
            rel_dir = sd.as_posix()
        skill_results.append(SkillAuditResult(
            skill_name=sd.name,
            skill_path=rel_dir,
            verdict=verdict,
            overall_score=overall,
            dimension_scores=dim_scores,
            findings=flist,
            meta=all_skill_metas.get(sd.name, {}),
        ))

    # Build summary
    sev_counts = {s: 0 for s in SEVERITIES}
    suppressed_count = 0
    for sr in skill_results:
        for f in sr.findings:
            if f.suppressed:
                suppressed_count += 1
            else:
                sev_counts[f.severity] = sev_counts.get(f.severity, 0) + 1
    for f in catalog_findings:
        if not f.suppressed:
            sev_counts[f.severity] = sev_counts.get(f.severity, 0) + 1

    pass_cnt = sum(1 for s in skill_results if s.verdict == "PASS")
    warn_cnt = sum(1 for s in skill_results if s.verdict == "WARN")
    fail_cnt = sum(1 for s in skill_results if s.verdict == "FAIL")
    avg_score = int(round(sum(s.overall_score for s in skill_results) / len(skill_results))) if skill_results else 100

    audited_skill_names = {sd.name for sd in skill_dirs}
    executed_scanners = {st.name for st in scanner_statuses if st.executed}
    stale_suppressions: List[Dict[str, str]] = []
    for idx, br in enumerate(baseline_rules):
        if idx in matched_baseline_indices:
            continue
        if br["skill"] != "*" and br["skill"] not in audited_skill_names:
            if run_catalog_checks:
                stale_suppressions.append(dict(br))
            continue
        if br["skill"] == "*" and not run_catalog_checks:
            continue
        rid = br["rule_id"]
        if rid.startswith("EXT-SP-") and "skillspector" not in executed_scanners:
            continue
        if rid.startswith("EXT-CS-") and "cisco-skill-scanner" not in executed_scanners:
            continue
        if rid.startswith("EXT-SN-") and "snyk-agent-scan" not in executed_scanners:
            continue
        if not rid.startswith("EXT-") and "native" not in executed_scanners:
            continue
        stale_suppressions.append(dict(br))

    summary = {
        "total_skills": len(skill_results),
        "pass": pass_cnt,
        "warn": warn_cnt,
        "fail": fail_cnt,
        "average_score": avg_score,
        "severity_counts": sev_counts,
        "suppressed_findings": suppressed_count,
        "stale_suppressions_count": len(stale_suppressions),
        "stale_suppressions": stale_suppressions,
    }

    lockfile_issues = sum(
        1
        for sr in skill_results
        for f in sr.findings
        if f.rule_id == "HON-005" and not f.suppressed
    )
    if verify_lock:
        lockfile_info: Dict[str, Any] = {
            "checked": True,
            "verified": lockfile_issues == 0,
            "status": "ok" if lockfile_issues == 0 else "failed",
            "path": resolved_lock.as_posix(),
            "exists": resolved_lock.is_file(),
            "issues": lockfile_issues,
        }
    else:
        lockfile_info = {
            "checked": False,
            "verified": None,
            "status": "not_checked",
            "path": resolved_lock.as_posix(),
            "exists": resolved_lock.is_file(),
            "issues": 0,
        }

    return AuditReport(
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        framework_root=str(get_framework_root()),
        target_scope=project_root,
        scanners=scanner_statuses,
        skills=skill_results,
        catalog_findings=catalog_findings,
        summary=summary,
        lockfile=lockfile_info,
    )

def render_terminal(report: AuditReport) -> str:
    lines: List[str] = []
    s = report.summary
    lines.append("=" * 78)
    lines.append(f"NGPowers Skill Security & Quality Audit  |  {report.generated_at}")
    lines.append("=" * 78)
    lines.append(
        f"Skills: {s['total_skills']} | PASS: {s['pass']} | WARN: {s['warn']} | FAIL: {s['fail']} | Avg Score: {s['average_score']}/100"
    )
    sc = s["severity_counts"]
    lines.append(
        f"Active Findings -> CRITICAL: {sc['CRITICAL']}  HIGH: {sc['HIGH']}  MEDIUM: {sc['MEDIUM']}  LOW: {sc['LOW']}  (Suppressed: {s['suppressed_findings']})"
    )
    if s.get("stale_suppressions_count", 0) > 0:
        lines.append(
            f"Stale Baseline Suppressions: {s['stale_suppressions_count']} (run 'ngpowers skill-audit --prune-baseline' to clean)"
        )
    if report.lockfile.get("checked"):
        lf_status = "VERIFIED" if report.lockfile.get("verified") else f"FAILED ({report.lockfile.get('issues', 0)} issue(s))"
        lines.append(f"Lockfile: {lf_status} ({report.lockfile.get('path', '')})")
    lines.append("-" * 78)
    lines.append("Scanners:")
    for st in report.scanners:
        if st.executed:
            err_note = f" [note: {st.error}]" if st.error else ""
            lines.append(f"  [OK] {st.name} (v{st.version}) -> {st.findings_count} raw findings in {st.duration_ms}ms{err_note}")
        elif st.available:
            lines.append(f"  [SKIP] {st.name} (v{st.version}) -> not selected")
        else:
            lines.append(f"  [MISSING] {st.name} -> install/upgrade: {st.upgrade_cmd}")

    if report.catalog_findings:
        lines.append("-" * 78)
        lines.append("Catalog / Registry Findings:")
        for f in report.catalog_findings:
            lines.append(f"  [{f.severity}] {f.rule_id} ({f.file}): {f.message}")

    lines.append("-" * 78)
    lines.append(f"{'Skill':<40} {'Verdict':<6} {'Score':>5}  {'Spec':>4} {'Err':>4} {'Hon':>4} {'Sec':>4}  Issues")
    lines.append("-" * 78)
    for sr in sorted(report.skills, key=lambda x: (x.overall_score, x.skill_name)):
        active = [f for f in sr.findings if not f.suppressed]
        ds = sr.dimension_scores
        lines.append(
            f"{sr.skill_name:<40} {sr.verdict:<6} {sr.overall_score:>5}  {ds['spec']:>4} {ds['errors']:>4} {ds['honesty']:>4} {ds['security']:>4}  {len(active)}"
        )

    actionable = [
        (sr.skill_name, f)
        for sr in report.skills
        for f in sr.findings
        if not f.suppressed and SEVERITY_RANK.get(f.severity, 0) >= SEVERITY_RANK["MEDIUM"]
    ]
    if actionable:
        lines.append("-" * 78)
        lines.append("Top Actionable Findings (CRITICAL / HIGH / MEDIUM):")
        for sname, f in actionable[:60]:
            loc = f"{f.file}:{f.line}" if f.line else f.file
            lines.append(f"  [{f.severity}] {sname} :: {f.rule_id} ({f.engine}) @ {loc} -> {f.message}")
        if len(actionable) > 60:
            lines.append(f"  ... and {len(actionable) - 60} more (use --format markdown or json for full details).")

    lines.append("=" * 78)
    return "\n".join(lines)

def render_markdown(report: AuditReport) -> str:
    s = report.summary
    sc = s["severity_counts"]
    out: List[str] = []
    out.append("# NGPowers Skill Security & Quality Audit Report")
    out.append("")
    out.append(f"- **Generated:** {report.generated_at}")
    out.append(f"- **Skills Audited:** {s['total_skills']}")
    out.append(f"- **Summary:** PASS `{s['pass']}` | WARN `{s['warn']}` | FAIL `{s['fail']}` | Average Score **{s['average_score']}/100**")
    out.append(
        f"- **Active Findings:** CRITICAL `{sc['CRITICAL']}` | HIGH `{sc['HIGH']}` | MEDIUM `{sc['MEDIUM']}` | LOW `{sc['LOW']}` | INFO `{sc['INFO']}` | Suppressed `{s['suppressed_findings']}`"
    )
    if report.lockfile.get("checked"):
        lf_status = "VERIFIED" if report.lockfile.get("verified") else f"FAILED ({report.lockfile.get('issues', 0)} issue(s))"
        out.append(f"- **Lockfile:** {lf_status} (`{report.lockfile.get('path', '')}`)")
    out.append("")
    sec_no = 1
    out.append(f"## {sec_no}. Scanner Pipeline & Versions")
    sec_no += 1
    out.append("")
    out.append("| Scanner | Status | Version | Raw Findings | Duration | Upgrade / Install |")
    out.append("|---|---|---|---:|---:|---|")
    for st in report.scanners:
        status_lbl = "Executed" if st.executed else ("Available" if st.available else "Not Installed")
        if st.error and st.executed:
            status_lbl = f"Executed (warning: {st.error})"
        cmd = f"`{st.upgrade_cmd}`" if st.upgrade_cmd else "Built-in"
        out.append(f"| `{st.name}` | {status_lbl} | `{st.version or '-'}` | {st.findings_count} | {st.duration_ms} ms | {cmd} |")
    out.append("")

    if report.catalog_findings:
        out.append(f"## {sec_no}. Catalog & Cross-Skill Consistency")
        sec_no += 1
        out.append("")
        out.append("| Severity | Rule | File | Message |")
        out.append("|---|---|---|---|")
        for f in report.catalog_findings:
            out.append(f"| `{f.severity}` | `{f.rule_id}` | `{f.file}` | {f.message} |")
        out.append("")

    out.append(f"## {sec_no}. Skill Scorecard")
    sec_no += 1
    out.append("")
    out.append("| Skill | Verdict | Overall | Spec | Errors | Honesty | Security | Lines | Desc Bytes | Active Findings |")
    out.append("|---|---|---:|---:|---:|---:|---:|---:|---:|---:|")
    for sr in sorted(report.skills, key=lambda x: (x.overall_score, x.skill_name)):
        ds = sr.dimension_scores
        active_cnt = sum(1 for f in sr.findings if not f.suppressed)
        lines_cnt = sr.meta.get("lines", 0)
        desc_b = sr.meta.get("desc_bytes", 0)
        out.append(
            f"| `{sr.skill_name}` | **{sr.verdict}** | {sr.overall_score} | {ds['spec']} | {ds['errors']} | {ds['honesty']} | {ds['security']} | {lines_cnt} | {desc_b} | {active_cnt} |"
        )
    out.append("")

    out.append(f"## {sec_no}. Detailed Findings")
    out.append("")
    any_findings = False
    for sr in sorted(report.skills, key=lambda x: (x.overall_score, x.skill_name)):
        active = [f for f in sr.findings if not f.suppressed]
        if not active:
            continue
        any_findings = True
        out.append(f"### `{sr.skill_name}` ({sr.verdict}, {sr.overall_score}/100)")
        out.append("")
        out.append("| Severity | Rule | Engine | Location | Message | Remediation |")
        out.append("|---|---|---|---|---|---|")
        for f in active:
            loc = f"`{f.file}:{f.line}`" if f.line else f"`{f.file}`"
            msg = f.message.replace("|", "\\|").replace("\n", " ")
            rem = (f.remediation or "-").replace("|", "\\|").replace("\n", " ")
            out.append(f"| `{f.severity}` | `{f.rule_id}` | `{f.engine}` | {loc} | {msg} | {rem} |")
        out.append("")

    if not any_findings:
        out.append("No active findings across audited skills.")
        out.append("")

    return "\n".join(out)

def render_json(report: AuditReport) -> str:
    payload = {
        "generated_at": report.generated_at,
        "framework_root": report.framework_root,
        "target_scope": report.target_scope,
        "summary": report.summary,
        "lockfile": report.lockfile,
        "scanners": [asdict(s) for s in report.scanners],
        "catalog_findings": [asdict(f) for f in report.catalog_findings],
        "skills": [
            {
                "skill_name": sr.skill_name,
                "skill_path": sr.skill_path,
                "verdict": sr.verdict,
                "overall_score": sr.overall_score,
                "dimension_scores": sr.dimension_scores,
                "meta": sr.meta,
                "findings": [asdict(f) for f in sr.findings],
            }
            for sr in report.skills
        ],
    }
    return json.dumps(payload, indent=2, ensure_ascii=False)

def render_sarif(report: AuditReport) -> str:
    sev_to_sarif = {
        "CRITICAL": "error",
        "HIGH": "error",
        "MEDIUM": "warning",
        "LOW": "note",
        "INFO": "note",
    }
    rules_seen: Dict[str, Dict[str, Any]] = {}
    results: List[Dict[str, Any]] = []

    def _add_finding(uri: str, f: Finding) -> None:
        if f.suppressed:
            return
        if f.rule_id not in rules_seen:
            rules_seen[f.rule_id] = {
                "id": f.rule_id,
                "name": f.rule_id,
                "shortDescription": {"text": f.message[:120]},
                "properties": {"dimension": f.dimension, "engine": f.engine},
            }
        results.append({
            "ruleId": f.rule_id,
            "level": sev_to_sarif.get(f.severity, "warning"),
            "message": {"text": f.message},
            "locations": [{
                "physicalLocation": {
                    "artifactLocation": {"uri": uri},
                    "region": {"startLine": max(1, f.line)},
                }
            }],
        })

    for f in report.catalog_findings:
        _add_finding(f.file or "plugin.json", f)
    for sr in report.skills:
        for f in sr.findings:
            uri = f"{sr.skill_path}/{f.file}" if f.file else sr.skill_path
            _add_finding(uri.lstrip("/"), f)

    sarif = {
        "$schema": "https://raw.githubusercontent.com/oasis-tcs/sarif-spec/master/Schemata/sarif-schema-2.1.0.json",
        "version": "2.1.0",
        "runs": [{
            "tool": {
                "driver": {
                    "name": "ngpowers-skill-audit",
                    "version": get_framework_version(),
                    "rules": list(rules_seen.values()),
                }
            },
            "results": results,
        }],
    }
    return json.dumps(sarif, indent=2, ensure_ascii=False)

def should_fail(report: AuditReport, fail_on: str) -> bool:
    mode = fail_on.strip().lower()
    if mode == "none":
        return False
    threshold = SEVERITY_RANK.get(mode.upper(), SEVERITY_RANK["HIGH"])
    for sr in report.skills:
        for f in sr.findings:
            if not f.suppressed and SEVERITY_RANK.get(f.severity, 0) >= threshold:
                return True
    for f in report.catalog_findings:
        if not f.suppressed and SEVERITY_RANK.get(f.severity, 0) >= threshold:
            return True
    return False

def _safe_print(text: str, stream: Any = None) -> None:
    target = stream or sys.stdout
    try:
        target.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(target, "encoding", None) or "ascii"
        target.write(text.encode(enc, errors="replace").decode(enc, errors="replace") + "\n")

def _prune_baseline_file(baseline_file: Optional[Path], stale_entries: Sequence[Dict[str, str]]) -> int:
    """Remove unused stale entries from baseline YAML while preserving top header comments."""
    if not baseline_file or not baseline_file.is_file() or not stale_entries:
        return 0
    raw_text = baseline_file.read_text(encoding="utf-8")
    header_lines: List[str] = []
    for ln in raw_text.splitlines():
        if ln.lstrip().startswith("#") or not ln.strip():
            if not ln.strip() and not header_lines:
                continue
            header_lines.append(ln)
            if ln.strip() == "" and header_lines:
                break
        else:
            break
    data = yaml.safe_load(raw_text) or {}
    entries = data.get("suppressions") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return 0
    stale_keys = {
        (str(e.get("skill") or "*").strip(), str(e.get("rule_id") or "").strip().upper(), str(e.get("path") or "*").strip().replace("\\", "/"))
        for e in stale_entries
    }
    kept: List[Dict[str, Any]] = []
    removed = 0
    for item in entries:
        if isinstance(item, dict):
            k = (
                str(item.get("skill") or "*").strip(),
                str(item.get("rule_id") or "").strip().upper(),
                str(item.get("path") or "*").strip().replace("\\", "/"),
            )
            if k in stale_keys:
                removed += 1
                continue
        kept.append(item)
    if removed <= 0:
        return 0
    header_block = "\n".join(l for l in header_lines if l.startswith("#")).strip()
    body = yaml.safe_dump({"suppressions": kept}, sort_keys=False, allow_unicode=True)
    new_text = (header_block + "\n\n" + body) if header_block else body
    baseline_file.write_text(new_text, encoding="utf-8", newline="\n")
    return removed


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ngpowers skill-audit",
        description="Hybrid NGPowers skill security, honesty, error, and spec auditor.",
    )
    parser.add_argument("--path", default=None, help="Path to skills directory or single skill directory.")
    parser.add_argument("--project-root", "--root", "--dir", dest="project_root", default=None, help="Target project root directory.")
    parser.add_argument("--skill", action="append", default=[], help="Filter specific skill name(s).")
    parser.add_argument("--all", action="store_true", help="Audit all discovered skills.")
    parser.add_argument("--since", default=None, help="Git base ref (e.g. origin/main); audits only changed skills.")
    parser.add_argument(
        "--scanners",
        default="auto",
        help="Scanners to run: auto | native | all | comma-separated (native,skillspector,cisco,snyk).",
    )
    parser.add_argument("--with-llm", action="store_true", help="Enable LLM semantic phase on external scanners.")
    parser.add_argument("--require-external", action="store_true", help="Exit 2 if no external scanner executed.")
    parser.add_argument(
        "--format",
        choices=("terminal", "markdown", "json", "sarif"),
        default="terminal",
        help="Report output format.",
    )
    parser.add_argument("--json", action="store_true", default=False, help="Shorthand for --format json.")
    parser.add_argument("--output", default=None, help="Write rendered report to file path.")
    parser.add_argument(
        "--fail-on",
        choices=("critical", "high", "medium", "low", "none"),
        default="high",
        help="Minimum severity threshold causing non-zero exit code (default: high).",
    )
    parser.add_argument("--baseline", default=None, help="Path to YAML suppression baseline.")
    parser.add_argument("--prune-baseline", action="store_true", help="Remove unused stale entries from baseline YAML.")
    parser.add_argument("--fail-on-stale-baseline", action="store_true", help="Exit non-zero if baseline contains stale entries.")
    parser.add_argument("--lock-file", default=None, help="Path to SHA-256 lockfile.")
    parser.add_argument("--verify-lock", action="store_true", help="Verify SHA-256 lockfile integrity.")
    parser.add_argument("--update-lock", action="store_true", help="Update SHA-256 lockfile for audited skills.")
    parser.add_argument("--show-scanners", action="store_true", help="List available/missing scanners and upgrade commands.")

    args = parser.parse_args(list(argv) if argv is not None else None)
    project_root = os.path.abspath(args.project_root) if args.project_root else get_project_root()

    if args.show_scanners:
        _safe_print(f"Native Engine: ngpowers skill-audit v{get_framework_version()} (built-in)")
        for ad in ALL_EXTERNAL_ADAPTERS:
            st = ad.detect()
            if st.available:
                _safe_print(f"[INSTALLED] {st.name} ({st.version}) @ {st.executable} | upgrade: {st.upgrade_cmd}")
            else:
                _safe_print(f"[MISSING]   {st.name} | install: {st.upgrade_cmd}")
        return 0

    all_skills = discover_skills(args.path, project_root)
    if not all_skills:
        _safe_print("No skill directories found to audit.", stream=sys.stderr)
        return 1

    run_catalog = True
    target_skills = all_skills

    if args.skill:
        wanted = set(args.skill)
        target_skills = [sd for sd in all_skills if sd.name in wanted]
        run_catalog = False
    elif args.since and not args.all:
        changed_names, catalog_touched, _ = collect_git_changed_skills(args.since, project_root)
        target_skills = [sd for sd in all_skills if sd.name in changed_names]
        run_catalog = catalog_touched
        if not target_skills and not catalog_touched:
            _safe_print(f"[Skill Audit] No skills modified since {args.since}; skipping.")
            return 0

    if not target_skills and not run_catalog:
        _safe_print("No matching skills selected.", stream=sys.stderr)
        return 1

    effective_format = "json" if args.json else args.format
    resolved_lock_path = _resolve_default_lock_path(project_root, args.lock_file)
    updated_count = 0
    if args.update_lock:
        is_partial = bool((args.skill or args.since) and not args.all)
        lock_data = update_lockfile(resolved_lock_path, target_skills, merge_existing=is_partial)
        updated_count = len(target_skills)
        total_locked = len(lock_data.get("skills", {}))
        status_stream = sys.stderr if (effective_format in ("json", "sarif") and not args.output) else sys.stdout
        _safe_print(
            f"[Skill Audit] Updated SHA-256 lockfile at {resolved_lock_path} "
            f"({updated_count} updated, {total_locked} total skills).",
            stream=status_stream,
        )

    report = audit_skills(
        skill_dirs=target_skills,
        project_root=project_root,
        scanners_spec=args.scanners,
        with_llm=args.with_llm,
        baseline_path=args.baseline,
        verify_lock=args.verify_lock,
        lock_path=resolved_lock_path,
        run_catalog_checks=run_catalog,
    )
    if args.update_lock:
        report.lockfile["updated"] = True
        report.lockfile["updated_skills"] = updated_count

    if args.require_external:
        ext_ok = any(st.executed and st.name != "native" for st in report.scanners)
        if not ext_ok:
            _safe_print("[Skill Audit] ERROR: --require-external set but no external scanner executed.", stream=sys.stderr)
            return 2

    if args.prune_baseline and report.summary.get("stale_suppressions_count", 0) > 0:
        bpath = resolve_baseline_path(args.baseline, project_root)
        pruned_n = _prune_baseline_file(bpath, report.summary.get("stale_suppressions", []))
        if pruned_n > 0:
            _safe_print(f"[Skill Audit] Pruned {pruned_n} stale suppression(s) from {bpath}", stream=sys.stderr)
            report.summary["stale_suppressions_count"] = 0
            report.summary["stale_suppressions"] = []

    if effective_format == "markdown":
        rendered = render_markdown(report)
    elif effective_format == "json":
        rendered = render_json(report)
    elif effective_format == "sarif":
        rendered = render_sarif(report)
    else:
        rendered = render_terminal(report)

    if args.output:
        out_path = Path(args.output)
        if not out_path.is_absolute():
            out_path = Path(project_root) / out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(rendered, encoding="utf-8", newline="\n")
        s = report.summary
        _safe_print(
            f"[Skill Audit] Report written to {out_path} | Skills={s['total_skills']} PASS={s['pass']} WARN={s['warn']} FAIL={s['fail']} Avg={s['average_score']}/100"
        )
    else:
        _safe_print(rendered)

    stale_fail = bool(args.fail_on_stale_baseline and report.summary.get("stale_suppressions_count", 0) > 0)
    return 1 if (should_fail(report, args.fail_on) or stale_fail) else 0

if __name__ == "__main__":
    sys.exit(main())
