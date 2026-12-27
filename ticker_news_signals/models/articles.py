"""News article model."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from ..utils import parse_article_date
from ._common import _as_mapping, _canonical_url


@dataclass(slots=True)
class NewsArticle:
    """One news headline, normalised from any provider's raw entry."""

    title: str
    description: str = ""
    published_date: str = ""  # raw string as the provider reported it
    url: str = ""
    publisher: str = ""
    source: str = ""  # provider/feed name, e.g. "rss:coindesk", "gnews"

    @classmethod
    def from_gnews(cls, entry: dict[str, Any], *, source: str = "gnews") -> NewsArticle:
        """Build from a raw GNews RSS/SearchApi entry dict."""
        published = entry.get("published date") or entry.get("iso_date") or ""
        publisher = entry.get("publisher") or ""
        if isinstance(publisher, dict):
            publisher = publisher.get("title") or publisher.get("href") or ""
        return cls(
            title=str(entry.get("title") or ""),
            description=str(entry.get("description") or ""),
            published_date=str(published),
            url=str(entry.get("url") or ""),
            publisher=str(publisher),
            source=source,
        )

    @property
    def published_dt(self) -> datetime | None:
        """The parsed publish time as an aware UTC datetime, or ``None``."""
        return parse_article_date(self.published_date)

    @property
    def dedupe_key(self) -> str:
        """Cross-source identity: canonical URL, falling back to a normalised title."""
        # Strip the query/fragment so the same story shared with tracking
        # parameters across feeds collapses to one article.
        url = _canonical_url(self.url)
        if url:
            return url
        return " ".join(self.title.lower().split())

    def to_dict(self) -> dict[str, Any]:
        """JSON-ready dict (always string leaves)."""
        return {
            "title": self.title,
            "description": self.description,
            "published_date": self.published_date,
            "url": self.url,
            "publisher": self.publisher,
            "source": self.source,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> NewsArticle:
        """Rebuild from :meth:`to_dict` output."""
        data = _as_mapping(data)
        return cls(
            title=str(data.get("title") or ""),
            description=str(data.get("description") or ""),
            published_date=str(data.get("published_date") or ""),
            url=str(data.get("url") or ""),
            publisher=str(data.get("publisher") or ""),
            source=str(data.get("source") or ""),
        )

    def __str__(self) -> str:
        stamp = self.published_date or "?"
        origin = f"{self.source} " if self.source else ""
        return f"[{stamp}] {origin}{self.publisher}: {self.title}"
