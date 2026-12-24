#!/usr/bin/env python3
"""
traceability_engine.py - Traceability Matrix & Spec Drift Verification Engine.
Parses Delta SDD and baseline specs (Given/When/Then), scans polyglot test suites
(Playwright TypeScript/JavaScript, Go, PyTest), and builds an end-to-end traceability matrix.
"""

import os
import sys
import re
import json
import yaml
import hashlib
import argparse
from typing import Dict, List, Optional, Set, Tuple, Any
from dataclasses import dataclass, field, asdict

# Windows console encoding safety
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

# Adjust paths to import local modules if needed
_script_dir = os.path.dirname(os.path.abspath(__file__))

try:
    from ngpowers.core.config import (
        AGENT_ENV_DIRS,
        get_component_test_roots,
        get_external_test_roots,
        get_project_root,
        load_config,
    )
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".codex", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })
    def get_project_root() -> str:
        curr = os.path.abspath(os.getcwd())
        while curr != os.path.dirname(curr):
            if any(os.path.exists(os.path.join(curr, marker)) for marker in [".ngpowers", ".agents", ".git"]):
                return curr
            curr = os.path.dirname(curr)
        return os.path.abspath(os.getcwd())

    def load_config(root=None):
        return {}

    def get_external_test_roots(project_root=None):
        return []

    def get_component_test_roots(project_root=None, components=None):
        return []


def _safe_rel_path(file_path: str, project_root: str) -> str:
    try:
        return os.path.relpath(file_path, project_root).replace("\\", "/")
    except ValueError:
        return os.path.abspath(file_path).replace("\\", "/")


# ----------------------------------------------------------------------
# Domain Data Classes
# ----------------------------------------------------------------------

@dataclass
class Scenario:
    scenario_id: str
    spec_id: str
    title: str
    spec_file: str
    test_type: str = "UNSPECIFIED"  # E2E | Integration | Unit | API | Component | UNSPECIFIED
    status: str = "ACTIVE"  # ADDED | MODIFIED | REMOVED | DEPRECATED | ACTIVE
    revision: str = "1.0.0"
    steps: List[str] = field(default_factory=list)
    content_hash: str = ""
    service: Optional[str] = None
    capability: Optional[str] = None
    action: str = "new"  # new | extend | regression | push_down
    target_test: Optional[str] = None
    direct_services: List[str] = field(default_factory=list)
    transitive_services: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class TestReference:
    scenario_id: str
    file_path: str
    test_name: str
    line_number: int
    spec_id: Optional[str] = None
    revision: Optional[str] = None
    framework: str = "generic"
    assertions_count: int = 0
    test_tier: str = "unspecified"  # e2e | unit | local | custom | unspecified
    component: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class MatrixItem:
    scenario_id: str
    spec_id: str
    title: str
    status: str  # COVERED | DRIFT_WARNING | TAUTOLOGY_WARNING | UNCOVERED | REMOVED_COVERED | DEPRECATED_COVERED
    spec_status: str  # ADDED | MODIFIED | REMOVED | DEPRECATED | ACTIVE
    test_type: str
    spec_file: str
    spec_revision: str
    tests: List[TestReference] = field(default_factory=list)
    reasons: List[str] = field(default_factory=list)
    service: Optional[str] = None
    capability: Optional[str] = None
    action: str = "new"  # new | extend | regression | push_down
    target_test: Optional[str] = None
    assertions_count: int = 0
    direct_services: List[str] = field(default_factory=list)
    transitive_services: List[str] = field(default_factory=list)
    coverage_kind: str = "DIRECT"

    def to_dict(self) -> Dict[str, Any]:
        return {
            "scenario_id": self.scenario_id,
            "spec_id": self.spec_id,
            "title": self.title,
            "status": self.status,
            "spec_status": self.spec_status,
            "test_type": self.test_type,
            "spec_file": self.spec_file,
            "spec_revision": self.spec_revision,
            "service": self.service,
            "capability": self.capability,
            "action": self.action,
            "target_test": self.target_test,
            "assertions_count": self.assertions_count,
            "direct_services": self.direct_services,
            "transitive_services": self.transitive_services,
            "coverage_kind": self.coverage_kind,
            "tests": [t.to_dict() for t in self.tests],
            "reasons": self.reasons,
        }


@dataclass
class MatrixReport:
    summary: Dict[str, Any]
    items: List[MatrixItem] = field(default_factory=list)
    orphan_tests: List[TestReference] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "summary": self.summary,
            "matrix": [item.to_dict() for item in self.items],
            "orphan_tests": [t.to_dict() for t in self.orphan_tests],
        }


# ----------------------------------------------------------------------
# Spec Parser
# ----------------------------------------------------------------------

