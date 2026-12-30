"""Pure research transformations; tests cover dates, gaps and return denominators."""
import pandas as pd

OAS_IDS = ("US_IG_OAS","US_HY_OAS","US_BBB_OAS","US_BB_OAS","US_B_OAS","US_CCC_OAS")
NAMES = {"US_IG_OAS":"IG", "US_HY_OAS":"HY", "US_BBB_OAS":"BBB", "US_BB_OAS":"BB",
         "US_B_OAS":"B", "US_CCC_OAS":"CCC and below","US_2Y":"2Y Treasury",
         "US_5Y":"5Y Treasury","US_10Y":"10Y Treasury","US_30Y":"30Y Treasury",
         "US_REAL_10Y":"10Y real yield","US_SOFR":"SOFR","US_VIX":"VIX"}

def last_rows(frame, group, date):
    """Latest actual observation per series; never forward-fill."""
    return frame.sort_values(date).drop_duplicates(group, keep="last").reset_index(drop=True)

def common_price_index(frame, symbols):
    """Rebase prices to 100 on first shared observation; don't fill missing dates."""
    if frame.empty or not symbols:
        return pd.DataFrame()
    pivot = frame.pivot(index="trade_date", columns="symbol", values="adjusted_close")
    if any(s not in pivot.columns for s in symbols):
        return pd.DataFrame()
    aligned = pivot[list(symbols)].dropna().sort_index()
    if aligned.empty or (aligned.iloc[0] <= 0).any():
        return pd.DataFrame()
    return aligned.div(aligned.iloc[0]).mul(100)

def display_name(series_id):
    return NAMES.get(series_id, series_id)
