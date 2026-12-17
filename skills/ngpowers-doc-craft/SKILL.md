---
name: ngpowers-doc-craft
description: 'Eliminate AI slop and enforce concise, verifiable RU/EN project docs (purpose, prd, task, walkthrough, specs, README). Triggers: anti-slop, deslop, нейрослоп, почисти текст.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# NGPowers Doc Craft (`ngpowers-doc-craft`)

Audit and refine RU/EN project documentation and engineering artifacts (`purpose.md`, `prd.md`, `task.md`, `walkthrough.md`, `service_spec.md`, `epic_decomposition.md`, `subtask_spec.md`, `postmortem.md`, `micro_adr.md`, `README.md`, `README.ru.md`, `SKILL.md`) to remove AI slop, calques, канцелярит, and vague claims while preserving Ground Truth facts and 1-to-1 bilingual EN/RU parity.

## Modes

- **`audit` (default on review/check requests):** Run the linter and 5-axis rubric, report exact `line:category` findings and score, and **MUST NOT** modify any files.
- **`rewrite` (when authoring or cleaning docs):**
  1. **Pass 1 (De-slop & Sharpen):** Strip filler openers, calques, канцелярит, binary contrasts, and hollow conclusions; replace vague qualifiers with concrete facts/metrics; vary sentence cadence.
  2. **Pass 2 (Fact-Safety & Ground Truth Check):** Verify zero dropped numbers, dates, `file:///` links, constraints, or mandatory sections; re-run the linter.

## Deterministic Procedure

1. Run the deterministic linter (and bilingual EN/RU parity check when editing `README*` or `docs/`):
   ```bash
   ngpowers check-doc-slop --file <path>
   ngpowers check-doc-slop --parity --json
   ```
2. Load matching references on demand:
   - RU or mixed RU/EN artifacts -> [references/slop-patterns-ru.md](./references/slop-patterns-ru.md)
   - EN docs (`SKILL.md`, `README.md`, `docs/*.md`, `postmortem.md`) -> [references/slop-patterns-en.md](./references/slop-patterns-en.md)
   - Artifact section & bilingual parity contracts -> [references/artifact-profiles.md](./references/artifact-profiles.md)
3. Score the draft on the 5-axis rubric in [references/scoring-rubric.md](./references/scoring-rubric.md) (max `50`).
4. If rubric score `< 35/50` or `slop_score > 25`, apply a surgical rewrite (Pass 1 -> Pass 2) and re-run `ngpowers check-doc-slop --file <path>` until clean (`<= 15` target, `<= 25` max).

## Protect-List Seam & Guardrails

- **MUST NOT** modify fenced code blocks, inline code, `file:///` links, Mermaid diagrams, JSON/YAML/SQL/Protobuf schemas, `[ADDED]`/`[MODIFIED]`/`[REMOVED]` delta lines, `[SCN-*]` IDs, RFC-2119 keywords (`MUST`/`MUST NOT`), numbers, dates, or domain identifiers.
- **MUST NOT** invent metrics or facts to replace unmeasured weasel words; ask the user or insert an explicit `TODO(metric):` marker when data is missing.
- **MUST NOT** delete required template headings enforced by `validate-purpose`, `validate-prd`, `validate-plan`, or `validate-verify`.

## Edge Cases & Failure Handling

- **Missing, empty, or binary file:** Fail-closed; report exact file path error and stop without writing.
- **Mixed-language document:** Apply RU prose rules to Russian text while protecting EN code symbols, API paths, and identifiers.
- **Linter non-zero exit in `strict` mode:** Surface failing categories and top line numbers; fix prose before closing the phase gate.

## Output Contract (`audit` mode)

Return a bounded report (`<= 25` lines):
- File, detected language/profile, `slop_score`, `grade`, and 5-axis rubric total (`X/50`).
- Top findings (`line:category — matched phrase -> suggested fix`).
- Clear verdict (`clean` / `advisory` / `rewrite required`) and next command.
