"""Polyglot mutation engine detection and Go/TypeScript/C# wrappers."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ngpowers.quality.mutation.models import TargetSummary, compute_score
from ngpowers.quality.mutation.polyglot_rust import _targets_involve_rust


def _targets_involve_ext_or_marker(
    project_root: str,
    raw_targets: Sequence[str],
    extensions: Tuple[str, ...],
    marker_files: Tuple[str, ...] = (),
    marker_suffixes: Tuple[str, ...] = (),
) -> bool:
    root = Path(project_root)
    for raw in raw_targets:
        norm = str(raw).replace("\\", "/")
        if any(norm.endswith(ext) for ext in extensions):
            return True
        p = Path(raw) if os.path.isabs(raw) else (root / raw)
        if p.is_file():
            if any(p.name == m for m in marker_files) or any(p.name.endswith(s) for s in marker_suffixes):
                return True
        elif p.is_dir():
            for mf in marker_files:
                if (p / mf).is_file():
                    return True
            if marker_suffixes and any(
                f.is_file() and any(f.name.endswith(s) for s in marker_suffixes) for f in p.iterdir()
            ):
                return True
            for ext in extensions:
                if next(p.rglob(f"*{ext}"), None) is not None:
                    return True
    return False


def _detect_polyglot_engine(
    project_root: str,
    raw_targets: Sequence[str],
    changed_paths: Sequence[str],
) -> str:
    """Detect native mutation engine (rust | go | ts | csharp) when Python targets are absent."""
    if any(p.endswith(".rs") for p in changed_paths) or (
        raw_targets and _targets_involve_rust(project_root, raw_targets)
    ):
        return "rust"
    if any(p.endswith(".go") for p in changed_paths) or (
        raw_targets and _targets_involve_ext_or_marker(project_root, raw_targets, (".go",), ("go.mod",))
    ):
        return "go"
    ts_exts = (".ts", ".tsx", ".js", ".jsx")
    if any(p.endswith(ts_exts) for p in changed_paths) or (
        raw_targets
        and _targets_involve_ext_or_marker(
            project_root,
            raw_targets,
            ts_exts,
            ("package.json", "stryker.config.mjs", "stryker.config.js", "stryker.config.json"),
        )
    ):
        return "ts"
    if any(p.endswith((".cs", ".csproj", ".sln")) for p in changed_paths) or (
        raw_targets
        and _targets_involve_ext_or_marker(
            project_root, raw_targets, (".cs",), (), (".csproj", ".sln")
        )
    ):
        return "csharp"
    return "python"


def _file_sha256_prefix(abs_file: Path) -> str:
    if not abs_file.is_file():
        return ""
    try:
        return hashlib.sha256(abs_file.read_bytes()).hexdigest()[:16]
    except OSError:
        return ""


def _build_summaries_from_grouped(
    grouped: Dict[str, Dict[str, object]],
    project_root: str,
) -> List[TargetSummary]:
    root = Path(project_root)
    summaries: List[TargetSummary] = []
    for file_rel, bucket in sorted(grouped.items()):
        killed = int(bucket["killed"])
        survived = int(bucket["survived"])
        timeout = int(bucket["timeout"])
        errors = int(bucket["errors"])
        total = killed + survived + timeout + errors
        survived_list = bucket["survived_mutants"]
        assert isinstance(survived_list, list)
        summaries.append(
            TargetSummary(
                file_path=file_rel,
                total=total,
                killed=killed,
                survived=survived,
                timeout=timeout,
                errors=errors,
                score=compute_score(killed, timeout, survived),
                duration_sec=round(float(bucket.get("duration", 0.0)), 2),
                survived_mutants=survived_list,
                file_hash=_file_sha256_prefix(root / file_rel),
            )
        )
    return summaries


def build_go_gremlins_command(
    project_root: str,
    output_path: str,
    diff_ref: Optional[str] = None,
    raw_targets: Sequence[str] = (),
    use_schemata: bool = False,
) -> List[str]:
    """Construct `gremlins unleash` command for Go mutation testing."""
    gremlins = shutil.which("gremlins") or "gremlins"
    cmd: List[str] = [gremlins, "unleash", "--output", str(output_path)]
    if use_schemata or os.environ.get("NGPOWERS_GO_SCHEMATA") == "1":
        cmd.append("--schemata")
    if diff_ref:
        cmd.extend(["--diff", str(diff_ref)])
    for tgt in raw_targets:
        norm = str(tgt).replace("\\", "/").strip()
        if norm:
            cmd.append(norm)
    return cmd


def parse_gremlins_output(json_path: str, project_root: str) -> List[TargetSummary]:
    """Parse Gremlins JSON report into per-file TargetSummary objects."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    grouped: Dict[str, Dict[str, object]] = {}

    file_entries: List[Tuple[str, List[Dict[str, object]]]] = []
    if isinstance(data.get("files"), list):
        for fobj in data["files"]:
            if isinstance(fobj, dict):
                fname = str(fobj.get("fileName") or fobj.get("file") or "unknown")
                file_entries.append((fname, list(fobj.get("mutations") or [])))
    elif isinstance(data.get("mutations"), list):
        by_file: Dict[str, List[Dict[str, object]]] = {}
        for mobj in data["mutations"]:
            if isinstance(mobj, dict):
                fname = str(mobj.get("file") or mobj.get("fileName") or "unknown")
                by_file.setdefault(fname, []).append(mobj)
        file_entries = list(by_file.items())

    for raw_file, muts in file_entries:
        file_rel = raw_file.replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {"killed": 0, "survived": 0, "timeout": 0, "errors": 0, "duration": 0.0, "survived_mutants": []},
        )
        for m in muts:
            if not isinstance(m, dict):
                continue
            status = str(m.get("status") or "").upper()
            if status in ("KILLED",):
                bucket["killed"] = int(bucket["killed"]) + 1
            elif status in ("TIMED_OUT", "TIMEOUT"):
                bucket["timeout"] = int(bucket["timeout"]) + 1
            elif status in ("LIVED", "SURVIVED", "NOT_COVERED"):
                bucket["survived"] = int(bucket["survived"]) + 1
                ln = int(m.get("line") or 0)
                col = int(m.get("column") or m.get("col") or 0)
                kind = str(m.get("type") or "mutant")
                digest = hashlib.sha256(f"{file_rel}:{ln}:{col}:{kind}".encode("utf-8")).hexdigest()[:10]
                s_list = bucket["survived_mutants"]
                assert isinstance(s_list, list)
                s_list.append({
                    "id": f"{Path(file_rel).stem}:{ln}:{digest}",
                    "line": ln,
                    "kind": kind,
                    "original": str(m.get("original") or m.get("type") or kind),
                    "mutated": str(m.get("mutated") or m.get("replacement") or f"<mutated:{kind}>"),
                })
            elif status in ("NOT_VIABLE", "RUNNABLE_ERROR", "ERROR"):
                bucket["errors"] = int(bucket["errors"]) + 1

    return _build_summaries_from_grouped(grouped, project_root)


