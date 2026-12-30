#!/usr/bin/env python3
"""Git worktree lifecycle orchestration, polyrepo linking, and CLI entrypoint."""

import argparse
import json
import os
import re
import shutil
import sqlite3
import sys

from ngpowers.core.config import (
    AGENT_ENV_DIRS,
    is_junction_or_symlink,
    normalize_node_modules_mode,
    normalize_python_venv_mode,
)
from ngpowers.core.task_lifecycle import TaskLifecycleFSM
from ngpowers.sdlc.worktree_fs import (
    _ENV_PORT_KEYS,
    _NODE_MODULES_CACHE_DIRS,
    _SCRIPT_RUNNER_RX,
    _SYMLINK_SENSITIVE_CONFIG_STEMS,
    _SYMLINK_SENSITIVE_PACKAGES,
    _SYMLINK_SENSITIVE_PREFIXES,
    _apply_stream_to_branch,
    _clone_node_modules_cow,
    _clone_tree_isolated,
    _collect_env_ports,
    _dir_entry_is_link_or_junction,
    _ensure_git_info_exclude,
    _find_branch_worktree_dir,
    _get_git_repo_root,
    _get_workspaces_root,
    _is_python_venv_dir,
    _is_subpath,
    _normalize_stream_slug,
    _package_requires_isolated_node_modules,
    _recreate_link_within_clone,
    _resolve_repo_dir,
    _resolve_worktree_workspace_dir,
    _rewrite_env_ports,
    _run_offline_package_install,
    _safe_rmtree,
    _setup_worktree_cargo_target,
    _setup_worktree_python_venvs,
    _unlink_readonly_file,
    _validate_branch_name,
    auto_prune_worktrees,
    create_junction,
    find_available_port,
    get_project_root,
    handle_remove_readonly,
    is_port_available,
    prepare_worktree_node_modules,
    remove_junction_or_link,
    resolve_db_path,
    run_cmd,
    stop_worktree_services,
)
from ngpowers.sdlc.worktree_merge import (
    INTERNAL_NGPOWERS_STATE_FILES,
    INTERNAL_NGPOWERS_SUBDIRS,
    INTERNAL_WORKTREE_FILES,
    _STREAM_MERGE_ORDER,
    _check_branches_merge_clean,
    _is_ignorable_worktree_path,
    _resolve_wave_task_ids,
    _verify_single_repo_pre_archival_gate,
    commit_pending_worktree_changes,
    merge_streams,
    merge_wave,
    merge_worktree,
    verify_pre_archival_gate,
)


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
            from ngpowers.core.state_db import StateDB
            with StateDB(resolved_db) as db:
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

def _setup_polyrepo_sibling_junctions(project_root, git_root, workspace_dir, service=None, link_tasks=None):
    """Create sibling directory junctions next to workspace_dir for polyrepo depends_on or --link-task."""
    link_map = _parse_link_tasks(link_tasks)
    try:
        from ngpowers.core.config import load_config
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

def _get_configured_node_modules_mode(project_root):
    """Resolve worktrees.node_modules_mode from config.yml (default 'auto')."""
    try:
        from ngpowers.core.config import get_worktree_settings
        return normalize_node_modules_mode(get_worktree_settings(project_root).get("node_modules_mode", "auto"))
    except Exception:
        return "auto"

def _count_active_worktrees_and_reserved_ports(workspaces_dir):
    """Count real linked worktrees under workspaces_dir (handling slash branches) and collect their .env* ports."""
    if not workspaces_dir or not os.path.isdir(workspaces_dir):
        return 1, set()
    skip_dirs = {".git", "node_modules", ".venv", "venv", "target", "__pycache__"} | set(AGENT_ENV_DIRS)
    wt_count = 0
    reserved_ports = set()
    for curr_dir, dirs, _ in os.walk(workspaces_dir, topdown=True):
        if os.path.exists(os.path.join(curr_dir, ".git")):
            wt_count += 1
            for wt_sub, wt_dirs, _ in os.walk(curr_dir, topdown=True):
                reserved_ports.update(_collect_env_ports(wt_sub))
                wt_dirs[:] = [
                    d for d in wt_dirs
                    if d not in skip_dirs and not is_junction_or_symlink(os.path.join(wt_sub, d))
                ]
            dirs[:] = []
            continue
        dirs[:] = [
            d for d in dirs
            if d not in skip_dirs and not is_junction_or_symlink(os.path.join(curr_dir, d))
        ]
    return max(1, wt_count), reserved_ports

