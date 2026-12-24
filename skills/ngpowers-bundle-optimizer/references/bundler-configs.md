# Bundler Configuration, Watchlist & Adapter Snippets (`ngpowers-bundle-optimizer`)

Read this file when editing bundler configs, inspecting legacy bundlers (Vite <=7, Webpack 5/CRA, Next.js Webpack), checking the heavy-library watchlist, or implementing lazy-load/preload adapters.

## 1. Heavy-Library Audit Watchlist

| Library / Pattern | Typical Risk | Recommended Fix |
| --- | --- | --- |
| `xlsx` (npm `0.18.5`) | Huge initial chunk + unmaintained npm package with known CVEs | Move to on-click `await import()`; migrate to `exceljs` or official `cdn.sheetjs.com` tarballs |
| `exceljs`, `jspdf`, `pdfjs-dist`, `jszip`, `html-to-image` | Export/document engines pulled into initial route | On-demand `await import(...)` inside event handlers |
| `recharts`, `chart.js`, `echarts`, `lightweight-charts`, `d3-*` | Visualization graph bundled eagerly | `React.lazy` + `<Suspense>` or `next/dynamic({ ssr: false })`; isolate async vendor chunk |
| `three`, `monaco-editor`, `cropperjs` | Heavy WebGL/editor/canvas runtimes | Route- or modal-level lazy loading |
| Full `lodash`, `moment` | Dead locales and unused helpers | Direct subpath imports, `lodash-es`, or lighter alternatives (`date-fns`, `dayjs`, native `Intl`) |
| Un-shaken icon packs (`lucide-react`, `@mui/icons-material`) | Barrel bloat in dev/non-optimized builds | Direct imports or framework transforms (`optimizePackageImports` where not built in) |

## 2. Legacy Bundler Diagnostics

