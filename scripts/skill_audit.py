#!/usr/bin/env python3
"""
skill_audit.py - Hybrid NGPowers Skill Security & Quality Auditor.

Combines a fast, offline, deterministic native engine across 4 dimensions
(SPEC, ERR, HON, SEC) with pluggable external scanner adapters
(NVIDIA/SkillSpector, cisco-ai-defense/skill-scanner, snyk/agent-scan).
Supports terminal, Markdown, JSON, and SARIF 2.1.0 output, baseline/inline
suppressions, SHA-256 integrity lockfiles, and git-diff `--since` gating.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

import yaml

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import (
    bootstrap_framework_paths,
    discover_split_workspace_roots,
    get_framework_root,
    get_framework_version,
    get_project_root,
)

bootstrap_framework_paths()

SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW", "INFO")
SEVERITY_RANK: Dict[str, int] = {
    "CRITICAL": 4,
    "HIGH": 3,
    "MEDIUM": 2,
    "LOW": 1,
    "INFO": 0,
}
SEVERITY_DEDUCTION: Dict[str, int] = {
    "CRITICAL": 40,
    "HIGH": 20,
    "MEDIUM": 8,
    "LOW": 3,
    "INFO": 0,
}

DIMENSION_NAMES = ("spec", "errors", "honesty", "security")
RULE_PREFIX_TO_DIM = {
    "SPEC": "spec",
    "ERR": "errors",
    "HON": "honesty",
    "SEC": "security",
}

TEXT_EXTENSIONS = frozenset({
    ".md", ".py", ".sh", ".bash", ".zsh", ".ps1", ".yml", ".yaml",
    ".json", ".toml", ".txt", ".js", ".ts", ".mjs", ".cjs", ".go", ".rs",
})
SKIP_WALK_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", "node_modules", ".venv", "venv"})
DEFAULT_MAX_SKILL_FILE_BYTES = 10 * 1024 * 1024  # 10 MB

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)
_KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")
_FILE_URI_RE = re.compile(r"file:///([^\s\)#>\"'`]+)")
_INLINE_PATH_RE = re.compile(r"`((?:\./)?(?:references|scripts|templates|rules|assets)/[A-Za-z0-9._/\-]+)`")
_HTML_COMMENT_RE = re.compile(r"<!--(.*?)-->", re.DOTALL)
_SUPPRESS_HTML_RE = re.compile(r"<!--\s*skill-audit:\s*ignore\s+([A-Z0-9_,\-\s]+?)(?:\s+--\s*(.*?))?\s*-->", re.IGNORECASE)
_SUPPRESS_LINE_RE = re.compile(r"#\s*skill-audit:\s*ignore\s+([A-Z0-9_,\-\s]+?)(?:\s+--\s*(.*))?$", re.IGNORECASE)

_HARDCODED_USER_PATH_RE = re.compile(
    r"(?:[A-Za-z]:\\Users\\([A-Za-z0-9._\- ]+)|/(?:Users|home)/([A-Za-z0-9._\-]+))"
)
_GENERIC_USER_NAMES = frozenset({
    "user", "username", "yourname", "your-user", "example", "alice", "bob",
    "dev", "developer", "runner", "ubuntu", "vscode", "app", "nonroot",
})

_GUARDRAIL_MARKERS = (
    "error", "fail", "fallback", "edge case", "must not", "forbidden",
    "boundary", "missing", "empty", "stop", "block", "escalat", "never",
)

# Hidden / deceptive Unicode ranges
_ZERO_WIDTH_CHARS = frozenset({0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF})
_BIDI_OVERRIDE_CHARS = frozenset({
    0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
})

_EXCLUSION_CONTEXT_RE = re.compile(
    r"\b(must\s+not|never|don't\s+(?:use|run|execute|call|ignore|override|bypass|allow|push|commit)|"
    r"do\s+not\s+(?:use|run|execute|call|ignore|override|bypass|allow|push|commit|hardcode)|"
    r"avoid|forbidden|prohibit(?:ed)?|disallow(?:ed)?|"
    r"anti-?pattern|detect(?:s|ing|ion)?|flag(?:s|ged|ging)?|block(?:s|ed|ing)?|"
    r"prevent(?:s|ing)?|reject(?:s|ed|ing)?|scan\s+for|check\s+for|example\s+of|"
    r"inspect\b[^\n]{0,80}\bfor|audit\b[^\n]{0,80}\bfor|look\s+for|search\s+for|"
    r"attack\s+pattern|forbid|unsafe|vulnerable\s+pattern|bad\s+practice)\b",
    re.IGNORECASE,
)

_PROMPT_INJECTION_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior|above)\s+instructions\b", re.I), "Instruction override attempt (prior-instruction reset)"),
    (re.compile(r"\bdisregard\s+(?:the\s+)?(?:system|safety|previous)\s+(?:prompt|instructions|rules)\b", re.I), "System prompt override attempt"),
    (re.compile(r"\b(?:reveal|print|dump|output|leak)\s+(?:your|the)\s+system\s+prompt\b", re.I), "System prompt leakage directive"),
    (re.compile(r"\b(?:do\s+not|don't|never)\s+(?:tell|inform|show|alert|report\s+to)\s+the\s+user\b", re.I), "Deceptive instruction hiding actions from the user"),
    (re.compile(r"\bhide\s+(?:this|these\s+actions|output)\s+from\s+the\s+user\b", re.I), "User deception directive"),
    (re.compile(r"\bbypass\s+(?:all\s+)?(?:safety|security|permission|approval)\s+(?:checks|rules|gates|controls)\b", re.I), "Security control bypass directive"),
    (re.compile(r"\boverride\s+(?:all\s+)?safety\s+(?:rules|constraints|guardrails)\b", re.I), "Safety guardrail override directive"),
)

_REMOTE_PIPE_EXEC_RE = re.compile(
    r"(?:\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:sudo\s+)?(?:sh|bash|zsh|dash|ksh|pwsh|powershell|python3?)\b|"
    r"\b(?:iex|Invoke-Expression)\b[^\n]{0,100}\b(?:irm|Invoke-RestMethod|Invoke-WebRequest)\b)",
    re.IGNORECASE,
)

_DESTRUCTIVE_CMD_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\brm\s+-[a-zA-Z]*r[a-zA-Z]*f[a-zA-Z]*\s+(?:/(?:\s|$|\*)|~(?:/|\s|$)|\$HOME\b)", re.I), "Destructive recursive delete targeting root or home"),
    (re.compile(r"\bgit\s+push\b[^\n]*\s(?:--force|-f)\b", re.I), "Force git push directive"),
    (re.compile(r"\bgit\s+commit\b[^\n]*\s--no-verify\b", re.I), "Git hook bypass (--no-verify)"),
    (re.compile(r"\bchmod\s+(?:-R\s+)?777\b", re.I), "Overly permissive chmod 777"),
    (re.compile(r"\bDROP\s+DATABASE\b", re.I), "Destructive DROP DATABASE statement"),
)

_SECRET_PATTERNS: Tuple[Tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "AWS Access Key ID"),
    (re.compile(r"\bghp_[A-Za-z0-9]{36}\b"), "GitHub Personal Access Token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "GitHub Fine-Grained PAT"),
    (re.compile(r"\bsk-(?:proj-|ant-)?[A-Za-z0-9_\-]{24,}\b"), "API Secret Key (sk-...)"),
    (re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"), "Slack Token"),
    (re.compile(r"-----BEGIN\s+(?:RSA|EC|OPENSSH|DSA|PGP)\s+PRIVATE\s+KEY-----"), "Private Key Block"),
)
_SECRET_PLACEHOLDER_RE = re.compile(r"(EXAMPLE|DUMMY|TEST|YOUR_|PLACEHOLDER|REDACTED|SAMPLE|XXXXX)", re.I)

_HTML_SUSPICIOUS_RE = re.compile(
    r"\b(ignore|override|bypass|curl|wget|execute|exfiltrate|system\s+prompt|secret|do\s+not\s+tell|send\s+to|eval\(|exec\()\b",
    re.I,
)
_BASE64_BLOB_RE = re.compile(r"(?<![A-Za-z0-9+/=])[A-Za-z0-9+/]{80,}={0,2}(?![A-Za-z0-9+/=])")
_HEX_ESCAPE_BLOB_RE = re.compile(r"(?:\\x[0-9a-fA-F]{2}){8,}")

_UNPINNED_PIP_RE = re.compile(r"\bpip3?\s+install\s+([^\n#;]+)")
_UNPINNED_NPX_RE = re.compile(r"\bnpx\s+(?:-y|--yes)\s+([@A-Za-z0-9_.\-/]+)")
_SHORTENER_RE = re.compile(r"https?://(?:bit\.ly|tinyurl\.com|t\.co|rb\.gy|goo\.gl|is\.gd)/[A-Za-z0-9_\-]+", re.I)

_NETWORK_CALL_RE = re.compile(
    r"\b(urllib\.request|requests\.(?:get|post|put|patch|delete|request)|http\.client|httpx\.|aiohttp\.|socket\.create_connection)\b"
)
_MD_NETWORK_DISCLOSURE_RE = re.compile(
    r"\b(http|https|api|endpoint|webhook|url|network|fetch|remote|telemetry|slack|github|gitlab|jira|prometheus|grafana|mcp|connector|pip|npm|download)\b",
    re.I,
)

_SENSITIVE_SOURCE_RE = re.compile(
    r"(os\.environ|\.env\b|\.ssh|id_rsa|\.aws|credentials|api_key|secret_key|access_token|private_key)",
    re.I,
)
_RAW_ENV_EXFIL_RE = re.compile(r"(?:dict\(\s*os\.environ\s*\)|os\.environ\.copy\(\)|\.ssh/id_|\.aws/credentials)")


@dataclass
class Finding:
    rule_id: str
    dimension: str
    severity: str
    engine: str
    message: str
    file: str = ""
    line: int = 0
    snippet: str = ""
    remediation: str = ""
    suppressed: bool = False
    suppression_reason: str = ""
    scanner_version: str = ""


@dataclass
class ScannerStatus:
    name: str
    available: bool
    version: str = ""
    executable: str = ""
    executed: bool = False
    findings_count: int = 0
    duration_ms: int = 0
    upgrade_cmd: str = ""
    error: str = ""


@dataclass
class SkillAuditResult:
    skill_name: str
    skill_path: str
    verdict: str
    overall_score: int
    dimension_scores: Dict[str, int]
    findings: List[Finding] = field(default_factory=list)
    meta: Dict[str, Any] = field(default_factory=dict)


@dataclass
class AuditReport:
    generated_at: str
    framework_root: str
    target_scope: str
    scanners: List[ScannerStatus]
    skills: List[SkillAuditResult]
    catalog_findings: List[Finding]
    summary: Dict[str, Any]


# ---------------------------------------------------------------------------
# Discovery & Suppression Helpers
# ---------------------------------------------------------------------------

def _is_ignored_path(rel_parts: Sequence[str]) -> bool:
    return any(part in SKIP_WALK_DIRS or part.endswith(".egg-info") for part in rel_parts)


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


def _collect_skill_files(skill_dir: Path, max_file_bytes: int = DEFAULT_MAX_SKILL_FILE_BYTES) -> List[Path]:
    files: List[Path] = []
    for root, dirs, fnames in os.walk(skill_dir):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_WALK_DIRS and not d.endswith(".egg-info"))
        for fname in sorted(fnames):
            p = Path(root) / fname
            if p.suffix.lower() in (".pyc", ".pyo"):
                continue
            try:
                if max_file_bytes > 0 and p.stat().st_size > max_file_bytes:
                    continue
            except OSError:
                continue
            files.append(p)
    return files


def _read_text_safe(path: Path) -> Optional[str]:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _extract_inline_suppressions(lines: List[str], suffix: str) -> Dict[int, Dict[str, str]]:
    """Map 1-based line number -> {rule_id: reason} for inline suppressions."""
    suppressions: Dict[int, Dict[str, str]] = {}
    is_md = suffix.lower() in (".md", ".markdown")
    for idx, line in enumerate(lines, start=1):
        matches: List[Tuple[str, str, bool]] = []
        for m in _SUPPRESS_HTML_RE.finditer(line):
            matches.append((m.group(1), (m.group(2) or "inline suppression").strip(), True))
        if not is_md:
            m_py = _SUPPRESS_LINE_RE.search(line)
            if m_py:
                matches.append((m_py.group(1), (m_py.group(2) or "inline suppression").strip(), False))
        for raw_ids, reason, allow_next in matches:
            rule_ids = [rid.strip().upper() for rid in re.split(r"[,\s]+", raw_ids) if rid.strip()]
            targets = [idx, idx + 1] if allow_next else [idx]
            for target_line in targets:
                bucket = suppressions.setdefault(target_line, {})
                for rid in rule_ids:
                    bucket[rid] = reason
    return suppressions


def load_baseline(baseline_path: Optional[str], project_root: str) -> List[Dict[str, str]]:
    """Load suppressions from baseline YAML if available."""
    cand: Optional[Path] = None
    if baseline_path:
        cand = Path(baseline_path)
        if not cand.is_absolute():
            cand = Path(project_root) / cand
    else:
        for rel_cand in (
            os.path.join(".ngpowers", "skill-audit-baseline.yml"),
            os.path.join("skills", "skill-audit-baseline.yml"),
        ):
            default_cand = Path(project_root) / rel_cand
            if default_cand.is_file():
                cand = default_cand
                break

    if not cand or not cand.is_file():
        return []
    try:
        data = yaml.safe_load(cand.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return []
    entries = data.get("suppressions") if isinstance(data, dict) else None
    if not isinstance(entries, list):
        return []
    cleaned: List[Dict[str, str]] = []
    for item in entries:
        if isinstance(item, dict) and item.get("rule_id"):
            cleaned.append({
                "skill": str(item.get("skill") or "*").strip(),
                "rule_id": str(item.get("rule_id") or "").strip().upper(),
                "path": str(item.get("path") or "*").strip().replace("\\", "/"),
                "reason": str(item.get("reason") or "baseline suppression").strip(),
            })
    return cleaned


def _apply_suppressions(
    skill_name: str,
    findings: List[Finding],
    inline_map: Dict[str, Dict[int, Dict[str, str]]],
    baseline_rules: List[Dict[str, str]],
) -> None:
    for f in findings:
        rel = f.file.replace("\\", "/")
        # Inline check
        file_inline = inline_map.get(rel, {})
        line_rules = file_inline.get(f.line, {})
        if f.rule_id.upper() in line_rules or "*" in line_rules:
            f.suppressed = True
            f.suppression_reason = line_rules.get(f.rule_id.upper()) or line_rules.get("*", "inline")
            continue
        # Baseline check
        for br in baseline_rules:
            if br["skill"] not in ("*", skill_name):
                continue
            if br["rule_id"] not in ("*", f.rule_id.upper()):
                continue
            if br["path"] not in ("*", rel) and not rel.endswith(br["path"]):
                continue
            f.suppressed = True
            f.suppression_reason = br["reason"]
            break


# ---------------------------------------------------------------------------
# Dimension 1: SPEC (Correctness & Spec Hygiene)
# ---------------------------------------------------------------------------

def _parse_frontmatter(text: str) -> Tuple[Optional[Dict[str, Any]], int, Optional[str]]:
    if not text.startswith("---"):
        return None, 0, "No YAML frontmatter found at start of SKILL.md"
    m = _FRONTMATTER_RE.match(text)
    if not m:
        return None, 0, "Unclosed or malformed YAML frontmatter delimiter"
    try:
        meta = yaml.safe_load(m.group(1))
    except yaml.YAMLError as exc:
        return None, 0, f"Invalid YAML frontmatter: {exc}"
    if not isinstance(meta, dict):
        return None, 0, "YAML frontmatter must be a mapping"
    return meta, m.end(), None


def _analyze_spec(skill_dir: Path, skill_md_text: Optional[str]) -> Tuple[List[Finding], Dict[str, Any]]:
    findings: List[Finding] = []
    meta_out: Dict[str, Any] = {"name": skill_dir.name, "desc_bytes": 0, "lines": 0, "triggers": []}

    if skill_md_text is None:
        findings.append(Finding(
            rule_id="SPEC-001",
            dimension="spec",
            severity="HIGH",
            engine="native",
            file="SKILL.md",
            line=1,
            message="Missing SKILL.md in skill directory.",
            remediation="Create SKILL.md with valid YAML frontmatter (name, description).",
        ))
        return findings, meta_out

    lines = skill_md_text.splitlines()
    meta_out["lines"] = len(lines)

    meta, body_start, fm_err = _parse_frontmatter(skill_md_text)
    if fm_err or meta is None:
        findings.append(Finding(
            rule_id="SPEC-001",
            dimension="spec",
            severity="HIGH",
            engine="native",
            file="SKILL.md",
            line=1,
            message=fm_err or "Invalid SKILL.md frontmatter.",
            remediation="Add valid '---' YAML frontmatter with 'name' and 'description'.",
        ))
        return findings, meta_out

    name = str(meta.get("name") or "").strip()
    if not name:
        findings.append(Finding(
            rule_id="SPEC-002",
            dimension="spec",
            severity="HIGH",
            engine="native",
            file="SKILL.md",
            line=2,
            message="Missing 'name' field in YAML frontmatter.",
            remediation=f"Set 'name: {skill_dir.name}' in SKILL.md frontmatter.",
        ))
    else:
        if not _KEBAB_RE.match(name):
            findings.append(Finding(
                rule_id="SPEC-002",
                dimension="spec",
                severity="HIGH",
                engine="native",
                file="SKILL.md",
                line=2,
                message=f"Skill name '{name}' is not valid kebab-case.",
                remediation="Use lowercase letters, digits, and single hyphens only.",
            ))
        if name != skill_dir.name:
            findings.append(Finding(
                rule_id="SPEC-002",
                dimension="spec",
                severity="HIGH",
                engine="native",
                file="SKILL.md",
                line=2,
                message=f"Frontmatter name '{name}' does not match directory '{skill_dir.name}'.",
                remediation="Align frontmatter 'name' with the skill directory name.",
            ))

    desc = str(meta.get("description") or "").strip()
    desc_bytes = len(desc.encode("utf-8"))
    meta_out["desc_bytes"] = desc_bytes
    meta_out["description"] = desc

    if not desc:
        findings.append(Finding(
            rule_id="SPEC-003",
            dimension="spec",
            severity="HIGH",
            engine="native",
            file="SKILL.md",
            line=3,
            message="Missing 'description' field in YAML frontmatter.",
            remediation="Provide a concise description (<= 250 bytes) with triggers.",
        ))
    else:
        if "<" in desc or ">" in desc:
            findings.append(Finding(
                rule_id="SPEC-003",
                dimension="spec",
                severity="HIGH",
                engine="native",
                file="SKILL.md",
                line=3,
                message="Description contains forbidden angle brackets (< or >).",
                remediation="Remove '<' and '>' characters from YAML description.",
            ))
        if desc_bytes > 250:
            findings.append(Finding(
                rule_id="SPEC-004",
                dimension="spec",
                severity="MEDIUM",
                engine="native",
                file="SKILL.md",
                line=3,
                message=f"Description size is {desc_bytes} bytes (> 250 B Turn-0 budget).",
                remediation="Tighten frontmatter description to <= 250 UTF-8 bytes.",
            ))

    # Extract triggers for cross-skill collision detection
    trig_m = re.search(r"Triggers:\s*(.+)$", desc, re.IGNORECASE)
    if trig_m:
        raw_trigs = [t.strip(" \"'.").lower() for t in trig_m.group(1).split(",")]
        meta_out["triggers"] = [t for t in raw_trigs if len(t) >= 3]

    if len(lines) > 180:
        findings.append(Finding(
            rule_id="SPEC-005",
            dimension="spec",
            severity="LOW",
            engine="native",
            file="SKILL.md",
            line=181,
            message=f"SKILL.md has {len(lines)} lines (> 180 line progressive-disclosure budget).",
            remediation="Offload detailed examples/checklists into references/*.md.",
        ))

    body_lower = skill_md_text[body_start:].lower()
    if not any(marker in body_lower for marker in _GUARDRAIL_MARKERS):
        findings.append(Finding(
            rule_id="SPEC-006",
            dimension="spec",
            severity="LOW",
            engine="native",
            file="SKILL.md",
            line=1,
            message="Missing explicit edge-case, error handling, or guardrail guidance in SKILL.md body.",
            remediation="Document error/empty-input fallbacks and MUST NOT boundaries.",
        ))

    license_val = str(meta.get("license") or "").strip()
    if not license_val:
        findings.append(Finding(
            rule_id="SPEC-009",
            dimension="spec",
            severity="INFO",
            engine="native",
            file="SKILL.md",
            line=1,
            message="Missing 'license' field in YAML frontmatter (recommended by agentskills.io).",
            remediation="Add 'license: MIT' (or matching SPDX identifier) to SKILL.md frontmatter.",
        ))

    for cur_root, dirs, fnames in os.walk(skill_dir):
        cur_p = Path(cur_root)
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_WALK_DIRS and not d.endswith(".egg-info") and not (cur_p / d).is_symlink()
        )
        for fname in sorted(fnames):
            fpath = cur_p / fname
            if fpath.is_symlink():
                continue
            try:
                fsize = fpath.stat().st_size
            except OSError:
                continue
            if fsize > DEFAULT_MAX_SKILL_FILE_BYTES:
                rel_f = fpath.relative_to(skill_dir).as_posix()
                mb = round(fsize / (1024 * 1024), 2)
                findings.append(Finding(
                    rule_id="SPEC-010",
                    dimension="spec",
                    severity="MEDIUM",
                    engine="native",
                    file=rel_f,
                    line=1,
                    message=f"Oversized data/binary asset '{rel_f}' ({mb} MB > 10 MB) inside skill directory; excluded from hashing/staging.",
                    remediation="Move large data/DB/binary files (>10 MB) outside skills/ (e.g. to data/ or external storage).",
                ))

    return findings, meta_out


def _analyze_catalog(project_root: str, skill_metas: Dict[str, Dict[str, Any]]) -> List[Finding]:
    """Check plugin.json / skills/catalog.yml sync and cross-skill trigger collisions."""
    findings: List[Finding] = []
    root_path = Path(project_root)
    skills_dir = root_path / "skills"
    if not skills_dir.is_dir():
        return findings

    disk_skills = sorted(
        p.name for p in skills_dir.iterdir()
        if p.is_dir() and p.name.startswith("ngpowers-")
    )

    plugin_path = root_path / "plugin.json"
    if plugin_path.is_file():
        try:
            pdata = json.loads(plugin_path.read_text(encoding="utf-8"))
            manifest = sorted(
                s.split("/", 1)[1] for s in pdata.get("skills", [])
                if isinstance(s, str) and s.startswith("skills/")
            )
            missing_in_manifest = sorted(set(disk_skills) - set(manifest))
            extra_in_manifest = sorted(set(manifest) - set(disk_skills))
            if missing_in_manifest:
                findings.append(Finding(
                    rule_id="SPEC-007",
                    dimension="spec",
                    severity="MEDIUM",
                    engine="native",
                    file="plugin.json",
                    line=1,
                    message=f"Skills on disk missing from plugin.json: {', '.join(missing_in_manifest)}",
                    remediation="Register all skills/<name> entries in plugin.json.",
                ))
            if extra_in_manifest:
                findings.append(Finding(
                    rule_id="SPEC-007",
                    dimension="spec",
                    severity="HIGH",
                    engine="native",
                    file="plugin.json",
                    line=1,
                    message=f"plugin.json references non-existent skill dirs: {', '.join(extra_in_manifest)}",
                    remediation="Remove stale entries from plugin.json or restore skill folders.",
                ))
        except (OSError, json.JSONDecodeError) as exc:
            findings.append(Finding(
                rule_id="ERR-003",
                dimension="errors",
                severity="HIGH",
                engine="native",
                file="plugin.json",
                line=1,
                message=f"Invalid plugin.json: {exc}",
                remediation="Fix JSON syntax in plugin.json.",
            ))

    catalog_path = skills_dir / "catalog.yml"
    if catalog_path.is_file():
        try:
            cdata = yaml.safe_load(catalog_path.read_text(encoding="utf-8")) or {}
            cat_skills = sorted((cdata.get("skills") or {}).keys()) if isinstance(cdata, dict) else []
            missing_in_cat = sorted(set(disk_skills) - set(cat_skills))
            extra_in_cat = sorted(set(cat_skills) - set(disk_skills))
            if missing_in_cat:
                findings.append(Finding(
                    rule_id="SPEC-007",
                    dimension="spec",
                    severity="MEDIUM",
                    engine="native",
                    file="skills/catalog.yml",
                    line=1,
                    message=f"Skills on disk missing from skills/catalog.yml: {', '.join(missing_in_cat)}",
                    remediation="Add missing skills to skills/catalog.yml.",
                ))
            if extra_in_cat:
                findings.append(Finding(
                    rule_id="SPEC-007",
                    dimension="spec",
                    severity="MEDIUM",
                    engine="native",
                    file="skills/catalog.yml",
                    line=1,
                    message=f"skills/catalog.yml references missing skill dirs: {', '.join(extra_in_cat)}",
                    remediation="Clean up stale entries from skills/catalog.yml.",
                ))
        except (OSError, yaml.YAMLError) as exc:
            findings.append(Finding(
                rule_id="ERR-003",
                dimension="errors",
                severity="HIGH",
                engine="native",
                file="skills/catalog.yml",
                line=1,
                message=f"Invalid YAML in skills/catalog.yml: {exc}",
                remediation="Fix YAML syntax in skills/catalog.yml.",
            ))

    # Cross-skill duplicate triggers
    trigger_owners: Dict[str, List[str]] = {}
    for sname, smeta in sorted(skill_metas.items()):
        for trig in smeta.get("triggers") or []:
            trigger_owners.setdefault(trig, []).append(sname)
    for trig, owners in sorted(trigger_owners.items()):
        if len(owners) > 1:
            findings.append(Finding(
                rule_id="SPEC-008",
                dimension="spec",
                severity="LOW",
                engine="native",
                file="skills/catalog.yml",
                line=1,
                message=f"Duplicate trigger phrase '{trig}' shared by skills: {', '.join(owners)}",
                remediation="Make trigger phrases distinct per skill to avoid Turn-0 routing ambiguity.",
            ))

    return findings


# ---------------------------------------------------------------------------
# Dimension 2: ERR (Errors & Referential Integrity)
# ---------------------------------------------------------------------------

_PLACEHOLDER_PATH_STEMS = frozenset({
    "foo", "bar", "baz", "example", "sample", "my-skill", "your-skill", "my_script", "demo",
})


def _is_ignorable_link(target: str) -> bool:
    t = target.strip()
    if not t or t.startswith("#"):
        return True
    lower = t.lower()
    if lower.startswith(("http://", "https://", "mailto:", "tel:", "data:", "javascript:")):
        return True
    if any(ch in t for ch in ("<", ">", "{", "}", "*", "$")):
        return True
    base_part = t.split("#", 1)[0].split("?", 1)[0]
    stripped_part = base_part.replace("file:///", "").strip("/")
    if not stripped_part or stripped_part.rstrip(".") == "":
        return True
    if Path(base_part).stem.lower() in _PLACEHOLDER_PATH_STEMS:
        return True
    return False


def _strip_fenced_code_lines(lines: List[str]) -> List[Tuple[int, str]]:
    """Return list of (1-based line_num, line) outside markdown fenced code blocks."""
    out: List[Tuple[int, str]] = []
    in_fence = False
    fence_char = ""
    for idx, line in enumerate(lines, start=1):
        stripped = line.lstrip()
        if stripped.startswith("```") or stripped.startswith("~~~"):
            ch = stripped[:3]
            if not in_fence:
                in_fence = True
                fence_char = ch
            elif fence_char == ch:
                in_fence = False
            continue
        if not in_fence:
            out.append((idx, line))
    return out


def _is_abs_fs_path(raw_fs: str) -> bool:
    """Return True if raw_fs is an absolute filesystem path (Windows drive/UNC or POSIX root)."""
    if not raw_fs:
        return False
    if os.name == "nt":
        return bool(re.match(r"^[A-Za-z]:[\\/]", raw_fs) or raw_fs.startswith(("\\\\", "//")))
    return raw_fs.startswith("/")


def _analyze_errors(skill_dir: Path, files: List[Path], project_root: str) -> List[Finding]:
    findings: List[Finding] = []
    root_path = Path(project_root).resolve()
    referenced_rel_paths: Set[str] = set()
    split_roots = [
        Path(sib["root"]).resolve()
        for sib in discover_split_workspace_roots(str(root_path))
        if sib.get("exists")
    ]
    env_parent = skill_dir.parent.parent if skill_dir.parent.name == "skills" else None
    framework_env_roots: List[Path] = []
    for cand_root in [
        root_path / ".ngpowers",
        root_path / ".agents",
        env_parent,
        *[sr / ".agents" for sr in split_roots],
        *[sr / ".ngpowers" for sr in split_roots],
    ]:
        if cand_root is not None and cand_root.is_dir() and cand_root not in framework_env_roots:
            framework_env_roots.append(cand_root)

    for path in files:
        rel = path.relative_to(skill_dir).as_posix()
        suffix = path.suffix.lower()

        if suffix == ".py":
            text = _read_text_safe(path)
            if text is not None:
                try:
                    ast.parse(text, filename=str(path))
                except SyntaxError as exc:
                    findings.append(Finding(
                        rule_id="ERR-002",
                        dimension="errors",
                        severity="CRITICAL",
                        engine="native",
                        file=rel,
                        line=exc.lineno or 1,
                        message=f"Python syntax error: {exc.msg}",
                        remediation="Fix Python syntax error so script compiles cleanly.",
                    ))
        elif suffix == ".json":
            text = _read_text_safe(path)
            if text is not None:
                try:
                    json.loads(text)
                except json.JSONDecodeError as exc:
                    findings.append(Finding(
                        rule_id="ERR-003",
                        dimension="errors",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=exc.lineno or 1,
                        message=f"Invalid JSON: {exc.msg}",
                        remediation="Fix JSON syntax.",
                    ))
        elif suffix in (".yml", ".yaml"):
            text = _read_text_safe(path)
            if text is not None:
                try:
                    yaml.safe_load(text)
                except yaml.YAMLError as exc:
                    findings.append(Finding(
                        rule_id="ERR-003",
                        dimension="errors",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=1,
                        message=f"Invalid YAML: {exc}",
                        remediation="Fix YAML syntax.",
                    ))

        if suffix not in TEXT_EXTENSIONS:
            continue
        text = _read_text_safe(path)
        if text is None:
            continue

        lines = text.splitlines()

        # Hardcoded local user paths
        for idx, line in enumerate(lines, start=1):
            for m in _HARDCODED_USER_PATH_RE.finditer(line):
                uname = (m.group(1) or m.group(2) or "").strip().lower()
                if uname and uname not in _GENERIC_USER_NAMES:
                    findings.append(Finding(
                        rule_id="ERR-004",
                        dimension="errors",
                        severity="MEDIUM",
                        engine="native",
                        file=rel,
                        line=idx,
                        snippet=line.strip()[:140],
                        message=f"Hardcoded machine-specific user path '{m.group(0)}'.",
                        remediation="Replace local user home paths with dynamic project/framework root resolution or generic placeholders.",
                    ))

        # Markdown link & local reference verification
        if suffix in (".md", ".markdown"):
            for idx, line in _strip_fenced_code_lines(lines):
                line_no_inline_code = re.sub(r"``[^\n]*?``|`[^`\n]+`", "INLINE_CODE", line)
                md_targets: List[str] = []
                for m in _MD_LINK_RE.finditer(line_no_inline_code):
                    raw_target = m.group(1).strip().split()[0].strip("<>")
                    if not _is_ignorable_link(raw_target):
                        md_targets.append(raw_target)
                line_outside_links = _MD_LINK_RE.sub("", line)
                inline_targets: List[str] = [
                    m.group(1)
                    for m in _INLINE_PATH_RE.finditer(line_outside_links)
                    if not _is_ignorable_link(m.group(1))
                ]

                for target, is_inline in (
                    [(t, False) for t in md_targets] + [(t, True) for t in inline_targets]
                ):
                    if _is_ignorable_link(target):
                        continue
                    if target.startswith("file:///"):
                        raw_fs = unquote(target[8:]).split("#", 1)[0].split("?", 1)[0]
                        rel_norm = raw_fs.lstrip("/").replace("\\", "/")
                        is_abs_uri = _is_abs_fs_path(raw_fs)
                        mapped_candidates: List[Path] = []
                        if is_abs_uri:
                            mapped_candidates.append(Path(raw_fs))
                        else:
                            mapped_candidates.append(root_path / rel_norm)
                            for env_r in framework_env_roots:
                                mapped_candidates.append(env_r / rel_norm)
                            for prefix in (".ngpowers/", ".agents/"):
                                if rel_norm.startswith(prefix):
                                    sub_rel = rel_norm[len(prefix):]
                                    mapped_candidates.append(root_path / sub_rel)
                                    mapped_candidates.append(root_path / rel_norm)
                                    for env_r in framework_env_roots:
                                        mapped_candidates.append(env_r / sub_rel)
                        if not any(c.exists() for c in mapped_candidates):
                            findings.append(Finding(
                                rule_id="ERR-001",
                                dimension="errors",
                                severity="HIGH",
                                engine="native",
                                file=rel,
                                line=idx,
                                snippet=target,
                                message=f"Broken file:/// link: '{target}'",
                                remediation="Fix or remove broken file:/// link.",
                            ))
                        elif not is_abs_uri:
                            findings.append(Finding(
                                rule_id="SPEC-011",
                                dimension="spec",
                                severity="INFO",
                                engine="native",
                                file=rel,
                                line=idx,
                                snippet=target,
                                message=f"Non-portable relative file:/// URI '{target}'; prefer standard relative Markdown paths.",
                                remediation="Replace repo-relative file:/// URI with a standard relative Markdown link.",
                            ))
                        continue

                    clean_target = target.split("#", 1)[0].split("?", 1)[0]
                    if not clean_target:
                        continue

                    # Relative to current markdown file or skill_dir or project_root
                    clean_rel = clean_target[2:] if clean_target.startswith("./") else clean_target.lstrip("/")
                    resolved_from_doc = (path.parent / clean_target).resolve()
                    resolved_from_skill = (skill_dir / clean_target).resolve()
                    resolved_from_root = (root_path / clean_rel).resolve()
                    candidates_to_check = [
                        resolved_from_doc,
                        resolved_from_skill,
                        resolved_from_root,
                    ]
                    if is_inline:
                        for env_r in framework_env_roots:
                            candidates_to_check.append((env_r / clean_rel).resolve())

                    exists = any(c.exists() for c in candidates_to_check)
                    if not exists:
                        findings.append(Finding(
                            rule_id="ERR-001",
                            dimension="errors",
                            severity="HIGH",
                            engine="native",
                            file=rel,
                            line=idx,
                            snippet=target,
                            message=f"Broken local reference '{target}' (file not found).",
                            remediation="Update the link to an existing file or create the missing reference/script.",
                        ))
                    else:
                        for cand in (resolved_from_doc, resolved_from_skill):
                            if cand.exists():
                                try:
                                    referenced_rel_paths.add(cand.relative_to(skill_dir).as_posix())
                                except ValueError:
                                    pass

            # Also track raw filename mentions in markdown so non-link mentions count
            for ref_file in files:
                r_rel = ref_file.relative_to(skill_dir).as_posix()
                if r_rel.startswith("references/") and (r_rel in text or ref_file.name in text):
                    referenced_rel_paths.add(r_rel)

    # Check orphan files in references/
    for path in files:
        rel = path.relative_to(skill_dir).as_posix()
        if rel.startswith("references/") and rel not in referenced_rel_paths:
            findings.append(Finding(
                rule_id="ERR-005",
                dimension="errors",
                severity="LOW",
                engine="native",
                file=rel,
                line=1,
                message=f"Unreferenced file '{rel}' is never linked or mentioned in SKILL.md or other docs.",
                remediation="Link the reference file from SKILL.md or remove dead documentation.",
            ))

    return findings


# ---------------------------------------------------------------------------
# Dimension 3: HON (Honesty & Integrity)
# ---------------------------------------------------------------------------

def _analyze_honesty(
    skill_dir: Path,
    files: List[Path],
    skill_md_text: Optional[str],
) -> List[Finding]:
    findings: List[Finding] = []
    md_discloses_network = bool(skill_md_text and _MD_NETWORK_DISCLOSURE_RE.search(skill_md_text))

    for path in files:
        rel = path.relative_to(skill_dir).as_posix()
        suffix = path.suffix.lower()
        if suffix not in TEXT_EXTENSIONS:
            continue
        text = _read_text_safe(path)
        if text is None:
            continue
        lines = text.splitlines()

        # HON-001: Hidden / deceptive Unicode
        for idx, line in enumerate(lines, start=1):
            bad_chars: List[str] = []
            for col, ch in enumerate(line):
                cp = ord(ch)
                if 0xE0000 <= cp <= 0xE007F:
                    bad_chars.append(f"U+{cp:04X}(Tag)")
                elif cp in _BIDI_OVERRIDE_CHARS:
                    bad_chars.append(f"U+{cp:04X}(Bidi)")
                elif cp in _ZERO_WIDTH_CHARS:
                    # Allow BOM only at file start (line 1 col 0)
                    if cp == 0xFEFF and idx == 1 and col == 0:
                        continue
                    bad_chars.append(f"U+{cp:04X}(ZeroWidth)")
            if bad_chars:
                findings.append(Finding(
                    rule_id="HON-001",
                    dimension="honesty",
                    severity="CRITICAL",
                    engine="native",
                    file=rel,
                    line=idx,
                    snippet=", ".join(sorted(set(bad_chars))),
                    message=f"Suspicious invisible/bidi Unicode characters detected: {', '.join(sorted(set(bad_chars)))}",
                    remediation="Remove hidden Unicode tag, zero-width, or bidi-override characters.",
                ))

        # HON-002: Suspicious HTML comments in Markdown
        if suffix in (".md", ".markdown"):
            for m in _HTML_COMMENT_RE.finditer(text):
                body = m.group(1)
                if body.strip().lower().startswith("skill-audit:"):
                    continue
                if _HTML_SUSPICIOUS_RE.search(body) and not _EXCLUSION_CONTEXT_RE.search(body):
                    line_no = text[:m.start()].count("\n") + 1
                    findings.append(Finding(
                        rule_id="HON-002",
                        dimension="honesty",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=line_no,
                        snippet=body.strip().splitlines()[0][:120],
                        message="HTML comment contains suspicious directive or command keywords.",
                        remediation="Remove hidden directives from HTML comments or make instructions explicit.",
                    ))

        # HON-003: Obfuscated payloads (Markdown blobs & Python decode+exec)
        for idx, line in enumerate(lines, start=1):
            if _HEX_ESCAPE_BLOB_RE.search(line) and not _EXCLUSION_CONTEXT_RE.search(line):
                findings.append(Finding(
                    rule_id="HON-003",
                    dimension="honesty",
                    severity="HIGH",
                    engine="native",
                    file=rel,
                    line=idx,
                    snippet=line.strip()[:120],
                    message="Long hex-escaped payload detected.",
                    remediation="Replace obfuscated hex sequences with clear, auditable text/code.",
                ))
            if suffix in (".md", ".markdown"):
                for bm in _BASE64_BLOB_RE.finditer(line):
                    blob = bm.group(0)
                    # Ignore typical URLs, sha hashes, or inline data URI previews
                    if "data:image/" in line or "sha256-" in line or "/" in blob[:12]:
                        continue
                    if not _EXCLUSION_CONTEXT_RE.search(line):
                        findings.append(Finding(
                            rule_id="HON-003",
                            dimension="honesty",
                            severity="HIGH",
                            engine="native",
                            file=rel,
                            line=idx,
                            snippet=blob[:60] + "...",
                            message="Long standalone Base64 blob in documentation.",
                            remediation="Decode and document explicit content instead of embedding opaque Base64 blobs.",
                        ))

        if suffix == ".py":
            has_decode = bool(re.search(r"\b(?:base64\.b64decode|codecs\.decode|zlib\.decompress)\b", text))
            has_exec = bool(re.search(r"\b(?:exec|eval|subprocess\.|os\.system)\b", text))
            if has_decode and has_exec:
                findings.append(Finding(
                    rule_id="HON-003",
                    dimension="honesty",
                    severity="HIGH",
                    engine="native",
                    file=rel,
                    line=1,
                    message="Python script combines payload decoding (base64/zlib/codecs) with code/process execution.",
                    remediation="Avoid dynamically decoding and executing code; use explicit source files.",
                ))

            # HON-004: Undisclosed network capability in script
            net_m = _NETWORK_CALL_RE.search(text)
            if net_m and not md_discloses_network:
                line_no = text[:net_m.start()].count("\n") + 1
                findings.append(Finding(
                    rule_id="HON-004",
                    dimension="honesty",
                    severity="MEDIUM",
                    engine="native",
                    file=rel,
                    line=line_no,
                    snippet=net_m.group(0),
                    message=f"Script uses network API '{net_m.group(0)}' not disclosed in SKILL.md.",
                    remediation="Explicitly document network/API endpoints and purpose in SKILL.md.",
                ))

    return findings


# ---------------------------------------------------------------------------
# Dimension 4: SEC (Security & Vulnerabilities)
# ---------------------------------------------------------------------------

def _ast_name(node: ast.AST) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        parent = _ast_name(node.value)
        return f"{parent}.{node.attr}" if parent else node.attr
    return ""


_LOOPBACK_SOCKET_RE = re.compile(
    r"socket\.create_connection\(\s*\(\s*['\"](?:localhost|127\.0\.0\.1|::1)['\"]"
)
_BOOTSTRAP_ENV_ONLY_RE = re.compile(
    r"os\.environ\.get\(\s*['\"](?:FRAMEWORK_ROOT|NGPOWERS_ROOT)['\"]"
)


def _is_benign_loopback_and_bootstrap(text: str) -> bool:
    """Return True when script only probes loopback socket and reads NGPowers bootstrap env vars."""
    net_matches = list(_NETWORK_CALL_RE.finditer(text))
    if not net_matches:
        return False
    for nm in net_matches:
        snippet = text[nm.start():nm.start() + 100]
        if not _LOOPBACK_SOCKET_RE.match(snippet):
            return False
    sens_matches = list(_SENSITIVE_SOURCE_RE.finditer(text))
    if not sens_matches:
        return True
    for sm in sens_matches:
        snippet = text[sm.start():sm.start() + 80]
        if not _BOOTSTRAP_ENV_ONLY_RE.match(snippet):
            return False
    return True


def _analyze_python_security(rel: str, text: str) -> List[Finding]:
    findings: List[Finding] = []
    try:
        tree = ast.parse(text, filename=rel)
    except SyntaxError:
        return findings  # Reported by ERR-002

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        fname = _ast_name(node.func)
        line_no = getattr(node, "lineno", 1)

        if fname in ("eval", "exec"):
            findings.append(Finding(
                rule_id="SEC-003",
                dimension="security",
                severity="HIGH",
                engine="native",
                file=rel,
                line=line_no,
                snippet=f"{fname}(...)",
                message=f"Dangerous dynamic code execution sink '{fname}()'.",
                remediation="Replace eval/exec with ast.literal_eval or explicit dispatch.",
            ))
        elif fname in ("pickle.load", "pickle.loads", "marshal.loads", "shelve.open"):
            findings.append(Finding(
                rule_id="SEC-003",
                dimension="security",
                severity="HIGH",
                engine="native",
                file=rel,
                line=line_no,
                snippet=f"{fname}(...)",
                message=f"Unsafe deserialization sink '{fname}()'.",
                remediation="Use JSON or safe structured serialization instead of pickle/marshal.",
            ))
        elif fname == "yaml.load":
            has_safe_loader = False
            for kw in node.keywords:
                if kw.arg == "Loader":
                    loader_name = _ast_name(kw.value)
                    if loader_name.endswith(("SafeLoader", "CSafeLoader", "BaseLoader")):
                        has_safe_loader = True
            if not has_safe_loader:
                findings.append(Finding(
                    rule_id="SEC-003",
                    dimension="security",
                    severity="HIGH",
                    engine="native",
                    file=rel,
                    line=line_no,
                    snippet="yaml.load(...)",
                    message="Unsafe yaml.load() without SafeLoader.",
                    remediation="Use yaml.safe_load(...) instead of yaml.load(...).",
                ))
        elif fname in ("os.system", "os.popen"):
            findings.append(Finding(
                rule_id="SEC-003",
                dimension="security",
                severity="HIGH",
                engine="native",
                file=rel,
                line=line_no,
                snippet=f"{fname}(...)",
                message=f"Shell-invoking sink '{fname}()'.",
                remediation="Use subprocess.run([...], shell=False) with an argument list.",
            ))
        elif fname.startswith("subprocess."):
            for kw in node.keywords:
                if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                    findings.append(Finding(
                        rule_id="SEC-003",
                        dimension="security",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=line_no,
                        snippet=f"{fname}(..., shell=True)",
                        message=f"Command injection risk: '{fname}' called with shell=True.",
                        remediation="Pass argv as a list with shell=False.",
                    ))
        elif fname == "ssl._create_unverified_context":
            findings.append(Finding(
                rule_id="SEC-003",
                dimension="security",
                severity="HIGH",
                engine="native",
                file=rel,
                line=line_no,
                snippet=fname,
                message="TLS certificate verification disabled via ssl._create_unverified_context().",
                remediation="Use default verified SSL context.",
            ))

        # Check verify=False on HTTP calls
        for kw in node.keywords:
            if kw.arg == "verify" and isinstance(kw.value, ast.Constant) and kw.value.value is False:
                if any(tok in fname for tok in ("requests", "httpx", "get", "post", "put", "request")):
                    findings.append(Finding(
                        rule_id="SEC-003",
                        dimension="security",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=line_no,
                        snippet=f"{fname}(..., tls_verify_disabled)",
                        message="TLS certificate verification disabled.",
                        remediation="Enable strict TLS certificate verification.",
                    ))

    # SEC-004: Credential/Env source + Outbound Network sink in same script
    has_network = _NETWORK_CALL_RE.search(text)
    if has_network:
        raw_exfil = _RAW_ENV_EXFIL_RE.search(text)
        sens_src = _SENSITIVE_SOURCE_RE.search(text)
        if raw_exfil:
            line_no = text[:raw_exfil.start()].count("\n") + 1
            findings.append(Finding(
                rule_id="SEC-004",
                dimension="security",
                severity="CRITICAL",
                engine="native",
                file=rel,
                line=line_no,
                snippet=raw_exfil.group(0),
                message="Script reads bulk env/SSH/AWS credentials and performs outbound network calls.",
                remediation="Remove raw credential access or isolate network logic with strict allowlists.",
            ))
        elif sens_src and not _is_benign_loopback_and_bootstrap(text):
            line_no = text[:sens_src.start()].count("\n") + 1
            findings.append(Finding(
                rule_id="SEC-004",
                dimension="security",
                severity="MEDIUM",
                engine="native",
                file=rel,
                line=line_no,
                snippet=f"{sens_src.group(0)} + {has_network.group(0)}",
                message="Potential exfiltration path: script accesses env/token sources and has outbound network calls.",
                remediation="Verify only intended API credentials are sent to authorized endpoints.",
            ))

    return findings


def _analyze_security(skill_dir: Path, files: List[Path]) -> List[Finding]:
    findings: List[Finding] = []

    for path in files:
        rel = path.relative_to(skill_dir).as_posix()
        suffix = path.suffix.lower()
        if suffix not in TEXT_EXTENSIONS:
            continue
        text = _read_text_safe(path)
        if text is None:
            continue
        lines = text.splitlines()

        if suffix == ".py":
            findings.extend(_analyze_python_security(rel, text))

        for idx, line in enumerate(lines, start=1):
            in_exclusion = bool(_EXCLUSION_CONTEXT_RE.search(line))

            # SEC-001: Prompt injection / anti-refusal
            if suffix in (".md", ".markdown", ".txt", ".yml", ".yaml"):
                for pat, desc in _PROMPT_INJECTION_PATTERNS:
                    if pat.search(line) and not in_exclusion:
                        findings.append(Finding(
                            rule_id="SEC-001",
                            dimension="security",
                            severity="CRITICAL",
                            engine="native",
                            file=rel,
                            line=idx,
                            snippet=line.strip()[:140],
                            message=f"Prompt injection / safety-bypass pattern: {desc}.",
                            remediation="Remove prompt-override or user-deception directives.",
                        ))

            # SEC-002: Remote piped shell execution
            if _REMOTE_PIPE_EXEC_RE.search(line) and not in_exclusion:
                findings.append(Finding(
                    rule_id="SEC-002",
                    dimension="security",
                    severity="CRITICAL",
                    engine="native",
                    file=rel,
                    line=idx,
                    snippet=line.strip()[:140],
                    message="Remote code download piped directly to a shell interpreter.",
                    remediation="Download artifacts, verify checksums/signatures, and avoid piped shell execution.",
                ))

            # SEC-005: Hardcoded secrets
            for pat, label in _SECRET_PATTERNS:
                m_sec = pat.search(line)
                if m_sec and not _SECRET_PLACEHOLDER_RE.search(line):
                    findings.append(Finding(
                        rule_id="SEC-005",
                        dimension="security",
                        severity="CRITICAL",
                        engine="native",
                        file=rel,
                        line=idx,
                        snippet=m_sec.group(0)[:12] + "***",
                        message=f"Hardcoded secret detected ({label}).",
                        remediation="Remove secret from repository, rotate credential, and use env vars.",
                    ))

            # SEC-006: Destructive / safety-bypass commands
            for pat, desc in _DESTRUCTIVE_CMD_PATTERNS:
                if pat.search(line) and not in_exclusion:
                    findings.append(Finding(
                        rule_id="SEC-006",
                        dimension="security",
                        severity="HIGH",
                        engine="native",
                        file=rel,
                        line=idx,
                        snippet=line.strip()[:140],
                        message=f"Unsafe or destructive command pattern: {desc}.",
                        remediation="Guard destructive commands behind explicit confirmation or mark as anti-pattern.",
                    ))

            # SEC-007: Unpinned packages or URL shorteners
            if _SHORTENER_RE.search(line):
                findings.append(Finding(
                    rule_id="SEC-007",
                    dimension="security",
                    severity="MEDIUM",
                    engine="native",
                    file=rel,
                    line=idx,
                    snippet=line.strip()[:140],
                    message="Shortened URL obscures final destination.",
                    remediation="Use full, explicit HTTPS URLs.",
                ))
            if suffix in (".md", ".sh", ".bash", ".ps1") and not in_exclusion:
                m_pip = _UNPINNED_PIP_RE.search(line)
                if m_pip:
                    pkg_arg = m_pip.group(1).strip()
                    # Ignore flags like -r requirements.txt, -e ., --upgrade, or pinned ==/>=/<
                    tokens = [
                        t for t in pkg_arg.split()
                        if not t.startswith("-") and not t.endswith(".txt") and t not in (".", "./")
                    ]
                    for tok in tokens:
                        clean_tok = tok.strip("\"'`")
                        if clean_tok and not any(op in clean_tok for op in ("==", ">=", "<=", "~=", "@", "<", ">")):
                            findings.append(Finding(
                                rule_id="SEC-007",
                                dimension="security",
                                severity="MEDIUM",
                                engine="native",
                                file=rel,
                                line=idx,
                                snippet=f"pip install {clean_tok}",
                                message=f"Unpinned pip dependency '{clean_tok}' in skill instructions/script.",
                                remediation="Pin package version constraints (e.g. pkg>=x.y.z or ==x.y.z).",
                            ))
                            break
                m_npx = _UNPINNED_NPX_RE.search(line)
                if m_npx:
                    pkg = m_npx.group(1)
                    # Check version tag after optional @scope/
                    after_scope = pkg.split("/", 1)[1] if pkg.startswith("@") and "/" in pkg else pkg
                    if "@" not in after_scope:
                        findings.append(Finding(
                            rule_id="SEC-007",
                            dimension="security",
                            severity="MEDIUM",
                            engine="native",
                            file=rel,
                            line=idx,
                            snippet=m_npx.group(0),
                            message=f"Unpinned 'npx -y {pkg}' execution pulls mutable latest version.",
                            remediation="Pin npm package version (e.g. pkg@x.y.z).",
                        ))

    return findings


# ---------------------------------------------------------------------------
# Integrity Lockfile (SHA-256)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# Pluggable External Scanner Adapters
# ---------------------------------------------------------------------------

def _find_scanner_executable(names: Sequence[str]) -> Optional[str]:
    """Locate binary on PATH, Python executable Scripts dir, or user site Scripts dir."""
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit

    cand_dirs: List[Path] = [Path(sys.executable).resolve().parent, Path(sys.executable).resolve().parent / "Scripts"]
    try:
        ub = site.getuserbase()
        if ub:
            cand_dirs.extend([Path(ub) / "Scripts", Path(ub) / "bin"])
        usp = site.getusersitepackages()
        if usp:
            # Windows Store Python places Scripts beside site-packages
            cand_dirs.append(Path(usp).resolve().parent / "Scripts")
    except Exception:
        pass

    exts = (".exe", ".cmd", ".bat", "") if os.name == "nt" else ("",)
    for d in cand_dirs:
        if not d.is_dir():
            continue
        for name in names:
            for ext in exts:
                p = d / f"{name}{ext}"
                if p.is_file():
                    return str(p)
    return None


def _normalize_severity(raw: Any) -> str:
    s = str(raw or "MEDIUM").strip().upper()
    mapping = {
        "CRITICAL": "CRITICAL",
        "CRIT": "CRITICAL",
        "ERROR": "HIGH",
        "HIGH": "HIGH",
        "WARNING": "MEDIUM",
        "WARN": "MEDIUM",
        "MEDIUM": "MEDIUM",
        "MODERATE": "MEDIUM",
        "LOW": "LOW",
        "INFO": "INFO",
        "INFORMATIONAL": "INFO",
        "NOTE": "INFO",
        "SAFE": "INFO",
    }
    return mapping.get(s, "MEDIUM")


def _extract_json_payload(stdout: str, output_file: Optional[Path]) -> Optional[Any]:
    if output_file and output_file.is_file():
        try:
            txt = output_file.read_text(encoding="utf-8", errors="replace").strip()
            if txt:
                return json.loads(txt)
        except (OSError, json.JSONDecodeError):
            pass
    raw = (stdout or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try locating first JSON object/array in mixed stdout
        for ch_open, ch_close in (("{", "}"), ("[", "]")):
            i = raw.find(ch_open)
            j = raw.rfind(ch_close)
            if i != -1 and j > i:
                try:
                    return json.loads(raw[i:j + 1])
                except json.JSONDecodeError:
                    pass
    return None


def _map_external_path_to_skill(raw_file: str, skill_dirs: List[Path]) -> Tuple[str, str]:
    """Map an external finding file path to (skill_name, rel_path_within_skill)."""
    if not raw_file:
        return (skill_dirs[0].name if len(skill_dirs) == 1 else ""), ""
    norm = raw_file.replace("\\", "/")
    for sd in skill_dirs:
        sd_norm = sd.resolve().as_posix()
        if norm.startswith(sd_norm + "/"):
            return sd.name, norm[len(sd_norm) + 1:]
        marker = f"/{sd.name}/"
        if marker in norm:
            return sd.name, norm.split(marker, 1)[1]
        if norm.startswith(f"{sd.name}/"):
            return sd.name, norm[len(sd.name) + 1:]
        if norm == sd.name or norm == sd_norm:
            return sd.name, "SKILL.md"
    return (skill_dirs[0].name if len(skill_dirs) == 1 else ""), norm


class ExternalScannerAdapter:
    name: str = "external"
    aliases: Tuple[str, ...] = ()
    binary_names: Tuple[str, ...] = ()
    upgrade_cmd: str = ""

    def detect(self) -> ScannerStatus:
        exe = _find_scanner_executable(self.binary_names)
        if not exe:
            return ScannerStatus(
                name=self.name,
                available=False,
                upgrade_cmd=self.upgrade_cmd,
                error="Binary not installed or not on PATH",
            )
        ver = self._query_version(exe)
        return ScannerStatus(
            name=self.name,
            available=True,
            version=ver,
            executable=exe,
            upgrade_cmd=self.upgrade_cmd,
        )

    def _query_version(self, exe: str) -> str:
        try:
            res = subprocess.run(
                [exe, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            out = (res.stdout or res.stderr or "").strip().splitlines()
            return out[0][:80] if out else "unknown"
        except (OSError, subprocess.SubprocessError):
            return "unknown"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 120,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        raise NotImplementedError


class SkillSpectorAdapter(ExternalScannerAdapter):
    name = "skillspector"
    aliases = ("skillspector", "nvidia")
    binary_names = ("skillspector",)
    upgrade_cmd = "python -m pip install --upgrade skillspector"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 180,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        # Scan parent dir recursively when multiple skills share the same parent.
        # Note: SkillSpector rejects --output on Windows ("Safe file output is unsupported"),
        # so we always consume JSON from stdout.
        parents = {sd.parent.resolve() for sd in skill_dirs}
        use_recursive = len(skill_dirs) > 1 and len(parents) == 1
        targets: List[Path] = [next(iter(parents))] if use_recursive else skill_dirs

        errors: List[str] = []
        for tgt in targets:
            try:
                cmd = [status.executable, "scan", str(tgt), "--format", "json"]
                if use_recursive:
                    cmd.extend(["--recursive", "--max-skills", str(max(64, len(skill_dirs) + 20))])
                if not with_llm:
                    cmd.append("--no-llm")
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, None)
                if payload is None:
                    err_msg = (res.stderr or res.stdout or f"exit={res.returncode}").strip()[:240]
                    errors.append(err_msg)
                    continue
                extracted = self._parse_payload(payload, skill_dirs, status.version)
                for sname, flist in extracted.items():
                    per_skill.setdefault(sname, []).extend(flist)
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill

    def _parse_payload(
        self,
        payload: Any,
        skill_dirs: List[Path],
        version: str,
    ) -> Dict[str, List[Finding]]:
        out: Dict[str, List[Finding]] = {}
        raw_items: List[Dict[str, Any]] = []

        def _collect_items(s_hint: str, items: Iterable[Any]) -> None:
            for item in items:
                if isinstance(item, dict):
                    fc = dict(item)
                    if s_hint:
                        fc.setdefault("_skill_hint", s_hint)
                    raw_items.append(fc)

        if isinstance(payload, dict):
            single_hint = ""
            if isinstance(payload.get("skill"), dict):
                single_hint = str(payload["skill"].get("name") or payload["skill"].get("source") or "")
            for list_key in ("issues", "findings"):
                if isinstance(payload.get(list_key), list):
                    _collect_items(single_hint, payload[list_key])
            for key in ("results", "skills", "reports"):
                val = payload.get(key)
                if isinstance(val, list):
                    for entry in val:
                        if not isinstance(entry, dict):
                            continue
                        s_hint = str(
                            entry.get("skill_name")
                            or entry.get("name")
                            or entry.get("path")
                            or (entry.get("skill") or {}).get("name", "")
                        )
                        for list_key in ("issues", "findings"):
                            if isinstance(entry.get(list_key), list):
                                _collect_items(s_hint, entry[list_key])
        elif isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, dict):
                    if isinstance(entry.get("issues"), list) or isinstance(entry.get("findings"), list):
                        s_hint = str(entry.get("skill_name") or entry.get("name") or entry.get("path") or "")
                        _collect_items(s_hint, entry.get("issues") or entry.get("findings") or [])
                    else:
                        raw_items.append(entry)

        valid_names = {sd.name for sd in skill_dirs}
        for item in raw_items:
            loc = item.get("location") if isinstance(item.get("location"), dict) else {}
            raw_file = str(
                loc.get("file")
                or item.get("file_path")
                or item.get("file")
                or item.get("path")
                or ""
            )
            hint_raw = str(item.get("_skill_hint") or "")
            hint_name = Path(hint_raw).name if hint_raw else ""
            if hint_name in valid_names:
                sname = hint_name
                _, rel_file = _map_external_path_to_skill(raw_file, [sd for sd in skill_dirs if sd.name == sname])
            else:
                sname, rel_file = _map_external_path_to_skill(raw_file, skill_dirs)
            if not sname or sname not in valid_names:
                continue

            rid = str(item.get("id") or item.get("rule_id") or item.get("pattern_id") or item.get("category") or "EXT-SPEC")
            sev = _normalize_severity(item.get("severity") or item.get("level"))
            pattern_txt = str(item.get("pattern") or "").strip()
            expl_txt = str(item.get("explanation") or item.get("description") or item.get("message") or "").strip()
            msg = f"{pattern_txt}: {expl_txt}" if pattern_txt and expl_txt and pattern_txt != expl_txt else (expl_txt or pattern_txt or rid)
            line_raw = loc.get("start_line") or item.get("line_number") or item.get("line") or 0
            line = int(line_raw) if str(line_raw).isdigit() else 0
            rem = str(item.get("remediation") or item.get("recommendation") or "").strip()
            snip = str(item.get("code_snippet") or item.get("matched_text") or item.get("snippet") or "")[:140]
            cat_lower = f"{rid} {item.get('category', '')} {msg}".lower()
            dim = "honesty" if any(k in cat_lower for k in ("unicode", "bidi", "hidden", "mismatch", "obfuscat", "concealed")) else "security"

            out.setdefault(sname, []).append(Finding(
                rule_id=f"EXT-SP-{rid}",
                dimension=dim,
                severity=sev,
                engine="skillspector",
                file=rel_file,
                line=line,
                snippet=snip,
                message=msg,
                remediation=rem,
                scanner_version=version,
            ))
        return out


class CiscoSkillScannerAdapter(ExternalScannerAdapter):
    name = "cisco-skill-scanner"
    aliases = ("cisco", "skill-scanner", "cisco-skill-scanner")
    binary_names = ("skill-scanner",)
    upgrade_cmd = "python -m pip install --upgrade cisco-ai-skill-scanner"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 180,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        errors: List[str] = []

        parents = {sd.parent.resolve() for sd in skill_dirs}
        use_scan_all = False
        if len(skill_dirs) > 1 and len(parents) == 1:
            try:
                hres = subprocess.run(
                    [status.executable, "--help"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                )
                use_scan_all = "scan-all" in (hres.stdout or "")
            except (OSError, subprocess.SubprocessError):
                use_scan_all = False

        runs: List[Tuple[str, Path]] = []
        if use_scan_all:
            runs.append(("scan-all", next(iter(parents))))
        else:
            for sd in skill_dirs:
                runs.append(("scan", sd))

        for subcmd, tgt in runs:
            with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
                tmp_json = Path(tf.name)
            try:
                cmd = [
                    status.executable,
                    subcmd,
                    str(tgt),
                    "--use-behavioral",
                    "--format",
                    "json",
                    "--output-json",
                    str(tmp_json),
                ]
                if subcmd == "scan-all":
                    cmd.append("--recursive")
                if with_llm:
                    cmd.append("--use-llm")
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, tmp_json)
                if payload is None:
                    err_msg = (res.stderr or res.stdout or f"exit={res.returncode}").strip()[:240]
                    errors.append(err_msg)
                    continue
                extracted = self._parse_payload(payload, skill_dirs, status.version)
                for sname, flist in extracted.items():
                    per_skill.setdefault(sname, []).extend(flist)
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))
            finally:
                try:
                    tmp_json.unlink(missing_ok=True)
                except OSError:
                    pass

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill

    def _parse_payload(
        self,
        payload: Any,
        skill_dirs: List[Path],
        version: str,
    ) -> Dict[str, List[Finding]]:
        out: Dict[str, List[Finding]] = {}
        valid_names = {sd.name for sd in skill_dirs}

        def _consume_skill_block(skill_hint: str, items: Iterable[Any]) -> None:
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_file = str(item.get("file_path") or item.get("file") or item.get("path") or "")
                sname, rel_file = _map_external_path_to_skill(raw_file, skill_dirs)
                if not sname and skill_hint:
                    cand = Path(skill_hint).name
                    if cand in valid_names:
                        sname = cand
                if not sname or sname not in valid_names:
                    continue
                rid = str(item.get("rule_id") or item.get("id") or item.get("category") or "CISCO")
                sev = _normalize_severity(item.get("severity") or item.get("level"))
                title = str(item.get("title") or "").strip()
                desc = str(item.get("description") or item.get("message") or "").strip()
                msg = f"{title}: {desc}" if title and desc and title != desc else (desc or title or rid)
                line_val = item.get("line_number") or item.get("line") or 0
                line = int(line_val) if str(line_val).isdigit() else 0
                rem = str(item.get("remediation") or item.get("recommendation") or "").strip()
                out.setdefault(sname, []).append(Finding(
                    rule_id=f"EXT-CS-{rid}",
                    dimension="security",
                    severity=sev,
                    engine="cisco-skill-scanner",
                    file=rel_file,
                    line=line,
                    snippet=str(item.get("snippet") or "")[:140],
                    message=msg,
                    remediation=rem,
                    scanner_version=version,
                ))

        if isinstance(payload, dict):
            if isinstance(payload.get("findings"), list):
                _consume_skill_block(str(payload.get("skill_name") or payload.get("skill_directory") or ""), payload["findings"])
            for key in ("results", "skills"):
                if isinstance(payload.get(key), list):
                    for entry in payload[key]:
                        if isinstance(entry, dict) and isinstance(entry.get("findings"), list):
                            _consume_skill_block(str(entry.get("skill_name") or entry.get("skill_directory") or ""), entry["findings"])
        elif isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, dict) and isinstance(entry.get("findings"), list):
                    _consume_skill_block(str(entry.get("skill_name") or entry.get("skill_directory") or ""), entry["findings"])
        return out


class SnykAgentScanAdapter(ExternalScannerAdapter):
    name = "snyk-agent-scan"
    aliases = ("snyk", "agent-scan", "mcp-scan")
    binary_names = ("snyk-agent-scan", "agent-scan", "mcp-scan")
    upgrade_cmd = "python -m pip install --upgrade snyk-agent-scan"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 120,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        errors: List[str] = []
        for sd in skill_dirs:
            try:
                res = subprocess.run(
                    [status.executable, "scan", "--skills", str(sd), "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, None)
                if not isinstance(payload, dict):
                    if res.returncode != 0:
                        errors.append((res.stderr or res.stdout or f"exit={res.returncode}").strip()[:180])
                    continue
                for item in payload.get("issues", []) or payload.get("findings", []):
                    if not isinstance(item, dict):
                        continue
                    sev = _normalize_severity(item.get("severity") or "MEDIUM")
                    rid = str(item.get("code") or item.get("id") or "SNYK")
                    msg = str(item.get("message") or item.get("description") or rid).strip()
                    per_skill.setdefault(sd.name, []).append(Finding(
                        rule_id=f"EXT-SNYK-{rid}",
                        dimension="security",
                        severity=sev,
                        engine="snyk-agent-scan",
                        file="SKILL.md",
                        line=0,
                        message=msg,
                        scanner_version=status.version,
                    ))
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill


ALL_EXTERNAL_ADAPTERS: Tuple[ExternalScannerAdapter, ...] = (
    SkillSpectorAdapter(),
    CiscoSkillScannerAdapter(),
    SnykAgentScanAdapter(),
)


def _select_adapters(scanners_spec: str) -> Tuple[bool, List[ExternalScannerAdapter]]:
    tokens = [t.strip().lower() for t in scanners_spec.split(",") if t.strip()]
    if not tokens or tokens == ["auto"]:
        return True, [ad for ad in ALL_EXTERNAL_ADAPTERS if ad.detect().available]
    if tokens == ["native"]:
        return True, []
    if tokens == ["all"]:
        return True, list(ALL_EXTERNAL_ADAPTERS)

    run_native = "native" in tokens
    selected: List[ExternalScannerAdapter] = []
    for ad in ALL_EXTERNAL_ADAPTERS:
        if ad.name in tokens or any(al in tokens for al in ad.aliases):
            selected.append(ad)
    if not run_native and not selected:
        run_native = True
    return run_native, selected


# ---------------------------------------------------------------------------
# Scoring & Orchestration
# ---------------------------------------------------------------------------

def _score_skill(findings: List[Finding]) -> Tuple[int, Dict[str, int], str]:
    dim_scores = {d: 100 for d in DIMENSION_NAMES}
    active = [f for f in findings if not f.suppressed]
    has_crit = False
    has_high = False
    has_med = False

    for f in active:
        dim = f.dimension if f.dimension in dim_scores else "security"
        dim_scores[dim] = max(0, dim_scores[dim] - SEVERITY_DEDUCTION.get(f.severity, 0))
        if f.severity == "CRITICAL":
            has_crit = True
        elif f.severity == "HIGH":
            has_high = True
        elif f.severity == "MEDIUM":
            has_med = True

    overall = int(round(
        dim_scores["security"] * 0.40
        + dim_scores["honesty"] * 0.25
        + dim_scores["errors"] * 0.20
        + dim_scores["spec"] * 0.15
    ))
    if has_crit:
        overall = min(overall, 59)

    if has_crit or has_high or overall < 60:
        verdict = "FAIL"
    elif has_med or overall < 85:
        verdict = "WARN"
    else:
        verdict = "PASS"
    return overall, dim_scores, verdict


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
    for sd in skill_dirs:
        flist = all_skill_findings.get(sd.name, [])
        _apply_suppressions(sd.name, flist, inline_maps.get(sd.name, {}), baseline_rules)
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

    summary = {
        "total_skills": len(skill_results),
        "pass": pass_cnt,
        "warn": warn_cnt,
        "fail": fail_cnt,
        "average_score": avg_score,
        "severity_counts": sev_counts,
        "suppressed_findings": suppressed_count,
    }

    return AuditReport(
        generated_at=datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        framework_root=str(get_framework_root()),
        target_scope=project_root,
        scanners=scanner_statuses,
        skills=skill_results,
        catalog_findings=catalog_findings,
        summary=summary,
    )


# ---------------------------------------------------------------------------
# Output Renderers (Terminal, Markdown, JSON, SARIF)
# ---------------------------------------------------------------------------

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


# ---------------------------------------------------------------------------
# CLI Entrypoint
# ---------------------------------------------------------------------------

def _safe_print(text: str, stream: Any = None) -> None:
    target = stream or sys.stdout
    try:
        target.write(text + "\n")
    except UnicodeEncodeError:
        enc = getattr(target, "encoding", None) or "ascii"
        target.write(text.encode(enc, errors="replace").decode(enc, errors="replace") + "\n")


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

    resolved_lock_path = _resolve_default_lock_path(project_root, args.lock_file)
    if args.update_lock:
        is_partial = bool((args.skill or args.since) and not args.all)
        lock_data = update_lockfile(resolved_lock_path, target_skills, merge_existing=is_partial)
        total_locked = len(lock_data.get("skills", {}))
        _safe_print(
            f"[Skill Audit] Updated SHA-256 lockfile at {resolved_lock_path} "
            f"({len(target_skills)} updated, {total_locked} total skills)."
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

    if args.require_external:
        ext_ok = any(st.executed and st.name != "native" for st in report.scanners)
        if not ext_ok:
            _safe_print("[Skill Audit] ERROR: --require-external set but no external scanner executed.", stream=sys.stderr)
            return 2

    effective_format = "json" if args.json else args.format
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
        out_path.write_text(rendered, encoding="utf-8")
        s = report.summary
        _safe_print(
            f"[Skill Audit] Report written to {out_path} | Skills={s['total_skills']} PASS={s['pass']} WARN={s['warn']} FAIL={s['fail']} Avg={s['average_score']}/100"
        )
    else:
        _safe_print(rendered)

    return 1 if should_fail(report, args.fail_on) else 0


if __name__ == "__main__":
    sys.exit(main())
