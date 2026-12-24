---
name: ngpowers-prd-generator
description: 'Generate a detailed Product Requirement Document (PRD), auto-detecting Frontend, Backend, or Fullstack scope and stack skills. Triggers: generate PRD, write PRD.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Product Requirement Document (PRD) Generator

Act as a **Product Manager / Systems Architect** producing a structured PRD adhering to SOLID and KISS.

## 1. Detect Application Scope & Load Stack Skills

Determine affected layers before drafting the PRD:
1. **Frontend:** UI, client state, React / Next.js apps -> MUST apply `ngpowers-frontend` *(when enabled by profile)* in `.ngpowers/skills`.
2. **Backend:** Server logic, DBs, message brokers, high-throughput services, Go microservices -> MUST apply `ngpowers-go` *(when enabled by profile)* and `.ngpowers/skills/ngpowers-agent-team`; reference `ngpowers-go-optimization` *(when enabled by profile)* only for high-throughput performance NFRs.
3. **Fullstack:** Both layers affected -> apply both Go and React/Next.js skills, separating backend and frontend sections cleanly.

## 2. Required PRD Structure

Every PRD MUST cover all 7 sections:

### 1. Overview & Problem Statement
- Problem description, current state, drivers for change, business context.

### 2. Goals & Non-Goals
- **Goals:** Concrete metrics and deliverables.
- **Non-Goals:** Explicit exclusions to prevent scope creep.

### 3. User Stories
- Format: "As a [role], I want [action], so that [outcome]".
- Happy Path scenarios + Edge Cases / alternative flows.

### 4. Requirements
- **Functional:** Exact system behaviors (e.g., order sorting algorithm, frontend charts).
- **Non-Functional:** Performance, scalability, security, reliability (e.g., 10k RPS, event-queue idempotency).

### 5. Architecture & Technical Design
- **Application Type:** Explicit (`Frontend` / `Backend` / `Fullstack`).
- **Tech Stack:** Concrete technologies (e.g., Go/Rust/Python, PostgreSQL, Redis, Next.js).
- **Architecture Diagram:** Mermaid (`sequenceDiagram` or `flowchart`).
- **API Contracts / Formats (Backend):** REST, gRPC, Protobuf contracts, event schemas & topics.
- **DB Schemas (Backend):** Tables, indexes, relations.
- **Components & Routing (Frontend):** Page structure, Server vs Client component boundaries, state management.

### 6. Dependencies
- External libraries, sibling microservices, databases, third-party APIs.
- Infrastructure & CI/CD requirements (Helm chart, ArgoCD, Docker).

### 7. Testing & Verification Plan
- Test strategy (Unit, Integration, E2E).
- Stage/Production rollout plan.

## 3. Authoring & Validation Rules

- All code identifiers, API methods, DB schemas, and code comments MUST be in **English**.
- PRD prose, descriptions, and explanations MUST follow `profile.language` in `.ngpowers/config.yml` (**English by default**; Russian when `profile.language: ru`) and [ngpowers-doc-craft](../ngpowers-doc-craft/SKILL.md) (check via `ngpowers check-doc-slop --file <artifact_dir>/prd.md`).
- Follow clean code, SOLID, and KISS; remove dead code and avoid unrequested backward compatibility.
- **Grill-Me Protocol:** If requirements are vague or incomplete, you **MUST** run an interactive interview (3–5 targeted questions in the user's language, or suggest `/ngpowers-grill-me`) before drafting the full PRD.
- **PRD Validation:** After generating `prd.md`, MUST validate structure and `file:///` links:
  ```bash
  ngpowers validate-prd --file <artifact_dir>/prd.md
  ```
