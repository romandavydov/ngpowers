# Learning Proposal Template

Use this compact structure when presenting a `/ngpowers-learn` proposal for user approval:

```markdown
## Lesson Persistence Proposal (`/ngpowers-learn`)

- **Signal Source:** <user correction | phase_attempts | defects | vulnerabilities | policy_violations | scratchpad | stale_memory>
- **Scope:** <repo | skill | global>
- **Root Cause:** <1-2 sentences describing the underlying cause, not the symptom>
- **Target Layer:** <IDE Rule | Skill | Memory Bank / Micro-ADR | Living Spec / Runbook>
- **Target File:** `<relative/path>` (<current line/byte count>, budget status)
- **Action:** <Update | Create | Prune / Re-verify | Condense & Split>

### Proposed Diff
```diff
- ...
+ ...
```

### Post-Apply Verification
- `ngpowers quick-validate skills/<name> --strict` *(when a skill is modified)*
- `python -m ngpowers skill-audit --root . --all --update-lock --scanners native` and `--verify-lock` *(for NGPowers repo skills)*
- `ngpowers learn-context --record-title "<title>" --record-body "<lesson>" --scope <repo|skill|global>` *(for layered Memory Bank lessons)*
- `ngpowers task-lifecycle record-adr <task_id> --title ... --context ... --decision ... --consequences ...` *(for task Micro-ADRs)*

Apply this change?
```