def _hydrate_worktree_environment(
    project_root,
    git_root,
    workspace_dir,
    service=None,
    sparse=False,
    node_modules_mode=None,
    link_tasks=None,
    cargo_target_dir=None,
    python_venv_mode=None,
):
    """Prepare sibling junctions, shared Cargo/venv caches, node_modules, and gitignored .env* with port offsets."""
    _setup_polyrepo_sibling_junctions(project_root, git_root, workspace_dir, service=service, link_tasks=link_tasks)
    _setup_worktree_cargo_target(project_root, git_root, workspace_dir, cargo_target_mode=cargo_target_dir)
    _setup_worktree_python_venvs(project_root, git_root, workspace_dir, python_venv_mode=python_venv_mode, sparse=sparse)

    effective_nm_mode = (
        normalize_node_modules_mode(node_modules_mode)
        if node_modules_mode
        else _get_configured_node_modules_mode(project_root)
    )
    wt_index, reserved_ports = _count_active_worktrees_and_reserved_ports(_get_workspaces_root(project_root))
    ignored_wt_dirs = {".git", "node_modules", ".venv", "venv", "target", "__pycache__"} | set(AGENT_ENV_DIRS)
    for root, dirs, files in os.walk(git_root):
        dirs[:] = [d for d in dirs if d not in ignored_wt_dirs]

        rel_path = os.path.relpath(root, git_root)
        target_dir = os.path.normpath(os.path.join(workspace_dir, rel_path))
        if sparse and not os.path.isdir(target_dir):
            continue

        if "package.json" in files:
            main_node_modules = os.path.join(root, "node_modules")
            target_node_modules = os.path.join(target_dir, "node_modules")

            if os.path.exists(main_node_modules) or effective_nm_mode == "offline_install":
                print(f"Preparing node_modules for {rel_path} (mode={effective_nm_mode})...")
                prep_strategy = prepare_worktree_node_modules(
                    main_node_modules,
                    target_node_modules,
                    pkg_dir=root,
                    target_pkg_dir=target_dir,
                    mode=effective_nm_mode,
                )
                if prep_strategy == "symlink":
                    _ensure_git_info_exclude(workspace_dir, os.path.relpath(target_node_modules, workspace_dir))
                print(f"Prepared node_modules at {rel_path} using strategy: {prep_strategy}")

        env_files = [f for f in sorted(files) if f.startswith(".env")]
        if env_files and os.path.isdir(target_dir):
            for file in env_files:
                src_env = os.path.join(root, file)
                dest_env = os.path.join(target_dir, file)
                if os.path.lexists(dest_env):
                    # Preserve Git-tracked templates/files (e.g. .env.example) already checked out in the worktree
                    continue
                if not os.path.isfile(src_env) or not _is_subpath(os.path.realpath(src_env), git_root):
                    continue
                try:
                    shutil.copy2(src_env, dest_env)
                    env_lines, changed_ports = _rewrite_env_ports(
                        dest_env, wt_index=wt_index, reserved_ports=reserved_ports
                    )
                    if changed_ports:
                        with open(dest_env, "w", encoding="utf-8", newline="\n") as ef:
                            ef.writelines(env_lines)
                        for key, new_port in changed_ports:
                            print(f"Dynamic Port Offset applied: {key}={new_port} in {os.path.join(rel_path, file)}")
                    _ensure_git_info_exclude(workspace_dir, os.path.relpath(dest_env, workspace_dir))
                    print(f"Copied env file: {os.path.join(rel_path, file)}")
                except Exception as e:
                    print(f"Failed to copy env file: {e}")

