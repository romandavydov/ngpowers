# Security Policy

## Supported Versions

Security updates are applied to the latest release on the `master` branch (`2.x`).

| Version | Supported |
| :--- | :---: |
| `2.3.x` | Yes |
| `< 2.3` | No |

## Reporting a Vulnerability

Please **do not** open a public GitHub Issue for undisclosed security vulnerabilities.

Instead, report vulnerabilities privately through one of the following channels:
* **GitHub Private Vulnerability Reporting:** [https://github.com/romandavydov/ngpowers/security/advisories/new](https://github.com/romandavydov/ngpowers/security/advisories/new)
* **Email:** `security@ngpowers.dev` (or `roman@ngpowers.dev`)

Please include:
1. A clear description of the vulnerability and affected component/command.
2. Minimal steps or a proof-of-concept to reproduce the issue.
3. Potential impact (e.g., arbitrary command execution, path traversal, privilege bypass).

## Scope

Security-sensitive areas in NGPowers include:
* Path & identifier validation (`validate_safe_identifier`, `ensure_within_root`) and Git Worktree operations;
* `GuardrailsMiddleware`, Policy Engine, and ACP `R0–R5` / Kill-Switch enforcement;
* IDE lifecycle hooks (`ngpowers agy-hooks`) and Git hooks (`.githooks/`);
* MCP 2.0 server (`ngpowers mcp`, including `resources` and `bridge` modes);
* Skill auditing (`ngpowers skill-audit`) and package distribution.

## Response Expectations

* Initial acknowledgment within **72 hours**.
* Triage, fix verification, and coordinated disclosure timeline agreed with the reporter before publishing an advisory.
