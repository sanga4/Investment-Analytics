"""Private local research terminal. Start with: streamlit run research/app.py."""
import os
import sys
from pathlib import Path
from datetime import date, timedelta, datetime, timezone

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from research.queries import frame
from research.analytics import OAS_IDS, last_rows, common_price_index, display_name

st.set_page_config(page_title="Investment Analytics | Research", layout="wide",
                   initial_sidebar_state="expanded")
st.markdown("""
<style>
.block-container{padding-top:2rem;max-width:1450px}
[data-testid="stMetric"]{background:#161f2b;border:1px solid #2c3848;border-radius:10px;padding:14px 16px;}
[data-testid="stMetricLabel"]{font-weight:500;}
[data-testid="stSidebar"]{border-right:1px solid #2c3848;}
</style>
""", unsafe_allow_html=True)

DB = Path(os.environ.get("RESEARCH_DB", str(ROOT / "data" / "research-snapshot.duckdb"))).expanduser().resolve()
PAGES = ["Market monitor","Credit","Rates & curves","Macro & FX","Cross-asset","Issuer research","Data monitor"]
COLORS = ["#70d7cb","#e5b56a","#8ab5ff","#c393f3","#f08e83","#b1c4d4"]
st.sidebar.title("Investment Analytics")
st.sidebar.caption("Private research workspace · EOD data")
page = st.sidebar.radio("Workspace", PAGES, label_visibility="collapsed")
if not DB.is_file():
    st.title("Connect your research warehouse")
    st.info("No local snapshot yet. From the repository root, run python scripts/sync_research_snapshot.py, then refresh this page.")
    st.caption("The app reads a local DuckDB copy only. It does not accept credentials or make remote data requests.")
    st.stop()
