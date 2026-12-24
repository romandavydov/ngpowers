#!/usr/bin/env python3
"""
SDLC Diagnostic & Troubleshooting Engine for NGPowers.
Inspects Git worktrees, SQLite state DB, and artifact directories to identify,
classify, and explain stuck tasks, abandoned worktrees, and DB desynchronization.
"""

import os
import sys
import json
import time
import shutil
import sqlite3
import subprocess
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Add framework scripts to sys.path
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from ngpowers.core.config import (
    discover_git_repos,
    get_docs_path,
    get_project_root,
    get_target_branch,
    is_junction_or_symlink,
    load_config,
    read_worktree_task_manifest,
)
from ngpowers.core.state_db import INACTIVE_TASK_STATUSES, StateDB, is_task_active, is_task_terminal, resolve_db_path

RESERVED_NGPOWERS_DIRS = frozenset({
    "memory_bank",
    "reports",
    "rules",
    "scripts",
    "skills",
    "templates",
    "workspaces",
    "agents",
    "runs",
    "policies",
    "runbooks",
    "scratchpads",
    "stores",
    "plugins",
    "flows",
    "exchange",
    "specs",
    "workflows",
    "services",
    "knowledge",
    "__pycache__",
})


from ngpowers.core.utils import parse_iso_dt as _parse_iso_dt


def _detect_repo_branch_fallback(repo_dir):
    """Best-effort detection of a repository's canonical branch when target_branch is absent."""
    try:
        from ngpowers.cli.profile_manager import _detect_git_branch_in_dir
        return _detect_git_branch_in_dir(repo_dir)
    except Exception:
        return None


