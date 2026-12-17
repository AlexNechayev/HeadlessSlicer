# Troubleshooting

Start with `docker compose ps` (all three services should be healthy) and `make logs`
(JSON logs; set `HS_LOG_LEVEL=DEBUG` and `make up` for more). `GET /api/health` reports the
version and whether the database answers. Related: [install](install.md),
[https.md](https.md), [profiles](profiles.md), [upgrade](upgrade.md).

> **Diagnostics section.** The Settings page has no Diagnostics section yet (it is only a
> placeholder in the code), so the logs and `/api/health` are the diagnostics for now.

## Push notifications

- **Test push fails with 403 / `BadJwtToken` in the logs.** Apple rejects a VAPID contact on
  a private domain. Set `HS_VAPID_CONTACT` to a `mailto:` or `https://` URI on a real, public
  domain (not `*.lan`, `localhost`, your own hostname). `.env` does not pass this variable
  through; use a `docker-compose.override.yml` as shown in [install.md](install.md), then
  `docker compose up -d` and enable notifications again.
- **Enable notifications does nothing or the prompt never appears.** Open the app from the
  home-screen icon, not a Safari tab; iOS 16.4 or later; the prompt only follows a tap. If it was
  denied, re-enable under iOS Settings -> Notifications. Check Focus modes too.
- **"subscription expired, enable again".** The push service answered 404/410 and the
  subscription was removed; tap Enable notifications again. Reinstalling the home-screen icon
  or changing the hostname/port also needs a new subscription.
- Real-device delivery to a closed app has not been verified by the author (see install.md).

## HTTPS and the iPhone

- **Safari says the certificate is not trusted, though the profile is installed.** Enable
  full trust under Settings -> General -> About -> Certificate Trust Settings.
- **Server not found.** DNS: check `nslookup print.lan` from another device; turn off
  iCloud Private Relay or private DNS on that Wi-Fi.
- **Name mismatch.** The URL must be one of the certificate's names; see
  [https.md](https.md) for the `openssl` check and regenerating with `make certs`.
- More cases (ports in use, renewing the certificate, CA loss) are in [https.md](https.md).

## WebSocket (live status) fails

The app uses `wss://print.lan/api/ws`. The bundled Caddy proxies the upgrade as is, so a
failure usually comes from something **in front of** it: a reverse proxy (nginx, Traefik,
Nginx Proxy Manager) that does not forward `Upgrade` and `Connection: upgrade` headers, or
an idle timeout that is too short. Either point the phone straight at the Caddy of this
stack, or enable WebSocket support/long timeouts on your proxy. Also check that the
certificate is trusted: a WebSocket to an untrusted host fails silently even if the page
loaded. In the browser console, look for failed `/api/ws` requests.

## Slicing

- **Slice fails with exit 137.** The slicer was killed for lack of memory (OOM). Raise
  `HS_SLICER_MEMORY` in `.env` (default `2g`, never below `1g`), make sure the VM/LXC has
  that much RAM free, and `make up`. Simplify or decimate a very large model if it still fails.
- **Timeout.** A slice running longer than `HS_SLICE_TIMEOUT_S` (default 600 s) is killed;
  raise it in `.env`.
- **"Plate does not fit" / the model does not fit the bed.** The 3MF or STL is larger than
  the active printer's bed. Check the active printer in Settings -> Slicer profiles (is it
  the right machine and bed size?), rotate or scale the model, or pick another plate of a
  3MF. A 3MF made for a bigger printer will not fit unless you re-slice it for yours.
- **Import says `unresolved_inheritance`.** See [profiles.md](profiles.md): add the vendor
  folder ZIP or align Orca versions.
- **Slice result differs from the desktop.** Compare the Orca versions
  (`HS_ORCA_VERSION` vs desktop) and re-import profiles; see [upgrade.md](upgrade.md).
- **Everything queued stays "queued".** Check that the `slicer` container is healthy and
  `make logs` for its self-test failing at start.

## Moonraker

- **Connection test fails from the app but the URL works in your browser.** The api in the
  Docker host connects, not the phone. Make sure the host can reach the printer
  (`docker compose exec api python -c "import urllib.request as u;print(u.urlopen('http://moonraker.lan:7125/server/info').read()[:80])"`),
  that DNS names resolve inside the container (use an IP if the Docker host's DNS does not know
  `moonraker.lan`) and that the port is 7125 (Moonraker), not 80 (Mainsail/Fluidd).
- **403 / "forbidden".** Moonraker's `[authorization]` section: add the Docker host's IP or
  subnet to `trusted_clients` (for example `192.168.x.0/24`), or set an API key in the
  app's Printer connection. Restart Moonraker after editing `moonraker.conf`.
- **CORS.** The browser does not call Moonraker (the api does), so `cors_domains` is
  normally not the problem; add `https://print.lan` there only if you hit a browser-side
  CORS error with the optional Mainsail link.

## Spoolman

There is no separate Spoolman URL in HeadlessSlicer: spools are read through Moonraker.
If **Filament mapping** says Spoolman is not reachable:

- Configure `[spoolman]` with the correct `server:` in `moonraker.conf` and restart Moonraker.
- Check that Moonraker can reach Spoolman (Moonraker's own log) and that the printer
  connection in the app works first.
- The mapping section also needs activated profiles ([profiles.md](profiles.md)).

## Data and startup

- **api exits at start, "schema newer than build".** The data volume was written by a newer
  version; upgrade the code or restore a backup ([upgrade.md](upgrade.md)).
- **Permission denied on `/data`.** A host-path `HS_DATA_VOLUME` must be owned by UID 10001
  (`sudo chown -R 10001:10001 <path>`).
- **`make up` says there is no certificate.** `make certs`, or `make dev-up` for plain HTTP.
