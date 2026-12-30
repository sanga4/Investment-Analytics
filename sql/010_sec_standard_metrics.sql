CREATE TABLE IF NOT EXISTS reference.sec_metric_map(metric VARCHAR,metric_type VARCHAR,tag VARCHAR,priority INTEGER,PRIMARY KEY(metric,tag));
INSERT INTO reference.sec_metric_map VALUES ('revenue','flow','RevenueFromContractWithCustomerExcludingAssessedTax',1),('revenue','flow','Revenues',2),('revenue','flow','SalesRevenueNet',3),('gross_profit','flow','GrossProfit',1),('cost_of_revenue','flow','CostOfRevenue',1),('cost_of_revenue','flow','CostOfGoodsAndServicesSold',2),('operating_income','flow','OperatingIncomeLoss',1),('net_income','flow','NetIncomeLoss',1),('net_income','flow','ProfitLoss',2),('income_tax','flow','IncomeTaxExpenseBenefit',1),('interest_expense','flow','InterestExpense',1),('interest_expense','flow','InterestAndDebtExpense',2),('depreciation_amortization','flow','DepreciationDepletionAndAmortization',1),('depreciation_amortization','flow','DepreciationDepletionAndAmortizationPropertyPlantAndEquipment',2),('operating_cash_flow','flow','NetCashProvidedByUsedInOperatingActivities',1),('capex','flow','PaymentsToAcquirePropertyPlantAndEquipment',1),('capex','flow','PaymentsToAcquireProductiveAssets',2),('assets','instant','Assets',1),('liabilities','instant','Liabilities',1),('equity','instant','StockholdersEquity',1),('cash','instant','CashAndCashEquivalentsAtCarryingValue',1),('current_assets','instant','AssetsCurrent',1),('current_liabilities','instant','LiabilitiesCurrent',1),('long_term_debt_current','instant','LongTermDebtCurrent',1),('long_term_debt_noncurrent','instant','LongTermDebtNoncurrent',1),('short_term_borrowings','instant','ShortTermBorrowings',1) ON CONFLICT DO NOTHING;
CREATE VIEW IF NOT EXISTS analytics.sec_standard_filing_facts AS
WITH grouped AS (
 SELECT f.cik,m.metric,m.metric_type,f.tag,m.priority,f.period_start_key,f.period_end,f.accession,f.filed_date,f.form,
 min(f.value) AS value,count(DISTINCT f.value) AS distinct_values
 FROM market.sec_xbrl_facts f JOIN reference.sec_metric_map m ON f.tag=m.tag
 WHERE f.taxonomy='us-gaap' AND f.unit='USD' AND f.form IN ('10-K','10-Q','10-K/A','10-Q/A') AND f.filed_date>=f.period_end
 AND ((m.metric_type='instant' AND f.period_start_key='instant') OR (m.metric_type='flow' AND try_cast(f.period_start_key AS DATE) IS NOT NULL))
 GROUP BY ALL
), ranked AS (
 SELECT *,row_number() OVER(PARTITION BY cik,metric,period_start_key,period_end,accession ORDER BY priority,tag) AS tag_rank FROM grouped
)
SELECT cik,metric,metric_type,tag,try_cast(period_start_key AS DATE) AS period_start,period_end,accession,filed_date,form,
 CASE WHEN distinct_values=1 THEN value END AS value,distinct_values>1 AS ambiguous,
 CASE WHEN metric_type='instant' THEN 'instant' WHEN date_diff('day',try_cast(period_start_key AS DATE),period_end)+1 BETWEEN 70 AND 110 THEN 'quarter'
 WHEN date_diff('day',try_cast(period_start_key AS DATE),period_end)+1 BETWEEN 150 AND 220 THEN 'half_year'
 WHEN date_diff('day',try_cast(period_start_key AS DATE),period_end)+1 BETWEEN 240 AND 310 THEN 'nine_month'
 WHEN date_diff('day',try_cast(period_start_key AS DATE),period_end)+1 BETWEEN 340 AND 380 THEN 'annual' ELSE 'other' END AS period_type
