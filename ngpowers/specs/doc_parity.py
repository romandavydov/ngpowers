#!/usr/bin/env python3
"""
doc_parity.py - Deterministic EN/RU Bilingual Documentation Parity Auditor for NGPowers.

Verifies 1-to-1 structural, numeric, command, preset, link, and anti-slop parity across
public EN/RU documentation pairs (README.md <-> README.ru.md, docs/*.md <-> docs/*.ru.md,
docs/cases/*.md <-> docs/cases/*.ru.md) and validates alignment with codebase SSOT registries.
"""

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_framework_root, get_framework_version
from ngpowers.specs import check_doc_slop

bootstrap_framework_paths()

EXCLUDED_SINGLE_LANG_DOCS = frozenset({"skill-audit-report.md"})

_SWITCHER_EN_RE = re.compile(r"\[English\]\(([^)]+)\)")
_SWITCHER_RU_RE = re.compile(r"\[Русский\]\(([^)]+)\)")
_H2_RE = re.compile(r"^##\s+(.+)$")
_TABLE_ROW_RE = re.compile(r"^\|.*\|\s*$")
_TABLE_DIV_RE = re.compile(r"^\|[\s:\-\|]+\|\s*$")
_CLI_CMD_RE = re.compile(r"\b(?:ngpowers|ngp)\s+([a-z][a-z0-9-]*)\b")
_CLI_IGNORE_TOKENS = frozenset({"command", "script", "args", "cmd", "file", "path", "dir"})
_PRESET_RE = re.compile(
    r"\b(?:pdlc-lite|pdlc-discovery|pdlc-delivery|pdlc-standard|pdlc-strict|"
    r"pslc-advisory|pslc-supervised|pslc-autonomous|e2e-standard|e2e-strict)\b"
)
_MCP_URI_RE = re.compile(r"ngpowers://[a-z0-9_/{}-]+")
_MCP_TOOL_RE = re.compile(r"\bngpowers_[a-z0-9_]+\b")
_EXT_URL_RE = re.compile(r"https?://[^\s\)\]>\"'`]+")
_MD_LINK_RE = re.compile(r"!?\[[^\]]*\]\(([^)\s]+)(?:\s+\"[^\"]*\")?\)")
_CODE_METRIC_RE = re.compile(r"`([^`\n]+)`")
_UNIT_METRIC_RE = re.compile(
    r"(?:v\d+\.\d+\.\d+|\b\d+(?:[.,–-]\d+)?\s*(?:%|KB|КБ|MB|МБ|GB|ГБ|ms|мс|sec|сек|URI|RPS)\b|\bR[0-5]\b|\bL[1-5]\b)",
    re.IGNORECASE,
)
_UNIT_NORM_MAP = {
    "кб": "kb",
    "мб": "mb",
    "гб": "gb",
    "мс": "ms",
    "сек": "sec",
}
_STALE_MCP_FULL_RE = re.compile(r"--mode\s+full\b|mcp_mode[\"']?\s*[:=]\s*[\"']?full\b")


def _strip_fenced_blocks(lines: List[str]) -> Tuple[List[str], int]:
    """Return lines outside fenced blocks (1-indexed alignment via blanks) and fence count."""
    out: List[str] = []
    in_fence = False
    fence_char = ""
    fence_count = 0
    for line in lines:
        s = line.strip()
        m = re.match(r"^(`{3,}|~{3,})", s)
        if m:
            ch = m.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = ch
                fence_count += 1
                out.append("")
                continue
            if ch == fence_char and s == m.group(1):
                in_fence = False
                fence_char = ""
                out.append("")
                continue
        out.append("" if in_fence else line)
    return out, fence_count


