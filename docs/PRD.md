# HeadlessSlicer — Product Requirements Document

| | |
|---|---|
| **Status** | Draft v1.1 — model import changed after the HS-04 spike |
| **Date** | 2026-12-14 |
| **Owner** | Project owner (single user) |
| **Scope** | Self-hosted, LAN-only, mobile-first "find a model → slice → print" workflow for one Klipper printer |

---

## 1. Problem statement

Printing a model on my custom Klipper printer today requires a desktop: find the model in a browser, download it, open it in OrcaSlicer, pick presets, slice, then upload over Wi‑Fi. The phone — where browsing for models actually happens — can't do any of it.

Bambu Handy proves the better workflow: browse a model on your phone, tap print, get a notification when it's done. That experience is locked to Bambu hardware and cloud.

**HeadlessSlicer** brings that workflow to a self-hosted setup: a phone-friendly web app, served from my Proxmox server on the LAN, that lets me import a model I found on Printables (or anywhere), choose presets, slice server-side with the *same* OrcaSlicer engine and profiles I use on the desktop, and start the print on my Klipper printer — no desktop involved.

### Goals

1. Go from "found a model on Printables" to "printer is printing" entirely from an iPhone.
2. Slicing results identical to desktop OrcaSlicer (same engine version, same profiles).
3. Know when a print finishes or fails without opening the app (push notifications).
4. Zero cloud dependency for control; LAN-only access.

### Non-goals (v1)

- Full slicer UI on the phone (no plate editing, no painting, no per-object settings).
- Remote access from outside the LAN.
- Multiple printers, multiple users, authentication.
- Print queueing.
- Replacing Mainsail/Fluidd for printer control (movement, macros, tuning).
- Native iOS app (no paid Apple developer account).

### Success criteria

- ≥ 90% of everyday prints are started from the phone with no desktop involvement.
- Typical flow (open app → model page → print started) takes < 2 minutes of user interaction, excluding slicing time.
- Sliced output matches desktop OrcaSlicer (same version + profiles) in print time and filament estimate within 1%.
- Push notification arrives within 30 s of a print completing or failing.

---

## 2. Target user

**Primary (and only) persona:** the owner — a technically capable maker with a custom Klipper printer and a Proxmox home server, who already tunes profiles in desktop OrcaSlicer and wants the casual, couch-friendly print experience of Bambu Handy.

- Device: iPhone (Safari, home-screen PWA).
- Environment: home LAN only.
- Comfort level: can run Docker Compose, install a root CA profile on iOS, edit Klipper config.
- Pain tolerance: fine with downloading in Safari and handing the file to the app, as long as that hand-off takes one or two taps.

---

## 3. Decisions log (from brainstorming)

| # | Topic | Decision |
|---|---|---|
| Q1 | Printer host | Klipper + Moonraker (Mainsail/Fluidd) |
| Q2 | Model source | Links from model sites |
| Q3 | Profiles | MVP: import exported OrcaSlicer bundle (read-only). Later: auto-sync from desktop |
| Q4 | Phone controls | Moderate: quality/filament presets + supports, brim, infill %; show estimates |
| Q5 | Client | PWA (iOS home-screen app); no native app |
| Q6 | HTTPS | Local CA (mkcert / step-ca), root installed on iPhone |
| Q7 | Getting models in | ~~The app itself hosts the model site~~ → **Revised (v1.1):** download in Safari, then upload / share into the app (see Q11) |
| Q8 | 3MF handling | Keep plate layout / object placement; replace printer + filament (+ process) settings with mine |
| Q9 | Deployment | Docker Compose in an existing Docker host on Proxmox |
| Q10 | Monitoring | Basic status (progress, ETA, temps, layer) + push notifications |
| Q11 | In-app browsing | ~~Full proxied website embedded in the app~~ → **Revised (v1.1):** not feasible. The HS-04 spike found every Printables page behind a Cloudflare challenge, and file downloads need a Turnstile token only a person on printables.com can produce. Working around that would mean evading bot protection, which is out of bounds. Replaced by upload + iOS Share Sheet + paste-link metadata. |
| Q12 | Sites | Printables only for MVP; others in later phases |
| Q13 | Printer busy | Block — reject new jobs while printing |
| Q14 | Pre-print checks | Mandatory checklist (bed clear, filament, build plate) |
| Q15 | History | No own database — read history and files from Moonraker |
| Q16 | Auth | None — LAN is the trust boundary |
| Q17 | Printers | Exactly one, configured once, no picker |
| Q18 | Result preview | Summary (thumbnail, time, filament, warnings) + read-only 3D model viewer |
| Q19 | Orca version | Pinned in Docker image; upgraded manually alongside desktop |
| Q20 | Filament | Spoolman integration (active spool drives filament profile + remaining-weight check) |

