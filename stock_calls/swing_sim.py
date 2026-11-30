"""Fast replay of the swing desk rules over any universe (precomputed indicators)."""
import numpy as np
import pandas as pd

from .dips import rsi

COST = 0.0010


def simulate(hist: dict, start: str, slots: int = 5, size: float = 2000.0, cash0: float = 10000.0, thr: float = 10.0,
             bench: str = "SPY", exclude=()):
    syms = [s for s in hist if s != bench and s not in exclude and len(hist[s]) > 220]
    C = pd.DataFrame({s: hist[s]["close"] for s in syms}).sort_index()
    O = pd.DataFrame({s: hist[s]["open"] for s in syms}).reindex(C.index)
    R2 = C.apply(lambda c: rsi(c.dropna(), 2)).reindex(C.index)
    M5 = C.rolling(5).mean()
    days = C.index[C.index >= pd.Timestamp(start)]
    cash, pos, closed, eq = cash0, {}, [], []
    pend_buy, pend_sell = [], []
    for k, d in enumerate(days):
        # fill at today's open
        for s in pend_sell:
            p = pos.pop(s, None)
            px = O.at[d, s]
            if p is None or not np.isfinite(px):
                continue
            proceeds = p["sh"] * px * (1 - COST / 2)
            cash += proceeds
            closed.append((p["d"], d, s, proceeds - p["cost"], proceeds / p["cost"] - 1))
        for s in pend_buy:
            px = O.at[d, s]
            if len(pos) >= slots or cash < size * 0.5 or not np.isfinite(px) or px <= 0:
                continue
            spend = min(size, cash)
            pos[s] = {"d": d, "sh": spend * (1 - COST / 2) / px, "cost": spend, "n": 0}
            cash -= spend
        # end of day: mark, decide tomorrow
        val = cash + sum(p["sh"] * (C.at[d, s] if np.isfinite(C.at[d, s]) else 0) for s, p in pos.items())
        eq.append((d, val))
        pend_sell, pend_buy = [], []
        for s, p in pos.items():
            p["n"] += 1
            if (C.at[d, s] > M5.at[d, s]) or p["n"] >= 5:
                pend_sell.append(s)
        free = slots - (len(pos) - len(pend_sell))
        row = R2.loc[d]
        cand = row[(row < thr) & (C.loc[d] > 5)].drop(labels=[s for s in pos if s in row.index], errors="ignore").sort_values()
        pend_buy = list(cand.index[:max(0, free)])
    e = pd.Series(dict(eq))
    t = pd.DataFrame(closed, columns=["in", "out", "s", "pnl", "pct"])
    return e, t


def summary(e: pd.Series, t: pd.DataFrame, spy: pd.Series) -> dict:
    yrs = (e.index[-1] - e.index[0]).days / 365.25
    s = spy.reindex(e.index).ffill()
    wk = e.resample("W").last().diff().dropna()
    yr = e.groupby(e.index.year).last() / e.groupby(e.index.year).first() - 1
    syr = s.groupby(s.index.year).last() / s.groupby(s.index.year).first() - 1
    return {"start": str(e.index[0].date()), "end": str(e.index[-1].date()), "end_value": round(float(e.iloc[-1]), 0),
            "cagr_pct": round(((e.iloc[-1] / e.iloc[0]) ** (1 / yrs) - 1) * 100, 1),
            "spy_cagr_pct": round(((s.iloc[-1] / s.iloc[0]) ** (1 / yrs) - 1) * 100, 1),
            "max_drawdown_pct": round(float((e / e.cummax() - 1).min() * 100), 1),
            "spy_max_drawdown_pct": round(float((s / s.cummax() - 1).min() * 100), 1),
            "trades": int(len(t)), "win_pct": round(float((t.pnl > 0).mean() * 100), 1), "avg_trade_pct": round(float(t.pct.mean() * 100), 2),
            "avg_week": round(float(wk.mean()), 2), "green_weeks_pct": round(float((wk > 0).mean() * 100), 1),
            "by_year": {int(y): [round(float(yr[y]) * 100, 1), round(float(syr.get(y, np.nan)) * 100, 1)] for y in yr.index}}
