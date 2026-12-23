"""Filesystem, junction/symlink, cache isolation, and port/service helpers for git worktrees."""

import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    find_git_root as _cfg_find_git_root,
    get_project_root as _cfg_get_project_root,
    is_junction_or_symlink,
    normalize_node_modules_mode,
    normalize_python_venv_mode,
)
from ngpowers.core.state_db import resolve_db_path as _state_resolve_db_path
from ngpowers.core.utils import run_subprocess


def _validate_branch_name(branch_name):
    """Validate a Git branch name against flag injection, traversal, and shell metacharacters."""
    if not isinstance(branch_name, str) or not branch_name:
        raise ValueError(f"Unsafe branch name: {branch_name!r}")
    if branch_name.startswith("-") or ".." in branch_name or "\\" in branch_name:
        raise ValueError(f"Unsafe branch name: {branch_name!r}")
    forbidden = set(";&|$`<>()\"'*?[]~^:")
    for ch in branch_name:
        if ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in forbidden:
            raise ValueError(f"Unsafe branch name: {branch_name!r}")
    return branch_name

def run_cmd(cmd, cwd=None, quiet=False):
    if not quiet:
        print(f"Running: {cmd}")
    ok, out, err = run_subprocess(cmd, cwd=cwd)
    if not ok and not quiet:
        print(f"Error: {err.strip()}", file=sys.stderr)
    return ok, out, err

def _dir_entry_is_link_or_junction(entry):
    """Return True when an os.DirEntry is a symlink or Windows Directory Junction."""
    if entry.is_symlink():
        return True
    if hasattr(entry, "is_junction") and entry.is_junction():
        return True
    if platform.system() == "Windows":
        try:
            st = entry.stat(follow_symlinks=False)
            if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                return True
        except OSError:
            pass
    return False

def remove_junction_or_link(dest):
    """Safely remove a junction or symlink across Windows, macOS, and Linux without deleting target contents."""
    if not dest:
        return True
    if not os.path.lexists(dest) and not is_junction_or_symlink(dest):
        return True
    if not is_junction_or_symlink(dest):
        print(f"Refusing to unlink non-link path: {dest}", file=sys.stderr)
        return False
    if platform.system() == "Windows":
        if os.path.islink(dest) and not os.path.isdir(dest):
            try:
                os.unlink(dest)
                return True
            except OSError:
                pass
        try:
            os.rmdir(dest)
            return True
        except OSError:
            success, _, _ = run_cmd(["cmd", "/c", "rmdir", os.path.abspath(dest)])
            return success
    try:
        os.unlink(dest)
        return True
    except OSError as e:
        print(f"Failed to unlink {dest}: {e}", file=sys.stderr)
        return False

def handle_remove_readonly(func, path, exc_info):
    """Handler for shutil.rmtree to unlock read-only files on Windows and POSIX."""
    import stat
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception as e:
        print(f"Warning: Could not remove path {path}: {e}", file=sys.stderr)

def _unlink_readonly_file(path):
    import stat
    try:
        os.unlink(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)
        os.unlink(path)

def _safe_rmtree(path):
    """Safely remove a real directory tree without ever traversing into junctions or symlinks."""
    if not path or (not os.path.lexists(path) and not is_junction_or_symlink(path)):
        return True
    if is_junction_or_symlink(path):
        return remove_junction_or_link(path)
    if not os.path.isdir(path):
        try:
            _unlink_readonly_file(path)
            return True
        except OSError as exc:
            print(f"Failed to remove file {path}: {exc}", file=sys.stderr)
            return False

    if platform.system() != "Windows" or sys.version_info >= (3, 12):
        try:
            if sys.version_info >= (3, 12):
                def _onexc(func, p, exc):
                    handle_remove_readonly(func, p, (type(exc), exc, exc.__traceback__))
                shutil.rmtree(path, onexc=_onexc)
            else:
                shutil.rmtree(path, onerror=handle_remove_readonly)
            return not os.path.lexists(path)
        except OSError as exc:
            print(f"Failed to remove directory {path}: {exc}", file=sys.stderr)
            return False

    # Windows + Python < 3.12: unlink junctions manually so we never delete target contents.
    ok = True
    try:
        with os.scandir(path) as it:
            entries = list(it)
    except OSError as exc:
        print(f"Failed to scan directory {path}: {exc}", file=sys.stderr)
        return False

    for entry in entries:
        if _dir_entry_is_link_or_junction(entry):
            if not remove_junction_or_link(entry.path):
                ok = False
        elif entry.is_dir(follow_symlinks=False):
            if not _safe_rmtree(entry.path):
                ok = False
        else:
            try:
                _unlink_readonly_file(entry.path)
            except OSError as exc:
                print(f"Warning: Could not remove path {entry.path}: {exc}", file=sys.stderr)
                ok = False
    try:
        os.rmdir(path)
    except PermissionError:
        import stat
        try:
            os.chmod(path, stat.S_IWRITE)
            os.rmdir(path)
        except OSError as exc:
            print(f"Warning: Could not remove directory {path}: {exc}", file=sys.stderr)
            ok = False
    except OSError as exc:
        print(f"Warning: Could not remove directory {path}: {exc}", file=sys.stderr)
        ok = False
    return ok