class SpecParser:
    """Parses YAML metadata and Given/When/Then scenarios from Markdown specs."""

    SCENARIO_HEADER_RE = re.compile(
        r"^###\s*\[(?P<id>[A-Z0-9_\-]+)\]\s*(?P<title>.*?)(?:\[(?P<status>ADDED|MODIFIED|REMOVED|DELETED|DEPRECATED|ACTIVE|ADD|MOD|REM|DEL|DEP)\])?\s*$",
        re.MULTILINE
    )

    SCENARIO_BULLET_RE = re.compile(
        r"^\s*[-*]\s*\*\*\[(?P<id>[A-Z0-9_\-]+)\]\s*(?P<title>[^*\n]+?)\*\*:?\s*(?:\[(?P<status>ADDED|MODIFIED|REMOVED|DELETED|DEPRECATED|ACTIVE|ADD|MOD|REM|DEL|DEP)\])?\s*$",
        re.MULTILINE
    )

    DIFF_LINE_RE = re.compile(
        r"^-\s*\*{0,2}\[(?P<action>ADD|MOD|REM|DEL|DEP|ADDED|MODIFIED|REMOVED|DELETED|DEPRECATED)\]\*{0,2}\s*`?(?P<id>[A-Z0-9_\-]+)`?:\s*(?P<desc>.*)$",
        re.MULTILINE
    )

    GWT_STEP_RE = re.compile(
        r"^\s*[-*]\s*\*\*(?P<keyword>Given|When|Then|And):?\*\*:?\s*(?P<text>.*)$",
        re.IGNORECASE
    )

    TYPE_RE = re.compile(r"^\s*[-*]\s*\*\*Type:?\*\*:?\s*(?P<type>.*)$", re.IGNORECASE)
    REV_RE = re.compile(r"^\s*[-*]\s*\*\*Revision:?\*\*:?\s*(?P<rev>.*)$", re.IGNORECASE)
    ACTION_RE = re.compile(r"^\s*[-*]\s*\*\*Action:?\*\*:?\s*(?P<action>.*)$", re.IGNORECASE)
    TARGET_RE = re.compile(r"^\s*[-*]\s*\*\*Target:?\*\*:?\s*(?P<target>.*)$", re.IGNORECASE)
    SCOPE_RE = re.compile(r"^\s*[-*]\s*\*\*Scope:?\*\*:?\s*(?P<scope>.*)$", re.IGNORECASE)
    PLACEMENT_ROW_RE = re.compile(
        r"^\|\s*`?(?P<id>SCN-[A-Z0-9_\-]+)`?\s*\|\s*`?(?P<layer>[^|`]+)`?\s*\|\s*`?(?P<action>[^|`]+)`?\s*\|\s*`?(?P<target>[^|`]+)`?\s*\|(?P<rest>.*)$",
        re.MULTILINE | re.IGNORECASE,
    )
    VALID_ACTIONS = frozenset({"new", "extend", "regression", "push_down"})

    @staticmethod
    def _parse_service_scope(text: str) -> Tuple[List[str], List[str]]:
        direct: List[str] = []
        transitive: List[str] = []
        clean = (text or "").replace("`", "")
        for m in re.finditer(
            r"\b(DIRECT|TRANSITIVE)\s*:\s*(.*?)(?=\b(?:DIRECT|TRANSITIVE)\s*:|$)",
            clean,
            re.IGNORECASE,
        ):
            kind = m.group(1).upper()
            tokens = [tok.strip(" ,;|") for tok in m.group(2).split(",") if tok.strip(" ,;|")]
            target_list = direct if kind == "DIRECT" else transitive
            for tok in tokens:
                if tok and tok not in target_list:
                    target_list.append(tok)
        return direct, transitive

    @staticmethod
    def parse_frontmatter(content: str) -> tuple[Dict[str, Any], str]:
        """Extracts YAML frontmatter if present."""
        if content.startswith("---"):
            parts = content.split("---", 2)
            if len(parts) >= 3:
                raw_yaml = parts[1].strip()
                body = parts[2]
                try:
                    metadata = yaml.safe_load(raw_yaml) or {}
                    return metadata, body
                except Exception:
                    pass
        return {}, content

    @classmethod
    def parse_spec_file(cls, file_path: str, project_root: str) -> List[Scenario]:
        rel_path = _safe_rel_path(file_path, project_root)
        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                content = f.read()
        except Exception:
            return []

        metadata, body = cls.parse_frontmatter(content)
        spec_id = metadata.get("id") or os.path.splitext(os.path.basename(file_path))[0].upper()
        global_rev = str(metadata.get("version", "1.0.0"))
        service = metadata.get("service")
        capability = metadata.get("capability")

        # 1. Parse diff table in Section 1 if present
        diff_statuses: Dict[str, str] = {}
        for m in cls.DIFF_LINE_RE.finditer(body):
            act = m.group("action").upper()
            scn_id = m.group("id").strip()
            if act in ("ADD", "ADDED"):
                diff_statuses[scn_id] = "ADDED"
            elif act in ("MOD", "MODIFIED"):
                diff_statuses[scn_id] = "MODIFIED"
            elif act in ("REM", "REMOVED", "DEL", "DELETED"):
                diff_statuses[scn_id] = "REMOVED"
            elif act in ("DEP", "DEPRECATED"):
                diff_statuses[scn_id] = "DEPRECATED"

        # 2. Parse section-level delta markers (e.g. `## [ADDED] Scenarios`)
        is_delta_doc = file_path.endswith(".delta.md") or str(metadata.get("type", "")).lower() == "delta_spec"
        section_ops: List[Tuple[int, Optional[str]]] = []
        for hm in re.finditer(r"^##\s+([^\n]+)$", body, re.MULTILINE):
            htxt = hm.group(1).upper()
            op: Optional[str] = None
            if "[ADDED]" in htxt or "[ADD]" in htxt:
                op = "ADDED"
            elif "[MODIFIED]" in htxt or "[MOD]" in htxt:
                op = "MODIFIED"
            elif "[REMOVED]" in htxt or "[REM]" in htxt or "[DELETED]" in htxt or "[DEL]" in htxt:
                op = "REMOVED"
            elif "[DEPRECATED]" in htxt or "[DEP]" in htxt:
                op = "DEPRECATED"
            section_ops.append((hm.start(), op))

        def _enclosing_section_op(pos: int) -> Optional[str]:
            found = None
            for hpos, hop in section_ops:
                if hpos < pos:
                    found = hop
                else:
                    break
            return found

        # 2b. Parse Test Placement table rows if present (SCN-ID | Layer | Action | Target | ...)
        placement_map: Dict[str, Tuple[str, str, Optional[str], List[str], List[str]]] = {}
        for pm in cls.PLACEMENT_ROW_RE.finditer(body):
            p_id = pm.group("id").strip()
            p_layer = pm.group("layer").strip()
            p_act = pm.group("action").strip().lower().replace("-", "_")
            p_tgt = pm.group("target").strip().strip("`")
            p_direct, p_trans = cls._parse_service_scope(pm.group("rest") or "")
            placement_map[p_id] = (
                p_layer,
                p_act if p_act in cls.VALID_ACTIONS else "new",
                p_tgt if p_tgt and p_tgt not in ("—", "-") else None,
                p_direct,
                p_trans,
            )

        # 3. Parse scenarios (heading ### [SCN-...] and bullet * **[SCN-...]...**)
        scenarios: List[Scenario] = []
        raw_matches = list(cls.SCENARIO_HEADER_RE.finditer(body)) + list(cls.SCENARIO_BULLET_RE.finditer(body))
        matches = sorted(raw_matches, key=lambda m: m.start())

        for i, match in enumerate(matches):
            scn_id = match.group("id").strip()
            title = match.group("title").rstrip(":").strip()
            status_tag = (match.group("status") or "").upper()
            if not status_tag:
                inline_status = re.search(
                    r"\[(ADDED|MODIFIED|REMOVED|DELETED|DEPRECATED|ACTIVE|ADD|MOD|REM|DEL|DEP)\]\s*$",
                    title,
                    re.IGNORECASE,
                )
                if inline_status:
                    status_tag = inline_status.group(1).upper()
                    title = title[: inline_status.start()].rstrip(":").strip()

            # Determine scenario status (explicit tag > diff table > enclosing ## section > delta default)
            if status_tag in ("ADD", "ADDED"):
                status = "ADDED"
            elif status_tag in ("MOD", "MODIFIED"):
                status = "MODIFIED"
            elif status_tag in ("REM", "REMOVED", "DEL", "DELETED"):
                status = "REMOVED"
            elif status_tag in ("DEP", "DEPRECATED"):
                status = "DEPRECATED"
            elif status_tag in ("ACTIVE",):
                status = "ACTIVE"
            elif scn_id in diff_statuses:
                status = diff_statuses[scn_id]
            else:
                sec_op = _enclosing_section_op(match.start())
                if sec_op:
                    status = sec_op
                elif is_delta_doc:
                    status = "ADDED"
                else:
                    status = "ACTIVE"

            # Scenario body slice
            start_pos = match.end()
            end_pos = matches[i + 1].start() if i + 1 < len(matches) else len(body)
            block = body[start_pos:end_pos]

            test_type = "UNSPECIFIED"
            revision = global_rev
            action = ""
            target_test: Optional[str] = None
            direct_svcs: List[str] = []
            transitive_svcs: List[str] = []
            steps: List[str] = []

            for line in block.splitlines():
                trimmed = line.strip()
                t_match = cls.TYPE_RE.match(trimmed)
                if t_match:
                    test_type = t_match.group("type").strip()
                    continue

                r_match = cls.REV_RE.match(trimmed)
                if r_match:
                    revision = r_match.group("rev").strip()
                    continue

                a_match = cls.ACTION_RE.match(trimmed)
                if a_match:
                    raw_act = a_match.group("action").strip().lower().replace("-", "_")
                    if raw_act in cls.VALID_ACTIONS:
                        action = raw_act
                    continue

                tgt_match = cls.TARGET_RE.match(trimmed)
                if tgt_match:
                    raw_tgt = tgt_match.group("target").strip().strip("`")
                    if raw_tgt:
                        target_test = raw_tgt
                    continue

                sc_match = cls.SCOPE_RE.match(trimmed)
                if sc_match:
                    d_svcs, t_svcs = cls._parse_service_scope(sc_match.group("scope"))
                    for s_item in d_svcs:
                        if s_item not in direct_svcs:
                            direct_svcs.append(s_item)
                    for s_item in t_svcs:
                        if s_item not in transitive_svcs:
                            transitive_svcs.append(s_item)
                    continue

                g_match = cls.GWT_STEP_RE.match(trimmed)
                if g_match:
                    kw = g_match.group("keyword").capitalize()
                    txt = g_match.group("text").strip()
                    steps.append(f"{kw} {txt}")

            if scn_id in placement_map:
                p_layer, p_act, p_tgt, p_direct, p_trans = placement_map[scn_id]
                if test_type == "UNSPECIFIED" and p_layer:
                    test_type = p_layer
                if not action:
                    action = p_act
                if target_test is None and p_tgt is not None:
                    target_test = p_tgt
                if not direct_svcs and p_direct:
                    direct_svcs = list(p_direct)
                if not transitive_svcs and p_trans:
                    transitive_svcs = list(p_trans)
            if not action:
                action = "new"
            if not direct_svcs and not transitive_svcs and service:
                direct_svcs = [str(service)]

            # Compute content hash
            normalized_text = "\n".join(steps).strip().encode("utf-8")
            content_hash = hashlib.sha256(normalized_text).hexdigest()[:12] if steps else ""

            scenarios.append(Scenario(
                scenario_id=scn_id,
                spec_id=spec_id,
                title=title,
                spec_file=rel_path,
                test_type=test_type,
                status=status,
                revision=revision,
                steps=steps,
                content_hash=content_hash,
                service=service,
                capability=capability,
                action=action,
                target_test=target_test,
                direct_services=direct_svcs,
                transitive_services=transitive_svcs,
            ))

        return scenarios


