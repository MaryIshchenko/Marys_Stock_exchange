"""Opening-range breakout, TikTok version (Erick Jablonski style), long only.

Range = high/low of the first two 15-minute candles (9:30-10:00).
Entry  = first 15-minute candle (10:00-15:00) that CLOSES above the range high -> buy at that close.
Stop   = range low. Target = entry + R * (entry - stop). Otherwise sell at 15:55.
Intrabar: if a 5-min bar touches both stop and target, assume the stop (conservative).
Costs 0.10% round trip.
"""
from __future__ import annotations
import glob, json, sys
import numpy as np, pandas as pd
from stock_calls.intraday import load_bars

COST = 0.0010

def trades(bars: dict, R=1.3, max_risk=None, min_risk=0.0):
    out = []
    for sym, df in bars.items():
        for d, g in df.groupby(df.index.date):
            g = g[(g.index.hour*60+g.index.minute >= 570)]
            if len(g) < 60: continue
            m = g.index.hour*60+g.index.minute
            rng = g[m < 600]
            if len(rng) < 6: continue
            hi, lo = rng.high.max(), rng.low.min()
            q = g[(m >= 600) & (m < 900)].resample("15min").agg({"close": "last"}).dropna()
            br = q[q.close > hi]
            if br.empty: continue
            t0 = br.index[0] + pd.Timedelta(minutes=15)
            entry = br.close.iloc[0]
            risk = entry - lo
            rp = risk / entry
            if rp <= min_risk or (max_risk and rp > max_risk): continue
            tgt = entry + R * risk
            rest = g[(g.index >= t0) & (g.index.hour*60+g.index.minute < 955)]
            exitp, why = None, "close"
            for _, b in rest.iterrows():
                if b.low <= lo: exitp, why = min(lo, b.open), "stop"; break
                if b.high >= tgt: exitp, why = max(tgt, b.open), "target"; break
            if exitp is None:
                if rest.empty: continue
                exitp = rest.close.iloc[-1]
            out.append(dict(sym=sym, day=str(d), entry=entry, risk_pct=rp*100, why=why,
                            ret=(exitp/entry - 1 - COST)*100, r=(exitp-entry)/risk))
    return pd.DataFrame(out)

def summ(t):
    if t.empty: return {}
    r = t.ret
    return dict(trades=len(t), win_pct=round((r > 0).mean()*100, 1), target_pct=round((t.why=="target").mean()*100,1),
                stop_pct=round((t.why=="stop").mean()*100,1), avg_pct=round(r.mean(), 3),
                avg_R=round(t.r.mean(), 3), t=round(r.mean()/(r.std()/np.sqrt(len(r))), 2))
