---
name: ngpowers-board
description: 'Local zero-Node Kanban board addon: check status/URL, pick up queued board commands, and answer structured HITL waiting_human prompts. Triggers: board, kanban, prompt answer.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Local Kanban Board Addon

Use this addon skill (enabled only when `board` is listed in `profile.addons`) to operate the local Kanban cockpit backed by `.ngpowers/state.db` and `docs/`. It works independently of the `events` addon.

## Board CLI

```bash
ngpowers board status --json          # Inspect configured port, launch_mode, driver, and runtime state
ngpowers board url                    # Print the active board URL (from .ngpowers/board.runtime.json)
ngpowers board init --port 27420      # Configure board host/port/launch_mode/driver in .ngpowers/config.yml
ngpowers board pickup CMD-XXXXXXXX    # Fetch a queued board command brief for IDE execution
ngpowers board pickup CMD-XXXXXXXX --start                              # Mark command RUNNING when starting work
ngpowers board pickup CMD-XXXXXXXX --complete --task-status waiting_human  # Clear pickup badge & move card when asking in chat
ngpowers board pickup CMD-XXXXXXXX --complete                           # Mark command SUCCEEDED when done
ngpowers board pickup CMD-XXXXXXXX --fail --error "<reason>"            # Mark command FAILED on unrecoverable error
ngpowers board up                     # Start the local HTTP/SSE Kanban server
ngpowers board down                   # Stop the running board server
```

## Agent Sync Protocol (Pickup -> Board Feedback)
When executing a queued `CMD-*` command inside an interactive IDE chat, keep the Kanban board live instead of leaving the card stuck on `DISPATCHED`:
1. On start: run `ngpowers board pickup <CMD-ID> --start`.
2. When pausing to ask clarifying questions in chat (without a structured `ngpowers prompt create` form): run `ngpowers board pickup <CMD-ID> --complete --task-status waiting_human` so the pickup badge clears and the card moves visually to **Waiting Human**.
3. When work completes without open questions: run `ngpowers board pickup <CMD-ID> --complete` (optionally with `--task-status planned` or `--task-status in_review`). On failure, run `--fail --error "<short reason>"`.

## Structured HITL Prompts (`waiting_human`)

```bash
ngpowers prompt create --task <TASK-ID> --kind gate_approval --payload-json '{...}' --json
ngpowers prompt list --status PENDING --json
ngpowers prompt answer --id <PRM-ID> --answers-json '{"decision":"approve"}' --via ide_chat --json
ngpowers prompt cancel --id <PRM-ID> --json
```

## Context Brief & Task Fields (Schema v4)
- Creating tasks and hypotheses supports structured Context Brief fields stored in `state.db` schema v4: `description`, `constraints_text`, `acceptance_criteria`, and profile-validated `owner_role` (filtered to roles available in the active preset/lifecycle).
- Use `POST /api/prompt-preview` to compile a structured role- and context-aware prompt before dispatching work or copying into IDE chat.

## Guardrails
- `board.mcp_app` defaults to `false` and is enabled only when both the `board` addon and `antigravity` IDE are active.
- Answering a prompt uses atomic first-writer-wins semantics and clears `payload_json` to keep `state.db` compact.
- Queued commands in `board_commands` are strictly allowlisted (`po_refine`, `decompose_epic`, `approve_promote`, `start_flow`, `run_full_cycle`, `run_epic_dag`, `stop_run`).
- Board usage and gate blocks emit fail-silent, zero-PII SSOT v1 telemetry (`board.*` local spans and allowlisted `command_run` / `gate_check` events) respecting `NGPOWERS_TELEMETRY_DISABLED`.
