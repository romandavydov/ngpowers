"""Pluggable external skill scanner adapters (SkillSpector, Cisco Skill Scanner, Snyk Agent Scan)."""

from __future__ import annotations

import json
import os
import re
import shutil
import site
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from ngpowers.security.skill_audit_rules import Finding, ScannerStatus


def _find_scanner_executable(names: Sequence[str]) -> Optional[str]:
    """Locate binary on PATH, Python executable Scripts dir, or user site Scripts dir."""
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit

    cand_dirs: List[Path] = [Path(sys.executable).resolve().parent, Path(sys.executable).resolve().parent / "Scripts"]
    try:
        ub = site.getuserbase()
        if ub:
            cand_dirs.extend([Path(ub) / "Scripts", Path(ub) / "bin"])
        usp = site.getusersitepackages()
        if usp:
            # Windows Store Python places Scripts beside site-packages
            cand_dirs.append(Path(usp).resolve().parent / "Scripts")
    except Exception:
        pass

    exts = (".exe", ".cmd", ".bat", "") if os.name == "nt" else ("",)
    for d in cand_dirs:
        if not d.is_dir():
            continue
        for name in names:
            for ext in exts:
                p = d / f"{name}{ext}"
                if p.is_file():
                    return str(p)
    return None

def _normalize_severity(raw: Any) -> str:
    s = str(raw or "MEDIUM").strip().upper()
    mapping = {
        "CRITICAL": "CRITICAL",
        "CRIT": "CRITICAL",
        "ERROR": "HIGH",
        "HIGH": "HIGH",
        "WARNING": "MEDIUM",
        "WARN": "MEDIUM",
        "MEDIUM": "MEDIUM",
        "MODERATE": "MEDIUM",
        "LOW": "LOW",
        "INFO": "INFO",
        "INFORMATIONAL": "INFO",
        "NOTE": "INFO",
        "SAFE": "INFO",
    }
    return mapping.get(s, "MEDIUM")

def _extract_json_payload(stdout: str, output_file: Optional[Path]) -> Optional[Any]:
    if output_file and output_file.is_file():
        try:
            txt = output_file.read_text(encoding="utf-8", errors="replace").strip()
            if txt:
                return json.loads(txt)
        except (OSError, json.JSONDecodeError):
            pass
    raw = (stdout or "").strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # Try locating first JSON object/array in mixed stdout
        for ch_open, ch_close in (("{", "}"), ("[", "]")):
            i = raw.find(ch_open)
            j = raw.rfind(ch_close)
            if i != -1 and j > i:
                try:
                    return json.loads(raw[i:j + 1])
                except json.JSONDecodeError:
                    pass
    return None

def _map_external_path_to_skill(raw_file: str, skill_dirs: List[Path]) -> Tuple[str, str]:
    """Map an external finding file path to (skill_name, rel_path_within_skill)."""
    if not raw_file:
        return (skill_dirs[0].name if len(skill_dirs) == 1 else ""), ""
    norm = raw_file.replace("\\", "/")
    for sd in skill_dirs:
        sd_norm = sd.resolve().as_posix()
        if norm.startswith(sd_norm + "/"):
            return sd.name, norm[len(sd_norm) + 1:]
        marker = f"/{sd.name}/"
        if marker in norm:
            return sd.name, norm.split(marker, 1)[1]
        if norm.startswith(f"{sd.name}/"):
            return sd.name, norm[len(sd.name) + 1:]
        if norm == sd.name or norm == sd_norm:
            return sd.name, "SKILL.md"
    return (skill_dirs[0].name if len(skill_dirs) == 1 else ""), norm

