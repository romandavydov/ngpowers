#!/usr/bin/env python3
import os
import re
import sys
import json
import argparse
import subprocess
import shutil
import platform
from concurrent.futures import ThreadPoolExecutor

script_dir = os.path.dirname(os.path.realpath(__file__))
if script_dir not in sys.path:
    sys.path.insert(0, script_dir)

try:
    from load_config import (
        AGENT_ENV_DIRS,
        bootstrap_framework_paths,
        find_git_root as _cfg_find_git_root,
        get_project_root as _cfg_get_project_root,
        is_junction_or_symlink,
        normalize_node_modules_mode,
        normalize_python_venv_mode,
    )
    bootstrap_framework_paths()
except ImportError:
    AGENT_ENV_DIRS = frozenset({
        ".ngpowers", ".agents", ".cursor", ".claude", ".windsurf",
        ".opencode", ".qwen", ".vscode", ".gigacode", ".worktrees",
    })
    _cfg_get_project_root = None
    _cfg_find_git_root = None

    def normalize_node_modules_mode(raw_mode):
        aliases = {
            "auto": "auto",
            "isolate": "isolate",
            "isolated": "isolate",
            "clone": "isolate",
            "cow": "cow",
            "hardlink": "hardlink",
            "copy": "copy",
            "offline_install": "offline_install",
            "offline": "offline_install",
            "symlink": "symlink",
            "junction": "symlink",
            "skip": "skip",
            "none": "skip",
        }
        return aliases.get(str(raw_mode or "auto").strip().lower(), "auto")

    def normalize_python_venv_mode(raw_mode):
        if raw_mode is False:
            return "off"
        if raw_mode is None or raw_mode is True:
            return "auto"
        key = str(raw_mode).strip().lower()
        if not key or key in ("off", "none", "skip", "false"):
            return "off"
        if key in ("symlink", "junction"):
            return "symlink"
        return "auto"

    def is_junction_or_symlink(path):
        if not path:
            return False
        if os.path.islink(path):
            return True
        if hasattr(os.path, "isjunction") and os.path.isjunction(path):
            return True
        if platform.system() == "Windows":
            try:
                st = os.lstat(path)
                if hasattr(st, "st_file_attributes") and (st.st_file_attributes & 0x400):
                    return True
            except OSError:
                pass
        return False

try:
    from state_db import resolve_db_path as _state_resolve_db_path
except ImportError:
    _state_resolve_db_path = None

try:
    from task_lifecycle import TaskLifecycleFSM
except ImportError:
    TaskLifecycleFSM = None

try:
    from load_config import get_docs_path, get_docs_config
except ImportError:
    def get_docs_path(doc_type="active", project_root=None):
        return os.path.join(project_root or os.getcwd(), "docs", "active")
    def get_docs_config(project_root=None):
        return {"active_dir": "docs/active"}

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
    use_shell = isinstance(cmd, str)
    res = subprocess.run(
        cmd,
        shell=use_shell,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=cwd,
    )
    if res.returncode != 0:
        if not quiet:
            print(f"Error: {res.stderr.strip()}", file=sys.stderr)
        return False, res.stdout, res.stderr
    return True, res.stdout, res.stderr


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
    project_root = get_project_root(repo_dir)
    if _state_resolve_db_path is not None:
        return _state_resolve_db_path(project_root=project_root)
    if os.path.exists(os.path.join(project_root, ".ngpowers")):
        db_dir = ".ngpowers"
    elif os.path.exists(os.path.join(project_root, ".agents")):
        db_dir = ".agents"
    else:
        db_dir = ".ngpowers"
    return os.path.join(project_root, db_dir, "state.db")

def auto_prune_worktrees(project_root):
    """Run git worktree prune to clear stale metadata when project_root is a Git repo."""
    if not project_root or not os.path.exists(os.path.join(project_root, ".git")):
        return
    run_cmd(["git", "worktree", "prune"], cwd=project_root)


def _parse_link_tasks(link_tasks):
    """Parse ['comp=TASK-ID', ...] or dict into {comp_lower: (comp_raw, task_id)}."""
    parsed = {}
    if not link_tasks:
        return parsed
    if isinstance(link_tasks, dict):
        for k, v in link_tasks.items():
            ck = str(k or "").strip()
            tv = str(v or "").strip()
            if ck and tv:
                parsed[ck.lower()] = (ck, tv)
        return parsed
    items = [link_tasks] if isinstance(link_tasks, str) else list(link_tasks)
    for raw in items:
        s = str(raw or "").strip()
        if not s:
            continue
        if "=" not in s:
            raise ValueError(f"Invalid --link-task format '{s}': expected '<component>=<TASK-ID>'")
        comp_raw, tid_raw = s.split("=", 1)
        ck = comp_raw.strip()
        tv = tid_raw.strip()
        if not ck or not tv:
            raise ValueError(f"Invalid --link-task format '{s}': expected '<component>=<TASK-ID>'")
        parsed[ck.lower()] = (ck, tv)
    return parsed


def _resolve_upstream_task_worktree(project_root, comp_name, upstream_task_id, db_path=None):
    """Locate an active upstream task's worktree directory for a polyrepo dependency component."""
    comp_low = str(comp_name or "").strip().lower()
    tid = str(upstream_task_id or "").strip()
    if not comp_low or not tid:
        return None
    resolved_db = db_path or resolve_db_path(project_root)
    if resolved_db and os.path.isfile(resolved_db):
        try:
            from state_db import StateDB
            db = StateDB(resolved_db)
            if hasattr(db, "get_task_worktrees"):
                for wt in db.get_task_worktrees(tid, active_only=True):
                    wt_comp = str(wt.get("component") or "").strip().lower()
                    repo_base = os.path.basename(os.path.normpath(str(wt.get("repo_dir") or ""))).lower()
                    wt_raw = str(wt.get("worktree_path") or "")
                    wt_abs = os.path.abspath(wt_raw if os.path.isabs(wt_raw) else os.path.join(project_root, wt_raw))
                    wt_base = os.path.basename(os.path.normpath(wt_abs)).lower()
                    if comp_low in (wt_comp, repo_base, wt_base) and os.path.isdir(wt_abs):
                        return wt_abs
        except Exception:
            pass
    ws_root = _get_workspaces_root(project_root)
    cand = os.path.join(ws_root, tid, comp_name)
    if os.path.isdir(cand):
        return os.path.abspath(cand)
    return None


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
    pattern = f"/{rel_clean}/" if "/" in rel_clean else f"{rel_clean}/"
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
            from load_config import get_worktree_settings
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
            from load_config import get_worktree_settings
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


def _setup_polyrepo_sibling_junctions(project_root, git_root, workspace_dir, service=None, link_tasks=None):
    """Create sibling directory junctions next to workspace_dir for polyrepo depends_on or --link-task."""
    link_map = _parse_link_tasks(link_tasks)
    try:
        from load_config import load_config
        cfg = load_config(project_root) or {}
    except Exception:
        cfg = {}

    proj_type = str((cfg.get("project") or {}).get("type") or "").strip().lower()
    git_root_abs = os.path.abspath(git_root)
    proj_root_abs = os.path.abspath(project_root)
    is_polyrepo = (proj_type == "polyrepo") or (
        os.path.normcase(git_root_abs) != os.path.normcase(proj_root_abs)
    )
    if not is_polyrepo and not link_map:
        return {}

    raw_comps = cfg.get("components") or {}
    comp_map = {}
    if isinstance(raw_comps, dict):
        for name, meta in raw_comps.items():
            if isinstance(meta, dict):
                comp_map[str(name).strip().lower()] = (str(name).strip(), meta)
    elif isinstance(raw_comps, list):
        for idx, meta in enumerate(raw_comps):
            if isinstance(meta, dict):
                c_name = str(meta.get("name") or meta.get("id") or f"component-{idx}").strip()
                comp_map[c_name.lower()] = (c_name, meta)

    git_root_norm = os.path.normcase(git_root_abs)
    proj_root_norm = os.path.normcase(proj_root_abs)
    resolved_meta = {}
    if service and str(service).strip().lower() in comp_map:
        _, resolved_meta = comp_map[str(service).strip().lower()]
    else:
        for _, (c_name, c_meta) in comp_map.items():
            c_path = str(c_meta.get("path") or "").strip()
            if not c_path:
                continue
            c_abs = os.path.abspath(c_path if os.path.isabs(c_path) else os.path.join(proj_root_abs, c_path))
            if os.path.normcase(c_abs) == git_root_norm:
                resolved_meta = c_meta
                break
        if not resolved_meta:
            base_lower = os.path.basename(git_root_abs).lower()
            if base_lower in comp_map:
                _, resolved_meta = comp_map[base_lower]

    raw_deps = resolved_meta.get("depends_on") or []
    if isinstance(raw_deps, str):
        raw_deps = [raw_deps]
    dep_names = [str(d).strip() for d in raw_deps if str(d).strip()]
    seen_low = {d.lower() for d in dep_names}
    for comp_low, (comp_raw, _) in link_map.items():
        if comp_low not in seen_low:
            dep_names.append(comp_raw)
            seen_low.add(comp_low)

    if not dep_names:
        return {}

    resolved_links = {}
    ws_parent = os.path.dirname(os.path.abspath(workspace_dir))
    for dep in dep_names:
        dep_low = dep.lower()
        upstream_tid = link_map[dep_low][1] if dep_low in link_map else None
        src_dep = None
        if upstream_tid:
            src_dep = _resolve_upstream_task_worktree(project_root, dep, upstream_tid)
            if not src_dep:
                print(
                    f"[Wave Link] Warning: upstream worktree for '{dep}' in task '{upstream_tid}' not found; falling back to root.",
                    file=sys.stderr,
                )
        if not src_dep:
            _, dep_meta = comp_map.get(dep_low, (dep, {}))
            dep_rel = str(dep_meta.get("path") or dep).strip()
            if not dep_rel:
                continue
            src_dep = os.path.abspath(dep_rel if os.path.isabs(dep_rel) else os.path.join(proj_root_abs, dep_rel))
        if not os.path.isdir(src_dep):
            continue
        src_dep_norm = os.path.normcase(src_dep)
        if src_dep_norm == git_root_norm or src_dep_norm == proj_root_norm:
            continue
        dest_name = os.path.basename(os.path.normpath(src_dep))
        dest_dep = os.path.join(ws_parent, dest_name)
        if os.path.exists(dest_dep) or os.path.islink(dest_dep) or is_junction_or_symlink(dest_dep):
            if upstream_tid and is_junction_or_symlink(dest_dep):
                remove_junction_or_link(dest_dep)
            else:
                continue
        if create_junction(src_dep, dest_dep):
            if upstream_tid:
                print(f"[Wave Link] Linked '{dest_name}' -> {src_dep} (from {upstream_tid})")
                resolved_links[dest_name] = upstream_tid
            else:
                print(f"[Polyrepo Sibling] Linked dependency '{dest_name}' -> {src_dep}")
    return resolved_links


