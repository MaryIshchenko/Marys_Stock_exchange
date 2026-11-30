"""Swing desk replay with switchable improvements (one change at a time vs the baseline).

Baseline = live desk: buy lowest RSI(2) < 10 at next open, sell at next open after close > 5-day MA
or 5 days held; 5 slots; idle money in cash; 0.10% round-trip cost.
Options:
  regime  : only open new trades when SPY closed above its 200-day average
  idle    : 'cash' or 'spy' (uninvested money earns SPY's daily return)
  slots   : number of positions (size = equity / slots at entry)
  exit    : 'ma5' | 'rsi70' (RSI2 > 70) | 'upclose' (first close above entry price)
  rank    : 'rsi' (lowest RSI2) | 'drop5' (biggest 5-day drop) | 'lowvol' (calmest stock among signals)
  stop    : None or a fraction (e.g. 0.08): exit at next open after a close that far below entry
  trend   : require the stock itself above its 200-day average
"""
import numpy as np, pandas as pd
from .dips import rsi

COST = 0.0010

def prep(hist):
    C = pd.DataFrame({s: v["close"] for s, v in hist.items()}).sort_index()
    O = pd.DataFrame({s: v["open"] for s, v in hist.items()}).reindex(C.index)
    R2 = C.apply(lambda c: rsi(c.dropna(), 2)).reindex(C.index)
    return dict(C=C, O=O, R2=R2, M5=C.rolling(5).mean(), M200=C.rolling(200).mean(),
                D5=C / C.shift(5) - 1, VOL=C.pct_change().rolling(60).std())

def simulate(P, spy, start, end=None, slots=5, thr=10.0, regime=False, idle="cash", exit="ma5",
             rank="rsi", stop=None, trend=False, cash0=10000.0):
    C, O, R2, M5, M200, D5, VOL = (P[k] for k in ("C", "O", "R2", "M5", "M200", "D5", "VOL"))
    sc = spy["close"].reindex(C.index).ffill(); s200 = sc.rolling(200).mean(); sret = sc.pct_change().fillna(0)
    days = C.index[(C.index >= pd.Timestamp(start)) & ((C.index <= pd.Timestamp(end)) if end else True)]
    cash, pos, closed, eq, pb, ps = cash0, {}, [], [], [], []
    for d in days:
        if idle == "spy": cash *= 1 + sret[d]
        for s in ps:
            p = pos.pop(s, None); px = O.at[d, s]
            if p is None or not np.isfinite(px): continue
            v = p["sh"] * px * (1 - COST / 2); cash += v
            closed.append((p["d"], d, s, v - p["cost"], v / p["cost"] - 1))
        equity = cash + sum(p["sh"] * C.at[d, s] for s, p in pos.items() if np.isfinite(C.at[d, s]))
        for s in pb:
            px = O.at[d, s]
            if len(pos) >= slots or not np.isfinite(px) or px <= 0: continue
            spend = min(equity / slots, cash)
            if spend < equity / slots * 0.5: continue
            pos[s] = {"d": d, "sh": spend * (1 - COST / 2) / px, "cost": spend, "px": px, "n": 0}; cash -= spend
        eq.append((d, cash + sum(p["sh"] * (C.at[d, s] if np.isfinite(C.at[d, s]) else p["px"]) for s, p in pos.items())))
        ps, pb = [], []
        for s, p in pos.items():
            p["n"] += 1; c = C.at[d, s]
            hit = {"ma5": c > M5.at[d, s], "rsi70": R2.at[d, s] > 70, "upclose": c > p["px"]}[exit]
            if hit or p["n"] >= 5 or (stop and c < p["px"] * (1 - stop)): ps.append(s)
        free = slots - (len(pos) - len(ps))
        if free <= 0 or (regime and not (sc[d] > s200[d])): continue
        row = R2.loc[d]; ok = (row < thr) & (C.loc[d] > 5)
        if trend: ok &= C.loc[d] > M200.loc[d]
        cand = row[ok].drop(labels=list(pos), errors="ignore")
        key = {"rsi": cand, "drop5": D5.loc[d, cand.index], "lowvol": VOL.loc[d, cand.index]}[rank]
        pb = list(key.sort_values().index[:free])
    return pd.Series(dict(eq)), pd.DataFrame(closed, columns=["in", "out", "s", "pnl", "pct"])

def stats(e, t, spy):
    s = spy["close"].reindex(e.index).ffill(); yrs = (e.index[-1] - e.index[0]).days / 365.25
    return dict(cagr=round(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, 1),
                spy=round(((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1) * 100, 1),
                dd=round(float((e / e.cummax() - 1).min()) * 100, 1),
                trades=int(len(t)), win=round(float((t.pnl > 0).mean()) * 100, 1) if len(t) else None,
                avg=round(float(t.pct.mean()) * 100, 2) if len(t) else None)
