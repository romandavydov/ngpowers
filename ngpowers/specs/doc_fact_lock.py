#!/usr/bin/env python3
"""
doc_fact_lock.py - Deterministic Fact-Lock & Unicode hygiene verifier for doc rewrites.

Compares a document before and after an editorial rewrite to confirm zero dropped
numbers, dates, links, [SCN-*] IDs, Delta Spec prefixes, RFC-2119 keywords, or
modified fenced code/Mermaid blocks, and scans the rewritten document for hidden
invisible Unicode characters or mixed-script Latin/Cyrillic homoglyphs.
"""

from __future__ import annotations

import os
import re
from collections import Counter
from typing import Any, Dict, List, Tuple


_NUM_RE = re.compile(r"(?:v\d+\.\d+\.\d+|\b\d+(?:[.,]\d+)?%?)")
_DATE_RE = re.compile(r"\b\d{4}-\d{2}-\d{2}\b|\b\d{1,2}:\d{2}(?:\s*UTC)?\b")
_LINK_RE = re.compile(r"(?:file:///|https?://)[^\s\)\]>\"'`]+")
_SCN_ID_RE = re.compile(r"\bSCN-[A-Z0-9-]+\b")
_DELTA_RE = re.compile(r"\[(?:ADDED|MODIFIED|REMOVED)\]")
_RFC2119_RE = re.compile(r"\b(?:MUST NOT|SHALL NOT|MUST|SHALL)\b")
_ORDERED_LIST_PREFIX_RE = re.compile(r"^(\s*)\d+\.\s+")
_INLINE_CODE_RE = re.compile(r"`[^`\n]+`")
_WORD_RE = re.compile(r"\b[A-Za-zА-Яа-яЁё]+\b")
_LATIN_RE = re.compile(r"[A-Za-z]")
_CYRILLIC_RE = re.compile(r"[А-Яа-яЁё]")
_FENCE_OPEN_RE = re.compile(r"^(`{3,}|~{3,})")

_ZERO_WIDTH_CHARS = frozenset({0x200B, 0x200C, 0x200D, 0x2060, 0xFEFF})
_BIDI_OVERRIDE_CHARS = frozenset({
    0x200E, 0x200F, 0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
})


def _read_text_strict(file_path: str) -> Tuple[str, str]:
    """Read UTF-8 text fail-closed; return (text, error_message)."""
    if not file_path or not os.path.isfile(file_path):
        return "", f"File not found: {file_path}"
    try:
        with open(file_path, "rb") as fb:
            raw_bytes = fb.read()
    except OSError as exc:
        return "", f"Failed to read file {file_path}: {exc}"

    if b"\x00" in raw_bytes[:4096]:
        return "", f"Binary file cannot be checked as text: {file_path}"

    text = raw_bytes.decode("utf-8", errors="replace")
    if not text.strip():
        return "", f"File is empty: {file_path}"
    return text, ""


