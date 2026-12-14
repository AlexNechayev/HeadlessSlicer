# ADR 0001: Technology stack

- **Status:** Accepted
- **Date:** 2026-12-14
- **Task:** HS-06 (#7)

## Context

HeadlessSlicer is a self-hosted service that lets a phone browse Printables, slice a
model on a server with a pinned OrcaSlicer CLI, and start the print on a Klipper
printer through Moonraker (PRD §4). It has three parts: a PWA used mainly from iPhone
Safari, an API that orchestrates jobs and talks to Moonraker, and a slicer worker image.

What the stack has to support:

- **Backend:** 3MF/STL ingest and inspection, Web Push (VAPID) to iOS, an async HTTP and
  WebSocket client for Moonraker, a reverse proxy for Printables, and a small SQLite store.
- **Frontend:** an installable PWA with a service worker, an app shell that becomes
  interactive in under 2 s on the LAN (PRD §8), and a three.js model viewer. It runs on a
  phone, so the bundle size matters.
- **Team:** one maintainer, so we want few moving parts, fast feedback and one command to
  lint and test everything.

PRD §4 suggested Python 3.12 + FastAPI and "Vite + Svelte or React" without committing.

## Decision

| Area | Choice |
|---|---|
| Backend | Python 3.12, FastAPI (async), uvicorn; managed with **uv** (`uv.lock` committed) |
| Backend quality | **ruff** for lint and format; **pytest** with an httpx `AsyncClient` over `ASGITransport` |
| Frontend | **Svelte 5** + TypeScript on plain **Vite** (no SvelteKit); **pnpm** (`pnpm-lock.yaml` committed) |
| Frontend quality | **vitest** + `@testing-library/svelte` (jsdom); **ESLint** (flat config, typescript-eslint, eslint-plugin-svelte); **Prettier** with `prettier-plugin-svelte`; **svelte-check** |
| Runtimes | Python 3.12 (`backend/.python-version`), Node 24 (`.nvmrc`), pnpm pinned via `packageManager` |
| Slicer | Separate worker image in `slicer/`, defined by HS-08/HS-18 from the HS-01 spike |
| Task runner | Root `Makefile` (`install`, `lint`, `format`, `test`, `check`) |

Layout: `backend/src/headlessslicer/` (src layout), `frontend/src/`, `slicer/`, `docs/adr/`.

### Why Python for the backend

The hard parts of the backend are libraries, not request handling. Python has the
mature options for each of them: `lib3mf` and `trimesh` for 3MF/STL parsing and mesh
checks, `pywebpush` for VAPID Web Push, and `httpx`/`websockets` for Moonraker. Most of
the Klipper and Moonraker ecosystem is also Python, so examples and tooling carry over.
FastAPI gives async I/O, typed request models and OpenAPI docs with little code. uv
makes the environment reproducible and fast to set up, locally and in CI.

### Why Svelte for the frontend

The PWA runs on an iPhone over Wi-Fi and has to feel instant. Svelte compiles
components into small, framework-light JavaScript, which keeps the app shell small and
quick to start. Svelte 5 runes give simple, explicit reactivity for live printer status.
Plain Vite instead of SvelteKit keeps the app a static SPA that Caddy can serve directly.
We do not need SSR or server routes, because the FastAPI backend owns the API, and
`vite-plugin-pwa` (added in HS-11) works directly with Vite.

## Alternatives considered

- **React (+ Vite) instead of Svelte.** It has the biggest ecosystem and hiring pool,
  and `react-three-fiber` is a good fit for the viewer. We rejected it because the
  runtime adds noticeable weight to a phone-first PWA, and hooks/effects add more
  ceremony than this small app needs. three.js works the same from Svelte.
- **SvelteKit instead of plain Vite.** It adds routing, SSR and adapters we would not
  use, since the app is a static SPA behind Caddy with a separate API. Its service-worker
  conventions would also work against `vite-plugin-pwa`.
- **Node/TypeScript backend (Fastify or Hono).** One language across the repo and shared
  types are attractive. We rejected it because the 3MF/mesh tooling is weaker in Node:
  nothing there matches `trimesh` for mesh inspection and repair, and the Python `lib3mf`
  bindings are the most used and documented. Web Push and Moonraker clients exist in both
  languages, so they did not decide it.
- **Poetry or pip-tools instead of uv.** Both work, but uv is faster, installs the
  Python version itself and has a lockfile with a simple CI story.
- **Black + flake8 + isort instead of ruff.** ruff replaces all three with one fast tool.
- **just/Taskfile instead of Make.** They are nicer to write, but Make is already on
  every dev machine and CI runner, so it needs no extra install.

## Consequences

- There are two languages and two toolchains, so contributors need uv and Node 24 +
  pnpm. `make install && make check` hides most of that.
- The API contract between the backend and the frontend is not shared by types. If it
  starts to drift, we can generate TypeScript types from FastAPI's OpenAPI schema later.
- CI (HS-07) needs both toolchains and should run the same `make` targets, caching the uv
  and pnpm stores.
- The slicer stays isolated in its own image, so OrcaSlicer upgrades don't touch the API
  image.
- TypeScript is pinned to 6.0.x for now, because typescript-eslint does not support
  TypeScript 7 yet.
