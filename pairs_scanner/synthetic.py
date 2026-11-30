"""Fake price data with known answers, for testing without a network.

Group "demo": AAA/BBB share a common driver plus a mean-reverting gap
(cointegrated), and AAA has just been pushed away from BBB so the pair should
be flagged. CCC and DDD are independent random walks (should not pair).
"""

from __future__ import annotations

import numpy as np
import pandas as pd


def make_demo_prices(days: int = 756, seed: int = 7) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range(end=pd.Timestamp.today().normalize(), periods=days)

    common = np.cumsum(rng.normal(0, 0.012, days))      # shared "industry" factor
    gap = np.zeros(days)                                 # OU process, half-life ~10d
    theta = np.log(2) / 10
    for t in range(1, days):
        gap[t] = gap[t - 1] * (1 - theta) + rng.normal(0, 0.008)
    gap[-8:] += np.linspace(0.02, 0.09, 8)               # fresh divergence

    log_bbb = np.log(80) + common + rng.normal(0, 0.002, days)
    log_aaa = np.log(50) + 1.0 * common + gap

    log_ccc = np.log(120) + np.cumsum(rng.normal(0, 0.015, days))
    log_ddd = np.log(30) + np.cumsum(rng.normal(0, 0.02, days))

    return pd.DataFrame(
        {"AAA": np.exp(log_aaa), "BBB": np.exp(log_bbb), "CCC": np.exp(log_ccc), "DDD": np.exp(log_ddd)},
        index=idx,
    )
