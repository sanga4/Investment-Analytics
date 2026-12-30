"""Fixed, parameterized read-only queries for the analyst interface."""
from pathlib import Path
import duckdb

QUERIES = {
    "macro_catalog": """
        SELECT series_id, name, category, units, frequency, vintage_tracking
        FROM reference.series_catalog WHERE enabled AND provider_id='fred'
        ORDER BY category, name
    """,
    "monitor": """
        WITH selected AS (
          SELECT m.series_id, c.name, c.units, m.observation_date, m.value,
                 m.value-lag(m.value) OVER (PARTITION BY m.series_id ORDER BY m.observation_date) AS change
          FROM market.macro_latest m JOIN reference.series_catalog c USING(series_id)
          WHERE m.source='fred_snapshot' AND m.value IS NOT NULL
            AND m.series_id IN (SELECT unnest(?)) AND m.observation_date <= ?
        )
        SELECT * FROM selected QUALIFY row_number() OVER (PARTITION BY series_id ORDER BY observation_date DESC)=1
        ORDER BY series_id
    """,
    "macro_history": """
        SELECT observation_date, value, vintage_date
        FROM market.macro_latest WHERE source='fred_snapshot' AND series_id=?
          AND observation_date BETWEEN ? AND ? AND value IS NOT NULL ORDER BY observation_date
    """,
    "vintage_history": """
        SELECT observation_date, value, realtime_start, CAST(realtime_end AS VARCHAR) AS realtime_end
        FROM analytics.alfred_asof(?) WHERE series_id=? AND observation_date BETWEEN ? AND ?
          AND value IS NOT NULL ORDER BY observation_date
    """,
    "inflation": """
        SELECT series_id, observation_date, yoy_pct FROM analytics.inflation_yoy
        WHERE observation_date BETWEEN ? AND ? AND yoy_pct IS NOT NULL ORDER BY observation_date, series_id
    """,
    "credit": """
        SELECT * FROM analytics.credit_spreads_daily
        WHERE series_id IN (SELECT unnest(?)) AND observation_date BETWEEN ? AND ?
        ORDER BY observation_date,series_id
    """,
    "credit_relative": """
        SELECT observation_date,hy_ig_bps,ccc_bb_bps FROM analytics.credit_relative_daily
        WHERE observation_date BETWEEN ? AND ? ORDER BY observation_date
    """,
    "rates": """
        SELECT observation_date,ust_2y,ust_5y,ust_10y,ust_30y,real_10y,sofr,
               slope_2s10s_bps,slope_5s30s_bps,fly_2s5s10s_bps,breakeven_10y_bps
        FROM analytics.rates_daily WHERE observation_date BETWEEN ? AND ? ORDER BY observation_date
    """,
    "curve_catalog": "SELECT * FROM analytics.curve_coverage ORDER BY curve_id, source, compounding",
    "curve": """
        WITH p AS (SELECT curve_id,observation_date,tenor_months,tenor_months/12.0 AS tenor_years,yield_pct,source,compounding
                   FROM market.curve_points WHERE curve_id=? AND source=? AND compounding=? AND observation_date<=?)
        SELECT * FROM p WHERE observation_date=(SELECT max(observation_date) FROM p) ORDER BY tenor_months
    """,
    "forward": """
        SELECT start_month,end_month,forward_pct FROM analytics.zero_forward_rates
        WHERE curve_id=? AND observation_date=? ORDER BY end_month
    """,
    "discount": """
        SELECT tenor_months,yield_pct,discount_factor FROM analytics.discount_factors
        WHERE curve_id=? AND observation_date=? ORDER BY tenor_months
    """,
    "price_catalog": """
        SELECT symbol,asset_class,source,"rows",first_date,latest_date FROM analytics.security_price_coverage
        WHERE source='eodhd' ORDER BY symbol
    """,
    "prices": """
        SELECT i.symbol,r.trade_date,r.adjusted_close,r.close,r.return_1obs,r.drawdown,r.realized_vol_20obs_annualized
        FROM analytics.asset_returns_daily r JOIN reference.instruments i USING(instrument_id)
        WHERE r.source='eodhd' AND i.symbol IN (SELECT unnest(?)) AND r.trade_date BETWEEN ? AND ?
        ORDER BY r.trade_date,i.symbol
    """,
    "relative_prices": """
        SELECT symbol,trade_date,corr_spy_60obs,beta_spy_60obs FROM analytics.etf_cross_asset_daily
        WHERE symbol IN (SELECT unnest(?)) AND trade_date BETWEEN ? AND ? ORDER BY trade_date,symbol
    """,
    "issuer_catalog": """
        SELECT u.cik,u.symbol,s.name FROM reference.sec_universe u JOIN reference.sec_issuers s USING(cik)
        WHERE EXISTS (SELECT 1 FROM market.sec_xbrl_facts f WHERE f.cik=u.cik)
        ORDER BY u.symbol
    """,
    "issuer_search": """
        SELECT d.cik,d.symbol,d.name, EXISTS(SELECT 1 FROM market.sec_xbrl_facts f WHERE f.cik=d.cik) AS financials_loaded
        FROM reference.sec_ticker_directory d
        WHERE contains(lower(d.symbol),lower(?)) OR contains(lower(d.name),lower(?)) OR contains(d.cik,?)
        ORDER BY financials_loaded DESC,d.symbol,d.cik LIMIT 100
    """,
    "issuer_annual": """
        SELECT period_end,revenue,gross_profit,operating_income,net_income,ebitda_proxy,operating_cash_flow,capex,
               free_cash_flow,gross_margin,operating_margin,net_margin,latest_filed
        FROM analytics.sec_annual_metrics WHERE cik=? AND period_end BETWEEN ? AND ? ORDER BY period_end
    """,
    "issuer_ttm": """
        SELECT period_end,ttm_start,revenue,operating_income,net_income,operating_cash_flow,capex,
               free_cash_flow_proxy,gross_margin,operating_margin,net_margin,latest_component_filed
        FROM analytics.sec_ttm_metrics WHERE cik=? AND period_end BETWEEN ? AND ? ORDER BY period_end
    """,
    "issuer_balance": """
        SELECT period_end,assets,liabilities,equity,cash,current_assets,current_liabilities,
               long_term_debt_current,long_term_debt_noncurrent,short_term_borrowings,
               current_ratio,reported_debt_components_sum,reported_net_debt_proxy,liabilities_to_assets,latest_component_filed
        FROM analytics.sec_balance_sheet_metrics WHERE cik=? AND period_end BETWEEN ? AND ? ORDER BY period_end
    """,
    "issuer_asof": """
        SELECT metric,period_type,period_start,period_end,value,tag,form,filed_date,accession,ambiguous
        FROM analytics.sec_standard_asof(?) WHERE cik=? AND period_end BETWEEN ? AND ?
        ORDER BY period_end DESC, metric, period_type LIMIT 3000
    """,
    "series_coverage": "SELECT * FROM analytics.series_coverage ORDER BY category,series_id",
    "alfred_coverage": "SELECT * FROM analytics.alfred_coverage ORDER BY series_id",
    "sec_coverage": "SELECT * FROM analytics.sec_fact_coverage ORDER BY cik,taxonomy",
    "recent_runs": """
        SELECT provider_id,dataset,started_at,finished_at,status,rows_written
        FROM ops.ingestion_runs ORDER BY started_at DESC LIMIT 150
    """,
    "provider_health": """
        SELECT provider_id, count(*) FILTER (WHERE status='success') AS successful_runs,
               count(*) FILTER (WHERE status='failed') AS failed_runs,
               max(finished_at) FILTER (WHERE status='success') AS last_success
        FROM ops.ingestion_runs GROUP BY provider_id ORDER BY provider_id
    """,
    "facts_counts": """
        SELECT 'Macro snapshots' AS dataset,count(*) AS records FROM market.macro_observations
        UNION ALL SELECT 'Official curve points',count(*) FROM market.curve_points
        UNION ALL SELECT 'ALFRED vintage observations',count(*) FROM market.alfred_observations
        UNION ALL SELECT 'End-of-day prices',count(*) FROM market.prices_daily
        UNION ALL SELECT 'SEC XBRL facts',count(*) FROM market.sec_xbrl_facts
    """,
}

def frame(path, name, params=()):
    """Each read uses its own restricted connection; never accept ad-hoc SQL from UI."""
    p = Path(path)
    if not p.is_file() or p.suffix != ".duckdb":
        raise FileNotFoundError("Local warehouse snapshot missing")
    if name not in QUERIES:
        raise ValueError("Unknown research query")
    with duckdb.connect(str(p), read_only=True, config={"enable_external_access": "false", "threads": "4"}) as con:
        return con.execute(QUERIES[name], list(params)).fetchdf()
