"""HS-04 spike: minimal Printables reverse proxy with download interception.

Run:  uv run uvicorn app:app --port 8404
Open: http://localhost:8404/

Design limits (deliberate, see FINDINGS.md):
- Anonymous only. Client cookies are never forwarded upstream and upstream
  Set-Cookie is never relayed, so no session is created or reused.
- Honest identification (descriptive User-Agent). No browser impersonation.
- If Cloudflare answers with a challenge, the proxy does NOT relay or try to
  solve it. It returns a "blocked" page that tells the host app to fall back.
"""

from __future__ import annotations

import contextlib
from pathlib import Path

import httpx
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, HTMLResponse, JSONResponse, Response
from starlette.routing import Route

import rewrite

STATIC = Path(__file__).parent / "static"
FORWARD_REQUEST_HEADERS = ("accept", "accept-language", "content-type")

GRAPHQL_URL = rewrite.UPSTREAMS["api"] + "/graphql/"
# Fields verified to exist on 2026-12-14 (introspection is disabled upstream).
MODEL_QUERY = """
query HsModel($id: ID!) {
  print(id: $id) {
    id name slug
    license { name }
    user { publicUsername }
    stls { id name fileSize filePreviewPath }
    gcodes { id name fileSize }
  }
}
"""

BLOCKED_PAGE = """<!doctype html><meta charset="utf-8">
<title>Printables unavailable</title>
<body style="font-family:system-ui;padding:2rem;color-scheme:light;background:#fff;color:#111">
<h1>Printables can't be shown here</h1>
<p>Printables answered our server with a Cloudflare challenge
(<code>cf-mitigated: challenge</code>, HTTP {status}).
The proxy does not try to get around it.</p>
<p>Use <b>Paste link</b> or upload the file instead.</p>
<script>
  if (window.parent !== window) {{
    window.parent.postMessage(
      {{type: "hs:blocked", reason: "cloudflare_challenge", status: {status}, path: {path!r}}},
      "*");
  }}
</script>
"""


def create_app(transport: httpx.AsyncBaseTransport | None = None) -> Starlette:
    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        async with httpx.AsyncClient(
            transport=transport,
            headers={"user-agent": rewrite.USER_AGENT},
            timeout=20.0,
            follow_redirects=False,
        ) as client:
            app.state.client = client
            yield

    async def host_page(request: Request) -> Response:
        return FileResponse(STATIC / "host.html")

    async def inject_js(request: Request) -> Response:
        return FileResponse(STATIC / "inject.js", media_type="text/javascript")

    async def fixture(request: Request) -> Response:
        # Offline stand-in for a Printables model page, used to exercise the
        # interception plumbing because the real page is challenged.
        html = (STATIC / "fixture.html").read_text()
        return HTMLResponse(rewrite.inject_script(html))

    async def resolve(request: Request) -> Response:
        """Paste-link prototype: model URL -> model metadata and file IDs."""
        url = request.query_params.get("url", "")
        model_id = rewrite.model_id_from_url(url) or (url if url.isdigit() else None)
        if not model_id:
            return JSONResponse({"error": "not_a_printables_model_url"}, status_code=400)
        upstream = await request.app.state.client.post(
            GRAPHQL_URL,
            json={"query": MODEL_QUERY, "variables": {"id": model_id}},
            headers={"accept": "application/json"},
        )
        if rewrite.is_challenge(upstream.status_code, dict(upstream.headers)):
            return JSONResponse({"error": "cloudflare_challenge"}, status_code=502)
        return JSONResponse(upstream.json(), status_code=upstream.status_code)

    async def proxy(request: Request) -> Response:
        key = request.path_params.get("key", "www")
        if key not in rewrite.UPSTREAMS:
            return Response("unknown upstream", status_code=404)
        path = request.path_params.get("path", "")
        url = f"{rewrite.UPSTREAMS[key]}/{path}"
        if request.url.query:
            url += "?" + request.url.query

        headers = {
            h: request.headers[h] for h in FORWARD_REQUEST_HEADERS if h in request.headers
        }
        body = await request.body() if request.method in ("POST", "PUT", "PATCH") else None
        upstream = await request.app.state.client.request(
            request.method, url, headers=headers, content=body
        )

        if rewrite.is_challenge(upstream.status_code, dict(upstream.headers)):
            return HTMLResponse(
                BLOCKED_PAGE.format(status=upstream.status_code, path="/" + path),
                status_code=502,
                headers={"x-hs-upstream": "cloudflare-challenge"},
            )

        out_headers = rewrite.filter_response_headers(upstream.headers.multi_items())
        content_type = upstream.headers.get("content-type", "")
        content = upstream.content
        if rewrite.is_text(content_type):
            text = rewrite.rewrite_urls(upstream.text)
            if "text/html" in content_type:
                text = rewrite.inject_script(text)
            content = text.encode()

        response = Response(content, status_code=upstream.status_code)
        for name, value in out_headers:
            response.headers.append(name, value)
        return response

    p = rewrite.PREFIX
    methods = ["GET", "HEAD", "POST", "OPTIONS"]
    routes = [
        Route("/", host_page),
        Route("/resolve", resolve),
        Route(f"{p}/__hs/inject.js", inject_js),
        Route(p + "/__hs/fixture/model/{slug}", fixture),
        Route(p + "/__{key}/{path:path}", proxy, methods=methods),
        Route(p + "/{path:path}", proxy, methods=methods),
        Route(p, proxy, methods=methods),
    ]
    return Starlette(routes=routes, lifespan=lifespan)


app = create_app()
