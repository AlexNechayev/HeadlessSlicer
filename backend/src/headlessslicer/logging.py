"""Structured JSON logging to stdout, plus the request-id context.

Each log line is one JSON object with ``ts``, ``level``, ``logger`` and ``msg``, the
current ``request_id`` when there is one, and any ``extra={...}`` fields passed to the
logging call::

    log.info("slice finished", extra={"job_id": job.id, "duration_ms": 41_200})
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)
"""The id of the HTTP request or WebSocket connection being handled, if any."""

# Attributes every LogRecord has; anything else on a record came from ``extra=``.
# uvicorn adds an ANSI-coloured duplicate of the message as ``color_message``.
_RESERVED = frozenset(vars(logging.makeLogRecord({}))) | {
    "message",
    "asctime",
    "taskName",
    "color_message",
}


class JsonFormatter(logging.Formatter):
    """Format a record as a single-line JSON object."""

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        request_id = request_id_var.get()
        if request_id is not None:
            entry["request_id"] = request_id
        for key, value in vars(record).items():
            if key not in _RESERVED and not key.startswith("_"):
                entry[key] = value
        if record.exc_info:
            entry["exc"] = self.formatException(record.exc_info)
        if record.stack_info:
            entry["stack"] = self.formatStack(record.stack_info)
        return json.dumps(entry, default=str)


class _StdoutHandler(logging.StreamHandler):
    """Writes to whatever ``sys.stdout`` is at emit time (survives stdout being swapped)."""

    def __init__(self) -> None:
        super().__init__(sys.stdout)

    @property  # type: ignore[override]
    def stream(self) -> Any:
        return sys.stdout

    @stream.setter
    def stream(self, value: Any) -> None:
        pass


def configure_logging(level: str = "INFO") -> None:
    """Route all logging (ours and uvicorn's) to stdout as JSON. Safe to call repeatedly."""
    root = logging.getLogger()
    for handler in list(root.handlers):
        if isinstance(handler, _StdoutHandler):
            root.removeHandler(handler)
    handler = _StdoutHandler()
    handler.setFormatter(JsonFormatter())
    root.addHandler(handler)
    root.setLevel(level)

    # Let uvicorn's loggers propagate to the root handler instead of printing plain text.
    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    # The access log middleware replaces uvicorn's access log (it adds request ids).
    logging.getLogger("uvicorn.access").disabled = True
    # aiosqlite logs every statement at DEBUG; keep HS_LOG_LEVEL=DEBUG readable.
    logging.getLogger("aiosqlite").setLevel(logging.INFO)