def create_junction(src, dest, quiet=False):
    if os.path.lexists(dest) or is_junction_or_symlink(dest):
        if is_junction_or_symlink(dest):
            if not remove_junction_or_link(dest):
                print(f"Failed to remove existing symlink/junction {dest}")
                return False
        else:
            print(f"Destination {dest} already exists and is a real directory/file. Skipping link creation.")
            return False

    os.makedirs(os.path.dirname(os.path.abspath(dest)), exist_ok=True)
    if platform.system() == "Windows":
        success, _, _ = run_cmd(
            ["cmd", "/c", "mklink", "/j", os.path.abspath(dest), os.path.abspath(src)],
            quiet=quiet,
        )
        return success
    else:
        try:
            os.symlink(os.path.abspath(src), os.path.abspath(dest))
            if not quiet:
                print(f"Linked: {dest} -> {src}")
            return True
        except Exception as e:
            print(f"Failed to create symlink: {e}")
            return False

_SYMLINK_SENSITIVE_PACKAGES = frozenset({
    "vite", "vitest", "jest", "ts-jest", "next", "nuxt", "astro",
    "svelte", "webpack", "rspack", "turbopack", "parcel", "esbuild",
    "rollup", "tsx", "tsup", "ts-node", "playwright", "react",
    "react-dom", "react-router", "react-router-dom", "vue",
})

_SYMLINK_SENSITIVE_PREFIXES = (
    "@vitest/", "@vitejs/", "@jest/", "@sveltejs/", "@remix-run/",
    "@rspack/", "@playwright/", "@angular/", "@testing-library/",
    "@tailwindcss/",
)

_SYMLINK_SENSITIVE_CONFIG_STEMS = (
    "vite.config", "vitest.config", "jest.config", "next.config",
    "nuxt.config", "astro.config", "svelte.config", "playwright.config",
    "webpack.config", "rspack.config",
)

_JS_CONFIG_EXTS = (".js", ".mjs", ".cjs", ".ts", ".mts", ".cts")

_SCRIPT_RUNNER_RX = re.compile(
    r"\b(?:vite|vitest|jest|next|nuxt|astro|playwright|webpack|rspack|tsx|tsup)\b",
    re.IGNORECASE,
)

_NODE_MODULES_CACHE_DIRS = frozenset({".vite", ".cache", ".turbo"})

def _package_requires_isolated_node_modules(pkg_dir, main_node_modules=None):
    """
    Return True when a JS/TS package uses ESM or realpath-sensitive tooling (Vite, Vitest,
    Jest, Next.js, Playwright, pnpm, etc.) where symlinked/junctioned node_modules causes
    dual-instance or fs.allow failures across Windows, macOS, and Linux.
    """
    if not pkg_dir or not os.path.isdir(pkg_dir):
        return False

    pkg_json_path = os.path.join(pkg_dir, "package.json")
    if os.path.isfile(pkg_json_path):
        try:
            with open(pkg_json_path, "r", encoding="utf-8", errors="ignore") as f:
                pkg = json.load(f)
        except (OSError, json.JSONDecodeError):
            pkg = {}
        if isinstance(pkg, dict):
            if str(pkg.get("type") or "").strip().lower() == "module":
                return True
            for dep_key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                deps = pkg.get(dep_key)
                if not isinstance(deps, dict):
                    continue
                for name in deps.keys():
                    lname = str(name).strip().lower()
                    if lname in _SYMLINK_SENSITIVE_PACKAGES or lname.startswith(_SYMLINK_SENSITIVE_PREFIXES):
                        return True
            scripts = pkg.get("scripts")
            if isinstance(scripts, dict):
                for script_cmd in scripts.values():
                    if isinstance(script_cmd, str) and _SCRIPT_RUNNER_RX.search(script_cmd):
                        return True

    for stem in _SYMLINK_SENSITIVE_CONFIG_STEMS:
        for ext in _JS_CONFIG_EXTS:
            if os.path.isfile(os.path.join(pkg_dir, f"{stem}{ext}")):
                return True

    if main_node_modules and os.path.isdir(main_node_modules):
        for marker in (".pnpm", ".vite"):
            if os.path.exists(os.path.join(main_node_modules, marker)):
                return True

    return False

