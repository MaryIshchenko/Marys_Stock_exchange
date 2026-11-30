"""One run of the desk: scan + advise, as JSON for the scheduled task to apply.

    python daily.py --robinhood-json prices.json --positions positions.json \
        [--quotes quotes.json] --out run.json

positions.json: list of the desk's `positions` documents, each with `_id`.
quotes.json (optional, intraday): {"KO": 61.2, ...}; overrides the last close.

Pairs are tiered:
  strict  - cointegrated on full window AND recent half, p <= 0.05 (trade-grade)
  watch   - cointegrated on full window, p <= 0.10 (watchlist only, never proposed)
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import pandas as pd

from pairs_scanner import config
from pairs_scanner.advisor import advise
from pairs_scanner.discovery import find_pairs
from pairs_scanner.robinhood import load_robinhood_json
from pairs_scanner.signals import current_signal


def scan(prices: pd.DataFrame) -> list[dict]:
    rows = []
    for group, tickers in config.UNIVERSE.items():
        px = prices[[t for t in tickers if t in prices.columns]]
        if px.shape[1] < 2:
            continue
        formation = px.iloc[: -config.HOLDOUT_DAYS]
        common = dict(min_corr=config.MIN_CORRELATION, min_half_life=config.MIN_HALF_LIFE_DAYS,
                      max_half_life=config.MAX_HALF_LIFE_DAYS)
        strict = {(p.a, p.b) for p in find_pairs(formation, group, max_pvalue=0.05, require_stable=True, **common)}
        for pair in find_pairs(formation, group, max_pvalue=0.10, require_stable=False, **common):
            sig = current_signal(px, pair, config.ZSCORE_WINDOW, config.Z_ENTRY, config.Z_EXIT)
            sig["tier"] = "strict" if (pair.a, pair.b) in strict else "watch"
            rows.append(sig)
    return sorted(rows, key=lambda r: -abs(r["z"]))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--robinhood-json", required=True)
    ap.add_argument("--positions", required=True)
    ap.add_argument("--quotes")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    prices = load_robinhood_json(args.robinhood_json)
    if args.quotes:
        live = json.loads(Path(args.quotes).read_text())
        today = pd.Timestamp.today().normalize()
        row = prices.iloc[-1].copy()
        for t, v in live.items():
            if t in row.index and v:
                row[t] = float(v)
        prices.loc[today] = row
        prices = prices.sort_index()

    signals = scan(prices)
    positions = json.loads(Path(args.positions).read_text())
    latest = {t: round(float(v), 4) for t, v in prices.iloc[-1].items()}
    result = advise(signals, positions, latest)
    result["signals"] = signals
    result["as_of"] = str(prices.index[-1].date())
    Path(args.out).write_text(json.dumps(result, indent=2, default=str))

    print(f"as of {result['as_of']}: {len(signals)} pairs "
          f"({sum(s['tier'] == 'strict' for s in signals)} strict), "
          f"{len(result['new'])} new ideas, {len(result['changes'])} changes")
    for c in result["changes"]:
        print("  -", c)


if __name__ == "__main__":
    main()
