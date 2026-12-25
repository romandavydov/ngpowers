#!/usr/bin/env python3
import os
import sys
import sqlite3
import subprocess

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, get_target_branch
from ngpowers.core.state_db import NON_EXECUTION_TASK_STATUSES, extract_task_id_from_branch, resolve_db_path

bootstrap_framework_paths()


def get_staged_files(git_repo_root):
    try:
        res = subprocess.run(
            ["git", "diff", "--cached", "--name-only"],
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=git_repo_root,
        )
        if res.returncode == 0:
            return [line.strip() for line in res.stdout.splitlines() if line.strip()]
    except Exception:
        pass
    return []

def _get_fail_mode(project_root):
    try:
        from ngpowers.core.config import load_config
        cfg = load_config(project_root) or {}
        return str(cfg.get("governance", {}).get("fail_mode", "closed")).lower()
    except Exception:
        return "closed"

def determine_max_phase(staged_files):
    if not staged_files:
        return 4

    has_walkthrough = any(f.endswith("walkthrough.md") for f in staged_files)
    has_code = any(not f.endswith(".md") and not f.endswith(".json") and not f.endswith(".yml") and not f.endswith(".yaml") and not f.startswith(".ngpowers") and not f.startswith(".agents") for f in staged_files)
    has_plan = any(f.endswith("task.md") for f in staged_files)
    has_prd = any(f.endswith("prd.md") or f.startswith("docs/") for f in staged_files)
    has_purpose = any(f.endswith("purpose.md") for f in staged_files)

    if has_walkthrough:
        return 4
    if has_code:
        return 3
    if has_plan:
        return 2
    if has_prd:
        return 1
    if has_purpose:
        return 0

    return 4  # Default fallback

def check_task_list(task_path, max_phase):
    if not os.path.exists(task_path):
        return True, []

    uncompleted = []
    current_phase = -1

    with open(task_path, 'r', encoding='utf-8') as f:
        for line_num, line in enumerate(f, 1):
            line_strip = line.strip()
            
            # Detect phase header transitions (support both Russian and English headers)
            if "Phase 0" in line_strip or "Фаза 0" in line_strip:
                current_phase = 0
            elif "Phase 1" in line_strip or "Фаза 1" in line_strip:
                current_phase = 1
            elif "Phase 2" in line_strip or "Фаза 2" in line_strip:
                current_phase = 2
            elif "Phase 3" in line_strip or "Фаза 3" in line_strip:
                current_phase = 3
            elif any(p in line_strip for p in ("Phase 4", "Phase 5", "Phase 9", "Фаза 4", "Фаза 5", "Фаза 9")):
                current_phase = 4

            if current_phase == -1:
                continue

            # If this line is for a future phase beyond what is currently staged, skip validation
            if current_phase > max_phase:
                continue

            # Check for uncompleted task markers: [ ] or [/]
            if "- [ ]" in line_strip or "- [/]" in line_strip or "- `[ ]`" in line_strip or "- `[/]`" in line_strip:
                if "uncompleted tasks" in line_strip or "in progress tasks" in line_strip:
                    continue
                if any(tok in line_strip for tok in ("Phase ", "Фаза ")) and ("- [/]" in line_strip or "- `[/]`" in line_strip):
                    continue
                
                task_desc = line_strip.replace("-", "").replace("`", "").replace("[ ]", "").replace("[/]", "").strip()
                uncompleted.append((line_num, task_desc))

    return len(uncompleted) == 0, uncompleted

def check_walkthrough(walkthrough_path):
    if not os.path.exists(walkthrough_path):
        return False, "walkthrough.md is missing. Verification summary is mandatory before committing."

    with open(walkthrough_path, 'r', encoding='utf-8') as f:
        content = f.read().strip()
        
    if len(content) < 100 or "TODO" in content:
        return False, "walkthrough.md is incomplete or contains TODO placeholders."

    return True, ""

