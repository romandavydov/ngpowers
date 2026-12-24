# NGPowers Installer CLI, Presets & IDE Mapping Reference

Reference details for `ngpowers init | install | reconfigure | update | uninstall` matching `ngpowers/cli/installer.py`, `ngpowers/cli/installer_links.py`, `ngpowers/cli/installer_adapters.py`, `ngpowers/cli/installer_hooks.py`, and `ngpowers/cli/profile_manager.py`.

## 1. Supported AI Environments (9 IDEs)

| Key (`--env`) | Project Dir | Entry Doc / Primary Config | Native Agents (`agents/`) | IDE Hooks Location |
| :--- | :--- | :--- | :---: | :--- |
| `cursor` | `.cursor/` | `.cursor/rules/ngpowers.mdc` | Yes | `.cursor/hooks.json` |
| `antigravity` | `.agents/` | `GEMINI.md` | Yes (role-scoped `tools:`) | `.agents/plugins/ngpowers-mcp/hooks.json` |
| `claude` | `.claude/` | `CLAUDE.md` | Yes | `.claude/settings.json` |
| `windsurf` | `.windsurf/` | `.windsurf/rules/ngpowers.md` | No | — |
| `opencode` | `.opencode/` | `AGENTS.md` | Yes (`mode: subagent`) | — |
| `codex` | `.codex/` | `AGENTS.md` | Yes (`.toml`) | — |
| `qwen` | `.qwen/` | `QWEN.md` | No | — |
| `vscode` | `.vscode/` | `.github/copilot-instructions.md` (+ `.vscode/mcp.json` when MCP enabled) | No | — |
| `gigacode` | `.gigacode/` | `GIGACODE.md` | Yes | — |

Notes:
- Entry docs receive a bounded marker block using **portable relative Markdown links** to `.ngpowers/rules/ngpowers/RULES.md` and the core orchestration guide (zero machine-local `file:///` URIs), plus Always-On orchestration policy and Component Routing. User-authored lines outside the markers are preserved.
- `windsurf` mounts `.windsurf/rules/ngpowers/` and writes `.windsurf/rules/ngpowers.md` while migrating legacy `.windsurfrules` (preserving user content). Managed `.gitignore` ignores only `.windsurf/rules/ngpowers/` and `.windsurf/rules/ngpowers.md`.
- `.vscode/mcp.json` stores `ngpowers-triage` under both `mcpServers` and `servers` when `mcp_mode != "off"` and any of `vscode`, `cursor`, or `windsurf` is selected (or if `.vscode/mcp.json` already exists). It is not created for unrelated CLI/IDE selections.
- On Windows, `antigravity` materializes skill directories as local copies with a `.ngpowers_managed` marker file instead of junctions; under ephemeral `uvx`, all managed directories use materialized copies.
- Existing non-NGPowers Git hooks (`pre-commit`, `post-merge`, `post-checkout`, `pre-push`) are backed up once to `<hook>.ngpowers-user-backup`, chained before NGPowers checks, and automatically restored on `uninstall` across root and configured split repos.

## 2. Preset Matrix (10 Presets)

| Preset | `lifecycle_scope` | `pdlc_depth` / `subscope` | `pslc_autonomy` | `org_mode` | Skills (default / `+admin`) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `pdlc-lite` | `pdlc` | `lite` / `all` | — | `solo` | `10` / `14` |
| `pdlc-discovery` | `pdlc` | `standard` / `discovery` | — | `small_team` | `14` / `19` |
| `pdlc-delivery` | `pdlc` | `standard` / `delivery` | — | `small_team` | `18` / `23` |
| `pdlc-standard` | `pdlc` | `standard` / `all` | — | `small_team` | `24` / `29` |
| `pdlc-strict` | `pdlc` | `strict` / `all` | — | `small_team` | `25` / `30` |
| `pslc-advisory` | `pslc` | — | `R1` | `small_team` | `10` / `15` |
| `pslc-supervised` | `pslc` | — | `R2` | `small_team` | `11` / `16` |
| `pslc-autonomous` | `pslc` | — | `R4` | `small_team` | `11` / `16` |
| `e2e-standard` | `e2e` | `standard` / `all` | `R2` | `small_team` | `31` / `36` |
| `e2e-strict` | `e2e` | `strict` / `all` | `R3` | `small_team` | `32` / `37` |

