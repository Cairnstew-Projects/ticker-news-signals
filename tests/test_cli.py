"""Offline tests for the CLI: parser surface, sources command, cache command.

Commands that would hit the network (``pull``) are only exercised structurally
(sort of): `sources` and `cache` are fully offline.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime

import ticker_news_signals.cli as cli
from ticker_news_signals.cli import _build_parser


def _pull_args(*extra: str):
    return _build_parser().parse_args(
        ["pull", "--ticker", "ETH/USD", "--output", "x.jsonl", *extra]
    )


class TestParser:
    def test_append_defaults_off(self) -> None:
        assert _pull_args().append is False

    def test_append_flag_on(self) -> None:
        assert _pull_args("--append").append is True

    def test_ticker_comma_list(self) -> None:
        args = _build_parser().parse_args(["pull", "--ticker", "BTC/USD,ETH/USD"])
        assert args.ticker == "BTC/USD,ETH/USD"

    def test_new_flags_present(self) -> None:
        args = _build_parser().parse_args(
            [
                "pull",
                "--ticker",
                "ETH",
                "--sources",
                "gnews,rss",
                "--sentiment",
                "lexicon",
                "--max-results",
                "25",
                "--extended",
            ]
        )
        assert args.sources == "gnews,rss"
        assert args.sentiment == "lexicon"
        assert args.max_results == 25
        assert args.extended is True

    def test_output_modes_are_mutually_acceptable(self) -> None:
        for flag in ("--report", "--markdown", "--metrics", "--json", "--show-errors"):
            _build_parser().parse_args(["pull", "--ticker", "ETH", flag])

    def test_sources_command(self) -> None:
        args = _build_parser().parse_args(["sources"])
        assert args.command == "sources"

    def test_cache_command_actions(self) -> None:
        for action in ("stats", "prune", "clear", "vacuum"):
            args = _build_parser().parse_args(["cache", action])
            assert args.command == "cache"
            assert args.action == action


class TestSourcesCommand:
    def test_lists_registered_providers(self, capsys) -> None:
        from ticker_news_signals.providers import GNewsProvider, RssProvider

        exit_code = cli.main(["--no-log-file", "sources"])
        assert exit_code == 0
        captured = capsys.readouterr().out
        assert GNewsProvider.name in captured
        assert RssProvider.name in captured
        assert "cryptopanic" in captured

    def test_json_lists_structured_providers(self, capsys) -> None:
        exit_code = cli.main(["--no-log-file", "sources", "--json"])
        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out)
        by_name = {row["name"]: row for row in payload["sources"]}
        assert by_name["gnews"]["available"] is True
        assert by_name["gnews"]["reason"] is None
        assert "news" in by_name["gnews"]["capabilities"]
        assert by_name["wayback"]["capabilities"] == ["history"]
        assert isinstance(payload["selected"], list)
        assert isinstance(payload["rss_feeds"], list)
        assert payload["rss_feeds"]


class TestCacheCommand:
    def test_stats_on_missing_file(self, tmp_path) -> None:
        path = tmp_path / "cache.sqlite3"
        exit_code = cli.main(["--no-log-file", "cache", "--path", str(path)])
        assert exit_code == 0
        assert path.exists()  # the cache file is created by stats

    def test_clear_and_vacuum(self, tmp_path) -> None:
        from ticker_news_signals.cache import SQLiteCache

        path = tmp_path / "cache.sqlite3"
        cache = SQLiteCache(path)
        cache.set("k", {"a": 1}, 60)
        cache.close()
        assert cli.main(["--no-log-file", "cache", "stats", "--path", str(path)]) == 0
        assert cli.main(["--no-log-file", "cache", "vacuum", "--path", str(path)]) == 0
        assert cli.main(["--no-log-file", "cache", "clear", "--path", str(path)]) == 0
        cache = SQLiteCache(path)
        assert len(cache) == 0
        cache.close()

    def test_positional_path_is_accepted(self, tmp_path, capsys) -> None:
        """`cache stats <path>` works as documented for a query-store file."""
        from ticker_news_signals.cache import SQLiteCache

        path = tmp_path / "queries.sqlite3"
        cache = SQLiteCache(path)
        cache.set("query:signal:ETH", {"ticker": "ETH_USD"}, -1)
        cache.close()

        exit_code = cli.main(["--no-log-file", "cache", "stats", str(path)])

        assert exit_code == 0
        out = capsys.readouterr().out
        assert "1 entries" in out
        assert str(path) in out

    def test_rejects_both_path_forms(self, tmp_path, capsys) -> None:
        path = tmp_path / "cache.sqlite3"

        exit_code = cli.main(["--no-log-file", "cache", "stats", str(path), "--path", str(path)])

        assert exit_code == 1
        assert "not both" in capsys.readouterr().err


class TestPullWithoutNetwork:
    def test_no_cache_disables_configured_disk_cache(self, monkeypatch, tmp_path) -> None:
        from ticker_news_signals.cache import NullCache, build_cache

        monkeypatch.setenv("TNS_CACHE_PATH", str(tmp_path / "cache.sqlite3"))
        args = _build_parser().parse_args(["pull", "--ticker", "ETH", "--no-cache"])
        config = cli._config_from_args(args)
        assert isinstance(build_cache(config), NullCache)

    def test_metrics_output_writes_flat_rows(self, monkeypatch, tmp_path, capsys) -> None:
        """--metrics with --output writes flat metrics rows, not canonical vectors."""
        from ticker_news_signals.models import (
            DataQuality,
            SignalResult,
            SignalVector,
        )

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-10-09T14:00:00Z",
                    sentiment_score=0.42,
                    article_count=2,
                    novelty_flag=True,
                )
            ],
            data_quality=DataQuality(sources_used=("gnews",), articles_fetched=2),
            generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
            resolved_name="Ethereum",
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: result)
        path = tmp_path / "metrics.jsonl"

        exit_code = cli.main(
            [
                "--no-log-file",
                "pull",
                "--ticker",
                "ETH/USD",
                "--metrics",
                "--output",
                str(path),
            ]
        )

        assert exit_code == 0
        assert f"metrics -> {path}" in capsys.readouterr().out
        records = [json.loads(line) for line in path.read_text().splitlines()]
        assert len(records) == 1
        assert records[0]["ticker"] == "ETH_USD"
        assert records[0]["hours"] == 1
        assert records[0]["mean_sentiment"] == 0.42
        assert "sentiment_score" not in records[0]

    def test_csv_output_writes_flat_metrics_with_empty_nulls(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        """--csv writes the flat metrics row as CSV; missing values stay empty."""
        from ticker_news_signals.models import DataQuality, SignalResult, SignalVector

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-10-09T14:00:00Z",
                    sentiment_score=0.42,
                    article_count=2,
                    novelty_flag=True,
                )
            ],
            data_quality=DataQuality(sources_used=("gnews",), articles_fetched=2),
            generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
            resolved_name="Ethereum",
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: result)
        path = tmp_path / "metrics.csv"

        exit_code = cli.main(
            [
                "--no-log-file",
                "pull",
                "--ticker",
                "ETH/USD",
                "--csv",
                "--output",
                str(path),
            ]
        )

        assert exit_code == 0
        assert f"metrics -> {path}" in capsys.readouterr().out
        rows = list(csv.DictReader(path.read_text().splitlines()))
        assert len(rows) == 1
        assert rows[0]["ticker"] == "ETH_USD"
        assert rows[0]["mean_sentiment"] == "0.42"
        assert rows[0]["mean_scorer_std"] == ""

    def test_csv_append_does_not_repeat_header(self, monkeypatch, tmp_path, capsys) -> None:
        from ticker_news_signals.models import DataQuality, SignalResult, SignalVector

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-10-09T14:00:00Z",
                    sentiment_score=0.42,
                    article_count=2,
                )
            ],
            data_quality=DataQuality(),
            generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: result)
        path = tmp_path / "metrics.csv"
        args = [
            "--no-log-file",
            "pull",
            "--ticker",
            "ETH/USD",
            "--csv",
            "--output",
            str(path),
            "--append",
        ]

        assert cli.main(args) == 0
        assert cli.main(args) == 0

        rows = list(csv.reader(path.read_text().splitlines()))
        assert len(rows) == 3
        assert rows[0][0] == "ticker"
        assert all(row[0] == "ETH_USD" for row in rows[1:])
        capsys.readouterr()

    def test_csv_append_repairs_missing_newline_and_replaces_with_warning(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        from ticker_news_signals.models import DataQuality, SignalResult, SignalVector

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-10-09T14:00:00Z",
                    sentiment_score=0.42,
                    article_count=2,
                )
            ],
            data_quality=DataQuality(),
            generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: result)
        path = tmp_path / "metrics.csv"
        append_args = [
            "--no-log-file",
            "pull",
            "--ticker",
            "ETH/USD",
            "--csv",
            "--output",
            str(path),
            "--append",
        ]

        assert cli.main(append_args) == 0
        path.write_text(path.read_text().rstrip("\n"))
        assert cli.main(append_args) == 0
        rows = list(csv.reader(path.read_text().splitlines()))
        assert len(rows) == 3
        assert all(row[0] == "ETH_USD" for row in rows[1:])

        capsys.readouterr()
        assert cli.main([arg for arg in append_args if arg != "--append"]) == 0
        error = capsys.readouterr().err
        assert "REPLACED" in error
        assert "--append" in error
        rows = list(csv.reader(path.read_text().splitlines()))
        assert len(rows) == 2

    def test_quality_out_writes_sidecar_without_changing_ndjson(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        """--quality-out writes a replayable result sidecar next to canonical NDJSON."""
        from ticker_news_signals.models import (
            DataQuality,
            SignalResult,
            SignalVector,
        )

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-10-09T14:00:00Z",
                    sentiment_score=0.42,
                    article_count=2,
                    novelty_flag=True,
                )
            ],
            data_quality=DataQuality(
                sources_used=("gnews",),
                articles_fetched=2,
                skipped=(),
            ),
            generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
            resolved_name="Ethereum",
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: result)
        output = tmp_path / "signals.jsonl"
        sidecar = tmp_path / "signals.quality.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "pull",
                "--ticker",
                "ETH/USD",
                "--output",
                str(output),
                "--quality-out",
                str(sidecar),
            ]
        )

        assert exit_code == 0
        assert f"quality -> {sidecar}" in capsys.readouterr().out
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert records == [result.vectors[0].to_dict()]
        rebuilt = SignalResult.from_dict(json.loads(sidecar.read_text()))
        assert rebuilt == result

    def test_quality_out_multiple_tickers_uses_envelope(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        from ticker_news_signals.models import DataQuality, SignalResult

        def _result(ticker: str) -> SignalResult:
            return SignalResult(
                ticker=ticker,
                vectors=[],
                data_quality=DataQuality(),
                generated_at=datetime(2026, 10, 9, 14, 30, tzinfo=UTC),
                query=ticker,
                resolved_symbol=ticker,
            )

        monkeypatch.setattr(
            "ticker_news_signals.pipeline.fetch_result",
            lambda ticker, *a, **k: _result(f"{ticker}_USD"),
        )
        sidecar = tmp_path / "quality.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "pull",
                "--ticker",
                "BTC,ETH",
                "--quality-out",
                str(sidecar),
            ]
        )

        assert exit_code == 0
        payload = json.loads(sidecar.read_text())
        assert payload["schema"]
        assert [r["ticker"] for r in payload["results"]] == ["BTC_USD", "ETH_USD"]

    def test_lookback_hours_uses_env_default(self, monkeypatch, capsys) -> None:
        """TNS_LOOKBACK_HOURS configures the pull window when the flag is omitted."""
        from ticker_news_signals.models import DataQuality, SignalResult

        empty = SignalResult(
            ticker="ETH_USD",
            vectors=[],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
        )
        calls = []

        def _fetch(*args, **kwargs):
            calls.append(kwargs)
            return empty

        monkeypatch.setenv("TNS_LOOKBACK_HOURS", "3")
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", _fetch)

        exit_code = cli.main(["--no-log-file", "pull", "--ticker", "ETH/USD"])

        assert exit_code == 0
        assert calls[0]["lookback_hours"] == 3
        capsys.readouterr()

    def test_lookback_hours_flag_overrides_env(self, monkeypatch, capsys) -> None:
        """An explicit --lookback-hours wins over TNS_LOOKBACK_HOURS."""
        from ticker_news_signals.models import DataQuality, SignalResult

        empty = SignalResult(
            ticker="ETH_USD",
            vectors=[],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
        )
        calls = []

        def _fetch(*args, **kwargs):
            calls.append(kwargs)
            return empty

        monkeypatch.setenv("TNS_LOOKBACK_HOURS", "3")
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", _fetch)

        exit_code = cli.main(
            ["--no-log-file", "pull", "--ticker", "ETH/USD", "--lookback-hours", "2"]
        )

        assert exit_code == 0
        assert calls[0]["lookback_hours"] == 2
        capsys.readouterr()

    def test_max_results_flag_overrides_env(self, monkeypatch, capsys) -> None:
        """--max-results overrides TNS_MAX_RESULTS for the pull."""
        from ticker_news_signals.models import DataQuality, SignalResult

        empty = SignalResult(
            ticker="ETH_USD",
            vectors=[],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
        )
        calls = []

        def _fetch(*args, **kwargs):
            calls.append(kwargs)
            return empty

        monkeypatch.setenv("TNS_MAX_RESULTS", "50")
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", _fetch)

        exit_code = cli.main(
            ["--no-log-file", "pull", "--ticker", "ETH/USD", "--max-results", "25"]
        )

        assert exit_code == 0
        assert calls[0]["config"].max_results == 25
        capsys.readouterr()

    def test_negative_max_results_is_rejected(self, monkeypatch, capsys) -> None:
        called = []
        monkeypatch.setattr(
            "ticker_news_signals.pipeline.fetch_result",
            lambda *a, **k: called.append(True),
        )

        exit_code = cli.main(
            ["--no-log-file", "pull", "--ticker", "ETH/USD", "--max-results", "-1"]
        )

        assert exit_code == 1
        assert "max_results" in capsys.readouterr().err
        assert called == []

    def test_append_with_json_is_rejected(self, monkeypatch, tmp_path, capsys) -> None:
        """--append cannot grow the single --json envelope, so it fails before writing."""
        from ticker_news_signals.models import DataQuality, SignalResult

        result = SignalResult(
            ticker="ETH_USD",
            vectors=[],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            query="ETH/USD",
            resolved_symbol="ETH",
        )
        called = []

        def _fetch(*args, **kwargs):
            called.append((args, kwargs))
            return result

        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", _fetch)
        path = tmp_path / "signals.json"
        path.write_text('{"keep": true}\n', encoding="utf-8")

        exit_code = cli.main(
            [
                "--no-log-file",
                "pull",
                "--ticker",
                "ETH/USD",
                "--json",
                "--output",
                str(path),
                "--append",
            ]
        )

        assert exit_code == 1
        assert "--append" in capsys.readouterr().err
        assert called == []
        assert path.read_text() == '{"keep": true}\n'

    def test_empty_stdout_when_no_articles(self, monkeypatch, capsys) -> None:
        """A pull whose providers return nothing exits 0 and prints nothing on stdout."""

        from ticker_news_signals.models import DataQuality, SignalResult

        empty = SignalResult(
            ticker="NOTAREALCOIN",
            vectors=[],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            query="NOTAREALCOIN",
            resolved_symbol="NOTAREALCOIN",
        )
        monkeypatch.setattr("ticker_news_signals.pipeline.fetch_result", lambda *a, **k: empty)

        exit_code = cli.main(["--no-log-file", "pull", "--ticker", "NOTAREALCOIN"])
        captured = capsys.readouterr()
        assert exit_code == 0
        assert captured.out == ""


class TestHistoryOutput:
    def _result(self):
        from ticker_news_signals.models import HistoryResult, SignalVector

        return HistoryResult(
            ticker="ETH_USD",
            query="ETH",
            granularity="day",
            start=datetime(2026, 1, 1, tzinfo=UTC),
            end=datetime(2026, 1, 2, tzinfo=UTC),
            vectors=(
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-01-01T00:00:00Z",
                    sentiment_score=0.25,
                    article_count=2,
                ),
            ),
            generated_at=datetime(2026, 1, 3, tzinfo=UTC),
            resolved_symbol="ETH",
            resolved_name="Ethereum",
        )

    def _quality_result(self):
        from ticker_news_signals.models import (
            DataQuality,
            HistoryCoverage,
            HistoryResult,
            HistorySeries,
            Provenance,
            SignalVector,
        )

        start = datetime(2026, 1, 1, tzinfo=UTC)
        end = datetime(2026, 1, 2, tzinfo=UTC)
        coverage = HistoryCoverage(
            source="wayback:coindesk",
            requested_start=start,
            requested_end=end,
            first=start,
            last=start,
            buckets=1,
            expected=2,
            missing=1,
            complete=False,
            note="sparse archive",
        )
        series = HistorySeries(
            source="wayback:coindesk",
            ticker="ETH_USD",
            granularity="day",
            coverage=coverage,
            provenance=Provenance(
                source="wayback:coindesk",
                fetched_at=start,
                url="https://web.archive.org/web/20260101004050id_/example",
                article_count=2,
            ),
        )
        return HistoryResult(
            ticker="ETH_USD",
            query="ETH",
            granularity="day",
            start=start,
            end=end,
            vectors=(
                SignalVector(
                    ticker="ETH_USD",
                    timestamp="2026-01-01T00:00:00Z",
                    sentiment_score=0.25,
                    article_count=2,
                ),
            ),
            series=(series,),
            data_quality=DataQuality(
                errors=(),
                skipped=(),
                sources_used=("wayback:coindesk",),
                articles_fetched=2,
            ),
            generated_at=datetime(2026, 1, 3, tzinfo=UTC),
            resolved_symbol="ETH",
            resolved_name="Ethereum",
        )

    def test_output_and_append_flags_parse(self) -> None:
        args = _build_parser().parse_args(
            [
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--output",
                "history.jsonl",
                "--append",
                "--quality-out",
                "history.quality.json",
            ]
        )
        assert args.output == "history.jsonl"
        assert args.append is True
        assert args.quality_out == "history.quality.json"

    def test_iso_datetime_bounds_accept_z_and_offsets(self, monkeypatch, capsys) -> None:
        result = self._result()
        seen = {}

        def _fetch(*args, **kwargs):
            seen["start"] = kwargs["start"]
            seen["end"] = kwargs["end"]
            return result

        monkeypatch.setattr("ticker_news_signals.history.fetch_history", _fetch)

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01T00:00:00Z",
                "--to",
                "2026-01-02T12:00:00+02:00",
            ]
        )

        assert exit_code == 0
        assert seen["start"] == datetime(2026, 1, 1, tzinfo=UTC)
        assert seen["end"] == datetime(2026, 1, 2, 10, tzinfo=UTC)
        capsys.readouterr()

    def test_quality_out_aliases_parse(self) -> None:
        for flag in ("--coverage-out", "--quality"):
            args = _build_parser().parse_args(
                [
                    "history",
                    "--ticker",
                    "ETH",
                    "--from",
                    "2026-01-01",
                    "--to",
                    "2026-01-02",
                    flag,
                    "history.quality.json",
                ]
            )
            assert args.quality_out == "history.quality.json"

    def test_output_writes_quality_sidecar(self, monkeypatch, tmp_path, capsys) -> None:
        from ticker_news_signals.models import HistoryResult

        result = self._quality_result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        output = tmp_path / "history.jsonl"
        sidecar = tmp_path / "history.quality.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--output",
                str(output),
                "--quality-out",
                str(sidecar),
            ]
        )

        assert exit_code == 0
        assert f"quality -> {sidecar}" in capsys.readouterr().out
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert records == [result.vectors[0].to_dict()]
        rebuilt = HistoryResult.from_dict(json.loads(sidecar.read_text()))
        assert rebuilt == result
        assert rebuilt.series[0].coverage is not None
        assert rebuilt.series[0].coverage.missing == 1

    def test_quality_sidecar_status_stays_off_stdout_ndjson(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        result = self._result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        sidecar = tmp_path / "history.quality.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--quality-out",
                str(sidecar),
            ]
        )

        assert exit_code == 0
        captured = capsys.readouterr()
        records = [json.loads(line) for line in captured.out.splitlines()]
        assert records == [result.vectors[0].to_dict()]
        assert f"quality -> {sidecar}" in captured.err
        assert sidecar.exists()

    def test_append_output_still_writes_quality_sidecar(
        self, monkeypatch, tmp_path, capsys
    ) -> None:
        from ticker_news_signals.models import HistoryResult

        result = self._quality_result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        output = tmp_path / "history.jsonl"
        existing = {
            "ticker": "ETH_USD",
            "timestamp": "2025-12-31T00:00:00Z",
            "sentiment_score": 0.0,
            "article_count": 1,
            "novelty_flag": False,
        }
        output.write_text(json.dumps(existing) + "\n", encoding="utf-8")
        sidecar = tmp_path / "history.quality.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--output",
                str(output),
                "--append",
                "--quality-out",
                str(sidecar),
            ]
        )

        assert exit_code == 0
        capsys.readouterr()
        records = [json.loads(line) for line in output.read_text().splitlines()]
        assert records == [existing, result.vectors[0].to_dict()]
        rebuilt = HistoryResult.from_dict(json.loads(sidecar.read_text()))
        assert rebuilt == result

    def test_output_writes_canonical_ndjson(self, monkeypatch, tmp_path, capsys) -> None:
        result = self._result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        path = tmp_path / "history.jsonl"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--output",
                str(path),
            ]
        )

        assert exit_code == 0
        assert f"history -> {path}" in capsys.readouterr().out
        records = [json.loads(line) for line in path.read_text().splitlines()]
        assert records == [result.vectors[0].to_dict()]

    def test_extended_output_writes_extended_ndjson(self, monkeypatch, tmp_path, capsys) -> None:
        from ticker_news_signals.models import HistoryResult, SignalVector

        result = self._result()
        vector = SignalVector(
            ticker="ETH_USD",
            timestamp="2026-01-01T00:00:00Z",
            sentiment_score=0.25,
            article_count=2,
            source_count=3,
            sentiment_std=0.1,
            scorer_std=0.05,
            sources=("a", "b", "c"),
            top_headlines=("ETH rallies",),
            published_at="2026-01-01T12:00:00Z",
        )
        result = HistoryResult(
            ticker=result.ticker,
            query=result.query,
            granularity=result.granularity,
            start=result.start,
            end=result.end,
            vectors=(vector,),
            generated_at=result.generated_at,
            resolved_symbol=result.resolved_symbol,
            resolved_name=result.resolved_name,
        )
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        path = tmp_path / "history.jsonl"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--extended",
                "--output",
                str(path),
            ]
        )

        assert exit_code == 0
        records = [json.loads(line) for line in path.read_text().splitlines()]
        assert records == [vector.to_record()]
        assert records[0]["source_count"] == 3
        assert records[0]["sentiment_std"] == 0.1
        assert records[0]["scorer_std"] == 0.05
        assert records[0]["published_at"] == "2026-01-01T12:00:00Z"

    def test_extended_stdout_is_parsed(self) -> None:
        args = _build_parser().parse_args(
            [
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--extended",
            ]
        )
        assert args.extended is True

    def test_sentiment_flag_configures_history_backend(self, monkeypatch, capsys) -> None:
        result = self._result()
        seen = {}

        def _fetch(*args, **kwargs):
            seen["config"] = kwargs["config"]
            return result

        monkeypatch.setattr("ticker_news_signals.history.fetch_history", _fetch)

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--sentiment",
                "lexicon",
            ]
        )

        assert exit_code == 0
        assert seen["config"].sentiment_backend == "lexicon"
        capsys.readouterr()

    def test_json_output_writes_history_envelope(self, monkeypatch, tmp_path) -> None:
        result = self._result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)
        path = tmp_path / "history.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--json",
                "--output",
                str(path),
            ]
        )

        assert exit_code == 0
        payload = json.loads(path.read_text())
        assert payload["history"][0]["ticker"] == "ETH_USD"
        assert payload["schema"]

    def test_markdown_flag_parses(self) -> None:
        args = _build_parser().parse_args(
            [
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--markdown",
            ]
        )
        assert args.markdown is True

    def test_markdown_output_renders_table(self, monkeypatch, capsys) -> None:
        result = self._result()
        monkeypatch.setattr("ticker_news_signals.history.fetch_history", lambda *a, **k: result)

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--markdown",
            ]
        )

        assert exit_code == 0
        out = capsys.readouterr().out
        assert out.startswith("# Ethereum — historical signals")
        assert "| bucket (UTC) | sentiment | spread | n | src |" in out
        assert "| 2026-01-01T00:00:00Z | +0.250 |" in out

    def test_sources_flag_accepts_history_provider(self, monkeypatch, capsys) -> None:
        from ticker_news_signals.providers.wayback import WaybackProvider

        result = self._result()
        seen = {}

        def _fetch(*args, **kwargs):
            seen["providers"] = kwargs["providers"]
            return result

        monkeypatch.setattr("ticker_news_signals.history.fetch_history", _fetch)

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--sources",
                "wayback",
            ]
        )

        assert exit_code == 0
        assert seen["providers"] == (WaybackProvider,)
        capsys.readouterr()

    def test_append_with_json_is_rejected(self, tmp_path, capsys) -> None:
        path = tmp_path / "history.json"

        exit_code = cli.main(
            [
                "--no-log-file",
                "history",
                "--ticker",
                "ETH",
                "--from",
                "2026-01-01",
                "--to",
                "2026-01-02",
                "--json",
                "--output",
                str(path),
                "--append",
            ]
        )

        assert exit_code == 1
        assert "--append" in capsys.readouterr().err
        assert not path.exists()


class TestResolveCommand:
    def test_prints_resolved_symbol_name_and_terms(self, capsys) -> None:
        exit_code = cli.main(["--no-log-file", "resolve", "--ticker", "ETH/USD"])
        assert exit_code == 0
        out = capsys.readouterr().out
        assert "ETH_USD" in out
        assert "Ethereum" in out
        assert "ethereum" in out

    def test_json_lists_resolved_tickers(self, capsys) -> None:
        exit_code = cli.main(["--no-log-file", "resolve", "--ticker", "eth-usd,UNKNOWN", "--json"])
        assert exit_code == 0
        payload = json.loads(capsys.readouterr().out)
        eth, unknown = payload["tickers"]
        assert eth == {
            "query": "eth-usd",
            "ticker": "ETH_USD",
            "base": "ETH",
            "name": "Ethereum",
            "search_query": "Ethereum",
            "terms": ["eth", "ethereum", "ether"],
        }
        assert unknown["ticker"] == "UNKNOWN"
        assert unknown["name"] is None
        assert unknown["terms"] == ["unknown"]

    def test_empty_ticker_is_rejected(self, capsys) -> None:
        exit_code = cli.main(["--no-log-file", "resolve", "--ticker", " , "])
        assert exit_code == 1
        assert "--ticker" in capsys.readouterr().err


class TestVersion:
    def test_version_prints(self, capsys) -> None:
        from ticker_news_signals import __version__

        assert cli.main(["--no-log-file", "version"]) == 0
        assert __version__ in capsys.readouterr().out

    def test_error_output_redacts_secrets(self, monkeypatch, capsys) -> None:
        from types import SimpleNamespace

        import ticker_news_signals.logging_config as logging_config

        class _Parser:
            def parse_args(self, _argv):
                def _fail(_args):
                    raise RuntimeError("boom: https://api.example/?auth_token=SECRET123")

                return SimpleNamespace(verbose=False, no_log_file=True, log_file=None, func=_fail)

        monkeypatch.setattr(logging_config, "setup_logging", lambda **_kwargs: None)
        monkeypatch.setattr(cli, "_build_parser", lambda: _Parser())
        assert cli.main(["sources"]) == 1
        err = capsys.readouterr().err
        assert "SECRET123" not in err
        assert "[REDACTED]" in err


class TestSocialFlags:
    def test_social_flags_parse(self) -> None:
        args = _build_parser().parse_args(
            ["pull", "--ticker", "BTC", "--social", "--social-sources", "bluesky,mastodon"]
        )
        assert args.social is True
        assert args.social_sources == "bluesky,mastodon"

    def test_social_flags_feed_config(self) -> None:
        args = _build_parser().parse_args(
            ["pull", "--ticker", "BTC", "--social", "--social-sources", "bluesky"]
        )
        config = cli._config_from_args(args)
        assert config.social_enabled is True
        assert config.social_sources == ("bluesky",)

    def test_records_carry_channel_when_social(self) -> None:
        from ticker_news_signals.models import DataQuality, SignalResult, SignalVector

        result = SignalResult(
            ticker="BTC_USD",
            vectors=[
                SignalVector(
                    ticker="BTC_USD",
                    timestamp="2026-11-29T09:00:00Z",
                    sentiment_score=0.1,
                    article_count=1,
                )
            ],
            data_quality=DataQuality(),
            generated_at=datetime.now(UTC),
            social_vectors=[
                SignalVector(
                    ticker="BTC_USD",
                    timestamp="2026-11-29T09:00:00Z",
                    sentiment_score=0.2,
                    article_count=3,
                    channel="social",
                )
            ],
        )
        records = cli._records([result], extended=False, social=True)
        assert [r["channel"] for r in records] == ["news", "social"]
        assert cli._records([result], extended=False, social=False) == [
            {
                "ticker": "BTC_USD",
                "timestamp": "2026-11-29T09:00:00Z",
                "sentiment_score": 0.1,
                "article_count": 1,
                "novelty_flag": False,
            }
        ]
