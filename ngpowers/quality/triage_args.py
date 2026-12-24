"""Shared working-directory argument parsing for stack triage CLI wrappers."""

from __future__ import annotations

import os
from typing import List, Optional, Sequence, Tuple

DIR_FLAGS: Tuple[str, ...] = ("--dir", "--cwd", "--project-root", "--root")


def extract_work_dir_arg(argv: Sequence[str]) -> Tuple[Optional[str], List[str]]:
    """Extract a working-directory flag placed before the first '--' separator.

    Supports both ``--flag VALUE`` and ``--flag=VALUE`` for ``DIR_FLAGS``.
    Everything from the first ``--`` onward is preserved verbatim in the
    returned remaining argument list. When multiple flags are supplied, the
    last one wins.
    """
    work_dir: Optional[str] = None
    remaining: List[str] = []
    args = list(argv)
    idx = 0
    total = len(args)

    while idx < total:
        tok = args[idx]
        if tok == "--":
            remaining.extend(args[idx:])
            break
        if tok in DIR_FLAGS:
            if idx + 1 >= total or args[idx + 1] == "--" or not str(args[idx + 1]).strip():
                raise ValueError(f"Missing value for {tok}")
            work_dir = args[idx + 1]
            idx += 2
            continue
        matched_eq = False
        for flag in DIR_FLAGS:
            prefix = f"{flag}="
            if tok.startswith(prefix):
                val = tok[len(prefix):]
                if not val.strip():
                    raise ValueError(f"Missing value for {flag}")
                work_dir = val
                matched_eq = True
                break
        if matched_eq:
            idx += 1
            continue
        remaining.append(tok)
        idx += 1

    return work_dir, remaining


def resolve_work_dir(raw_dir: Optional[str]) -> str:
    """Resolve and validate a target working directory, defaulting to cwd."""
    if raw_dir is None:
        return os.getcwd()
    abs_dir = os.path.abspath(raw_dir)
    if not os.path.isdir(abs_dir):
        raise ValueError(f"Target directory does not exist: {abs_dir}")
    return abs_dir