FROM ranked WHERE tag_rank=1;
CREATE MACRO IF NOT EXISTS analytics.sec_standard_asof(as_of_date) AS TABLE
SELECT * FROM analytics.sec_standard_filing_facts WHERE filed_date<=CAST(as_of_date AS DATE)
QUALIFY row_number() OVER(PARTITION BY cik,metric,period_start,period_end ORDER BY filed_date DESC,accession DESC)=1;
CREATE VIEW IF NOT EXISTS analytics.sec_standard_latest AS SELECT * FROM analytics.sec_standard_asof(current_date);
CREATE VIEW IF NOT EXISTS analytics.sec_annual_statement_long AS SELECT * FROM analytics.sec_standard_latest WHERE period_type IN ('annual','instant') AND NOT ambiguous;
CREATE VIEW IF NOT EXISTS analytics.sec_annual_metrics AS
WITH flows AS (SELECT cik,period_start,period_end,
 max(value) FILTER(WHERE metric='revenue') AS revenue,
 max(value) FILTER(WHERE metric='gross_profit') AS gross_profit,
 max(value) FILTER(WHERE metric='operating_income') AS operating_income,
 max(value) FILTER(WHERE metric='net_income') AS net_income,
 max(value) FILTER(WHERE metric='depreciation_amortization' AND tag='DepreciationDepletionAndAmortization') AS depreciation_amortization,
 max(value) FILTER(WHERE metric='operating_cash_flow') AS operating_cash_flow,
 max(value) FILTER(WHERE metric='capex' AND tag='PaymentsToAcquirePropertyPlantAndEquipment') AS capex,
 max(filed_date) AS latest_filed
 FROM analytics.sec_standard_latest WHERE period_type='annual' AND NOT ambiguous GROUP BY cik,period_start,period_end)
SELECT *,operating_cash_flow-capex AS free_cash_flow, operating_income+depreciation_amortization AS ebitda_proxy,
 gross_profit/nullif(revenue,0) AS gross_margin,operating_income/nullif(revenue,0) AS operating_margin,
 net_income/nullif(revenue,0) AS net_margin FROM flows;
CREATE VIEW IF NOT EXISTS analytics.sec_quarterly_flows AS
WITH current_facts AS (SELECT * FROM analytics.sec_standard_latest WHERE NOT ambiguous AND value IS NOT NULL),
 derived AS (
 SELECT a.cik,a.metric,a.period_end,b.period_end+INTERVAL '1 day' AS period_start,a.value-b.value AS value,
 greatest(a.filed_date,b.filed_date) AS available_date,'ytd_difference' AS method,a.accession,b.accession AS prior_accession
 FROM current_facts a JOIN current_facts b ON a.cik=b.cik AND a.metric=b.metric AND a.tag=b.tag AND a.period_start=b.period_start
 AND date_diff('day',b.period_end,a.period_end) BETWEEN 70 AND 110
 AND ((a.period_type='half_year' AND b.period_type='quarter') OR (a.period_type='nine_month' AND b.period_type='half_year') OR (a.period_type='annual' AND b.period_type='nine_month'))
 ), candidates AS (
 SELECT cik,metric,period_end,period_start,value,filed_date AS available_date,'reported_quarter' AS method,accession,NULL::VARCHAR AS prior_accession FROM current_facts WHERE period_type='quarter'
 UNION ALL SELECT cik,metric,period_end,period_start::DATE,value,available_date,method,accession,prior_accession FROM derived
 )
SELECT * FROM candidates QUALIFY row_number() OVER(PARTITION BY cik,metric,period_end ORDER BY available_date DESC,CASE WHEN method='reported_quarter' THEN 0 ELSE 1 END,accession DESC,period_start DESC)=1;
CREATE VIEW IF NOT EXISTS analytics.sec_ttm_flows AS
WITH q AS (SELECT *,lag(period_end) OVER w AS previous_end FROM analytics.sec_quarterly_flows WINDOW w AS(PARTITION BY cik,metric ORDER BY period_end)),
 t AS (SELECT *,sum(value) OVER w AS rolling_sum,count(*) OVER w AS quarters, min(period_start) OVER w AS ttm_start,max(available_date) OVER w AS ttm_available,
 sum(CASE WHEN previous_end IS NOT NULL AND date_diff('day',previous_end,period_end) BETWEEN 70 AND 110 AND period_start=previous_end+INTERVAL '1 day' THEN 1 ELSE 0 END) OVER w3 AS contiguous_links
 FROM q WINDOW w AS(PARTITION BY cik,metric ORDER BY period_end ROWS BETWEEN 3 PRECEDING AND CURRENT ROW),
 w3 AS(PARTITION BY cik,metric ORDER BY period_end ROWS BETWEEN 2 PRECEDING AND CURRENT ROW))
SELECT cik,metric,ttm_start,period_end,ttm_available,rolling_sum AS ttm_value FROM t WHERE quarters=4 AND contiguous_links=3 AND date_diff('day',ttm_start,period_end)+1 BETWEEN 340 AND 380;
INSERT INTO ops.schema_migrations(version) VALUES ('010_sec_standard_metrics') ON CONFLICT DO NOTHING;