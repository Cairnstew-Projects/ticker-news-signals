"""Shared coercion helpers for the model modules."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _finite(value: Any) -> float | None:
    """Coerce to a finite float or ``None``, rejecting NaN/inf so JSON stays clean."""
    if value is None or isinstance(value, bool):
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _as_mapping(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, Mapping) else {}


def _as_items(value: Any) -> tuple[Any, ...]:
    return tuple(value) if isinstance(value, (list, tuple)) else ()


def _as_int(value: Any, default: int = 0) -> int:
    number = _finite(value)
    if number is None:
        return default
    try:
        return int(number)
    except (OverflowError, ValueError):
        return default


def _as_float(value: Any, default: float = 0.0) -> float:
    number = _finite(value)
    return default if number is None else number


def _canonical_url(url: str) -> str:
    """Lower-case a URL and strip query/fragment/trailing slash for dedupe."""
    url = url.strip().lower()
    if not url:
        return ""
    return url.split("#", 1)[0].split("?", 1)[0].rstrip("/")


def _as_str_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        return (value,)
    return tuple(str(item) for item in _as_items(value))


def _parse_dt(value: Any) -> datetime | None:
    """Inverse of :func:`_iso`: an ISO string (or datetime) back to aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    text = str(value).strip()
    if not text:
        return None
    # Python's fromisoformat accepts ISO 8601; passthrough naive stamps as UTC.
    try:
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
