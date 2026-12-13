# Bundler Configuration Snippets (`ngpowers-bundle-optimizer`)

## 1. Vite / Rollup (`vite.config.ts`)
Split stable React core and heavy visualization/UI libraries into isolated chunks so business-code deploys preserve vendor HTTP caches:

```ts
// vite.config.ts
import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  build: {
    target: 'es2022',
    sourcemap: false,
    chunkSizeWarningLimit: 500,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (!id.includes('node_modules')) return;
          if (id.includes('react-dom') || id.includes('react-router') || id.includes('/react/')) {
            return 'vendor-react';
          }
          if (id.includes('recharts') || id.includes('d3-')) {
            return 'vendor-charts';
          }
          if (id.includes('@radix-ui') || id.includes('lucide-react')) {
            return 'vendor-ui';
          }
        },
      },
    },
  },
});
```

## 2. Webpack / Rspack (`optimization.splitChunks`)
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
}
```

## 3. Next.js 15/16+ (`next.config.ts`)
```ts
experimental: {
  optimizePackageImports: [
    'lucide-react',
    'recharts',
    'date-fns',
    '@radix-ui/react-dialog',
    '@radix-ui/react-dropdown-menu',
    '@radix-ui/react-select',
    '@radix-ui/react-tabs',
    '@radix-ui/react-tooltip',
    '@radix-ui/react-popover',
  ],
}
```
