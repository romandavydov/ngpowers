#!/usr/bin/env python3
"""Skill Initializer - Scaffold a new NGPowers skill directory from template."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Optional

MAX_SKILL_NAME_LEN = 64
_KEBAB_NAME_RE = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")


SKILL_TEMPLATE = """---
name: {skill_name}
description: '[TODO: Explain what this skill does and when to trigger it (max 200 B UTF-8 target, no angle brackets).]'
license: MIT
metadata:
  author: {author}
---

# {skill_title}

## Overview

[TODO: 1-2 sentences explaining what this skill enables]

## Structuring This Skill

[TODO: Choose the structure that best fits this skill's purpose. Common patterns:

**1. Workflow-Based** (best for sequential processes)
- Works well when there are clear step-by-step procedures
- Example: DOCX skill with "Workflow Decision Tree" -> "Reading" -> "Creating" -> "Editing"
- Structure: ## Overview -> ## Workflow Decision Tree -> ## Step 1 -> ## Step 2...

**2. Task-Based** (best for tool collections)
- Works well when the skill offers different operations/capabilities
- Example: PDF skill with "Quick Start" -> "Merge PDFs" -> "Split PDFs" -> "Extract Text"
- Structure: ## Overview -> ## Quick Start -> ## Task Category 1 -> ## Task Category 2...

**3. Reference/Guidelines** (best for standards or specifications)
- Works well for brand guidelines, coding standards, or requirements
- Example: Brand styling with "Brand Guidelines" -> "Colors" -> "Typography" -> "Features"
- Structure: ## Overview -> ## Guidelines -> ## Specifications -> ## Usage...

**4. Capabilities-Based** (best for integrated systems)
- Works well when the skill provides multiple interrelated features
- Example: Product Management with "Core Capabilities" -> numbered capability list
- Structure: ## Overview -> ## Core Capabilities -> ### 1. Feature -> ### 2. Feature...

Patterns can be mixed and matched as needed. Delete this entire "Structuring This Skill" section when done.]

## [TODO: Replace with the first main section based on chosen structure]

[TODO: Add content here:
- Deterministic steps with explicit MUST / MUST NOT rules
- Edge cases, missing-input / command-failure handling (fail-closed)
- Concrete examples and bounded output contract
- For built-in NGPowers skills, executable Python commands belong in `ngpowers/` and `ngpowers/cli/catalog.py`, not inside `skills/*/scripts/` (`scripts/` is allowed only for standalone custom external user skills)]

## Resources

Built-in NGPowers skills remain strictly declarative (do not place executable scripts inside `skills/ngpowers-*/`):

### references/
Documentation and reference material loaded on demand to guide agent execution.

### assets/
Templates, boilerplates, images, or data files used in agent output rather than loaded directly into context.

---

**Any unneeded directories can be deleted.** Not every skill requires both `references/` and `assets/`.
"""

EXAMPLE_REFERENCE = """# Reference Documentation for {skill_title}

This is a placeholder for detailed reference documentation.
Replace with actual reference content or delete if not needed.

## When Reference Docs Are Useful

- Detailed workflow guides or checklists
- API references and schema documentation
- Content too lengthy for main SKILL.md
- Material needed only for specific sub-tasks
"""

EXAMPLE_ASSET = """# Example Asset File

This placeholder represents where asset files are stored.
Replace with actual asset files (templates, images, fonts, etc.) or delete if not needed.

