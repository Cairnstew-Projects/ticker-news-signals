"""Typed models for the ticker-news-signals pipeline.

Data-carrying types are split by concept and re-exported here:

- :mod:`.articles` — :class:`NewsArticle`, one headline as returned by any provider.
- :mod:`.posts` — :class:`SocialPost`, one social-media message with engagement.
- :mod:`.signals` — :class:`SignalVector`, one per-ticker, per-hour aggregate.
- :mod:`.quality` — provenance, error, throttle, skip and missing-field records
  plus the :class:`DataQuality` block that bundles them.
- :mod:`.results` — :class:`SignalResult`, everything a live fetch produced.
- :mod:`.history` — historical request, coverage, series and result models.

Every ``to_dict()`` returns JSON-ready primitives (str/int/float/bool/list/dict/
None): no datetimes, no Decimals, no surprise keys.
"""

from __future__ import annotations

from .articles import NewsArticle
from .history import HistoryCoverage, HistoryRequest, HistoryResult, HistorySeries
from .posts import SocialPost
from .quality import (
    DataQuality,
    MissingField,
    Provenance,
    RateLimitInfo,
    SkippedSource,
    SourceErrorRecord,
)
from .results import SignalResult
from .signals import SignalVector

__all__ = [
    "DataQuality",
    "HistoryCoverage",
    "HistoryRequest",
    "HistoryResult",
    "HistorySeries",
    "MissingField",
    "NewsArticle",
    "Provenance",
    "RateLimitInfo",
    "SignalResult",
    "SignalVector",
    "SkippedSource",
    "SocialPost",
    "SourceErrorRecord",
]
