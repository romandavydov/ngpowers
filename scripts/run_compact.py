#!/usr/bin/env python3
"""
run_compact.py - Token-Efficient Subprocess Output Wrapper for NGPowers (NGP-09).
Saves full stdout+stderr to .ngpowers/logs/ and prints only exit code, summary,
and the last 30 error/output lines.
"""

import argparse
from datetime import datetime, timezone
import json
import os
import re
import subprocess
import sys
from typing import Any, Dict, List, Optional, Tuple

_script_dir = os.path.dirname(os.path.realpath(__file__))
if _script_dir not in sys.path:
    sys.path.insert(0, _script_dir)

from load_config import bootstrap_framework_paths, get_project_root, load_config

bootstrap_framework_paths()

_ERR_LINE_RE = re.compile(r"\b(error|err|fail|failed|fatal|panic|exception|traceback)\b", re.IGNORECASE)
DEFAULT_CLI_COMPACT_BYTES = 4096


def _select_compact_lines(
    all_lines: List[str],
    returncode: int,
    max_error_lines: int,
) -> Tuple[List[str], List[str]]:
    limit = max(1, int(max_error_lines))
    err_lines = [ln for ln in all_lines if _ERR_LINE_RE.search(ln)]
    if err_lines:
        tail_lines = err_lines[-limit:]
    else:
        tail_lines = all_lines[-limit:] if returncode != 0 else all_lines[-min(5, limit):]
    return err_lines, tail_lines


def _resolve_compact_limit_bytes(
    project_root: Optional[str] = None,
    max_bytes: Optional[int] = None,
) -> int:
    if max_bytes is not None:
        return int(max_bytes)
    env_val = os.environ.get("NGPOWERS_COMPACT_MAX_BYTES", "").strip()
    if env_val:
        try:
            return int(env_val)
        except ValueError:
            pass
    try:
        cfg = load_config(project_root) if project_root else load_config()
        cb = cfg.get("context_budget", {}) if isinstance(cfg, dict) else {}
        if isinstance(cb, dict) and cb.get("max_cli_output_bytes") is not None:
            return int(cb["max_cli_output_bytes"])
    except Exception:
        pass
    return DEFAULT_CLI_COMPACT_BYTES


def compact_text_output(
    text: str,
    project_root: Optional[str] = None,
    label: str = "cli",
    exit_code: int = 0,
    max_bytes: Optional[int] = None,
    max_error_lines: int = 30,
) -> Tuple[str, bool, Optional[str]]:
    """Persist noisy text output to .ngpowers/logs/ and return a byte-capped summary."""
    raw_bytes = len(text.encode("utf-8", errors="replace"))
    limit_bytes = _resolve_compact_limit_bytes(project_root=project_root, max_bytes=max_bytes)
    if limit_bytes <= 0 or raw_bytes <= limit_bytes:
        return text, False, None

    root = os.path.abspath(project_root or get_project_root())
    logs_dir = os.path.join(root, ".ngpowers", "logs")
    os.makedirs(logs_dir, exist_ok=True)

    safe_label = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(label or "cli")).strip("_") or "cli"
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(logs_dir, f"compact_{safe_label}_{ts}_{os.getpid()}.log")
    with open(log_path, "w", encoding="utf-8", errors="replace") as f:
        f.write(text)
    rel_log_path = os.path.relpath(log_path, root).replace("\\", "/")

    all_lines = text.splitlines()
    _, tail_lines = _select_compact_lines(all_lines, exit_code, max_error_lines)
    header = (
        f"[NGPowers Auto-Compact] {safe_label} "
        f"(exit={exit_code}, bytes={raw_bytes}, lines={len(all_lines)}) -> full log: {rel_log_path}"
    )

    body_lines = list(tail_lines)
    while True:
        candidate = header if not body_lines else f"{header}\n--- Key/Tail Lines ---\n" + "\n".join(body_lines)
        if len(candidate.encode("utf-8", errors="replace")) <= limit_bytes:
            return candidate, True, rel_log_path
        if len(body_lines) > 1:
            body_lines.pop(0)
        elif len(body_lines) == 1:
            # Truncate single overlong line while keeping header and log path intact
            avail = max(0, limit_bytes - len(f"{header}\n--- Key/Tail Lines ---\n...".encode("utf-8")))
            trimmed = body_lines[0].encode("utf-8", errors="replace")[:avail].decode("utf-8", errors="ignore")
            body_lines[0] = f"{trimmed}..." if trimmed else "..."
            final_cand = f"{header}\n--- Key/Tail Lines ---\n{body_lines[0]}"
            if len(final_cand.encode("utf-8", errors="replace")) <= limit_bytes:
                return final_cand, True, rel_log_path
            return header[:limit_bytes], True, rel_log_path
        else:
            return header[:limit_bytes], True, rel_log_path


