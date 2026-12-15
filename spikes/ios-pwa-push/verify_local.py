"""End-to-end check of the spike on this Mac, without any certificate trust.

    uv run verify_local.py                 # headless Google Chrome (Playwright, channel=chrome)
    uv run verify_local.py --headed        # visible browser window
    uv run verify_local.py --probe-apple   # also POST a signed push to web.push.apple.com
    uv run verify_local.py --https         # same, but over HTTPS at https://print.lan:<port>
                                           # with the gen-certs.sh certificate

Runs server.py on http://localhost (a secure context, so no cert is needed) with
a throw-away data dir and a throw-away browser profile, then drives the real
PWA page:

  1. manifest + icons + iOS meta tags are served and valid
  2. the service worker registers and activates with scope "/"
  3. "Enable notifications" subscribes through the browser's real push service (FCM)
  4. send_push.py sends a VAPID-signed, encrypted push; the push service answers 201;
     the service worker wakes, shows a notification and posts a delivery receipt
  5. same with no window of the app open (the desktop analogue of "app closed")
  6. after the browser unsubscribes behind the server's back, the push service
     answers 404/410 and the server deletes the subscription

--https maps print.lan to 127.0.0.1 inside the test browser only
(--host-resolver-rules) and makes that browser accept exactly this server
certificate (--ignore-certificate-errors-spki-list). urllib checks the chain
against pki/rootCA.pem. Nothing here touches the keychain, the system trust
store, /etc/hosts or the user's browser profile.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
WORK = HERE / ".verify"
results: list[tuple[str, bool, str]] = []
SSL_CTX: ssl.SSLContext | None = None  # set in --https mode: trusts only pki/rootCA.pem


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((name, ok, detail))
    print(f"[{'PASS' if ok else 'FAIL'}] {name}{f'  ({detail})' if detail else ''}", flush=True)
    return ok


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def get(url: str) -> tuple[int, dict, bytes]:
    with urllib.request.urlopen(url, timeout=10, context=SSL_CTX) as r:
        return r.status, dict(r.headers), r.read()


def png_size(data: bytes) -> tuple[int, int] | None:
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", data[16:24])


def wait_for(fn, timeout: float, interval: float = 0.5):
    deadline = time.time() + timeout
    while time.time() < deadline:
        val = fn()
        if val:
            return val
        time.sleep(interval)
    return None


def receipts(base: str) -> list[dict]:
    return json.loads(get(f"{base}/api/receipts")[2])


def run_cli(env: dict, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(HERE / "send_push.py"), *args], env=env,
                          capture_output=True, text=True, timeout=90)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--headed", action="store_true")
    ap.add_argument("--probe-apple", action="store_true")
    ap.add_argument("--channel", default="chrome", help="Playwright browser channel (default: installed Google Chrome)")
    ap.add_argument("--https", action="store_true", help="serve with certs/server.crt and test https://HOSTNAME")
    ap.add_argument("--hostname", default="print.lan", help="hostname for --https (must be a SAN of the cert)")
    args = ap.parse_args()

    data_dir = WORK / "data-e2e"
    profile = WORK / "chrome-profile"
    for d in (data_dir, profile):
        shutil.rmtree(d, ignore_errors=True)
    WORK.mkdir(exist_ok=True)

    port = free_port()
    env = {**os.environ, "HS_PUSH_DATA_DIR": str(data_dir)}
    cmd = [sys.executable, str(HERE / "server.py"), "--host", "127.0.0.1", "--port", str(port)]
    if args.https:
        global SSL_CTX
        if not (HERE / "certs" / "server.crt").exists():
            print("certs/server.crt missing: run ./gen-certs.sh first", file=sys.stderr)
            return 1
        SSL_CTX = ssl.create_default_context(cafile=str(HERE / "pki" / "rootCA.pem"))
        api_base = f"https://localhost:{port}"          # urllib: chain checked against our CA only
        page_base = f"https://{args.hostname}:{port}"  # browser: the real LAN hostname origin
    else:
        cmd.append("--http")
        api_base = page_base = f"http://localhost:{port}"
    server_log = open(WORK / "e2e-server.log", "w")
    server = subprocess.Popen(cmd, env=env, stdout=server_log, stderr=subprocess.STDOUT)
    try:
        if not wait_for(lambda: _up(api_base), 20):
            check("server starts", False, f"see {WORK / 'e2e-server.log'}")
            return 1
        check(f"server starts; TLS chain verifies against pki/rootCA.pem" if args.https
              else "server starts on http://localhost", True, api_base)
        return drive(api_base, page_base, env, profile, args)
    finally:
        server.terminate()
        server.wait(timeout=10)
        server_log.close()
        _summary()


def _up(base: str) -> bool:
    try:
        return get(f"{base}/api/status")[0] == 200
    except OSError:
        return False


def _summary() -> None:
    failed = [r for r in results if not r[1]]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")


def spki_hash(cert_path: Path) -> str:
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    der = cert.public_key().public_bytes(serialization.Encoding.DER,
                                         serialization.PublicFormat.SubjectPublicKeyInfo)
    return base64.b64encode(hashlib.sha256(der).digest()).decode()


def drive(base: str, page_base: str, env: dict, profile: Path, args) -> int:
    from playwright.sync_api import sync_playwright

    # --- 1. manifest, icons, meta (static checks, no browser needed)
    status, headers, body = get(f"{base}/manifest.webmanifest")
    m = json.loads(body)
    check("manifest served as application/manifest+json",
          status == 200 and headers.get("content-type", "").startswith("application/manifest+json"))
    check("manifest: display standalone, start_url/scope in origin",
          m.get("display") == "standalone" and m.get("start_url", "").startswith("/") and m.get("scope") == "/",
          f"display={m.get('display')} start_url={m.get('start_url')} scope={m.get('scope')}")
    sizes_ok = []
    for icon in m.get("icons", []):
        st, h, data = get(base + icon["src"])
        w, hgt = png_size(data) or (0, 0)
        sizes_ok.append(st == 200 and f"{w}x{hgt}" == icon["sizes"] and h.get("content-type") == "image/png")
    have = {i["sizes"] for i in m.get("icons", [])}
    check("manifest icons 192 + 512 (+ maskable) are real PNGs of the declared size",
          all(sizes_ok) and {"192x192", "512x512"} <= have
          and any(i.get("purpose") == "maskable" for i in m["icons"]), f"{len(sizes_ok)} icons")
    st, h, data = get(f"{base}/icons/apple-touch-icon.png")
    check("apple-touch-icon 180x180", png_size(data) == (180, 180))
    st, h, _ = get(f"{base}/sw.js")
    check("sw.js served as JavaScript from / (scope /)", "javascript" in h.get("content-type", ""))

    chrome_args = []
    if args.https:
        chrome_args = [f"--host-resolver-rules=MAP {args.hostname} 127.0.0.1",
                       f"--ignore-certificate-errors-spki-list={spki_hash(HERE / 'certs' / 'server.crt')}"]
    with sync_playwright() as pw:
        ctx = pw.chromium.launch_persistent_context(
            str(profile), channel=args.channel, headless=not args.headed,
            viewport={"width": 430, "height": 900}, args=chrome_args,
        )
        ctx.grant_permissions(["notifications"], origin=page_base)
        page = ctx.new_page()
        console: list[str] = []
        page.on("console", lambda msg: console.append(msg.text))
        page.goto(page_base + "/")

        html = page.content()
        check("page links manifest + apple-touch-icon + apple-mobile-web-app-capable",
              'rel="manifest"' in html and 'rel="apple-touch-icon"' in html
              and 'name="apple-mobile-web-app-capable"' in html)

        # --- 2. service worker
        sw = page.evaluate("""async () => {
            const r = await navigator.serviceWorker.ready;
            for (let i = 0; i < 100 && r.active.state !== 'activated'; i++)
                await new Promise((ok) => setTimeout(ok, 100));
            return {scope: r.scope, state: r.active && r.active.state, secure: isSecureContext,
                    push: 'PushManager' in window};
        }""")
        check("service worker active with scope /",
              sw["state"] == "activated" and sw["scope"] == page_base + "/", json.dumps(sw))
        check(f"secure context on {page_base}", sw["secure"] is True)

        # --- 3. subscribe through the UI button
        page.click("#btn-enable")
        sub_ok = wait_for(lambda: "yes" in page.inner_text("#s-sub"), 30)
        sub = page.evaluate("""async () => {
            const r = await navigator.serviceWorker.ready;
            const s = await r.pushManager.getSubscription();
            return s && s.toJSON();
        }""")
        endpoint_host = sub["endpoint"].split("/")[2] if sub else None
        if not check("Enable notifications -> real push subscription", bool(sub_ok and sub),
                     endpoint_host or "; ".join(console[-5:])):
            ctx.close()
            return 1
        stored = json.loads((Path(env["HS_PUSH_DATA_DIR"]) / "subscriptions.json").read_text())
        check("server persisted exactly this one subscription in subscriptions.json",
              list(stored) == [sub["endpoint"]], f"{len(stored)} stored")
        server_known = wait_for(lambda: "this device known" in page.inner_text("#s-server"), 10)
        check("page shows subscription status from server", bool(server_known), page.inner_text("#s-server"))

        # --- 4. push with the app open
        out = run_cli(env, "--title", "HS-05 e2e (open)", "--wait-receipt", "45")
        print(out.stdout.strip())
        check("send_push.py: push service accepted the push (201)", "status=201" in out.stdout,
              endpoint_host)
        check("service worker received the push and reported a receipt", out.returncode == 0
              and "receipt: delivered" in out.stdout)
        notes = page.evaluate("""async () => (await (await navigator.serviceWorker.ready)
                                  .getNotifications()).map(n => n.title)""")
        check("service worker displayed the notification", "HS-05 e2e (open)" in notes, json.dumps(notes))

        # the page's own "Send test now" button goes through POST /api/send-test
        n_before = len(receipts(base))
        page.click("#btn-send")
        got = wait_for(lambda: len(receipts(base)) > n_before, 45)
        check("page 'Send test now' button -> push delivered", bool(got))

        # --- 5. push with no window of the app open
        page.goto("about:blank")
        time.sleep(1)
        out = run_cli(env, "--title", "HS-05 e2e (closed)", "--wait-receipt", "45")
        print(out.stdout.strip())
        last = receipts(base)[-1] if receipts(base) else {}
        check("push delivered with no app window open (SW woken by push)",
              out.returncode == 0 and last.get("visible_clients") == 0 and last.get("shown") is True,
              f"receipt={json.dumps({k: last.get(k) for k in ('id', 'visible_clients', 'shown')})}")
        page.screenshot(path=str(WORK / "after-push.png"))

        # --- 6. subscription revoked on the browser side -> 404/410 -> deleted on the server
        page.goto(page_base + "/")
        page.evaluate("""async () => (await (await navigator.serviceWorker.ready)
                          .pushManager.getSubscription()).unsubscribe()""")

        def gone():
            o = run_cli(env, "--title", "HS-05 e2e (gone)")
            print(o.stdout.strip())
            return o if "REMOVED" in o.stdout else None

        o = wait_for(gone, 60, interval=5)
        left = json.loads((Path(env["HS_PUSH_DATA_DIR"]) / "subscriptions.json").read_text())
        check("unsubscribed endpoint -> push service 404/410 -> subscription deleted",
              bool(o) and sub["endpoint"] not in left,
              (o.stdout.strip().splitlines()[-1] if o else "push service never said gone"))
        ctx.close()

    if args.probe_apple:
        probe_apple(env)
    return 0 if all(r[1] for r in results) else 1


def probe_apple(env: dict) -> None:
    """Sign pushes for Apple's push service (web.push.apple.com) with a made-up
    device token. Apple cannot deliver them, but it validates the VAPID JWT
    BEFORE the token: a bad JWT gives 403 BadJwtToken, a good JWT gets as far as
    400 BadDeviceToken. A tampered signature is sent as the control."""
    import requests

    sys.path.insert(0, str(HERE))
    import pushcore
    from py_vapid import Vapid

    keys = pushcore.VapidKeys(Path(env["HS_PUSH_DATA_DIR"]))
    endpoint = "https://web.push.apple.com/QHS05ProbeNotARealDeviceToken"
    claims = {"sub": pushcore.VAPID_SUBJECT, "aud": "https://web.push.apple.com",
              "exp": int(time.time()) + 3600}

    def post(auth: dict) -> tuple[int, str]:
        r = requests.post(endpoint, headers={**auth, "TTL": "60"}, data=b"", timeout=15)
        return r.status_code, r.text.strip()

    # full pushcore path (encrypted body, our real headers)
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    fake_pub = ec.generate_private_key(ec.SECP256R1()).public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    sub = {"endpoint": endpoint,
           "keys": {"p256dh": pushcore.b64url(fake_pub), "auth": pushcore.b64url(os.urandom(16))}}
    r = pushcore.send_one(sub, pushcore.Payload(title="probe"), keys)
    detail = f"status={r.status} {r.error}"
    print(f"Apple probe, pushcore.send_one: {detail}")
    check("Apple accepts our VAPID JWT (400 BadDeviceToken, not 403 BadJwtToken)",
          r.status == 400 and "BadDeviceToken" in (r.error or ""), detail)

    other = Vapid()
    other.generate_keys()
    forged = other.sign(dict(claims))["Authorization"].split(",k=")[0] + ",k=" + keys.public_key_b64url
    st, body = post({"Authorization": forged})
    check("control: Apple rejects a forged signature with 403 BadJwtToken",
          st == 403 and "BadJwtToken" in body, f"status={st} {body}")

    # informational: Apple rejects a "sub" on a non-public domain
    for subj in ("mailto:admin@localhost", "https://print.lan"):
        st, body = post(keys.vapid.sign({**claims, "sub": subj}))
        print(f"  info: sub={subj!r:28} -> {st} {body}")


if __name__ == "__main__":
    sys.exit(main())
