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
import signal
import socket
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple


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


def _is_port_open(port: int, timeout: float = 0.5) -> bool:
    """Return True if a TCP listener accepts connections on 127.0.0.1:<port> or ::1:<port>."""
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return True
        except OSError:
            continue
    return False


def is_server_ready(
    port: int,
    timeout: int = 30,
    proc: Optional[subprocess.Popen[Any]] = None,
) -> bool:
    """Poll localhost:<port> until TCP connection succeeds, process exits, or timeout expires."""
    deadline = time.monotonic() + max(0, timeout)
    while time.monotonic() <= deadline:
        if proc is not None and proc.poll() is not None:
            return False
        if _is_port_open(port, timeout=1.0):
            return True
        time.sleep(0.25)
    return False


def _read_log_tail(
    log_file: Any,
    max_lines: int = 30,
    max_chars: int = 4000,
    max_read_bytes: int = 65536,
) -> str:
    """Return the last `max_lines` lines (capped to `max_chars`) from the tail of a server log file."""
    try:
        log_file.flush()
        log_file.seek(0, os.SEEK_END)
        size = log_file.tell()
        log_file.seek(max(0, size - max(1, max_read_bytes)))
        raw = log_file.read()
        text = raw.decode("utf-8", errors="replace") if isinstance(raw, (bytes, bytearray)) else str(raw)
    except OSError:
        return ""
    lines = text.splitlines()
    tail = "\n".join(lines[-max(1, max_lines):]).strip()
    if len(tail) > max_chars:
        return tail[-max_chars:]
    return tail


def _terminate_process_tree(proc: subprocess.Popen[Any]) -> None:
    """Terminate a spawned server process and its child process tree."""
    if proc.poll() is not None:
        return
    if os.name == "nt":
        try:
            res = subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                capture_output=True,
                shell=False,
                timeout=5,
            )
            if res.returncode == 0:
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    pass
                return
        except (OSError, subprocess.SubprocessError):
            pass
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
        return

    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except OSError:
        try:
            proc.terminate()
        except OSError:
            return
    try:
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            proc.kill()
        proc.wait()


class _ServerGroup:
    """Context manager launching ServerSpecs and terminating them cleanly on exit or error."""

    def __init__(self, specs: Sequence[ServerSpec], timeout: int) -> None:
        self._specs = list(specs)
        self._timeout = timeout
        self._procs: List[subprocess.Popen[Any]] = []
        self._log_files: List[Any] = []

    def _stop_all(self) -> None:
        if not self._procs and not self._log_files:
            return
        if self._procs:
            print(f"\nStopping {len(self._procs)} server(s)...")
            for idx in range(len(self._procs) - 1, -1, -1):
                _terminate_process_tree(self._procs[idx])
                print(f"Server {idx + 1} stopped")
            print("All servers stopped")
        for log_file in self._log_files:
            try:
                log_file.close()
            except OSError:
                pass
        self._procs.clear()
        self._log_files.clear()

    def __enter__(self) -> "_ServerGroup":
        try:
            for idx, spec in enumerate(self._specs, start=1):
                if _is_port_open(spec.port, timeout=0.3):
                    raise RuntimeError(
                        f"Port {spec.port} is already in use before starting server {idx}: {spec.raw_cmd}"
                    )
                print(f"Starting server {idx}/{len(self._specs)}: {spec.raw_cmd}")
                log_file = tempfile.TemporaryFile(mode="w+b")
                self._log_files.append(log_file)
                popen_kwargs: dict[str, Any] = {
                    "cwd": spec.cwd,
                    "shell": False,
                    "stdout": log_file,
                    "stderr": subprocess.STDOUT,
                }
                if os.name != "nt":
                    popen_kwargs["start_new_session"] = True
                proc = subprocess.Popen(spec.argv, **popen_kwargs)
                self._procs.append(proc)
                print(f"Waiting for server on port {spec.port}...")
                if not is_server_ready(spec.port, timeout=self._timeout, proc=proc):
                    tail = _read_log_tail(log_file)
                    if tail:
                        print(f"--- Server {idx} startup log tail ---\n{tail}\n--- End log tail ---", file=sys.stderr)
                    if proc.poll() is not None:
                        raise RuntimeError(
                            f"Server {idx} exited early with code {proc.returncode} before opening port {spec.port}"
                        )
                    raise RuntimeError(
                        f"Server {idx} failed to become ready on port {spec.port} within {self._timeout}s"
                    )
                print(f"Server ready on port {spec.port}")
            print(f"\nAll {len(self._specs)} server(s) ready")
            return self
        except BaseException:
            self._stop_all()
            raise

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self._stop_all()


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

    resolved_cmd = shutil.which(command[0])
    if resolved_cmd:
        command[0] = resolved_cmd

    specs: List[ServerSpec] = []
    for raw_cmd, port in zip(args.servers, args.ports):
        try:
            cwd, parsed_argv = parse_server_command(raw_cmd)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            sys.exit(1)
        specs.append(ServerSpec(raw_cmd=raw_cmd, cwd=cwd, argv=parsed_argv, port=port))

    try:
        with _ServerGroup(specs, timeout=args.timeout):
            print(f"Running: {' '.join(command)}\n")
            result = subprocess.run(command, shell=False)
            sys.exit(result.returncode)
    except (RuntimeError, OSError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
