#!/usr/bin/env python3
import os
import sys

# Dynamic framework & project root path resolution
def _bootstrap_ngpowers():
    for start in (os.environ.get("FRAMEWORK_ROOT", ""), os.path.realpath(__file__), os.path.abspath(__file__), os.getcwd()):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)

_bootstrap_ngpowers()
"""
Quick validation script for skills - minimal version
"""

import sys
import os
import re
from pathlib import Path
import yaml


_GUARDRAIL_RE = re.compile(
    r"\b(?:"
    r"errors?|fail(?:s|ed|ing|ure|back)?|fallbacks?|edge\s+cases?|"
    r"must\s+not|do\s+not|never|avoid|forbidden|boundar(?:y|ies)|"
    r"missing|empty|stop(?:s|ped|ping)?|(?<!code )block(?:s|ed|ing)?|"
    r"escalat(?:e|es|ed|ing|ion)"
    r")\b",
    re.IGNORECASE,
)


def inspect_skill(skill_path):
    """Validate skill structure and collect non-breaking quality warnings."""
    skill_path = Path(skill_path)

    skill_md = skill_path / "SKILL.md"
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
    if not re.match(r"^[a-z0-9-]+$", name):
        return False, f"Name '{name}' should be hyphen-case (lowercase letters, digits, and hyphens only)", []
    if name.startswith("-") or name.endswith("-") or "--" in name:
        return False, f"Name '{name}' cannot start/end with hyphen or contain consecutive hyphens", []

    description = str(metadata.get("description") or "").strip()
    if not description:
        return False, "Missing 'description' in frontmatter", []
    if "<" in description or ">" in description:
        return False, "Description cannot contain angle brackets (< or >)", []

    warnings = []
    desc_bytes = len(description.encode("utf-8"))
    if desc_bytes > 250:
        warnings.append(f"Description is {desc_bytes} bytes (> 250 B); tighten for Turn-0 budget.")

    line_count = len(content.splitlines())
    if line_count > 180:
        warnings.append(f"SKILL.md has {line_count} lines (> 180); move details into references/.")

    if not _GUARDRAIL_RE.search(content[match.end():]):
        warnings.append("Missing explicit edge-case or guardrail guidance (e.g., error/fallback/MUST NOT/boundary).")

    return True, "Skill is valid!", warnings


def validate_skill(skill_path, strict=False):
    """Validate skill structure and YAML frontmatter."""
    valid, message, warnings = inspect_skill(skill_path)
    if not valid:
        return False, message
    if strict and warnings:
        return False, f"Strict validation failed: {'; '.join(warnings)}"
    return True, message


if __name__ == "__main__":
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
