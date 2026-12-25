"""Live signal result model."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ._common import _as_items, _as_mapping, _iso, _parse_dt
from .articles import NewsArticle
from .posts import SocialPost
from .quality import DataQuality
from .signals import SignalVector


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
