"""Daily target-only Apple Simulation charts across configured markets."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
from importlib.resources import files
import json
import os
from pathlib import Path
from urllib.error import HTTPError, URLError
from uuid import uuid4

from .apple import CHARTS, GENRES, MARKETS, SOURCE, feed_url, fetch_json, parse_entries, write_csv

COMMON_FIELDS = (
    "run_id", "snapshot_id", "retrieved_at_utc", "country", "store", "roster_version",
    "feed_type", "genre", "genre_id", "requested_depth", "coverage_depth",
    "chart_status", "http_status", "error", "source", "source_url",
    "feed_updated_at", "feed_fields", "entry_fields",
)
RANK_FIELDS = COMMON_FIELDS + (
    "game_id", "title", "app_id", "canonical_app_id", "observed_title", "rank",
    "status", "store_url", "mapping_status", "mapping_source_url", "mapping_note",
    "status_reason",
)
STATUS_FIELDS = COMMON_FIELDS + ("source_count", "chart_complete", "target_count", "unresolved_game_ids")
CONFIG_NAME = "apple_simulation.json"


def _valid_app_id(value):
    return isinstance(value, str) and value.isascii() and value.isdigit() and int(value) > 0


def market_listing(game, country):
    overrides = game.get("market_app_ids", {})
    if country in overrides:
        app_id = overrides[country]
        return app_id, "market-override" if app_id is not None else "unresolved"
    return game["app_id"], "default"


def validate_config(config):
    if not isinstance(config, dict):
        raise ValueError("Simulation config must be an object")
    depth = config.get("requested_depth")
    if type(depth) is not int or not 1 <= depth <= 100:
        raise ValueError("requested_depth must be an integer from 1 to 100")
    if config.get("genre") != "simulation" or config.get("genre_id") != GENRES["simulation"]:
        raise ValueError("Simulation roster must use Apple genre 7015")
    if config.get("charts") != ["top-free", "top-grossing"]:
        raise ValueError("Simulation roster must configure Top Free and Top Grossing")
    games = config.get("games")
    if not isinstance(games, list) or not games:
        raise ValueError("Simulation roster requires games")
    seen = set()
    by_market_id = {market: set() for market in MARKETS}
    union = set()
    for game in games:
        if not isinstance(game, dict):
            raise ValueError("Invalid game target")
        game_id = game.get("game_id")
        if not isinstance(game_id, str) or not game_id.strip() or game_id in seen:
            raise ValueError("game_id values must be nonempty and unique")
        seen.add(game_id)
        if not _valid_app_id(game.get("app_id")):
            raise ValueError(f"Invalid canonical App Store ID for {game_id}")
        if not isinstance(game.get("title"), str) or not game["title"].strip():
            raise ValueError(f"Missing title for {game_id}")
        markets = game.get("markets")
        if (not isinstance(markets, list) or not markets or len(markets) != len(set(markets))
                or any(country not in MARKETS for country in markets)):
            raise ValueError(f"Invalid market list for {game_id}")
        union.update(markets)
        overrides = game.get("market_app_ids", {})
        if not isinstance(overrides, dict) or any(c not in markets for c in overrides):
            raise ValueError(f"Market App ID overrides outside configured markets for {game_id}")
        if any(v is not None and not _valid_app_id(v) for v in overrides.values()):
            raise ValueError(f"Invalid regional App ID for {game_id}")
        for country in markets:
            app_id = overrides[country] if country in overrides else game["app_id"]
            if app_id is not None:
                if app_id in by_market_id[country]:
                    raise ValueError(f"Duplicate target App ID {app_id} in {country}")
                by_market_id[country].add(app_id)
        for field in ("market_mapping_sources", "market_mapping_notes"):
            values = game.get(field, {})
            if not isinstance(values, dict) or any(c not in markets for c in values):
                raise ValueError(f"Invalid {field} for {game_id}")
            if any(not isinstance(v, str) or not v.strip() for v in values.values()):
                raise ValueError(f"Blank {field} value for {game_id}")
    return tuple(m for m in MARKETS if m in union)


def load_config(path: Path | None = None):
    source = path if path is not None else files(__package__).joinpath(CONFIG_NAME)
    config = json.loads(source.read_text(encoding="utf-8"))
    validate_config(config)
    return config


def collect(config=None, *, fetch=None, clock=None, run_id=None):
    config = load_config() if config is None else config
    markets = validate_config(config)
    fetch = fetch_json if fetch is None else fetch
    clock = (lambda: datetime.now(timezone.utc)) if clock is None else clock
    run_id = run_id or uuid4().hex
    depth = config["requested_depth"]
    rows, statuses = [], []
    for country in markets:
        targets = [g for g in config["games"] if country in g["markets"]]
        for chart_type in config["charts"]:
            url = feed_url(country, "simulation", depth, chart_type)
            http_status, entries, error = None, [], ""
            meta = {"feed_updated_at": "", "feed_fields": "", "entry_fields": ""}
            chart_status = "error"
            try:
                payload, http_status = fetch(url)
                if not isinstance(http_status, int) or not 200 <= http_status < 300:
                    raise ValueError(f"Unexpected HTTP status: {http_status}")
                entries, meta = parse_entries(payload, depth, chart_type)
                if any(not e["app_id"].isascii() or not e["app_id"].isdigit() for e in entries):
                    raise ValueError("Non-numeric app ID in chart")
                chart_status = "complete" if len(entries) == depth else "partial" if entries else "empty"
            except HTTPError as exc:
                http_status, error = exc.code, f"HTTPError: HTTP {exc.code}"
            except (ValueError, KeyError, TypeError, AttributeError, URLError, OSError, TimeoutError) as exc:
                error = f"{type(exc).__name__}: {exc}"
            stamp = clock().astimezone(timezone.utc).isoformat()
            common = {
                "run_id": run_id, "snapshot_id": uuid4().hex, "retrieved_at_utc": stamp,
                "country": country, "store": "ios",
                "roster_version": config["roster_version"],
                "feed_type": CHARTS[chart_type], "genre": "simulation", "genre_id": GENRES["simulation"],
                "requested_depth": depth, "coverage_depth": len(entries), "chart_status": chart_status,
                "http_status": http_status, "error": error, "source": SOURCE, "source_url": url, **meta,
            }
            unresolved = [g["game_id"] for g in targets if market_listing(g, country)[0] is None]
            statuses.append({
                **common, "source_count": len(entries), "chart_complete": chart_status == "complete",
                "target_count": len(targets), "unresolved_game_ids": ";".join(unresolved),
            })
            by_id = {e["app_id"]: e for e in entries}
            for game in targets:
                app_id, mapping_status = market_listing(game, country)
                entry = by_id.get(app_id) if app_id is not None else None
                if chart_status == "error":
                    state, reason = "error", "chart_retrieval_or_validation_failed"
                elif app_id is None:
                    state, reason = "unknown", "unresolved_market_listing"
                elif entry:
                    state, reason = "ranked", "observed_app_id"
                elif chart_status == "complete":
                    state, reason = "outside-chart", "absent_from_complete_requested_chart"
                else:
                    state, reason = "unknown", "incomplete_chart"
                reference = game.get("market_mapping_sources", {}).get(country, "")
                if not reference and app_id is not None:
                    reference = f"https://apps.apple.com/{country.lower()}/app/id{app_id}"
                rows.append({
                    **common, "game_id": game["game_id"], "title": game["title"],
                    "app_id": app_id, "canonical_app_id": game["app_id"],
                    "observed_title": entry["title"] if entry else "",
                    "rank": entry["position"] if entry else None, "status": state,
                    "store_url": entry["store_url"] if entry else "",
                    "mapping_status": mapping_status, "mapping_source_url": reference,
                    "mapping_note": game.get("market_mapping_notes", {}).get(country, ""),
                    "status_reason": reason,
                })
    return rows, statuses


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    parser.add_argument("--output", type=Path, default=Path("data/apple-simulation"))
    args = parser.parse_args(argv)
    github_id = os.environ.get("GITHUB_RUN_ID")
    run_id = (f"simulation-{github_id}-{os.environ.get('GITHUB_RUN_ATTEMPT', '1')}"
              if github_id else uuid4().hex)
    rows, statuses = collect(load_config(args.config), run_id=run_id)
    write_csv(args.output / "apple_simulation_rankings.csv", rows, RANK_FIELDS)
    write_csv(args.output / "apple_simulation_chart_statuses.csv", statuses, STATUS_FIELDS)
    report = {
        "run_id": run_id, "ranking_rows": len(rows), "chart_rows": len(statuses),
        "chart_statuses": {state: sum(s["chart_status"] == state for s in statuses)
                           for state in ("complete", "partial", "empty", "error")},
        "game_statuses": {state: sum(r["status"] == state for r in rows)
                          for state in ("ranked", "outside-chart", "unknown", "error")},
        "markets": sorted({r["country"] for r in rows}),
        "output_directory": str(args.output),
    }
    print(json.dumps(report, ensure_ascii=False))
    return int(any(s["chart_status"] == "error" for s in statuses))


if __name__ == "__main__":
    raise SystemExit(main())
