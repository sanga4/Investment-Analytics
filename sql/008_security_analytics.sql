CREATE VIEW IF NOT EXISTS analytics.asset_returns_daily AS
WITH p AS (
 SELECT instrument_id,trade_date,source,currency,adjusted_close,close,
 lag(adjusted_close) OVER w AS previous_adjusted_close,
 max(adjusted_close) OVER (PARTITION BY instrument_id,source ORDER BY trade_date ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) AS peak_adjusted_close
 FROM market.prices_daily WHERE adjusted_close>0
 WINDOW w AS (PARTITION BY instrument_id,source ORDER BY trade_date)
), r AS (
 SELECT *,adjusted_close/nullif(previous_adjusted_close,0)-1 AS return_1obs,adjusted_close/nullif(peak_adjusted_close,0)-1 AS drawdown
 FROM p
)
SELECT *, CASE WHEN count(return_1obs) OVER w=20 THEN stddev_samp(return_1obs) OVER w*sqrt(252.0) END AS realized_vol_20obs_annualized
FROM r WINDOW w AS (PARTITION BY instrument_id,source ORDER BY trade_date ROWS BETWEEN 19 PRECEDING AND CURRENT ROW);
CREATE VIEW IF NOT EXISTS analytics.security_price_coverage AS
SELECT i.symbol,i.asset_class,p.source,count(*) AS rows,min(p.trade_date) AS first_date,max(p.trade_date) AS latest_date
FROM market.prices_daily p JOIN reference.instruments i USING(instrument_id) GROUP BY ALL;
CREATE MACRO IF NOT EXISTS analytics.sec_facts_asof(as_of_date) AS TABLE
SELECT * FROM market.sec_xbrl_facts
WHERE filed_date<=CAST(as_of_date AS DATE) AND period_end<=CAST(as_of_date AS DATE);
INSERT INTO ops.schema_migrations(version) VALUES ('008_security_analytics') ON CONFLICT DO NOTHING;
