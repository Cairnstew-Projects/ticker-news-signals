"""Typed models for the ticker-news-signals pipeline.

Data-carrying types:

- :class:`NewsArticle` — one headline as returned by any provider, normalised
  to plain strings plus a parsed timestamp and the ``source`` it came from.
- :class:`SocialPost` — one social-media message with its platform, author and
  engagement counts; the carrier for the separate social signal channel.
- :class:`SignalVector` — one per-ticker, per-hour aggregate: the mean
  sentiment across that hour's headlines, the article count, and a novelty
  flag. :meth:`SignalVector.to_dict` returns the **canonical five-field
  schema** (the consumer contract documented in ``INTEGRATION.md``) and
  :meth:`SignalVector.to_record` returns the richer form used by reports.
- quality records (:class:`Provenance`, :class:`SourceErrorRecord`,
  :class:`RateLimitInfo`, :class:`SkippedSource`, :class:`MissingField`) and
  the :class:`DataQuality` block that bundles them, so a missing value is
  always explained and never mistaken for a real zero.
- :class:`SignalResult` — everything a fetch produced: the news vectors, the
  optional social channel, the quality block, and the resolved asset.

Every ``to_dict()`` here returns JSON-ready primitives (str/int/float/bool/
list/dict/None): no datetimes, no Decimals, no surprise keys.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from .utils import parse_article_date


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


# --------------------------------------------------------------------------- article


@dataclass(slots=True)
class NewsArticle:
    """One news headline, normalised from any provider's raw entry."""

    title: str
    description: str = ""
    published_date: str = ""  # raw string as the provider reported it
    url: str = ""
    publisher: str = ""
    source: str = ""  # provider/feed name, e.g. "rss:coindesk", "gnews"

    @classmethod
    def from_gnews(cls, entry: dict[str, Any], *, source: str = "gnews") -> NewsArticle:
        """Build from a raw GNews RSS/SearchApi entry dict."""
        published = entry.get("published date") or entry.get("iso_date") or ""
        publisher = entry.get("publisher") or ""
        if isinstance(publisher, dict):
            publisher = publisher.get("title") or publisher.get("href") or ""
        return cls(
            title=str(entry.get("title") or ""),
            description=str(entry.get("description") or ""),
            published_date=str(published),
            url=str(entry.get("url") or ""),
            publisher=str(publisher),
            source=source,
        )

    @property
    def published_dt(self) -> datetime | None:
        """The parsed publish time as an aware UTC datetime, or ``None``."""
        return parse_article_date(self.published_date)

    @property
    def dedupe_key(self) -> str:
        """Cross-source identity: canonical URL, falling back to a normalised title."""
        # Strip the query/fragment so the same story shared with tracking
        # parameters across feeds collapses to one article.
        url = _canonical_url(self.url)
        if url:
            return url
        return " ".join(self.title.lower().split())

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict (always string leaves)."""
        return {
            "title": self.title,
            "description": self.description,
            "published_date": self.published_date,
            "url": self.url,
            "publisher": self.publisher,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NewsArticle:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            title=str(data.get("title") or ""),
            description=str(data.get("description") or ""),
            published_date=str(data.get("published_date") or ""),
            url=str(data.get("url") or ""),
            publisher=str(data.get("publisher") or ""),
            source=str(data.get("source") or ""),
        )

    def __str__(self) -> str:
        stamp = self.published_date or "?"
        origin = f"{self.source} " if self.source else ""
        return f"[{stamp}] {origin}{self.publisher}: {self.title}"


# --------------------------------------------------------------------------- social


@dataclass(slots=True)
class SocialPost:
    """One social-media message, normalised from any platform's API.

    Social is a separate signal channel from news, so the fields a platform
    actually exposes (author, engagement, language, platform-provided label)
    are carried explicitly rather than flattened into :class:`NewsArticle`.
    Engagement is kept as raw counts; the weighting policy lives in
    :mod:`ticker_news_signals.social` so the model stays a pure carrier.
    """

    platform: str
    author: str = ""
    text: str = ""
    url: str = ""
    posted_at: str = ""  # raw string as the platform reported it
    likes: int = 0
    reposts: int = 0
    replies: int = 0
    followers: int = 0
    lang: str = ""
    #: Platform-provided sentiment label when one exists (e.g. StockTwits'
    #: ``Bullish``/``Bearish``); ``None`` when the platform has no such field.
    label: str | None = None

    @property
    def posted_dt(self) -> datetime | None:
        """The parsed post time as an aware UTC datetime, or ``None``."""
        return parse_article_date(self.posted_at)

    @property
    def engagement(self) -> int:
        """Raw engagement: likes + 2×reposts + replies (negative counts clamped)."""
        return max(0, self.likes) + 2 * max(0, self.reposts) + max(0, self.replies)

    @property
    def dedupe_key(self) -> str:
        """Platform-scoped identity: canonical URL, falling back to the text.

        Cross-platform copies are intentionally *not* collapsed — the number
        of platforms carrying a story is itself a signal.
        """
        url = _canonical_url(self.url)
        if url:
            return f"{self.platform}:{url}"
        return f"{self.platform}:{' '.join(self.text.lower().split())}"

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict (always primitive leaves)."""
        return {
            "platform": self.platform,
            "author": self.author,
            "text": self.text,
            "url": self.url,
            "posted_at": self.posted_at,
            "likes": self.likes,
            "reposts": self.reposts,
            "replies": self.replies,
            "followers": self.followers,
            "lang": self.lang,
            "label": self.label,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SocialPost:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        label = data.get("label")
        return cls(
            platform=str(data.get("platform") or ""),
            author=str(data.get("author") or ""),
            text=str(data.get("text") or ""),
            url=str(data.get("url") or ""),
            posted_at=str(data.get("posted_at") or ""),
            likes=_as_int(data.get("likes")),
            reposts=_as_int(data.get("reposts")),
            replies=_as_int(data.get("replies")),
            followers=_as_int(data.get("followers")),
            lang=str(data.get("lang") or ""),
            label=None if label is None else str(label),
        )

    def __str__(self) -> str:
        stamp = self.posted_at or "?"
        who = f"{self.author} " if self.author else ""
        return f"[{stamp}] {self.platform} {who}({self.engagement}): {self.text}"


# --------------------------------------------------------------------------- signals


@dataclass(slots=True)
class SignalVector:
    """One per-ticker, per-hour sentiment signal.

    The first five fields are the canonical, documented output schema and are
    the only ones :meth:`to_dict` emits. The remaining fields are the richer
    detail surfaced by :meth:`to_record` (reports, ``--json``, ``--extended``).
    """

    ticker: str
    timestamp: str
    sentiment_score: float = 0.0
    article_count: int = 0
    novelty_flag: bool = False

    # -- extended (not part of the canonical JSONL schema) --
    source_count: int = 0
    sentiment_std: float = 0.0
    #: Mean per-headline disagreement between the ensemble's constituent
    #: scorers (0.0 for single-backend runs). Raised when VADER and the crypto
    #: lexicon read the same headline differently — a contested hour.
    scorer_std: float = 0.0
    sources: tuple[str, ...] = ()
    top_headlines: tuple[str, ...] = ()

    # -- channel + social-only detail (extended; never in to_dict) --
    #: The signal channel this vector belongs to. ``"news"`` is the existing
    #: NEWS+TRENDING stream; ``"social"`` is the social-media stream.
    channel: str = "news"
    #: Social-only: distinct authors in the bucket.
    unique_authors: int = 0
    #: Social-only: total raw engagement in the bucket.
    engagement: int = 0
    #: Social-only: engagement-weighted mean sentiment (``sentiment_score``
    #: stays the unweighted mean so news and social stay comparable).
    engagement_weighted_score: float = 0.0
    #: Social-only: the most-engaged posts that drove the bucket.
    top_posts: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SignalVector:
        """Build from a previously-exported JSON record (e.g. a JSONL line)."""
        data = _as_mapping(data)
        return cls(
            ticker=str(data.get("ticker") or ""),
            timestamp=str(data.get("timestamp") or ""),
            sentiment_score=_as_float(data.get("sentiment_score")),
            article_count=_as_int(data.get("article_count")),
            novelty_flag=bool(data.get("novelty_flag") or False),
            source_count=_as_int(data.get("source_count")),
            sentiment_std=_as_float(data.get("sentiment_std")),
            scorer_std=_as_float(data.get("scorer_std")),
            sources=_as_str_tuple(data.get("sources")),
            top_headlines=_as_str_tuple(data.get("top_headlines")),
            channel=str(data.get("channel") or "news"),
            unique_authors=_as_int(data.get("unique_authors")),
            engagement=_as_int(data.get("engagement")),
            engagement_weighted_score=_as_float(data.get("engagement_weighted_score")),
            top_posts=_as_str_tuple(data.get("top_posts")),
        )

    def to_dict(self) -> dict[str, Any]:
        """The canonical five-field record (the consumer contract)."""
        return {
            "ticker": self.ticker,
            "timestamp": self.timestamp,
            "sentiment_score": self.sentiment_score,
            "article_count": self.article_count,
            "novelty_flag": self.novelty_flag,
        }

    def to_record(self) -> dict[str, Any]:
        """The canonical fields plus the extended ones (for reports / ``--json``)."""
        record = self.to_dict()
        record.update(
            {
                "channel": self.channel,
                "source_count": self.source_count,
                "sentiment_std": self.sentiment_std,
                "scorer_std": self.scorer_std,
                "sources": list(self.sources),
                "top_headlines": list(self.top_headlines),
            }
        )
        if self.channel == "social":
            record.update(
                {
                    "unique_authors": self.unique_authors,
                    "engagement": self.engagement,
                    "engagement_weighted_score": self.engagement_weighted_score,
                    "top_posts": list(self.top_posts),
                }
            )
        return record

    def to_json(self, *, indent: int | None = None, sort_keys: bool = True) -> str:
        """The extended record as JSON."""
        return json.dumps(self.to_record(), indent=indent, sort_keys=sort_keys)

    @classmethod
    def from_json(cls, text: str) -> SignalVector:
        """Parse the extended-record JSON back (or a canonical record)."""
        return cls.from_dict(json.loads(text))

    def __str__(self) -> str:
        novelty = " new" if self.novelty_flag else ""
        spread = f" ±{self.sentiment_std:.3f}" if self.sentiment_std else ""
        return (
            f"{self.ticker} {self.timestamp} score={self.sentiment_score:+.3f}"
            f"{spread} n={self.article_count} src={self.source_count}{novelty}"
        )


# --------------------------------------------------------------------------- quality


@dataclass(frozen=True, slots=True)
class Provenance:
    """Where a provenance group came from and how old it is."""

    source: str
    fetched_at: datetime
    url: str | None = None
    cached: bool = False
    article_count: int = 0
    notes: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "fetched_at": _iso(self.fetched_at),
            "url": self.url,
            "cached": self.cached,
            "article_count": self.article_count,
            "notes": list(self.notes),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Provenance:
        """Rebuild from :meth:`to_dict` output (the inverse of it)."""
        data = _as_mapping(data)
        url = data.get("url")
        return cls(
            source=str(data.get("source") or ""),
            fetched_at=_parse_dt(data.get("fetched_at")) or datetime.now(UTC),
            url=None if url is None else str(url),
            cached=bool(data.get("cached") or False),
            article_count=_as_int(data.get("article_count")),
            notes=_as_str_tuple(data.get("notes")),
        )


@dataclass(frozen=True, slots=True)
class SourceErrorRecord:
    """A tolerated provider failure. Named distinctly from the exception type."""

    source: str
    capability: str
    exception_type: str
    message: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "capability": self.capability,
            "exception_type": self.exception_type,
            "message": self.message,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceErrorRecord:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            source=str(data.get("source") or ""),
            capability=str(data.get("capability") or ""),
            exception_type=str(data.get("exception_type") or ""),
            message=str(data.get("message") or ""),
        )


