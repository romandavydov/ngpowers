[English](12-local-kanban-board-and-hitl.md) | [Русский](12-local-kanban-board-and-hitl.ru.md)

# Case 12: Local Kanban Board Addon, HITL Prompts & Antigravity MCP App (Beta)

> [!NOTE]
> **Status: Beta.** Today the board is primarily a **read/visual cockpit** for task statuses, epics, backlog audit, and fast prompt handoff. Interactive clarifications happen in your IDE chat (the board updates live via `board pickup`), and autonomous execution from the board requires an explicitly configured `cli_runner` or `builtin_llm` driver.

**Context:** Product owners and engineers want a fast, offline Kanban view over `.ngpowers/state.db` and `docs/` with live updates, structured `waiting_human` approvals, strict preset-aware Drag & Drop, and one-click chat handoff — without installing Node.js or leaking extra MCP tools to unrelated IDEs.

**Operating model:** Zero-Node stdlib HTTP/SSE server (`127.0.0.1:27420`), orthogonal to the `events` addon. Every move validates the active preset workflow FSM, optimistic `tasks.version` locking, dependencies, and `POL-PROD-001` evidence gates.

**Supported presets:** All `10` presets via `--board on` (`board` addon); opt-in `board.mcp_app: true` is restricted strictly to Antigravity IDE.

---

## Step 0. Enable the Board Addon, Pick a Port & Multi-Project Fallback

Enable the addon during install or configure an existing repository (default port `27420`, automatic fallback range `27420..27439` when running multiple projects side by side):

```bash
ngpowers install --dir . --preset e2e-standard --board on --env antigravity --non-interactive
ngpowers board init --port 27420 --driver auto --dnd-policy pickup_modal --mcp-app on
ngpowers board up --background
ngpowers board status --json
```

Matching `.ngpowers/config.yml` defaults:

```yaml
board:
  enabled: true
  host: "127.0.0.1"
  port: 27420
  port_fallback: true
  port_range_end: 27439
  launch_mode: "on_demand"        # on_demand | auto_on_ide
  execution_driver: "auto"        # auto | antigravity | cli_runner | builtin_llm | ide_pickup
  dnd_execution_policy: "pickup_modal" # pickup_modal | require_autonomous
  mcp_app: false                  # opt-in true only for Antigravity
```

Use `ngpowers board url` to print the active URL (`--no-token` to omit the session token) and `ngpowers board down` to stop the background server cleanly.

---

## Step 1. CUJ 1 — Hypothesis to PO Refinement & Agent-to-Board Feedback Loop

1. Open the board and create a hypothesis (`BL-*`) or task with structured Context Brief fields (`description`, `constraints_text`, `acceptance_criteria`, and profile-filtered `owner_role`).
2. Click **Send to PO** (`po_refine`) — in browser mode a `CMD-*` brief is written to `.ngpowers/inbox/board_CMD-*.md`; in the Antigravity MCP App the compiled prompt is sent directly to chat in one click.
3. The IDE agent keeps the board live using `ngpowers board pickup`:

```bash
ngpowers board pickup CMD-12345678 --start
ngpowers board pickup CMD-12345678 --complete --task-status waiting_human
ngpowers board pickup CMD-12345678 --complete --task-status planned
```

4. `--start` marks the command `RUNNING`. When the agent asks clarifying questions in chat instead of creating a structured form, `--complete --task-status waiting_human` clears the pickup badge and moves the card to **Waiting Human** (`actor_source="cli"`). Task existence is validated before mutating `board_commands`, and `--error` is accepted only with `--fail`.
5. Promoting `BL-* -> TASK-*` copies `hypothesis`, `out_of_scope`, and `target_kpi` into the task row (with read-only fallback for legacy promoted tasks in snapshots, briefs, and prompt previews) and enforces `POL-PROD-001` (`allow_experiment: true` required in `standard`/`strict` depth).

---

## Step 2. CUJ 2 — Preset-Adaptive Views & Strict Workflow Drag & Drop

The board derives visible columns, tabs, roles, and allowed transitions from `.ngpowers/config.yml` (`ngpowers/board/workflow.py`):

| Preset Example | Visible Kanban Columns | Direct `in_progress -> done` | Extra Tabs / Notes |
| :--- | :--- | :--- | :--- |
| `pdlc-lite` | `discovery`, `ready`, `in_progress`, `waiting_human`, `verify`, `done` | Allowed | Advisory `POL-PROD-001` |
| `pdlc-delivery` | `ready`, `in_progress`, `waiting_human`, `verify`, `done` | Blocked (`verify` required) | `discovery` hidden; PO role excluded if absent |
| `pdlc-discovery` | `discovery`, `ready`, `waiting_human` | Blocked | Focus on hypotheses and PO queue |
| `e2e-strict` | All `6` columns | Blocked (`verify` required) | Adds **Ops** tab, **Events** (if enabled), strict `POL-PROD-001` |
| `pslc-advisory` | Opens directly on **Ops** | N/A | Shows services, passports, incidents, feedback |