Asset files are NOT intended to be loaded into context, but rather used within
agent output.
"""


def validate_skill_name(skill_name: str) -> Optional[str]:
    """Return an error message if skill_name is invalid, or None if valid."""
    if not skill_name:
        return "Skill name cannot be empty."
    if any(ch in skill_name for ch in ("/", "\\")) or ".." in skill_name:
        return f"Invalid skill name '{skill_name}': path separators and '..' are forbidden."
    if len(skill_name) > MAX_SKILL_NAME_LEN:
        return f"Skill name '{skill_name}' exceeds max length ({len(skill_name)} > {MAX_SKILL_NAME_LEN} chars)."
    if not _KEBAB_NAME_RE.fullmatch(skill_name):
        return (
            f"Invalid skill name '{skill_name}': use lowercase letters, digits, "
            "and single hyphens only (kebab-case)."
        )
    return None


def title_case_skill_name(skill_name: str) -> str:
    """Convert hyphenated skill name to Title Case for display."""
    return " ".join(word.capitalize() for word in skill_name.split("-"))


def init_skill(skill_name: str, path: str, author: Optional[str] = None) -> Optional[Path]:
    """Initialize a new skill directory with template SKILL.md, references/, and assets/."""
    name_err = validate_skill_name(skill_name)
    if name_err:
        print(f"Error: {name_err}")
        return None

    base_dir = Path(path).resolve()
    skill_dir = (base_dir / skill_name).resolve()
    if skill_dir.parent != base_dir:
        print(f"Error: Resolved skill path escapes target directory: {skill_dir}")
        return None

    if skill_dir.exists():
        print(f"Error: Skill directory already exists: {skill_dir}")
        return None

    try:
        skill_dir.mkdir(parents=True, exist_ok=False)
        print(f"Created skill directory: {skill_dir}")
    except OSError as exc:
        print(f"Error creating directory: {exc}")
        return None

    skill_title = title_case_skill_name(skill_name)
    author_val = (author or "").strip() or "[TODO: Your Name or Team]"
    skill_content = SKILL_TEMPLATE.format(
        skill_name=skill_name,
        skill_title=skill_title,
        author=author_val,
    )

    try:
        (skill_dir / "SKILL.md").write_text(skill_content, encoding="utf-8")
        print("Created SKILL.md")

        references_dir = skill_dir / "references"
        references_dir.mkdir(exist_ok=True)
        (references_dir / "api_reference.md").write_text(
            EXAMPLE_REFERENCE.format(skill_title=skill_title),
            encoding="utf-8",
        )
        print("Created references/api_reference.md")

        assets_dir = skill_dir / "assets"
        assets_dir.mkdir(exist_ok=True)
        (assets_dir / "example_asset.txt").write_text(EXAMPLE_ASSET, encoding="utf-8")
        print("Created assets/example_asset.txt")
    except OSError as exc:
        print(f"Error creating skill files: {exc}")
        return None

    print(f"\nSkill '{skill_name}' initialized successfully at {skill_dir}")
    print("\nNext steps:")
    print("1. Edit SKILL.md to replace all [TODO: ...] placeholders and tighten description (<= 200 B UTF-8)")
    print("2. Customize or delete unused example files in references/ and assets/")
    print("   (For built-in NGPowers skills, put executable Python in ngpowers/ and register in ngpowers/cli/catalog.py)")
    print(f"3. Validate: ngpowers quick-validate {skill_dir} --strict")
    print(f"4. Audit:    ngpowers skill-audit --root . --skill {skill_name} --scanners auto")

    return skill_dir


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ngpowers init-skill",
        description=(
            "Scaffold a new NGPowers skill directory (SKILL.md, references/, assets/). "
            f"Skill name must be kebab-case, max {MAX_SKILL_NAME_LEN} chars, matching the directory name."
        ),
        epilog=(
            "Examples:\n"
            "  ngpowers init-skill my-new-skill --path skills\n"
            "  ngpowers init-skill my-api-helper --path ./custom-skills --author 'Platform Team'"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("skill_name", help=f"Kebab-case skill identifier (max {MAX_SKILL_NAME_LEN} chars).")
    parser.add_argument("--path", required=True, help="Parent directory where the skill folder will be created.")
    parser.add_argument("--author", default=None, help="Optional metadata.author value (defaults to neutral TODO placeholder).")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    print(f"Initializing skill: {args.skill_name}")
    print(f"Location: {args.path}\n")

    result = init_skill(args.skill_name, args.path, author=args.author)
    sys.exit(0 if result else 1)


if __name__ == "__main__":
    main()
