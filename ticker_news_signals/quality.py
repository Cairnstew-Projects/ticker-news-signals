"""Shared de-duplication for the accountability records on a result.

Both the live pipeline and the history pipeline collect the same kinds of
tolerated failure (a source error, a throttle record, a missing-field
explanation). They must collapse duplicates by the same identity so a single
broken feed does not appear several times in ``data_quality``.
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable
from typing import TypeVar

from .models import MissingField, RateLimitInfo, SourceErrorRecord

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


__all__ = ["dedupe_errors", "dedupe_missing", "dedupe_throttled"]