Key Drag & Drop safeguards:
* Manual drops **into `waiting_human`** are blocked in every preset (reserved for agents and `FlowEngine`).
* Dragging back onto the source column renders a neutral highlight (no false error state).
* An inline cancel/complete split zone appears inside **Done** (plus the Quick-Drop Dock) when dragging from `verify` or `pdlc-lite` `in_progress`.

---

## Step 3. CUJ 3 — Structured HITL Prompts (`ngpowers prompt`) & First-Writer-Wins Sync (`409`)

For headless runs (`cli_runner`, parallel tasks, or `FlowEngine` gates), create structured prompts linked to `tasks` and answer them from either the Board UI or the CLI:

```bash
ngpowers prompt create --task NGP-1 --kind gate_approval --payload-json '{"title":"Approve design"}' --json
ngpowers prompt list --status PENDING --json
ngpowers prompt answer --id PRM-12345678 --decision approve --via cli --json
ngpowers prompt cancel --id PRM-12345678 --json
ngpowers prompt preview --task NGP-1 --json
```

* Atomic **first-writer-wins** locking returns `409 ALREADY_ANSWERED` (exit `4` in CLI) if the same prompt is answered twice across Board UI, IDE chat, or CLI.
* Answering, cancelling, or TTL expiration clears `payload_json` to keep `.ngpowers/state.db` compact.

---

## Step 4. CUJ 4 — Execution Drivers & Safety Controls

The board operates independently of the `events` addon and supports four execution drivers:

| Driver | Autonomous Dispatch | Best For | Fallback / Notes |
| :--- | :--- | :--- | :--- |
| `ide_pickup` | No (`pickup_only`) | Universal IDE pickup (Cursor, VS Code, Windsurf, GigaCode) | Writes brief to `.ngpowers/inbox/` + pickup modal |
| `antigravity` | No (`pickup_only`) | Antigravity IDE chat / hooks | Pairs with `board.mcp_app: true` for one-click chat |
| `cli_runner` | Yes (when binary/template ready) | Headless `claude -p`, `codex exec`, `opencode run`, `gemini -p`, or custom argv | Strict `shell=False`, timeout kill, secret redaction |
| `builtin_llm` | PO/decompose only | Local Ollama/OpenAI-compatible `po_refine` & `decompose_epic` | Falls back to `ide_pickup` for other commands |

* `run_full_cycle` supports `guided` (checkpoint-and-resume at `waiting_human`) and `autopilot` (with `worktrees.mandatory` and Phase 4 gates recorded in the brief).
* `run_epic_dag` builds a topologically sorted plan from `depends_on` edges and flags dependency cycles explicitly.
* `dnd_execution_policy: require_autonomous` blocks execution drops with `422 AUTONOMOUS_DRIVER_REQUIRED` if no autonomous driver is active.
* Active ACP Kill-Switch (`ngpowers acp revoke --scope all`) blocks all dispatches with `HTTP 423`.

---

## Step 5. CUJ 5 — Opt-In Antigravity MCP App & Security Shield

The native Antigravity side pane (`ui://ngpowers-board/app.html`) mounts only under a **triple gate**:
1. `"board"` is in `profile.addons` AND `board.enabled: true`.
2. `board.mcp_app: true` (default is `false`).
3. `NGPOWERS_IDE=antigravity` (or `profile.ides == ["antigravity"]` when env var is unset).

Other IDEs (`cursor`, `vscode`, `claude`, `opencode`, `gigacode`) receive `0` extra MCP tools, keeping MCP 2.0 `off` (`0` tools), `resources` (`5` read-only URIs), and `bridge` (`1` `ngpowers_cli` tool) intact.

Security guarantees:
* Loopback-only binding (`127.0.0.1`), `Host` DNS-rebinding check, `Origin` CSRF check, session token + `X-NGP-Token` header for `POST` mutations, and allowlisted artifact reads (`docs/`).
* Offline single-file MCP App HTML (`<= 200 KB`, zero external URLs) with SHA-256 verification of vendored `brand.css`.
* Zero-PII SSOT v1 board telemetry (`board_up`, `board_create_task`, `board_create_hypothesis`, `board_move_task`, `board_bulk_transition`, `board_prompt_answer`, `board_dispatch`, `board_pickup`, `board_mcp_app_open`).
