"""Single-file Python mutation execution engine with safe source restoration."""

from __future__ import annotations

import atexit
import hashlib
import signal
import time
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Set

from ngpowers.quality.mutation.ast_mutator import apply_mutant_to_source, discover_mutants
from ngpowers.quality.mutation.cache_and_reports import _compute_tests_fingerprint, _mutant_cache_key
from ngpowers.quality.mutation.git_and_tests import _build_test_cmd, _clear_pycache_for, _run_test_suite
from ngpowers.quality.mutation.models import TargetSummary, TimeBudgetExceeded, compute_score

DEFAULT_BASELINE_TIMEOUT = 120.0


def execute_mutations_for_file(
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
    run_test_fn: Callable[[List[str], str, float], Any] = _run_test_suite,
    clock_module: Any = time,
) -> TargetSummary:
    """Execute mutation testing on a single Python file with guaranteed source restoration."""
    abs_path = Path(project_root) / target_rel
    original_bytes = abs_path.read_bytes()
    original_source = original_bytes.decode("utf-8")
    file_hash = hashlib.sha256(original_bytes).hexdigest()[:16]

    mutants = discover_mutants(
        original_source,
        target_rel,
        allowed_lines=allowed_lines,
        exclude_functions=exclude_functions,
    )
    if max_mutants is not None and max_mutants > 0 and len(mutants) > max_mutants:
        mutants = mutants[:max_mutants]

    if not mutants:
        return TargetSummary(
            file_path=target_rel,
            total=0,
            killed=0,
            survived=0,
            timeout=0,
            errors=0,
            score=100.0,
            duration_sec=0.0,
            survived_mutants=[],
            file_hash=file_hash,
        )

    tests_fp = tests_fingerprint or _compute_tests_fingerprint(project_root, test_files, test_runner=test_runner)
    cache_keys = [_mutant_cache_key(file_hash, tests_fp, m) for m in mutants]
    valid_cached_statuses = ("KILLED", "SURVIVED", "TIMEOUT")
    has_uncached = (
        cache is None
        or any(
            not isinstance(cache.get(ck), dict) or cache[ck].get("status") not in valid_cached_statuses
            for ck in cache_keys
        )
    )

    cmd = _build_test_cmd(test_runner, test_files)
    mutant_timeout = min_timeout
    base_dur = 0.0
    if has_uncached:
        _clear_pycache_for(abs_path)

        # Sanity check: baseline tests must pass before mutating
        eff_base_timeout = max(min_timeout * 4, baseline_timeout)
        if deadline is not None:
            remaining = deadline - clock_module.monotonic()
            if remaining <= 0:
                raise TimeBudgetExceeded(f"budget exhausted before {target_rel}")
            eff_base_timeout = min(eff_base_timeout, remaining)

        base_status, base_dur, base_details = run_test_fn(cmd, project_root, timeout_sec=eff_base_timeout)
        if base_status == "TIMEOUT" and deadline is not None and clock_module.monotonic() >= deadline:
            raise TimeBudgetExceeded(f"budget exhausted during baseline for {target_rel}")
        if base_status != "PASS":
            raise RuntimeError(
                f"Baseline tests failed for {target_rel} before mutation ({base_status}): {base_details}"
            )

        mutant_timeout = max(min_timeout, base_dur * timeout_factor)

    restored = not has_uncached

    def _restore_original() -> None:
        nonlocal restored
        if not restored:
            abs_path.write_bytes(original_bytes)
            _clear_pycache_for(abs_path)
            restored = True

    if has_uncached:
        atexit.register(_restore_original)
        prev_sigint = signal.getsignal(signal.SIGINT)

        def _handle_sigint(signum, frame):
            _restore_original()
            raise KeyboardInterrupt

        signal.signal(signal.SIGINT, _handle_sigint)
    else:
        prev_sigint = None

    killed = 0
    survived = 0
    timeout = 0
    errors = 0
    executed = 0
    budget_stopped = False
    survived_details: List[Dict[str, object]] = []
    t_start = clock_module.monotonic()

    try:
        for idx, (mutant, ckey) in enumerate(zip(mutants, cache_keys), 1):
            cached_entry = cache.get(ckey) if cache is not None else None
            if isinstance(cached_entry, dict) and cached_entry.get("status") in valid_cached_statuses:
                tag = str(cached_entry["status"])
                executed += 1
                if tag == "KILLED":
                    killed += 1
                elif tag == "TIMEOUT":
                    timeout += 1
                elif tag == "SURVIVED":
                    survived += 1
                    survived_details.append({
                        "id": mutant.mutant_id,
                        "line": mutant.lineno,
                        "kind": mutant.kind,
                        "original": mutant.original_code,
                        "mutated": mutant.mutated_code,
                    })
                if verbose:
                    print(
                        f"  [{idx}/{len(mutants)}] {tag:8s} {target_rel}:{mutant.lineno} "
                        f"[{mutant.kind}] {mutant.original_code} -> {mutant.mutated_code} (cache_hit)"
                    )
                continue

            if deadline is not None:
                rem = deadline - clock_module.monotonic()
                if rem <= 0 or rem < min(mutant_timeout, max(base_dur, 1.0)):
                    budget_stopped = True
                    break

            mutated_src = apply_mutant_to_source(original_source, mutant)
            abs_path.write_text(mutated_src, encoding="utf-8")
            _clear_pycache_for(abs_path)

            outcome, dur, _ = run_test_fn(cmd, project_root, timeout_sec=mutant_timeout)
            executed += 1
            if outcome == "FAIL":
                killed += 1
                tag = "KILLED"
            elif outcome == "TIMEOUT":
                timeout += 1
                tag = "TIMEOUT"
            elif outcome == "PASS":
                survived += 1
                tag = "SURVIVED"
                survived_details.append({
                    "id": mutant.mutant_id,
                    "line": mutant.lineno,
                    "kind": mutant.kind,
                    "original": mutant.original_code,
                    "mutated": mutant.mutated_code,
                })
            else:
                errors += 1
                tag = "ERROR"

            if cache is not None and tag in valid_cached_statuses:
                cache[ckey] = {"status": tag, "duration_sec": round(dur, 3)}

            if verbose:
                print(
                    f"  [{idx}/{len(mutants)}] {tag:8s} {target_rel}:{mutant.lineno} "
                    f"[{mutant.kind}] {mutant.original_code} -> {mutant.mutated_code} ({dur:.2f}s)"
                )
    finally:
        if has_uncached:
            _restore_original()
            if prev_sigint is not None:
                signal.signal(signal.SIGINT, prev_sigint)
            atexit.unregister(_restore_original)

    if budget_stopped and executed == 0:
        raise TimeBudgetExceeded(f"budget exhausted before mutating {target_rel}")

    total_dur = round(clock_module.monotonic() - t_start, 2)
    return TargetSummary(
        file_path=target_rel,
        total=executed,
        killed=killed,
        survived=survived,
        timeout=timeout,
        errors=errors,
        score=compute_score(killed, timeout, survived),
        duration_sec=total_dur,
        survived_mutants=survived_details,
        file_hash=file_hash,
    )
