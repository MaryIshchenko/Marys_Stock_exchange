"""CLI: python turnaround_run.py --prices <historicals files...> --quality quality.json
   --backtest backtest.json [--calls calls.json] --out turnaround.json
Needs ~1+ year of daily history per stock (the 5-year file the backtest uses works)."""
import argparse, json, warnings
from datetime import date
from pathlib import Path

from stock_calls.patterns import load_ohlcv
from stock_calls.turnaround import scan, summary

warnings.filterwarnings("ignore")
ap = argparse.ArgumentParser()
ap.add_argument("--prices", nargs="+", required=True)
ap.add_argument("--quality", required=True)
ap.add_argument("--backtest", required=True)
ap.add_argument("--calls")
ap.add_argument("--out", required=True)
a = ap.parse_args()
hist = load_ohlcv(a.prices)
q = json.loads(Path(a.quality).read_text())
bt = json.loads(Path(a.backtest).read_text())
calls, owned = {}, set()
if a.calls:
    for c in json.loads(Path(a.calls).read_text())["calls"]:
        calls[c["symbol"]] = c["call"]
        if c.get("owned"):
            owned.add(c["symbol"])
items = scan(hist, q, bt, calls, owned)
as_of = str(max(d.index[-1] for d in hist.values()).date())
Path(a.out).write_text(json.dumps({"date": str(date.today()), "as_of": as_of, "items": items, "summary": summary(items)}, indent=1))
print(summary(items))
# Compact document for the dashboard database (turnaround/latest)
keep = lambda x: x["verdict"] == "BUY" or len(x["pro"]) >= 2
doc = {"date": str(date.today()), "as_of": as_of,
       "items": [{k: v for k, v in x.items() if k in ("s", "stage", "verdict", "setup", "setup_text", "drop", "hi_date", "pro", "con", "stats", "plan", "sector", "owned", "capped")}
                 for x in items if keep(x)],
       "rest": [x["s"] for x in items if x["stage"] == "turning" and not keep(x)],
       "bt": {"period": f"{bt['start']} to {bt['end']}", "stocks": bt["stocks"], "base": bt["baseline"],
              "setups": {k: v for k, v in bt["setups"].items()},
              "model": {k: bt["factors"][k] for k in ("MODEL week score", "MODEL month score")}}}
Path(a.out).with_name(Path(a.out).stem + "_doc.json").write_text(json.dumps(doc, separators=(",", ":"), default=float))