class ExternalScannerAdapter:
    name: str = "external"
    aliases: Tuple[str, ...] = ()
    binary_names: Tuple[str, ...] = ()
    upgrade_cmd: str = ""

    def detect(self) -> ScannerStatus:
        exe = _find_scanner_executable(self.binary_names)
        if not exe:
            return ScannerStatus(
                name=self.name,
                available=False,
                upgrade_cmd=self.upgrade_cmd,
                error="Binary not installed or not on PATH",
            )
        ver = self._query_version(exe)
        return ScannerStatus(
            name=self.name,
            available=True,
            version=ver,
            executable=exe,
            upgrade_cmd=self.upgrade_cmd,
        )

    def _query_version(self, exe: str) -> str:
        try:
            res = subprocess.run(
                [exe, "--version"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            out = (res.stdout or res.stderr or "").strip().splitlines()
            return out[0][:80] if out else "unknown"
        except (OSError, subprocess.SubprocessError):
            return "unknown"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 120,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        raise NotImplementedError

class SkillSpectorAdapter(ExternalScannerAdapter):
    name = "skillspector"
    aliases = ("skillspector", "nvidia")
    binary_names = ("skillspector",)
    upgrade_cmd = "python -m pip install --upgrade skillspector"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 180,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        # Scan parent dir recursively when multiple skills share the same parent.
        # Note: SkillSpector rejects --output on Windows ("Safe file output is unsupported"),
        # so we always consume JSON from stdout.
        parents = {sd.parent.resolve() for sd in skill_dirs}
        use_recursive = len(skill_dirs) > 1 and len(parents) == 1
        targets: List[Path] = [next(iter(parents))] if use_recursive else skill_dirs

        errors: List[str] = []
        for tgt in targets:
            try:
                cmd = [status.executable, "scan", str(tgt), "--format", "json"]
                if use_recursive:
                    cmd.extend(["--recursive", "--max-skills", str(max(64, len(skill_dirs) + 20))])
                if not with_llm:
                    cmd.append("--no-llm")
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, None)
                if payload is None:
                    err_msg = (res.stderr or res.stdout or f"exit={res.returncode}").strip()[:240]
                    errors.append(err_msg)
                    continue
                extracted = self._parse_payload(payload, skill_dirs, status.version)
                for sname, flist in extracted.items():
                    per_skill.setdefault(sname, []).extend(flist)
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill

    def _parse_payload(
        self,
        payload: Any,
        skill_dirs: List[Path],
        version: str,
    ) -> Dict[str, List[Finding]]:
        out: Dict[str, List[Finding]] = {}
        raw_items: List[Dict[str, Any]] = []

        def _collect_items(s_hint: str, items: Iterable[Any]) -> None:
            for item in items:
                if isinstance(item, dict):
                    fc = dict(item)
                    if s_hint:
                        fc.setdefault("_skill_hint", s_hint)
                    raw_items.append(fc)

        if isinstance(payload, dict):
            single_hint = ""
            if isinstance(payload.get("skill"), dict):
                single_hint = str(payload["skill"].get("name") or payload["skill"].get("source") or "")
            for list_key in ("issues", "findings"):
                if isinstance(payload.get(list_key), list):
                    _collect_items(single_hint, payload[list_key])
            for key in ("results", "skills", "reports"):
                val = payload.get(key)
                if isinstance(val, list):
                    for entry in val:
                        if not isinstance(entry, dict):
                            continue
                        s_hint = str(
                            entry.get("skill_name")
                            or entry.get("name")
                            or entry.get("path")
                            or (entry.get("skill") or {}).get("name", "")
                        )
                        for list_key in ("issues", "findings"):
                            if isinstance(entry.get(list_key), list):
                                _collect_items(s_hint, entry[list_key])
        elif isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, dict):
                    if isinstance(entry.get("issues"), list) or isinstance(entry.get("findings"), list):
                        s_hint = str(entry.get("skill_name") or entry.get("name") or entry.get("path") or "")
                        _collect_items(s_hint, entry.get("issues") or entry.get("findings") or [])
                    else:
                        raw_items.append(entry)

        valid_names = {sd.name for sd in skill_dirs}
        for item in raw_items:
            loc = item.get("location") if isinstance(item.get("location"), dict) else {}
            raw_file = str(
                loc.get("file")
                or item.get("file_path")
                or item.get("file")
                or item.get("path")
                or ""
            )
            hint_raw = str(item.get("_skill_hint") or "")
            hint_name = Path(hint_raw).name if hint_raw else ""
            if hint_name in valid_names:
                sname = hint_name
                _, rel_file = _map_external_path_to_skill(raw_file, [sd for sd in skill_dirs if sd.name == sname])
            else:
                sname, rel_file = _map_external_path_to_skill(raw_file, skill_dirs)
            if not sname or sname not in valid_names:
                continue

            rid = str(item.get("id") or item.get("rule_id") or item.get("pattern_id") or item.get("category") or "EXT-SPEC")
            sev = _normalize_severity(item.get("severity") or item.get("level"))
            pattern_txt = str(item.get("pattern") or "").strip()
            expl_txt = str(item.get("explanation") or item.get("description") or item.get("message") or "").strip()
            msg = f"{pattern_txt}: {expl_txt}" if pattern_txt and expl_txt and pattern_txt != expl_txt else (expl_txt or pattern_txt or rid)
            line_raw = loc.get("start_line") or item.get("line_number") or item.get("line") or 0
            line = int(line_raw) if str(line_raw).isdigit() else 0
            rem = str(item.get("remediation") or item.get("recommendation") or "").strip()
            snip = str(item.get("code_snippet") or item.get("matched_text") or item.get("snippet") or "")[:140]
            cat_lower = f"{rid} {item.get('category', '')} {msg}".lower()
            dim = "honesty" if any(k in cat_lower for k in ("unicode", "bidi", "hidden", "mismatch", "obfuscat", "concealed")) else "security"

            out.setdefault(sname, []).append(Finding(
                rule_id=f"EXT-SP-{rid}",
                dimension=dim,
                severity=sev,
                engine="skillspector",
                file=rel_file,
                line=line,
                snippet=snip,
                message=msg,
                remediation=rem,
                scanner_version=version,
            ))
        return out

