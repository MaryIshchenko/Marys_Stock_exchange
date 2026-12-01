"""Classic published strategies, re-tested on Robinhood daily bars (split-adjusted) for ETFs, 2007-2026.

    python -m stock_calls.classics --daily <get_equity_historicals day files> --out classics.json

  ibs        Internal bar strength = (close - low) / (high - low). Buy at the close when IBS < 0.2, sell at the next
             close. (Pagonidis 2014; widely re-tested on SPY/QQQ.)
  rsi2       Connors RSI(2): buy at the close when 2-day RSI < 10 AND price is above its 200-day average; sell at the
             first close above the 5-day average (or after 10 days).
  trend      Faber's 10-month rule: hold the ETF while its month-end close is above its 10-month average, else cash.
  vol_cap    Volatility-managed, NEVER above 100% (no borrowing): invest min(1, 15% / last 20 days' volatility).
Luck checks: trades split before/after 2017 and since 2020 must point the same way; t-test p-value; costs 0.03%
per round trip (ETFs). Cash earns 0% here and dividends are not counted (both make the timing rules look a bit worse).
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd
from scipy import stats as st

COST = 0.0003


def load(files):
    out = {}
    for f in files:
        for r in json.loads(Path(f).read_text())["data"]["results"]:
            b = [x for x in r.get("bars", []) if not x.get("interpolated")]
            if not b: continue
            i = pd.to_datetime([x["begins_at"][:10] for x in b])
            out[r["symbol"]] = pd.DataFrame({k: [float(x[f"{k}_price"]) for x in b] for k in ("open", "high", "low", "close")}, index=i)
    return out


def summary(x, label):
    x = x.dropna()
    if len(x) < 20: return None
    a, b, rc = x[x.index < "2017"], x[x.index >= "2017"], x[x.index >= "2020"]
    return {"rule": label, "trades": len(x), "avg_pct": round(x.mean() * 100, 3), "win_pct": round((x > 0).mean() * 100, 1),
            "p": round(float(st.ttest_1samp(x, 0).pvalue), 5), "before_2017_pct": round(a.mean() * 100, 3) if len(a) else None,
            "since_2017_pct": round(b.mean() * 100, 3) if len(b) else None, "since_2020_pct": round(rc.mean() * 100, 3) if len(rc) else None,
            "holds_up": bool(len(a) >= 10 and len(rc) >= 10 and np.sign(a.mean()) == np.sign(b.mean()) == np.sign(rc.mean()) == np.sign(x.mean())),
            "usd_per_1000_after_cost": round((x.mean()) * 1000, 2)}


def rsi(c, n):
    d = c.diff(); up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(); dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def curve(r):
    eq = (1 + r.fillna(0)).cumprod(); yrs = len(r) / 252
    return {"per_year_pct": round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1), "worst_drop_pct": round(((eq / eq.cummax()) - 1).min() * 100, 1),
            "vol_pct": round(r.std() * np.sqrt(252) * 100, 1), "growth_x": round(float(eq.iloc[-1]), 2)}


def study(D):
    res = {"ibs": [], "rsi2": [], "timing": []}
    for s, d in D.items():
        c, h, l = d["close"], d["high"], d["low"]
        nxt = c.shift(-1) / c - 1
        ibs = (c - l) / (h - l).replace(0, np.nan)
        allday = summary(nxt, "any day (baseline)")
        lo = summary(nxt[ibs < 0.2] - COST, "IBS < 0.2: buy close, sell next close")
        hi = summary(nxt[ibs > 0.8], "IBS > 0.8: next day (no trade)")
        res["ibs"].append({"s": s, "baseline": allday, "low_ibs": lo, "high_ibs": hi,
                           "days_in_market_pct": round((ibs < 0.2).mean() * 100, 1)})
        # RSI(2)
        r2, sma200, sma5 = rsi(c, 2), c.rolling(200).mean(), c.rolling(5).mean()
        trades, i, idx = [], 200, c.index
        while i < len(c) - 1:
            if r2.iloc[i] < 10 and c.iloc[i] > sma200.iloc[i]:
                j = i + 1
                while j < len(c) - 1 and c.iloc[j] <= sma5.iloc[j] and j - i < 10: j += 1
                trades.append((idx[i], c.iloc[j] / c.iloc[i] - 1 - COST, j - i)); i = j + 1
            else: i += 1
        t = pd.Series([x[1] for x in trades], index=[x[0] for x in trades])
        sm = summary(t, "RSI(2) < 10 above 200-day; exit above 5-day avg")
        if sm: sm["avg_days_held"] = round(float(np.mean([x[2] for x in trades])), 1)
        res["rsi2"].append({"s": s, "rsi2": sm})
        # timing rules vs holding
        r = c.pct_change()
        me = c.resample("ME").last(); on = (me > me.rolling(10).mean()).astype(float)
        w_trend = on.reindex(c.index, method="ffill").shift(1).fillna(0)          # decided at month end, applied next day
        vol = r.rolling(20).std() * np.sqrt(252); w_vol = (0.15 / vol).clip(upper=1).shift(1).fillna(0)
        start = c.index[210]
        def run(w): return (w * r - w.diff().abs().fillna(0) * COST / 2)[c.index >= start]
        res["timing"].append({"s": s, "hold": curve(r[c.index >= start]), "trend_10m": curve(run(w_trend)), "vol_cap": curve(run(w_vol)),
                              "trend_time_in_pct": round(w_trend[c.index >= start].mean() * 100), "vol_avg_invested_pct": round(w_vol[c.index >= start].mean() * 100)})
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--daily", nargs="+", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args(); res = study(load(a.daily))
    Path(a.out).write_text(json.dumps(res, indent=1, default=str))
    print("IBS < 0.2 (buy close, sell next close):")
    for x in res["ibs"]:
        b, l = x["baseline"], x["low_ibs"]
        print(f"  {x['s']:4s} any day {b['avg_pct']:+.3f}% | low IBS {l['avg_pct']:+.3f}% win {l['win_pct']}% n={l['trades']} "
              f"pre17 {l['before_2017_pct']:+.3f} post17 {l['since_2017_pct']:+.3f} 2020+ {l['since_2020_pct']:+.3f} holds={l['holds_up']} p={l['p']}")
    print("RSI(2):")
    for x in res["rsi2"]:
        l = x["rsi2"]
        if l: print(f"  {x['s']:4s} {l['avg_pct']:+.3f}%/trade win {l['win_pct']}% n={l['trades']} ~{l['avg_days_held']}d pre17 {l['before_2017_pct']} post17 {l['since_2017_pct']} 2020+ {l['since_2020_pct']} holds={l['holds_up']} p={l['p']}")
    print("Timing (per year / worst drop):")
    for x in res["timing"]:
        f = lambda k: f"{x[k]['per_year_pct']:+.1f}%/{x[k]['worst_drop_pct']}%"
        print(f"  {x['s']:4s} hold {f('hold')} | trend {f('trend_10m')} (in {x['trend_time_in_pct']}%) | vol-cap {f('vol_cap')} (avg {x['vol_avg_invested_pct']}% in)")
