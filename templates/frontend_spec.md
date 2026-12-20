---
id: SPEC-FE-001
service: app-name
version: 1.0.0
type: frontend
status: active
---

# Living Specification: [Frontend App Name] ([app-name])

> [!IMPORTANT]
> Referential Living Specification for frontend applications (PSDD).
> Single source of truth for layer layout, UI components, client state, and API integration.
>
> **APPLICABILITY:** Web and mobile apps (`package.json` with React, Next.js, Vue, Vite, Angular, Svelte, React Native, TailwindCSS, or `src/app`, `src/pages`, `src/widgets`, `src/features`).
>
> **GROUND TRUTH RULES:**
> 1. **Do not paste** raw JSX/TSX components or long stylesheets. Link to repository files (`file:///...`).
> 2. **Recursive granularity:** Document **all nested layers/modules** (`app/`, `widgets/`, `features/`, `entities/`, `shared/`) and **key architectural files** (`layout.tsx`, `page.tsx`, widgets, stores, API clients). Skip tests, small helper types, and generated artifacts.
> 3. **Read-Before-Describe:** Inspect shared workspace UI packages on disk before documenting their stack or state management.

---

## 1. Application Overview & Audience
* **Business Goal:** [e.g., Customer portal and operations dashboard]
* **Target Roles:** [End users, Operators, Admins]
* **Backend APIs:** [Auth Service, Core API Service, Notification Service]

---

## 2. Codebase Topology, Layers & Key Modules
* **Stack & Architecture:** [Next.js App Router / React / Feature-Sliced Design (FSD) / TailwindCSS]

### Layers, Subpackages & Key Modules

* **[src/app/](file:///src/app/)** — Next.js App Router routes, providers, layouts (`layout.tsx`), and pages (`page.tsx`).
* **[src/widgets/](file:///src/widgets/)** — Self-contained composite UI blocks.
    - **[src/widgets/header/](file:///src/widgets/header/)** — Application header and navigation.
* **[src/features/](file:///src/features/)** — Interactive user workflows.
    - **[src/features/auth/](file:///src/features/auth/)** — Sign-in and registration forms/flows.
* **[src/entities/](file:///src/entities/)** — Domain entities with display cards and local state.
* **[src/shared/](file:///src/shared/)** — Reusable infrastructure layer:
    - **[src/shared/ui/](file:///src/shared/ui/)** — Base UI primitives (Button, Modal, Input).
    - **[src/shared/api/](file:///src/shared/api/)** — API clients and request helpers.
    - **[src/shared/lib/](file:///src/shared/lib/)** — Hooks and utility modules.

---

## 3. Client State & Context
* **State Manager:** [Zustand / React Context / TanStack Query]
* **Stores:**
    - [Auth Store](file:///src/entities/user/) — User session, tokens, and profile.
    - [UI Store](file:///src/shared/lib/) — Global UI state (theme, modals).

---

## 4. Design System & Styling
* **Styling Tech:** [TailwindCSS / Vanilla CSS / CSS Modules]
* **Design Tokens:** [globals.css](file:///src/app/globals.css)

---

## 5. Maintenance Rules
> [!IMPORTANT]
> **Current State Only (No in-spec changelog):**
> Keep layers, features, and widgets in current state: add new items, overwrite changes in place, delete removed items.
> **DO NOT** keep a changelog inside `frontend_spec.md` (Git holds history; `Micro-ADR` holds rationale).