# ----------------------------------------------------------------------
# Test Scanner
# ----------------------------------------------------------------------

class TestScanner:
    """Scans test source code (TypeScript, JavaScript, Python, Go) for scenario annotations."""

    TAG_SCENARIO_RE = re.compile(r"['\"`]?@scenario:\s*(?P<id>[A-Z0-9_\-]+)['\"`]?", re.IGNORECASE)
    TAG_SPEC_RE = re.compile(r"['\"`]?@spec:\s*(?P<id>[A-Z0-9_\-]+)['\"`]?", re.IGNORECASE)
    TAG_REV_RE = re.compile(r"['\"`]?@(rev|spec-rev):\s*(?P<rev>[0-9\.]+)['\"`]?", re.IGNORECASE)
    PYTEST_MARK_RE = re.compile(r"@pytest\.mark\.scenario\(\s*['\"](?P<id>[A-Z0-9_\-]+)['\"]", re.IGNORECASE)

    # Matches test('title', ...) or it('title', ...)
    TEST_TITLE_RE = re.compile(
        r"(?:test|it|describe)(?:\.[a-zA-Z]+)?\s*\(\s*['\"`](?P<title>[^'\"`]+)['\"`]",
        re.IGNORECASE
    )

    IGNORED_DIRS = {
        ".git", "node_modules", ".next", "dist", "build", "vendor", "target", "target-linux",
        "bin", "obj", ".vs", "TestResults", "packages",
        "__pycache__", ".venv", "venv", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache",
        "scratch", ".turbo", "templates"
    } | set(AGENT_ENV_DIRS)

    IGNORED_FILES: Set[str] = set()
    _SKIP_SCAN_DIRECTIVE = "ngpowers: skip-traceability-scan"

    TEST_EXTENSIONS = {".ts", ".tsx", ".js", ".jsx", ".py", ".go", ".rs", ".cs"}

    ASSERTION_PATTERN = re.compile(
        r"(?:expect\s*\(|assert\s+|assert(?:_eq|_ne|_matches)?!\s*\(|prop_assert(?:_eq|_ne)?!\s*\(|assert[A-Za-z0-9_.]*\s*\(|\.Should\s*\(\s*\)\.[A-Za-z0-9_]+|self\.assert[a-zA-Z0-9_]+|require\.[a-zA-Z0-9_]+|should\.[a-zA-Z0-9_]+|verify[A-Za-z0-9_]*\s*\(|must[A-Za-z0-9_]*\s*\(|check[A-Za-z0-9_]*\s*\(|pytest\.raises|t\.(?:Errorf?|Fatalf?|Fail))",
        re.IGNORECASE
    )

    @classmethod
    def _count_assertions_in_block(cls, lines: List[str], start_idx: int, framework: str) -> int:
        """Counts assertion statements in a test body starting at start_idx (0-indexed)."""
        assertions = 0
        total_lines = len(lines)
        if start_idx >= total_lines:
            return 0

        if framework == "pytest":
            base_indent = len(lines[start_idx]) - len(lines[start_idx].lstrip())
            for i in range(start_idx + 1, total_lines):
                line = lines[i]
                if not line.strip():
                    continue
                indent = len(line) - len(line.lstrip())
                if indent <= base_indent:
                    break
                if cls.ASSERTION_PATTERN.search(line):
                    assertions += 1

        elif framework in ("playwright", "vitest", "jest", "cypress", "js_unit"):
            # In JS/TS tests (e.g. test('name', { tag: [...] }, async ({ page }) => { ... })),
            # wait until we pass '=>' or 'function' before tracking body brace depth so
            # options objects '{ tag: ... }' do not prematurely close the block at depth 0.
            brace_depth = 0
            in_body = False
            found_body_brace = False
            for i in range(start_idx, min(start_idx + 250, total_lines)):
                line = lines[i]
                if not in_body:
                    arrow_match = re.search(r"(=>|function\s*\([^\)]*\))", line)
                    if arrow_match:
                        in_body = True
                        after_arrow = line[arrow_match.end():]
                        brace_depth += after_arrow.count("{") - after_arrow.count("}")
                        if "{" in after_arrow:
                            found_body_brace = True
                        if cls.ASSERTION_PATTERN.search(after_arrow):
                            assertions += 1
                        if found_body_brace and brace_depth <= 0:
                            break
                        elif not found_body_brace and ";" in after_arrow:
                            break
                    continue

                brace_depth += line.count("{") - line.count("}")
                if "{" in line:
                    found_body_brace = True
                if cls.ASSERTION_PATTERN.search(line):
                    assertions += 1
                if found_body_brace and brace_depth <= 0:
                    break

        elif framework in ("gotest", "cargo_test", "xunit", "generic"):
            brace_depth = 0
            found_first_brace = False
            for i in range(start_idx, min(start_idx + 250, total_lines)):
                line = lines[i]
                brace_depth += line.count("{") - line.count("}")
                if "{" in line:
                    found_first_brace = True
                if cls.ASSERTION_PATTERN.search(line):
                    assertions += 1
                if found_first_brace and brace_depth <= 0:
                    break

        return assertions

    @classmethod
    def _extract_tags_from_text(cls, text: str) -> Dict[str, Any]:
        tags: Dict[str, Any] = {}
        scn_ids: List[str] = []
        seen_ids: Set[str] = set()
        for m in cls.TAG_SCENARIO_RE.finditer(text):
            sid = m.group("id").upper()
            if sid not in seen_ids:
                seen_ids.add(sid)
                scn_ids.append(sid)
        for py_m in cls.PYTEST_MARK_RE.finditer(text):
            sid = py_m.group("id").upper()
            if sid not in seen_ids:
                seen_ids.add(sid)
                scn_ids.append(sid)
        if scn_ids:
            tags["scenario_ids"] = scn_ids
            tags["scenario_id"] = scn_ids[0]
        spec_m = cls.TAG_SPEC_RE.search(text)
        if spec_m:
            tags["spec_id"] = spec_m.group("id")
        rev_m = cls.TAG_REV_RE.search(text)
        if rev_m:
            tags["revision"] = rev_m.group("rev")
        return tags

    @staticmethod
    def _resolve_scn_ids(tags: Dict[str, Any], fallback_id: Optional[str]) -> List[str]:
        ids = list(tags.get("scenario_ids") or [])
        if not ids and fallback_id:
            ids.append(fallback_id)
        return ids

    @staticmethod
    def _append_refs(
        refs: List[TestReference],
        scn_ids: List[str],
        tags: Dict[str, Any],
        rel_path: str,
        test_name: str,
        line_number: int,
        framework: str,
        assertions_count: int,
    ) -> None:
        for scn_id in scn_ids:
            refs.append(TestReference(
                scenario_id=scn_id,
                spec_id=tags.get("spec_id"),
                revision=tags.get("revision"),
                file_path=rel_path,
                test_name=test_name,
                line_number=line_number,
                framework=framework,
                assertions_count=assertions_count,
            ))

    _JS_UNIT_FRAMEWORKS = frozenset({"vitest", "jest", "js_unit"})

    @staticmethod
    def _detect_js_framework(file_path: str, lines: List[str]) -> str:
        head = "\n".join(lines[:40])
        if re.search(r"""(?:from\s+['"]|require\(\s*['"])@playwright/test['"]|(?:from\s+['"]|require\(\s*['"])playwright['"]""", head):
            return "playwright"
        if re.search(r"""(?:from\s+['"]|require\(\s*['"])vitest['"]|\bvi\.(?:fn|mock|spyOn|stubGlobal)\s*\(""", head):
            return "vitest"
        if re.search(r"""(?:from\s+['"]|require\(\s*['"])@jest/globals['"]|\bjest\.(?:fn|mock|spyOn)\s*\(""", head):
            return "jest"
        if re.search(r"""(?:from\s+['"]|require\(\s*['"])cypress['"]|\bcy\.""", head):
            return "cypress"

        low_name = os.path.basename(file_path).lower()
        if low_name.endswith((".test.ts", ".test.tsx", ".test.js", ".test.jsx")):
            curr = os.path.dirname(os.path.abspath(file_path))
            for _ in range(5):
                try:
                    entries = os.listdir(curr)
                except OSError:
                    break
                if any(fn.lower().startswith("vitest.config.") for fn in entries):
                    return "vitest"
                if any(fn.lower().startswith("jest.config.") for fn in entries):
                    return "jest"
                parent = os.path.dirname(curr)
                if parent == curr:
                    break
                curr = parent
            return "js_unit"
        return "playwright"

    @classmethod
    def scan_file(cls, file_path: str, project_root: str) -> List[TestReference]:
        rel_path = _safe_rel_path(file_path, project_root)
        ext = os.path.splitext(file_path)[1].lower()

        try:
            with open(file_path, "r", encoding="utf-8", errors="ignore") as f:
                lines = f.readlines()
        except Exception:
            return []

        if any(cls._SKIP_SCAN_DIRECTIVE in header_line for header_line in lines[:10]):
            return []

        framework = "generic"
        if ext in (".ts", ".tsx", ".js", ".jsx"):
            framework = cls._detect_js_framework(file_path, lines)
        elif ext == ".py":
            framework = "pytest"
        elif ext == ".go":
            framework = "gotest"
        elif ext == ".rs":
            framework = "cargo_test"
        elif ext == ".cs":
            framework = "xunit"

        refs: List[TestReference] = []
        preceding_comments: List[str] = []

        in_js_test_header = False
        js_header_lines: List[str] = []
        js_test_start_line = 0
        js_test_name = ""
        js_title_scn_id: Optional[str] = None

        for idx, line in enumerate(lines, start=1):
            trimmed = line.strip()

            # ----------------------------------------------------------
            # TypeScript / JavaScript (Playwright, Vitest, Jest, Cypress)
            # ----------------------------------------------------------
            if framework in ("playwright", "vitest", "jest", "cypress", "js_unit"):
                if not in_js_test_header:
                    title_match = cls.TEST_TITLE_RE.search(trimmed)
                    if title_match:
                        in_js_test_header = True
                        js_test_start_line = idx
                        js_test_name = title_match.group("title").strip()
                        scn_in_title = re.search(r"(SCN-[A-Z0-9_\-]+)", js_test_name, re.IGNORECASE)
                        js_title_scn_id = scn_in_title.group(1).upper() if scn_in_title else None
                        js_header_lines = [trimmed]

                        # Check if test declaration finishes on the same line
                        is_single_line = (
                            ("=>" in trimmed or "function" in trimmed) and
                            ("{" in trimmed or "=>" in trimmed)
                        )
                        if is_single_line:
                            combined = "\n".join(preceding_comments + js_header_lines)
                            tags = cls._extract_tags_from_text(combined)
                            scn_ids = cls._resolve_scn_ids(tags, js_title_scn_id)
                            if scn_ids:
                                asserts = cls._count_assertions_in_block(lines, js_test_start_line - 1, framework)
                                cls._append_refs(refs, scn_ids, tags, rel_path, js_test_name, js_test_start_line, framework, asserts)
                            in_js_test_header = False
                            js_header_lines = []
                            preceding_comments = []
                            continue
                    else:
                        if trimmed.startswith("//") or trimmed.startswith("/*") or trimmed.startswith("*"):
                            preceding_comments.append(trimmed)
                            if len(preceding_comments) > 5:
                                preceding_comments.pop(0)
                        elif trimmed:
                            preceding_comments = []
                else:
                    # Multi-line test declaration
                    js_header_lines.append(trimmed)
                    if "=>" in trimmed or "function" in trimmed or ("{" in trimmed and not trimmed.startswith("{")):
                        combined = "\n".join(preceding_comments + js_header_lines)
                        tags = cls._extract_tags_from_text(combined)
                        scn_ids = cls._resolve_scn_ids(tags, js_title_scn_id)
                        if scn_ids:
                            asserts = cls._count_assertions_in_block(lines, js_test_start_line - 1, framework)
                            cls._append_refs(refs, scn_ids, tags, rel_path, js_test_name, js_test_start_line, framework, asserts)
                        in_js_test_header = False
                        js_header_lines = []
                        preceding_comments = []
                continue

            # ----------------------------------------------------------
            # Python (PyTest)
            # ----------------------------------------------------------
            if framework == "pytest":
                if trimmed.startswith("def test_"):
                    test_func_name = trimmed[4:].split("(")[0].strip()
                    combined = "\n".join(preceding_comments + [trimmed])
                    tags = cls._extract_tags_from_text(combined)
                    fallback = None
                    if not tags.get("scenario_ids"):
                        scn_m = re.search(r"SCN[_\-]([A-Z0-9_\-]+)", test_func_name, re.IGNORECASE)
                        if scn_m:
                            fallback = "SCN-" + scn_m.group(1).replace("_", "-").upper()
                    scn_ids = cls._resolve_scn_ids(tags, fallback)
                    if scn_ids:
                        asserts = cls._count_assertions_in_block(lines, idx - 1, framework)
                        cls._append_refs(refs, scn_ids, tags, rel_path, test_func_name, idx, framework, asserts)
                    preceding_comments = []
                else:
                    if trimmed.startswith("#") or trimmed.startswith("@"):
                        preceding_comments.append(trimmed)
                        if len(preceding_comments) > 12:
                            preceding_comments.pop(0)
                    elif trimmed:
                        preceding_comments = []
                continue

            # ----------------------------------------------------------
            # Go (go test)
            # ----------------------------------------------------------
            if framework == "gotest":
                if trimmed.startswith("func Test"):
                    go_func_name = trimmed[5:].split("(")[0].strip()
                    combined = "\n".join(preceding_comments + [trimmed])
                    tags = cls._extract_tags_from_text(combined)
                    fallback = None
                    if not tags.get("scenario_ids"):
                        scn_m = re.search(r"SCN[_\-]([A-Z0-9_\-]+)", go_func_name, re.IGNORECASE)
                        if scn_m:
                            fallback = "SCN-" + scn_m.group(1).replace("_", "-").upper()
                    scn_ids = cls._resolve_scn_ids(tags, fallback)
                    if scn_ids:
                        asserts = cls._count_assertions_in_block(lines, idx - 1, framework)
                        cls._append_refs(refs, scn_ids, tags, rel_path, go_func_name, idx, framework, asserts)
                    preceding_comments = []
                else:
                    if trimmed.startswith("//"):
                        preceding_comments.append(trimmed)
                        if len(preceding_comments) > 5:
                            preceding_comments.pop(0)
                    elif trimmed:
                        preceding_comments = []
                continue

            # ----------------------------------------------------------
            # Rust (cargo test / tokio::test / rstest)
            # ----------------------------------------------------------
            if framework == "cargo_test":
                fn_m = re.match(r"^(?:pub\s+)?(?:async\s+)?fn\s+([A-Za-z0-9_]+)\s*\(", trimmed)
                if fn_m and any(
                    re.search(r"#\[(?:tokio::)?test\b|#\[rstest\b", c) for c in preceding_comments
                ):
                    rs_func_name = fn_m.group(1)
                    combined = "\n".join(preceding_comments + [trimmed])
                    tags = cls._extract_tags_from_text(combined)
                    fallback = None
                    if not tags.get("scenario_ids"):
                        scn_m = re.search(r"SCN[_\-]([A-Z0-9_\-]+)", rs_func_name, re.IGNORECASE)
                        if scn_m:
                            fallback = "SCN-" + scn_m.group(1).replace("_", "-").upper()
                    scn_ids = cls._resolve_scn_ids(tags, fallback)
                    if scn_ids:
                        asserts = cls._count_assertions_in_block(lines, idx - 1, framework)
                        cls._append_refs(refs, scn_ids, tags, rel_path, rs_func_name, idx, framework, asserts)
                    preceding_comments = []
                else:
                    if trimmed.startswith("//") or trimmed.startswith("#["):
                        preceding_comments.append(trimmed)
                        if len(preceding_comments) > 8:
                            preceding_comments.pop(0)
                    elif trimmed:
                        preceding_comments = []
                continue

            # ----------------------------------------------------------
            # C# (xUnit / NUnit / MSTest / VerifyHarness)
            # ----------------------------------------------------------
            if framework == "xunit":
                cs_m = re.match(
                    r"^(?:(?:public|internal|private|protected|static|async)\s+)+"
                    r"(?:Task(?:<[^>]+>)?|ValueTask(?:<[^>]+>)?|void)\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(",
                    trimmed,
                )
                has_test_attr = any(
                    re.search(r"\[\s*(?:Fact|Theory|Test|TestMethod)\b", c) for c in preceding_comments
                )
                has_scn_tag = any("@scenario:" in c.lower() for c in preceding_comments)
                if cs_m and (has_test_attr or has_scn_tag or re.search(r"SCN[_\-]", cs_m.group(1), re.IGNORECASE)):
                    cs_func_name = cs_m.group(1)
                    combined = "\n".join(preceding_comments + [trimmed])
                    tags = cls._extract_tags_from_text(combined)
                    fallback = None
                    if not tags.get("scenario_ids"):
                        scn_m = re.search(r"SCN[_\-]([A-Z0-9_\-]+)", cs_func_name, re.IGNORECASE)
                        if scn_m:
                            fallback = "SCN-" + scn_m.group(1).replace("_", "-").upper()
                    scn_ids = cls._resolve_scn_ids(tags, fallback)
                    if scn_ids:
                        asserts = cls._count_assertions_in_block(lines, idx - 1, framework)
                        cls._append_refs(refs, scn_ids, tags, rel_path, cs_func_name, idx, framework, asserts)
                    preceding_comments = []
                else:
                    if trimmed.startswith("//") or (trimmed.startswith("[") and trimmed.endswith("]")):
                        preceding_comments.append(trimmed)
                        if len(preceding_comments) > 8:
                            preceding_comments.pop(0)
                    elif trimmed:
                        preceding_comments = []
                continue

        return refs

    @classmethod
    def scan_directory(cls, dir_path: str, project_root: str) -> List[TestReference]:
        all_refs: List[TestReference] = []
        for root, dirs, files in os.walk(dir_path):
            dirs[:] = [d for d in dirs if d not in cls.IGNORED_DIRS and not d.startswith("target-")]
            for file in files:
                if file in cls.IGNORED_FILES:
                    continue
                ext = os.path.splitext(file)[1].lower()
                if ext in cls.TEST_EXTENSIONS:
                    lower_f = file.lower()
                    if (
                        ext == ".rs" or
                        "test" in lower_f or
                        "spec" in lower_f or
                        "harness" in lower_f or
                        lower_f.endswith("_test.go") or
                        lower_f.startswith("test_")
                    ):
                        file_path = os.path.join(root, file)
                        all_refs.extend(cls.scan_file(file_path, project_root))
        return all_refs