def _get_workspaces_root(project_root):
    """Resolve the configured workspaces directory for `project_root`."""
    try:
        from load_config import get_worktree_settings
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
                from load_config import validate_safe_identifier
                clean_tid = validate_safe_identifier(str(task_id), "task_id")
            except Exception:
                clean_tid = str(task_id).strip().strip("/\\")
        if clean_tid and stream_slug:
            ns_prefix = f"{clean_tid}--{stream_slug}"
        else:
            ns_prefix = clean_tid if clean_tid else branch_name
        return os.path.join(ws_root, ns_prefix, repo_name)
    return os.path.join(ws_root, branch_name)


def _get_configured_node_modules_mode(project_root):
    """Resolve worktrees.node_modules_mode from config.yml (default 'auto')."""
    try:
        from load_config import get_worktree_settings
        return normalize_node_modules_mode(get_worktree_settings(project_root).get("node_modules_mode", "auto"))
    except Exception:
        return "auto"


def setup_worktree(branch_name, repo_dir=None, service=None, sparse=False, task_id=None, node_modules_mode=None, link_tasks=None, cargo_target_dir=None, python_venv_mode=None, stream=None):
    stream_slug = _normalize_stream_slug(stream)
    branch_name = _apply_stream_to_branch(_validate_branch_name(branch_name), stream_slug)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    if not os.path.exists(os.path.join(git_root, ".git")):
        print(f"Error: Target path '{git_root}' is not a Git repository (no .git found). Pass --repo-dir <path-to-git-repo> or execute from within a Git repo.", file=sys.stderr)
        return False

    auto_prune_worktrees(git_root)

    workspace_dir = _resolve_worktree_workspace_dir(project_root, git_root, branch_name, task_id=task_id, stream=stream_slug)

    if is_junction_or_symlink(workspace_dir):
        print(f"[Polyrepo Sibling] Replacing temporary sibling link at {workspace_dir} with dedicated worktree...")
        if not remove_junction_or_link(workspace_dir):
            print(f"Failed to remove existing sibling link at: {workspace_dir}", file=sys.stderr)
            return False
    elif os.path.exists(workspace_dir):
        print(f"Workspace directory already exists: {workspace_dir}")
        return False

    # Check if branch exists accurately using rev-parse
    branch_exists, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=git_root)

    # Prepare git worktree command
    if branch_exists:
        cmd = ["git", "worktree", "add", workspace_dir, branch_name]
    else:
        cmd = ["git", "worktree", "add", workspace_dir, "-b", branch_name]

    success, _, stderr = run_cmd(cmd, cwd=git_root)
    if not success:
        if "already checked out" in stderr:
            print("Tip: If the worktree directory was manually deleted, run 'git worktree prune' to clean up Git metadata.", file=sys.stderr)
        return False

    print(f"Created worktree at: {workspace_dir}")

    # Sparse checkout configuration for service or sparse flags
    is_child_repo = os.path.normcase(os.path.abspath(git_root)) != os.path.normcase(os.path.abspath(project_root))
    if service or sparse:
        should_enable_sparse = True
        cone_dirs = []
        if is_child_repo:
            # Child repo in a polyrepo is already an isolated service repository.
            # Disable sparse-checkout by default unless --sparse is explicitly requested
            # with subdirectories that actually exist inside git_root.
            if not sparse:
                should_enable_sparse = False
            else:
                cand_dirs = [
                    d for d in (".ngpowers", "docs", "rules", "scripts")
                    if os.path.isdir(os.path.join(git_root, d))
                ]
                if service:
                    try:
                        from load_config import get_component_scope
                        scope_paths = get_component_scope(service, project_root)
                    except (ImportError, OSError):
                        scope_paths = [service]
                    for sp in scope_paths:
                        sp_norm = sp.replace("\\", "/").strip("/")
                        if sp_norm and os.path.isdir(os.path.join(git_root, sp_norm)) and sp_norm not in cand_dirs:
                            cand_dirs.append(sp_norm)
                svc_subdirs = [d for d in cand_dirs if d not in (".ngpowers", "docs", "rules", "scripts")]
                if not svc_subdirs:
                    should_enable_sparse = False
                    print(
                        f"[Sparse-Checkout] Skipping cone sparse-checkout for child repository "
                        f"'{os.path.basename(git_root)}' (no '{service}' subfolder inside repo root)."
                    )
                else:
                    cone_dirs = cand_dirs
        else:
            cone_dirs = [".ngpowers", "docs", "rules", "scripts"]
            if service:
                try:
                    from load_config import get_component_scope
                    scope_paths = get_component_scope(service, project_root)
                    for sp in scope_paths:
                        if sp not in cone_dirs:
                            cone_dirs.append(sp)
                except (ImportError, OSError) as exc:
                    print(f"Warning: get_component_scope fallback for {service}: {exc}", file=sys.stderr)
                    cone_dirs.append(service)

        if should_enable_sparse and cone_dirs:
            print(f"[Sparse-Checkout] Initializing cone sparse-checkout in worktree for service='{service or 'scoped'}'...")
            run_cmd(["git", "sparse-checkout", "init", "--cone"], cwd=workspace_dir)
            sc_ok, sc_out, sc_err = run_cmd(["git", "sparse-checkout", "set", *cone_dirs], cwd=workspace_dir)
            if sc_ok:
                print(f"[Sparse-Checkout] Activated cones: {', '.join(cone_dirs)}")
            else:
                print(f"[Sparse-Checkout] Warning: {sc_err}", file=sys.stderr)

    # Create sibling junctions for declarative polyrepo depends_on / lockstep --link-task overrides
    _setup_polyrepo_sibling_junctions(project_root, git_root, workspace_dir, service=service, link_tasks=link_tasks)

    # Link shared Rust Cargo target caches (root or monorepo subdirs) and Python virtualenvs
    _setup_worktree_cargo_target(project_root, git_root, workspace_dir, cargo_target_mode=cargo_target_dir)
    _setup_worktree_python_venvs(project_root, git_root, workspace_dir, python_venv_mode=python_venv_mode, sparse=sparse)

    # Walk through the target repository to find package.json and prepare node_modules
    effective_nm_mode = (
        normalize_node_modules_mode(node_modules_mode)
        if node_modules_mode
        else _get_configured_node_modules_mode(project_root)
    )
    ignored_wt_dirs = {".git", "node_modules", ".venv", "venv", "target", "__pycache__"} | set(AGENT_ENV_DIRS)
    for root, dirs, files in os.walk(git_root):
        # Skip hidden folders and build caches
        dirs[:] = [d for d in dirs if d not in ignored_wt_dirs]
        
        if "package.json" in files:
            rel_path = os.path.relpath(root, git_root)
            target_pkg_dir = os.path.normpath(os.path.join(workspace_dir, rel_path))
            if sparse and not os.path.isdir(target_pkg_dir):
                continue
            main_node_modules = os.path.join(root, "node_modules")
            target_node_modules = os.path.join(target_pkg_dir, "node_modules")

            if os.path.exists(main_node_modules) or effective_nm_mode == "offline_install":
                print(f"Preparing node_modules for {rel_path} (mode={effective_nm_mode})...")
                prep_strategy = prepare_worktree_node_modules(
                    main_node_modules,
                    target_node_modules,
                    pkg_dir=root,
                    target_pkg_dir=target_pkg_dir,
                    mode=effective_nm_mode,
                )
                print(f"Prepared node_modules at {rel_path} using strategy: {prep_strategy}")

            # Calculate worktree index for dynamic port offset
            workspaces_dir = _get_workspaces_root(project_root)
            wt_index = len(os.listdir(workspaces_dir)) if os.path.exists(workspaces_dir) else 1

            # Copy and apply dynamic port offset to .env files
            for file in files:
                if file.startswith(".env"):
                    src_env = os.path.join(root, file)
                    dest_env = os.path.join(workspace_dir, rel_path, file)
                    try:
                        shutil.copy2(src_env, dest_env)
                        
                        # Apply port offset to PORT, SERVER_PORT, APP_PORT lines
                        modified_env = False
                        env_lines = []
                        with open(dest_env, "r", encoding="utf-8", errors="ignore") as ef:
                            for line in ef:
                                line_str = line.strip()
                                if any(line_str.startswith(prefix) for prefix in ("PORT=", "SERVER_PORT=", "APP_PORT=")):
                                    key, val = line_str.split("=", 1)
                                    try:
                                        base_port = int(val.strip())
                                        new_port = base_port + wt_index
                                        env_lines.append(f"{key}={new_port}\n")
                                        modified_env = True
                                        print(f"Dynamic Port Offset applied: {key}={new_port} in {os.path.join(rel_path, file)}")
                                    except ValueError:
                                        env_lines.append(line)
                                else:
                                    env_lines.append(line)
                        
                        if modified_env:
                            with open(dest_env, "w", encoding="utf-8") as ef:
                                ef.writelines(env_lines)

                        print(f"Copied env file: {os.path.join(rel_path, file)}")
                    except Exception as e:
                        print(f"Failed to copy env file: {e}")

    print(f"\nWorkspace setup completed successfully!")
    print(f"To start working, change directory to: {workspace_dir}")
    return True

INTERNAL_WORKTREE_FILES = frozenset({".ngpowers_task.json", ".ngpowers_handoff.json"})
INTERNAL_NGPOWERS_STATE_FILES = frozenset({
    "state.db",
    "state.db-wal",
    "state.db-shm",
    "state.db-journal",
    "telemetry.jsonl",
    "audit.jsonl",
    "events.db",
    "events.db-wal",
    "events.db-shm",
    ".installed_manifest.json",
})
INTERNAL_NGPOWERS_SUBDIRS = frozenset({
    "workspaces",
    "reports",
    "inbox",
    "backups",
})


def _is_ignorable_worktree_path(rel_path: str) -> bool:
    """Return True for NGPowers internal manifests, runtime state/telemetry, and Python cache files."""
    norm = rel_path.replace("\\", "/").strip().strip('"')
    if " -> " in norm:
        norm = norm.split(" -> ", 1)[-1].strip().strip('"')
    norm_clean = norm.rstrip("/")
    base = os.path.basename(norm_clean)
    if base in INTERNAL_WORKTREE_FILES or norm_clean.endswith(".pyc"):
        return True
    parts = [p for p in norm_clean.split("/") if p]
    if any(p in ("__pycache__", ".pytest_cache") for p in parts):
        return True
    for idx, part in enumerate(parts):
        if part in (".ngpowers", ".agents") and idx + 1 < len(parts):
            sub = parts[idx + 1]
            if base in INTERNAL_NGPOWERS_STATE_FILES or sub in INTERNAL_NGPOWERS_SUBDIRS:
                return True
    return False