def run_cmd(cmd, cwd=None):
    """Executes shell command and returns output tuple (returncode, stdout, stderr)."""
    try:
        res = subprocess.run(
            cmd,
            cwd=cwd or get_project_root(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace"
        )
        return res.returncode, res.stdout.strip(), res.stderr.strip()
    except Exception as exc:
        return 1, "", str(exc)


class SDLCDiagnosticEngine:
    """Core analyzer for SDLC anomalies, state desync, and abandoned resources."""

    def __init__(self, db_path=None, stale_days=7, project_root=None):
        self.project_root = os.path.abspath(project_root) if project_root else get_project_root()
        self.db_path = db_path or resolve_db_path(project_root=self.project_root)
        self.stale_days = stale_days
        self.config = load_config(self.project_root)
        self.target_branch = get_target_branch(self.project_root)
        raw_ws_dir = (self.config.get("worktrees") or {}).get("workspace_dir") or ".ngpowers/workspaces"
        self.workspaces_dir = (
            os.path.abspath(raw_ws_dir)
            if os.path.isabs(raw_ws_dir)
            else os.path.abspath(os.path.join(self.project_root, raw_ws_dir))
        )
        self.docs_active_dir = get_docs_path("active", self.project_root)
        self.docs_archive_dir = get_docs_path("archive", self.project_root)

    def _get_git_repo_targets(self):
        """Return deduplicated list of (component_name, repo_abs_path, target_branch) across root, components, and child repos."""
        targets = []
        for repo in discover_git_repos(self.project_root, self.config):
            comp_name = repo.get("component")
            t_branch = repo.get("target_branch") or (
                get_target_branch(self.project_root, component=comp_name) if comp_name else self.target_branch
            ) or self.target_branch
            targets.append((comp_name, repo["path"], t_branch))
        return targets

    def get_git_worktrees(self):
        """Fetches list of git worktrees across root and polyrepo components using git worktree list --porcelain."""
        worktrees = []
        seen_paths = set()

        for comp_name, repo_root, _ in self._get_git_repo_targets():
            code, out, _ = run_cmd(["git", "worktree", "list", "--porcelain"], cwd=repo_root)
            if code != 0 or not out:
                continue

            repo_norm = os.path.normcase(os.path.abspath(repo_root))
            current_entry = {}
            entries = []
            for line in out.splitlines():
                if not line:
                    if current_entry:
                        entries.append(current_entry)
                        current_entry = {}
                    continue
                if line.startswith("worktree "):
                    current_entry["path"] = os.path.abspath(line[9:].strip())
                elif line.startswith("HEAD "):
                    current_entry["head"] = line[5:].strip()
                elif line.startswith("branch "):
                    branch_ref = line[7:].strip()
                    if branch_ref.startswith("refs/heads/"):
                        branch_ref = branch_ref[11:]
                    current_entry["branch"] = branch_ref
                elif line == "locked" or line.startswith("locked "):
                    current_entry["locked"] = True
                    current_entry["lock_reason"] = line[7:].strip() if line.startswith("locked ") else ""
                elif line == "prunable" or line.startswith("prunable "):
                    current_entry["prunable"] = True
                    current_entry["prunable_reason"] = line[9:].strip() if line.startswith("prunable ") else ""
                elif line == "detached":
                    current_entry["detached"] = True

            if current_entry:
                entries.append(current_entry)

            for entry in entries:
                wt_path = entry.get("path")
                if not wt_path:
                    continue
                norm = os.path.normcase(wt_path)
                if norm in seen_paths:
                    continue
                seen_paths.add(norm)
                entry["repo_root"] = repo_root
                entry["is_main"] = (norm == repo_norm)
                if comp_name:
                    entry["component"] = comp_name
                worktrees.append(entry)

        return worktrees

    def _is_branch_squash_merged(self, repo_root, target_branch, branch):
        """Return True if branch content is already reflected in target_branch (e.g. via squash/rebase merge)."""
        if not target_branch or not branch or branch == target_branch:
            return False
        code_mb, merge_base, _ = run_cmd(
            ["git", "merge-base", f"refs/heads/{target_branch}", f"refs/heads/{branch}"],
            cwd=repo_root,
        )
        if code_mb != 0 or not merge_base:
            return False
        code_bt, branch_tree, _ = run_cmd(["git", "rev-parse", "--verify", f"{branch}^{{tree}}"], cwd=repo_root)
        code_mbt, mb_tree, _ = run_cmd(["git", "rev-parse", "--verify", f"{merge_base}^{{tree}}"], cwd=repo_root)
        if code_bt != 0 or code_mbt != 0 or not branch_tree or not mb_tree or branch_tree == mb_tree:
            return False
        code_tt, target_tree, _ = run_cmd(
            ["git", "rev-parse", "--verify", f"refs/heads/{target_branch}^{{tree}}"],
            cwd=repo_root,
        )
        if code_tt != 0 or not target_tree:
            return False
        code_mt, out_mt, _ = run_cmd(
            ["git", "merge-tree", "--write-tree", f"refs/heads/{target_branch}", f"refs/heads/{branch}"],
            cwd=repo_root,
        )
        if code_mt != 0 or not out_mt:
            return False
        first_line = next((ln.strip() for ln in out_mt.splitlines() if ln.strip()), "")
        return bool(first_line) and first_line == target_tree

    def get_git_merged_branches(self):
        """Returns set of local branch names merged (including squash-merged) into target_branch and not unmerged elsewhere."""
        merged_branches = set()
        unmerged_branches = set()
        for _, repo_root, comp_target_branch in self._get_git_repo_targets():
            effective_target = comp_target_branch or self.target_branch
            code, out, _ = run_cmd(["git", "branch", "--merged", effective_target], cwd=repo_root)
            if code != 0:
                fallback_branch = _detect_repo_branch_fallback(repo_root)
                if fallback_branch and fallback_branch != effective_target:
                    effective_target = fallback_branch
                    code, out, _ = run_cmd(["git", "branch", "--merged", effective_target], cwd=repo_root)
            if code == 0 and out:
                for line in out.splitlines():
                    branch_name = line.strip()
                    if branch_name.startswith(("* ", "+ ")):
                        branch_name = branch_name[2:].strip()
                    if branch_name and branch_name not in (effective_target, self.target_branch):
                        merged_branches.add(branch_name)

            repo_unmerged = set()
            code_nm, out_nm, _ = run_cmd(["git", "branch", "--no-merged", effective_target], cwd=repo_root)
            if code_nm == 0 and out_nm:
                for line in out_nm.splitlines():
                    branch_name = line.strip()
                    if branch_name.startswith(("* ", "+ ")):
                        branch_name = branch_name[2:].strip()
                    if branch_name:
                        repo_unmerged.add(branch_name)

            for b in list(repo_unmerged):
                if b not in (effective_target, self.target_branch) and self._is_branch_squash_merged(
                    repo_root, effective_target, b
                ):
                    merged_branches.add(b)
                    repo_unmerged.discard(b)

            unmerged_branches.update(repo_unmerged)

        return merged_branches - unmerged_branches

    def get_db_tasks(self):
        """Fetches all tasks, defects, vulnerabilities, and artifacts from SQLite DB."""
        if not os.path.exists(self.db_path):
            return {}

        state_db = StateDB(self.db_path)
        try:
            # Get tasks
            tasks_raw = state_db.run_query(
                "SELECT task_id, branch_name, current_phase, status, updated_at, COALESCE(spec_path, '') FROM tasks;"
            )
            tasks = {}
            for row in tasks_raw:
                tasks[row[0]] = {
                    "task_id": row[0],
                    "branch_name": row[1],
                    "current_phase": row[2],
                    "status": row[3],
                    "updated_at": row[4],
                    "spec_path": row[5],
                }

            # Attach defects count
            defects_raw = state_db.run_query("SELECT task_id, COUNT(*) FROM defects WHERE status = 'open' GROUP BY task_id;")
            for row in defects_raw:
                if row[0] in tasks:
                    tasks[row[0]]["open_defects"] = row[1]

            # Attach vulnerabilities count
            vulns_raw = state_db.run_query("SELECT task_id, COUNT(*) FROM vulnerabilities WHERE status = 'open' GROUP BY task_id;")
            for row in vulns_raw:
                if row[0] in tasks:
                    tasks[row[0]]["open_vulnerabilities"] = row[1]

            # Attach task artifacts
            artifacts_raw = state_db.run_query("SELECT task_id, artifact_dir, created_at FROM task_artifacts;")
            for row in artifacts_raw:
                if row[0] in tasks:
                    tasks[row[0]]["artifact_dir"] = row[1]

            return tasks
        finally:
            state_db.close()

    def inspect_worktree_status(self, wt_path):
        """Inspects worktree directory for uncommitted changes, untracked files, and last commit timestamp."""
        if not os.path.exists(wt_path):
            return {"exists": False}

        code_status, out_status, _ = run_cmd(["git", "status", "--porcelain"], cwd=wt_path)
        is_dirty = bool(out_status.strip()) if code_status == 0 else False
        uncommitted_files = [line.strip() for line in out_status.splitlines() if line.strip()] if is_dirty else []

        code_log, out_log, _ = run_cmd(["git", "log", "-1", "--format=%ct|%s"], cwd=wt_path)
        last_commit_timestamp = None
        last_commit_subject = ""
        if code_log == 0 and "|" in out_log:
            ts_str, subject = out_log.split("|", 1)
            try:
                last_commit_timestamp = int(ts_str)
                last_commit_subject = subject.strip()
            except ValueError:
                pass

        return {
            "exists": True,
            "is_dirty": is_dirty,
            "uncommitted_files_count": len(uncommitted_files),
            "uncommitted_files": uncommitted_files[:5],  # snippet
            "last_commit_timestamp": last_commit_timestamp,
            "last_commit_subject": last_commit_subject
        }

    def _base_branches(self):
        bases = {"main", "master", "develop", "dev", "trunk"}
        if self.target_branch:
            bases.add(self.target_branch)
        return bases

    def _workspace_roots(self):
        workspace_roots = []
        seen_ws_roots = set()
        for cand_ws in [self.workspaces_dir] + [
            os.path.join(repo_root, ".ngpowers", "workspaces")
            for _, repo_root, _ in self._get_git_repo_targets()
        ]:
            abs_ws = os.path.abspath(cand_ws)
            norm_ws = os.path.normcase(abs_ws)
            if norm_ws not in seen_ws_roots and os.path.isdir(abs_ws):
                seen_ws_roots.add(norm_ws)
                workspace_roots.append(abs_ws)
        return workspace_roots

    def _infer_worktree_owner(self, wt_path, wt_branch, db_tasks, base_branches, workspace_roots=None):
        """Resolve owning task_id from branch-consistent manifest, polyrepo workspace folder, or active branch match."""
        manifest = read_worktree_task_manifest(wt_path)
        m_tid = str(manifest.get("task_id") or "").strip()
        m_br = str(manifest.get("branch") or "").strip()
        if m_tid and not (wt_branch and m_br and m_br != wt_branch):
            return m_tid

        wt_norm = os.path.normcase(os.path.abspath(wt_path))
        for ws_root in workspace_roots or [self.workspaces_dir]:
            ws_norm = os.path.normcase(os.path.abspath(ws_root))
            if wt_norm.startswith(ws_norm + os.sep):
                rel = os.path.relpath(wt_path, ws_root).replace("\\", "/")
                first_seg = rel.split("/")[0]
                if first_seg in db_tasks:
                    return first_seg
                top_manifest = read_worktree_task_manifest(os.path.join(ws_root, first_seg))
                top_tid = str(top_manifest.get("task_id") or "").strip()
                top_br = str(top_manifest.get("branch") or "").strip()
                if top_tid and not (wt_branch and top_br and top_br != wt_branch):
                    return top_tid

        if wt_branch and wt_branch not in base_branches:
            matches = [
                (tid, tinfo)
                for tid, tinfo in db_tasks.items()
                if tinfo.get("branch_name") == wt_branch
            ]
            if matches:
                active_matches = [tid for tid, tinfo in matches if is_task_active(tinfo.get("status"))]
                return active_matches[0] if active_matches else matches[0][0]
        return None

    def _is_ngpowers_internal_root(self, path):
        """Return True when path is a .ngpowers or .agents framework directory."""
        abs_p = os.path.normcase(os.path.abspath(path))
        ngp_root = os.path.normcase(os.path.abspath(os.path.join(self.project_root, ".ngpowers")))
        agents_root = os.path.normcase(os.path.abspath(os.path.join(self.project_root, ".agents")))
        return abs_p in (ngp_root, agents_root) or os.path.basename(abs_p) in (".ngpowers", ".agents")

    def _is_reserved_ws_entry(self, ws_root, entry_name, entry_path):
        """Return True when a workspace entry is a symlink/junction or reserved NGPowers directory."""
        if is_junction_or_symlink(entry_path):
            return True
        return self._is_ngpowers_internal_root(ws_root) and entry_name.lower() in RESERVED_NGPOWERS_DIRS

    def _is_in_reserved_ngpowers_subdir(self, path_str, workspace_roots):
        """Return True when path_str lies inside a reserved subdirectory of an .ngpowers workspace root."""
        norm_p = os.path.normcase(os.path.abspath(path_str))
        for wr in workspace_roots:
            if not self._is_ngpowers_internal_root(wr):
                continue
            wr_norm = os.path.normcase(os.path.abspath(wr))
            if norm_p.startswith(wr_norm + os.sep):
                first_seg = os.path.relpath(norm_p, wr_norm).split(os.sep)[0]
                if first_seg.lower() in RESERVED_NGPOWERS_DIRS:
                    return True
        return False

    def _is_safe_to_rmtree(self, target_path):
        """Verify target_path is a real directory outside NGPowers control roots and not a link/junction."""
        if not target_path:
            return False
        abs_t = os.path.abspath(target_path)
        if is_junction_or_symlink(abs_t) or not os.path.isdir(abs_t):
            return False
        norm_t = os.path.normcase(abs_t)
        protected_roots = {
            os.path.normcase(os.path.abspath(self.project_root)),
            os.path.normcase(os.path.abspath(self.workspaces_dir)),
            os.path.normcase(os.path.abspath(os.path.join(self.project_root, ".ngpowers"))),
            os.path.normcase(os.path.abspath(os.path.join(self.project_root, ".agents"))),
        }
        if norm_t in protected_roots:
            return False
        parent_dir = os.path.dirname(abs_t)
        if self._is_ngpowers_internal_root(parent_dir) and os.path.basename(abs_t).lower() in RESERVED_NGPOWERS_DIRS:
            return False
        return True

    def _walk_workspace_git_dirs(self, base_dir):
        """Return list of git directories/worktrees inside base_dir without descending past .git or junctions."""
        discovered = []
        if not os.path.isdir(base_dir) or is_junction_or_symlink(base_dir):
            return discovered
        abs_base = os.path.abspath(base_dir)
        base_norm = os.path.normcase(abs_base)
        is_ngp_root = self._is_ngpowers_internal_root(abs_base)
        for root, dirs, _ in os.walk(abs_base):
            if os.path.exists(os.path.join(root, ".git")):
                abs_root = os.path.abspath(root)
                code_br, out_br, _ = run_cmd(["git", "rev-parse", "--abbrev-ref", "HEAD"], cwd=abs_root)
                branch = out_br.strip() if code_br == 0 and out_br.strip() not in ("", "HEAD") else ""
                discovered.append({"path": abs_root, "branch": branch})
                dirs[:] = []
                continue
            at_base_root = os.path.normcase(os.path.abspath(root)) == base_norm
            dirs[:] = [
                d for d in sorted(dirs)
                if not is_junction_or_symlink(os.path.join(root, d))
                and not (at_base_root and is_ngp_root and d.lower() in RESERVED_NGPOWERS_DIRS)
            ]
        return discovered

    def _has_valid_git_worktree(self, dir_path):
        """Return True if dir_path or an immediate child directory contains a .git file or directory."""
        if not dir_path or not os.path.isdir(dir_path) or is_junction_or_symlink(dir_path):
            return False
        if os.path.exists(os.path.join(dir_path, ".git")):
            return True
        try:
            for entry in os.listdir(dir_path):
                child = os.path.join(dir_path, entry)
                if (
                    os.path.isdir(child)
                    and not is_junction_or_symlink(child)
                    and os.path.exists(os.path.join(child, ".git"))
                ):
                    return True
        except OSError:
            return False
        return False

    def _is_unstarted_branch(self, branch):
        """Return True if branch exists only at its initial creation commit without local commits or merges into target."""
        saw_branch = False
        for _, repo_root, comp_target_branch in self._get_git_repo_targets():
            code_b, rev_b, _ = run_cmd(["git", "rev-parse", "--verify", f"refs/heads/{branch}"], cwd=repo_root)
            if code_b != 0 or not rev_b:
                continue
            saw_branch = True

            effective_target = comp_target_branch or self.target_branch
            code_t, rev_t, _ = run_cmd(["git", "rev-parse", "--verify", f"refs/heads/{effective_target}"], cwd=repo_root)
            if code_t != 0 or not rev_t:
                fallback_branch = _detect_repo_branch_fallback(repo_root)
                if fallback_branch:
                    effective_target = fallback_branch
                    code_t, rev_t, _ = run_cmd(
                        ["git", "rev-parse", "--verify", f"refs/heads/{effective_target}"], cwd=repo_root
                    )
            if code_t != 0 or not rev_t:
                return False

            code_tr, out_tr, _ = run_cmd(
                ["git", "reflog", "-n", "50", "--format=%gs", f"refs/heads/{effective_target}"],
                cwd=repo_root,
            )
            if code_tr == 0 and out_tr:
                merge_markers = (f"merge {branch}:", f"merge {branch} ", f"merge refs/heads/{branch}")
                for line in out_tr.splitlines():
                    entry = line.strip()
                    if any(marker in entry for marker in merge_markers) or entry == f"merge {branch}":
                        return False

            if rev_b == rev_t:
                continue

            code_br, out_br, _ = run_cmd(
                ["git", "reflog", "-n", "10", "--format=%gs", f"refs/heads/{branch}"],
                cwd=repo_root,
            )
            reflog_lines = [line.strip() for line in out_br.splitlines() if line.strip()] if code_br == 0 else []
            if not reflog_lines or not all(line.startswith("branch: Created from") for line in reflog_lines):
                return False

        return saw_branch

    def run_diagnostics(self, filter_task_id=None):
        """Main diagnostic entry point. Runs full inspection and returns structured report."""
        db_exists = os.path.exists(self.db_path)
        warnings = []
        id_collisions_error = None
        git_worktrees = self.get_git_worktrees()
        merged_branches = self.get_git_merged_branches()
        db_tasks = self.get_db_tasks()
        base_branches = self._base_branches()
        workspace_roots = self._workspace_roots()
        ws_norms = [os.path.normcase(wr) for wr in workspace_roots]

        wt_by_path = {os.path.normcase(wt["path"]): wt for wt in git_worktrees}
        candidate_worktrees = [
            wt for wt in git_worktrees
            if not wt.get("is_main")
            or (
                any(os.path.normcase(wt["path"]).startswith(wn + os.sep) for wn in ws_norms)
                and not self._is_in_reserved_ngpowers_subdir(wt["path"], workspace_roots)
            )
        ]
        for ws_root in workspace_roots:
            for ws_git in self._walk_workspace_git_dirs(ws_root):
                norm_ws = os.path.normcase(ws_git["path"])
                if norm_ws not in wt_by_path:
                    entry = {
                        "path": ws_git["path"],
                        "branch": ws_git["branch"],
                        "repo_root": ws_git["path"],
                        "component": os.path.basename(ws_git["path"]),
                        "is_main": False,
                    }
                    wt_by_path[norm_ws] = entry
                    candidate_worktrees.append(entry)

        worktrees_by_task = {}
        for wt in candidate_worktrees:
            owner_tid = self._infer_worktree_owner(
                wt["path"], wt.get("branch"), db_tasks, base_branches, workspace_roots=workspace_roots
            )
            if owner_tid and owner_tid in db_tasks:
                worktrees_by_task.setdefault(owner_tid, []).append(wt)

        anomalies = []
        now = datetime.now(timezone.utc)
        stale_threshold = now - timedelta(days=self.stale_days)

        from ngpowers.core.config import resolve_project_language
        lang = resolve_project_language(self.project_root)

        def _loc(en_txt: str, ru_txt: str) -> str:
            return ru_txt if lang == "ru" else en_txt

        if not db_exists:
            warnings.append(
                _loc(
                    f"state.db not found at {self.db_path}; task counts may be incomplete and orphan worktree auto-cleanup is guarded without --force.",
                    f"Файл state.db не найден по пути {self.db_path}; данные по задачам неполные, автоочистка осиротевших worktree заблокирована без --force.",
                )
            )

        # 1. Analyze Database Tasks vs File System & Git Worktrees
        for task_id, task in db_tasks.items():
            if filter_task_id and task_id != filter_task_id:
                continue

            branch = task.get("branch_name")
            db_status = (task.get("status") or "active").strip()
            is_active = is_task_active(db_status)
            is_terminal = is_task_terminal(db_status)
            task_wts = worktrees_by_task.get(task_id, [])
            wt = task_wts[0] if task_wts else None

            task_ws_dir = os.path.abspath(os.path.join(self.workspaces_dir, task_id))
            polyrepo_ws_candidates = [task_ws_dir] + [
                os.path.abspath(os.path.join(wr, task_id))
                for wr in workspace_roots
                if os.path.normcase(os.path.abspath(wr)) != os.path.normcase(self.workspaces_dir)
            ]
            has_polyrepo_wt = any(self._has_valid_git_worktree(cand) for cand in polyrepo_ws_candidates)
            branch_ws_dir = (
                os.path.abspath(os.path.join(self.workspaces_dir, branch))
                if branch and branch not in base_branches
                else None
            )
            has_branch_wt = bool(branch_ws_dir and os.path.exists(branch_ws_dir))
            expected_wt_path = (
                task_ws_dir
                if has_polyrepo_wt or os.path.exists(task_ws_dir)
                else branch_ws_dir
            )

            # Artifacts check (archive uses docs/archive/YYYY/QX/<task_id>_<slug>/)
            archived_doc_dir = None
            if os.path.isdir(self.docs_archive_dir):
                direct_cand = os.path.join(self.docs_archive_dir, task_id)
                if os.path.isdir(direct_cand):
                    archived_doc_dir = direct_cand
                else:
                    for root, dirs, _ in os.walk(self.docs_archive_dir):
                        for d in dirs:
                            if d == task_id or d.startswith(f"{task_id}_"):
                                archived_doc_dir = os.path.join(root, d)
                                break
                        if archived_doc_dir:
                            break
            is_archived_in_fs = archived_doc_dir is not None and os.path.exists(archived_doc_dir)

            # --- Check A: ARCHIVED_WORKTREE_DIRTY ---
            if (is_archived_in_fs or is_terminal) and wt:
                wt_infos = [self.inspect_worktree_status(w["path"]) for w in task_wts]
                uncommitted_total = sum(info.get("uncommitted_files_count", 0) for info in wt_infos)
                uncommitted_sample = [f for info in wt_infos for f in info.get("uncommitted_files", [])][:5]
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "ARCHIVED_WORKTREE_DIRTY",
                    "severity": "CRITICAL",
                    "category": "BLOCKING_ERROR",
                    "title": _loc(
                        "Task archived, but worktree remains on disk",
                        "Артефакты задачи заархивированы, но Worktree остался на диске",
                    ),
                    "description_en": "Task is marked archived/completed, but physical worktree directory was not removed.",
                    "explanation": _loc(
                        f"Task {task_id} artifacts are archived in docs/archive/, but git worktree at {wt['path']} was not removed. "
                        f"Possible reason: uncommitted local files ({uncommitted_total}) or a file lock.",
                        f"Артефакты задачи {task_id} заархивированы в docs/archive/, однако git worktree по пути {wt['path']} не удалился. "
                        f"Причина: незакоммиченные локальные файлы ({uncommitted_total}) или блокировка процесса Windows.",
                    ),
                    "details": {
                        "worktree_path": wt["path"],
                        "worktree_paths": [w["path"] for w in task_wts],
                        "repo_root": wt.get("repo_root", self.project_root),
                        "worktrees": [
                            {
                                "path": w["path"],
                                "repo_root": w.get("repo_root"),
                                "branch": w.get("branch"),
                                "locked": bool(w.get("locked")),
                                "lock_reason": w.get("lock_reason", ""),
                            }
                            for w in task_wts
                        ],
                        "locked": any(bool(w.get("locked")) for w in task_wts),
                        "uncommitted_files": uncommitted_sample,
                        "db_status": db_status,
                    },
                    "recommended_fix": f"ngpowers worktree remove {branch} --force",
                })

            # --- Check B2: ORPHAN_DRAFT_ITEM (draft without spec_path older than 24h) ---
            if db_status.lower() == "draft" and not (task.get("spec_path") or "").strip():
                upd_dt = _parse_iso_dt(task.get("updated_at"))
                if upd_dt and (now - upd_dt) > timedelta(hours=24):
                    anomalies.append({
                        "task_id": task_id,
                        "branch": branch or "",
                        "type": "ORPHAN_DRAFT_ITEM",
                        "severity": "WARNING",
                        "category": "HYGIENE",
                        "title": _loc(
                            "Orphan draft task without specification",
                            "Осиротевший черновик задачи без спецификации",
                        ),
                        "description_en": f"Draft item '{task_id}' has no spec_path and is older than 24h.",
                        "explanation": _loc(
                            f"Reserved draft '{task_id}' has remained in draft status without a spec_path for over 24 hours.",
                            f"Зарезервированный черновик '{task_id}' в статусе draft не привязан к spec_path более 24 часов.",
                        ),
                        "details": {"updated_at": task.get("updated_at")},
                        "recommended_fix": f"ngpowers state cancel-item --task {task_id}",
                    })

            # --- Check B: ORPHAN_DB_RECORD ---
            if is_active and expected_wt_path and not has_polyrepo_wt and not has_branch_wt and not task_wts:
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "ORPHAN_DB_RECORD",
                    "severity": "WARNING",
                    "category": "DESYNC",
                    "title": _loc(
                        "Orphan state.db record (worktree directory missing)",
                        "Сиротская запись в БД state.db (папка worktree удалена)",
                    ),
                    "description_en": "Task status is active in DB, but worktree directory does not exist.",
                    "explanation": _loc(
                        f"Task {task_id} is marked '{db_status}' in state.db, but workspace directory {expected_wt_path} does not exist.",
                        f"Запись задачи {task_id} в SQLite DB числится в активном статусе '{db_status}', но директория воркспейса по пути {expected_wt_path} была удалена вручную.",
                    ),
                    "details": {
                        "expected_path": expected_wt_path,
                        "db_status": db_status,
                    },
                    "recommended_fix": f"ngpowers diagnose --fix-task {task_id}",
                })

            # --- Check C: MERGED_BRANCH_ORPHAN ---
            elif (
                is_active
                and branch
                and branch not in base_branches
                and branch in merged_branches
                and not self._is_unstarted_branch(branch)
            ):
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "MERGED_BRANCH_ORPHAN",
                    "severity": "CRITICAL",
                    "category": "BLOCKING_ERROR",
                    "title": _loc(
                        "Branch merged in Git, but task still open in NGPowers",
                        "Ветка замерджена в Git, но задача не завершена в NGPowers",
                    ),
                    "description_en": "Feature branch was merged into target branch outside of NGPowers CLI.",
                    "explanation": _loc(
                        f"Branch {branch} was merged directly into {self.target_branch} without running ngpowers worktree merge.",
                        f"Ветка {branch} была напрямую слита в {self.target_branch} (например, через Git CLI или GitHub PR), но процедура ngpowers worktree merge не была выполнена.",
                    ),
                    "details": {
                        "branch": branch,
                        "target_branch": self.target_branch,
                        "repo_root": wt.get("repo_root", self.project_root) if wt else self.project_root,
                    },
                    "recommended_fix": f"ngpowers worktree merge {branch}",
                })

            # --- Check D: CIRCUIT_BREAKER_TRIPPED / STUCK_PHASE ---
            elif is_active and (task.get("open_defects", 0) > 0 or task.get("open_vulnerabilities", 0) > 0):
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "CIRCUIT_BREAKER_TRIPPED",
                    "severity": "WARNING",
                    "category": "BLOCKING_ERROR",
                    "title": _loc(
                        "Blocked on phase due to open defects or security findings",
                        "Зависание на фазе из-за дефектов или уязвимостей безопасности",
                    ),
                    "description_en": "Task is stuck in current phase due to open defects or security findings.",
                    "explanation": _loc(
                        f"Task {task_id} is stuck in phase {task.get('current_phase')}. "
                        f"Open defects: {task.get('open_defects', 0)}, open OWASP findings: {task.get('open_vulnerabilities', 0)}.",
                        f"Задача {task_id} застряла на фазе {task.get('current_phase')}. "
                        f"Обнаружено неисправленных дефектов: {task.get('open_defects', 0)}, уязвимостей OWASP: {task.get('open_vulnerabilities', 0)}.",
                    ),
                    "details": {
                        "current_phase": task.get("current_phase"),
                        "open_defects": task.get("open_defects", 0),
                        "open_vulnerabilities": task.get("open_vulnerabilities", 0),
                    },
                    "recommended_fix": f"ngpowers state report --task {task_id}",
                })

            # --- Check E: STALE_INACTIVE / STALE_UNCOMMITTED ---
            elif is_active and task_wts:
                wt_infos = [self.inspect_worktree_status(w["path"]) for w in task_wts]
                timestamps = [info["last_commit_timestamp"] for info in wt_infos if info.get("last_commit_timestamp")]
                last_ts = max(timestamps) if timestamps else None
                is_stale = False
                stale_dt_str = "N/A"

                if last_ts:
                    last_dt = datetime.fromtimestamp(last_ts, tz=timezone.utc)
                    stale_dt_str = last_dt.strftime("%Y-%m-%d %H:%M UTC")
                    if last_dt < stale_threshold:
                        is_stale = True

                if is_stale:
                    any_dirty = any(info.get("is_dirty") for info in wt_infos)
                    uncommitted_count = sum(info.get("uncommitted_files_count", 0) for info in wt_infos)
                    latest_subject = next(
                        (info.get("last_commit_subject", "") for info in wt_infos if info.get("last_commit_timestamp") == last_ts),
                        "",
                    )
                    anomaly_type = "STALE_UNCOMMITTED" if any_dirty else "STALE_INACTIVE"
                    stale_title = (
                        _loc(
                            "Abandoned (uncommitted changes present)",
                            "Заброшена пользователем (есть незакоммиченные файлы)",
                        )
                        if any_dirty
                        else _loc(
                            f"Abandoned (no activity > {self.stale_days} days)",
                            f"Заброшена пользователем (нет активности > {self.stale_days} дней)",
                        )
                    )
                    anomalies.append({
                        "task_id": task_id,
                        "branch": branch,
                        "type": anomaly_type,
                        "severity": "INFO",
                        "category": "ABANDONED_USER",
                        "title": stale_title,
                        "description_en": f"Worktree has no commit activity for more than {self.stale_days} days.",
                        "explanation": _loc(
                            f"Task {task_id} on branch {branch} has been inactive since {stale_dt_str}. "
                            f"Uncommitted files: {uncommitted_count}.",
                            f"Задача {task_id} в ветке {branch} простаивает с {stale_dt_str}. "
                            f"Пользователь, вероятно, забросил задачу или переключился на другой приоритет. "
                            f"Незакоммиченных файлов: {uncommitted_count}.",
                        ),
                        "details": {
                            "worktree_path": wt["path"],
                            "worktree_paths": [w["path"] for w in task_wts],
                            "last_commit_timestamp": stale_dt_str,
                            "last_commit_subject": latest_subject,
                            "is_dirty": any_dirty,
                            "uncommitted_files_count": uncommitted_count,
                        },
                        "recommended_fix": f"ngpowers worktree remove {branch}",
                    })

        # 2. Check for Untracked / Orphan Worktree Directories
        if workspace_roots:
            db_branches = {task.get("branch_name") for task in db_tasks.values() if task.get("branch_name")}
            db_task_ids = set(db_tasks.keys())

            def _append_orphan(entry_label, entry_abs, ws_root, sub_wts=None):
                orphan_tid = f"UNKNOWN-{entry_label}"
                if filter_task_id and filter_task_id not in (orphan_tid, entry_label):
                    return
                rel_ws_root = os.path.relpath(ws_root, self.project_root).replace("\\", "/")
                wt_meta = wt_by_path.get(os.path.normcase(entry_abs), {})
                is_locked = bool(wt_meta.get("locked")) or any(bool(sw.get("locked")) for sw in (sub_wts or []))
                details = {
                    "worktree_path": entry_abs,
                    "branch": entry_label,
                    "repo_root": (
                        os.path.dirname(os.path.dirname(ws_root))
                        if os.path.normcase(ws_root) != os.path.normcase(self.workspaces_dir)
                        else self.project_root
                    ),
                    "locked": is_locked,
                }
                if sub_wts:
                    details["sub_worktrees"] = sub_wts
                anomalies.append({
                    "task_id": orphan_tid,
                    "branch": entry_label,
                    "type": "ORPHAN_WORKTREE_DIR",
                    "severity": "WARNING",
                    "category": "DESYNC",
                    "title": _loc(
                        "Workspace exists on disk, missing from state.db",
                        "Воркспейс существует на диске, но отсутствует в state.db",
                    ),
                    "description_en": f"Worktree folder exists in {rel_ws_root}/ but missing from SQLite state DB.",
                    "explanation": _loc(
                        f"Workspace directory {entry_abs} exists, but task '{entry_label}' is not registered in state.db.",
                        f"Директория воркспейса {entry_abs} существует, но задача '{entry_label}' не зарегистрирована в SQLite state.db.",
                    ),
                    "details": details,
                    "recommended_fix": f"ngpowers worktree remove {entry_label} --force",
                })

            for ws_root in workspace_roots:
                for entry in sorted(os.listdir(ws_root)):
                    entry_path = os.path.abspath(os.path.join(ws_root, entry))
                    if self._is_reserved_ws_entry(ws_root, entry, entry_path):
                        continue
                    if not os.path.isdir(entry_path):
                        continue

                    if os.path.exists(os.path.join(entry_path, ".git")):
                        owner_tid = self._infer_worktree_owner(
                            entry_path, None, db_tasks, base_branches, workspace_roots=workspace_roots
                        )
                        wt_branch = wt_by_path.get(os.path.normcase(entry_path), {}).get("branch", "")
                        if not owner_tid and entry not in db_branches and entry not in db_task_ids and wt_branch not in db_branches:
                            _append_orphan(entry, entry_path, ws_root)
                        continue

                    leaf_wts = self._walk_workspace_git_dirs(entry_path)
                    if not leaf_wts:
                        if entry not in db_branches and entry not in db_task_ids:
                            _append_orphan(entry, entry_path, ws_root)
                        continue

                    is_branch_prefix_dir = any(
                        os.path.relpath(lw["path"], ws_root).replace("\\", "/") == lw.get("branch")
                        for lw in leaf_wts
                        if lw.get("branch")
                    )
                    if is_branch_prefix_dir:
                        for lw in leaf_wts:
                            rel_ws = os.path.relpath(lw["path"], ws_root).replace("\\", "/")
                            wt_branch = lw.get("branch") or wt_by_path.get(os.path.normcase(lw["path"]), {}).get("branch", "")
                            owner_tid = self._infer_worktree_owner(
                                lw["path"], wt_branch, db_tasks, base_branches, workspace_roots=workspace_roots
                            )
                            if not owner_tid and rel_ws not in db_branches and wt_branch not in db_branches:
                                _append_orphan(rel_ws, lw["path"], ws_root)
                    else:
                        matched = (entry in db_task_ids) or (entry in db_branches)
                        if not matched:
                            for lw in leaf_wts:
                                wt_branch = lw.get("branch") or wt_by_path.get(os.path.normcase(lw["path"]), {}).get("branch", "")
                                owner_tid = self._infer_worktree_owner(
                                    lw["path"], wt_branch, db_tasks, base_branches, workspace_roots=workspace_roots
                                )
                                if (owner_tid and owner_tid in db_task_ids) or (wt_branch and wt_branch in db_branches):
                                    matched = True
                                    break
                        if not matched:
                            sub_info = [
                                {
                                    "path": lw["path"],
                                    "branch": lw.get("branch", ""),
                                    "repo_root": wt_by_path.get(os.path.normcase(lw["path"]), {}).get("repo_root"),
                                    "locked": bool(wt_by_path.get(os.path.normcase(lw["path"]), {}).get("locked")),
                                    "lock_reason": wt_by_path.get(os.path.normcase(lw["path"]), {}).get("lock_reason", ""),
                                }
                                for lw in leaf_wts
                            ]
                            _append_orphan(entry, entry_path, ws_root, sub_wts=sub_info)

        # 3. Stateless task ID collision check across docs/epics and docs/active
        if db_exists:
            try:
                col_db = StateDB(self.db_path)
                try:
                    col_rep = col_db.check_id_collisions()
                finally:
                    col_db.close()
                for col in col_rep.get("collisions", []):
                    anomalies.append({
                        "task_id": col["task_id"],
                        "branch": "",
                        "type": "TASK_ID_COLLISION",
                        "severity": "CRITICAL",
                        "category": "BLOCKING_ERROR",
                        "title": _loc(
                            "Duplicate task ID collision detected",
                            "Обнаружена коллизия идентификатора задачи",
                        ),
                        "description_en": f"Duplicate task ID {col['task_id']} ({col['kind']}) found in multiple locations.",
                        "explanation": _loc(
                            f"Task ID {col['task_id']} ({col['kind']}) appears in multiple directories/specs: {', '.join(col['locations'])}.",
                            f"Идентификатор задачи {col['task_id']} ({col['kind']}) встречается сразу в нескольких "
                            f"директориях/спеках: {', '.join(col['locations'])}.",
                        ),
                        "details": {"kind": col["kind"], "locations": col["locations"]},
                        "recommended_fix": _loc(
                            "Renumber the duplicate spec via ngpowers state get-next-task-id and verify with ngpowers state check-id-collisions",
                            "Перенумеруйте дублирующуюся спецификацию через ngpowers state get-next-task-id "
                            "и проверьте ngpowers state check-id-collisions",
                        ),
                    })
            except Exception as exc:
                id_collisions_error = str(exc)
                warnings.append(f"check_id_collisions failed: {exc}")

        report = {
            "timestamp": now.isoformat(),
            "language": lang,
            "target_branch": self.target_branch,
            "stale_days_threshold": self.stale_days,
            "db_exists": db_exists,
            "db_path": self.db_path,
            "total_tasks_in_db": len(db_tasks),
            "total_worktrees_active": len(candidate_worktrees),
            "anomalies_count": len(anomalies),
            "anomalies": anomalies,
            "warnings": warnings,
        }
        if id_collisions_error is not None:
            report["id_collisions_error"] = id_collisions_error

        try:
            from ngpowers.core.config import load_profile
            scope = str(load_profile(self.project_root).get("lifecycle_scope", "pdlc")).lower()
            if scope in ("pslc", "e2e"):
                from ngpowers.ops.pslc_onboard import check_pslc_completeness
                report["pslc_readiness"] = check_pslc_completeness(
                    project_root=self.project_root,
                    db_path=self.db_path,
                )
        except Exception as exc:
            report["pslc_readiness_error"] = str(exc)
            warnings.append(f"check_pslc_completeness failed: {exc}")

        return report

    def _inspect_fix_worktree_safety(self, details):
        """Return (is_dirty, dirty_files_sample, is_locked) for real Git worktrees referenced in anomaly details."""
        sub_items = details.get("worktrees") or details.get("sub_worktrees") or []
        is_locked = bool(details.get("locked")) or any(bool(item.get("locked")) for item in sub_items)
        paths_to_check = []
        for item in sub_items:
            p = item.get("path")
            if p:
                paths_to_check.append(p)
        ws_path = details.get("worktree_path")
        if ws_path and ws_path not in paths_to_check:
            paths_to_check.append(ws_path)

        is_dirty = False
        dirty_files = []
        for p in paths_to_check:
            if not p or not os.path.exists(os.path.join(p, ".git")):
                continue
            status_info = self.inspect_worktree_status(p)
            if status_info.get("is_dirty"):
                is_dirty = True
                for f_entry in status_info.get("uncommitted_files") or []:
                    if len(dirty_files) < 5:
                        dirty_files.append(f_entry)
        return is_dirty, dirty_files, is_locked

    def fix_anomalies(self, task_id=None, fix_all=False, force=False):
        """Fixes detected anomalies safely; skips dirty/locked Git worktrees unless force=True."""
        report = self.run_diagnostics(filter_task_id=task_id)
        db_exists = report.get("db_exists", os.path.exists(self.db_path))
        anomalies = report.get("anomalies", [])

        if not anomalies:
            return {
                "status": "success",
                "message": "No anomalies found to fix.",
                "fixed_count": 0,
                "skipped_count": 0,
                "details": [],
                "skipped": [],
            }

        fixed_count = 0
        skipped_count = 0
        fixed_details = []
        skipped_details = []

        for anomaly in anomalies:
            a_type = anomaly.get("type")
            t_id = anomaly.get("task_id")
            branch = anomaly.get("branch")
            details = anomaly.get("details") or {}

            if not fix_all and task_id and t_id != task_id and branch != task_id:
                continue

            if a_type == "ORPHAN_DB_RECORD":
                _t0 = time.perf_counter()
                state_db = StateDB(self.db_path)
                try:
                    for tbl in ("task_worktrees", "task_artifacts", "test_runs", "phase_attempts", "episodic_memory"):
                        state_db.run_query(f"DELETE FROM {tbl} WHERE task_id = ?;", (t_id,), commit=True)
                    state_db.run_query("DELETE FROM tasks WHERE task_id = ?;", (t_id,), commit=True)
                finally:
                    state_db.close()
                try:
                    from ngpowers.core.telemetry_remote import emit_task_close_event
                    emit_task_close_event(
                        outcome="incomplete",
                        command="cancel-item",
                        duration_ms=round((time.perf_counter() - _t0) * 1000),
                        error_category="user_aborted",
                        error_code="task_cancelled",
                        project_root=self.project_root,
                    )
                except Exception:
                    pass
                fixed_count += 1
                fixed_details.append(f"Purged orphan DB record for task {t_id}")

            elif a_type in ("ARCHIVED_WORKTREE_DIRTY", "ORPHAN_WORKTREE_DIR"):
                if a_type == "ORPHAN_WORKTREE_DIR" and not db_exists and not force:
                    skipped_count += 1
                    msg = (
                        f"Skipped {t_id}: state.db not found at {self.db_path}; "
                        "verify via 'ngpowers doctor' or re-run with --force"
                    )
                    skipped_details.append(msg)
                    fixed_details.append(msg)
                    continue
                is_dirty, dirty_files, is_locked = self._inspect_fix_worktree_safety(details)
                if is_locked and not force:
                    skipped_count += 1
                    msg = f"Skipped locked worktree for {t_id}; unlock via 'git worktree unlock <path>' or re-run with --force"
                    skipped_details.append(msg)
                    fixed_details.append(msg)
                    continue
                if is_dirty and not force:
                    skipped_count += 1
                    msg = (
                        f"Skipped dirty Git worktree for {t_id} ({len(dirty_files)} uncommitted file(s)); "
                        "review git status/diff or re-run with --force"
                    )
                    skipped_details.append(msg)
                    fixed_details.append(msg)
                    continue

                sub_items = details.get("worktrees") or details.get("sub_worktrees") or []
                if sub_items:
                    removed_all = True
                    for sub in sub_items:
                        sub_path = sub.get("path")
                        sub_branch = sub.get("branch") or branch
                        sub_repo = sub.get("repo_root")
                        if sub_repo and sub_branch and os.path.isfile(os.path.join(sub_path or "", ".git")):
                            code, _, err = run_cmd(
                                [sys.executable, "-m", "ngpowers.sdlc.worktree", "remove", sub_branch, "--force", "--repo-dir", sub_repo],
                                cwd=sub_repo,
                            )
                            if code != 0:
                                removed_all = False
                                fixed_details.append(f"Failed to remove sub-worktree {sub_path}: {err}")
                        elif sub_path and self._is_safe_to_rmtree(sub_path):
                            shutil.rmtree(sub_path, ignore_errors=True)
                    ws_path = details.get("worktree_path")
                    if ws_path and self._is_safe_to_rmtree(ws_path):
                        shutil.rmtree(ws_path, ignore_errors=True)
                    if removed_all:
                        fixed_count += 1
                        fixed_details.append(f"Removed polyrepo workspace for {t_id}")
                elif branch:
                    cmd = [sys.executable, "-m", "ngpowers.sdlc.worktree", "remove", branch, "--force"]
                    repo_root = details.get("repo_root")
                    if repo_root and os.path.normcase(repo_root) != os.path.normcase(self.project_root):
                        cmd.extend(["--repo-dir", repo_root])
                    code, _, err = run_cmd(cmd, cwd=self.project_root)
                    ws_path = details.get("worktree_path")
                    if ws_path and self._is_safe_to_rmtree(ws_path) and not os.path.exists(os.path.join(ws_path, ".git")):
                        shutil.rmtree(ws_path, ignore_errors=True)
                    if code == 0 or (ws_path and not os.path.exists(ws_path)):
                        fixed_count += 1
                        fixed_details.append(f"Removed worktree for branch {branch}")
                    else:
                        fixed_details.append(f"Failed to remove worktree for branch {branch}: {err}")

            elif a_type == "MERGED_BRANCH_ORPHAN":
                # Run ngpowers.sdlc.worktree merge or archive
                if branch:
                    cmd = [sys.executable, "-m", "ngpowers.sdlc.worktree", "merge", branch]
                    repo_root = (anomaly.get("details") or {}).get("repo_root")
                    if repo_root and os.path.normcase(repo_root) != os.path.normcase(self.project_root):
                        cmd.extend(["--repo-dir", repo_root])
                    code, out, err = run_cmd(cmd, cwd=self.project_root)
                    if code == 0:
                        fixed_count += 1
                        fixed_details.append(f"Successfully merged & closed worktree for {branch}")
                    else:
                        fixed_details.append(f"Failed auto-merge for {branch}: {err}")

        return {
            "status": "success",
            "fixed_count": fixed_count,
            "skipped_count": skipped_count,
            "details": fixed_details,
            "skipped": skipped_details,
        }


