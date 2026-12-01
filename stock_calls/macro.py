"""Macro study: which assets did better in which economic 'regime', and what is the regime now?

    python -m stock_calls.macro --data <data branch folder> --out macro_result.json

Uses the nightly data branch (tools/data/collect.py): prices_adj.parquet (dividend-adjusted) and macro.parquet (FRED).
Every month-end since 1998 gets regime labels using ONLY data known at that time (each series is lagged by its
publication delay), then the NEXT 1 and 3 months' returns of each asset (vs SPY; SPY itself: its own return) are
compared with all months. Luck filters as in stock_calls/events.py: random months (2,000 draws), Benjamini-Hochberg
over all tests, and the pattern must hold again since 2015 (the newer half).
"""
import argparse, json
from pathlib import Path
import numpy as np
import pandas as pd

ASSETS = ["SPY", "QQQ", "IWM", "XLB", "XLE", "XLF", "XLI", "XLK", "XLP", "XLU", "XLV", "XLY", "XLRE", "XLC",
          "TLT", "IEF", "SHY", "TIP", "HYG", "GLD", "SLV", "USO", "DBC", "UUP", "EEM", "EWZ", "EWW", "FXI", "EWJ", "EFA",
          "ITA", "JETS", "KRE", "XHB", "SMH", "XBI", "VNQ", "GDX"]
LAG_DAYS = {"cpi": 45, "core_cpi": 45, "pce_core": 60, "unemployment": 35, "payrolls": 35, "retail_sales": 45,
            "industrial_prod": 45, "housing_starts": 45, "m2": 60, "consumer_sentiment": 30, "recession_prob": 60}
RECENT = pd.Timestamp("2015-01-01")
N_RANDOM = 2000


def known_at(m):
    """Shift monthly series forward by their publication delay so a month-end only sees what was published."""
    out = {}
    for c in m.columns:
        s = m[c].dropna()
        if c in LAG_DAYS: s.index = s.index + pd.Timedelta(days=LAG_DAYS[c])
        out[c] = s
    return pd.DataFrame(out).sort_index().ffill()


def regimes(m, month_ends):
    k = known_at(m).reindex(month_ends, method="ffill")
    ch = lambda c, months: k[c] - k[c].shift(months)
    R = pd.DataFrame(index=month_ends)
    if "fed_funds" in k:
        d = ch("fed_funds", 3); R["fed_cutting"] = d <= -0.2; R["fed_hiking"] = d >= 0.2; R["fed_on_hold"] = d.abs() < 0.2
    if "core_cpi" in k:
        yoy = k["core_cpi"].pct_change(12, fill_method=None) * 100
        R["inflation_rising"] = yoy > yoy.shift(3) + 0.1; R["inflation_falling"] = yoy < yoy.shift(3) - 0.1; R["inflation_high"] = yoy >= 3.5
    if "curve_10y_2y" in k:
        R["curve_inverted"] = k["curve_10y_2y"] < 0; R["curve_steepening"] = ch("curve_10y_2y", 3) >= 0.3
    if "t10y" in k:
        R["yields_rising"] = ch("t10y", 3) >= 0.4; R["yields_falling"] = ch("t10y", 3) <= -0.4
    if "dollar_broad" in k:
        p = k["dollar_broad"].pct_change(3, fill_method=None) * 100; R["dollar_rising"] = p >= 2; R["dollar_falling"] = p <= -2
    if "brl_per_usd" in k:
        p = k["brl_per_usd"].pct_change(3, fill_method=None) * 100; R["real_weakening"] = p >= 5; R["real_strengthening"] = p <= -5
    if "vix" in k:
        R["fear_high"] = k["vix"] >= 25; R["fear_low"] = k["vix"] <= 14
    if "wti" in k:
        p = k["wti"].pct_change(3, fill_method=None) * 100; R["oil_surging"] = p >= 20; R["oil_crashing"] = p <= -20
    if "high_yield_spread" in k:
        R["credit_stress"] = k["high_yield_spread"] >= 6
    if "unemployment" in k:
        u = k["unemployment"]; R["jobs_weakening"] = (u - u.rolling(12).min()) >= 0.5      # Sahm-style rise
    return R.fillna(False).astype(bool)


