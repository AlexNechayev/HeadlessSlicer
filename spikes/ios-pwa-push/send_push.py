"""Send a Web Push to every stored subscription (HS-05 spike CLI).

    uv run send_push.py                          # default test message
    uv run send_push.py --title "Print complete" --body "benchy.3mf, 42 min"
    uv run send_push.py --list                   # show stored subscriptions
    uv run send_push.py --wait-receipt 30        # also wait for the SW delivery receipt

Reads the same data/ directory as server.py (VAPID key + subscriptions.json),
so the server does not need to be running to send. Subscriptions for which the
push service answers 404/410 are deleted. Exit code 0 if every push was
accepted by its push service (HTTP 201), 1 otherwise.
"""

from __future__ import annotations

import argparse
import sys
import time
from datetime import datetime
from urllib.parse import urlparse

import pushcore


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--title", default="HeadlessSlicer test")
    p.add_argument("--body", default="If you can read this with the app closed, HS-05 works.")
    p.add_argument("--url", default="/")
    p.add_argument("--ttl", type=int, default=pushcore.DEFAULT_TTL)
    p.add_argument("--list", action="store_true", help="list subscriptions and exit")
    p.add_argument("--wait-receipt", type=float, default=0, metavar="SECONDS",
                   help="wait for the service worker to report the push (needs server.py running)")
    args = p.parse_args()

    store = pushcore.SubscriptionStore()
    subs = store.all()
    if args.list:
        for s in subs.values():
            created = datetime.fromtimestamp(s["created_at"]).isoformat(timespec="seconds")
            print(f"{urlparse(s['endpoint']).netloc:28} ...{s['endpoint'][-16:]}  "
                  f"created {created}  {s.get('user_agent', '')[:70]}")
        print(f"{len(subs)} subscription(s)")
        return 0
    if not subs:
        print("no subscriptions yet: open the PWA and tap 'Enable notifications'", file=sys.stderr)
        return 1

    payload = pushcore.Payload(title=args.title, body=args.body, url=args.url)
    print(f"sending push {payload.id} to {len(subs)} subscription(s)")
    results = pushcore.send_to_all(payload, store, ttl=args.ttl)
    for r in results:
        line = f"  {r.push_service:28} status={r.status} ok={r.ok}"
        if r.removed:
            line += " REMOVED (gone)"
        if r.error:
            line += f" error={r.error}"
        print(line)
    all_ok = bool(results) and all(r.ok for r in results)

    if args.wait_receipt > 0 and all_ok:
        log = pushcore.ReceiptLog()
        deadline = time.time() + args.wait_receipt
        print(f"waiting up to {args.wait_receipt:.0f}s for the service worker receipt ...")
        while time.time() < deadline:
            hits = [r for r in log.all() if r.get("id") == payload.id]
            if hits:
                lag = hits[0]["server_received_at"] - payload.sent_at
                print(f"  receipt: delivered to {len(hits)} device(s), first after {lag:.1f}s")
                return 0
            time.sleep(0.5)
        print("  no receipt (device offline/asleep, or server.py not running)")
        return 1
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main())
