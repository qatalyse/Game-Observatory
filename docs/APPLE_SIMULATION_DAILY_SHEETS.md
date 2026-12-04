# Daily Apple Simulation cross-market collection

This workflow maintains a second Apple ranking history in the dedicated
[Simulation workbook](https://docs.google.com/spreadsheets/d/1kOHGWGVVJ-c-Ar4q29auUYhDhuTqW_WRCpJFkf-TbTk/edit).
It is separate from the HoYoverse Top Grossing workbook and has its own
publication receipts and row keys.

## Collection scope

The Apple legacy RSS charts requested each day are:

- Top Free: `topfreeapplications`
- Top Grossing: `topgrossingapplications`
- Apple genre: Simulation (`7015`)
- Markets: SG, US, JP, KR, CN, MY, TH, ID, PH and VN (the union of configured
  target markets; all ten are currently represented).

The roster lives in
[`apple_simulation.json`](../collector/game_observatory/apple_simulation.json).
It is deliberately a target watchlist, not a full-chart export. For each
market/chart pair, the collector asks Apple for up to 100 entries so it can
find each configured App ID's position. It writes only the configured targets,
not all 100 chart entries.

Current roster:

| Title | Markets | Listing IDs / notes |
|---|---|---|
| Petit Planet | Global (10) | Global `6776621908`; CN `6776623426`; VN `6793433962` |
| Pokémon Sleep | Global (10) | `1579464667`; CN explicitly unresolved pending storefront confirmation |
| Love and Deepspace | Global (10) | Global `6443467666`; JP `6443467980`; CN `1618911882` |
| 18TRIP | JP | `6476969262`; Apple classifies it under both Adventure and Simulation |
| Mahou Tsukai no Yakusoku | JP | `1481949790` |
| Stand My Heroes | JP | `1121898899` |
| Yume100 | JP | `938095479` |
| Touken Ranbu Online | JP | `1044505314` |
| Tears of Themis | All except CN | Global `1517957388`; VN explicitly unresolved; CN intentionally omitted from this Simulation watchlist |
| JoJo no Kimyou na Bouken: OraOra Overdrive | JP, SG | JP `6741141249`; SG is an explicit unresolved target pending a confirmed SG listing |
| Disney Sparklink Stars | JP | `6760274605`; Apple currently labels the listing Adventure, not Simulation; App Store page shows planned release 2026-12-31 |

A game that is not actually in Apple's Simulation chart will be recorded as
`outside-chart` only when the requested chart is complete. That does not mean
the App ID is invalid. The roster's `market_mapping_notes` preserve category
and storefront context. 18TRIP is classified under both Adventure and Simulation;
this workbook tracks its Simulation ranking. Disney Sparklink Stars is currently
listed under Adventure and remains a requested watchlist target. Neither title
is silently moved to another category.

The Tears of Themis target is included in this separate Simulation watchlist
for every configured market except China, following the user's market/category
observation. The existing HoYoverse Top Grossing workflow also includes Tears
of Themis in Simulation outside China while retaining its existing
Role-Playing observations. That addition reuses the existing Simulation chart
requests and does not increase the HoYoverse chart-request count.

## Workbook column structure

The two Simulation tabs deliberately use the **same column names and order**
as the corresponding HoYoverse daily tabs:

- `SimulationRankHistory` mirrors `HoYoRankHistory` exactly, including the
  `collection_date`, `publication_key`, `record_key` prefix and every collector
  field after it.
- `SimulationChartStatuses` mirrors `HoYoChartStatuses` exactly, including
  the same chart metadata and status columns.

The only differences are the tab names, the Simulation roster contents, and
row values (`feed_type` is Top Free or Top Grossing). There is no extra
`target_count` column. This allows the same Tableau field mappings and reusable
calculation patterns to work across both workbooks, subject to selecting the
appropriate feed type.

## Expected daily volume and semantics

There are currently 47 configured title-market combinations. Each is checked
against both chart types:

- **94 ranking observations** (47 target-market combinations × 2 chart types)
- **20 chart-status observations** (10 markets × 2 chart types)

The two CSV artifacts are:

- `apple_simulation_rankings.csv`: one row per configured title, market and chart type.
- `apple_simulation_chart_statuses.csv`: one row per market and chart retrieval.

Important fields include `collection_date` (added by the publisher),
`country`, `feed_type`, `game_id`, `app_id`, `canonical_app_id`,
`observed_title`, `rank`, `status`, `coverage_depth`, `chart_status`,
`mapping_status`, `mapping_source_url` and `mapping_note`.

Top Free and Top Grossing are kept separate through `feed_type`. Both are
ranked chart types in the collector; ranks are never compared across chart types.
An observed target is `ranked`. A resolved App ID absent from a complete
100-entry chart is `outside-chart`. Absence from a partial chart is
`unknown`. An explicit null market mapping is `unknown` with
`unresolved_market_listing`. Request/parse errors remain `error` and block
publication of the whole daily batch. Blank ranks remain blank, never 101.

No competitor rows outside the named roster are written to the sheet. Increasing
or decreasing the comparison window in Tableau therefore does not require
changing the collector's target list, provided the games of interest are already
in the roster. If the watchlist changes, update the JSON and its regression
tests together.

## Google Sheets setup

The destination ID is already set as the workflow default:

`1kOHGWGVVJ-c-Ar4q29auUYhDhuTqW_WRCpJFkf-TbTk`

1. Share the workbook with the same Google service account used by the existing
   HoYoverse Sheets workflow (the account configured in repository variable
   `GOOGLE_SERVICE_ACCOUNT`) as **Editor**. Sharing with a ChatGPT user or a
   GitHub account is not sufficient.
2. The publisher creates and manages two tabs:
   - `SimulationRankHistory`
   - `SimulationChartStatuses`
3. Do not manually create those tabs with different headers, rename them, or
   delete their publication metadata. If the tabs already exist, the publisher
   requires exact matching headers and fails closed otherwise.
4. The workflow reuses the existing repository variables
   `GOOGLE_WIF_PROVIDER` and `GOOGLE_SERVICE_ACCOUNT`. Optionally set
   `APPLE_SIMULATION_SPREADSHEET_ID` to override the default destination ID.
5. Run the workflow manually once with `publish_to_sheets` unchecked. Download
   the artifact and inspect the CSVs, including the unresolved rows and any
   category-mismatch notes.
6. Share the workbook with the configured service account and dispatch again
   with `publish_to_sheets` checked to test the write.
7. After verifying the two tabs and row counts, set the repository Actions
   variable `APPLE_SIMULATION_DAILY_ENABLED=true` to enable scheduled runs.
   The schedule is 02:22 Asia/Singapore (18:22 UTC on the previous day).
   The schedule remains off if the variable is missing or false.

The manual dispatch defaults to CSV-only validation and does not require Google
authentication. The daily schedule is disabled by default. The publishing job
has the short-lived GitHub OIDC permission; collection does not receive it.
Artifacts are retained for 30 days.

## Duplicate protection and corrections

The first successfully published Simulation snapshot for a Singapore date
wins. Its rank history, chart status rows and developer-metadata receipt are
committed atomically. Re-running the same day's collection/publisher reports
`already_published`; it does not append duplicate rows or replace the accepted
snapshot. A deliberate historical correction is a separate controlled operation,
not an ordinary manual rerun.

The Simulation workbook uses its own metadata key and tab names, so its daily
receipt does not conflict with the HoYoverse workbook's receipt. Other workbook
tabs are left untouched.

## Commands and local verification

From the repository's cloud checkout:

```sh
cd collector
python -m unittest discover -s tests -v
python -m game_observatory.apple_simulation --output data/apple-simulation
python -m game_observatory.apple_simulation_sheets --input data/apple-simulation
```

The last command is a dry-run validator. Add `--publish` only with the intended
spreadsheet ID and authorized Google application credentials. It performs no
write by default.
