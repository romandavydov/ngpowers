#!/usr/bin/env python3
"""
SDLC Diagnostic & Troubleshooting Engine for NGPowers.
Inspects Git worktrees, SQLite state DB, and artifact directories to identify,
classify, and explain stuck tasks, abandoned worktrees, and DB desynchronization.
"""

import os
import sys
import json
import sqlite3
import subprocess
import argparse
from datetime import datetime, timezone, timedelta
from pathlib import Path

# Add framework scripts to sys.path
SCRIPT_DIR = os.path.dirname(os.path.realpath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from load_config import get_project_root, load_config, get_docs_path, get_target_branch
from state_db import resolve_db_path, StateDB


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
        self.workspaces_dir = os.path.join(self.project_root, ".ngpowers", "workspaces")
        self.docs_active_dir = get_docs_path("active", self.project_root)
        self.docs_archive_dir = get_docs_path("archive", self.project_root)

    def get_git_worktrees(self):
        """Fetches list of git worktrees using git worktree list --porcelain."""
        code, out, _ = run_cmd(["git", "worktree", "list", "--porcelain"])
        if code != 0 or not out:
            return []

        worktrees = []
        current_entry = {}

        for line in out.splitlines():
            if not line:
                if current_entry:
                    worktrees.append(current_entry)
                    current_entry = {}
                continue
            if line.startswith("worktree "):
                current_entry["path"] = os.path.abspath(line[9:].strip())
            elif line.startswith("HEAD "):
                current_entry["head"] = line[5:].strip()
            elif line.startswith("branch "):
                branch_ref = line[7:].strip()
                # e.g., refs/heads/feature/auth -> feature/auth
                if branch_ref.startswith("refs/heads/"):
                    branch_ref = branch_ref[11:]
                current_entry["branch"] = branch_ref

        if current_entry:
            worktrees.append(current_entry)

        return worktrees

    def get_git_merged_branches(self):
        """Returns set of local branch names merged into target_branch."""
        code, out, _ = run_cmd(["git", "branch", "--merged", self.target_branch])
        if code != 0 or not out:
            return set()

        merged_branches = set()
        for line in out.splitlines():
            branch_name = line.replace("*", "").strip()
            if branch_name and branch_name != self.target_branch:
                merged_branches.add(branch_name)

        return merged_branches

    def get_db_tasks(self):
        """Fetches all tasks, defects, vulnerabilities, and artifacts from SQLite DB."""
        if not os.path.exists(self.db_path):
            return {}

        state_db = StateDB(self.db_path)

        # Get tasks
        tasks_raw = state_db.run_query("SELECT task_id, branch_name, current_phase, status, updated_at FROM tasks;")
        tasks = {}
        for row in tasks_raw:
            tasks[row[0]] = {
                "task_id": row[0],
                "branch_name": row[1],
                "current_phase": row[2],
                "status": row[3],
                "updated_at": row[4]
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

    def run_diagnostics(self, filter_task_id=None):
        """Main diagnostic entry point. Runs full inspection and returns structured report."""
        git_worktrees = self.get_git_worktrees()
        merged_branches = self.get_git_merged_branches()
        db_tasks = self.get_db_tasks()

        wt_by_path = {wt["path"]: wt for wt in git_worktrees}
        wt_by_branch = {wt.get("branch"): wt for wt in git_worktrees if wt.get("branch")}

        anomalies = []
        now = datetime.now(timezone.utc)
        stale_threshold = now - timedelta(days=self.stale_days)

        # 1. Analyze Database Tasks vs File System & Git Worktrees
        for task_id, task in db_tasks.items():
            if filter_task_id and task_id != filter_task_id:
                continue

            branch = task.get("branch_name")
            db_status = task.get("status", "active")
            wt = wt_by_branch.get(branch)
            expected_wt_path = os.path.abspath(os.path.join(self.workspaces_dir, branch)) if branch else None

            # Artifacts check
            archived_doc_dir = os.path.join(self.docs_archive_dir, task_id)
            active_doc_dir = os.path.join(self.docs_active_dir, task_id)
            is_archived_in_fs = os.path.exists(archived_doc_dir)

            # --- Check A: ARCHIVED_WORKTREE_DIRTY ---
            if (is_archived_in_fs or db_status in ("archived", "completed", "merged")) and wt:
                wt_info = self.inspect_worktree_status(wt["path"])
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "ARCHIVED_WORKTREE_DIRTY",
                    "severity": "CRITICAL",
                    "category": "BLOCKING_ERROR",
                    "title_ru": "Артефакты задачи заархивированы, но Worktree остался на диске",
                    "description_en": "Task is marked archived/completed, but physical worktree directory was not removed.",
                    "explanation_ru": f"Артефакты задачи {task_id} заархивированы в docs/archive/, однако git worktree по пути {wt['path']} не удалился. "
                                     f"Причина: незакоммиченные локальные файлы ({wt_info.get('uncommitted_files_count', 0)}) или блокировка процесса Windows.",
                    "details": {
                        "worktree_path": wt["path"],
                        "uncommitted_files": wt_info.get("uncommitted_files", []),
                        "db_status": db_status
                    },
                    "recommended_fix": f"ngpowers worktree remove {branch} --force"
                })

            # --- Check B: ORPHAN_DB_RECORD ---
            elif db_status == "active" and expected_wt_path and not os.path.exists(expected_wt_path) and not wt:
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "ORPHAN_DB_RECORD",
                    "severity": "WARNING",
                    "category": "DESYNC",
                    "title_ru": "Сиротская запись в БД state.db (папка worktree удалена)",
                    "description_en": "Task status is active in DB, but worktree directory does not exist.",
                    "explanation_ru": f"Запись задачи {task_id} в SQLite DB числится в статусе 'active', но директория воркспейса по пути {expected_wt_path} была удалена вручную.",
                    "details": {
                        "expected_path": expected_wt_path,
                        "db_status": db_status
                    },
                    "recommended_fix": f"ngpowers diagnose --fix-task {task_id}"
                })

            # --- Check C: MERGED_BRANCH_ORPHAN ---
            elif db_status == "active" and branch in merged_branches:
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "MERGED_BRANCH_ORPHAN",
                    "severity": "CRITICAL",
                    "category": "BLOCKING_ERROR",
                    "title_ru": "Ветка замерджена в Git, но задача не завершена в NGPowers",
                    "description_en": "Feature branch was merged into target branch outside of NGPowers CLI.",
                    "explanation_ru": f"Ветка {branch} была напрямую слита в {self.target_branch} (например, через Git CLI или GitHub PR), но процедура ngpowers_merge_worktree не была выполнена.",
                    "details": {
                        "branch": branch,
                        "target_branch": self.target_branch
                    },
                    "recommended_fix": f"ngpowers worktree merge {branch}"
                })

            # --- Check D: CIRCUIT_BREAKER_TRIPPED / STUCK_PHASE ---
            elif db_status == "active" and (task.get("open_defects", 0) > 0 or task.get("open_vulnerabilities", 0) > 0):
                anomalies.append({
                    "task_id": task_id,
                    "branch": branch,
                    "type": "CIRCUIT_BREAKER_TRIPPED",
                    "severity": "WARNING",
                    "category": "BLOCKING_ERROR",
                    "title_ru": "Зависание на фазе из-за дефектов или уязвимостей безопасности",
                    "description_en": "Task is stuck in current phase due to open defects or security findings.",
                    "explanation_ru": f"Задача {task_id} застряла на фазе {task.get('current_phase')}. "
                                     f"Обнаружено неисправленных дефектов: {task.get('open_defects', 0)}, уязвимостей OWASP: {task.get('open_vulnerabilities', 0)}.",
                    "details": {
                        "current_phase": task.get("current_phase"),
                        "open_defects": task.get("open_defects", 0),
                        "open_vulnerabilities": task.get("open_vulnerabilities", 0)
                    },
                    "recommended_fix": f"ngpowers state-db report --task {task_id}"
                })

            # --- Check E: STALE_INACTIVE / STALE_UNCOMMITTED ---
            elif db_status == "active" and wt:
                wt_info = self.inspect_worktree_status(wt["path"])
                last_ts = wt_info.get("last_commit_timestamp")
                is_stale = False
                stale_dt_str = "N/A"

                if last_ts:
                    last_dt = datetime.fromtimestamp(last_ts, tz=timezone.utc)
                    stale_dt_str = last_dt.strftime("%Y-%m-%d %H:%M UTC")
                    if last_dt < stale_threshold:
                        is_stale = True

                if is_stale:
                    anomaly_type = "STALE_UNCOMMITTED" if wt_info.get("is_dirty") else "STALE_INACTIVE"
                    title_ru = "Заброшена пользователем (есть незакоммиченные файлы)" if wt_info.get("is_dirty") else "Заброшена пользователем (нет активности > 7 дней)"
                    anomalies.append({
                        "task_id": task_id,
                        "branch": branch,
                        "type": anomaly_type,
                        "severity": "INFO",
                        "category": "ABANDONED_USER",
                        "title_ru": title_ru,
                        "description_en": f"Worktree has no commit activity for more than {self.stale_days} days.",
                        "explanation_ru": f"Задача {task_id} в ветке {branch} простаивает с {stale_dt_str}. "
                                         f"Пользователь, вероятно, забросил задачу или переключился на другой приоритет. "
                                         f"Незакоммиченных файлов: {wt_info.get('uncommitted_files_count', 0)}.",
                        "details": {
                            "worktree_path": wt["path"],
                            "last_commit_timestamp": stale_dt_str,
                            "last_commit_subject": wt_info.get("last_commit_subject"),
                            "is_dirty": wt_info.get("is_dirty"),
                            "uncommitted_files_count": wt_info.get("uncommitted_files_count")
                        },
                        "recommended_fix": f"ngpowers worktree remove {branch}"
                    })

        # 2. Check for Untracked / Orphan Worktree Directories
        if os.path.exists(self.workspaces_dir):
            db_branches = {task.get("branch_name") for task in db_tasks.values() if task.get("branch_name")}
            for entry in os.listdir(self.workspaces_dir):
                entry_path = os.path.abspath(os.path.join(self.workspaces_dir, entry))
                if os.path.isdir(entry_path) and entry not in db_branches:
                    if filter_task_id:
                        continue
                    anomalies.append({
                        "task_id": f"UNKNOWN-{entry}",
                        "branch": entry,
                        "type": "ORPHAN_WORKTREE_DIR",
                        "severity": "WARNING",
                        "category": "DESYNC",
                        "title_ru": "Воркспейс существует на диске, но отсутствует в state.db",
                        "description_en": "Worktree folder exists in .ngpowers/workspaces/ but missing from SQLite state DB.",
                        "explanation_ru": f"Директория воркспейса {entry_path} существует, но задача для ветки '{entry}' не зарегистрирована в SQLite state.db.",
                        "details": {
                            "worktree_path": entry_path,
                            "branch": entry
                        },
                        "recommended_fix": f"ngpowers worktree remove {entry} --force"
                    })

        return {
            "timestamp": now.isoformat(),
            "target_branch": self.target_branch,
            "stale_days_threshold": self.stale_days,
            "total_tasks_in_db": len(db_tasks),
            "total_worktrees_active": len(git_worktrees),
            "anomalies_count": len(anomalies),
            "anomalies": anomalies
        }

    def fix_anomalies(self, task_id=None, fix_all=False):
        """Fixes detected anomalies safely."""
        report = self.run_diagnostics(filter_task_id=task_id)
        anomalies = report.get("anomalies", [])

        if not anomalies:
            return {"status": "success", "message": "No anomalies found to fix."}

        fixed_count = 0
        fixed_details = []

        for anomaly in anomalies:
            a_type = anomaly.get("type")
            t_id = anomaly.get("task_id")
            branch = anomaly.get("branch")

            if not fix_all and task_id and t_id != task_id:
                continue

            if a_type == "ORPHAN_DB_RECORD":
                # Clean up DB record
                state_db = StateDB(self.db_path)
                state_db.run_query("DELETE FROM tasks WHERE task_id = ?;", (t_id,), commit=True)
                fixed_count += 1
                fixed_details.append(f"Purged orphan DB record for task {t_id}")

            elif a_type in ("ARCHIVED_WORKTREE_DIRTY", "ORPHAN_WORKTREE_DIR"):
                # Force remove worktree
                if branch:
                    code, out, err = run_cmd(["python", os.path.join(SCRIPT_DIR, "manage_worktree.py"), "remove", branch, "--force"])
                    if code == 0:
                        fixed_count += 1
                        fixed_details.append(f"Removed worktree for branch {branch}")
                    else:
                        fixed_details.append(f"Failed to remove worktree for branch {branch}: {err}")

            elif a_type == "MERGED_BRANCH_ORPHAN":
                # Run manage_worktree.py merge or archive
                if branch:
                    code, out, err = run_cmd(["python", os.path.join(SCRIPT_DIR, "manage_worktree.py"), "merge", branch])
                    if code == 0:
                        fixed_count += 1
                        fixed_details.append(f"Successfully merged & closed worktree for {branch}")
                    else:
                        fixed_details.append(f"Failed auto-merge for {branch}: {err}")

        return {
            "status": "success",
            "fixed_count": fixed_count,
            "details": fixed_details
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
    if not anomalies:
        print(" 🎉 Система полностью здорова! Нет зависших задач или осиротевших worktree.")
        print("=" * 80)
        return

    severity_icons = {
        "CRITICAL": "🚨 [ОШИБКА/БЛОКЕР]",
        "WARNING": "⚠️  [ПРЕДУПРЕЖДЕНИЕ]",
        "INFO": "💡 [ЗАБРОШЕНО/ИНФО]"
    }

    for idx, a in enumerate(anomalies, 1):
        icon = severity_icons.get(a.get("severity"), "❓")
        print(f"\n#{idx} {icon} Task: {a['task_id']} | Branch: {a.get('branch', 'N/A')}")
        print(f" 📌 Тип проблемы : {a['type']} ({a['title_ru']})")
        print(f" 🔍 Объяснение   : {a['explanation_ru']}")
        print(f" 🛠️ Рекомендация : {a['recommended_fix']}")

    print("\n" + "=" * 80)
    print(" Для автоматического устранения осиротевших записей запустите:")
    print(" ngpowers diagnose --fix-all")
    print("=" * 80)


def main():
    parser = argparse.ArgumentParser(description="SDLC Diagnostic & Troubleshooting tool for NGPowers")
    parser.add_argument("--task", default=None, help="Filter diagnostics for a specific task ID")
    parser.add_argument("--stale-days", type=int, default=7, help="Inactivity threshold in days (default: 7)")
    parser.add_argument("--db", default=None, help="Path to SQLite database file")
    parser.add_argument("--json", action="store_true", help="Output diagnostic report in JSON format")
    parser.add_argument("--fix-all", action="store_true", help="Automatically resolve all safe anomalies")
    parser.add_argument("--fix-task", default=None, help="Automatically resolve anomalies for specific task ID")

    args = parser.parse_args()

    engine = SDLCDiagnosticEngine(db_path=args.db, stale_days=args.stale_days)

    if args.fix_all or args.fix_task:
        res = engine.fix_anomalies(task_id=args.fix_task, fix_all=args.fix_all)
        if args.json:
            print(json.dumps(res, indent=2, ensure_ascii=False))
        else:
            print(f"Fix operation finished. Fixed items: {res.get('fixed_count', 0)}")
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
