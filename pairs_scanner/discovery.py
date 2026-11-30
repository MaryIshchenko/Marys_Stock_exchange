"""Find cointegrated pairs within a group of related stocks.

Correlation says two stocks move together. Cointegration is stronger: it says a
weighted gap between them (the *spread*) keeps pulling back to a stable level.
That mean reversion is what a pairs trade bets on.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from itertools import combinations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.tsa.stattools import coint


@dataclass
class Pair:
    group: str
    a: str
    b: str
    hedge_ratio: float      # spread = log(A) - hedge_ratio * log(B) - intercept
    intercept: float
    pvalue: float           # Engle-Granger, full lookback
    pvalue_recent: float    # Engle-Granger, most recent half (stability check)
    correlation: float
    half_life_days: float   # how fast the spread tends to close

    def as_dict(self) -> dict:
        return asdict(self)


def hedge_ratio(log_a: pd.Series, log_b: pd.Series) -> tuple[float, float]:
    """OLS of log(A) on log(B). Returns (beta, intercept)."""
    model = sm.OLS(log_a.values, sm.add_constant(log_b.values)).fit()
    intercept, beta = model.params
    return float(beta), float(intercept)


def half_life(spread: pd.Series) -> float:
    """Ornstein-Uhlenbeck half-life: days for a gap to shrink by half."""
    lagged = spread.shift(1).dropna()
    delta = spread.diff().dropna()
    lam = sm.OLS(delta.values, sm.add_constant(lagged.values)).fit().params[1]
    if lam >= 0:
        return float("inf")  # not mean-reverting
    return float(-np.log(2) / lam)


def _best_direction(log_a: pd.Series, log_b: pd.Series) -> tuple[bool, float]:
    """Engle-Granger depends on which leg is the dependent variable; test both, keep the stronger.

    Returns (a_is_dependent, pvalue).
    """
    p_ab = coint(log_a, log_b)[1]
    p_ba = coint(log_b, log_a)[1]
    return (True, p_ab) if p_ab <= p_ba else (False, p_ba)


def find_pairs(
    prices: pd.DataFrame,
    group: str,
    min_corr: float,
    max_pvalue: float,
    require_stable: bool,
    min_half_life: float,
    max_half_life: float,
) -> list[Pair]:
    logp = np.log(prices)
    found: list[Pair] = []

    for t1, t2 in combinations(prices.columns, 2):
        corr = logp[t1].corr(logp[t2])
        if corr < min_corr:
            continue

        t1_dependent, pval = _best_direction(logp[t1], logp[t2])
        a, b = (t1, t2) if t1_dependent else (t2, t1)
        if pval > max_pvalue:
            continue

        recent = logp.iloc[len(logp) // 2 :]
        p_recent = coint(recent[a], recent[b])[1]
        if require_stable and p_recent > max_pvalue:
            continue

        beta, alpha = hedge_ratio(logp[a], logp[b])
        if beta <= 0:
            continue  # negative hedge ratio isn't a sensible "similar companies" pair

        spread = logp[a] - beta * logp[b] - alpha
        hl = half_life(spread)
        if not (min_half_life <= hl <= max_half_life):
            continue

        found.append(Pair(group, a, b, beta, alpha, float(pval), float(p_recent), float(corr), hl))

    return sorted(found, key=lambda p: p.pvalue)
