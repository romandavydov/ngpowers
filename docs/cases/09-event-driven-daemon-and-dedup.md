[English](09-event-driven-daemon-and-dedup.md) | [Русский](09-event-driven-daemon-and-dedup.ru.md)

# Case 9: Modular `ngpowers-events` (Tier 2 Daemon, Built-in Analyzer, Dashboard, Smart Dedup & Event Doctor)

**Context:** A developer or team on a large project wants to feed live streams into their local workspace (file/Docker/K8s/Loki/OpenSearch/Elasticsearch/PVS proxy & `bsearch` logs, Sentry issues, Prometheus/Grafana/Alertmanager/Datadog/Zabbix alerts & metrics, IMAP mail, GitHub issues, or a `custom_pipe` script). This avoids alert fatigue from log storms of `100500` identical `ERROR` lines, runs **without external CLI agent sprawl**, and triages proposals in a local dashboard.

**Key property:** The `events` addon is completely **orthogonal** to `pdlc`, `pslc`, and `e2e` — toggled with one command cleanly and **without touching OS autostart**.

---

## Step 1. Enable the Addon & Run `grill-me` Setup

```bash
# Attach the addon on top of any active preset (pdlc-lite, pdlc-standard, pslc-*, e2e-*)
ngpowers reconfigure --dir . --events on --env cursor antigravity

# Launch the 7-step interactive wizard with auto-detection, Release-Visibility Audit, and Dry-Run simulation
ngpowers events init --dir .
```

What `ngpowers events init` automates:
1. Checks local `Ollama`, environment variables, and runs a **Release-Visibility Audit** (opening a PDLC `observability_gap` proposal if the service lacks `commit_sha`/`version` in logs and `/healthz`).
2. Starts safely in **`shadow_mode: true`** (3–7 days of zero external mutations while populating the dashboard).
3. Sets `wake_policy: auto_respawn_on_ide` (recovers cleanly on IDE launch after reboot **without OS autostart entries**).
4. Generates a validated `events:` block in `.ngpowers/config.yml` and a secret-free `.ngpowers/.env.example`.
5. Executes a dry-run simulation (`ngpowers events simulate --burst 1000`), verifying 1000 bursts collapse into 1 group, prompt injection is blocked, and Doctor catches a Post-Deploy Zombie.

---

## Step 2. Start the Daemon & Triage the Morning Dashboard

```bash
# Single deterministic reconciliation tick for verification
ngpowers daemon run-once

# Or launch the background Tier 2 daemon
ngpowers daemon start

# Open the secured local Web Cockpit (127.0.0.1:8788, 256-bit session token + CSRF/DNS-Rebinding shield)
ngpowers events dashboard

# Or export a standalone static HTML report without opening a port
ngpowers events dashboard --static
```

Inside the Dashboard or via `ngpowers events review` / `ngpowers events proposals` (and `ngpowers://events/inbox` when `mcp_mode: resources|bridge`):
* **Backlog (Inbox):** prioritized group queue (reserving **30% of LLM budget strictly for P0/CRITICAL**), burst collapse ratio, and deploy lifecycle state (`FIX_MERGED_PENDING_DEPLOY`, `DEPLOYED_AWAITING_NATURAL_TRAFFIC`, `FIX_ROLLED_BACK`). Link merged fixes via `ngpowers events link <GRP-ID> --commit <SHA>` for Release-Aware suppression.
* **Agent Proposals (HITL):** recommendations from `builtin_analyzer` — suggested group status, `SHADOW` dedup rules (checked by ReDoS filter and `0 collisions` against history), and PDLC tasks. Every decision (`Approve` / `Override` / `Reject`) records into `proposal_feedback` to calibrate future suggestions.
* **Doctor & Sources:** zero-write `ngpowers events doctor --dry-run` (or persisting `ngpowers events doctor`) covering all 6 core checks (Post-Deploy Zombie, Stale Pending Deploy, Bucket Entropy against over-dedup, Volume Spike, Flapping, Connector Dead-Man's Switch) plus Release-Visibility Auto-Audit.

---

## Step 3. Strict Deploy Rules (`L4`/`L5`) & Emergency Stop

* For `L4_deploy_nonprod` and `L5_deploy_prod`, `ngpowers events validate` **fails closed** unless `deploy_cmd`, `verify_cmd`, and `rollback_cmd` exist (plus `accountable_human` and `canary_watch` for `L5`).
* **`NO SYNTHETIC IN PROD`:** `L5_deploy_prod` permits only passive readiness checks (`kubectl rollout status`, `docker inspect`, `systemctl is-active`, read-only `GET /healthz|/version`) and passive live-traffic observation. Synthetic `pytest`/`playwright`/`k6`/`curl -X POST` probes are blocked.
* **Emergency stop:** click **EMERGENCY KILL-SWITCH** in the dashboard header, run `ngpowers acp revoke --scope all`, run `ngpowers daemon stop` (persists `desired_state = STOPPED` so `auto_respawn_on_ide` stays stopped), or create `.ngpowers/STOP_DAEMON`.
* **Optional 24/7 server unit:** `ngpowers daemon print-service-template --target docker` prints a container unit to `stdout` without modifying OS system files.
