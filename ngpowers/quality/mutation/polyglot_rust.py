"""Rust cargo-mutants command builder, outcome parser, and runner."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from ngpowers.quality.mutation.models import TargetSummary, compute_score


def _targets_involve_rust(project_root: str, raw_targets: Sequence[str]) -> bool:
    """Return True if any target path is a .rs file or a directory containing Cargo.toml/.rs."""
    root = Path(project_root)
    for raw in raw_targets:
        tpath = root / raw
        if raw.endswith(".rs") or (tpath.is_file() and tpath.suffix == ".rs"):
            return True
        if tpath.is_dir():
            if (tpath / "Cargo.toml").is_file() or any(tpath.rglob("*.rs")):
                return True
    return False


def _read_cargo_package_name(cargo_toml_path: Path) -> Optional[str]:
    if not cargo_toml_path.is_file():
        return None
    try:
        text = cargo_toml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return None
    in_package = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("["):
            in_package = line == "[package]"
            continue
        if in_package:
            m = re.match(r'^name\s*=\s*["\']([^"\']+)["\']', line)
            if m:
                return m.group(1)
    return None


def _cargo_toml_has_mutants_profile(cargo_toml_path: Path) -> bool:
    if not cargo_toml_path.is_file():
        return False
    try:
        text = cargo_toml_path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return False
    return bool(re.search(r"(?m)^\s*\[profile\.mutants\]", text))


def _resolve_rust_target_filters(
    project_root: str,
    raw_targets: Sequence[str],
) -> Tuple[List[str], List[str], Optional[str]]:
    """Map --target paths into (--file globs, --package names, --manifest-path)."""
    root = Path(project_root).resolve()
    root_has_manifest = (root / "Cargo.toml").is_file()
    file_filters: List[str] = []
    package_filters: List[str] = []
    manifest_path: Optional[str] = None

    for raw in raw_targets:
        tpath = Path(project_root) / raw
        try:
            rel = tpath.resolve().relative_to(root).as_posix()
        except ValueError:
            rel = raw.replace("\\", "/")

        if tpath.is_file() or raw.endswith(".rs"):
            file_filters.append(rel)
            continue

        if tpath.is_dir():
            cargo_toml = tpath / "Cargo.toml"
            if cargo_toml.is_file():
                if tpath.resolve() == root:
                    continue
                if root_has_manifest:
                    pkg_name = _read_cargo_package_name(cargo_toml)
                    if pkg_name:
                        package_filters.append(pkg_name)
                    else:
                        file_filters.append(f"{rel}/**/*.rs")
                elif manifest_path is None:
                    manifest_path = str(cargo_toml)
            elif rel and rel != ".":
                file_filters.append(f"{rel}/**/*.rs")

    return file_filters, package_filters, manifest_path


def build_cargo_mutants_command(
    project_root: str,
    output_dir: str,
    patch_file: Optional[str] = None,
    raw_targets: Sequence[str] = (),
) -> List[str]:
    """Construct `cargo mutants` command with nextest, profile, jobs, and diff/target filters."""
    cargo = shutil.which("cargo") or "cargo"
    cmd: List[str] = [cargo, "mutants", "--json", "--output", str(output_dir)]

    if patch_file:
        cmd.extend(["--in-diff", str(patch_file)])

    manifest_to_check = Path(project_root) / "Cargo.toml"
    if not patch_file and raw_targets:
        file_filters, package_filters, manifest_path = _resolve_rust_target_filters(project_root, raw_targets)
        if manifest_path:
            cmd.extend(["--manifest-path", manifest_path])
            manifest_to_check = Path(manifest_path)
        for pkg in package_filters:
            cmd.extend(["--package", pkg])
        for fglob in file_filters:
            cmd.extend(["--file", fglob])

    if os.environ.get("NGPOWERS_RUST_NO_NEXTEST") != "1" and shutil.which("cargo-nextest"):
        cmd.append("--test-tool=nextest")

    if _cargo_toml_has_mutants_profile(manifest_to_check):
        cmd.append("--profile=mutants")

    jobs = (os.environ.get("NGPOWERS_MUTANTS_JOBS") or "").strip() or "4"
    cmd.extend(["-j", jobs])
    return cmd


def _extract_rust_original_label(mutant_obj: Dict[str, object]) -> str:
    name = str(mutant_obj.get("name") or "")
    m = re.search(r":\s*replace\s+(.+?)\s+with\s+", name)
    if m:
        return m.group(1).strip()
    fn_obj = mutant_obj.get("function")
    if isinstance(fn_obj, dict) and fn_obj.get("function_name"):
        return str(fn_obj["function_name"])
    return name or "<original>"


def parse_cargo_mutants_outcomes(outcomes_path: str, project_root: str) -> List[TargetSummary]:
    """Parse cargo-mutants `outcomes.json` into per-file TargetSummary objects."""
    data = json.loads(Path(outcomes_path).read_text(encoding="utf-8"))
    raw_outcomes = data.get("outcomes") or []

    grouped: Dict[str, Dict[str, object]] = {}

    for entry in raw_outcomes:
        if not isinstance(entry, dict):
            continue
        scenario = entry.get("scenario")
        summary_kind = str(entry.get("summary") or "")

        if scenario == "Baseline":
            if summary_kind != "Success":
                raise RuntimeError(f"Rust baseline tests failed before mutation ({summary_kind})")
            continue

        if not isinstance(scenario, dict) or "Mutant" not in scenario:
            continue
        mutant_obj = scenario.get("Mutant")
        if not isinstance(mutant_obj, dict):
            continue

        file_rel = str(mutant_obj.get("file") or "unknown").replace("\\", "/")
        bucket = grouped.setdefault(
            file_rel,
            {
                "killed": 0,
                "survived": 0,
                "timeout": 0,
                "errors": 0,
                "duration": 0.0,
                "survived_mutants": [],
            },
        )

        phase_results = entry.get("phase_results") or []
        if isinstance(phase_results, list):
            for pr in phase_results:
                if isinstance(pr, dict) and pr.get("duration") is not None:
                    bucket["duration"] = float(bucket["duration"]) + float(pr["duration"])

        if summary_kind == "CaughtMutant":
            bucket["killed"] = int(bucket["killed"]) + 1
        elif summary_kind == "MissedMutant":
            bucket["survived"] = int(bucket["survived"]) + 1
            span = mutant_obj.get("span") or {}
            start = span.get("start") if isinstance(span, dict) else {}
            line_num = int((start or {}).get("line") or 0)
            col_num = int((start or {}).get("column") or 0)
            kind = str(mutant_obj.get("genre") or "mutant")
            mutated = str(mutant_obj.get("replacement") or "")
            original = _extract_rust_original_label(mutant_obj)
            digest = hashlib.sha256(
                f"{file_rel}:{line_num}:{col_num}:{kind}:{mutated}".encode("utf-8")
            ).hexdigest()[:10]
            survived_list = bucket["survived_mutants"]
            assert isinstance(survived_list, list)
            survived_list.append(
                {
                    "id": f"{Path(file_rel).stem}:{line_num}:{digest}",
                    "line": line_num,
                    "kind": kind,
                    "original": original,
                    "mutated": mutated,
                }
            )
        elif summary_kind == "Timeout":
            bucket["timeout"] = int(bucket["timeout"]) + 1
        elif summary_kind == "Unviable":
            bucket["errors"] = int(bucket["errors"]) + 1
        else:
            bucket["errors"] = int(bucket["errors"]) + 1

    summaries: List[TargetSummary] = []
    root = Path(project_root)
    for file_rel, bucket in sorted(grouped.items()):
        killed = int(bucket["killed"])
        survived = int(bucket["survived"])
        timeout = int(bucket["timeout"])
        errors = int(bucket["errors"])
        total = killed + survived + timeout + errors
        abs_file = root / file_rel
        file_hash = ""
        if abs_file.is_file():
            try:
                file_hash = hashlib.sha256(abs_file.read_bytes()).hexdigest()[:16]
            except OSError:
                file_hash = ""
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
                duration_sec=round(float(bucket["duration"]), 2),
                survived_mutants=survived_list,
                file_hash=file_hash,
            )
        )
    return summaries


def run_rust_mutations(
    project_root: str,
    diff_text: Optional[str] = None,
    raw_targets: Sequence[str] = (),
    max_duration: Optional[float] = None,
    verbose: bool = False,
) -> Tuple[List[TargetSummary], List[str]]:
    """Run cargo-mutants in a temporary output dir (and optional temp diff file) and parse outcomes."""
    failures: List[str] = []
    with tempfile.TemporaryDirectory(prefix="ngp_mutants_") as tmp_dir:
        tmp_path = Path(tmp_dir)
        out_dir = tmp_path / "out"
        out_dir.mkdir(parents=True, exist_ok=True)

        patch_file: Optional[str] = None
        if diff_text is not None:
            patch_path = tmp_path / "changes.patch"
            patch_path.write_text(diff_text, encoding="utf-8")
            patch_file = str(patch_path)

        cmd = build_cargo_mutants_command(
            project_root=project_root,
            output_dir=str(out_dir),
            patch_file=patch_file,
            raw_targets=raw_targets,
        )
        print(f"[NGPowers Mutate] Engine: rust | Command: {' '.join(cmd)}", flush=True)

        env = os.environ.copy()
        env["CARGO_TERM_COLOR"] = "never"
        try:
            proc = subprocess.run(
                cmd,
                cwd=project_root,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=max_duration if (max_duration and max_duration > 0) else None,
                shell=False,
            )
        except FileNotFoundError:
            failures.append("cargo binary not found in PATH for Rust mutation testing.")
            return [], failures
        except subprocess.TimeoutExpired:
            failures.append(f"cargo mutants timed out after {max_duration:.0f}s")
            return [], failures

        if verbose:
            if proc.stdout:
                print(proc.stdout, flush=True)
            if proc.stderr:
                print(proc.stderr, file=sys.stderr, flush=True)

        outcomes_file = out_dir / "mutants.out" / "outcomes.json"
        if not outcomes_file.is_file():
            snippet = ((proc.stderr or "") + "\n" + (proc.stdout or "")).strip().splitlines()[-5:]
            detail = " | ".join(s.strip() for s in snippet if s.strip()) or f"exit code {proc.returncode}"
            failures.append(f"cargo mutants did not produce outcomes.json ({detail})")
            return [], failures

        try:
            summaries = parse_cargo_mutants_outcomes(str(outcomes_file), project_root)
        except RuntimeError as exc:
            failures.append(str(exc))
            return [], failures

        for s in summaries:
            print(
                f"  -> {s.file_path}: Score {s.score:.2f}% "
                f"(killed={s.killed}, timeout={s.timeout}, survived={s.survived}, "
                f"unviable={s.errors}, total={s.total}, {s.duration_sec:.1f}s)",
                flush=True,
            )
        return summaries, failures
