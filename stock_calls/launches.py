"""Do big product-launch events move the company's stock? Event study vs the S&P 500.

    python -m stock_calls.launches --closes closes.csv --out launches.json

Windows (all measured as the stock's move MINUS the S&P 500's move, so the market's day doesn't count):
  run_up     close 10 trading days before -> close the day before the event   ("buy the rumor")
  event_day  close the day before -> close on the event day
  after_5    close on the event day -> 5 trading days later                  ("sell the news"?)
  after_20   close on the event day -> 20 trading days later
Luck check: each average is compared with 2,000 sets of random dates for the same stock (p-value), and the
first and second half of the events must point the same way.
Dates: Wikipedia lists (Apple media events, Google I/O, Microsoft Build, Nvidia GTC), Dec 2026; a few
well-known iPhone dates the page's table lacked were added (marked in EXTRA).
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

EVENTS = {
    "AAPL: iPhone launch events": ("AAPL", ["2010-06-07", "2011-10-04", "2013-09-10", "2015-09-09", "2016-03-21", "2016-09-07", "2017-09-12",
                                            "2018-09-12", "2019-09-10", "2020-10-13", "2021-09-14", "2022-03-08", "2022-09-07", "2023-09-12"]),
    "AAPL: all Apple keynotes": ("AAPL", ["2008-01-16", "2010-01-27", "2010-06-07", "2011-03-02", "2011-10-04", "2012-03-07", "2012-06-11", "2012-10-23",
                                         "2013-06-10", "2013-09-10", "2014-06-02", "2014-10-16", "2015-03-09", "2015-06-08", "2015-09-09", "2016-03-21",
                                         "2016-06-13", "2016-09-07", "2016-10-27", "2017-09-12", "2018-03-27", "2018-09-12", "2018-10-30", "2019-03-25",
                                         "2019-09-10", "2020-09-15", "2020-10-13", "2020-11-10", "2021-04-20", "2021-09-14", "2021-10-18", "2022-03-08",
                                         "2022-09-07", "2023-09-12", "2023-10-30", "2024-05-07"]),
    "GOOGL: Google I/O": ("GOOGL", ["2012-06-27", "2017-05-17", "2019-05-07", "2021-05-18", "2022-05-11", "2023-05-10", "2024-05-14", "2025-05-20", "2026-05-19"]),
    "MSFT: Microsoft Build": ("MSFT", ["2011-09-13", "2012-10-30", "2013-06-26", "2014-04-02", "2015-04-29", "2016-03-30", "2017-05-10", "2018-05-07",
                                       "2019-05-06", "2020-05-19", "2021-05-25", "2022-05-24", "2023-05-23", "2024-05-21", "2025-05-19", "2026-06-02"]),
    "NVDA: GTC keynote": ("NVDA", ["2010-09-20", "2012-05-14", "2013-03-19", "2014-03-25", "2015-03-17", "2016-04-05", "2017-05-10", "2018-03-27",
                                   "2019-03-18", "2020-10-05", "2021-04-12", "2022-03-22", "2022-09-20", "2023-03-21", "2024-03-18", "2025-03-18", "2026-03-16"]),
}
EXTRA = {"AAPL: iPhone launch events": ["2007-01-09", "2008-06-09", "2009-06-08", "2012-09-12", "2014-09-09", "2024-09-09", "2025-09-09"]}
WIN = {"run_up": (-10, -1), "event_day": (-1, 0), "after_5": (0, 5), "after_20": (0, 20)}


def rel(px, sym, a, b):
    """Stock minus SPY return from offset a to offset b (in trading days), indexed by the event day."""
    s, m = px[sym], px["SPY"]
    return (s.shift(-b) / s.shift(-a) - 1) - (m.shift(-b) / m.shift(-a) - 1)


def study(px, seed=3):
    rng = np.random.default_rng(seed); out = []
    for name, (sym, days) in EVENTS.items():
        days = sorted(set(days) | set(EXTRA.get(name, [])))
        idx = px[sym].dropna().index
        ev = [idx[idx.searchsorted(pd.Timestamp(d))] for d in days if pd.Timestamp(d) <= idx[-1]]   # event day or next trading day
        row = {"event": name, "symbol": sym, "n": len(ev), "dates": [str(d.date()) for d in ev]}
        for w, (a, b) in WIN.items():
            r = rel(px, sym, a, b).dropna(); v = r.reindex(ev).dropna()
            rand = rng.choice(r.values, size=(2000, len(v))).mean(axis=1)
            h = len(v) // 2
            row[w] = {"avg_pct": round(v.mean() * 100, 2), "beat_market_pct": round((v > 0).mean() * 100), "normal_pct": round(r.mean() * 100, 2),
                      "p": round(float((np.abs(rand - r.mean()) >= abs(v.mean() - r.mean())).mean()), 3),
                      "early_pct": round(v.iloc[:h].mean() * 100, 2), "late_pct": round(v.iloc[h:].mean() * 100, 2),
                      "each": {str(d.date()): round(x * 100, 2) for d, x in v.items()}}
        out.append(row)
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--closes", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    px = pd.read_csv(a.closes, index_col=0, parse_dates=True).astype(float).sort_index()
    res = study(px); Path(a.out).write_text(json.dumps(res, indent=1))
    for r in res:
        print(f"{r['event']} (n={r['n']})")
        for w in WIN:
            x = r[w]; print(f"   {w:9s} vs S&P {x['avg_pct']:+.2f}% (normal {x['normal_pct']:+.2f}%) beat market {x['beat_market_pct']}% p={x['p']} early/late {x['early_pct']:+.2f}/{x['late_pct']:+.2f}")
