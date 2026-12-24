# Scoring Rubric & Deterministic Slop Score

Combine the automated `ngpowers check-doc-slop` score with the 5-axis editorial rubric.

## 1. 5-Axis Editorial Rubric (1–10 per axis, Total `/50`)

| Axis | 1–3 (Poor / Slop) | 4–7 (Acceptable) | 8–10 (Crisp Engineering Prose) |
| :--- | :--- | :--- | :--- |
| **Directness** | Throat-clearing openers, meta-commentary, buried thesis | Clear topic sentence after brief intro | Opens directly with problem, decision, or change |
| **Density** | Канцелярит, redundant adverbs, filler clauses | Minor padding; mostly clear | Every sentence carries a fact, constraint, or action |
| **Verifiability** | Weasel words (`fast`, `максимально эффективно`) without metrics | Partial metrics or file links | Claims backed by numbers, units, commands, or `file:///` links |
| **Rhythm & Scanability** | Uniform sentence lengths, >40-word walls, emoji/bold bullet spam | Readable headings, occasional long sentence | Varied cadence (short + medium), scannable tables/lists |
| **Engineering Voice** | Chatbot tone, binary contrasts, hollow summary | Neutral, functional tone | Precise domain vocabulary; respects reader's time |

- **Rewrite Threshold:** Total score `< 35/50` **OR** any single axis `<= 4` -> execute Pass 1 + Pass 2 rewrite (max 2 passes).

## 2. Deterministic `Slop Score` (`0–100`, lower is better)

Computed by `ngpowers check-doc-slop` across masked prose (code blocks, inline code, link URLs, frontmatter, and Mermaid excluded):

| Range | Grade | Action |
| :--- | :--- | :--- |
| `0–15` | `clean` | Ready for phase gate / commit (**hard gate** for `README*`/`docs/` via `--parity`) |
| `16–25` | `advisory` | Minor tells; allowed for PDLC artifacts under default `max_score: 25`, blocked by `--parity` |
| `26–50` | `rewrite_recommended` | Exceeds default `max_score: 25`; rewrite flagged lines |
| `51–100` | `heavy_slop` | High concentration of AI clichés/канцелярит; full Pass 1–2 edit required |

### Category Weights & Normalization

- `ru_calque` (`+5`), `en_buzzword` (`+5`), `en_filler` (`+5`), `binary_contrast` (`+6`), `ru_bureaucracy` (`+4`), `weasel_words` (`+3` when line has no metric/unit), `structural_slop` (`+3` to `+8` per tell: emoji headings/bullets, em-dash overuse, bold bullet walls, hollow conclusion, >40/45-word sentences, flat sentence burstiness, unfilled `TODO`/`TBD` placeholders).
- **Normalization & Caps:** For documents exceeding `1500` prose words, lexical points scale down by `1500 / total_prose_words`. Structural penalties are capped per rule (`emoji <= 15`, `long sentences <= 9`, `placeholders <= 15`).
