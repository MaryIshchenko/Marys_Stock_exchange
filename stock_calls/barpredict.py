"""Can the next 15- or 30-minute bar's direction be predicted from what the chart shows right now?

    python -m stock_calls.barpredict --bars <get_equity_historicals 5minute or 30minute files> --minutes 15 --out res.json

Features known at the close of each bar (no peeking):
  r1, r2, r3, r6       the stock's return over the last 1, 2, 3, 6 bars
  r_day, gap           return since today's open; today's open vs yesterday's close
  vwap_dist            close vs today's volume-weighted average price
  range_pos            where the close sits in today's high-low range (0 = low, 1 = high)
  bar_close_pos        where the close sits inside this bar's range
  bar_range            this bar's high-low range, % of price
  vol_ratio            this bar's volume vs the average for the same time of day over the last 20 days
  rsi                  14-bar RSI
  tod                  which bar of the day it is
  spy_r1, spy_r_day    the S&P 500 (SPY) over the last bar and since its open
  rel_r1               the stock minus SPY over the last bar
  prev_day             yesterday's full-day return
Target: is the NEXT bar up or down (and by how much)?
Test: models learn on the first 70% of days and are scored only on the last 30% (days they never saw).
Models: always-guess-up baseline, logistic regression, gradient-boosted trees. Sanity check: the same model trained
on shuffled answers must score about 50%. Trading check (long only): buy only when the model is most confident
(top 10% / top 2% of its up-probabilities) and sell at the next bar's close; costs 0.03% per round trip.
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

COST = 0.0003


def load(files):
    out = {}
    for f in files:
        for r in json.loads(Path(f).read_text())["data"]["results"]:
            b = [x for x in r.get("bars", []) if not x.get("interpolated")]
            if not b: continue
            df = pd.DataFrame({"t": pd.to_datetime([x["begins_at"] for x in b], utc=True).tz_convert("America/New_York"),
                               "o": [float(x["open_price"]) for x in b], "h": [float(x["high_price"]) for x in b],
                               "l": [float(x["low_price"]) for x in b], "c": [float(x["close_price"]) for x in b],
                               "v": [float(x.get("volume") or 0) for x in b]}).set_index("t").sort_index()
            df = df.between_time("09:30", "15:59")
            out.setdefault(r["symbol"], []).append(df)
    return {s: pd.concat(v).loc[lambda d: ~d.index.duplicated()].sort_index() for s, v in out.items()}


def resample(df, minutes):
    if minutes in (None, 0): return df
    g = df.resample(f"{minutes}min", origin="start_day", offset="9h30min")
    r = pd.DataFrame({"o": g["o"].first(), "h": g["h"].max(), "l": g["l"].min(), "c": g["c"].last(), "v": g["v"].sum()}).dropna()
    return r.between_time("09:30", "15:59")


def features(df, spy):
    d = df.copy(); day = d.index.date
    c = d["c"]; d["day"] = day
    for k in (1, 2, 3, 6): d[f"r{k}"] = c.groupby(day).pct_change(k)          # within the day only
    first_open = d.groupby("day")["o"].transform("first")
    d["r_day"] = c / first_open - 1
    daily_close = c.groupby(day).last(); prev_close = daily_close.shift(1)
    d["gap"] = first_open / d["day"].map(prev_close) - 1
    d["prev_day"] = d["day"].map(daily_close.pct_change().shift(1))           # YESTERDAY's return (shift(1): today's close isn't known yet)
    pv = (c * d["v"]).groupby(day).cumsum(); vv = d["v"].groupby(day).cumsum().replace(0, np.nan)
    d["vwap_dist"] = c / (pv / vv) - 1
    hi = d["h"].groupby(day).cummax(); lo = d["l"].groupby(day).cummin()
    d["range_pos"] = (c - lo) / (hi - lo).replace(0, np.nan)
    d["bar_close_pos"] = (c - d["l"]) / (d["h"] - d["l"]).replace(0, np.nan)
    d["bar_range"] = (d["h"] - d["l"]) / c
    d["tod"] = d.groupby("day").cumcount()
    slot_avg = d.groupby("tod")["v"].transform(lambda s: s.shift(1).rolling(20, min_periods=5).mean())
    d["vol_ratio"] = d["v"] / slot_avg.replace(0, np.nan)
    delta = c.diff(); up = delta.clip(lower=0).rolling(14).mean(); dn = (-delta.clip(upper=0)).rolling(14).mean()
    d["rsi"] = 100 - 100 / (1 + up / dn.replace(0, np.nan))
    s = spy.reindex(d.index)
    d["spy_r1"] = s["c"].groupby(day).pct_change(1)
    d["spy_r_day"] = s["c"] / s["o"].groupby(day).transform("first") - 1
    d["rel_r1"] = d["r1"] - d["spy_r1"]
    nxt = c.groupby(day).shift(-1)                                              # next bar, same day only
    d["fwd"] = nxt / c - 1
    return d


FEATS = ["r1", "r2", "r3", "r6", "r_day", "gap", "prev_day", "vwap_dist", "range_pos", "bar_close_pos", "bar_range",
         "tod", "vol_ratio", "rsi", "spy_r1", "spy_r_day", "rel_r1"]


def study(bars, minutes):
    from sklearn.linear_model import LogisticRegression
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.preprocessing import StandardScaler
    from sklearn.pipeline import make_pipeline
    from sklearn.metrics import roc_auc_score
    B = {s: resample(df, minutes) for s, df in bars.items()}
    spy = B["SPY"]
    rows = []
    for s, df in B.items():
        if s == "SPY" or len(df) < 500: continue
        f = features(df, spy); f["s"] = s; rows.append(f)
    D = pd.concat(rows).replace([np.inf, -np.inf], np.nan).dropna(subset=FEATS + ["fwd"])
    D = D[D["fwd"] != 0]
    days = np.array(sorted(set(D["day"]))); cut = days[int(len(days) * 0.7)]
    tr, te = D[D["day"] < cut], D[D["day"] >= cut]
    ytr, yte = (tr["fwd"] > 0).astype(int), (te["fwd"] > 0).astype(int)
    res = {"minutes": minutes, "symbols": sorted(D["s"].unique()), "bars_train": len(tr), "bars_test": len(te),
           "train_days": [str(days[0]), str(cut)], "test_days": [str(cut), str(days[-1])],
           "base_rate_up_pct": round(yte.mean() * 100, 2)}
    models = {"logistic": make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=500)),
              "boosted_trees": HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, min_samples_leaf=200, l2_regularization=1.0)}
    rng = np.random.default_rng(0)
    for name, m in models.items():
        m.fit(tr[FEATS], ytr); p = m.predict_proba(te[FEATS])[:, 1]
        acc = ((p > 0.5).astype(int) == yte).mean()
        out = {"accuracy_pct": round(acc * 100, 2), "auc": round(roc_auc_score(yte, p), 4)}
        for q in (0.90, 0.98):
            sel = p >= np.quantile(p, q); r = te["fwd"][sel]
            out[f"top{int(round((1 - q) * 100))}pct"] = {"trades": int(sel.sum()), "up_pct": round((r > 0).mean() * 100, 1),
                                                       "avg_pct": round(r.mean() * 100, 4), "avg_after_cost_pct": round((r.mean() - COST) * 100, 4)}
        ms = type(m)(**m.get_params()) if name == "boosted_trees" else make_pipeline(StandardScaler(), LogisticRegression(C=0.1, max_iter=500))
        ms.fit(tr[FEATS], rng.permutation(ytr.values)); ps = ms.predict_proba(te[FEATS])[:, 1]
        out["shuffled_answers_accuracy_pct"] = round((((ps > 0.5).astype(int)) == yte).mean() * 100, 2)
        if name == "boosted_trees":
            base = roc_auc_score(yte, p); imp = {}
            for c in FEATS:
                X = te[FEATS].copy(); X[c] = rng.permutation(X[c].values)
                imp[c] = round(base - roc_auc_score(yte, m.predict_proba(X)[:, 1]), 4)
            out["what_matters_auc_drop"] = dict(sorted(imp.items(), key=lambda kv: -kv[1]))
        res[name] = out
    # single-feature view: does the next bar tend to continue or reverse the last bar?
    te2 = te.copy(); te2["bucket"] = pd.qcut(te2["r1"], 5, labels=["big down", "down", "flat", "up", "big up"])
    res["after_last_bar"] = {str(k): {"next_up_pct": round((g["fwd"] > 0).mean() * 100, 1), "next_avg_pct": round(g["fwd"].mean() * 100, 4)}
                             for k, g in te2.groupby("bucket", observed=True)}
    te2["vb"] = pd.qcut(te2["vwap_dist"], 5, labels=["far below VWAP", "below", "near", "above", "far above VWAP"])
    res["vs_vwap"] = {str(k): {"next_up_pct": round((g["fwd"] > 0).mean() * 100, 1), "next_avg_pct": round(g["fwd"].mean() * 100, 4)}
                      for k, g in te2.groupby("vb", observed=True)}
    return res


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--bars", nargs="+", required=True)
    ap.add_argument("--minutes", type=int, default=0, help="combine bars into this many minutes (0 = as given)"); ap.add_argument("--out", required=True)
    a = ap.parse_args()
    res = study(load(a.bars), a.minutes)
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(json.dumps({k: v for k, v in res.items() if k != "symbols"}, indent=1))
