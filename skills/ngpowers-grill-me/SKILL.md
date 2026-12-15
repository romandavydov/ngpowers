---
name: ngpowers-grill-me
description: 'Run a targeted interactive interview to clarify business requirements, architectural trade-offs, or local project rules (CodeStyle/GitFlow). Triggers: grill me, clarify requirements.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Interactive Clarification Interview (Grill-Me Protocol)

Facilitates a focused developer/product interview to eliminate ambiguity in requirements, architecture, or team conventions. Always ask questions in the user's language.

---

## 1. When to Trigger

1. **Onboarding (`/ngpowers-bootstrap` when enabled):** Clarify missing repo topology, commit format, branching strategy, or `CODESTYLE.md`.
2. **AI-PSLC Runtime Onboarding (`ngpowers pslc onboard` / `/ngpowers-bootstrap` when enabled):** Resolve ambiguous runtime stacks (e.g., both Kubernetes and Docker Compose present), confirm `namespace`/`stack`/`compose_file` and `org_mode` (`solo` vs `small_team`), or decide for local-only/CLI/library projects whether to stay `pdlc`-only vs enable `pslc.runtime.mode: release_artifact`.
3. **Phase 0 (`/ngpowers-purpose`):** Resolve ambiguous business goals and User Stories.
4. **Phase 1 (`/ngpowers-design` when enabled by profile):** Align architectural trade-offs (REST vs gRPC, DB choice, caching strategy).

---

## 2. Question Standards

- **Count:** 3 to 8 questions per session.
- **Format:**
  - **Concrete & choice-based:** Provide explicit options (A/B/C) whenever possible, with a recommended default.
  - **No obvious questions:** You MUST NOT ask anything already discoverable from the codebase or `git log`.
- **Example (Russian user):**
  > *"В проекте не найден файл `CODESTYLE.md`. Какой формат именования коммитов принят у вас в команде?*
  > 1. `PROJ-123: Описание на русском` (Ticket-prefixed)
  > 2. `feat(scope): Description in English` (Conventional Commits)"

---

## 3. Recording Outcomes

Persist decisions into:
- Project rules: `.ngpowers/config.yml` and `CODESTYLE.md`.
- Business requirements: `<active_dir>/<feature_id>_<short_desc>/purpose.md` (path from `.ngpowers/config.yml`, written in Russian).