def _extract_structure(text: str) -> Dict[str, Any]:
    """Extract H2 count, table row counts, fenced block count, and normalized body outside code."""
    raw_lines = text.splitlines()
    non_fence_lines, fence_count = _strip_fenced_blocks(raw_lines)
    h2_count = sum(1 for ln in non_fence_lines if _H2_RE.match(ln.strip()))

    table_rows: List[int] = []
    idx = 0
    n = len(non_fence_lines)
    while idx < n:
        s = non_fence_lines[idx].strip()
        if _TABLE_ROW_RE.match(s) and idx + 1 < n and _TABLE_DIV_RE.match(non_fence_lines[idx + 1].strip()):
            idx += 2
            data_rows = 0
            while idx < n and _TABLE_ROW_RE.match(non_fence_lines[idx].strip()):
                data_rows += 1
                idx += 1
            table_rows.append(data_rows)
            continue
        idx += 1

    return {
        "h2_count": h2_count,
        "table_rows": table_rows,
        "fence_count": fence_count,
        "non_fence_text": "\n".join(non_fence_lines),
    }


def _extract_cli_tokens(text: str) -> Set[str]:
    return {
        tok
        for tok in _CLI_CMD_RE.findall(text)
        if tok not in _CLI_IGNORE_TOKENS
    }


def _extract_unit_metrics(text: str) -> Set[str]:
    """Extract version numbers, unit-bound metrics, and numeric code spans (dash/unit-normalized)."""
    found: Set[str] = set()
    for m in _UNIT_METRIC_RE.findall(text):
        norm = re.sub(r"\s+", "", m.replace("–", "-").replace("—", "-")).lower()
        for ru_u, en_u in _UNIT_NORM_MAP.items():
            if norm.endswith(ru_u):
                norm = norm[: -len(ru_u)] + en_u
                break
        found.add(norm)
    for span in _CODE_METRIC_RE.findall(text):
        cleaned = span.strip().replace(",", "")
        if re.fullmatch(r"\d+(?:[.–-]\d+)?%?", cleaned):
            found.add(cleaned.replace("–", "-").replace("—", "-"))
    return found


def _extract_urls(text: str) -> Set[str]:
    urls: Set[str] = set()
    for raw in _EXT_URL_RE.findall(text):
        cleaned = raw.rstrip(".,;:)")
        if "localhost" in cleaned or "127.0.0.1" in cleaned or ".internal" in cleaned:
            continue
        urls.add(cleaned)
    return urls


def _normalize_bilingual_target(rel_path: str) -> str:
    if rel_path.endswith(".ru.md"):
        return rel_path[:-6] + ".md"
    return rel_path


def _check_links(
    file_path: Path,
    root: Path,
    is_ru: bool,
    bilingual_rel_set: Set[str],
    non_fence_lines: List[str],
) -> Tuple[List[str], Set[str]]:
    """Verify relative links exist on disk, match EN/RU language target, and return normalized targets."""
    errors: List[str] = []
    targets: Set[str] = set()

    for line_no, line in enumerate(non_fence_lines, 1):
        if not line:
            continue
        for match in _MD_LINK_RE.finditer(line):
            raw_target = match.group(1).strip()
            if (
                not raw_target
                or raw_target.startswith(("http://", "https://", "mailto:", "file:///", "#"))
            ):
                continue
            path_part = raw_target.split("#", 1)[0]
            if not path_part:
                continue

            resolved = (file_path.parent / path_part).resolve()
            if not resolved.exists():
                errors.append(f"{file_path.relative_to(root).as_posix()}:{line_no}: broken link '{raw_target}'")
                continue

            try:
                rel_from_root = resolved.relative_to(root.resolve()).as_posix()
            except ValueError:
                continue

            # Skip only the top-of-file language switcher line that points to both EN and RU twins
            if line_no <= 5 and _SWITCHER_EN_RE.search(line) and _SWITCHER_RU_RE.search(line):
                continue

            norm_en = _normalize_bilingual_target(rel_from_root)
            targets.add(norm_en)
            if norm_en in bilingual_rel_set:
                if is_ru and not rel_from_root.endswith(".ru.md"):
                    errors.append(
                        f"{file_path.relative_to(root).as_posix()}:{line_no}: RU doc links to EN target '{path_part}' instead of '.ru.md'"
                    )
                elif not is_ru and rel_from_root.endswith(".ru.md"):
                    errors.append(
                        f"{file_path.relative_to(root).as_posix()}:{line_no}: EN doc links to RU target '{path_part}'"
                    )

    return errors, targets