def _is_subpath(candidate, parent):
    try:
        c_norm = os.path.normcase(os.path.abspath(candidate))
        p_norm = os.path.normcase(os.path.abspath(parent))
        return os.path.commonpath([c_norm, p_norm]) == p_norm
    except ValueError:
        return False

def _recreate_link_within_clone(src_link, dst_link, src_real, dst_abs):
    """Recreate an internal symlink/junction so targets inside src_real point inside dst_abs."""
    resolved = os.path.realpath(src_link)
    os.makedirs(os.path.dirname(dst_link), exist_ok=True)
    if _is_subpath(resolved, src_real):
        rel_in = os.path.relpath(resolved, src_real)
        new_target = dst_abs if rel_in == "." else os.path.join(dst_abs, rel_in)
    else:
        new_target = resolved

    is_dir = os.path.isdir(new_target) or os.path.isdir(src_link)
    if os.path.islink(src_link):
        link_val = os.path.relpath(new_target, os.path.dirname(dst_link)) if _is_subpath(resolved, src_real) else new_target
        try:
            os.symlink(link_val, dst_link, target_is_directory=is_dir)
            return True
        except OSError:
            if platform.system() == "Windows" and is_dir:
                return create_junction(new_target, dst_link, quiet=True)
            return False
    if platform.system() == "Windows":
        return create_junction(new_target, dst_link, quiet=True)
    try:
        os.symlink(new_target, dst_link, target_is_directory=is_dir)
        return True
    except OSError:
        return False

