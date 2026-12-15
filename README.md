# HeadlessSlicer

**Self-hosted, mobile-first "browse → slice → print" for Klipper printers.**

Find a model on Printables from your iPhone, hand it to the app, pick a quality preset, and start the print. Slicing runs on your home server with the same OrcaSlicer engine and profiles you use on the desktop. You get a push notification when the print finishes. No desktop and no cloud are involved.

> **Status: foundation in progress.** The project skeleton (backend, frontend, `make check`) and CI are merged. The Printables spike is done, and it changed how models get in (see below). Nothing is runnable for end users yet.

---

## How it works

```
 iPhone (home-screen PWA)
   │  https://print.lan  (local CA)
   ▼
 Docker host on Proxmox
   ├─ caddy    TLS + static PWA
   ├─ api      jobs, uploads, Moonraker client, Web Push
   └─ slicer   pinned OrcaSlicer CLI (headless)
   │
   ├──► Klipper / Moonraker (+ Spoolman)   upload, start, status, history
   └──► api.printables.com                 optional metadata lookup
```

## Planned features (MVP v0.1.0)

- **Import models from your phone.** Download a model in Safari as usual, then upload it in the Import tab. Pasting a Printables link shows the model's details. P1 adds a Share Sheet shortcut, "Send to HeadlessSlicer". In-app Printables browsing was dropped: Printables' bot protection blocks proxying, and we don't work around it ([findings](spikes/printables-proxy/FINDINGS.md)).
- **Server-side slicing** with your own OrcaSlicer profiles, imported from a desktop export bundle. The OrcaSlicer version is pinned to match your desktop.
- **3MF projects keep their plate layout.** Your printer, filament and process settings replace the ones embedded in the file.
- **Simple job setup.** Choose quality and filament, and toggle supports, brim and infill %.
- **Result preview** with thumbnail, time and filament estimate, warnings and a read-only 3D viewer.
- **Spoolman integration.** The active spool sets the filament profile, and the app warns when the spool won't have enough filament.
- **Safety gate.** A busy printer blocks new jobs, and a checklist must be confirmed before every print (bed clear, filament loaded, build plate).
- **Live printer status** and **push notifications** for complete, failed, cancelled and paused prints.
- **History and one-tap re-print**, read directly from Moonraker.

Out of scope for the MVP: remote access, login, multiple printers, print queue, and plate editing. See the [PRD](docs/PRD.md#non-goals-v1).

## Requirements (target)

| | |
|---|---|
| Printer | Klipper + Moonraker (Mainsail or Fluidd) |
| Filament tracking | Spoolman via Moonraker (optional, recommended) |
| Server | A Docker host (e.g. on Proxmox), ~4 vCPU, 4–8 GB RAM |
| Phone | iPhone with iOS 16.4+, app added to the home screen |
| Network | LAN only; optional outbound HTTPS to api.printables.com for link previews |

## Roadmap

Every task is a GitHub issue. **One task = one feature = one branch = one PR = one merge.**

| Milestone | Tasks | Status |
|---|---|---|
| [M0 · Spikes](https://github.com/AlexNechayev/HeadlessSlicer/milestone/1) | 5 | 🚧 1 / 5 (HS-04 ✅) |
| [M1 · Foundation](https://github.com/AlexNechayev/HeadlessSlicer/milestone/2) | 6 | 🚧 2 / 6 (HS-06 ✅ HS-07 ✅) |
| [M2 · Printer integration](https://github.com/AlexNechayev/HeadlessSlicer/milestone/3) | 4 | ⏳ Not started |
| [M3 · Profiles & slicing](https://github.com/AlexNechayev/HeadlessSlicer/milestone/4) | 5 | ⏳ Not started |
| [M4 · Model ingest & import](https://github.com/AlexNechayev/HeadlessSlicer/milestone/5) | 5 | ⏳ Not started |
| [M5 · Job flow UI](https://github.com/AlexNechayev/HeadlessSlicer/milestone/6) | 3 | ⏳ Not started |
| [M6 · Filament (Spoolman)](https://github.com/AlexNechayev/HeadlessSlicer/milestone/7) | 3 | ⏳ Not started |
| [M7 · Print start & safety](https://github.com/AlexNechayev/HeadlessSlicer/milestone/8) | 2 | ⏳ Not started |
| [M8 · Notifications](https://github.com/AlexNechayev/HeadlessSlicer/milestone/9) | 3 | ⏳ Not started |
| [M9 · History](https://github.com/AlexNechayev/HeadlessSlicer/milestone/10) | 2 | ⏳ Not started |
| [M10 · MVP release v0.1.0](https://github.com/AlexNechayev/HeadlessSlicer/milestone/11) | 3 | ⏳ Not started |
| [M11 · Polish v0.2.0](https://github.com/AlexNechayev/HeadlessSlicer/milestone/12) | 5 | ⏳ Not started |

**Progress: 3 / 46 tasks merged** (HS-25 dropped). Full list with branches and dependencies: [docs/TASKS.md](docs/TASKS.md).

## Documentation

- [Product Requirements Document](docs/PRD.md): problem, decisions, features, user flows, edge cases
- [Task breakdown](docs/TASKS.md): milestones, tasks, branch names, dependencies, workflow

## Development workflow

1. Pick the lowest-numbered open task whose dependencies are merged.
2. Branch from `main` as `<type>/hs-NN-<slug>` (`spike`, `feat`, `chore` or `docs`).
3. Open a PR titled `HS-NN: <title>` with `Closes #<issue>`. The PR template has the checklist.
4. Squash-merge when CI is green. Update this README in the same PR if what the app can do, or how to run it, changed.

## Getting started

For development: `make install && make check` (needs uv, Node 24, pnpm). The app is not usable end to end yet. Setup instructions will arrive with [HS-41 · Setup and upgrade guide](https://github.com/AlexNechayev/HeadlessSlicer/issues/42).
