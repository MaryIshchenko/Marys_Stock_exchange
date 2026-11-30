"""Holiday seasonality: do some stocks beat the S&P 500 around the same holiday every year?

For each window below and each year, we measure the stock's return minus SPY's return
over exactly that window (close to close, split-adjusted). Then per stock and window:
years it beat SPY, average excess return, and whether it held up in both halves of the
history (an early-years check and a recent-years check). With ~36 stocks x 10 windows
= 360 combinations, about 1 in 20 will look "reliable" by pure chance, so a pattern
only counts as CONSISTENT if it beat SPY in at least 80% of years AND in both halves.
"""

from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd


def thanksgiving(y: int) -> dt.date:
    d = dt.date(y, 11, 1)
    first_thu = d + dt.timedelta(days=(3 - d.weekday()) % 7)
    return first_thu + dt.timedelta(weeks=3)


def _on_or_before(idx: pd.DatetimeIndex, d) -> pd.Timestamp | None:
    i = idx.searchsorted(pd.Timestamp(d), side="right") - 1
    return idx[i] if i >= 0 else None


def _on_or_after(idx: pd.DatetimeIndex, d) -> pd.Timestamp | None:
    i = idx.searchsorted(pd.Timestamp(d), side="left")
    return idx[i] if i < len(idx) else None


def _offset(idx, ts, n):
    i = idx.get_loc(ts) + n
    return idx[i] if 0 <= i < len(idx) else None


# Each window: (name, who it's about, function(year, trading index) -> (start, end) closes)
def windows():
    W = []
    W.append(("Black Friday run-up", "retailers",
              lambda y, ix: (_offset(ix, _on_or_before(ix, thanksgiving(y)), -10), _on_or_after(ix, thanksgiving(y) + dt.timedelta(days=1)))))
    W.append(("Thanksgiving to Cyber Monday", "retailers, online",
              lambda y, ix: (_on_or_before(ix, thanksgiving(y) - dt.timedelta(days=1)),
                             _offset(ix, _on_or_after(ix, thanksgiving(y) + dt.timedelta(days=4)), 1))))
    W.append(("December shopping (Dec 1 - Dec 23)", "retailers, shipping",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 11, 30)), _on_or_before(ix, dt.date(y, 12, 23)))))
    W.append(("Santa rally (last 5 days of Dec + first 2 of Jan)", "everything",
              lambda y, ix: (_offset(ix, _on_or_before(ix, dt.date(y, 12, 31)), -5),
                             _offset(ix, _on_or_before(ix, dt.date(y, 12, 31)), 2))))
    W.append(("January after the holidays", "retailers",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 12, 31)), _on_or_before(ix, dt.date(y + 1, 1, 31)))))
    W.append(("Valentine's (Jan 15 - Feb 14)", "candy, gifts",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 1, 15)), _on_or_before(ix, dt.date(y, 2, 14)))))
    W.append(("Spring to Memorial Day (Apr 1 - May 31)", "travel, cruises",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 3, 31)), _on_or_before(ix, dt.date(y, 5, 31)))))
    W.append(("Summer travel (Jun 1 - Jul 31)", "travel, airlines",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 5, 31)), _on_or_before(ix, dt.date(y, 7, 31)))))
    W.append(("Back to school (Jul 15 - Aug 31)", "clothing, discount stores",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 7, 15)), _on_or_before(ix, dt.date(y, 8, 31)))))
    W.append(("Halloween (Sep 15 - Oct 31)", "candy",
              lambda y, ix: (_on_or_before(ix, dt.date(y, 9, 15)), _on_or_before(ix, dt.date(y, 10, 31)))))
    return W


def study(hist: dict[str, pd.DataFrame], years: range, bench: str = "SPY") -> pd.DataFrame:
    spy = hist[bench]["close"]
    rows = []
    for wname, who, fn in windows():
        for y in years:
            try:
                a, b = fn(y, spy.index)
            except Exception:
                continue
            if a is None or b is None or b <= a or b > spy.index[-1]:
                continue
            br = spy.loc[b] / spy.loc[a] - 1
            for s, df in hist.items():
                if s == bench:
                    continue
                c = df["close"]
                if a not in c.index or b not in c.index:
                    continue
                rows.append((wname, who, s, y, str(a.date()), str(b.date()), c.loc[b] / c.loc[a] - 1 - br, c.loc[b] / c.loc[a] - 1))
    return pd.DataFrame(rows, columns=["window", "who", "s", "year", "start", "end", "excess", "ret"])


def summarize(r: pd.DataFrame, min_years: int = 8) -> pd.DataFrame:
    out = []
    for (w, s), g in r.groupby(["window", "s"]):
        g = g.sort_values("year")
        n = len(g)
        if n < min_years:
            continue
        half = n // 2
        early, late = g.iloc[:half], g.iloc[half:]
        beat = int((g["excess"] > 0).sum())
        e = g["excess"]
        t = e.mean() / (e.std(ddof=1) / np.sqrt(n)) if e.std(ddof=1) > 0 else 0
        consistent = (beat / n >= 0.8) and (early["excess"] > 0).mean() >= 0.6 and (late["excess"] > 0).mean() >= 0.6
        weak = (beat / n <= 0.2) and (early["excess"] < 0).mean() >= 0.6 and (late["excess"] < 0).mean() >= 0.6
        out.append({"window": w, "who": g["who"].iloc[0], "s": s, "years": n, "beat": beat, "avg_excess_pct": round(e.mean() * 100, 2),
                    "median_excess_pct": round(e.median() * 100, 2), "t": round(float(t), 2),
                    "early_beat": f"{int((early['excess'] > 0).sum())}/{len(early)}", "late_beat": f"{int((late['excess'] > 0).sum())}/{len(late)}",
                    "verdict": "CONSISTENT WINNER" if consistent else ("CONSISTENT LOSER" if weak else ""),
                    "by_year": {int(y): round(float(x) * 100, 1) for y, x in zip(g["year"], g["excess"])}})
    return pd.DataFrame(out)