def commit_pending_worktree_changes(workspace_dir: str, commit_message: str):
    """Clean transient bytecode caches and commit pending worktree changes before merge."""
    for root_dir, dirs, _ in os.walk(workspace_dir):
        if "__pycache__" in dirs:
            shutil.rmtree(os.path.join(root_dir, "__pycache__"), ignore_errors=True)
    ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=workspace_dir)
    if not ok_st or not st_out.strip():
        return True, ""
    pending = [
        ln for ln in st_out.splitlines()
        if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
    ]
    if not pending:
        return True, ""
    run_cmd(
        [
            "git",
            "add",
            "-A",
            "--",
            ".",
            ":!.ngpowers_task.json",
            ":!.ngpowers_handoff.json",
            ":!.ngpowers/state.db",
            ":!.ngpowers/state.db-wal",
            ":!.ngpowers/state.db-shm",
            ":!.ngpowers/state.db-journal",
            ":!.ngpowers/telemetry.jsonl",
        ],
        cwd=workspace_dir,
    )
    c_ok, _, c_err = run_cmd(["git", "commit", "--no-verify", "-m", commit_message], cwd=workspace_dir)
    return bool(c_ok), c_err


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


def _verify_single_repo_pre_archival_gate(
    repo_root: str,
    branch_name: str,
    force: bool = False,
    workspace_root=None,
    component=None,
):
    """Run Pre-Archival Safety Gate checks against a concrete Git repository root."""
    cfg_root = workspace_root or repo_root

    # 1. Check branch existence and dedicated worktree checkouts BEFORE touching repo_root working tree
    branch_exists, _, _ = run_cmd(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"],
        cwd=repo_root,
    )
    wt_checkout = _find_branch_worktree_dir(repo_root, branch_name)
    legacy_ws = os.path.join(_get_workspaces_root(cfg_root), branch_name)
    has_wt_checkout = bool(wt_checkout and os.path.exists(wt_checkout))
    has_legacy_ws = os.path.exists(legacy_ws)

    if not branch_exists and not has_wt_checkout and not has_legacy_ws:
        print(f"Branch '{branch_name}' does not exist in local Git repository '{repo_root}'. Skipping merge check.")
        return True, "Branch does not exist"

    # 2. Determine target_branch dynamically from config.yml (component-aware in polyrepos)
    target_branch = "master"
    try:
        from load_config import get_target_branch
        cfg_branch = get_target_branch(cfg_root, component=component)
        if cfg_branch:
            target_branch = cfg_branch
    except Exception:
        pass
    target_branch = _validate_branch_name(target_branch)

    # Auto-fallback if target_branch doesn't exist locally but develop/master/main does
    has_target, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{target_branch}"], cwd=repo_root)
    if not has_target:
        for alt_branch in ("develop", "master", "main", "trunk", "dev"):
            if alt_branch != target_branch:
                has_alt, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{alt_branch}"], cwd=repo_root)
                if has_alt:
                    target_branch = alt_branch
                    break

    # 3. Check if branch_name is already an ancestor of target_branch (merged)
    is_ancestor = False
    if branch_exists:
        is_ancestor, _, _ = run_cmd(
            ["git", "merge-base", "--is-ancestor", f"refs/heads/{branch_name}", f"refs/heads/{target_branch}"],
            cwd=repo_root,
        )

    # 4. Dirty check: always inspect dedicated worktrees; only require repo_root to be clean if
    # repo_root itself is checked out on branch_name or branch_name still needs merging into target_branch.
    if has_wt_checkout:
        check_dir = wt_checkout
        must_dirty_check = True
    elif has_legacy_ws:
        check_dir = legacy_ws
        must_dirty_check = True
    else:
        check_dir = repo_root
        cur_ok, cur_out, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=repo_root)
        current_branch = cur_out.strip() if cur_ok else ""
        must_dirty_check = (current_branch == branch_name) or (not is_ancestor)

    if must_dirty_check:
        success, stdout, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=check_dir)
        if success and stdout.strip():
            dirty_lines = [
                ln for ln in stdout.splitlines()
                if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
            ]
            if dirty_lines:
                print(f"[ERROR] Pre-Archival Gate Failed: Worktree for branch '{branch_name}' in '{repo_root}' has uncommitted changes:", file=sys.stderr)
                for line in dirty_lines[:10]:
                    print(f"   {line}", file=sys.stderr)
                if len(dirty_lines) > 10:
                    print(f"   ... and {len(dirty_lines) - 10} more files", file=sys.stderr)
                if not force:
                    print("Please commit or stash your changes in the worktree before archiving/removing.", file=sys.stderr)
                    return False, f"Uncommitted changes in worktree ({os.path.basename(repo_root)})"
                else:
                    print("Warning: Force flag set. Proceeding despite uncommitted changes.", file=sys.stderr)

    if not branch_exists:
        print(f"Branch '{branch_name}' does not exist in local Git repository '{repo_root}'. Skipping merge check.")
        return True, "Branch does not exist"

    # 5. Merge branch_name into target_branch if not already merged
    if not is_ancestor:
        print(f"Branch '{branch_name}' is not yet merged into target branch '{target_branch}' in '{repo_root}'. Merging locally now...")
        co_ok, _, co_err = run_cmd(["git", "checkout", target_branch], cwd=repo_root)
        if co_ok:
            merged_ok, stdout, stderr = run_cmd(
                ["git", "merge", branch_name, "--no-ff", "-m", f"Merge branch '{branch_name}' into {target_branch}"],
                cwd=repo_root,
            )
        else:
            merged_ok, stderr = False, co_err
        if not merged_ok:
            print(f"[ERROR] Pre-Archival Gate Failed: Cannot automatically merge branch '{branch_name}' into '{target_branch}': {stderr}", file=sys.stderr)
            if not force:
                return False, f"Merge conflict when merging '{branch_name}' into '{target_branch}'"
        else:
            print(f"[OK] Successfully merged '{branch_name}' into target branch '{target_branch}'.")

    # 6. Remote Sync Check
    has_remote, remote_out, _ = run_cmd(["git", "remote"], cwd=repo_root)
    if has_remote and "origin" in remote_out.split():
        print(f"Checking remote sync with origin for target branch '{target_branch}' in '{repo_root}'...")
        push_ok, _, push_err = run_cmd(["git", "push", "origin", target_branch], cwd=repo_root)
        if push_ok:
            print(f"[OK] Successfully pushed '{target_branch}' to origin.")
        else:
            print(f"Warning: Failed to push '{target_branch}' to origin: {push_err}", file=sys.stderr)
            if not force:
                print("Tip: Use --force if you want to bypass remote push requirement.", file=sys.stderr)
                return False, "Failed to push target_branch to remote origin"
    else:
        print(f"[OK] Local repository: no origin remote configured. Local merge into '{target_branch}' complete.")

    return True, "Gate passed"


def verify_pre_archival_gate(branch_name, force=False, repo_dir=None, workspace_root=None, component=None):
    """
    Pre-Archival Safety Gate (supports both single-repo and polyrepo workspaces):
    1. Checks for uncommitted changes in the worktree workspace (Dirty Check).
    2. Resolves target_branch dynamically from config.yml via load_config.py.
    3. Ensures local merge into target_branch (or attempts merge).
    4. If remote 'origin' is configured, pushes target_branch to origin.
    Returns (True, msg) if gate passed or merged successfully, (False, error_msg) if blocked.
    """
    branch_name = _validate_branch_name(branch_name)
    resolved_repo = _resolve_repo_dir(repo_dir) if repo_dir else None
    if resolved_repo and os.path.exists(os.path.join(resolved_repo, ".git")):
        return _verify_single_repo_pre_archival_gate(
            resolved_repo,
            branch_name,
            force=force,
            workspace_root=workspace_root,
            component=component,
        )

    project_root = get_project_root(repo_dir)
    if os.path.exists(os.path.join(project_root, ".git")):
        return _verify_single_repo_pre_archival_gate(
            project_root,
            branch_name,
            force=force,
            workspace_root=workspace_root or project_root,
            component=component,
        )

    # Polyrepo workspace: root has no .git, so resolve child Git repositories containing branch_name
    ws_root = os.path.abspath(workspace_root or repo_dir or project_root)
    try:
        from load_config import discover_git_repos
        child_repos = discover_git_repos(ws_root)
    except Exception:
        child_repos = []

    if not child_repos:
        return True, "Not a git repository"

    matched_repos = []
    for repo in child_repos:
        r_path = repo["path"]
        has_br, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=r_path)
        if has_br:
            matched_repos.append(repo)

    if not matched_repos:
        return True, f"Branch '{branch_name}' does not exist in any discovered component repository"

    for repo in matched_repos:
        comp_name = component or repo.get("component")
        ok, msg = _verify_single_repo_pre_archival_gate(
            repo["path"],
            branch_name,
            force=force,
            workspace_root=ws_root,
            component=comp_name,
        )
        if not ok:
            label = comp_name or os.path.basename(repo["path"])
            return False, f"[{label}] {msg}"

    return True, f"Gate passed ({len(matched_repos)} component repo(s))"

def _cleanup_single_worktree_dir(repo_git_root, workspace_dir):
    """Unlink internal junctions/manifests and remove a single Git worktree directory."""
    if is_junction_or_symlink(workspace_dir):
        remove_junction_or_link(workspace_dir)
        if os.path.exists(os.path.join(repo_git_root, ".git")):
            auto_prune_worktrees(repo_git_root)
        return True

    if not os.path.exists(workspace_dir):
        if os.path.exists(os.path.join(repo_git_root, ".git")):
            auto_prune_worktrees(repo_git_root)
        return True

    for internal_f in INTERNAL_WORKTREE_FILES:
        internal_p = os.path.join(workspace_dir, internal_f)
        if os.path.isfile(internal_p):
            try:
                os.unlink(internal_p)
            except OSError:
                pass
    # Walk topdown=True and prune junctions/symlinks AND isolated node_modules dirs:
    # - junctions/symlinks are unlinked safely without deleting target contents in the main repo
    # - real node_modules directories inside the worktree are removed safely via _safe_rmtree
    for root, dirs, _ in os.walk(workspace_dir, topdown=True):
        kept_dirs = []
        for d in dirs:
            dir_path = os.path.join(root, d)
            if is_junction_or_symlink(dir_path):
                remove_junction_or_link(dir_path)
            elif d == "node_modules":
                _safe_rmtree(dir_path)
            else:
                kept_dirs.append(d)
        dirs[:] = kept_dirs

    if os.path.exists(os.path.join(repo_git_root, ".git")):
        success, _, _ = run_cmd(["git", "worktree", "remove", workspace_dir, "--force"], cwd=repo_git_root)
        if not success:
            print(f"Warning: git worktree remove returned error. Ensure no processes are locking files in {workspace_dir}.", file=sys.stderr)

    if os.path.lexists(workspace_dir) or is_junction_or_symlink(workspace_dir):
        if _safe_rmtree(workspace_dir):
            print(f"Cleaned up directory: {workspace_dir}")

    if os.path.exists(os.path.join(repo_git_root, ".git")):
        auto_prune_worktrees(repo_git_root)
    return True


