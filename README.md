# Investment Analytics

Cross-asset research infrastructure: market data, macroeconomics, rates, credit, FX and equities. The warehouse and credentials are private; this repository contains only source code and documentation.

## Architecture
MotherDuck (warehouse), Python (provider ingestion), MotherDuck Flights (scheduled jobs), SQL (analytics). Interactive Brokers will be used for live quotes and account integration; no broker connection yet.

## Current pipeline
`flights/fred/main.py` loads the configured FRED catalog. Full backfill on first run, overlapping refresh thereafter (120 days daily, five years slower data), full refresh on the first day of each month. Latest snapshots only, NOT historical ALFRED vintage reconstruction. The captured snapshot date is not the actual original release date. Missing values remain null; raw responses stay in the private database. The warehouse's ingestion_runs rows_written field counts processed rows, not net additions. Review provider and underlying dataset terms before using or redistributing data.

Set the encrypted Flight secret `fred_credentials` with parameter `FRED_API_KEY`. Never store API keys, tokens, holdings, market data or raw responses here. No license grant is implied for third-party data.

## Operating the warehouse

Apply `sql/001_foundation.sql`, `sql/002_seed.sql`, and `sql/003_macro_analytics.sql` in order against an isolated database. The analytics migration adds coverage, rates, relative credit, OAS momentum/z-scores, and inflation YoY views. The Flight is currently run on demand: native scheduled Flights require a plan entitlement. Do not enable a paid plan or configure external scheduling without reviewing cost and credential scope. Source tests are provided in `tests/`; the live provider smoke test and warehouse backfill have been verified separately.

For reproducibility, configure the Flight with `ONLY_SERIES=""` and `FULL_BACKFILL="0"`. Use an override such as `ONLY_SERIES=US_10Y` for a smoke test, or `FULL_BACKFILL=1` for a complete refresh. The checked-in Python source is the deployed Flight implementation; updates to either need deliberate synchronization.

## Portable warehouse / GitHub Actions

The ingestion code can target local DuckDB via `TERMINAL_DB` or the original MotherDuck connection. A manual-only Actions workflow supports a secret-free schema validation, private R2 snapshot storage or an authorized direct MotherDuck connection. No database is published to GitHub and no automatic schedule has been enabled. See [the portable warehouse runbook](docs/portable-warehouse.md) for setup, migration and storage safeguards.