def find_git_repo_root(start_dir=None):
    """Locate the enclosing Git repository working tree root for staged diff / branch checks."""
    curr = os.path.abspath(start_dir or os.getcwd())
    try:
        res = subprocess.run(
            ["git", "rev-parse", "--show-toplevel"],
            shell=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=curr,
            timeout=5,
        )
        if res.returncode == 0 and res.stdout.strip():
            return os.path.abspath(res.stdout.strip())
    except Exception:
        pass
    walk = curr
    while walk != os.path.dirname(walk):
        if os.path.exists(os.path.join(walk, ".git")):
            return walk
        walk = os.path.dirname(walk)
    return get_project_root(curr)


def find_git_root():
    return find_git_repo_root()


def resolve_task_for_branch(cursor, branch_name):
    """Resolve (task_id, current_phase) for the current Git branch.

    Searches by explicit task_id extracted from branch_name first (e.g., feat/TASK-20_... -> TASK-20)
    and falls back to branch_name matching only when branch_name carries no task_id.
    """
    inactive_placeholders = ", ".join("?" for _ in NON_EXECUTION_TASK_STATUSES)
    active_order_sql = f"""
        CASE
            WHEN LOWER(COALESCE(status, 'active')) IN ({inactive_placeholders}) THEN 1
            ELSE 0
        END ASC,
        updated_at DESC,
        rowid DESC
    """
    branch_task_id = extract_task_id_from_branch(branch_name)
    if branch_task_id:
        cursor.execute(
            f"""
            SELECT task_id, current_phase
            FROM tasks
            WHERE UPPER(task_id) = UPPER(?)
            ORDER BY {active_order_sql}
            LIMIT 1;
            """,
            (branch_task_id, *NON_EXECUTION_TASK_STATUSES),
        )
        return cursor.fetchone()

    if not branch_name:
        return None

    cursor.execute(
        f"""
        SELECT task_id, current_phase
        FROM tasks
        WHERE branch_name = ?
        ORDER BY {active_order_sql}
        LIMIT 1;
        """,
        (branch_name, *NON_EXECUTION_TASK_STATUSES),
    )
    return cursor.fetchone()