def _write_worktree_task_manifest(project_root, workspace_dir, task_id, branch_name, title="", stream_slug="", link_tasks=None):
    """Write self-contained task manifest .ngpowers_task.json inside worktree root."""
    manifest_path = os.path.join(workspace_dir, ".ngpowers_task.json")
    try:
        from datetime import datetime
        manifest = {
            "task_id": task_id,
            "branch": branch_name,
            "title": title,
            "stream": stream_slug,
            "created_at": datetime.now().isoformat(),
            "workspace_path": os.path.relpath(workspace_dir, project_root),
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

def setup_worktree(branch_name, repo_dir=None, service=None, sparse=False, task_id=None, node_modules_mode=None, link_tasks=None, cargo_target_dir=None, python_venv_mode=None, stream=None, base_ref=None):
    stream_slug = _normalize_stream_slug(stream)
    branch_name = _apply_stream_to_branch(_validate_branch_name(branch_name), stream_slug)
    validated_base_ref = _validate_branch_name(base_ref) if base_ref else None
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
    branch_exists, _, _ = run_cmd(["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch_name}"], cwd=git_root, quiet=True)

    # Prepare git worktree command
    if branch_exists:
        cmd = ["git", "worktree", "add", workspace_dir, branch_name]
    else:
        cmd = ["git", "worktree", "add", workspace_dir, "-b", branch_name]
        if validated_base_ref:
            cmd.append(validated_base_ref)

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
                        from ngpowers.core.config import get_component_scope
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
                    from ngpowers.core.config import get_component_scope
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

    _hydrate_worktree_environment(
        project_root,
        git_root,
        workspace_dir,
        service=service,
        sparse=sparse,
        node_modules_mode=node_modules_mode,
        link_tasks=link_tasks,
        cargo_target_dir=cargo_target_dir,
        python_venv_mode=python_venv_mode,
    )

    print(f"\nWorkspace setup completed successfully!")
    print(f"To start working, change directory to: {workspace_dir}")
    return True

def _cleanup_single_worktree_dir(repo_git_root, workspace_dir, force=False):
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
        rm_cmd = (
            ["git", "worktree", "remove", workspace_dir, "--force", "--force"]
            if force
            else ["git", "worktree", "remove", workspace_dir, "--force"]
        )
        success, _, _ = run_cmd(rm_cmd, cwd=repo_git_root)
        if not success:
            print(f"Warning: git worktree remove returned error. Ensure no processes are locking files in {workspace_dir}.", file=sys.stderr)

    if os.path.lexists(workspace_dir) or is_junction_or_symlink(workspace_dir):
        if _safe_rmtree(workspace_dir):
            print(f"Cleaned up directory: {workspace_dir}")

    if os.path.exists(os.path.join(repo_git_root, ".git")):
        if force and os.path.lexists(workspace_dir):
            run_cmd(["git", "worktree", "unlock", workspace_dir], cwd=repo_git_root, quiet=True)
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

def remove_worktree(branch_name, repo_dir=None, force=False, stop_services=False, skip_push=False):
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
        skip_push=skip_push,
    )
    if not gate_ok:
        print(f"Error: Pre-Archival Safety Gate blocked worktree removal for branch '{branch_name}': {gate_msg}", file=sys.stderr)
        return False

    if stop_services:
        stop_worktree_services(branch_name=branch_name, repo_dir=repo_dir)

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
            _cleanup_single_worktree_dir(git_root, workspace_dir, force=force)
            _prune_empty_workspace_parents(workspace_dir, ws_root)
    else:
        # Polyrepo workspace: clean up linked worktrees for branch_name across all component repos
        try:
            from ngpowers.core.config import discover_git_repos
            child_repos = discover_git_repos(project_root)
        except Exception:
            child_repos = []

        removed_any = False
        for repo in child_repos:
            r_path = repo["path"]
            wt_checkout = _find_branch_worktree_dir(r_path, branch_name)
            if wt_checkout and os.path.normcase(os.path.abspath(wt_checkout)) != os.path.normcase(os.path.abspath(r_path)):
                _cleanup_single_worktree_dir(r_path, wt_checkout, force=force)
                _prune_empty_workspace_parents(wt_checkout, ws_root)
                removed_any = True

        cand_ws = os.path.join(ws_root, branch_name)
        if os.path.exists(cand_ws):
            _cleanup_single_worktree_dir(project_root, cand_ws, force=force)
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
            from ngpowers.core.state_db import StateDB
            with StateDB(db_path) as db:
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
            from ngpowers.core.config import get_docs_path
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
        from ngpowers.core.config import discover_git_repos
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
        from ngpowers.core.config import discover_git_repos, list_repo_worktrees, read_worktree_task_manifest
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
            from ngpowers.core.state_db import StateDB
            with StateDB(db_path) as db:
                db.reconcile_task_worktrees(project_root=project_root)
        except Exception as e:
            print(f"Warning DB reconcile error: {e}", file=sys.stderr)

    print(f"Prune completed. Removed {pruned_count} worktree(s).")
    return True

