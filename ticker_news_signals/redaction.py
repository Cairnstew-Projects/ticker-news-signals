"""Sensitive-data redaction shared by logging and quality records.

The package records tolerated provider failures and log lines that may contain
URLs, headers or exception messages. Optional credentials (for example a
provider ``auth_token``) are passed as query parameters, so an exception
string can echo them. This module owns one set of patterns and applies them
before text is logged or stored in a result.
"""

from __future__ import annotations

import logging
import re
import traceback
from typing import Any

# Each entry is a compiled regex. The replacement replaces matched spans with
# ``[REDACTED]``. Patterns are ordered so that more-specific ones run first.
_SENSITIVE_PATTERNS: list[re.Pattern[str]] = [
    re.compile(r"""(?i)(api[_-]?secret)["']?\s*[=:]\s*["']?[^\s&;#'",}]+"""),
    re.compile(r"""(?i)(api[_-]?key)["']?\s*[=:]\s*["']?[^\s&;#'",}]+"""),
    re.compile(r"(?i)(BEARER)\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"""(?i)(token|secret)["']?\s*[=:]\s*["']?[^\s&;#'",}]+"""),
    re.compile(r"\b[A-Za-z0-9_-]{40,}\b"),
]

# Fields on LogRecord that are set by logging internals — never extra data.
_LOG_RECORD_BUILTINS = frozenset(
    logging.LogRecord(
        "",
        0,
        "",
        0,
        "",
        (),
        None,
    ).__dict__.keys()
)


def redact_sensitive(text: str) -> str:
    """Mask credentials and token-like values in *text*."""
    if not text:
        return text
    for pattern in _SENSITIVE_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def redact_value(val: Any) -> Any:
    """Recursively redact sensitive data in a structured value."""
    if isinstance(val, str):
        return redact_sensitive(val)
    if isinstance(val, (list, tuple)):
        return type(val)(redact_value(v) for v in val)
    if isinstance(val, dict):
        return {k: redact_value(v) for k, v in val.items()}
    return val


class RedactionFilter(logging.Filter):
    """Log filter that masks sensitive data in messages, exc_info, and ``extra``.

    The filter operates on the *formatted* record (``record.getMessage()``)
    and on exception text / tracebacks so that secrets never reach the
    output. It mutates the record in place so downstream handlers see clean
    text.
    """

    _PASSWORD_PLACEHOLDER = "[REDACTED]"

    def filter(self, record: logging.LogRecord) -> bool:
        # Scrub the main message.
        record.msg = redact_sensitive(record.getMessage())
        record.args = None  # prevent double-formatting

        # Generate exc_text from exc_info if the handler hasn't done so yet,
        # then redact it. (Python's Formatter normally sets exc_text, but
        # filters run *before* the formatter.)
        if record.exc_info and record.exc_info[0] is not None:
            if record.exc_text is None:
                record.exc_text = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = redact_sensitive(record.exc_text)

        if record.stack_info is not None:
            record.stack_info = redact_sensitive(record.stack_info)

        # Scrub any string values in extra fields that made it onto the record.
        for key in list(vars(record)):
            if key in _LOG_RECORD_BUILTINS or key.startswith("_"):
                continue
            val = getattr(record, key, None)
            setattr(record, key, redact_value(val))

        return True

    @classmethod
    def _redact(cls, text: str) -> str:
        return redact_sensitive(text)


__all__ = ["RedactionFilter", "redact_sensitive", "redact_value"]
