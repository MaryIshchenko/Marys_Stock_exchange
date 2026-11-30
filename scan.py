"""Pairs scanner: find cointegrated stock pairs and flag current divergences.

Usage:
    python scan.py                          # scan every sector in config.UNIVERSE
    python scan.py --sectors big_banks oil_majors
    python scan.py --z-entry 1.5            # more sensitive
    python scan.py --demo                   # synthetic data, no internet needed
"""

from __future__ import annotations

import argparse
from datetime import datetime
from pathlib import Path

import pandas as pd

from pairs_scanner import config
from pairs_scanner.discovery import find_pairs
from pairs_scanner.signals import current_signal


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--sectors", nargs="+", choices=list(config.UNIVERSE), help="sector groups to scan (default: all)")
    p.add_argument("--years", type=int, default=config.LOOKBACK_YEARS)
    p.add_argument("--max-pvalue", type=float, default=config.MAX_PVALUE)
    p.add_argument("--z-window", type=int, default=config.ZSCORE_WINDOW)
    p.add_argument("--z-entry", type=float, default=config.Z_ENTRY)
    p.add_argument("--z-exit", type=float, default=config.Z_EXIT)
    p.add_argument("--no-stability", action="store_true", help="skip the recent-half cointegration check")
    p.add_argument("--no-cache", action="store_true", help="force fresh download")
    p.add_argument("--demo", action="store_true", help="use synthetic data (offline test)")
    p.add_argument("--robinhood-json", help="saved Robinhood get_equity_historicals response to use instead of Yahoo")
    return p.parse_args()


def main() -> None:
    args = parse_args()

    if args.demo:
        from pairs_scanner.synthetic import make_demo_prices
        groups = {"demo": make_demo_prices()}
    elif args.robinhood_json:
        from pairs_scanner.robinhood import load_robinhood_json
        prices = load_robinhood_json(args.robinhood_json)
        print(f"Loaded {prices.shape[1]} tickers, {len(prices)} days ({prices.index[0].date()} to {prices.index[-1].date()})")
        names = args.sectors or list(config.UNIVERSE)
        groups = {n: prices[[t for t in config.UNIVERSE[n] if t in prices.columns]] for n in names}
    else:
        from pairs_scanner.data import load_prices
        names = args.sectors or list(config.UNIVERSE)
        all_tickers = sorted({t for n in names for t in config.UNIVERSE[n]})
        print(f"Downloading {len(all_tickers)} tickers, {args.years}y of daily prices...")
        prices = load_prices(all_tickers, args.years, use_cache=not args.no_cache)
        groups = {n: prices[[t for t in config.UNIVERSE[n] if t in prices.columns]] for n in names}

    pairs_rows, signal_rows = [], []
    for group, px in groups.items():
        if px.shape[1] < 2:
            continue
        formation = px.iloc[: -config.HOLDOUT_DAYS] if config.HOLDOUT_DAYS else px
        pairs = find_pairs(
            formation, group,
            min_corr=config.MIN_CORRELATION,
            max_pvalue=args.max_pvalue,
            require_stable=config.REQUIRE_STABLE and not args.no_stability,
            min_half_life=config.MIN_HALF_LIFE_DAYS,
            max_half_life=config.MAX_HALF_LIFE_DAYS,
        )
        tested = px.shape[1] * (px.shape[1] - 1) // 2
        print(f"[{group}] {tested} pairs tested -> {len(pairs)} cointegrated")
        for pair in pairs:
            pairs_rows.append(pair.as_dict())
            signal_rows.append(current_signal(px, pair, args.z_window, args.z_entry, args.z_exit))

    out = Path("output")
    out.mkdir(exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M")

    if not signal_rows:
        print("\nNo cointegrated pairs found. Try --years 2, --max-pvalue 0.1, or --no-stability.")
        return

    signals = pd.DataFrame(signal_rows).sort_values("z", key=abs, ascending=False)
    pd.DataFrame(pairs_rows).to_csv(out / f"pairs_{stamp}.csv", index=False)
    signals.to_csv(out / f"signals_{stamp}.csv", index=False)

    flagged = signals[signals.status == "DIVERGED"]
    cols = ["pair", "group", "z", "z_5d_ago", "a_20d_pct", "b_20d_pct", "half_life_days", "coint_p"]
    pd.set_option("display.width", 160)

    print(f"\n=== DIVERGED (|z| >= {args.z_entry}) ===")
    if flagged.empty:
        print("none right now")
    else:
        print(flagged[cols].to_string(index=False))
        print()
        for _, r in flagged.iterrows():
            print(f"  {r.pair}: {r.idea}")

    print("\n=== All cointegrated pairs ===")
    print(signals[["pair", "group", "status", "z", "half_life_days", "coint_p", "coint_p_recent"]].to_string(index=False))
    print(f"\nSaved: output/pairs_{stamp}.csv, output/signals_{stamp}.csv")
    print("Next: check news for each DIVERGED pair before trusting it. A real event can make a gap permanent.")


if __name__ == "__main__":
    main()
