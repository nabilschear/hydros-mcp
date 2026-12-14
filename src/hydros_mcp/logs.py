"""Logging, set up so Google Cloud can tell an error from a routine line.

On Cloud Run every line is one JSON object with a `severity`, which Cloud
Logging reads. That is what lets an alert fire on errors, and lets a count of
`tool_error` lines be charted. Anywhere else the logs stay plain text.

What may go in a log line: that something happened, which tool, how long it
took, HYDROS's status code. Never an email address, a key, or anything from a
tank (readings, output names, sensor names). The libraries are kept to that
too: the HTTP client would otherwise log every address it calls, and the
addresses of history requests carry sensor names.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import traceback
from datetime import datetime, timezone
from typing import Any

# Loggers that write a line for every outbound request, address included.
_CHATTY = ("httpx2", "httpx", "httpcore2", "httpcore")
# Loggers that set up their own handlers; on Cloud Run they use ours instead.
_OWN_HANDLERS = ("fastmcp", "uvicorn", "uvicorn.error", "uvicorn.access")

# Between INFO and WARNING, as in Cloud Logging: used for the record of each
# change sent to a controller, so those lines can be found with one filter.
NOTICE = 25
logging.addLevelName(NOTICE, "NOTICE")

_SEVERITY = {
    logging.DEBUG: "DEBUG",
    logging.INFO: "INFO",
    NOTICE: "NOTICE",
    logging.WARNING: "WARNING",
    logging.ERROR: "ERROR",
    logging.CRITICAL: "CRITICAL",
}


def _fields(record: logging.LogRecord) -> dict[str, Any]:
    fields = getattr(record, "fields", None)
    return fields if isinstance(fields, dict) else {}


class JsonFormatter(logging.Formatter):
    """One JSON object per line, in the shape Cloud Logging understands."""

    def format(self, record: logging.LogRecord) -> str:
        message = record.getMessage()
        if record.exc_info:
            # Error Reporting groups errors by a stack trace in the message.
            message += "\n" + "".join(traceback.format_exception(*record.exc_info)).rstrip()
        entry: dict[str, Any] = {
            "severity": _SEVERITY.get(record.levelno, "DEFAULT"),
            "message": message,
            "logger": record.name,
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
        }
        for key, value in _fields(record).items():
            if key not in entry and value is not None:
                entry[key] = value
        return json.dumps(entry, default=str, separators=(",", ":"))


class PlainFormatter(logging.Formatter):
    """Readable lines for a terminal: the message, then any fields as key=value."""

    def __init__(self) -> None:
        super().__init__("%(levelname)s %(name)s: %(message)s")

    def format(self, record: logging.LogRecord) -> str:
        line = super().format(record)
        extra = " ".join(f"{k}={v}" for k, v in _fields(record).items() if v is not None)
        return f"{line} {extra}" if extra else line


def on_cloud_run() -> bool:
    """Cloud Run sets K_SERVICE in every container it starts."""
    return bool(os.environ.get("K_SERVICE"))


def wants_json() -> bool:
    """JSON lines on Cloud Run, or anywhere with LOG_FORMAT=json; LOG_FORMAT=text turns them off."""
    choice = (os.environ.get("LOG_FORMAT") or "").strip().lower()
    if choice in ("json", "text"):
        return choice == "json"
    return on_cloud_run()


def setup(json_lines: bool | None = None) -> bool:
    """Configure logging for the whole process. Returns True when lines are JSON."""
    json_lines = wants_json() if json_lines is None else json_lines
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter() if json_lines else PlainFormatter())
    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(logging.INFO)
    quiet_libraries()
    if json_lines:
        adopt_library_loggers()
    return json_lines


def quiet_libraries() -> None:
    """Stop the HTTP client logging each address it calls (see the note at the top)."""
    for name in _CHATTY:
        logging.getLogger(name).setLevel(logging.WARNING)


def adopt_library_loggers() -> None:
    """Send the libraries' own log lines through the root handler, so they are JSON too."""
    for name in _OWN_HANDLERS:
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True


def event(logger: logging.Logger, level: int, name: str, **fields: Any) -> None:
    """Log that something happened, with a few plain fields (never keys, emails or tank data)."""
    logger.log(level, name, extra={"fields": fields})


def problem(logger: logging.Logger, name: str, **fields: Any) -> None:
    """Log an unexpected error with its stack trace. Call from inside an `except` block."""
    logger.error(name, exc_info=True, extra={"fields": fields})
