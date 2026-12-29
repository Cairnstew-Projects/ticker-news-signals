"""Logging infrastructure for the ticker-news-signals package.

This module provides structured logging that can be consumed by the CLI
or by any embedding application.  It follows the Python library convention:
the ``ticker_news_signals`` package logger has a ``NullHandler`` by default
(safe when no logging is configured).  Call :func:`setup_logging` to attach
real handlers — typically done once from the CLI entry-point.

Loggers
-------
``ticker_news_signals``          root package logger
``ticker_news_signals.client``   GNews backend fetches (retries, result counts)
``ticker_news_signals.sentiment`` sentiment scoring batches
``ticker_news_signals.pipeline`` aggregation steps (bucketing, signal output)
"""

from __future__ import annotations

import contextlib
import json
import logging
import logging.handlers
import os
import stat
import sys
import traceback
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, ClassVar

from .redaction import (
    _LOG_RECORD_BUILTINS,
    RedactionFilter,
    redact_sensitive,
    redact_value,
)

# ---------------------------------------------------------------------------
# Structured JSON formatter
# ---------------------------------------------------------------------------


class StructuredJsonFormatter(logging.Formatter):
    """Emit each log record as a single JSON line with UTC timestamps.

    Custom fields passed via ``extra=`` are serialised alongside the
    standard record attributes.  Non-serialisable values are coerced to
    strings.
    """

    _RESERVED: ClassVar[set[str]] = {
        "name",
        "msg",
        "args",
        "created",
        "relativeCreated",
        "exc_info",
        "exc_text",
        "stack_info",
        "levelname",
        "levelno",
        "pathname",
        "filename",
        "module",
        "funcName",
        "lineno",
        "msecs",
        "message",
        "thread",
        "threadName",
        "process",
        "processName",
        "asctime",
    }

    def format(self, record: logging.LogRecord) -> str:
        doc: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).strftime(
                "%Y-%m-%dT%H:%M:%S."
            )
            + f"{record.msecs:03.0f}Z",
            "level": record.levelname,
            "logger": record.name,
            "event": record.getMessage(),
        }

        # Attach any extra fields the caller passed via log_event(..., extra=...).
        for key, val in record.__dict__.items():
            if key.startswith("_") or key in self._RESERVED or key in _LOG_RECORD_BUILTINS:
                continue
            doc[key] = _json_safe(val)

        # Append exception info if present.
        if record.exc_info and record.exc_info[0] is not None:
            exc_doc: dict[str, Any] = {
                "type": record.exc_info[0].__name__,
                "message": str(record.exc_info[1]) if record.exc_info[1] else None,
            }
            tb_text = record.exc_text
            if tb_text is None:
                tb_text = "".join(traceback.format_exception(*record.exc_info))
            if tb_text:
                exc_doc["traceback"] = tb_text
            doc["exception"] = exc_doc

        return json.dumps(redact_value(doc), ensure_ascii=False, default=str)


def _json_safe(val: Any) -> Any:
    """Coerce *val* to something json.dumps can serialise."""
    if isinstance(val, (str, int, float, bool, type(None))):
        return val
    if isinstance(val, (list, tuple)):
        return [_json_safe(v) for v in val]
    if isinstance(val, dict):
        return {k: _json_safe(v) for k, v in val.items()}
    if hasattr(val, "to_dict"):
        return _json_safe(val.to_dict())
    if hasattr(val, "__str__") and not isinstance(val, type):
        s = str(val)
        if s and not s.startswith("<"):
            return s
    if hasattr(val, "__dict__"):
        return {k: _json_safe(v) for k, v in val.__dict__.items() if not k.startswith("_")}
    return str(val)


# ---------------------------------------------------------------------------
# Human-readable console formatter
# ---------------------------------------------------------------------------


class HumanReadableFormatter(logging.Formatter):
    """Short, colourless, one-line format for stderr console output."""

    _LEVEL_WIDTH = 8

    def format(self, record: logging.LogRecord) -> str:
        ts = datetime.fromtimestamp(record.created, tz=UTC).strftime("%H:%M:%S")
        name = record.name.replace("ticker_news_signals.", "tns.")
        if name == "ticker_news_signals":
            name = "tns"
        level = record.levelname[: self._LEVEL_WIDTH].ljust(self._LEVEL_WIDTH)
        msg = record.getMessage()
        line = f"[{ts}] {level} {name}  {msg}"
        if record.exc_info and record.exc_info[0] is not None:
            line += f"  ({record.exc_info[0].__name__}: {record.exc_info[1]})"
        return redact_sensitive(line)


# ---------------------------------------------------------------------------
# log_event helper
# ---------------------------------------------------------------------------

_LOGGERS: dict[str, logging.Logger] = {}