def _split_fenced_blocks(text: str) -> Tuple[List[Tuple[int, str]], List[str]]:
    """Split text into ((1-based line_no, non_fenced_line), fenced_block_bodies)."""
    lines = text.splitlines()
    prose_lines: List[Tuple[int, str]] = []
    fenced_blocks: List[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0
    buf: List[str] = []

    for line_no, line in enumerate(lines, 1):
        stripped = line.strip()
        m = _FENCE_OPEN_RE.match(stripped)
        if m:
            marker = m.group(1)
            if not in_fence:
                in_fence = True
                fence_char = marker[0]
                fence_len = len(marker)
                buf = []
                continue
            if marker[0] == fence_char and len(marker) >= fence_len and stripped == marker:
                fenced_blocks.append("\n".join(buf))
                in_fence = False
                fence_char = ""
                fence_len = 0
                buf = []
                continue

        if in_fence:
            buf.append(line)
        else:
            prose_lines.append((line_no, line))

    if in_fence:
        fenced_blocks.append("\n".join(buf))

    return prose_lines, fenced_blocks


def _clean_link(raw_url: str) -> str:
    return raw_url.rstrip(".,;:)")


def _extract_facts(prose_lines: List[Tuple[int, str]]) -> Dict[str, Counter[str]]:
    """Extract comparable fact counters from non-fenced lines."""
    prose_text = "\n".join(line for _, line in prose_lines)
    # Remove links before scanning numeric/date tokens inside URLs so link checks stay separate
    links = Counter(_clean_link(m) for m in _LINK_RE.findall(prose_text))
    text_no_links = _LINK_RE.sub(" ", prose_text)

    # Extract dates first, then mask dates before scanning generic numbers
    dates = Counter(m.strip() for m in _DATE_RE.findall(text_no_links))
    text_no_dates = _DATE_RE.sub(" ", text_no_links)

    # Ignore leading ordered-list item prefixes (e.g. "1. ") so renumbering/merging items passes
    # while heading numbers ("## 1. Goals") and inline metrics/numbers stay strictly locked.
    text_no_list_nums = "\n".join(
        _ORDERED_LIST_PREFIX_RE.sub(r"\1", line) for line in text_no_dates.splitlines()
    )
    numbers = Counter(_NUM_RE.findall(text_no_list_nums))
    scn_ids = Counter(_SCN_ID_RE.findall(prose_text))
    delta_prefixes = Counter(_DELTA_RE.findall(prose_text))
    rfc2119 = Counter(_RFC2119_RE.findall(prose_text))

    return {
        "numbers": numbers,
        "dates": dates,
        "links": links,
        "scn_ids": scn_ids,
        "delta_prefixes": delta_prefixes,
        "rfc2119_keywords": rfc2119,
    }


def _scan_unicode_issues(text: str, prose_lines: List[Tuple[int, str]]) -> List[Dict[str, Any]]:
    """Detect hidden Unicode chars (full text) and mixed-script homoglyph tokens (prose)."""
    issues: List[Dict[str, Any]] = []

    for line_no, line in enumerate(text.splitlines(), 1):
        bad: List[str] = []
        for col, ch in enumerate(line):
            cp = ord(ch)
            if 0xE0000 <= cp <= 0xE007F:
                bad.append(f"U+{cp:04X}(Tag)")
            elif cp in _BIDI_OVERRIDE_CHARS:
                bad.append(f"U+{cp:04X}(Bidi)")
            elif cp in _ZERO_WIDTH_CHARS:
                if cp == 0xFEFF and line_no == 1 and col == 0:
                    continue
                bad.append(f"U+{cp:04X}(ZeroWidth)")
        if bad:
            issues.append({
                "line": line_no,
                "kind": "hidden_unicode",
                "detail": ", ".join(sorted(set(bad))),
            })

    # Mixed-script Latin+Cyrillic tokens outside fenced code blocks and inline code
    for line_no, line in prose_lines:
        cleaned = _INLINE_CODE_RE.sub(" ", line)
        cleaned = _LINK_RE.sub(" ", cleaned)
        for token in _WORD_RE.findall(cleaned):
            if _LATIN_RE.search(token) and _CYRILLIC_RE.search(token):
                issues.append({
                    "line": line_no,
                    "kind": "mixed_script_homoglyph",
                    "detail": token,
                })

    return issues


def _diff_counter(before: Counter[str], after: Counter[str]) -> Dict[str, int]:
    """Return tokens whose count decreased from before to after."""
    dropped = before - after
    return dict(sorted(dropped.items()))


def check_fact_lock(before_path: str, after_path: str) -> Dict[str, Any]:
    """Compare before/after documents and verify fact preservation plus Unicode hygiene."""
    before_text, before_err = _read_text_strict(before_path)
    if before_err:
        return {
            "status": "error",
            "passed": False,
            "before": before_path,
            "after": after_path,
            "message": before_err,
            "dropped": {},
            "fenced_blocks_changed": False,
            "unicode_issues": [],
            "errors": [before_err],
        }

    after_text, after_err = _read_text_strict(after_path)
    if after_err:
        return {
            "status": "error",
            "passed": False,
            "before": before_path,
            "after": after_path,
            "message": after_err,
            "dropped": {},
            "fenced_blocks_changed": False,
            "unicode_issues": [],
            "errors": [after_err],
        }

    before_prose, before_fences = _split_fenced_blocks(before_text)
    after_prose, after_fences = _split_fenced_blocks(after_text)

    before_facts = _extract_facts(before_prose)
    after_facts = _extract_facts(after_prose)

    dropped: Dict[str, Dict[str, int]] = {}
    errors: List[str] = []

    for key in ("numbers", "dates", "links", "scn_ids", "delta_prefixes", "rfc2119_keywords"):
        diff = _diff_counter(before_facts[key], after_facts[key])
        if diff:
            dropped[key] = diff
            preview = ", ".join(f"{k}(-{v})" for k, v in list(diff.items())[:5])
            errors.append(f"Dropped {key}: {preview}")

    fenced_changed = before_fences != after_fences
    if fenced_changed:
        errors.append(
            f"Fenced code/Mermaid blocks changed ({len(before_fences)} before vs {len(after_fences)} after)"
        )

    unicode_issues = _scan_unicode_issues(after_text, after_prose)
    if unicode_issues:
        preview = ", ".join(f"L{u['line']}:{u['kind']}({u['detail']})" for u in unicode_issues[:5])
        errors.append(f"Unicode/homoglyph issues in after file: {preview}")

    passed = not errors
    return {
        "status": "success" if passed else "failed",
        "passed": passed,
        "before": before_path,
        "after": after_path,
        "dropped": dropped,
        "fenced_blocks_changed": fenced_changed,
        "unicode_issues": unicode_issues,
        "errors": errors,
    }


def format_human_fact_lock(report: Dict[str, Any]) -> str:
    """Format a compact human-readable Fact-Lock verification report."""
    if report.get("status") == "error":
        return f"[ERROR] Fact-Lock: {report.get('message')}"
    status = "PASS" if report.get("passed") else "FAIL"
    lines = [
        f"[{status}] Fact-Lock: {report.get('before')} -> {report.get('after')}"
    ]
    for err in report.get("errors") or []:
        lines.append(f"  - {err}")
    if report.get("passed"):
        lines.append("  All tracked facts, fenced blocks, and Unicode checks passed.")
    return "\n".join(lines)
