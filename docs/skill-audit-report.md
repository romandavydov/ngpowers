# NGPowers Skill Security & Quality Audit Report

- **Generated:** 2026-12-16 22:00:08 UTC
- **Skills Audited:** 54
- **Summary:** PASS `54` | WARN `0` | FAIL `0` | Average Score **100/100**
- **Active Findings:** CRITICAL `0` | HIGH `0` | MEDIUM `0` | LOW `1` | INFO `0` | Suppressed `141`

## 1. Scanner Pipeline & Versions

| Scanner | Status | Version | Raw Findings | Duration | Upgrade / Install |
|---|---|---|---:|---:|---|
| `native` | Executed | `2.2.0` | 1 | 1401 ms | Built-in |
| `skillspector` | Executed | `SkillSpector v2.13.8` | 131 | 80930 ms | `python -m pip install --upgrade skillspector` |
| `cisco-skill-scanner` | Executed | `skill-scanner.EXE 2.3.3` | 10 | 18847 ms | `python -m pip install --upgrade cisco-ai-skill-scanner` |

## 2. Skill Scorecard

| Skill | Verdict | Overall | Spec | Errors | Honesty | Security | Lines | Desc Bytes | Active Findings |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ngpowers-agent-installer` | **PASS** | 100 | 100 | 100 | 100 | 100 | 55 | 193 | 0 |
| `ngpowers-agent-team` | **PASS** | 100 | 100 | 100 | 100 | 100 | 106 | 191 | 0 |
| `ngpowers-api-specs-builder` | **PASS** | 100 | 100 | 100 | 100 | 100 | 57 | 165 | 0 |
| `ngpowers-architecture-resilience-audit` | **PASS** | 100 | 100 | 100 | 100 | 100 | 62 | 199 | 0 |
| `ngpowers-artifact-reverse-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 73 | 192 | 0 |
| `ngpowers-audit` | **PASS** | 100 | 100 | 100 | 100 | 100 | 70 | 190 | 0 |
| `ngpowers-bootstrap` | **PASS** | 100 | 100 | 100 | 100 | 100 | 68 | 181 | 0 |
| `ngpowers-bundle-optimizer` | **PASS** | 100 | 100 | 100 | 100 | 100 | 129 | 216 | 0 |
| `ngpowers-business-alignment` | **PASS** | 100 | 100 | 100 | 100 | 100 | 59 | 160 | 0 |
| `ngpowers-changelog-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 62 | 151 | 0 |
| `ngpowers-code-review` | **PASS** | 100 | 100 | 100 | 100 | 100 | 64 | 179 | 0 |
| `ngpowers-coder` | **PASS** | 100 | 100 | 100 | 100 | 100 | 104 | 203 | 0 |
| `ngpowers-csharp` | **PASS** | 100 | 100 | 100 | 100 | 100 | 107 | 163 | 0 |
| `ngpowers-db-migration-verifier` | **PASS** | 100 | 100 | 100 | 100 | 100 | 64 | 171 | 0 |
| `ngpowers-decompose` | **PASS** | 100 | 97 | 100 | 100 | 100 | 185 | 179 | 1 |
| `ngpowers-design` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 208 | 0 |
| `ngpowers-diagnostics` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 165 | 0 |
| `ngpowers-doc-craft` | **PASS** | 100 | 100 | 100 | 100 | 100 | 51 | 194 | 0 |
| `ngpowers-events-ops` | **PASS** | 100 | 100 | 100 | 100 | 100 | 43 | 191 | 0 |
| `ngpowers-events-setup` | **PASS** | 100 | 100 | 100 | 100 | 100 | 50 | 183 | 0 |
| `ngpowers-frontend` | **PASS** | 100 | 100 | 100 | 100 | 100 | 84 | 178 | 0 |
| `ngpowers-git` | **PASS** | 100 | 100 | 100 | 100 | 100 | 107 | 178 | 0 |
| `ngpowers-go` | **PASS** | 100 | 100 | 100 | 100 | 100 | 123 | 167 | 0 |
| `ngpowers-go-optimization` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 217 | 0 |
| `ngpowers-go-security-scanner` | **PASS** | 100 | 100 | 100 | 100 | 100 | 66 | 200 | 0 |
| `ngpowers-grill-me` | **PASS** | 100 | 100 | 100 | 100 | 100 | 41 | 182 | 0 |
| `ngpowers-js-security-scanner` | **PASS** | 100 | 100 | 100 | 100 | 100 | 69 | 220 | 0 |
| `ngpowers-learn` | **PASS** | 100 | 100 | 100 | 100 | 100 | 57 | 180 | 0 |
| `ngpowers-mutation-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 84 | 170 | 0 |
| `ngpowers-pgo-performance` | **PASS** | 100 | 100 | 100 | 100 | 100 | 61 | 192 | 0 |
| `ngpowers-plan` | **PASS** | 100 | 100 | 100 | 100 | 100 | 59 | 220 | 0 |
| `ngpowers-playwright-e2e` | **PASS** | 100 | 100 | 100 | 100 | 100 | 67 | 186 | 0 |
| `ngpowers-prd-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 64 | 161 | 0 |
| `ngpowers-product-discovery` | **PASS** | 100 | 100 | 100 | 100 | 100 | 107 | 192 | 0 |
| `ngpowers-pslc-change-risk` | **PASS** | 100 | 100 | 100 | 100 | 100 | 71 | 145 | 0 |
| `ngpowers-pslc-drills` | **PASS** | 100 | 100 | 100 | 100 | 100 | 59 | 214 | 0 |
| `ngpowers-pslc-incident` | **PASS** | 100 | 100 | 100 | 100 | 100 | 68 | 152 | 0 |
| `ngpowers-pslc-knowledge` | **PASS** | 100 | 100 | 100 | 100 | 100 | 76 | 151 | 0 |
| `ngpowers-pslc-runbooks` | **PASS** | 100 | 100 | 100 | 100 | 100 | 74 | 145 | 0 |
| `ngpowers-pslc-service-readiness` | **PASS** | 100 | 100 | 100 | 100 | 100 | 92 | 218 | 0 |
| `ngpowers-pslc-triage` | **PASS** | 100 | 100 | 100 | 100 | 100 | 61 | 145 | 0 |
| `ngpowers-purpose` | **PASS** | 100 | 100 | 100 | 100 | 100 | 62 | 213 | 0 |
| `ngpowers-python` | **PASS** | 100 | 100 | 100 | 100 | 100 | 45 | 179 | 0 |
| `ngpowers-run` | **PASS** | 100 | 100 | 100 | 100 | 100 | 86 | 219 | 0 |
| `ngpowers-rust` | **PASS** | 100 | 100 | 100 | 100 | 100 | 114 | 165 | 0 |
| `ngpowers-sdlc-analytics` | **PASS** | 100 | 100 | 100 | 100 | 100 | 50 | 163 | 0 |
| `ngpowers-security-ciso` | **PASS** | 100 | 100 | 100 | 100 | 100 | 88 | 185 | 0 |
| `ngpowers-skill-creator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 39 | 169 | 0 |
| `ngpowers-sql` | **PASS** | 100 | 100 | 100 | 100 | 100 | 56 | 180 | 0 |
| `ngpowers-ui-ux-brandbook-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 86 | 169 | 0 |
| `ngpowers-update` | **PASS** | 100 | 100 | 100 | 100 | 100 | 56 | 187 | 0 |
| `ngpowers-verify` | **PASS** | 100 | 100 | 100 | 100 | 100 | 125 | 177 | 0 |
| `ngpowers-webapp-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 61 | 202 | 0 |
| `ngpowers-worktrees` | **PASS** | 100 | 100 | 100 | 100 | 100 | 76 | 178 | 0 |

## 3. Detailed Findings

### `ngpowers-decompose` (PASS, 100/100)

| Severity | Rule | Engine | Location | Message | Remediation |
|---|---|---|---|---|---|
| `LOW` | `SPEC-005` | `native` | `SKILL.md:181` | SKILL.md has 185 lines (> 180 line progressive-disclosure budget). | Offload detailed examples/checklists into references/*.md. |
