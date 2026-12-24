#!/usr/bin/env python3
"""
check_doc_slop.py - Deterministic anti-slop & technical documentation linter (RU/EN).
Thin facade over doc_slop_patterns, doc_slop_scanners, doc_parity, and doc_fact_lock.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from typing import Any, Dict, List, Optional, Tuple

from ngpowers.specs.doc_slop_patterns import (
    BINARY_CONTRAST_PATTERNS,
    BOLD_WALL_SKIP_PROFILES,
    CATEGORY_WEIGHTS,
    DECORATIVE_EMOJI_RE,
    EN_BUZZWORD_PATTERNS,
    EN_FILLER_PATTERNS,
    HOLLOW_CONCLUSION_RE,
    METRIC_EVIDENCE_RE,
    PLACEHOLDER_RE,
    PROTECTED_LINE_DASH_RE,
    RU_BUREAUCRACY_PATTERNS,
    RU_CALQUE_PATTERNS,
    WEASEL_ACTIVE_PROFILES,
    WEASEL_PATTERNS_EN,
    WEASEL_PATTERNS_RU,
)
from ngpowers.specs.doc_slop_scanners import (
    _add_finding,
    _compute_slop_score,
    _extract_prose_sentences,
    _grade_for_score,
    _scan_regex_bank,
    _scan_structural_slop,
    detect_language,
    mask_protected_spans,
)


DEFAULT_MODE = "advisory"
DEFAULT_MAX_SCORE = 25
DEFAULT_DOC_SIZE_BUDGETS: Dict[str, int] = {
    "purpose": 8192,
    "prd": 18432,
    "task": 8192,
    "walkthrough": 8192,
    "subtask_spec": 12288,
    "epic": 24576,
}

_ADR_STEM_RE = re.compile(r"(?:^|[-_.])adr(?:[-_.]|$)")

__all__ = [
    "BINARY_CONTRAST_PATTERNS",
    "BOLD_WALL_SKIP_PROFILES",
    "CATEGORY_WEIGHTS",
    "DECORATIVE_EMOJI_RE",
    "DEFAULT_DOC_SIZE_BUDGETS",
    "DEFAULT_MAX_SCORE",
    "DEFAULT_MODE",
    "EN_BUZZWORD_PATTERNS",
    "EN_FILLER_PATTERNS",
    "HOLLOW_CONCLUSION_RE",
    "METRIC_EVIDENCE_RE",
    "PLACEHOLDER_RE",
    "PROTECTED_LINE_DASH_RE",
    "RU_BUREAUCRACY_PATTERNS",
    "RU_CALQUE_PATTERNS",
    "WEASEL_ACTIVE_PROFILES",
    "WEASEL_PATTERNS_EN",
    "WEASEL_PATTERNS_RU",
    "check_doc_slop",
    "detect_language",
    "detect_profile",
    "evaluate_doc_size_budget",
    "evaluate_doc_slop",
    "load_anti_slop_config",
    "load_doc_size_budget_config",
    "main",
    "mask_protected_spans",
]


def load_anti_slop_config(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Read documentation.anti_slop settings from config.yml with safe defaults."""
    cfg_out: Dict[str, Any] = {"mode": DEFAULT_MODE, "max_score": DEFAULT_MAX_SCORE}
    try:
        from ngpowers.core.config import load_config
        cfg = load_config(project_root) if project_root else load_config()
        doc_cfg = cfg.get("documentation", {}) if isinstance(cfg, dict) else {}
        anti = doc_cfg.get("anti_slop", {}) if isinstance(doc_cfg, dict) else {}
        if isinstance(anti, dict):
            raw_mode = anti.get("mode", DEFAULT_MODE)
            if raw_mode is False:
                mode = "off"
            elif raw_mode is True:
                mode = DEFAULT_MODE
            else:
                mode = str(raw_mode).strip().lower()
            if mode in ("off", "advisory", "strict"):
                cfg_out["mode"] = mode
            if "max_score" in anti and anti["max_score"] is not None:
                cfg_out["max_score"] = max(0, int(anti["max_score"]))
    except Exception:
        pass
    return cfg_out