def _cleanup_orphaned_sibling_junctions(parent_dir):
    """Unlink sibling junctions in parent_dir only when no real (non-junction) entries remain."""
    if not parent_dir or not os.path.isdir(parent_dir):
        return
    try:
        entries = os.listdir(parent_dir)
    except OSError:
        return
    junctions = []
    for name in entries:
        full = os.path.join(parent_dir, name)
        if is_junction_or_symlink(full):
            junctions.append(full)
        else:
            # Shared sibling junctions must stay intact while other directories/files exist
            return
    for j_path in junctions:
        remove_junction_or_link(j_path)


def _prune_empty_workspace_parents(path_str, ws_root):
    """Remove orphaned sibling junctions and empty parent directories under `ws_root`."""
    ws_norm = os.path.normcase(os.path.abspath(ws_root)).rstrip(os.sep)
    curr = os.path.dirname(os.path.abspath(path_str))
    while curr:
        curr_norm = os.path.normcase(curr).rstrip(os.sep)
        if curr_norm != ws_norm and not curr_norm.startswith(ws_norm + os.sep):
            break
        _cleanup_orphaned_sibling_junctions(curr)
        if curr_norm == ws_norm:
            break
        try:
            if os.path.isdir(curr) and not os.listdir(curr):
                os.rmdir(curr)
                curr = os.path.dirname(curr)
            else:
                break
        except OSError:
            break


def remove_worktree(branch_name, repo_dir=None, force=False):
    branch_name = _validate_branch_name(branch_name)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    ws_root = _get_workspaces_root(project_root)

    # Run Pre-Archival Safety Gate check unless force=True
    gate_ok, gate_msg = verify_pre_archival_gate(
        branch_name,
        force=force,
        repo_dir=repo_dir,
        workspace_root=project_root,
    )
    if not gate_ok:
        print(f"Error: Pre-Archival Safety Gate blocked worktree removal for branch '{branch_name}': {gate_msg}", file=sys.stderr)
        return False

    if os.path.exists(os.path.join(git_root, ".git")):
        wt_checkout = _find_branch_worktree_dir(git_root, branch_name)
        if wt_checkout and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(git_root)):
            workspace_dir = wt_checkout
        else:
            workspace_dir = os.path.join(ws_root, branch_name)

        if not os.path.exists(workspace_dir):
            print(f"Workspace directory does not exist: {workspace_dir}")
            auto_prune_worktrees(git_root)
        else:
            _cleanup_single_worktree_dir(git_root, workspace_dir)
            _prune_empty_workspace_parents(workspace_dir, ws_root)
    else:
        # Polyrepo workspace: clean up linked worktrees for branch_name across all component repos
        try:
            from load_config import discover_git_repos
            child_repos = discover_git_repos(project_root)
        except Exception:
            child_repos = []

        removed_any = False
        for repo in child_repos:
            r_path = repo["path"]
            wt_checkout = _find_branch_worktree_dir(r_path, branch_name)
            if wt_checkout and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(r_path)):
                _cleanup_single_worktree_dir(r_path, wt_checkout)
                _prune_empty_workspace_parents(wt_checkout, ws_root)
                removed_any = True

        cand_ws = os.path.join(ws_root, branch_name)
        if os.path.exists(cand_ws):
            _cleanup_single_worktree_dir(project_root, cand_ws)
            _prune_empty_workspace_parents(cand_ws, ws_root)
            removed_any = True

        if not removed_any:
            print(f"Workspace directory does not exist for branch: {branch_name}")
            for repo in child_repos:
                if os.path.exists(os.path.join(repo["path"], ".git")):
                    auto_prune_worktrees(repo["path"])

    # Update SQLite task database record for this branch to completed / worktree removed
    task_id = None
    db_path = resolve_db_path(repo_dir)
    if os.path.exists(db_path):
        try:
            from state_db import StateDB
            db = StateDB(db_path)
            row = db.run_query("SELECT task_id FROM tasks WHERE branch_name = ?;", (branch_name,), fetch_all=False)
            if row and row[0]:
                task_id = row[0]
            else:
                wt_row = db.run_query(
                    "SELECT task_id FROM task_worktrees WHERE branch_name = ? ORDER BY id DESC LIMIT 1;",
                    (branch_name,),
                    fetch_all=False,
                )
                if wt_row and wt_row[0]:
                    task_id = wt_row[0]
            if task_id:
                repo_filter = git_root if os.path.exists(os.path.join(git_root, ".git")) else None
                db.update_task_worktree_status(task_id, branch_name, "removed", repo_dir=repo_filter)
                remaining_active = db.get_task_worktrees(task_id, active_only=True)
                if not remaining_active:
                    db.update_task_state(task_id, phase=4, status="completed")
            else:
                db.run_query(
                    "UPDATE tasks SET status = 'completed', current_phase = 4, updated_at = CURRENT_TIMESTAMP WHERE branch_name = ?;",
                    (branch_name,),
                    commit=True
                )
        except Exception as e:
            print(f"Warning DB update error: {e}", file=sys.stderr)

    # Archive decisions and transition task lifecycle if active task folder exists
    if TaskLifecycleFSM:
        active_rel = "docs/active"
        try:
            from load_config import get_docs_path
            active_rel = get_docs_path("active", project_root)
        except Exception:
            pass
        candidates = []
        if task_id:
            candidates.append(task_id)
        candidates.extend([branch_name, branch_name.split("/")[-1]])
        for t_cand in candidates:
            task_dir = os.path.join(project_root, active_rel, t_cand)
            if os.path.isdir(task_dir):
                try:
                    fsm = TaskLifecycleFSM(project_root=project_root)
                    fsm.archive_adrs(t_cand)
                    try:
                        fsm.transition(t_cand, "CONSOLIDATED", note=f"Worktree for {branch_name} merged and archived")
                    except Exception:
                        pass
                    print(f"[Task Lifecycle] Archived decisions and consolidated task '{t_cand}'.")
                except Exception as e:
                    print(f"[Task Lifecycle] Notice: {e}", file=sys.stderr)
                break

    return True

def list_worktrees(repo_dir=None):
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    if os.path.exists(os.path.join(git_root, ".git")):
        auto_prune_worktrees(git_root)
        success, stdout, _ = run_cmd(["git", "worktree", "list"], cwd=git_root)
        if success:
            print(stdout)
        return success

    try:
        from load_config import discover_git_repos
        repos = discover_git_repos(project_root)
    except Exception:
        repos = []
    if not repos:
        print("No Git repositories found in workspace.")
        return True
    all_ok = True
    for repo in repos:
        r_path = repo["path"]
        comp = repo.get("component") or os.path.basename(r_path)
        auto_prune_worktrees(r_path)
        ok, stdout, _ = run_cmd(["git", "worktree", "list"], cwd=r_path)
        if ok and stdout.strip():
            print(f"[{comp}]")
            print(stdout.rstrip())
        all_ok = all_ok and ok
    return all_ok

def prune_worktrees(repo_dir=None, force=False):
    """Remove worktrees whose corresponding tasks are completed or archived."""
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    if os.path.exists(os.path.join(git_root, ".git")):
        auto_prune_worktrees(git_root)
    workspaces_dir = _get_workspaces_root(project_root)

    if not os.path.exists(workspaces_dir):
        print(f"No workspaces directory found at: {workspaces_dir}")
        return True

    db_path = resolve_db_path(repo_dir)
    completed_branches = set()
    completed_tasks = {}

    if os.path.exists(db_path):
        conn = None
        try:
            import sqlite3
            conn = sqlite3.connect(db_path, timeout=30.0)
            conn.execute("PRAGMA busy_timeout = 30000;")
            cursor = conn.cursor()
            rows = cursor.execute(
                "SELECT t.task_id, t.branch_name FROM tasks t "
                "LEFT JOIN task_artifacts ta ON t.task_id = ta.task_id "
                "WHERE LOWER(COALESCE(t.status, '')) IN ('completed', 'archived', 'closed', 'merged', 'cancelled') "
                "OR ta.artifact_dir LIKE 'docs/archive%';"
            ).fetchall()
            for r in rows:
                tid = (r[0] or "").strip()
                br = (r[1] or "").strip()
                if br:
                    completed_branches.add(br)
                if tid:
                    completed_tasks[tid] = br
        except Exception as e:
            print(f"Warning DB query error: {e}", file=sys.stderr)
        finally:
            if conn:
                conn.close()

    pruned_count = 0
    pruned_branches = set()
    try:
        from load_config import discover_git_repos, list_repo_worktrees, read_worktree_task_manifest
        repos = [{"path": git_root, "component": None}] if os.path.exists(os.path.join(git_root, ".git")) else discover_git_repos(project_root)
    except Exception:
        repos = []

    for repo in repos:
        r_path = repo["path"]
        if os.path.exists(os.path.join(r_path, ".git")):
            auto_prune_worktrees(r_path)
        for wt in list_repo_worktrees(r_path):
            if wt.get("is_main"):
                continue
            wt_br = wt.get("branch", "")
            manifest = read_worktree_task_manifest(wt["path"])
            m_tid = str(manifest.get("task_id") or "").strip()
            m_br = str(manifest.get("branch") or "").strip()
            manifest_matches_wt = bool(m_tid) and not (wt_br and m_br and m_br != wt_br)
            completed_tid_branch = completed_tasks.get(m_tid, "") if manifest_matches_wt else ""
            manifest_completed = (
                manifest_matches_wt
                and m_tid in completed_tasks
                and (not wt_br or wt_br == completed_tid_branch or wt_br in completed_branches)
            )
            if (wt_br and wt_br in completed_branches) or manifest_completed:
                target_br = wt_br or completed_tid_branch
                if target_br and target_br not in pruned_branches:
                    print(f"Pruning completed/archived worktree for branch: {target_br}")
                    if remove_worktree(target_br, r_path, force=force):
                        pruned_branches.add(target_br)
                        pruned_count += 1

    # Fallback for top-level directories matching completed branch names directly
    for entry_name in sorted(os.listdir(workspaces_dir)):
        if entry_name in completed_branches and entry_name not in pruned_branches:
            print(f"Pruning completed/archived worktree for branch: {entry_name}")
            if remove_worktree(entry_name, repo_dir, force=force):
                pruned_branches.add(entry_name)
                pruned_count += 1

    if os.path.exists(db_path):
        try:
            from state_db import StateDB
            StateDB(db_path).reconcile_task_worktrees(project_root=project_root)
        except Exception as e:
            print(f"Warning DB reconcile error: {e}", file=sys.stderr)

    print(f"Prune completed. Removed {pruned_count} worktree(s).")
    return True