def discover_bilingual_pairs(root: Path) -> Tuple[List[Tuple[Path, Path]], List[str]]:
    """Discover public EN/RU document pairs and report any orphan EN or RU files."""
    candidates: List[Path] = []
    readme_en = root / "README.md"
    readme_ru = root / "README.ru.md"
    if readme_en.is_file():
        candidates.append(readme_en)
    if readme_ru.is_file():
        candidates.append(readme_ru)

    docs_dir = root / "docs"
    if docs_dir.is_dir():
        for p in sorted(docs_dir.glob("*.md")):
            if p.name in EXCLUDED_SINGLE_LANG_DOCS:
                continue
            candidates.append(p)
        cases_dir = docs_dir / "cases"
        if cases_dir.is_dir():
            candidates.extend(sorted(cases_dir.glob("*.md")))

    en_by_key: Dict[str, Path] = {}
    ru_by_key: Dict[str, Path] = {}
    for p in candidates:
        rel = p.relative_to(root).as_posix()
        if rel.endswith(".ru.md"):
            ru_by_key[rel[:-6] + ".md"] = p
        else:
            en_by_key[rel] = p

    errors: List[str] = []
    pairs: List[Tuple[Path, Path]] = []
    for key in sorted(set(en_by_key) | set(ru_by_key)):
        en_p = en_by_key.get(key)
        ru_p = ru_by_key.get(key)
        if en_p is None:
            errors.append(f"Orphan RU doc missing EN counterpart '{key}': {ru_p.relative_to(root).as_posix()}")
            continue
        if ru_p is None:
            errors.append(f"Orphan EN doc missing RU counterpart '{key[:-3]}.ru.md'")
            continue
        pairs.append((en_p, ru_p))

    return pairs, errors


