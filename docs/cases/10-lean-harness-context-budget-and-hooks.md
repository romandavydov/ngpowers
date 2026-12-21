[English](10-lean-harness-context-budget-and-hooks.md) | [Русский](10-lean-harness-context-budget-and-hooks.ru.md)

# Case 10 (Lean Harness `v2.3.0`): CLI-First, MCP 2.0 (`off` | `resources` | `bridge`), Multi-IDE Hooks & Scope Guard

**Team context:** Teams running Antigravity, Cursor, Claude Code, VS Code, or GigaCode on large repositories across long sessions. They need zero Turn-0 MCP overhead via CLI-First (`mcp_mode: off`), branch/scope enforcement via deterministic hooks and post-hoc `git diff` audits, compacted logs, and harness/CLI ergonomics monitoring (`cli_telemetry`).

**Selected preset:** Any preset (`pdlc-*`, `pslc-*`, `e2e-*`) with default lean settings (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`).

---

## Step 1. Lean Harness Profile (`mcp_mode: off`, `agent_roster: lean`, `include_admin_skills: false`)

During `ngpowers install --dir . --preset pdlc-standard --env antigravity` (or multi-IDE: `--env antigravity claude cursor gigacode`), Turn-0 settings are written to `.ngpowers/config.yml` and synced by `ngpowers update`:

```yaml
# .ngpowers/config.yml
profile:
  mcp_mode: "off"               # off (CLI-First default, 0 tools) | resources (5 read-only URIs) | bridge (resources + 1 ngpowers_cli bridge)
  agent_roster: "lean"          # lean (<= 5 role subagents) | full (all 9)
  include_admin_skills: false   # hides 5 rare admin skills (bootstrap, diagnostics, update, etc.)
```

```bash
# Sync updated profile to skill links, subagent profiles, hooks, and MCP configs
ngpowers update --dir .

# Switch to read-only MCP Resources or dynamic CLI bridge on top of --preset:
ngpowers reconfigure --dir . --preset pdlc-standard --mcp-mode resources --agent-roster lean --no-include-admin-skills --org-mode small_team
```

**How CLI-First + MCP 2.0 execution works:** 100% of imperative orchestration runs through the unified CLI (`ngpowers begin-task`, `ngpowers checkpoint`, `ngpowers worktree spawn`, `ngpowers dispatch`, `ngpowers db`):

```bash
ngpowers begin-task --task TASK-301 --title "Payment retries" --service backend --json
ngpowers worktree spawn feat/TASK-301 --task-id TASK-301 --title "Payment retries"
ngpowers context-slice --task TASK-301 --phase 3 --json
ngpowers checkpoint --task TASK-301 --file src/api/retry.py --add-fact "Retries capped at 3" --json
```

*(If a client needs read-only state without spawning subprocesses, pass `--mcp-mode resources` — exposing `5` URIs: `ngpowers://status`, `ngpowers://tasks`, `ngpowers://task/{task_id}`, `ngpowers://worktrees`, `ngpowers://events/inbox`; shell-less clients can use `--mcp-mode bridge` with `1` `ngpowers_cli` bridge.)*

---

## Step 2. Multi-IDE Hooks (`ngpowers agy-hooks`) & Two-Layer Scope Guard

* `--env antigravity` creates `.agents/plugins/ngpowers-mcp/plugin.json` and `hooks.json` (`mcp_config.json` only when `--mcp-mode resources|bridge`), adding `subagent: true`, `mainAgent: false`, and least-privilege `tools:` inside `.agents/agents/ngpowers-*.md`.
* `--env claude` and `--env cursor` install portable hooks (`ngpowers agy-hooks --format claude|cursor --event ...`) into `.claude/settings.json` and `.cursor/hooks.json`; `--env gigacode` mounts `.gigacode/` CLI/skills/agents contracts without IDE hooks.
* `SessionStart` prints a `<= 12`-line digest of active tasks, worktrees, and context budget.
* Subagent profiles cap concurrent fan-out via `circuit_breaker.max_parallel_dev_subagents` (default `5`) and forbid polling loops.
* `PreToolUse` runs the **hardware Scope Guard** against `.ngpowers_handoff.json` (`in_scope_files` / `out_of_scope_files`), blocks source edits outside `.ngpowers/workspaces/` when `worktrees.mandatory: true` (allowing `.ngpowers/`, `.agents/`, `.cursor/`, `.claude/`, `.vscode/`, `docs/`, and `.md`/`.mdx`/`.txt`), wraps noisy commands under `run-compact`, and blocks destructive commands (`rm -rf .ngpowers`, optional `kubectl delete pvc|secret`).
* Regardless of IDE (including GigaCode or direct shell bypasses), `ngpowers dispatch complete` runs a **post-hoc `git diff` Scope Audit** recording `scope_violations` / `SCOPE_VIOLATION_REVIEW`.

Hook behavior is configured in `.ngpowers/config.yml`:

```yaml
hooks:
  enabled: true
  protect_kubernetes_resources: false # auto-enabled when pslc.runtime.mode or any pslc.environments.<env>.runtime_mode == "kubernetes"
  blocked_command_patterns:
    - pattern: "\\bterraform\\s+destroy\\b"
      reason: "Destructive terraform destroy must be run manually by operator"
  allow_non_worktree_prefixes: [".ngpowers/", ".agents/", ".cursor/", ".claude/", ".vscode/", "docs/"]
  allow_non_worktree_exts: [".md", ".mdx", ".txt"]
```

*(Setting `hooks.enabled: false` and running `ngpowers update` removes `hooks.json` and `run_hook.*`. `ngpowers agy-hooks` supports `SessionStart`, `PreToolUse`, `PostToolUse`, and `Stop`, failing open on parse errors.)*

```bash
# Quick local test of multi-IDE hooks and post-hoc scope guard
ngpowers agy-hooks --format antigravity --event SessionStart
echo '{"toolCall":{"name":"run_command","args":{"CommandLine":"rm -rf .ngpowers"}}}' | ngpowers agy-hooks --format claude --event PreToolUse
ngpowers dispatch prepare --task TASK-301 --role backend --files src/api/ --out-of-scope contracts/ --json
```

---

## Step 3. Persistent Symbol Index (`code-map`) & Output Compaction (`run-compact`)

Avoid re-reading huge files or flooding the context with thousands of passing test lines:

```bash
# 1. Cache or refresh a compact AST symbol map in .ngpowers/code_map/backend.md
ngpowers code-map --component backend --max-lines 200 --json

# 2. Wrap a noisy command: full log saved to .ngpowers/logs/, stdout keeps status + last 30 error lines
ngpowers run-compact --max-error-lines 30 -- pytest tests/
```

---

## Step 4. Turn-0 Budget Audit, Context Pruning & Hygiene (`context-audit`, `prune-context`, `hygiene`)

Thresholds live in `.ngpowers/config.yml`:

```yaml
context_budget:
  doc_warn_bytes: 16384        # warns when AGENTS.md / GEMINI.md / CLAUDE.md > 16 KB
  doc_fail_bytes: 20480        # fails under --strict when > 20 KB
  scoped_rule_warn_bytes: 12288 # threshold for always-on / triggered .agents/rules/*.md
  skill_desc_warn_bytes: 250   # per-skill SKILL.md description cap
  skills_total_warn_bytes: 15360
  skills_total_fail_bytes: 20480
  mcp_tools_warn_count: 5
  static_agents_warn_count: 5
  service_spec_warn_bytes: 30720
  stale_memory_days: 30
  max_log_mb: 5.0
```

```bash
# 1. Full audit of Turn-0 budget, CLI Friction Rate, bloat (worktrees/skills/artifacts), .agents/rules/*.md, file:/// links, stale memory, and unused MCP tools
ngpowers context-audit --strict --json

# 2. Dry-run and safe cleanup (empty worktrees, oversized log rotation)
ngpowers prune-context --dry-run --json
ngpowers prune-context --apply --json

# 3. Rotate .jsonl > 5.0 MB to .gz and prune empty worktree dirs
ngpowers hygiene --rotate-logs --prune-empty-worktrees --max-mb 5.0 --json
```

---

## Step 5. Harness Self-Test, Custom Evals & `context_health` Metrics

`ngpowers harness-selftest` (alias `ngpowers harness-eval`) verifies `8` core contracts (`turn0_doc_budget`, `turn0_skills_budget`, `context_audit_pass`, `mcp_v2_contract`, `hooks_session_start`, `hooks_pretool_deny_ngpowers_rm`, `hooks_pretool_allow_doc`, `hooks_stop_loop_safe`) plus project evals from `.ngpowers/evals/*.yml`:

```yaml
# .ngpowers/evals/harness.yml
cases:
  - id: "readme_budget"
    kind: "file_budget"
    path: "GEMINI.md"
    max_bytes: 16384
  - id: "block_prod_drop"
    kind: "hook_decision"
    event: "PreToolUse"
    payload:
      toolCall:
        name: "run_command"
        args:
          CommandLine: "rm -rf .ngpowers"
    expect_decision: "deny"
  - id: "cli_version"
    kind: "command"
    cmd: ["ngpowers", "--version"]
    expect_exit: 0
    expect_stdout_contains: "ngpowers"
```

```bash
# Run core harness selftest + project evals in .ngpowers/evals/*.yml
ngpowers harness-selftest
ngpowers harness-eval --json

# Fast/full parallel framework test runner with buffered output
# Only in an NGPowers source checkout
ngpowers test --fast --parallel 2
ngpowers test --all --parallel 2

# Export DORA + SDD + context_health + cli_telemetry (Friction Rate) + delegation ROI (scope_violations_total)
ngpowers metrics export --format html --output .ngpowers/reports/dora.html
ngpowers dispatch metrics --json

# Inspect active .dev/.ru mirror cache and overrides without blocking hooks or --json stdout
ngpowers network status --json
```

---

## Team Takeaway

* Turn-0 context stays compact and predictable even as skills and rules scale.
* Direct edits outside worktrees and destructive commands are blocked before execution rather than post-review.
* Instruction sizes, `.jsonl` log growth, and harness contracts stay verified locally and in CI via deterministic commands.