def spawn_worktree(branch_name, task_id=None, title=None, repo_dir=None, service=None, sparse=False, track=None, node_modules_mode=None, link_tasks=None, cargo_target_dir=None, python_venv_mode=None, stream=None):
    """Programmatically setup a worktree workspace and initialize task state in SQLite."""
    stream_slug = _normalize_stream_slug(stream)
    branch_name = _apply_stream_to_branch(branch_name, stream_slug)
    print(f"Spawning isolated worktree workspace for branch: {branch_name} (service='{service or 'all'}', stream='{stream_slug or 'default'}')...")
    requested_task_id = task_id
    success = setup_worktree(
        branch_name,
        repo_dir,
        service=service,
        sparse=sparse,
        task_id=requested_task_id,
        node_modules_mode=node_modules_mode,
        link_tasks=link_tasks,
        cargo_target_dir=cargo_target_dir,
        python_venv_mode=python_venv_mode,
        stream=stream_slug,
    )
    if not success:
        return False

    db_path = resolve_db_path(repo_dir)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    workspace_dir = _resolve_worktree_workspace_dir(project_root, git_root, branch_name, task_id=requested_task_id, stream=stream_slug)

    try:
        rel_repo = os.path.relpath(git_root, project_root).replace("\\", "/")
        if rel_repo.startswith(".."):
            rel_repo = os.path.abspath(git_root)
    except ValueError:
        rel_repo = os.path.abspath(git_root)

    if not task_id:
        import uuid
        task_id = f"TASK-{uuid.uuid4().hex[:6].upper()}"

    explicit_title = title
    if not title:
        title = f"Parallel Task for {branch_name}"

    try:
        from state_db import StateDB
        db = StateDB(db_path)
        existing_row = db.run_query(
            "SELECT branch_name, current_phase, status FROM tasks WHERE task_id = ?;",
            (task_id,),
            fetch_all=False
        )
        existing_branch = (existing_row[0] or "").strip() if existing_row else ""
        existing_phase = existing_row[1] if existing_row and existing_row[1] is not None else 0

        cols_rows = db.run_query("PRAGMA table_info(tasks);")
        cols = [r[1] for r in (cols_rows or [])]
        if existing_row:
            set_clauses = ["updated_at = CURRENT_TIMESTAMP"]
            params = []
            # Preserve existing non-stub branch_name; fill only when empty or a base branch placeholder
            if existing_branch.lower() in ("", "main", "master", "develop", "dev", "trunk", "head"):
                set_clauses.append("branch_name = ?")
                params.append(branch_name)
            if track and "track" in cols:
                set_clauses.append("track = ?")
                params.append(track)
            if "title" in cols and explicit_title:
                set_clauses.append("title = ?")
                params.append(explicit_title)
            params.append(task_id)
            db.run_query(
                f"UPDATE tasks SET {', '.join(set_clauses)} WHERE task_id = ?;",
                tuple(params),
                commit=True,
            )
            target_phase = existing_phase
        else:
            db.init_task(task_id, branch_name, track=track or "full")
            if "title" in cols and title:
                db.run_query("UPDATE tasks SET title = ? WHERE task_id = ?;", (title, task_id), commit=True)
            target_phase = 0
        db.register_task_worktree(
            task_id=task_id,
            repo_dir=rel_repo,
            branch_name=branch_name,
            worktree_path=workspace_dir,
            component=service or "",
            status="active",
            stream=stream_slug,
        )
        db.get_artifact_dir(task_id)
        print(f"Initialized task {task_id} ('{title}') in SQLite state DB (phase={target_phase}).")
    except Exception as e:
        print(f"Warning: Failed to initialize state DB record: {e}", file=sys.stderr)

    # Initialize or preserve deterministic TaskLifecycleFSM
    if TaskLifecycleFSM:
        try:
            fsm = TaskLifecycleFSM(project_root=project_root)
            fsm_state = fsm.init_task(task_id, title=explicit_title or "", preserve_existing=True)
            curr_fsm = fsm_state.get("current_state", "DISCOVERY")
            if curr_fsm == "SPEC_DRAFTED":
                fsm_state = fsm.transition(
                    task_id,
                    "DEV_TESTING",
                    actor="worktree_manager",
                    note=f"Worktree spawned for branch {branch_name}"
                )
                curr_fsm = fsm_state.get("current_state", "DEV_TESTING")
            print(f"[Task Lifecycle] Task {task_id} FSM state: {curr_fsm}.")
        except Exception as e:
            print(f"Warning: Failed to initialize TaskLifecycleFSM: {e}", file=sys.stderr)

    # Write self-contained task manifest .ngpowers_task.json inside worktree root
    manifest_path = os.path.join(workspace_dir, ".ngpowers_task.json")
    try:
        import json
        from datetime import datetime
        manifest = {
            "task_id": task_id,
            "branch": branch_name,
            "title": title,
            "stream": stream_slug,
            "created_at": datetime.now().isoformat(),
            "workspace_path": os.path.relpath(workspace_dir, project_root)
        }
        wt_target_link = os.path.join(workspace_dir, "target")
        if os.path.isfile(os.path.join(workspace_dir, "Cargo.toml")) and is_junction_or_symlink(wt_target_link):
            manifest["cargo_target_dir"] = os.path.realpath(wt_target_link)

        cargo_dirs = {}
        venv_dirs = {}
        scan_skip = {".git", "node_modules", "target", "__pycache__", ".venv", "venv"} | set(AGENT_ENV_DIRS)
        for cur_dir, cur_sub, cur_files in os.walk(workspace_dir, topdown=True):
            rel_cur = os.path.relpath(cur_dir, workspace_dir).replace("\\", "/")
            if "Cargo.toml" in cur_files:
                t_link = os.path.join(cur_dir, "target")
                if is_junction_or_symlink(t_link):
                    cargo_dirs[rel_cur] = os.path.realpath(t_link)
            for vname in (".venv", "venv"):
                if vname in cur_sub:
                    v_link = os.path.join(cur_dir, vname)
                    if is_junction_or_symlink(v_link):
                        rel_v = vname if rel_cur == "." else f"{rel_cur}/{vname}"
                        venv_dirs[rel_v] = os.path.realpath(v_link)
            cur_sub[:] = [
                d for d in sorted(cur_sub)
                if d not in scan_skip and not is_junction_or_symlink(os.path.join(cur_dir, d))
            ]

        if cargo_dirs and (len(cargo_dirs) > 1 or "." not in cargo_dirs):
            manifest["cargo_target_dirs"] = cargo_dirs
        if venv_dirs:
            manifest["python_venvs"] = venv_dirs

        parsed_links = _parse_link_tasks(link_tasks)
        if parsed_links:
            manifest["linked_tasks"] = {raw_c: tid for _, (raw_c, tid) in parsed_links.items()}
        with open(manifest_path, "w", encoding="utf-8") as mf:
            json.dump(manifest, mf, indent=2, ensure_ascii=False)
        print(f"Created task manifest file: .ngpowers_task.json")
    except Exception as e:
        print(f"Warning: Failed to write .ngpowers_task.json manifest: {e}", file=sys.stderr)

    print(f"Worktree spawn complete. Path: {workspace_dir}")
    return True

def show_dashboard(as_json=False):
    """Render dashboard matrix of active worktrees."""
    try:
        import worktree_dashboard
        data = worktree_dashboard.generate_dashboard_data()
        if as_json:
            import json
            print(json.dumps(data, indent=2))
        else:
            print(worktree_dashboard.render_dashboard_text(data))
    except Exception as e:
        print(f"Error rendering dashboard: {e}", file=sys.stderr)

def check_overlaps(as_json=False):
    """Check for cross-worktree file modification overlaps."""
    try:
        import worktree_dashboard
        project_root = get_project_root()
        overlaps = worktree_dashboard.get_cross_worktree_overlaps(project_root)
        if as_json:
            import json
            print(json.dumps(overlaps, indent=2))
        else:
            if overlaps:
                print("[!] Cross-Worktree File Overlaps Detected:")
                for file, branches in overlaps.items():
                    print(f"  * {file} -> Modified in: {', '.join(branches)}")
            else:
                print("[OK] No file modification overlaps detected across active worktrees.")
    except Exception as e:
        print(f"Error checking overlaps: {e}", file=sys.stderr)

