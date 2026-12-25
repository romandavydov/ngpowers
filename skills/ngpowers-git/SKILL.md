---
name: ngpowers-git
description: 'Config-driven Git workflow: branches, commits, hotfix, fast-track, PR/merge, archival gate. Triggers: git commit, branch, git merge, hotfix, fast-track, коммит, ветка, слияние.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Dynamic Git Workflow & Phase-Gate Commit Policy

Enforces project Git conventions resolved from `.ngpowers/config.yml`, deterministic hooks, Hotfix/Fast-Track protocols, and the Pre-Archival Safety Gate.

---

## 1. Preconditions & Configuration

Before any Git mutation, inspect `.ngpowers/config.yml` (if present), check `git status --short`, and verify whether the session is already inside an isolated worktree (`git rev-parse --git-dir` vs `--git-common-dir`):

- **Target branch:** `git.target_branch` (override per repo via `components.<name>.target_branch`).
- **Strategy & PR mode:** `git.strategy` (`tracker_based | github_flow | gitflow | single_branch`) and `git.use_pull_requests` (`true | false`).
- **Naming & templates:** `git.tracker_prefix` (default `NGP`), `git.branch_prefixes` (`feature: feat/`, `bugfix: fix/`, `hotfix: hotfix/`, `chore: chore/`), `git.branch_template` (default `{tracker_id}_{description}`), `git.commit_template` (default `{tracker_id}: {description}`).
- **Tracker & language policy:** `tracker.commit_id_policy` (`required | external_only | optional | none`) and `profile.language` / `CODESTYLE.md` (English by default).
- **Worktree policy:** `worktrees.mandatory` (default `true`), `worktrees.workspace_dir` (default `.ngpowers/workspaces`), and non-worktree exceptions `hooks.allow_non_worktree_prefixes` / `hooks.allow_non_worktree_exts`.
  - When `worktrees.mandatory: true` and `git.strategy != single_branch`, source edits outside allowed prefixes/extensions MUST run inside a worktree created via `ngpowers worktree spawn <branch_name> [--task-id <ID>] [--repo-dir <path>]`.

---

## 2. Branch Naming, Commit Policy & PR/MR Body

Apply templates and `tracker.commit_id_policy` consistently (neutral examples):
- **Branch:** `NGP-101_user_validation` (`tracker_based`), `feat/user-validation` or `fix/user-validation` (`github_flow` / `gitflow`).
- **Commit:** `NGP-101: Add client-side email validation` (`{tracker_id}: {description}`), or `feat(auth): Add token refresh` when Conventional Commits are configured in `CODESTYLE.md`.

### Phase-Gate Commit Policy
Target one cohesive commit per passed SDLC gate:
1. **Phase 0:** `purpose.md` after business goal approval.
2. **Phase 1:** `prd.md` and API contracts after architecture approval.
3. **Phase 2:** `task.md` after checklist creation.
4. **Phase 3:** source changes (plus updated `service_spec.md` when modules/packages change). Intermediate commits on isolated `--stream` branches are allowed prior to `ngpowers worktree merge-streams --task <ID>`.
5. **Phase 4:** `walkthrough.md`, `task.md` with closed `[x]` checkboxes, and synced `service_spec.md`.

### PR/MR Description Rule
Multi-commit branches MUST NOT rely on GitHub or GitLab to auto-populate PR/MR descriptions from the Phase 4 commit body. Build the PR/MR body explicitly (e.g., `gh pr create --body` / `glab mr create`) using:
```text
### Changelog
- [Change 1, e.g., Add client-side email validation]
- [Change 2, e.g., Update auth endpoint contract]

### Verification
- [Check result, e.g., Lint, build, and unit tests passed]
```

---

## 3. Git Hooks & Deterministic Gates

Managed hooks run only after installing them via `ngpowers hooks` (`pre-commit` -> `ngpowers pre-commit-gate`, `post-checkout` / `post-merge` -> `ngpowers hydrate-state`). Pass `ngpowers hooks --with-pre-push` to also install `.git/hooks/pre-push` (from framework `.githooks/pre-push` template: `skill-audit` + diff `mutate`).

`ngpowers pre-commit-gate` enforces 6 checks on staged changes:
1. Open QA defects and security vulnerabilities in `state.db` (plus DB task-phase override of `max_phase`).
2. Uncompleted `[ ]` / `[/]` checkboxes in `task.md` for `phase <= max_phase`.
3. `walkthrough.md` completeness (`>= 100` chars, no `TODO`) at Phase 4.
4. `TraceabilityEngine` spec drift, tautological tests, and uncovered `.delta.md` scenarios.
5. Staged adversarial code review (`run_code_review(staged=True)`).
6. Staged CISO OWASP/secret scan (`CRITICAL` / `HIGH`) and static `test-honesty` check on staged tests.

---

## 4. Hotfix & Fast-Track Protocols

Both protocols spawn an isolated worktree (honoring `worktrees.workspace_dir` and `--repo-dir`), format the final commit via `git.commit_template` and `tracker.commit_id_policy`, recover the persisted task title from `.ngpowers_task.json` when `--desc` is omitted on close, and integrate with the component `target_branch` (when `git.use_pull_requests: true` and `origin` exists, close pushes the branch in PR mode instead of merging locally):

