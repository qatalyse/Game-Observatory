"""Validate and publish target-only Simulation snapshots to a separate workbook."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
import json
import os
from pathlib import Path
import re
from urllib.parse import quote
from zoneinfo import ZoneInfo

from . import apple_sheets as shared
from .apple import CHARTS, MARKETS
from .apple_simulation import COMMON_FIELDS, RANK_FIELDS, STATUS_FIELDS, load_config, market_listing, validate_config

RANK_TAB = "SimulationRankHistory"
STATUS_TAB = "SimulationChartStatuses"
RANK_HEADERS = ("collection_date", "publication_key", "record_key") + RANK_FIELDS
STATUS_HEADERS = ("collection_date", "publication_key", "record_key") + STATUS_FIELDS
NUMERIC_FIELDS = {"rank", "genre_id", "requested_depth", "coverage_depth", "source_count", "http_status", "target_count"}
MARKER_KEY = "game_observatory.apple.simulation.daily.v1"


def read_csv(path: Path, headers: tuple[str, ...]):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames != list(headers):
            raise ValueError(f"Unexpected CSV schema in {path.name}")
        rows = list(reader)
    if any(set(row) != set(headers) or any(v is None for v in row.values()) for row in rows):
        raise ValueError(f"Malformed CSV row in {path.name}")
    return rows


def _stamp(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None or stamp.utcoffset().total_seconds() != 0:
        raise ValueError("Retrieval timestamps must be UTC")
    return stamp


def prepare(rows, charts, config=None):
    config = load_config() if config is None else config
    markets = validate_config(config)
    chart_types = config["charts"]
    targets = {(country, game["game_id"]): game
               for game in config["games"] for country in game["markets"]}
    rss_charts = {CHARTS[chart] for chart in chart_types}
    expected_charts = {(country, feed_type) for country in markets for feed_type in rss_charts}
    chart_map, dates, runs, snapshots = {}, set(), set(), set()
    for c in charts:
        key = (c["country"], c["feed_type"])
        if key not in expected_charts or key in chart_map:
            raise ValueError("Duplicate or unexpected Simulation chart")
        if c["snapshot_id"] in snapshots or not c["snapshot_id"]:
            raise ValueError("Chart snapshot IDs must be unique")
        snapshots.add(c["snapshot_id"])
        depth = int(c["requested_depth"])
        coverage = int(c["coverage_depth"])
        if depth != config["requested_depth"] or int(c["source_count"]) != coverage or coverage > depth:
            raise ValueError("Invalid chart depth/count")
        if c["feed_type"] not in rss_charts:
            raise ValueError("Unexpected Apple chart type")
        if c["genre"] != "simulation" or c["genre_id"] != "7015" or c["roster_version"] != config["roster_version"]:
            raise ValueError("Unexpected genre or roster version")
        state = c["chart_status"]
        valid = {"complete": coverage == depth, "partial": 0 < coverage < depth,
                 "empty": coverage == 0, "error": coverage == 0}
        if state not in valid or not valid[state]:
            raise ValueError("Inconsistent chart completeness")
        if c["chart_complete"].lower() != str(state == "complete").lower():
            raise ValueError("Inconsistent chart_complete flag")
        dates.add(_stamp(c["retrieved_at_utc"]).astimezone(ZoneInfo("Asia/Singapore")).date().isoformat())
        runs.add(c["run_id"])
        chart_map[key] = c
    if set(chart_map) != expected_charts or len(dates) != 1 or len(runs) != 1 or "" in runs:
        raise ValueError("Need exactly one complete chart batch, run and Singapore date")

    seen = set()
    for row in rows:
        key = (row["country"], row["game_id"])
        chart_key = (row["country"], row["feed_type"])
        record_key = (row["country"], row["game_id"], row["feed_type"])
        if key not in targets or record_key in seen or chart_key not in chart_map:
            raise ValueError("Duplicate or unexpected Simulation target row")
        game = targets[key]
        if row["genre"] != "simulation" or row["genre_id"] != "7015":
            raise ValueError("Unexpected target genre")
        chart = chart_map[chart_key]
        if any(row[field] != chart[field] for field in COMMON_FIELDS):
            raise ValueError("Target observation metadata differs from chart status")
        app_id, mapping = market_listing(game, row["country"])
        if row["app_id"] != (app_id or "") or row["canonical_app_id"] != game["app_id"] or row["mapping_status"] != mapping:
            raise ValueError("Target regional listing differs from roster")
        if row["status"] == "ranked":
            rank = int(row["rank"])
            if not app_id or not 1 <= rank <= int(chart["coverage_depth"]):
                raise ValueError("Invalid observed rank")
        else:
            if row["rank"]:
                raise ValueError("Unobserved target rank must be blank")
            expected = ("error" if chart["chart_status"] == "error" else "unknown"
                        if app_id is None or chart["chart_status"] != "complete" else "outside-chart")
            if row["status"] != expected:
                raise ValueError("Invalid absence status")
        seen.add(record_key)

    expected_rows = {(country, game_id, CHARTS[chart]) for (country, game_id) in targets
                     for chart in chart_types}
    if seen != expected_rows:
        raise ValueError("Missing configured Simulation target observations")

    day = next(iter(dates))
    publication_key = f"apple-simulation:{day}"
    def decorate(row, key):
        return {"collection_date": day, "publication_key": publication_key, "record_key": key, **row}
    rankings = [decorate(r, f"{publication_key}:{r['country']}:{r['game_id']}:{r['feed_type']}")
                for r in sorted(rows, key=lambda r:(r["country"],r["feed_type"],r["game_id"]))]
    statuses = [decorate(c, f"{publication_key}:{c['country']}:{c['feed_type']}")
                for c in sorted(charts,key=lambda c:(c["country"],c["feed_type"]))]
    return {
        "collection_date": day, "publication_key": publication_key,
        "marker_id": 2_000_000_000 + int(day.replace("-", "")),
        "rankings": rankings, "charts": statuses,
        "chart_errors": sum(c["chart_status"] == "error" for c in charts),
    }


def _cell(value, field=""):
    if value is None or value == "":
        return {}
    if field in NUMERIC_FIELDS:
        return {"userEnteredValue": {"numberValue": int(value)}}
    if field == "chart_complete":
        return {"userEnteredValue": {"boolValue": str(value).lower() == "true"}}
    return {"userEnteredValue": {"stringValue": str(value)}}


def _row(values, headers):
    return {"values": [_cell(values.get(k, ""), k) for k in headers]}


def publish(client, batch, rank_tab=RANK_TAB, status_tab=STATUS_TAB):
    if batch["chart_errors"]:
        raise ValueError("Source chart errors block publication")
    meta = client.metadata()
    sheet_ids = {s["properties"]["title"]:s["properties"]["sheetId"] for s in meta.get("sheets", [])}
    markers = meta.get("developerMetadata", [])
    marker_value = json.dumps({"publication_key":batch["publication_key"],"rank_tab":rank_tab,"status_tab":status_tab},sort_keys=True)
    existing = next((m for m in markers if m.get("metadataId")==batch["marker_id"]),None)
    if existing:
        if existing.get("metadataKey") != MARKER_KEY or existing.get("metadataValue") != marker_value:
            raise ValueError("Simulation publication receipt collision")
        return {"status":"already_published","publication_key":batch["publication_key"]}
    requests=[]
    used=set(sheet_ids.values())
    for title, headers, records in (
        (rank_tab,RANK_HEADERS,batch["rankings"]),
        (status_tab,STATUS_HEADERS,batch["charts"]),
    ):
        if title in sheet_ids:
            if client.header(title) != [list(headers)]:
                raise ValueError(f"Unexpected headers in {title}")
            sheet_id=sheet_ids[title]
        else:
            sheet_id=max(used,default=0)+1
            used.add(sheet_id)
            requests.append({"addSheet":{"properties":{"sheetId":sheet_id,"title":title,
                "gridProperties":{"columnCount":len(headers),"frozenRowCount":1}}}})
            requests.append({"updateCells":{"start":{"sheetId":sheet_id,"rowIndex":0,"columnIndex":0},
                "rows":[{"values":[_cell(h) for h in headers]}],"fields":"userEnteredValue"}})
        requests.append({"appendCells":{"sheetId":sheet_id,"rows":[_row(r,headers) for r in records],"fields":"userEnteredValue"}})
    requests.append({"createDeveloperMetadata":{"developerMetadata":{
        "metadataId":batch["marker_id"],"metadataKey":MARKER_KEY,"metadataValue":marker_value,
        "location":{"spreadsheet":True},"visibility":"DOCUMENT"}}})
    if len(json.dumps(requests,ensure_ascii=False).encode("utf-8")) > 1_800_000:
        raise ValueError("Simulation upload exceeds 1.8 MB safety limit")
    try:
        client.batch(requests)
    except shared.SheetsError:
        after = client.metadata()
        committed = next((m for m in after.get("developerMetadata", [])
                          if m.get("metadataId") == batch["marker_id"]), None)
        if committed and committed.get("metadataKey") == MARKER_KEY and committed.get("metadataValue") == marker_value:
            return {"status":"already_published","publication_key":batch["publication_key"]}
        raise
    return {"status":"published","publication_key":batch["publication_key"],
            "ranking_rows":len(batch["rankings"]),"chart_rows":len(batch["charts"])}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input",type=Path,default=Path("data/apple-simulation"))
    parser.add_argument("--spreadsheet-id",default=os.environ.get("GOOGLE_SHEETS_SPREADSHEET_ID",""))
    parser.add_argument("--publish",action="store_true")
    args=parser.parse_args(argv)
    try:
        config=load_config()
        rows=read_csv(args.input/"apple_simulation_rankings.csv",RANK_FIELDS)
        charts=read_csv(args.input/"apple_simulation_chart_statuses.csv",STATUS_FIELDS)
        batch=prepare(rows,charts,config)
        report={"status":"dry_run","publication_key":batch["publication_key"],
                "ranking_rows":len(rows),"chart_rows":len(charts),"ready_for_publish":not batch["chart_errors"]}
        if args.publish:
            if not args.spreadsheet_id:
                raise ValueError("Provide GOOGLE_SHEETS_SPREADSHEET_ID")
            client=shared.GoogleSheets.authenticated(args.spreadsheet_id)
            try:
                report=publish(client,batch)
            finally:
                client.session.close()
        print(json.dumps(report))
        return int(bool(batch["chart_errors"]))
    except (ValueError,OSError,shared.SheetsError,ImportError) as exc:
        print(json.dumps({"status":"error","error":str(exc)}))
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
