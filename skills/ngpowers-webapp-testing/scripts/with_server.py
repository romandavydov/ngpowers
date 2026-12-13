#!/usr/bin/env python3
"""
with_server.py - NGPowers multi-server lifecycle runner for QA/E2E commands.
Starts one or more local servers safely (shell=False), polls localhost ports
until ready, runs the target command, and guarantees orderly process teardown.
"""

from __future__ import annotations

import argparse
import os
import re
import shlex
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple


def _bootstrap_ngpowers() -> Optional[str]:
    for start in (
        os.environ.get("FRAMEWORK_ROOT", ""),
        os.path.realpath(__file__),
        os.path.abspath(__file__),
        os.getcwd(),
    ):
        if not start:
            continue
        curr = start if os.path.isdir(start) else os.path.dirname(start)
        while curr != os.path.dirname(curr):
            for sub in ("scripts", os.path.join(".ngpowers", "scripts"), os.path.join(".agents", "scripts")):
                cand = os.path.join(curr, sub)
                if os.path.isfile(os.path.join(cand, "load_config.py")):
                    if cand not in sys.path:
                        sys.path.insert(0, cand)
                    from load_config import bootstrap_framework_paths
                    return bootstrap_framework_paths()
            curr = os.path.dirname(curr)
    return None


_bootstrap_ngpowers()

_CD_PREFIX_RE = re.compile(r'^\s*cd\s+(?:"([^"]+)"|\'([^\']+)\'|(\S+))\s*&&\s*(.+)$')
_UNSAFE_SHELL_RE = re.compile(r"(?:[;|`]|\|\||&&|\$\()")


@dataclass(frozen=True)
class ServerSpec:
    raw_cmd: str
    cwd: Optional[str]
    argv: List[str]
    port: int


def parse_server_command(cmd_str: str) -> Tuple[Optional[str], List[str]]:
    """
    Parse a server launch string (supporting optional leading `cd <dir> && <cmd>`)
    into `(cwd, argv)` without invoking a shell. Rejects shell metacharacters.
    """
    if not isinstance(cmd_str, str) or not cmd_str.strip():
        raise ValueError("Server command cannot be empty")

    cwd: Optional[str] = None
    remaining = cmd_str.strip()
    cd_match = _CD_PREFIX_RE.match(remaining)
    if cd_match:
        cwd = cd_match.group(1) or cd_match.group(2) or cd_match.group(3)
        remaining = cd_match.group(4).strip()

    if _UNSAFE_SHELL_RE.search(remaining):
        raise ValueError(f"Unsafe shell metacharacters in server command: {cmd_str!r}")

    raw_argv = shlex.split(remaining, posix=(os.name != "nt"))
    argv = [
        tok[1:-1] if os.name == "nt" and len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in ('"', "'") else tok
        for tok in raw_argv
    ]
    if not argv:
        raise ValueError(f"Could not parse executable from command: {cmd_str!r}")

    resolved = shutil.which(argv[0])
    if resolved:
        argv[0] = resolved
    return cwd, argv


def is_server_ready(port: int, timeout: int = 30) -> bool:
    """Poll localhost:<port> until TCP connection succeeds or timeout expires."""
    deadline = time.monotonic() + max(0, timeout)
    while time.monotonic() <= deadline:
        try:
            with socket.create_connection(("localhost", port), timeout=1):
                return True
        except OSError:
            time.sleep(0.25)
    return False


class _ServerGroup:
    """Context manager launching ServerSpecs and terminating them on exit."""

    def __init__(self, specs: Sequence[ServerSpec], timeout: int) -> None:
        self._specs = list(specs)
        self._timeout = timeout
        self._procs: List[subprocess.Popen[bytes]] = []

    def __enter__(self) -> "_ServerGroup":
        for idx, spec in enumerate(self._specs, start=1):
            print(f"Starting server {idx}/{len(self._specs)}: {spec.raw_cmd}")
            proc = subprocess.Popen(
                spec.argv,
                cwd=spec.cwd,
                shell=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
            self._procs.append(proc)
            print(f"Waiting for server on port {spec.port}...")
            if not is_server_ready(spec.port, timeout=self._timeout):
                raise RuntimeError(f"Server failed to become ready on port {spec.port} within {self._timeout}s")
            print(f"Server ready on port {spec.port}")
        print(f"\nAll {len(self._specs)} server(s) ready")
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if not self._procs:
            return
        print(f"\nStopping {len(self._procs)} server(s)...")
        for idx, proc in enumerate(self._procs, start=1):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            print(f"Server {idx} stopped")
        print("All servers stopped")


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description="Run a command with one or more managed local servers")
    parser.add_argument("--server", action="append", dest="servers", required=True, help="Server launch command")
    parser.add_argument("--port", action="append", dest="ports", type=int, required=True, help="TCP port per --server")
    parser.add_argument("--timeout", type=int, default=30, help="Readiness timeout in seconds per server (default: 30)")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="Command to execute after servers are ready")

    args = parser.parse_args(list(argv) if argv is not None else None)
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        print("Error: No command specified to run", file=sys.stderr)
        sys.exit(1)
    if len(args.servers) != len(args.ports):
        print("Error: Number of --server and --port arguments must match", file=sys.stderr)
        sys.exit(1)

    specs: List[ServerSpec] = []
    for raw_cmd, port in zip(args.servers, args.ports):
        try:
            cwd, parsed_argv = parse_server_command(raw_cmd)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        specs.append(ServerSpec(raw_cmd=raw_cmd, cwd=cwd, argv=parsed_argv, port=port))

    with _ServerGroup(specs, timeout=args.timeout):
        print(f"Running: {' '.join(command)}\n")
        result = subprocess.run(command, shell=False)
        sys.exit(result.returncode)


if __name__ == "__main__":
    main()
