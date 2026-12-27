"""Offline tests for secret redaction in logs and quality records."""

from __future__ import annotations

import json
import logging
import sys

from ticker_news_signals.cache import NullCache
from ticker_news_signals.capabilities import Capability
from ticker_news_signals.config import Config
from ticker_news_signals.http import HttpClient
from ticker_news_signals.logging_config import (
    HumanReadableFormatter,
    StructuredJsonFormatter,
)
from ticker_news_signals.providers.base import ProviderContext
from ticker_news_signals.redaction import redact_sensitive


def test_redact_sensitive_masks_query_token() -> None:
    text = "GET https://api.example/posts?auth_token=SECRET123&currencies=BTC"
    cleaned = redact_sensitive(text)
    assert "SECRET123" not in cleaned
    assert "[REDACTED]" in cleaned


def test_redact_sensitive_masks_json_encoded_fields() -> None:
    text = '{"auth_token": "SECRET123", "api_key": "KEY456"}'
    cleaned = redact_sensitive(text)
    assert "SECRET123" not in cleaned
    assert "KEY456" not in cleaned
    assert "[REDACTED]" in cleaned


def test_structured_formatter_redacts_exception_message() -> None:
    try:
        raise RuntimeError("request failed: https://api.example/?auth_token=SECRET123")
    except RuntimeError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        "ticker_news_signals.test",
        logging.ERROR,
        __file__,
        1,
        "boom",
        (),
        exc_info,
    )
    rendered = StructuredJsonFormatter().format(record)
    assert "SECRET123" not in rendered
    assert "[REDACTED]" in rendered
    assert json.loads(rendered)["exception"]["type"] == "RuntimeError"


def test_human_formatter_redacts_exception_message() -> None:
    try:
        raise RuntimeError("request failed: https://api.example/?auth_token=SECRET123")
    except RuntimeError:
        exc_info = sys.exc_info()

    record = logging.LogRecord(
        "ticker_news_signals.test",
        logging.ERROR,
        __file__,
        1,
        "boom",
        (),
        exc_info,
    )
    rendered = HumanReadableFormatter().format(record)
    assert "SECRET123" not in rendered


def test_provider_note_error_redacts_secret() -> None:
    config = Config(cache_enabled=False)
    http = HttpClient(config=config)
    try:
        ctx = ProviderContext(config=config, http=http, cache=NullCache())
        record = ctx.note_error(
            "cryptopanic",
            Capability.NEWS,
            RuntimeError("401 for https://api.example/?auth_token=SECRET123"),
        )
        assert "SECRET123" not in record.message
        assert "[REDACTED]" in record.message
    finally:
        http.close()


def test_provider_record_redacts_url_and_notes() -> None:
    config = Config(cache_enabled=False)
    http = HttpClient(config=config)
    try:
        ctx = ProviderContext(config=config, http=http, cache=NullCache())
        record = ctx.record(
            "rss:paid",
            source="rss:paid",
            url="https://feed.example/rss?token=SECRET123",
            notes=("auth_token=SECRET456",),
        )
        assert record.url is not None and "SECRET123" not in record.url
        assert all("SECRET456" not in note for note in record.notes)
    finally:
        http.close()
