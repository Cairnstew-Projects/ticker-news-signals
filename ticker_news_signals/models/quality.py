"""Quality and provenance records attached to every result."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from ._common import _as_int, _as_items, _as_mapping, _as_str_tuple, _finite, _iso, _parse_dt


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
