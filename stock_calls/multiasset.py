"""Multi-asset strategies on funds: stocks, bonds, gold, silver, commodities, real estate.

Prices are split-adjusted (no dividends), so we add each fund's typical dividend/interest
yield as a daily "carry" while it is held, and T-bill interest while in cash. These are
approximations; the comparisons between strategies are what matter.
All strategies rebalance at month-end closes, except "index dip-buying" (daily).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

CARRY = {"SPY": .018, "QQQ": .007, "IWM": .013, "EFA": .028, "EEM": .023, "TLT": .030, "IEF": .023,
         "GLD": 0, "SLV": 0, "DBC": 0, "USO": 0, "VNQ": .038}
# rough average 3-month T-bill yield by year
TBILL = {2007: .044, 2008: .014, 2009: .0015, 2010: .0014, 2011: .0005, 2012: .0009, 2013: .0006, 2014: .0003,
         2015: .0005, 2016: .0032, 2017: .0093, 2018: .0194, 2019: .0206, 2020: .0036, 2021: .0005, 2022: .0204,
         2023: .0507, 2024: .0497, 2025: .042, 2026: .038}


def daily_returns(etf: dict[str, pd.DataFrame]) -> pd.DataFrame:
    px = pd.DataFrame({s: d["close"] for s, d in etf.items()}).sort_index().ffill()
    r = px.pct_change()
    r = r.mask(r.abs() > 0.5, 0.0)  # bad split adjustments in the raw data (e.g. EEM 2008)
    for s in r.columns:
        r[s] += CARRY.get(s, 0) / 252
    r["CASH"] = [TBILL.get(d.year, .02) / 252 for d in r.index]
    return r.iloc[1:]


def run_weights(r: pd.DataFrame, weights: pd.DataFrame) -> pd.Series:
    """weights: month-end target weights (index = month-end dates); held over the next month."""
    w = weights.reindex(r.index).shift(1).ffill().fillna(0)
    w = w.reindex(columns=r.columns, fill_value=0)
    return (w * r).sum(axis=1)


def month_ends(r: pd.DataFrame) -> pd.DatetimeIndex:
    s = pd.Series(r.index, index=r.index)
    return pd.DatetimeIndex(s.groupby([r.index.year, r.index.month]).last().values)


def strategies(r: pd.DataFrame) -> dict[str, pd.Series]:
    price = (1 + r.drop(columns="CASH")).cumprod()
    me = month_ends(r)
    pm = price.loc[me]
    sma10 = pm.rolling(10).mean()
    out = {}

    def W(d):
        return pd.DataFrame(d, index=me).fillna(0)

    out["S&P 500, buy and hold"] = r["SPY"]
    out["60/40 stocks/bonds"] = run_weights(r, W({"SPY": .6, "IEF": .4}))
    out["All-weather style (stocks, bonds, gold, commodities)"] = run_weights(r, W({"SPY": .30, "TLT": .40, "IEF": .15, "GLD": .075, "DBC": .075}))
    out["Permanent portfolio (stocks, long bonds, gold, cash)"] = run_weights(r, W({"SPY": .25, "TLT": .25, "GLD": .25, "CASH": .25}))
    # Trend following on the S&P 500: hold when above its 10-month average, else T-bills
    on = (pm["SPY"] > sma10["SPY"]).astype(float)
    out["S&P 500 with trend filter"] = run_weights(r, pd.DataFrame({"SPY": on, "CASH": 1 - on}))
    # GTAA (Faber): 5 assets x 20%, each held only above its 10-month average
    five = ["SPY", "EFA", "IEF", "DBC", "VNQ"]
    w = pd.DataFrame(0.0, index=me, columns=list(r.columns))
    for a in five:
        hold = (pm[a] > sma10[a]).astype(float) * 0.2
        w[a] = hold
        w["CASH"] += 0.2 - hold
    out["5 assets with trend filter (Faber)"] = run_weights(r, w)
    # Dual momentum (Antonacci GEM)
    r12 = pm / pm.shift(12) - 1
    cash12 = pd.Series([sum(TBILL.get(y, .02) for y in [d.year]) for d in me], index=me)
    w = pd.DataFrame(0.0, index=me, columns=list(r.columns))
    for d in me:
        if pd.isna(r12.loc[d, "SPY"]):
            continue
        if r12.loc[d, "SPY"] > cash12.loc[d]:
            w.loc[d, "SPY" if r12.loc[d, "SPY"] >= r12.loc[d, "EFA"] else "EFA"] = 1
        else:
            w.loc[d, "IEF"] = 1
    out["Dual momentum (US vs world stocks, else bonds)"] = run_weights(r, w)
    # Rotation: top 3 of all funds by 6-month return, each only if above its 10-month average
    r6 = pm / pm.shift(6) - 1
    w = pd.DataFrame(0.0, index=me, columns=list(r.columns))
    for d in me:
        row = r6.loc[d].dropna()
        if row.empty:
            continue
        for a in row.sort_values(ascending=False).index[:3]:
            if pm.loc[d, a] > sma10.loc[d, a]:
                w.loc[d, a] = 1 / 3
            else:
                w.loc[d, "CASH"] += 1 / 3
    out["Rotation: best 3 funds each month"] = run_weights(r, w)
    # Gold alone, and gold with trend filter
    out["Gold, buy and hold"] = r["GLD"]
    on = (pm["GLD"] > sma10["GLD"]).astype(float)
    out["Gold with trend filter"] = run_weights(r, pd.DataFrame({"GLD": on, "CASH": 1 - on}))
    out["Silver, buy and hold"] = r["SLV"]
    return out


def index_dips(etf: dict[str, pd.DataFrame], sym: str = "SPY") -> pd.Series:
    """Daily: buy the index at the close when its 2-day RSI < 10 and it is above its 200-day
    average; sell at the first close above the 5-day average. T-bills otherwise."""
    from .dips import rsi
    c = etf[sym]["close"]
    r = c.pct_change().fillna(0) + CARRY.get(sym, 0) / 252
    sig = (rsi(c, 2) < 10) & (c > c.rolling(200).mean())
    ma5 = c.rolling(5).mean()
    pos = pd.Series(0.0, index=c.index)
    holding = False
    for i in range(1, len(c)):
        if holding:
            pos.iloc[i] = 1.0
            if c.iloc[i] > ma5.iloc[i]:
                holding = False
        elif sig.iloc[i - 1] if i > 0 else False:
            pass
        if not holding and sig.iloc[i]:
            holding = True
    held = pos.shift(1).fillna(0)
    cash = pd.Series([TBILL.get(d.year, .02) / 252 for d in c.index], index=c.index)
    trades = (held.diff() == 1).sum()
    out = held * r + (1 - held) * cash - (held.diff().abs().fillna(0) * 0.0005)
    out.attrs["trades"] = int(trades)
    out.attrs["time_in_market"] = float(held.mean())
    return out.iloc[1:]


def stats(ret: pd.Series, start_value: float = 10000.0) -> dict:
    ret = ret.dropna()
    eq = (1 + ret).cumprod()
    yrs = (ret.index[-1] - ret.index[0]).days / 365.25
    cagr = eq.iloc[-1] ** (1 / yrs) - 1
    dd = (eq / eq.cummax() - 1).min()
    vol = ret.std() * np.sqrt(252)
    yr = (1 + ret).groupby(ret.index.year).prod() - 1
    return {"cagr_pct": round(cagr * 100, 1), "max_drawdown_pct": round(dd * 100, 1), "vol_pct": round(vol * 100, 1),
            "worst_year_pct": round(yr.min() * 100, 1), "best_year_pct": round(yr.max() * 100, 1),
            "end_value": round(start_value * eq.iloc[-1], 0), "years": round(yrs, 1),
            "return_per_risk": round(cagr / vol, 2) if vol else None,
            "by_year": {int(k): round(float(v) * 100, 1) for k, v in yr.items()}}
