#!/usr/bin/env python3
"""Skill Packager - Create a distributable zip archive of a validated skill folder."""

from __future__ import annotations

import argparse
import os
import sys
import zipfile
from pathlib import Path
from typing import List, Optional

from ngpowers.skills_tools.quick_validate import validate_skill

MAX_PACKAGE_FILE_BYTES = 10 * 1024 * 1024  # 10 MB
SKIP_PACKAGE_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", "node_modules", ".venv", "venv"})
SKIP_PACKAGE_EXTS = frozenset({".pyc", ".pyo"})
SKIP_PACKAGE_NAMES = frozenset({".DS_Store", "Thumbs.db"})


def _collect_package_files(skill_path: Path) -> List[Path]:
    """Collect safe, non-symlink, non-cache files inside skill_path."""
    collected: List[Path] = []
    for root, dirs, fnames in os.walk(skill_path, followlinks=False):
        root_p = Path(root)
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_PACKAGE_DIRS
            and not d.endswith(".egg-info")
            and not (root_p / d).is_symlink()
        )
        for fname in sorted(fnames):
            if fname in SKIP_PACKAGE_NAMES:
                continue
            fpath = root_p / fname
            if fpath.is_symlink() or fpath.suffix.lower() in SKIP_PACKAGE_EXTS:
                continue
            collected.append(fpath)
    return collected


def package_skill(
    skill_path: str | Path,
    output_dir: Optional[str | Path] = None,
    strict: bool = True,
) -> Optional[Path]:
    """Package a validated skill folder into a zip file."""
    resolved = Path(skill_path).resolve()

    if not resolved.exists():
        print(f"Error: Skill folder not found: {resolved}")
        return None
    if not resolved.is_dir():
        print(f"Error: Path is not a directory: {resolved}")
        return None
    if not (resolved / "SKILL.md").exists():
        print(f"Error: SKILL.md not found in {resolved}")
        return None

    print("Validating skill...")
    valid, message = validate_skill(resolved, strict=strict)
    if not valid:
        print(f"Validation failed: {message}")
        print("Please fix the validation errors before packaging.")
        return None
    print(f"{message}\n")

    files = _collect_package_files(resolved)
    for fpath in files:
        try:
            fsize = fpath.stat().st_size
        except OSError as exc:
            print(f"Error inspecting file {fpath}: {exc}")
            return None
        if fsize > MAX_PACKAGE_FILE_BYTES:
            rel_f = fpath.relative_to(resolved).as_posix()
            print(
                f"Error: File '{rel_f}' exceeds max package size "
                f"({fsize} > {MAX_PACKAGE_FILE_BYTES} bytes)."
            )
            return None

    skill_name = resolved.name
    if output_dir:
        output_path = Path(output_dir).resolve()
        output_path.mkdir(parents=True, exist_ok=True)
    else:
        output_path = Path.cwd()

    zip_filename = output_path / f"{skill_name}.zip"

    try:
        with zipfile.ZipFile(zip_filename, "w", zipfile.ZIP_DEFLATED) as zipf:
            for fpath in files:
                arcname = fpath.relative_to(resolved.parent)
                zipf.write(fpath, arcname)
                print(f"  Added: {arcname}")
        print(f"\nSuccessfully packaged skill to: {zip_filename}")
        return zip_filename
    except OSError as exc:
        if zip_filename.exists():
            try:
                zip_filename.unlink()
            except OSError:
                pass
        print(f"Error creating zip file: {exc}")
        return None


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ngpowers package-skill",
        description="Package a validated NGPowers skill directory into a zip archive.",
        epilog=(
            "Examples:\n"
            "  ngpowers package-skill skills/my-skill\n"
            "  ngpowers package-skill skills/my-skill ./dist\n"
            "  ngpowers package-skill skills/my-skill ./dist --no-strict"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("skill_path", help="Path to the skill directory.")
    parser.add_argument("output_dir", nargs="?", default=None, help="Output directory for the zip archive (defaults to cwd).")
    parser.add_argument("--no-strict", action="store_true", help="Allow validation warnings when packaging.")
    return parser


def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    print(f"Packaging skill: {args.skill_path}")
    if args.output_dir:
        print(f"Output directory: {args.output_dir}")
    print()

    result = package_skill(args.skill_path, args.output_dir, strict=not args.no_strict)
    sys.exit(0 if result else 1)


if __name__ == "__main__":
    main()
