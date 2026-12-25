#!/usr/bin/env python3
"""Prose masking, language detection, lexical/structural slop scanners, and scoring."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Tuple

from ngpowers.specs.doc_slop_patterns import (
    BOLD_WALL_SKIP_PROFILES,
    DECORATIVE_EMOJI_RE,
    HOLLOW_CONCLUSION_RE,
    METRIC_EVIDENCE_RE,
    PLACEHOLDER_RE,
    PROTECTED_LINE_DASH_RE,
)


def mask_protected_spans(raw_lines: List[str]) -> Tuple[List[str], List[bool]]:
    """
    Mask YAML frontmatter, fenced code blocks, inline code, URLs, alert tags,
    and table divider rows while preserving 1:1 line alignment.
    Returns (masked_lines, is_prose_line_flags).
    """
    masked: List[str] = []
    is_prose: List[bool] = []
    n = len(raw_lines)
    idx = 0

    # 1. YAML frontmatter at top of file
    if n > 0 and raw_lines[0].strip() == "---":
        end_fm = -1
        for j in range(1, min(n, 80)):
            if raw_lines[j].strip() == "---":
                end_fm = j
                break
        if end_fm != -1:
            while idx <= end_fm:
                masked.append("")
                is_prose.append(False)
                idx += 1

    in_fence = False
    fence_char = ""
    while idx < n:
        line = raw_lines[idx]
        stripped = line.strip()

        # Fenced code / Mermaid blocks
        fence_match = re.match(r"^(`{3,}|~{3,})", stripped)
        if fence_match:
            marker = fence_match.group(1)[0]
            if not in_fence:
                in_fence = True
                fence_char = marker
                masked.append("")
                is_prose.append(False)
                idx += 1
                continue
            elif marker == fence_char and stripped == fence_match.group(1):
                in_fence = False
                fence_char = ""
                masked.append("")
                is_prose.append(False)
                idx += 1
                continue

        if in_fence:
            masked.append("")
            is_prose.append(False)
            idx += 1
            continue

        # Table alignment rows or horizontal rules
        if re.match(r"^\|[\s:\-\|]+\|\s*$", stripped) or re.match(r"^(?:-{3,}|\*{3,}|_{3,})\s*$", stripped):
            masked.append("")
            is_prose.append(False)
            idx += 1
            continue

        # GitHub alert markers (> [!NOTE], > [!IMPORTANT], etc.)
        cleaned = re.sub(r"^>\s*\[!(?:NOTE|TIP|IMPORTANT|WARNING|CAUTION|CRITICAL)\]\s*$", "", line, flags=re.IGNORECASE)
        # Inline code spans
        cleaned = re.sub(r"`[^`\n]+`", " ", cleaned)
        # Markdown links: keep link label, strip URL
        cleaned = re.sub(r"\[([^\]]+)\]\((?:file:///|https?://|mailto:|#)[^\)]+\)", r"\1", cleaned)
        # Bare URLs
        cleaned = re.sub(r"(?:file:///|https?://)\S+", " ", cleaned)

        masked.append(cleaned)
        is_prose.append(bool(cleaned.strip()))
        idx += 1

    return masked, is_prose


def detect_language(masked_lines: List[str]) -> str:
    """Detect whether masked prose is predominantly 'ru', 'en', or 'mixed'."""
    text = " ".join(masked_lines)
    ru_chars = len(re.findall(r"[а-яА-ЯёЁ]", text))
    en_chars = len(re.findall(r"[a-zA-Z]", text))
    total = ru_chars + en_chars
    if total == 0:
        return "en"
    ru_ratio = ru_chars / total
    en_ratio = en_chars / total
    if ru_ratio >= 0.70:
        return "ru"
    if en_ratio >= 0.75:
        return "en"
    return "mixed"


def _add_finding(
    findings: List[Dict[str, Any]],
    line_num: int,
    category: str,
    match_text: str,
    suggestion: str,
    weight: int,
) -> None:
    findings.append({
        "line": line_num,
        "category": category,
        "match": match_text.strip()[:100],
        "suggestion": suggestion,
        "weight": weight,
    })


def _scan_regex_bank(
    masked_lines: List[str],
    raw_lines: List[str],
    patterns: List[Tuple[str, str]],
    category: str,
    weight: int,
    findings: List[Dict[str, Any]],
    require_no_metric_on_line: bool = False,
) -> None:
    for line_idx, line in enumerate(masked_lines, 1):
        if not line.strip():
            continue
        if require_no_metric_on_line and METRIC_EVIDENCE_RE.search(raw_lines[line_idx - 1]):
            continue
        for pat, hint in patterns:
            for m in re.finditer(pat, line, re.IGNORECASE):
                _add_finding(findings, line_idx, category, m.group(0), hint, weight)


def _extract_prose_sentences(masked_lines: List[str]) -> List[Tuple[int, List[str]]]:
    """Extract sentences from prose paragraphs (skipping headings, bullets, and tables)."""
    paragraphs: List[Tuple[int, str]] = []
    buf: List[str] = []
    start_line = 1
    for i, line in enumerate(masked_lines, 1):
        s = line.strip()
        is_structural = (
            not s
            or s.startswith("#")
            or s.startswith("|")
            or re.match(r"^(?:[-*+]|\d+\.)\s+", s) is not None
            or s.startswith(">")
        )
        if is_structural:
            if buf:
                paragraphs.append((start_line, " ".join(buf)))
                buf = []
            continue
        if not buf:
            start_line = i
        buf.append(s)
    if buf:
        paragraphs.append((start_line, " ".join(buf)))

    sentences: List[Tuple[int, List[str]]] = []
    for p_line, p_text in paragraphs:
        for chunk in re.split(r"(?<=[.!?])\s+", p_text):
            words = re.findall(r"[A-Za-zА-Яа-яЁё0-9_-]+", chunk)
            if len(words) >= 3:
                sentences.append((p_line, words))
    return sentences


def _scan_structural_slop(
    raw_lines: List[str],
    masked_lines: List[str],
    lang: str,
    profile: str,
    findings: List[Dict[str, Any]],
) -> None:
    # 1. Decorative emojis in headings or list bullets (capped at 15 pts)
    emoji_pts = 0
    for i, line in enumerate(masked_lines, 1):
        s = line.strip()
        if not s or s.startswith("|"):
            continue
        if s.startswith("#") or re.match(r"^(?:[-*+]\s+(?!\[[ xX/]\])|\d+\.\s+)", s):
            emojis = DECORATIVE_EMOJI_RE.findall(s)
            if emojis and emoji_pts < 15:
                pts = min(3, 15 - emoji_pts)
                emoji_pts += pts
                _add_finding(
                    findings,
                    i,
                    "structural_slop",
                    "".join(emojis),
                    "Уберите декоративные эмодзи из заголовков и списков" if lang != "en" else "Remove decorative emoji from headings/lists",
                    pts,
                )

    # 2. Prose em-dash overuse (excluding structured file:/// / Delta Spec / bold-metadata lines)
    prose_words = 0
    prose_dashes = 0
    first_dash_line = 0
    for i, line in enumerate(masked_lines, 1):
        raw_line = raw_lines[i - 1]
        if not line.strip() or PROTECTED_LINE_DASH_RE.search(raw_line) or line.strip().startswith("|"):
            continue
        prose_words += len(re.findall(r"[A-Za-zА-Яа-яЁё0-9]+", line))
        dash_cnt = line.count("—")
        if dash_cnt > 0:
            prose_dashes += dash_cnt
            if first_dash_line == 0:
                first_dash_line = i
    if prose_dashes >= 4 and prose_words > 0 and (prose_dashes * 100.0 / prose_words) > 3.0:
        _add_finding(
            findings,
            first_dash_line,
            "structural_slop",
            f"{prose_dashes} em-dashes in {prose_words} words",
            "Сократите частоту длинных тире в обычной прозе",
            8,
        )

    # 3. Bold-lead bullet wall (>= 7 consecutive '- **X:**' items)
    if profile not in BOLD_WALL_SKIP_PROFILES:
        run_len = 0
        run_start = 0
        for i, line in enumerate(raw_lines, 1):
            if re.match(r"^\s*[-*]\s+\*\*[^*]{2,50}:\*\*", line):
                if run_len == 0:
                    run_start = i
                run_len += 1
            elif line.strip():
                if run_len >= 7:
                    _add_finding(
                        findings,
                        run_start,
                        "structural_slop",
                        f"{run_len} consecutive bold-lead bullets",
                        "Сверните длинный список «**Ключ:**» в таблицу или краткий абзац",
                        6,
                    )
                run_len = 0
        if run_len >= 7:
            _add_finding(
                findings,
                run_start,
                "structural_slop",
                f"{run_len} consecutive bold-lead bullets",
                "Сверните длинный список «**Ключ:**» в таблицу или краткий абзац",
                6,
            )

    # 4. Hollow closing cliché on last non-empty prose line
    for i in range(len(masked_lines) - 1, -1, -1):
        s = masked_lines[i].strip()
        if not s or s.startswith("#") or s.startswith("|"):
            continue
        if HOLLOW_CONCLUSION_RE.search(s):
            _add_finding(
                findings,
                i + 1,
                "structural_slop",
                s[:60],
                "Удалите шаблонную итоговую фразу; завершите фактом или следующим шагом",
                6,
            )
        break

    # 5 & 6. Overlong sentences and flat sentence burstiness
    sentences = _extract_prose_sentences(masked_lines)
    max_words = 45 if lang == "en" else 40
    long_pts = 0
    lengths: List[int] = []
    for s_line, words in sentences:
        wlen = len(words)
        lengths.append(wlen)
        if wlen > max_words and long_pts < 9:
            pts = min(3, 9 - long_pts)
            long_pts += pts
            _add_finding(
                findings,
                s_line,
                "structural_slop",
                f"{wlen}-word sentence",
                f"Разбейте предложение длиннее {max_words} слов на 2–3 коротких",
                pts,
            )

    if len(lengths) >= 6:
        mean_len = sum(lengths) / len(lengths)
        variance = sum((x - mean_len) ** 2 for x in lengths) / len(lengths)
        std_dev = math.sqrt(variance)
        if std_dev < 2.5:
            _add_finding(
                findings,
                sentences[0][0],
                "structural_slop",
                f"flat sentence rhythm (std_dev={std_dev:.2f})",
                "Чередуйте короткие (6–12 слов) и средние предложения для естественного ритма",
                6,
            )

    # 7. Unfilled template placeholders (TODO/TBD)
    ph_pts = 0
    for i, line in enumerate(masked_lines, 1):
        if not line.strip():
            continue
        for m in PLACEHOLDER_RE.finditer(line):
            if ph_pts < 15:
                pts = min(5, 15 - ph_pts)
                ph_pts += pts
                _add_finding(
                    findings,
                    i,
                    "structural_slop",
                    m.group(0),
                    "Fill in or remove the unfinished placeholder" if lang == "en" else "Заполните или удалите незавершённый плейсхолдер",
                    pts,
                )


def _compute_slop_score(findings: List[Dict[str, Any]], total_prose_words: int) -> int:
    lexical_pts = sum(f["weight"] for f in findings if f["category"] != "structural_slop")
    structural_pts = sum(f["weight"] for f in findings if f["category"] == "structural_slop")

    # Gentle length normalization only for large docs (> 1500 words) so long clean specs aren't penalized
    if total_prose_words > 1500:
        scale = 1500.0 / float(total_prose_words)
        lexical_pts = int(round(lexical_pts * scale))

    return min(100, lexical_pts + structural_pts)


def _grade_for_score(score: int) -> str:
    if score <= 15:
        return "clean"
    if score <= 25:
        return "advisory"
    if score <= 50:
        return "rewrite_recommended"
    return "heavy_slop"
