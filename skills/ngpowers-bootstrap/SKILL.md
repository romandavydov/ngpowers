---
name: ngpowers-bootstrap
description: 'Initialize NGPowers in any repo: zero-touch codebase scan, topology interview, parallel spec generation, config.yml, CODESTYLE.md, and Git hooks. Triggers: bootstrap, init ngpowers.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Project Bootstrap

Initializes NGPowers in a single service, library, monorepo, or multi-repo workspace.

---

## Pipeline

1. **Zero-Touch Detection & Auto-Scan:**
   - Follow inspection heuristics, template matrix, and Fan-Out protocol in [bootstrap-deep-scan.md](references/bootstrap-deep-scan.md).
   - Scan repo layout (entrypoints in `cmd/*`, `services/*`, `apps/*`; test/E2E suites in `tests/`, `e2e/`, `playwright.config.*`) and inspect Git history (root and child repos in multi-repo) to auto-detect `target_branch` (`main`, `master`, `develop`, etc.) and commit format.
   - Run `ngpowers detect-tracker --json` to auto-detect issue tracker keys, multi-repo/monorepo tracker boundaries (`local_ephemeral | external_single | polyrepo_per_component | monorepo_multi_tracker | hybrid`), and suggested prefixes.
   - If `lifecycle_scope` is `pslc` or `e2e`, run `ngpowers pslc detect-runtime --json` to detect the runtime topology (`kubernetes`, `docker_swarm`, `docker_compose`, `systemd`, `release_artifact`, or `local_dev`), deploy/CI scripts, stateful protected processes, and operational docs.

2. **Topology Confirmation & Bootstrap Interview:**
   - Ask the user in their language (via [ngpowers-grill-me](../ngpowers-grill-me/SKILL.md) or direct dialog):
     1. **Generate live specs now?**
        - `Yes` (Recommended) — spawn subagents for deep codebase audit and live SDD 2.0 specs (in `profile.language`, English by default).
        - `No` — create `.ngpowers/config.yml`, rules, and Git hooks only (defer spec generation).
     2. **Spec granularity (if generating):**
        - `Capability-based` (Recommended) — split into `<service>/specs/<capability>.spec.md` per [specs_topology.md](../../templates/specs_topology.md).
        - `Service-monolith` — single `service_spec.md` per service.
     3. **Spec topology (Monorepo / Multi-Service):**
        - `Co-located` (Recommended) — specs next to service code (`services/<service>/specs/`) + root master index.
        - `Centralized` — shared `specs/<service>/` directory.
     4. **Git target branch (`git.target_branch`), Issue Tracker (`tracker.*`), & testing tiers (`verify.testing_tiers`):**
        - Present auto-detected `target_branch` (or per-repo branches) and the output of `ngpowers detect-tracker --json`.
        - Confirm the detected tracker topology (`external_single`, `polyrepo_per_component`, `monorepo_multi_tracker`, `hybrid`, or `local_ephemeral`) and per-component `tracker_prefix` overrides (if multi-repo or monorepo with multiple trackers).
        - If no external tracker was detected (`local_ephemeral`), ask the user to confirm: (a) default prefix **`NGP` (Recommended)** vs project abbreviation (`<ABBR>`) vs custom prefix, and (b) `tracker.commit_id_policy` (`optional` vs `required` vs `none` — whether `NGP-N` appears in Git commits/branches or stays internal to NGPowers).
        - If API E2E or Playwright UI E2E suites were detected (including UI E2E co-located inside a frontend project, e.g. via `playwright.config.*` or `@playwright/test` in `package.json`, or reported by `ngpowers doctor --qa --json`), verify the exact `path` and `command` with the user before recording `.ngpowers/config.yml` (`verify.testing_tiers.<tier>` supports in-repo paths, relative sibling paths like `../qa-e2e`, or absolute paths; never treat a unit-only Vitest/Jest frontend folder as `ui_e2e` unless it also contains UI E2E dependencies).
        - If E2E suites were NOT found, explicitly ask if they exist in an external directory or sibling repo and record `path`/`command` if enabled. **If absent, set `enabled: false` in `verify.testing_tiers` and MUST NOT fabricate non-existent E2E tests or commands.**
     5. **Task docs path (`docs/` vs `.ngpowers/docs/`) & Git mode (`local` vs `separate_repo`).**
     6. **AI-PSLC Runtime & Readiness (if `lifecycle_scope` is `pslc` or `e2e`):**
        - Confirm auto-detected `pslc.runtime.mode`, target (`namespace` / `stack` / `compose_file`), and `profile.org_mode` (`solo` | `small_team` | `platform_enabling`).
        - If `detect-runtime` reports `recommend_pdlc_only: true` (local-only / CLI / library with no deploy runtime), ask whether to switch to `pdlc`-only (`ngpowers reconfigure --preset pdlc-standard`) or use `pslc.runtime.mode: release_artifact`.
     7. **Product Owner Context & Observability (if `lifecycle_scope` is `pdlc` or `e2e` and `pdlc_subscope` is `all` or `discovery`):**
        - Run `ngpowers backlog setup --detect-only --json` to auto-detect observability hints (Prometheus, Grafana, Loki, OpenSearch/Kibana/PVS, Sentry, ClickHouse, Alertmanager, Datadog, PostHog, Zabbix, Tempo/Jaeger) and check `docs/product/product_context.md`.
        - Explicitly ask whether to initialize `docs/product/product_context.md` (with a draft North Star & Anti-Goals inferred from the repo) and whether the user wants to connect read-only observability stacks (e.g. **Prometheus / Grafana / Loki / OpenSearch / Sentry / ClickHouse / ...**, or skip and work locally on code, `state.db`, PSLC, and `docs/signals/`).
   - Confirm the detected list of services/components.

