"""Shared provider preparation and teardown.

Both the live pipeline and the history runner instantiate providers the same
way: availability, rate-limit and constructor failures are recorded and
skipped rather than sinking the run. Keeping that policy in one place keeps
the two orchestrators in sync.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..cache import Cache
from ..config import Config
from ..http import HttpClient, RateLimiter
from ..logging_config import log_event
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


@dataclass(slots=True)
class ProviderSet:
    """The successfully prepared providers plus the skipped/failed records."""

    contexts: dict[str, ProviderContext] = field(default_factory=dict)
    instances: dict[str, NewsProvider] = field(default_factory=dict)
    skipped: list[SkippedSource] = field(default_factory=list)
    setup_errors: list[SourceErrorRecord] = field(default_factory=list)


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


def setup_providers(
    classes: Iterable[type[NewsProvider]],
    config: Config,
    *,
    http: HttpClient,
    cache: Cache,
    instantiate: Callable[[type[NewsProvider], ProviderContext], NewsProvider] | None = None,
) -> ProviderSet:
    """Prepare every provider class in *classes*, recording skips and failures."""
    prepared = ProviderSet()
    for cls in classes:
        setup = setup_provider(cls, config, http=http, cache=cache, instantiate=instantiate)
        if setup.setup_error is not None:
            prepared.setup_errors.append(setup.setup_error)
        if setup.skipped is not None:
            prepared.skipped.append(setup.skipped)
        if setup.context is not None and setup.instance is not None:
            prepared.contexts[cls.name] = setup.context
            prepared.instances[cls.name] = setup.instance
    return prepared


def close_providers(instances: dict[str, NewsProvider]) -> None:
    """Close every provider, never letting one teardown mask a result."""
    for name, provider in instances.items():
        try:
            provider.close()
        except Exception as exc:  # teardown must not mask the fetch result
            log_event(
                "ticker_news_signals.providers",
                "provider close failed",
                level="WARNING",
                provider=name,
                error=redact_sensitive(str(exc) or repr(exc)),
            )


__all__ = ["ProviderSet", "ProviderSetup", "close_providers", "setup_provider", "setup_providers"]
