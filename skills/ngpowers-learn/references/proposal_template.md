# Learning Proposal Template

Use this compact structure when presenting a `/ngpowers-learn` proposal for user approval:

```markdown
## Lesson Persistence Proposal (`/ngpowers-learn`)

- **Signal Source:** <user correction | phase_attempts | defects | scratchpad>
- **Root Cause:** <1-2 sentences describing the underlying cause, not the symptom>
- **Target Layer:** <IDE Rule | Skill | Memory Bank / Micro-ADR | Living Spec / Runbook>
- **Target File:** `<relative/path>` (<current line count>, budget status)
- **Action:** <Update | Create | Condense & Split>

### Proposed Diff
```diff
- ...
+ ...
```

### Post-Apply Verification
- `ngpowers quick-validate skills/<name>` *(when a skill is modified)*

Apply this change?
```
