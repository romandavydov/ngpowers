---
name: ngpowers-bundle-optimizer
description: 'Audit and shrink React/Next.js JS/CSS bundles (Vite/Rolldown, Webpack, Rspack, Turbopack). Use for slow load or bloat. Triggers: bundle, code splitting, бандл, чанки.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Bundle Optimizer (`ngpowers-bundle-optimizer`)

Audit and shrink JS/CSS bundles in **React SPAs** (Vite 8+/Rolldown, legacy Vite/Rollup, Webpack 5, Rspack 2) and **Next.js 15/16+** (App Router/Turbopack).

## 1. Preconditions & Failure Handling (Fail-Closed)

1. Inspect `package.json`, workspace root, lockfile, and bundler config (`vite|webpack|rspack|next.config.*`) first.
2. MUST NOT run `npm install` or `npx -y`. Invoke local analyzers via `npm exec --no -- <bin>`.
3. If `node_modules`, analyzer binary, or `stats.json` is missing/corrupt, or the build fails: **STOP**, report the exact error, and propose an explicit command for user approval. MUST NOT guess bundle sizes.
4. **Verify Before Claim:** Run a real production build before and after edits (`ngpowers triage-frontend build`, or the project build script when stats flags are needed) and report measured deltas.

## 2. Bundler Analysis & Default Budgets

Read [references/bundler-configs.md](references/bundler-configs.md) for config templates, legacy bundlers (Vite <=7, Webpack 5/CRA, Next.js Webpack), heavy-library watchlist, or lazy/preload adapters.

- **Vite 8+ (Rolldown):** `@vitejs/devtools-rolldown` or `bundleAnalyzerPlugin` (`rolldown/experimental`, `format: 'md'|'json'`).
- **Next.js 16.4+ (Turbopack):** `next build --analyze` or `next analyze` (16.1–16.3: `next experimental-analyze`).
- **Rspack 2.0+:** Rsdoctor 2.0 (`@rsdoctor/rspack-plugin`), Agent CLI (`rsdoctor-data.json`), `rsdoctor-action` CI diff. *(Dropped Webpack and Rspack 1.x.)*
- **Audit targets:** heaviest initial JS/CSS chunks, accidental static imports, duplicate dependency versions, and circular deps (`npm exec --no -- madge --circular src`).
- **Default Budgets** *(override via CI / `size-limit` / CWV)*: initial JS `<= 150 KB` gzip (`<= 125 KB` br / `<= 450 KB` raw); route JS `<= 50 KB` gzip. Keep exports, charts, 3D, editors, croppers, and hidden modals out of initial chunks.

## 3. JS & CSS Optimization Rules

- **On-Demand Import:** Load action-only libs (Excel/PDF/PNG/ZIP) via `await import(...)` in handlers, never top-level. *CVE:* npm `xlsx@0.18.5` is unmaintained — prefer `exceljs` or `cdn.sheetjs.com`; delegate CVEs to `ngpowers-js-security-scanner` *(when enabled by profile)*.
- **Code Splitting:** Lazy-load heavy routes, charts, editors, croppers, inactive tabs, and modals (`React.lazy` + `<Suspense>` / `next/dynamic` `{ ssr: false }`). Gate feature-flagged code (`bundle-conditional`) and prefetch on `onMouseEnter`/`onFocus`.
- **Third-Party & Paths:** Defer non-critical third-party scripts/analytics until after hydration (`bundle-defer-third-party`). Keep dynamic imports statically analyzable (`bundle-analyzable-paths`); avoid broad globs.
- **Barrels & `sideEffects`:** Do not mix primitives and heavy widgets in `index.ts` barrels; import directly. Keep `"sideEffects"` conservative (`["*.css", "*.scss", "./src/polyfills.ts"]`); verify CSS, fonts, polyfills, and i18n before `false`.
- **CSS & Fonts:** Check CSS chunk sizes/duplicates; in Tailwind v4 + Lightning CSS monorepos, scan shared UI sources via `@source` in the app. Prune unused `@fontsource` weights/subsets and keep CSS splitting enabled.
- **Chunk Resilience:** Break circular deps before splitting vendors; guard stale Vite chunk 404s via loop-safe `vite:preloadError`.

## 4. Bundler Config Rules

- **Vite 8+ (Rolldown):** `build.rolldownOptions.output.codeSplitting.groups` with strict `/[\\/]node_modules[\\/]<pkg>[\\/]/` regexes (MUST NOT use deprecated `manualChunks`/`advancedChunks`). Keep `@radix-ui` and `lucide-react` separate.
- **Webpack 5 / Rspack 2:** `optimization.splitChunks.cacheGroups` (`usedExports: true`, `chunks: 'async'` for charts) and `resolve.dedupe`.
- **Next.js 15/16+ (RSC):** Push `'use client'` to interactive leaves; MUST NOT pass oversized unused i18n JSON or server SDKs via client props. Add only non-default barrel packages to `experimental.optimizePackageImports` (`lucide-react`, `recharts`, `date-fns`, `lodash-es`, `@mui/material` are built in).
- **Source Maps:** Preserve production observability (prefer `sourcemap: 'hidden'` over `false`).

## 5. Scope Boundaries

- Scope: JS/CSS bundle composition, splitting, and build verification.
- Delegate architecture, state, `loading.tsx`, a11y to `ngpowers-frontend` *(when enabled by profile)*.
- Delegate `npm audit`, CVE triage, XSS, and auth storage to `ngpowers-js-security-scanner` *(when enabled by profile)*.
- MUST NOT install packages, disable source maps, or remove polyfills without user approval.

## 6. Bundle Metrics Report Template

*(Omit machine-specific absolute user paths.)*

```markdown
### Bundle Metrics Report
* **App & Bundler**: [<path> | Vite/Rolldown | Vite/Rollup | Webpack 5 | Rspack 2 | Next.js]
* **Verification Command**: `<ngpowers triage-frontend build | analyze cmd>`
* **Status**: [Passed / Needs Splitting / Blocked — missing stats]

| Metric | Before (raw / gzip / br) | After (raw / gzip / br) | Delta |
| --- | --- | --- | --- |
| Initial JS | `<r>/<g>/<b>` | `<r>/<g>/<b>` | `<d>` |
| Initial CSS | `<r>/<g>/<b>` | `<r>/<g>/<b>` | `<d>` |

#### Top 5 Heavy Chunks
1. `<chunk>` (`<raw>/<gzip>`) — Cause: `<cause>` -> Fix: `<fix>`

#### Checklist
- [ ] Action-only libs on-click `await import()`; CVEs flagged
- [ ] Charts, editors, modals lazy-loaded; third-party scripts deferred
- [ ] Barrels split; `"sideEffects"` verified against CSS/polyfills/i18n
- [ ] CSS duplicates, Tailwind v4 `@source`, and font subsets checked
- [ ] Circular deps and `vite:preloadError` guard checked
```
