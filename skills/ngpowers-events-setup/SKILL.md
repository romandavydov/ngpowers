---
name: ngpowers-events-setup
description: 'Configure ngpowers-events addon (daemon, streams, trust caps, L1-L5 gates, dedup, simulate). Not for inbox/doctor triage. Triggers: events init, setup events, настройка events.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Event-Driven Addon Setup Guide (`ngpowers-events`)

Configure the optional `events` addon on top of any NGPowers preset (`pdlc-*`, `pslc-*`, `e2e-*`) using the schema in templates/events_config.yml.

## 1. Preconditions & Read-Only Pre-Flight

Discover everything available before asking questions:

1. Check `profile.addons` in `.ngpowers/config.yml`. If `"events"` is missing, inform the user that `ngpowers reconfigure --dir . --events on` mounts `ngpowers-events-setup` and `ngpowers-events-ops` (when enabled).
2. Inspect `.ngpowers/config.yml`, CI/orchestrator files (`.github/workflows`, `.gitlab-ci.yml`, `Dockerfile`, `docker-compose*`, Kubernetes manifests), local Ollama availability (`http://127.0.0.1:11434/api/tags`), and configured ENV variable *names* (NEVER print secret values).
3. Run `ngpowers events validate --json` to inspect current configuration validity.
4. **MUST NOT** run `ngpowers events init --non-interactive --json` during pre-flight: it mutates `.ngpowers/config.yml`, `.ngpowers/profile.yml`, `.ngpowers/.env.example`, and `state.db`.
5. Run `ngpowers events doctor --dry-run --json` for zero-write pre-flight health and release-visibility inspection (without `--dry-run`, `events doctor` writes findings and proposals to `state.db`). Pass `--skip-release-audit` to skip source scanning. If `release_visibility` reports `timestamp_fallback`, surface the `observability_gap` proposal so Event Doctor can upgrade to `exact_sha`.

## 2. Targeted Setup Interview (6 Decisions)

Ask concise, choice-based questions with recommended defaults:

1. **Topology, Reboot Wake Policy & Shadow Mode:**
   - Modes: `daemon` (Tier 2 local/team reconciliation loop), `hooks`, or `ci` (Tier 1 Read-Only + Safe Outputs via `ngpowers events compile-ci --provider github|gitlab`). `off` disables processing.
   - Zero-autostart wake policy: `auto_respawn_on_ide` (Recommended), `notify_only`, or `manual`. **MUST NOT** modify OS autostart; for 24/7 servers use `ngpowers daemon print-service-template --target docker|systemd`.
   - Recommend `shadow_mode: true` for 3–7 days (0 external mutations while reviewing dashboard precision).
2. **Pull-First Ingress Streams, Trust Boundaries & Hardening:**
   - `log_stream`: `file` (inode/rotation tail), `docker`, `kubectl`, `loki`, `elasticsearch`, `opensearch` (`direct`, `kibana_proxy`, `osd_proxy`, `osd_bsearch`, `kibana_bsearch`), or `sentry`.
   - `metrics_alert`: `prometheus`, `grafana`, `alertmanager`, `zabbix`, or `datadog`.
   - `mail_imap`: strictly `untrusted`; **MUST** recommend `from_allowlist` and/or `subject_regex`.
   - `tracker_git`: `github` REST polling.
   - `chat_intake`: `telegram`; **MUST** set non-empty `allowed_user_ids` (enforced fail-closed by both `validate` and the Telegram connector).
   - `local_inbox` (`.ngpowers/inbox_drop/`), `custom_pipe` (shell-free NDJSON script; defaults to `untrusted`), or `internal_bus` (`trusted`).
   - `catchup_mode`: `batch_digest` (Recommended), `bounded_replay`, or `skip_to_tail`.
   - Secret & network hygiene: credentials **MUST** use `*_env` placeholders in `.ngpowers/.env.example`, **NEVER** literals in `config.yml`. Keep `workspace_isolation: worktree` and loopback-only `dashboard_host` (`127.0.0.1`) / `local_webhook_bind` unless explicitly authorized.
