"""Shared RSS/Atom fetch, cache and entry-normalisation helpers.

The RSS, Bing News, Google Trends and Wayback providers all read the same
feed formats through the same bounded HTTP client and TTL cache. Keeping that
mechanics here means each provider only owns its endpoint and ticker-filtering
policy.
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from ..models import NewsArticle
from ..utils import isoformat_utc, parse_article_date, strip_html

if TYPE_CHECKING:
    from ..http import HttpClient
    from ..resolve import ResolvedTicker
    from .base import ProviderContext

try:  # feedparser is a declared dependency; the guard keeps import failures a skip.
    import feedparser
except Exception:  # pragma: no cover - only on a broken install
    feedparser = None  # type: ignore[assignment]


def entry_published(entry: Any) -> str:
    """Best-effort publish timestamp as a string the pipeline can parse."""
    raw = str(entry.get("published") or entry.get("updated") or "")
    if raw and parse_article_date(raw) is not None:
        return raw
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed is not None:
        try:
            dt = datetime.fromtimestamp(time.mktime(parsed), tz=UTC)
            return isoformat_utc(dt)
        except (OverflowError, ValueError, TypeError):
            pass
    return raw


def article_from_entry(
    entry: Any,
    *,
    source: str,
    publisher: str,
    asset: ResolvedTicker | None = None,
) -> NewsArticle | None:
    """Normalise one feedparser entry, or return ``None`` when filtered/blank."""
    title = str(entry.get("title") or "").strip()
    if not title:
        return None
    description = strip_html(str(entry.get("summary") or entry.get("description") or ""))
    if asset is not None and not asset.matches(f"{title} {description}"):
        return None
    return NewsArticle(
        title=title,
        description=description,
        published_date=entry_published(entry),
        url=str(entry.get("link") or "").strip(),
        publisher=publisher,
        source=source,
    )


def read_feed(
    ctx: ProviderContext,
    *,
    cache_key: str,
    url: str,
    ttl: float,
    params: dict[str, Any] | None = None,
    http: HttpClient | None = None,
) -> tuple[Any, bool]:
    """Fetch (or load from cache) and parse one feed. Returns ``(parsed, cached)``."""
    raw = ctx.cached(cache_key, ttl)
    was_cached = raw is not None
    if raw is None:
        ctx.throttle()
        raw = (http or ctx.http).get_bytes(url, params=params)
        # Feed bytes are not JSON; stash as UTF-8 text so the SQLite cache's
        # canonical-JSON encoding has a stable, lossless representation.
        ctx.remember(cache_key, raw.decode("utf-8", "replace"), ttl)
    elif isinstance(raw, str):
        raw = raw.encode("utf-8", "replace")
    elif not isinstance(raw, (bytes, bytearray)):
        raw = b""

    assert feedparser is not None  # guaranteed by available() before dispatch
    return feedparser.parse(bytes(raw)), was_cached


__all__ = ["article_from_entry", "entry_published", "feedparser", "read_feed"]
