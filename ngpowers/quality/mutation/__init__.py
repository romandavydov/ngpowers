"""Modular mutation testing package (Python AST + Rust/Go/TS/C# wrappers)."""

from __future__ import annotations

from ngpowers.quality.mutation.ast_mutator import (
    AUGASSIGN_MUTATIONS,
    BINOP_MUTATIONS,
    BOOLOP_MUTATIONS,
    COMPARE_MUTATIONS,
    DEFAULT_EXCLUDE_FUNCTIONS,
    DISABLE_MARKERS,
    NOISY_CALL_NAMES,
    _line_has_disable_marker,
    _range_has_disable_marker,
    apply_mutant_to_source,
    discover_mutants,
)
from ngpowers.quality.mutation.cache_and_reports import (
    _compute_tests_fingerprint,
    _load_mutation_cache,
    _mutant_cache_key,
    _save_mutation_cache,
    check_baseline_regressions,
    format_markdown_report,
    is_excluded,
    load_mutation_config,
    save_baseline,
)
from ngpowers.quality.mutation.git_and_tests import (
    DEFAULT_MAX_IMPORTED_TESTS,
    _run_test_suite,
    discover_tests_for_target,
    get_git_changed_lines,
    get_git_diff_text,
    get_untracked_python_files,
    parse_git_diff_lines,
    project_has_python_markers,
)
from ngpowers.quality.mutation.models import Mutant, MutantResult, TargetSummary, TimeBudgetExceeded, compute_score
from ngpowers.quality.mutation.polyglot_engines import (
    _detect_polyglot_engine,
    build_go_gremlins_command,
    build_stryker_js_command,
    build_stryker_net_command,
    parse_gremlins_output,
    parse_stryker_mutation_report,
    run_csharp_mutations,
    run_go_mutations,
    run_ts_mutations,
)
from ngpowers.quality.mutation.polyglot_rust import (
    build_cargo_mutants_command,
    parse_cargo_mutants_outcomes,
    run_rust_mutations,
)
from ngpowers.quality.mutation.python_runner import DEFAULT_BASELINE_TIMEOUT, execute_mutations_for_file

__all__ = [
    "AUGASSIGN_MUTATIONS",
    "BINOP_MUTATIONS",
    "BOOLOP_MUTATIONS",
    "COMPARE_MUTATIONS",
    "DEFAULT_BASELINE_TIMEOUT",
    "DEFAULT_EXCLUDE_FUNCTIONS",
    "DEFAULT_MAX_IMPORTED_TESTS",
    "DISABLE_MARKERS",
    "Mutant",
    "MutantResult",
    "NOISY_CALL_NAMES",
    "TargetSummary",
    "TimeBudgetExceeded",
    "apply_mutant_to_source",
    "build_cargo_mutants_command",
    "build_go_gremlins_command",
    "build_stryker_js_command",
    "build_stryker_net_command",
    "check_baseline_regressions",
    "compute_score",
    "discover_mutants",
    "discover_tests_for_target",
    "execute_mutations_for_file",
    "format_markdown_report",
    "get_git_changed_lines",
    "get_git_diff_text",
    "get_untracked_python_files",
    "is_excluded",
    "load_mutation_config",
    "parse_cargo_mutants_outcomes",
    "parse_git_diff_lines",
    "parse_gremlins_output",
    "parse_stryker_mutation_report",
    "project_has_python_markers",
    "run_csharp_mutations",
    "run_go_mutations",
    "run_rust_mutations",
    "run_ts_mutations",
    "save_baseline",
]
