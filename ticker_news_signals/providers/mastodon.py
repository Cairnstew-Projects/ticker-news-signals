"""Mastodon provider — keyless public tag timelines.

Mastodon's public API exposes per-instance tag timelines without a token:
``/api/v1/timelines/tag/<tag>``. This provider maps the resolved ticker's terms
to hashtags (``bitcoin``, ``btc``, …) and reads the configured instances.

Like Bluesky, Mastodon is a *social* source: the status object carries
engagement and language but not a publisher, so the provider declares only
``Capability.SOCIAL`` and returns :class:`SocialPost` values.

The platform name includes the instance (``mastodon:mastodon.social``) so a
single instance's outage or coverage pattern stays visible in ``sources``.
"""

from __future__ import annotations

import re
from typing import Any, ClassVar

from ..capabilities import Capability
from ..models import SocialPost
from ..resolve import ResolvedTicker
from ..utils import require_non_negative, safe_count, strip_html
from .base import NewsProvider

#: Per-request status ceiling accepted by the public timeline endpoint.
MAX_LIMIT = 40

#: How many ticker terms become hashtags (keeps the request count bounded).
MAX_TAGS = 3


def _tags(asset: ResolvedTicker) -> list[str]:
    """Ticker terms as hashtag-safe tokens, de-duplicated and bounded."""
    tags: list[str] = []
    for term in (asset.base, *asset.terms):
        tag = "".join(ch for ch in term.lower() if ch.isalnum())
        if tag and tag not in tags:
            tags.append(tag)
        if len(tags) >= MAX_TAGS:
            break
    return tags


_HOST_RE = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?(?::\d{1,5})?")


def _instance_host(instance: str) -> str:
    host = instance.strip()
    lowered = host.lower()
    for scheme in ("https://", "http://"):
        if lowered.startswith(scheme):
            host = host[len(scheme) :]
            break
    host = host.rstrip("/")
    return host if _HOST_RE.fullmatch(host) else ""


class MastodonProvider(NewsProvider):
    """Reads public Mastodon tag timelines for the resolved ticker."""

    name: ClassVar[str] = "mastodon"
    supports: ClassVar[frozenset[Capability]] = frozenset({Capability.SOCIAL})

    @classmethod
    def available(cls, config) -> tuple[bool, str | None]:
        if not config.mastodon_enabled:
            return False, "disabled (set TNS_MASTODON=1 to enable Mastodon)"
        if not config.mastodon_instances:
            return False, "no instances configured (set TNS_MASTODON_INSTANCES)"
        if not any(_instance_host(instance) for instance in config.mastodon_instances):
            return False, "no valid instances configured (set TNS_MASTODON_INSTANCES to hosts)"
        return True, None

    @classmethod
    def rate_limit_rpm(cls, config) -> int:
        return min(config.rate_limit_rpm, 30)

    def fetch_social(self, asset: ResolvedTicker, *, max_results: int) -> tuple[SocialPost, ...]:
        max_results = require_non_negative(max_results, name="max_results")
        limit = max(1, min(max_results, MAX_LIMIT))
        posts: list[SocialPost] = []
        for index, instance in enumerate(self.ctx.config.mastodon_instances):
            host = _instance_host(instance)
            if not host:
                self.ctx.note_missing(f"social.mastodon.{index}", "invalid Mastodon instance host")
                continue
            platform = f"{self.name}:{host}"
            for tag in _tags(asset):
                if len(posts) >= max_results:
                    return tuple(posts)
                url = f"https://{host}/api/v1/timelines/tag/{tag}"
                cache_key = f"mastodon:social:{host}:{tag}:{limit}"
                cached = self.ctx.cached(cache_key, self.ctx.config.social_cache_ttl)
                was_cached = cached is not None
                if cached is None:
                    try:
                        self.ctx.throttle()
                        cached = self.ctx.http.get_json(url, params={"limit": limit})
                    except Exception as exc:  # one tag/instance must not sink the rest
                        self.ctx.note_error(f"{platform}:{tag}", Capability.SOCIAL, exc)
                        self.ctx.note_missing(
                            f"social.{host}.{tag}", f"timeline unavailable: {exc}"
                        )
                        continue
                    self.ctx.remember(cache_key, cached, self.ctx.config.social_cache_ttl)

                found = 0
                for entry in cached if isinstance(cached, list) else ():
                    if not isinstance(entry, dict):
                        continue
                    text = strip_html(str(entry.get("content") or ""))
                    if not text or not asset.matches(text):
                        continue
                    account_raw = entry.get("account")
                    account: dict[str, Any] = account_raw if isinstance(account_raw, dict) else {}
                    posts.append(
                        SocialPost(
                            platform=platform,
                            author=str(account.get("acct") or account.get("username") or ""),
                            text=text,
                            url=str(entry.get("url") or ""),
                            posted_at=str(entry.get("created_at") or ""),
                            likes=safe_count(entry.get("favourites_count")),
                            reposts=safe_count(entry.get("reblogs_count"))
                            + safe_count(entry.get("quotes_count")),
                            replies=safe_count(entry.get("replies_count")),
                            lang=str(entry.get("language") or ""),
                        )
                    )
                    found += 1
                    if len(posts) >= max_results:
                        break

                self.ctx.record(
                    f"mastodon:social:{host}:{tag}",
                    source=platform,
                    url=url,
                    cached=was_cached,
                    article_count=found,
                )
        return tuple(posts)


__all__ = ["MAX_LIMIT", "MAX_TAGS", "MastodonProvider"]