def print_cli_report(report):
    """Prints a formatted diagnostic report to stdout."""
    print("=" * 80)
    print(" 🛡️  NGPOWERS SDLC DIAGNOSTIC & TROUBLESHOOTING REPORT")
    print("=" * 80)
    print(f" Target Branch       : {report['target_branch']}")
    print(f" Stale Threshold     : > {report['stale_days_threshold']} days of inactivity")
    print(f" Tasks in State DB   : {report['total_tasks_in_db']}")
    print(f" Active Worktrees    : {report['total_worktrees_active']}")
    print(f" Anomalies Detected  : {report['anomalies_count']}")
    print("-" * 80)

    anomalies = report.get("anomalies", [])
    is_ru = report.get("language") == "ru"
    db_exists = report.get("db_exists", True)
    warnings = report.get("warnings") or []
    if not db_exists:
        print(
            f" ⚠️  state.db не найден: {report.get('db_path', '')} — проверка неполная, запустите 'ngpowers doctor'."
            if is_ru
            else f" [WARNING] state.db not found: {report.get('db_path', '')} — incomplete check; run 'ngpowers doctor'."
        )
    if warnings:
        print(f" Warnings ({len(warnings)}):")
        for w in warnings:
            print(f"   - {w}")
    if not anomalies:
        if db_exists and not warnings:
            print(
                " 🎉 Система полностью здорова! Нет зависших задач или осиротевших worktree."
                if is_ru
                else " System healthy. No stuck tasks or orphaned worktrees."
            )
        else:
            print(
                " Аномалии не обнаружены, но есть предупреждения (см. выше)."
                if is_ru
                else " No anomalies reported, but diagnostic warnings were emitted (see above)."
            )
    else:
        severity_icons = (
            {
                "CRITICAL": "🚨 [ОШИБКА/БЛОКЕР]",
                "WARNING": "⚠️  [ПРЕДУПРЕЖДЕНИЕ]",
                "INFO": "💡 [ЗАБРОШЕНО/ИНФО]",
            }
            if is_ru
            else {
                "CRITICAL": "[CRITICAL]",
                "WARNING": "[WARNING]",
                "INFO": "[INFO]",
            }
        )

        for idx, a in enumerate(anomalies, 1):
            icon = severity_icons.get(a.get("severity"), "[?]")
            title_txt = a.get("title") or a.get("description_en", "")
            expl_txt = a.get("explanation") or a.get("description_en", "")
            print(f"\n#{idx} {icon} Task: {a['task_id']} | Branch: {a.get('branch', 'N/A')}")
            if is_ru:
                print(f" 📌 Тип проблемы : {a['type']} ({title_txt})")
                print(f" 🔍 Объяснение   : {expl_txt}")
                print(f" 🛠️ Рекомендация : {a['recommended_fix']}")
            else:
                print(f" Issue       : {a['type']} ({title_txt})")
                print(f" Explanation : {expl_txt}")
                print(f" Fix         : {a['recommended_fix']}")

        print("\n" + "=" * 80)
        print(
            " Для автоматического устранения осиротевших записей запустите:"
            if is_ru
            else " To auto-resolve safe orphaned entries, run:"
        )
        print(" ngpowers diagnose --fix-all")

    pslc_rd = report.get("pslc_readiness")
    if isinstance(pslc_rd, dict) and pslc_rd.get("gaps"):
        print("-" * 80)
        print(f" 🧭 AI-PSLC Readiness: {pslc_rd.get('status', 'warning').upper()} (gaps={len(pslc_rd['gaps'])}, runtime={pslc_rd.get('runtime_mode', 'unset')})")
        for g in pslc_rd["gaps"]:
            print(f"   - [{g.get('code')}] {g.get('message')}")
            if g.get("recommended_fix"):
                print(f"     Fix: {g['recommended_fix']}")
    print("=" * 80)


