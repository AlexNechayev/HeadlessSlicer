"""The one exception type the Printables lookup raises."""

from typing import Literal

ErrorCode = Literal["invalid_url", "not_found", "blocked", "upstream_error"]
"""Machine-readable reason a lookup failed.

- ``invalid_url``: the input is not a Printables model link or id.
- ``not_found``: Printables has no public model with that id.
- ``blocked``: Printables refused us (Cloudflare challenge, 403 or rate limit). We do not
  try to get around it; the app should offer "Open in Safari" instead.
- ``upstream_error``: anything else (timeout, network error, 5xx, an answer we do not
  understand, e.g. because the undocumented API changed).
"""


class PrintablesError(Exception):
    """A lookup failed for the reason in :attr:`code`."""

    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message
