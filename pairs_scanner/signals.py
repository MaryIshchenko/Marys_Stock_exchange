"""Turn a cointegrated pair into a current divergence signal."""

from __future__ import annotations

import numpy as np
import pandas as pd

from .discovery import Pair


def spread_series(prices: pd.DataFrame, pair: Pair) -> pd.Series:
    logp = np.log(prices)
    return logp[pair.a] - pair.hedge_ratio * logp[pair.b] - pair.intercept


def zscore(spread: pd.Series, window: int) -> pd.Series:
    mean = spread.rolling(window).mean()
    std = spread.rolling(window).std()
    return (spread - mean) / std


def current_signal(prices: pd.DataFrame, pair: Pair, window: int, z_entry: float, z_exit: float) -> dict:
    z = zscore(spread_series(prices, pair), window).dropna()
    z_now = float(z.iloc[-1])
    z_5d_ago = float(z.iloc[-6]) if len(z) > 5 else np.nan

    if z_now >= z_entry:
        status = "DIVERGED"
        idea = f"{pair.a} rich vs {pair.b}: short {pair.a} / long {pair.b}"
    elif z_now <= -z_entry:
        status = "DIVERGED"
        idea = f"{pair.a} cheap vs {pair.b}: long {pair.a} / short {pair.b}"
    elif abs(z_now) <= z_exit:
        status = "normal"
        idea = ""
    else:
        status = "watch"
        idea = ""

    # 20-day price move of each leg, to show *which* stock caused the gap
    ret = prices[[pair.a, pair.b]].pct_change(20).iloc[-1] * 100

    return {
        "group": pair.group,
        "pair": f"{pair.a}/{pair.b}",
        "a": pair.a,
        "b": pair.b,
        "status": status,
        "z": round(z_now, 2),
        "z_5d_ago": round(z_5d_ago, 2),
        "a_20d_pct": round(float(ret[pair.a]), 1),
        "b_20d_pct": round(float(ret[pair.b]), 1),
        "half_life_days": round(pair.half_life_days, 1),
        "coint_p": round(pair.pvalue, 4),
        "coint_p_recent": round(pair.pvalue_recent, 4),
        "hedge_ratio": round(pair.hedge_ratio, 3),
        "idea": idea,
        "as_of": z.index[-1].date().isoformat(),
    }
