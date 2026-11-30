"""Short dips in healthy stocks: buy after a few sharp down days, sell a few days later.

Rules tested (signal at the day's close, buy at that close; sell at a later close):
  down3       3 down days in a row
  rsi2        2-day RSI below 10 (very short-term oversold; Larry Connors' rule)
  drop5       down 5%+ over the last 3 days
Each with or without the "healthy" filter: price above its 200-day average.
Exits: after 1, 3 or 5 days, or "bounce": the first close above the 5-day average (max 5 days).
Costs: 0.10% round trip. Returns are also shown vs SPY over the same days.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

COST = 0.0010


def rsi(close: pd.Series, n: int) -> pd.Series:
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def signals(c: pd.Series) -> dict[str, pd.Series]:
    r = c.pct_change()
    down = r < 0
    d3 = down & down.shift(1) & down.shift(2)
    healthy = c > c.rolling(200).mean()
    base = {"down3": d3, "rsi2": rsi(c, 2) < 10, "drop5": c / c.shift(3) - 1 <= -0.05}
    out = {}
    for k, v in base.items():
        out[k] = v.fillna(False)
        out[k + "+healthy"] = (v & healthy).fillna(False)
    return out


def run(hist: dict[str, pd.DataFrame], bench: str = "SPY", start: str | None = None) -> pd.DataFrame:
    spy = hist[bench]["close"]
    rows = []
    for s, df in hist.items():
        if s == bench:
            continue
        c = df["close"].dropna()
        if len(c) < 260:
            continue
        ma5 = c.rolling(5).mean()
        sig = signals(c)
        idx = c.index
        for name, m in sig.items():
            pos = np.flatnonzero(m.to_numpy())
            last_exit = -1
            for i in pos:
                if i < 200 or i <= last_exit or i + 5 >= len(c):
                    continue
                if start and idx[i] < pd.Timestamp(start):
                    continue
                p0 = c.iloc[i]
                if not (p0 > 1 and np.isfinite(p0)) or (c.iloc[i:i + 6] <= 0).any():
                    continue  # skip bad price data
                b0 = spy.get(idx[i], np.nan)
                rec = {"s": s, "rule": name, "date": idx[i], "year": idx[i].year}
                for n in (1, 3, 5):
                    rec[f"d{n}"] = c.iloc[i + n] / p0 - 1 - COST
                    b = spy.get(idx[i + n], np.nan)
                    rec[f"x{n}"] = rec[f"d{n}"] - (b / b0 - 1) if b0 == b0 and b == b else np.nan
                j = next((k for k in range(1, 6) if c.iloc[i + k] > ma5.iloc[i + k]), 5)
                rec["bounce"] = c.iloc[i + j] / p0 - 1 - COST
                rec["bounce_days"] = j
                rows.append(rec)
                last_exit = i + j  # don't stack a new trade in the same stock while one is open
    t = pd.DataFrame(rows)
    num = ["d1", "d3", "d5", "bounce"]
    ok = np.isfinite(t[num]).all(axis=1) & (t[num].abs() < 0.6).all(axis=1)
    return t[ok].reset_index(drop=True)


def table(t: pd.DataFrame) -> pd.DataFrame:
    out = []
    for rule, g in t.groupby("rule"):
        row = {"rule": rule, "trades": len(g)}
        for k in ("d1", "d3", "d5", "bounce"):
            r = g[k]
            row[f"{k}_win"] = round((r > 0).mean() * 100, 1)
            row[f"{k}_avg"] = round(r.mean() * 100, 2)
            row[f"{k}_t"] = round(r.mean() / (r.std(ddof=1) / np.sqrt(len(r))), 2)
        row["x3_avg"] = round(g["x3"].mean() * 100, 2)
        row["years_pos_bounce"] = f"{int((g.groupby('year')['bounce'].mean() > 0).sum())}/{g['year'].nunique()}"
        out.append(row)
    return pd.DataFrame(out).sort_values("bounce_avg", ascending=False)


def portfolio(t: pd.DataFrame, rule: str, exit_col: str = "bounce", slots: int = 5, size: float = 2000.0) -> dict:
    """Simulate a $slots*size account: take signals in date order (biggest drop first isn't known,
    so alphabetical within a day), at most `slots` open at once; P&L per calendar week."""
    g = t[t["rule"] == rule].sort_values(["date", "s"]).copy()
    days = g[exit_col + "_days"] if exit_col == "bounce" else int(exit_col[1:])
    g["exit"] = g["date"] + pd.to_timedelta((days if isinstance(days, int) else g["bounce_days"]) * 1.4, unit="D")
    open_, taken = [], []
    for _, r in g.iterrows():
        open_ = [x for x in open_ if x > r["date"]]
        if len(open_) < slots:
            open_.append(r["exit"])
            taken.append(r)
    tk = pd.DataFrame(taken)
    tk["pnl"] = tk[exit_col] * size
    wk = tk.groupby(tk["date"].dt.to_period("W"))["pnl"].sum()
    yr = tk.groupby(tk["date"].dt.year)["pnl"].sum()
    return {"trades": len(tk), "total": round(float(tk["pnl"].sum()), 0), "per_year": {int(k): round(float(v), 0) for k, v in yr.items()},
            "avg_week": round(float(wk.sum() / max(1, (tk["date"].max() - tk["date"].min()).days / 7)), 2),
            "green_weeks_pct": round(float((wk > 0).mean() * 100), 1), "worst_week": round(float(wk.min()), 0), "best_week": round(float(wk.max()), 0)}
