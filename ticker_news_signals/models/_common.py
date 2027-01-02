"""Shared coercion helpers for the model modules."""

from __future__ import annotations

import math
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from ..utils import ensure_utc, isoformat_utc, parse_article_date


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return isoformat_utc(value)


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
        try:
            return ensure_utc(value)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    return parse_article_date(text)
