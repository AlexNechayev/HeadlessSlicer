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
