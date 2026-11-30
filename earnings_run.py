"""CLI: python earnings_run.py --prices <history files> --upcoming upcoming.json --iv iv.json
   [--history data/eps_history.txt] [--calls calls.json] --out preearn.json
upcoming.json: [{"s","date","timing","est"}] from get_earnings_calendar (next 21 days, actual null).
iv.json: {SYM: atmIv30Day as a decimal} from preview_scan."""
import argparse, json, warnings
from datetime import date
from pathlib import Path

from stock_calls.earnings_watch import FINDINGS, load_history, summary, watch
from stock_calls.patterns import load_ohlcv

warnings.filterwarnings("ignore")
ap = argparse.ArgumentParser()
ap.add_argument("--prices", nargs="+", required=True)
ap.add_argument("--upcoming", required=True)
ap.add_argument("--iv", required=True)
ap.add_argument("--history", default="data/eps_history.txt")
ap.add_argument("--calls")
ap.add_argument("--out", required=True)
a = ap.parse_args()
calls = {c["symbol"]: c["call"] for c in json.loads(Path(a.calls).read_text())["calls"]} if a.calls else {}
items = watch(json.loads(Path(a.upcoming).read_text()), load_history(a.history), load_ohlcv(a.prices),
              json.loads(Path(a.iv).read_text()), calls)
doc = {"date": str(date.today()), "items": items, "findings": FINDINGS, "summary": summary(items)}
Path(a.out).write_text(json.dumps(doc, indent=1, default=float))
print(doc["summary"])