def load_doc_size_budget_config(project_root: Optional[str] = None) -> Dict[str, Any]:
    """Read documentation.size_budgets settings from config.yml with safe defaults."""
    cfg_out: Dict[str, Any] = {"mode": DEFAULT_MODE, "limits": dict(DEFAULT_DOC_SIZE_BUDGETS)}
    try:
        from ngpowers.core.config import load_config
        cfg = load_config(project_root) if project_root else load_config()
        doc_cfg = cfg.get("documentation", {}) if isinstance(cfg, dict) else {}
        budgets = doc_cfg.get("size_budgets", {}) if isinstance(doc_cfg, dict) else {}
        if isinstance(budgets, dict):
            raw_mode = budgets.get("mode", DEFAULT_MODE)
            if raw_mode is False:
                mode = "off"
            elif raw_mode is True:
                mode = DEFAULT_MODE
            else:
                mode = str(raw_mode).strip().lower()
            if mode in ("off", "advisory", "strict"):
                cfg_out["mode"] = mode
            for prof_key in DEFAULT_DOC_SIZE_BUDGETS:
                cfg_key = f"{prof_key}_max_bytes"
                if cfg_key in budgets and budgets[cfg_key] is not None:
                    cfg_out["limits"][prof_key] = max(0, int(budgets[cfg_key]))
    except Exception:
        pass
    return cfg_out


