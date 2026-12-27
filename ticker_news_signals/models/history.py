"""Historical result, request, series and coverage models."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ._common import _as_int, _as_items, _as_mapping, _iso, _parse_dt
from .articles import NewsArticle
from .quality import DataQuality, Provenance
from .signals import SignalVector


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
