#!/usr/bin/env python3
"""Setup helper supplying non-Python framework assets as wheel data_files."""

import os
import re
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parent
ASSET_ROOTS = ("skills", "rules", "templates", "agents", ".githooks")
ROOT_MANIFESTS = ("plugin.json", "VERSION")
SKIP_DIRS = frozenset({"__pycache__", ".git", ".pytest_cache", ".ngpowers"})
_REPO = "romandavydov/ngpowers"
_INLINE = re.compile(
    r"(?P<ticks>`+).*?(?<!`)(?P=ticks)(?!`)"
    r"|(?P<open>!\[[^\]]*\]\(|\]\()"
    r"(?P<target><[^>]+>|(?:[^()\n]|\([^()]*\))+?)"
    r"(?P<end>(?:\s+[\"'][^\"']*[\"'])?\))"
)


def _rewrite_link(match, ref):
    if match["ticks"]:
        return match[0]
    target = match["target"].strip("<>")
    if target.startswith(("#", "/", "?")) or re.match(r"^[a-zA-Z][\w+.-]*:", target):
        return match[0]
    if match["open"].startswith("!"):
        base = f"https://raw.githubusercontent.com/{_REPO}/{ref}/"
    else:
        base = f"https://github.com/{_REPO}/blob/{ref}/"
    path = quote(target.removeprefix("./"), safe="/%#?&=:+,;@~")
    return f"{match['open']}{base}{path}{match['end']}"


def _build_pypi_readme(readme_path: Path = ROOT / "README.md", *, github_ref: str = "") -> str:
    """Rewrite relative Markdown images/links in README.md to GitHub URLs for PyPI."""
    if not readme_path.is_file():
        return ""
    lines = readme_path.read_text(encoding="utf-8").splitlines(keepends=True)
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    tag = f"v{version}"
    ref = tag if github_ref == f"refs/tags/{tag}" else "master"
    fence = ""
    out = []
    for line in lines:
        if fence:
            if re.fullmatch(r" {0,3}" + fence + fence[0] + r"*\s*", line):
                fence = ""
        elif opening := re.match(r" {0,3}(`{3,}|~{3,})", line):
            fence = opening[1]
        else:
            line = _INLINE.sub(lambda m: _rewrite_link(m, ref), line)
        out.append(line)
    return "".join(out)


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
    from setuptools import setup

    setup(
        data_files=_collect_framework_data_files(),
        long_description=_build_pypi_readme(github_ref=os.getenv("GITHUB_REF", "")),
        long_description_content_type="text/markdown",
    )
