# HS-05 findings: iOS PWA Web Push over a local CA

Status: **kit built and verified on the Mac; iPhone verification pending (owner).**
Steps for the phone are in [IPHONE-TEST.md](IPHONE-TEST.md). Record the iPhone results there and in the
"iPhone results" section below, then mark the PR ready.

## What is in this folder

| File | Purpose |
|---|---|
| `gen-certs.sh` | Local root CA + server cert via `mkcert`, with `CAROOT=./pki`. Never runs `mkcert -install`. Hostname configurable (`--host`, default `print.lan`). SANs: hostname, LAN IP, this Mac's Bonjour `*.local` name, localhost. Exports the CA as `certs/HeadlessSlicer-LocalCA.crt` (PEM) and `.cer` (DER) for AirDrop. |
| `server.py` | FastAPI app. Serves the PWA over HTTPS with the generated cert (or `--http` for localhost) and the push API (`/api/vapid-public-key`, `/api/subscribe`, `/api/unsubscribe`, `/api/status`, `/api/send-test` with an optional delay, `/api/receipt(s)`). |
| `pushcore.py` | VAPID key pair (generated once, persisted in `data/vapid_private.pem`), JSON subscription store, a sender that deletes a subscription when the push service answers 404/410, and a delivery-receipt log. |
| `send_push.py` | CLI: push to all subscriptions (`--wait-receipt N` waits for the service worker's receipt, `--list` lists subscriptions). |
| `static/` | The minimal PWA: manifest (standalone, PNG icons 192/512/maskable + 180 apple-touch-icon), `sw.js` (`push`, `notificationclick`, `pushsubscriptionchange`, offline shell), `index.html` + `app.js` (Enable notifications button, status panel, send test now / in 10 s, receipts). |
| `make_icons.py` | Generates the PNG icons using only the standard library. |
| `tests/test_pushcore.py` | Offline tests against a mock push service. |
| `verify_local.py` | End-to-end check with headless Google Chrome via Playwright (`--https`, `--probe-apple`). |

Git-ignored (never committed): `pki/` (CA + CA key), `certs/` (server key, CA copies), `data/`
(VAPID private key, subscriptions, receipts), `.verify/`, `.venv/`, and every `*.pem/*.key/*.crt/*.cer`.

**Delivery receipts.** When a push arrives, the service worker shows the notification and then
POSTs `{id, sent_at, visible_clients, shown}` to `/api/receipt`. The Mac can then prove delivery
("app closed" means `visible_clients=0`) without anyone watching the phone. `send_push.py
--wait-receipt 60` prints it.

## Verified on the Mac (2026-12-14)

| Check | Result |
|---|---|
| `uv run pytest -q`: VAPID ES256 signature + claims (`aud` per push service, `exp` ≤ 24 h, `sub` is a URI), RFC 8291 `aes128gcm` payload decrypts on the subscriber side, `TTL`/`Urgency` headers, 404/410 → deleted, 201/429/500 → kept, store persists and dedupes | **6/6 pass** |
| `./gen-certs.sh`: CA + server cert created in `pki/`/`certs/`; `openssl verify` OK; EKU serverAuth; SAN `print.lan`, LAN IP, `<LocalHostName>.local`, localhost; RSA-2048/SHA-256; **validity 821 days** (iOS limit is 825) | **pass** |
| CA **not** in the keychain (`security find-certificate -a -Z` has no match for its SHA-256), no `mkcert -install`, mkcert's default CAROOT untouched | **pass** |
| HTTPS server: `curl --cacert pki/rootCA.pem` succeeds for `print.lan`, the LAN IP, the `.local` name and localhost; plain `curl` without the CA fails (expected: this Mac does not trust the CA) | **pass** |
| `uv run verify_local.py --probe-apple` (http://localhost, headless Chrome): manifest + icons + iOS meta, SW active with scope `/`, the **Enable notifications** button creates a real FCM subscription, exactly 1 subscription stored, `send_push.py` → **FCM 201** → SW shows the notification and posts the receipt (~0.6 s), the page's **Send test now** button works, push delivered with **no app window open** (`visible_clients=0`), after the browser unsubscribes **FCM answers 410 and the server deletes the subscription** | **20/20 pass** |
| `uv run verify_local.py --https`: same flow at **`https://print.lan:<port>`** using the generated cert (resolver and SPKI pinning only inside the test browser) | **18/18 pass** |
| **Apple push service probe:** a push signed with our VAPID key to `web.push.apple.com` with a made-up device token answers **400 BadDeviceToken**. A forged signature answers **403 BadJwtToken**, so Apple checks the JWT before the token, and **our JWT is accepted by Apple** | **pass** |

What could not be verified here: the whole iPhone side (CA trust, Add to Home Screen, the iOS
permission prompt, a delivery from `web.push.apple.com` to a closed home-screen app). That is
exactly what IPHONE-TEST.md covers.

## Findings and gotchas

1. **Apple rejects a VAPID `sub` on a non-public domain.** `mailto:admin@localhost`,
   `mailto:me@print.lan` and `https://print.lan` all get **403 BadJwtToken** from
   `web.push.apple.com`. `mailto:…@example.com` and `https://example.com` pass. A LAN-only app
   would naturally use its own hostname, and that **breaks iOS push**. HS-35: make the subject
   configurable (`HS_VAPID_SUBJECT`), default to a public-domain `mailto:`, and document it.
2. **pywebpush mutates `vapid_claims`.** It writes `aud` and `exp` into the dict you pass in.
   Reusing one dict across subscriptions sends the first push service's `aud` to the others
   (Apple then answers 403). Always pass a fresh `{"sub": ...}` per send (see `pushcore.send_one`).
3. **Every push must show a notification.** Use `userVisibleOnly: true`, and in `sw.js` call
   `showNotification` for each push. Safari revokes a subscription after a few silent pushes.
4. **Ask for permission straight from the tap.** Call `Notification.requestPermission()` first in
   the click handler. Fetch the VAPID public key on page load so nothing is awaited before the
   prompt (iOS ignores requests without a user gesture).
5. **Serialize `pushManager.subscribe()`.** Two concurrent calls (the self-heal on page open plus
   a button tap) created two subscriptions in Chrome, and the first went stale (410 later). There
   is now one shared in-flight promise in `app.js`.
6. **Self-heal on every open.** If permission is granted, the page re-POSTs the current
   subscription, re-subscribes if it is missing (the server deleted it after a 410), and
   re-subscribes if the server's VAPID key changed. This covers the PRD edge case "410 → remove
   server-side; app re-subscribes on next open" and the R6 eviction risk.
7. **404/410 cleanup works against a real push service.** FCM answered `410 push subscription
   has unsubscribed or expired` right after the browser unsubscribed. Apple documents 410 for
   expired subscriptions too; the iPhone test covers deleting the home-screen icon.
8. **FCM latency varied**: usually ~0.5 s, once 27 s. Use a generous `TTL` (1 h here) and
   `Urgency: high` for print events.
9. **mkcert names the CA after the user and machine** (`mkcert user@host`), the same label as any
   other mkcert CA made on the same machine. On the phone, compare the SHA-256 fingerprint that
   `gen-certs.sh` prints. HS-09 may want `step-ca` or openssl so the CA reads
   "HeadlessSlicer Local CA".
10. **iOS certificate rules for user-installed CAs:** the server cert needs a SAN, EKU
    serverAuth, RSA ≥ 2048 with SHA-2, and **≤ 825 days validity**. mkcert's default (2 y 3 m)
    fits. The CA lasts 10 years. Renewing the server cert is just re-running `gen-certs.sh`
    (same CA, nothing to change on the phone). Calendar the renewal before expiry.
11. **The origin is the identity.** The home-screen app, its storage and its push subscription
    are bound to the exact `scheme://host:port`. Choose the final hostname (`print.lan`) and port
    (443 behind Caddy) before rollout. Changing either later means reinstalling on the phone and
    subscribing again.

## Known iOS limits

- **iOS/iPadOS 16.4 or later** (PRD §8). Web Push only works in a web app **added to the home
  screen and opened from there**. It does not work in Safari tabs, in-app browsers or other
  browsers' tabs. The page shows a hint when it is not running standalone.
- **Permission only from a user gesture.** If denied, it can only be changed in iOS Settings →
  Notifications → *HS Push*. Focus modes and Scheduled Summary can hold notifications back.
- **Eviction / reinstall:** each home-screen install has its own storage and subscription.
  Deleting the icon (or iOS clearing website data) drops the subscription, and the next push
  should get 404/410, which deletes it on the server. WebKit's 7-day storage cap targets Safari
  tabs, not home-screen apps, but nothing in the PWA is relied on to persist. Per R6, all state
  lives on the server and the app re-subscribes when opened.
- **`pushsubscriptionchange` is not dependable in Safari.** The re-sync on open is the real
  mechanism.
- **Notification features are limited:** expect `image` (thumbnails), `actions` and `vibrate`
  to be ignored on iOS. Title, body, tag and the click target work. `navigator.setAppBadge` works
  for home-screen apps (used here). F11's "thumbnail where supported" will likely mean no
  thumbnail on iPhone. Confirm during the iPhone test.
- **CA trust is per device and manual** (profile install plus a full-trust toggle). Every new
  phone has to repeat IPHONE-TEST.md steps 3–4.

## Share Sheet import (follow-up from HS-04)

**Can the iOS home-screen PWA be a share target?** **No.** Safari/WebKit does not implement the
Web Share Target API (manifest `share_target`). caniuse lists it as unsupported on iOS Safari for
every version through the current one, and WebKit bug 194593 (open since 2019) still tracks it.
A home-screen web app never shows up in the iOS Share Sheet. iOS does support the outgoing Web
Share API (`navigator.share`), but that is the other direction. Sources:
[caniuse: share_target](https://caniuse.com/mdn-manifests_webapp_share_target),
[caniuse: share targets](https://caniuse.com/wf-app-share-targets),
[WebKit bug 194593](https://bugs.webkit.org/show_bug.cgi?id=194593),
[web.dev: Web Share](https://web.dev/articles/web-share).

**Shortcuts alternative.** An iOS Shortcut with *Show in Share Sheet* (input: Files, plus URLs if
wanted) and the action *Get Contents of URL* → `POST https://print.lan/api/import`. The server needs:

- **A `POST /api/import` upload endpoint** taking `multipart/form-data` with a `file` field
  (`.3mf`/`.stl`). Optionally it also takes a `url` field, but per HS-04 a Printables URL can't be
  fetched server-side, so the file is the reliable path: the user downloads it in Safari first,
  then shares it from Files/Downloads. Stream the upload to `/data/jobs` and check its size and
  type. The response is small JSON: `{"job_id", "name", "open_url": "https://print.lan/import/<id>"}`.
- **HTTPS that Shortcuts trusts.** Shortcuts uses the system trust store, so the same fully
  trusted local CA should work. Include this in the iPhone test when the import task builds it.
- **LAN authentication: a per-install shared token**, sent by the Shortcut as a custom header
  (`Authorization: Bearer <token>`). The token is generated by the server and shown in Settings
  next to the Shortcut link. Even with Q16 ("no auth, LAN is the trust boundary"), this matters:
  a plain multipart POST is a CORS "simple request", so **any web page open on any LAN device
  could upload files** to an unauthenticated endpoint. A required custom header forces a CORS
  preflight, and the server must not answer it, so no browser page can send it. Reject requests
  without the token, and keep this endpoint separate from the PWA's own (same-origin) upload route.
- **Getting back into the app.** The Shortcut's *Open URLs* opens **Safari, not the home-screen
  app** (iOS does not route links into web apps). Better: once the import is ingested, the server
  sends a Web Push ("benchy.3mf imported, tap to set up the print") using this spike's push
  pipeline. Tapping the notification opens the **home-screen app** at `open_url` via
  `notificationclick`. The Shortcut itself just shows "Sent to HeadlessSlicer".
- Distribution: share the Shortcut as an iCloud link or `.shortcut` file. The user pastes the
  token into it once. No App Store, no native code.

## What later tasks should reuse

- **HS-09 (local CA + Caddy):** the `gen-certs.sh` pattern: CAROOT inside the deployment's data
  dir, never `-install`, SANs = hostname + LAN IP (+ `.local` if useful), ≤ 825-day leaf, export
  `.crt` for AirDrop and print the fingerprint. Caddy loads `server.crt`/`server.key` with
  `tls <cert> <key>`. Serve the CA download at e.g. `http://print.lan/ca.crt` for phones without
  AirDrop (plain HTTP is fine for a public cert, as long as the fingerprint is checked).
  IPHONE-TEST.md steps 2–4 become the HS-41 setup guide.
- **HS-35 (push backend):** `pushcore.py` nearly as-is: VAPID key generated once and persisted in
  `/data`, a fresh claims dict per send, a public-domain `sub`, `TTL` + `Urgency`, `aes128gcm`,
  404/410 → delete. Move the store to SQLite (PRD §4). In async FastAPI, run `send_one` in a
  threadpool or use `webpush_async`. Keep the receipt endpoint as a diagnostic (Settings →
  Diagnostics: "last delivered").
- **HS-36 (print notifications):** `sw.js` push handler (always `showNotification`, `tag` per
  job so updates replace each other, `data.url` → `notificationclick` focuses or navigates an
  existing window, else `openWindow`).
- **HS-37 (notification settings UI):** the `app.js` flow: VAPID key fetched up front,
  permission requested directly in the tap handler, serialized subscribe, self-heal on open
  (including VAPID key change), status rows (standalone / permission / subscription / "server
  knows this device"), the "not in home screen" hint, and "Send test" (with a 10 s delay option
  so the app can be closed first).

## iPhone results (fill in after IPHONE-TEST.md)

| Item | Result |
|---|---|
| iPhone model / iOS version | _pending_ |
| CA profile installed + full trust enabled | _pending_ |
| `https://print.lan:8443` loads in Safari with no warning | _pending_ |
| Added to Home Screen, opens standalone with the icon | _pending_ |
| Permission prompt from the button, subscription stored (`web.push.apple.com`) | _pending_ |
| Push with the app **closed** arrives (notification + receipt `visible_clients=0`) | _pending_ |
| Tapping the notification opens the home-screen app | _pending_ |
| Deleting the icon → next push 404/410 → subscription deleted | _pending (optional)_ |