1. **Hotfix (two-phase emergency fix + auto-postmortem):**
   ```bash
   ngpowers hotfix --action start --desc "<bug_desc>" --task HOTFIX-<N> [--repo-dir <path>] --json
   ngpowers hotfix --action close --task HOTFIX-<N> [--branch <branch>] [--repo-dir <path>] --test-cmd "<cmd>" --root-cause "<cause>" --resolution "<fix>" [--allow-empty] --json
   ```
2. **Fast-Track (two-phase micro-edits: `<= 50` LOC, 1–2 files, non-security-critical):**
   ```bash
   ngpowers fast-track --action start --desc "<desc>" --file <file> [--repo-dir <path>] --task FAST-<N> --json
   ngpowers fast-track --action close --task FAST-<N> [--branch <branch>] [--repo-dir <path>] [--allow-empty] --json
   ```

---

## 5. Branch Integration, Attribution & Pre-Archival Gate

### Integration Mode (`should_use_pull_requests()`)
- **PR/MR mode (`git.use_pull_requests: true` and `git.strategy != single_branch`):**
  ```bash
  git push -u origin <feature_branch>
  # Open PR/MR explicitly into <target_branch>, or run: ngpowers worktree merge <branch>
  ```
- **Local merge mode (`git.use_pull_requests: false` or `git.strategy == single_branch`):**
  ```bash
  git switch <target_branch>
  git merge --no-ff <feature_branch>
  git branch -d <feature_branch>  # or git branch --delete-merged on Git 2.56+
  git push origin <target_branch> # skip if no origin or using --local-merge
  ```
  *(Or run `ngpowers worktree merge <branch> --local-merge`.)*

### Agent Attribution
- Keep the human engineer as primary commit author and append `Co-authored-by: <Agent> <noreply@ngpowers.dev>` in the commit message trailer.
- Only for isolated autonomous bot worktrees, enable `git config extensions.worktreeConfig true` and set `git -C <worktree> config --worktree user.name "<Bot Name>"` and `user.email "<bot@example.com>"`.

### Pre-Archival Safety Gate
Executed by `ngpowers archive --task <ID> [--local-merge]`, `ngpowers worktree merge <branch> [--local-merge]`, `ngpowers worktree merge-wave`, and `ngpowers worktree remove <branch>`:
1. **Dirty check:** block if uncommitted changes remain inside the worktree.
2. **Target resolution:** read `target_branch` from `.ngpowers/config.yml` (component-aware; auto-fallback to `develop`, `master`, `main`, `trunk`, or `dev` if missing locally).
3. **Local merge:** merge every task branch into `target_branch` (`--no-ff`) across all component repos.
4. **Remote sync:** push `target_branch` to `origin` unless `--local-merge` is passed or no `origin` remote is configured.

---

## 6. Scope Boundaries (`MUST NOT`)

- **MUST NOT** skip Git hooks (`no-verify` flag) or force-push branches without explicit user approval.
- **MUST NOT** run destructive hard resets, recursive untracked-file wipes, or blind full-tree staging without first inspecting `git status --short` and `git diff --stat`.
- **MUST NOT** push directly to protected `target_branch` when PR/MR mode is active.
- **MUST NOT** run `git config --local user.name` or `git config --local user.email` (mutates shared `.git/config` across all worktrees).
- **MUST NOT** clone untrusted repositories with recursive submodules when Git `< 2.56.1` (`CVE-2026-111760`).
- **MUST** validate or safely quote branch names, commit messages, and PR bodies from untrusted input before shell execution.

---

## 7. Failure Handling (Fail-Closed)

- **Merge conflict:** STOP, list conflicted paths, resolve markers, stage with `git add --resolved` (Git 2.56+) or explicit file paths; MUST NOT stage unresolved conflict markers.
- **Hook/gate failure (`pre-commit-gate` or `pre-push`):** STOP, report the exact failing check and stderr; never bypass Git hooks.
- **Worktree failure / dirty state / polyrepo ambiguity:** STOP, disambiguate with `--repo-dir` or `--branch`, or inspect `ngpowers worktree list` (`ngpowers-diagnostics` when enabled by profile). Never fall back to editing the main working tree when `worktrees.mandatory: true`.
- **Missing `.ngpowers/config.yml`, detached `HEAD`, or missing `origin`:** STOP and confirm `target_branch` / remote policy before mutating history.

---

## 8. Output Contract & Sibling Boundaries

After every Git mutation, report: active branch, `target_branch`, commit SHA(s), changed/staged files, hook/gate status, and push/PR status (or exact error and blocker on failure).

- Worktree lifecycle, dependency caches (`node_modules`/`venv`/`cargo_target_dir`), `dashboard`, `overlaps`, `merge-streams` → `ngpowers-worktrees` *(when enabled in standard/strict delivery profiles)*.
- User-facing `CHANGELOG.md` and release notes → `ngpowers-changelog-generator` *(when enabled by profile)*.
- Diff / PR code review → `ngpowers-code-review` *(when enabled by profile)*.
- Orphan worktrees or `state.db` desync → `ngpowers-diagnostics` *(when enabled by profile)*.