def _audit_single_pair(
    en_path: Path,
    ru_path: Path,
    root: Path,
    bilingual_rel_set: Set[str],
    run_slop_check: bool = True,
) -> Dict[str, Any]:
    """Compare a single EN/RU documentation pair across structure, switcher, commands, metrics, and links."""
    en_rel = en_path.relative_to(root).as_posix()
    ru_rel = ru_path.relative_to(root).as_posix()
    errors: List[str] = []

    en_text = en_path.read_text(encoding="utf-8")
    ru_text = ru_path.read_text(encoding="utf-8")

    # 1. Top-of-file language switcher (within first 5 lines)
    en_head = "\n".join(en_text.splitlines()[:5])
    ru_head = "\n".join(ru_text.splitlines()[:5])
    exp_en_name = en_path.name
    exp_ru_name = ru_path.name
    for label, head in ((en_rel, en_head), (ru_rel, ru_head)):
        m_en = _SWITCHER_EN_RE.search(head)
        m_ru = _SWITCHER_RU_RE.search(head)
        if not m_en or not m_ru:
            errors.append(f"{label}: missing top-of-file '[English](...) | [Русский](...)' switcher")
        else:
            if m_en.group(1) != exp_en_name:
                errors.append(f"{label}: English switcher target '{m_en.group(1)}' != '{exp_en_name}'")
            if m_ru.group(1) != exp_ru_name:
                errors.append(f"{label}: Russian switcher target '{m_ru.group(1)}' != '{exp_ru_name}'")

    # 2. Language identity & anti-slop cleanliness
    if run_slop_check:
        slop_en = check_doc_slop.check_doc_slop(str(en_path))
        slop_ru = check_doc_slop.check_doc_slop(str(ru_path))
        if slop_en.get("language") == "ru":
            errors.append(f"{en_rel}: detected language is 'ru', expected English")
        if not re.search(r"[а-яА-ЯёЁ]", ru_text):
            errors.append(f"{ru_rel}: contains no Russian prose")
        if slop_en.get("slop_score", 0) > 15:
            errors.append(f"{en_rel}: anti-slop score {slop_en.get('slop_score')} > 15 ({slop_en.get('findings')[:2]})")
        if slop_ru.get("slop_score", 0) > 15:
            errors.append(f"{ru_rel}: anti-slop score {slop_ru.get('slop_score')} > 15 ({slop_ru.get('findings')[:2]})")

    # 3. Structural parity (H2 headings, tables + rows, fenced blocks)
    en_struct = _extract_structure(en_text)
    ru_struct = _extract_structure(ru_text)
    if en_struct["h2_count"] != ru_struct["h2_count"]:
        errors.append(
            f"{en_rel} <-> {ru_rel}: H2 heading count mismatch ({en_struct['h2_count']} vs {ru_struct['h2_count']})"
        )
    if en_struct["table_rows"] != ru_struct["table_rows"]:
        errors.append(
            f"{en_rel} <-> {ru_rel}: Markdown table/row count mismatch ({en_struct['table_rows']} vs {ru_struct['table_rows']})"
        )
    if en_struct["fence_count"] != ru_struct["fence_count"]:
        errors.append(
            f"{en_rel} <-> {ru_rel}: fenced code/Mermaid block count mismatch ({en_struct['fence_count']} vs {ru_struct['fence_count']})"
        )

    # 4. CLI commands, presets, MCP URIs, external URLs, and unit-bound metrics
    en_cmds = _extract_cli_tokens(en_text)
    ru_cmds = _extract_cli_tokens(ru_text)
    if en_cmds != ru_cmds:
        errors.append(
            f"{en_rel} <-> {ru_rel}: CLI command mismatch (EN-only={sorted(en_cmds - ru_cmds)}, RU-only={sorted(ru_cmds - en_cmds)})"
        )

    en_presets = set(_PRESET_RE.findall(en_text))
    ru_presets = set(_PRESET_RE.findall(ru_text))
    if en_presets != ru_presets:
        errors.append(
            f"{en_rel} <-> {ru_rel}: preset mismatch (EN-only={sorted(en_presets - ru_presets)}, RU-only={sorted(ru_presets - en_presets)})"
        )

    en_uris = set(_MCP_URI_RE.findall(en_text))
    ru_uris = set(_MCP_URI_RE.findall(ru_text))
    if en_uris != ru_uris:
        errors.append(f"{en_rel} <-> {ru_rel}: MCP URI mismatch ({sorted(en_uris ^ ru_uris)})")

    en_mcp_tools = set(_MCP_TOOL_RE.findall(_EXT_URL_RE.sub("", en_text)))
    ru_mcp_tools = set(_MCP_TOOL_RE.findall(_EXT_URL_RE.sub("", ru_text)))
    if en_mcp_tools != ru_mcp_tools:
        errors.append(f"{en_rel} <-> {ru_rel}: MCP tool name mismatch ({sorted(en_mcp_tools ^ ru_mcp_tools)})")

    en_urls = _extract_urls(en_text)
    ru_urls = _extract_urls(ru_text)
    if en_urls != ru_urls:
        errors.append(
            f"{en_rel} <-> {ru_rel}: external URL mismatch (EN-only={sorted(en_urls - ru_urls)}, RU-only={sorted(ru_urls - en_urls)})"
        )

    en_metrics = _extract_unit_metrics(en_text)
    ru_metrics = _extract_unit_metrics(ru_text)
    if en_metrics != ru_metrics:
        errors.append(
            f"{en_rel} <-> {ru_rel}: metric/number mismatch (EN-only={sorted(en_metrics - ru_metrics)}, RU-only={sorted(ru_metrics - en_metrics)})"
        )

    # 5. Relative link existence and language-scoped targets
    en_non_fence, _ = _strip_fenced_blocks(en_text.splitlines())
    ru_non_fence, _ = _strip_fenced_blocks(ru_text.splitlines())
    en_link_errs, en_targets = _check_links(en_path, root, is_ru=False, bilingual_rel_set=bilingual_rel_set, non_fence_lines=en_non_fence)
    ru_link_errs, ru_targets = _check_links(ru_path, root, is_ru=True, bilingual_rel_set=bilingual_rel_set, non_fence_lines=ru_non_fence)
    errors.extend(en_link_errs)
    errors.extend(ru_link_errs)
    if en_targets != ru_targets:
        errors.append(
            f"{en_rel} <-> {ru_rel}: linked doc set mismatch (EN-only={sorted(en_targets - ru_targets)}, RU-only={sorted(ru_targets - en_targets)})"
        )

    # 6. Removed MCP full mode regression check
    for label, txt in ((en_rel, en_text), (ru_rel, ru_text)):
        if _STALE_MCP_FULL_RE.search(txt):
            errors.append(f"{label}: references removed MCP 'full' mode")

    return {
        "en": en_rel,
        "ru": ru_rel,
        "passed": not errors,
        "errors": errors,
    }