def _canonicalize_existing_task_id(db_path, task_id):
    """Return canonical tasks.task_id casing from an existing state.db without creating the DB."""
    if not task_id or not db_path or not os.path.isfile(db_path):
        return task_id
    conn = None
    try:
        conn = sqlite3.connect(db_path, timeout=10.0)
        cur = conn.cursor()
        row = cur.execute(
            "SELECT task_id FROM tasks WHERE task_id = ? LIMIT 1;",
            (task_id,),
        ).fetchone()
        if not row:
            row = cur.execute(
                "SELECT task_id FROM tasks WHERE LOWER(task_id) = LOWER(?) LIMIT 1;",
                (task_id,),
            ).fetchone()
        if row and row[0]:
            return row[0]
    except sqlite3.Error:
        pass
    finally:
        if conn is not None:
            try:
                conn.close()
            except sqlite3.Error:
                pass
    return task_id


def spawn_worktree(branch_name, task_id=None, title=None, repo_dir=None, service=None, sparse=False, track=None, node_modules_mode=None, link_tasks=None, cargo_target_dir=None, python_venv_mode=None, stream=None, base_ref=None):
    """Programmatically setup a worktree workspace and initialize task state in SQLite."""
    stream_slug = _normalize_stream_slug(stream)
    branch_name = _apply_stream_to_branch(branch_name, stream_slug)
    print(f"Spawning isolated worktree workspace for branch: {branch_name} (service='{service or 'all'}', stream='{stream_slug or 'default'}')...")
    db_path = resolve_db_path(repo_dir)
    task_id = _canonicalize_existing_task_id(db_path, task_id)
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
        base_ref=base_ref,
    )
    if not success:
        return False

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
        from ngpowers.core.state_db import StateDB
        with StateDB(db_path) as db:
            existing_row = db.run_query(
                "SELECT task_id, branch_name, current_phase, status FROM tasks WHERE task_id = ?;",
                (task_id,),
                fetch_all=False
            )
            if not existing_row:
                existing_row = db.run_query(
                    "SELECT task_id, branch_name, current_phase, status FROM tasks WHERE LOWER(task_id) = LOWER(?) LIMIT 1;",
                    (task_id,),
                    fetch_all=False
                )
            if existing_row and existing_row[0]:
                task_id = existing_row[0]
            existing_branch = (existing_row[1] or "").strip() if existing_row else ""
            existing_phase = existing_row[2] if existing_row and existing_row[2] is not None else 0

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

    _write_worktree_task_manifest(
        project_root,
        workspace_dir,
        task_id=task_id,
        branch_name=branch_name,
        title=title,
        stream_slug=stream_slug,
        link_tasks=link_tasks,
    )

    print(f"Worktree spawn complete. Path: {workspace_dir}")
    return True

