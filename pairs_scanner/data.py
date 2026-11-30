"""Price download with a simple local CSV cache."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd

CACHE_DIR = Path("data")


def _cache_path(tickers: list[str], years: int) -> Path:
    key = "_".join(sorted(tickers))
    if len(key) > 80:
        key = f"{len(tickers)}tickers_{abs(hash(key)) % 10**8}"
    return CACHE_DIR / f"prices_{key}_{years}y_{date.today():%Y%m%d}.csv"


def load_prices(tickers: list[str], years: int, use_cache: bool = True) -> pd.DataFrame:
    """Daily adjusted close prices, one column per ticker, index = date.

    Cached per day so repeated runs don't re-download.
    """
    path = _cache_path(tickers, years)
    if use_cache and path.exists():
        return pd.read_csv(path, index_col=0, parse_dates=True)

    import yfinance as yf  # imported lazily so demo mode works without it

    raw = yf.download(
        tickers,
        period=f"{years}y",
        auto_adjust=True,   # split/dividend-adjusted prices
        progress=False,
        group_by="column",
    )
    if raw.empty:
        raise RuntimeError("No data returned from Yahoo Finance. Check tickers / network.")

    prices = raw["Close"] if isinstance(raw.columns, pd.MultiIndex) else raw[["Close"]]
    if isinstance(prices, pd.Series):
        prices = prices.to_frame(tickers[0])

    prices = prices.dropna(axis=1, thresh=int(len(prices) * 0.95))  # drop tickers with gaps
    prices = prices.ffill().dropna()

    missing = sorted(set(tickers) - set(prices.columns))
    if missing:
        print(f"  ! dropped (missing/insufficient data): {', '.join(missing)}")

    CACHE_DIR.mkdir(exist_ok=True)
    prices.to_csv(path)
    return prices