def _audit_ssot_facts(root: Path) -> List[str]:
    """Verify documented version, total skills, and preset counts match live codebase registries."""
    errors: List[str] = []
    if not (root / "VERSION").is_file() or not (root / "skills" / "catalog.yml").is_file():
        return errors

    from ngpowers.cli import profile_manager

    ver = get_framework_version(str(root))
    disk_skills = len([d for d in (root / "skills").iterdir() if d.is_dir() and d.name.startswith("ngpowers-")])

    for rel in ("README.md", "README.ru.md", "docs/README.md", "docs/README.ru.md"):
        p = root / rel
        if p.is_file():
            head = "\n".join(p.read_text(encoding="utf-8").splitlines()[:5])
            if f"`v{ver}`" not in head:
                errors.append(f"{rel}: header missing SSOT version '`v{ver}`'")

    for rel in ("README.md", "README.ru.md", "docs/adoption-modes.md", "docs/adoption-modes.ru.md"):
        p = root / rel
        if not p.is_file():
            continue
        txt = p.read_text(encoding="utf-8")
        if f"`{disk_skills}`" not in txt and str(disk_skills) not in txt:
            errors.append(f"{rel}: missing total skill count '{disk_skills}'")
        for preset_name in profile_manager.PRESETS:
            expected_n = len(
                profile_manager.resolve_enabled_skills(
                    profile_manager.apply_preset(preset_name, {"stacks": []}),
                    str(root),
                )
            )
            if f"`{preset_name}`" not in txt:
                errors.append(f"{rel}: missing preset '{preset_name}'")
            elif f"| {expected_n} |" not in txt and f"| **{expected_n}** |" not in txt:
                errors.append(f"{rel}: preset '{preset_name}' missing expected skill count '{expected_n}'")

    return errors


def audit_bilingual_docs(project_root: Optional[str] = None, run_slop_check: bool = True) -> Dict[str, Any]:
    """Audit all public EN/RU documentation pairs for 1-to-1 parity and SSOT alignment."""
    root = Path(os.path.abspath(project_root or get_framework_root())).resolve()
    pairs, discovery_errors = discover_bilingual_pairs(root)
    bilingual_rel_set = {en_p.relative_to(root).as_posix() for en_p, _ in pairs}

    pair_results = [
        _audit_single_pair(en_p, ru_p, root, bilingual_rel_set, run_slop_check=run_slop_check)
        for en_p, ru_p in pairs
    ]
    ssot_errors = _audit_ssot_facts(root)

    all_errors: List[str] = list(discovery_errors)
    for pr in pair_results:
        all_errors.extend(pr["errors"])
    all_errors.extend(ssot_errors)

    return {
        "status": "success" if not all_errors else "failed",
        "passed": not all_errors,
        "project_root": str(root),
        "pairs_checked": len(pair_results),
        "errors_count": len(all_errors),
        "errors": all_errors,
        "pairs": pair_results,
    }


def _format_human_parity(report: Dict[str, Any]) -> str:
    status = "PASS" if report["passed"] else "FAIL"
    lines = [
        f"[{status}] NGPowers Bilingual Docs Parity: {report['pairs_checked']} pair(s), {report['errors_count']} error(s)"
    ]
    for err in report.get("errors", []):
        lines.append(f"  - {err}")
    return "\n".join(lines)


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Audit 1-to-1 EN/RU bilingual documentation parity.")
    parser.add_argument("--project-root", "--dir", dest="project_root", default=None, help="Repository root path")
    parser.add_argument("--no-slop", action="store_true", help="Skip per-file anti-slop scoring")
    parser.add_argument("--json", action="store_true", help="Output JSON report")
    args = parser.parse_args()

    rep = audit_bilingual_docs(project_root=args.project_root, run_slop_check=not args.no_slop)
    if args.json:
        print(json.dumps(rep, indent=2, ensure_ascii=False))
    else:
        print(_format_human_parity(rep))
    return 0 if rep["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
