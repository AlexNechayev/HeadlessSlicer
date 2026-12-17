# Install

HeadlessSlicer is one Docker Compose stack (`web` Caddy, `api` FastAPI, `slicer` OrcaSlicer
worker) that you run on a Docker host in your LAN and use from an iPhone as a home-screen app.
Related: [HTTPS](https.md), [profiles](profiles.md), [upgrade](upgrade.md),
[troubleshooting](troubleshooting.md).

## 1. The Docker host

Any Linux machine with Docker Engine and the Compose plugin works. On Proxmox, use either:

- a **VM** (simplest, no surprises with Docker), or
- an **LXC** container with Docker inside (needs "nesting" enabled, and usually a
  privileged or keyctl-enabled container; follow Proxmox's own Docker-in-LXC guidance).

Sizing (the slicer is the only heavy part):

| Resource | Minimum | Notes |
| --- | --- | --- |
| RAM | 2 GB total for the guest | Slicing a large model can need more than 1 GB; the slicer container is capped by `HS_SLICER_MEMORY` (default `2g`, never set below `1g`). Give the guest at least that plus ~512 MB for the rest. |
| CPU | 2 vCPU | Slicing is single job at a time (FIFO queue), more cores make it faster. |
| Disk | 10 GB | Images are a few GB (the slicer image holds OrcaSlicer); the data volume grows with jobs, which are deleted after 24 h by default (`HS_JOB_TTL_HOURS`). |
| Architecture | amd64 or arm64 | The Orca checksums for both are pinned in `slicer/Dockerfile`. |

Give the host a fixed LAN address (a DHCP reservation on the router). Needs internet access
at build time (Docker Hub, the OrcaSlicer GitHub release). At runtime the `slicer` container has
no outbound network; the `api` needs to reach Moonraker and (for link import) printables.com.

## 2. Get the code and configure it

```sh
git clone https://github.com/AlexNechayev/HeadlessSlicer.git
cd HeadlessSlicer
cp .env.example .env      # optional: every value has a default
```

`.env` is read by `docker compose` from the repository root. Every variable in
`.env.example`:

| Variable | Default | Meaning |
| --- | --- | --- |
| `HS_HOSTNAME` | `print.lan` | Site name served by Caddy. Must match the certificate. |
| `HS_HTTPS_PORT` | `443` | Host port for HTTPS. If not 443, URLs need it (`https://print.lan:8443`). |
| `HS_HTTP_PORT` | `80` | Host port that redirects to HTTPS. |
| `HS_CERTS_DIR` | `./certs` | Folder containing `server/server.crt` and `server/server.key`. |
| `HS_DEV_HTTP_PORT` | `8080` | Plain-HTTP port of `make dev-up` (bound to 127.0.0.1). |
| `HS_BIND_ADDRESS` | `0.0.0.0` | Host address to listen on. Set the host's LAN IP (e.g. `192.168.x.x`) to keep it LAN-only. |
| `HS_DATA_VOLUME` | `hs-data` | What is mounted at `/data` (profiles, jobs, `app.db`, VAPID key). A named volume or a host path writable by UID 10001 (`sudo chown -R 10001:10001 <path>`). |
| `HS_LOG_LEVEL` | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`. |
| `HS_MOONRAKER_URL` | unset | Moonraker base URL, e.g. `http://moonraker.lan:7125`. Can instead be set in the app (Settings). Leave it unset rather than empty. |
| `HS_ORCA_VERSION` | `2.4.2` | Build argument: OrcaSlicer version. Keep it equal to your desktop version. See [upgrade](upgrade.md). |
| `HS_ORCA_SHA256` | empty | Build argument: SHA-256 of the AppImage; empty uses the pinned sums (only for 2.4.2). |
| `HS_SLICER_MEMORY` | `2g` | Memory limit of the slicer container. |
| `HS_IMAGE_TAG` | `local` | Tag of the locally built `api` and `web` images. |

Also read by `docker-compose.yml` but not listed in `.env.example`: `HS_SLICE_TIMEOUT_S`
(per-slice timeout in seconds, default `600`).

> **Settings that do not reach the api from `.env`.** The api understands more `HS_*`
> variables (see the table in `backend/README.md`: for example `HS_VAPID_CONTACT`,
> `HS_MAX_UPLOAD_MB`, `HS_JOB_TTL_HOURS`), but `docker-compose.yml` passes only
> `HS_DATA_DIR`, `HS_LOG_LEVEL` and `HS_MOONRAKER_URL` to the container. To set another one,
> add it with a `docker-compose.override.yml` next to the compose file:
>
> ```yaml
> services:
>   api:
>     environment:
>       - HS_VAPID_CONTACT=mailto:you@your-real-domain.example
> ```
>
> `docker compose` picks up `docker-compose.override.yml` automatically (but `make dev-up`
> names its files explicitly, so the override applies to `make up` only).

## 3. DNS name and certificates

1. Add a local DNS record `print.lan` -> the Docker host's IP on your router or Pi-hole
   (iPhones do not read `/etc/hosts`). Steps for router, Pi-hole and AdGuard Home are in
   [https.md, section 1](https.md).
2. Create the local CA and the server certificate, on any machine with `mkcert`:
   `make certs` (see [https.md, section 2](https.md) for options and for copying `certs/`
   to the Docker host). If you change the hostname, use the same value in `.env`.

Do not duplicate these steps here; [https.md](https.md) is the reference.

## 4. Start it

```sh
make up        # docker compose up -d --wait; builds the images on first run (several minutes)
make logs      # follow the logs (Ctrl-C to leave)
make down      # stop (volumes are kept)
```

`make up` refuses to start without `certs/server/server.crt` and `server.key`. For a quick
try without certificates use `make dev-up` (http://localhost:8080 on the host only; a phone
cannot use it, and push needs HTTPS).

The first build downloads OrcaSlicer, verifies its SHA-256 and runs a slice of a reference
cube at build time; `make images` shows the image sizes.

### First-run check

From a computer that trusts the CA, or without touching trust stores:

```sh
docker compose ps                  # api, slicer, web: healthy
curl --cacert certs/ca/rootCA.pem --resolve print.lan:443:<host-ip> https://print.lan/api/health
```

The health response has `"status": "ok"` and a reachable database. Then open
`https://print.lan` on a desktop browser (after trusting the CA there) to see the app tabs.

## 5. iPhone: trust the CA, install the app

Requires iOS or iPadOS 16.4 or later. Follow [https.md, section 4](https.md): AirDrop the
`.crt`, install the profile, check the fingerprint, **enable full trust** under
Settings -> General -> About -> Certificate Trust Settings, open `https://print.lan` in
Safari, Share -> **Add to Home Screen**, and launch from the icon. The app's identity (storage,
push subscription) is bound to the exact `scheme://host:port`, so settle on the final hostname
and port before installing on the phone; changing either later means installing again.

