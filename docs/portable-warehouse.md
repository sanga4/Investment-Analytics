# Portable warehouse and manual GitHub Actions

GitHub is the code/job layer, never a market-data repository. This public repository must not contain databases, raw provider responses, portfolio data or credentials, including in Actions logs, caches, artifacts or releases. The workflow is manual-only; no paid data, IBKR auth or schedule is enabled. Before enabling any provider, check entitlement and private-storage terms.

## Start locally (no additional cloud accounts)

Use Python 3.12 and the checked-in DuckDB version:
```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install -r flights/fred/requirements.txt
python scripts/portable_runner.py validate
```
The validation builds a disposable empty warehouse from the SQL migrations. It does not recreate live reference state or provider data. For the real warehouse, preserve the existing populated database; do not run init on the historical warehouse. Once the existing database is privately copied to data/terminal.duckdb, run:
```sh
python scripts/portable_runner.py check --db data/terminal.duckdb
python scripts/portable_runner.py curves --db data/terminal.duckdb
```
Set provider credentials securely in your local environment when needed (FRED_API_KEY, SEC_USER_AGENT, EODHD_API_KEY). The prices job defaults to five pilot ETFs; set SYMBOLS locally to another allowed batch if needed. Never paste tokens into a shell command that gets saved in history. Keep independent, encrypted private backups. Local jobs must not overlap.

## GitHub Actions with private R2

1. Create your own Cloudflare R2 account/subscription and a dedicated private Standard bucket, with public access disabled. Confirm that provider license and organization export permissions allow the copy.
2. Obtain a verified local copy of the existing MotherDuck terminal warehouse (see migration plan below). Upload it privately to the precise object key terminal/current.duckdb. Do not upload it to GitHub.
3. Create an R2 object read/write token scoped to this bucket only. In the repository Settings > Secrets and variables > Actions > New repository secret, enter R2_ENDPOINT (HTTPS S3 endpoint), R2_BUCKET, R2_ACCESS_KEY_ID, R2_SECRET_ACCESS_KEY. Add FRED_API_KEY, SEC_USER_AGENT, EODHD_API_KEY for the chosen jobs; the SEC agent must include an actual contact email.
4. In Actions > Terminal ingestion (manual), run job validate first (no secrets), then curves with backend r2. Confirm restore, pipeline and private publish all pass. Each provider run downloads the current snapshot, validates the existing warehouse, executes only the selected job, and retains one previous snapshot on success. Missing source snapshot, invalid schemas, out-of-date migrations, failed jobs, and excessive snapshot size fail closed. Only one writer; do not overwrite the bucket outside the workflow while jobs run.
5. Keep public access off. Stay within 10 GB/month R2 Standard allowance; two snapshots are guarded at 4 GB each, but other objects, temporary multipart uploads, previous usage or requests may incur charges. Consider a separate private offline checkpoint and abort-incomplete-multipart lifecycle rule. A failed backup/publish should be checked before a retry; a prior snapshot remains available. R2 is not the query engine.

## Direct MotherDuck mode

If the current organization still allows writes under its plan, use a short-expiry/scoped MotherDuck access token in MOTHERDUCK_TOKEN and select backend motherduck after confirming which org and database the token will reach. Use the least privileges possible. This avoids native Flight scheduling but not MotherDuck database compute limits. Do not run Flights and Actions concurrently. The checked-in Flight sources now accept TERMINAL_DB; deployed Flights were not modified.

## Migration in either direction

Use a trusted local DuckDB client with authorized access to the source database, not the public Actions workflow. Confirm the source organization permits export. Freeze writes during the copy. DuckDB supports COPY FROM DATABASE source TO destination for attached databases (including data and schema). Attach the MotherDuck source and a fresh local file with distinct aliases; copy; compare all base-table counts, schema, primary keys, views, macros, watermarks and raw archive hashes. Verify the five main fact-table counts and sample analytical queries before switching any writers. If the direct copy is unsupported by the connected client, use a private export/import with equivalent DDL verification. Leave the original database untouched. No tokens or data should go into GitHub. When a personal MotherDuck organization is ready, reverse the process into a new empty database, verify and only then switch workflow target and credentials.

## Once storage is verified

Proposed: FRED/curves business days, ALFRED weekly or according to release cadence, SEC directory weekly, SEC facts weekly/filing season, EODHD daily with quota-aware symbol batches. Validate freshness, provider limits, retry/alert logic and runtime before enabling a schedule. GitHub scheduled jobs are best-effort and public-repository schedules can be disabled after 60 days of inactivity. IBKR live data needs its own continuously authenticated local or server process. Databento is deliberately not scheduled or exposed in this workflow.

### One-time private R2 seed alternative

After confirming source export authorization and provider terms, the manual `Seed warehouse from MotherDuck (one-time)` workflow can perform the copy without storing a database in GitHub. Use a short-expiry **read-only** MotherDuck token for the source organization in the GitHub repository secret `MOTHERDUCK_MIGRATION_TOKEN` (not the ongoing write token). It can access the databases granted to the account, so prefer the narrowest possible token and remove the secret and revoke the token after use. Trusted main branch only; no fork/PR trigger. Stop any writers during the copy. If you do not want the read-only token on GitHub, use the earlier trusted local approach instead.

Run the workflow with `COPY_TERMINAL` only after confirming the destination is your private bucket. The migration validates all source and destination table counts and row fingerprints, column definitions, constraints, indexes, views and macro definitions, and opens the local file without a MotherDuck connection. It conditionally creates `terminal/current.duckdb` only if absent, then downloads it and verifies the SHA-256 checksum and local warehouse checks. No source writes, no overwrite, no GitHub artifact and no provider data or credentials in workflow logs. A synthetic CI self-test exercises the local copy path; live MotherDuck/R2 migration needs its own verification. Do not rerun after a successful seed; remove the migration token and verify the persisted snapshot before enabling ingestion.

## Recurring refresh (R2)

After the R2 migration and all six manual pipelines passed, enable the `Scheduled terminal refresh` workflow. The two cron triggers are 02:37 UTC Tuesday–Friday and Saturday, corresponding to Monday–Friday evenings (9:37 PM EST / 10:37 PM EDT). Daily: FRED, official curves, five EODHD pilot prices (SPY, HYG, LQD, TLT, QQQ). Friday: the daily jobs plus ALFRED, SEC directory and SEC company facts. Holidays are not filtered; stale provider data may simply return no new observations. No IBKR or Databento requests. EODHD scheduled mode caps at one attempt per symbol (five requests per batch, before any other uses of the account); broad coverage and any paid usage remain out of scope. Confirm continued personal-use / storage rights under the provider agreement. 

The scheduled workflow restores once, isolates each provider update in a local throwaway database copy and atomically accepts it only after the job and warehouse checks pass. Failed candidates are discarded, successful changes can still be published once, and partial failure marks the workflow failed for review. R2 credentials are separated from provider credentials. Existing artifacts never leave private R2. The 4 GB per-file safety cap applies to each candidate and publication; the current and previous snapshots together are limited by design to 8 GB, excluding other objects, e.g., incomplete multipart uploads. Monitor the actual R2 usage dashboard. GitHub schedule delivery is best-effort and inactive public repositories may have schedules disabled. Manual and scheduled jobs use the same concurrency group; do not dispatch multiple competing manual jobs. Observe the first regular scheduled run in Actions and investigate any failure or stale data.
