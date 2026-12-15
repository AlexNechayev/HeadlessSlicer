"""HS-05 spike server: serves the minimal PWA and a tiny Web Push API.

    uv run server.py                       # HTTPS on 0.0.0.0:8443 with certs/server.{crt,key}
    uv run server.py --port 443            # nicer URL (macOS allows :443 without sudo)
    uv run server.py --http --host 127.0.0.1 --port 8000   # localhost dev (secure context, no cert)

API
    GET  /api/vapid-public-key   -> {"publicKey": "<base64url P-256 point>"}
    POST /api/subscribe          <- PushSubscription.toJSON()
    POST /api/unsubscribe        <- {"endpoint": ...}
    GET  /api/status?endpoint=   -> {"known": bool, "count": int}
    POST /api/send-test          <- {"title","body","delay": seconds}  (delay > 0: sent in background)
    POST /api/receipt            <- {"id", ...} reported by the service worker on push
    GET  /api/receipts           -> last receipts
"""

from __future__ import annotations

import argparse
import logging
import threading
import time
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

import pushcore

HERE = Path(__file__).resolve().parent
STATIC = HERE / "static"
log = logging.getLogger("hs05")

app = FastAPI(title="HS-05 iOS PWA push spike", docs_url=None, redoc_url=None)
keys = pushcore.VapidKeys()
store = pushcore.SubscriptionStore()
receipts = pushcore.ReceiptLog()


class SubscriptionIn(BaseModel):
    endpoint: str
    expirationTime: float | None = None
    keys: dict[str, str]


class EndpointIn(BaseModel):
    endpoint: str


class SendIn(BaseModel):
    title: str = "HeadlessSlicer test"
    body: str = "If you can read this with the app closed, HS-05 works."
    url: str = "/"
    delay: float = Field(0, ge=0, le=300)


# ------------------------------------------------------------------------- PWA


@app.middleware("http")
async def no_store_for_shell(request: Request, call_next):
    resp = await call_next(request)
    # Keep the spike easy to iterate on: always revalidate the SW and the shell.
    if request.url.path in ("/", "/index.html", "/sw.js", "/app.js", "/manifest.webmanifest"):
        resp.headers["Cache-Control"] = "no-cache"
    return resp


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(STATIC / "index.html", media_type="text/html")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    # Served from the root so its scope is "/".
    return FileResponse(STATIC / "sw.js", media_type="text/javascript")


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


# ------------------------------------------------------------------------- API


@app.get("/api/vapid-public-key")
def vapid_public_key():
    return {"publicKey": keys.public_key_b64url}


@app.post("/api/subscribe")
def subscribe(sub: SubscriptionIn, request: Request):
    try:
        is_new = store.add(sub.model_dump(), request.headers.get("user-agent", ""))
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    log.info("subscription %s: %s", "added" if is_new else "refreshed", sub.endpoint[:60])
    return {"ok": True, "new": is_new, "count": len(store.all())}


@app.post("/api/unsubscribe")
def unsubscribe(body: EndpointIn):
    removed = store.remove(body.endpoint)
    log.info("unsubscribe %s: removed=%s", body.endpoint[:60], removed)
    return {"ok": True, "removed": removed, "count": len(store.all())}


@app.get("/api/status")
def status(endpoint: str | None = None):
    subs = store.all()
    return {"known": bool(endpoint and endpoint in subs), "count": len(subs)}


def _send(payload: pushcore.Payload) -> list[dict]:
    results = pushcore.send_to_all(payload, store, keys)
    for r in results:
        log.info("push %s -> %s status=%s ok=%s removed=%s %s", payload.id, r.push_service,
                 r.status, r.ok, r.removed, r.error or "")
    return [r.as_dict() for r in results]


@app.post("/api/send-test")
def send_test(body: SendIn):
    payload = pushcore.Payload(title=body.title, body=body.body, url=body.url)
    if body.delay > 0:
        # Lets the tester tap "send in 10 s" and then close the app.
        def later():
            time.sleep(body.delay)
            _send(payload)

        threading.Thread(target=later, daemon=True).start()
        return {"scheduled": True, "id": payload.id, "delay": body.delay,
                "count": len(store.all())}
    return {"scheduled": False, "id": payload.id, "results": _send(payload)}


@app.post("/api/receipt")
async def receipt(request: Request):
    data = await request.json()
    entry = receipts.add({k: data.get(k) for k in ("id", "title", "sent_at", "received_at",
                                                    "visible_clients", "shown")})
    lag = None
    if entry.get("sent_at"):
        lag = round(entry["server_received_at"] - entry["sent_at"], 2)
    log.info("RECEIPT push %s delivered (sent->receipt %ss, open windows=%s)",
             entry.get("id"), lag, entry.get("visible_clients"))
    return {"ok": True}


@app.get("/api/receipts")
def list_receipts():
    return JSONResponse(receipts.all())


# Remaining static assets (icons, app.js, ...). Mounted last so the API wins.
app.mount("/", StaticFiles(directory=STATIC), name="static")


def main() -> None:
    import uvicorn

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8443)
    p.add_argument("--cert", default=str(HERE / "certs" / "server.crt"))
    p.add_argument("--key", default=str(HERE / "certs" / "server.key"))
    p.add_argument("--http", action="store_true", help="plain HTTP (only for http://localhost testing)")
    args = p.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    ssl = {}
    if not args.http:
        if not (Path(args.cert).exists() and Path(args.key).exists()):
            raise SystemExit(f"missing {args.cert} / {args.key}: run ./gen-certs.sh first (or use --http)")
        ssl = {"ssl_certfile": args.cert, "ssl_keyfile": args.key}
    scheme = "http" if args.http else "https"
    log.info("serving %s://%s:%s  (data dir: %s)", scheme, args.host, args.port, pushcore.DATA_DIR)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info", **ssl)


if __name__ == "__main__":
    main()
