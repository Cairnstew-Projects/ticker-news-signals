"""Shared de-duplication for the accountability records on a result.

Both the live pipeline and the history pipeline collect the same kinds of
tolerated failure (a source error, a throttle record, a missing-field
explanation). They must collapse duplicates by the same identity so a single
broken feed does not appear several times in ``data_quality``.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from typing import TYPE_CHECKING, Any, TypeVar

from .models import (
    DataQuality,
    MissingField,
    RateLimitInfo,
    SkippedSource,
    SourceErrorRecord,
)

if TYPE_CHECKING:
    from .providers.base import ProviderContext

T = TypeVar("T")


def _dedupe(items: Iterable[T], key: Callable[[T], Hashable]) -> tuple[T, ...]:
    """Preserve first-seen order while dropping records with the same key."""
    seen: set[Hashable] = set()
    out: list[T] = []
    for item in items:
        identity = key(item)
        if identity not in seen:
            seen.add(identity)
            out.append(item)
    return tuple(out)


def dedupe_errors(items: Iterable[SourceErrorRecord]) -> tuple[SourceErrorRecord, ...]:
    """Drop duplicate source failures (same source, capability and message)."""
    return _dedupe(items, lambda item: (item.source, item.capability, item.message))


def dedupe_throttled(items: Iterable[RateLimitInfo]) -> tuple[RateLimitInfo, ...]:
    """Drop duplicate throttle records (same source and capability)."""
    return _dedupe(items, lambda item: (item.source, item.capability))


def dedupe_missing(items: Iterable[MissingField]) -> tuple[MissingField, ...]:
    """Drop duplicate missing-field explanations (same field and reason)."""
    return _dedupe(items, lambda item: (item.field, item.reason))


def build_quality(
    *,
    contexts: dict[str, ProviderContext],
    items: list[Any],
    sources_by_key: dict[str, tuple[str, ...]],
    duplicates_removed: int,
    skipped: list[SkippedSource],
    setup_errors: list[SourceErrorRecord],
    articles_fetched: int,
    label: str = "news",
    missing: bool | None = None,
    missing_reason: str | None = None,
) -> DataQuality:
    """Assemble one channel's quality block.

    Channel-neutral: the caller passes the deduped items and the source map, so
    the same accountability rules apply to headlines and social posts.
    """
    provenance = {}
    errors: list[SourceErrorRecord] = list(setup_errors)
    throttled: list[RateLimitInfo] = []
    missing_fields: list[MissingField] = []
    for context in contexts.values():
        provenance.update(context.provenance)
        errors.extend(context.errors)
        throttled.extend(context.rate_limited)
        missing_fields.extend(context.missing)

    sources_used = tuple(
        sorted({source for sources in sources_by_key.values() for source in sources})
    )

    report_missing = (not items) if missing is None else missing
    if report_missing:
        missing_fields.append(
            MissingField(
                field=label,
                reason=missing_reason
                or f"no provider returned ticker-relevant {label} in the window "
                "(see data_quality.errors / skipped)",
            )
        )

    return DataQuality(
        provenance=provenance,
        errors=dedupe_errors(errors),
        rate_limited=dedupe_throttled(throttled),
        skipped=tuple(skipped),
        missing=dedupe_missing(missing_fields),
        sources_used=sources_used,
        duplicates_removed=duplicates_removed,
        articles_fetched=articles_fetched,
    )


def merge_quality(news: DataQuality, social: DataQuality) -> DataQuality:
    """Merge the news and social quality blocks without losing accountability."""
    return DataQuality(
        provenance={**news.provenance, **social.provenance},
        errors=dedupe_errors([*news.errors, *social.errors]),
        rate_limited=dedupe_throttled([*news.rate_limited, *social.rate_limited]),
        skipped=(*news.skipped, *social.skipped),
        missing=dedupe_missing([*news.missing, *social.missing]),
        sources_used=tuple(sorted({*news.sources_used, *social.sources_used})),
        duplicates_removed=news.duplicates_removed + social.duplicates_removed,
        articles_fetched=news.articles_fetched + social.articles_fetched,
    )


__all__ = [
    "build_quality",
    "dedupe_errors",
    "dedupe_missing",
    "dedupe_throttled",
    "merge_quality",
]