def _clone_node_modules_cow(src_dir, dst_dir):
    """Attempt native Copy-on-Write clone on macOS APFS (`cp -cR`) or Linux Btrfs/XFS (`cp -a --reflink=always`)."""
    sys_name = platform.system()
    if sys_name not in ("Darwin", "Linux"):
        return False
    cp_bin = shutil.which("cp")
    if not cp_bin:
        return False

    src_real = os.path.realpath(os.path.abspath(src_dir))
    dst_abs = os.path.abspath(dst_dir)
    os.makedirs(os.path.dirname(dst_abs), exist_ok=True)
    cmd = [cp_bin, "-cR", src_real, dst_abs] if sys_name == "Darwin" else [cp_bin, "-a", "--reflink=always", src_real, dst_abs]
    res = subprocess.run(cmd, shell=False, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if res.returncode != 0:
        if os.path.lexists(dst_abs) or is_junction_or_symlink(dst_abs):
            _safe_rmtree(dst_abs)
        return False

    for cache_name in _NODE_MODULES_CACHE_DIRS:
        cache_p = os.path.join(dst_abs, cache_name)
        if os.path.lexists(cache_p) or is_junction_or_symlink(cache_p):
            _safe_rmtree(cache_p)
    return True

def _clone_tree_isolated(src_dir, dst_dir, use_hardlinks=True):
    """
    Materialize an isolated directory tree with real directory paths so `realpath` stays inside dst_dir.
    Uses multithreaded hardlinks (`os.link`) with per-file copy fallback when `use_hardlinks=True`,
    or full `shutil.copy2` when `use_hardlinks=False`.
    """
    src_real = os.path.realpath(os.path.abspath(src_dir))
    dst_abs = os.path.abspath(dst_dir)
    file_pairs = []
    link_items = []
    try:
        os.makedirs(dst_abs, exist_ok=True)
        stack = [(src_real, dst_abs)]
        while stack:
            s_dir, d_dir = stack.pop()
            is_top = (s_dir == src_real)
            with os.scandir(s_dir) as it:
                for entry in it:
                    if is_top and entry.name in _NODE_MODULES_CACHE_DIRS:
                        continue
                    d_path = os.path.join(d_dir, entry.name)
                    if _dir_entry_is_link_or_junction(entry):
                        link_items.append((entry.path, d_path))
                    elif entry.is_dir(follow_symlinks=False):
                        os.makedirs(d_path, exist_ok=True)
                        stack.append((entry.path, d_path))
                    else:
                        file_pairs.append((entry.path, d_path))

        def _transfer_file(pair):
            s_file, d_file = pair
            if use_hardlinks:
                try:
                    os.link(s_file, d_file)
                    return
                except OSError:
                    pass
            shutil.copy2(s_file, d_file)

        if file_pairs:
            workers = min(8, max(2, (os.cpu_count() or 2) * 2))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                for _ in pool.map(_transfer_file, file_pairs):
                    pass

        for s_link, d_link in link_items:
            _recreate_link_within_clone(s_link, d_link, src_real, dst_abs)
        return True
    except Exception as exc:
        print(f"Warning: Failed isolating node_modules at {dst_abs}: {exc}", file=sys.stderr)
        _safe_rmtree(dst_abs)
        return False

def _run_offline_package_install(pkg_dir):
    """Attempt lockfile-driven offline install without executing lifecycle scripts."""
    if not pkg_dir or not os.path.isdir(pkg_dir):
        return False
    candidates = (
        ("pnpm-lock.yaml", "pnpm", ["install", "--frozen-lockfile", "--offline", "--ignore-scripts"]),
        ("package-lock.json", "npm", ["ci", "--offline", "--ignore-scripts"]),
        ("npm-shrinkwrap.json", "npm", ["ci", "--offline", "--ignore-scripts"]),
        ("yarn.lock", "yarn", ["install", "--frozen-lockfile", "--offline", "--ignore-scripts"]),
    )
    for lock_name, bin_name, extra_args in candidates:
        if os.path.isfile(os.path.join(pkg_dir, lock_name)):
            exe = shutil.which(bin_name)
            if not exe:
                continue
            ok, _, _ = run_cmd([exe, *extra_args], cwd=pkg_dir)
            if ok:
                return True
    return False

def prepare_worktree_node_modules(src_node_modules, dst_node_modules, pkg_dir, target_pkg_dir=None, mode="auto"):
    """
    Prepare `node_modules` inside a Git worktree cross-platformly (Windows, macOS, Linux).
    In `auto` mode, realpath-sensitive JS/TS tooling (Vite, Vitest, Jest, Next.js, ESM, etc.)
    automatically receives an isolated real-directory tree (CoW on macOS/Linux or hardlink/copy
    fallback) instead of an outer junction/symlink.
    """
    norm_mode = normalize_node_modules_mode(mode)
    if norm_mode == "skip":
        return "skipped"

    if norm_mode == "auto":
        effective_mode = "isolate" if _package_requires_isolated_node_modules(pkg_dir, src_node_modules) else "symlink"
    else:
        effective_mode = norm_mode

    if effective_mode == "symlink":
        if not os.path.exists(src_node_modules):
            return "skipped"
        return "symlink" if create_junction(src_node_modules, dst_node_modules) else "failed"

    # Isolated modes must replace any pre-existing junction/symlink with a real directory tree.
    if is_junction_or_symlink(dst_node_modules):
        if not remove_junction_or_link(dst_node_modules):
            return "failed"
    elif os.path.exists(dst_node_modules):
        return "existing"

    install_cwd = target_pkg_dir or os.path.dirname(os.path.abspath(dst_node_modules))
    if effective_mode == "offline_install":
        if _run_offline_package_install(install_cwd):
            return "offline_install"
        if os.path.exists(src_node_modules):
            print(f"Offline package install unavailable in {install_cwd}; falling back to isolated hardlink clone...")
            return "hardlink" if _clone_tree_isolated(src_node_modules, dst_node_modules, use_hardlinks=True) else "failed"
        return "failed"

    if not os.path.exists(src_node_modules):
        return "skipped"

    if effective_mode in ("isolate", "cow"):
        if _clone_node_modules_cow(src_node_modules, dst_node_modules):
            return "cow"
        if _clone_tree_isolated(src_node_modules, dst_node_modules, use_hardlinks=True):
            return "hardlink"
        return "failed"

    if effective_mode == "hardlink":
        return "hardlink" if _clone_tree_isolated(src_node_modules, dst_node_modules, use_hardlinks=True) else "failed"

    if effective_mode == "copy":
        return "copy" if _clone_tree_isolated(src_node_modules, dst_node_modules, use_hardlinks=False) else "failed"

    return "skipped"

def _resolve_repo_dir(repo_dir=None):
    """Resolve explicit repo_dir against cwd first, then against enclosing project_root."""
    if not repo_dir:
        return None
    if os.path.exists(repo_dir):
        return os.path.abspath(repo_dir)
    base_root = _cfg_get_project_root() if _cfg_get_project_root is not None else os.getcwd()
    cand = os.path.join(base_root, repo_dir)
    if os.path.exists(cand):
        return os.path.abspath(cand)
    return os.path.abspath(repo_dir)

def get_project_root(target_dir=None):
    """Resolve the enclosing NGPowers workspace root (polyrepo-aware)."""
    resolved_target = _resolve_repo_dir(target_dir) if target_dir else None
    if _cfg_get_project_root is not None:
        return _cfg_get_project_root(resolved_target)

    if resolved_target:
        start = os.path.abspath(resolved_target)
    elif os.environ.get("PROJECT_ROOT") and os.path.exists(os.environ["PROJECT_ROOT"]):
        start = os.path.abspath(os.environ["PROJECT_ROOT"])
    else:
        start = os.path.abspath(os.getcwd())

    curr = start
    while curr and curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)

    return start

