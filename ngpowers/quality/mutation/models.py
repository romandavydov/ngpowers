"""Core domain models and scoring helper for mutation testing."""

from __future__ import annotations

import dataclasses
from typing import Dict, List


class TimeBudgetExceeded(Exception):
    """Raised when the overall wall-clock budget is exhausted before mutating a target."""


@dataclasses.dataclass(frozen=True)
class Mutant:
    """Single deterministic AST mutation site."""

    mutant_id: str
    file_path: str
    lineno: int
    end_lineno: int
    col_offset: int
    end_col_offset: int
    kind: str
    original_code: str
    mutated_code: str


@dataclasses.dataclass
class MutantResult:
    """Execution outcome for a single mutant."""

    mutant: Mutant
    status: str  # KILLED | SURVIVED | TIMEOUT | ERROR
    duration_sec: float
    details: str = ""


@dataclasses.dataclass
class TargetSummary:
    """Aggregated mutation metrics for a single target file."""

    file_path: str
    total: int
    killed: int
    survived: int
    timeout: int
    errors: int
    score: float
    duration_sec: float
    survived_mutants: List[Dict[str, object]]
    file_hash: str


def compute_score(killed: int, timeout: int, survived: int) -> float:
    """Return mutation score percentage (timeouts count as killed)."""
    effective_total = killed + timeout + survived
    if effective_total == 0:
        return 100.0
    return round(((killed + timeout) / effective_total) * 100.0, 2)