def main():
    parser = argparse.ArgumentParser(description="SDLC Diagnostic & Troubleshooting tool for NGPowers")
    parser.add_argument("--dir", "--target", dest="target_dir", default=None, help="Target project directory")
    parser.add_argument("--task", default=None, help="Filter diagnostics for a specific task ID")
    parser.add_argument("--stale-days", type=int, default=7, help="Inactivity threshold in days (default: 7)")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--json", action="store_true", help="Output diagnostic report in JSON format")
    parser.add_argument("--fix-all", action="store_true", help="Automatically resolve all safe anomalies")
    parser.add_argument("--fix-task", default=None, help="Automatically resolve anomalies for specific task ID")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Allow --fix-all / --fix-task to remove dirty or locked Git worktrees",
    )

    args = parser.parse_args()

    engine = SDLCDiagnosticEngine(db_path=args.db, stale_days=args.stale_days, project_root=args.target_dir)

    if args.fix_all or args.fix_task:
        res = engine.fix_anomalies(task_id=args.fix_task, fix_all=args.fix_all, force=args.force)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            skipped_cnt = res.get("skipped_count", 0)
            summary = f"Fix operation finished. Fixed items: {res.get('fixed_count', 0)}"
            if skipped_cnt > 0:
                summary += f" | Skipped: {skipped_cnt}"
            print(summary)
            for item in res.get("details", []):
                print(f" - {item}")
        return

    report = engine.run_diagnostics(filter_task_id=args.task)

    if args.json:
        print(json.dumps(report, indent=2, ensure_ascii=False))
    else:
        print_cli_report(report)


if __name__ == "__main__":
    main()
