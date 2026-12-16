# HTTPS with a local CA

iOS only installs a PWA and delivers Web Push from a secure origin, so HeadlessSlicer is
served at `https://print.lan` with a certificate from a private root CA that only your
devices trust. The CA is created by `scripts/gen-certs.sh` (using
[mkcert](https://github.com/FiloSottile/mkcert)) and lives in the git-ignored `certs/`
folder. The script never installs the CA on the machine that runs it.

## 1. DNS: point the hostname at the Docker host

Give the hostname (default `print.lan`) a fixed address on your LAN, then add a DNS
record for it. iPhones do not read `/etc/hosts`, so it has to be real DNS:

- **Router:** most routers have "local DNS", "static DNS" or "DNS rebind / hosts" settings.
  Add `print.lan` -> the Docker host's IP (give the host a DHCP reservation first).
- **Pi-hole:** Local DNS -> DNS Records -> domain `print.lan`, IP of the Docker host.
- **AdGuard Home:** Filters -> DNS rewrites -> `print.lan` -> IP of the Docker host.

Check from another device: `nslookup print.lan` (or `ping print.lan`) returns the host's IP.
Avoid `.local` (reserved for mDNS) and real TLDs you do not own. If the iPhone uses a
private/encrypted DNS profile or iCloud Private Relay for Wi-Fi, turn it off for this
network, or it will not see your local record.

## 2. Generate the certificates

On the machine with the repository (needs `mkcert`: `brew install mkcert`, or see the
mkcert README for Linux):

```sh
make certs                                          # print.lan
make certs CERT_ARGS="--host printer.home --ip 192.168.1.20"
```

Options: `--host NAME` (also `HS_HOSTNAME`), `--ip ADDR` (also `HS_LAN_IP`, adds the IP as
a SAN), `--extra NAME_OR_IP` (repeatable), `--force`. `localhost`, `127.0.0.1` and `::1`
are always included. If you change the hostname, set the same `HS_HOSTNAME` in `.env`.

What you get under `certs/`:

| Path | Purpose |
| --- | --- |
| `ca/rootCA.pem`, `ca/rootCA-key.pem` | The CA. Keep the key private; it is never mounted into a container. |
| `server/server.crt`, `server/server.key` | What Caddy serves (mounted read-only at `/certs`). |
| `export/HeadlessSlicer-LocalCA.crt` / `.cer` | The root CA to install on phones (PEM / DER). |

The script prints the CA SHA-256 fingerprint; keep it to compare on the iPhone. The server
certificate is valid for about 821 days (mkcert's fixed lifetime, under the 825 days Apple
accepts). Running the script again keeps the CA and re-issues the server certificate only if
it is missing, the names changed or it expires within 30 days. `--force` replaces the CA too,
which invalidates the profile on every phone.

If the Docker host is another machine, run `make certs` anywhere and copy `certs/server/`
(and keep `certs/ca/` and `certs/export/` where you can reach them) to `certs/` in the
checkout on the host, or set `HS_CERTS_DIR`.

## 3. Start the stack

```sh
make up        # fails with a hint if there are no certificates yet
```

`https://print.lan` (port 443) serves the app and `/api`, including the `/api/ws`
WebSocket (wss). Port 80 only redirects to HTTPS. To use other host ports (for example when
80/443 are taken), set `HS_HTTPS_PORT` and `HS_HTTP_PORT` in `.env`; the URL then needs the
port (`https://print.lan:8443`). Set `HS_BIND_ADDRESS` to the host's LAN IP to listen on
that address only.

**Plain HTTP for development** (no certificates, bound to localhost only): `make dev-up`
serves http://localhost:8080 (`HS_DEV_HTTP_PORT`). Browsers treat `localhost` as a secure
context, but a phone cannot use it. `make down` stops either variant.

## 4. Install and trust the CA on the iPhone

1. AirDrop `certs/export/HeadlessSlicer-LocalCA.crt` to the iPhone (or use the `.cer`
   copy; if AirDrop is not an option, email it or put it in iCloud Drive and open it in Files).
2. A "Profile Downloaded" notice appears. Open **Settings -> General -> VPN & Device
   Management -> Downloaded Profile** (older iOS: Profile Downloaded near the top of
   Settings), then **Install** and enter the passcode. Before confirming, tap **More
   Details** and check that the SHA-256 fingerprint matches the one the script printed.
3. **Enable full trust:** Settings -> General -> About -> **Certificate Trust Settings**,
   switch on "mkcert ..." under "Enable full trust for root certificates". Without this
   step Safari still warns, even though the profile is installed.
4. Open `https://print.lan` in **Safari**: no warning, padlock present.
5. Tap Share -> **Add to Home Screen**, then launch the app from the icon. Push
   notifications work only from the home-screen app (iOS 16.4+).

Other devices (desktop browsers) need the same CA: import `ca/rootCA.pem` into that
device's trust store yourself; this repository never does it for you.

> Status: the iPhone steps were written from the HS-05 spike notes and have not been
> verified on a device by the author of this document.

## Troubleshooting

- **Safari says the connection is not private / certificate not trusted:** the profile is
  installed but not fully trusted. Do step 4.3.
- **`print.lan` not found / server not found:** DNS. Check the record, that the phone uses
  your router/Pi-hole as its DNS (not a public resolver or Private Relay), and reconnect
  Wi-Fi to refresh the cache.
- **Certificate name mismatch:** the URL must be one of the certificate's names. Run
  `openssl x509 -in certs/server/server.crt -noout -ext subjectAltName`. After changing
  the hostname or IP, run `make certs CERT_ARGS=...` again and `docker compose restart web`.
- **`make up` says no certificate:** run `make certs`. If the hostname in `.env` differs
  from the one used for the certificate, Caddy serves it but clients see a name mismatch.
- **Port 80 or 443 already in use:** change `HS_HTTP_PORT` / `HS_HTTPS_PORT` in `.env`.
- **Check from a computer without touching its trust store:**
  `curl --cacert certs/ca/rootCA.pem --resolve print.lan:443:<host-ip> https://print.lan/api/health`
- **Install the PWA, but push does not work:** Add to Home Screen first and open the
  app from the icon; HTTPS must be valid (no warnings) for the service worker to register.
- **Profile does not appear after AirDrop:** use the `.crt`, accept the AirDrop prompt, and
  look under Settings -> General -> VPN & Device Management.

## Renewal

- The **CA** lasts about 10 years (mkcert default). Phones keep trusting it, so nothing
  to do until it expires.
- The **server certificate** lasts about 821 days. Renew by running `make certs` again
  within the last 30 days (before that it is a no-op), then `docker compose restart web`
  so Caddy reloads the files. Nothing changes on the phones, because the CA is the same.
- Keep `certs/ca/` backed up. If it is lost, or you use `--force`, generate new certificates and
  reinstall and re-trust the new CA on every device.
