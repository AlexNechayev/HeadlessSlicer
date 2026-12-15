# HS-05 iPhone test (owner)

Goal: a push sent from the Mac arrives on the iPhone while the home-screen app is **closed**.
Needs iOS 16.4+, the Mac and iPhone on the same Wi-Fi, ~15 minutes. Run every Mac command from
this folder (`spikes/ios-pwa-push/`). Nothing here changes the Mac's keychain or trust store.

## 1. Generate the certs (Mac)

```sh
cd spikes/ios-pwa-push
./gen-certs.sh                    # default hostname print.lan, LAN IP auto-detected
# or: ./gen-certs.sh --host print.lan --ip 192.168.1.20
uv run server.py                  # HTTPS on 0.0.0.0:8443; leave it running
```

`gen-certs.sh` prints the URLs to try and the CA's **SHA-256 fingerprint**: keep that output
visible. The server needs the Mac awake (e.g. `caffeinate -d` in another terminal).

## 2. Make the hostname resolve

Pick **one**. The cert covers all three, but the app's identity is the exact URL you add to the
home screen, so use the same one from step 5 onward.

- **A. DNS entry (preferred, matches the PRD):** in the router or Pi-hole/AdGuard, add a local
  DNS record `print.lan → <Mac LAN IP>` (Pi-hole: *Local DNS → DNS Records*). Check it on the Mac
  with `dscacheutil -q host -a name print.lan`. On the iPhone, toggle Wi-Fi off and on if it
  doesn't resolve. URL: `https://print.lan:8443`.
- **B. No DNS: use the Mac's Bonjour name.** iPhones resolve `*.local` natively. URL:
  `https://<LocalHostName>.local:8443` (shown by `gen-certs.sh`; `scutil --get LocalHostName`).
- **C. No DNS: use the IP.** `https://<LAN IP>:8443`. Works, but a DHCP change breaks the
  installed app. Give the Mac a DHCP reservation first.

Tip: If the iPhone uses iCloud Private Relay or a VPN/DNS profile that ignores the local
resolver, `print.lan` may not resolve. Use B for the test in that case.

## 3. Install the CA on the iPhone

1. On the Mac, AirDrop `certs/HeadlessSlicer-LocalCA.crt` to the iPhone (Finder → right-click →
   Share → AirDrop). If AirDrop is unavailable, e-mail it to yourself and open the attachment
   in Mail.
2. The iPhone says *Profile Downloaded*. Open **Settings → Profile Downloaded** (top of Settings,
   or **General → VPN & Device Management**) → **Install**, enter the passcode, then **Install**
   again.
3. Optional: in the profile, tap **More Details** and compare the SHA-256 fingerprint with
   step 1's output. The CA is named `mkcert <user>@<mac>`.

## 4. Enable full trust

**Settings → General → About → Certificate Trust Settings** → turn on the switch for the
`mkcert …` root → **Continue**. Without this, Safari still shows "This connection is not
private". This switch is the "trusted" criterion.

## 5. Open in Safari, add to the Home Screen, open from there

1. In **Safari** (not Chrome or an in-app browser) open the URL from step 2. It must load with
   **no** certificate warning. The page shows *Secure context: yes* and the orange hint "only
   works in the home-screen app".
2. **Share → Add to Home Screen** → keep the name *HS Push* → **Add**. (iOS 17+ might show an
   **Open as Web App** switch: leave it on.)
3. Close the Safari tab. Open **HS Push from the Home Screen**. It must open full-screen without
   the Safari UI, and the status shows *Home-screen app: yes* and *Service worker: active*.

## 6. Enable notifications, close the app, send a test

1. In the home-screen app tap **Enable notifications** → **Allow**. Status: *Permission:
   granted*, *Subscription: yes (web.push.apple.com)*, *Server: 1 subscription(s), this device
   known*.
2. Optional sanity check with the app open: tap **Send test now**. A notification (or a
   receipt with "app open") should appear.
3. **Close the app:** swipe up to the app switcher and swipe *HS Push* away. Lock the phone if
   you like.
4. On the Mac:

   ```sh
   uv run send_push.py --wait-receipt 60
   ```

   Expected on the Mac: `web.push.apple.com status=201 ok=True`, then
   `receipt: delivered to 1 device(s)`. The server log shows `RECEIPT … open windows=0`.
   Expected on the iPhone: the notification *HeadlessSlicer test* appears on the lock screen or
   as a banner.
   Alternative without the Mac terminal: tap **Send test in 10 s (then close the app)** and close
   the app within 10 s.
5. **Tap the notification.** The home-screen app (not Safari) opens, and the receipts list shows
   the push with *(app closed)*.
6. Optional: delete the HS Push icon from the Home Screen, then run `uv run send_push.py` again.
   Expect `status=410` (or 404) and `REMOVED (gone)`. Apple may take a while to report it.

## If something fails

| Symptom | Likely cause / fix |
|---|---|
| "This connection is not private" | Step 4 not done, or you opened a name that isn't in the cert. Re-run `gen-certs.sh --host … --ip …`, restart the server, reload. |
| Page doesn't load at all | DNS (step 2) or the Mac isn't reachable: open `https://<LAN IP>:8443` instead; check that the server listens on `0.0.0.0` and the macOS firewall allows Python. |
| No "Enable notifications" prompt / "Push API: not available" | Not opened from the home screen, or iOS < 16.4. |
| Permission denied by mistake | iOS Settings → Notifications → HS Push → Allow Notifications. |
| `send_push.py` shows `403 BadJwtToken` | VAPID `sub` problem. Set `HS_VAPID_SUBJECT=mailto:you@your-real-domain` (not `.lan`/`localhost`) and send again. |
| 201 but no notification and no receipt | Phone offline/asleep in Low Power mode, or a Focus mode is on. Wait a minute; check Focus. Re-open the app once (it re-syncs the subscription) and retry. |
| Receipt arrives but no banner | Notification style for HS Push in iOS Settings (banners/lock screen) or a Focus mode. |

## Report back

Fill in the **iPhone results** table at the end of [FINDINGS.md](FINDINGS.md) (iPhone model, iOS
version, each row pass/fail, the 201 + receipt output, a screenshot of the lock-screen
notification). Then tick the PR checklist and mark the PR ready for review.
