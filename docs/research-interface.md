# Research terminal — phase 1

This is a local, private, read-only research interface. Python/Streamlit provides the interface, Plotly the charts, and DuckDB SQL the analytics. Scheduled GitHub Actions continue updating the private R2 warehouse; the app never reads CI secrets or writes a database. No provider data is included in source control.

## First launch on your computer

1. In Cloudflare R2, create a separate **Object Read only** API token restricted to the existing warehouse bucket. Keep its credentials private. Do not reuse the writer token from Actions.
2. Install Git and Python 3.12 if not already installed. Clone the repo or pull the latest main branch.
3. From the repository root:

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-research.txt
python scripts/sync_research_snapshot.py
python -m streamlit run research/app.py
```

On Windows use `py -3.12` and `.venv\Scripts\activate` instead of the first two commands.

Enter the existing R2 S3 endpoint and bucket name and the new access key and secret in the local terminal. The script hides credentials, does not save them, verifies size and SHA-256 metadata, checks the warehouse schema and atomically replaces the ignored local snapshot. Open http://localhost:8501. The default binding is loopback only; do not expose this app to the internet.

To update, rerun the sync script and click **Reload local snapshot** or refresh the browser. Data is as fresh as the downloaded snapshot. If a snapshot is unchanged the script verifies it locally without downloading again. No automatic local download or hosting is configured. To use another existing local DuckDB snapshot, set `RESEARCH_DB` to its path before starting the app.

## Workspaces and calculation rules

- Market monitor: latest valid data, change from prior observation, observation date, rates, credit, inflation and cross-asset overview.
- Credit: ICE/FRED rating-bucket OAS in bp, 5/20-observation change, 252-observation z-score, HY-IG and CCC-BB relative value. These are index data, not bonds.
- Rates: Treasury/yield history, 2s10s, 5s30s, breakeven, official fitted curve comparison, continuous-zero discount factors and implied forwards. Keep source and compounding distinct.
- Macro and FX: FRED catalog history and ALFRED as-of dates for vintage-enabled series. Latest snapshots can contain revisions.
- Cross-asset: adjusted-price rebasing to 100 on first common date, no forward fill, period performance, drawdowns, 20-observation volatility, 60-observation beta/correlation to SPY on matched intervals. Adjusted prices are not a validated total-return series.
- Issuer research: SEC ticker search, loaded issuer financials, annual and TTM metrics, balance sheet, mapped point-in-time facts. Financial mappings are provisional; confirm original filings, accounting periods and debt completeness.
- Data monitor: counts, coverage and warehouse-recorded ingestion status. Failed isolated refreshes may appear only in Actions logs.

Every chart filters actual observation dates or issuer period dates; these are not universal information-as-of filters. Dedicated ALFRED and SEC as-of screens apply separate information cutoffs. No security-level bond analytics, trading or portfolio positions are available yet.

## Next milestones

1. Validate real snapshot and selected charts against independent official series and SEC filings; test stale data, date gaps and revision edge cases. Add persistent private watchlists and saved charts plus calculated percentile and regime views.
2. Extend the equity price universe and issuer coverage selectively within provider licensing and quotas. Add issuer filings links, debt/cash-flow drilldowns, maturities and sector comparables; validate accounting mappings before publishing ratios.
3. Build unique bond identifier and terms mapping, dated prices/quotes/trades, coupon schedule, accrued interest, day-count and call/sinking-fund rules. Add YTM/YTW, duration, DV01, convexity, spread and stress tests with sample-bond validation. Benchmark and callable OAS require an explicit curve and appropriate optionality model; do not label a simple yield spread OAS.
4. Connect IBKR read-only market/portfolio data after enabling suitable market data entitlements; separate EOD and live as-of times. Keep broker sessions off public CI.
5. Build portfolio risk (positions, currency conversion, P&L, exposure, contribution, scenario analysis) and optional authenticated personal hosting. Keep warehouse interface portable so R2/local DuckDB can later migrate to MotherDuck without changing chart calculations.

## Verification

Run `python -m unittest discover -s tests -p test_research.py -v` against synthetic data. GitHub Actions Research interface checks runs these without credentials or real market data.
