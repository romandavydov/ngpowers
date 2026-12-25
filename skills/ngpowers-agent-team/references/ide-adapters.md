# Cross-IDE Adapters, Preset Role Matrix & Handoff Reference

Read this reference only when targeting non-default IDEs, resolving roles omitted by an active preset, or inspecting exact handoff/tiering schemas.

## 1. Cross-IDE Native Agent & Invocation Matrix

Aligned with `ngpowers/cli/installer_links.py` and `ngpowers/cli/installer_adapters.py`:

| Env Key (`--env`) | Native Agents Path | Frontmatter Adaptation | Native Spawn Mechanism |
| :--- | :--- | :--- | :--- |
| `antigravity` | `.agents/agents/ngpowers-*.md` | Injects `subagent: true`, `mainAgent: false`, role-scoped `tools:` | `invoke_subagent` / `define_subagent` (parallel calls in one turn) |
| `claude` | `.claude/agents/ngpowers-*.md` | Verbatim canonical profile | `Agent` tool (parallel calls by subagent name) |
| `cursor` | `.cursor/agents/ngpowers-*.md` | Verbatim canonical profile | Parallel Subagents / Background Agents |
| `opencode` | `.opencode/agents/ngpowers-*.md` | Injects `mode: subagent` (no `subagent`/`mainAgent`/`tools`) | Native subagent delegation |
| `codex` | `.codex/agents/ngpowers-*.toml` | Generates TOML (`name`, `description`, `developer_instructions`) | Native subagents (`/subagents`) |
| `gigacode` | `.gigacode/agents/ngpowers-*.md` | Verbatim canonical profile (`NATIVE_AGENT_ENVS`) | Native role profiles / IDE subagents |
| `windsurf`, `qwen`, `vscode` | None (uses `.ngpowers/agents/` or brief) | N/A | Sequential competence lenses |

**Codex CLI note:** Project-level profiles sync to `.codex/agents/ngpowers-*.toml` (global Codex profiles live in `~/.codex/agents/*.toml`) and share `AGENTS.md` with `opencode` without duplication.

## 2. Preset & Roster Role Availability Matrix

Under `agent_roster: lean` (default), **both** IDE `agents/` and `.ngpowers/agents/` contain only the active preset's 4–5 resolved role files (`resolve_agent_roster` in `ngpowers/cli/profile_resolver.py`):

| Profile / Preset | Mounted Roles (4–5) | Omitted Roles (use Tier 2 dynamic spawn) |
| :--- | :--- | :--- |
| Fullstack delivery (`pdlc-standard`, `pdlc-strict`, `pdlc-delivery`, `e2e-*`, `pslc-*` w/ backend+frontend stacks) | `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security` | `ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-dba` |
| Single-stack backend | `ngpowers-backend-dev`, `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security` | `ngpowers-frontend-dev` + 4 specialists above |
| Single-stack frontend | `ngpowers-frontend-dev`, `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-security` | `ngpowers-backend-dev` + 4 specialists above |
| `pdlc-discovery` (`pdlc_subscope: discovery`) | `ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-security` | `ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-qa`, `ngpowers-code-reviewer`, `ngpowers-dba` |
| `pdlc-lite` (`org_mode: solo`) | Sequential competence lenses | All roles executed sequentially in-session |
| `agent_roster: full` (`ngpowers reconfigure --agent-roster full`) | All 9 `ngpowers-*.md` roles | None |

In `--scope global`, profiles sync to `$NGPOWERS_HOME/agents/` (and `~/.agents/agents/` for Antigravity) plus `.ngpowers/agents/`.

## 3. Least-Privilege Tool Matrix & Dynamic Spawn Caveat

- **Write & Test Roles (`ngpowers-backend-dev`, `ngpowers-frontend-dev`, `ngpowers-dba`, `ngpowers-qa`):**
  `tools: [read_file, edit_file, write_file, run_command, manage_task, search_web]`
  - *Phase-scoped note for `ngpowers-qa`:* write access is used in Phase 3 (`--stream tests`, Red-TDD). In Phase 4 (`--stream verify`), `ngpowers-qa` operates strictly read-only on source/test files (`--write` / `--report-json` CLI outputs run via `run_command`); dynamic Phase 4 spawns use `EnableWriteTools: false`.
- **Read-Only / Audit / Review / Discovery Roles (`ngpowers-product-owner`, `ngpowers-analyst`, `ngpowers-architect`, `ngpowers-code-reviewer`, `ngpowers-security`):**
  `tools: [read_file, run_command, manage_task, search_web]` (NO `edit_file`, NO `write_file`).

**Dynamic spawn caveat:** Antigravity `define_subagent` accepts boolean flags (`EnableWriteTools`, `EnableMCPTools`, `EnableSubagentTools`) rather than per-tool allowlists. Always set `EnableWriteTools: false` for read-only roles and explicitly forbid mutating files via shell commands inside `run_command`.

## 4. Handoff Envelopes, Model Tiering & Escalation Reference

### Dispatch Envelope (`ngpowers dispatch prepare`)
- Modes: `--mode standard | conflict-resolver | contract-sync` (`--conflict-files`, `--reason`).
- Emits `.ngpowers_handoff.json` inside the target worktree when `worktree_path` exists.
- Envelope fields: `handoff_id`, `task_id`, `role`, `stream`, `mode`, `run_id`, `node_id`, `model_tier`, `worktree_path`, `branch`, `in_scope_files`, `out_of_scope_files`, `contracts_excerpt`, `bdd_scenarios`, `skills_to_load`, `security_card`, `verify_commands`, `prompt_brief`.
- Works for all 9 roles regardless of which `.md` files are mounted under a `lean` preset.

### Return Envelope (`ngpowers dispatch complete`)
- Valid `--status`: `done | pass | fail | blocked | needs_contract_change | inline_override`.
- Fields: `handoff_id`, `status`, `summary` (`<= 200 words`, auto-truncated above 200), `changed_files`, `checks` (`--checks-json`), `commit_sha` (`--commit`), `spec_sync_notes`, `contract_diff`.
- Post-hoc `git diff` scope audit compares actual worktree changes against `in_scope_files` / `out_of_scope_files` and returns `orchestrator_action: SCOPE_VIOLATION_REVIEW` when `scope_violations_count > 0`.
- Other actions: `PROCEED`, `PAUSE_STREAMS_AND_SYNC_CONTRACT` (`needs_contract_change`), `ESCALATE_OR_REWORK` (`blocked` / `fail`).

### Model Tiering (`handoff_dispatcher.resolve_model_tier`)
- `requested_tier` = `auto` or `risk_adaptive`:
  - `ngpowers-qa`, `research`, `spec-sync`, `micro` -> `flash`.
  - `ngpowers-security` -> `flash` when `security.strictness` is `minimal` or `balanced`, else `inherit`.
  - All other roles -> `inherit`.
- `pro` is **never** returned automatically; pass `--model-tier pro` explicitly when needed.

### Circuit Breaker Reference Payload
`templates/handoffs/circuit_breaker.json` is a reference structure (`triggeredLimit`, `reason`, `errorSummary`, `attemptsCount`, `lastAttemptDiff`, `aiAssumptions`). `ngpowers dispatch complete` has no `--payload-file` flag — summarize those fields inside `--status blocked --summary "..."`.
