"""Mutation result caching, config loading, baseline ratchets, and Markdown reporting."""

from __future__ import annotations

import fnmatch
import hashlib
import json
from pathlib import Path
from typing import Dict, List, Optional, Sequence

from ngpowers.quality.mutation.models import Mutant, TargetSummary

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


def _compute_tests_fingerprint(project_root: str, test_files: Sequence[str], test_runner: str = "unittest") -> str:
    h = hashlib.sha256()
    h.update(f"runner={test_runner}\n".encode("utf-8"))
    root = Path(project_root)
    if not test_files:
        tests_dir = root / "tests"
        if tests_dir.is_dir():
            for p in sorted(tests_dir.rglob("*.py")):
                try:
                    h.update(p.relative_to(root).as_posix().encode("utf-8"))
                    h.update(p.read_bytes())
                except OSError:
                    pass
    else:
        for t in sorted(test_files):
            rel_f = t.split("::")[0]
            cand = root / rel_f
            if not cand.is_file() and "." in t and test_runner == "unittest":
                mod_cand = root / (t.split(".")[0] + ".py")
                if not mod_cand.is_file():
                    parts = t.split(".")
                    for k in range(len(parts), 0, -1):
                        p_cand = root / ("/".join(parts[:k]) + ".py")
                        if p_cand.is_file():
                            cand = p_cand
                            break
            h.update(t.encode("utf-8"))
            if cand.is_file():
                try:
                    h.update(cand.read_bytes())
                except OSError:
                    pass
    return h.hexdigest()[:16]


def _load_mutation_cache(cache_path: str) -> Dict[str, Dict[str, object]]:
    p = Path(cache_path)
    if not p.is_file():
        return {}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        entries = data.get("entries")
        return dict(entries) if isinstance(entries, dict) else {}
    except Exception:
        return {}


def _save_mutation_cache(cache_path: str, entries: Dict[str, Dict[str, object]]) -> None:
    p = Path(cache_path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if len(entries) > 5000:
        trimmed_keys = sorted(entries.keys())[-5000:]
        entries = {k: entries[k] for k in trimmed_keys}
    payload = {"version": "1.0", "entries": entries}
    p.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _mutant_cache_key(file_hash: str, tests_fp: str, mutant: Mutant) -> str:
    return f"{file_hash}:{tests_fp}:{mutant.mutant_id}"


def load_mutation_config(config_path: str) -> Dict[str, object]:
    """Load .ngpowers/mutation.yml configuration."""
    p = Path(config_path)
    if not p.is_file():
        raise FileNotFoundError(f"Mutation config not found: {config_path}")
    text = p.read_text(encoding="utf-8")
    if p.suffix.lower() == ".json":
        return json.loads(text)
    if yaml is None:
        raise RuntimeError("PyYAML is required to load YAML mutation config.")
    return yaml.safe_load(text) or {}


def is_excluded(rel_path: str, patterns: Sequence[str]) -> bool:
    norm = rel_path.replace("\\", "/")
    return any(fnmatch.fnmatch(norm, pat) for pat in patterns)


def format_markdown_report(summaries: Sequence[TargetSummary], overall_score: Optional[float]) -> str:
    """Render a clean Markdown report of mutation testing results."""
    score_display = f"{overall_score:.2f}%" if overall_score is not None else "N/A (time budget exhausted)"
    lines = [
        "# Mutation Testing Report",
        "",
        f"**Overall Mutation Score:** `{score_display}`",
        "",
        "| File | Total | Killed | Timeout | Survived | Score | Time |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in summaries:
        lines.append(
            f"| `{s.file_path}` | {s.total} | {s.killed} | {s.timeout} | {s.survived} | **{s.score:.2f}%** | {s.duration_sec:.1f}s |"
        )

    survived_all = [(s.file_path, m) for s in summaries for m in s.survived_mutants]
    if survived_all:
        lines.extend(["", "## Survived Mutants (Action Required)", ""])
        for fpath, m in survived_all:
            lines.append(
                f"- `{fpath}:{m['line']}` (`{m['kind']}`): `{m['original']}` -> `{m['mutated']}`"
            )
    else:
        lines.extend(["", "All generated mutants were killed!"])
    lines.append("")
    return "\n".join(lines)


def check_baseline_regressions(
    summaries: Sequence[TargetSummary],
    baseline_path: str,
    tolerance: float = 0.0,
) -> List[str]:
    """Compare current summaries against saved baseline; return regression messages."""
    bp = Path(baseline_path)
    if not bp.is_file():
        return [f"Baseline file not found: {baseline_path} (run with --save-baseline first)"]
    baseline = json.loads(bp.read_text(encoding="utf-8"))
    files_map = baseline.get("files", {})
    regressions: List[str] = []
    for s in summaries:
        prev = files_map.get(s.file_path)
        if not prev:
            continue
        prev_score = float(prev.get("score", 0.0))
        if s.score + tolerance < prev_score:
            regressions.append(
                f"{s.file_path}: score regressed {prev_score:.2f}% -> {s.score:.2f}% (tolerance {tolerance:.2f}%)"
            )
    return regressions


def save_baseline(summaries: Sequence[TargetSummary], baseline_path: str) -> None:
    """Persist per-file mutation scores as a ratcheting baseline JSON."""
    bp = Path(baseline_path)
    bp.parent.mkdir(parents=True, exist_ok=True)
    existing: Dict[str, object] = {}
    if bp.is_file():
        try:
            existing = json.loads(bp.read_text(encoding="utf-8"))
        except Exception:
            existing = {}

    files_map = dict(existing.get("files", {})) if isinstance(existing.get("files"), dict) else {}
    for s in summaries:
        files_map[s.file_path] = {
            "score": s.score,
            "killed": s.killed,
            "timeout": s.timeout,
            "survived": s.survived,
            "total": s.total,
            "file_hash": s.file_hash,
        }

    payload = {
        "version": "1.0",
        "files": dict(sorted(files_map.items())),
    }
    bp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
