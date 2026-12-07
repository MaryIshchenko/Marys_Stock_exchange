import sys, json, numpy as np, pandas as pd
sys.path.insert(0, ".")
from stock_calls.intraday import load_bars, trades, summarize
T = sys.argv[1]
f5 = [f"{T}/mcp-Robinhood-get_equity_historicals-{x}.txt" for x in "1796661730814-nlxkb3 1796661730935-vzw3z6 1796661731051-i636cf 1796661730476-memb0o 1796661730608-1fthcl 1796661731616-hk2apg 1796661730726-oar5t4".split()]
fh = [f"{T}/mcp-Robinhood-get_equity_historicals-{x}.txt" for x in "1796661736827-7rutp0 1796661736384-oiu6pi".split()]
res = {}
for lab, files, step, cut in (("5min", f5, 5, 30), ("hour", fh, 60, 60)):
    bars = load_bars(files); bars.pop("QQQ", None)
    t = trades(bars, step)
    days = sorted({d for df in bars.values() for d in df.index.date})
    # market state at the end of the opening window: SPY vs prior close and vs its open
    spy = bars["SPY"]; feat = {}; pc = None
    for d, g in spy.groupby(spy.index.date):
        o = g["open"].iloc[0]; w = g[g.index < g.index[0] + pd.Timedelta(minutes=cut)]
        px = w["close"].iloc[-1]
        feat[d] = {"spy_vs_pc": (px / pc - 1) if pc else np.nan, "spy_vs_open": px / o - 1}
        pc = g["close"].iloc[-1]
    # stock relative volume in the opening window vs its prior 20-day average
    rv = {}
    for s, df in bars.items():
        v = df.groupby(df.index.date).apply(lambda g: g[g.index < g.index[0] + pd.Timedelta(minutes=cut)]["volume"].sum())
        r = v / v.rolling(20).mean().shift(1)
        for d, x in r.items(): rv[(s, d)] = x
    t["spy_pc"] = t["d"].map(lambda d: feat.get(d, {}).get("spy_vs_pc"))
    t["spy_open"] = t["d"].map(lambda d: feat.get(d, {}).get("spy_vs_open"))
    t["rvol"] = [rv.get((s, d), np.nan) for s, d in zip(t["s"], t["d"])]
    filt = {"none": t,
            "spy_up_vs_close": t[t.spy_pc > 0],
            "spy_green_vs_open": t[t.spy_open > 0],
            "spy_up_both": t[(t.spy_pc > 0) & (t.spy_open > 0)],
            "rvol_1.5x": t[t.rvol >= 1.5],
            "spy_green+rvol": t[(t.spy_open > 0) & (t.rvol >= 1.5)]}
    res[lab] = {k: summarize(v, len(days)) for k, v in filt.items()}
    res[lab]["_days"] = len(days); res[lab]["_period"] = f"{days[0]} to {days[-1]}"
json.dump(res, open(sys.argv[2], "w"), indent=1, default=str)
setups = ["gap_go", "gap_rev", "orb", "dip_noon"]
for k in res["5min"]:
    if k.startswith("_"): continue
    line = []
    for s in setups:
        a = res["5min"][k].get(s, {}); b = res["hour"][k].get(s, {})
        ok = a and b and a["avg_pct"] > .10 and (a["t"] or 0) >= 2 and b["avg_pct"] > .10 and (b["t"] or 0) >= 2
        line.append(f"{s}: 5m {a.get('avg_pct','-')}% t{a.get('t','-')} n{a.get('trades',0)} | 1h {b.get('avg_pct','-')}% t{b.get('t','-')} n{b.get('trades',0)}{' PASS' if ok else ''}")
    print(f"== {k}\n  " + "\n  ".join(line))
print(res["5min"]["_period"], res["hour"]["_period"])
