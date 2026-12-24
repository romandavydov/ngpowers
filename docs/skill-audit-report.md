# NGPowers Skill Security & Quality Audit Report

- **Generated:** 2026-12-24 18:25:06 UTC
- **Skills Audited:** 57
- **Summary:** PASS `57` | WARN `0` | FAIL `0` | Average Score **100/100**
- **Active Findings:** CRITICAL `0` | HIGH `0` | MEDIUM `0` | LOW `0` | INFO `0` | Suppressed `19`

## 1. Scanner Pipeline & Versions

| Scanner | Status | Version | Raw Findings | Duration | Upgrade / Install |
|---|---|---|---:|---:|---|
| `native` | Executed | `2.3.0` | 0 | 1290 ms | Built-in |
| `skillspector` | Executed | `SkillSpector v2.13.8` | 18 | 31817 ms | `python -m pip install --upgrade skillspector` |
| `cisco-skill-scanner` | Executed | `skill-scanner.EXE 2.3.3` | 1 | 9868 ms | `python -m pip install --upgrade cisco-ai-skill-scanner` |
| `snyk-agent-scan` | Not Installed | `-` | 0 | 0 ms | `python -m pip install --upgrade snyk-agent-scan` |

## 2. Skill Scorecard

| Skill | Verdict | Overall | Spec | Errors | Honesty | Security | Lines | Desc Bytes | Active Findings |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| `ngpowers-agent-installer` | **PASS** | 100 | 100 | 100 | 100 | 100 | 90 | 187 | 0 |
| `ngpowers-agent-team` | **PASS** | 100 | 100 | 100 | 100 | 100 | 89 | 168 | 0 |
| `ngpowers-api-specs-builder` | **PASS** | 100 | 100 | 100 | 100 | 100 | 56 | 165 | 0 |
| `ngpowers-architecture-resilience-audit` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 171 | 0 |
| `ngpowers-artifact-reverse-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 73 | 192 | 0 |
| `ngpowers-audit` | **PASS** | 100 | 100 | 100 | 100 | 100 | 75 | 190 | 0 |
| `ngpowers-board` | **PASS** | 100 | 100 | 100 | 100 | 100 | 51 | 174 | 0 |
| `ngpowers-bootstrap` | **PASS** | 100 | 100 | 100 | 100 | 100 | 68 | 181 | 0 |
| `ngpowers-bundle-optimizer` | **PASS** | 100 | 100 | 100 | 100 | 100 | 129 | 216 | 0 |
| `ngpowers-business-alignment` | **PASS** | 100 | 100 | 100 | 100 | 100 | 59 | 160 | 0 |
| `ngpowers-caching` | **PASS** | 100 | 100 | 100 | 100 | 100 | 54 | 159 | 0 |
| `ngpowers-changelog-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 62 | 151 | 0 |
| `ngpowers-code-review` | **PASS** | 100 | 100 | 100 | 100 | 100 | 64 | 179 | 0 |
| `ngpowers-coder` | **PASS** | 100 | 100 | 100 | 100 | 100 | 112 | 177 | 0 |
| `ngpowers-csharp` | **PASS** | 100 | 100 | 100 | 100 | 100 | 107 | 163 | 0 |
| `ngpowers-db-migration-verifier` | **PASS** | 100 | 100 | 100 | 100 | 100 | 66 | 179 | 0 |
| `ngpowers-decompose` | **PASS** | 100 | 100 | 100 | 100 | 100 | 96 | 186 | 0 |
| `ngpowers-design` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 208 | 0 |
| `ngpowers-diagnostics` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 165 | 0 |
| `ngpowers-doc-craft` | **PASS** | 100 | 100 | 100 | 100 | 100 | 51 | 194 | 0 |
| `ngpowers-events-ops` | **PASS** | 100 | 100 | 100 | 100 | 100 | 43 | 191 | 0 |
| `ngpowers-events-setup` | **PASS** | 100 | 100 | 100 | 100 | 100 | 50 | 183 | 0 |
| `ngpowers-frontend` | **PASS** | 100 | 100 | 100 | 100 | 100 | 84 | 178 | 0 |
| `ngpowers-git` | **PASS** | 100 | 100 | 100 | 100 | 100 | 143 | 190 | 0 |
| `ngpowers-go` | **PASS** | 100 | 100 | 100 | 100 | 100 | 121 | 163 | 0 |
| `ngpowers-go-optimization` | **PASS** | 100 | 100 | 100 | 100 | 100 | 63 | 217 | 0 |
| `ngpowers-go-security-scanner` | **PASS** | 100 | 100 | 100 | 100 | 100 | 66 | 200 | 0 |
| `ngpowers-grill-me` | **PASS** | 100 | 100 | 100 | 100 | 100 | 41 | 182 | 0 |
| `ngpowers-js-security-scanner` | **PASS** | 100 | 100 | 100 | 100 | 100 | 69 | 220 | 0 |
| `ngpowers-learn` | **PASS** | 100 | 100 | 100 | 100 | 100 | 88 | 168 | 0 |
| `ngpowers-messaging` | **PASS** | 100 | 100 | 100 | 100 | 100 | 52 | 167 | 0 |
| `ngpowers-mutation-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 84 | 170 | 0 |
| `ngpowers-pgo-performance` | **PASS** | 100 | 100 | 100 | 100 | 100 | 61 | 192 | 0 |
| `ngpowers-plan` | **PASS** | 100 | 100 | 100 | 100 | 100 | 59 | 220 | 0 |
| `ngpowers-playwright-e2e` | **PASS** | 100 | 100 | 100 | 100 | 100 | 67 | 186 | 0 |
| `ngpowers-prd-generator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 64 | 161 | 0 |
| `ngpowers-product-discovery` | **PASS** | 100 | 100 | 100 | 100 | 100 | 106 | 192 | 0 |
| `ngpowers-pslc-change-risk` | **PASS** | 100 | 100 | 100 | 100 | 100 | 78 | 145 | 0 |
| `ngpowers-pslc-drills` | **PASS** | 100 | 100 | 100 | 100 | 100 | 58 | 214 | 0 |
| `ngpowers-pslc-incident` | **PASS** | 100 | 100 | 100 | 100 | 100 | 68 | 152 | 0 |
| `ngpowers-pslc-knowledge` | **PASS** | 100 | 100 | 100 | 100 | 100 | 71 | 151 | 0 |
| `ngpowers-pslc-runbooks` | **PASS** | 100 | 100 | 100 | 100 | 100 | 74 | 145 | 0 |
| `ngpowers-pslc-service-readiness` | **PASS** | 100 | 100 | 100 | 100 | 100 | 89 | 218 | 0 |
| `ngpowers-pslc-triage` | **PASS** | 100 | 100 | 100 | 100 | 100 | 61 | 145 | 0 |
| `ngpowers-purpose` | **PASS** | 100 | 100 | 100 | 100 | 100 | 62 | 213 | 0 |
| `ngpowers-python` | **PASS** | 100 | 100 | 100 | 100 | 100 | 45 | 179 | 0 |
| `ngpowers-run` | **PASS** | 100 | 100 | 100 | 100 | 100 | 87 | 219 | 0 |
| `ngpowers-rust` | **PASS** | 100 | 100 | 100 | 100 | 100 | 114 | 165 | 0 |
| `ngpowers-sdlc-analytics` | **PASS** | 100 | 100 | 100 | 100 | 100 | 50 | 163 | 0 |
| `ngpowers-security-ciso` | **PASS** | 100 | 100 | 100 | 100 | 100 | 88 | 180 | 0 |
| `ngpowers-skill-creator` | **PASS** | 100 | 100 | 100 | 100 | 100 | 40 | 159 | 0 |
| `ngpowers-sql` | **PASS** | 100 | 100 | 100 | 100 | 100 | 65 | 199 | 0 |
| `ngpowers-ui-ux-brandbook-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 86 | 169 | 0 |
| `ngpowers-update` | **PASS** | 100 | 100 | 100 | 100 | 100 | 56 | 187 | 0 |
| `ngpowers-verify` | **PASS** | 100 | 100 | 100 | 100 | 100 | 125 | 174 | 0 |
| `ngpowers-webapp-testing` | **PASS** | 100 | 100 | 100 | 100 | 100 | 66 | 191 | 0 |
| `ngpowers-worktrees` | **PASS** | 100 | 100 | 100 | 100 | 100 | 129 | 175 | 0 |

## 3. Detailed Findings

No active findings across audited skills.
