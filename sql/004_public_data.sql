CREATE TABLE IF NOT EXISTS raw.source_manifest (
 run_id UUID, provider_id VARCHAR, dataset VARCHAR, source_url VARCHAR, sha256 VARCHAR, byte_count BIGINT, retrieved_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(run_id,dataset,sha256)
);
CREATE TABLE IF NOT EXISTS market.curve_points (
 curve_id VARCHAR, observation_date DATE, tenor_months DECIMAL(6,2), yield_pct DOUBLE, compounding VARCHAR NOT NULL, source VARCHAR, run_id UUID, ingested_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(curve_id,observation_date,tenor_months,source)
);
CREATE TABLE IF NOT EXISTS market.alfred_observations (
 series_id VARCHAR, observation_date DATE, realtime_start DATE, realtime_end DATE NOT NULL, value DOUBLE, run_id UUID, ingested_at TIMESTAMPTZ DEFAULT now(), PRIMARY KEY(series_id,observation_date,realtime_start)
);
CREATE TABLE IF NOT EXISTS reference.sec_issuers (
 cik VARCHAR PRIMARY KEY, issuer_id UUID NOT NULL UNIQUE, name VARCHAR NOT NULL, updated_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS market.sec_xbrl_facts (
 cik VARCHAR, taxonomy VARCHAR, tag VARCHAR, unit VARCHAR, period_start_key VARCHAR, period_end DATE, accession VARCHAR, filed_date DATE, form VARCHAR, fiscal_year INTEGER, fiscal_period VARCHAR, frame VARCHAR, value DOUBLE NOT NULL, fact_key VARCHAR PRIMARY KEY, run_id UUID, ingested_at TIMESTAMPTZ DEFAULT now()
);
CREATE TABLE IF NOT EXISTS reference.sec_universe (
 cik VARCHAR PRIMARY KEY, symbol VARCHAR, enabled BOOLEAN DEFAULT true
);
INSERT INTO reference.sec_universe(cik,symbol) VALUES ('0000320193','AAPL'),('0000789019','MSFT'),('0001018724','AMZN'),('0001652044','GOOGL'),('0001045810','NVDA'),('0000019617','JPM'),('0000034088','XOM'),('0001318605','TSLA'),('0000077476','PEP'),('0000732717','T') ON CONFLICT DO NOTHING;
CREATE VIEW IF NOT EXISTS analytics.discount_factors AS SELECT curve_id, observation_date, tenor_months,yield_pct,exp(-yield_pct/100.0*tenor_months/12.0) AS discount_factor FROM market.curve_points WHERE compounding='continuous_zero' AND curve_id IN ('fed_nominal_zero','fed_real_zero') AND yield_pct IS NOT NULL;
CREATE VIEW IF NOT EXISTS analytics.zero_forward_rates AS WITH p AS (SELECT curve_id,observation_date,tenor_months,yield_pct,lag(tenor_months) OVER w AS start_month,lag(yield_pct) OVER w AS start_yield FROM market.curve_points WHERE compounding='continuous_zero' AND curve_id IN ('fed_nominal_zero','fed_real_zero') AND yield_pct IS NOT NULL WINDOW w AS (PARTITION BY curve_id,observation_date ORDER BY tenor_months)) SELECT curve_id,observation_date,start_month,tenor_months AS end_month,(yield_pct*tenor_months-start_yield*start_month)/nullif(tenor_months-start_month,0) AS forward_pct FROM p WHERE start_month IS NOT NULL;
CREATE VIEW IF NOT EXISTS analytics.curve_coverage AS SELECT curve_id,source,compounding,count(*) AS points,count(DISTINCT observation_date) AS dates,min(observation_date) AS first_date,max(observation_date) AS last_date,min(tenor_months) AS min_months,max(tenor_months) AS max_months FROM market.curve_points GROUP BY ALL;
CREATE VIEW IF NOT EXISTS analytics.alfred_coverage AS SELECT series_id,count(*) AS vintage_rows,count(DISTINCT observation_date) AS observations,min(observation_date) AS first_observation,max(observation_date) AS latest_observation,min(realtime_start) AS first_vintage,max(realtime_start) AS latest_vintage FROM market.alfred_observations GROUP BY series_id;
CREATE VIEW IF NOT EXISTS analytics.sec_fact_coverage AS SELECT cik,taxonomy,count(*) AS facts,count(DISTINCT tag) AS tags,min(filed_date) AS first_filed,max(filed_date) AS latest_filed FROM market.sec_xbrl_facts GROUP BY ALL;
INSERT INTO ops.schema_migrations(version) VALUES ('004_public_data') ON CONFLICT DO NOTHING;
