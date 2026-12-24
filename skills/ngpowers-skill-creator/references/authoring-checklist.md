# Skill Authoring Archetypes & Quality Checklist

Use this reference to structure new skills cleanly without duplicating global workspace directives.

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

## 3. Pre-Save Self-Check
- [ ] `name` is kebab-case; `description` targets `<= 200` bytes (validator warns `> 250` bytes) with zero `<` or `>` characters.
- [ ] `SKILL.md` is `<= 180` lines; heavy catalogs and examples live in `references/` (built-in NGPowers skills stay declarative with executable logic in `ngpowers/`; `scripts/` is allowed only for standalone custom external user skills).
- [ ] Zero duplication of global `AGENTS.md` / `RULES.md` directives (language, generic SOLID/KISS, standard git rules).
- [ ] Failure modes, missing inputs, and forbidden actions are explicitly specified.
- [ ] Output format and bounds are unambiguous.
- [ ] Passes `ngpowers quick-validate <skill-dir> --strict`.
