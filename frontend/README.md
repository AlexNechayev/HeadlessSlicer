# HeadlessSlicer frontend

Svelte 5 + TypeScript on Vite, managed with [pnpm](https://pnpm.io/). Node 24 (see the root `.nvmrc`).

```sh
pnpm install   # install deps from pnpm-lock.yaml
pnpm dev       # dev server on :5173
pnpm lint      # eslint + prettier --check
pnpm check     # svelte-check + tsc
pnpm test      # vitest
pnpm build     # production build into dist/
```

Or use the root `Makefile` (`make install`, `make check`).

## Structure

- `src/routes.ts`: the bottom tabs (Import · Printer · History · Settings). To add a tab, add a
  page in `src/pages/` and an entry here. Routes are hashes (`#/printer`); the tiny router is
  `src/lib/router.svelte.ts`.
- `src/sw.ts`: the service worker, built by `vite-plugin-pwa` (`injectManifest`). It precaches
  the app shell and never handles `/api/*` or `/browse/*` (`src/lib/network-only.ts`). Add new
  handlers such as `push` at the bottom of the file.
- `src/lib/connectivity.svelte.ts`: probes the server on start, on Retry and when the device
  comes back online; the app shows "Server unreachable" with a Retry button while it is down.
- `public/`: icons and `favicon.svg`. `pnpm icons` regenerates the PNG icons.

`pnpm build && pnpm preview` serves the production build with the service worker on :4173.