def evaluate_doc_size_budget(
    file_path: str,
    profile: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Evaluate artifact byte size against documentation.size_budgets.

    Returns (meta_dict, advisory_warnings, strict_blocking_issues).
    """
    cfg = load_doc_size_budget_config(project_root)
    mode = cfg["mode"]
    max_bytes = int(cfg["limits"].get(profile, 0))

    if not file_path or not os.path.isfile(file_path):
        return {
            "doc_bytes": 0,
            "doc_budget_bytes": max_bytes,
            "doc_budget_mode": mode,
            "doc_budget_exceeded": False,
        }, [], []

    try:
        doc_bytes = int(os.path.getsize(file_path))
    except OSError:
        doc_bytes = 0

    if mode == "off" or max_bytes <= 0:
        return {
            "doc_bytes": doc_bytes,
            "doc_budget_bytes": max_bytes,
            "doc_budget_mode": mode,
            "doc_budget_exceeded": False,
        }, [], []

    exceeded = doc_bytes > max_bytes
    meta = {
        "doc_bytes": doc_bytes,
        "doc_budget_bytes": max_bytes,
        "doc_budget_mode": mode,
        "doc_budget_exceeded": exceeded,
    }
    if not exceeded:
        return meta, [], []

    msg = (
        f"Doc size budget {mode}: {os.path.basename(file_path)} is {doc_bytes} B "
        f"(limit {max_bytes} B for '{profile}'); trim duplicated prose and reference Ground Truth files/specs."
    )
    if mode == "strict":
        return meta, [], [msg]
    return meta, [msg], []


def detect_profile(file_path: str) -> str:
    """Infer NGPowers artifact profile from file path/basename."""
    norm = file_path.replace("\\", "/").lower()
    base = os.path.basename(norm)
    if base in ("purpose.md", "intent_lite.md"):
        return "purpose"
    if base == "prd.md":
        return "prd"
    if base == "task.md":
        return "task"
    if base == "walkthrough.md":
        return "walkthrough"
    if base in ("service_spec.md", "frontend_spec.md", "workspace_master_spec.md") or base.endswith(".spec.md"):
        return "spec"
    if base == "epic_decomposition.md":
        return "epic"
    if base == "subtask_spec.md" or (
        base.endswith(".md")
        and ("/epics/" in norm or norm.startswith("epics/"))
        and "/tasks/" in norm
    ):
        return "subtask_spec"
    if base == "postmortem.md":
        return "postmortem"
    stem = os.path.splitext(base)[0]
    if (
        base in ("micro_adr.md", "adr.md")
        or "/adr/" in norm
        or norm.startswith("adr/")
        or _ADR_STEM_RE.search(stem) is not None
    ):
        return "adr"
    if base == "skill.md":
        return "skill"
    if base in ("readme.md", "readme.ru.md"):
        return "readme"
    return "generic"


def _error_result(file_path: str, message: str) -> Dict[str, Any]:
    return {
        "status": "error",
        "passed": False,
        "file": file_path,
        "message": message,
        "slop_score": 0,
        "grade": "error",
        "findings_count": 0,
        "summary_by_category": {},
        "findings": [],
        "warnings": [],
    }


def check_doc_slop(
    file_path: str,
    lang: str = "auto",
    profile: str = "auto",
    mode: str = DEFAULT_MODE,
    max_score: int = DEFAULT_MAX_SCORE,
    project_root: Optional[str] = None,
    check_size_budget: bool = True,
) -> Dict[str, Any]:
    """Analyze a Markdown/text document for AI slop and return structured scoring results."""
    if not file_path or not os.path.isfile(file_path):
        return _error_result(file_path, f"File not found: {file_path}")

    try:
        with open(file_path, "rb") as fb:
            raw_bytes = fb.read()
        if b"\x00" in raw_bytes[:4096]:
            return _error_result(file_path, f"Binary file cannot be checked as text: {file_path}")
        text = raw_bytes.decode("utf-8", errors="replace")
    except OSError as exc:
        return _error_result(file_path, f"Failed to read file {file_path}: {exc}")

    if not text.strip():
        return _error_result(file_path, f"File is empty: {file_path}")

    raw_lines = text.splitlines()
    masked_lines, _ = mask_protected_spans(raw_lines)
    detected_lang = detect_language(masked_lines) if lang == "auto" else lang
    detected_profile = detect_profile(file_path) if profile == "auto" else profile

    findings: List[Dict[str, Any]] = []
    if detected_lang in ("ru", "mixed"):
        _scan_regex_bank(masked_lines, raw_lines, RU_CALQUE_PATTERNS, "ru_calque", CATEGORY_WEIGHTS["ru_calque"], findings)
        _scan_regex_bank(masked_lines, raw_lines, RU_BUREAUCRACY_PATTERNS, "ru_bureaucracy", CATEGORY_WEIGHTS["ru_bureaucracy"], findings)
    if detected_lang in ("en", "mixed"):
        _scan_regex_bank(masked_lines, raw_lines, EN_BUZZWORD_PATTERNS, "en_buzzword", CATEGORY_WEIGHTS["en_buzzword"], findings)
        _scan_regex_bank(masked_lines, raw_lines, EN_FILLER_PATTERNS, "en_filler", CATEGORY_WEIGHTS["en_filler"], findings)

    _scan_regex_bank(masked_lines, raw_lines, BINARY_CONTRAST_PATTERNS, "binary_contrast", CATEGORY_WEIGHTS["binary_contrast"], findings)

    if detected_profile in WEASEL_ACTIVE_PROFILES:
        if detected_lang in ("ru", "mixed"):
            _scan_regex_bank(
                masked_lines, raw_lines, WEASEL_PATTERNS_RU, "weasel_words",
                CATEGORY_WEIGHTS["weasel_words"], findings, require_no_metric_on_line=True,
            )
        if detected_lang in ("en", "mixed"):
            _scan_regex_bank(
                masked_lines, raw_lines, WEASEL_PATTERNS_EN, "weasel_words",
                CATEGORY_WEIGHTS["weasel_words"], findings, require_no_metric_on_line=True,
            )

    _scan_structural_slop(raw_lines, masked_lines, detected_lang, detected_profile, findings)
    findings.sort(key=lambda x: (x["line"], -x["weight"]))

    total_prose_words = sum(len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", ln)) for ln in masked_lines)
    slop_score = _compute_slop_score(findings, total_prose_words)
    grade = _grade_for_score(slop_score)

    summary_by_category: Dict[str, int] = {}
    for f in findings:
        cat = f["category"]
        summary_by_category[cat] = summary_by_category.get(cat, 0) + 1

    norm_mode = (mode or DEFAULT_MODE).lower()
    exceeded = slop_score > max_score
    passed = True if norm_mode in ("off", "advisory") else (not exceeded)

    warnings: List[str] = []
    if norm_mode != "off" and exceeded:
        top_preview = "; ".join(f"L{f['line']}:{f['category']}({f['match']})" for f in findings[:3])
        warnings.append(
            f"Anti-slop {norm_mode}: {os.path.basename(file_path)} scored {slop_score}/100 "
            f"(grade={grade}, max={max_score}). Top: {top_preview}"
        )

    result: Dict[str, Any] = {
        "status": "success" if passed else "blocked",
        "passed": passed,
        "file": file_path,
        "language": detected_lang,
        "profile": detected_profile,
        "mode": norm_mode,
        "max_score": max_score,
        "slop_score": slop_score,
        "grade": grade,
        "prose_words": total_prose_words,
        "findings_count": len(findings),
        "summary_by_category": summary_by_category,
        "findings": findings,
        "warnings": warnings,
    }
    if check_size_budget and detected_profile in DEFAULT_DOC_SIZE_BUDGETS:
        budget_meta, budget_warnings, budget_errors = evaluate_doc_size_budget(
            file_path, detected_profile, project_root=project_root
        )
        result.update(budget_meta)
        result["warnings"].extend(budget_warnings)
        result["warnings"].extend(budget_errors)
        if budget_errors:
            result["passed"] = False
            result["status"] = "blocked"
    return result


def evaluate_doc_slop(
    file_path: str,
    profile: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """
    Evaluate a document for phase validators using project documentation.anti_slop config.
    Returns (meta_dict, advisory_warnings, strict_blocking_issues).
    """
    cfg = load_anti_slop_config(project_root)
    mode = cfg["mode"]
    max_score = cfg["max_score"]
    if mode == "off":
        return {"slop_score": 0, "slop_grade": "off", "slop_mode": "off"}, [], []

    res = check_doc_slop(file_path, profile=profile, mode=mode, max_score=max_score, check_size_budget=False)
    meta = {
        "slop_score": res.get("slop_score", 0),
        "slop_grade": res.get("grade", "unknown"),
        "slop_mode": mode,
    }
    if res.get("status") == "error":
        return meta, [], []
    warnings = list(res.get("warnings") or [])
    if mode == "strict" and not res.get("passed", True):
        return meta, [], warnings
    return meta, warnings, []


def run_doc_gates(
    file_path: str,
    profile: str,
    project_root: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """Run anti-slop and size-budget quality gates for a phase artifact without silently swallowing errors."""
    meta: Dict[str, Any] = {}
    warnings: List[str] = []
    issues: List[str] = []
    try:
        s_meta, s_warn, s_iss = evaluate_doc_slop(file_path, profile=profile, project_root=project_root)
        b_meta, b_warn, b_iss = evaluate_doc_size_budget(file_path, profile=profile, project_root=project_root)
        meta.update(s_meta)
        meta.update(b_meta)
        warnings.extend(s_warn)
        warnings.extend(b_warn)
        issues.extend(s_iss)
        issues.extend(b_iss)
    except Exception as exc:
        meta["doc_gates_error"] = str(exc)
        warnings.append(f"Doc quality gates skipped due to error: {exc}")
    return meta, warnings, issues


def _collect_markdown_files(dir_path: str) -> List[str]:
    targets: List[str] = []
    for root, dirs, files in os.walk(dir_path):
        dirs[:] = [d for d in dirs if d not in (".git", "node_modules", ".venv", "__pycache__", ".ngpowers")]
        for fname in sorted(files):
            if fname.lower().endswith(".md"):
                targets.append(os.path.join(root, fname))
    return targets


def _format_human_report(res: Dict[str, Any]) -> str:
    if res.get("status") == "error":
        return f"[ERROR] {res.get('message')}"
    lines = [
        f"[{res['grade'].upper()}] {res['file']} — slop_score={res['slop_score']}/100 "
        f"(lang={res['language']}, profile={res['profile']}, mode={res['mode']}, max={res['max_score']})"
    ]
    if res["findings"]:
        for f in res["findings"][:12]:
            lines.append(f"  L{f['line']} [{f['category']}] '{f['match']}' -> {f['suggestion']}")
        if len(res["findings"]) > 12:
            lines.append(f"  ... and {len(res['findings']) - 12} more finding(s)")
    else:
        lines.append("  No AI slop patterns detected.")
    if res.get("doc_budget_exceeded"):
        lines.append(
            f"  [SIZE BUDGET {res.get('doc_budget_mode', 'advisory').upper()}] "
            f"{res.get('doc_bytes', 0)} B > {res.get('doc_budget_bytes', 0)} B limit for '{res['profile']}'"
        )
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="NGPowers Anti-Slop & Documentation Craft Linter")
    parser.add_argument("paths", nargs="*", default=[], help="Optional positional markdown file(s) or directory path(s)")
    parser.add_argument("--file", action="append", default=[], help="Target markdown/text file (repeatable)")
    parser.add_argument("--dir", default=None, help="Directory to scan recursively for *.md files")
    parser.add_argument("--lang", choices=["auto", "ru", "en", "mixed"], default="auto", help="Language override")
    parser.add_argument("--profile", default="auto", help="Artifact profile override")
    parser.add_argument("--mode", choices=["off", "advisory", "strict"], default=None, help="Check mode")
    parser.add_argument("--max-score", type=int, default=None, help="Maximum allowed slop score")
    parser.add_argument("--parity", action="store_true", help="Audit 1-to-1 EN/RU bilingual documentation parity across README and docs/")
    parser.add_argument("--fact-lock", nargs=2, metavar=("BEFORE", "AFTER"), default=None, help="Verify zero dropped facts, unchanged fenced blocks, and Unicode hygiene between two doc versions")
    parser.add_argument("--project-root", default=None, help="Repository root for --parity audit")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args()

    if args.fact_lock:
        from ngpowers.specs import doc_fact_lock
        lock_rep = doc_fact_lock.check_fact_lock(args.fact_lock[0], args.fact_lock[1])
        if args.json:
            print(json.dumps(lock_rep, indent=2, ensure_ascii=False))
        else:
            print(doc_fact_lock.format_human_fact_lock(lock_rep))
        sys.exit(0 if lock_rep.get("passed") else 1)

    if args.parity:
        from ngpowers.specs import doc_parity
        parity_rep = doc_parity.audit_bilingual_docs(project_root=args.project_root, run_slop_check=(args.mode != "off"))
        if args.json:
            print(json.dumps(parity_rep, indent=2, ensure_ascii=False))
        else:
            print(doc_parity._format_human_parity(parity_rep))
        sys.exit(0 if parity_rep.get("passed") else 1)

    cfg = load_anti_slop_config()
    mode = args.mode or cfg["mode"]
    max_score = args.max_score if args.max_score is not None else cfg["max_score"]

    targets: List[str] = []
    for p in args.paths:
        if os.path.isdir(p):
            targets.extend(_collect_markdown_files(p))
        else:
            targets.append(p)
    targets.extend(args.file)
    if args.dir:
        if not os.path.isdir(args.dir):
            msg = {"status": "error", "passed": False, "message": f"Directory not found: {args.dir}"}
            print(json.dumps(msg, indent=2, ensure_ascii=False) if args.json else msg["message"])
            sys.exit(1)
        targets.extend(_collect_markdown_files(args.dir))

    if not targets:
        msg = {"status": "error", "passed": False, "message": "Provide positional path(s), --file, or --dir to check."}
        print(json.dumps(msg, indent=2, ensure_ascii=False) if args.json else msg["message"])
        sys.exit(1)

    results = [
        check_doc_slop(t, lang=args.lang, profile=args.profile, mode=mode, max_score=max_score, project_root=args.project_root)
        for t in targets
    ]
    all_passed = all(r.get("passed", False) for r in results)

    if args.json:
        payload: Any = results[0] if len(results) == 1 else {
            "status": "success" if all_passed else "blocked",
            "passed": all_passed,
            "files_checked": len(results),
            "results": results,
        }
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for r in results:
            print(_format_human_report(r))

    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
