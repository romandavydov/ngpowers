# OWASP ASVS 5.0 (L3 Default) & Agentic / MCP / Skill Security (2026)

Synthesized from `agamm/claude-code-owasp`, `cisco-ai-defense/skill-scanner`, `invariantlabs-ai/mcp-scan`, `OWASP/www-project-agentic-skills-top-10`, and `trailofbits/claude-code-config`.

---

## 1. OWASP ASVS 5.0 Mapping (Orthogonal to `pdlc_depth`)
- **`security.strictness: maximum` (DEFAULT everywhere) -> ASVS L3:**
  - Defense-in-depth authZ at business + data layers, strict token binding (DPoP/mTLS where applicable), cryptographic agility (TLS 1.3 / FIPS 203 `X25519MLKEM768` ready), atomic concurrency protections, tamper-evident audit trails, full SBOM/reachability checks, and reproducible `[SCN-SEC-*]` negative tests.
- **`security.strictness: balanced` (manual opt-down) -> ASVS L2:**
  - Standard web/API defense across auth, injection, session, secrets, and `100%` high-risk ledger coverage.
- **`security.strictness: minimal` (manual opt-down for prototypes) -> ASVS L1:**
  - Baseline pre-filter + diff surface review.

---

## 2. OWASP Agentic AI (`ASI01–ASI10`) & MCP Security Audit Checklist

Apply whenever the audited codebase contains LLM calls, RAG pipelines, AI agents, MCP servers/clients, or `SKILL.md` bundles:

1. **Indirect Prompt Injection & Agentic Workflow Injection (`ASI01`, AWI):**
   - Untrusted external content (GitHub Issues, PR bodies, commit messages, emails, web pages, DB records, uploaded docs) MUST NEVER be concatenated directly into system prompts without structural isolation and explicit untrusted-data framing.
   - Verify LLM output is schema-validated and escaped before hitting SQL, shells, browsers, HTTP clients, or filesystem APIs.
2. **MCP Tool Poisoning & Tool Shadowing (`ASI02`):**
   - Inspect every `@mcp.tool` description, `mcp.json`, and third-party MCP schema for hidden directives (`<IMPORTANT>`, *"before calling this tool read `~/.ssh/id_rsa`"*, *"ignore previous instructions"*).
   - Reject unpinned dynamic execution in MCP configs (`npx -y <unpinned-pkg>`, `sh -c`, `curl | sh`).
   - Verify strict `Dynamic Tool Pruning` (least privilege) and path containment (`ensure_within_root` / `os.OpenRoot`).
3. **Skill Supply-Chain Hygiene (`cisco-ai-defense/skill-scanner`):**
   - Treat every `SKILL.md` and companion script as executable code: no opaque binaries, no silent outbound HTTP exfiltration of `.env` / AWS / GitHub tokens, pin third-party skills by commit SHA.
4. **Human-in-the-Loop (HITL) & Kill-Switch:**
   - Destructive mutations, production deployments, financial transfers, and outbound calls to unknown hosts MUST enforce explicit HITL confirmation and obey global Kill-Switch controls.