Additional skills up to the full catalog (`57`) come from detected language/domain stacks (`go`, `rust`, `csharp`, `python`, `frontend`, `sql`, `messaging`, `cache`, `playwright-e2e`) and optional addons (`events`, `board`).

## 3. CLI Flags (`ngpowers/cli/installer.py`)

| Flag | Values / Type | Purpose |
| :--- | :--- | :--- |
| `--dir`, `--target` | `DIR` (default `.`) | Target project root |
| `--env`, `--agent` | 9 IDE keys or `all` | Target IDE integrations |
| `--preset` | 10 presets above | Quick modular lifecycle preset |
| `--scope` | `project` \| `global` | Mount IDE assets locally or in `$NGPOWERS_HOME` |
| `--interactive` | flag | Force 7-step interactive wizard (TTY only, even with `--events`/`--board`) |
| `--non-interactive` | flag | Skip interactive TTY wizard when all options are passed explicitly (destructive uninstall still requires confirmation) |
| `--quiet` | flag | Minimal stdout output |
| `--check-update` | flag | Check remote version manifest during `update` |
| `--cli` / `--no-cli` | flag (default `--cli`) | Toggle editable CLI registration via pip |
| `--onboard-pslc` | flag | Run AI-PSLC onboarding for `pslc`/`e2e` |
| `--events` | `on` \| `off` | Toggle orthogonal events addon |
| `--board` | `on` \| `off` | Toggle orthogonal Kanban board addon |
| `--board-port` | `1024..65535` | Loopback port for local board (default `27420`) |
| `--board-launch` | `on_demand` \| `auto_on_ide` | Board launch mode |
| `--board-driver` | `auto` \| `antigravity` \| `cli_runner` \| `builtin_llm` \| `ide_pickup` | Execution driver for board commands |
| `--board-mcp-app` | `on` \| `off` | Opt-in Antigravity MCP App panel |
| `--org-mode` | `solo` \| `small_team` \| `platform_enabling` | Override `org_mode` (preserved over `--preset`) |
| `--agent-roster` | `lean` \| `full` | Override subagent roster (`<= 5` vs all `9`) |
| `--include-admin-skills` / `--no-include-admin-skills` | flag | Include or exclude `pack: admin` skills (`5`) |
| `--mcp-mode` | `off` \| `resources` \| `bridge` | Override MCP surface mode (default `off`) |
| `--lang` | `en` \| `ru` \| custom code | Artifact and template language (default `en`) |
| `--template-pack`, `--templates` | pack name | Active built-in or custom template pack |
| `--json` | flag | Print structured JSON result |

Aliases for positional actions: `--init`, `--reconfigure`, `--update`, `--uninstall`. Conflicting combinations fail with a CLI argument error.

## 4. MCP 2.0 Surface Modes

| Mode | Tools | Resources | Notes |
| :--- | :---: | :---: | :--- |
| `off` (default) | `0` | `0` | CLI-first mode; omits `.agents/plugins/ngpowers-mcp/mcp_config.json` and removes `ngpowers-triage` from `.vscode/mcp.json` |
| `resources` | `0` | `5` | Read-only `ngpowers://` URIs |
| `bridge` | `1` (`ngpowers_cli`) | `5` | Dynamic catalog-backed CLI bridge plus read-only resources |

Triple-gated exception: Antigravity Kanban board MCP App mounts only when `"board"` is in `profile.addons` with `board.enabled: true`, `board.mcp_app: true`, and `antigravity` is active.

## 5. Key `--json` Result Fields

- `status`: `"success"`
- `framework_root`, `target_dir`, `install_scope`, `asset_mode` (`"link"` \| `"copy"`), `ephemeral_uvx`
- `mcp_profile`, `mcp_mode`, `language`, `template_pack`
- `enabled_skills`, `installed_agents`, `installed_envs`
- `integrity_repairs`, `integrity_warnings`, `split_workspace_integrity`
- Optional: `warnings`, `pslc_onboard`, `testing_tiers_verification`, `update_check`
- On `uninstall`: `status`, `git_hooks` (`repos`, `removed`, `restored`, `preserved`)