# ----------------------------------------------------------------------
# Matrix Engine
# ----------------------------------------------------------------------

class TraceabilityEngine:
    """Correlates specifications and test references into a full traceability matrix."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = project_root or get_project_root()
        self.config = load_config(self.project_root)

    @staticmethod
    def _parse_semver(rev: str) -> tuple:
        parts = re.split(r"[.\-]", (rev or "0").strip())
        return tuple(int(p) if p.isdigit() else 0 for p in parts)

    def find_all_specs(self, custom_dirs: Optional[List[str]] = None) -> List[str]:
        spec_files: List[str] = []
        target_dirs = custom_dirs or self.config.get("traceability", {}).get("specs_dirs") or [
            os.path.join(self.project_root, ".ngpowers", "specs"),
            os.path.join(self.project_root, "docs", "active"),
            os.path.join(self.project_root, "docs", "epics"),
            os.path.join(self.project_root, "docs", "specs"),
            os.path.join(self.project_root, "services"),
            os.path.join(self.project_root, "crates"),
            os.path.join(self.project_root, "apps"),
            os.path.join(self.project_root, "specs"),
        ]

        seen = set()

        if not custom_dirs:
            # Check root living spec files if present
            for root_spec in ("service_spec.md", "spec.md"):
                root_path = os.path.join(self.project_root, root_spec)
                if os.path.isfile(root_path) and root_path not in seen:
                    spec_files.append(root_path)
                    seen.add(root_path)

        for t_dir in target_dirs:
            if not os.path.exists(t_dir):
                continue
            if os.path.isfile(t_dir):
                if t_dir not in seen:
                    spec_files.append(t_dir)
                    seen.add(t_dir)
                continue

            for root, dirs, files in os.walk(t_dir):
                dirs[:] = [d for d in dirs if d not in TestScanner.IGNORED_DIRS]
                norm_root = root.replace("\\", "/") + "/"
                in_tasks_dir = "/tasks/" in norm_root
                for f in files:
                    if f in TestScanner.IGNORED_FILES:
                        continue
                    is_spec_doc = (
                        f.endswith(".delta.md")
                        or f.endswith(".spec.md")
                        or f in ("service_spec.md", "spec.md", "prd.md", "purpose.md")
                        or (in_tasks_dir and f.endswith(".md") and f.lower() != "readme.md")
                    )
                    if is_spec_doc:
                        full = os.path.join(root, f)
                        if full not in seen:
                            spec_files.append(full)
                            seen.add(full)
        return spec_files

    @staticmethod
    def _apply_worktree_override(
        abs_path: str,
        component_name: Optional[str],
        worktree_overrides: Optional[List[Dict[str, str]]],
    ) -> Tuple[str, bool]:
        """Map a test root into an active task worktree when one matches component or enclosing repo."""
        if not worktree_overrides or not abs_path:
            return abs_path, False

        abs_norm = os.path.abspath(abs_path)
        comp_low = (component_name or "").strip().lower()

        def _map_into_worktree(wt_entry: Dict[str, str]) -> Optional[str]:
            wt_dir = str(wt_entry.get("worktree_path") or "").strip()
            repo_dir = str(wt_entry.get("repo_dir") or "").strip()
            if not wt_dir or not os.path.isdir(wt_dir):
                return None
            if repo_dir:
                try:
                    repo_abs = os.path.abspath(repo_dir)
                    if os.path.normcase(os.path.commonpath([repo_abs, abs_norm])) == os.path.normcase(repo_abs):
                        rel = os.path.relpath(abs_norm, repo_abs)
                        cand = os.path.abspath(wt_dir if rel == "." else os.path.join(wt_dir, rel))
                        if os.path.exists(cand):
                            return cand
                except ValueError:
                    pass
            return None

        if comp_low:
            for wt in worktree_overrides:
                if str(wt.get("component") or "").strip().lower() == comp_low:
                    mapped = _map_into_worktree(wt)
                    if mapped:
                        return mapped, True
                    wt_dir = str(wt.get("worktree_path") or "").strip()
                    if wt_dir and os.path.isdir(wt_dir):
                        return os.path.abspath(wt_dir), True

        for wt in worktree_overrides:
            mapped = _map_into_worktree(wt)
            if mapped:
                return mapped, True

        return abs_norm, False

    def _resolve_local_dir(self, raw_dir: str) -> str:
        if os.path.isabs(raw_dir) or os.path.exists(raw_dir):
            return os.path.abspath(raw_dir)
        return os.path.abspath(os.path.join(self.project_root, raw_dir))

    def discover_test_roots(
        self,
        custom_dirs: Optional[List[str]] = None,
        components: Optional[List[str]] = None,
        worktree_overrides: Optional[List[Dict[str, str]]] = None,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """
        Resolve test scan roots separated by source and tier:
        - e2e_roots: E2E contours from `verify.testing_tiers` (`api_e2e`, `ui_e2e`)
        - component_roots: Service/component unit roots from `components.*.path`
        - local_roots: In-repo test/source roots (or explicit `traceability.test_dirs`)
        - custom_roots: Explicit `--tests-dir` / `custom_dirs` overrides
        """
        if custom_dirs is not None:
            custom_roots: List[Dict[str, Any]] = []
            seen_custom: Set[str] = set()
            for raw_d in custom_dirs:
                if not raw_d:
                    continue
                resolved_d = self._resolve_local_dir(raw_d)
                if not os.path.exists(resolved_d):
                    continue
                norm_d = os.path.normcase(resolved_d)
                if norm_d in seen_custom:
                    continue
                seen_custom.add(norm_d)
                custom_roots.append({
                    "abs_path": resolved_d,
                    "tier": "custom",
                    "component": None,
                    "source": "custom",
                    "is_worktree": False,
                })
            return {
                "e2e_roots": [],
                "component_roots": [],
                "local_roots": [],
                "custom_roots": custom_roots,
                "warnings": [],
            }

        e2e_roots: List[Dict[str, Any]] = []
        component_roots: List[Dict[str, Any]] = []
        local_roots: List[Dict[str, Any]] = []
        tier_warnings: List[str] = []
        seen_paths: Set[str] = set()

        # 1. E2E contours from verify.testing_tiers (api_e2e, ui_e2e)
        for ext_entry in get_external_test_roots(self.project_root):
            ext_path = ext_entry.get("abs_path")
            if not ext_path:
                continue
            tier_name = str(ext_entry.get("tier") or "e2e")
            if ext_entry.get("framework_status") == "mismatch":
                warn_msg = str(ext_entry.get("framework_warning") or "").strip()
                if warn_msg:
                    tier_warnings.append(warn_msg)
                continue
            effective_path, is_wt = self._apply_worktree_override(ext_path, tier_name, worktree_overrides)
            if not os.path.exists(effective_path):
                continue
            norm_p = os.path.normcase(os.path.abspath(effective_path))
            if norm_p in seen_paths:
                continue
            seen_paths.add(norm_p)
            e2e_roots.append({
                "abs_path": os.path.abspath(effective_path),
                "tier": tier_name,
                "component": tier_name,
                "source": "verify.testing_tiers",
                "is_worktree": is_wt,
            })

        # Scan deeper/more-specific E2E directories before enclosing parent directories
        e2e_roots.sort(
            key=lambda r: (-len(os.path.normpath(r["abs_path"]).split(os.sep)), r["abs_path"])
        )

        # 2. Service/component unit-test roots from components.*.path
        for comp_entry in get_component_test_roots(self.project_root, components=components):
            comp_path = comp_entry.get("abs_path")
            comp_name = comp_entry.get("component")
            if not comp_path:
                continue
            effective_path, is_wt = self._apply_worktree_override(comp_path, comp_name, worktree_overrides)
            if not os.path.exists(effective_path):
                continue
            norm_p = os.path.normcase(os.path.abspath(effective_path))
            if norm_p in seen_paths:
                continue
            seen_paths.add(norm_p)
            component_roots.append({
                "abs_path": os.path.abspath(effective_path),
                "tier": "unit",
                "component": comp_name,
                "source": "components",
                "is_worktree": is_wt,
            })

        component_roots.sort(
            key=lambda r: (-len(os.path.normpath(r["abs_path"]).split(os.sep)), r["abs_path"])
        )

        # 3. Local project_root test/source directories (or explicit traceability.test_dirs)
        configured_dirs = self.config.get("traceability", {}).get("test_dirs")
        if configured_dirs:
            raw_local_dirs = [self._resolve_local_dir(str(d)) for d in configured_dirs if d]
        else:
            raw_local_dirs = [
                os.path.join(self.project_root, "tests", "e2e"),
                os.path.join(self.project_root, "tests", "integration"),
                os.path.join(self.project_root, "services"),
                os.path.join(self.project_root, "crates"),
                os.path.join(self.project_root, "src"),
                os.path.join(self.project_root, "web"),
                os.path.join(self.project_root, "tests"),
                os.path.join(self.project_root, "internal"),
                os.path.join(self.project_root, "pkg"),
                os.path.join(self.project_root, "cmd"),
                os.path.join(self.project_root, "app"),
            ]
        for local_dir in raw_local_dirs:
            effective_path, is_wt = self._apply_worktree_override(local_dir, None, worktree_overrides)
            if not os.path.exists(effective_path):
                continue
            norm_p = os.path.normcase(os.path.abspath(effective_path))
            if norm_p in seen_paths:
                continue
            seen_paths.add(norm_p)
            local_roots.append({
                "abs_path": os.path.abspath(effective_path),
                "tier": "local",
                "component": None,
                "source": "traceability.test_dirs" if configured_dirs else "local_defaults",
                "is_worktree": is_wt,
            })

        return {
            "e2e_roots": e2e_roots,
            "component_roots": component_roots,
            "local_roots": local_roots,
            "custom_roots": [],
            "warnings": tier_warnings,
        }

    def _scan_discovered_roots(self, discovered_roots: Dict[str, List[Dict[str, Any]]]) -> List[TestReference]:
        all_refs: List[TestReference] = []
        seen_dirs: Set[str] = set()
        seen_refs: Set[Tuple[str, str, int]] = set()

        ordered_buckets = (
            ("custom", discovered_roots.get("custom_roots") or []),
            ("e2e", discovered_roots.get("e2e_roots") or []),
            ("unit", discovered_roots.get("component_roots") or []),
            ("local", discovered_roots.get("local_roots") or []),
        )

        for bucket_tier, entries in ordered_buckets:
            for entry in entries:
                d = entry.get("abs_path") or ""
                if not d or not os.path.exists(d):
                    continue
                norm_d = os.path.normcase(os.path.abspath(d))
                if norm_d in seen_dirs:
                    continue
                seen_dirs.add(norm_d)
                found = (
                    TestScanner.scan_file(d, self.project_root)
                    if os.path.isfile(d)
                    else TestScanner.scan_directory(d, self.project_root)
                )
                comp_name = entry.get("component")
                for ref in found:
                    key = (ref.scenario_id, ref.file_path, ref.line_number)
                    if key not in seen_refs:
                        eff_tier = bucket_tier
                        if bucket_tier == "e2e" and ref.framework in TestScanner._JS_UNIT_FRAMEWORKS:
                            eff_tier = "unit"
                        ref.test_tier = eff_tier
                        if comp_name and not ref.component:
                            ref.component = comp_name
                        seen_refs.add(key)
                        all_refs.append(ref)
        return all_refs

    def find_all_tests(
        self,
        custom_dirs: Optional[List[str]] = None,
        components: Optional[List[str]] = None,
        worktree_overrides: Optional[List[Dict[str, str]]] = None,
    ) -> List[TestReference]:
        discovered = self.discover_test_roots(
            custom_dirs=custom_dirs,
            components=components,
            worktree_overrides=worktree_overrides,
        )
        return self._scan_discovered_roots(discovered)

    def build_matrix(
        self,
        custom_specs_dirs: Optional[List[str]] = None,
        custom_tests_dirs: Optional[List[str]] = None,
        components: Optional[List[str]] = None,
        worktree_overrides: Optional[List[Dict[str, str]]] = None,
    ) -> MatrixReport:
        # 1. Parse all scenarios from specs
        spec_paths = self.find_all_specs(custom_specs_dirs)
        scenarios: List[Scenario] = []
        for path in spec_paths:
            scenarios.extend(SpecParser.parse_spec_file(path, self.project_root))

        # Deduplicate scenarios if necessary (prefer delta spec over baseline)
        scenario_map: Dict[str, Scenario] = {}
        for s in scenarios:
            scenario_map[s.scenario_id] = s

        # 2. Scan all tests (keeping E2E tier roots and component unit roots separate)
        discovered_roots = self.discover_test_roots(
            custom_dirs=custom_tests_dirs,
            components=components,
            worktree_overrides=worktree_overrides,
        )
        test_refs = self._scan_discovered_roots(discovered_roots)
        tests_by_scenario: Dict[str, List[TestReference]] = {}
        for ref in test_refs:
            tests_by_scenario.setdefault(ref.scenario_id, []).append(ref)

        # 3. Correlate and detect drift
        items: List[MatrixItem] = []
        matched_scenario_ids = set()

        covered_count = 0
        drift_count = 0
        tautology_count = 0
        uncovered_count = 0
        deprecated_count = 0

        for scn_id, scn in scenario_map.items():
            matched_scenario_ids.add(scn_id)
            matching_tests = tests_by_scenario.get(scn_id, [])

            if not matching_tests:
                if scn.status in ("DEPRECATED", "REMOVED"):
                    # Deprecated or removed and not tested is fine
                    status = scn.status
                else:
                    status = "UNCOVERED"
                    uncovered_count += 1
                reasons = ["No tests found referencing this scenario ID."] if status == "UNCOVERED" else []
                total_assertions = 0
            else:
                total_assertions = sum(t.assertions_count for t in matching_tests)
                if scn.status == "REMOVED":
                    status = "REMOVED_COVERED"
                    deprecated_count += 1
                    reasons = ["Scenario is marked REMOVED in delta spec, but test(s) still target it."]
                elif scn.status == "DEPRECATED":
                    status = "DEPRECATED_COVERED"
                    deprecated_count += 1
                    reasons = ["Scenario is marked DEPRECATED in spec, but test(s) still target it."]
                elif scn.status == "MODIFIED":
                    # Check if tests specify revision matching or newer
                    has_revision_drift = False
                    drift_reasons = []
                    for t in matching_tests:
                        if not t.revision:
                            has_revision_drift = True
                            drift_reasons.append(
                                f"Test '{t.test_name}' ({t.file_path}:{t.line_number}) lacks @rev tag while scenario is MODIFIED."
                            )
                        elif self._parse_semver(t.revision) < self._parse_semver(scn.revision):
                            has_revision_drift = True
                            drift_reasons.append(
                                f"Test revision '{t.revision}' in '{t.file_path}' is behind spec revision '{scn.revision}'."
                            )

                    if has_revision_drift:
                        status = "DRIFT_WARNING"
                        drift_count += 1
                        reasons = drift_reasons
                    elif total_assertions == 0:
                        status = "TAUTOLOGY_WARNING"
                        tautology_count += 1
                        reasons = [
                            f"Test(s) for scenario contain 0 assertions. Tautology risk (empty/non-asserting test)."
                        ]
                    else:
                        status = "COVERED"
                        covered_count += 1
                        reasons = []
                else:
                    if total_assertions == 0:
                        status = "TAUTOLOGY_WARNING"
                        tautology_count += 1
                        reasons = [
                            f"Test(s) for scenario contain 0 assertions. Tautology risk (empty/non-asserting test)."
                        ]
                    else:
                        status = "COVERED"
                        covered_count += 1
                        reasons = []

            if scn.direct_services and scn.transitive_services:
                cov_kind = "MIXED"
            elif scn.transitive_services and not scn.direct_services:
                cov_kind = "TRANSITIVE"
            else:
                cov_kind = "DIRECT"

            items.append(MatrixItem(
                scenario_id=scn.scenario_id,
                spec_id=scn.spec_id,
                title=scn.title,
                status=status,
                spec_status=scn.status,
                test_type=scn.test_type,
                spec_file=scn.spec_file,
                spec_revision=scn.revision,
                tests=matching_tests,
                reasons=reasons,
                service=scn.service,
                capability=scn.capability,
                action=scn.action,
                target_test=scn.target_test,
                assertions_count=total_assertions,
                direct_services=list(scn.direct_services),
                transitive_services=list(scn.transitive_services),
                coverage_kind=cov_kind,
            ))

        # 4. Aggregate honest DIRECT vs TRANSITIVE service coverage
        service_coverage: Dict[str, Dict[str, Any]] = {}
        for item in items:
            if item.spec_status in ("DEPRECATED", "REMOVED"):
                continue
            for svc in item.direct_services:
                bucket = service_coverage.setdefault(
                    svc,
                    {"direct_total": 0, "direct_covered": 0, "transitive_total": 0, "transitive_covered": 0, "transitive_only": False},
                )
                bucket["direct_total"] += 1
                if item.status == "COVERED":
                    bucket["direct_covered"] += 1
            for svc in item.transitive_services:
                bucket = service_coverage.setdefault(
                    svc,
                    {"direct_total": 0, "direct_covered": 0, "transitive_total": 0, "transitive_covered": 0, "transitive_only": False},
                )
                bucket["transitive_total"] += 1
                if item.status == "COVERED":
                    bucket["transitive_covered"] += 1

        for svc, metrics in service_coverage.items():
            metrics["transitive_only"] = (metrics["direct_covered"] == 0 and metrics["transitive_covered"] > 0)

        # 5. Find orphan tests (tests targeting non-existent scenarios)
        orphan_tests: List[TestReference] = []
        for ref in test_refs:
            if ref.scenario_id not in scenario_map:
                orphan_tests.append(ref)

        total_scenarios = len(scenario_map)
        coverage_pct = round((covered_count / total_scenarios * 100.0), 1) if total_scenarios > 0 else 100.0

        summary = {
            "total_scenarios": total_scenarios,
            "covered": covered_count,
            "uncovered": uncovered_count,
            "drift_warning": drift_count,
            "tautology_warning": tautology_count,
            "deprecated_covered": deprecated_count,
            "orphan_tests": len(orphan_tests),
            "coverage_percentage": coverage_pct,
            "passed": (uncovered_count == 0 and drift_count == 0 and tautology_count == 0),
            "service_coverage": service_coverage,
            "transitive_only_services": sorted(svc for svc, m in service_coverage.items() if m["transitive_only"]),
            "test_roots": {
                "e2e": [
                    {"tier": r["tier"], "path": _safe_rel_path(r["abs_path"], self.project_root), "worktree": bool(r.get("is_worktree"))}
                    for r in discovered_roots["e2e_roots"]
                ],
                "unit_components": [
                    {"component": r["component"], "path": _safe_rel_path(r["abs_path"], self.project_root), "worktree": bool(r.get("is_worktree"))}
                    for r in discovered_roots["component_roots"]
                ],
                "local": [_safe_rel_path(r["abs_path"], self.project_root) for r in discovered_roots["local_roots"]],
                "custom": [_safe_rel_path(r["abs_path"], self.project_root) for r in discovered_roots["custom_roots"]],
            },
            "tier_warnings": list(discovered_roots.get("warnings") or []),
        }

        return MatrixReport(summary=summary, items=items, orphan_tests=orphan_tests)


# ----------------------------------------------------------------------
# Report Formatters
# ----------------------------------------------------------------------

def generate_markdown_report(report: MatrixReport, lang: str = "en") -> str:
    """Renders the matrix report into a GitHub-flavored Markdown document."""
    s = report.summary
    status_icon = "🟢 PASSED" if s["passed"] else "🔴 FAILED / DRIFT DETECTED"

    cov_heading = "## 1. Матрица покрытия сценариев (Scenario Coverage)" if lang == "ru" else "## 1. Scenario Coverage Matrix"
    lines = [
        "# 🧭 NGPowers Traceability Matrix",
        "",
        f"> **Overall Status:** {status_icon}  ",
        f"> **Coverage:** `{s['coverage_percentage']}%` | **Total Scenarios:** `{s['total_scenarios']}` | **Covered:** `{s['covered']}` | **Uncovered:** `{s['uncovered']}` | **Drift Warnings:** `{s['drift_warning']}` | **Tautology Warnings:** `{s.get('tautology_warning', 0)}`",
        "",
        "---",
        "",
        cov_heading,
        "",
        "| Scenario ID | Spec ID | Service / Capability | Type | Spec Status | Test Status | Revision | Test Location(s) |",
        "| :--- | :--- | :--- | :---: | :---: | :---: | :---: | :--- |"
    ]

    for item in report.items:
        stat_badge = {
            "COVERED": "🟢 `COVERED`",
            "DRIFT_WARNING": "🟡 `DRIFT_WARNING`",
            "TAUTOLOGY_WARNING": "🟠 `TAUTOLOGY_WARN`",
            "UNCOVERED": "🔴 `UNCOVERED`",
            "DEPRECATED_COVERED": "⚪ `DEP_COVERED`",
            "DEPRECATED": "⚪ `DEPRECATED`",
            "REMOVED_COVERED": "⚪ `REM_COVERED`",
            "REMOVED": "⚪ `REMOVED`"
        }.get(item.status, item.status)

        tests_str = "<br>".join([
            f"[`{t.file_path}#L{t.line_number}`](file:///{t.file_path}#L{t.line_number}) ({t.framework}, {t.assertions_count} asserts)"
            for t in item.tests
        ]) or "*None*"

        svc_cap = []
        if item.service:
            svc_cap.append(item.service)
        if item.capability:
            svc_cap.append(item.capability)
        svc_cap_str = f"`{'/'.join(svc_cap)}`" if svc_cap else "—"

        lines.append(
            f"| **{item.scenario_id}** | `{item.spec_id}` | {svc_cap_str} | `{item.test_type}` | `{item.spec_status}` | {stat_badge} | `{item.spec_revision}` | {tests_str} |"
        )

    if any(item.reasons for item in report.items):
        lines.extend([
            "",
            "---",
            "",
            "## 2. Замечания и детекция дрейфа (Drift & Warnings)" if lang == "ru" else "## 2. Drift & Warnings",
            ""
        ])
        for item in report.items:
            if item.reasons:
                lines.append(f"### ⚠️ {item.scenario_id}: {item.title}")
                for r in item.reasons:
                    lines.append(f"- {r}")

    if report.orphan_tests:
        lines.extend([
            "",
            "---",
            "",
            "## 3. Несвязанные тесты (Orphan Tests)" if lang == "ru" else "## 3. Orphan Tests",
            "",
            (
                "> Тесты, содержащие аннотации `@scenario:`, для которых не найдено описание в спецификациях:"
                if lang == "ru"
                else "> Tests carrying `@scenario:` annotations with no matching specification scenario:"
            ),
            "",
            "| Scenario ID | Test Name | File | Line | Framework |",
            "| :--- | :--- | :--- | :---: | :---: |"
        ])
        for o in report.orphan_tests:
            lines.append(
                f"| `{o.scenario_id}` | `{o.test_name}` | [`{o.file_path}`](file:///{o.file_path}) | {o.line_number} | `{o.framework}` |"
            )

    if s.get("service_coverage"):
        lines.extend([
            "",
            "---",
            "",
            "## Service Coverage (Direct vs Transitive)",
            "",
            "| Service | Direct Covered | Transitive Covered | Status |",
            "| :--- | :---: | :---: | :---: |",
        ])
        for svc, m in sorted(s["service_coverage"].items()):
            if m["direct_covered"] > 0:
                svc_stat = "`DIRECT_OK`"
            elif m["transitive_only"]:
                svc_stat = "`TRANSITIVE_ONLY`"
            else:
                svc_stat = "`UNCOVERED`"
            lines.append(
                f"| `{svc}` | `{m['direct_covered']}/{m['direct_total']}` | `{m['transitive_covered']}/{m['transitive_total']}` | {svc_stat} |"
            )

    lines.append("")
    return "\n".join(lines)


def print_cli_summary(report: MatrixReport) -> None:
    """Prints a clean CLI summary to stdout."""
    s = report.summary
    print("\n" + "=" * 78)
    print(" [NGPowers] Traceability & Spec Drift Matrix")
    print("=" * 78)
    print(f" Total Scenarios : {s['total_scenarios']}")
    print(f" Covered         : {s['covered']} ({s['coverage_percentage']}%)")
    print(f" Uncovered       : {s['uncovered']}")
    print(f" Drift Warnings  : {s['drift_warning']}")
    print(f" Tautology Warns : {s.get('tautology_warning', 0)}")
    print(f" Orphan Tests    : {s['orphan_tests']}")
    t_roots = s.get("test_roots") or {}
    if t_roots:
        print(
            f" Test Roots      : e2e={len(t_roots.get('e2e') or [])}, "
            f"unit_components={len(t_roots.get('unit_components') or [])}, "
            f"local={len(t_roots.get('local') or [])}"
            + (f", custom={len(t_roots.get('custom') or [])}" if t_roots.get("custom") else "")
        )
    for tw in s.get("tier_warnings") or []:
        print(f" [WARN] {tw}")
    print("-" * 78)

    for item in report.items:
        prefix = {
            "COVERED": "[OK]  ",
            "DRIFT_WARNING": "[WARN]",
            "UNCOVERED": "[FAIL]",
            "DEPRECATED_COVERED": "[DEP] ",
            "DEPRECATED": "[SKIP]",
            "REMOVED_COVERED": "[REM] ",
            "REMOVED": "[SKIP]"
        }.get(item.status, "[INFO]")
        tests_count = len(item.tests)
        print(f" {prefix} {item.scenario_id:<16} | {item.status:<14} | tests: {tests_count} | {item.title}")
        for r in item.reasons:
            print(f"        |-- Warning: {r}")

    if report.orphan_tests:
        print("\n [!] Orphan Tests:")
        for o in report.orphan_tests:
            print(f"     - {o.scenario_id} in {o.file_path}:{o.line_number} ({o.test_name})")

    print("=" * 78 + "\n")


# ----------------------------------------------------------------------
# CLI Entrypoint
# ----------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        description="NGPowers Traceability Matrix & Spec Drift Detector"
    )
    parser.add_argument("--specs-dir", nargs="*", help="Directories or files with specs.")
    parser.add_argument("--tests-dir", nargs="*", help="Directories to scan for tests.")
    parser.add_argument("--components", nargs="*", help="Filter component unit-test roots by component name.")
    parser.add_argument("--output", "-o", help="Write Markdown report to path (e.g. TRACEABILITY_MATRIX.md).")
    parser.add_argument("--json", action="store_true", help="Output JSON result.")
    parser.add_argument("--strict", action="store_true", help="Exit with non-zero code if uncovered or drift detected.")

    args = parser.parse_args()

    engine = TraceabilityEngine()
    report = engine.build_matrix(
        custom_specs_dirs=args.specs_dir,
        custom_tests_dirs=args.tests_dir,
        components=args.components,
    )

    if args.output:
        from ngpowers.core.config import resolve_project_language
        md_content = generate_markdown_report(report, lang=resolve_project_language(engine.project_root))
        with open(args.output, "w", encoding="utf-8") as f:
            f.write(md_content)

    if args.json:
        print(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
    else:
        print_cli_summary(report)
        if args.output:
            print(f"[Report] Markdown matrix generated at: {args.output}")

    if args.strict and not report.summary["passed"]:
        sys.exit(1)


if __name__ == "__main__":
    main()
