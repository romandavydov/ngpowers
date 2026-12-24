"""Version safety probing for security scanner binaries (supply-chain & CVE guards)."""

from __future__ import annotations

import re
import subprocess
from typing import Dict, List, Optional, Tuple

_SEMVER_RE = re.compile(r"\bv?(\d+)\.(\d+)\.(\d+)\b")

_COMPROMISED_TRIVY_VERSIONS = frozenset({
    (0, 69, 4),
    (0, 69, 5),
    (0, 69, 6),
})

_MIN_SAFE_GITLEAKS_VERSION = (8, 30, 1)

_VERSION_PROBE_ARGS: Dict[str, List[str]] = {
    "trivy": ["--version"],
    "gitleaks": ["version"],
}


def parse_semver_tuple(raw: str) -> Optional[Tuple[int, int, int]]:
    """Extract the first major.minor.patch tuple from CLI version output."""
    if not raw:
        return None
    match = _SEMVER_RE.search(raw)
    if not match:
        return None
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def check_scanner_version_safety(tool: str, version_text: str) -> Optional[Dict[str, str]]:
    """Return a structured warning dict if a scanner version has a known critical/high advisory."""
    ver = parse_semver_tuple(version_text)
    if ver is None:
        return None
    ver_str = f"{ver[0]}.{ver[1]}.{ver[2]}"

    if tool == "trivy" and ver in _COMPROMISED_TRIVY_VERSIONS:
        return {
            "tool": "trivy",
            "version": ver_str,
            "cve": "CVE-2026-33634",
            "severity": "CRITICAL",
            "message": (
                f"Trivy {ver_str} is in the compromised supply-chain release window (v0.69.4-v0.69.6)."
            ),
            "remediation": (
                "Replace immediately with a clean verified Trivy release (e.g. v0.69.3 or patched later release); "
                "pin trivy-action >= v0.35.0 by commit SHA."
            ),
        }

    if tool == "gitleaks" and ver < _MIN_SAFE_GITLEAKS_VERSION:
        return {
            "tool": "gitleaks",
            "version": ver_str,
            "cve": "CVE-2026-63728",
            "severity": "HIGH",
            "message": (
                f"Gitleaks {ver_str} is below 8.30.1 (template injection via non-hermetic Sprig functions)."
            ),
            "remediation": "Upgrade gitleaks to >= 8.30.1.",
        }

    return None


def probe_scanner_version(tool: str, exe_path: str) -> str:
    """Safely probe CLI version text for supported security scanners without shell=True."""
    probe_args = _VERSION_PROBE_ARGS.get(tool)
    if not probe_args or not exe_path:
        return ""
    try:
        res = subprocess.run(
            [exe_path, *probe_args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            shell=False,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return ((res.stdout or "") + "\n" + (res.stderr or "")).strip()
