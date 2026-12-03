# Local and Continuous Mutation Testing Workflows (No Mandatory CI/CD)

Mutation testing does NOT require heavy CI/CD. High-leverage adoption works as a local developer/agent workflow using git hooks, local scripts, and a baseline ratchet.

## Option 1. On-Demand Local Diff Run (Zero Infrastructure)

Mutate only currently modified lines:

```bash
# 1. Check uncommitted changes (working tree + staged)
ngpowers mutate --diff

# 2. Check staged files before commit
ngpowers mutate --staged --min-score 75

# 3. Check all branch changes against main
ngpowers mutate --since origin/main --min-score 75
```

Typical commits modify 5–40 logic lines (10–50 mutants). With automatic test-file mapping (`scripts/foo.py` -> `tests/test_foo.py`), runs complete in **2–15 seconds**.

## Option 2. Opt-In Local Git Hook (`pre-push`, NOT `pre-commit`)

> [!TIP]
> `pre-commit` MUST finish in 1–3s or developers bypass it with `--no-verify`. Use `pre-push` for 5–20s diff-mutation gates.

### Example `.githooks/pre-push`
```sh
#!/bin/sh
# Optional local diff-mutation gate before push (disable via SKIP_MUTATION=1)
if [ "$SKIP_MUTATION" = "1" ]; then
    exit 0
fi

if command -v ngpowers >/dev/null 2>&1; then
    ngpowers mutate --since origin/main --min-score 70 --max-mutants 40
    exit $?
fi
```

### Advisory Mode
Omit `--min-score` (or pass `--advisory`) to print surviving mutants without blocking push.

## Option 3. Local Baseline Ratchet (No CI Required)

Prevent score regressions on critical modules over time:

1. Define critical modules in `.ngpowers/mutation.yml`:
   ```yaml
   version: "1.0"
   test_command: "python -m unittest"
   timeout_factor: 3.0
   min_timeout_seconds: 5.0
   default_min_score: 70.0
   baseline_file: ".ngpowers/mutation-baseline.json"
   targets:
     - path: "scripts/policy_engine.py"
       tests: ["tests/test_flow_policy_acp.py"]
       min_score: 75.0
     - path: "scripts/validate_test_honesty.py"
       tests: ["tests/test_audit_regressions.py"]
       min_score: 75.0
   exclude_patterns:
     - "*/__pycache__/*"
     - "tests/*"
     - "scripts/ngpowers_cli.py"
   ```
2. Commit the baseline to Git:
   ```bash
   ngpowers mutate --config .ngpowers/mutation.yml --save-baseline
   ```
3. Check before releases or weekly:
   ```bash
   ngpowers mutate --config .ngpowers/mutation.yml --check-baseline --tolerance 1.0
   ```
   Exits with code `1` and lists newly surviving mutants if any module drops below `baseline - tolerance`.

## Option 4. Agent Rules (`AGENTS.md` / `.cursor/rules`)

Have the AI agent run diff mutations before closing a task while code context is fresh:

```markdown
## Mutation Testing Hygiene (Local)
- Before finishing any task that modifies core logic (`scripts/`, `internal/domain/`, `src/core/`), run:
  `ngpowers mutate --diff --min-score 75`
- For every `SURVIVED` mutant in changed lines: either add/strengthen an assertion, remove dead code, or document an equivalent mutant with `# mutate: disable  # equivalent: <reason>`.
- Never weaken assertions or add meaningless mocks just to inflate mutation score.
```

## Option 5. Optional CI/CD Integration

Split CI into two jobs when ready:
1. **PR Job (fast, blocking after calibration):**
   - `ngpowers mutate --since origin/${BASE_BRANCH} --min-score 75 --report-md mutation-pr.md`
   - Post the surviving mutants table as a PR comment.
2. **Nightly / Weekly Job (full critical core):**
   - `ngpowers mutate --config .ngpowers/mutation.yml --check-baseline --report-json mutation-nightly.json`
   - Track quality trend and accumulated test debt.

### CI Antipatterns
- MUST NOT run full-repo mutation testing in PR pipelines.
- MUST NOT block merges in week 1; run `--advisory` for 2 weeks first to filter noise and logging.
- MUST NOT bind baselines to line numbers; bind to **file/module and AST signature**.
