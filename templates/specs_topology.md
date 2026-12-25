# NGPowers Specs Topology Standard

> [!IMPORTANT]
> Defines canonical storage, naming, and hierarchy for specifications in single-service and multi-service repositories.
> Prevents ambiguity between AI agents, developers, and CI/CD pipelines.

---

## 1. Specification Hierarchy (4 Levels)

NGPowers splits specifications across 4 clear ownership levels:

```text
Level 0: Workspace Master Index (service_spec.md at root)
         └─ Architectural map of all services, Mermaid dependency diagram.

Level 1: Service Overview (service_spec.md inside service)
         └─ Service architecture overview, DB schemas, FSMs, capability registry.

Level 2: Capability Spec (specs/<capability>.spec.md)
         └─ Business capability boundaries, use cases, Living BDD Baseline scenarios.

Level 3: Task Delta Spec (docs/active/<task_id>/<capability>.delta.md)
         └─ Mutation directives (ADD/MOD/REM/DEP) for a single task (not a changelog).
```

---

## 2. Monorepo / Multi-Service Project

### 2.1. Recommended: Capability (co-located under each service)
Capability specs live inside `<service>/specs/*.spec.md` next to service code (`specs.topology: "capability"`). For simple single-file services with no `specs/` subfolder, use `specs.topology: "co-located"` (one `<service>/service_spec.md` per service).

```text
<PROJECT_ROOT>/
├── service_spec.md                      # [Level 0] Monorepo master index
├── services/
│   ├── identity-svc/
│   │   ├── service_spec.md              # [Level 1] identity-svc overview
│   │   └── specs/                       # [Level 2] Capabilities of identity-svc
│   │       ├── session_auth.spec.md     # SPEC-ID: SPEC-IDENTITY-SESSION
│   │       └── oauth_providers.spec.md  # SPEC-ID: SPEC-IDENTITY-OAUTH
│   │
│   └── billing-svc/
│       ├── service_spec.md              # [Level 1] billing-svc overview
│       └── specs/
│           ├── payments.spec.md         # SPEC-ID: SPEC-BILLING-PAYMENTS
│           └── subscriptions.spec.md    # SPEC-ID: SPEC-BILLING-SUBSCRIPTIONS
│
└── docs/
    └── active/
        └── TASK-105/
            └── session_auth.delta.md    # [Level 3] Task delta
```

#### Delta Linking Rule:
Every delta spec `docs/active/<task_id>/session_auth.delta.md` MUST declare `target_spec` in YAML frontmatter:
```yaml
---
id: SPEC-IDENTITY-SESSION
service: identity-svc
capability: session-auth
version: 1.2.0
type: delta
target_spec: services/identity-svc/specs/session_auth.spec.md
---
```

---

### 2.2. Alternative: Centralized
Used when docs are maintained by technical writers in a dedicated directory or synced with a separate Git repository.

```text
<PROJECT_ROOT>/
├── specs/
│   ├── service_spec.md                  # [Level 0] Workspace master index
│   ├── identity-svc/
│   │   ├── service_spec.md              # [Level 1] identity-svc overview
│   │   ├── session_auth.spec.md         # [Level 2] Capability: session_auth
│   │   └── oauth_providers.spec.md      # [Level 2] Capability: oauth_providers
│   └── billing-svc/
│       ├── service_spec.md              # [Level 1] billing-svc overview
│       └── payments.spec.md             # [Level 2] Capability: payments
└── services/
    ├── identity-svc/                    # Source code only
    └── billing-svc/                     # Source code only
```

---

## 3. Single-Service Repository

For repositories containing a single service, library, or CLI tool:

### 3.1. Multi-Capability Service (Recommended):
```text
<PROJECT_ROOT>/
├── service_spec.md                      # [Level 1] Service overview & capability registry
└── specs/                               # [Level 2] Capability specs
    ├── core_engine.spec.md              # SPEC-ID: SPEC-CORE-ENGINE
    └── export_import.spec.md            # SPEC-ID: SPEC-CORE-EXPORT
```

### 3.2. Simple Single-Purpose Service (Service Monolith):
For services with one cohesive responsibility (<= 5 key files):
```text
<PROJECT_ROOT>/
└── service_spec.md                      # Unified spec (overview + scenarios in section 6)
```

---

## 4. ID Conventions

1. **Specifications (`SPEC-ID`):**
   - Format: `SPEC-<SERVICE_UPPER>-<CAPABILITY_UPPER>`
   - Examples: `SPEC-IDENTITY-SESSION`, `SPEC-BILLING-PAYMENTS`, `SPEC-CORE-IMPORT`.
2. **Scenarios (`SCN-ID`):**
   - Format: `SCN-<CAPABILITY_PREFIX>-<NUMBER>`
   - Examples: `SCN-AUTH-001`, `SCN-PAY-002`, `SCN-EXPORT-003`.
3. **Versioning (`Revision`):**
   - SemVer: `1.0.0`, `1.1.0`. Bump on `[MODIFIED]`.

---

## 5. Configuration in `.ngpowers/config.yml`

Declare topology in project config:

```yaml
specs:
  topology: "capability"          # "capability" (specs/*.spec.md), "co-located" (service_spec.md), or "centralized" (specs/<service>/)
  strict_validation: true         # Enforce YAML frontmatter and required sections in validate-spec
  enforce_rfc2119_must: false     # Require RFC-2119 MUST/SHALL/SHOULD keywords in spec scenarios

documentation:
  active_dir: "docs/active"       # Task delta specs (<TASK-ID>/<capability>.delta.md)
```
