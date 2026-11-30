"""Backtest: would the price-based signals have worked in the past?

Replays daily history (default 5 years) for every covered stock. All measurements use
only data available on that day (no peeking). Returns are measured against SPY
("did it beat the S&P 500?"), over 5 trading days (1 week) and 21 (1 month).

Two kinds of test:

1. Factors (the model's ranking ingredients): every Friday, rank all stocks on the factor
   and check whether the top fifth beat the bottom fifth over the next week / month.
   Reported: spread (top minus bottom, % per period), hit rate of the top fifth vs SPY,
   and a t-stat (|t| >= 2 means unlikely to be luck).

2. Setups (event studies, incl. turnaround candidates): every time a setup fires on a
   stock (at most once per 10 trading days per stock), record what happened next.
   Reported: number of cases, % that beat SPY, average excess return, t-stat, and the
   same numbers for "all days" as the baseline to compare against.

Limits, stated plainly: price data only (no historical fundamentals or analyst data);
the stock list is today's list, so stocks that went bust are missing (survivorship
bias makes everything look a bit better than reality); no trading costs.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

H = {"week": 5, "month": 21}


def panel(hist: dict[str, pd.DataFrame], field: str) -> pd.DataFrame:
    return pd.DataFrame({s: df[field] for s, df in hist.items()}).sort_index()


def rsi(close: pd.DataFrame, n: int = 14) -> pd.DataFrame:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def features(close: pd.DataFrame, opn: pd.DataFrame, vol: pd.DataFrame) -> dict[str, pd.DataFrame]:
    r1 = close.pct_change()
    sd20 = r1.rolling(20).std()
    ma20, ma50, ma200 = (close.rolling(n).mean() for n in (20, 50, 200))
    vavg = vol.rolling(20).mean().shift(1)
    rs = rsi(close)
    f = {
        "rsi": rs,
        "mom_1m": close / close.shift(21) - 1,
        "mom_12_1": close.shift(21) / close.shift(252) - 1,
        "trend": close / ma200 - 1,
        "pos_52w": (close - close.rolling(252).min()) / (close.rolling(252).max() - close.rolling(252).min()),
    }
    below50 = (close < ma50).astype(float).rolling(20).sum()
    down = r1 < 0
    streak = _runs(down)
    big_up = (r1 > 2 * sd20.shift(1)) & (vol > 1.5 * vavg)
    cross20 = (close > ma20) & (close.shift(1) <= ma20.shift(1))
    gap = opn / close.shift(1) - 1
    low20 = close.rolling(20).min()
    hi63 = close.rolling(63).max()
    dd = close / hi63 - 1
    s = {}
    # The current dashboard turnaround detector
    s["turnaround (current rule)"] = (below50 >= 15) & (big_up | cross20)
    # Gap up after 3+ down days (often news)
    s["gap-up after 3+ down days"] = (streak.shift(1) >= 3) & (gap > 0.02)
    # Oversold and turning: RSI was under 30 within the last 10 days, now back above 35
    s["oversold, RSI turning up"] = (rs.rolling(10).min() < 30) & (rs > 35) & (rs.shift(1) <= 35)
    # Selling exhaustion: fell 15%+ from 3-month high, no new 20-day low for 10 days, back above 20-day avg
    s["stopped falling (higher low)"] = (dd.shift(10) < -0.15) & (low20 == low20.shift(10)) & cross20
    # Pullback inside an uptrend (buy-the-dip): strong 12-month, above 200-day, but RSI < 35
    s["dip in an uptrend"] = (f["mom_12_1"] > 0.10) & (close > ma200) & (rs < 35) & (rs.shift(1) >= 35)
    # Falling knife, for contrast: down 25%+ in 3 months and still making new lows
    s["falling knife (new lows)"] = (dd < -0.25) & (close <= low20) & (close.shift(1) > low20.shift(1))
    # Long losing streak (5+ down days), as shown on the dashboard
    s["5+ down days in a row"] = (streak == 5)
    # Turnaround only when the 12-month trend is still up (a pause, not a collapse)
    s["turnaround in a 12-month uptrend"] = s["turnaround (current rule)"] & (f["mom_12_1"] > 0)
    s["turnaround in a 12-month downtrend"] = s["turnaround (current rule)"] & (f["mom_12_1"] <= 0)
    return {"factors": f, "setups": s}


def _runs(mask: pd.DataFrame) -> pd.DataFrame:
    out = {}
    for c in mask.columns:
        m = mask[c].fillna(False)
        out[c] = m.groupby((~m).cumsum()).cumsum()
    return pd.DataFrame(out)


def excess_fwd(close: pd.DataFrame, bench: pd.Series, n: int) -> pd.DataFrame:
    fwd = close.shift(-n) / close - 1
    b = bench.shift(-n) / bench - 1
    return fwd.sub(b, axis=0)


def factor_test(fac: pd.DataFrame, ex: pd.DataFrame, n: int, sign: float = 1.0) -> dict:
    dates = fac.index[252::5]  # weekly, after a year of warm-up
    spreads, hits = [], []
    for d in dates:
        x, y = fac.loc[d] * sign, ex.loc[d]
        ok = x.notna() & y.notna()
        if ok.sum() < 25:
            continue
        x, y = x[ok], y[ok]
        q = x.rank(pct=True)
        top, bot = y[q > 0.8], y[q <= 0.2]
        spreads.append(top.mean() - bot.mean())
        hits.append((top > 0).mean())
    sp = pd.Series(spreads)
    # Overlapping monthly windows inflate t; scale by sqrt(overlap) to stay honest
    t = sp.mean() / (sp.std(ddof=1) / np.sqrt(len(sp))) / np.sqrt(max(1, n / 5)) if len(sp) > 2 else np.nan
    return {"periods": len(sp), "spread_pct": round(sp.mean() * 100, 2), "top_hit_pct": round(float(np.mean(hits)) * 100, 1), "t": round(float(t), 2)}


def setup_test(mask: pd.DataFrame, ex: pd.DataFrame, gap: int = 10) -> dict:
    vals = []
    for c in mask.columns:
        m = mask[c].fillna(False).to_numpy()
        y = ex[c].to_numpy()
        last = -10**9
        for i in np.flatnonzero(m):
            if i < 252 or i - last < gap or np.isnan(y[i]):
                continue
            vals.append(y[i]); last = i
    v = pd.Series(vals, dtype=float)
    if len(v) < 5:
        return {"cases": len(v)}
    return {"cases": len(v), "beat_spy_pct": round((v > 0).mean() * 100, 1), "avg_excess_pct": round(v.mean() * 100, 2),
            "median_excess_pct": round(v.median() * 100, 2), "t": round(v.mean() / (v.std(ddof=1) / np.sqrt(len(v))), 2)}


def run(hist: dict[str, pd.DataFrame], bench: str = "SPY") -> dict:
    hist = {s: d for s, d in hist.items() if len(d) > 300}
    close, opn, vol = panel(hist, "close"), panel(hist, "open"), panel(hist, "volume")
    spy = close[bench]
    stocks = [c for c in close.columns if c != bench]
    close, opn, vol = close[stocks], opn[stocks], vol[stocks]
    F = features(close, opn, vol)
    out = {"start": str(close.index[252].date()), "end": str(close.index[-1].date()), "stocks": len(stocks), "factors": {}, "setups": {}, "baseline": {}}
    # direction the model uses: + means "higher is better"
    model_sign = {"rsi": -1, "mom_1m": -1, "mom_12_1": 1, "trend": 1, "pos_52w": 1}
    for h, n in H.items():
        ex = excess_fwd(close, spy, n)
        out["baseline"][h] = setup_test(pd.DataFrame(True, index=close.index, columns=stocks), ex, gap=n)
        for k, fac in F["factors"].items():
            out["factors"].setdefault(k, {})[h] = factor_test(fac, ex, n, model_sign[k])
        # combined price-only model scores, as used by the live model (price parts only)
        z = {k: fac.rank(axis=1, pct=True) - 0.5 for k, fac in F["factors"].items()}
        wk = -0.45 * z["rsi"] - 0.2 * z["mom_1m"] + 0.25 * z["trend"]
        mo = 0.3 * z["mom_12_1"] + 0.15 * z["trend"] - 0.1 * z["rsi"]
        out["factors"].setdefault("MODEL week score", {})[h] = factor_test(wk, ex, n)
        out["factors"].setdefault("MODEL month score", {})[h] = factor_test(mo, ex, n)
        for k, m in F["setups"].items():
            out["setups"].setdefault(k, {})[h] = setup_test(m, ex)
    return out, F, close, spy