def _get_git_repo_root(repo_dir=None):
    """Resolve the enclosing Git repository root for Git CLI operations."""
    resolved_repo = _resolve_repo_dir(repo_dir) if repo_dir else None
    if resolved_repo:
        start = os.path.abspath(resolved_repo)
    else:
        env_root = os.environ.get("PROJECT_ROOT")
        if env_root and os.path.exists(env_root) and os.path.exists(os.path.join(env_root, ".git")):
            start = os.path.abspath(env_root)
        else:
            start = os.path.abspath(os.getcwd())

    if _cfg_find_git_root is not None:
        found = _cfg_find_git_root(start)
        if found:
            return found

    curr = start
    while curr and curr != os.path.dirname(curr):
        if os.path.exists(os.path.join(curr, ".git")):
            return curr
        curr = os.path.dirname(curr)

    return get_project_root(repo_dir)

def resolve_db_path(repo_dir=None):
    return _state_resolve_db_path(project_root=get_project_root(repo_dir))

def auto_prune_worktrees(project_root):
    """Run git worktree prune to clear stale metadata when project_root is a Git repo."""
    if not project_root or not os.path.exists(os.path.join(project_root, ".git")):
        return
    run_cmd(["git", "worktree", "prune"], cwd=project_root)

def _ensure_git_info_exclude(workspace_dir, rel_path):
    """Ensure a relative path (e.g. target or ml/venv) is excluded via git info/exclude."""
    rel_clean = str(rel_path or "").replace("\\", "/").strip("/")
    if not rel_clean:
        return
    chk_ok, _, _ = run_cmd(["git", "check-ignore", "-q", rel_clean], cwd=workspace_dir, quiet=True)
    if chk_ok:
        return
    ex_ok, ex_out, _ = run_cmd(["git", "rev-parse", "--git-path", "info/exclude"], cwd=workspace_dir, quiet=True)
    if not ex_ok or not ex_out.strip():
        return
    ex_raw = ex_out.strip()
    ex_abs = ex_raw if os.path.isabs(ex_raw) else os.path.join(workspace_dir, ex_raw)
    # Git treats a symlink as a file, even when it points to a directory.
    # Anchor the exclusion so sibling projects can still track the same basename,
    # and append a trailing slash only for real directories (never for files like .env).
    target_path = os.path.join(workspace_dir, rel_clean)
    pattern = f"/{rel_clean}"
    if os.path.isdir(target_path) and not os.path.islink(target_path):
        pattern += "/"
    try:
        os.makedirs(os.path.dirname(ex_abs), exist_ok=True)
        existing = ""
        if os.path.isfile(ex_abs):
            with open(ex_abs, "r", encoding="utf-8", errors="ignore") as ef:
                existing = ef.read()
        if pattern not in existing.splitlines():
            with open(ex_abs, "a", encoding="utf-8") as ef:
                if existing and not existing.endswith("\n"):
                    ef.write("\n")
                ef.write(f"{pattern}\n")
    except OSError:
        pass

def _is_python_venv_dir(venv_path):
    """Return True when `venv` looks like a real Python virtualenv directory."""
    if not os.path.isdir(venv_path):
        return False
    markers = (
        "pyvenv.cfg",
        os.path.join("Scripts", "python.exe"),
        os.path.join("Scripts", "python"),
        os.path.join("bin", "python"),
        os.path.join("bin", "python3"),
    )
    return any(os.path.exists(os.path.join(venv_path, m)) for m in markers)

