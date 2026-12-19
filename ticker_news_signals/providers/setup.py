"""Shared provider preparation and teardown.

Both the live pipeline and the history runner instantiate providers the same
way: availability, rate-limit and constructor failures are recorded and
skipped rather than sinking the run. Keeping that policy in one place keeps
the two orchestrators in sync.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from dataclasses import dataclass

from ..cache import Cache
from ..config import Config
from ..http import HttpClient, RateLimiter
from ..models import SkippedSource, SourceErrorRecord
from ..redaction import redact_sensitive
from .base import NewsProvider, ProviderContext


@dataclass(slots=True)
class ProviderSetup:
    """Outcome of preparing one provider class."""

    context: ProviderContext | None = None
    instance: NewsProvider | None = None
    skipped: SkippedSource | None = None
    setup_error: SourceErrorRecord | None = None


def setup_provider(
    cls: type[NewsProvider],
    config: Config,
    *,
    http: HttpClient,
    cache: Cache,
    instantiate: Callable[[type[NewsProvider], ProviderContext], NewsProvider] | None = None,
) -> ProviderSetup:
    """Instantiate *cls* if available, recording failures as setup records."""
    try:
        ok, reason = cls.available(config)
    except Exception as exc:  # a broken provider must not sink the run
        return ProviderSetup(
            skipped=SkippedSource(
                source=cls.name,
                reason=redact_sensitive(f"availability check failed: {exc}"),
            ),
            setup_error=SourceErrorRecord(
                source=cls.name,
                capability="available",
                exception_type=type(exc).__name__,
                message=redact_sensitive(str(exc) or repr(exc)),
            ),
        )
    if not ok:
        return ProviderSetup(skipped=SkippedSource(source=cls.name, reason=reason or "unavailable"))
    try:
        rpm = cls.rate_limit_rpm(config)
        context = ProviderContext(
            config=config,
            http=http.view(cls.name),
            cache=cache,
            limiter=RateLimiter(rpm, name=cls.name),
        )
        maker = instantiate or (lambda provider_cls, ctx: provider_cls(ctx))
        instance = maker(cls, context)
    except Exception as exc:
        return ProviderSetup(
            skipped=SkippedSource(
                source=cls.name,
                reason=redact_sensitive(f"initialisation failed: {exc}"),
            ),
            setup_error=SourceErrorRecord(
                source=cls.name,
                capability="setup",
                exception_type=type(exc).__name__,
                message=redact_sensitive(str(exc) or repr(exc)),
            ),
        )
    return ProviderSetup(context=context, instance=instance)


def close_providers(instances: dict[str, NewsProvider]) -> None:
    """Close every provider, never letting one teardown mask a result."""
    for provider in instances.values():
        with contextlib.suppress(Exception):
            provider.close()


__all__ = ["ProviderSetup", "close_providers", "setup_provider"]
