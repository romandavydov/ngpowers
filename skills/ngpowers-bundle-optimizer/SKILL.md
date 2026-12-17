---
name: ngpowers-bundle-optimizer
description: 'Audits and optimizes JS/CSS build chunks (Vite/Rollup, Webpack, Rspack, Next.js Turbopack) via code splitting, tree-shaking, and manualChunks (2026 standards). Triggers: bundle, vite, webpack, бандл, чанки.'
license: MIT
metadata:
  author: Roman Davydov <roman@ngpowers.dev>
---

# Bundle Optimizer (`ngpowers-bundle-optimizer` — React SPA & Next.js 2026)

Guides auditing and shrinking client JS/CSS bundles in **pure React SPAs (Vite / Rollup / Webpack / Rspack)** and **Next.js 15/16+ (App Router / Turbopack)** via code-splitting, tree-shaking, and chunk isolation.

---

## 1. Bundle Audit & Bundler Detection

Identify the bundler from `package.json` and config files (`vite.config.ts`, `webpack.config.js`, `rspack.config.js`, `next.config.ts`):

- **Analysis tools by stack:**
  - **Pure React (Vite / Rollup):** `rollup-plugin-visualizer` (`stats.html`) or `vite-bundle-visualizer`:
    ```bash
    npm exec --no -- vite-bundle-visualizer
    ```
    Inspect generated `dist/assets/*.js` and import graphs.
  - **Pure React (Webpack / Rspack / CRA):** `webpack-bundle-analyzer` or `@rsdoctor/rspack-plugin`:
    ```bash
    npm exec --no -- webpack-bundle-analyzer build/bundle-stats.json
    ```
  - **Next.js (Webpack / Turbopack):** `@next/bundle-analyzer` or inspect `.next/static/chunks` and `.next/build-manifest.json`:
    ```bash
    ANALYZE=true npm run build
    ```
- **Audit targets:**
  - Heaviest chunks and accidental static imports of large libraries (`xlsx`, `recharts`, `chart.js`, `three`, `monaco-editor`, `pdfjs-dist`, `html-to-image`, `cropperjs`, full `lodash`, `moment`, un-shaken `lucide-react` / `@mui/icons-material`).
  - Duplicate versions of the same dependency bundled together.
- **2026 Performance Budgets:**
  - **Initial / First Load JS:** Target <= 150 KB gzip (<= 450 KB raw).
  - **Route Chunk:** <= 50 KB gzip for public routes. Export tools, charts, 3D/Canvas engines, code editors, image croppers, and hidden modals MUST NOT enter initial route chunks.

---

## 2. Universal Optimization Patterns (React SPA & Next.js)

### A. On-Demand Action Import (Dynamic `import()` in Event Handlers)
- **Rule:** If a heavy library runs only on user action (Excel export `xlsx`, PNG/PDF via `html-to-image` / `jspdf`, ZIP via `jszip`), static top-level imports (`import * as XLSX from 'xlsx'`) are **FORBIDDEN**.
- **Standard (0 KB in initial bundle):**
  ```tsx
  const handleExportExcel = async () => {
    const XLSX = await import('xlsx');
    // perform export...
  };

  const handleShareCardImage = async () => {
    const { toPng } = await import('html-to-image');
    // generate PNG...
  };
  ```

### B. Lazy-Loading Routes, Heavy Widgets & Hidden Panels (Code Splitting)
- **Rule:** Charts (`recharts`, `lightweight-charts`, `echarts`), photo croppers (`cropperjs`), rich/code editors, route pages, heavy modals, inactive tabs (`TabsContent`), and admin panels MUST load lazily.
- **1. Pure React (Vite / Webpack / React Router) — `React.lazy` + `<Suspense>`:**
  ```tsx
  import { lazy, Suspense } from 'react';

  // Lazy chunk for page or heavy chart component
  const HeavyAnalyticsChart = lazy(() => import('@/components/HeavyAnalyticsChart'));
  const AdminDashboardPage = lazy(() => import('@/pages/AdminDashboardPage'));

  export function AnalyticsSection() {
    return (
      <Suspense fallback={<div className="h-64 animate-pulse rounded-xl bg-muted" />}>
        <HeavyAnalyticsChart />
      </Suspense>
    );
  }
  ```
  *Named export adapter for `React.lazy`:*
  ```tsx
  const UserModal = lazy(() =>
    import('@/components/UserModal').then((m) => ({ default: m.UserModal }))
  );
  ```
- **2. Next.js — `next/dynamic`:**
  ```tsx
  import dynamic from 'next/dynamic';

  const HeavyAnalyticsChart = dynamic(
    () => import('@/components/HeavyAnalyticsChart'),
    { ssr: false, loading: () => <div className="h-64 animate-pulse rounded-xl bg-muted" /> }
  );
  ```

### C. Eliminating Barrel Files (`index.ts`) & Tree-Shaking
- **Barrel-file hazard (Vite & Webpack):** A local `src/components/index.ts` re-exporting 50 components (one importing `recharts` or `xlsx`) pulls the entire heavy graph into pages importing only `import { Button } from '@/components'`.
- **Fix:** Avoid monolithic barrel `index.ts` files mixing lightweight primitives and heavy widgets. Import heavy modules via direct paths (`@/components/charts/HeavyChart`) and declare `"sideEffects": false` (or `["*.css"]`) in `package.json`.

---

## 3. Bundler-Specific Optimizations

Full config templates live in [`references/bundler-configs.md`](references/bundler-configs.md):

- **Pure React on Vite / Rollup (`vite.config.ts`):** Configure `build.rollupOptions.output.manualChunks` to isolate `vendor-react`, `vendor-charts`, and `vendor-ui` chunks, and prefetch lazy chunks on `onMouseEnter` / `onFocus`:
  ```tsx
  const loadChartChunk = () => import('@/components/HeavyAnalyticsChart');
  // <button onMouseEnter={loadChartChunk} onClick={() => setOpen(true)}>Open chart</button>
  ```
- **Pure React on Webpack / Rspack:** Configure `optimization.splitChunks.cacheGroups` (`usedExports: true`) to separate framework and async chart vendors.
- **Next.js 15/16+ (`next.config.ts` & RSC Boundaries):** Enable `experimental.optimizePackageImports` for icon/UI/chart libraries, push `'use client'` boundaries down to interactive leaves, and MUST NOT pass oversized unused JSON dictionaries (`next-intl` / `i18n`) or server SDKs through client props.

---

## 4. Bundle Metrics Report Template

```markdown
### Bundle Metrics Report

* **App & Bundler**: [<app_path> | Vite / Webpack / Rspack / Next.js]
* **Bundle Budget Status**: [Passed / Needs Chunk Splitting]

#### Top Heavy Chunks & Root Causes
1. `<chunk_name>` (`<size> KB raw / <gzip> KB gzip`) — Cause: `<library / monolithic component / barrel index.ts>` -> Fix: `<On-Demand import() / React.lazy / next/dynamic / manualChunks>`

#### Optimization Checklist
- [ ] Action-only libraries (`xlsx`, `html-to-image`, `jspdf`, etc.) moved to on-click `await import()`
- [ ] Heavy charts (`recharts`), editors, croppers (`cropperjs`), and hidden modals wrapped in `React.lazy` + `<Suspense>` (or `next/dynamic`)
- [ ] Monolithic barrel files (`index.ts`) mixing light primitives and heavy widgets removed
- [ ] Vendor chunk splitting configured (`manualChunks` in Vite / `splitChunks` in Webpack / `optimizePackageImports` & `'use client'` boundaries in Next.js)
```