def _setup_worktree_cargo_target(project_root, git_root, workspace_dir, cargo_target_mode=None):
    """Link worktree `target/` dirs to shared Cargo cache dirs for root and nested Cargo workspaces."""
    if cargo_target_mode is False:
        return {}
    if cargo_target_mode is None:
        try:
            from ngpowers.core.config import get_worktree_settings
            mode = str(get_worktree_settings(project_root).get("cargo_target_dir", "auto") or "auto").strip()
        except Exception:
            mode = "auto"
    else:
        mode = str(cargo_target_mode).strip()

    low_mode = mode.lower()
    if low_mode in ("", "off", "none", "false", "skip"):
        return {}

    proj_abs = os.path.abspath(project_root)
    git_abs = os.path.abspath(git_root)
    repo_slug = os.path.basename(os.path.normpath(git_abs))
    is_child = os.path.normcase(git_abs) != os.path.normcase(proj_abs)
    skip_dirs = {".git", "node_modules", ".venv", "venv", "target", "__pycache__"} | set(AGENT_ENV_DIRS)

    linked = {}
    for curr_dir, dirs, files in os.walk(workspace_dir, topdown=True):
        dirs[:] = [
            d for d in sorted(dirs)
            if d not in skip_dirs and not is_junction_or_symlink(os.path.join(curr_dir, d))
        ]
        if "Cargo.toml" not in files:
            continue

        rel_dir = os.path.relpath(curr_dir, workspace_dir).replace("\\", "/")
        if rel_dir == ".":
            cache_slug = repo_slug
        else:
            rel_slug = re.sub(r"[^A-Za-z0-9._-]+", "_", rel_dir).strip("_")
            cache_slug = f"{repo_slug}__{rel_slug}" if rel_slug else repo_slug

        if low_mode == "auto":
            shared_dir = os.path.join(proj_abs, ".ngpowers", "cache", "cargo-target", cache_slug)
        elif low_mode == "main":
            shared_dir = os.path.join(git_abs, "target") if rel_dir == "." else os.path.join(git_abs, rel_dir, "target")
        else:
            base_dir = mode if os.path.isabs(mode) else os.path.join(proj_abs, mode)
            shared_dir = (
                os.path.join(os.path.abspath(base_dir), cache_slug)
                if (is_child or rel_dir != ".")
                else os.path.abspath(base_dir)
            )

        os.makedirs(shared_dir, exist_ok=True)
        wt_target = os.path.join(curr_dir, "target")
        if not (os.path.exists(wt_target) or os.path.islink(wt_target) or is_junction_or_symlink(wt_target)):
            if create_junction(shared_dir, wt_target):
                rel_target = "target" if rel_dir == "." else f"{rel_dir}/target"
                _ensure_git_info_exclude(workspace_dir, rel_target)
                print(f"[Rust Cache] Linked shared Cargo target: {wt_target} -> {shared_dir}")
        linked[rel_dir] = shared_dir
        # Prune nested Cargo member crates under this workspace root (they share this `target/`)
        dirs[:] = []

    return linked

def _setup_worktree_python_venvs(project_root, git_root, workspace_dir, python_venv_mode=None, sparse=False):
    """Link existing `.venv` / `venv` virtualenvs from main repo into worktree via safe junctions."""
    if python_venv_mode is False:
        return {}
    if python_venv_mode is None:
        try:
            from ngpowers.core.config import get_worktree_settings
            mode = normalize_python_venv_mode(get_worktree_settings(project_root).get("python_venv_mode", "auto"))
        except Exception:
            mode = "auto"
    else:
        mode = normalize_python_venv_mode(python_venv_mode)

    if mode == "off":
        return {}

    skip_dirs = {".git", "node_modules", "target", "__pycache__", ".venv", "venv"} | set(AGENT_ENV_DIRS)
    linked = {}
    for root, dirs, _ in os.walk(git_root, topdown=True):
        cand_venvs = []
        for vname in (".venv", "venv"):
            if vname in dirs:
                vpath = os.path.join(root, vname)
                if vname == ".venv" or _is_python_venv_dir(vpath):
                    cand_venvs.append(vname)

        rel_dir = os.path.relpath(root, git_root)
        target_parent = os.path.normpath(os.path.join(workspace_dir, rel_dir))
        if cand_venvs and os.path.isdir(target_parent):
            for vname in cand_venvs:
                src_venv = os.path.join(root, vname)
                dst_venv = os.path.join(target_parent, vname)
                if not (os.path.exists(dst_venv) or os.path.islink(dst_venv) or is_junction_or_symlink(dst_venv)):
                    if create_junction(src_venv, dst_venv):
                        rel_dir_posix = rel_dir.replace("\\", "/")
                        rel_venv = vname if rel_dir_posix == "." else f"{rel_dir_posix}/{vname}"
                        _ensure_git_info_exclude(workspace_dir, rel_venv)
                        linked[rel_venv] = src_venv
                        print(f"[Python Venv] Linked shared virtualenv: {dst_venv} -> {src_venv}")

        dirs[:] = [
            d for d in sorted(dirs)
            if d not in skip_dirs and not is_junction_or_symlink(os.path.join(root, d))
        ]

    return linked

def _get_workspaces_root(project_root):
    """Resolve the configured workspaces directory for `project_root`."""
    try:
        from ngpowers.core.config import get_worktree_settings
        return get_worktree_settings(project_root)["workspace_dir"]
    except Exception:
        return os.path.join(os.path.abspath(project_root), ".ngpowers", "workspaces")