3. **Parallel Component Audit (Fan-Out Subagents):**
   - *Skip if step 2 chose not to generate specs.*
   - Spawn subagents via `invoke_subagent` in parallel batches of up to 5 components per turn.
   - Each subagent recursively traverses `<service_path>`, inspects shared workspace packages (`pkg/*`, `internal/common/*`), generates `<service_path>/service_spec.md` (in `profile.language`, English by default), and — if `Capability-based` — creates `<service_path>/specs/<capability>.spec.md` using [templates/capability_spec.md](../../templates/capability_spec.md).
   - Each subagent returns the factual JSON contract (stack, capabilities, dependencies, build/lint/test commands).

4. **Aggregation & Visual Graph (Fan-In):**
   - Parent generates root `service_spec.md` (in `profile.language`, English by default, based on `templates/workspace_master_spec.md`) with a **Mermaid architecture diagram** linking services and databases (if specs were generated).
   - Parent writes `.ngpowers/config.yml` with exact topology (`specs.topology`, `specs.granularity`), doc paths, and verified build/test commands.

5. **Rules, Hooks & AI-PSLC / Product Owner Day 0 Onboarding:**
   - Non-destructively enrich `rules/ngpowers/RULES.md` and install pre-commit/post-checkout/post-merge hooks (`ngpowers setup-hooks` + `ngpowers hydrate-state` for `state.db` sync).
   - If Product Owner context or Observability was confirmed in Step 2.7, run `ngpowers backlog setup ... --json` to create `docs/product/product_context.md`, `docs/signals/`, and persist `observability:` into `.ngpowers/config.yml`.
   - If `lifecycle_scope` is `pslc` or `e2e`:
     - Run `ngpowers pslc onboard --apply --json` to populate safe read-only `local_commands`, generate runtime-tailored custom runbooks and service passports, seed `.ngpowers/knowledge/seed.yml`, and verify `ngpowers service sync` + ORR.
     - Semantically refine 3–8 project-specific operational cards (deploy invariants, stateful protection, alert routing, rebuild matrix) in `.ngpowers/knowledge/seed.yml` from `AGENTS.md`, `service_spec.md`, and policies, then run `ngpowers knowledge sync --json`.
     - If deploy scripts or CI workflows were detected, propose an **opt-in** Day 1 gate patch using `templates/ci/` (`ngpowers change pre-deploy` / `post-deploy`) — never auto-mutate production deploy pipelines without explicit approval.

6. **Executive Summary:**
   - Present a concise report with an interactive component tree starting from the root master index and (for `pslc`/`e2e`) the `ngpowers pslc doctor --json` readiness summary.
