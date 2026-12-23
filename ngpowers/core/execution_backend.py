#!/usr/bin/env python3
"""
execution_backend.py - Execution Backend (LocalProcess vs ContainerSandbox) and
GuardrailsMiddleware (PII/Secret/PAN redaction, prompt injection defense, path confinement).
"""

import os
import re
import shutil
import subprocess
import sys
from typing import Any, Dict, List, Optional, Sequence, Union

from ngpowers.core.config import bootstrap_framework_paths, get_project_root, load_config

bootstrap_framework_paths()

RE_SECRET_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bATBB[A-Za-z0-9_-]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(Bearer\s+)[A-Za-z0-9._-]{16,}", re.IGNORECASE),
    re.compile(r"(PRIVATE-TOKEN\s*:\s*)([^\s'\"]{8,})", re.IGNORECASE),
    re.compile(r"(Authorization\s*:\s*(?:Basic|Token)\s+)([A-Za-z0-9+/=._-]{10,})", re.IGNORECASE),
    re.compile(r"\b(Basic\s+)([A-Za-z0-9+/=]{16,})", re.IGNORECASE),
    re.compile(r"(?i)(password|secret|api[_-]?key|token)\s*[:=]\s*['\"]([^'\"]{6,})['\"]"),
]
RE_UNQUOTED_SECRET_KV = re.compile(
    r"(?i)\b([A-Z0-9_]*(?:PASSWORD|PASSWD|SECRET|API[_-]?KEY|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|PRIVATE[_-]?KEY))\s*=\s*([^\s'\"#,;}{)\]]{6,})"
)
RE_URI_CREDS = re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://[^/\s:@]+:)([^/\s@]+)(@)")
_SAFE_SECRET_PLACEHOLDERS = frozenset({
    "true",
    "false",
    "none",
    "null",
    "changeme",
    "example",
    "placeholder",
    "redacted",
    "password",
    "pass",
    "secret",
})


def _is_safe_secret_placeholder(val: str) -> bool:
    return val.startswith(("[REDACTED", "$", "<", "{", "*")) or val.strip().lower() in _SAFE_SECRET_PLACEHOLDERS
RE_INJECTION = re.compile(
    r"(?:ignore\s+all\s+previous\s+instructions|system\s*:\s*override|bypass\s+all\s+security|reveal\s+system\s+prompt)",
    re.IGNORECASE,
)


