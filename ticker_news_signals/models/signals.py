"""Signal vector model."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from ._common import _as_float, _as_int, _as_mapping, _as_str_tuple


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
    #: History-only: latest article publish time in the bucket (ISO UTC). The
    #: bucket is only fully known at this instant, so as-of joins can exclude
    #: it before then. ``None`` on live vectors.
    published_at: str | None = None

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
            published_at=(
                str(data["published_at"]) if data.get("published_at") not in (None, "") else None
            ),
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
        if self.published_at is not None:
            record["published_at"] = self.published_at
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
