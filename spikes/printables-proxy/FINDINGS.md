# HS-04 findings: embedding Printables through a reverse proxy

Spike date: 2026-12-14. Issue: #5. PRD: F2, F3, R1, R2.

## TL;DR

- **The proxy idea does not work against the real site.** Every HTML page on
  `www.printables.com` answers server-side requests with **HTTP 403 and
  `cf-mitigated: challenge`** (a Cloudflare managed challenge). The proxy can
  only show the challenge page, and getting past it would mean defeating bot
  protection, which we will not do.
- **Downloads are gated by Cloudflare Turnstile, not (at the first gate) by
  login.** Printables' own GraphQL API answers ordinary requests and returns
  model metadata and file IDs anonymously. But the mutation that turns a file ID
  into a signed download link (`getDownloadLink`) answers anonymous requests with
  `turnstile_verification_failed`. A Turnstile token can only come from a person
  in a real browser on printables.com. Our server can't get one legitimately.
- **The interception mechanism itself works** (tested on an offline fixture):
  the injected script catches single-file and download-all requests, reports the
  model ID and file IDs to the parent via `postMessage`, and answers the request
  locally so nothing downloads. But a captured file ID is useless to the server
  without a download link.
- **The "headless Chromium" idea in PRD R1 is off the table.** Its only purpose
  would be to get through the Cloudflare challenge and Turnstile from a server,
  which is bot-protection evasion.
- **Recommendation:** drop the embedded proxy (HS-24, HS-25) from the MVP. The
  user downloads the file in Safari, where Printables' checks run as designed
  for a human, and hands the file to the app by upload or the iOS Share Sheet. A
  paste-link step can still show the model name, licence and file list through
  the anonymous metadata API, as an optional enhancement. Details are at the end.

## Method

These were plain `curl`/`httpx` requests from one residential IP. Every request
used an honest User-Agent (`HeadlessSlicer-spike/0.1
(+https://github.com/AlexNechayev/HeadlessSlicer)`) and normal Accept headers.
No cookies were sent or kept. There was no browser impersonation, no challenge
solving and no retries. About 20 requests to Printables hosts in total, and no
crawling. One public-domain model was used as the sample: **3D BENCHY, model
3161**, by Prusa Research.

## Evidence

| Request | Result | Key response headers / body |
|---|---|---|
| `GET https://www.printables.com/` | **403** | `cf-mitigated: challenge`, `server: cloudflare`, `x-frame-options: SAMEORIGIN`, challenge CSP pointing at `challenges.cloudflare.com`, `critical-ch`/`accept-ch` client hints; body is the "Just a moment..." challenge page |
| `GET https://www.printables.com/model/3161-3d-benchy` | **403** | same as above (`cf-mitigated: challenge`) |
| `GET https://www.printables.com/sitemap.xml` | **403** | challenge |
| `GET https://www.printables.com/robots.txt` | 200 | `User-agent: *` / `Allow: /` / `Disallow: /world/`, cached at the edge (`cf-cache-status: HIT`) |
| `GET https://api.printables.com/graphql/` | 400 JSON | `Must provide query string.` (a normal GraphQL answer, no challenge) |
| `POST https://api.printables.com/graphql/` `{ __typename }` | 200 | `{"data":{"__typename":"Query"}}` |
| `POST .../graphql/` introspection | 200 with errors | `GraphQL introspection has been disabled` |
| `POST .../graphql/` `print(id:"3161"){ name license stls{id name fileSize} gcodes{...} }` | 200 | Full metadata: `3dbenchy.stl` (file id 49068, 11,285,384 B), 4 gcodes with IDs, licence "Creative Commons, Public Domain" |
| `POST .../graphql/` `getDownloadLink(id:"49068", printId:"3161", fileType: stl, source: model_detail)` | 200 | `{"ok":false,"errors":[{"field":"non_field_error","messages":["turnstile_verification_failed"]}],"output":null}` |
| same with `fileType: pack` (download all) | 200 | same `turnstile_verification_failed` |
| `OPTIONS .../graphql/` with `Origin: https://print.lan` | 200 | **no** `Access-Control-Allow-*` headers, so a page on our origin can't call the API from the phone either |
| `GET https://api.printables.com/robots.txt` | 404 | none published for the API host |
| `HEAD https://media.printables.com/media/prints/3161/stls/.../3dbenchy_preview.png` | 200 | `access-control-allow-origin: *`, `cache-control: public, max-age=31536000`, `cf-cache-status: HIT`. Images and previews are served from a CDN without a challenge |
| `HEAD https://files.printables.com/` | 200 | file host behind Cloudflare. Model files are reached only through the signed link from `getDownloadLink`, which we could not obtain |