3. **Execution Strategy:**
   - `L1_register`: deterministic registration (0 tokens).
   - `L2_analyze`: built-in zero-dependency `builtin_analyzer` (`openai_compatible` for Ollama/vLLM/OpenAI or `anthropic`) producing `Recommendation Cards` with `<untrusted_event_payload>` isolation.
   - `L3_solve`: `ide_inbox` (Recommended — overnight RCA brief in `.ngpowers/inbox/`, morning worktree fix via `ngpowers-events-ops` `pick` when enabled). Note: `builtin_analyzer` and `custom_cli_cmd` create an isolated detached `git worktree` (in Git repos) and run rule/executor `repro_cmd` when configured (degrading to `DEGRADED_NO_REPRO` if `repro_cmd` is omitted while `require_repro_test: true`).
4. **Action Tier Matrix (`L1`..`L5`) & Production Guards:**
   - `untrusted` sources (`mail_imap`, default `custom_pipe`) **MUST** remain capped at `L2_analyze`.
   - `L3_solve` requires Repro-First TDD (`require_repro_test: true`).
   - `L4_deploy_nonprod` **MUST** define shell-free `deploy_cmd`, `verify_cmd`, and `rollback_cmd`.
   - `L5_deploy_prod` **MUST** define `deploy_cmd`, `verify_cmd`, `rollback_cmd`, `accountable_human`, and `canary_watch.window_sec >= 60`; **MUST NOT** enable `synthetic_tests` or `run_e2e_in_prod` (`NO SYNTHETIC IN PROD`). `verify_cmd` **MUST** use the passive allowlist (`http_get:<health_url>`, `kubectl rollout status|get|describe`, `helm status|history|list`, `docker inspect|ps|service ps|compose ps`, `systemctl is-active|status|show`, or read-only `curl`/`wget` GET/HEAD on passive health/version endpoints).
5. **Deduplication, Human Approval & Budget Caps:**
   - `events.dedup.rule_approval_policy` **MUST** remain `human_approve_only` (`SHADOW` rules require ReDoS + 0-collision proof before human approval).
   - `events.daemon.budgets`: `max_daily_cost_usd` (default `5.0`), `p0_reserve_pct: 0.30` (`0.0..0.8`), `max_llm_runs_per_hour` (default `10`), `hard_job_timeout_sec` (default `900`).
   - `events.daemon.quiet_hours`: `enabled`, `window` (`HH:MM-HH:MM`, default `23:00-08:00` UTC), `max_action_tier: L3_solve`; `pause_on_battery: true`.
6. **Apply & Mandatory Dry-Run Verification:**
   - Only **after** the user confirms decisions, run `ngpowers events init --dir .` (or write the validated `events:` block into `.ngpowers/config.yml` and empty `*_env` placeholders into `.ngpowers/.env.example`).
   - Run `ngpowers events validate --json` (**MUST** exit `0`) and `ngpowers events simulate --burst 1000 --json`.
   - Verify simulation fields: `burst_collapsed_groups == 1`, `injection_sanitized == true`, `doctor_zombies_caught >= 1`.
   - For non-blocking cockpit verification, run `ngpowers events dashboard --static` (plain `ngpowers events dashboard` runs a blocking foreground server on `127.0.0.1:8788`; pass `--no-browser` or `--port <PORT>` when launching interactively).

## 3. Edge Cases & Fail-Closed Handling

- If `events validate --json` exits `1`, or `events init` returns `validation_failed`: **STOP**, report exact `errors`, and **MUST NOT** run `ngpowers daemon start`.
- If any `events simulate` assertion fails: mark setup **FAILED**, report exact JSON fields, and do not proceed to daemon startup.
- If Ollama (`http://127.0.0.1:11434/api/tags`) is unreachable or required `*_env` variables are unset: warn, keep `shadow_mode: true` with `ide_inbox`, and **MUST NOT** ask the user to paste literal secrets into chat or YAML.
- If port `8788` is occupied: rerun with `--port <free_port>` or export via `--static`.

## 4. Output Contract & Scope Boundaries

- After an approved setup change, report: exact files modified (`.ngpowers/config.yml`, `.ngpowers/profile.yml`, `.ngpowers/.env.example`), `mode`, `shadow_mode`, configured source IDs and trust levels, `validate` and `simulate` verdicts, and the recommended next command (`ngpowers daemon run-once`, `ngpowers daemon start`, or `ngpowers events compile-ci`).
- **MUST NOT** modify OS autostart, weaken `workspace_isolation: worktree`, bind non-loopback hosts without explicit approval, or leave `chat_intake` / `mail_imap` unfiltered.
- Delegate Day-2 backlog triage, proposal review, `pick`, and routine `doctor` runs to `ngpowers-events-ops` (when enabled).
- Delegate general product or architecture clarification interviews to `ngpowers-grill-me` (when enabled).