class CiscoSkillScannerAdapter(ExternalScannerAdapter):
    name = "cisco-skill-scanner"
    aliases = ("cisco", "skill-scanner", "cisco-skill-scanner")
    binary_names = ("skill-scanner",)
    upgrade_cmd = "python -m pip install --upgrade cisco-ai-skill-scanner"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 180,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        errors: List[str] = []

        parents = {sd.parent.resolve() for sd in skill_dirs}
        use_scan_all = False
        if len(skill_dirs) > 1 and len(parents) == 1:
            try:
                hres = subprocess.run(
                    [status.executable, "--help"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=8,
                )
                use_scan_all = "scan-all" in (hres.stdout or "")
            except (OSError, subprocess.SubprocessError):
                use_scan_all = False

        runs: List[Tuple[str, Path]] = []
        if use_scan_all:
            runs.append(("scan-all", next(iter(parents))))
        else:
            for sd in skill_dirs:
                runs.append(("scan", sd))

        for subcmd, tgt in runs:
            with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tf:
                tmp_json = Path(tf.name)
            try:
                cmd = [
                    status.executable,
                    subcmd,
                    str(tgt),
                    "--use-behavioral",
                    "--format",
                    "json",
                    "--output-json",
                    str(tmp_json),
                ]
                if subcmd == "scan-all":
                    cmd.append("--recursive")
                if with_llm:
                    cmd.append("--use-llm")
                res = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, tmp_json)
                if payload is None:
                    err_msg = (res.stderr or res.stdout or f"exit={res.returncode}").strip()[:240]
                    errors.append(err_msg)
                    continue
                extracted = self._parse_payload(payload, skill_dirs, status.version)
                for sname, flist in extracted.items():
                    per_skill.setdefault(sname, []).extend(flist)
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))
            finally:
                try:
                    tmp_json.unlink(missing_ok=True)
                except OSError:
                    pass

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill

    def _parse_payload(
        self,
        payload: Any,
        skill_dirs: List[Path],
        version: str,
    ) -> Dict[str, List[Finding]]:
        out: Dict[str, List[Finding]] = {}
        valid_names = {sd.name for sd in skill_dirs}

        def _consume_skill_block(skill_hint: str, items: Iterable[Any]) -> None:
            for item in items:
                if not isinstance(item, dict):
                    continue
                raw_file = str(item.get("file_path") or item.get("file") or item.get("path") or "")
                sname, rel_file = _map_external_path_to_skill(raw_file, skill_dirs)
                if not sname and skill_hint:
                    cand = Path(skill_hint).name
                    if cand in valid_names:
                        sname = cand
                if not sname or sname not in valid_names:
                    continue
                rid = str(item.get("rule_id") or item.get("id") or item.get("category") or "CISCO")
                sev = _normalize_severity(item.get("severity") or item.get("level"))
                title = str(item.get("title") or "").strip()
                desc = str(item.get("description") or item.get("message") or "").strip()
                msg = f"{title}: {desc}" if title and desc and title != desc else (desc or title or rid)
                line_val = item.get("line_number") or item.get("line") or 0
                line = int(line_val) if str(line_val).isdigit() else 0
                rem = str(item.get("remediation") or item.get("recommendation") or "").strip()
                out.setdefault(sname, []).append(Finding(
                    rule_id=f"EXT-CS-{rid}",
                    dimension="security",
                    severity=sev,
                    engine="cisco-skill-scanner",
                    file=rel_file,
                    line=line,
                    snippet=str(item.get("snippet") or "")[:140],
                    message=msg,
                    remediation=rem,
                    scanner_version=version,
                ))

        if isinstance(payload, dict):
            if isinstance(payload.get("findings"), list):
                _consume_skill_block(str(payload.get("skill_name") or payload.get("skill_directory") or ""), payload["findings"])
            for key in ("results", "skills"):
                if isinstance(payload.get(key), list):
                    for entry in payload[key]:
                        if isinstance(entry, dict) and isinstance(entry.get("findings"), list):
                            _consume_skill_block(str(entry.get("skill_name") or entry.get("skill_directory") or ""), entry["findings"])
        elif isinstance(payload, list):
            for entry in payload:
                if isinstance(entry, dict) and isinstance(entry.get("findings"), list):
                    _consume_skill_block(str(entry.get("skill_name") or entry.get("skill_directory") or ""), entry["findings"])
        return out