def _normalize_stream_slug(stream):
    """Normalize an optional stream name (backend, frontend, tests, dba) into a safe slug."""
    if not stream:
        return ""
    import re
    return re.sub(r"[^a-zA-Z0-9._-]+", "-", str(stream).strip().lower()).strip("-")

def _apply_stream_to_branch(branch_name, stream_slug):
    """Append --<stream> suffix to branch_name when a stream is specified and not yet present."""
    if not stream_slug:
        return branch_name
    suffix = f"--{stream_slug}"
    if str(branch_name).lower().endswith(suffix.lower()):
        return branch_name
    return f"{branch_name}{suffix}"

def _resolve_worktree_workspace_dir(project_root, git_root, branch_name, task_id=None, stream=None):
    """Resolve the isolated worktree path, namespacing child repos in polyrepos."""
    ws_root = _get_workspaces_root(project_root)
    stream_slug = _normalize_stream_slug(stream)
    is_child_repo = os.path.normcase(os.path.abspath(git_root)) != os.path.normcase(os.path.abspath(project_root))
    if is_child_repo:
        repo_name = os.path.basename(os.path.normpath(os.path.abspath(git_root)))
        clean_tid = ""
        if task_id:
            try:
                from ngpowers.core.config import validate_safe_identifier
                clean_tid = validate_safe_identifier(str(task_id), "task_id")
            except Exception:
                clean_tid = str(task_id).strip().strip("/\\")
        if clean_tid and stream_slug:
            ns_prefix = f"{clean_tid}--{stream_slug}"
        else:
            ns_prefix = clean_tid if clean_tid else branch_name
        return os.path.join(ws_root, ns_prefix, repo_name)
    return os.path.join(ws_root, branch_name)

def is_port_available(port: int, host: str = "127.0.0.1") -> bool:
    """Return True when TCP `port` can be bound on `host` (works on Windows, macOS, and Linux)."""
    if not (1 <= int(port) <= 65535):
        return False
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((host, int(port)))
        return True
    except OSError:
        return False
    finally:
        sock.close()

def find_available_port(start_port: int, reserved=None, max_attempts: int = 200, host: str = "127.0.0.1") -> int:
    """Find the lowest free TCP port >= `start_port` not in `reserved`."""
    used = set(reserved or ())
    port = max(1024, int(start_port))
    for _ in range(max_attempts):
        if port > 65535:
            break
        if port not in used and is_port_available(port, host=host):
            return port
        port += 1
    return int(start_port)

_ENV_PORT_KEYS = frozenset({"PORT", "SERVER_PORT", "APP_PORT"})

def _rewrite_env_ports(env_path: str, wt_index: int = 1, reserved_ports=None):
    """Rewrite PORT/SERVER_PORT/APP_PORT and SERVER_ADDRESS=<host>:<port> in an env file."""
    reserved = reserved_ports if reserved_ports is not None else set()
    env_lines = []
    changed = []
    with open(env_path, "r", encoding="utf-8", errors="ignore") as ef:
        for line in ef:
            stripped = line.strip()
            if not stripped or stripped.startswith("#") or "=" not in stripped:
                env_lines.append(line)
                continue
            key, val = stripped.split("=", 1)
            key_clean = key.strip()
            val_clean = val.strip().strip('"').strip("'")
            if key_clean in _ENV_PORT_KEYS:
                try:
                    base_port = int(val_clean)
                    new_port = find_available_port(base_port + wt_index, reserved=reserved)
                    reserved.add(new_port)
                    env_lines.append(f"{key_clean}={new_port}\n")
                    changed.append((key_clean, new_port))
                    continue
                except ValueError:
                    pass
            elif key_clean == "SERVER_ADDRESS" and ":" in val_clean:
                host_part, port_part = val_clean.rsplit(":", 1)
                try:
                    base_port = int(port_part.strip())
                    new_port = find_available_port(base_port + wt_index, reserved=reserved)
                    reserved.add(new_port)
                    env_lines.append(f"{key_clean}={host_part}:{new_port}\n")
                    changed.append((key_clean, new_port))
                    continue
                except ValueError:
                    pass
            env_lines.append(line)
    return env_lines, changed

