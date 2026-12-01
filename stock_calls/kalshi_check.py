"""Is there an edge in Kalshi's 15-minute Bitcoin markets? Reads the Mac logger's files (local/kalshi_log.py).

    python3 -m stock_calls.kalshi_check --dir data/local/kalshi --out kalshi_check.json

For every logged minute, a buyer could pay yes_ask for YES or no_ask for NO. Each window counts once per price bucket
and minutes-left bucket (its first snapshot there), so busy windows don't count many times.
Edge = how often that side actually won - the price paid - the taker fee (0.07 x P x (1-P), rounded up to a cent).
A bucket only counts as an edge if it has 100+ windows and the edge stays positive after subtracting 2 standard errors.
"""
import argparse, glob, json, math
from pathlib import Path
import numpy as np
import pandas as pd


def fee(p): return math.ceil(0.07 * p * (1 - p) * 100 - 1e-9) / 100


def study(d):
    snaps = pd.concat([pd.read_csv(f) for f in sorted(glob.glob(f"{d}/20*.csv"))], ignore_index=True)
    res = pd.read_csv(f"{d}/results.csv").drop_duplicates("ticker")
    x = snaps.merge(res[["ticker", "result"]], on="ticker")
    x["left_min"] = (pd.to_datetime(x["close_time"], utc=True) - pd.to_datetime(x["ts"], utc=True)).dt.total_seconds() / 60
    x["left"] = pd.cut(x["left_min"], [0, 2, 5, 10, 16], labels=["0-2 min", "2-5 min", "5-10 min", "10-15 min"])
    rows = []
    for side, col, win in (("YES", "yes_ask", "yes"), ("NO", "no_ask", "no")):
        y = x.dropna(subset=[col]).copy(); y["p"] = y[col]; y["won"] = (y["result"] == win).astype(float)
        y["bucket"] = pd.cut(y["p"], [0, .1, .3, .5, .7, .9, .95, .99, 1.0])
        first = y.sort_values("ts").groupby(["ticker", "bucket", "left"], observed=True).head(1)
        for (b, l), g in first.groupby(["bucket", "left"], observed=True):
            n = len(g)
            if n < 20: continue
            cost = (g["p"] + g["p"].map(fee)).mean(); wr = g["won"].mean(); se = math.sqrt(max(wr * (1 - wr), 1e-6) / n)
            rows.append({"side": side, "price": str(b), "time_left": str(l), "windows": n, "avg_cost": round(cost, 3), "won_pct": round(wr * 100, 1),
                         "edge_cents": round((wr - cost) * 100, 2), "edge_after_2se_cents": round((wr - cost - 2 * se) * 100, 2),
                         "real_edge": bool(n >= 100 and wr - cost - 2 * se > 0)})
    return {"windows": int(res.shape[0]), "snapshots": int(len(snaps)), "from": str(snaps["ts"].min()), "to": str(snaps["ts"].max()),
            "buckets": sorted(rows, key=lambda r: -r["edge_cents"]), "any_real_edge": any(r["real_edge"] for r in rows)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--dir", default="data/local/kalshi"); ap.add_argument("--out", required=True)
    a = ap.parse_args(); r = study(a.dir); Path(a.out).write_text(json.dumps(r, indent=1))
    print(f"{r['windows']} finished windows, {r['snapshots']} snapshots ({r['from']} -> {r['to']}); real edge found: {r['any_real_edge']}")
    for b in r["buckets"][:12]:
        print(f"  {b['side']:3s} at {b['price']:12s} {b['time_left']:9s} n={b['windows']:4d} paid {b['avg_cost']:.3f} won {b['won_pct']}% edge {b['edge_cents']:+.2f}c (cautious {b['edge_after_2se_cents']:+.2f}c)")
