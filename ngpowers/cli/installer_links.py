"""Junction/symlink creation, managed skill mounting, manifests, and IDE environment constants."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional

from ngpowers.core.config import is_junction_or_symlink


SUPPORTED_ENVS: Dict[str, Dict[str, str]] = {
    "cursor": {
        "dir": ".cursor",
        "doc": ".cursor/rules/ngpowers.mdc",
        "label": "Cursor IDE",
    },
    "antigravity": {
        "dir": ".agents",
        "doc": "GEMINI.md",
        "label": "Google Antigravity / Gemini",
    },
    "claude": {
        "dir": ".claude",
        "doc": "CLAUDE.md",
        "label": "Claude Code",
    },
    "windsurf": {
        "dir": ".windsurf",
        "doc": ".windsurf/rules/ngpowers.md",
        "label": "Windsurf (Cascade)",
    },
    "opencode": {
        "dir": ".opencode",
        "doc": "AGENTS.md",
        "label": "OpenCode",
    },
    "codex": {
        "dir": ".codex",
        "doc": "AGENTS.md",
        "label": "OpenAI Codex CLI",
    },
    "qwen": {
        "dir": ".qwen",
        "doc": "QWEN.md",
        "label": "Qwen Code",
    },
    "vscode": {
        "dir": ".vscode",
        "doc": ".github/copilot-instructions.md",
        "label": "VS Code / GitHub Copilot / Continue / Roo Code",
    },
    "gigacode": {
        "dir": ".gigacode",
        "doc": "GIGACODE.md",
        "label": "GigaCode IDE (Optional)",
    },
}

LEGACY_ENTRY_DOCS = (".windsurfrules", ".github/copilot-instructions.md")

SHARED_SUBDIRS = ["templates", "rules"]

SUBDIRS_TO_LINK = ["skills", "templates", "rules"]

NATIVE_AGENT_ENVS = ("claude", "cursor", "opencode", "antigravity", "gigacode", "codex")

AGENTS_SUBDIR = "agents"

MARKER_START = "<!-- NGPowers Rules Start -->"

MARKER_END = "<!-- NGPowers Rules End -->"

MANAGED_SKILL_MARKER = ".ngpowers_managed"

_SKILL_REL_DEP_RE = re.compile(
    r"\[[^\]]+\]\(\.\./(ngpowers-[a-z0-9-]+)/(?:SKILL\.md|references/)"
)

_REQUIRED_SECURITY_CARDS = ("INDEX.md", "go.md", "js-ts-react.md", "python.md", "rust.md", "csharp.md", "devops.md", "qa.md", "sql.md", "messaging.md", "caching.md")

_REQUIRED_TEMPLATES = (
    "specs_topology.md",
    "capability_spec.md",
    "subtask_spec.md",
    "walkthrough.md",
    "service_spec.md",
    "prd.md",
    "task.md",
)

GITIGNORE_START = "# >>> NGPowers managed ignores"

GITIGNORE_END = "# <<< NGPowers managed ignores"

_INTEGRITY_REEXPORTS = frozenset({
    "_collect_missing_skill_deps",
    "_mount_single_skill",
    "_verify_and_repair_env_integrity",
    "_repair_split_workspace_roots",
    "read_link_target",
    "_classify_link_entry",
    "inspect_env_links",
    "_sync_managed_gitignore",
    "_strip_managed_gitignore",
})


def __getattr__(name: str) -> Any:
    if name in _INTEGRITY_REEXPORTS:
        from ngpowers.cli import installer_integrity
        return getattr(installer_integrity, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def get_ngpowers_home() -> str:
    env_home = os.environ.get("NGPOWERS_HOME")
    if env_home:
        return os.path.abspath(env_home)
    return os.path.abspath(os.path.join(os.path.expanduser("~"), ".ngpowers"))


def _is_managed_skill_copy(path: str) -> bool:
    """Return True if path is a real materialized NGPowers skill directory (not a junction/symlink)."""
    return (
        os.path.isdir(path)
        and not is_junction_or_symlink(path)
        and os.path.isfile(os.path.join(path, MANAGED_SKILL_MARKER))
    )


def remove_single_link(link_path: str) -> None:
    """Safely removes a single Directory Junction, symlink, or copied dir/file without deleting targets."""
    if is_junction_or_symlink(link_path):
        try:
            os.unlink(link_path)
            return
        except OSError:
            try:
                os.rmdir(link_path)
                return
            except OSError:
                return
    if os.path.isfile(link_path):
        try:
            os.unlink(link_path)
        except OSError:
            pass
    elif os.path.isdir(link_path):
        try:
            shutil.rmtree(link_path, ignore_errors=True)
        except OSError:
            pass


def _remove_dir_if_empty(dir_path: str) -> None:
    """Removes a real directory only when it is completely empty (preserves user files and junctions)."""
    if os.path.isdir(dir_path) and not is_junction_or_symlink(dir_path):
        try:
            if not os.listdir(dir_path):
                os.rmdir(dir_path)
        except OSError:
            pass


def _has_non_framework_entries(dst_dir: str, src_dir: str) -> bool:
    """Return True if dst_dir contains custom files/dirs not present in framework src_dir."""
    for root, dirs, files in os.walk(dst_dir):
        if is_junction_or_symlink(root):
            dirs[:] = []
            continue
        rel_root = os.path.relpath(root, dst_dir)
        src_root = src_dir if rel_root == "." else os.path.join(src_dir, rel_root)
        if not os.path.isdir(src_root):
            return True
        kept_dirs: List[str] = []
        for d in dirs:
            d_dst = os.path.join(root, d)
            if not os.path.exists(os.path.join(src_root, d)):
                return True
            if not is_junction_or_symlink(d_dst):
                kept_dirs.append(d)
        dirs[:] = kept_dirs
        for fn in files:
            if fn == MANAGED_SKILL_MARKER:
                continue
            if not os.path.isfile(os.path.join(src_root, fn)):
                return True
    return False


def _remove_dir_with_nested_links(dst_path: str) -> None:
    """Safely unlink nested junctions/symlinks before removing a directory tree."""
    if os.path.isdir(dst_path) and not is_junction_or_symlink(dst_path):
        for root_walk, dirs_walk, _ in os.walk(dst_path):
            kept: List[str] = []
            for d_name in dirs_walk:
                cand = os.path.join(root_walk, d_name)
                if is_junction_or_symlink(cand):
                    remove_single_link(cand)
                else:
                    kept.append(d_name)
            dirs_walk[:] = kept
        shutil.rmtree(dst_path, ignore_errors=True)


def _safe_replace_dir_with_junction(src_path: str, dst_path: str) -> None:
    """Safely remove an unlinked framework directory (unlinking nested junctions first) and mount a junction."""
    _remove_dir_with_nested_links(dst_path)
    create_symlink(src_path, dst_path, is_dir=True)


def _copy_managed_dir(src_path: str, dst_path: str, kind: str) -> None:
    """Materialize a framework asset directory as a real local copy without symlinks/junctions."""
    if is_junction_or_symlink(dst_path) or os.path.isfile(dst_path):
        remove_single_link(dst_path)
    if os.path.isdir(dst_path):
        if _is_managed_skill_copy(dst_path) or not _has_non_framework_entries(dst_path, src_path):
            _remove_dir_with_nested_links(dst_path)
            shutil.copytree(
                src_path,
                dst_path,
                ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
            )
            with open(os.path.join(dst_path, MANAGED_SKILL_MARKER), "w", encoding="utf-8") as mf:
                json.dump({"managed_by": "ngpowers", "kind": kind, "name": os.path.basename(src_path)}, mf)
        else:
            shutil.copytree(
                src_path,
                dst_path,
                dirs_exist_ok=True,
                ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
            )
        return

    os.makedirs(os.path.dirname(os.path.abspath(dst_path)), exist_ok=True)
    shutil.copytree(
        src_path,
        dst_path,
        ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
    )
    with open(os.path.join(dst_path, MANAGED_SKILL_MARKER), "w", encoding="utf-8") as mf:
        json.dump({"managed_by": "ngpowers", "kind": kind, "name": os.path.basename(src_path)}, mf)


def _sync_shared_subdir(src_path: str, dst_path: str, materialize_copies: bool = False) -> None:
    """Syncs a framework shared directory (`templates`, `rules`) as a junction/symlink or copy."""
    if not os.path.exists(src_path):
        return
    if materialize_copies:
        _copy_managed_dir(src_path, dst_path, kind="shared_subdir")
        return
    if os.path.isdir(dst_path) and not is_junction_or_symlink(dst_path):
        if not _has_non_framework_entries(dst_path, src_path):
            _safe_replace_dir_with_junction(src_path, dst_path)
            return
    create_symlink(src_path, dst_path, is_dir=True)


def cleanup_legacy_scripts_link(parent_dir: str, ngpowers_root: str) -> bool:
    """Remove a legacy dangling junction/symlink `<parent_dir>/scripts` pointing to `<ngpowers_root>/scripts`."""
    candidate = os.path.join(parent_dir, "scripts")
    if not is_junction_or_symlink(candidate):
        return False
    try:
        raw_target = os.readlink(candidate)
    except OSError:
        return False
    if raw_target.startswith("\\\\?\\"):
        raw_target = raw_target[4:]
    resolved_target = os.path.abspath(
        raw_target if os.path.isabs(raw_target) else os.path.join(parent_dir, raw_target)
    )
    expected_legacy = os.path.abspath(os.path.join(ngpowers_root, "scripts"))
    if os.path.normcase(resolved_target) != os.path.normcase(expected_legacy):
        return False
    remove_single_link(candidate)
    return True


def create_symlink(target_path: str, link_path: str, is_dir: bool = False) -> None:
    """Creates a Directory Junction (Windows) or symlink (POSIX) without file hardlinks."""
    target_path = os.path.normpath(os.path.abspath(target_path))
    link_path = os.path.normpath(os.path.abspath(link_path))

    if os.path.normcase(target_path) == os.path.normcase(link_path):
        return

    if os.path.lexists(link_path) or is_junction_or_symlink(link_path):
        if is_junction_or_symlink(link_path):
            remove_single_link(link_path)
        elif is_dir and os.path.isdir(link_path):
            for item in os.listdir(target_path):
                s_item = os.path.join(target_path, item)
                d_item = os.path.join(link_path, item)
                create_symlink(s_item, d_item, is_dir=os.path.isdir(s_item))
            return
        else:
            try:
                os.unlink(link_path)
            except OSError:
                return

    os.makedirs(os.path.dirname(link_path), exist_ok=True)
    if sys.platform == "win32":
        if is_dir:
            res = subprocess.run(
                ["cmd", "/c", "mklink", "/J", link_path, target_path],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
            if res.returncode != 0:
                shutil.copytree(target_path, link_path, dirs_exist_ok=True)
        else:
            try:
                os.symlink(target_path, link_path, target_is_directory=False)
            except OSError:
                shutil.copy2(target_path, link_path)
    else:
        os.symlink(target_path, link_path, target_is_directory=is_dir)


def ensure_editable_cli(framework_root: str) -> bool:
    pyproject_path = os.path.join(framework_root, "pyproject.toml")
    if not os.path.exists(pyproject_path):
        return False
    cmd = [
        sys.executable, "-m", "pip", "install",
        "--no-build-isolation", "--no-deps", "--quiet", "-e", framework_root,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return res.returncode == 0


def auto_discover_envs(target_dir: str) -> List[str]:
    detected = []
    for env_key, info in SUPPORTED_ENVS.items():
        if os.path.exists(os.path.join(target_dir, info["dir"])):
            detected.append(env_key)
    return detected or ["antigravity"]


def _sync_selective_skills(
    skills_dst_dir: str,
    enabled_skills: List[str],
    prev_managed: List[str],
    ngpowers_root: str,
    materialize_copies: bool = False,
) -> List[str]:
    """Mount ONLY enabled NGPowers skills into `skills_dst_dir`, preserving user custom skills."""
    if is_junction_or_symlink(skills_dst_dir):
        remove_single_link(skills_dst_dir)

    os.makedirs(skills_dst_dir, exist_ok=True)

    enabled_set = set(enabled_skills)
    for stale_name in set(prev_managed) - enabled_set:
        stale_path = os.path.join(skills_dst_dir, stale_name)
        if is_junction_or_symlink(stale_path):
            remove_single_link(stale_path)
        elif _is_managed_skill_copy(stale_path) or (stale_name.startswith("ngpowers-") and os.path.isdir(stale_path)):
            shutil.rmtree(stale_path, ignore_errors=True)

    for existing in list(os.listdir(skills_dst_dir)):
        if existing.startswith("ngpowers-") and existing not in enabled_set:
            p = os.path.join(skills_dst_dir, existing)
            if is_junction_or_symlink(p):
                remove_single_link(p)
            elif _is_managed_skill_copy(p):
                shutil.rmtree(p, ignore_errors=True)

    mounted = []
    for skill_name in enabled_skills:
        src = os.path.join(ngpowers_root, "skills", skill_name)
        dst = os.path.join(skills_dst_dir, skill_name)
        if not os.path.isdir(src):
            continue
        if materialize_copies:
            if is_junction_or_symlink(dst):
                remove_single_link(dst)
            elif os.path.isdir(dst) and (_is_managed_skill_copy(dst) or skill_name.startswith("ngpowers-")):
                shutil.rmtree(dst, ignore_errors=True)
            elif os.path.lexists(dst):
                remove_single_link(dst)
            shutil.copytree(
                src,
                dst,
                ignore=shutil.ignore_patterns(".ngpowers", "__pycache__", "*.pyc"),
            )
            with open(os.path.join(dst, MANAGED_SKILL_MARKER), "w", encoding="utf-8") as mf:
                json.dump({"managed_by": "ngpowers", "skill": skill_name}, mf)
        else:
            if _is_managed_skill_copy(dst):
                shutil.rmtree(dst, ignore_errors=True)
            create_symlink(src, dst, is_dir=True)
        mounted.append(skill_name)
    return mounted


def _load_manifest(ngpowers_dir: str) -> Dict[str, Any]:
    path = os.path.join(ngpowers_dir, ".installed_manifest.json")
    if os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    return {}


def _save_manifest(ngpowers_dir: str, manifest: Dict[str, Any]) -> None:
    path = os.path.join(ngpowers_dir, ".installed_manifest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2, ensure_ascii=False)


def remove_ngpowers_links(link_path: str, src_path: str, managed_names: Optional[set] = None) -> None:
    link_path = os.path.normpath(os.path.abspath(link_path))
    src_path = os.path.normpath(os.path.abspath(src_path))
    if not os.path.lexists(link_path) and not is_junction_or_symlink(link_path):
        return

    if is_junction_or_symlink(link_path):
        remove_single_link(link_path)
        return

    from ngpowers.core.template_packs import is_managed_templates_pack_dir, remove_managed_templates_dir
    if is_managed_templates_pack_dir(link_path):
        remove_managed_templates_dir(link_path, src_path, keep_dir_if_nonempty=True)
        return

    if _is_managed_skill_copy(link_path):
        if os.path.basename(link_path).startswith("ngpowers-") or not _has_non_framework_entries(link_path, src_path):
            shutil.rmtree(link_path, ignore_errors=True)
            return
        marker_file = os.path.join(link_path, MANAGED_SKILL_MARKER)
        if os.path.isfile(marker_file):
            try:
                os.unlink(marker_file)
            except OSError:
                pass

    if os.path.isfile(link_path):
        remove_single_link(link_path)
        return

    if os.path.isdir(link_path):
        ng_items = set(os.listdir(src_path)) if os.path.exists(src_path) and os.path.isdir(src_path) else set()
        managed_set = set(managed_names) if managed_names else set()
        ng_items |= managed_set
        for item in list(os.listdir(link_path)):
            item_path = os.path.join(link_path, item)
            if _is_managed_skill_copy(item_path):
                shutil.rmtree(item_path, ignore_errors=True)
                continue
            if (
                item in managed_set
                and item.startswith("ngpowers-")
                and os.path.isdir(item_path)
                and not is_junction_or_symlink(item_path)
            ):
                shutil.rmtree(item_path, ignore_errors=True)
                continue
            if item.startswith("ngpowers-") or item in ng_items:
                item_src = os.path.join(src_path, item)
                remove_ngpowers_links(item_path, item_src, managed_names=managed_names)
