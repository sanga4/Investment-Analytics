# Investment Analytics

Cross-asset research infrastructure: market data, macroeconomics, rates, credit, FX and equities. The warehouse and credentials are private; this repository contains only source code and documentation.

## Architecture
MotherDuck (warehouse), Python (provider ingestion), MotherDuck Flights (scheduled jobs), SQL (analytics). Interactive Brokers will be used for live quotes and account integration; no broker connection yet.

## Current pipeline
`flights/fred/main.py` loads the configured FRED catalog. Full backfill on first run, overlapping refresh thereafter (120 days daily, five years slower data), full refresh on the first day of each month. Latest snapshots only, NOT historical ALFRED vintage reconstruction. The captured snapshot date is not the actual original release date. Missing values remain null; raw responses stay in the private database. The warehouse's ingestion_runs rows_written field counts processed rows, not net additions. Review provider and underlying dataset terms before using or redistributing data.

Set the encrypted Flight secret `fred_credentials` with parameter `FRED_API_KEY`. Never store API keys, tokens, holdings, market data or raw responses here. No license grant is implied for third-party data.