version = DB.stat().st_mtime_ns
st.sidebar.caption("Local snapshot: " + datetime.fromtimestamp(DB.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"))
end = st.sidebar.date_input("Observation end", value=date.today(), max_value=date.today())
period = st.sidebar.selectbox("Lookback", ["3 months","1 year","3 years","5 years","10 years","All history"], index=1)
years = {"3 months":93,"1 year":366,"3 years":1096,"5 years":1827,"10 years":3653}
start = date(1900,1,1) if period=="All history" else end-timedelta(days=years[period])
st.sidebar.caption("Dates filter observations or reporting periods; only dedicated as-of views are point-in-time.")
if st.sidebar.button("Reload local snapshot"):
    st.cache_data.clear()
    st.rerun()

@st.cache_data(show_spinner=False, max_entries=100)
def cached(path, mtime, query_name, params):
    return frame(path, query_name, params)

def q(name, *params):
    try:
        return cached(str(DB), version, name, params)
    except Exception as exc:
        st.error("Research query unavailable: " + name + " (" + type(exc).__name__ + "). Sync the warehouse or check the schema version.")
        st.stop()

def fmt(x, decimals=2, suffix=""):
    return "—" if x is None or pd.isna(x) else f"{float(x):,.{decimals}f}{suffix}"

def title(name, subtitle):
    st.title(name)
    st.caption(subtitle)

def table(df, *, height=None):
    if df.empty:
        st.info("No observations for this filter.")
        return
    st.dataframe(df, hide_index=True, use_container_width=True, height=height)

def chart(df, x, y, *, color=None, ylabel="", height=330):
    if df.empty or not any(df[c].notna().any() for c in ([y] if isinstance(y,str) else y)):
        st.info("No observations for this chart.")
        return
    fig = px.line(df, x=x, y=y, color=color, color_discrete_sequence=COLORS)
    fig.update_layout(height=height, margin=dict(l=8,r=8,t=12,b=10), paper_bgcolor="rgba(0,0,0,0)",
                      plot_bgcolor="rgba(0,0,0,0)", xaxis_title=None, yaxis_title=ylabel,
                      legend=dict(orientation="h",yanchor="bottom",y=1.02,x=0,title_text=""),
                      hovermode="x unified")
    fig.update_xaxes(showgrid=False)
    fig.update_yaxes(gridcolor="rgba(127,152,178,0.17)", zeroline=False)
    st.plotly_chart(fig, use_container_width=True, config={"displaylogo":False})

def metric_cards(df, ids):
    lookup = df.set_index("series_id") if not df.empty else pd.DataFrame()
    for col, sid in zip(st.columns(len(ids)), ids):
        with col:
            if df.empty or sid not in lookup.index:
                st.metric(display_name(sid), "—")
                continue
            r = lookup.loc[sid]
            factor = 100 if sid in OAS_IDS else 1
            suffix = " bp" if sid in OAS_IDS else "%" if r["units"]=="percent" else ""
            st.metric(display_name(sid), fmt(r["value"]*factor,1 if factor==100 else 2,suffix),
                      delta=None if pd.isna(r["change"]) else fmt(r["change"]*100,1," bp") if r["units"]=="percent" else fmt(r["change"],2),
                      delta_color="off")
            st.caption("Observation " + str(pd.Timestamp(r["observation_date"]).date()))

def monitor():
    title("Market monitor", "Latest available observations · changes are versus the preceding valid observation, not real-time quotes.")
    ids = ["US_10Y","US_2Y","US_HY_OAS","US_IG_OAS","US_VIX"]
    metric_cards(q("monitor",ids,end), ids)
    left,right=st.columns(2)
    with left:
        st.subheader("Credit spreads")
        d=q("credit",["US_HY_OAS","US_IG_OAS"],start,end)
        if not d.empty: d["series_id"]=d.series_id.map(display_name)
        chart(d,"observation_date","spread_bps",color="series_id",ylabel="OAS · bp")
    with right:
        st.subheader("Treasury yields")
        chart(q("rates",start,end),"observation_date",["ust_2y","ust_10y","ust_30y"],ylabel="Yield · %")
    left,right=st.columns(2)
    with left:
        st.subheader("Inflation")
        chart(q("inflation",start,end),"observation_date","yoy_pct",color="series_id",ylabel="YoY · %")
    with right:
        st.subheader("Cross-asset prices")
        syms=["SPY","HYG","LQD","TLT","QQQ"]
        aligned=common_price_index(q("prices",syms,start,end),syms)
        chart(aligned.reset_index() if not aligned.empty else pd.DataFrame(),"trade_date",syms,ylabel="Adjusted-price index")
        if not aligned.empty: st.caption("100 at first common date: "+str(pd.Timestamp(aligned.index[0]).date()))
    st.subheader("Data coverage")
    table(q("provider_health"))

def credit():
    title("Credit monitor","FRED / ICE index OAS · spreads are basis points, not security-level quotes.")
    names=st.multiselect("Rating buckets",list(OAS_IDS),default=list(OAS_IDS),format_func=display_name)
    if not names: st.info("Select at least one index."); return
    df=q("credit",names,start,end)
    snapshot=last_rows(df,"series_id","observation_date")
    if not snapshot.empty:
        snapshot["series_id"]=snapshot.series_id.map(display_name)
        st.subheader("Latest index spreads")
        table(snapshot.rename(columns={"series_id":"Index","observation_date":"Observation date","spread_bps":"OAS (bp)",
                                       "change_5obs_bps":"5 obs Δ (bp)","change_20obs_bps":"20 obs Δ (bp)","zscore_252obs":"252 obs z-score"}))
    st.subheader("Spread history")
    if not df.empty: df["series_id"]=df.series_id.map(display_name)
    chart(df,"observation_date","spread_bps",color="series_id",ylabel="OAS · bp",height=420)
    a,b=st.columns(2)
    with a:
        st.subheader("Relative spread")
        chart(q("credit_relative",start,end),"observation_date",["hy_ig_bps","ccc_bb_bps"],ylabel="Difference · bp")
    with b:
        st.subheader("Historical z-score")
        chart(df,"observation_date","zscore_252obs",color="series_id",ylabel="Standard deviations")
    st.caption("Changes use 5/20 valid observations. Z-scores use 252 valid observations including the displayed date; missing windows remain null.")

def rates():
    title("Rates & curve analytics","Official Fed fitted zero-coupon and Treasury par curves; no mixing of compounding conventions.")
    cat=q("curve_catalog")
    if cat.empty: st.info("No yield curve data."); return
    keys=[(r.curve_id,r.source,r.compounding) for r in cat.itertuples()]
    default=next((i for i,k in enumerate(keys) if k[0]=="fed_nominal_zero"),0)
    key=st.selectbox("Curve",keys,index=default,format_func=lambda k:f"{k[0]} · {k[2]} · {k[1]}")
    lookback=st.selectbox("Compare with",["1 week earlier","1 month earlier","3 months earlier","1 year earlier"],index=1)
    offsets={"1 week earlier":7,"1 month earlier":30,"3 months earlier":90,"1 year earlier":365}
    current=q("curve",*key,end); prior=q("curve",*key,end-timedelta(days=offsets[lookback]))
    if current.empty:
        st.info("No curve on or before the selected observation date.")
    else:
        df=pd.concat([current,prior],ignore_index=True).drop_duplicates(["observation_date","tenor_months"])
        df["curve_date"]=df.observation_date.dt.strftime("%Y-%m-%d")
        chart(df,"tenor_years","yield_pct",color="curve_date",ylabel="Yield · %",height=420)
        st.caption("Tenor in years. Comparison dates are nearest available observations at or before the chosen dates.")
        if not prior.empty:
            comp=current[["tenor_months","yield_pct"]].merge(prior[["tenor_months","yield_pct"]],on="tenor_months",suffixes=("_current","_prior"))
            comp["change_bps"]=100*(comp.yield_pct_current-comp.yield_pct_prior)
            chart(comp,"tenor_months","change_bps",ylabel="Change · bp")
        if key[0] in ("fed_nominal_zero","fed_real_zero") and key[2]=="continuous_zero":
            a,b=st.columns(2)
            d=pd.Timestamp(current.observation_date.iloc[0]).date()
            with a:
                st.subheader("Implied forwards")
                chart(q("forward",key[0],d),"end_month","forward_pct",ylabel="Continuous forward · %")
            with b:
                st.subheader("Discount factors")
                chart(q("discount",key[0],d),"tenor_months","discount_factor",ylabel="Discount factor")
            st.caption("Forward and discount charts use tenor months and continuous-zero fitted yields.")
    df=q("rates",start,end)
    st.subheader("Rates history")
    a,b=st.columns(2)
    with a: chart(df,"observation_date",["ust_2y","ust_5y","ust_10y","ust_30y","sofr"],ylabel="Yield / rate · %")
    with b: chart(df,"observation_date",["slope_2s10s_bps","slope_5s30s_bps","breakeven_10y_bps"],ylabel="Basis points")

def macro():
    title("Macro & FX","Browse economic series and currencies. Latest snapshot data may contain subsequent revisions.")
    cat=q("macro_catalog")
    if cat.empty: st.info("No macro catalog."); return
    cats=sorted(cat.category.unique())
    category=st.selectbox("Category",cats,index=cats.index("fx") if "fx" in cats else 0)
    choices=cat[cat.category==category]
    ids=choices.series_id.tolist(); labels=dict(zip(choices.series_id,choices.name))
    sid=st.selectbox("Series",ids,format_func=lambda s:f"{labels[s]} ({s})")
    row=choices[choices.series_id==sid].iloc[0]
    view=st.radio("Vintage mode",["Latest snapshot","Point-in-time ALFRED"] if row.vintage_tracking else ["Latest snapshot"],horizontal=True)
    if view=="Point-in-time ALFRED":
        vintage=st.date_input("Information as of",value=end,max_value=date.today())
        df=q("vintage_history",vintage,sid,start,min(end,vintage))
        if not df.empty: df=df.rename(columns={"realtime_start":"vintage_start"})
        st.caption("Only observations available in the ALFRED validity interval on the date selected.")
    else:
        df=q("macro_history",sid,start,end)
        st.caption("Current revised observation history; snapshot vintage date is ingestion date, not original release date.")
    if not df.empty:
        st.metric(row["name"],fmt(df.value.iloc[-1],3))
        st.caption("Latest observation "+str(pd.Timestamp(df.observation_date.iloc[-1]).date())+" · "+row["units"])
    chart(df,"observation_date","value",ylabel=row["units"],height=420)
    table(df.sort_values("observation_date",ascending=False).head(100))
    if category=="inflation":
        st.subheader("Year-over-year inflation")
        chart(q("inflation",start,end),"observation_date","yoy_pct",color="series_id",ylabel="YoY · %")

def cross_asset():
    title("Cross-asset desk","EODHD adjusted prices · daily observations and coverage vary by ticker.")
    catalog=q("price_catalog")
    options=catalog.symbol.tolist()
    if not options: st.info("No price data yet."); return
    symbols=st.multiselect("Compare assets",options,default=[s for s in ("SPY","HYG","LQD","TLT","QQQ") if s in options],max_selections=8)
    if not symbols: st.info("Choose one or more tickers."); return
    df=q("prices",symbols,start,end)
    aligned=common_price_index(df,symbols)
    st.subheader("Common-date adjusted-price performance")
    chart(aligned.reset_index() if not aligned.empty else pd.DataFrame(),"trade_date",symbols,ylabel="Index · 100 at first shared date",height=420)
    if not aligned.empty:
        st.caption(f"Common date range: {pd.Timestamp(aligned.index[0]).date()} to {pd.Timestamp(aligned.index[-1]).date()} · {len(aligned)} observations. No forward fill; adjusted-price performance is not a guaranteed total-return series.")
        st.subheader("Window return (common observations)")
        table(pd.DataFrame({"symbol":symbols,"period_return_pct":((aligned.iloc[-1]-100)).reindex(symbols).values}))
    a,b=st.columns(2)
    with a:
        st.subheader("Drawdown from recorded peak")
        d=df.copy(); d["drawdown_pct"]=100*d.drawdown
        chart(d,"trade_date","drawdown_pct",color="symbol",ylabel="Drawdown · %")
    with b:
        st.subheader("20-observation realized volatility")
        d=df.copy(); d["vol_pct"]=100*d.realized_vol_20obs_annualized
        chart(d,"trade_date","vol_pct",color="symbol",ylabel="Annualized · %")
    rel=q("relative_prices",symbols,start,end)
    a,b=st.columns(2)
    with a:
        st.subheader("60-observation correlation vs SPY")
        chart(rel,"trade_date","corr_spy_60obs",color="symbol",ylabel="Correlation")
    with b:
        st.subheader("60-observation beta vs SPY")
        chart(rel,"trade_date","beta_spy_60obs",color="symbol",ylabel="Beta")
    st.subheader("Coverage and freshness")
    table(catalog[catalog.symbol.isin(symbols)])
    st.caption("Drawdown uses the running peak over available warehouse history, not the selected window. Rolling metrics use observations; stale tickers may lag the five refreshed daily.")

def issuer():
    title("Issuer research","SEC EDGAR · current filing-based financials marked as provisional; verify original statements before relying on metrics.")
    term=st.text_input("Search SEC ticker directory",placeholder="Ticker, issuer name or CIK")
    if term.strip(): table(q("issuer_search",term.strip(),term.strip(),term.strip()))
    cat=q("issuer_catalog")
    if cat.empty: st.info("No loaded issuer financials."); return
    ciks=cat.cik.tolist()
    label={r.cik:f"{r.symbol} — {r.name}" for r in cat.itertuples()}
    cik=st.selectbox("Issuer with financial data",ciks,format_func=lambda i:label[i])
    st.subheader(label[cik])
    tab1,tab2,tab3=st.tabs(["Annual / TTM","Balance sheet","As-of filing facts"])
    with tab1:
        a=q("issuer_annual",cik,start,end); t=q("issuer_ttm",cik,start,end)
        st.caption("Latest filed values in the warehouse, filtered by reporting period. TTM and EBITDA/FCF proxies use provisional XBRL mapping; current latest views may mix restatements.")
        c,d=st.columns(2)
        with c:
            st.subheader("Annual revenue & cash flow")
            chart(a,"period_end",["revenue","operating_cash_flow","free_cash_flow"],ylabel="USD")
        with d:
            st.subheader("Trailing 12-month profitability")
            chart(t,"period_end",["operating_income","net_income","free_cash_flow_proxy"],ylabel="USD")
        st.subheader("Annual metrics");table(a.sort_values("period_end",ascending=False))
        st.subheader("TTM metrics");table(t.sort_values("period_end",ascending=False))
    with tab2:
        b=q("issuer_balance",cik,start,end)
        st.subheader("Balance sheet and reported debt")
        chart(b,"period_end",["assets","liabilities","cash","reported_debt_components_sum","reported_net_debt_proxy"],ylabel="USD")
        st.caption("Reported debt sums only mapped debt components. Missing components remain null; these are not complete debt schedules, and leverage is not calculated.")
        table(b.sort_values("period_end",ascending=False))
    with tab3:
        cutoff=st.date_input("Filing information cutoff",value=end,max_value=date.today(),key="issuer_cutoff")
        st.caption("Normalized mapped facts from filings dated on or before the information cutoff. Ambiguous facts remain null; not a complete audited financial statement.")
        table(q("issuer_asof",cutoff,cik,start,min(end,cutoff)))

def health():
    title("Data monitor","Coverage and ingestion runs stored inside the private snapshot.")
    counts=q("facts_counts")
    col1,col2=st.columns([1,2])
    with col1:
        st.metric("Principal fact rows",f"{int(counts.records.sum()):,}")
        table(counts)
    with col2:
        st.subheader("Provider refresh status");table(q("provider_health"))
    st.subheader("Coverage")
    tabs=st.tabs(["Macro","Curves","ALFRED","Prices","SEC"])
    for tab,query in zip(tabs,("series_coverage","curve_catalog","alfred_coverage","price_catalog","sec_coverage")):
        with tab: table(q(query))
    st.subheader("Recent ingestion runs")
    table(q("recent_runs"),height=420)
    st.caption("Rows written counts processed observations, not necessarily newly inserted records. Failed isolated candidates may be recorded only in GitHub Actions logs.")

{"Market monitor":monitor,"Credit":credit,"Rates & curves":rates,"Macro & FX":macro,
 "Cross-asset":cross_asset,"Issuer research":issuer,"Data monitor":health}[page]()
