"""Deterministic skill audit dataclasses, regex rules, dimension analyzers (SPEC/ERR/HON/SEC), and scoring."""

from __future__ import annotations

import ast
import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set, Tuple
from urllib.parse import unquote

import yaml

from ngpowers.core.config import discover_split_workspace_roots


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

_ALLOWED_SKILL_SUBDIRS = frozenset({"references", "scripts", "assets"})

DEFAULT_MAX_SKILL_FILE_BYTES = 10 * 1024 * 1024  # 10 MB

_FRONTMATTER_RE = re.compile(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", re.DOTALL)

_KEBAB_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")

_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)]+)\)")

_FILE_URI_RE = re.compile(r"file:///([^\s\)#>\"'`]+)")

_INLINE_PATH_RE = re.compile(r"`((?:\./)?(?:references|scripts|templates|rules|assets)/[A-Za-z0-9._/\-]+)`")

_NONPORTABLE_SKILL_PATH_RE = re.compile(
    r"(?:^|[\s`('\"])(\.(?:ngpowers|agents)/skills/[a-z0-9][a-z0-9\-]*/[A-Za-z0-9._/\-]+)"
)

_GO_UNSAFE_LISTEN_RE = re.compile(r"\bhttp\.ListenAndServe(?:TLS)?\s*\(")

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

def _is_ignored_path(rel_parts: Sequence[str]) -> bool:
    return any(part in SKIP_WALK_DIRS or part.endswith(".egg-info") for part in rel_parts)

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

def resolve_baseline_path(baseline_path: Optional[str], project_root: str) -> Optional[Path]:
    """Resolve baseline YAML path from explicit arg or project defaults."""
    if baseline_path:
        cand = Path(baseline_path)
        if not cand.is_absolute():
            cand = Path(project_root) / cand
        return cand if cand.is_file() else None
    for rel_cand in (
        os.path.join(".ngpowers", "skill-audit-baseline.yml"),
        os.path.join("skills", "skill-audit-baseline.yml"),
    ):
        default_cand = Path(project_root) / rel_cand
        if default_cand.is_file():
            return default_cand
    return None


def load_baseline(baseline_path: Optional[str], project_root: str) -> List[Dict[str, str]]:
    """Load suppressions from baseline YAML if available."""
    cand = resolve_baseline_path(baseline_path, project_root)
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
    matched_baseline_indices: Optional[Set[int]] = None,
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
        for idx, br in enumerate(baseline_rules):
            if br["skill"] not in ("*", skill_name):
                continue
            if br["rule_id"] not in ("*", f.rule_id.upper()):
                continue
            if br["path"] not in ("*", rel) and not rel.endswith(br["path"]):
                continue
            f.suppressed = True
            f.suppression_reason = br["reason"]
            if matched_baseline_indices is not None:
                matched_baseline_indices.add(idx)
            break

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

    for child in sorted(skill_dir.iterdir()):
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name in SKIP_WALK_DIRS or child.name.endswith(".egg-info"):
            continue
        if child.name not in _ALLOWED_SKILL_SUBDIRS:
            findings.append(Finding(
                rule_id="SPEC-012",
                dimension="spec",
                severity="LOW",
                engine="native",
                file=f"{child.name}/",
                line=1,
                message=f"Non-standard skill subdirectory '{child.name}/' (expected only references/, scripts/, or assets/).",
                remediation="Move documentation/examples into references/ or static templates into assets/.",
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
                if not _EXCLUSION_CONTEXT_RE.search(line):
                    for npm in _NONPORTABLE_SKILL_PATH_RE.finditer(line):
                        bad_ref = npm.group(1)
                        findings.append(Finding(
                            rule_id="ERR-006",
                            dimension="errors",
                            severity="MEDIUM",
                            engine="native",
                            file=rel,
                            line=idx,
                            snippet=bad_ref,
                            message=f"Non-portable installed skill file path '{bad_ref}'.",
                            remediation="Use a skill-relative Markdown link (e.g. ./references/...).",
                        ))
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

            # SEC-008: Unsafe bare Go http.ListenAndServe/ListenAndServeTLS without timeouts
            if suffix in (".md", ".markdown", ".go") and _GO_UNSAFE_LISTEN_RE.search(line) and not in_exclusion:
                findings.append(Finding(
                    rule_id="SEC-008",
                    dimension="security",
                    severity="MEDIUM",
                    engine="native",
                    file=rel,
                    line=idx,
                    snippet=line.strip()[:140],
                    message="Unsafe bare Go http.ListenAndServe/ListenAndServeTLS without timeouts (GO-SEC-10 / gosec G114).",
                    remediation="Use an explicit &http.Server with ReadHeaderTimeout, ReadTimeout, WriteTimeout, and IdleTimeout.",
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