## 6. Notifications

Web Push on iOS works only from the home-screen app, and Apple rejects push senders whose
VAPID contact is on a private domain.

1. **Set the VAPID contact first.** `HS_VAPID_CONTACT` must be a `mailto:` or `https://` URI on a
   **public** domain (default `mailto:headlessslicer@example.com`, which Apple accepts). Values
   like `mailto:me@print.lan`, `https://print.lan` or anything on `localhost` or `*.lan` make
   Apple answer **403 `BadJwtToken`**. Use an address you control on a real domain, via the
   override file shown above, then `docker compose up -d`.
2. In the installed app: Settings -> **Notifications** -> **Enable notifications**, and allow
   the iOS prompt (it must come from your tap). Choose which events notify you
   (print complete, failed, cancelled, paused) with the checkboxes, and use **Send test** to
   send a test push. If iOS permission was denied, change it in iOS Settings -> Notifications.

> **Not verified on a device.** The server side is tested and Apple accepted the VAPID
> signature in the HS-05 spike, but a delivery to a closed home-screen app on a real iPhone
> has not been confirmed by the author of this guide. The VAPID keys are generated on first
> start and stored as `vapid_private.pem` in the data volume; do not delete it, or phones
> must subscribe again.

## 7. Connect Moonraker and Spoolman

Settings -> **Printer connection**:

- **Moonraker URL**, e.g. `http://moonraker.lan:7125` (also settable with `HS_MOONRAKER_URL`).
- **API key** (optional): only if your Moonraker requires one.
- **Mainsail URL** (optional).
- Use the connection test button; saving reconnects live.

The api (not the phone) talks to Moonraker, so Moonraker must accept connections from the
Docker host: check `trusted_clients` and `cors_domains` in `moonraker.conf` (see
[troubleshooting](troubleshooting.md)).

**Spoolman** is read through Moonraker's Spoolman integration; there is no separate Spoolman
URL in HeadlessSlicer. Configure `[spoolman]` in Moonraker first. Then Settings ->
**Filament mapping** lists your spools and lets you map each Spoolman filament to an Orca
filament preset; see [profiles.md](profiles.md).

Next: import your slicer profiles ([profiles.md](profiles.md)).

## Not built yet

Settings has no Diagnostics section yet (the page has a placeholder comment for it), and a
dedicated Spoolman URL setting does not exist. The troubleshooting guide uses `make logs`
and `/api/health` instead.