def run_compact_command(
    cmd: List[str],
    project_root: Optional[str] = None,
    max_error_lines: int = 30,
) -> Dict[str, Any]:
    """Executes `cmd`, persists full log to .ngpowers/logs/, and returns a compact summary."""
    if not cmd:
        raise ValueError("No command specified for run-compact.")
    root = os.path.abspath(project_root or get_project_root())
    logs_dir = os.path.join(root, ".ngpowers", "logs")
    os.makedirs(logs_dir, exist_ok=True)

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    log_path = os.path.join(logs_dir, f"compact_{ts}_{os.getpid()}.log")

    proc = subprocess.run(
        cmd,
        cwd=root,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )

    combined = ""
    if proc.stdout:
        combined += proc.stdout
    if proc.stderr:
        if combined and not combined.endswith("\n"):
            combined += "\n"
        combined += proc.stderr

    with open(log_path, "w", encoding="utf-8", errors="replace") as f:
        f.write(combined)

    all_lines = combined.splitlines()
    err_lines, tail_lines = _select_compact_lines(all_lines, proc.returncode, max_error_lines)

    return {
        "exit_code": proc.returncode,
        "command": cmd,
        "log_path": log_path,
        "rel_log_path": os.path.relpath(log_path, root).replace("\\", "/"),
        "total_lines": len(all_lines),
        "error_line_count": len(err_lines),
        "tail_lines": tail_lines,
    }


def main(argv: Optional[List[str]] = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    if "--" in raw_argv:
        sep_idx = raw_argv.index("--")
        own_args = raw_argv[:sep_idx]
        cmd = raw_argv[sep_idx + 1:]
    else:
        own_args = []
        cmd = []
        i = 0
        while i < len(raw_argv):
            tok = raw_argv[i]
            if tok in ("--json", "-h", "--help"):
                own_args.append(tok)
                i += 1
            elif tok in ("--dir", "--project-root", "--max-error-lines") and i + 1 < len(raw_argv):
                own_args.extend([tok, raw_argv[i + 1]])
                i += 2
            else:
                cmd = raw_argv[i:]
                break

    parser = argparse.ArgumentParser(description="NGPowers Compact Command Output Wrapper")
    parser.add_argument("--dir", "--project-root", dest="project_root", default=None, help="Target project root")
    parser.add_argument("--max-error-lines", type=int, default=30, help="Max error/tail lines to display")
    parser.add_argument("--json", action="store_true", help="Output JSON summary")
    args = parser.parse_args(own_args)

    if not cmd:
        parser.error("Command required: ngpowers run-compact -- <cmd>")

    res = run_compact_command(
        cmd,
        project_root=args.project_root,
        max_error_lines=args.max_error_lines,
    )
    if args.json:
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        status_label = "OK" if res["exit_code"] == 0 else "FAILED"
        print(
            f"[NGPowers Compact] {status_label} (exit={res['exit_code']}) | "
            f"lines={res['total_lines']} | log={res['rel_log_path']}"
        )
        if res["tail_lines"]:
            print("--- Last Error/Output Lines ---")
            for ln in res["tail_lines"]:
                print(ln)
    return int(res["exit_code"])


if __name__ == "__main__":
    sys.exit(main())
