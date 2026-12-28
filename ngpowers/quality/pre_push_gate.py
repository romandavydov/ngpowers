#!/usr/bin/env python3
"""
NGPowers Pre-Push & Component DoD Gate.
Deterministically executes configured component checks (build_cmd, lint_cmd, test_cmd)
plus optional hooks.pre_push_extra_cmds before git push or during Phase 4 validate-verify.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, load_config

bootstrap_framework_paths()

DEFAULT_PRE_PUSH_STAGES: Tuple[str, ...] = ("build_cmd", "lint_cmd", "test_cmd")
_SKIP_ENV_VARS: Tuple[str, ...] = ("SKIP_PRE_PUSH_DOD", "SKIP_PRE_PUSH_GATE")


def _norm_path(path: str) -> str:
    return os.path.normcase(os.path.realpath(os.path.abspath(path)))


def _to_posix(path: str) -> str:
    return os.path.abspath(path).replace("\\", "/")


def _git_stdout(repo_dir: str, *args: str) -> str:
    try:
        res = subprocess.run(
            ["git", *args],
            cwd=repo_dir,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            shell=False,
        )
        if res.returncode == 0:
            return (res.stdout or "").strip()
    except Exception:
        pass
    return ""


def _resolve_repo_root(start_dir: str) -> str:
    top = _git_stdout(start_dir, "rev-parse", "--show-toplevel")
    if top and os.path.isdir(top):
        return os.path.abspath(top)
    return os.path.abspath(start_dir)


def _resolve_main_repo_root(repo_root: str) -> str:
    """Resolve the primary repository root when invoked inside a linked Git worktree."""
    common_dir = _git_stdout(repo_root, "rev-parse", "--git-common-dir")
    if not common_dir:
        return repo_root
    common_abs = common_dir if os.path.isabs(common_dir) else os.path.join(repo_root, common_dir)
    common_real = os.path.realpath(os.path.abspath(common_abs))
    if os.path.basename(common_real) == ".git":
        parent = os.path.dirname(common_real)
        if os.path.isdir(parent):
            return parent
    return repo_root


def resolve_component_for_repo(
    project_root: str,
    repo_root: str,
    component_name: Optional[str] = None,
) -> Tuple[Optional[str], Dict[str, Any]]:
    """Find matching component entry in `.ngpowers/config.yml` for a repository or worktree."""
    cfg = load_config(project_root) or {}
    comps = cfg.get("components")
    if not isinstance(comps, dict) or not comps:
        return None, {}

    if component_name:
        meta = comps.get(component_name)
        if isinstance(meta, dict):
            return component_name, meta
        return None, {}

    target_norms = {_norm_path(repo_root)}
    main_root = _resolve_main_repo_root(repo_root)
    if main_root:
        target_norms.add(_norm_path(main_root))

    for cname, cmeta in comps.items():
        if not isinstance(cmeta, dict):
            continue
        raw_path = str(cmeta.get("path") or "").strip()
        if not raw_path:
            continue
        comp_abs = raw_path if os.path.isabs(raw_path) else os.path.join(project_root, raw_path)
        if _norm_path(comp_abs) in target_norms:
            return str(cname), cmeta

    return None, {}


def _expand_placeholders(command: str, project_root: str, repo_root: str) -> str:
    return (
        command.replace("{project_root}", _to_posix(project_root))
        .replace("{repo_root}", _to_posix(repo_root))
    )


def _normalize_cmd_list(raw: Any) -> List[str]:
    if isinstance(raw, str):
        val = raw.strip()
        return [val] if val else []
    if isinstance(raw, (list, tuple)):
        return [str(item).strip() for item in raw if str(item).strip()]
    return []


def expand_dod_commands(
    comp_meta: Dict[str, Any],
    stages: Sequence[str],
    project_root: str,
    repo_root: str,
) -> List[Tuple[str, str]]:
    """Return ordered list of `(stage_label, command)` pairs for a component."""
    if not isinstance(comp_meta, dict):
        return []

    explicit = _normalize_cmd_list(comp_meta.get("pre_push_cmds"))
    if explicit:
        return [
            ("pre_push_cmds", _expand_placeholders(cmd, project_root, repo_root))
            for cmd in explicit
        ]

    commands: List[Tuple[str, str]] = []
    seen = set()
    for stage in stages:
        stage_key = str(stage or "").strip()
        if not stage_key:
            continue
        for raw_cmd in _normalize_cmd_list(comp_meta.get(stage_key)):
            expanded = _expand_placeholders(raw_cmd, project_root, repo_root)
            if expanded and expanded not in seen:
                seen.add(expanded)
                commands.append((stage_key, expanded))
    return commands


def _split_and_chain(cmd_str: str) -> List[str]:
    """Split a shell command on top-level `&&` operators while respecting quotes."""
    parts: List[str] = []
    buf: List[str] = []
    in_single = False
    in_double = False
    escape = False
    i = 0
    n = len(cmd_str)
    while i < n:
        ch = cmd_str[i]
        if escape:
            buf.append(ch)
            escape = False
            i += 1
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escape = True
            i += 1
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            i += 1
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            i += 1
            continue
        if not in_single and not in_double and cmd_str[i : i + 2] == "&&":
            seg = "".join(buf).strip()
            if seg:
                parts.append(seg)
            buf = []
            i += 2
            continue
        buf.append(ch)
        i += 1
    tail = "".join(buf).strip()
    if tail:
        parts.append(tail)
    return parts


def _run_shell_chain(
    cmd_str: str,
    cwd: str,
    env: Dict[str, str],
    timeout: int = 600,
) -> Tuple[int, str, str]:
    """Execute a command (or `&&` chain) sequentially inside `cwd`, failing fast."""
    segments = _split_and_chain(cmd_str)
    if not segments:
        return 0, "", ""

    combined_out: List[str] = []
    combined_err: List[str] = []
    for seg in segments:
        try:
            proc = subprocess.run(
                seg,
                cwd=cwd,
                env=env,
                shell=True,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as exc:
            out_s = (exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or ""))
            err_s = (exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            combined_out.append(out_s)
            combined_err.append(f"{err_s}\n[NGPowers DoD] Command timed out after {timeout}s: {seg}")
            return -1, "\n".join(combined_out), "\n".join(combined_err)
        except OSError as exc:
            combined_err.append(f"[NGPowers DoD] Failed to execute '{seg}': {exc}")
            return -1, "\n".join(combined_out), "\n".join(combined_err)

        if proc.stdout:
            combined_out.append(proc.stdout)
        if proc.stderr:
            combined_err.append(proc.stderr)
        if proc.returncode != 0:
            return proc.returncode, "\n".join(combined_out), "\n".join(combined_err)

    return 0, "\n".join(combined_out), "\n".join(combined_err)


def _tail_text(stdout: str, stderr: str, max_lines: int = 25, max_chars: int = 2000) -> str:
    merged = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part).strip()
    if not merged:
        return ""
    lines = merged.splitlines()[-max_lines:]
    tail = "\n".join(lines)
    if len(tail) > max_chars:
        tail = tail[-max_chars:]
    return tail


def run_component_dod_checks(
    project_root: str,
    repo_root: str,
    *,
    component_name: Optional[str] = None,
    stages: Optional[Sequence[str]] = None,
    extra_cmds: Optional[Sequence[str]] = None,
    dry_run: bool = False,
    timeout: int = 600,
) -> Dict[str, Any]:
    """Run extra pre-push commands and component DoD checks sequentially (fail-fast)."""
    proj_abs = os.path.abspath(project_root)
    repo_abs = _resolve_repo_root(repo_root)

    cfg = load_config(proj_abs) or {}
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}

    eff_stages = list(stages) if stages is not None else _normalize_cmd_list(hooks_cfg.get("pre_push_stages"))
    if not eff_stages:
        eff_stages = list(DEFAULT_PRE_PUSH_STAGES)

    comp_name, comp_meta = resolve_component_for_repo(proj_abs, repo_abs, component_name=component_name)

    plan: List[Tuple[str, str]] = []
    for raw_extra in _normalize_cmd_list(extra_cmds):
        plan.append(("pre_push_extra", _expand_placeholders(raw_extra, proj_abs, repo_abs)))
    plan.extend(expand_dod_commands(comp_meta, eff_stages, proj_abs, repo_abs))

    if not plan:
        return {
            "status": "skipped",
            "passed": True,
            "component": comp_name,
            "repo_root": _to_posix(repo_abs),
            "project_root": _to_posix(proj_abs),
            "reason": "no matching component checks configured" if not comp_name else "no commands configured",
            "steps": [],
        }

    env = os.environ.copy()
    env["PROJECT_ROOT"] = _to_posix(proj_abs)

    steps: List[Dict[str, Any]] = []
    for stage_label, command in plan:
        if dry_run:
            steps.append({
                "stage": stage_label,
                "command": command,
                "exit_code": 0,
                "duration_ms": 0,
                "error_tail": "",
                "dry_run": True,
            })
            continue

        t0 = time.monotonic()
        rc, out, err = _run_shell_chain(command, cwd=repo_abs, env=env, timeout=timeout)
        dur_ms = int((time.monotonic() - t0) * 1000)
        error_tail = _tail_text(out, err) if rc != 0 else ""
        steps.append({
            "stage": stage_label,
            "command": command,
            "exit_code": rc,
            "duration_ms": dur_ms,
            "error_tail": error_tail,
        })
        if rc != 0:
            return {
                "status": "failed",
                "passed": False,
                "component": comp_name,
                "repo_root": _to_posix(repo_abs),
                "project_root": _to_posix(proj_abs),
                "failed_stage": stage_label,
                "failed_command": command,
                "steps": steps,
            }

    return {
        "status": "passed",
        "passed": True,
        "component": comp_name,
        "repo_root": _to_posix(repo_abs),
        "project_root": _to_posix(proj_abs),
        "steps": steps,
    }


def _should_skip_via_env(env: Optional[Dict[str, str]] = None) -> Optional[str]:
    e = env if env is not None else os.environ
    for key in _SKIP_ENV_VARS:
        val = str(e.get(key) or "").strip().lower()
        if val in ("1", "true", "yes", "on"):
            return key
    return None


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(
        prog="ngpowers pre-push-gate",
        description="Run configured component DoD checks (build, lint, test) before git push.",
    )
    parser.add_argument("--dir", "--repo", dest="repo_dir", default=None, help="Target repository/worktree directory")
    parser.add_argument("--project-root", "--root", dest="project_root", default=None, help="NGPowers project root containing .ngpowers/config.yml")
    parser.add_argument("--component", default=None, help="Explicit component name in .ngpowers/config.yml")
    parser.add_argument("--stages", default=None, help="Comma-separated stage keys (default: hooks.pre_push_stages or build_cmd,lint_cmd,test_cmd)")
    parser.add_argument("--timeout", type=int, default=600, help="Per-command timeout in seconds (default: 600)")
    parser.add_argument("--dry-run", action="store_true", help="Print resolved commands without executing them")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON output")
    parser.add_argument("git_args", nargs="*", help="Optional trailing arguments passed by git pre-push hook (<remote> <url>)")

    args = parser.parse_args(list(argv) if argv is not None else None)

    skip_var = _should_skip_via_env()
    if skip_var:
        print(f"[NGPowers Pre-Push] WARNING: Bypassed via {skip_var}=1.", file=sys.stderr)
        if args.json:
            print(json.dumps({"status": "skipped", "passed": True, "reason": f"bypassed via {skip_var}=1", "steps": []}, indent=2))
        sys.exit(0)

    repo_dir = os.path.abspath(args.repo_dir or os.getcwd())
    env_project_root = str(os.environ.get("PROJECT_ROOT") or "").strip()
    if args.project_root:
        project_root = os.path.abspath(args.project_root)
    elif env_project_root and os.path.isdir(env_project_root):
        project_root = os.path.abspath(env_project_root)
    else:
        project_root = get_project_root(repo_dir)

    cfg = load_config(project_root) or {}
    hooks_cfg = cfg.get("hooks") if isinstance(cfg.get("hooks"), dict) else {}
    if hooks_cfg.get("pre_push_enabled") is False:
        msg = "pre_push_enabled is false in config.yml"
        if args.json:
            print(json.dumps({"status": "skipped", "passed": True, "reason": msg, "steps": []}, indent=2))
        else:
            print(f"[NGPowers Pre-Push] Skipped ({msg}).")
        sys.exit(0)

    stages = None
    if args.stages is not None:
        stages = [s.strip() for s in args.stages.split(",") if s.strip()]
    extra_cmds = _normalize_cmd_list(hooks_cfg.get("pre_push_extra_cmds"))

    if not args.json:
        print(f"[NGPowers Pre-Push] Running DoD gate (project={_to_posix(project_root)}, repo={_to_posix(_resolve_repo_root(repo_dir))})...")

    result = run_component_dod_checks(
        project_root,
        repo_dir,
        component_name=args.component,
        stages=stages,
        extra_cmds=extra_cmds,
        dry_run=args.dry_run,
        timeout=args.timeout,
    )

    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        comp_label = result.get("component") or os.path.basename(result["repo_root"])
        if result["status"] == "skipped":
            print(f"[NGPowers Pre-Push] Skipped for '{comp_label}': {result.get('reason')}.")
        else:
            for step in result["steps"]:
                status_tag = "DRY-RUN" if step.get("dry_run") else ("PASS" if step["exit_code"] == 0 else "FAIL")
                dur_s = f"{step['duration_ms'] / 1000:.2f}s"
                print(f"  [{status_tag}] {step['stage']} ({dur_s}): {step['command']}")
                if step.get("error_tail"):
                    print(step["error_tail"], file=sys.stderr)
            if result["passed"]:
                print(f"[NGPowers Pre-Push] PASSED for '{comp_label}'.")
            else:
                print(
                    f"[NGPowers Pre-Push] BLOCKED push for '{comp_label}' at stage '{result.get('failed_stage')}'. "
                    "Fix the errors above or bypass explicitly with SKIP_PRE_PUSH_DOD=1.",
                    file=sys.stderr,
                )

    sys.exit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
