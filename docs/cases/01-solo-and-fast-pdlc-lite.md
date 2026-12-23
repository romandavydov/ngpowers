[English](01-solo-and-fast-pdlc-lite.md) | [Русский](01-solo-and-fast-pdlc-lite.ru.md)

# Case 1 (Partial PDLC): Solo Dev, `pdlc-lite`, `Intent-Lite`, Fast Track & Hotfix

**Team context:** 1–3 developers maintaining a small SaaS service (`billing-api` in Python/TypeScript). A five-document ceremony per edit is excessive, yet the team needs isolated worktrees, automatic syntax/secret checks, and emergency hotfix postmortems.

**Selected preset:** `pdlc-lite` (`11` default skills with `include_admin_skills: false`, or `15` with `include_admin_skills: true`; MCP 2.0 mode `off` by default — pure CLI-First, or optional `resources` / `bridge`).

---

## Step 1. Install Only the Lean Minimum

```bash
cd billing-api
ngpowers install --dir . --preset pdlc-lite --env cursor --non-interactive
ngpowers doctor --json
```

The installer mounts only the `11` core lightweight skills (`ngpowers-agent-team`, `ngpowers-coder`, `ngpowers-doc-craft`, `ngpowers-git`, `ngpowers-grill-me`, `ngpowers-learn`, `ngpowers-purpose`, `ngpowers-run`, `ngpowers-security-ciso`, `ngpowers-verify`, `ngpowers-worktrees`), keeps rare `admin` skills (`ngpowers-bootstrap`, `ngpowers-diagnostics`, etc.) hidden (`include_admin_skills: false`) to preserve Turn-0 budget, omits strict enterprise and AI-PSLC overhead, and writes `.ngpowers/profile.yml` plus the managed `.gitignore` block (`mcp_mode: off`).

---

## Step 2. Fast Hypothesis via `Intent-Lite`

Instead of a 7-section `prd.md`, a new product hypothesis uses the compact [templates/intent_lite.md](../../templates/intent_lite.md) template with YAML frontmatter (`type: intent_lite`, `outcome_verified: false`):

```bash
# Validate intent_lite.md prior to coding
ngpowers validate-purpose --file docs/active/INTENT-12/intent_lite.md
```

---

## Step 3. Atomic Micro-Edits via `Fast Track` (`--action start | close`)

Fix a VAT rounding formula in one file without switching branches in your main checkout:

```bash
# 1. Start: creates branch & worktree under .ngpowers/workspaces/, records track=fast_track
#    (in polyrepo workspaces pass --repo-dir <comp> or let it infer the repo from --file)
ngpowers fast-track --action start --desc "round vat calculation to cents" --file app/vat.py --task FAST-12 --json

# 2. Edit .ngpowers/workspaces/FAST-12_.../app/vat.py and run fast local lint
ngpowers fast-lint .ngpowers/workspaces/FAST-12_round-vat-calculation-to-cents/app/vat.py

# 3. Close: only --task FAST-12 is needed.
#    Runs py_compile/gofmt, strips __pycache__, commits, merges to main/master, and removes worktree cleanly
ngpowers fast-track --action close --task FAST-12 --json
```

**Outcomes in this workflow:**
* The main working directory stays clean during quick experiments.
* Empty `fast-track` runs or broken Python syntax (`py_compile`) fail closed before merge.
* Custom `--task` IDs keep `track=fast_track` in `state.db` so closing skips `purpose.md`/`prd.md` requirements.

---

## Step 4. Emergency Production Fix via `Hotfix` + Auto-Postmortem

A webhook verifier broke in production; patch fast without losing root-cause history:

```bash
# 1. Isolated hotfix worktree
ngpowers hotfix --action start --desc "fix webhook hmac verification" --task HOTFIX-9 --json

# 2. Close hotfix with mandatory verification test command
ngpowers hotfix --action close --task HOTFIX-9 --test-cmd "python -m unittest tests/test_webhook.py" --root-cause "Hex digest case mismatch" --resolution "Use hmac.compare_digest on lowercased digest" --json
```

On `--action close`, NGPowers:
1. Executes `--test-cmd` inside the worktree (aborts merge if tests fail).
2. Merges the fix into the target branch and tears down the worktree.
3. Creates `docs/archive/YYYY/QX/HOTFIX-9_postmortem/postmortem.md` with root cause and resolution.
4. Emits an `OpsFeedbackEvent` so the incident carries forward into future regression specs.

---

## Team Takeaway

* Minimal documentation overhead (no mandatory C4 PRD for minor fixes).
* Zero commit noise from temporary artifacts (`__pycache__`, `.ngpowers_task.json`).
* Scaling up to full PDLC later takes one command: `ngpowers reconfigure --dir . --preset pdlc-standard`.