- **Vite <=7 (Rollup legacy):** Use `rollup-plugin-visualizer` (`stats.html`) or locally installed `npm exec --no -- vite-bundle-visualizer`; inspect `dist/assets/*.{js,css}`.
- **Webpack 5 (and legacy CRA):** Generate stats JSON first (e.g., `webpack --profile --json=build/bundle-stats.json` or the project's `--stats` script), then inspect via `npm exec --no -- webpack-bundle-analyzer build/bundle-stats.json` (or Rsdoctor 1.x). Note that Rsdoctor 2.0 dropped Webpack and Rspack 1.x support.
- **Next.js (Webpack fallback):** Use `@next/bundle-analyzer` with `ANALYZE=true npm run build` (`client.html`, `nodejs.html`, `edge.html`).

## 3. Vite 8+ / Rolldown (`vite.config.ts`)

Use native `rolldownOptions.output.codeSplitting.groups` (do not use deprecated `manualChunks` or `advancedChunks`). Keep unrelated UI packages in separate groups so changes do not invalidate caches together, and preserve your project's source-map observability setting (`'hidden'` instead of `false`).

```ts
// vite.config.ts (Vite 8+ / Rolldown)
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { bundleAnalyzerPlugin } from 'rolldown/experimental';

export default defineConfig({
  plugins: [
    react(),
    // Optional: emit machine-readable analysis ('md' or 'json')
    process.env.ANALYZE === 'true' &&
      bundleAnalyzerPlugin({
        fileName: 'bundle-analysis.md',
        format: 'md',
      }),
  ].filter(Boolean),
  build: {
    target: 'es2022',
    sourcemap: 'hidden', // Keep project observability policy; do not force false
    chunkSizeWarningLimit: 500,
    rolldownOptions: {
      output: {
        codeSplitting: {
          groups: [
            {
              name: 'vendor-react',
              test: /[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom)[\\/]/,
            },
            {
              name: 'vendor-charts',
              test: /[\\/]node_modules[\\/](recharts|d3-[^\\/]+)[\\/]/,
            },
            {
              name: 'vendor-radix',
              test: /[\\/]node_modules[\\/]@radix-ui[\\/]/,
            },
          ],
        },
      },
    },
  },
});
```

## 4. Vite <=7 / Rollup Legacy (`vite.config.ts`)

Use strict regex package boundaries instead of loose substring checks (`id.includes('recharts')` can accidentally match unrelated packages):

```ts
// vite.config.ts (Vite <=7 / Rollup)
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

const REACT_RE = /[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom)[\\/]/;
const CHARTS_RE = /[\\/]node_modules[\\/](recharts|d3-[^\\/]+)[\\/]/;
const RADIX_RE = /[\\/]node_modules[\\/]@radix-ui[\\/]/;

export default defineConfig({
  plugins: [react()],
  build: {
    target: 'es2022',
    sourcemap: 'hidden', // Keep project observability policy; do not force false
    chunkSizeWarningLimit: 500,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (REACT_RE.test(id)) return 'vendor-react';
          if (CHARTS_RE.test(id)) return 'vendor-charts';
          if (RADIX_RE.test(id)) return 'vendor-radix';
        },
      },
    },
  },
});
```

## 5. Webpack 5 / Rspack 2 (`optimization.splitChunks`)

- **Rspack 2.0+:** Pair with **Rsdoctor 2.0** (`@rsdoctor/rspack-plugin`) + Rsdoctor Agent CLI (`rsdoctor-data.json`), `rsdoctor-action` CI diff, and `resolve.dedupe`.
- **Webpack 5 (and legacy CRA):** See Section 2 for stats generation and analyzer invocation.

```js
optimization: {
  usedExports: true,
  splitChunks: {
    chunks: 'all',
    maxInitialRequests: 25,
    minSize: 20000,
    cacheGroups: {
      reactVendor: {
        test: /[\\/]node_modules[\\/](react|react-dom|react-router|react-router-dom)[\\/]/,
        name: 'vendor-react',
        priority: 40,
      },
      chartsVendor: {
        test: /[\\/]node_modules[\\/](recharts|echarts|lightweight-charts)[\\/]/,
        name: 'vendor-charts',
        chunks: 'async',
        priority: 30,
      },
    },
  },
},
```

## 6. Next.js 15/16+ (`next.config.ts`)

- **Turbopack analysis:**
  - Next.js 16.5+: `next build --analyze` or `next analyze`
  - Next.js 16.1–16.3: `next experimental-analyze`
- **Webpack fallback:** `@next/bundle-analyzer` with `ANALYZE=true npm run build`.
- **`optimizePackageImports`:** Next.js already auto-optimizes `lucide-react`, `recharts`, `date-fns`, `lodash-es`, `ramda`, `antd`, `rxjs`, `@mui/material`, `@mui/icons-material`, `@tabler/icons-react`, `react-icons/*`, etc. Add only custom or non-default barrel packages:

```ts
// next.config.ts
import type { NextConfig } from 'next';

const nextConfig: NextConfig = {
  experimental: {
    optimizePackageImports: [
      // Add only custom/internal or non-default barrel-heavy packages:
      // '@my-org/ui-kit',
    ],
  },
};

export default nextConfig;
```

## 7. Lazy-Loading, Prefetch & `vite:preloadError` Adapters

### On-Demand Action Import (Event Handlers)
```tsx
const handleExportExcel = async () => {
  // Prefer exceljs over unmaintained npm xlsx@0.18.5
  const ExcelJS = await import('exceljs');
  // build and download workbook...
};

const handleShareCardImage = async () => {
  const { toPng } = await import('html-to-image');
  // generate PNG...
};
```

### `React.lazy` + `<Suspense>` (SPA) & Named Export Adapter
```tsx
import { lazy, Suspense } from 'react';

const HeavyAnalyticsChart = lazy(() => import('@/components/charts/HeavyAnalyticsChart'));
const UserModal = lazy(() =>
  import('@/components/modals/UserModal').then((m) => ({ default: m.UserModal }))
);

export function AnalyticsSection() {
  return (
    <Suspense fallback={<div className="h-64 animate-pulse rounded-xl bg-muted" />}>
      <HeavyAnalyticsChart />
    </Suspense>
  );
}
```

### Next.js `next/dynamic` (Client-Only Heavy Widget)
```tsx
import dynamic from 'next/dynamic';

const HeavyAnalyticsChart = dynamic(
  () => import('@/components/charts/HeavyAnalyticsChart'),
  { ssr: false, loading: () => <div className="h-64 animate-pulse rounded-xl bg-muted" /> }
);
```

### Prefetch Lazy Chunk on Hover / Focus
```tsx
const preloadChart = () => import('@/components/charts/HeavyAnalyticsChart');
// <button onMouseEnter={preloadChart} onFocus={preloadChart} onClick={() => setOpen(true)}>Open chart</button>
```

### Loop-Guarded `vite:preloadError` Listener (Vite SPA)
Prevents blank screens when an open tab requests old hashed chunks after a new deploy:

```ts
// main.tsx
window.addEventListener('vite:preloadError', (event) => {
  const storageKey = 'vite-reload-retry-ts';
  const lastReload = Number(sessionStorage.getItem(storageKey) || 0);
  const now = Date.now();

  if (now - lastReload > 60_000) {
    sessionStorage.setItem(storageKey, String(now));
    window.location.reload();
  } else {
    console.error('Chunk preload failed after recent reload; skipping retry.', event);
  }
});
```