@dataclass(frozen=True, slots=True)
class RateLimitInfo:
    """A structured throttle record, surfaced without parsing exception strings."""

    source: str
    capability: str
    message: str
    retry_after: float | None = None
    limit: int | None = None
    remaining: int | None = None
    remedy: str | None = None
    suppressed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "capability": self.capability,
            "message": self.message,
            "retry_after": self.retry_after,
            "limit": self.limit,
            "remaining": self.remaining,
            "remedy": self.remedy,
            "suppressed": self.suppressed,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> RateLimitInfo:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        limit = _finite(data.get("limit"))
        remaining = _finite(data.get("remaining"))
        remedy = data.get("remedy")
        return cls(
            source=str(data.get("source") or ""),
            capability=str(data.get("capability") or ""),
            message=str(data.get("message") or ""),
            retry_after=_finite(data.get("retry_after")),
            limit=_as_int(limit) if limit is not None else None,
            remaining=_as_int(remaining) if remaining is not None else None,
            remedy=None if remedy is None else str(remedy),
            suppressed=bool(data.get("suppressed") or False),
        )


@dataclass(frozen=True, slots=True)
class SkippedSource:
    """A provider that did not run, and why (missing key, disabled, …)."""

    source: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"source": self.source, "reason": self.reason}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SkippedSource:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            source=str(data.get("source") or ""),
            reason=str(data.get("reason") or ""),
        )


