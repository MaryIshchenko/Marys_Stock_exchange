"""CLI: python backtest_run.py --prices <5-year daily historicals files...> --out backtest.json
Re-run monthly (or when the stock list changes); the daily run only reads backtest.json."""
import argparse, json, warnings
from pathlib import Path

from stock_calls.backtest import run
from stock_calls.patterns import load_ohlcv

warnings.filterwarnings("ignore")
ap = argparse.ArgumentParser()
ap.add_argument("--prices", nargs="+", required=True)
ap.add_argument("--out", required=True)
a = ap.parse_args()
out = run(load_ohlcv(a.prices))[0]
Path(a.out).write_text(json.dumps(out, indent=1, default=float))
for k, v in out["setups"].items():
    print(f"{k:36s} week {v['week']}  month {v['month']}")