def forward(px, month_ends, months):
    p = px.reindex(month_ends, method="ffill")
    f = p.shift(-months) / p - 1
    rel = f.sub(f["SPY"], axis=0); rel["SPY"] = f["SPY"]
    return rel


def bh(pvals, q=0.10):
    p = np.asarray(pvals); m = len(p)
    if not m: return []
    order = np.argsort(p); ok = np.zeros(m, bool)
    passed = [k for k, i in enumerate(order) if p[i] <= q * (k + 1) / m]
    if passed: ok[order[:max(passed) + 1]] = True
    return ok.tolist()


def study(px, macro, seed=7):
    rng = np.random.default_rng(seed)
    me = px.resample("ME").last().index
    me = me[(me >= pd.Timestamp("1999-01-31")) & (me <= px.index[-1])]
    R = regimes(macro, me)
    rows = []
    for h in (1, 3):
        F = forward(px[[a for a in ASSETS if a in px]], me, h)
        for reg in R.columns:
            on = R.index[R[reg]]
            for a in F.columns:
                all_v = F[a].dropna(); v = all_v.reindex(on).dropna()
                if len(v) < 8: continue
                rm = rng.choice(all_v.values, size=(N_RANDOM, len(v))).mean(axis=1); c0 = all_v.mean()
                rec = v[v.index >= RECENT]
                rows.append({"regime": reg, "asset": a, "months_ahead": h, "n": len(v), "avg_pct": round(v.mean() * 100, 2),
                             "normal_pct": round(c0 * 100, 2), "better_pct": round(((v > 0).mean()) * 100),
                             "p": float((np.abs(rm - c0) >= abs(v.mean() - c0)).mean()),
                             "n_recent": len(rec), "avg_recent_pct": round(rec.mean() * 100, 2) if len(rec) else None})
    for r, ok in zip(rows, bh([r["p"] for r in rows])):
        edge = r["avg_pct"] - r["normal_pct"]
        r["survives_fdr"] = ok
        r["recent_ok"] = bool(r["n_recent"] >= 6 and r["avg_recent_pct"] is not None and np.sign(r["avg_recent_pct"] - r["normal_pct"]) == np.sign(edge)
                              and abs(r["avg_recent_pct"] - r["normal_pct"]) >= abs(edge) / 3)
        r["pattern"] = bool(ok and r["recent_ok"])
    now = R.iloc[-1]
    return {"as_of": str(me[-1].date()), "regime_now": [c for c in R.columns if now[c]], "tests": len(rows),
            "patterns": sorted([r for r in rows if r["pattern"]], key=lambda r: r["p"]),
            "for_now": sorted([r for r in rows if r["pattern"] and now.get(r["regime"], False)], key=lambda r: -abs(r["avg_pct"] - r["normal_pct"])),
            "regime_history": {c: int(R[c].sum()) for c in R.columns}}


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--data", required=True); ap.add_argument("--out", required=True)
    a = ap.parse_args(); d = Path(a.data)
    px = pd.read_parquet(d / "prices_adj.parquet").astype(float); macro = pd.read_parquet(d / "macro.parquet").astype(float)
    res = study(px, macro)
    Path(a.out).write_text(json.dumps(res, indent=1))
    print(f"as of {res['as_of']}: regime now = {', '.join(res['regime_now']) or 'nothing unusual'}; {res['tests']} tests, {len(res['patterns'])} patterns")
    for r in res["for_now"][:15]:
        print(f"  NOW {r['regime']} -> {r['asset']} next {r['months_ahead']}m: {r['avg_pct']:+.2f}% vs normal {r['normal_pct']:+.2f}% (n={r['n']}, since 2015 {r['avg_recent_pct']}%)")