---

## 4. System overview

```
 iPhone (Safari PWA)
   │  HTTPS (local CA)  https://print.lan
   ▼
┌──────────────────────── Docker host on Proxmox ─────────────────────────┐
│  caddy            TLS termination (local CA cert), static PWA, routing  │
│  api              REST + WebSocket for the PWA; orchestration;          │
│                   Moonraker client; Web Push sender; uploads          │
│  slicer           Pinned OrcaSlicer CLI (headless), job worker          │
│  volumes          /data/profiles  /data/jobs (temp)  /data/app.db       │
└──────────────┬──────────────────────────────────────────┬───────────────┘
               │ HTTP + WebSocket (LAN)                    │ HTTPS (outbound only)
               ▼                                           ▼
   Klipper printer: Moonraker (+ Spoolman)             printables.com
```

### Components

| Component | Responsibility |
|---|---|
| **PWA (frontend)** | Mobile UI; service worker (installability, offline shell, push); Import tab (upload, paste-link card); job flow; 3D viewer (three.js); status screen |
| **API (backend)** | Job orchestration; 3MF/STL ingest; profile store; Moonraker integration (upload, start, status subscription, history, Spoolman); Web Push (VAPID); model upload endpoint; Printables metadata lookup (paste-link) |
| **Slicer worker** | Runs the pinned OrcaSlicer CLI against resolved profile JSON; produces G-code with embedded thumbnails + metadata; one job at a time |
| **Caddy** | Serves `https://print.lan` with a cert issued by the local CA; routes `/api`, `/browse`, static assets |
| **Moonraker** (existing) | Source of truth for printer state, G-code files, job history, Spoolman spool data |

### Suggested stack (non-binding)

- Backend: Python 3.12 + FastAPI (async), `httpx`, `websockets`, `pywebpush`, `lib3mf` or `trimesh` for 3MF/STL handling, SQLite for the little state there is.
- Frontend: Vite + Svelte or React, `vite-plugin-pwa`, three.js for the model viewer.
- Slicer image: OrcaSlicer Linux AppImage extracted into a slim image (Xvfb only if CLI mode turns out to need it).

### Persistent state (intentionally minimal — Moonraker owns history)

| Data | Store |
|---|---|
| Imported profile bundle (flattened, resolved JSON) | `/data/profiles` |
| App settings (Moonraker URL, default presets, notification prefs) | SQLite |
| Spoolman filament → Orca filament profile mapping | SQLite |
| Web Push subscriptions | SQLite |
| In-flight / recent slice jobs (source files, output, logs) | `/data/jobs`, TTL 24 h |

---

## 5. Core features

Priority: **P0** = MVP must-have, **P1** = MVP should-have, **P2** = later phase.

### F1. Installable PWA over local HTTPS — P0
- Served at a stable LAN hostname (e.g. `https://print.lan`) with a certificate from the local CA.
- Web app manifest + service worker: "Add to Home Screen", standalone display, app icon, offline shell showing "Server unreachable" instead of a Safari error.
- Bottom tab bar: **Import · Printer · History · Settings**.