class SnykAgentScanAdapter(ExternalScannerAdapter):
    name = "snyk-agent-scan"
    aliases = ("snyk", "agent-scan", "mcp-scan")
    binary_names = ("snyk-agent-scan", "agent-scan", "mcp-scan")
    upgrade_cmd = "python -m pip install --upgrade snyk-agent-scan"

    def scan(
        self,
        skill_dirs: List[Path],
        with_llm: bool = False,
        timeout_sec: int = 120,
    ) -> Tuple[ScannerStatus, Dict[str, List[Finding]]]:
        status = self.detect()
        per_skill: Dict[str, List[Finding]] = {}
        if not status.available or not skill_dirs:
            return status, per_skill

        t0 = time.monotonic()
        errors: List[str] = []
        for sd in skill_dirs:
            try:
                res = subprocess.run(
                    [status.executable, "scan", "--skills", str(sd), "--json"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
                payload = _extract_json_payload(res.stdout, None)
                if not isinstance(payload, dict):
                    if res.returncode != 0:
                        errors.append((res.stderr or res.stdout or f"exit={res.returncode}").strip()[:180])
                    continue
                for item in payload.get("issues", []) or payload.get("findings", []):
                    if not isinstance(item, dict):
                        continue
                    sev = _normalize_severity(item.get("severity") or "MEDIUM")
                    rid = str(item.get("code") or item.get("id") or "SNYK")
                    msg = str(item.get("message") or item.get("description") or rid).strip()
                    per_skill.setdefault(sd.name, []).append(Finding(
                        rule_id=f"EXT-SNYK-{rid}",
                        dimension="security",
                        severity=sev,
                        engine="snyk-agent-scan",
                        file="SKILL.md",
                        line=0,
                        message=msg,
                        scanner_version=status.version,
                    ))
            except (OSError, subprocess.SubprocessError) as exc:
                errors.append(str(exc))

        status.executed = True
        status.duration_ms = int((time.monotonic() - t0) * 1000)
        status.findings_count = sum(len(v) for v in per_skill.values())
        if errors:
            status.error = "; ".join(errors)[:240]
        return status, per_skill

ALL_EXTERNAL_ADAPTERS: Tuple[ExternalScannerAdapter, ...] = (
    SkillSpectorAdapter(),
    CiscoSkillScannerAdapter(),
    SnykAgentScanAdapter(),
)

def _select_adapters(scanners_spec: str) -> Tuple[bool, List[ExternalScannerAdapter]]:
    tokens = [t.strip().lower() for t in scanners_spec.split(",") if t.strip()]
    if not tokens or tokens == ["auto"]:
        return True, [ad for ad in ALL_EXTERNAL_ADAPTERS if ad.detect().available]
    if tokens == ["native"]:
        return True, []
    if tokens == ["all"]:
        return True, list(ALL_EXTERNAL_ADAPTERS)

    run_native = "native" in tokens
    selected: List[ExternalScannerAdapter] = []
    for ad in ALL_EXTERNAL_ADAPTERS:
        if ad.name in tokens or any(al in tokens for al in ad.aliases):
            selected.append(ad)
    if not run_native and not selected:
        run_native = True
    return run_native, selected
