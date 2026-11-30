"""Chart patterns: "it keeps falling, then something makes it go up".

Detectors (daily bars: open, close, volume):

  losing_streak   N+ down days in a row, or N+ down weeks in a row, right now.
  turnaround      a stock in a downtrend that just turned up with conviction:
                  a close back above its 20-day average, or a big up day (more than 2x its
                  normal daily move) on heavy volume (more than 1.5x average).
  news_bounce     after 3+ down days, the stock opened with a gap up of more than 2%.
                  Overnight gaps usually mean news; the daily run looks up what it was.
  weekday_pattern a stock whose average return on one weekday is consistently
                  different (|t| >= 3.2 over 3 years; tested so that random data triggers it
                  for only about 1 stock in 100). Rare; most such "patterns" are noise.

For streaks and turnarounds we also compute this stock's own history: after past
setups like this one, how often was it higher 5 trading days later, and by how much
on average (the "base rate"). A pattern with a weak base rate is shown as such.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

STREAK_DAYS = 5
STREAK_WEEKS = 4
LOOKAHEAD = 5        # trading days used for the "what happened next" base rate
MIN_SAMPLES = 5      # fewer past cases than this -> base rate shown as "too few cases"


def load_ohlcv(paths: list[str]) -> dict[str, pd.DataFrame]:
    """{symbol: DataFrame[open, close, volume]} from saved get_equity_historicals responses."""
    out = {}
    for p in paths:
        payload = json.loads(Path(p).read_text())
        for res in payload["data"]["results"]:
            bars = [b for b in res.get("bars", []) if not b.get("interpolated")]
            if not bars:
                continue
            df = pd.DataFrame({
                "open": [float(b["open_price"]) for b in bars],
                "close": [float(b["close_price"]) for b in bars],
                "volume": [float(b.get("volume") or 0) for b in bars],
            }, index=pd.to_datetime([b["begins_at"][:10] for b in bars]))
            out[res["symbol"]] = df[~df.index.duplicated(keep="last")].sort_index()
    return out


def _run_length(signs: pd.Series) -> pd.Series:
    """Length of the current run of True values at each point."""
    grp = (~signs).cumsum()
    return signs.groupby(grp).cumsum()


def _base_rate(close: pd.Series, mask: pd.Series) -> dict:
    """After past days where mask is True (excluding the last LOOKAHEAD days), how often was
    the stock higher LOOKAHEAD days later? Events closer than 5 days apart count once."""
    fwd = close.shift(-LOOKAHEAD) / close - 1
    idx = [i for i, m in enumerate(mask.values[:-LOOKAHEAD]) if m]
    picked, last = [], -10**9
    for i in idx:
        if i - last >= LOOKAHEAD:
            picked.append(i)
            last = i
    r = fwd.iloc[picked].dropna()
    if len(r) < MIN_SAMPLES:
        return {"n": int(len(r)), "up_pct": None, "avg_pct": None}
    return {"n": int(len(r)), "up_pct": round(float((r > 0).mean() * 100), 0),
            "avg_pct": round(float(r.mean() * 100), 1)}


def detect(sym: str, df: pd.DataFrame, live_price: float | None = None) -> list[dict]:
    """Return pattern alerts for one stock. live_price (intraday) is appended as today's close."""
    df = df.copy()
    if live_price:
        today = pd.Timestamp.today().normalize()
        if today > df.index[-1]:
            df.loc[today] = {"open": np.nan, "close": live_price, "volume": np.nan}
    c, o, v = df["close"], df["open"], df["volume"]
    if len(c) < 120:
        return []
    ret = c.pct_change()
    vol_d = ret.rolling(60).std()
    ma20, ma50 = c.rolling(20).mean(), c.rolling(50).mean()
    alerts = []

    # 1. Losing streak (days)
    down = ret < 0
    run = _run_length(down)
    if run.iloc[-1] >= STREAK_DAYS:
        n = int(run.iloc[-1])
        drop = (c.iloc[-1] / c.iloc[-1 - n] - 1) * 100
        alerts.append({"type": "losing_streak", "symbol": sym, "days": n, "move_pct": round(drop, 1),
                       "text": f"Down {n} days in a row ({drop:+.1f}%).",
                       "history": _base_rate(c, run >= STREAK_DAYS)})

    # 1b. Losing streak (weeks)
    wk = c.resample("W-FRI").last().pct_change()
    wrun = _run_length(wk < 0)
    if len(wrun) and wrun.iloc[-1] >= STREAK_WEEKS:
        n = int(wrun.iloc[-1])
        alerts.append({"type": "losing_weeks", "symbol": sym, "weeks": n,
                       "text": f"Down {n} weeks in a row.", "history": None})

    # 2. Turnaround: downtrend, then a decisive up move in the last 2 sessions
    downtrend = (c < ma50).rolling(20).sum() >= 15
    big_up = ret > 2 * vol_d
    heavy = v > 1.5 * v.rolling(20).mean()
    cross20 = (c > ma20) & (c.shift(1) <= ma20.shift(1))
    trig = downtrend.shift(1, fill_value=False) & ((big_up & heavy.fillna(True)) | cross20)
    if trig.iloc[-2:].any():
        day = trig.iloc[-2:][trig.iloc[-2:]].index[-1]
        how = []
        if bool(big_up.loc[day]):
            how.append(f"jumped {ret.loc[day] * 100:+.1f}%" + (" on heavy volume" if bool(heavy.loc[day]) else ""))
        if bool(cross20.loc[day]):
            how.append("closed back above its 20-day average")
        alerts.append({"type": "turnaround", "symbol": sym, "date": str(day.date()),
                       "text": "Was in a downtrend, then " + " and ".join(how) + ".",
                       "history": _base_rate(c, trig)})

    # 3. News bounce: 3+ down days, then a gap-up open > 2%
    gap = o / c.shift(1) - 1
    nb = (_run_length(down).shift(1) >= 3) & (gap > 0.02)
    if nb.iloc[-2:].any():
        day = nb.iloc[-2:][nb.iloc[-2:]].index[-1]
        alerts.append({"type": "news_bounce", "symbol": sym, "date": str(day.date()),
                       "text": f"After {int(_run_length(down).shift(1).loc[day])} down days it opened {gap.loc[day] * 100:+.1f}% higher. Gaps like this usually follow news.",
                       "history": _base_rate(c, nb)})

    # 4. Weekday pattern (3 years of daily returns)
    r = ret.dropna().iloc[-756:]
    if len(r) > 300:
        by = r.groupby(r.index.dayofweek)
        best = None
        for d, g in by:
            others = r[r.index.dayofweek != d]
            se = np.sqrt(g.var() / len(g) + others.var() / len(others))
            t = (g.mean() - others.mean()) / se if se > 0 else 0
            if abs(t) >= 3.2 and (best is None or abs(t) > abs(best[1])):
                best = (d, t, g.mean())
        if best:
            name = ["Mondays", "Tuesdays", "Wednesdays", "Thursdays", "Fridays"][best[0]]
            alerts.append({"type": "weekday_pattern", "symbol": sym,
                           "text": f"Tends to {'rise' if best[2] > 0 else 'fall'} on {name} "
                                   f"(avg {best[2] * 100:+.2f}%, t={best[1]:.1f}). Could be chance; treat as a curiosity.",
                           "history": None})
    return alerts


def chart_series(df: pd.DataFrame, days: int = 130) -> dict:
    """Compact chart data for the dashboard: closes plus 50- and 200-day averages."""
    c = df["close"]
    ma50, ma200 = c.rolling(50).mean(), c.rolling(200).mean()
    tail = c.index[-days:]
    r = lambda s: [None if pd.isna(x) else round(float(x), 4 if float(x) < 10 else 2) for x in s.loc[tail]]
    return {"d0": str(tail[0].date()), "dates": [str(d.date())[5:] for d in tail],
            "c": r(c), "m50": r(ma50), "m200": r(ma200)}