### F2. Model import — P0 (upload), P1 (Share Sheet)
Revised in v1.1 after the HS-04 spike (`spikes/printables-proxy/FINDINGS.md`): Printables can't be proxied or downloaded from server-side without evading bot protection, so models enter the app from the phone.
- **Upload (P0):** the Import tab has an **Upload model** button that opens the iOS file picker (Files, including Safari's Downloads folder). STL, 3MF, OBJ and ZIP are accepted, and several files can be picked at once. Upload progress is shown, and the **New Print Job** sheet opens when it finishes.
- **Find on Printables (P0):** a button that opens printables.com in Safari, where the user browses, signs in if they want, and downloads normally.
- **Paste-link metadata (P0, best effort):** pasting a Printables model URL shows a card with name, author, licence, preview image and file list, using Printables' public metadata API server-side. It never downloads files, and if the lookup is blocked the card degrades to "Open in Safari". The card reminds the user which file to download.
- **Share to HeadlessSlicer (P1):** an iOS Shortcut shown in the Share Sheet that sends a downloaded model file to the server's upload endpoint and opens the app on the new job. (iOS home-screen PWAs can't register as share targets.)
- **Upload endpoint:** `POST /api/uploads` (multipart). Type and size checks, files stored in the job directory. LAN-only and unauthenticated like the rest of the API (Q16).

### F3. Model ingest — P0
- Supported inputs: STL, 3MF (including Bambu/Orca project 3MF), OBJ; ZIP archives containing these. STEP: P2 (depends on CLI support).
- Multi-file models: user selects which files to include (all selected by default).
- 3MF projects (per Q8):
  - Keep plate layout, object transforms and object placement.
  - Discard embedded printer and filament settings; apply my profiles.
  - Multi-plate 3MF: user picks the plate to print.
  - Multi-color / multi-filament painting on a single-extruder printer: flattened to one filament, with a warning.
- Plain STL/OBJ: auto-arranged on the plate using Orca's arrange; orientation as-is (auto-orient is P2).

### F4. Profile management — P0 (import), P2 (sync)
- **Import (P0):** upload an exported OrcaSlicer config bundle from Settings. On import the server:
  - Resolves inheritance (`inherits` chains) against the vendor/system profiles shipped with the pinned Orca version, storing fully flattened printer / filament / process JSON.
  - Validates that exactly one printer profile matches the configured printer, and lists process and filament profiles.
  - Shows a diff summary (added / changed / removed presets) before activating.
- Profiles are read-only in the app.
- Printer profile must have G-code thumbnails enabled (needed for History and result preview); import warns if not.
- **Sync (P2):** watch a folder synced from the desktop's OrcaSlicer user profile directory (Syncthing or Git) and re-import automatically.

### F5. Print job setup — P0
Per Q4 (moderate control). The New Print Job sheet shows:
- **Model:** name, source link, selected files/plate.
- **Filament:** pre-filled from Spoolman's active spool (F8), shown as "Prusament PLA Galaxy Black — 612 g left". Can be overridden with any imported filament profile.
- **Quality:** pick from imported process profiles (default remembered in Settings).
- **Overrides:** Supports (off / on, normal or tree), Brim (off / auto / outer), Infill % (slider, presets 10/15/20/30/50/100).
  - Implemented by generating a derived process JSON (e.g. `enable_support`, `support_type`, `brim_type`, `sparse_infill_density`) — the base profile is never mutated.
- **Slice** button.

### F6. Server-side slicing — P0
- Single worker; jobs serialized (a second request queues behind the first *slice* — this is not a print queue).
- Runs pinned OrcaSlicer CLI with resolved printer + process + filament JSON.
- Live progress to the phone over WebSocket; slicing continues if the phone locks or the app is closed.
- Timeout (default 10 min, configurable) and captured stderr/log for diagnostics.
- Output: G-code with embedded thumbnails and Orca metadata (estimated time, filament length/weight).
- P1: push notification "Slice ready" if the app is in the background when slicing finishes.

