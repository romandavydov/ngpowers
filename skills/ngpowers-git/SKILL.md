---
name: ngpowers-git
description: 'Dynamic Git workflow, one-commit-per-SDLC-gate policy, Hotfix/Fast-Track protocols, branch integration, and Pre-Archival Safety Gate. Triggers: git commit, branch, merge, hotfix.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Dynamic Git Workflow & Phase-Gate Commit Policy

Enforces project-specific Git conventions read from `.ngpowers/config.yml` for all commits, branches, and merges.

---

## 1. Read Git & Worktree Configuration

Inspect `.ngpowers/config.yml` (if present) before any Git operation:
- **Mandatory Git Worktrees:** All feature branches MUST be created via `ngpowers worktree spawn <branch_name>`. Direct code edits in the main repository working tree are forbidden.
- **Target Branch (`git.mainBranch` / `git.target_branch`):** Resolve base/merge branch (e.g., `master`, `main`, `develop`).
- **Branch Naming (`git.branchPattern` / `git.branch_template`):**
  - Default (Ticket-prefixed): `{issueKey}_{shortDescription}` / `TRACKER-ID_short_description` (e.g., `PROJ-123_user_validation_fix`, `TASK-987_add_order_events`).
  - Conventional/Feature-prefixed: `feature/{shortDescription}` or `fix/{shortDescription}`.
- **Commit Format (`git.commitPattern` / `git.commit_template`):**
  - Default: `{issueKey}: Concise description in project language (English by default)`.
  - Conventional Commits: `feat({scope}): Concise description`.
  - Override via `CODESTYLE.md` or `profile.language` in `.ngpowers/config.yml`.

---

## 2. Commit Format & One-Commit-Per-Gate Policy

Format every commit (phase docs `purpose`, `prd`, `tasks`, `walkthrough`, and code) per project config:
- **Default format:** `TRACKER-ID: Concise summary of changes` (match `profile.language` / `CODESTYLE.md`; English by default)
  - Example: `JIRA-123: Add client-side email validation`
  - Example: `TASK-987: Refactor event broker client`

### One Commit per Completed SDLC Gate
Make exactly one commit per passed phase gate for clean history and rollback:
1. **Phase 0 Commit:** Stage and commit `purpose.md` after business goal approval.
2. **Phase 1 Commit:** Stage and commit `prd.md` and API contracts after architecture approval.
3. **Phase 2 Commit:** Stage and commit `task.md` after checklist creation.
4. **Phase 3 Commit:** Stage and commit source code changes (backend, frontend, DB migrations) and updated `service_spec.md` (if new packages/modules were added).
5. **Phase 4 Commit (Final Release & PR Body):** Stage and commit `walkthrough.md`, `task.md` with all checkboxes closed, and updated `service_spec.md`.
   - **CRITICAL:** The Phase 4 commit message MUST include subject, blank line, Markdown `Changelog`, and `Verification` body (auto-used by GitLab / Bitbucket / GitHub for MR/PR descriptions):
     ```text
     TRACKER-ID: Concise summary of the implemented feature

     ### Changelog:
     - [Change 1, e.g., Implement client-side input validation]
     - [Change 2, e.g., Refactor authorization API endpoint]

     ### Verification:
     - [Check result, e.g., Lint, build, and unit tests passed (status: OK)]
     ```

### Pre-Commit Hook Validation
`git commit` triggers `ngpowers pre-commit-gate`, which inspects staged files and blocks the commit if corresponding phase checkboxes in `task.md` are not marked `[x]`.

---

## 3. Hotfix & Fast-Track Protocols

1. **Hotfix Protocol (two-phase critical incidents):**
   ```bash
   ngpowers hotfix --action start --desc "<bug_desc>" --task HOTFIX-<N>
   # Apply patch inside spawned worktree, then test, merge & generate postmortem:
   ngpowers hotfix --action close --task HOTFIX-<N> --test-cmd "<cmd>" --root-cause "<cause>" --resolution "<fix>"
   ```
   *(Reads branching strategy/`target_branch` from `config.yml` and generates a postmortem report.)*

2. **Fast Track Protocol (two-phase 1-line micro-edits):**
   ```bash
   ngpowers fast-track --action start --desc "<description>" --file <file> --task FAST-<N>
   # Apply edit inside spawned worktree, then lint, commit & merge:
   ngpowers fast-track --action close --task FAST-<N>
   ```

---

## 4. Branch Integration

1. Read `target_branch` and branching strategy from `.ngpowers/config.yml`:
   - **PR/MR Workflow (`tracker_based`, `github_flow`, `gitflow`):** Push feature branch and open PR/MR into `target_branch`:
     ```bash
     git push origin <feature_branch>
     # Open PR/MR into <target_branch>
     ```
   - **Direct Merge Workflow (`single_branch` / no-MR mode):** Merge locally into `target_branch` and push:
     ```bash
     git checkout <target_branch>
     git merge <feature_branch>
     git branch -d <feature_branch>
     git push origin <target_branch>
     ```
2. **Agent Identity:**
   ```bash
   git config --local user.name "<Agent Name>"
   git config --local user.email "<agent@domain.com>"
   ```

---

## 5. Pre-Archival Safety Gate

Before removing a worktree or archiving a task, `verify_pre_archival_gate` MUST pass:
1. **Dirty Check:** Block if uncommitted changes exist in the `worktree`.
2. **Local Merge:** Merge task branch into `target_branch` (from `.ngpowers/config.yml`).
3. **Remote Sync (`origin`):** If `origin` is configured, push `target_branch` (`git push origin <target_branch>`); otherwise preserve local merge on disk.
