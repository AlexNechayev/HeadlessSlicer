"""Header and URL rewrite rules for the Printables proxy.

PRD F2 asks for the rewrite rules to live in one module so breakage is fixed
in one place. Everything that knows about Printables hostnames is here.
"""

from __future__ import annotations

import re

PREFIX = "/browse/printables"

# Upstream hosts and the path prefix each one is mounted under in the proxy.
# www is mounted at the bare prefix, the others under PREFIX/__<key>.
UPSTREAMS: dict[str, str] = {
    "www": "https://www.printables.com",
    "api": "https://api.printables.com",
    "media": "https://media.printables.com",
    "files": "https://files.printables.com",
}


def mount_path(key: str) -> str:
    return PREFIX if key == "www" else f"{PREFIX}/__{key}"


# Honest, descriptive identification. No browser impersonation.
USER_AGENT = (
    "HeadlessSlicer-spike/0.1 (+https://github.com/AlexNechayev/HeadlessSlicer)"
)

# Response headers that stop the page from being framed or that no longer
# match the (decoded, rewritten) body.
DROP_RESPONSE_HEADERS = {
    "x-frame-options",
    "content-length",
    "content-encoding",
    "transfer-encoding",
    "connection",
    "keep-alive",
    "strict-transport-security",
    "alt-svc",
    # Anonymous only: never relay upstream cookies to the client (and we never
    # forward client cookies upstream either, see app.py).
    "set-cookie",
    # Cross-origin isolation headers only make sense for the real origin.
    "cross-origin-embedder-policy",
    "cross-origin-opener-policy",
}

TEXT_TYPES = ("text/html", "javascript", "text/css", "application/json")


def strip_frame_ancestors(csp: str) -> str:
    """Remove the frame-ancestors directive from a CSP header value."""
    directives = [d.strip() for d in csp.split(";")]
    kept = [d for d in directives if d and not d.lower().startswith("frame-ancestors")]
    return "; ".join(kept)


def filter_response_headers(headers: list[tuple[str, str]]) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for name, value in headers:
        lname = name.lower()
        if lname in DROP_RESPONSE_HEADERS:
            continue
        if lname in ("content-security-policy", "content-security-policy-report-only"):
            value = strip_frame_ancestors(value)
            if not value:
                continue
        if lname == "location":
            value = rewrite_urls(value)
        out.append((name, value))
    return out


def _host_pattern(host_url: str) -> re.Pattern[str]:
    host = host_url.removeprefix("https://")
    # Matches https://host, //host and JSON-escaped https:\/\/host
    return re.compile(r"(?:https?:)?(?:\\/\\/|//)" + re.escape(host))


_PATTERNS = [(_host_pattern(url), mount_path(key)) for key, url in UPSTREAMS.items()]


def rewrite_urls(text: str) -> str:
    """Point absolute Printables URLs at the proxy mount paths."""
    for pattern, mount in _PATTERNS:
        text = pattern.sub(mount, text)
    return text


INJECT_TAG = f'<script src="{PREFIX}/__hs/inject.js"></script>'


def inject_script(html: str) -> str:
    """Insert the interception script as early as possible in <head>."""
    match = re.search(r"<head[^>]*>", html, flags=re.IGNORECASE)
    if match:
        return html[: match.end()] + INJECT_TAG + html[match.end() :]
    return INJECT_TAG + html


def is_text(content_type: str) -> bool:
    return any(t in content_type for t in TEXT_TYPES)


def is_challenge(status: int, headers: dict[str, str]) -> bool:
    """Cloudflare marks managed/JS challenges with cf-mitigated: challenge."""
    return headers.get("cf-mitigated", "").lower() == "challenge"


MODEL_URL_RE = re.compile(r"printables\.com/(?:[a-z]{2}/)?model/(\d+)")


def model_id_from_url(url: str) -> str | None:
    match = MODEL_URL_RE.search(url)
    return match.group(1) if match else None
