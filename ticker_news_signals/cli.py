"""CLI entry point for ticker-news-signals.

This module lives inside the package so setuptools can register it as a
console_scripts entry point (see pyproject.toml).  The repo-root cli.py
just delegates here, so `python cli.py ...` and `ticker-news-signals ...`
behave identically.

Usage (from the dev shell):

    python cli.py pull --ticker ETH/USD --output signals.jsonl --append
    python cli.py pull --ticker ETH/USD --quality-out quality.json
    python cli.py pull --ticker ETH/USD --report
    python cli.py pull --ticker BTC/USD,ETH/USD --metrics
    python cli.py history --ticker ETH --from 2026-01-01 --to 2026-01-07 --granularity day
    python cli.py sources
    python cli.py cache stats

``pull`` fetches news for ``--ticker`` from every available source, scores
sentiment, and writes one JSON signal vector per line (NDJSON) to ``--output``
or stdout.  ``--json`` switches to a pretty self-describing envelope and
``--report`` / ``--markdown`` / ``--metrics`` select human or pipeline output.

``history`` reconstructs *historical* per-ticker signal vectors for a past
window from archived news (the Wayback Machine's captured RSS feeds).  It
reuses the same scoring, reconciliation and coverage machinery as ``pull`` and
reports per-source coverage so a sparse archive is visible rather than silent.

``--output`` is REPLACED by each pull unless ``--append`` is given, in which
case the pull's records are added to whatever the file already holds.  A
timer wants ``--append``: the default lookback is one hour, so a replace-mode
timer leaves the file one hour deep forever.  Replacing a file that already
holds records prints a warning on stderr.
"""

from __future__ import annotations

import argparse
import json as _json
import sys