@dataclass(frozen=True, slots=True)
class MissingField:
    """An explanation for a ``None``/empty result, so it is never a silent zero."""

    field: str
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {"field": self.field, "reason": self.reason}

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> MissingField:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            field=str(data.get("field") or ""),
            reason=str(data.get("reason") or ""),
        )


@dataclass(frozen=True, slots=True)
class DataQuality:
    """The accountability block attached to every result."""

    provenance: dict[str, Provenance] = field(default_factory=dict)
    errors: tuple[SourceErrorRecord, ...] = ()
    rate_limited: tuple[RateLimitInfo, ...] = ()
    skipped: tuple[SkippedSource, ...] = ()
    missing: tuple[MissingField, ...] = ()
    sources_used: tuple[str, ...] = ()
    duplicates_removed: int = 0
    articles_fetched: int = 0

    @property
    def ok(self) -> bool:
        """True when no source errored or was throttled."""
        return not self.errors and not self.rate_limited

    def to_dict(self) -> dict[str, Any]:
        return {
            "provenance": {k: v.to_dict() for k, v in self.provenance.items()},
            "errors": [e.to_dict() for e in self.errors],
            "rate_limited": [r.to_dict() for r in self.rate_limited],
            "skipped": [s.to_dict() for s in self.skipped],
            "missing": [m.to_dict() for m in self.missing],
            "sources_used": list(self.sources_used),
            "duplicates_removed": self.duplicates_removed,
            "articles_fetched": self.articles_fetched,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DataQuality:
        """Rebuild from :meth:`to_dict` output (the inverse of it)."""
        data = _as_mapping(data)
        provenance_raw = _as_mapping(data.get("provenance"))
        return cls(
            provenance={
                str(k): Provenance.from_dict(_as_mapping(v))
                for k, v in provenance_raw.items()
                if isinstance(v, Mapping)
            },
            errors=tuple(
                SourceErrorRecord.from_dict(_as_mapping(e))
                for e in _as_items(data.get("errors"))
                if isinstance(e, Mapping)
            ),
            rate_limited=tuple(
                RateLimitInfo.from_dict(_as_mapping(r))
                for r in _as_items(data.get("rate_limited"))
                if isinstance(r, Mapping)
            ),
            skipped=tuple(
                SkippedSource.from_dict(_as_mapping(s))
                for s in _as_items(data.get("skipped"))
                if isinstance(s, Mapping)
            ),
            missing=tuple(
                MissingField.from_dict(_as_mapping(m))
                for m in _as_items(data.get("missing"))
                if isinstance(m, Mapping)
            ),
            sources_used=_as_str_tuple(data.get("sources_used")),
            duplicates_removed=_as_int(data.get("duplicates_removed")),
            articles_fetched=_as_int(data.get("articles_fetched")),
        )


# --------------------------------------------------------------------------- result


@dataclass(slots=True)
class SignalResult:
    """Everything one fetch produced: vectors, quality, and the resolved asset."""

    ticker: str
    vectors: list[SignalVector]
    data_quality: DataQuality
    generated_at: datetime
    query: str = ""
    resolved_symbol: str = ""
    resolved_name: str | None = None
    #: Every unique headline the fetch returned — not only the ones inside the
    #: aggregation window. Use :func:`~ticker_news_signals.pipeline.fetch_news`
    #: (or ``articles_in_window``) when you want the windowed subset.
    articles: tuple[NewsArticle, ...] = ()
    #: The social-media channel, kept separate from :attr:`vectors` so the
    #: canonical news stream is never mixed with engagement-weighted posts.
    social_vectors: list[SignalVector] = field(default_factory=list)
    #: Every unique social post the fetch returned (windowed by the caller).
    social_posts: tuple[SocialPost, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready envelope body (used by ``--json`` and the export layer).

        Round-trips through :meth:`from_dict`: the unique articles are included
        so a saved fetch can be replayed in full.
        """
        return {
            "ticker": self.ticker,
            "query": self.query,
            "resolved": {
                "symbol": self.resolved_symbol,
                "name": self.resolved_name,
            },
            "generated_at": _iso(self.generated_at),
            "signals": [v.to_record() for v in self.vectors],
            "articles": [a.to_dict() for a in self.articles],
            "social_signals": [v.to_record() for v in self.social_vectors],
            "social_posts": [p.to_dict() for p in self.social_posts],
            "data_quality": self.data_quality.to_dict(),
        }

    def to_json(self, *, indent: int | None = 2, sort_keys: bool = False) -> str:
        """JSON-serialise the whole envelope."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=sort_keys)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SignalResult:
        """Rebuild a result from :meth:`to_dict` output (its inverse).

        Round-trips vectors, the unique articles, the quality block and the
        resolved asset. Unknown keys are ignored, missing keys fall back to
        the dataclass defaults.
        """
        data = _as_mapping(data)
        resolved = _as_mapping(data.get("resolved"))
        name = resolved.get("name")
        return cls(
            ticker=str(data.get("ticker") or ""),
            vectors=[
                SignalVector.from_dict(_as_mapping(v))
                for v in _as_items(data.get("signals"))
                if isinstance(v, Mapping)
            ],
            data_quality=DataQuality.from_dict(_as_mapping(data.get("data_quality"))),
            generated_at=_parse_dt(data.get("generated_at")) or datetime.now(UTC),
            query=str(data.get("query") or ""),
            resolved_symbol=str(resolved.get("symbol") or ""),
            resolved_name=None if name is None else str(name),
            articles=tuple(
                NewsArticle.from_dict(_as_mapping(a))
                for a in _as_items(data.get("articles"))
                if isinstance(a, Mapping)
            ),
            social_vectors=[
                SignalVector.from_dict(_as_mapping(v))
                for v in _as_items(data.get("social_signals"))
                if isinstance(v, Mapping)
            ],
            social_posts=tuple(
                SocialPost.from_dict(_as_mapping(p))
                for p in _as_items(data.get("social_posts"))
                if isinstance(p, Mapping)
            ),
        )

    @classmethod
    def from_json(cls, text: str) -> SignalResult:
        """Parse JSON produced by :meth:`to_json` back into a result object."""
        return cls.from_dict(json.loads(text))


# --------------------------------------------------------------------------- history


@dataclass(frozen=True, slots=True)
class HistoryRequest:
    """What a historical query asked for, echoed so coverage can be judged.

    ``start``/``end`` are inclusive/aware UTC bounds; ``granularity`` is ``hour``
    or ``day``. A history result never claims more than this window.
    """

    ticker: str
    granularity: str = "day"
    start: datetime | None = None
    end: datetime | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "granularity": self.granularity,
            "start": _iso(self.start),
            "end": _iso(self.end),
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryRequest:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            ticker=str(data.get("ticker") or ""),
            granularity=str(data.get("granularity") or "day"),
            start=_parse_dt(data.get("start")),
            end=_parse_dt(data.get("end")),
        )


@dataclass(frozen=True, slots=True)
class HistoryCoverage:
    """How much of the requested window an archive actually answered.

    Mirrors tickerkit's coverage contract for deep history: a series states the
    window it covers, the intervals it is missing and whether a crawl gap cut
    the walk short. ``complete`` is only true when every requested bucket is
    present; a gap is recorded, never silently skipped.
    """

    source: str
    requested_start: datetime | None = None
    requested_end: datetime | None = None
    first: datetime | None = None
    last: datetime | None = None
    buckets: int = 0
    expected: int = 0
    missing: int = 0
    truncated: bool = False
    complete: bool = False
    note: str | None = None
    gaps: tuple[dict[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "requested_start": _iso(self.requested_start),
            "requested_end": _iso(self.requested_end),
            "first": _iso(self.first),
            "last": _iso(self.last),
            "buckets": self.buckets,
            "expected": self.expected,
            "missing": self.missing,
            "truncated": self.truncated,
            "complete": self.complete,
            "gaps": list(self.gaps),
            "note": self.note,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryCoverage:
        """Rebuild from :meth:`to_dict` output (the inverse of it)."""
        data = _as_mapping(data)
        note = data.get("note")
        return cls(
            source=str(data.get("source") or ""),
            requested_start=_parse_dt(data.get("requested_start")),
            requested_end=_parse_dt(data.get("requested_end")),
            first=_parse_dt(data.get("first")),
            last=_parse_dt(data.get("last")),
            buckets=_as_int(data.get("buckets")),
            expected=_as_int(data.get("expected")),
            missing=_as_int(data.get("missing")),
            truncated=bool(data.get("truncated") or False),
            complete=bool(data.get("complete") or False),
            gaps=tuple(dict(g) for g in _as_items(data.get("gaps")) if isinstance(g, Mapping)),
            note=None if note is None else str(note),
        )


@dataclass(slots=True)
class HistorySeries:
    """One archive source's answer for one ``(ticker, granularity)`` window.

    ``articles`` are the reconstructed headlines the source contributed;
    ``coverage`` says how much of the requested window those articles actually
    span — the trust boundary a consumer should read before using the series.
    """

    source: str
    ticker: str
    granularity: str
    articles: tuple[NewsArticle, ...] = ()
    coverage: HistoryCoverage | None = None
    provenance: Provenance | None = None

    @property
    def has_articles(self) -> bool:
        return bool(self.articles)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "ticker": self.ticker,
            "granularity": self.granularity,
            "articles": [a.to_dict() for a in self.articles],
            "coverage": self.coverage.to_dict() if self.coverage else None,
            "provenance": self.provenance.to_dict() if self.provenance else None,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistorySeries:
        """Rebuild from :meth:`to_dict` output (the inverse of it)."""
        data = _as_mapping(data)
        coverage = data.get("coverage")
        provenance = data.get("provenance")
        return cls(
            source=str(data.get("source") or ""),
            ticker=str(data.get("ticker") or ""),
            granularity=str(data.get("granularity") or "day"),
            articles=tuple(
                NewsArticle.from_dict(_as_mapping(a))
                for a in _as_items(data.get("articles"))
                if isinstance(a, Mapping)
            ),
            coverage=HistoryCoverage.from_dict(_as_mapping(coverage))
            if isinstance(coverage, Mapping)
            else None,
            provenance=Provenance.from_dict(_as_mapping(provenance))
            if isinstance(provenance, Mapping)
            else None,
        )


@dataclass(frozen=True, slots=True)
class HistoryResult:
    """The history analogue of :class:`SignalResult`.

    Each source answers the same window; ``series`` carries per-source answers
    and coverage; ``vectors`` are the deduplicated, per-bucket aggregates built
    from every source that answered — the shape a consumer joins on.
    """

    ticker: str
    query: str
    granularity: str
    start: datetime | None
    end: datetime | None
    vectors: tuple[SignalVector, ...] = ()
    series: tuple[HistorySeries, ...] = ()
    data_quality: DataQuality = field(default_factory=DataQuality)
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    resolved_symbol: str = ""
    resolved_name: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "ticker": self.ticker,
            "resolved": {
                "symbol": self.resolved_symbol,
                "name": self.resolved_name,
            },
            "granularity": self.granularity,
            "start": _iso(self.start),
            "end": _iso(self.end),
            "generated_at": _iso(self.generated_at),
            "vectors": [v.to_record() for v in self.vectors],
            "series": [s.to_dict() for s in self.series],
            "data_quality": self.data_quality.to_dict(),
        }

    def to_json(self, *, indent: int | None = 2, sort_keys: bool = False) -> str:
        """JSON-serialise the whole result."""
        return json.dumps(self.to_dict(), indent=indent, sort_keys=sort_keys)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> HistoryResult:
        """Rebuild a result from :meth:`to_dict` output (its inverse).

        Round-trips every field — vectors, per-source series (with their full
        articles, coverage and provenance), the quality block, datetimes and
        the resolved asset. Unknown keys are ignored, missing keys fall back
        to the dataclass defaults.
        """
        data = _as_mapping(data)
        resolved = _as_mapping(data.get("resolved"))
        name = resolved.get("name")
        return cls(
            ticker=str(data.get("ticker") or ""),
            query=str(data.get("query") or ""),
            granularity=str(data.get("granularity") or "day"),
            start=_parse_dt(data.get("start")),
            end=_parse_dt(data.get("end")),
            vectors=tuple(
                SignalVector.from_dict(_as_mapping(v))
                for v in _as_items(data.get("vectors"))
                if isinstance(v, Mapping)
            ),
            series=tuple(
                HistorySeries.from_dict(_as_mapping(s))
                for s in _as_items(data.get("series"))
                if isinstance(s, Mapping)
            ),
            data_quality=DataQuality.from_dict(_as_mapping(data.get("data_quality"))),
            generated_at=_parse_dt(data.get("generated_at")) or datetime.now(UTC),
            resolved_symbol=str(resolved.get("symbol") or ""),
            resolved_name=None if name is None else str(name),
        )

    @classmethod
    def from_json(cls, text: str) -> HistoryResult:
        """Parse JSON produced by :meth:`to_json` back into a result object."""
        return cls.from_dict(json.loads(text))


__all__ = [
    "DataQuality",
    "HistoryCoverage",
    "HistoryRequest",
    "HistoryResult",
    "HistorySeries",
    "MissingField",
    "NewsArticle",
    "Provenance",
    "RateLimitInfo",
    "SignalResult",
    "SignalVector",
    "SkippedSource",
    "SocialPost",
    "SourceErrorRecord",
]