### F7. Slice result preview — P0
Per Q18:
- Summary card: Orca thumbnail, estimated print time, filament length and weight, layer height, preset names.
- Warnings list from the slicer (e.g. floating regions, objects outside the bed, empty layers).
- Read-only **3D model viewer**: rotate, zoom, pan the arranged plate (input geometry on a bed mesh of the printer's dimensions). Note: this shows geometry and placement, not generated supports — support visualization requires a G-code preview (P2).
- Filament check against the active spool (F8).
- **Print** and **Back to settings** actions.

### F8. Spoolman integration — P0
- Read the active spool via Moonraker's Spoolman API (spool ID, filament name, material, color, remaining weight).
- Map Spoolman filaments to Orca filament profiles in Settings (manual mapping table, with auto-suggest by material + vendor name). Unmapped filaments prompt for a mapping the first time they're seen.
- On result preview: warn if `required weight > remaining weight` (allow override; don't block).
- P1: set/change the active spool from the app (Moonraker `spool_id` endpoint) — handy when swapping spools from the couch.

### F9. Print start with safety gate — P0
1. **Busy check (Q13):** query Moonraker. If the printer is printing, paused, or in error/shutdown, block with a clear message (e.g. "Printer busy — 42% · ETA 1h 12m"). Re-checked again immediately before start to avoid races.
2. **Mandatory checklist (Q14):** all items must be ticked to enable **Start**:
   - ☐ Bed is clear
   - ☐ *\<filament name/color\>* is loaded (pre-filled from job; flagged red if it differs from the active spool)
   - ☐ Correct build plate fitted (*\<plate type from profile\>*, e.g. textured PEI)
3. **Upload + start:** upload G-code to Moonraker into a dedicated folder (`gcodes/headlessslicer/`) with a readable filename `\<model\>_\<quality\>_\<filament\>_\<yyyymmdd-hhmm\>.gcode`, then call print start. Upload and start are separate calls so a failed start never leaves an unexpected print running.
4. Navigate to the Printer tab.

### F10. Printer status — P0
Per Q10 (status, no control):
- Live via a persistent backend subscription to Moonraker (`print_stats`, `display_status`, `virtual_sdcard`, `extruder`, `heater_bed`):
  - State (idle / printing / paused / complete / error / offline), file name + thumbnail, progress %, elapsed, ETA, current/total layer, hotend and bed temps (actual/target).
- Shows Klipper error message when in error/shutdown state.
- Deep link "Open in Mainsail" for anything beyond status.
- No pause/cancel/movement in v1 (by decision); P2 candidate.

### F11. Push notifications — P0
- Web Push (VAPID) from the backend, which watches Moonraker continuously — works with the PWA closed.
- Events: **Print complete**, **Print failed/error**, **Print cancelled**, **Print paused** (e.g. filament runout). P1: **Slice ready**, **Klipper went offline during a print**.
- Notification shows model name, duration, and thumbnail where supported; tapping opens the Printer tab.
- Permission requested from an explicit user action in Settings (iOS requirement); only works when launched as a home-screen app.

### F12. History & re-print — P0
Per Q15 (no own history DB):
- History tab lists Moonraker job history: thumbnail, name, status (completed/cancelled/error), date, duration, filament used.
- Filter: "Printed from HeadlessSlicer" (folder-based) vs. all.
- Detail: metadata from Moonraker; **Re-print** → busy check → checklist → start the existing G-code file on the printer (no re-slice).
- If the G-code file was deleted from the printer, Re-print is disabled with an explanation.

### F13. Settings — P0
- Moonraker URL (+ connection test), optional Moonraker API key.
- Profile bundle import (F4); default quality preset; default overrides.
- Spoolman filament ↔ Orca filament mapping (F8).
- Notifications: enable on this device, per-event toggles, "Send test notification".
- Diagnostics: pinned Orca version, last slice log, Printables metadata lookup health.

---

## 6. User flows

### UF1. First-time setup
1. Deploy with `docker compose up -d` on the Docker host; set hostname, Moonraker URL in `.env`.
2. Generate local CA + server cert (helper script). Add DNS record `print.lan` → Docker host IP (router / Pi-hole).
3. On iPhone: AirDrop/download the root CA profile → install → enable full trust (Settings → General → About → Certificate Trust Settings).
4. Open `https://print.lan` in Safari → Share → **Add to Home Screen** → open from home screen.
5. Settings → test Moonraker connection → import OrcaSlicer bundle → pick default quality → map current Spoolman filaments → enable notifications → send test.

### UF2. Find on Printables → print (happy path)
1. Open app → **Import** → **Find on Printables** (opens Safari), or start in Safari directly.
2. Find a model → tap **Download** on a file (Printables runs its normal checks for a person in Safari) → file lands in Downloads.
3. Back in the app → **Upload model** → pick the file from Files → Downloads (P1: or Share → **Send to HeadlessSlicer** straight from Safari's download).
4. **New Print Job** sheet opens. Review files / plate selection; filament pre-filled from active spool; choose quality; adjust supports/brim/infill.
5. Tap **Slice** → progress → **Result**: thumbnail, 3D viewer, "2h 14m · 41 g", no warnings, spool has enough filament.
6. Tap **Print** → printer idle ✓ → checklist (bed clear ✓, PLA Galaxy Black ✓, Textured PEI ✓) → **Start**.
7. Printer tab shows progress. Phone locked.
8. Push: "✅ Benchy done — 2h 11m". Tap → status screen shows Complete.

### UF3. Paste a link first
1. User copies a Printables model URL (e.g. a link a friend sent) → app → **Import** → paste.
2. Card shows name, author, licence, preview and files → **Open in Safari** → download the wanted file → continue at UF2 step 3.
3. If the metadata lookup is blocked, the card just offers **Open in Safari**.

### UF4. Printer busy
1. User reaches **Print** while a job is running.
2. App shows "Printer busy — 63% · ETA 48m". The sliced job stays available in **Recent slices** (24 h TTL) so it can be printed later without re-slicing (P1).

### UF5. Re-print from history
1. **History** → select a completed job → **Re-print**.
2. Busy check → checklist (filament item shows the job's original filament vs. current active spool, red if mismatched) → Start.

### UF6. Profile update after desktop tuning
1. Tune profiles in desktop OrcaSlicer → export config bundle → AirDrop/Files to phone.
2. App → Settings → Import bundle → review diff → Activate.

### UF7. Orca upgrade (manual, per Q19)
1. Upgrade desktop OrcaSlicer.
2. Bump the pinned version in the slicer image tag → `docker compose pull && up -d`.
3. Re-export and re-import the profile bundle (system-profile inheritance may have changed).

---

## 7. Edge cases & failure modes

### Printer / Moonraker
| Case | Behavior |
|---|---|
| Moonraker unreachable | Printer tab shows "Offline"; Print disabled; slicing still allowed |
| Klipper in error / shutdown | Show Klipper message; block printing; link to Mainsail |
| Printer becomes busy between checklist and Start | Start re-checks state; abort with message, G-code is not started |
| Upload fails / printer disk full | Show error with Moonraker's message; no start attempted; G-code kept in Recent slices |
| Start call fails after upload | Report error; file remains on printer, visible in History/Files for later re-print |
| Print paused (filament runout, `PAUSE` macro) | Status shows Paused; push notification; resume happens in Mainsail (v1) |
| Backend restarts mid-print | Re-subscribe to Moonraker on startup; reconcile state; no duplicate notifications for already-notified completions |

### Model ingest
| Case | Behavior |
|---|---|
| Paste-link metadata lookup blocked or API changed | Card degrades to "Open in Safari"; Diagnostics shows lookup health |
| Upload interrupted (app backgrounded, Wi-Fi drop) | Show failure with Retry; partial uploads discarded server-side |
| Uploaded file is not a model (e.g. PDF, image) | Rejected with the list of supported types |
| Unsupported file type (e.g. STEP, SCAD, F3D) | List file as unsupported; allow selecting others |
| Huge file (> 200 MB) / huge triangle count | Size limit configurable; warn; viewer falls back to decimated mesh |
| ZIP with nested folders / non-model files | Extract, list only model files |
| 3MF plate layout doesn't fit my bed | Auto-arrange fallback with a warning; if a single object is still too large → error "Model larger than bed (X×Y×Z vs bed)" |
| Multi-plate 3MF | Plate picker; default plate 1 |
| Multi-color painted 3MF on single extruder | Flatten to one filament; warning shown |
| Non-manifold / broken mesh | Rely on Orca's repair; surface any slicer warning/error verbatim |

### Slicing
| Case | Behavior |
|---|---|
| CLI crash / non-zero exit | Job marked failed; show summarized error + "View log" |
| Slice exceeds timeout | Kill process, mark failed, suggest lower complexity |
| Two slice requests at once (two devices, no auth) | Second waits in slice queue with position shown |
| Slice produces no thumbnail | Warn once to enable thumbnails in the printer profile; use viewer render as placeholder |
| No profile bundle imported | Job sheet blocked with CTA to Settings → Import |

### Filament / Spoolman
| Case | Behavior |
|---|---|
| Spoolman not configured or unreachable | Fall back to manual filament profile selection; checklist still requires confirmation |
| No active spool set | Prompt to pick a filament profile (P1: or set active spool) |
| Active spool's filament not mapped | Prompt to map it (one-time) |
| Job needs more filament than remains | Warning on result + checklist; user may override |
| Job filament differs from active spool | Checklist item flagged red; must be explicitly confirmed |

### Client / platform
| Case | Behavior |
|---|---|
| Cert not trusted on a new device | Safari warning; setup docs explain profile install |
| Notifications not received | Only work when launched from home screen (iOS); Settings shows subscription status + test button |
| Push subscription expired / invalid (410) | Remove server-side; app re-subscribes on next open |
| Phone sleeps during slice/upload | Server-side work continues; app resyncs via WebSocket on resume |
| App opened while server down | Service worker shows offline shell with retry |

---

## 8. Non-functional requirements

| Area | Requirement |
|---|---|
| **Network** | LAN-only listener; no inbound ports from the internet. Outbound HTTPS needed only for the optional Printables metadata lookup. |
| **Security** | No authentication by decision (Q16). **Accepted risk:** anyone on the LAN can start a print. Mitigations: bind only to LAN interface; Moonraker `trusted_clients` should include the Docker host; the mandatory checklist is the physical-safety gate. |
| **Performance** | App shell interactive < 2 s on LAN. Status updates < 1 s latency. Typical single-part slice < 60 s on 4 vCPU. |
| **Resources** | Target allocation ~4 vCPU, 4–8 GB RAM, ~10 GB disk (image + temp jobs). |
| **Reliability** | Backend survives restarts without losing push subscriptions or settings; temp jobs cleaned after 24 h. |
| **Fidelity** | Slicer version pinned; same version as desktop; profiles resolved against that version's vendor profiles. |
| **Maintainability** | Printables metadata lookup isolated in one module with a health check; Moonraker client behind an interface (enables multi-printer later without rewrite). |
| **Observability** | Structured logs per job; last N slice logs viewable in Settings → Diagnostics. |
| **Compatibility** | iOS 16.4+ Safari (Web Push in home-screen apps); desktop browsers work as a bonus. |

---

## 9. Integration reference (Moonraker)

| Need | Moonraker API |
|---|---|
| Printer state / live status | WebSocket JSON-RPC `printer.objects.subscribe` (`print_stats`, `display_status`, `virtual_sdcard`, `extruder`, `heater_bed`, `webhooks`) |
| Upload G-code | `POST /server/files/upload` (root `gcodes`, path `headlessslicer/`) |
| Start print | `POST /printer/print/start?filename=…` |
| Job history | `GET /server/history/list`, `GET /server/history/job?uid=…` |
| File metadata + thumbnails | `GET /server/files/metadata?filename=…`, thumbnails served from `/server/files/gcodes/…` |
| Spoolman | `GET /server/spoolman/spool_id`, `POST /server/spoolman/spool_id`, `POST /server/spoolman/proxy` (spool/filament details) |

---

## 10. Release plan

### Phase 0 — Technical spikes (de-risk before building UI)
1. **Headless Orca CLI in Docker:** slice an STL and a Bambu 3MF with imported, inheritance-resolved profiles; confirm plate layout is preserved and settings are replaced; confirm thumbnails + metadata in output; measure slice times.
2. **Printables proxy:** render inside an iframe via reverse proxy; intercept download; confirm whether downloads need login; check for Cloudflare challenges from server-side requests. **Done — not feasible; see F2 v1.1 and `spikes/printables-proxy/FINDINGS.md`.**
3. **iOS PWA push over local CA:** install, subscribe, receive a push with the app closed.

### Phase 1 — MVP (P0)
F1–F13 P0 scope: PWA + local HTTPS, model upload + paste-link metadata, ingest, profile import, job setup, slicing, result preview with 3D viewer, Spoolman, safety-gated start, status, push, history/re-print, settings.

### Phase 1.1 — Polish (P1)
Share Sheet shortcut ("Send to HeadlessSlicer"), "Slice ready" push, Recent slices (print later without re-slicing), set active spool from the app, offline/Klipper-down notifications.

### Phase 2 — Later
- Auto-sync profiles from desktop (Q3-B).
- G-code layer preview (supports visible).
- More sources through official APIs (e.g. Thingiverse, MyMiniFactory), browsable inside the app.
- Safari Web Extension that adds "Send to HeadlessSlicer" on model pages.
- Basic print controls (pause/resume/cancel) and webcam view.
- Auto-orient, scale, simple plate edits.
- Orca version-mismatch warning on bundle import; reference "slice test" on upgrade.
- Multi-printer, print queue, authentication (only if household use grows).

---

## 11. Open questions & risks

| # | Item | Type | Notes |
|---|---|---|---|
| R1 | Printables proxy fragility / Cloudflare blocking server-side fetches | **Closed (HS-04)** | Confirmed blocked. Headless browsers or other ways around the bot protection are rejected; replaced by upload + Share Sheet (F2 v1.1) |
| R2 | Printables download may require login | **Closed (HS-04)** | The gate is Cloudflare Turnstile, not login. Server never downloads; anonymous metadata only, no stored session tokens |
| R3 | OrcaSlicer CLI completeness/stability in headless Linux | Risk | Phase 0 spike; CLI flags and 3MF behavior vary across versions |
| R4 | Profile inheritance resolution across Orca versions | Risk | Pinning helps; re-import after every upgrade |
| R5 | No auth on a device that heats to 250 °C | Accepted risk | Checklist gate + LAN-only; revisit if guests/IoT devices are on the same network |
| R6 | iOS PWA limitations (push only from home screen, storage eviction) | Risk | Keep all state server-side; PWA is a thin client |
| Q1 | Exact hostname and DNS method for `print.lan` | Open | Router vs. Pi-hole/AdGuard |
| Q2 | Should a cheap version-mismatch warning on import be pulled into MVP despite Q19-A? | Open | Low effort, prevents silent drift |