def merge_worktree(branch_name, force=False, repo_dir=None, local_merge=False):
    """Full lifecycle merge: Verification -> Merge/PR Push -> Task Archival -> Worktree Removal."""
    branch_name = _validate_branch_name(branch_name)
    project_root = get_project_root(repo_dir)
    git_root = _get_git_repo_root(repo_dir)
    db_path = resolve_db_path(repo_dir)

    task_id = None
    if os.path.exists(db_path):
        conn = None
        try:
            import sqlite3
            conn = sqlite3.connect(db_path, timeout=30.0)
            conn.execute("PRAGMA busy_timeout = 30000;")
            cursor = conn.cursor()
            row = cursor.execute("SELECT task_id FROM tasks WHERE branch_name = ?;", (branch_name,)).fetchone()
            if row and row[0]:
                task_id = row[0]
            else:
                wt_row = cursor.execute(
                    "SELECT task_id FROM task_worktrees WHERE branch_name = ? ORDER BY id DESC LIMIT 1;",
                    (branch_name,),
                ).fetchone()
                if wt_row and wt_row[0]:
                    task_id = wt_row[0]
        except Exception as e:
            print(f"Warning DB query error: {e}", file=sys.stderr)
        finally:
            if conn:
                conn.close()

    is_fast_track = bool(
        (task_id and (task_id.startswith("FAST-") or task_id.startswith("HOTFIX-")))
        or branch_name.startswith(("fast-track/", "hotfix/"))
    )
    if not is_fast_track and task_id and os.path.exists(db_path):
        try:
            from state_db import StateDB
            is_fast_track = (StateDB(db_path).get_task_track(task_id) or "").lower() in ("fast_track", "lite", "hotfix")
        except Exception:
            pass

    # 1. Verification Gate
    if task_id and not force and not is_fast_track:
        try:
            from validate_verify import validate_verify
            res = validate_verify(task_id, project_root, db_path)
            if not res.get("passed"):
                print(f"Error: Cannot merge branch '{branch_name}'. Phase 4 Verification Gate failed for task '{task_id}'.", file=sys.stderr)
                print(f"Details: {res.get('message')}", file=sys.stderr)
                print("Use --force to bypass verification gate if needed.", file=sys.stderr)
                return False
            print(f"[OK] Phase 4 Verification Gate passed for task {task_id}.")
        except Exception as e:
            print(f"Warning: Verification gate check error: {e}", file=sys.stderr)

    # 2. Determine target_branch & PR policy from config.yml
    target_branch = "main"
    use_pr = False
    try:
        from load_config import get_target_branch, resolve_repo_target_branch, should_use_pull_requests
        target_branch = resolve_repo_target_branch(git_root, project_root) or get_target_branch(project_root)
        use_pr = should_use_pull_requests(project_root)
    except Exception:
        pass

    target_branch = _validate_branch_name(target_branch)

    # If use_pull_requests is enabled, not local_merge, and 'origin' remote exists -> push branch for PR
    if use_pr and not local_merge:
        has_origin, origin_url, _ = run_cmd(["git", "remote", "get-url", "origin"], cwd=git_root)
        if has_origin and origin_url.strip():
            push_ok, _, push_err = run_cmd(["git", "push", "-u", "origin", branch_name], cwd=git_root)
            if not push_ok:
                print(f"Error pushing branch '{branch_name}' to origin for PR: {push_err}", file=sys.stderr)
                return False
            pr_meta = {
                "mode": "pull_request",
                "branch": branch_name,
                "target_branch": target_branch,
                "remote": origin_url.strip(),
                "task_id": task_id,
                "message": f"Branch '{branch_name}' pushed to origin. Open PR against '{target_branch}'.",
            }
            import json as _json
            print(_json.dumps(pr_meta, indent=2, ensure_ascii=False))
            return True

    # 3. Perform local Git Merge into target_branch
    print(f"Merging branch '{branch_name}' into target branch '{target_branch}'...")
    co_ok, _, co_err = run_cmd(["git", "checkout", target_branch], cwd=git_root)
    if not co_ok:
        print(f"Error checking out '{target_branch}': {co_err}", file=sys.stderr)
        return False
    success, stdout, stderr = run_cmd(["git", "merge", branch_name], cwd=git_root)
    if not success:
        print(f"Error merging branch '{branch_name}' into '{target_branch}': {stderr}", file=sys.stderr)
        return False
    print(f"[OK] Successfully merged '{branch_name}' into '{target_branch}'.")

    # 3.1. Automatically sync Delta Specs into Living Baseline Spec if present
    try:
        from sync_delta_spec import DeltaSpecSyncer
        active_rel = "docs/active"
        try:
            from load_config import get_docs_path
            active_rel = get_docs_path("active", project_root)
        except Exception:
            pass
        syncer = DeltaSpecSyncer(project_root=project_root)
        delta_candidates = []
        if task_id:
            active_dir = os.path.join(project_root, active_rel, task_id)
            if os.path.isfile(db_path):
                try:
                    from state_db import StateDB
                    art_res = StateDB(db_path).get_artifact_dir(task_id)
                    if art_res.get("status") == "success" and art_res.get("artifact_dir"):
                        raw_art = art_res["artifact_dir"]
                        active_dir = raw_art if os.path.isabs(raw_art) else os.path.join(project_root, raw_art)
                except Exception:
                    pass
            if os.path.isdir(active_dir):
                for root, _, files in os.walk(active_dir):
                    for f in files:
                        if f.endswith(".delta.md"):
                            delta_candidates.append(os.path.join(root, f))
        for d_path in delta_candidates:
            if os.path.isfile(d_path):
                sync_res = syncer.sync_scenarios(d_path)
                print(
                    f"[OK] Delta Spec '{os.path.basename(d_path)}' synced into baseline: "
                    f"{sync_res.get('added_count', 0)} added, {sync_res.get('modified_count', 0)} modified, "
                    f"{sync_res.get('removed_count', 0)} removed."
                )
    except Exception as e:
        print(f"Warning: Delta spec sync error: {e}", file=sys.stderr)

    # 4. Archive task if task_id exists (skip full artifact archival for FastTrack micro-changes without artifact dir)
    if task_id:
        try:
            if is_fast_track:
                from state_db import StateDB
                db_ft = StateDB(db_path)
                db_ft.update_task_state(task_id, phase=4, status="completed")
                print(f"[OK] Lightweight task {task_id} marked completed.")
            else:
                from archive_task import archive_task
                arc_res = archive_task(task_id, project_root, db_path)
                arc_status = arc_res.get("status")
                if arc_status == "success":
                    print(f"[OK] Task {task_id} archived: {arc_res.get('archived_dir', arc_status)}")
                else:
                    print(f"[WARN] Task {task_id} archival failed ({arc_status}): {arc_res.get('message', '')}", file=sys.stderr)
        except Exception as e:
            print(f"Warning: Archival error for task {task_id}: {e}", file=sys.stderr)

    # 5. Remove worktree
    removed = remove_worktree(branch_name, repo_dir, force=force)
    if not removed:
        print(f"Error: Merged '{branch_name}' but failed to remove worktree cleanly.", file=sys.stderr)
        return False
    try:
        from repo_skeletonizer import refresh_component_code_maps
        refresh_component_code_maps([os.path.basename(os.path.normpath(git_root))], project_root=project_root)
    except Exception:
        pass
    print(f"[OK] Full lifecycle merge complete for branch '{branch_name}'.")
    return True


def _resolve_wave_task_ids(task_ids=None, epic=None, project_root=None, db_path=None):
    ordered = []
    seen = set()
    if task_ids:
        raw_items = [task_ids] if isinstance(task_ids, str) else list(task_ids)
        for item in raw_items:
            for part in str(item or "").split(","):
                tid = part.strip()
                if tid and tid.upper() not in seen:
                    seen.add(tid.upper())
                    ordered.append(tid)
        return ordered

    if epic and db_path and os.path.isfile(db_path):
        from state_db import StateDB
        db = StateDB(db_path)
        pat = f"%{str(epic).strip()}%"
        rows = db.run_query(
            """
            SELECT t.task_id
            FROM tasks t
            LEFT JOIN task_artifacts ta ON t.task_id = ta.task_id
            WHERE LOWER(COALESCE(t.status, 'active')) NOT IN ('completed', 'archived', 'closed', 'merged', 'cancelled')
              AND (COALESCE(t.sdd_spec_id, '') LIKE ? OR COALESCE(ta.artifact_dir, '') LIKE ?)
            ORDER BY t.created_at ASC, t.task_id ASC;
            """,
            (pat, pat),
            fetch_all=True,
        ) or []
        for r in rows:
            tid = str(r[0] or "").strip()
            if tid and tid.upper() not in seen:
                seen.add(tid.upper())
                ordered.append(tid)
    return ordered


def merge_wave(task_ids=None, epic=None, project_root=None, force=False, local_merge=False, as_json=False):
    """Synchronously validate and merge an ordered wave of lockstep tasks across polyrepo worktrees."""
    root = os.path.abspath(project_root or get_project_root())
    db_path = resolve_db_path(root)
    ordered_tasks = _resolve_wave_task_ids(task_ids=task_ids, epic=epic, project_root=root, db_path=db_path)
    if not ordered_tasks:
        payload = {
            "status": "error",
            "passed": False,
            "message": "No tasks specified or active tasks matched for merge-wave.",
        }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(payload["message"], file=sys.stderr)
        return payload

    if not os.path.isfile(db_path):
        payload = {"status": "error", "passed": False, "message": f"state.db not found at {db_path}"}
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(payload["message"], file=sys.stderr)
        return payload

    from load_config import find_task_worktrees, resolve_repo_target_branch, should_use_pull_requests
    from state_db import StateDB

    db = StateDB(db_path)
    use_pr = should_use_pull_requests(root)

    # Phase A: Pre-flight validation across ALL tasks in the wave (zero mutations)
    wave_plan = []
    preflight_errors = []
    for tid in ordered_tasks:
        if hasattr(db, "reconcile_task_worktrees"):
            db.reconcile_task_worktrees(project_root=root, task_id=tid)
        reg_wts = db.get_task_worktrees(tid, active_only=True) if hasattr(db, "get_task_worktrees") else []
        db_branch = db.get_task_branch(tid) if hasattr(db, "get_task_branch") else ""

        wt_targets = []
        seen_wt = set()
        for rwt in reg_wts:
            r_raw = str(rwt.get("repo_dir") or ".")
            r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(root, r_raw))
            w_raw = str(rwt.get("worktree_path") or "")
            w_abs = os.path.abspath(w_raw if os.path.isabs(w_raw) else os.path.join(root, w_raw)) if w_raw else ""
            br = str(rwt.get("branch_name") or db_branch or "").strip()
            key = (os.path.normcase(r_abs), br)
            if br and key not in seen_wt:
                seen_wt.add(key)
                wt_targets.append({
                    "repo_abs": r_abs,
                    "worktree_path": w_abs,
                    "branch_name": br,
                    "component": rwt.get("component") or None,
                })

        if not wt_targets and db_branch:
            for dwt in find_task_worktrees(root, task_id=tid, branch_name=db_branch, resolved_db=db_path):
                r_abs = os.path.abspath(dwt.get("repo_root") or root)
                w_abs = os.path.abspath(dwt["path"])
                key = (os.path.normcase(r_abs), db_branch)
                if key not in seen_wt:
                    seen_wt.add(key)
                    wt_targets.append({
                        "repo_abs": r_abs,
                        "worktree_path": w_abs,
                        "branch_name": db_branch,
                        "component": dwt.get("component") or None,
                    })

        if not wt_targets:
            preflight_errors.append(f"{tid}: no active worktree or branch found")
            continue

        track = (db.get_task_track(tid) or "").strip().lower()
        is_fast = tid.startswith(("FAST-", "HOTFIX-")) or track in ("fast_track", "lite", "hotfix")
        if not force:
            for wt in wt_targets:
                w_dir = wt["worktree_path"]
                if w_dir and os.path.isdir(w_dir):
                    ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=w_dir, quiet=True)
                    if ok_st and st_out.strip():
                        dirty = [
                            ln for ln in st_out.splitlines()
                            if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
                        ]
                        if dirty:
                            preflight_errors.append(
                                f"{tid} ({os.path.basename(wt['repo_abs'])}): uncommitted changes in worktree ({len(dirty)} file(s))"
                            )
            if not is_fast:
                try:
                    from validate_verify import validate_verify
                    v_res = validate_verify(tid, root, db_path)
                    if not v_res.get("passed"):
                        preflight_errors.append(f"{tid}: verify gate failed — {v_res.get('message')}")
                except Exception as exc:
                    preflight_errors.append(f"{tid}: verify gate error — {exc}")

        wave_plan.append({"task_id": tid, "targets": wt_targets, "is_fast": is_fast})

    if preflight_errors:
        payload = {
            "status": "blocked",
            "passed": False,
            "tasks": ordered_tasks,
            "preflight_errors": preflight_errors,
            "message": f"Wave merge aborted at pre-flight ({len(preflight_errors)} issue(s)); zero branches merged.",
        }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(f"[BLOCKED] {payload['message']}", file=sys.stderr)
            for err in preflight_errors:
                print(f"  - {err}", file=sys.stderr)
        return payload

    # Phase B: Ordered merge & archival across wave
    merged_tasks = []
    results = []
    for item in wave_plan:
        tid = item["task_id"]
        wt_targets = item["targets"]
        is_fast = item["is_fast"]
        task_mode = "local_merge"

        for wt in wt_targets:
            r_abs = wt["repo_abs"]
            br = wt["branch_name"]
            has_origin, _, _ = run_cmd(["git", "remote", "get-url", "origin"], cwd=r_abs, quiet=True)
            if use_pr and not local_merge and has_origin:
                task_mode = "pull_request"
                p_ok, _, p_err = run_cmd(["git", "push", "-u", "origin", br], cwd=r_abs)
                if not p_ok:
                    payload = {
                        "status": "error",
                        "passed": False,
                        "failed_task": tid,
                        "merged_tasks": merged_tasks,
                        "results": results,
                        "message": f"Failed pushing '{br}' in '{r_abs}': {p_err}",
                    }
                    if as_json:
                        print(json.dumps(payload, indent=2, ensure_ascii=False))
                    return payload
                continue

            t_br = _validate_branch_name(resolve_repo_target_branch(r_abs, root, component=wt["component"]))
            co_ok, _, co_err = run_cmd(["git", "checkout", t_br], cwd=r_abs)
            if not co_ok:
                payload = {
                    "status": "error",
                    "passed": False,
                    "failed_task": tid,
                    "merged_tasks": merged_tasks,
                    "results": results,
                    "message": f"Failed checking out '{t_br}' in '{r_abs}': {co_err}",
                }
                if as_json:
                    print(json.dumps(payload, indent=2, ensure_ascii=False))
                return payload
            m_ok, _, m_err = run_cmd(
                ["git", "merge", br, "--no-ff", "-m", f"Merge branch '{br}' into {t_br}"],
                cwd=r_abs,
            )
            if not m_ok:
                payload = {
                    "status": "error",
                    "passed": False,
                    "failed_task": tid,
                    "merged_tasks": merged_tasks,
                    "results": results,
                    "message": f"Merge conflict merging '{br}' into '{t_br}' in '{r_abs}': {m_err}",
                }
                if as_json:
                    print(json.dumps(payload, indent=2, ensure_ascii=False))
                return payload

        if task_mode == "local_merge":
            if is_fast:
                db.update_task_state(tid, phase=4, status="completed")
            else:
                try:
                    from archive_task import archive_task
                    arc_res = archive_task(tid, root, db_path, force=force)
                    if arc_res.get("status") != "success":
                        payload = {
                            "status": "error",
                            "passed": False,
                            "failed_task": tid,
                            "merged_tasks": merged_tasks,
                            "results": results,
                            "message": f"Archival failed for {tid}: {arc_res.get('message', '')}",
                        }
                        if as_json:
                            print(json.dumps(payload, indent=2, ensure_ascii=False))
                        return payload
                except Exception as exc:
                    payload = {
                        "status": "error",
                        "passed": False,
                        "failed_task": tid,
                        "merged_tasks": merged_tasks,
                        "results": results,
                        "message": f"Archival exception for {tid}: {exc}",
                    }
                    if as_json:
                        print(json.dumps(payload, indent=2, ensure_ascii=False))
                    return payload

            for wt in wt_targets:
                if wt["worktree_path"] and os.path.exists(wt["worktree_path"]):
                    remove_worktree(wt["branch_name"], repo_dir=wt["repo_abs"], force=True)

        merged_tasks.append(tid)
        results.append({"task_id": tid, "mode": task_mode, "worktrees": len(wt_targets), "status": "merged"})

    payload = {
        "status": "success",
        "passed": True,
        "merged_tasks": merged_tasks,
        "results": results,
        "message": f"Wave merge completed for {len(merged_tasks)} task(s): {', '.join(merged_tasks)}",
    }
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] {payload['message']}")
    return payload


