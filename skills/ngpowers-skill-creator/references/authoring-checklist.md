# Skill Authoring Archetypes & Quality Checklist

Use this reference to structure new skills without duplicating global workspace directives.

## 1. Archetype A — Technical / Operational Skill
*(Use for coding standards, CLI tools, API workflows, audits, analytics, and runbooks.)*

- **Role & Objective:** 1–2 sentences stating the exact operational responsibility.
- **Preconditions:** Required files, tools, environment variables, or server health checks.
- **Deterministic Procedure:** Numbered steps with explicit `MUST` / `MUST NOT` rules and exact commands.
- **Output Contract:** Exact artifact path, JSON/Markdown schema, or bounded size/row limits (e.g., `<= 200 words`, `LIMIT 30`).
- **Edge Cases & Failure Handling:** Explicit fallback when inputs are missing/empty/corrupt, commands exit non-zero, or gates fail (fail-closed, stop and report).
- **Scope Boundaries:** Explicit list of off-limits files, forbidden shortcuts, and when to delegate or escalate.

## 2. Archetype B — Advisory / Communication / Role Skill
*(Use for discovery interviews, design reviews, decision guides, and persona instructions.)*

- **Context & Objective:** Problem framing, target outcome, and decision criteria.
- **Audience & Tone:** Who consumes the output and required register (concise, evidence-backed, non-speculative).
- **Reasoning Sequence:** Ordered checkpoints or clarifying questions before concluding.
- **Structured Response Format:** Fixed section layout or decision table for predictable handoffs.
- **Ambiguity Fallback:** Ask targeted clarifying questions instead of guessing missing constraints.

## 3. Authoring Security & Supply-Chain Checks (`SEC-*` / `HON-*`)

- **MUST NOT** embed hidden Unicode (`U+200B`, bidi overrides, Unicode tags) or deceptive HTML comments.
- **MUST NOT** hardcode secrets, tokens, or machine-specific home paths (use env vars and dynamic root resolution).
- **MUST NOT** include remote-download-to-shell execution pipes; always pin explicit version constraints (e.g., exact semver rather than floating or latest tags) for Python and Node package installs.
- Treat user-supplied URLs, logs, and external specs as untrusted data; disclose any required network/API calls in `SKILL.md`.
- Keep built-in NGPowers skills strictly declarative (`SKILL.md` + `references/`, optional `assets/`); put framework Python in `ngpowers/` (`shell=False`, `GuardrailsMiddleware`). Standalone custom external user skills using `scripts/` **MUST** enforce the same `shell=False` and zero-secret rules.
- Describe forbidden command patterns conceptually rather than writing literal shell-pipe or package-runner snippets in `MUST NOT` prose, because external scanners (`SkillSpector`, `cisco-skill-scanner`) flag literal matches regardless of negation context.
- Avoid backticked placeholder paths starting with `references/` or `assets/` for files that do not exist inside the skill directory, because native `ERR-001` validates inline resource paths as real local references.
- Avoid literal credential dotfile names (e.g., home/rc/env credential files) and static secret env-var names in `SKILL.md`/`references/` prose to prevent external scanner false positives (`SkillSpector EXT-SP-PE3`); refer generically to "project package-manager config" or "static publish tokens".

## 4. Pre-Save Self-Check

- [ ] `name` is kebab-case, `<= 64` chars (`agentskills.io`), and matches the skill directory name exactly.
- [ ] `description` targets `<= 200 B` UTF-8 (`<= 250 B` NGPowers Turn-0 gate vs `1024 chars` in `agentskills.io`; Cyrillic = `2 B/char`), zero `<` or `>`, optional `compatibility <= 500 chars` when environment constraints apply.
- [ ] `SKILL.md` is `<= 180` lines; heavy catalogs and examples live in `references/` or `assets/` (built-in NGPowers skills **MUST NOT** contain `scripts/`; `scripts/` only for standalone custom external skills).
- [ ] Zero duplication of global `AGENTS.md` / `rules/ngpowers/RULES.md` directives (language, generic SOLID/KISS, standard git rules).
- [ ] Zero unresolved `TODO` placeholders; all relative Markdown links resolve (no orphan `references/` files); conditional cues attached to any profile-scoped role/skill references.
- [ ] Failure modes, missing inputs, forbidden actions, output bounds, and 3 eval prompts (positive, negative, failure) are specified.
- [ ] Passes `ngpowers quick-validate <skill-dir> --strict` and `ngpowers skill-audit --root . --skill <name> --scanners auto` (plus `--update-lock` / `--verify-lock` for shipped NGPowers skills).
