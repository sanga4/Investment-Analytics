CREATE VIEW IF NOT EXISTS analytics.sec_ttm_metrics AS
WITH p AS (SELECT cik,ttm_start,period_end,
max(ttm_value) FILTER (WHERE metric='revenue') AS revenue,
max(ttm_value) FILTER (WHERE metric='gross_profit') AS gross_profit,
max(ttm_value) FILTER (WHERE metric='operating_income') AS operating_income,
max(ttm_value) FILTER (WHERE metric='net_income') AS net_income,
max(ttm_value) FILTER (WHERE metric='operating_cash_flow') AS operating_cash_flow,
max(ttm_value) FILTER (WHERE metric='capex') AS capex,
max(ttm_available) AS latest_component_filed
FROM analytics.sec_ttm_flows GROUP BY cik,ttm_start,period_end)
SELECT *,operating_cash_flow-capex AS free_cash_flow_proxy,
gross_profit/nullif(revenue,0) AS gross_margin,operating_income/nullif(revenue,0) AS operating_margin,net_income/nullif(revenue,0) AS net_margin FROM p;
CREATE VIEW IF NOT EXISTS analytics.sec_balance_sheet_metrics AS
WITH p AS (SELECT cik,period_end,max(value) FILTER(WHERE metric='assets') AS assets,
max(value) FILTER(WHERE metric='liabilities') AS liabilities,max(value) FILTER(WHERE metric='equity') AS equity,
max(value) FILTER(WHERE metric='cash') AS cash,max(value) FILTER(WHERE metric='current_assets') AS current_assets,
max(value) FILTER(WHERE metric='current_liabilities') AS current_liabilities,
max(value) FILTER(WHERE metric='long_term_debt_current') AS long_term_debt_current,
max(value) FILTER(WHERE metric='long_term_debt_noncurrent') AS long_term_debt_noncurrent,
max(value) FILTER(WHERE metric='short_term_borrowings') AS short_term_borrowings,
max(filed_date) AS latest_component_filed
FROM analytics.sec_standard_latest WHERE period_type='instant' AND NOT ambiguous GROUP BY cik,period_end)
SELECT *,current_assets/nullif(current_liabilities,0) AS current_ratio,
long_term_debt_current+long_term_debt_noncurrent+short_term_borrowings AS reported_debt_components_sum,
long_term_debt_current+long_term_debt_noncurrent+short_term_borrowings-cash AS reported_net_debt_proxy,
liabilities/nullif(assets,0) AS liabilities_to_assets FROM p;
CREATE VIEW IF NOT EXISTS analytics.etf_cross_asset_daily AS
WITH r AS (SELECT i.symbol,p.trade_date,p.source,p.adjusted_close,lag(p.trade_date) OVER w AS previous_date, p.adjusted_close/nullif(lag(p.adjusted_close) OVER w,0)-1 AS ret
FROM market.prices_daily p JOIN reference.instruments i USING(instrument_id) WHERE p.source='eodhd' AND p.adjusted_close>0
WINDOW w AS (PARTITION BY i.instrument_id,p.source ORDER BY p.trade_date)),
 pairs AS (SELECT a.symbol,a.trade_date,a.ret,b.ret AS spy_return FROM r a JOIN r b ON a.trade_date=b.trade_date AND a.previous_date=b.previous_date AND b.symbol='SPY' WHERE a.ret IS NOT NULL AND b.ret IS NOT NULL)
SELECT *,CASE WHEN count(*) OVER w=60 THEN corr(ret,spy_return) OVER w END AS corr_spy_60obs,
CASE WHEN count(*) OVER w=60 THEN covar_samp(ret,spy_return) OVER w/nullif(var_samp(spy_return) OVER w,0) END AS beta_spy_60obs
FROM pairs WINDOW w AS (PARTITION BY symbol ORDER BY trade_date ROWS BETWEEN 59 PRECEDING AND CURRENT ROW);
INSERT INTO ops.schema_migrations(version) VALUES ('011_ttm_cross_asset') ON CONFLICT DO NOTHING;