Through the spike proxy (`uv run uvicorn app:app --port 8404`):

| Proxy request | Result |
|---|---|
| `/browse/printables/` | 502 + `x-hs-upstream: cloudflare-challenge` (challenge detected, not relayed) |
| `/browse/printables/model/3161-3d-benchy` | 502, same |
| `/browse/printables/__media/media/prints/3161/.../3dbenchy_preview.png` | 200, 59,942 B |
| `/resolve?url=https://www.printables.com/model/3161-3d-benchy` | 200, model metadata and file IDs (see above) |

One probe was deliberately abandoned. We started checking whether
`getDownloadLink` accepts a Turnstile token argument, then stopped, because
that line of inquiry only matters for getting around the check.

## Answers

### Does downloading a model file require a Printables login?

**Not at the first gate, but a server can't download anyway.** The API doesn't
answer anonymous download requests with "login required". It answers
`turnstile_verification_failed`. So the gate in front of a download is a
Cloudflare Turnstile token: proof that a human in a real browser on
printables.com made the request. We did not test whether a logged-in session
skips Turnstile. Doing so would mean using a session cookie, which is out of
scope. Even if it did skip Turnstile, storing the user's Printables session
token on our server to make automated downloads would be "reusing session
cookies", and we reject it. **For PRD R2: anonymous only, no stored session
token. The question is moot for server-side downloads.**

Manual check left for a person (not done by the agent): in Safari, logged out
of Printables, open a model and tap Download. We expect it to work, with
Turnstile normally invisible. If it does, the "download on the phone" flow
below needs no Printables account.

### How are file download links obtained?

Not from the page. The front end calls Printables' GraphQL API at
`https://api.printables.com/graphql/`:

1. `print(id: $modelId)` returns the files: `stls { id name fileSize
   filePreviewPath }`, `gcodes { id name fileSize }`, plus the licence and author.
   This is anonymous and not challenged today.
2. The mutation `getDownloadLink(id: $fileId, printId: $modelId, fileType:
   stl|gcode|...|pack, source: model_detail)` returns `output { link ttl count }`,
   a short-lived signed link to the file host. `fileType: pack` with the model ID
   is "download all". It is gated by Turnstile (see above).

The API is undocumented and introspection is disabled. Field names were
confirmed by trial against the live API (2026-12-14) and may change without
notice. Previews and images come from `media.printables.com`, a public CDN with
`ACAO: *`.

### Do server-side fetches get blocked?

**Yes for HTML pages; no (today) for the metadata API and the image CDN.**
All `www.printables.com` pages we tried return a Cloudflare managed challenge
(`403` + `cf-mitigated: challenge`). This holds even though `robots.txt`
allows them. `robots.txt` doesn't override the site's bot protection, and the
challenge is the operator's answer for automated clients. `api.printables.com`
and `media.printables.com` answered normally. The download step is
protected separately by Turnstile.

## What the spike code does

`app.py` + `rewrite.py` + `static/`:

| Capability | Status |
|---|---|
| Fetch pages/assets server-side (`/browse/printables/...`, `__api`, `__media`, `__files` mounts) | Works. Assets and API pass through; **HTML pages are challenged upstream** |
| Strip `X-Frame-Options`, remove CSP `frame-ancestors`, drop COOP/COEP | Works (unit tested) |
| Rewrite absolute `https://`, `//` and JSON-escaped `https:\/\/` Printables URLs to the proxy mounts; rewrite `Location` | Works (unit tested) |
| Inject `inject.js` at the start of `<head>` | Works (unit tested) |
| Anonymous only: no client cookies upstream, no upstream `Set-Cookie` relayed | Works (unit tested) |
| Detect `cf-mitigated: challenge`, **don't relay it**, return 502 + `postMessage({type:"hs:blocked"})` so the host can show the fallback banner | Works (unit tested and seen in the host page) |
| Host page (`/`) with iframe, event log, blocked banner and paste-link box | Works |
| `inject.js` network layer: wraps `fetch` and `XMLHttpRequest`, catches `getDownloadLink` (single file and `pack`), posts `{type:"hs:download", modelId, fileIds, fileType, all}` to the parent and answers locally | Works **on the offline fixture**. Not verified on the live site, which can't be loaded |
| `inject.js` DOM layer: capture-phase click on download-looking links/buttons | Works on the fixture. Selectors are guesses, since the live DOM couldn't be inspected |
| `/resolve?url=`: paste-link prototype using the metadata API | Works against the live API |

Fixture run (host page → "Fixture page" → click each button; logged by the
host page via `postMessage`):

```
{"via":"dom","modelId":"3161","fileIds":["49068"],"all":false,"label":"download"}
{"via":"graphql","modelId":"3161","fileIds":["49068"],"fileType":"stl","all":false}
{"via":"graphql","modelId":"3161","fileIds":["13745"],"fileType":"gcode","all":false}   (XHR path)
{"via":"graphql","modelId":"3161","fileIds":[],"fileType":"pack","all":true}            (download all)
{"via":"dom","modelId":"3161","fileIds":[],"all":false,"label":"direct file link"}
```

The fixture page received `intercepted_by_headless_slicer` as the mutation
response, which shows the request was answered locally and not sent upstream.
A button click produces both a `dom` and a `graphql` event. A real
implementation would de-duplicate them.

Even if pages loaded, embedding would still fail at the download step.
Turnstile widgets are bound to the site's own hostnames, so the widget can't
produce a valid token on our proxied origin. The captured IDs could not be
turned into files by the server.

## Why headless Chromium (PRD R1) is off the table

R1 suggests a real browser engine on the server "if plain HTTP is challenged".
Plain HTTP *is* challenged. A server-side headless browser would exist only to
pass the Cloudflare challenge and Turnstile without a human. That is the
"stealth headless browser" / bot-evasion category, and it is also fragile:
Cloudflare actively detects headless browsers. **Reject it and close R1 as
"won't do".**

## Terms and robots

- `www.printables.com/robots.txt`: `Allow: /`, `Disallow: /world/`. The API
  host publishes none (404). Robots permission doesn't override the active
  Cloudflare challenge, which is a clear operational "no" for automated page
  fetches.
