"""Google Trends provider — keyless Daily Search Trends RSS, filtered to a ticker.

Google's *official* Trends API (announced July 2025) is an invitation-only
alpha: there is no public endpoint, quota or price, so it cannot back a default
provider here. The keyless alternative is the public **Daily Search Trends**
RSS feed (``https://trends.google.com/trending/rss?geo=US``), which Google
publishes for every region: ten trending search terms, a coarse
``ht:approx_traffic`` band, and the news stories Google associates with each
term.

That feed is an *attention* signal, not a headline firehose, which shapes this
adapter:

* It declares ``NEWS`` only and filters terms through
  :meth:`ResolvedTicker.matches`, so a ticker gets an article only in the rare
  hour it is itself a trending search. Declaring ``TRENDING`` would inject
  unrelated regional trends (sports, entertainment) into every ticker's
  per-hour sentiment — the opposite of a signal.
* The article it contributes is the search *term* (e.g. ``ethereum``), whose
  VADER score is neutral. Treat it as an attention/novelty flag that can widen
  ``source_count`` and dedupe against the same story's news coverage (the
  first related news URL is used as the article URL), not as sentiment.

Opt-in, because the feed is Google infrastructure and most trends are not
crypto: set ``TNS_GTRENDS=1``. The region comes from ``TNS_COUNTRY``. The feed
is cached under ``gtrends:<geo>`` for the usual TTL, so many tickers in one
pull share a single request. A throttle or outage is recorded on
``data_quality`` like any other source; it never fails the run.

Beware short or common ticker terms (``NEAR``, ``OP``, ``SUI``) matching an
unrelated trending search — whole-word matching limits, but cannot eliminate,
that collision.
"""

from __future__ import annotations

from typing import ClassVar

from ..capabilities import Capability
from ..config import Config
from ..models import NewsArticle
from ..resolve import ResolvedTicker
from ..utils import require_non_negative
from .base import NewsProvider
from .feed import entry_published, read_feed

#: Google's public Daily Search Trends RSS endpoint; ``geo`` is the ISO-3166
#: region code (``US``, ``GB``, ``DE``, …).
TRENDS_RSS_URL = "https://trends.google.com/trending/rss"

#: One region's daily feed carries ten items; a ceiling keeps a changed feed
#: from turning into an unbounded result set.
_MAX_ENTRIES = 50


def _describe(traffic: str, news_title: str) -> str:
    """Readable provenance text for a trending term."""
    parts = [f"{traffic} searches" if traffic else "", news_title]
    return " · ".join(part for part in parts if part)


class GtrendsProvider(NewsProvider):
    """Adds a ticker when it appears in Google's daily trending searches."""

    name: ClassVar[str] = "gtrends"
    #: NEWS only on purpose — see the module docstring on why TRENDING is wrong.
    supports: ClassVar[frozenset[Capability]] = frozenset({Capability.NEWS})

    @classmethod
    def available(cls, config: Config) -> tuple[bool, str | None]:
        if not config.gtrends_enabled:
            return False, "disabled (set TNS_GTRENDS=1 to enable)"
        return True, None

    @classmethod
    def rate_limit_rpm(cls, config: Config) -> int:
        # No documented ceiling on the RSS endpoint; keep the shared safety net.
        return config.rate_limit_rpm

    # -- capability hook -----------------------------------------------------

    def fetch_news(self, asset: ResolvedTicker, *, max_results: int) -> tuple[NewsArticle, ...]:
        max_results = require_non_negative(max_results, name="max_results")
        geo = (self.ctx.config.country or "US").upper()
        source = f"{self.name}:{geo}"
        cache_key = f"gtrends:{geo}"

        parsed, was_cached = read_feed(
            self.ctx,
            cache_key=cache_key,
            url=TRENDS_RSS_URL,
            ttl=self.ctx.config.cache_ttl,
            params={"geo": geo},
        )
        entries = getattr(parsed, "entries", []) or []

        articles: list[NewsArticle] = []
        for entry in entries[:_MAX_ENTRIES]:
            if len(articles) >= max_results:
                break
            term = str(entry.get("title") or "").strip()
            if not term or not asset.matches(term):
                continue
            traffic = str(entry.get("ht_approx_traffic") or "").strip()
            news_title = str(entry.get("ht_news_item_title") or "").strip()
            articles.append(
                NewsArticle(
                    title=term,
                    description=_describe(traffic, news_title),
                    published_date=entry_published(entry),
                    # Google's first related news story: lets cross-source dedupe
                    # merge the trend with the same story's news coverage.
                    url=str(entry.get("ht_news_item_url") or "").strip(),
                    publisher=str(entry.get("ht_news_item_source") or "Google Trends"),
                    source=source,
                )
            )

        if not entries:
            # An empty parse usually means the endpoint changed shape, not that
            # nothing trended today — say so instead of reporting a clean zero.
            self.ctx.note_missing(
                f"gtrends.{geo}",
                "Google Trends RSS returned no entries (feed shape may have changed)",
            )

        self.ctx.record(
            f"{self.name}:{geo}",
            source=source,
            url=f"{TRENDS_RSS_URL}?geo={geo}",
            cached=was_cached,
            article_count=len(articles),
            notes=(f"geo={geo}",),
        )
        return tuple(articles)


__all__ = ["TRENDS_RSS_URL", "GtrendsProvider"]