def _collect_env_ports(workspace_dir: str):
    """Extract configured numeric ports from `.env*` files in `workspace_dir`."""
    ports = []
    if not workspace_dir or not os.path.isdir(workspace_dir):
        return ports
    for fname in sorted(os.listdir(workspace_dir)):
        if not fname.startswith(".env"):
            continue
        fpath = os.path.join(workspace_dir, fname)
        if not os.path.isfile(fpath):
            continue
        try:
            with open(fpath, "r", encoding="utf-8", errors="ignore") as ef:
                for line in ef:
                    stripped = line.strip()
                    if not stripped or stripped.startswith("#") or "=" not in stripped:
                        continue
                    key, val = stripped.split("=", 1)
                    key_clean = key.strip()
                    val_clean = val.strip().strip('"').strip("'")
                    if key_clean in _ENV_PORT_KEYS:
                        try:
                            ports.append(int(val_clean))
                        except ValueError:
                            pass
                    elif key_clean == "SERVER_ADDRESS" and ":" in val_clean:
                        try:
                            ports.append(int(val_clean.rsplit(":", 1)[1].strip()))
                        except ValueError:
                            pass
        except OSError:
            pass
    return sorted(set(ports))

def _find_branch_worktree_dir(repo_root: str, branch_name: str):
    """Locate the directory where `refs/heads/<branch_name>` is checked out via `git worktree list --porcelain`."""
    ok, out, _ = run_cmd(["git", "worktree", "list", "--porcelain"], cwd=repo_root)
    if not ok or not out:
        return None
    target_ref = f"refs/heads/{branch_name}"
    curr_wt = None
    for raw_line in out.splitlines():
        line = raw_line.strip()
        if line.startswith("worktree "):
            curr_wt = line[len("worktree "):].strip()
        elif line.startswith("branch ") and curr_wt:
            if line[len("branch "):].strip() == target_ref and os.path.isdir(curr_wt):
                return curr_wt
        elif not line:
            curr_wt = None
    return None

def _resolve_worktree_dir_for_branch(branch_name: str, repo_dir=None) -> str:
    """Resolve the active worktree directory for a branch across single-repo, polyrepo, and stream layouts."""
    clean_branch = _validate_branch_name(branch_name)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    ws_root = _get_workspaces_root(project_root)

    if os.path.exists(os.path.join(git_root, ".git")):
        wt_checkout = _find_branch_worktree_dir(git_root, clean_branch)
        if wt_checkout and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(git_root)):
            return wt_checkout
    else:
        try:
            from ngpowers.core.config import discover_git_repos
            child_repos = discover_git_repos(project_root)
        except Exception:
            child_repos = []
        for repo in child_repos:
            r_path = repo["path"]
            wt_checkout = _find_branch_worktree_dir(r_path, clean_branch)
            if wt_checkout and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(r_path)):
                return wt_checkout

    db_path = resolve_db_path(repo_dir)
    if db_path and os.path.isfile(db_path):
        try:
            from ngpowers.core.state_db import StateDB
            with StateDB(db_path) as db:
                row = db.run_query(
                    "SELECT worktree_path FROM task_worktrees "
                    "WHERE branch_name = ? "
                    "ORDER BY CASE WHEN LOWER(COALESCE(status, '')) = 'active' THEN 0 ELSE 1 END, id DESC LIMIT 1;",
                    (clean_branch,),
                    fetch_all=False,
                )
            if row and row[0]:
                raw_wt = str(row[0]).strip()
                abs_wt = os.path.abspath(raw_wt if os.path.isabs(raw_wt) else os.path.join(project_root, raw_wt))
                if os.path.isdir(abs_wt):
                    return abs_wt
        except Exception:
            pass

    return os.path.join(ws_root, clean_branch)

def stop_worktree_services(branch_name=None, repo_dir=None, workspace_dir=None, as_json: bool = False):
    """Cross-platform teardown of docker compose services and port status check for a worktree."""
    target_dir = workspace_dir
    if not target_dir:
        if branch_name:
            target_dir = _resolve_worktree_dir_for_branch(branch_name, repo_dir=repo_dir)
        else:
            target_dir = get_project_root(repo_dir)

    compose_stopped = False
    compose_msg = "no compose file"
    for cname in ("docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"):
        cpath = os.path.join(target_dir, cname)
        if os.path.isfile(cpath):
            if shutil.which("docker"):
                ok, out, err = run_subprocess(["docker", "compose", "-f", cpath, "down"], cwd=target_dir)
                compose_stopped = ok
                compose_msg = "docker compose down succeeded" if ok else f"docker compose down failed: {err or out}"
            else:
                compose_msg = "docker executable not found"
            break

    configured_ports = _collect_env_ports(target_dir)
    busy_ports = [p for p in configured_ports if not is_port_available(p)]
    result = {
        "status": "success",
        "workspace_dir": target_dir,
        "compose_stopped": compose_stopped,
        "compose_detail": compose_msg,
        "configured_ports": configured_ports,
        "busy_ports": busy_ports,
    }
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"Worktree services ({target_dir}): {compose_msg}; busy_ports={busy_ports}")
    return result
