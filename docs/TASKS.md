# HeadlessSlicer — Task breakdown

Derived from [PRD.md](PRD.md). Each task is small enough for one focused PR.

## Workflow: task = feature = branch = PR = merge

1. **Pick** the lowest-numbered open task whose dependencies are merged.
2. **Branch** from `main` using the task's branch name: `<type>/hs-NN-<slug>` (`spike`, `feat`, `chore`, `docs`).
3. **Build** only what the task's acceptance criteria say. Anything else becomes a new issue.
4. **PR** titled `HS-NN: <title>`, body contains `Closes #<issue>`, the acceptance checklist, and a test plan.
5. **Merge** with squash once CI is green. The branch is deleted automatically.
6. **README**: if the merge changes what the app can do or how to run it, update the README in the same PR.

Spikes produce `spikes/<name>/FINDINGS.md` and may change later tasks; update the affected issues when they do.

Issues: [https://github.com/AlexNechayev/HeadlessSlicer/issues](https://github.com/AlexNechayev/HeadlessSlicer/issues) · Milestones: [https://github.com/AlexNechayev/HeadlessSlicer/milestones](https://github.com/AlexNechayev/HeadlessSlicer/milestones)

## M0 · Spikes

Settle the riskiest unknowns before building UI (PRD §10 Phase 0).

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-01](https://github.com/AlexNechayev/HeadlessSlicer/issues/2) | Run OrcaSlicer CLI headless in Docker | P0 | `spike/hs-01-orca-cli-docker` | — |
| [HS-02](https://github.com/AlexNechayev/HeadlessSlicer/issues/3) | Slice 3MF projects keeping plate layout | P0 | `spike/hs-02-orca-3mf-plates` | HS-01 |
| [HS-03](https://github.com/AlexNechayev/HeadlessSlicer/issues/4) | Resolve exported Orca profile inheritance | P0 | `spike/hs-03-orca-profile-resolve` | HS-01 |
| [HS-04](https://github.com/AlexNechayev/HeadlessSlicer/issues/5) | Embed Printables through a reverse proxy | P0 | `spike/hs-04-printables-proxy` | — |
| [HS-05](https://github.com/AlexNechayev/HeadlessSlicer/issues/6) | iOS PWA push over a local CA | P0 | `spike/hs-05-ios-pwa-push` | — |

## M1 · Foundation

Repo scaffold, CI, Docker Compose, HTTPS, API skeleton, PWA shell.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-06](https://github.com/AlexNechayev/HeadlessSlicer/issues/7) | Scaffold backend, frontend and slicer packages | P0 | `chore/hs-06-repo-scaffold` | — |
| [HS-07](https://github.com/AlexNechayev/HeadlessSlicer/issues/8) | CI: lint, test and build on every PR | P0 | `chore/hs-07-ci` | HS-06 |
| [HS-08](https://github.com/AlexNechayev/HeadlessSlicer/issues/9) | Docker Compose stack | P0 | `feat/hs-08-docker-compose` | HS-01, HS-06 |
| [HS-09](https://github.com/AlexNechayev/HeadlessSlicer/issues/10) | Local CA certificates and Caddy HTTPS | P0 | `feat/hs-09-local-https` | HS-05, HS-08 |
| [HS-10](https://github.com/AlexNechayev/HeadlessSlicer/issues/11) | API skeleton: config, health, storage, logging | P0 | `feat/hs-10-api-skeleton` | HS-06 |
| [HS-11](https://github.com/AlexNechayev/HeadlessSlicer/issues/12) | PWA shell with tabs and offline page | P0 | `feat/hs-11-pwa-shell` | HS-06 |

## M2 · Printer integration

Moonraker client, live status, Printer tab, connection settings.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-12](https://github.com/AlexNechayev/HeadlessSlicer/issues/13) | Moonraker HTTP + WebSocket client | P0 | `feat/hs-12-moonraker-client` | HS-10 |
| [HS-13](https://github.com/AlexNechayev/HeadlessSlicer/issues/14) | Live printer status service | P0 | `feat/hs-13-printer-status-service` | HS-12 |
| [HS-14](https://github.com/AlexNechayev/HeadlessSlicer/issues/15) | Printer tab UI | P0 | `feat/hs-14-printer-tab` | HS-11, HS-13 |
| [HS-15](https://github.com/AlexNechayev/HeadlessSlicer/issues/16) | Settings: Moonraker connection | P0 | `feat/hs-15-settings-connection` | HS-11, HS-12 |

## M3 · Profiles & slicing

Profile import, slicer worker, overrides, slice job API.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-16](https://github.com/AlexNechayev/HeadlessSlicer/issues/17) | Profile bundle import (backend) | P0 | `feat/hs-16-profile-import` | HS-03, HS-10 |
| [HS-17](https://github.com/AlexNechayev/HeadlessSlicer/issues/18) | Profile import UI | P0 | `feat/hs-17-profile-import-ui` | HS-15, HS-16 |
| [HS-18](https://github.com/AlexNechayev/HeadlessSlicer/issues/19) | Slicer worker | P0 | `feat/hs-18-slicer-worker` | HS-01, HS-08 |
| [HS-19](https://github.com/AlexNechayev/HeadlessSlicer/issues/20) | Supports / brim / infill overrides | P0 | `feat/hs-19-process-overrides` | HS-16 |
| [HS-20](https://github.com/AlexNechayev/HeadlessSlicer/issues/21) | Slice job API | P0 | `feat/hs-20-slice-job-api` | HS-18, HS-19 |

## M4 · Model ingest & import

File/3MF ingest, upload endpoint, Printables metadata lookup, Import tab.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-21](https://github.com/AlexNechayev/HeadlessSlicer/issues/22) | Model file ingest | P0 | `feat/hs-21-file-ingest` | HS-10 |
| [HS-22](https://github.com/AlexNechayev/HeadlessSlicer/issues/23) | 3MF plate handling | P0 | `feat/hs-22-3mf-plates` | HS-02, HS-21 |
| [HS-23](https://github.com/AlexNechayev/HeadlessSlicer/issues/24) | Model upload endpoint | P0 | `feat/hs-23-model-upload` | HS-21 |
| [HS-24](https://github.com/AlexNechayev/HeadlessSlicer/issues/25) | Printables paste-link metadata lookup | P0 | `feat/hs-24-printables-lookup` | HS-10 |
| ~~[HS-25](https://github.com/AlexNechayev/HeadlessSlicer/issues/26)~~ | ~~Download interception~~ — won't do | P0 | `feat/hs-25-printables-intercept` | HS-23, HS-24 |
| [HS-26](https://github.com/AlexNechayev/HeadlessSlicer/issues/27) | Import tab | P0 | `feat/hs-26-import-tab` | HS-11, HS-23, HS-24 |

## M5 · Job flow UI

New Print Job sheet, slice progress/result, 3D viewer.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-27](https://github.com/AlexNechayev/HeadlessSlicer/issues/28) | New Print Job sheet | P0 | `feat/hs-27-job-setup-sheet` | HS-17, HS-20, HS-22, HS-26 |
| [HS-28](https://github.com/AlexNechayev/HeadlessSlicer/issues/29) | Slice progress and result | P0 | `feat/hs-28-slice-result` | HS-27 |
| [HS-29](https://github.com/AlexNechayev/HeadlessSlicer/issues/30) | Read-only 3D model viewer | P0 | `feat/hs-29-model-viewer` | HS-28 |

## M6 · Filament (Spoolman)

Active spool, filament mapping, prefill and weight check.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-30](https://github.com/AlexNechayev/HeadlessSlicer/issues/31) | Spoolman active spool | P0 | `feat/hs-30-spoolman-client` | HS-12 |
| [HS-31](https://github.com/AlexNechayev/HeadlessSlicer/issues/32) | Spoolman ↔ Orca filament mapping | P0 | `feat/hs-31-filament-mapping` | HS-16, HS-30 |
| [HS-32](https://github.com/AlexNechayev/HeadlessSlicer/issues/33) | Filament prefill and weight check | P0 | `feat/hs-32-filament-prefill-check` | HS-28, HS-31 |

## M7 · Print start & safety

Busy check, upload + start, mandatory checklist.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-33](https://github.com/AlexNechayev/HeadlessSlicer/issues/34) | Print start API | P0 | `feat/hs-33-print-start-api` | HS-13, HS-20 |
| [HS-34](https://github.com/AlexNechayev/HeadlessSlicer/issues/35) | Pre-print checklist | P0 | `feat/hs-34-preprint-checklist` | HS-32, HS-33 |

## M8 · Notifications

Web Push backend, print event notifications, settings UI.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-35](https://github.com/AlexNechayev/HeadlessSlicer/issues/36) | Web Push backend | P0 | `feat/hs-35-web-push-backend` | HS-09, HS-10 |
| [HS-36](https://github.com/AlexNechayev/HeadlessSlicer/issues/37) | Print event notifications | P0 | `feat/hs-36-print-notifications` | HS-13, HS-35 |
| [HS-37](https://github.com/AlexNechayev/HeadlessSlicer/issues/38) | Notification settings UI | P0 | `feat/hs-37-notification-settings` | HS-15, HS-35 |

## M9 · History

Moonraker history and re-print.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-38](https://github.com/AlexNechayev/HeadlessSlicer/issues/39) | History API from Moonraker | P0 | `feat/hs-38-history-api` | HS-12 |
| [HS-39](https://github.com/AlexNechayev/HeadlessSlicer/issues/40) | History tab and re-print | P0 | `feat/hs-39-history-tab` | HS-34, HS-38 |

## M10 · MVP release v0.1.0

Diagnostics, setup guide, end-to-end acceptance, tag v0.1.0.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-40](https://github.com/AlexNechayev/HeadlessSlicer/issues/41) | Diagnostics in Settings | P0 | `feat/hs-40-diagnostics` | HS-18, HS-24, HS-30 |
| [HS-41](https://github.com/AlexNechayev/HeadlessSlicer/issues/42) | Setup and upgrade guide | P0 | `docs/hs-41-setup-guide` | HS-09, HS-17 |
| [HS-42](https://github.com/AlexNechayev/HeadlessSlicer/issues/43) | MVP acceptance and v0.1.0 release | P0 | `chore/hs-42-release-v0.1.0` | HS-07, HS-14, HS-29, HS-36, HS-37, HS-39, HS-40, HS-41 |

## M11 · Polish v0.2.0

P1 features from PRD Phase 1.1.

| Task | Title | Pri | Branch | Depends on |
|---|---|---|---|---|
| [HS-43](https://github.com/AlexNechayev/HeadlessSlicer/issues/44) | Share to HeadlessSlicer (iOS Shortcut) | P1 | `feat/hs-43-share-shortcut` | HS-23, HS-26 |
| [HS-44](https://github.com/AlexNechayev/HeadlessSlicer/issues/45) | Recent slices (print later) | P1 | `feat/hs-44-recent-slices` | HS-20, HS-33 |
| [HS-45](https://github.com/AlexNechayev/HeadlessSlicer/issues/46) | Slice-ready notification | P1 | `feat/hs-45-slice-ready-push` | HS-20, HS-36 |
| [HS-46](https://github.com/AlexNechayev/HeadlessSlicer/issues/47) | Set active spool from the app | P1 | `feat/hs-46-set-active-spool` | HS-30 |
| [HS-47](https://github.com/AlexNechayev/HeadlessSlicer/issues/48) | Printer offline notifications | P1 | `feat/hs-47-offline-notifications` | HS-36 |

> **v1.1 change:** after the HS-04 spike, in-app Printables browsing was replaced by upload + Share Sheet + paste-link metadata (PRD F2). HS-23, HS-24, HS-26 and HS-43 were rewritten; HS-25 was dropped.

## Backlog (Phase 2, not yet broken down)

- Auto-sync profiles from desktop OrcaSlicer (Syncthing/Git folder watch)
- G-code layer preview (supports visible)
- More sources: MakerWorld (with login), Thingiverse, Cults3D
- Print controls: pause / resume / cancel; webcam view
- Auto-orient, scale and simple plate edits
- Orca version-mismatch warning on bundle import; reference "slice test" on upgrade
- Multi-printer, print queue, authentication
