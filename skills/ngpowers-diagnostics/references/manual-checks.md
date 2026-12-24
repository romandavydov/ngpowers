# Manual Read-Only Recovery Checks

Load this reference only when `ngpowers diagnose --json` misses a suspected squash/rebase merge, a Git worktree is `locked`/`prunable`/moved, or SQLite `state.db` reports lock or corruption errors.

## 1. Squash / Rebase Merge Detection (Read-Only)

`ngpowers diagnose` detects standard merges via `git branch --merged` and squash-merged branches via `git merge-tree --write-tree` (Git 2.38+). Verify manually if conflicts or older Git prevent auto-detection:

```bash
TARGET="main"
BRANCH="feat/TASK-105"

git merge-base "refs/heads/$TARGET" "refs/heads/$BRANCH"
git rev-parse --verify "$BRANCH^{tree}"
git rev-parse --verify "$(git merge-base "refs/heads/$TARGET" "refs/heads/$BRANCH")^{tree}"

# If the resulting tree SHA equals TARGET^{tree} (and branch tree != merge-base tree),
# branch content is already landed on TARGET.
git rev-parse --verify "refs/heads/$TARGET^{tree}"
git merge-tree --write-tree "refs/heads/$TARGET" "refs/heads/$BRANCH" | head -n 1
```

On Windows PowerShell without `head`, capture `(git merge-tree --write-tree "refs/heads/$TARGET" "refs/heads/$BRANCH")[0]`.

## 2. Locked, Prunable & Moved Git Worktrees

Inspect raw Git metadata before taking any cleanup action:

```bash
git worktree list --porcelain
git worktree prune --dry-run --verbose
```

- **Moved worktree directory:** `MUST NOT` run `git worktree prune` — it drops administrative metadata. Restore links via `git worktree repair` (or `git worktree repair <new-path>`).
- **Deleted worktree directory (`prunable`):** After confirming the path is intentionally gone, run `git worktree prune --verbose`.
- **Locked worktree (`locked`):** Check the `lock_reason`. Ask the user before running `git worktree unlock <path>` (or `--force` removal).

## 3. SQLite `state.db` Integrity & WAL Checks (Read-Only)

Run read-only PRAGMAs against `.ngpowers/state.db` (replace path if `paths.state_db` differs):

```bash
python -c '
import sqlite3
conn = sqlite3.connect("file:.ngpowers/state.db?mode=ro", uri=True)
for pragma in ("PRAGMA quick_check;", "PRAGMA foreign_key_check;"):
    print(pragma, conn.execute(pragma).fetchall())
conn.close()
'
```

- If `PRAGMA quick_check;` returns anything other than `[("ok",)]`, run `PRAGMA integrity_check;` and STOP repairs until the user backs up the database.
- `MUST NOT` delete `state.db-wal` or `state.db-shm` manually; SQLite performs automatic WAL recovery on open.
- On `SQLITE_BUSY` / lock contention, identify active NGPowers CLI/daemon processes holding the DB rather than deleting lock files.
