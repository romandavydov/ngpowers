---
name: ngpowers-events-setup
description: 'Interactive setup guide for the ngpowers-events addon (daemon, data streams, trust boundaries, ide_inbox, L1-L5 gates, deduplication, and Doctor). Triggers: events init, setup events.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Event-Driven Automation Setup Guide (Grill-Me Protocol)

Guides the developer through configuring the optional `ngpowers-events` addon safely and modularly on top of any NGPowers preset (`pdlc-*`, `pslc-*`, `e2e-*`). Always converse in the user's language.

---

## 1. Pre-Flight Auto-Detection (Do Not Ask What Is Discoverable)

Run `ngpowers events doctor --json` or `ngpowers events init --non-interactive --json` inspection first to detect:
1. Local LLM availability (`http://127.0.0.1:11434/v1` Ollama / configured ENV keys).
2. Repository orchestrators and CI files (`.github/workflows`, `.gitlab-ci.yml`, Docker, Kubernetes).
3. **Release-Visibility Audit:** check whether project services publish `commit_sha` / `version` in structured logs or `/healthz` (`/version`). If missing, immediately surface the auto-generated PDLC `observability_gap` proposal so Event Doctor can upgrade from `timestamp_fallback` to `exact_sha`.

---

## 2. Targeted Grill-Me Interview (6 Decisions)

Ask concise, choice-based questions with recommended defaults:

1. **Topology & Reboot Wake Policy (Zero-Autostart):**
   - Topology: `daemon` (Tier 2 local/team reconciliation loop), `hooks`, or `ci` (Tier 1 GitHub/GitLab Safe Outputs).
   - Reboot self-heal without touching OS autostart: `auto_respawn_on_ide` (Recommended), `notify_only`, or `manual`.
   - Recommend starting in **`shadow_mode: true`** for 3–7 days (0 external mutations while reviewing dashboard precision).
2. **Pull-First Ingress Streams & Trust Boundaries:**
   - Choose sources: `log_stream` (file tail / docker / kubectl / loki / elasticsearch), `metrics_alert` (prometheus / grafana / alertmanager), `mail_imap` (strictly `untrusted`), `tracker_git` (github polling), `chat_intake`, `local_inbox` (`.ngpowers/inbox_drop/`), `custom_pipe` (any script emitting NDJSON), or `internal_bus`.
   - Confirm `catchup_mode` after laptop sleep (`batch_digest` recommended, `bounded_replay`, or `skip_to_tail`).
   - Enforce secret hygiene: credentials MUST use `*_env` variables in `.ngpowers/.env.example`, NEVER literals in `config.yml`.
3. **Execution Strategy (No CLI Zoo Required):**
   - `L1_register`: deterministic (0 tokens).
   - `L2_analyze`: built-in zero-dependency `builtin_analyzer` (OpenAI-compatible / Ollama / Anthropic HTTP) producing `Recommendation Cards`.
   - `L3_solve`: `ide_inbox` (Recommended — overnight deterministic + RCA triage, morning 1-click solve in IDE), `builtin_analyzer` (bounded patch in worktree), or optional single `custom_cli_cmd` slot.
4. **Action Tier Matrix (`L1`..`L5`) & Strict Production Guards:**
   - `untrusted` sources (such as email) are hard-capped at `L2_analyze`.
   - `L3_solve` requires Repro-First TDD (`require_repro_test: true`) inside an isolated `git worktree`.
   - `L4_deploy_nonprod` requires `deploy_cmd`, `verify_cmd`, `rollback_cmd`.
   - `L5_deploy_prod` requires `deploy_cmd`, `verify_cmd`, `rollback_cmd`, `accountable_human`, and `canary_watch` (`>= 60s`), and **strictly bans synthetic tests / mutating probes in prod** (`NO SYNTHETIC IN PROD`: passive deploy readiness + passive live-traffic observation only).
5. **Deduplication, Human Approval & Budget Caps:**
   - `rule_approval_policy: human_approve_only` (agent proposes `SHADOW` rules with ReDoS + 0-collision proof; human approves in dashboard/CLI).
   - Daily USD budget with **30% P0 reserve** (`p0_reserve_pct: 0.30`) and `quiet_hours` ceiling (`max_action_tier: L3_solve`).
6. **Mandatory Final Dry-Run Verification:**
   - Run `ngpowers events validate --json` and `ngpowers events simulate --burst 1000 --json`.
   - Confirm: 1 000 errors collapsed into 1 group, prompt injection sanitized, Post-Deploy Zombie caught by Doctor, and open the local dashboard (`ngpowers events dashboard`) to verify controls.
