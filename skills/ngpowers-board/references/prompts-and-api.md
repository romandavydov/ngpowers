# NGPowers Board — Prompts, Statuses & Local HTTP API Reference

Read this reference only when crafting custom `human_prompts` `payload_json` schemas, checking valid Kanban status or prompt enums, escaping JSON in Windows PowerShell, or calling local HTTP API endpoints.

## 1. Structured `human_prompts` Schema (`payload_json`)

UI rendering in `templates/board/assets/prompt_panel.js` recognizes these top-level keys:

| Key | Type | Notes |
|---|---|---|
| `title` | `string` | Card heading (falls back to `prompt_id`). |
| `context_files` | `string[]` | Allowlisted relative paths (under `docs/` or root specs) opened via `/api/artifact`. |
| `questions` | `object[]` | Each item: `{ "id": "q1", "question": "...", "multi": false, "options": [{ "id": "a", "label": "...", "description": "..." }] }`. |
| `actions` | `string[]` | Action buttons; defaults to `["approve", "rework", "cancel"]`. |

### Valid CLI Enums

| Flag | Allowed Values |
|---|---|
| `prompt create --kind` | `gate_approval` (default), `question_set`, `po_review`, `contract_change` |
| `prompt list --status` | `PENDING` (default), `ANSWERED`, `CANCELLED`, `EXPIRED`, `ALL` |
| `prompt answer --via` | `board_ui`, `ide_chat`, `cli` (default), `system` |
| `prompt answer --decision` | `approve` (`approved`, `accept`), `rework` (`reject`, `changes_requested`), `cancel` |
| `prompt cancel --via` | `board_ui`, `ide_chat`, `cli` (default), `system` |

### Examples

`gate_approval` linked to a `FlowEngine` run (`--run` and `--node` enable auto-advance/rework/takeover on answer):

```json
{
  "title": "Approve architecture gate",
  "context_files": ["docs/active/TASK-101/prd.md"],
  "questions": [
    {
      "id": "cache_strategy",
      "question": "Select cache invalidation strategy",
      "multi": false,
      "options": [
        { "id": "ttl", "label": "TTL 60s", "description": "Simple bounded staleness" },
        { "id": "event", "label": "Event-driven", "description": "Immediate invalidation via outbox" }
      ]
    }
  ],
  "actions": ["approve", "rework", "cancel"]
}
```

`question_set` without a flow run:

```json
{
  "title": "Clarify retry limit",
  "questions": [
    {
      "id": "retries",
      "question": "Max upstream retries for orders-api?",
      "multi": false,
      "options": [
        { "id": "3", "label": "3 retries" },
        { "id": "5", "label": "5 retries" }
      ]
    }
  ]
}
```

### Windows PowerShell JSON Quoting

Wrap JSON payloads in single quotes and escape any inner single quote as `''`, or store JSON in a variable first:

```powershell
ngpowers prompt answer --id PRM-12345678 --answers-json '{"decision":"approve"}' --via ide_chat --json
$payload = '{"title":"Approve PRD","actions":["approve","rework","cancel"]}'
ngpowers prompt create --task TASK-101 --kind gate_approval --payload-json $payload --json
```

## 2. Kanban Columns & Valid `--task-status` Values

| Column | Default Status | Accepted Statuses |
|---|---|---|
| `discovery` | `proposed` | `backlog`, `proposed`, `draft` |
| `ready` | `planned` | `approved`, `planned`, `purpose_done`, `design_done`, `plan_done` |
| `in_progress` | `in_progress` | `active`, `in_progress`, `code_done` |
| `waiting_human` | `waiting_human` | `waiting_human`, `blocked` |
| `verify` | `in_review` | `in_review`, `verify_done` |
| `done` | `completed` | `completed`, `merged`, `archived`, `closed`, `cancelled` |

## 3. Offline CLI (`prompt preview` & `board url --no-token`) and Local HTTP API

- **Preferred offline CLI (no running server or token needed):**
  ```powershell
  ngpowers prompt preview --task TASK-101 --json
  ngpowers prompt preview --backlog-item BL-0042 --lang ru --json
  ngpowers prompt preview --title "Check retry" --description "Inspect backoff" --service orders-api --json
  ```
  Flags: `--task`, `--backlog-item`, `--kind` (`task` | `bug` | `epic` | `initiative` | `spike` | `hypothesis`), `--title`, `--description`, `--service`, `--constraints`, `--acceptance-criteria`, `--role`, `--lang` (`en` | `ru`), `--json`. Returns exit `1` (`NOT_FOUND`) when referencing a missing DB record without ad-hoc `--title`/`--description`, and exit `2` (`INVALID_INPUT`) when no identifier or text is provided.
- **Safe URL check:** `ngpowers board url --no-token --json` strips `?token=` while reporting `"running": true|false`.
- **HTTP API Preconditions:** Server MUST be running (`ngpowers board url --no-token --json` returns `"running": true`).
- **Auth & CSRF:** All mutating `POST /api/*` requests require header `X-NGP-Token: <token>` (extracted from the active URL query parameter `token`, NEVER printed or logged), a loopback `Host` header (`127.0.0.1:<port>`, `localhost:<port>`, or `[::1]:<port>`), and a matching loopback `Origin` if sent.

### `POST /api/prompt-preview`

- **Request fields:** `task_id`, `backlog_item_id`, `kind` (`task` | `bug` | `epic` | `initiative` | `spike` | `hypothesis`), `title`, `description`, `service_id`, `constraints_text`, `acceptance_criteria`, `role` / `owner_role`, `language` (`en` | `ru`).
- **Response fields:** `prompt`, `role`, `skill`, `service_context`, `readiness`.

### HTTP Error Codes

| Status | Error Code(s) | Meaning |
|---|---|---|
| `401` | `Unauthorized` | Missing or invalid `X-NGP-Token` header / session token. |
| `403` | `FORBIDDEN_PATH` / CSRF / DNS rebinding | Invalid `Host`/`Origin` header or non-allowlisted artifact path. |
| `409` | `ALREADY_ANSWERED`, `OPTIMISTIC_LOCK_CONFLICT` | Prompt already resolved (first-writer-wins) or stale task version. |
| `422` | `INVALID_WORKFLOW_TRANSITION`, `POL_PROD_001`, `BLOCKED_DEPENDENCIES`, `AUTONOMOUS_DRIVER_REQUIRED` | Workflow FSM violation, unvalidated hypothesis gate, unfinished dependency, or autonomous driver missing. |
| `423` | `KILL_SWITCH_ACTIVE` | ACP kill-switch blocks execution/dispatch. |