_STREAM_MERGE_ORDER = {
    "foundation": 0,
    "dba": 1,
    "backend": 2,
    "frontend": 3,
    "tests": 4,
}


def _check_branches_merge_clean(repo_abs: str, branches: list) -> tuple:
    """Run zero-mutation merge conflict preflight across ordered branches using git merge-tree."""
    if len(branches) < 2:
        return True, []

    base_ref = branches[0]
    conflicts = []
    for next_br in branches[1:]:
        ok_mt, out_mt, err_mt = run_cmd(
            ["git", "merge-tree", "--write-tree", base_ref, next_br],
            cwd=repo_abs,
            quiet=True,
        )
        combined = f"{out_mt}\n{err_mt}"
        if ok_mt:
            continue
        if "unknown option" in combined.lower() or "usage:" in combined.lower():
            # Older Git fallback: 3-arg merge-tree against merge-base
            ok_mb, mb_out, _ = run_cmd(["git", "merge-base", base_ref, next_br], cwd=repo_abs, quiet=True)
            mb = mb_out.strip() if ok_mb and mb_out.strip() else base_ref
            _, legacy_out, _ = run_cmd(["git", "merge-tree", mb, base_ref, next_br], cwd=repo_abs, quiet=True)
            if "<<<<<<<" in legacy_out or "changed in both" in legacy_out:
                conflicts.append({"branches": [base_ref, next_br], "details": legacy_out[:400]})
            continue

        conflict_files = []
        for ln in combined.splitlines():
            if "CONFLICT" in ln:
                conflict_files.append(ln.strip())
        conflicts.append({
            "branches": [base_ref, next_br],
            "files": conflict_files,
            "details": combined.strip()[:400],
        })
    return len(conflicts) == 0, conflicts


def merge_streams(
    task_id: str,
    target_branch_name: str = None,
    force: bool = False,
    as_json: bool = False,
    project_root: str = None,
    db_path: str = None,
) -> dict:
    """Task Refinery: preflight and merge parallel stream worktrees for a single task into feat/<task_id>."""
    root = os.path.abspath(project_root or get_project_root())
    resolved_db = db_path or resolve_db_path(root)
    if not os.path.isfile(resolved_db):
        payload = {"status": "error", "passed": False, "message": f"state.db not found at {resolved_db}"}
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return payload

    from load_config import resolve_repo_target_branch, validate_safe_identifier
    from state_db import StateDB

    clean_tid = validate_safe_identifier(task_id, "task_id")
    db = StateDB(resolved_db)
    if hasattr(db, "reconcile_task_worktrees"):
        db.reconcile_task_worktrees(project_root=root, task_id=clean_tid)

    all_wts = db.get_task_worktrees(clean_tid, active_only=True)
    stream_wts = [wt for wt in all_wts if str(wt.get("stream") or "").strip()]
    if not stream_wts:
        if all_wts:
            payload = {
                "status": "noop",
                "passed": True,
                "task_id": clean_tid,
                "merged_streams": [],
                "integration_worktrees": [
                    {
                        "repo_dir": w["repo_dir"],
                        "branch_name": w["branch_name"],
                        "worktree_path": w["worktree_path"],
                    }
                    for w in all_wts
                ],
                "message": f"Task {clean_tid} already uses a unified worktree; no stream merge needed.",
            }
        else:
            payload = {
                "status": "error",
                "passed": False,
                "task_id": clean_tid,
                "message": f"No active worktrees found for task {clean_tid}.",
            }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return payload

    by_repo = {}
    for wt in stream_wts:
        r_raw = str(wt.get("repo_dir") or ".")
        r_abs = os.path.abspath(r_raw if os.path.isabs(r_raw) else os.path.join(root, r_raw))
        by_repo.setdefault(os.path.normcase(r_abs), {"repo_abs": r_abs, "repo_rel": r_raw, "streams": []})["streams"].append(wt)

    # Phase A: Zero-Mutation Preflight across all repos & streams
    preflight_errors = []
    conflict_reports = []
    for entry in by_repo.values():
        entry["streams"].sort(key=lambda w: (_STREAM_MERGE_ORDER.get((w.get("stream") or "").lower(), 99), w.get("stream") or ""))
        for wt in entry["streams"]:
            w_dir = wt.get("worktree_path") or ""
            w_abs = os.path.abspath(w_dir if os.path.isabs(w_dir) else os.path.join(root, w_dir))
            wt["_abs_wt"] = w_abs
            if not os.path.isdir(w_abs):
                preflight_errors.append(f"Missing stream worktree '{wt.get('stream')}' at {w_abs}")
                continue
            if not force:
                ok_st, st_out, _ = run_cmd(["git", "status", "--porcelain", "-uall"], cwd=w_abs, quiet=True)
                if ok_st and st_out.strip():
                    dirty = [
                        ln for ln in st_out.splitlines()
                        if len(ln) > 3 and not _is_ignorable_worktree_path(ln[3:].strip().strip('"'))
                    ]
                    if dirty:
                        preflight_errors.append(
                            f"Stream '{wt.get('stream')}' has uncommitted changes ({len(dirty)} file(s)) at {w_abs}"
                        )
        if len(entry["streams"]) >= 2:
            branches = [w["branch_name"] for w in entry["streams"]]
            clean_ok, confs = _check_branches_merge_clean(entry["repo_abs"], branches)
            if not clean_ok:
                conflict_reports.extend(confs)

    if preflight_errors:
        payload = {
            "status": "blocked",
            "passed": False,
            "task_id": clean_tid,
            "preflight_errors": preflight_errors,
            "message": f"Stream merge blocked at preflight ({len(preflight_errors)} issue(s)).",
        }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return payload

    if conflict_reports:
        payload = {
            "status": "conflict",
            "passed": False,
            "task_id": clean_tid,
            "conflicts": conflict_reports,
            "message": f"Merge conflict detected across stream branches for {clean_tid}; zero branches mutated.",
        }
        if as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return payload

    # Phase B: Deterministic Task Refinery integration per repository
    merged_streams = []
    integration_worktrees = []
    for entry in by_repo.values():
        r_abs = entry["repo_abs"]
        r_rel = entry["repo_rel"]
        streams = entry["streams"]
        if len(streams) == 1:
            sole = streams[0]
            integration_worktrees.append({
                "repo_dir": r_rel,
                "branch_name": sole["branch_name"],
                "worktree_path": sole["_abs_wt"],
                "stream": sole.get("stream", ""),
            })
            continue

        stream_branches = [s["branch_name"] for s in streams]
        integ_branch = _validate_branch_name(target_branch_name or f"feat/{clean_tid.lower()}")
        if integ_branch in stream_branches:
            integ_branch = _validate_branch_name(f"{integ_branch}-integ")

        base_target = resolve_repo_target_branch(r_abs, root, component=streams[0].get("component") or None)
        ok_mb, mb_out, _ = run_cmd(["git", "merge-base", stream_branches[0], stream_branches[1]], cwd=r_abs, quiet=True)
        start_point = mb_out.strip() if ok_mb and mb_out.strip() else base_target

        integ_ws = _resolve_worktree_workspace_dir(root, r_abs, integ_branch, task_id=clean_tid, stream="")
        if os.path.exists(integ_ws):
            payload = {
                "status": "error",
                "passed": False,
                "task_id": clean_tid,
                "message": f"Integration worktree directory already exists: {integ_ws}",
            }
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            return payload

        br_exists, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{integ_branch}"], cwd=r_abs, quiet=True)
        if br_exists:
            add_cmd = ["git", "worktree", "add", integ_ws, integ_branch]
        else:
            add_cmd = ["git", "worktree", "add", integ_ws, "-b", integ_branch, start_point]

        add_ok, _, add_err = run_cmd(add_cmd, cwd=r_abs)
        if not add_ok:
            payload = {
                "status": "error",
                "passed": False,
                "task_id": clean_tid,
                "message": f"Failed creating integration worktree '{integ_branch}': {add_err}",
            }
            if as_json:
                print(json.dumps(payload, indent=2, ensure_ascii=False))
            return payload

        for swt in streams:
            s_br = swt["branch_name"]
            s_name = swt.get("stream") or ""
            m_ok, m_out, m_err = run_cmd(["git", "merge", "--no-ff", "--no-edit", s_br], cwd=integ_ws)
            if not m_ok:
                run_cmd(["git", "merge", "--abort"], cwd=integ_ws, quiet=True)
                run_cmd(["git", "worktree", "remove", "--force", integ_ws], cwd=r_abs, quiet=True)
                payload = {
                    "status": "conflict",
                    "passed": False,
                    "task_id": clean_tid,
                    "failed_stream": s_name,
                    "branch": s_br,
                    "message": f"Merge conflict integrating stream '{s_name}' ({s_br}): {m_err or m_out}",
                }
                if as_json:
                    print(json.dumps(payload, indent=2, ensure_ascii=False))
                return payload
            merged_streams.append({"stream": s_name, "branch_name": s_br, "repo_dir": r_rel})

        # Clean up merged stream worktrees and branches
        for swt in streams:
            s_br = swt["branch_name"]
            s_ws = swt["_abs_wt"]
            if os.path.isdir(s_ws):
                run_cmd(["git", "worktree", "remove", "--force", s_ws], cwd=r_abs, quiet=True)
            db.update_task_worktree_status(clean_tid, s_br, "removed", repo_dir=r_abs)
            run_cmd(["git", "branch", "-D", s_br], cwd=r_abs, quiet=True)

        db.register_task_worktree(
            task_id=clean_tid,
            repo_dir=r_rel,
            branch_name=integ_branch,
            worktree_path=integ_ws,
            component=streams[0].get("component") or "",
            status="active",
            stream="",
        )
        db.run_query("UPDATE tasks SET branch_name = ?, updated_at = CURRENT_TIMESTAMP WHERE task_id = ?;", (integ_branch, clean_tid), commit=True)
        integration_worktrees.append({
            "repo_dir": r_rel,
            "branch_name": integ_branch,
            "worktree_path": integ_ws,
            "stream": "",
        })

    payload = {
        "status": "success",
        "passed": True,
        "task_id": clean_tid,
        "merged_streams": merged_streams,
        "integration_worktrees": integration_worktrees,
        "message": f"Merged {len(merged_streams)} stream(s) for {clean_tid} into integration worktree.",
    }
    if as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"[OK] {payload['message']}")
    return payload

