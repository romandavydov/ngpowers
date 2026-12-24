#!/usr/bin/env python3
"""Quick structural validator for NGPowers skills."""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import List, Tuple

import yaml

MAX_SKILL_NAME_LEN = 64
_KEBAB_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
_TODO_RE = re.compile(r"\[TODO\b", re.IGNORECASE)
_INLINE_CODE_RE = re.compile(r"``[^\n]*?``|`[^`\n]+`")


def _strip_markdown_code(text: str) -> str:
    """Strip fenced code blocks and inline code spans so prose checks skip quoted examples."""
    kept: List[str] = []
    in_fence = False
    fence_char = ""
    for line in text.splitlines():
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
            kept.append(_INLINE_CODE_RE.sub("", line))
    return "\n".join(kept)

_GUARDRAIL_RE = re.compile(
    r"\b(?:"
    r"fail(?:s|ed|ing|ure|back|-closed)?|fallbacks?|edge\s+cases?|"
    r"must\s+not|do\s+not|never|avoid|forbidden|prohibit(?:ed)?|boundar(?:y|ies)|guardrails?|"
    r"stop(?:s|ped|ping)?|(?<!code )block(?:s|ed|ing)?|"
    r"escalat(?:e|es|ed|ing|ion)"
    r")\b",
    re.IGNORECASE,
)


def inspect_skill(skill_path: str | Path) -> Tuple[bool, str, List[str]]:
    """Validate skill structure and collect non-breaking quality warnings."""
    skill_dir = Path(skill_path)

    skill_md = skill_dir / "SKILL.md"
    if not skill_md.exists():
        return False, "SKILL.md not found", []

    content = skill_md.read_text(encoding="utf-8")
    if not content.startswith("---"):
        return False, "No YAML frontmatter found", []

    match = re.match(r"^---\r?\n(.*?)\r?\n---(?:\r?\n|$)", content, re.DOTALL)
    if not match:
        return False, "Invalid frontmatter format", []

    try:
        metadata = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return False, f"Invalid YAML frontmatter: {exc}", []

    if not isinstance(metadata, dict):
        return False, "YAML frontmatter must be a mapping", []

    name = str(metadata.get("name") or "").strip()
    if not name:
        return False, "Missing 'name' in frontmatter", []
    if len(name) > MAX_SKILL_NAME_LEN:
        return False, f"Name '{name}' exceeds max length ({len(name)} > {MAX_SKILL_NAME_LEN} chars)", []
    if not _KEBAB_NAME_RE.fullmatch(name):
        return False, f"Name '{name}' should be hyphen-case (lowercase letters, digits, and single hyphens only)", []

    dir_name = skill_dir.resolve().name
    if name != dir_name:
        return False, f"Frontmatter name '{name}' does not match directory '{dir_name}'", []

    description = str(metadata.get("description") or "").strip()
    if not description:
        return False, "Missing 'description' in frontmatter", []
    if "<" in description or ">" in description:
        return False, "Description cannot contain angle brackets (< or >)", []

    body = content[match.end():]
    warnings: List[str] = []
    desc_bytes = len(description.encode("utf-8"))
    if desc_bytes > 250:
        warnings.append(f"Description is {desc_bytes} bytes (> 250 B); tighten for Turn-0 budget.")

    line_count = len(content.splitlines())
    if line_count > 180:
        warnings.append(f"SKILL.md has {line_count} lines (> 180); move details into references/.")

    stripped_body = _strip_markdown_code(body)
    if _TODO_RE.search(description) or _TODO_RE.search(stripped_body):
        warnings.append("Unresolved [TODO...] placeholder found in SKILL.md.")

    if not _GUARDRAIL_RE.search(stripped_body):
        warnings.append("Missing explicit edge-case or guardrail guidance (e.g., error/fallback/MUST NOT/boundary).")

    return True, "Skill is valid!", warnings


def validate_skill(skill_path: str | Path, strict: bool = False) -> Tuple[bool, str]:
    """Validate skill structure and YAML frontmatter."""
    valid, message, warnings = inspect_skill(skill_path)
    if not valid:
        return False, message
    if strict and warnings:
        return False, f"Strict validation failed: {'; '.join(warnings)}"
    return True, message


def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--strict"]
    strict_mode = "--strict" in sys.argv[1:]
    if len(args) >= 1 and args[0] in ("-h", "--help"):
        print("Usage: ngpowers quick-validate <skill_directory> [--strict]")
        sys.exit(0)
    if len(args) != 1:
        print("Usage: ngpowers quick-validate <skill_directory> [--strict]")
        sys.exit(1)

    valid, message, warnings = inspect_skill(args[0])
    for w in warnings:
        print(f"WARN: {w}")
    if valid and strict_mode and warnings:
        print("Strict validation failed due to warnings above.")
        sys.exit(1)
    print(message)
    sys.exit(0 if valid else 1)


if __name__ == "__main__":
    main()
