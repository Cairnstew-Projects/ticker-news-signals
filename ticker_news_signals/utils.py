"""Small helpers shared across the ticker-news-signals package.

Centralises the timestamp conversions (RFC 2822 -> aware UTC datetimes, ISO
rendering, hour bucketing) and the market-symbol normalisation used when a
user-visible ``ETH/USD`` becomes the signal-vector key ``ETH_USD``.
"""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any

# A single UTC hour in seconds (used by the lookback helpers).
HOUR_SECONDS = 3600

#: Sanity bound on one history request. A user-supplied window is converted to
#: one list entry per bucket; an absurd range (e.g. hourly across centuries)
#: must fail fast instead of allocating without limit.
MAX_HISTORY_BUCKETS = 50_000

_TAG_RE = re.compile(r"<[^>]+>")


def strip_html(text: str) -> str:
    """Collapse HTML/markup to plain text (Mastodon statuses, feed summaries)."""
    return " ".join(html.unescape(_TAG_RE.sub(" ", text)).split())


def unescape_text(text: str) -> str:
    """Decode HTML entities and trim surrounding whitespace (headline scoring)."""
    return html.unescape(text).strip()


def now_utc() -> datetime:
    """Current time as a timezone-aware UTC :class:`datetime`."""
    return datetime.now(UTC)


def ensure_utc(dt: datetime) -> datetime:
    """Return *dt* as an aware UTC datetime (naive input is assumed UTC)."""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def floor_to_hour(dt: datetime) -> datetime:
    """Snap *dt* to the start of its UTC hour (the signal timestamp)."""
    dt = ensure_utc(dt)
    return dt.replace(minute=0, second=0, microsecond=0)


def isoformat_utc(dt: datetime) -> str:
    """Render an aware datetime as ``YYYY-MM-DDTHH:MM:SSZ`` (JSON-safe string)."""
    dt = ensure_utc(dt)
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_to_dt(iso: str) -> datetime:
    """Parse a ``YYYY-MM-DDTHH:MM:SSZ`` / ISO 8601 string into an aware UTC datetime."""
    if not isinstance(iso, str):
        raise TypeError(f"ISO datetime must be a string, got {type(iso).__name__}")
    text = iso.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError(f"invalid ISO datetime {iso!r}") from exc
    try:
        return ensure_utc(dt)
    except (OverflowError, OSError, ValueError) as exc:
        raise ValueError(f"ISO datetime out of range {iso!r}") from exc


def coerce_utc(value: Any) -> datetime | None:
    """Coerce a datetime, ISO-8601 string, or epoch seconds to aware UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        try:
            return ensure_utc(value)
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError(f"cannot interpret datetime {value!r}") from exc
    if isinstance(value, str):
        return iso_to_dt(value)
    if isinstance(value, bool):
        raise ValueError(f"cannot interpret datetime {value!r}")
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=UTC)
        except (OverflowError, OSError, ValueError) as exc:
            raise ValueError(f"cannot interpret datetime {value!r}") from exc
    raise ValueError(f"cannot interpret datetime {value!r}")


def parse_article_date(text: str | None) -> datetime | None:
    """Best-effort parse of a GNews ``published date`` (RFC 2822 or ISO 8601).

    Returns an aware UTC datetime, or ``None`` when the text cannot be parsed
    (for example the relative SearchApi ``"2 hours ago"`` format — callers
    decide how to treat undated articles).
    """
    if not text:
        return None
    try:
        dt = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except (TypeError, ValueError):
            return None
    try:
        return ensure_utc(dt)
    except (OverflowError, OSError, ValueError):
        return None


def safe_count(value: Any) -> int:
    """Parse an untrusted engagement count; malformed or negative values become 0."""
    if value is None or isinstance(value, bool):
        return 0
    try:
        count = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(0, count)


def require_non_negative(value: int, *, name: str) -> int:
    """Validate a caller-supplied count/cap and return it unchanged."""
    if value < 0:
        raise ValueError(f"{name} must be >= 0, got {value}")
    return value


def normalize_ticker(ticker: str) -> str:
    """Normalise a market spelling to the signal-vector key.

    ``ETH/USD`` -> ``ETH_USD``; ``eth-usd`` -> ``ETH_USD``; ``ETH:USD`` ->
    ``ETH_USD``.  Anything else is left as-is (uppercased).
    """
    return ticker.strip().upper().replace("/", "_").replace("-", "_").replace(":", "_")


_BASE_SEPARATORS = ("/", "-", ":", "_")


def base_symbol(ticker: str) -> str:
    """Return the base asset of a ticker for use as a search query.

    ``ETH/USD`` -> ``ETH``; ``BTC-USD`` -> ``BTC``; ``ETH:USD`` -> ``ETH``;
    a bare ``ETH`` passes through unchanged.
    """
    text = ticker.strip()
    for separator in _BASE_SEPARATORS:
        if separator in text:
            text = text.split(separator, 1)[0]
    return text.strip().upper()


def period_for_hours(hours: int) -> str:
    """A Google News ``when:`` span that covers *hours* (at least one hour).

    Whole hours up to a day (``3h``, ``24h``), then whole days rounded up
    (``25h`` -> ``2d``, ``72h`` -> ``3d``).
    """
    hours = max(1, hours)
    if hours <= 24:
        return f"{hours}h"
    return f"{(hours + 23) // 24}d"
