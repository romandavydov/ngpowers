---
name: ngpowers-api-specs-builder
description: 'Design, evolve, and validate OpenAPI 3.1/3.2 and Protobuf (Buf) API contracts with breaking checks. Triggers: openapi, protobuf, buf, "контракт api", "спецификация api".'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# API Specs Builder (`ngpowers-api-specs-builder`)

Design, evolve, and validate machine-readable API contracts across any service stack (`HTTP/REST` OpenAPI 3.1/3.2, `gRPC/Connect` Protobuf, and `GraphQL` contract diffs).

## 1. Scope Boundaries & Delegation

- **In scope:** Machine-readable API schemas (`.yaml`/`.yml`/`.json` OpenAPI, `.proto` Protobuf, `.graphql`/`.gql` diffs), compatibility reviews, error payloads, and contract validation gates.
- **Delegate outside scope:**
  - Prose architecture, C4 diagrams, FSMs, and `prd.md` -> `ngpowers-design` *(when enabled)*.
  - Epic slicing and task DAGs -> `ngpowers-decompose` *(when enabled)*.
  - Deep STRIDE or source-code security audits -> `ngpowers-security-ciso` *(when enabled)*; keep only schema-level auth, validation, and DTO invariants here.
- **Frozen Contract Guard:** If working on a delegated subtask whose frozen contracts are contradictory or impossible, **MUST STOP** and escalate `NEEDS_CONTRACT_CHANGE` instead of silently modifying shared APIs.
- **Progressive Disclosure:** Read [`references/contract-patterns.md`](./references/contract-patterns.md) only when authoring a new schema from scratch, configuring `buf.yaml` v2, modeling RFC 9457 / OpenAPI 3.2 streaming, or resolving Protobuf wire vs ProtoJSON compatibility edge cases.

## 2. Preconditions & Convention Discovery

1. Inspect existing contract files (`*openapi*`, `*swagger*`, `*contract*`, `*.proto`, `buf.yaml`, `*.graphql`) and live API handlers before editing.
2. **Match existing repository conventions first** (OpenAPI version, Protobuf syntax or edition, JSON field casing, trailing-slash style, error envelope). Apply greenfield defaults below only when no repository convention exists.
3. Check available local validators (`oasdiff`, `buf`, `vacuum`, `redocly`, `spectral`). **MUST NOT** install unpinned packages or run remote download-and-execute commands.

## 3. Design & Compatibility Standards

### HTTP / OpenAPI (3.1 default; 3.2 when supported by repo toolchain; 3.0 legacy-only)
- **Paths & Casing:** Kebab-case paths without trailing slashes (`/api/v1/user-profiles`); `camelCase` JSON fields (unless repo uses `snake_case`).
- **Status Codes:** Use accurate HTTP codes (`200`, `201`, `204`, `400`, `401`, `403`, `404`, `409`, `422`, `429`, `500`, `503`).
- **Error Payload (Default):** Use **RFC 9457** (`application/problem+json`: `type`, `title`, `status`, `detail`, `instance`). **MUST NOT** expose stack traces, raw DB errors, or internal hostnames.
- **Security & Bounds (OWASP API1/API3/API4/API9):**
  - Declare `securitySchemes` and per-endpoint `security` (use `security: []` only for intentional public routes).
  - Prefer non-predictable identifiers (`format: uuid` or opaque strings) over sequential integers.
  - Separate Request and Response DTOs; set `additionalProperties: false` on request bodies.
  - Define explicit `type`, `format`, `maxLength`, `enum`, and bounded pagination (`maximum` limit) on list endpoints.
- **Idempotency & Evolution:**
  - Require `Idempotency-Key` header on retryable `POST`/`PATCH` mutations.
  - In-version changes **MUST** be additive (optional fields only).
  - Breaking changes require a new API version (`v1` -> `v2`) plus `deprecated: true`, **RFC 9745** `Deprecation` header, **RFC 8594** `Sunset` header, and `Link: rel="successor-version"`.

### Protobuf & Buf (`proto3` or Editions 2023/2024/2026 matching repo; `buf.yaml` v2)
- Namespace packages as `<org>.<service>.v1`; field names **MUST** use `snake_case`; use `protovalidate` constraints where enabled.
- **MUST NOT** renumber, reuse, or change wire-incompatible types of published field tags.
- Deleted fields **MUST** retain both `reserved <tag>;` and `reserved "<name>";` to preserve binary wire and ProtoJSON compatibility.
- Distinguish binary wire-breaking, ProtoJSON-breaking (field/enum renames), and source-breaking changes; verify with `buf lint` and `buf breaking --against`.

## 4. Deterministic Validation Workflow

1. **Primary Contract Diff Gate** (also enforced automatically in Phase 4 when `verify.enforce_contract_diff` is enabled):
   ```bash
   ngpowers validate-api --diff --base <target_branch> --strict --json
   ```
   Checks changed OpenAPI/Protobuf/GraphQL contracts for test coverage, `oasdiff breaking` (OpenAPI), and `buf lint` + `buf breaking` (Protobuf when `buf` and `buf.yaml` are present). *(GraphQL `.graphql`/`.gql` breaking-change diff is not built in — report `NOT_RUN` unless an external GraphQL linter is run.)*
2. **Optional Heuristic Route Check** (OpenAPI paths vs code handlers; always exits `0`; does not validate `.proto` or full OpenAPI schema syntax):
   ```bash
   ngpowers validate-api --json
   ```
3. **Optional Repo Linters:** Run whichever linters are already installed in the environment (`buf lint`, `vacuum lint`, `redocly lint`, or `spectral lint`).

## 5. Failure Handling (Fail-Closed)

- If `breaking_tool_status` reports `not_installed` or `installed_no_config` for `oasdiff` or `buf` (or when checking `.graphql`/`.gql` contracts without an external breaking-change linter), **MUST** report `NOT_RUN` explicitly — **MUST NOT** claim breaking-change checks passed.
- If `validate-api --diff --strict`, `oasdiff`, `buf lint`, or `buf breaking` exits non-zero, **STOP**, report the exact file, symbol, and rule violation, and resolve or version before proceeding.
- If requirements are missing, ambiguous, or conflict with a frozen contract, **STOP** and ask clarifying questions or escalate `NEEDS_CONTRACT_CHANGE`.

## 6. Output Contract

- Emit **only** the contract format(s) used by the target service (OpenAPI YAML/JSON, `.proto`, and/or `.graphql`) in the repository's existing contract paths. **MUST NOT** generate unrequested `.proto` files for REST-only services or OpenAPI files for gRPC-only services.
- Include concise English descriptions, explicit types, and validation bounds for every request parameter, response field, and error schema.
- Return a concise summary (`<= 200` words) containing: modified contract paths, `validate-api --diff` verdict, `breaking_tool_status` (`passed` / `failed` / `NOT_RUN`), deprecations, and open decisions.