from ticker_news_signals import __version__
from ticker_news_signals.redaction import redact_sensitive


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ticker-news-signals",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="enable debug logging (both console and file)",
    )
    parser.add_argument(
        "--log-file",
        default=None,
        help=(
            "path to the JSON log file (default: "
            "$XDG_STATE_HOME/ticker-news-signals/logs/ticker-news-signals.log)"
        ),
    )
    parser.add_argument(
        "--no-log-file",
        action="store_true",
        help="disable file logging entirely",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("pull", help="fetch signals for one or more tickers and write JSONL")
    p.add_argument(
        "--ticker",
        required=True,
        help="market or symbol, e.g. ETH/USD (comma-separate for several)",
    )
    p.add_argument("--output", default=None, help="output file path (default: stdout)")
    p.add_argument(
        "--lookback-hours",
        type=int,
        default=None,
        help="hours to look back (default: TNS_LOOKBACK_HOURS or 1)",
    )
    p.add_argument(
        "--max-results",
        type=int,
        default=None,
        help="per-source result ceiling (default: TNS_MAX_RESULTS or 100)",
    )
    p.add_argument(
        "--append",
        action="store_true",
        help=(
            "append to --output instead of replacing it. Default is OFF, so "
            "an existing caller keeps today's replace behaviour; a timer that "
            "wants a growing log MUST pass it, because an hourly pull with "
            "--lookback-hours 1 leaves the file one hour deep otherwise."
        ),
    )
    p.add_argument(
        "--sources",
        default=None,
        help="comma-separated source names to use (default: all available). See `sources`.",
    )
    p.add_argument(
        "--social",
        action="store_true",
        help=(
            "also fetch the social-media channel (Bluesky/Mastodon by default). "
            "Adds social_signals + social_posts to the --json envelope; canonical "
            "NDJSON stays news-only."
        ),
    )
    p.add_argument(
        "--social-sources",
        default=None,
        help="comma-separated social provider names (default: all available).",
    )
    p.add_argument(
        "--sentiment",
        default=None,
        help="sentiment backend: vader (default) or lexicon",
    )
    p.add_argument("--no-cache", action="store_true", help="disable the response cache")
    p.add_argument(
        "--extended",
        action="store_true",
        help=(
            "emit extended JSONL records (adds source_count, sentiment_std, sources, top_headlines)"
        ),
    )
    p.add_argument(
        "--json", action="store_true", help="pretty JSON result envelope instead of JSONL"
    )
    p.add_argument("--report", action="store_true", help="human-readable report")
    p.add_argument("--markdown", action="store_true", help="report as a fenced markdown block")
    p.add_argument(
        "--metrics",
        action="store_true",
        help="one flat JSON metrics row per ticker (pipeline friendly)",
    )
    p.add_argument(
        "--csv",
        action="store_true",
        help="flat metrics rows as CSV (implies --metrics; pipeline friendly)",
    )
    p.add_argument(
        "--show-errors",
        action="store_true",
        help="print tolerated errors, throttles, skips and missing fields to stderr",
    )
    p.add_argument(
        "--quality-out",
        dest="quality_out",
        default=None,
        metavar="PATH",
        help=(
            "write the full result/quality JSON sidecar alongside NDJSON output "
            "(rewritten per run, even with --append)"
        ),
    )
    p.set_defaults(func=cmd_pull)

    p = sub.add_parser("sources", help="list configured news sources and their availability")
    p.add_argument(
        "--json",
        action="store_true",
        help="emit provider availability as a JSON document instead of a table",
    )
    p.set_defaults(func=cmd_sources)

    p = sub.add_parser(
        "history",
        help="reconstruct historical signal vectors from archived news (Wayback)",
    )
    p.add_argument(
        "--ticker",
        required=True,
        help="market or symbol, e.g. ETH/USD (comma-separate for several)",
    )
    p.add_argument(
        "--granularity",
        default="day",
        choices=["hour", "day"],
        help="bucket size for the reconstructed vectors (default: day)",
    )
    p.add_argument(
        "--from",
        dest="start",
        required=True,
        help="inclusive start date, e.g. 2026-01-01 (or ISO datetime)",
    )
    p.add_argument(
        "--to",
        dest="end",
        required=True,
        help="inclusive end date, e.g. 2026-01-07 (or ISO datetime)",
    )
    p.add_argument(
        "--sources",
        default=None,
        help="comma-separated history source names (default: all available). See `sources`.",
    )
    p.add_argument("--output", default=None, help="output file path (default: stdout)")
    p.add_argument(
        "--quality-out",
        "--coverage-out",
        "--quality",
        dest="quality_out",
        default=None,
        metavar="PATH",
        help=(
            "write coverage/data_quality JSON sidecar alongside NDJSON output "
            "(the sidecar is rewritten per run, even with --append)"
        ),
    )
    p.add_argument(
        "--sentiment",
        default=None,
        help="sentiment backend: vader (default), lexicon or ensemble",
    )
    p.add_argument(
        "--append",
        action="store_true",
        help="append to --output (NDJSON only) instead of replacing it",
    )
    p.add_argument("--no-cache", action="store_true", help="disable the response cache")
    p.add_argument(
        "--extended",
        action="store_true",
        help=(
            "emit extended JSONL records (adds source_count, sentiment_std, sources, "
            "top_headlines, and history published_at)"
        ),
    )
    p.add_argument(
        "--json", action="store_true", help="pretty JSON result envelope instead of JSONL"
    )
    p.add_argument("--report", action="store_true", help="human-readable report")
    p.add_argument("--markdown", action="store_true", help="report as a markdown block")
    p.add_argument(
        "--show-errors",
        action="store_true",
        help="print tolerated errors, throttles, skips and missing fields to stderr",
    )
    p.set_defaults(func=cmd_history)

    p = sub.add_parser("cache", help="inspect or maintain the disk (SQLite) cache")
    p.add_argument(
        "action",
        nargs="?",
        default="stats",
        choices=["stats", "prune", "clear", "vacuum"],
        help="what to do (default: stats)",
    )
    p.add_argument(
        "file",
        nargs="?",
        default=None,
        help="cache file (default: --path or TNS_CACHE_PATH env)",
    )
    p.add_argument("--path", default=None, help="cache file (default: TNS_CACHE_PATH env)")
    p.set_defaults(func=cmd_cache)

    p = sub.add_parser("resolve", help="show how tickers resolve to symbols, names and match terms")
    p.add_argument(
        "--ticker",
        required=True,
        help="ticker to resolve, e.g. ETH/USD (comma-separate for several)",
    )
    p.add_argument("--json", action="store_true", help="emit resolved tickers as a JSON document")
    p.set_defaults(func=cmd_resolve)

    p = sub.add_parser("version", help="print the package version")
    p.set_defaults(func=cmd_version)

    return parser


def _emit_json(payload: object, pretty: bool = False) -> None:
    if pretty:
        print(_json.dumps(payload, indent=2, ensure_ascii=False, sort_keys=True))
    else:
        print(_json.dumps(payload, ensure_ascii=False, sort_keys=True))


# --------------------------------------------------------------------------- commands


def _csv_items(value: str | None) -> tuple[str, ...]:
    """Split a comma-separated CLI value into non-empty, stripped items."""
    if not value:
        return ()
    return tuple(item.strip() for item in value.split(",") if item.strip())


def _config_from_args(args: argparse.Namespace):
    from ticker_news_signals.config import Config

    config = Config.from_env()
    overrides: dict[str, object] = {}
    if args.no_cache:
        overrides["cache_enabled"] = False
    if getattr(args, "sources", None):
        overrides["sources"] = _csv_items(args.sources)
    if getattr(args, "max_results", None) is not None:
        overrides["max_results"] = args.max_results
    if getattr(args, "social", False):
        overrides["social_enabled"] = True
    if getattr(args, "social_sources", None):
        overrides["social_sources"] = _csv_items(args.social_sources)
    if getattr(args, "sentiment", None):
        overrides["sentiment_backend"] = args.sentiment
    return config.with_overrides(**overrides)


def _tickers(args: argparse.Namespace) -> list[str]:
    return list(_csv_items(args.ticker))


def cmd_pull(args: argparse.Namespace) -> None:
    if args.append and args.json:
        raise ValueError("--append is not supported with --json; --json writes a single envelope")

    from ticker_news_signals.pipeline import fetch_result
    from ticker_news_signals.render import (
        flat_metrics,
        metrics_csv,
        quality_block,
        render_markdown,
        render_report,
    )

    config = _config_from_args(args)
    lookback_hours = (
        args.lookback_hours if args.lookback_hours is not None else config.lookback_hours
    )
    tickers = _tickers(args)
    if not tickers:
        raise ValueError("--ticker must name at least one ticker")
    results = [
        fetch_result(ticker, lookback_hours=lookback_hours, config=config) for ticker in tickers
    ]

    if args.show_errors:
        for result in results:
            print(f"# {result.ticker}", file=sys.stderr)
            print(quality_block(result), file=sys.stderr)

    if args.quality_out:
        from ticker_news_signals.export import write_json

        sidecar = write_json(_quality_payload(results), args.quality_out)
        print(
            f"quality -> {sidecar}",
            file=sys.stderr if not args.output else sys.stdout,
        )

    if args.output:
        from ticker_news_signals.export import write_json, write_jsonl

        if args.json:
            payload = _envelope(results)
            path = write_json(payload, args.output)
            label = "signals"
        elif args.csv:
            from pathlib import Path

            from ticker_news_signals.export import _existing_records

            path = Path(args.output)
            dropped, ends_clean = _existing_records(path)
            include_header = not (args.append and dropped)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a" if args.append else "w", encoding="utf-8") as handle:
                if args.append and dropped and not ends_clean:
                    handle.write("\n")
                handle.write(metrics_csv(results, include_header=include_header))
            if dropped and not args.append:
                print(
                    f"warning: {path} already held {dropped} record(s); this pull "
                    f"REPLACED them with {len(results)} record(s). Pass --append to "
                    f"keep the history.",
                    file=sys.stderr,
                )
            label = "metrics"
        elif args.metrics:
            rows = [flat_metrics(result) for result in results]
            path = write_jsonl(args.output, rows, append=args.append)
            label = "metrics"
        else:
            records = _records(results, extended=args.extended, social=args.social)
            path = write_jsonl(args.output, records, append=args.append)
            label = "signals"
        print(f"{label} -> {path}")
        return

    if args.report:
        print("\n\n".join(render_report(result) for result in results))
    elif args.markdown:
        print("\n\n".join(render_markdown(result) for result in results))
    elif args.csv:
        sys.stdout.write(metrics_csv(results))
    elif args.metrics:
        for result in results:
            _emit_json(flat_metrics(result), pretty=False)
    elif args.json:
        _emit_json(_envelope(results), pretty=True)
    else:
        for result in results:
            if not result.vectors:
                print(f"no signals in window for {result.ticker}", file=sys.stderr)
            for record in _records([result], extended=args.extended, social=args.social):
                _emit_json(record, pretty=False)


def _envelope_for(key: str, results: list) -> dict:
    from ticker_news_signals.export import SCHEMA_VERSION
    from ticker_news_signals.utils import now_utc

    return {
        "schema": SCHEMA_VERSION,
        "exported_at": now_utc().isoformat(),
        key: [r.to_dict() for r in results],
    }


def _envelope(results: list) -> dict:
    """A self-describing pretty envelope for one or more results."""
    return _envelope_for("results", results)


def _history_envelope(results: list) -> dict:
    """A self-describing pretty envelope for one or more history results."""
    return _envelope_for("history", results)


def _quality_payload(results: list) -> dict:
    """The sidecar document: a bare SignalResult for one ticker, else an envelope."""
    if len(results) == 1:
        return results[0].to_dict()
    return _envelope(results)


def _history_quality_payload(results: list) -> dict:
    """The sidecar document: a bare HistoryResult shape for one ticker.

    Several tickers use the same ``history`` envelope as ``--json``, with each
    entry still a full ``HistoryResult.to_dict()`` shape.
    """
    if len(results) == 1:
        return results[0].to_dict()
    return _history_envelope(results)


def _records(results: list, *, extended: bool, social: bool = False) -> list[dict]:
    """Flatten results into NDJSON records.

    Without ``social`` the canonical five-field news records are emitted unless
    ``--extended`` asks for more. With ``--social`` both channels are emitted as
    extended records so their ``channel`` field keeps them distinguishable;
    a canonical mixed stream would be ambiguous.
    """
    records: list[dict] = []
    for result in results:
        for vector in result.vectors:
            records.append(vector.to_record() if (extended or social) else vector.to_dict())
        if social:
            for vector in result.social_vectors:
                records.append(vector.to_record())
    return records


def _parse_iso(value: str):
    from ticker_news_signals.utils import iso_to_dt

    try:
        return iso_to_dt(value.strip())
    except ValueError as exc:
        raise ValueError(f"cannot parse date {value!r} (use YYYY-MM-DD or ISO datetime)") from exc


def cmd_history(args: argparse.Namespace) -> None:
    if args.append and args.json:
        raise ValueError("--append is not supported with --json; --json writes a single envelope")

    from ticker_news_signals.capabilities import Capability
    from ticker_news_signals.history import HISTORY_PROVIDERS, fetch_history
    from ticker_news_signals.providers import registry
    from ticker_news_signals.render import (
        quality_block,
        render_history_markdown,
        render_history_report,
    )

    config = _config_from_args(args)
    if args.sources:
        wanted = _csv_items(args.sources)
        known = {
            cls.name: cls
            for cls in (*registry(), *HISTORY_PROVIDERS)
            if Capability.HISTORY in cls.supports
        }
        try:
            providers = tuple(known[name] for name in wanted)
        except KeyError as exc:
            print(
                f"error: unknown history source {exc.args[0]!r}; known: {sorted(known)}",
                file=sys.stderr,
            )
            raise SystemExit(1) from exc
    else:
        providers = HISTORY_PROVIDERS

    start = _parse_iso(args.start)
    end = _parse_iso(args.end)
    if start > end:
        print("error: --from must be <= --to", file=sys.stderr)
        raise SystemExit(1)

    tickers = list(_csv_items(args.ticker))
    if not tickers:
        raise ValueError("--ticker must name at least one ticker")
    results = [
        fetch_history(
            ticker,
            granularity=args.granularity,
            start=start,
            end=end,
            config=config,
            providers=providers,
        )
        for ticker in tickers
    ]

    if args.show_errors:
        for result in results:
            print(f"# {result.ticker}", file=sys.stderr)
            print(quality_block(result), file=sys.stderr)

    if args.quality_out:
        from ticker_news_signals.export import write_json

        sidecar = write_json(_history_quality_payload(results), args.quality_out)
        print(
            f"quality -> {sidecar}",
            file=sys.stderr if not args.output else sys.stdout,
        )

    if args.output:
        from ticker_news_signals.export import write_json, write_jsonl

        if args.json:
            path = write_json(_history_envelope(results), args.output)
        else:
            records = [
                vector.to_record() if args.extended else vector.to_dict()
                for result in results
                for vector in result.vectors
            ]
            path = write_jsonl(args.output, records, append=args.append)
        print(f"history -> {path}")
        return

    if args.report:
        print("\n\n".join(render_history_report(result) for result in results))
    elif args.markdown:
        print("\n\n".join(render_history_markdown(result) for result in results))
    elif args.json:
        _emit_json(_history_envelope(results), pretty=True)
    else:
        # canonical NDJSON: one vector per line (same schema as `pull`)
        for result in results:
            for vector in result.vectors:
                record = vector.to_record() if args.extended else vector.to_dict()
                _emit_json(record, pretty=False)


def _sources_payload(config) -> dict:
    from ticker_news_signals.history import HISTORY_PROVIDERS
    from ticker_news_signals.providers import registry

    rows = []
    for cls in (*registry(), *HISTORY_PROVIDERS):
        ok, reason = cls.available(config)
        rows.append(
            {
                "name": cls.name,
                "available": ok,
                "reason": reason,
                "rpm": cls.rate_limit_rpm(config),
                "capabilities": sorted(str(c) for c in cls.supports),
            }
        )
    return {
        "sources": rows,
        "selected": list(config.sources),
        "rss_feeds": [f.name for f in config.rss_feeds],
    }


def cmd_sources(args: argparse.Namespace) -> None:
    from ticker_news_signals.config import Config

    config = Config.from_env()
    payload = _sources_payload(config)
    if args.json:
        _emit_json(payload, pretty=True)
        return

    print(f"{'source':<14} {'available':<10} {'rpm':<5} capabilities")
    print("-" * 60)
    for row in payload["sources"]:
        status = "yes" if row["available"] else "no"
        caps = ",".join(row["capabilities"])
        print(f"{row['name']:<14} {status:<10} {row['rpm']:<5} {caps}")
        if not row["available"]:
            print(f"{'':<14} reason: {row['reason']}")
    print()
    print(f"selected: {', '.join(payload['selected']) if payload['selected'] else 'all available'}")
    if payload["rss_feeds"]:
        print(f"rss feeds: {', '.join(payload['rss_feeds'])}")


def cmd_cache(args: argparse.Namespace) -> None:
    from pathlib import Path

    from ticker_news_signals.cache import SQLiteCache
    from ticker_news_signals.config import Config

    config = Config.from_env()
    if args.path and args.file:
        raise ValueError("specify the cache path either positionally or with --path, not both")
    raw = args.file or args.path or (str(config.cache_path) if config.cache_path else None)
    path = Path(raw) if raw else Path("ticker_news_signals_cache.sqlite3")
    cache = SQLiteCache(path)
    try:
        if args.action == "clear":
            cache.clear()
            print(f"cleared {path}")
        elif args.action == "vacuum":
            cache.vacuum()
            print(f"vacuumed {path}")
        else:
            if args.action == "prune":
                cache.prune()
            stats = cache.stats()
            print(
                f"{stats['entries']} entries, {stats['bytes'] / 1024:.1f} KiB "
                f"(max {stats['max_entries']} / {stats['max_bytes'] / (1024 * 1024):.1f} MiB) "
                f"at {path}"
            )
    finally:
        cache.close()


def cmd_resolve(args: argparse.Namespace) -> None:
    from ticker_news_signals.render import table
    from ticker_news_signals.resolve import resolve_ticker

    tickers = _tickers(args)
    if not tickers:
        raise ValueError("--ticker must name at least one ticker")
    resolved = [resolve_ticker(ticker) for ticker in tickers]
    if args.json:
        _emit_json(
            {
                "tickers": [
                    {
                        "query": item.query,
                        "ticker": item.symbol,
                        "base": item.base,
                        "name": item.name,
                        "search_query": item.search_query,
                        "terms": list(item.terms),
                    }
                    for item in resolved
                ]
            },
            pretty=True,
        )
        return
    rows = [
        [item.query, item.symbol, item.base, item.name or "-", ", ".join(item.terms)]
        for item in resolved
    ]
    print(table(["query", "ticker", "base", "name", "terms"], rows))


def cmd_version(args: argparse.Namespace) -> None:
    print(f"ticker-news-signals {__version__}")


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    # -- Logging setup (precedence: CLI flag > env var > default) ----------
    from ticker_news_signals.logging_config import _xdg_state_dir, setup_logging

    log_level = "DEBUG" if args.verbose else "WARNING"
    file_level = "DEBUG" if args.verbose else "INFO"

    if args.no_log_file:
        log_file = None
    elif args.log_file is not None:
        log_file = args.log_file
    else:
        log_file = str(_xdg_state_dir() / "ticker-news-signals.log")

    # -- Run the command ---------------------------------------------------
    try:
        setup_logging(
            level=log_level,
            log_file=log_file,
            file_level=file_level,
            console=True,
        )
        args.func(args)
    except Exception as exc:  # surface friendly errors
        print(f"error: {redact_sensitive(str(exc))}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