def run_go_mutations(
    project_root: str,
    diff_ref: Optional[str] = None,
    raw_targets: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
    use_schemata: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    with tempfile.TemporaryDirectory(prefix="ngp_gremlins_") as tmp_dir:
        out_json = Path(tmp_dir) / "gremlins.json"
        cmd = build_go_gremlins_command(
            project_root,
            str(out_json),
            diff_ref=diff_ref,
            raw_targets=raw_targets,
            use_schemata=use_schemata,
        )
        print(f"[NGPowers Mutate] Engine: go | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["gremlins binary not found in PATH for Go mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"gremlins timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)
        if not out_json.is_file():
            detail = f"exit code {proc.returncode}"
            return [], [f"gremlins did not produce JSON report ({detail})"]
        try:
            return parse_gremlins_output(str(out_json), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing gremlins output: {exc}"]


def parse_stryker_mutation_report(json_path: str, project_root: str) -> List[TargetSummary]:
    """Parse mutation-testing-elements JSON report (shared by StrykerJS & Stryker.NET)."""
    data = json.loads(Path(json_path).read_text(encoding="utf-8"))
    files_obj = data.get("files") or {}
    grouped: Dict[str, Dict[str, object]] = {}

    for raw_file, fdata in files_obj.items():
        if not isinstance(fdata, dict):
            continue
        file_rel = str(raw_file).replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {"killed": 0, "survived": 0, "timeout": 0, "errors": 0, "duration": 0.0, "survived_mutants": []},
        )
        for m in fdata.get("mutants") or []:
            if not isinstance(m, dict):
                continue
            status = str(m.get("status") or "")
            if status == "Ignored":
                continue
            if status == "Killed":
                bucket["killed"] = int(bucket["killed"]) + 1
            elif status == "Timeout":
                bucket["timeout"] = int(bucket["timeout"]) + 1
            elif status in ("Survived", "NoCoverage"):
                bucket["survived"] = int(bucket["survived"]) + 1
                loc = (m.get("location") or {}).get("start") or {}
                ln = int(loc.get("line") or 0)
                col = int(loc.get("column") or 0)
                kind = str(m.get("mutatorName") or "mutant")
                mutated = str(m.get("replacement") or "")
                digest = hashlib.sha256(f"{file_rel}:{ln}:{col}:{kind}:{mutated}".encode("utf-8")).hexdigest()[:10]
                s_list = bucket["survived_mutants"]
                assert isinstance(s_list, list)
                s_list.append({
                    "id": str(m.get("id") or f"{Path(file_rel).stem}:{ln}:{digest}"),
                    "line": ln,
                    "kind": kind,
                    "original": str(m.get("description") or kind),
                    "mutated": mutated,
                })
            elif status in ("CompileError", "RuntimeError"):
                bucket["errors"] = int(bucket["errors"]) + 1

    return _build_summaries_from_grouped(grouped, project_root)


def build_stryker_js_command(
    project_root: str,
    report_path: str,
    mutate_files: Sequence[str] = (),
    since_ref: Optional[str] = None,
) -> List[str]:
    """Construct local StrykerJS command via npx (--no-install) for TypeScript/JavaScript mutation testing."""
    npx = shutil.which("npx") or "npx"
    cmd: List[str] = [
        npx,
        "--no-install",
        "stryker",
        "run",
        "--reporters",
        "json",
        "--jsonReporter.fileName",
        str(report_path),
    ]
    if since_ref:
        cmd.extend(["--incremental", "--since", str(since_ref)])
    cleaned_files = [str(f).replace("\\", "/").strip() for f in mutate_files if str(f).strip()]
    if cleaned_files:
        cmd.extend(["-m", ",".join(cleaned_files)])
    return cmd


def run_ts_mutations(
    project_root: str,
    since_ref: Optional[str] = None,
    mutate_files: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    with tempfile.TemporaryDirectory(prefix="ngp_stryker_js_") as tmp_dir:
        rep_json = Path(tmp_dir) / "mutation-report.json"
        cmd = build_stryker_js_command(project_root, str(rep_json), mutate_files=mutate_files, since_ref=since_ref)
        print(f"[NGPowers Mutate] Engine: ts | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["Node runner (npx) executable not found in PATH for TypeScript/JS mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"StrykerJS timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)
        if not rep_json.is_file():
            return [], [f"StrykerJS did not produce JSON report (exit code {proc.returncode})"]
        try:
            return parse_stryker_mutation_report(str(rep_json), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing StrykerJS report: {exc}"]


def build_stryker_net_command(
    project_root: str,
    output_dir: str,
    mutate_files: Sequence[str] = (),
    since_ref: Optional[str] = None,
) -> List[str]:
    """Construct `dotnet stryker` command for C# / .NET mutation testing."""
    dotnet = shutil.which("dotnet") or "dotnet"
    cmd: List[str] = [dotnet, "stryker", "--reporter", "json", "--output", str(output_dir)]
    if since_ref:
        cmd.append(f"--since:{since_ref}")
    cleaned_files = [str(f).replace("\\", "/").strip() for f in mutate_files if str(f).strip()]
    if cleaned_files:
        cmd.extend(["--mutate", ",".join(cleaned_files)])
    return cmd


def run_csharp_mutations(
    project_root: str,
    since_ref: Optional[str] = None,
    mutate_files: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    with tempfile.TemporaryDirectory(prefix="ngp_stryker_net_") as tmp_dir:
        out_dir = Path(tmp_dir) / "out"
        out_dir.mkdir(parents=True, exist_ok=True)
        cmd = build_stryker_net_command(project_root, str(out_dir), mutate_files=mutate_files, since_ref=since_ref)
        print(f"[NGPowers Mutate] Engine: csharp | Command: {' '.join(cmd)}", flush=True)
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            return [], ["dotnet binary not found in PATH for C# mutation testing."]
        except subprocess.TimeoutExpired:
            return [], [f"Stryker.NET timed out after {max_duration:.0f}s"]

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)

        candidates = list(out_dir.rglob("*mutation-report*.json"))
        if not candidates:
            return [], [f"Stryker.NET did not produce mutation-report.json (exit code {proc.returncode})"]
        try:
            return parse_stryker_mutation_report(str(candidates[0]), project_root), []
        except Exception as exc:
            return [], [f"Failed parsing Stryker.NET report: {exc}"]
