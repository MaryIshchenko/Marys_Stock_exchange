"""Grade past calls against what actually happened.

A call "hits" when:
  BUY            -> the stock beat SPY over the horizon
  SELL / AVOID   -> the stock lagged SPY
  HOLD           -> not graded on direction (only its probabilities feed the Brier score)

Brier score = mean (p - outcome)^2 for "beats SPY" probabilities. 0.25 is a coin flip;
lower is better. This is how we learn whether the probabilities mean anything.
"""

from __future__ import annotations

import pandas as pd

HORIZON_DAYS = {"week": 5, "month": 21, "year": 252}


_SHORT = {"s": "symbol", "c": "call", "w": "p_week", "m": "p_month", "y": "p_year",
          "wb": "p_week_base", "mb": "p_month_base", "yb": "p_year_base"}


def _expand(c: dict) -> dict:
    """Accept both the long and the compact (dashboard) call formats."""
    return {_SHORT.get(k, k): v for k, v in c.items()}


def grade(call_days: list[dict], prices: pd.DataFrame) -> dict:
    """call_days: documents from the `calls` collection, each {"date", "spy", "calls": [...]}.
    prices: daily closes incl. SPY, index = dates.
    """
    rows = []
    idx = prices.index
    for day in call_days:
        d0 = pd.Timestamp(day["date"])
        pos0 = idx.searchsorted(d0)
        if pos0 >= len(idx):
            continue
        for h, n in HORIZON_DAYS.items():
            pos1 = pos0 + n
            if pos1 >= len(idx):
                continue
            spy_ret = prices["SPY"].iloc[pos1] / prices["SPY"].iloc[pos0] - 1
            for c in day["calls"]:
                s = c.get("symbol") or c.get("s")
                if s not in prices.columns or pd.isna(prices[s].iloc[pos0]) or pd.isna(prices[s].iloc[pos1]):
                    continue
                ret = prices[s].iloc[pos1] / prices[s].iloc[pos0] - 1
                beat = float(ret > spy_ret)
                c = _expand(c)
                p = c.get(f"p_{h}")
                pb = c.get(f"p_{h}_base", p)
                hit = None
                if c["call"] == "BUY":
                    hit = beat == 1.0
                elif c["call"] in ("SELL", "AVOID"):
                    hit = beat == 0.0
                rows.append({"date": day["date"], "symbol": s, "horizon": h, "call": c["call"],
                             "rel_return": ret - spy_ret, "beat": beat, "p": p, "p_base": pb, "hit": hit})

    df = pd.DataFrame(rows)
    out = {"graded": len(df), "by_horizon": {}}
    if df.empty:
        return out
    for h, g in df.groupby("horizon"):
        directional = g[g["hit"].notna()]
        out["by_horizon"][h] = {
            "n": int(len(g)),
            "n_directional": int(len(directional)),
            "hit_rate": round(float(directional["hit"].mean()), 3) if len(directional) else None,
            "brier": round(float(((g["p"] - g["beat"]) ** 2).mean()), 4) if g["p"].notna().all() else None,
            # same calls without the event radar: if this is lower, the radar is hurting
            "brier_no_radar": round(float(((g["p_base"] - g["beat"]) ** 2).mean()), 4) if g["p_base"].notna().all() else None,
            "avg_rel_return_buys": round(float(g.loc[g.call == "BUY", "rel_return"].mean() * 100), 2) if (g.call == "BUY").any() else None,
            "avg_rel_return_sells": round(float(g.loc[g.call.isin(["SELL", "AVOID"]), "rel_return"].mean() * 100), 2) if g.call.isin(["SELL", "AVOID"]).any() else None,
        }
    return out


def grade_opinions(opinions: list[dict], prices: pd.DataFrame) -> list[dict]:
    """Grade logged second opinions whose horizon has passed.
    opinions: [{"_id", "symbol", "call", "horizon", "date", ...}] -> [{"_id", "result", ...}] for newly graded ones."""
    out = []
    idx = prices.index
    for o in opinions:
        if o.get("result") or o.get("symbol") not in prices.columns or "SPY" not in prices.columns:
            continue
        pos0 = idx.searchsorted(pd.Timestamp(o["date"]))
        pos1 = pos0 + HORIZON_DAYS.get(o.get("horizon"), 21)
        if pos1 >= len(idx):
            continue
        s, spy = prices[o["symbol"]], prices["SPY"]
        rel = (s.iloc[pos1] / s.iloc[pos0] - 1) - (spy.iloc[pos1] / spy.iloc[pos0] - 1)
        if o["call"] == "HOLD":
            verdict = "Graded HOLD"
        else:
            right = rel > 0 if o["call"] == "BUY" else rel < 0
            verdict = "Right" if right else "Wrong"
        out.append({"_id": o["_id"], "result": f"{verdict} ({rel * 100:+.1f}% vs S&P)", "rel_return_pct": round(float(rel) * 100, 2)})
    return out
