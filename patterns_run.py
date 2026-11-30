"""Run chart-pattern detection on saved Robinhood price files.

    python patterns_run.py --prices h1.json [h2.json ...] --symbols calls_doc.json \
        [--live prices_latest.json] --alerts alerts.json --charts charts.json

--symbols: the calls doc (to get the covered symbols and which are owned).
--live: {"q": {SYM: [last, pct]}} (intraday) appends today's live price before detecting.
Writes alerts.json (dashboard + email) and charts.json (dashboard chart data).
"""
import argparse
import json
from pathlib import Path

from stock_calls.patterns import chart_series, detect, load_ohlcv

ORDER = {"turnaround": 0, "news_bounce": 1, "losing_streak": 2, "losing_weeks": 3, "weekday_pattern": 4}

ap = argparse.ArgumentParser()
ap.add_argument("--prices", nargs="+", required=True)
ap.add_argument("--symbols", required=True)
ap.add_argument("--live")
ap.add_argument("--alerts", required=True)
ap.add_argument("--charts", required=True)
a = ap.parse_args()

doc = json.loads(Path(a.symbols).read_text())
calls = {c.get("s") or c.get("symbol"): c for c in doc["calls"]}
live = (json.loads(Path(a.live).read_text()).get("q", {}) if a.live else {})
data = load_ohlcv(a.prices)

alerts, charts = [], {}
for sym, c in calls.items():
    df = data.get(sym)
    if df is None:
        continue
    lp = live.get(sym, [None])[0]
    for al in detect(sym, df, lp):
        al["owned"] = "owned" in (c.get("g") or c.get("groups") or [])
        al["call"] = c.get("c") or c.get("call")
        alerts.append(al)
    charts[sym] = chart_series(df)

alerts.sort(key=lambda x: (not x["owned"], ORDER[x["type"]]))
Path(a.alerts).write_text(json.dumps(alerts, indent=1))
Path(a.charts).write_text(json.dumps(charts, separators=(",", ":")))
print(f"{len(alerts)} alerts on {len(charts)} stocks")
for x in alerts:
    h = x.get("history") or {}
    hist = (f" | history: up {h['up_pct']:.0f}% of {h['n']} times 5 days later, avg {h['avg_pct']:+.1f}%"
            if h.get("up_pct") is not None else (f" | history: only {h['n']} past cases" if h else ""))
    print(f"{'*' if x['owned'] else ' '} {x['symbol']:6} {x['type']:15} {x['text']}{hist}")
