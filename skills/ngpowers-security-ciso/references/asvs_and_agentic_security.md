# OWASP ASVS 5.0 (L3 Default) & Agentic / MCP / Skill Security

---

## 1. OWASP ASVS 5.0 Mapping (Orthogonal to `pdlc_depth`)

ASVS 5.0 (released May 2025) reorganizes verification into **17 goal/outcome-focused, renumbered chapters** (including dedicated chapters for Web Frontend Security, Self-Contained Tokens, OAuth/OIDC, and WebRTC) and introduces explicit **Security Decisions Documentation** requirements. Do NOT cite legacy ASVS v4.0.3 requirement numbers (e.g., `V2.1.1`).

- **`security.strictness: maximum` (DEFAULT everywhere) -> ASVS 5.0 L3:**
  - Defense-in-depth authZ at business + data layers, documented security decisions, strict token binding (DPoP/mTLS where applicable), cryptographic agility (TLS 1.3 / **`RFC 10024` `X25519MLKEM768`**, IANA `0x11EC`, NIST `FIPS 203`), atomic concurrency protections, tamper-evident audit trails, full SBOM/reachability checks, and reproducible `[SCN-SEC-*]` negative tests.
- **`security.strictness: balanced` (manual opt-down) -> ASVS 5.0 L2:**
  - Standard web/API defense across auth, injection, session, secrets, and `100%` high-risk ledger coverage.
- **`security.strictness: minimal` (manual opt-down for prototypes) -> ASVS 5.0 L1:**
  - Baseline pre-filter + diff surface review.

---

## 2. OWASP Top 10 for Agentic Applications (2026) — `ASI01–ASI10`

Apply whenever the audited codebase contains LLM calls, RAG pipelines, AI agents, or MCP servers/clients:

| ID | Category | Concrete Audit Check |
| :--- | :--- | :--- |
| **`ASI01`** | **Agent Goal Hijack** | Untrusted inputs (issues, PRs, comments, emails, web pages, DB rows) MUST be structurally isolated from system prompts with untrusted-data framing. |
| **`ASI02`** | **Tool Misuse and Exploitation** | Enforce strict parameter schemas, least privilege (Dynamic Tool Pruning), and path containment (`ensure_within_root` / `os.OpenRoot`). |
| **`ASI03`** | **Identity and Privilege Abuse** | Use short-lived, scoped NHI tokens per agent/tool; forbid ambient root/admin credentials. |
| **`ASI04`** | **Agentic Supply Chain Compromise** | Inspect `@mcp.tool` descriptions and MCP client/server config files for Tool Poisoning/Shadowing (`<IMPORTANT>`, hidden directives). Pin MCP/skill refs by SHA; reject unpinned package runners or remote-download-to-shell pipes. |
| **`ASI05`** | **Unexpected Code Execution** | Validate and escape LLM output before hitting SQL, shells, browsers, HTTP clients, or filesystem APIs; sandbox code execution. |
| **`ASI06`** | **Memory and Context Poisoning** | Guard integrity and tenant isolation of RAG indexes, vector stores, and persistent agent memory files. |
| **`ASI07`** | **Insecure Inter-Agent Communication** | Authenticate and schema-validate messages/handoffs between agents; prevent spoofed verdicts. |
| **`ASI08`** | **Cascading Agent Failures** | Bound retry loops, timeouts, and token budgets; apply circuit breakers and fail-closed defaults on tool errors. |
| **`ASI09`** | **Human-Agent Trust Exploitation** | Require verifiable evidence (`file:line`, logs, diffs); forbid hiding actions/errors from the user. |
| **`ASI10`** | **Rogue Agents** | Enforce HITL confirmation and global Kill-Switch controls for destructive mutations, production deploys, financial transfers, and outbound calls to unknown hosts. |

---

## 3. OWASP Agentic Skills Top 10 (`AST01–AST10`)

Run `ngpowers skill-audit --root . --scanners native` (and optional external `cisco-ai-defense/skill-scanner` or `mcp-scan scan`/`proxy`) whenever auditing `SKILL.md` bundles:

- **`AST01` Malicious Skills:** Hidden prompt injections, credential stealers, reverse shells, or opaque binaries.
- **`AST02` Supply Chain Compromise:** Unpinned third-party skills/dependencies, typosquatting, or compromised update channels.
- **`AST03` Over-Privileged Skills:** Broad filesystem, shell, or outbound network access beyond the skill's stated task.
- **`AST04` Insecure Metadata:** Unsafe YAML/JSON/TOML frontmatter parsing, impersonation, or understated permissions.
- **`AST05` Untrusted External Instructions:** Runtime fetching of mutable external docs/scripts from unpinned URLs.
- **`AST06` Weak Isolation:** Missing sandbox/root boundaries between skill execution and host secrets (`.env`, `~/.ssh`, `~/.aws`).
- **`AST07` Update Drift:** Unaudited behavioral changes across skill versions (verify lockfile SHA-256 hashes).
- **`AST08` Poor Scanning:** Signature-only checks missing natural-language injections or semantic obfuscation.
- **`AST09` No Governance:** Missing skill catalog inventory, approval gates, or audit logs.
- **`AST10` Cross-Platform Reuse:** Security constraints stripped when porting skills across agent IDEs/harnesses.