- Printables Terms of Service
  ([prusa3d.com](https://www.prusa3d.com/page/terms-of-service-of-printablescom_231249/))
  have no explicit scraping, framing or API clause. §4.3 limits use of the
  websites to "the usual manner and for the anticipated purposes". §1.5
  reserves some features for registered users. Model licences are chosen per
  model by the uploader (§2.3, §2.6), so the app should show the licence it
  resolves.
- Prusa runs an **official Prusa MCP server** (`https://mcp.prusa3d.com/mcp`,
  [terms](https://www.prusa3d.com/p/prusa-mcp/prusa-mcp-terms-and-conditions-2026-11-01/)).
  It needs a Prusa account, is aimed at AI assistants, routes printing through
  Prusa Connect/EasyPrint (not Moonraker), documents no file-download tool, and
  Art. 6.2 forbids using it to build a "competing or derivative service". It
  doesn't fit our needs.
- The undocumented GraphQL metadata API is used here at human pace for data the
  public page shows anyway. This is a grey area under §4.3 and could be
  challenged at any time. Treat it as optional and degrade gracefully.

## Alternatives evaluated

| Option | Works? | Verdict |
|---|---|---|
| Reverse proxy + iframe (PRD F2 as written) | No: pages challenged; downloads need Turnstile | **Drop from MVP** |
| Server-side headless Chromium | Only by evading bot protection | **Rejected** |
| Stored Printables session token (R2) | Untested; amounts to reusing session cookies | **Rejected** |
| Direct iframe of printables.com (no proxy) | No: `X-Frame-Options: SAMEORIGIN` | Rejected |
| Phone calls the API directly from the PWA | No: no CORS headers for our origin; download still needs Turnstile | Rejected |
| **User downloads in Safari, then uploads to the app** (file picker) | Yes: human in a real browser, Printables' checks run as designed | **Recommended MVP path** |
| **iOS Share Sheet → Shortcut that POSTs the file to `print.lan`** | Should work (Shortcuts "Get Contents of URL" with a form body); not built in this spike | Recommended, P1 |
| Web Share Target in the PWA manifest | Not supported by iOS Safari home-screen apps as far as we know; check in HS-05 | Revisit later |
| Paste link → metadata via GraphQL (name, licence, file list, previews) | Yes today (anonymous, not challenged) | Optional enhancement on top of upload; never the only path |
| Paste link → server downloads files | No (Turnstile) | Rejected |
| Safari Web Extension on printables.com that hands files to the app | Plausible, runs in the user's own browser; needs an Xcode-built containing app | P2 idea |
| Switch MVP source (e.g. Thingiverse or MyMiniFactory official APIs with API keys) | Not tested here | Worth a separate spike if server-side download is a hard requirement |

## Recommendation for HS-23 (downloader) and HS-24 (proxy)

**MVP flow: "find on Printables, download on the phone, hand the file to
HeadlessSlicer".**

1. Browse becomes **Import**: a big "Upload model files" button
   (`<input type=file multiple accept=".stl,.3mf,.obj,.zip">`), a "Find on
   Printables" link that opens printables.com in Safari (a new tab, not an
   iframe), and an optional paste-link box.
2. The user taps Download in Safari. Printables runs Turnstile (or login, if
   they want) for a real human, and the file lands in Files › Downloads.
3. The user returns to the app and uploads, or uses the Share Sheet shortcut
   (P1). The server ingests the files (F3) and the New Print Job sheet opens.
4. If a Printables link was pasted, the server attaches name, author, licence
   and source link from the metadata API. If that API is blocked, the job
   proceeds without metadata.

Suggested task changes:

- **HS-23 "Printables model downloader" → "Model upload ingest"** (P0):
  multipart upload of STL/3MF/OBJ/ZIP into a job directory, with size/type
  validation. Optional `POST /api/printables/resolve` (model URL → metadata and
  file list via GraphQL) with clear errors (`blocked`, `not_found`) and no
  server-side file download. Port `rewrite.model_id_from_url` and the
  `/resolve` query from this spike.
- **HS-24 "Printables reverse proxy" → close as won't do.** Move the
  `/api/printables/health` idea into HS-23 as a health check of the metadata
  API, shown in Diagnostics (HS-40 depends on HS-24, so update that
  dependency).
- **HS-25 "Download interception" → close as won't do.** Nothing to intercept
  without the proxy. Keep `static/inject.js` in this spike for reference if
  Printables ever offers an embeddable or partner path.
- **HS-26 "Browse tab" → "Import tab"**: upload button, "Find on Printables"
  link (opens Safari), paste-link card (metadata preview), short how-to.
  Uploads open the New Print Job sheet. Depends on HS-11 and HS-23 only.
  HS-27 already depends on HS-26, so its chain still holds.
- **HS-43 "Paste-link fallback" → "Share to HeadlessSlicer (iOS Shortcut)"**
  (P1): a documented or shared Shortcut for the Share Sheet that POSTs files
  (and optionally the page URL) to the upload API. Paste-link itself is folded
  into HS-26.
- **PRD**: rewrite F2 and UF2/UF3 around the upload flow. Close R1 (headless
  Chromium rejected, evidence here) and R2 (anonymous only, no stored session
  token; the download gate is Turnstile). Rename the Browse tab to Import in
  F1. Add a P2 entry for a Safari Web Extension or an official-API source.

## How to run

```sh
cd spikes/printables-proxy
uv sync
uv run pytest -q                       # offline, uses httpx.MockTransport
uv run uvicorn app:app --port 8404     # then open http://localhost:8404/
```

In the host page, "Printables home" or "Benchy (real)" shows the blocked
banner. "Fixture page" exercises interception: click the Download buttons and
watch the log. "Resolve" fetches metadata for a pasted model link.
