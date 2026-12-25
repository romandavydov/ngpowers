---
name: ngpowers-agent-installer
description: 'Install, reconfigure, or uninstall NGPowers (presets, 9 IDEs, hooks, MCP; not drift sync). Triggers: init ngpowers, install ngpowers, "инициализируй ngpowers", "установи ngpowers".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Agent Installer

## Role & Objective

Install, reconfigure, refresh, and uninstall NGPowers profiles, IDE rules/links, native hooks, declarative role profiles, and optional MCP 2.0 configs across 9 target IDEs (`cursor`, `antigravity`, `claude`, `windsurf`, `opencode`, `codex`, `qwen`, `vscode`, `gigacode`).

Installation writes managed project state into `.ngpowers/` (`config.yml`, `profile.yml`, `state.db`, plus gitignored runtime links `skills/`, `agents/`, `rules/`, `templates/`) and never copies framework `scratch/` or `.git/`.

## Preconditions

- Confirm `ngpowers --help` (or `python -m ngpowers --help`) works and the target `--dir` exists.
- In non-TTY agent or CI shells, **MUST** pass `--non-interactive` and explicit flags; the interactive 7-step wizard runs only on a TTY.
- Passing conflicting action flags (e.g., `--init --update` or `init --update`) fails closed.
- Note that this skill is `pack: admin` (excluded by default unless `--include-admin-skills` or `profile.include_admin_skills: true` is set).

## Deterministic Procedure

1. **Inspect existing state and load reference when needed:**
   - If `<dir>/.ngpowers/` already exists, run `ngpowers doctor --dir <dir> --json` before mutating the setup.
   - Read [`references/cli-and-ides.md`](./references/cli-and-ides.md) **only when** choosing among the 10 presets, checking per-IDE file/hook mappings, or using optional flags (`--events`, `--board*`, `--lang`, `--template-pack`, `--org-mode`, `--agent-roster`, `--check-update`).

2. **Initialize or install:**
   - Interactive 7-step TTY wizard (`--interactive` launches it even alongside `--events` / `--board` on TTY):
     ```bash
     ngpowers init --dir <dir>
     ```
   - Non-interactive install (default `mcp_mode` is `off`):
     ```bash
     ngpowers install --dir <dir> --preset <preset> --env <ide...> --scope <project|global> --mcp-mode <off|resources|bridge> --non-interactive --json
     ```

3. **Reconfigure profile, IDEs, or addons:**
   - Updates managed entry-doc blocks with portable relative links to `.ngpowers/rules/ngpowers/RULES.md` (no machine-local `file:///` URIs), Always-On policy, and Component Routing; mounts/prunes deselected IDE links and hooks; migrates legacy `.windsurfrules` to `.windsurf/rules/ngpowers.md`; preserves custom user files and `.ngpowers/config.yml` overrides:
     ```bash
     ngpowers reconfigure --dir <dir> --preset <preset> --env <ide...> [--scope <project|global>] [--mcp-mode <off|resources|bridge>] [--events on|off] [--board on|off] --non-interactive --json
     ```

4. **Refresh links, hooks, and schema:**
   - Non-destructively refreshes managed links, hooks, and schema without overwriting custom `.ngpowers/config.yml`:
     ```bash
     ngpowers update --dir <dir> [--check-update] [--quiet] [--json]
     ```

5. **Uninstall (explicit confirmation required):**
   - **MUST** obtain explicit user confirmation before running `uninstall`.
   - Removes NGPowers-managed links/copies, IDE hooks, `ngpowers-triage` entries in `.vscode/mcp.json`, the managed `.gitignore` block, and managed entry-doc marker blocks across manifest and known/legacy IDE docs (safe fallback even if `.installed_manifest.json` is missing).
   - Removes NGPowers-marked Git hooks across root and configured split repos and automatically restores any backed-up custom user hooks (`*.ngpowers-user-backup`).
   - Preserves unmarked custom Git hooks, custom MCP servers, custom user skills/plugins, source code, `.ngpowers/{config.yml,profile.yml,state.db}`, and global `$NGPOWERS_HOME`.
     ```bash
     ngpowers uninstall --dir <dir> --json
     ```

6. **Verify health after install, reconfigure, or update:**
   - **MUST** run `ngpowers doctor --dir <dir> --json` and report any `broken_links`, `ephemeral_links`, or `testing_tiers_verification` items.

## Output Contract

Return a concise summary (`<= 15` lines) covering:
- Executed command and `--dir`
- `install_scope`, `asset_mode` (`link` or `copy`), `installed_envs`, and `mcp_mode`
- Enabled skill count and installed agent profile count
- `ngpowers doctor --json` status
- Any `warnings`, `integrity_repairs`, or `testing_tiers_verification` entries

## Edge Cases & Failure Handling (Fail-Closed)

- **Non-zero exit or validation error** (invalid `--template-pack`, `--board-port` outside `1024..65535`, unknown `--preset`, conflicting action flags): **MUST** stop immediately and report exact stderr/JSON output without guessing success.
- **Custom Git hooks:** on `install`/`update`, existing non-NGPowers hooks are backed up once to `<hook>.ngpowers-user-backup` and chained before NGPowers checks; on `uninstall`, backups are restored automatically.
- **Ephemeral `uvx` runtime** (`asset_mode: "copy"`): warn the user to run `uv tool install ngpowers` for persistent CLI, hooks, and updates.
- **Windows Antigravity skills:** mounted as materialized directory copies with a managed marker file rather than junctions.
- **`.vscode/mcp.json`:** written when `mcp_mode != "off"` and any of `vscode`/`cursor`/`windsurf` is selected (or when `.vscode/mcp.json` already exists); cleaned of `ngpowers-triage` when `mcp_mode == "off"`.
- **`--scope global`:** omits project IDE directories (`.agents/`, `.claude/skills/`, etc.), syncs shared assets to `$NGPOWERS_HOME` (and `~/.agents/{skills,agents}` when `antigravity` is selected), and still keeps per-project config, `state.db`, and gitignored runtime links under `<PROJECT_ROOT>/.ngpowers/`.

## Scope Boundaries & Delegation (optional, when enabled)

- **MUST NOT** run `uninstall` or change `--preset` / `--scope` without explicit user intent.
- **MUST NOT** overwrite or delete user-owned `.git/hooks/*` or custom IDE skills/plugins.
- Delegate when enabled:
  - Codebase scan, `CODESTYLE.md`, and living SDD 2.0 specs -> `ngpowers-bootstrap` (when enabled).
  - Config drift audit, read-only worktree/DB health check, and spec drift checks -> `ngpowers-update` (when enabled).
  - Broken worktrees, stale worktree pruning, or `state.db` desyncs -> `ngpowers-diagnostics` / `ngpowers-worktrees` (when enabled).
  - Day-0 AI-PSLC readiness and runtime onboarding -> `ngpowers pslc onboard --apply` / `ngpowers-pslc-service-readiness` (when enabled).
