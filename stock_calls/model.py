"""Module 2: BUY / HOLD / SELL calls on individual stocks.

Transparent factor model. Every input comes from the Robinhood connector:
  - price history  -> momentum (12-1 month), 1-month move, trend vs 200-day, RSI-14, 52-week position
  - fundamentals   -> trailing P/E (value), sector
  - analyst data   -> upside to mean target, share of Buy ratings
  - earnings cal.  -> flag if a report is within 7 days (higher risk)
  - scanner (opt.) -> forward P/E and PEG for large caps

Each factor is turned into a cross-sectional z-score (vs. the other stocks scored
the same day, clipped to +/-2), then combined with horizon-specific weights:

  week : short-term reversal (RSI, 1-month move) + trend
  month: momentum + trend + analyst upside
  year : value + momentum + analyst upside + analyst conviction

Probabilities are "chance this stock beats the S&P 500 (SPY) over the horizon".
They are deliberately conservative (35-65%) and UNCALIBRATED until the scoreboard
has enough resolved calls. Do not read 60% as a promise.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict, field

import numpy as np
import pandas as pd

WEIGHTS = {
    "week": {"rsi": -0.45, "mom_1m": -0.2, "trend": 0.25, "surprise": 0.1},
    # month: trend-following plus business momentum (growth); analysts count, but less
    # earnings surprise: stocks that beat estimates tend to drift up for ~2 months
    "month": {"mom_12_1": 0.3, "trend": 0.15, "growth": 0.2, "surprise": 0.15, "upside": 0.1, "rsi": -0.1},
    # year: what the business is worth and how good it is matter most
    "year": {"value": 0.25, "quality": 0.25, "mom_12_1": 0.2, "growth": 0.1, "upside": 0.1, "buy_share": 0.1},
}
# Backtest (Nov 2022-Nov 2026, 97 stocks): the price-based parts showed no reliable edge, so the
# odds are kept close to 50%. They widen only if the live scoreboard earns it.
PROB_SLOPE = {"week": 0.02, "month": 0.03, "year": 0.04}
PROB_CLIP = {"week": (0.45, 0.55), "month": (0.42, 0.58), "year": (0.40, 0.60)}
CALL_THRESHOLD = 0.5
MIN_ANALYSTS = 5
# Event-radar tilts (weather, geopolitics...) nudge scores. Kept small on purpose and
# graded separately: every call also stores its no-radar ("base") odds.
TILT_WEIGHT = {"week": 0.10, "month": 0.25, "year": 0.15}
HORIZON_LABEL = {"week": "1 week", "month": "1 month", "year": "1 year"}
REVIEW_DAYS = {"week": 7, "month": 30, "year": 365}

LABELS = {
    "mom_12_1": ("strong 12-month momentum", "weak 12-month momentum"),
    "mom_1m": ("big run-up this month", "sold off this month"),
    "trend": ("above its 200-day average", "below its 200-day average"),
    "rsi": ("overbought (RSI high)", "oversold (RSI low)"),
    "value": ("cheap on earnings vs peers", "expensive on earnings vs peers"),
    # Factors are ranked against the other stocks scored that day, so wording is relative.
    "upside": ("more analyst upside than peers", "less analyst upside than peers"),
    "buy_share": ("more Buy ratings than peers", "fewer Buy ratings than peers"),
    "quality": ("more profitable, less debt than peers", "less profitable or more debt than peers"),
    "growth": ("sales and earnings growing faster than peers", "sales and earnings growing slower than peers"),
    "surprise": ("beat analysts' earnings estimate", "missed analysts' earnings estimate"),
}


@dataclass
class Call:
    symbol: str
    call: str                 # owned: BUY / HOLD / SELL; not owned: BUY / WATCH / AVOID
    owned: bool
    groups: list
    price: float
    p_week: float
    p_month: float
    p_year: float
    score_month: float
    score_year: float
    analyst_target: float | None
    analyst_upside_pct: float | None
    n_analysts: int
    pe: float | None
    rsi: float | None
    earnings_soon: str | None
    reasons_for: list = field(default_factory=list)
    reasons_against: list = field(default_factory=list)
    p_week_base: float | None = None
    p_month_base: float | None = None
    p_year_base: float | None = None
    themes: list = field(default_factory=list)
    horizon: str | None = None      # which horizon carries the strongest signal
    plan: str | None = None         # plain-language timing: hold how long / sell when
    review_by: str | None = None
    stop_pct: float | None = None   # suggested stop-loss distance for BUYs
    # Raw inputs, so the dashboard can show real numbers and sources instead of "vs peers"
    mom_12_1_pct: float | None = None
    trend_pct: float | None = None
    ratings_bhs: list = field(default_factory=list)   # [buy, hold, sell] analyst counts
    ratings_updated: str | None = None
    beta: float | None = None

    def as_dict(self) -> dict:
        return asdict(self)


def rsi14(close: pd.Series) -> float:
    d = close.diff().dropna()
    up = d.clip(lower=0).ewm(alpha=1 / 14, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / 14, adjust=False).mean()
    rs = up.iloc[-1] / dn.iloc[-1] if dn.iloc[-1] > 0 else np.inf
    return float(100 - 100 / (1 + rs))


def price_features(prices: pd.DataFrame) -> pd.DataFrame:
    rows = {}
    for t in prices.columns:
        s = prices[t].dropna()
        if len(s) < 60:
            continue
        last = s.iloc[-1]
        f = {"price": float(last), "rsi": rsi14(s), "mom_1m": float(last / s.iloc[-22] - 1) if len(s) > 22 else np.nan}
        f["mom_12_1"] = float(s.iloc[-22] / s.iloc[-253] - 1) if len(s) > 253 else np.nan
        f["trend"] = float(last / s.iloc[-200:].mean() - 1) if len(s) >= 200 else np.nan
        win = s.iloc[-252:]
        rng = win.max() - win.min()
        f["pos_52w"] = float((last - win.min()) / rng) if rng > 0 else np.nan
        f["vol_d"] = float(s.pct_change().iloc[-20:].std())  # recent daily volatility
        rows[t] = f
    return pd.DataFrame(rows).T


def _z(col: pd.Series) -> pd.Series:
    """Rank-based score in [-2, 2]: robust to outliers such as a stale analyst target
    that implies +150% (one bad number must not squash everyone else's score)."""
    x = col.astype(float)
    if x.notna().sum() < 3:
        return x * 0
    pct = x.rank(pct=True, method="average")
    return (pct - pct.mean(skipna=True)) / (pct.std(skipna=True) or 1) * 1.0
    # rank percentiles have std ~0.29, so this maps to roughly -1.7..+1.7


def score(
    prices: pd.DataFrame,
    fundamentals: dict,
    ratings: dict,
    owned: set,
    groups: dict,
    earnings_dates: dict | None = None,
    tilts: dict | None = None,
    today: pd.Timestamp | None = None,
    extra: dict | None = None,
) -> list[Call]:
    """extra: {ticker: {roe, opm, debt, revg, epsg, pfcf, beta, ...}} from the Robinhood screener."""
    """prices: daily closes (columns = tickers). fundamentals/ratings: {ticker: robinhood dict}.
    groups: {ticker: [labels]}. earnings_dates: {ticker: 'YYYY-MM-DD'} for reports in the next 7 days.
    """
    earnings_dates = earnings_dates or {}
    tilts = tilts or {}
    extra = extra or {}
    today = (today or pd.Timestamp.today()).normalize()
    feat = price_features(prices)
    for t in feat.index:
        fu = fundamentals.get(t) or {}
        pe = _num(fu.get("pe_ratio"))
        feat.loc[t, "pe"] = pe
        feat.loc[t, "ey"] = 1 / pe if pe and pe > 0 else np.nan  # earnings yield
        ex = extra.get(t) or {}
        pf = _num(ex.get("pfcf"))
        feat.loc[t, "fcfy"] = 1 / pf if pf and pf > 0 else np.nan  # free-cash-flow yield
        fp = _num(ex.get("fpe"))
        feat.loc[t, "fey"] = 1 / fp if fp and fp > 0 else np.nan  # forward earnings yield
        feat.loc[t, "surprise"] = np.clip(_num(ex.get("surp")), -1, 1) if _num(ex.get("surp")) is not None else np.nan
        for k in ("roe", "opm", "debt", "revg", "epsg", "beta"):
            feat.loc[t, k] = _num(ex.get(k)) if _num(ex.get(k)) is not None else np.nan
        r = (ratings.get(t) or {})
        upd = r.get("updated_at")
        if upd and (pd.Timestamp.now(tz="UTC") - pd.Timestamp(upd)).days > 365:
            r = {}  # stale coverage (e.g. a target last updated years ago) is worse than none
        nb, nh, ns = (int(r.get(k) or 0) for k in ("num_buy_ratings", "num_hold_ratings", "num_sell_ratings"))
        n = nb + nh + ns
        tgt = _num(r.get("mean_price_target"))
        feat.loc[t, "n_analysts"] = n
        feat.loc[t, "target"] = tgt if n >= MIN_ANALYSTS else np.nan
        feat.loc[t, "upside"] = (tgt / feat.loc[t, "price"] - 1) if (tgt and n >= MIN_ANALYSTS) else np.nan
        feat.loc[t, "buy_share"] = nb / n if n >= MIN_ANALYSTS else np.nan
        feat.loc[t, "nb"], feat.loc[t, "nh"], feat.loc[t, "ns"] = nb, nh, ns
        feat.loc[t, "rupd"] = str(upd)[:10] if (upd and n) else ""

    for c in ("ey", "fey", "fcfy", "surprise", "roe", "opm", "debt", "revg", "epsg", "beta"):
        if c not in feat.columns:
            feat[c] = np.nan
    zz = {c: _z(feat[c]) for c in ["rsi", "mom_1m", "mom_12_1", "trend", "upside", "buy_share",
                                   "ey", "fey", "fcfy", "surprise", "roe", "opm", "debt", "revg", "epsg"]}
    # Composite factors: average of whichever parts a stock has (funds have none -> neutral)
    zz["value"] = pd.concat([zz["ey"], zz["fey"], zz["fcfy"]], axis=1).mean(axis=1)
    zz["quality"] = pd.concat([zz["roe"], zz["opm"], -zz["debt"]], axis=1).mean(axis=1)
    zz["growth"] = pd.concat([zz["revg"], zz["epsg"]], axis=1).mean(axis=1)
    z = pd.DataFrame(zz).fillna(0.0)  # missing factor = neutral

    calls = []
    for t in feat.index:
        sc, contrib = {}, {}
        for h, w in WEIGHTS.items():
            parts = {k: wk * z.loc[t, k] for k, wk in w.items()}
            sc[h] = float(sum(parts.values()))
            for k, v in parts.items():
                contrib[k] = contrib.get(k, 0) + (v if h != "week" else 0)
        prob = lambda h, v: float(np.clip(0.5 + PROB_SLOPE[h] * v, *PROB_CLIP[h]))
        p_base = {h: prob(h, sc[h]) for h in sc}
        tl = tilts.get(t) or {}
        tv = float(np.clip(tl.get("value", 0.0), -2, 2))
        sc = {h: sc[h] + TILT_WEIGHT[h] * tv for h in sc}
        p = {h: prob(h, sc[h]) for h in sc}
        combo = (sc["month"] + sc["year"]) / 2
        is_owned = t in owned
        if combo > CALL_THRESHOLD:
            call = "BUY"
        elif combo < -CALL_THRESHOLD:
            call = "SELL" if is_owned else "AVOID"
        else:
            call = "HOLD" if is_owned else "WATCH"  # "hold" only makes sense for a stock you own

        # A factor's wording follows the sign of its z-score; whether it is a pro or a
        # con follows the sign of its contribution (e.g. high RSI -> "overbought" -> con).
        def words(k):
            return LABELS[k][0] if z.loc[t, k] > 0 else LABELS[k][1]
        ranked = sorted(contrib.items(), key=lambda kv: kv[1], reverse=True)
        pros = [words(k) for k, v in ranked if v > 0.1][:2]
        cons = [words(k) for k, v in reversed(ranked) if v < -0.1][:2]

        f = feat.loc[t]
        h_star, plan_txt, review, stop = plan_for(call, p, f.get("vol_d"), earnings_dates.get(t), today,
                                                  float(f["beta"]) if pd.notna(f.get("beta")) else None)
        calls.append(Call(
            symbol=t, call=call, owned=is_owned, groups=sorted(groups.get(t, [])), price=round(f["price"], 2),
            p_week=round(p["week"], 3), p_month=round(p["month"], 3), p_year=round(p["year"], 3),
            score_month=round(sc["month"], 2), score_year=round(sc["year"], 2),
            analyst_target=_r(f.get("target")), analyst_upside_pct=_r(f.get("upside") * 100 if pd.notna(f.get("upside")) else None, 1),
            n_analysts=int(f.get("n_analysts") or 0), pe=_r(f.get("pe"), 1), rsi=_r(f.get("rsi"), 0),
            earnings_soon=earnings_dates.get(t), reasons_for=pros, reasons_against=cons,
            p_week_base=round(p_base["week"], 3), p_month_base=round(p_base["month"], 3), p_year_base=round(p_base["year"], 3),
            themes=list(tl.get("themes", [])), horizon=h_star, plan=plan_txt, review_by=review, stop_pct=stop,
            mom_12_1_pct=_r(f.get("mom_12_1") * 100 if pd.notna(f.get("mom_12_1")) else None, 1),
            trend_pct=_r(f.get("trend") * 100 if pd.notna(f.get("trend")) else None, 1),
            ratings_bhs=[int(f.get("nb") or 0), int(f.get("nh") or 0), int(f.get("ns") or 0)] if f.get("n_analysts") else [],
            ratings_updated=(f.get("rupd") or None),
            beta=_r(f.get("beta"), 2) if pd.notna(f.get("beta")) else None,
        ))
    order = {"SELL": 0, "BUY": 1, "AVOID": 2, "HOLD": 3, "WATCH": 4}
    return sorted(calls, key=lambda c: (order[c.call], -abs((c.score_month + c.score_year) / 2)))


def plan_for(call: str, p: dict, vol_d, earnings: str | None, today: pd.Timestamp, beta: float | None = None):
    """Turn a call into timing: which horizon carries the signal, how long to hold or how
    fast to exit, when to re-check, and (for BUYs) a stop-loss distance.

    Stop = 1.5x the typical move over the holding period (daily vol * sqrt(days)), clamped
    to 5-20%: wide enough that normal noise doesn't trigger it.
    """
    # Short-term style (Mary trades weekly): plans use the 1-week or 1-month view; the
    # 1-year odds are shown for context only. Everything is re-checked every Friday.
    edges = {h: p[h] - 0.5 for h in ("week", "month")}
    if call == "BUY":
        h = max(edges, key=lambda k: edges[k])
    elif call in ("SELL", "AVOID"):
        h = min(edges, key=lambda k: edges[k])
    else:
        h = "week"
    fri = today + pd.Timedelta(days=(4 - today.weekday()) % 7 or 7)
    review = fri.date().isoformat()
    stop = None
    if call == "BUY":
        days = {"week": 5, "month": 21}[h]
        if vol_d and np.isfinite(vol_d):
            stop = round(float(np.clip(1.5 * vol_d * np.sqrt(days), 0.04, 0.12)) * 100, 0)
        txt = f"Buy and hold {'about 1 week' if h == 'week' else '1-4 weeks'}; re-check Friday {review}"
        if stop:
            txt += f"; exit if it falls {stop:.0f}% from your entry"
        if earnings:
            txt = f"Wait until after earnings ({earnings}), then: " + txt[0].lower() + txt[1:]
        if beta and beta >= 2:
            txt += "; very volatile (beta " + f"{beta:.1f}" + "): keep the position small"
    elif call == "SELL":
        txt = "Sell by Friday " + review if h == "week" else "Sell within the next 2 weeks"
        if earnings:
            txt += f" (earnings {earnings}: big move possible either way)"
    elif call == "AVOID":
        txt = f"Don't buy; re-check Friday {review}"
    elif call == "WATCH":
        txt = f"Not compelling yet; re-check Friday {review}"
    else:
        txt = f"No action; re-check Friday {review}"
    return h, txt, review, stop


def _num(v):
    try:
        x = float(v)
        return x if np.isfinite(x) else None
    except (TypeError, ValueError):
        return None


def _r(v, d=2):
    return None if v is None or (isinstance(v, float) and not np.isfinite(v)) else round(float(v), d)
