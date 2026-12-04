import csv
from datetime import datetime, timezone
import io
import tempfile
import unittest
from pathlib import Path

from game_observatory import apple_simulation as tracker
from game_observatory import apple_simulation_sheets as sheets
from game_observatory import apple_sheets as hoyo_sheets
from game_observatory.apple import CHARTS, MARKETS
from test_apple import payload


FIXED = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)


def csv_rows(rows, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields)
    writer.writeheader()
    writer.writerows(rows)
    return list(csv.DictReader(io.StringIO(out.getvalue())))


class SimulationCollectorTests(unittest.TestCase):
    def setUp(self):
        self.config = tracker.load_config()

    def test_roster_includes_requested_targets_and_apple_market_scope(self):
        markets = tracker.validate_config(self.config)
        self.assertEqual(markets, MARKETS)
        games = {g["game_id"]: g for g in self.config["games"]}
        expected = {
            "petit-planet", "pokemon-sleep", "love-and-deepspace",
            "18trip", "mahou-tsukai-no-yakusoku", "stand-my-heroes",
            "yume100", "touken-ranbu-online", "tears-of-themis",
            "jojo-oraora-overdrive", "disney-sparklink-stars",
        }
        self.assertEqual(set(games), expected)
        self.assertEqual(games["disney-sparklink-stars"]["app_id"], "6760274605")
        self.assertEqual(games["18trip"]["apple_categories"], ["adventure", "simulation"])
        self.assertEqual(games["petit-planet"]["market_app_ids"]["CN"], "6776623426")
        self.assertEqual(games["petit-planet"]["market_app_ids"]["VN"], "6793433962")
        self.assertEqual(games["love-and-deepspace"]["market_app_ids"]["JP"], "6443467980")
        self.assertEqual(games["love-and-deepspace"]["market_app_ids"]["CN"], "1618911882")

    def test_daily_collection_fetches_20_free_and_grossing_charts_and_writes_only_target_observations(self):
        calls = []
        def fetch(url):
            calls.append(url)
            country = url.split("/")[3].upper()
            chart = "top-free" if "/topfreeapplications/" in url else "top-grossing"
            ids = [str(800000 + n) for n in range(100)]
            targets = [g for g in self.config["games"] if country in g["markets"]]
            for index, game in enumerate(targets):
                app_id, _ = tracker.market_listing(game, country)
                if app_id:
                    ids[index] = app_id
            return payload(ids), 200

        rows, statuses = tracker.collect(
            self.config, fetch=fetch, clock=lambda: FIXED, run_id="simulation-fixture"
        )
        expected_rows = sum(len(g["markets"]) for g in self.config["games"]) * 2
        self.assertEqual(len(calls), 20)
        self.assertEqual(len(statuses), 20)
        self.assertEqual(len(rows), expected_rows)
        self.assertEqual(expected_rows, 94)
        self.assertEqual({s["chart_status"] for s in statuses}, {"complete"})
        self.assertEqual({r["feed_type"] for r in rows}, {CHARTS["top-free"], CHARTS["top-grossing"]})
        self.assertEqual({r["genre_id"] for r in rows}, {7015})
        self.assertEqual({r["game_id"] for r in rows}, {g["game_id"] for g in self.config["games"]})
        self.assertEqual(
            {r["rank"] for r in rows if r["game_id"] == "petit-planet" and r["country"] == "CN"},
            {1},
        )
        self.assertEqual(
            {r["app_id"] for r in rows if r["game_id"] == "petit-planet" and r["country"] == "VN"},
            {"6793433962"},
        )
        self.assertEqual(
            {r["app_id"] for r in rows if r["game_id"] == "love-and-deepspace" and r["country"] == "JP"},
            {"6443467980"},
        )
        jojo_sg = [r for r in rows if r["game_id"] == "jojo-oraora-overdrive" and r["country"] == "SG"]
        self.assertEqual(len(jojo_sg), 2)
        self.assertEqual({r["status"] for r in jojo_sg}, {"unknown"})
        self.assertEqual({r["mapping_status"] for r in jojo_sg}, {"unresolved"})
        disney = [r for r in rows if r["game_id"] == "disney-sparklink-stars"]
        self.assertEqual({r["country"] for r in disney}, {"JP"})

    def test_absence_from_complete_feed_and_partial_feed_are_not_confused(self):
        full = payload(tuple(str(900000 + n) for n in range(100)))
        rows, statuses = tracker.collect(
            self.config, fetch=lambda url: (full, 200), clock=lambda: FIXED
        )
        petit = next(r for r in rows if r["game_id"] == "petit-planet" and r["country"] == "SG"
                     and r["feed_type"] == CHARTS["top-grossing"])
        self.assertEqual((petit["status"], petit["status_reason"]), (
            "outside-chart", "absent_from_complete_requested_chart"
        ))
        partial = payload(("900000", "900001"))
        rows, statuses = tracker.collect(
            self.config, fetch=lambda url: (partial, 200), clock=lambda: FIXED
        )
        petit = next(r for r in rows if r["game_id"] == "petit-planet" and r["country"] == "SG"
                     and r["feed_type"] == CHARTS["top-grossing"])
        self.assertEqual((petit["status"], petit["status_reason"]), ("unknown", "incomplete_chart"))

    def test_simulation_sheet_columns_mirror_hoyoverse_sheet_exactly(self):
        self.assertEqual(sheets.RANK_HEADERS, hoyo_sheets.RANK_HEADERS)
        self.assertEqual(sheets.STATUS_HEADERS, hoyo_sheets.CHART_HEADERS)
        self.assertNotIn("target_count", sheets.STATUS_HEADERS)

    def test_csv_round_trip_and_simulation_sheet_validation(self):
        def fetch(url):
            country = url.split("/")[3].upper()
            ids = [str(700000 + n) for n in range(100)]
            targets = [g for g in self.config["games"] if country in g["markets"]]
            for i, game in enumerate(targets):
                app_id, _ = tracker.market_listing(game, country)
                if app_id:
                    ids[i] = app_id
            return payload(ids), 200

        rows, charts = tracker.collect(self.config, fetch=fetch, clock=lambda: FIXED, run_id="sheets-fixture")
        batch = sheets.prepare(
            csv_rows(rows, tracker.RANK_FIELDS),
            csv_rows(charts, tracker.STATUS_FIELDS),
            self.config,
        )
        self.assertEqual(batch["collection_date"], "2026-12-04")
        self.assertEqual(len(batch["rankings"]), 94)
        self.assertEqual(len(batch["charts"]), 20)
        self.assertEqual(batch["chart_errors"], 0)
        keys = {r["record_key"] for r in batch["rankings"]}
        self.assertEqual(len(keys), 94)

    def test_invalid_feed_configuration_is_rejected_before_fetch(self):
        bad = dict(self.config)
        bad["genre_id"] = 7014
        with self.assertRaises(ValueError):
            tracker.collect(bad, fetch=lambda url: self.fail("must not fetch"))


if __name__ == "__main__":
    unittest.main()