def main():
    if any(arg in ("-h", "--help") for arg in sys.argv[1:]):
        print("usage: ngpowers pre-commit-gate [-h]\n\nNGPowers Git pre-commit SDLC quality, code review, and CISO security gate.")
        sys.exit(0)
    # Separate enclosing Git repo root (for staged diff/HEAD) from workspace NGPowers project_root (for state.db & config.yml)
    git_repo_root = find_git_repo_root()
    project_root = get_project_root()
    db_path = resolve_db_path(project_root=project_root)
    gate_label = "Agents Gate" if os.path.basename(os.path.dirname(db_path)) == ".agents" else "Ngpowers Gate"

    staged_files = get_staged_files(git_repo_root)
    max_phase = determine_max_phase(staged_files)

    print(f"[{gate_label}] Context-aware validation active. Max Phase checked: {max_phase}")

    # 1. Database-backed validation (Defects & Vulnerabilities)
    if os.path.exists(db_path):
        conn = None
        try:
            target_branch = get_target_branch(project_root)
            branch_res = subprocess.run(
                ["git", "rev-parse", "--abbrev-ref", "HEAD"],
                shell=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                cwd=git_repo_root,
            )
            branch_name = branch_res.stdout.strip() if branch_res.returncode == 0 else target_branch
            
            conn = sqlite3.connect(db_path, timeout=30.0)
            conn.execute("PRAGMA busy_timeout = 30000;")
            cursor = conn.cursor()
            
            # Query task matching current branch (task_id from branch first, branch_name fallback otherwise)
            row = resolve_task_for_branch(cursor, branch_name)
            if row:
                task_id, task_phase = row
                # Override max_phase validation threshold if DB specifies a higher phase
                if task_phase is not None and task_phase > max_phase:
                    max_phase = task_phase
                    print(f"[{gate_label}] DB Task {task_id} phase overrides max checked to: {max_phase}")
                
                # Check for open defects (QA)
                cursor.execute("SELECT file_path, line_number, description FROM defects WHERE task_id = ? AND status = 'open';", (task_id,))
                open_defects = cursor.fetchall()
                if open_defects:
                    print(f"\n[{gate_label}] ERROR: Outstanding QA defects found in database for task {task_id}:", file=sys.stderr)
                    for file_path, line, desc in open_defects:
                        print(f"  - {file_path}:{line} -> {desc}", file=sys.stderr)
                    print(f"\n[{gate_label}] COMMIT BLOCKED. Resolve QA defects in SQLite database first.\n", file=sys.stderr)
                    sys.exit(1)
                
                # Check for open vulnerabilities (Security)
                cursor.execute("SELECT severity, file_path, line_number, description FROM vulnerabilities WHERE task_id = ? AND status = 'open';", (task_id,))
                open_vulns = cursor.fetchall()
                if open_vulns:
                    print(f"\n[{gate_label}] ERROR: Outstanding security vulnerabilities found in database for task {task_id}:", file=sys.stderr)
                    for severity, file_path, line, desc in open_vulns:
                        print(f"  - [{severity.upper()}] {file_path}:{line} -> {desc}", file=sys.stderr)
                    print(f"\n[{gate_label}] COMMIT BLOCKED. Address security vulnerabilities in SQLite database first.\n", file=sys.stderr)
                    sys.exit(1)
        except SystemExit:
            raise
        except Exception as e:
            print(f"[{gate_label}] Warning: Failed to query state.db: {e}", file=sys.stderr)
        finally:
            if conn:
                conn.close()

    # 2. Markdown Checklist Fallback Heuristic
    # Dynamic task list detection (stage-driven or root-fallback, excluding framework templates)
    task_candidates = [
        os.path.join(git_repo_root, f)
        for f in staged_files
        if f.endswith("task.md") and not f.replace("\\", "/").startswith("templates/")
    ]
    task_candidates.append(os.path.join(git_repo_root, "task.md"))
    if os.path.normcase(git_repo_root) != os.path.normcase(project_root):
        task_candidates.append(os.path.join(project_root, "task.md"))

    task_paths = sorted(set(os.path.abspath(p) for p in task_candidates if os.path.exists(p)))

    task_ok = True
    found_tasks = False
    for path in task_paths:
        found_tasks = True
        ok, uncompleted = check_task_list(path, max_phase)
        if not ok:
            task_ok = False
            print(f"\n[{gate_label}] ERROR: Uncompleted tasks found in {os.path.relpath(path, project_root)} for Phase <= {max_phase}:", file=sys.stderr)
            for line_num, task in uncompleted:
                print(f"  Line {line_num}: {task}", file=sys.stderr)

    # 3. Walkthrough Check (only required if walkthrough is staged, or if we are at Phase 4 / release stage)
    walkthrough_ok = True
    if found_tasks and max_phase == 4:
        walkthrough_candidates = [os.path.join(git_repo_root, f) for f in staged_files if f.endswith("walkthrough.md")]
        walkthrough_candidates.append(os.path.join(git_repo_root, "walkthrough.md"))
        if os.path.normcase(git_repo_root) != os.path.normcase(project_root):
            walkthrough_candidates.append(os.path.join(project_root, "walkthrough.md"))
        walkthrough_paths = sorted(set(os.path.abspath(p) for p in walkthrough_candidates if os.path.exists(p)))

        for path in walkthrough_paths:
            ok, err_msg = check_walkthrough(path)
            if not ok:
                walkthrough_ok = False
                print(f"\n[{gate_label}] ERROR in {os.path.relpath(path, project_root)}: {err_msg}", file=sys.stderr)

    # 4. Traceability Matrix & Spec Drift Check (Phase 4 / Delta Spec Staged)
    traceability_ok = True
    delta_staged = [f for f in staged_files if f.endswith(".delta.md") or f.endswith("service_spec.md")]
    if max_phase == 4 or delta_staged:
        try:
            from ngpowers.specs.traceability_engine import TraceabilityEngine
            engine = TraceabilityEngine(project_root=project_root)
            report = engine.build_matrix()
            if report.summary.get("drift_warning", 0) > 0:
                traceability_ok = False
                print(f"\n[{gate_label}] ERROR: Spec drift warnings detected in Traceability Matrix:", file=sys.stderr)
                for item in report.items:
                    if item.status == "DRIFT_WARNING":
                        print(f"  - {item.scenario_id}: {item.title}", file=sys.stderr)
                        for r in item.reasons:
                            print(f"    |-- {r}", file=sys.stderr)
            if report.summary.get("tautology_warning", 0) > 0:
                traceability_ok = False
                print(f"\n[{gate_label}] ERROR: Tautological test(s) with 0 assertions detected in Traceability Matrix:", file=sys.stderr)
                for item in report.items:
                    if item.status == "TAUTOLOGY_WARNING":
                        print(f"  - {item.scenario_id}: {item.title}", file=sys.stderr)
                        for r in item.reasons:
                            print(f"    |-- {r}", file=sys.stderr)
            if any(f.endswith(".delta.md") for f in staged_files) and report.summary.get("uncovered", 0) > 0:
                uncovered_staged = [it for it in report.items if it.status == "UNCOVERED" and any(it.spec_file.endswith(os.path.basename(ds)) for ds in delta_staged)]
                if uncovered_staged:
                    traceability_ok = False
                    print(f"\n[{gate_label}] ERROR: Uncovered scenarios detected in staged Delta Spec:", file=sys.stderr)
                    for item in uncovered_staged:
                        print(f"  - {item.scenario_id}: {item.title} ({item.spec_file})", file=sys.stderr)
        except Exception as e:
            fail_mode = _get_fail_mode(project_root)
            if fail_mode == "closed":
                traceability_ok = False
                print(f"[{gate_label}] ERROR (fail-closed): Traceability check failed: {e}", file=sys.stderr)
            else:
                print(f"[{gate_label}] Warning: Traceability check failed: {e}", file=sys.stderr)

    # 5. Adversarial Code Review & SAST Check (on staged code files in git_repo_root)
    code_review_ok = True
    has_code_staged = any(not f.endswith(".md") and not f.endswith(".json") and not f.endswith(".yml") and not f.endswith(".yaml") for f in staged_files)
    if has_code_staged:
        try:
            from ngpowers.quality.run_code_review import run_code_review
            review_res = run_code_review(staged=True, project_root=git_repo_root)
            if review_res.get("status") == "error":
                if _get_fail_mode(project_root) == "closed":
                    code_review_ok = False
                    print(f"[{gate_label}] ERROR (fail-closed): Code review gate failed: {review_res.get('error', 'git diff error')}", file=sys.stderr)
                else:
                    print(f"[{gate_label}] Warning: Code review check failed: {review_res.get('error', 'git diff error')}", file=sys.stderr)
            elif review_res.get("high_severity_count", 0) > 0:
                code_review_ok = False
                print(f"\n[{gate_label}] ERROR: Adversarial Code Review failed with high-severity findings on staged diff:", file=sys.stderr)
                for finding in review_res.get("findings", []):
                    if finding.get("severity") == "high":
                        print(f"  🚨 [{finding['rule']}] {finding['file']}:{finding['line']} - {finding['description']}", file=sys.stderr)
        except Exception as e:
            if _get_fail_mode(project_root) == "closed":
                code_review_ok = False
                print(f"[{gate_label}] ERROR (fail-closed): Code review gate failed: {e}", file=sys.stderr)
            else:
                print(f"[{gate_label}] Warning: Code review check failed: {e}", file=sys.stderr)

    # 5b. CISO OWASP / Secret Leak Check (on staged code files in git_repo_root)
    security_ok = True
    if has_code_staged:
        try:
            from ngpowers.security.owasp_scan import CisoSecurityScanner, IGNORED_DIRS, IGNORED_FILES, SUPPORTED_EXTENSIONS
            scanner = CisoSecurityScanner(project_root=git_repo_root, include_tests=False)
            staged_sec_findings = []
            for rel_p in staged_files:
                norm_rel = rel_p.replace("\\", "/")
                parts = norm_rel.split("/")
                if any(part in IGNORED_DIRS for part in parts[:-1]):
                    continue
                if os.path.basename(norm_rel) in IGNORED_FILES:
                    continue
                ext = scanner._resolve_effective_ext(norm_rel)
                if ext not in SUPPORTED_EXTENSIONS:
                    continue
                if scanner._is_test_file(norm_rel):
                    continue
                abs_f = os.path.join(git_repo_root, rel_p)
                if os.path.isfile(abs_f):
                    staged_sec_findings.extend(scanner.scan_file(abs_f, norm_rel, ext))

            blocking_sec = [f for f in staged_sec_findings if f.get("severity") in ("CRITICAL", "HIGH")]
            if blocking_sec:
                security_ok = False
                print(f"\n[{gate_label}] ERROR: CISO Security / Secret Scan failed on staged files:", file=sys.stderr)
                for finding in blocking_sec:
                    print(f"  [{finding['severity']}] ({finding['id']}) {finding['file']}:{finding['line']} - {finding['title']}", file=sys.stderr)
        except Exception as e:
            if _get_fail_mode(project_root) == "closed":
                security_ok = False
                print(f"[{gate_label}] ERROR (fail-closed): Security scan failed: {e}", file=sys.stderr)
            else:
                print(f"[{gate_label}] Warning: Security scan failed: {e}", file=sys.stderr)

    # 5c. Static Test Honesty Check (on staged test files in git_repo_root)
    honesty_ok = True
    staged_test_files = set()
    for raw_sf in staged_files:
        norm_sf = raw_sf.replace("\\", "/")
        low_bn = os.path.basename(norm_sf).lower()
        if (
            norm_sf.endswith("_test.go")
            or norm_sf.endswith((".spec.ts", ".test.ts", ".test.tsx", ".test.js", ".test.jsx", ".spec.js", ".spec.tsx"))
            or (norm_sf.endswith(".py") and (low_bn.startswith("test_") or low_bn.endswith("_test.py")))
            or norm_sf.endswith("_test.rs")
            or ("test" in low_bn and norm_sf.endswith(".cs"))
            or "/tests/" in f"/{norm_sf.lower()}"
        ):
            staged_test_files.add(norm_sf)
        elif norm_sf.endswith(".rs"):
            abs_rs = os.path.join(git_repo_root, raw_sf)
            if os.path.isfile(abs_rs):
                try:
                    with open(abs_rs, "r", encoding="utf-8", errors="ignore") as rf:
                        rs_txt = rf.read()
                    if any(tok in rs_txt for tok in ("#[test]", "#[tokio::test]", "#[async_std::test]")):
                        staged_test_files.add(norm_sf)
                except OSError:
                    pass
    if staged_test_files:
        try:
            from ngpowers.core.config import load_config
            honesty_cfg = (load_config(project_root) or {}).get("verify", {}).get("enforce_test_honesty", True)
            if honesty_cfg is not False and str(honesty_cfg).lower() not in ("false", "off"):
                from ngpowers.quality.validate_test_honesty import run_audit as run_honesty_audit
                h_res = run_honesty_audit(git_repo_root, [], diff_only=True)
                staged_viols = [
                    v for v in (h_res.get("violations") or [])
                    if str(v.get("file") or "").replace("\\", "/") in staged_test_files
                ]
                if staged_viols:
                    if str(honesty_cfg).lower() == "advisory":
                        print(f"\n[{gate_label}] Warning: Test Honesty Gate found {len(staged_viols)} issue(s) on staged test files:", file=sys.stderr)
                    else:
                        honesty_ok = False
                        print(f"\n[{gate_label}] ERROR: Test Honesty Gate failed on staged test files:", file=sys.stderr)
                    for v in staged_viols[:15]:
                        print(f"  - {v['file']}:{v['line']} [{v['rule']}] {v['detail']}", file=sys.stderr)
        except Exception as e:
            if _get_fail_mode(project_root) == "closed":
                honesty_ok = False
                print(f"[{gate_label}] ERROR (fail-closed): Test honesty gate failed: {e}", file=sys.stderr)
            else:
                print(f"[{gate_label}] Warning: Test honesty check failed: {e}", file=sys.stderr)

    if not task_ok or not walkthrough_ok or not traceability_ok or not code_review_ok or not security_ok or not honesty_ok:
        print(f"\n[{gate_label}] COMMIT BLOCKED. Please resolve high-severity issues, complete staged tasks, and verify spec drift.", file=sys.stderr)
        if _get_fail_mode(project_root) != "closed":
            print(f"[{gate_label}] (To bypass in local dev mode, run: git commit --no-verify)\n", file=sys.stderr)
        sys.exit(1)

    print(f"[{gate_label}] SDLC quality checks passed successfully!")
    sys.exit(0)

if __name__ == "__main__":
    main()