def main():
    parent_parser = argparse.ArgumentParser(add_help=False)
    parent_parser.add_argument(
        "--repo-dir",
        default=argparse.SUPPRESS,
        help="Path to target Git repository for multi-repo structures.",
    )

    parser = argparse.ArgumentParser(description="Manage Git Worktrees for parallel development.", parents=[parent_parser])
    subparsers = parser.add_subparsers(dest="command", required=True)

    nm_choices = ["auto", "isolate", "cow", "hardlink", "copy", "offline_install", "symlink", "skip"]
    venv_choices = ["auto", "symlink", "off"]

    add_parser = subparsers.add_parser("add", help="Add a new isolated worktree workspace.", parents=[parent_parser])
    add_parser.add_argument("branch", help="Name of the branch to create/checkout.")
    add_parser.add_argument("--task-id", help="Optional task ID for polyrepo workspace namespacing.")
    add_parser.add_argument("--service", help="Target component or service to isolate using sparse-checkout.")
    add_parser.add_argument("--sparse", action="store_true", help="Enable git sparse-checkout.")
    add_parser.add_argument(
        "--node-modules-mode",
        choices=nm_choices,
        default=None,
        help="Strategy for JS/TS node_modules in the worktree (default from config: auto).",
    )
    add_parser.add_argument(
        "--link-task",
        action="append",
        default=None,
        help="Link sibling polyrepo dependency to an active upstream task worktree (<component>=<TASK-ID>).",
    )
    add_parser.add_argument(
        "--cargo-target-dir",
        default=None,
        help="Shared Cargo target cache mode/path (auto | main | off | <path>).",
    )
    add_parser.add_argument(
        "--python-venv-mode",
        choices=venv_choices,
        default=None,
        help="Strategy for Python .venv/venv in the worktree (default from config: auto).",
    )
    add_parser.add_argument(
        "--stream",
        default=None,
        help="Optional stream identifier (e.g. backend, frontend, tests, dba) for parallel task isolation.",
    )

    spawn_parser = subparsers.add_parser("spawn", help="Spawn an isolated worktree and initialize SDLC task state.", parents=[parent_parser])
    spawn_parser.add_argument("branch", help="Name of the branch to create/checkout.")
    spawn_parser.add_argument("--task-id", help="Optional task ID.")
    spawn_parser.add_argument("--title", help="Optional task title.")
    spawn_parser.add_argument("--service", help="Target component or service to isolate using sparse-checkout.")
    spawn_parser.add_argument("--sparse", action="store_true", help="Enable git sparse-checkout.")
    spawn_parser.add_argument(
        "--node-modules-mode",
        choices=nm_choices,
        default=None,
        help="Strategy for JS/TS node_modules in the worktree (default from config: auto).",
    )
    spawn_parser.add_argument(
        "--link-task",
        action="append",
        default=None,
        help="Link sibling polyrepo dependency to an active upstream task worktree (<component>=<TASK-ID>).",
    )
    spawn_parser.add_argument(
        "--cargo-target-dir",
        default=None,
        help="Shared Cargo target cache mode/path (auto | main | off | <path>).",
    )
    spawn_parser.add_argument(
        "--python-venv-mode",
        choices=venv_choices,
        default=None,
        help="Strategy for Python .venv/venv in the worktree (default from config: auto).",
    )
    spawn_parser.add_argument(
        "--stream",
        default=None,
        help="Optional stream identifier (e.g. backend, frontend, tests, dba) for parallel task isolation.",
    )

    merge_parser = subparsers.add_parser("merge", help="Full lifecycle merge: Validate -> Git Merge/PR -> Archive -> Teardown.", parents=[parent_parser])
    merge_parser.add_argument("branch", help="Name of the branch workspace to merge.")
    merge_parser.add_argument("--force", action="store_true", help="Bypass verification quality gate.")
    merge_parser.add_argument("--local-merge", action="store_true", help="Force local git merge instead of remote PR push.")

    wave_parser = subparsers.add_parser("merge-wave", help="Validate and merge an ordered wave of lockstep tasks.", parents=[parent_parser])
    wave_parser.add_argument("--tasks", nargs="+", default=None, help="Ordered task IDs (space or comma separated).")
    wave_parser.add_argument("--epic", default=None, help="Epic ID to discover active tasks when --tasks is omitted.")
    wave_parser.add_argument("--force", action="store_true", help="Bypass verification quality gate.")
    wave_parser.add_argument("--local-merge", action="store_true", help="Force local git merge instead of remote PR push.")
    wave_parser.add_argument("--json", action="store_true", help="Output result as JSON.")

    streams_parser = subparsers.add_parser("merge-streams", help="Task Refinery: merge parallel stream worktrees for a single task.", parents=[parent_parser])
    streams_parser.add_argument("--task", required=True, help="Task ID whose stream worktrees will be merged.")
    streams_parser.add_argument("--branch", default=None, help="Optional target integration branch name (default: feat/<task_id>).")
    streams_parser.add_argument("--force", action="store_true", help="Ignore uncommitted changes warnings when merging.")
    streams_parser.add_argument("--json", action="store_true", help="Output result as JSON.")

    remove_parser = subparsers.add_parser("remove", help="Remove an existing worktree workspace.", parents=[parent_parser])
    remove_parser.add_argument("branch", help="Name of the branch workspace to remove.")
    remove_parser.add_argument("--force", action="store_true", help="Bypass Pre-Archival Safety Gate.")

    list_parser = subparsers.add_parser("list", help="List all active git worktrees.", parents=[parent_parser])

    prune_parser = subparsers.add_parser("prune", help="Prune worktrees of completed or archived tasks.", parents=[parent_parser])
    prune_parser.add_argument("--force", action="store_true", help="Bypass Pre-Archival Safety Gate.")

    dashboard_parser = subparsers.add_parser("dashboard", help="Render visual dashboard of active worktrees.", parents=[parent_parser])
    dashboard_parser.add_argument("--json", action="store_true", help="Output data as JSON.")
    dashboard_parser.add_argument("--watch", "-w", action="store_true", help="Watch mode: continuously re-render dashboard.")
    dashboard_parser.add_argument("--interval", type=int, default=3, help="Watch mode refresh interval in seconds.")

    overlaps_parser = subparsers.add_parser("overlaps", help="Check for overlapping file modifications across worktrees.", parents=[parent_parser])
    overlaps_parser.add_argument("--json", action="store_true", help="Output data as JSON.")

    args = parser.parse_args()

    repo_dir = getattr(args, "repo_dir", None)
    force = getattr(args, "force", False)
    service = getattr(args, "service", None)
    sparse = getattr(args, "sparse", False)
    node_modules_mode = getattr(args, "node_modules_mode", None)

    link_tasks = getattr(args, "link_task", None)
    cargo_target_dir = getattr(args, "cargo_target_dir", None)
    python_venv_mode = getattr(args, "python_venv_mode", None)

    stream = getattr(args, "stream", None)

    ok = True
    if args.command == "add":
        ok = bool(setup_worktree(args.branch, repo_dir, service=service, sparse=sparse, task_id=getattr(args, "task_id", None), node_modules_mode=node_modules_mode, link_tasks=link_tasks, cargo_target_dir=cargo_target_dir, python_venv_mode=python_venv_mode, stream=stream))
    elif args.command == "spawn":
        ok = bool(spawn_worktree(args.branch, args.task_id, args.title, repo_dir, service=service, sparse=sparse, node_modules_mode=node_modules_mode, link_tasks=link_tasks, cargo_target_dir=cargo_target_dir, python_venv_mode=python_venv_mode, stream=stream))
    elif args.command == "merge":
        ok = bool(merge_worktree(args.branch, force, repo_dir, local_merge=getattr(args, "local_merge", False)))
    elif args.command == "merge-wave":
        res = merge_wave(
            task_ids=getattr(args, "tasks", None),
            epic=getattr(args, "epic", None),
            force=force,
            local_merge=getattr(args, "local_merge", False),
            as_json=getattr(args, "json", False),
        )
        ok = bool(res.get("passed"))
    elif args.command == "merge-streams":
        res = merge_streams(
            task_id=args.task,
            target_branch_name=getattr(args, "branch", None),
            force=force,
            as_json=getattr(args, "json", False),
        )
        ok = bool(res.get("passed"))
    elif args.command == "remove":
        ok = bool(remove_worktree(args.branch, repo_dir, force=force))
    elif args.command == "list":
        list_worktrees(repo_dir)
    elif args.command == "prune":
        prune_worktrees(repo_dir, force=force)
    elif args.command == "dashboard":
        if args.watch:
            import worktree_dashboard
            worktree_dashboard.watch_dashboard(args.interval)
        else:
            show_dashboard(args.json)
    elif args.command == "overlaps":
        check_overlaps(args.json)

    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    main()



