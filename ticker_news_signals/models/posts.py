"""Social post model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..utils import parse_article_date
from ._common import _as_int, _as_mapping, _canonical_url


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
