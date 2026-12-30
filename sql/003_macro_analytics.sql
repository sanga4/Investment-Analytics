CREATE VIEW IF NOT EXISTS analytics.series_coverage AS
SELECT c.series_id,c.provider_series_id,c.category,c.units,c.frequency,
 count(m.observation_date) AS observations,count(m.value) AS valid_observations,
 min(m.observation_date) FILTER (WHERE m.value IS NOT NULL) AS first_valid_date,
 max(m.observation_date) FILTER (WHERE m.value IS NOT NULL) AS latest_valid_date
FROM reference.series_catalog c LEFT JOIN market.macro_latest m ON c.series_id=m.series_id AND m.source='fred_snapshot'
GROUP BY ALL;
CREATE VIEW IF NOT EXISTS analytics.rates_daily AS
WITH p AS (
 SELECT observation_date,
 max(value) FILTER (WHERE series_id='US_2Y') AS ust_2y,
 max(value) FILTER (WHERE series_id='US_5Y') AS ust_5y,
 max(value) FILTER (WHERE series_id='US_10Y') AS ust_10y,
 max(value) FILTER (WHERE series_id='US_30Y') AS ust_30y,
 max(value) FILTER (WHERE series_id='US_REAL_10Y') AS real_10y,
 max(value) FILTER (WHERE series_id='US_SOFR') AS sofr
 FROM market.macro_latest WHERE source='fred_snapshot' AND series_id IN ('US_2Y','US_5Y','US_10Y','US_30Y','US_REAL_10Y','US_SOFR') GROUP BY observation_date)
SELECT *,100*(ust_10y-ust_2y) AS slope_2s10s_bps,100*(ust_30y-ust_5y) AS slope_5s30s_bps,100*(2*ust_5y-ust_2y-ust_10y) AS fly_2s5s10s_bps,100*(ust_10y-real_10y) AS breakeven_10y_bps FROM p
WHERE coalesce(ust_2y,ust_5y,ust_10y,ust_30y,real_10y,sofr) IS NOT NULL;
CREATE VIEW IF NOT EXISTS analytics.credit_spreads_daily AS
SELECT series_id,observation_date,100*value AS spread_bps,
100*(value-lag(value,5) OVER w) AS change_5obs_bps,
100*(value-lag(value,20) OVER w) AS change_20obs_bps,
CASE WHEN count(*) OVER r=252 THEN (value-avg(value) OVER r)/nullif(stddev_samp(value) OVER r,0) END AS zscore_252obs
FROM market.macro_latest WHERE source='fred_snapshot' AND series_id IN ('US_IG_OAS','US_HY_OAS','US_BBB_OAS','US_BB_OAS','US_B_OAS','US_CCC_OAS') AND value IS NOT NULL
WINDOW w AS (PARTITION BY series_id ORDER BY observation_date), r AS (PARTITION BY series_id ORDER BY observation_date ROWS BETWEEN 251 PRECEDING AND CURRENT ROW);
CREATE VIEW IF NOT EXISTS analytics.credit_relative_daily AS
WITH p AS (SELECT observation_date,max(spread_bps) FILTER (WHERE series_id='US_HY_OAS') AS hy_oas_bps,max(spread_bps) FILTER (WHERE series_id='US_IG_OAS') AS ig_oas_bps,max(spread_bps) FILTER (WHERE series_id='US_CCC_OAS') AS ccc_oas_bps,max(spread_bps) FILTER (WHERE series_id='US_BB_OAS') AS bb_oas_bps FROM analytics.credit_spreads_daily GROUP BY observation_date)
SELECT *,hy_oas_bps-ig_oas_bps AS hy_ig_bps,ccc_oas_bps-bb_oas_bps AS ccc_bb_bps FROM p;
CREATE VIEW IF NOT EXISTS analytics.inflation_yoy AS
SELECT a.series_id,a.observation_date,a.value AS index_level,100*(a.value/nullif(b.value,0)-1) AS yoy_pct
FROM market.macro_latest a LEFT JOIN market.macro_latest b ON a.series_id=b.series_id AND a.source=b.source AND b.observation_date=(a.observation_date-INTERVAL '1 year')::DATE
WHERE a.source='fred_snapshot' AND a.series_id IN ('US_CPI','US_CORE_CPI','US_CORE_PCE') AND a.value IS NOT NULL;
INSERT INTO ops.schema_migrations(version) VALUES ('003_macro_analytics') ON CONFLICT DO NOTHING;