def _get_logger(name: str) -> logging.Logger:
    if name not in _LOGGERS:
        _LOGGERS[name] = logging.getLogger(name)
    return _LOGGERS[name]


def log_event(
    logger: str | logging.Logger,
    event: str,
    *,
    level: int | str = logging.INFO,
    **fields: Any,
) -> None:
    """Emit a structured log event with arbitrary extra fields.

    Parameters
    ----------
    logger:
        Logger name (string) or a ``logging.Logger`` instance.
    event:
        Human-readable event description (becomes ``record.getMessage()``).
    level:
        Log level for the record — an int (``logging.DEBUG``) or a level
        name (``"DEBUG"``).  Defaults to ``INFO``.
    **fields:
        Arbitrary key-value pairs attached to the record via ``extra=``.
        These are serialised by :class:`StructuredJsonFormatter` and
        ignored by the human-readable formatter.
    """
    resolved_level = (
        getattr(logging, level.upper(), logging.INFO) if isinstance(level, str) else level
    )
    logger_obj = _get_logger(logger) if isinstance(logger, str) else logger
    logger_obj.log(resolved_level, event, extra=fields)


# ---------------------------------------------------------------------------
# XDG state directory
# ---------------------------------------------------------------------------


def _xdg_state_dir() -> Path:
    """Return ``$XDG_STATE_HOME/ticker-news-signals/logs``."""
    base = os.environ.get("XDG_STATE_HOME", "").strip()
    root = Path(base) if base else Path.home() / ".local" / "state"
    return root / "ticker-news-signals" / "logs"


def _ensure_log_dir(path: Path) -> None:
    """Create the parent directory with restricted permissions when missing.

    Never chmod an existing directory: ``--log-file`` may point into ``/tmp``
    or a shared directory, and tightening an unrelated directory's mode would
    break everything else that relies on it.
    """
    parent = path.parent
    try:
        parent.mkdir(mode=stat.S_IRWXU, parents=True, exist_ok=False)
    except FileExistsError:
        if not parent.is_dir():
            raise
        return
    # Best-effort on platforms that don't support chmod.
    with contextlib.suppress(OSError):
        parent.chmod(stat.S_IRWXU)


def _create_restricted_file(path: Path) -> None:
    """Create the log file with 0600 permissions without following symlinks."""
    flags = os.O_CREAT | os.O_WRONLY
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    fd = os.open(path, flags, stat.S_IRUSR | stat.S_IWUSR)
    try:
        # Best-effort tightening for an existing file with broader permissions.
        with contextlib.suppress(AttributeError, OSError):
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
    finally:
        os.close(fd)


# ---------------------------------------------------------------------------
# setup_logging
# ---------------------------------------------------------------------------


def setup_logging(
    *,
    level: int | str = "WARNING",
    log_file: str | Path | None = None,
    file_level: int | str = "INFO",
    console: bool = True,
) -> None:
    """Configure logging for the ``ticker_news_signals`` package.

    Call this **once** from the CLI entry-point or application startup.
    When not called, the package logger keeps only its ``NullHandler``
    (library-safe default).

    Parameters
    ----------
    level:
        Console handler log level.  Accepts a level name or int.
    log_file:
        Path to the JSON log file.  ``None`` disables file logging.
    file_level:
        File handler log level.  Defaults to ``"INFO"``.
    console:
        Whether to attach a console (stderr) handler.
    """
    if isinstance(level, str):
        level = getattr(logging, level.upper(), logging.WARNING)
    if isinstance(file_level, str):
        file_level = getattr(logging, file_level.upper(), logging.INFO)

    pkg_logger = logging.getLogger("ticker_news_signals")

    # Remove any pre-existing handlers (idempotent re-calls).
    for h in list(pkg_logger.handlers):
        pkg_logger.removeHandler(h)
        h.close()

    pkg_logger.setLevel(min(level, file_level))
    pkg_logger.propagate = False

    redaction = RedactionFilter()

    # -- Console handler (stderr) --
    if console:
        console_handler = logging.StreamHandler(stream=sys.stderr)
        console_handler.setLevel(level)
        console_handler.setFormatter(HumanReadableFormatter())
        console_handler.addFilter(redaction)
        pkg_logger.addHandler(console_handler)

    # -- File handler (rotating JSON) --
    if log_file is not None:
        log_path = Path(log_file)
        _ensure_log_dir(log_path)
        _create_restricted_file(log_path)

        file_handler = logging.handlers.RotatingFileHandler(
            str(log_path),
            maxBytes=10 * 1024 * 1024,  # 10 MB
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setLevel(file_level)
        file_handler.setFormatter(StructuredJsonFormatter())
        file_handler.addFilter(redaction)
        pkg_logger.addHandler(file_handler)

    # Silence chatty HTTP libraries at DEBUG.
    logging.getLogger("urllib3").setLevel(logging.WARNING)
