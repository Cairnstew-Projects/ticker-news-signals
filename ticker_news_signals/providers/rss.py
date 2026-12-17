"""RSS/Atom provider — arbitrary keyless feeds, filtered to a ticker.

This is the provider that turns a single-source tool into a pipeline: any
number of public crypto news feeds can be read at once (see
:data:`ticker_news_signals.config.DEFAULT_RSS_FEEDS`), each contributing
headlines that are then de-duplicated across sources.

Every feed is fetched through the shared, rate-limited, retrying HTTP client,
parsed with :mod:`feedparser`, and filtered to the requested ticker with
whole-word term matching (so ``ETH`` never matches "together"). One dead feed
is recorded on the result's quality block and never sinks the others.

Wide, ticker-agnostic feeds are exposed through the optional ``TRENDING``
capability, which returns the newest entries unfiltered.
"""

from __future__ import annotations

from typing import Any, ClassVar

from ..capabilities import Capability
from ..config import FeedSpec
from ..http import HttpClient
from ..models import NewsArticle
from ..resolve import ResolvedTicker
from ..utils import strip_html
from .base import NewsProvider, ProviderContext
from .feed import entry_published, feedparser, read_feed

#: A generous ceiling on entries considered per feed before filtering; feeds can
#: carry hundreds of items and we only want the recent tail.
_MAX_ENTRIES_PER_FEED = 200


class RssProvider(NewsProvider):
    """Fetches and filters a configured set of RSS/Atom feeds."""

    name: ClassVar[str] = "rss"
    supports: ClassVar[frozenset[Capability]] = frozenset({Capability.NEWS, Capability.TRENDING})

    def __init__(self, context: ProviderContext) -> None:
        super().__init__(context)
        # One HTTP *view* per feed. Views share the transport and rate limiter
        # but each carries a private circuit breaker, so a single feed returning
        # 429 short-circuits only that feed — never the other seventeen. This is
        # the per-source breaker guarantee, applied per feed rather than per
        # provider.
        self._views: dict[str, HttpClient] = {
            feed.name: context.http.view(feed.provenance_source())
            for feed in context.config.rss_feeds
        }

    @classmethod
    def available(cls, config: Any) -> tuple[bool, str | None]:
        if feedparser is None:
            return False, "feedparser is not installed"
        if not config.rss_feeds:
            return False, "no RSS feeds configured (set TNS_RSS_FEEDS)"
        return True, None

    @classmethod
    def rate_limit_rpm(cls, config: Any) -> int:
        # Feeds are cheap to read, but they are still public infrastructure;
        # keep the shared safety-net ceiling rather than hammering them.
        return config.rate_limit_rpm

    # -- capability hooks ----------------------------------------------------

    def fetch_news(self, asset: ResolvedTicker, *, max_results: int) -> tuple[NewsArticle, ...]:
        return self._collect(asset=asset, max_results=max_results)

    def fetch_trending(self, *, max_results: int) -> tuple[NewsArticle, ...]:
        return self._collect(asset=None, max_results=max_results)

    # -- internals -----------------------------------------------------------

    def _collect(
        self, *, asset: ResolvedTicker | None, max_results: int
    ) -> tuple[NewsArticle, ...]:
        capability = Capability.TRENDING if asset is None else Capability.NEWS
        articles: list[NewsArticle] = []
        for feed in self.ctx.config.rss_feeds:
            try:
                articles.extend(self._read_feed(feed, asset=asset, max_results=max_results))
            except Exception as exc:  # one dead feed must not sink the rest
                self.ctx.note_error(feed.provenance_source(), capability, exc)
                self.ctx.note_missing(
                    f"rss.{feed.name}",
                    f"feed unavailable: {exc}",
                )
        return tuple(articles)

    def _read_feed(
        self, feed: FeedSpec, *, asset: ResolvedTicker | None, max_results: int
    ) -> list[NewsArticle]:
        cache_key = f"rss:{feed.name}"
        parsed, was_cached = read_feed(
            self.ctx,
            cache_key=cache_key,
            url=feed.url,
            ttl=self.ctx.config.cache_ttl,
            http=self._views[feed.name],
        )
        entries = getattr(parsed, "entries", []) or []
        articles: list[NewsArticle] = []
        for entry in entries[:_MAX_ENTRIES_PER_FEED]:
            title = str(entry.get("title") or "").strip()
            if not title:
                continue
            description = strip_html(str(entry.get("summary") or entry.get("description") or ""))
            if asset is not None and not asset.matches(f"{title} {description}"):
                continue
            articles.append(
                NewsArticle(
                    title=title,
                    description=description,
                    published_date=entry_published(entry),
                    url=str(entry.get("link") or "").strip(),
                    publisher=str(parsed.feed.get("title") or feed.name),
                    source=feed.provenance_source(),
                )
            )
            if len(articles) >= max_results:
                break

        self.ctx.record(
            f"rss:{feed.name}",
            source=feed.provenance_source(),
            url=feed.url,
            cached=was_cached,
            article_count=len(articles),
        )
        return articles


__all__ = ["RssProvider"]
