#!/usr/bin/env python3
"""Setup helper supplying non-Python framework assets as wheel data_files."""

from pathlib import Path
from setuptools import setup

ROOT = Path(__file__).resolve().parent
ASSET_ROOTS = ("scripts", "skills", "rules", "templates", "agents", ".githooks")
ROOT_MANIFESTS = ("plugin.json", "VERSION")
SKIP_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".ngpowers"})


def _collect_framework_data_files():
    """Collect framework skills, rules, templates, hooks, and scripts under share/ngpowers."""
    grouped = {}

    root_files = [str((ROOT / name).relative_to(ROOT).as_posix()) for name in ROOT_MANIFESTS if (ROOT / name).is_file()]
    if root_files:
        grouped["share/ngpowers"] = root_files

    for base_name in ASSET_ROOTS:
        base_dir = ROOT / base_name
        if not base_dir.is_dir():
            continue
        for current_dir in sorted([base_dir, *(p for p in base_dir.rglob("*") if p.is_dir())]):
            parts = current_dir.relative_to(ROOT).parts
            if any(part in SKIP_DIRS or part.endswith(".egg-info") for part in parts):
                continue
            files = [
                p.relative_to(ROOT).as_posix()
                for p in sorted(current_dir.iterdir())
                if p.is_file() and p.suffix.lower() not in (".pyc", ".pyo")
            ]
            if files:
                target = f"share/ngpowers/{current_dir.relative_to(ROOT).as_posix()}"
                grouped[target] = files

    return sorted(grouped.items())


if __name__ == "__main__":
    setup(data_files=_collect_framework_data_files())
