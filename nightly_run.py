"""Paper desk for two patterns from the event study (stock_calls/events.py, Dec 1, 2026). PAPER ONLY.

  overnight  Every trading day: buy MU, AMD, TSLA, AVGO, NVDA at the close, sell at the next open ($1,000 each).
             Study: these stocks made most of their gains overnight (+0.12% to +0.18% a night, 2007-2026).
  bounce     When the S&P 500 (SPY) closes down 2% or more: buy NVDA and AMZN at that close, sell at the next
             day's close ($1,000 each). Study: NVDA +1.2%, AMZN +0.7% the next day on average (208 cases).

The rules are fixed in advance, so the desk is simply replayed from real daily prices since START each run:
no state to keep, no hindsight. Costs: 0.10% per overnight round trip (prices at the open and close are
wider), 0.05% per bounce round trip.

    python nightly_run.py --daily <get_equity_historicals day files> --out nightly.json
"""
import argparse, json
from pathlib import Path
import pandas as pd

START = "2026-12-01"
SIZE = 1000.0
OVERNIGHT = ["MU", "AMD", "TSLA", "AVGO", "NVDA"]
BOUNCE = ["NVDA", "AMZN"]
COST = {"overnight": 0.0010, "bounce": 0.0005}
STUDY = {"overnight": "+0.12% to +0.18% a night before costs (2007-2026)", "bounce": "NVDA +1.2%, AMZN +0.7% the next day (208 cases, 2007-2026)"}


def load(files):
    o, c = {}, {}
    for f in files:
        for r in json.loads(Path(f).read_text())["data"]["results"]:
            bars = [b for b in r.get("bars", []) if not b.get("interpolated")]
            if not bars: continue
            idx = pd.to_datetime([b["begins_at"][:10] for b in bars])
            o[r["symbol"]] = pd.Series([float(b["open_price"]) for b in bars], idx)
            c[r["symbol"]] = pd.Series([float(b["close_price"]) for b in bars], idx)
    return pd.DataFrame(o).sort_index(), pd.DataFrame(c).sort_index()


def replay(op, cl, start=START):
    days = cl.index[cl.index >= pd.Timestamp(start)]
    trades = []
    for d in days:
        i = cl.index.get_loc(d)
        if i + 1 >= len(cl.index): break        # next day not in the data yet
        n = cl.index[i + 1]
        for s in OVERNIGHT:
            if s in cl and pd.notna(cl.at[d, s]) and pd.notna(op.at[n, s]):
                r = op.at[n, s] / cl.at[d, s] - 1 - COST["overnight"]
                trades.append({"desk": "overnight", "s": s, "in": str(d.date()), "out": str(n.date()),
                               "buy": round(cl.at[d, s], 2), "sell": round(op.at[n, s], 2), "pct": round(r * 100, 3), "usd": round(r * SIZE, 2)})
        spy = cl["SPY"].iloc[i] / cl["SPY"].iloc[i - 1] - 1 if i >= 1 else 0
        if spy <= -0.02:
            for s in BOUNCE:
                if s in cl and pd.notna(cl.at[d, s]) and pd.notna(cl.at[n, s]):
                    r = cl.at[n, s] / cl.at[d, s] - 1 - COST["bounce"]
                    trades.append({"desk": "bounce", "s": s, "in": str(d.date()), "out": str(n.date()), "spy_drop_pct": round(spy * 100, 2),
                                   "buy": round(cl.at[d, s], 2), "sell": round(cl.at[n, s], 2), "pct": round(r * 100, 3), "usd": round(r * SIZE, 2)})
    return trades


def summarize(trades):
    out = {}
    for desk in ("overnight", "bounce"):
        t = [x for x in trades if x["desk"] == desk]
        usd = [x["usd"] for x in t]
        nights = sorted({x["in"] for x in t})
        out[desk] = {"trades": len(t), "days": len(nights), "total_usd": round(sum(usd), 2),
                     "win_pct": round(100 * sum(u > 0 for u in usd) / len(usd), 1) if usd else None,
                     "avg_pct": round(sum(x["pct"] for x in t) / len(t), 3) if t else None,
                     "study": STUDY[desk], "cost_pct": COST[desk] * 100}
    return out


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--daily", nargs="+", required=True); ap.add_argument("--start", default=START); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    op, cl = load(a.daily)
    tr = replay(op, cl, a.start)
    doc = {"start": a.start, "as_of": str(cl.index[-1].date()), "size": SIZE, "rules": {"overnight": OVERNIGHT, "bounce": BOUNCE},
           "summary": summarize(tr), "recent": tr[-40:],
           # the same fixed rules replayed over all the history in the files (about 15 months): context, not the live test
           "lookback": {"from": str(cl.index[1].date()), **summarize(replay(op, cl, str(cl.index[1].date())))}}
    Path(a.out).write_text(json.dumps(doc, indent=1))
    for k, v in doc["summary"].items():
        print(f"{k}: {v['trades']} trades over {v['days']} days, ${v['total_usd']:+.2f}, win {v['win_pct']}%, avg {v['avg_pct']}% per trade")