def show_dashboard(as_json=False):
    """Render dashboard matrix of active worktrees."""
    try:
        from ngpowers.sdlc import worktree_dashboard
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
        from ngpowers.sdlc import worktree_dashboard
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
    add_parser.add_argument(
        "--base-ref",
        default=None,
        help="Optional start-point branch/ref when creating a new branch (defaults to current HEAD).",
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
    spawn_parser.add_argument(
        "--base-ref",
        default=None,
        help="Optional start-point branch/ref when creating a new branch (defaults to current HEAD).",
    )

    merge_parser = subparsers.add_parser("merge", help="Full lifecycle merge: Validate -> Git Merge/PR -> Archive -> Teardown.", parents=[parent_parser])
    merge_parser.add_argument("branch", help="Name of the branch workspace to merge.")
    merge_parser.add_argument("--force", action="store_true", help="Bypass verification quality gate.")
    merge_parser.add_argument("--local-merge", action="store_true", help="Merge locally into target branch without pushing to remote.")

    wave_parser = subparsers.add_parser("merge-wave", help="Validate and merge an ordered wave of lockstep tasks.", parents=[parent_parser])
    wave_parser.add_argument("--tasks", nargs="+", default=None, help="Ordered task IDs (space or comma separated).")
    wave_parser.add_argument("--epic", default=None, help="Epic ID to discover active tasks when --tasks is omitted.")
    wave_parser.add_argument("--force", action="store_true", help="Bypass verification quality gate.")
    wave_parser.add_argument("--local-merge", action="store_true", help="Merge locally into target branch without pushing to remote.")
    wave_parser.add_argument("--json", action="store_true", help="Output result as JSON.")

    streams_parser = subparsers.add_parser("merge-streams", help="Task Refinery: merge parallel stream worktrees for a single task.", parents=[parent_parser])
    streams_parser.add_argument("--task", required=True, help="Task ID whose stream worktrees will be merged.")
    streams_parser.add_argument("--branch", default=None, help="Optional target integration branch name (default: feat/<task_id>).")
    streams_parser.add_argument("--force", action="store_true", help="Ignore uncommitted changes warnings when merging.")
    streams_parser.add_argument("--json", action="store_true", help="Output result as JSON.")

    remove_parser = subparsers.add_parser("remove", help="Remove an existing worktree workspace.", parents=[parent_parser])
    remove_parser.add_argument("branch", help="Name of the branch workspace to remove.")
    remove_parser.add_argument("--force", action="store_true", help="Bypass Pre-Archival Safety Gate.")
    remove_parser.add_argument("--stop-services", action="store_true", help="Stop compose services and check worktree ports before removal.")

    stop_parser = subparsers.add_parser("stop", help="Stop docker compose services and inspect ports for a worktree.", parents=[parent_parser])
    stop_parser.add_argument("branch", help="Name of the branch workspace.")
    stop_parser.add_argument("--json", action="store_true", help="Output result as JSON.")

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
    base_ref = getattr(args, "base_ref", None)

    ok = True
    if args.command == "add":
        ok = bool(setup_worktree(args.branch, repo_dir, service=service, sparse=sparse, task_id=getattr(args, "task_id", None), node_modules_mode=node_modules_mode, link_tasks=link_tasks, cargo_target_dir=cargo_target_dir, python_venv_mode=python_venv_mode, stream=stream, base_ref=base_ref))
    elif args.command == "spawn":
        ok = bool(spawn_worktree(args.branch, args.task_id, args.title, repo_dir, service=service, sparse=sparse, node_modules_mode=node_modules_mode, link_tasks=link_tasks, cargo_target_dir=cargo_target_dir, python_venv_mode=python_venv_mode, stream=stream, base_ref=base_ref))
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
        ok = bool(remove_worktree(args.branch, repo_dir, force=force, stop_services=getattr(args, "stop_services", False)))
    elif args.command == "stop":
        res = stop_worktree_services(branch_name=args.branch, repo_dir=repo_dir, as_json=getattr(args, "json", False))
        ok = res.get("status") == "success"
    elif args.command == "list":
        list_worktrees(repo_dir)
    elif args.command == "prune":
        prune_worktrees(repo_dir, force=force)
    elif args.command == "dashboard":
        if args.watch:
            from ngpowers.sdlc import worktree_dashboard
            worktree_dashboard.watch_dashboard(args.interval)
        else:
            show_dashboard(args.json)
    elif args.command == "overlaps":
        check_overlaps(args.json)

    if not ok:
        sys.exit(1)

if __name__ == "__main__":
    main()
