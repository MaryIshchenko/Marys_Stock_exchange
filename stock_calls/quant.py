"""Small quant model: many weak signals -> one score per stock -> hold the top N for a week. Long only, no borrowing.

    python -m stock_calls.quant --data <data branch folder> --out quant.json          # full S&P 500 + extras
    python -m stock_calls.quant --closes c.csv --opens o.csv --out quant.json          # any wide CSVs

Signals (each turned into a cross-sectional z-score on every rebalance day, using only data up to that day):
  momentum     12-month return, skipping the last month (stocks that rose keep rising)
  reversal     minus the last 5 days' return (last week's losers bounce, winners give back)
  near_high    price vs its 52-week high (stocks near highs keep going)
  low_vol      minus 60-day volatility (calm stocks earn about as much with less risk)
  trend        price vs its 200-day average
  season       the stock's average return in the same calendar month over the past 10 years
  overnight    the stock's average overnight move over the last 60 days (needs opens; from the event study)
Combining: walk-forward. Each signal's weight = its average past rank correlation with the next week's return
(its "IC") over the previous 5 years, floored at 0, so a signal only counts once it has worked before, and
the weights change as signals fade. Nothing from the future is used.
Portfolio: every 5 trading days, hold the top N (default 20) equally; 0.10% cost on the money that changes hands.
Results are compared with the S&P 500 (SPY) and with holding every stock in the universe equally, and split into
before/after 2019 (the newer part is the honest test). Warning: the stock list is today's, so stocks that went
bankrupt or were dropped are missing; that makes every backtest here look better than reality.
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

HOLD = 5
TOP = 20
COST = 0.001
IC_YEARS = 5
SPLIT = pd.Timestamp("2019-01-01")
SKIP = {"SPY", "QQQ", "IWM", "DIA", "RSP"}  # benchmarks, not picks


def zscore(df):
    df = df.clip(df.quantile(0.02, axis=1), df.quantile(0.98, axis=1), axis=0)
    return df.sub(df.mean(axis=1), axis=0).div(df.std(axis=1).replace(0, np.nan), axis=0)


def signals(px, opens=None):
    r = px.pct_change(fill_method=None)
    sig = {
        "momentum": px.shift(21) / px.shift(252) - 1,
        "reversal": -(px / px.shift(5) - 1),
        "near_high": px / px.rolling(252, min_periods=200).max() - 1,
        "low_vol": -r.rolling(60, min_periods=40).std(),
        "trend": px / px.rolling(200, min_periods=150).mean() - 1,
    }
    m = px.resample("ME").last().pct_change(fill_method=None)
    seas = pd.DataFrame(index=m.index, columns=m.columns, dtype=float)
    for mon in range(1, 13):
        rows = m[m.index.month == mon]
        seas.loc[rows.index] = rows.shift(1).rolling(10, min_periods=5).mean().values  # past years' same month only
    # for a day in month M, use the same-month history known at the start of M
    seas.index = seas.index.to_period("M")
    sig["season"] = pd.DataFrame(seas.reindex(px.index.to_period("M")).values, index=px.index, columns=px.columns)
    if opens is not None:
        night = opens.reindex(px.index) / px.shift(1) - 1
        sig["overnight"] = night.rolling(60, min_periods=40).mean()
    return sig


def backtest(px, opens=None, top=TOP, hold=HOLD, cost=COST):
    px = px.loc[:, [c for c in px.columns if c not in SKIP or c == "SPY"]]
    stocks = [c for c in px.columns if c not in SKIP]
    S = signals(px[stocks], None if opens is None else opens[[c for c in stocks if c in opens]])
    dates = px.index[260::hold].union(px.index[-1:])        # always score the latest day too (for today's picks)
    fwd = (px[stocks].shift(-hold) / px[stocks] - 1).reindex(dates)
    Z = {k: zscore(v.reindex(dates)[stocks]) for k, v in S.items()}
    rk = fwd.rank(axis=1)
    ic = pd.DataFrame({k: z.rank(axis=1).corrwith(rk, axis=1) for k, z in Z.items()})     # per rebalance date
    per_year = int(252 / hold)
    # weight at date t uses ICs up to t-1 period (t's own forward return is not known yet)
    w = ic.shift(1).rolling(IC_YEARS * per_year, min_periods=2 * per_year).mean().clip(lower=0)
    w = w.div(w.sum(axis=1).replace(0, np.nan), axis=0)
    score = sum(Z[k].mul(w[k], axis=0) for k in Z)
    tradable = px[stocks].reindex(dates).notna() & fwd.notna()
    rows, prev = [], set()
    for d in dates:
        if w.loc[d].isna().all(): continue
        sc = score.loc[d][tradable.loc[d]].dropna()
        if len(sc) < top * 2: continue
        pick = list(sc.nlargest(top).index)
        turn = len(set(pick) ^ prev) / (2 * top) if prev else 1.0
        ret = float(fwd.loc[d, pick].mean()) - cost * turn * 2
        ew = float(fwd.loc[d][tradable.loc[d]].mean())
        spy = float(px["SPY"].shift(-hold).reindex([d]).iloc[0] / px["SPY"].reindex([d]).iloc[0] - 1) if "SPY" in px else np.nan
        rows.append({"date": d, "ret": ret, "equal_weight": ew, "spy": spy, "turnover": turn})
        prev = set(pick)
    bt = pd.DataFrame(rows).set_index("date").dropna()
    return bt, ic, w, score, tradable


def stats(r, per_year):
    if len(r) < 4: return None
    eq = (1 + r).cumprod()
    yrs = len(r) / per_year
    return {"cagr_pct": round((eq.iloc[-1] ** (1 / yrs) - 1) * 100, 1), "vol_pct": round(r.std() * np.sqrt(per_year) * 100, 1),
            "max_drawdown_pct": round(((eq / eq.cummax()) - 1).min() * 100, 1), "weeks": len(r), "win_weeks_pct": round((r > 0).mean() * 100, 1)}


def report(bt, ic, w, score, tradable, px, top=TOP, hold=HOLD):
    per_year = int(252 / hold)
    out = {}
    for lab, part in (("all", bt), ("before_2019", bt[bt.index < SPLIT]), ("since_2019", bt[bt.index >= SPLIT])):
        out[lab] = {k: stats(part[k], per_year) for k in ("ret", "equal_weight", "spy")}
        if len(part): out[lab]["beat_equal_weight_weeks_pct"] = round(((part["ret"] - part["equal_weight"]) > 0).mean() * 100, 1)
    d = score.index[score.notna().any(axis=1)][-1]
    sc = score.loc[d][px.reindex([d]).iloc[0].reindex(score.columns).notna()].dropna()
    picks = sc.nlargest(top)
    return {"rebalance_every_days": hold, "top": top, "cost_pct": COST * 100, "universe": int(px.shape[1]),
            "period": [str(bt.index[0].date()), str(bt.index[-1].date())], "results": out,
            "signal_ic_avg": {k: round(float(v), 4) for k, v in ic.mean().items()},
            "signal_ic_since_2019": {k: round(float(v), 4) for k, v in ic[ic.index >= SPLIT].mean().items()},
            "weights_now": {k: round(float(v), 3) for k, v in w.dropna(how="all").iloc[-1].items()},
            "picks_date": str(d.date()), "picks": [{"s": s, "score": round(float(v), 2)} for s, v in picks.items()],
            "note": "Backtest uses today's stock list (survivorship bias): real results would be worse. Paper test before any money.",
            "live": live(bt)}


LIVE_START = pd.Timestamp("2026-12-01")


def live(bt):
    """The paper test: the same fixed rules from LIVE_START on (each week is added once its 5 days have passed)."""
    b = bt[bt.index >= LIVE_START]
    if b.empty: return {"start": str(LIVE_START.date()), "weeks": 0}
    g = lambda k: round(float(((1 + b[k]).prod() - 1) * 100), 2)
    return {"start": str(LIVE_START.date()), "weeks": len(b), "model_pct": g("ret"), "equal_weight_pct": g("equal_weight"), "spy_pct": g("spy"),
            "usd_on_1000": round(float((1 + b["ret"]).prod() - 1) * 1000, 2),
            "weekly": [{"week_of": str(d.date()), "model_pct": round(r.ret * 100, 2), "spy_pct": round(r.spy * 100, 2)} for d, r in b.iterrows()]}


def load(args):
    if args.data:
        d = Path(args.data)
        px = pd.read_parquet(d / "prices_adj.parquet").astype(float)
        op = pd.read_parquet(d / "prices_open.parquet").astype(float) if (d / "prices_open.parquet").exists() else None
        cl = pd.read_parquet(d / "prices_close.parquet").astype(float) if op is not None else None
        if op is not None: op = op / cl * px.reindex_like(cl)          # put opens on the dividend-adjusted scale
        keep = None
        if (d / "universe.json").exists():   # stocks only: S&P 500 + Mary's extra names (no ETFs, futures or indexes)
            u = json.loads((d / "universe.json").read_text()); keep = set(u.get("sp500", [])) | set(u.get("extra", [])) | {"SPY"}
        px = px.loc[:, [c for c in px.columns if (keep is None or c in keep) and not c.startswith("^") and "=" not in c]]
    else:
        px = pd.read_csv(args.closes, index_col=0, parse_dates=True).astype(float)
        op = pd.read_csv(args.opens, index_col=0, parse_dates=True).astype(float) if args.opens else None
    px = px[px.index >= pd.Timestamp(args.start)]
    return px.sort_index(), (op.sort_index() if op is not None else None)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--data"); ap.add_argument("--closes"); ap.add_argument("--opens"); ap.add_argument("--start", default="1999-01-01")
    ap.add_argument("--top", type=int, default=TOP); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    px, op = load(a)
    bt, ic, w, score, tradable = backtest(px, op, top=a.top)
    res = report(bt, ic, w, score, tradable, px, top=a.top)
    Path(a.out).write_text(json.dumps(res, indent=1))
    for lab, v in res["results"].items():
        f = lambda k: v[k] and f"{v[k]['cagr_pct']:+.1f}%/yr (worst drop {v[k]['max_drawdown_pct']}%)"
        print(f"{lab:12s} model {f('ret')} | all stocks equally {f('equal_weight')} | S&P 500 {f('spy')} | model beat equal-weight in {v.get('beat_equal_weight_weeks_pct')}% of weeks")
    print("signal ICs (avg / since 2019):", {k: (res['signal_ic_avg'][k], res['signal_ic_since_2019'][k]) for k in res['signal_ic_avg']})
    print("weights now:", res["weights_now"]); print("picks", res["picks_date"], [p["s"] for p in res["picks"]])
