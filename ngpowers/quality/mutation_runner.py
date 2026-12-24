#!/usr/bin/env python3
"""
mutation_runner.py - Thin CLI & compatibility facade over `ngpowers.quality.mutation`.

Supports:
  - Diff-first mode (--diff, --staged, --since <git-ref>) for fast local and PR runs.
  - Targeted file/directory mode (--target <path>).
  - Config-driven critical core runs (--config .ngpowers/mutation.yml).
  - Baseline ratcheting (--save-baseline / --check-baseline --tolerance <float>).
  - Polyglot engine routing (--engine auto|python|rust|go|ts|csharp) and --dry-run.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import time
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from ngpowers.quality.mutation import (
    AUGASSIGN_MUTATIONS, BINOP_MUTATIONS, BOOLOP_MUTATIONS, COMPARE_MUTATIONS,
    DEFAULT_BASELINE_TIMEOUT, DEFAULT_EXCLUDE_FUNCTIONS, DEFAULT_MAX_IMPORTED_TESTS,
    DISABLE_MARKERS, NOISY_CALL_NAMES, Mutant, MutantResult, TargetSummary,
    TimeBudgetExceeded, _compute_tests_fingerprint, _detect_polyglot_engine,
    _line_has_disable_marker, _load_mutation_cache, _mutant_cache_key,
    _range_has_disable_marker, _run_test_suite, _save_mutation_cache,
    apply_mutant_to_source, build_cargo_mutants_command, build_go_gremlins_command,
    build_stryker_js_command, build_stryker_net_command, check_baseline_regressions,
    compute_score, discover_mutants, discover_tests_for_target,
    execute_mutations_for_file, format_markdown_report, get_git_changed_lines,
    get_git_diff_text, get_untracked_python_files, is_excluded, load_mutation_config,
    parse_cargo_mutants_outcomes, parse_git_diff_lines, parse_gremlins_output,
    parse_stryker_mutation_report, project_has_python_markers, run_csharp_mutations,
    run_go_mutations, run_rust_mutations, run_ts_mutations, save_baseline,
)

try:
    import yaml  # type: ignore
except ImportError:
    yaml = None


def run_mutations_for_file(
    project_root: str,
    target_rel: str,
    test_files: Sequence[str],
    allowed_lines: Optional[Set[int]] = None,
    test_runner: str = "unittest",
    timeout_factor: float = 3.0,
    min_timeout: float = 5.0,
    max_mutants: Optional[int] = None,
    verbose: bool = False,
    baseline_timeout: float = DEFAULT_BASELINE_TIMEOUT,
    deadline: Optional[float] = None,
    exclude_functions: Optional[Iterable[str]] = None,
    cache: Optional[Dict[str, Dict[str, object]]] = None,
    tests_fingerprint: str = "",
) -> TargetSummary:
    """Facade forwarding to execute_mutations_for_file while honoring patched `_run_test_suite` / `time`."""
    return execute_mutations_for_file(
        project_root=project_root,
        target_rel=target_rel,
        test_files=test_files,
        allowed_lines=allowed_lines,
        test_runner=test_runner,
        timeout_factor=timeout_factor,
        min_timeout=min_timeout,
        max_mutants=max_mutants,
        verbose=verbose,
        baseline_timeout=baseline_timeout,
        deadline=deadline,
        exclude_functions=exclude_functions,
        cache=cache,
        tests_fingerprint=tests_fingerprint,
        run_test_fn=_run_test_suite,
        clock_module=time,
    )


def _format_target_label(
    rel: str,
    test_files: Sequence[str],
    allowed_lines: Optional[Set[int]],
    t_min: Optional[float] = None,
) -> str:
    scope_label = f"{len(allowed_lines)} diff line(s)" if allowed_lines is not None else "full file"
    if not test_files:
        tests_label = "discover(tests/)"
    elif len(test_files) > 4:
        tests_label = f"{', '.join(test_files[:3])} (+{len(test_files) - 3} more)"
    else:
        tests_label = ", ".join(test_files)
    label = f"{rel} ({scope_label}) | Tests: {tests_label}"
    if t_min is not None:
        label += f" | Min-Score: {t_min:.1f}%"
    return label


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ngpowers mutate",
        description="NGPowers diff/baseline mutation testing runner (built-in Python AST + native Rust/Go/TS/C# engines).",
    )
    parser.add_argument("--project-root", default=os.getcwd(), help="Target project root directory.")
    parser.add_argument("--config", help="Path to mutation YAML/JSON config (e.g. .ngpowers/mutation.yml).")
    parser.add_argument("--target", action="append", default=[], help="File or directory to mutate (repeatable).")
    parser.add_argument("--tests", nargs="*", default=None, help="Explicit test file(s) to run.")
    parser.add_argument("--diff", action="store_true", help="Mutate only lines changed vs HEAD (staged + unstaged).")
    parser.add_argument("--staged", action="store_true", help="Mutate only staged lines (git diff --cached).")
    parser.add_argument("--since", help="Mutate only lines changed since given git ref (e.g. origin/main).")
    parser.add_argument(
        "--engine",
        choices=("auto", "python", "rust", "go", "ts", "csharp"),
        default="auto",
        help="Mutation engine to use (auto detects rust/go/ts/csharp when targets match and no Python targets match).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Print resolved engine, targets, and command without executing mutations.")
    parser.add_argument(
        "--runner",
        choices=("auto", "unittest", "pytest"),
        default="auto",
        help="Test runner to invoke (auto detects pytest from project config/markers, else unittest).",
    )
    parser.add_argument("--min-score", type=float, default=None, help="Minimum required overall mutation score (%%).")
    parser.add_argument("--max-mutants", type=int, default=None, help="Cap mutants per target file (for fast local runs).")
    parser.add_argument("--timeout-factor", type=float, default=3.0, help="Mutant timeout multiplier over baseline.")
    parser.add_argument("--min-timeout", type=float, default=5.0, help="Minimum timeout per mutant in seconds.")
    parser.add_argument("--baseline-timeout", type=float, default=None, help="Baseline test suite timeout in seconds.")
    parser.add_argument("--max-duration", type=float, default=None, help="Overall wall-clock budget in seconds.")
    parser.add_argument("--save-baseline", action="store_true", help="Save/update baseline JSON from this run.")
    parser.add_argument("--check-baseline", action="store_true", help="Fail if any target regresses below baseline.")
    parser.add_argument("--baseline-file", default=None, help="Path to baseline JSON (default: .ngpowers/mutation-baseline.json).")
    parser.add_argument("--tolerance", type=float, default=0.5, help="Allowed score tolerance (%%) for baseline ratchet.")
    parser.add_argument("--advisory", action="store_true", help="Report findings without failing exit code on low score.")
    parser.add_argument("--report-json", help="Write full JSON report to this path.")
    parser.add_argument("--report-md", help="Write Markdown report to this path.")
    parser.add_argument("--exclude-func", action="append", default=[], help="Function name to skip when mutating (repeatable).")
    parser.add_argument("--go-schemata", action="store_true", help="Enable gremlins --schemata mode (Go, requires gremlins v0.10+).")
    parser.add_argument("--no-cache", action="store_true", help="Disable local mutant result cache.")
    parser.add_argument("--verbose", action="store_true", help="Print outcome for every single mutant.")
    return parser


def _resolve_python_runner(project_root: str, cfg: Dict[str, object], cli_runner: str) -> str:
    test_runner = str(cfg.get("test_runner", cli_runner)).strip().lower()
    if test_runner == "auto":
        try:
            from ngpowers.quality.triage_python import resolve_test_runner as _resolve_py_runner

            return _resolve_py_runner(project_root, requested="auto")
        except Exception:
            return "unittest"
    return test_runner


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)
    project_root = os.path.abspath(args.project_root)

    diff_mode = "staged" if args.staged else ("since" if args.since else ("diff" if args.diff else None))

    cfg: Dict[str, object] = {}
    if args.config:
        cfg_path = args.config if os.path.isabs(args.config) else os.path.join(project_root, args.config)
        cfg = load_mutation_config(cfg_path)
    elif (diff_mode is not None or bool(args.target)) and yaml is not None:
        default_cfg = os.path.join(project_root, ".ngpowers", "mutation.yml")
        if os.path.isfile(default_cfg):
            cfg = load_mutation_config(default_cfg)

    exclude_patterns = list(cfg.get("exclude_patterns", ["*/__pycache__/*", "tests/*"]))
    exclude_functions = list(cfg.get("exclude_functions") or []) + list(args.exclude_func or [])
    cache_path = os.path.join(project_root, ".ngpowers", "cache", "mutation-cache.json")
    mutant_cache = None if args.no_cache else _load_mutation_cache(cache_path)
    cache_snapshot_len = len(mutant_cache) if mutant_cache is not None else 0
    baseline_rel = args.baseline_file or str(cfg.get("baseline_file", ".ngpowers/mutation-baseline.json"))
    baseline_path = baseline_rel if os.path.isabs(baseline_rel) else os.path.join(project_root, baseline_rel)
    timeout_factor = float(cfg.get("timeout_factor", args.timeout_factor))
    min_timeout = float(cfg.get("min_timeout_seconds", args.min_timeout))
    test_runner = _resolve_python_runner(project_root, cfg, args.runner)
    go_schemata = bool(args.go_schemata or cfg.get("go_schemata") or os.environ.get("NGPOWERS_GO_SCHEMATA") == "1")
    baseline_timeout = (
        args.baseline_timeout
        if args.baseline_timeout is not None
        else float(cfg.get("baseline_timeout_seconds", DEFAULT_BASELINE_TIMEOUT))
    )
    max_duration = (
        args.max_duration
        if args.max_duration is not None
        else (float(cfg["max_duration_seconds"]) if cfg.get("max_duration_seconds") is not None else None)
    )
    deadline = (time.monotonic() + max_duration) if (max_duration is not None and max_duration > 0) else None

    cfg_tests_map: Dict[str, List[str]] = {}
    cfg_min_score_map: Dict[str, float] = {}
    for item in cfg.get("targets", []) or []:
        if not isinstance(item, dict) or not item.get("path"):
            continue
        norm_path = str(item["path"]).replace("\\", "/")
        if item.get("tests"):
            cfg_tests_map[norm_path] = list(item["tests"])
        if item.get("min_score") is not None:
            cfg_min_score_map[norm_path] = float(item["min_score"])

    plan: List[Tuple[str, List[str], Optional[Set[int]], Optional[float]]] = []
    diff_text: str = ""
    changed_map: Dict[str, Set[int]] = {}

    if diff_mode:
        diff_text = get_git_diff_text(project_root, diff_mode, since_ref=args.since)
        changed_map = parse_git_diff_lines(diff_text) if diff_text else {}
        if diff_mode == "diff" and args.engine in ("auto", "python"):
            has_py = any(p.endswith(".py") for p in changed_map)
            should_scan_untracked = (
                args.engine == "python"
                or has_py
                or not changed_map
                or project_has_python_markers(project_root)
            )
            if should_scan_untracked:
                for rel, line_nums in get_untracked_python_files(project_root).items():
                    changed_map.setdefault(rel, line_nums)
        preferred_tests = {p for p in changed_map if p.startswith("tests/") and p.endswith(".py")}
        for rel_path, lines_set in sorted(changed_map.items()):
            if not rel_path.endswith(".py") or is_excluded(rel_path, exclude_patterns):
                continue
            if not os.path.isfile(os.path.join(project_root, rel_path)):
                continue
            mapped_tests = (
                list(args.tests)
                if args.tests
                else cfg_tests_map.get(rel_path)
                or discover_tests_for_target(
                    project_root,
                    rel_path,
                    test_runner=test_runner,
                    preferred_tests=preferred_tests,
                )
            )
            target_min = args.min_score if args.min_score is not None else cfg_min_score_map.get(rel_path)
            plan.append((rel_path, mapped_tests, lines_set, target_min))
    elif args.target:
        for raw_target in args.target:
            tpath = Path(project_root) / raw_target
            files = [tpath] if (tpath.is_file() and tpath.suffix == ".py") else sorted(tpath.rglob("*.py")) if tpath.is_dir() else []
            for f in files:
                rel = f.relative_to(project_root).as_posix()
                if is_excluded(rel, exclude_patterns):
                    continue
                mapped_tests = (
                    list(args.tests)
                    if args.tests
                    else cfg_tests_map.get(rel)
                    or discover_tests_for_target(project_root, rel, test_runner=test_runner)
                )
                target_min = args.min_score if args.min_score is not None else cfg_min_score_map.get(rel)
                plan.append((rel, mapped_tests, None, target_min))
    elif cfg.get("targets"):
        for item in cfg["targets"]:
            if not isinstance(item, dict) or not item.get("path"):
                continue
            rel = str(item["path"]).replace("\\", "/")
            if not rel.endswith(".py") or not os.path.isfile(os.path.join(project_root, rel)):
                continue
            mapped_tests = list(item.get("tests") or []) or discover_tests_for_target(
                project_root, rel, test_runner=test_runner
            )
            t_min = float(item["min_score"]) if item.get("min_score") is not None else args.min_score
            plan.append((rel, mapped_tests, None, t_min))
    elif args.engine not in ("rust", "go", "ts", "csharp"):
        parser.print_help()
        return 2

    engine = args.engine
    if engine == "auto" and isinstance(cfg.get("engine"), str):
        cfg_engine = str(cfg["engine"]).lower()
        if cfg_engine in ("python", "rust", "go", "ts", "csharp"):
            engine = cfg_engine

    if engine == "auto" and not plan:
        cfg_paths = [
            str(item["path"])
            for item in (cfg.get("targets") or [])
            if isinstance(item, dict) and item.get("path")
        ]
        probe_targets = list(args.target) or cfg_paths
        detected = _detect_polyglot_engine(project_root, probe_targets, list(changed_map.keys()))
        if detected != "python":
            engine = detected

    summaries: List[TargetSummary] = []
    executed_entries: List[Tuple[str, Optional[float], TargetSummary]] = []
    failures: List[str] = []
    budget_exhausted = False

    raw_poly_targets = list(args.target)
    if not raw_poly_targets and cfg.get("targets") and not diff_mode:
        raw_poly_targets = [
            str(item["path"])
            for item in cfg["targets"]
            if isinstance(item, dict) and item.get("path")
        ]

    if engine in ("rust", "go", "ts", "csharp"):
        if args.dry_run:
            if engine == "rust":
                preview_cmd = build_cargo_mutants_command(
                    project_root,
                    output_dir="<temp_out>",
                    patch_file="<changes.patch>" if diff_mode else None,
                    raw_targets=raw_poly_targets,
                )
            elif engine == "go":
                preview_cmd = build_go_gremlins_command(
                    project_root,
                    output_path="<gremlins.json>",
                    diff_ref=(args.since or "HEAD") if diff_mode else None,
                    raw_targets=raw_poly_targets,
                    use_schemata=go_schemata,
                )
            elif engine == "ts":
                ts_files = [p for p in changed_map if p.endswith((".ts", ".tsx", ".js", ".jsx"))] if diff_mode else raw_poly_targets
                preview_cmd = build_stryker_js_command(
                    project_root,
                    report_path="<mutation-report.json>",
                    mutate_files=ts_files,
                    since_ref=(args.since or "main") if diff_mode else None,
                )
            else:
                cs_files = [p for p in changed_map if p.endswith(".cs")] if diff_mode else raw_poly_targets
                preview_cmd = build_stryker_net_command(
                    project_root,
                    output_dir="<stryker_out>",
                    mutate_files=cs_files,
                    since_ref=(args.since or "main") if diff_mode else None,
                )
            print(f"[NGPowers Mutate] Dry-run Engine: {engine} | Command: {' '.join(preview_cmd)}", flush=True)
            return 0

        if engine == "rust":
            if diff_mode and not diff_text.strip():
                print("[NGPowers Mutate] No eligible Rust targets/lines found to mutate.")
                return 0
            summaries, failures = run_rust_mutations(
                project_root=project_root,
                diff_text=diff_text if diff_mode else None,
                raw_targets=raw_poly_targets,
                max_duration=max_duration,
                verbose=args.verbose,
            )
        elif engine == "go":
            if diff_mode and not any(p.endswith(".go") for p in changed_map):
                print("[NGPowers Mutate] No eligible Go targets/lines found to mutate.")
                return 0
            summaries, failures = run_go_mutations(
                project_root=project_root,
                diff_ref=(args.since or "HEAD") if diff_mode else None,
                raw_targets=raw_poly_targets,
                max_duration=max_duration,
                verbose=args.verbose,
                use_schemata=go_schemata,
            )
        elif engine == "ts":
            ts_files = [p for p in changed_map if p.endswith((".ts", ".tsx", ".js", ".jsx"))] if diff_mode else raw_poly_targets
            if diff_mode and not ts_files:
                print("[NGPowers Mutate] No eligible TypeScript/JS targets/lines found to mutate.")
                return 0
            summaries, failures = run_ts_mutations(
                project_root=project_root,
                since_ref=(args.since or "main") if diff_mode else None,
                mutate_files=ts_files,
                max_duration=max_duration,
                verbose=args.verbose,
            )
        elif engine == "csharp":
            cs_files = [p for p in changed_map if p.endswith(".cs")] if diff_mode else raw_poly_targets
            if diff_mode and not cs_files:
                print("[NGPowers Mutate] No eligible C# targets/lines found to mutate.")
                return 0
            summaries, failures = run_csharp_mutations(
                project_root=project_root,
                since_ref=(args.since or "main") if diff_mode else None,
                mutate_files=cs_files,
                max_duration=max_duration,
                verbose=args.verbose,
            )
    else:
        if args.dry_run:
            print(f"[NGPowers Mutate] Dry-run Engine: python | Targets: {len(plan)} | Runner: {test_runner}", flush=True)
            for rel, test_files, allowed_lines, t_min in plan:
                print(f"  -> {_format_target_label(rel, test_files, allowed_lines, t_min)}", flush=True)
            return 0
        if not plan:
            print("[NGPowers Mutate] No eligible Python targets/lines found to mutate.")
            return 0

        for rel, test_files, allowed_lines, t_min in plan:
            if deadline is not None and time.monotonic() >= deadline:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break

            print(f"[NGPowers Mutate] Target: {_format_target_label(rel, test_files, allowed_lines)}", flush=True)
            try:
                summary = run_mutations_for_file(
                    project_root=project_root,
                    target_rel=rel,
                    test_files=test_files,
                    allowed_lines=allowed_lines,
                    test_runner=test_runner,
                    timeout_factor=timeout_factor,
                    min_timeout=min_timeout,
                    max_mutants=args.max_mutants,
                    verbose=args.verbose,
                    baseline_timeout=baseline_timeout,
                    deadline=deadline,
                    exclude_functions=exclude_functions,
                    cache=mutant_cache,
                )
            except TimeBudgetExceeded:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break
            except RuntimeError as exc:
                print(f"  -> SKIPPED: {exc}", file=sys.stderr, flush=True)
                failures.append(f"{rel}: {exc}")
                continue

            summaries.append(summary)
            executed_entries.append((rel, t_min, summary))
            print(
                f"  -> Score: {summary.score:.2f}% "
                f"(killed={summary.killed}, timeout={summary.timeout}, survived={summary.survived}, "
                f"total={summary.total}, {summary.duration_sec:.1f}s)",
                flush=True,
            )
            if deadline is not None and time.monotonic() >= deadline:
                budget_exhausted = True
                print(
                    f"[NGPowers Mutate] Time budget ({max_duration:.0f}s) reached; "
                    f"evaluated {len(summaries)}/{len(plan)} target(s).",
                    flush=True,
                )
                break

        if mutant_cache is not None and len(mutant_cache) > cache_snapshot_len:
            _save_mutation_cache(cache_path, mutant_cache)

    tot_killed = sum(s.killed for s in summaries)
    tot_timeout = sum(s.timeout for s in summaries)
    tot_survived = sum(s.survived for s in summaries)
    tot_evaluated = tot_killed + tot_timeout + tot_survived
    no_mutants_due_to_budget = budget_exhausted and tot_evaluated == 0
    overall_score: Optional[float] = (
        None if no_mutants_due_to_budget else compute_score(tot_killed, tot_timeout, tot_survived)
    )

    if overall_score is None:
        print("\n[NGPowers Mutate] Overall Score: N/A (time budget exhausted; 0 mutants evaluated)")
    else:
        print(
            f"\n[NGPowers Mutate] Overall Score: {overall_score:.2f}% "
            f"(killed={tot_killed}, timeout={tot_timeout}, survived={tot_survived})"
        )

    for s in summaries:
        for m in s.survived_mutants:
            print(f"  SURVIVED {s.file_path}:{m['line']} [{m['kind']}] {m['original']} -> {m['mutated']}")

    if args.report_json:
        out_json = Path(args.report_json)
        out_json.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "overall_score": overall_score,
            "time_budget_exhausted": budget_exhausted,
            "killed": tot_killed,
            "timeout": tot_timeout,
            "survived": tot_survived,
            "targets": [dataclasses.asdict(s) for s in summaries],
        }
        out_json.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    if args.report_md:
        out_md = Path(args.report_md)
        out_md.parent.mkdir(parents=True, exist_ok=True)
        out_md.write_text(format_markdown_report(summaries, overall_score), encoding="utf-8")

    if args.save_baseline:
        save_baseline(summaries, baseline_path)
        print(f"[NGPowers Mutate] Baseline saved to: {baseline_path}")

    if args.check_baseline:
        failures.extend(check_baseline_regressions(summaries, baseline_path, tolerance=args.tolerance))

    if args.min_score is not None:
        if overall_score is None:
            failures.append(
                f"Time budget exhausted before any mutant was evaluated (min_score={args.min_score:.2f}%)"
            )
        elif overall_score < args.min_score:
            failures.append(f"Overall score {overall_score:.2f}% < min_score {args.min_score:.2f}%")

    for rel, t_min, s in executed_entries:
        if t_min is not None and s.total > 0 and s.score < t_min:
            failures.append(f"{rel}: score {s.score:.2f}% < target min_score {t_min:.2f}%")

    if failures:
        print("\n[NGPowers Mutate] Quality Gate Findings:", file=sys.stderr)
        for msg in failures:
            print(f"  - {msg}", file=sys.stderr)
        return 0 if args.advisory else 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