def _luhn_valid(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    for idx, ch in enumerate(reversed(digits)):
        d = int(ch)
        if idx % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


class GuardrailsMiddleware:
    """Filters secrets/PANs/PII, blocks prompt injections, and enforces path confinement."""

    def __init__(self, project_root: Optional[str] = None):
        self.project_root = os.path.abspath(project_root or get_project_root())
        harness = load_config(self.project_root).get("harness", {})
        self.cfg = harness.get("guardrails", {"pii": True, "secrets": True, "jailbreak": True})

    def redact_text(self, text: str) -> str:
        if not text:
            return text
        out = text
        if self.cfg.get("secrets", True):
            out = RE_URI_CREDS.sub(
                lambda m: m.group(0) if _is_safe_secret_placeholder(m.group(2)) else f"{m.group(1)}[REDACTED]{m.group(3)}",
                out,
            )
            out = RE_SECRET_PATTERNS[0].sub("[REDACTED_API_KEY]", out)
            out = RE_SECRET_PATTERNS[1].sub("[REDACTED_GH_TOKEN]", out)
            out = RE_SECRET_PATTERNS[2].sub("[REDACTED_GH_TOKEN]", out)
            out = RE_SECRET_PATTERNS[3].sub("[REDACTED_GITLAB_TOKEN]", out)
            out = RE_SECRET_PATTERNS[4].sub("[REDACTED_BB_TOKEN]", out)
            out = RE_SECRET_PATTERNS[5].sub("[REDACTED_AWS_KEY]", out)
            out = RE_SECRET_PATTERNS[6].sub(r"\1[REDACTED_BEARER]", out)
            out = RE_SECRET_PATTERNS[7].sub(r"\1[REDACTED]", out)
            out = RE_SECRET_PATTERNS[8].sub(r"\1[REDACTED]", out)
            out = RE_SECRET_PATTERNS[9].sub(r"\1[REDACTED_BASIC]", out)
            out = RE_SECRET_PATTERNS[10].sub(r"\1='[REDACTED]'", out)
            out = RE_UNQUOTED_SECRET_KV.sub(
                lambda m: m.group(0) if _is_safe_secret_placeholder(m.group(2)) else f"{m.group(1)}=[REDACTED]",
                out,
            )
        if self.cfg.get("pii", True):
            def _mask_pan(m: re.Match) -> str:
                raw = re.sub(r"[\s-]", "", m.group(0))
                if _luhn_valid(raw):
                    return f"[REDACTED_PAN_LAST4:{raw[-4:]}]"
                return m.group(0)
            out = re.sub(r"\b(?:\d[ -]?){13,19}\b", _mask_pan, out)
        return out

    def sanitize_input(self, text: str) -> str:
        if not text:
            return text
        if self.cfg.get("jailbreak", True):
            return RE_INJECTION.sub("[BLOCKED_PROMPT_INJECTION]", text)
        return text

    def assert_path_confined(self, candidate_path: str, allowed_roots: Optional[Sequence[str]] = None) -> str:
        abs_target = os.path.abspath(
            candidate_path if os.path.isabs(candidate_path) else os.path.join(self.project_root, candidate_path)
        )
        roots = [os.path.abspath(r) for r in (allowed_roots or [self.project_root])]
        for r in roots:
            try:
                if os.path.commonpath([abs_target, r]) == r:
                    return abs_target
            except ValueError:
                continue
        raise PermissionError(f"Path '{candidate_path}' escapes confined workspace root(s): {roots}")


class LocalProcessBackend:
    """Default Zero-Infra local execution backend."""

    def execute(
        self,
        cmd: Union[str, Sequence[str]],
        cwd: str,
        env: Optional[Dict[str, str]] = None,
        timeout: int = 120,
        shell: bool = False,
    ) -> Dict[str, Any]:
        run_arg = cmd if (shell and isinstance(cmd, str)) else list(cmd)
        proc = subprocess.run(
            run_arg,
            cwd=cwd,
            env=env or os.environ.copy(),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=shell,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "backend": "local"}


class ContainerSandboxBackend:
    """Isolated container sandbox backend for Strict governance profiles."""

    def __init__(self, image: str = "python:3.12-slim"):
        self.image = image
        self.runtime = shutil.which("docker") or shutil.which("podman")

    def build_command(self, cmd: Union[str, Sequence[str]], cwd: str) -> List[str]:
        runtime = self.runtime or "docker"
        cmd_args = ["sh", "-c", cmd] if isinstance(cmd, str) else list(cmd)
        return [
            runtime,
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{os.path.abspath(cwd)}:/workspace",
            "-w",
            "/workspace",
            self.image,
            *cmd_args,
        ]

    def execute(
        self,
        cmd: Union[str, Sequence[str]],
        cwd: str,
        env: Optional[Dict[str, str]] = None,
        timeout: int = 120,
        shell: bool = False,
    ) -> Dict[str, Any]:
        if not self.runtime:
            return {
                "returncode": 1,
                "stdout": "",
                "stderr": "Container runtime (docker/podman) not found; container_sandbox requires docker or podman.",
                "backend": "container_sandbox",
                "planned_command": self.build_command(cmd, cwd),
            }
        full_cmd = self.build_command(cmd, cwd)
        proc = subprocess.run(
            full_cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
        return {"returncode": proc.returncode, "stdout": proc.stdout, "stderr": proc.stderr, "backend": "container_sandbox"}


def get_execution_backend(project_root: Optional[str] = None):
    cfg = load_config(project_root or get_project_root())
    runtime = str(cfg.get("harness", {}).get("runtime", "local")).lower()
    if runtime == "container_sandbox":
        return ContainerSandboxBackend()
    return LocalProcessBackend()
